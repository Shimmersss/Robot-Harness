"""只读取来源运行，按当时的步骤重建上下文。重算仅创建新的离线记录。"""

from __future__ import annotations

from difflib import unified_diff
import json
import math
from pathlib import Path
from typing import Any, Callable

from pipeline.workflow.diagnostics import diagnose
from pipeline.workflow.engine import test_single_node
from pipeline.workflow.schema import resolve_template
from pipeline.workflow.store import WorkflowStore, new_id


# 只选择可在本机重算的步骤。对其他步骤仅展示历史证据。
FIELDS = {
    "vlm_plan": ("task_prompt", "raw_reply"),
    "vlm_judge": ("criteria", "raw_reply"),
    "code_compile": ("policy_code", "table_z"),
    "capture_rgbd": ("estimate_table_z",),
    "if_else": ("left_expr", "operator", "right_value"),
    "loop_control": ("max_iterations", "stop_expr", "stop_operator", "stop_value"),
    "start": ("task_prompt", "arm_preference"),
}
SUMMARY = (
    "prompt", "action", "summary", "reply_error", "compile_ok", "step_count", "max_ik_err_mm", "arms_used",
    "min_wrist_above_table_cm", "table_z", "passed", "confidence", "reason", "next_suggestion",
    "matched", "iteration", "should_continue", "task_prompt", "arm_preference", "error",
)


def _source(path: Path, base: Path) -> bool:
    return path.resolve().is_relative_to(base.resolve()) and path.is_file()


def _step_context(trace: dict, number: int) -> tuple[dict, dict, dict]:
    """按访问次序回放，不能把后续轮次产生的输出拿回第一轮。"""
    previous = dict(trace.get("seed_outputs") or {})
    counts = {k: v["iteration"] for k, v in previous.items() if isinstance(v.get("iteration"), int)}
    for step in trace["steps"]:
        if step["step"] == number:
            return step, previous, counts
        previous[step["node_id"]] = step.get("outputs") or {}
        if step["node_type"] == "loop_control":
            counts[step["node_id"]] = previous[step["node_id"]].get("iteration", 0)
    raise ValueError("所选步骤不存在")


def _summary(step: dict[str, Any]) -> dict[str, Any]:
    values = dict(step.get("outputs") or {})
    if step.get("error"):
        values["error"] = step["error"]
    return {k: values[k] for k in SUMMARY if k in values and values[k] != ""}


