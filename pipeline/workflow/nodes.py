"""13 类具身工作流原子节点注册表与执行器。"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request

import numpy as np

from pipeline.aspire import agent_api
from pipeline.aspire.policy_reply import parse_l2_model_reply
from pipeline.aspire.memory_store import ReflectionMemoryStore
from pipeline.aspire.mesh_objects import MeshAssetStore, locate_mesh_in_rgbd, segment_3d_with_sam
from pipeline.aspire.real_perception import load_camera_calibration_full
from pipeline.aspire.table_height import estimate_live_table_z
from pipeline.workflow.schema import evaluate_condition, resolve_template

# 训练台启动时会导入本模块，顶层只允许标准库、NumPy 和同样精简的项目模块。
# PIL、SciPy、MuJoCo 和 ASPIRE 上游代码在用到的节点里再导入。


@dataclass
class NodeResult:
    """单个节点的标准执行结果。"""

    outputs: dict[str, Any]
    branch: str = "out"
    logs: list[str] = field(default_factory=list)
    preview_images: list[dict[str, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 节点元数据目录（供前端画布与检查器自动渲染）
# ---------------------------------------------------------------------------
NODE_CATALOG: list[dict[str, Any]] = [
    {
        "type": "start",
        "category": "entry",
        "category_label": "入口",
        "label": "任务起点",
        "icon": "circle-play",
        "description": "定义任务指令、手臂偏好、预演开关以及实机/离线回放数据源。",
        "inputs": [],
        "outputs": ["out"],
        "output_fields": ["task_prompt", "arm_preference", "dry_run", "source_mode", "replay_dir"],
        "config_fields": [
            {"key": "task_prompt", "label": "任务指令", "kind": "textarea", "default": ""},
            {"key": "arm_preference", "label": "手臂偏好", "kind": "select", "options": ["auto", "left", "right"], "default": "auto"},
            {"key": "dry_run", "label": "仅预演模式（不驱动真机）", "kind": "checkbox", "default": True},
            {"key": "source_mode", "label": "采集数据源", "kind": "select", "options": ["live_robot", "replay_dir"], "default": "live_robot"},
            {"key": "replay_dir", "label": "离线回放目录（replay_dir 时填写）", "kind": "text", "placeholder": "runs/aspire/real_loop/.../round_02", "default": ""},
        ],
    },
    {
        "type": "capture_rgbd",
        "category": "perception",
        "category_label": "感知",
        "label": "采集现场 RGB-D",
        "icon": "camera",
        "description": "从下位机或历史目录采集头部 RGB-D，生成 0-1000 网格图并实测桌高。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["raw_rgb", "grid_img", "depth_npy", "table_z", "telemetry", "head_drift"],
        "config_fields": [
            {"key": "source_mode", "label": "数据源（可引用 {{start_1.source_mode}}）", "kind": "text", "default": "{{start_1.source_mode}}"},
            {"key": "replay_dir", "label": "离线目录（可引用 {{start_1.replay_dir}}）", "kind": "text", "default": "{{start_1.replay_dir}}"},
            {"key": "estimate_table_z", "label": "实时深度拟合桌面高度", "kind": "checkbox", "default": True},
            {"key": "check_head_drift", "label": "核查头部外参漂移", "kind": "checkbox", "default": True},
        ],
    },
    {
        "type": "sam2_segment",
        "category": "perception",
        "category_label": "感知",
        "label": "SAM2 分割 3D",
        "icon": "scan-eye",
        "description": "调用本机/远端 SAM2 服务分割目标并反投影 base_link 3D 点云中心。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["center_xyz", "top_z_m", "sam_score", "sam_area_px", "sam_latency_ms", "mask_overlay_img"],
        "config_fields": [
            {"key": "u_1000", "label": "提示点 U (0-1000)", "kind": "number", "default": 500},
            {"key": "v_1000", "label": "提示点 V (0-1000)", "kind": "number", "default": 500},
            {"key": "raw_rgb", "label": "原始 RGB 路径", "kind": "text", "default": "{{cap_1.raw_rgb}}"},
            {"key": "depth_npy", "label": "深度 NPY 路径", "kind": "text", "default": "{{cap_1.depth_npy}}"},
            {"key": "table_z", "label": "桌面高度 (m)", "kind": "text", "default": "{{cap_1.table_z}}"},
            {"key": "sam_base_url", "label": "SAM2 地址（留空用本机配置）", "kind": "text", "placeholder": "http://127.0.0.1:9102", "default": ""},
        ],
    },
    {
        "type": "mesh_icp",
        "category": "perception",
        "category_label": "感知",
        "label": "3D Mesh ICP 定位",
        "icon": "box",
        "description": "基于 SAM2 掩码与导入 3D Mesh 执行 SE(2)+z 多起点 ICP，输出精确抓取点与偏航角。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["grasp_xyz", "support_z_m", "above_table_m", "yaw_deg", "fit_rmse_mm", "inlier_ratio", "used_sam", "preview_img"],
        "config_fields": [
            {"key": "mesh_id", "label": "3D Mesh 资产 ID", "kind": "mesh_select", "default": "foam_cube_55mm"},
            {"key": "u_1000", "label": "提示点 U (0-1000)", "kind": "number", "default": 500},
            {"key": "v_1000", "label": "提示点 V (0-1000)", "kind": "number", "default": 500},
            {"key": "raw_rgb", "label": "原始 RGB 路径", "kind": "text", "default": "{{cap_1.raw_rgb}}"},
            {"key": "depth_npy", "label": "深度 NPY 路径", "kind": "text", "default": "{{cap_1.depth_npy}}"},
            {"key": "table_z", "label": "桌面高度 (m)", "kind": "text", "default": "{{cap_1.table_z}}"},
            {"key": "sam_base_url", "label": "SAM2 地址（留空用本机配置）", "kind": "text", "placeholder": "http://127.0.0.1:9102", "default": ""},
        ],
    },
    {
        "type": "vlm_plan",
        "category": "reasoning",
        "category_label": "决策",
        "label": "多模态模型规划",
        "icon": "brain-circuit",
        "description": "独立选择 API 配置/模型/思考强度，看图生成 Python 策略代码或结构化 JSON 决策。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["action", "policy_code", "summary", "reasoning", "decision", "model_used", "reply_error", "reflection", "lesson_learned"],
        "config_fields": [
            {"key": "profile_id", "label": "API 配置（留空用当前默认）", "kind": "profile_select", "default": ""},
            {"key": "model_override", "label": "覆盖模型 ID（可选）", "kind": "text", "default": ""},
            {"key": "reasoning_effort", "label": "思考强度 (Effort)", "kind": "select", "options": ["auto_max", "max", "xhigh", "high", "medium", "low", "none", "default"], "default": "auto_max"},
            {"key": "output_mode", "label": "输出模式", "kind": "select", "options": ["policy_code", "json"], "default": "policy_code"},
            {"key": "task_prompt", "label": "任务提示词", "kind": "textarea", "default": "{{sys.task_prompt}}"},
            {"key": "image_path", "label": "主视觉图路径", "kind": "text", "default": "{{cap_1.grid_img}}"},
            {"key": "extra_image_path", "label": "辅助对比图路径（可选）", "kind": "text", "default": ""},
            {"key": "reflection_memory", "label": "反思记忆（可选）", "kind": "text", "default": ""},
            {"key": "compile_feedback", "label": "编译/人工反馈注入（可选）", "kind": "text", "default": ""},
            {"key": "system_prompt_override", "label": "自定义系统提示词（留空用默认 L2）", "kind": "textarea", "default": ""},
        ],
    },
    {
        "type": "vlm_judge",
        "category": "reasoning",
        "category_label": "决策",
        "label": "视觉验收裁判",
        "icon": "scan-search",
        "description": "用独立轻量视觉模型对比执行前后实拍图，输出 passed/confidence 与改进建议。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["passed", "confidence", "reason", "next_suggestion", "model_used"],
        "config_fields": [
            {"key": "profile_id", "label": "API 配置（留空用默认）", "kind": "profile_select", "default": ""},
            {"key": "model_override", "label": "覆盖模型 ID（可选）", "kind": "text", "default": ""},
            {"key": "reasoning_effort", "label": "思考强度", "kind": "select", "options": ["low", "none", "medium", "high", "auto_max"], "default": "low"},
            {"key": "criteria", "label": "验收标准", "kind": "textarea", "default": "目标物体是否已准确抓取并到达目标位置"},
            {"key": "before_image", "label": "执行前图像路径", "kind": "text", "default": "{{cap_1.grid_img}}"},
            {"key": "after_image", "label": "执行后图像路径", "kind": "text", "default": "{{exec_1.final_head_path}}"},
        ],
    },
    {
        "type": "code_compile",
        "category": "safety",
        "category_label": "安全",
        "label": "策略沙盒编译",
        "icon": "shield-check",
        "description": "使用 ASPIRE 编译器和 MuJoCo 逆解校验策略，输出动作程序和航点预演图。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["compile_ok", "program_path", "step_count", "arms_used", "max_ik_err_mm", "logs", "error"],
        "config_fields": [
            {"key": "policy_code", "label": "策略代码引用", "kind": "textarea", "default": "{{plan_1.policy_code}}"},
            {"key": "raw_rgb", "label": "原始 RGB 路径", "kind": "text", "default": "{{cap_1.raw_rgb}}"},
            {"key": "depth_npy", "label": "深度 NPY 路径", "kind": "text", "default": "{{cap_1.depth_npy}}"},
            {"key": "table_z", "label": "桌面高度 (m)", "kind": "text", "default": "{{cap_1.table_z}}"},
        ],
    },
    {
        "type": "human_gate",
        "category": "safety",
        "category_label": "安全",
        "label": "人工确认闸门",
        "icon": "hand",
        "description": "暂停工作流并在网页弹出预览与审批卡，操作员点击放行或驳回（可附引导语）。",
        "inputs": ["in"],
        "outputs": ["approve", "reject"],
        "output_fields": ["approved", "decision", "human_guidance"],
        "config_fields": [
            {"key": "prompt_title", "label": "审批弹窗标题", "kind": "text", "default": "请现场确认参数与预览图后放行"},
            {"key": "summary_text", "label": "展示摘要（支持变量）", "kind": "textarea", "default": ""},
            {"key": "preview_image", "label": "预览图像路径（可选）", "kind": "text", "default": "{{cap_1.grid_img}}"},
        ],
    },
    {
        "type": "robot_execute",
        "category": "execution",
        "category_label": "执行",
        "label": "真机动作执行",
        "icon": "bot",
        "description": "预演时读取动作程序并统计步数。训练台的工作流真机下发接口尚未接通。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["exec_ok", "dry_run", "summary_grid_path", "wrist_grasp_path", "final_head_path", "hand_events"],
        "config_fields": [
            {"key": "program_path", "label": "动作程序 JSON 路径", "kind": "text", "default": "{{compile_1.program_path}}"},
            {"key": "dry_run", "label": "仅预演跳过真机运动", "kind": "text", "default": "{{sys.dry_run}}"},
        ],
    },
    {
        "type": "recalibrate",
        "category": "execution",
        "category_label": "执行",
        "label": "自动重标定",
        "icon": "crosshair",
        "description": "预演时跳过标定。训练台的工作流自动重标定服务尚未接通。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["cal_ok", "dry_run", "table_z_m", "message"],
        "config_fields": [
            {"key": "dry_run", "label": "仅预演不运动", "kind": "text", "default": "{{sys.dry_run}}"},
        ],
    },
    {
        "type": "memory_reflect",
        "category": "memory",
        "category_label": "记忆",
        "label": "反思记忆读写",
        "icon": "notebook-tabs",
        "description": "读取本机跨任务持久化经验注入规划上下文，或将本轮验证教训写入记忆库。",
        "inputs": ["in"],
        "outputs": ["out"],
        "output_fields": ["memories", "count", "saved_id"],
        "config_fields": [
            {"key": "mode", "label": "操作模式", "kind": "select", "options": ["read", "write"], "default": "read"},
            {"key": "limit", "label": "读取条数上限", "kind": "number", "default": 12},
            {"key": "lesson", "label": "写入经验文本（write 模式）", "kind": "textarea", "default": ""},
        ],
    },
    {
        "type": "if_else",
        "category": "control",
        "category_label": "控制流",
        "label": "条件分支",
        "icon": "route",
        "description": "按安全比较规则将流程路由到 true 或 false 分支。",
        "inputs": ["in"],
        "outputs": ["true", "false"],
        "output_fields": ["matched", "left_value", "operator", "right_value"],
        "config_fields": [
            {"key": "left_expr", "label": "左值表达式", "kind": "text", "placeholder": "{{mesh_1.fit_rmse_mm}}", "default": ""},
            {"key": "operator", "label": "运算符", "kind": "select", "options": ["eq", "neq", "lt", "lte", "gt", "gte", "contains", "truthy", "falsy"], "default": "eq"},
            {"key": "right_value", "label": "右值常量或变量", "kind": "text", "default": "true"},
        ],
    },
    {
        "type": "loop_control",
        "category": "control",
        "category_label": "控制流",
        "label": "闭环控制",
        "icon": "rotate-ccw",
        "description": "控制回环最大迭代次数与提前结束条件，防止无限循环。",
        "inputs": ["in"],
        "outputs": ["continue", "done"],
        "output_fields": ["iteration", "max_iterations", "should_continue", "reason"],
        "config_fields": [
            {"key": "max_iterations", "label": "最大循环次数", "kind": "number", "default": 3},
            {"key": "stop_expr", "label": "提前结束变量（可选）", "kind": "text", "placeholder": "{{judge_fast.passed}}", "default": ""},
            {"key": "stop_operator", "label": "结束判断条件", "kind": "select", "options": ["eq", "neq", "truthy", "falsy", "lt", "gt"], "default": "eq"},
            {"key": "stop_value", "label": "结束对比值", "kind": "text", "default": "true"},
        ],
    },
]

_SPEC_BY_TYPE: dict[str, dict[str, Any]] = {spec["type"]: spec for spec in NODE_CATALOG}


def get_node_catalog() -> list[dict[str, Any]]:
    return [dict(item) for item in NODE_CATALOG]


def get_node_spec(node_type: str) -> dict[str, Any] | None:
    spec = _SPEC_BY_TYPE.get(node_type)
    return dict(spec) if spec is not None else None


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------
def _as_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return default
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
        return False
    return default


def _as_float(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _as_int(val: Any, default: int) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _resolve_path(raw: Any, root: Path) -> Path:
    s = str(raw or "").strip()
    if not s:
        raise ValueError("缺少必需的文件路径参数")
    p = Path(s)
    if not p.is_absolute():
        p = root / p
    return p


def _resolve_model_creds(
    profile_id: str = "",
    model_override: str = "",
    effort_override: str = "",
) -> tuple[str, str, str, str]:
    """按节点指定 Profile 解析 OpenAI 兼容端点、模型、密钥与思考强度（永不泄露密钥到日志）。"""
    pid = str(profile_id or "").strip()
    effort_pref = str(effort_override or "").strip()
    base_url = ""
    model = ""
    api_key = ""

    if pid and pid != agent_api.KEYRING_PROFILE_ID:
        store = agent_api._read_store()
        saved = agent_api._find_saved_profile(store, pid)
        if saved is None:
            raise ValueError(f"未找到指定的 API 配置：{pid}")
        base_url = str(saved.get("base_url") or "").strip()
        model = str(saved.get("model") or "").strip()
        api_key = str(saved.get("api_key") or "").strip()
        if not effort_pref:
            effort_pref = str(saved.get("reasoning_effort") or "auto_max")
    else:
        cfg = agent_api.model_configuration()
        base_url = cfg["KUAVO_ASPIRE_API_BASE_URL"]
        model = cfg["KUAVO_ASPIRE_MODEL"]
        api_key = cfg["KUAVO_ASPIRE_API_KEY"]
        if not effort_pref:
            effort_pref = agent_api.model_reasoning_effort()

    if model_override and str(model_override).strip():
        model = str(model_override).strip()
    endpoint, model, api_key = agent_api.model_settings(
        {
            "KUAVO_ASPIRE_API_BASE_URL": base_url,
            "KUAVO_ASPIRE_MODEL": model,
            "KUAVO_ASPIRE_API_KEY": api_key,
        }
    )
    effort = agent_api.normalize_reasoning_effort(effort_pref or "auto_max")
    return endpoint, model, api_key, effort


def _call_chat_multimodal(
    *,
    system_prompt: str,
    user_text: str,
    image_paths: list[tuple[str, Path]],
    profile_id: str = "",
    model_override: str = "",
    reasoning_effort: str = "auto_max",
    timeout_s: int = 120,
) -> dict[str, Any]:
    """简洁通用的多模态 Chat Completions 调用，支持每个节点独立指定模型与 Effort。"""
    endpoint, model, api_key, effort_pref = _resolve_model_creds(profile_id, model_override, reasoning_effort)
    content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
    for label, img_path in image_paths:
        if not img_path.is_file():
            continue
        mime = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        content.append({"type": "text", "text": f"图像：{label}"})
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})

    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        "temperature": 0.2,
    }
    if effort_pref == "auto_max":
        eff = agent_api.resolve_highest_reasoning_effort(endpoint, model, api_key)
        if eff:
            payload["reasoning_effort"] = eff
    elif effort_pref not in ("default", "none"):
        payload["reasoning_effort"] = effort_pref
    elif effort_pref == "none":
        payload["reasoning_effort"] = "none"

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "kuavo-workflow/1.0",
        },
        method="POST",
    )
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)

    opener = agent_api.build_api_opener(endpoint)
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
    except HTTPError as exc:
        detail = agent_api.extract_http_error_detail(exc)
        raise RuntimeError(f"模型 API 返回 HTTP {exc.code}" + (f"：{detail}" if detail else "")) from None
    except (URLError, OSError) as exc:
        raise RuntimeError(f"模型 API 请求失败：{exc}") from None

    parsed = json.loads(raw)
    choices = parsed.get("choices") or []
    msg = choices[0].get("message", {}) if choices else {}
    text = str(msg.get("content") or "")
    reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
    return {"model": model, "text": text, "reasoning": reasoning}


# ---------------------------------------------------------------------------
# 13 类原子节点执行函数
# ---------------------------------------------------------------------------
def _exec_start(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    task_prompt = str(cfg.get("task_prompt") or ctx.sys_vars.get("task_prompt") or "").strip()
    arm_pref = str(cfg.get("arm_preference") or ctx.sys_vars.get("arm_preference") or "auto").strip()
    dry_run = _as_bool(ctx.sys_vars.get("dry_run"), _as_bool(cfg.get("dry_run"), True))
    source_mode = str(cfg.get("source_mode") or "live_robot").strip()
    replay_dir = str(cfg.get("replay_dir") or "").strip()

    ctx.sys_vars["task_prompt"] = task_prompt
    ctx.sys_vars["arm_preference"] = arm_pref
    ctx.sys_vars["dry_run"] = dry_run
    return NodeResult(
        outputs={
            "task_prompt": task_prompt,
            "arm_preference": arm_pref,
            "dry_run": dry_run,
            "source_mode": source_mode,
            "replay_dir": replay_dir,
        },
        logs=[f"起点初始化：mode={source_mode}, dry_run={dry_run}, arm={arm_pref}"],
    )


def _snapshot_camera(ctx: Any, node_dir: Path) -> Path:
    source = Path(ctx.services["camera_cal_path"])
    target = node_dir / "camera_cal.json"
    target.write_bytes(source.read_bytes())
    return target


def _exec_capture_rgbd(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    from pipeline.aspire.real_agent_loop import check_head_pose_drift, render_grid_overlay_image

    source_mode = str(cfg.get("source_mode") or "live_robot").strip()
    replay_dir_raw = str(cfg.get("replay_dir") or "").strip()
    est_table = _as_bool(cfg.get("estimate_table_z"), True)
    chk_drift = _as_bool(cfg.get("check_head_drift"), True)

    cal_path = _snapshot_camera(ctx, node_dir)
    intr, t_c2b, cam_meta = load_camera_calibration_full(cal_path)
    depth_scale = float(cam_meta.get("depth_scale", 1.0))
    cal_table_z = float(cam_meta.get("table_z_base_m") or 0.1347)

    telemetry: dict[str, Any] = {}
    if source_mode == "replay_dir" or replay_dir_raw:
        rdir = _resolve_path(replay_dir_raw, ctx.root)
        if not rdir.is_dir():
            raise FileNotFoundError(f"离线回放目录不存在：{rdir}")
        rgb_src = next((p for p in (rdir / "head_rgb.jpg", rdir / "raw_rgb.jpg") if p.is_file()), None)
        if rgb_src is None:
            rgb_src = next(rdir.glob("*rgb*.jpg"), None)
        dep_src = next((p for p in (rdir / "head_depth.npy", rdir / "raw_depth.npy") if p.is_file()), None)
        if dep_src is None:
            dep_src = next(rdir.glob("*.npy"), None)
        if rgb_src is None or dep_src is None:
            raise FileNotFoundError(f"离线回放目录缺少 RGB(.jpg) 或深度(.npy)：{rdir}")
        raw_rgb = node_dir / "head_rgb.jpg"
        raw_depth = node_dir / "head_depth.npy"
        raw_rgb.write_bytes(rgb_src.read_bytes())
        raw_depth.write_bytes(dep_src.read_bytes())
        telemetry = {"source": "replay_dir", "replay_dir": str(rdir), "ok": True}
        logs = [f"从离线目录加载 RGB-D：{rdir.name}"]
    else:
        backend = ctx.services.get("backend")
        if backend is None:
            raise RuntimeError("未配置下位机连接，无法进行实时采集（可切换起点为 replay_dir 做离线调试）")
        raw_rgb, raw_depth, telemetry = backend.capture_scene(node_dir)
        logs = ["已从 Kuavo 4 Pro 头部相机实时采集 RGB-D 与遥测"]

    depth_m = np.load(raw_depth).astype(np.float64) / 1000.0
    if est_table:
        table_z, tbl_meta = estimate_live_table_z(
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            calibrated_table_z_m=cal_table_z,
        )
    else:
        table_z, tbl_meta = cal_table_z, {"source": "calibrated_fixed"}

    head_drift = check_head_pose_drift(telemetry, cam_meta) if chk_drift else {"checked": False, "ok": True}
    grid_img = render_grid_overlay_image(raw_rgb, node_dir / "scene_grid.jpg")
    ctx.sys_vars["table_z"] = round(float(table_z), 5)

    logs.append(f"桌高 table_z={table_z:.4f}m (source={tbl_meta.get('source', 'live')})")
    return NodeResult(
        outputs={
            "raw_rgb": str(raw_rgb),
            "grid_img": str(grid_img),
            "depth_npy": str(raw_depth),
            "table_z": round(float(table_z), 5),
            "table_z_meta": tbl_meta,
            "telemetry": telemetry,
            "head_drift": head_drift,
        },
        logs=logs,
        preview_images=[{"label": "0-1000 网格头部视角", "path": str(grid_img)}],
    )


def _exec_sam2_segment(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    from PIL import Image, ImageDraw

    raw_rgb = _resolve_path(cfg.get("raw_rgb"), ctx.root)
    depth_npy = _resolve_path(cfg.get("depth_npy"), ctx.root)
    u = _as_float(cfg.get("u_1000"), 500.0)
    v = _as_float(cfg.get("v_1000"), 500.0)
    sam_url = str(cfg.get("sam_base_url") or "").strip() or None

    intr, t_c2b, cam_meta = load_camera_calibration_full(_snapshot_camera(ctx, node_dir))
    depth_scale = float(cam_meta.get("depth_scale", 1.0))
    table_z = _as_float(cfg.get("table_z"), float(ctx.sys_vars.get("table_z") or cam_meta.get("table_z_base_m") or 0.1347))
    depth_m = np.load(depth_npy).astype(np.float64) / 1000.0

    seg = segment_3d_with_sam(
        raw_rgb,
        depth_m,
        u_1000=u,
        v_1000=v,
        intr=intr,
        t_c2b=t_c2b,
        depth_scale=depth_scale,
        table_z_m=table_z,
        sam_base_url=sam_url,
    )
    # 绘制半透明掩码叠加图，供画布检查器可视化
    im_up = Image.open(raw_rgb).convert("RGB").rotate(180)
    arr = np.asarray(im_up, dtype=np.uint8).copy()
    mask_up = seg["mask_upright"]
    if mask_up.shape == arr.shape[:2]:
        arr[mask_up] = (arr[mask_up] * 0.45 + np.array([34, 211, 238]) * 0.55).astype(np.uint8)
    ov_img = Image.fromarray(arr)
    dr = ImageDraw.Draw(ov_img)
    px = int(round(u / 1000.0 * ov_img.width))
    py = int(round(v / 1000.0 * ov_img.height))
    dr.ellipse([px - 6, py - 6, px + 6, py + 6], outline=(255, 80, 80), width=2)
    ov_path = node_dir / "sam_mask_overlay.jpg"
    ov_img.save(ov_path, quality=90)

    return NodeResult(
        outputs={
            "center_xyz": seg["cloud_median_xyz"],
            "top_z_m": seg["cloud_top_z_m"],
            "sam_score": seg["sam_score"],
            "sam_area_px": seg["sam_area_px"],
            "sam_latency_ms": seg["sam_latency_ms"],
            "sam_model": seg["sam_model"],
            "obs_point_count": int(len(seg["obs_points"])),
            "mask_overlay_img": str(ov_path),
        },
        logs=[
            f"SAM2 分割完成：score={seg['sam_score']}, area={seg['sam_area_px']}px, "
            f"center={seg['cloud_median_xyz']}, {seg['sam_latency_ms']}ms"
        ],
        preview_images=[{"label": "SAM2 分割掩码叠加", "path": str(ov_path)}],
    )


def _exec_mesh_icp(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    from PIL import Image, ImageDraw

    mesh_id = str(cfg.get("mesh_id") or "").strip()
    if not mesh_id:
        raise ValueError("mesh_icp 节点缺少 mesh_id")
    raw_rgb = _resolve_path(cfg.get("raw_rgb"), ctx.root)
    depth_npy = _resolve_path(cfg.get("depth_npy"), ctx.root)
    u = _as_float(cfg.get("u_1000"), 500.0)
    v = _as_float(cfg.get("v_1000"), 500.0)
    sam_url = str(cfg.get("sam_base_url") or "").strip() or None

    intr, t_c2b, cam_meta = load_camera_calibration_full(_snapshot_camera(ctx, node_dir))
    depth_scale = float(cam_meta.get("depth_scale", 1.0))
    table_z = _as_float(cfg.get("table_z"), float(ctx.sys_vars.get("table_z") or cam_meta.get("table_z_base_m") or 0.1347))
    depth_m = np.load(depth_npy).astype(np.float64) / 1000.0
    store = MeshAssetStore(ctx.services["mesh_store_dir"])

    res = locate_mesh_in_rgbd(
        mesh_id,
        raw_rgb,
        depth_m,
        u_1000=u,
        v_1000=v,
        intr=intr,
        t_c2b=t_c2b,
        depth_scale=depth_scale,
        table_z_m=table_z,
        mesh_store=store,
        sam_base_url=sam_url,
    )

    # 渲染配准标注图
    im_up = Image.open(raw_rgb).convert("RGB").rotate(180)
    dr = ImageDraw.Draw(im_up)
    px = int(round(u / 1000.0 * im_up.width))
    py = int(round(v / 1000.0 * im_up.height))
    dr.rectangle([0, 0, im_up.width, 28], fill=(10, 18, 26))
    dr.text(
        (8, 6),
        f"Mesh[{mesh_id}] yaw={res['yaw_deg']}deg rmse={res['fit_rmse_mm']}mm inlier={res['inlier_ratio']} grasp={res['grasp_xyz']}",
        fill=(110, 245, 180),
    )
    dr.line([(px - 14, py), (px + 14, py)], fill=(0, 240, 160), width=2)
    dr.line([(px, py - 14), (px, py + 14)], fill=(0, 240, 160), width=2)
    prev_path = node_dir / "mesh_icp_preview.jpg"
    im_up.save(prev_path, quality=90)

    out = {
        "mesh_id": res["mesh_id"],
        "grasp_xyz": res["grasp_xyz"],
        "center_xyz": res["center_xyz"],
        "support_z_m": res.get("support_z_m"),
        "top_z_m": res.get("top_z_m"),
        "above_table_m": res.get("above_table_m"),
        "yaw_deg": res["yaw_deg"],
        "fit_rmse_mm": res["fit_rmse_mm"],
        "inlier_ratio": res["inlier_ratio"],
        "used_sam": res["used_sam"],
        "preview_img": str(prev_path),
    }
    return NodeResult(
        outputs=out,
        logs=[
            f"Mesh[{mesh_id}] ICP 完成：grasp={res['grasp_xyz']}, yaw={res['yaw_deg']}°, "
            f"rmse={res['fit_rmse_mm']}mm, inlier={res['inlier_ratio']}, sam={res['used_sam']}"
        ],
        preview_images=[{"label": f"Mesh ICP 配准 ({mesh_id})", "path": str(prev_path)}],
    )


def _exec_vlm_plan(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    task_prompt = str(cfg.get("task_prompt") or ctx.sys_vars.get("task_prompt") or "").strip()
    output_mode = str(cfg.get("output_mode") or "policy_code").strip()
    feedback = str(cfg.get("compile_feedback") or "").strip()

    images: list[tuple[str, Path]] = []
    for lbl, key in (("当前带网格主图", "image_path"), ("辅助参考图", "extra_image_path")):
        raw = str(cfg.get(key) or "").strip()
        if raw:
            p = _resolve_path(raw, ctx.root)
            if p.is_file():
                images.append((lbl, p))

    if ctx.services.get("offline_replay"):
        return plan_result(ctx.services["saved_reply"], output_mode, node_dir, prompt=task_prompt, images=images)

    previous = ctx.node_outputs.get(ctx.current_node_id) or {}
    if feedback and previous.get("reply_error"):
        feedback = f"{previous['reply_error']}。{feedback}"
    payload = {
        "task_prompt": task_prompt,
        "output_mode": output_mode,
        "table_z": ctx.sys_vars.get("table_z"),
        "arm_preference": ctx.sys_vars.get("arm_preference", "auto"),
        "dry_run": ctx.sys_vars.get("dry_run", True),
        "meshes": _mesh_summary(ctx),
        "reflection_memory": cfg.get("reflection_memory") or [],
        "feedback_from_previous_step": feedback,
    }
    instruction = "请按系统提示中的决策与策略格式回复。" if output_mode == "policy_code" else "请返回一个 JSON 对象。"
    user_text = instruction + "\n" + json.dumps(payload, ensure_ascii=False, indent=2)

    vlm_fn = ctx.services.get("vlm_fn")
    if callable(vlm_fn):
        resp = vlm_fn(node_type="vlm_plan", cfg=cfg, payload=payload, images=images)
    else:
        from pipeline.aspire.real_code_policy import CODE_AS_POLICIES_SYSTEM_PROMPT

        sys_prompt = str(cfg.get("system_prompt_override") or "").strip() or CODE_AS_POLICIES_SYSTEM_PROMPT
        resp = _call_chat_multimodal(
            system_prompt=sys_prompt,
            user_text=user_text,
            image_paths=images,
            profile_id=str(cfg.get("profile_id") or ""),
            model_override=str(cfg.get("model_override") or ""),
            reasoning_effort=str(cfg.get("reasoning_effort") or "auto_max"),
        )

    return plan_result(resp, output_mode, node_dir, prompt=task_prompt, images=images)


def _mesh_summary(ctx: Any) -> list[dict[str, Any]]:
    if "saved_meshes" in ctx.services:
        return ctx.services["saved_meshes"]
    return MeshAssetStore(ctx.services["mesh_store_dir"]).summary_for_prompt()


def _reply(resp: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    text = str(resp.get("text") or "")
    decision = resp.get("decision")
    if isinstance(decision, dict):
        return decision, text or json.dumps(decision, ensure_ascii=False), ""
    try:
        return parse_l2_model_reply(text), text, ""
    except ValueError as exc:
        return {}, text, f"模型回复解析失败：{exc}"


def plan_result(resp: dict[str, Any], output_mode: str, node_dir: Path, *,
                prompt: str, images: list[tuple[str, Path]]) -> NodeResult:
    decision, raw_text, error = _reply(resp)
    policy_code = decision.get("policy_code") or ""
    if not isinstance(policy_code, str):
        policy_code, error = "", "回复中的 policy_code 必须是文本"
    action = str(decision.get("action") or ("run_code" if policy_code else "")).strip()
    if not error and output_mode == "policy_code" and action in ("", "run_code") and not policy_code.strip():
        error = "模型未返回可编译的 policy_code"
    (node_dir / "vlm_decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")
    return NodeResult(
        outputs={
            "action": action,
            "policy_code": policy_code,
            "summary": str(decision.get("summary") or decision.get("reason") or decision.get("task_stage") or ""),
            "reflection": str(decision.get("reflection") or decision.get("diagnosis") or ""),
            "lesson_learned": str(decision.get("lesson_learned") or ""),
            "reasoning": str(resp.get("reasoning") or "")[:2000],
            "decision": decision,
            "model_used": str(resp.get("model") or "未记录"),
            "raw_reply": raw_text,
            "prompt": prompt,
            "reply_error": error,
        },
        logs=[error or f"模型 {resp.get('model') or 'default'} 规划完成，action={action}, code_len={len(policy_code)}"],
        preview_images=[{"label": label, "path": str(path)} for label, path in images],
    )


def _exec_vlm_judge(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    criteria = str(cfg.get("criteria") or "判断任务是否已成功完成").strip()
    images: list[tuple[str, Path]] = []
    for lbl, key in (("执行前视角", "before_image"), ("执行后视角", "after_image")):
        raw = str(cfg.get(key) or "").strip()
        if raw:
            p = _resolve_path(raw, ctx.root)
            if p.is_file():
                images.append((lbl, p))

    if ctx.services.get("offline_replay"):
        return judge_result(ctx.services["saved_reply"], criteria=criteria, images=images)

    sys_prompt = (
        "你是具身机器人任务视觉验收裁判。只根据给定前后实拍图与验收标准给出客观结论。"
        "必须严格输出单个 JSON 对象：{\"passed\": true/false, \"confidence\": 0.0-1.0, "
        "\"reason\": \"简明中文依据\", \"next_suggestion\": \"若未通过给出下一轮具体修正建议\"}"
    )
    user_text = f"验收标准：{criteria}\n当前任务：{ctx.sys_vars.get('task_prompt', '')}"

    vlm_fn = ctx.services.get("vlm_fn")
    if callable(vlm_fn):
        resp = vlm_fn(node_type="vlm_judge", cfg=cfg, payload={"criteria": criteria}, images=images)
    else:
        resp = _call_chat_multimodal(
            system_prompt=sys_prompt,
            user_text=user_text,
            image_paths=images,
            profile_id=str(cfg.get("profile_id") or ""),
            model_override=str(cfg.get("model_override") or ""),
            reasoning_effort=str(cfg.get("reasoning_effort") or "low"),
        )

    return judge_result(resp, criteria=criteria, images=images)


def judge_result(resp: dict[str, Any], *, criteria: str, images: list[tuple[str, Path]]) -> NodeResult:
    parsed, raw_text, error = _reply(resp)
    passed = parsed.get("passed")
    if not error and not isinstance(passed, bool):
        error = "裁判回复缺少布尔值 passed"
    conf = _as_float(parsed.get("confidence"), float("nan"))
    if not error and "confidence" in parsed and not 0 <= conf <= 1:
        error = "裁判置信度应在 0 与 1 之间"
    reason = str(parsed.get("reason") or error)
    return NodeResult(
        outputs={
            "passed": passed if not error else False,
            "confidence": round(conf, 3) if 0 <= conf <= 1 else None,
            "reason": reason,
            "next_suggestion": str(parsed.get("next_suggestion") or error),
            "model_used": str(resp.get("model") or "未记录"),
            "raw_reply": raw_text,
            "prompt": criteria,
            "reply_error": error,
        },
        logs=[error or f"视觉验收 passed={passed}，{reason[:80]}"],
        preview_images=[{"label": label, "path": str(path)} for label, path in images],
    )


def _exec_code_compile(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    from pipeline.aspire.handeye_calibration import HandCalibrationParams
    from pipeline.aspire.real_code_policy import PolicySafetyError, compile_scene_policy, render_code_policy_preview

    policy_code = str(cfg.get("policy_code") or "").strip()
    if not policy_code:
        # 回复缺失也保留当时的标定，便于离线补写策略并与失败步骤对照。
        if ctx.services.get("camera_cal_path") and Path(ctx.services["camera_cal_path"]).is_file():
            _snapshot_camera(ctx, node_dir)
        if ctx.services.get("hand_cal_path"):
            HandCalibrationParams.load(Path(ctx.services["hand_cal_path"])).save(node_dir / "hand_cal.json")
        return NodeResult(
            outputs={
                "compile_ok": False,
                "program_path": "",
                "step_count": 0,
                "arms_used": [],
                "max_ik_err_mm": 0.0,
                "logs": [],
                "error": "policy_code 为空",
            },
            logs=["编译跳过：policy_code 为空"],
        )

    raw_rgb = _resolve_path(cfg.get("raw_rgb"), ctx.root)
    depth_npy = _resolve_path(cfg.get("depth_npy"), ctx.root)
    intr, t_c2b, cam_meta = load_camera_calibration_full(_snapshot_camera(ctx, node_dir))
    depth_scale = float(cam_meta.get("depth_scale", 1.0))
    cal_table_z = float(cam_meta.get("table_z_base_m") or 0.1347)
    table_z = _as_float(cfg.get("table_z"), cal_table_z)
    trusted_ref = cam_meta.get("trusted_table_z_m")
    if trusted_ref is None and -0.25 <= cal_table_z <= 0.35:
        trusted_ref = cal_table_z
    table_floor_z = (float(trusted_ref) - 0.015) if (trusted_ref is not None and -0.25 <= float(trusted_ref) <= 0.35) else None

    depth_m = np.load(depth_npy).astype(np.float64) / 1000.0
    hand_cal = HandCalibrationParams.load(Path(ctx.services["hand_cal_path"]))
    hand_cal.save(node_dir / "hand_cal.json")
    mesh_store = MeshAssetStore(ctx.services["mesh_store_dir"])
    kin = ctx.services["get_kin"]()

    scene_dict = {
        "table_z": round(table_z, 5),
        "grasp_z_above_table_m": round(float(hand_cal.grasp_z_above_table_m), 5),
        "surface_ray_offset_m": round(float(hand_cal.surface_ray_offset_m), 5),
        "arm_preference": ctx.sys_vars.get("arm_preference", "auto"),
        "meshes": _mesh_summary(ctx),
    }

    (node_dir / "scene.json").write_text(json.dumps(scene_dict, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        program = compile_scene_policy(
            policy_code, kin, scene_dict,
            offline=bool(ctx.services.get("offline_replay")),
            raw_rgb_path=raw_rgb,
            depth_m=depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            table_z_m=table_z,
            hand_cal=hand_cal,
            table_floor_z_m=table_floor_z,
            mesh_store=mesh_store,
        )
    except PolicySafetyError as exc:
        return NodeResult(
            outputs={
                "compile_ok": False,
                "program_path": "",
                "step_count": 0,
                "arms_used": [],
                "max_ik_err_mm": 0.0,
                "logs": [],
                "error": str(exc),
            },
            logs=[f"沙盒编译退回：{exc}"],
        )

    preview = render_code_policy_preview(
        raw_rgb, node_dir / "waypoints.jpg", intr=intr, t_c2b=t_c2b,
        waypoints_3d=program["waypoints_3d"], task_stage="", arms_used=program["arms_used"],
    )
    prog_path = node_dir / "action_program.json"
    prog_path.write_text(json.dumps(program, ensure_ascii=False, indent=2), encoding="utf-8")
    return NodeResult(
        outputs={
            "compile_ok": True,
            "program_path": str(prog_path),
            "step_count": len(program.get("steps") or []),
            "arms_used": program.get("arms_used") or [],
            "max_ik_err_mm": program.get("max_ik_err_mm", 0.0),
            "min_wrist_above_table_cm": round(program["wrist_above_table_m"] * 100, 2),
            "waypoints_3d": program.get("waypoints_3d") or [],
            "logs": program.get("policy_logs") or [],
            "error": "",
        },
        preview_images=[{"label": "MuJoCo 航点预演", "path": str(preview)}],
        logs=[f"沙盒编译通过：{len(program.get('steps') or [])} 步，max_ik_err={program.get('max_ik_err_mm')}mm"],
    )


def _exec_human_gate(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    title = str(cfg.get("prompt_title") or "等待人工确认").strip()
    summary = str(cfg.get("summary_text") or "").strip()
    preview_raw = str(cfg.get("preview_image") or "").strip()
    previews: list[dict[str, str]] = []
    if preview_raw:
        p = _resolve_path(preview_raw, ctx.root)
        if p.is_file():
            previews.append({"label": "审批预览图", "path": str(p)})

    decision, guidance = ctx.wait_for_human_gate(
        node_id=ctx.current_node_id,
        title=title,
        summary=summary,
        preview_images=previews,
    )
    approved = decision == "approve"
    return NodeResult(
        outputs={
            "approved": approved,
            "decision": decision,
            "human_guidance": guidance,
        },
        branch="approve" if approved else "reject",
        logs=[f"人工闸门裁决：{decision}" + (f"（引导：{guidance}）" if guidance else "")],
        preview_images=previews,
    )


def _exec_robot_execute(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    dry_run = _as_bool(cfg.get("dry_run"), True) or _as_bool(ctx.sys_vars.get("dry_run"), True)
    prog_raw = str(cfg.get("program_path") or "").strip()
    if not prog_raw:
        raise ValueError("robot_execute 缺少动作程序路径 program_path")
    prog_path = _resolve_path(prog_raw, ctx.root)
    if not prog_path.is_file():
        raise FileNotFoundError(f"动作程序文件不存在：{prog_path}")
    program = json.loads(prog_path.read_text(encoding="utf-8"))

    if dry_run:
        return NodeResult(
            outputs={
                "exec_ok": True,
                "dry_run": True,
                "step_count": len(program.get("steps") or []),
                "summary_grid_path": "",
                "wrist_grasp_path": "",
                "final_head_path": "",
                "hand_events": [],
                "message": "仅预演模式（dry_run=true）：已验证动作程序，跳过真机下发。",
            },
            logs=[f"预演完成（未驱动真机）：动作程序共 {len(program.get('steps') or [])} 步"],
        )

    backend = ctx.services.get("backend")
    if backend is None:
        raise RuntimeError("未配置真机后端连接，无法下发动作程序")
    res = backend.execute_plan(program, node_dir / "execution")
    previews: list[dict[str, str]] = []
    if res.get("summary_grid_path"):
        previews.append({"label": "真机执行总览网格", "path": str(res["summary_grid_path"])})
    if res.get("wrist_grasp_path"):
        previews.append({"label": "抓取腕部特写", "path": str(res["wrist_grasp_path"])})
    return NodeResult(
        outputs={
            "exec_ok": bool(res.get("ok", True)),
            "dry_run": False,
            "summary_grid_path": str(res.get("summary_grid_path") or ""),
            "wrist_grasp_path": str(res.get("wrist_grasp_path") or ""),
            "final_head_path": str(res.get("final_head_path") or ""),
            "hand_events": res.get("hand_events") or [],
        },
        logs=["真机动作程序执行完毕"],
        preview_images=previews,
    )


def _exec_recalibrate(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    dry_run = _as_bool(cfg.get("dry_run"), True) or _as_bool(ctx.sys_vars.get("dry_run"), True)
    if dry_run:
        return NodeResult(
            outputs={"cal_ok": True, "dry_run": True, "table_z_m": ctx.sys_vars.get("table_z"), "message": "仅预演模式：跳过真机标定"},
            logs=["预演模式跳过自动重标定"],
        )
    fn = ctx.services.get("recalibrate_fn")
    if not callable(fn):
        raise RuntimeError("当前运行时未挂载真机自动标定服务")
    res = fn(node_dir)
    return NodeResult(
        outputs={
            "cal_ok": bool(res.get("ok", True)),
            "dry_run": False,
            "table_z_m": res.get("table_z_m"),
            "message": str(res.get("message") or "标定完成"),
        },
        logs=[str(res.get("message") or "已完成自动重标定")],
    )


def _exec_memory_reflect(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    mode = str(cfg.get("mode") or "read").strip().lower()
    store = ReflectionMemoryStore(Path(ctx.services["memory_path"]))
    if mode == "write":
        lesson = str(cfg.get("lesson") or "").strip()
        if not lesson:
            return NodeResult(outputs={"memories": [], "count": 0, "saved_id": ""}, logs=["写入经验为空，已跳过"])
        item = store.add_lesson(lesson, source="model_reflection", status="candidate")
        saved_id = item.get("id", "") if isinstance(item, dict) else ""
        return NodeResult(
            outputs={"memories": [item] if item else [], "count": 1 if item else 0, "saved_id": saved_id},
            logs=[f"已写入候选反思记忆：{lesson[:60]}" if item else f"经验已存在或过短，未重复写入：{lesson[:60]}"],
        )
    limit = max(1, min(30, _as_int(cfg.get("limit"), 12)))
    mems = store.recent_for_prompt(limit=limit)
    return NodeResult(
        outputs={"memories": mems, "count": len(mems), "saved_id": ""},
        logs=[f"读取本机持久化经验 {len(mems)} 条"],
    )


def _exec_if_else(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    left_val = cfg.get("left_expr")
    op = str(cfg.get("operator") or "truthy")
    right_val = cfg.get("right_value")
    matched = evaluate_condition(left_val, op, right_val)
    return NodeResult(
        outputs={
            "matched": matched,
            "left_value": left_val,
            "operator": op,
            "right_value": right_val,
        },
        branch="true" if matched else "false",
        logs=[f"条件判断：{left_val!r} {op} {right_val!r} → {'true' if matched else 'false'}"],
    )


def _exec_loop_control(ctx: Any, cfg: dict[str, Any], node_dir: Path) -> NodeResult:
    nid = ctx.current_node_id
    max_iter = max(1, min(20, _as_int(cfg.get("max_iterations"), 3)))
    cur_iter = ctx.loop_counts.get(nid, 0) + 1
    ctx.loop_counts[nid] = cur_iter

    stop_raw = cfg.get("stop_expr")
    stop_op = str(cfg.get("stop_operator") or "eq")
    stop_val = cfg.get("stop_value")

    stop_hit = False
    reason = f"第 {cur_iter}/{max_iter} 次迭代"
    if stop_raw not in (None, ""):
        if evaluate_condition(stop_raw, stop_op, stop_val):
            stop_hit = True
            reason = f"满足提前结束条件（{stop_raw!r} {stop_op} {stop_val!r}）"

    should_continue = (not stop_hit) and (cur_iter < max_iter)
    if not should_continue and not stop_hit:
        reason = f"已达最大循环次数 {max_iter}"

    return NodeResult(
        outputs={
            "iteration": cur_iter,
            "max_iterations": max_iter,
            "should_continue": should_continue,
            "exhausted": not should_continue and not stop_hit,
            "reason": reason,
        },
        branch="continue" if should_continue else "done",
        logs=[f"闭环控制：{reason} → {'continue' if should_continue else 'done'}"],
    )


NODE_EXECUTORS: dict[str, Callable[[Any, dict[str, Any], Path], NodeResult]] = {
    "start": _exec_start,
    "capture_rgbd": _exec_capture_rgbd,
    "sam2_segment": _exec_sam2_segment,
    "mesh_icp": _exec_mesh_icp,
    "vlm_plan": _exec_vlm_plan,
    "vlm_judge": _exec_vlm_judge,
    "code_compile": _exec_code_compile,
    "human_gate": _exec_human_gate,
    "robot_execute": _exec_robot_execute,
    "recalibrate": _exec_recalibrate,
    "memory_reflect": _exec_memory_reflect,
    "if_else": _exec_if_else,
    "loop_control": _exec_loop_control,
}


def execute_node(node: dict[str, Any], ctx: Any, node_dir: Path) -> NodeResult:
    ntype = str(node.get("type") or "")
    fn = NODE_EXECUTORS.get(ntype)
    if fn is None:
        raise ValueError(f"不支持的节点类型：{ntype}")
    raw_cfg = node.get("config") or {}
    resolved_cfg = raw_cfg if getattr(ctx, "services", {}).get("offline_replay") else resolve_template(
        raw_cfg, sys_vars=ctx.sys_vars, node_outputs=ctx.node_outputs
    )
    node_dir.mkdir(parents=True, exist_ok=True)
    try:
        return fn(ctx, resolved_cfg, node_dir)
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"缺少可选依赖 {exc.name}，请按 README 的「ASPIRE 可选依赖」安装") from exc