def replay(store: WorkflowStore, body: dict[str, Any], get_kin: Callable[[], Any]) -> dict[str, Any]:
    rid = str(body.get("run_id") or "").strip()
    trace = store.load_run_trace(rid)
    number = body.get("step")
    if type(number) is not int or number < 1:
        raise ValueError("请选择有效的步骤编号")
    step, previous, counts = _step_context(trace, number)
    nid, kind = step["node_id"], step["node_type"]
    folder = store.runs_dir / rid
    base = store.runs_dir.parent
    artifact = folder / (step.get("artifact_dir") or f"{number:02d}_{nid}_v{step.get('visit', 1)}")
    workflow_path = folder / "workflow.json"
    warnings, missing = [], []
    if _source(workflow_path, folder):
        workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    else:
        workflow = {"name": trace.get("workflow_name") or "历史回放", "nodes": [], "edges": []}
        warnings.append("未保存工作流快照，仅使用步骤记录")
    sys_vars = dict(step.get("sys_before") or {})
    if not sys_vars:
        sys_vars = dict(workflow.get("defaults") or {})
        for item in trace["steps"][:number - 1]:
            values = item.get("outputs") or {}
            if item["node_type"] in ("start", "capture_rgbd"):
                sys_vars.update({k: values[k] for k in ("task_prompt", "arm_preference", "table_z") if k in values})
        warnings.append("旧记录没有步骤前的系统变量，已按历史步骤还原可用值")
    sys_vars["dry_run"] = True
    node = next((n for n in workflow["nodes"] if n["id"] == nid), None)
    if node is not None and node.get("type") != kind:
        raise ValueError("步骤类型与工作流快照不一致，无法恢复上下文")
    if node is None:
        node = {"id": nid, "type": kind, "title": step.get("title", nid), "config": {}}
        workflow["nodes"].append(node)
    outputs = step.get("outputs") or {}
    cfg = dict(step["inputs"]) if "inputs" in step else resolve_template(
        node.get("config") or {}, sys_vars=sys_vars, node_outputs=previous,
    )
    services: dict[str, Any] = {"offline_replay": True, "get_kin": get_kin, "saved_meshes": []}
    edits = body.get("edits", {})
    keys = FIELDS.get(kind, ())
    if not isinstance(edits, dict) or any(key not in keys for key in edits):
        raise ValueError("当前节点不支持修改这些字段")
    if kind in ("vlm_plan", "vlm_judge"):
        raw = outputs.get("raw_reply")
        if raw is None:
            warnings.append("原始回复缺失。可粘贴原文再解析，已有决策仅用于对照。")
            raw = ""
        cfg["raw_reply"] = raw
        for key in ("image_path", "extra_image_path", "before_image", "after_image"):
            if cfg.get(key) and not _source(Path(cfg[key]), base):
                warnings.append(f"缺少历史图片 {key}")
                cfg[key] = ""
    if kind in ("capture_rgbd", "code_compile"):
        cam = artifact / "camera_cal.json"
        if not _source(cam, folder):
            missing.append("该步骤的相机标定快照")
        services["camera_cal_path"] = cam
        if kind == "capture_rgbd":
            cfg.update(source_mode="replay_dir", replay_dir=str(artifact), check_head_drift=False)
            rgb, depth = artifact / "head_rgb.jpg", artifact / "head_depth.npy"
            warnings.append("仅复算已存画面和桌高，不重新测量头部漂移")
        else:
            rgb, depth = (Path(str(cfg.get(key) or "")) for key in ("raw_rgb", "depth_npy"))
            hand = artifact / "hand_cal.json"
            if not _source(hand, folder):
                missing.append("该步骤的手部标定快照")
            services["hand_cal_path"] = hand
            scene = artifact / "scene.json"
            if _source(scene, folder):
                services["saved_meshes"] = json.loads(scene.read_text(encoding="utf-8")).get("meshes") or []
            else:
                warnings.append("原场景的网格资产概要缺失")
        if not _source(rgb, base):
            missing.append("原始 RGB 图")
        if not _source(depth, base):
            missing.append("原始深度图")
    if kind not in FIELDS:
        warnings.append("此类节点仅展示原始记录，不重放动作、审批、标定或外部服务。")
    fields = {key: cfg.get(key, True if key == "estimate_table_z" else "") for key in keys}
    comparison = {
        "source": {"run_id": rid, "step": number, "node_id": nid, "node_type": kind},
        "before": _summary(step), "fields": fields,
        "images": step.get("preview_images") or [],
        "warnings": warnings, "missing": missing, "can_replay": bool(keys) and not missing,
        "diagnostics": diagnose(trace["steps"][:number]),
    }
    if body.get("preview") is not True:
        return comparison
    if not comparison["can_replay"]:
        raise ValueError("无法重算。缺少 " + "、".join(missing) if missing else "该节点只支持只读查看")
    changes = [k for k in fields if k in edits and fields[k] != edits[k]]
    text_diff = {}
    for key in changes:
        before_text, after_text = str(fields[key]), str(edits[key])
        text_diff[key] = "\n".join(unified_diff(
            before_text[:16000].splitlines(), after_text[:16000].splitlines(),
            fromfile="原步骤", tofile="新预演", lineterm="",
        ))
        if max(len(before_text), len(after_text)) > 16000:
            warnings.append("长文本差异仅展示前 16,000 字符")
    cfg.update(edits)
    if kind in ("vlm_plan", "vlm_judge"):
        raw = cfg.pop("raw_reply")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("请输入要解析的原始模型回复")
        services["saved_reply"] = {"text": raw, "model": "离线解析"}
    if kind == "code_compile":
        if cfg.get("table_z") not in (None, "") and not math.isfinite(float(cfg["table_z"])):
            raise ValueError("桌高应为有限数值")
    node["config"] = cfg
    target = store.runs_dir / new_id("wfreplay")
    services["mesh_store_dir"] = target / "meshes"
    result = test_single_node(
        workflow, node_id=nid, root=store.root, services=services, run_dir=target,
        seed_outputs=previous, initial_sys_vars=sys_vars, parent=comparison["source"],
        mode="replay", loop_counts=counts,
    )
    after = _summary(result)
    before = comparison["before"]
    comparison.update(
        after=after,
        changes=[k for k in SUMMARY if before.get(k) != after.get(k)],
        edited=changes, text_diff=text_diff,
        run_id=result["run_id"], ok=result["ok"], error=result["error"],
        preview_images=result["preview_images"], diagnostics=result["trace"]["diagnostics"],
        outputs=result["outputs"],
    )
    return comparison
