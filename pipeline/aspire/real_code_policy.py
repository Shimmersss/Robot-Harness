"""L2 真机 Code-as-Policies 全自主反思进化引擎与持久化反思记忆库。

核心范式：
- **100% 放权大模型自主反思与写/改 Python 策略代码**：
  多模态大模型（如 DeepSeek-V4.1-Flash 或用户在 Web 中配置的任意 OpenAI 兼容多模态模型）直接查看：
  1) 当前带 0-1000 网格的转正头部实拍图；
  2) 上一轮自己编写的 Python 策略代码、轨迹 3D 航点预览图、6 格过程全景图与腕部抓取特写；
  3) 每一步 `/dexhand/state` 手指阻滞反馈、自动滑脱诊断及本机持久化反思记忆库（`reflection_memory.json`）；
  由模型自己完成根因复盘、提炼长期经验教训，并编写/改写完整的 `def run_policy(robot, scene):` Python 代码。
- **底层 0.2 秒 MuJoCo 沙盒编译与不可绕过物理硬护栏**：
  模型写出的代码先在受限 AST 沙盒内通过 `GuardedPolicyCompiler` 试跑编译：
  - 实时校验直腕 5-DoF（`j6 = j7 = 0`）IK 可达性、腕部离桌余量（>= 3.6 cm）、右臂靠墙安全（max|y| <= 0.368 m）与工作区边界；
  - 若任何一步不安全或报错，当场把精确中文物理诊断打回给模型，在同轮内最多自动反思改代码 3 次（零真机耗时、零碰撞风险），
    全部通过后才编译为标准 `action_program` 下发真机执行，且自动保证结束时安全回垂并恢复 `arm_ctrl_mode = 1`。
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Callable

import mujoco
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import least_squares

from pipeline.aspire.handeye_calibration import (
    CalibrationRejectedError,
    DEFAULT_CAMERA_CAL_PATH,
    DEFAULT_HAND_CAL_PATH,
    HandCalibrationParams,
    build_bimanual_calibration_plan,
    save_live_table_z,
    solve_bimanual_calibration_from_dir,
)
from pipeline.aspire.kuavo_real_aspire import (
    KuavoKinematicsSolver,
    REAL_HAND_CUBE_PINCH,
    REAL_HAND_OPEN,
    REAL_HAND_PRE_OPPOSE,
    SAFE_TRANSIT_QPOS,
)
from pipeline.aspire.memory_store import (
    DEFAULT_MEMORY_PATH,
    MAX_MEMORY_ITEMS,
    ReflectionMemoryStore,
)
from pipeline.aspire.mesh_objects import (
    DEFAULT_MESH_STORE_DIR,
    MeshAssetStore,
    locate_mesh_in_rgbd,
    segment_3d_with_sam,
)
from pipeline.aspire.real_agent_loop import (
    RealRobotBackend,
    UserStoppedError,
    _load_ui_font,
    call_multimodal_deepseek,
    check_head_pose_drift,
    consume_guidance_queue,
    deproject_pixel_to_base,
    diagnose_hand_grasp_feedback,
    estimate_live_table_z,
    perceive_table_scene,
    refine_container_place_3d,
    refine_pick_object_3d,
    render_grid_overlay_image,
)
from pipeline.aspire.real_perception import load_camera_calibration_full
from pipeline.aspire.live_stream import LiveStreamWriter
from pipeline.aspire.prompt_store import resolve_system_prompt

MAX_PROGRAM_STEPS = 120

_FORBIDDEN_NAMES = {
    "__import__",
    "open",
    "exec",
    "eval",
    "compile",
    "input",
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "breakpoint",
    "exit",
    "quit",
    "help",
}

_SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
}

CODE_AS_POLICIES_SYSTEM_PROMPT = """你是 Kuavo 4 Pro 真机人形机器人的 **L2 Code-as-Policies 全自主多模态反思进化智能体**。
你不仅负责诊断场景，更负责**自己反思所有问题、总结可复用的本机物理经验，并直接编写或改写 `def run_policy(robot, scene):` Python 策略代码**来完成用户的任意桌面任务（如抓任意颜色/形状物体入盒、双臂叠衣服、推拨整理、多步协同等）。

你会收到：
1. 当前**带 0–1000 归一化坐标网格的转正头部实拍图**（u∈[0,1000] 左→右，v∈[0,1000] 远→近）；
2. 上一轮自己写的代码、上一轮多步 3D 航点轨迹预览图、上一轮 6 格过程图与腕部抓取特写（若有）；
3. 上一轮每步的 `/dexhand/state` 手指阻滞诊断（如 `SLIPPED_OR_EMPTY` 表示空捏或滑脱），以及**本机持久化反思记忆库**（你过去沉淀的真实物理教训）。

你可以自由编写 `def run_policy(robot, scene):`（禁止 import/文件/系统调用，可直接使用 `math`、`np`、`robot`、`scene`）：

`scene` 字典包含：
- `scene["table_z"]`：**当帧头部深度图实时测得的主工作台面绝对高度**（米，`base_link` 坐标系；`scene["table_z_meta"]` 给出相对标定的漂移毫米数；请以 `locate_mesh` / `segment_3d` / `deproject` 返回的 `base_link` 绝对坐标与日志中的 `高于桌面 +Δz` 为准，切勿把绝对高度误当作相对 `table_z` 的增量二次叠加）
- `scene["grasp_z_above_table_m"]`、`scene["surface_ray_offset_m"]`：当前已生效（含本轮 `calibration_patch` 修订后）的标准抓取离桌高度与视线面心补偿（米）
- `scene["meshes"]`：本机已导入的物体 3D Mesh 资产列表（含 `id`、`name`、`size_xyz_m`、`grasp_local_xyz`；若目标在列表中强烈建议优先调用 `robot.locate_mesh`）
- `scene["optional_box_xy"]`、`scene["optional_box_rim_z"]`：可选的纸盒参考（若场景无纸盒勿强用）
- `scene["arm_preference"]`：用户手臂偏好（`"auto"` / `"left"` / `"right"`）

`robot` 提供的带物理安全护栏的真机控制 API：
1. **`xyz = robot.locate_mesh(mesh_id, u_1000, v_1000, box_1000=None)`（已知 3D Mesh 刚体物体首选！）**
   - 自动调用本机 SAM2（`sam2.1-hiera-base-plus`）切出像素级物体掩码（若 SAM 离线自动回退局部深度掩码），把掩码深度反投影到 3D 点云，再用 `mesh_id` 对应的 3D Mesh 可见表面做桌面 SE(2) ICP 精配准，彻底消除单视角视线偏置与相邻物体黏连！
   - 直接返回精确抓取点 `[x, y, z]`（单位米），并把详细位姿写入 `robot.last_mesh_pose`（含 `center_xyz`、`yaw_deg`、`fit_rmse_mm`、`used_sam`）。
2. **`xyz = robot.segment_3d(u_1000, v_1000, box_1000=None, z_above_table_m=0.020)`（无 Mesh 物体/衣物等任意目标推荐！）**
   - 调用本机 SAM2 分割目标像素掩码并返回干净 3D 抓取中心 `[x, y, z]`（SAM 离线时自动回退 `deproject(..., snap_object=True)`）。
3. `xyz = robot.deproject(u_1000, v_1000, z_above_table_m=None, snap_object=False, snap_container=False)`
   - 把头图 `[u_1000, v_1000]` 反投影为 `base_link` 3D `[x, y, z]`（单位米）；省略 `z_above_table_m` 时自动采用当前手部标定 `grasp_z_above_table_m`（含本轮 `calibration_patch` 即刻修订值）。
   - **强烈建议**：抓刚性/泡棉立体物体时传 `snap_object=True`（颜色无关 3D 高度连通域精吸附，自动把粗像素点校准到物体几何正中心！）；
   - **强烈建议**：投向敞口纸盒/容器时传 `snap_container=True`（自动按容器四壁上沿取 3D 中心，绝不会穿透盒口读到后壁！同时自动把容器上沿高度写进 `robot.last_container_rim_z`，直接用 `rim_z = robot.last_container_rim_z or (table_z + 0.14)` 读取，不要用 `getattr`）。
   - 若上一轮实拍发现仍存在微小偏差，你可以直接在返回的三维坐标上加减微调，例如：`pick[0] += 0.015; pick[1] -= 0.010`！
4. `robot.raise_arm(arm)`：`arm` 为 `"left"` 或 `"right"`，执行零侧展纯前后安全举臂（`move_to` 也会自动调用）。
5. `robot.move_to(arm, xyz, tag="", speed_rad_s=0.16, snap_camera=False)`：
   - 移动指定手臂的三指对捏中心到 `xyz = [x, y, z]`（自动走直腕 `j6=j7=0` 掌心朝下 IK 与防撞护栏）。
   - 关键位置（如抓取前、抓取瞬间、抬升后、松手后）可设 `snap_camera=True` 采集头部与腕部实拍用于下一轮自检！
   - 可达工作区参考：右臂 `x∈[0.34, 0.59], y∈[-0.36, 0.02]`；左臂 `x∈[0.34, 0.59], y∈[-0.02, 0.36]`。右侧靠墙，目标在右侧（`y < -0.05`）务必用 `"right"`，在左侧（`y > 0.05`）务必用 `"left"`！
6. `robot.set_hand(arm, fingers_6, duration_s=0.8, tag="", snap_camera=False)`：
   - 6 维强脑手逐指控制 `[拇指弯曲, 拇指对掌CMC, 食指, 中指, 无名指, 小指]`，范围 `0..100`（0=全张，100=全闭）。
   - **本机真机铁律**：下降到物体上方和下探过程中**必须保持全张 `[0,0,0,0,0,0]`**；手臂停稳后再分两步先对掌 `[0,100,0,0,0,0]`（0.5 s）→ 闭合捏紧（刚性/泡棉块用 `[100,100,100,100,100,100]`，布料衣角用 `[92,100,95,95,60,60]`，抚平用 `[0,0,0,0,0,0]`）。
7. `robot.wait(seconds)`：停顿 `0.1..3.0` 秒。
8. `robot.lower_arm(arm)`：按安全逆序放回自然垂臂（未显式调用时系统也会自动补全安全回垂）。
9. `robot.log(text)`：记录中文步骤说明。

反思与记忆库自修订准则（严格遵循 ASPIRE 技能演化机制）：
- `reflection_memory` 中每条经验都带 `id`、`topic`、`status`（`verified` = 已实机验证 / `candidate` = 待验证假设）和 `readonly_for_model`（`true` 为人工铁律，不可删改）。
- **切勿盲信 `candidate` 假设**：每轮看到最新实拍与执行结果后，请主动对照你参考过的旧记忆并通过 `memory_ops` 维护记忆库（**原地覆盖，不要堆砌互相矛盾的补丁**）：
  - 若某条旧记忆被本轮实拍证实有效：`{"op": "grade", "id": "...", "verdict": "useful", "reason": "..."}`（可将其从 `candidate` 晋升为 `verified`）；
  - 若某条旧记忆被实拍证伪（`wrong`）：`{"op": "grade", "id": "...", "verdict": "wrong", "reason": "...", "updated_lesson": "修正后版本（留空则直接删除）"}`；
  - 若某条旧记忆有误导性（`misleading`）：`{"op": "grade", "id": "...", "verdict": "misleading", "reason": "...", "updated_trigger": "收窄后的触发条件", "updated_lesson": "更精准表述"}`；
  - 也可直接用 `{"op": "update", "id": "...", "lesson": "...", "reason": "..."}` 原地修订，或 `{"op": "delete", "id": "...", "reason": "..."}` 删除过时/错误条目，或 `{"op": "add", "topic": "localize|grasp|transport|manipulation", "trigger": "...", "lesson": "...", "code_snippet": "..."}` 新增一条 `candidate` 候选经验。
- 如果上一轮失败或滑脱（`SLIPPED_OR_EMPTY`），先认真对照「上一轮多步 3D 航点预览图 + 腕部特写 + 手指阻滞」找出**根本原因**，写入 `root_cause`，并在新的 `policy_code` 中**实质性地改进策略**！注意：头部 52° 俯拍存在高度透视错觉（手悬空在物体上方 3 cm 时在俯视图里也会“盖住”物体），务必核对**腕部特写里指尖与桌面/物体顶面的垂直间隙**以及 `policy_logs` 里的 `top_z`/`height`，先确认下探高度足够深再调横向偏移！
- 若输入 JSON 中存在 **`human_guidance_for_next_thought`**（现场操作员在上一轮执行期间实时补充的引导提示），请将其作为**最高优先级现场引导**直接融入本轮反思与策略代码修改（仍须遵守物理安全护栏）！
- 如果本轮在沙盒编译校验时被物理护栏退回，根据 `compile_retry_feedback` 中的精确报错信息直接修改 `policy_code` 直到通过！
- **自标定能力（两层）**：
  1. `calibration_patch`（手部捏合中心 `pinch_delta_local_m`、视线面心补偿 `surface_ray_offset_m`、抓取离桌高度 `grasp_z_above_table_m`，可选 `"arm": "left"|"right"|"both"`）：**会在本轮沙盒编译 `policy_code` 之前即刻生效**（且真机模式持久化），适合修正 1–4 cm 级固定手部/深度偏置；
  2. `"action": "run_bimanual_calibration"`：当你从实拍与 3D 预览中判断**头部相机外参发生全局系统性漂移**（如机器人重启挪位、头部俯仰角变化、多点 3D 投影整体偏斜或桌面高度漂移过大，单靠手部微调无法解决）时，可直接输出 `"action": "run_bimanual_calibration"`（无需输出 `policy_code`）。系统会自动在真机执行 6 点直腕高空双臂手眼联合标定、刷新 `head_camera_to_base_calibrated.json` 并把 6 格骨架叠加验证图交给你下一轮审核后继续完成任务（单次运行最多自动标定 1 次，小偏差勿滥用）。
- 只有在**亲眼从最新头部实拍确认用户任务已完全达成**时，才输出 `"action": "done"`！

请严格按以下**双代码块格式**回复（将反思决策 JSON 与 Python 策略代码分开，避免引号转义出错）：

```json
{
  "task_stage": "当前阶段简述，例如：第1步 抓取黄色方块入盒 / 折叠左袖",
  "reflection": "结合最新实拍与上一轮证据的简洁中文反思分析",
  "root_cause": "若上一轮失败/未达标，写明根因；首轮或已成功留空",
  "lesson_learned": "若未在 memory_ops 中写入新经验，可在此写一句话候选经验；否则留空",
  "memory_ops": [
    {"op": "grade", "id": "mem_xxx", "verdict": "useful|misleading|wrong", "reason": "依据实拍说明", "updated_lesson": ""}
  ],
  "action": "run_code",
  "calibration_patch": {
    "arm": null,
    "pinch_delta_local_m": [0.0, 0.0, 0.0],
    "surface_ray_offset_m": null,
    "grasp_z_above_table_m": null,
    "reason": ""
  },
  "stop_reason": ""
}
```

```python
def run_policy(robot, scene):
    ...
```
注意：`action` 可选 `"run_code"` / `"run_bimanual_calibration"` / `"done"`；当 `action` 为 `"done"` 或 `"run_bimanual_calibration"` 时无需输出 python 代码块。"""


_JSON_BLOCK_RE = re.compile(r"```json[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)
_PY_BLOCK_RE = re.compile(r"```(?:python|py)[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)


def parse_l2_model_reply(reply: str) -> dict[str, Any]:
    """解析 L2 双代码块回复（```json``` + ```python```），同时兼容单 JSON 中内嵌 policy_code。"""
    text = (reply or "").strip()
    py_match = _PY_BLOCK_RE.search(text)
    py_code = py_match.group(1).strip() if py_match else ""

    jm = _JSON_BLOCK_RE.search(text)
    json_str = jm.group(1).strip() if jm else text
    if not jm:
        # 去掉 python 代码块后再截取最外层 JSON
        cleaned = _PY_BLOCK_RE.sub("", text).strip()
        s_idx, e_idx = cleaned.find("{"), cleaned.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            json_str = cleaned[s_idx : e_idx + 1]
    obj = json.loads(json_str)
    if not isinstance(obj, dict):
        raise ValueError("模型未返回 JSON 决策对象")
    if py_code and not obj.get("policy_code"):
        obj["policy_code"] = py_code
    return obj


def call_l2_multimodal_model(
    payload: dict[str, Any],
    images: list[tuple[str, Path]],
    *,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    reply = call_multimodal_deepseek(
        payload,
        images,
        system_prompt=resolve_system_prompt("l2", CODE_AS_POLICIES_SYSTEM_PROMPT)[0],
        timeout_s=240,
        max_tokens=32768,
        raw_text=True,
        reasoning_effort="profile",
        stream=True,
        max_continuations=4,
        on_progress=on_progress,
        stop_check=stop_check,
    )
    return parse_l2_model_reply(str(reply))


def _compact_round_for_prompt(rec: dict[str, Any]) -> dict[str, Any]:
    """裁剪写入大模型提示词的上一轮历史，去掉重复代码与冗长逐段遥测，保留全部高价值诊断证据。"""
    ps = rec.get("plan_summary") or {}
    compact: dict[str, Any] = {
        "round": rec.get("round"),
        "task_stage": rec.get("task_stage", ""),
        "diagnosis": rec.get("diagnosis", ""),
        "root_cause": rec.get("root_cause", ""),
        "lesson_learned": rec.get("lesson_learned", ""),
        "action": rec.get("action", ""),
        "guard_check": rec.get("guard_check"),
        "plan_rejected": rec.get("plan_rejected"),
        "policy_code": rec.get("policy_code", ""),
        "plan_summary": {
            "arms_used": ps.get("arms_used"),
            "step_count": ps.get("step_count"),
            "max_ik_err_mm": ps.get("max_ik_err_mm"),
            "waypoints_3d": ps.get("waypoints_3d"),
            "policy_logs": ps.get("policy_logs"),
        } if ps else None,
        "grasp_feedback_diagnosis": rec.get("grasp_feedback_diagnosis"),
        "applied_calibration_patch": rec.get("applied_calibration_patch"),
        "new_camera_calibration": rec.get("new_camera_calibration"),
    }
    return {k: v for k, v in compact.items() if v not in (None, "", [])}


def _infer_patch_arm(patch: dict[str, Any], *, policy_code: str, arm_preference: str) -> str:
    raw_arm = str(patch.get("arm") or "").strip().lower()
    if raw_arm in ("left", "right", "both"):
        return raw_arm
    if arm_preference in ("left", "right"):
        return arm_preference
    has_l = bool(re.search(r"""['"]left['"]""", policy_code or ""))
    has_r = bool(re.search(r"""['"]right['"]""", policy_code or ""))
    if has_l and not has_r:
        return "left"
    if has_r and not has_l:
        return "right"
    if has_l and has_r:
        return "both"
    return "right"


def _apply_l2_calibration_patch(
    base_hand_cal: HandCalibrationParams,
    patch: Any,
    *,
    policy_code: str,
    arm_preference: str,
) -> tuple[HandCalibrationParams, dict[str, Any] | None]:
    """基于本轮开始前的 hand_cal 副本应用带硬限幅的 calibration_patch（编译前即刻生效，不重复叠加）。"""
    cand = base_hand_cal.clone()
    if not isinstance(patch, dict):
        return cand, None
    delta_local = patch.get("pinch_delta_local_m")
    has_delta = (
        isinstance(delta_local, (list, tuple))
        and len(delta_local) == 3
        and all(isinstance(x, (int, float)) and math.isfinite(float(x)) for x in delta_local)
        and any(abs(float(x)) > 1e-5 for x in delta_local)
    )
    ray_off = patch.get("surface_ray_offset_m")
    grasp_z = patch.get("grasp_z_above_table_m")
    if not (has_delta or ray_off is not None or grasp_z is not None):
        return cand, None

    patch_arm = _infer_patch_arm(patch, policy_code=policy_code, arm_preference=arm_preference)
    reason = str(patch.get("reason") or "").strip()[:240]
    if patch_arm == "both" and has_delta:
        dx, dy, dz = (float(delta_local[0]), float(delta_local[1]), float(delta_local[2]))
        res_l = cand.apply_guarded_patch(
            "left",
            pinch_delta_local_m=[dx, dy, dz],
            surface_ray_offset_m=ray_off,
            grasp_z_above_table_m=grasp_z,
            reason=reason,
        )
        res_r = cand.apply_guarded_patch(
            "right",
            pinch_delta_local_m=[dx, -dy, dz],
            reason=reason,
        )
        applied = {
            "arm": "both",
            "reason": reason,
            "left_pinch_local_after": res_l.get("pinch_local_after"),
            "right_pinch_local_after": res_r.get("pinch_local_after"),
        }
        if "surface_ray_offset_m" in res_l:
            applied["surface_ray_offset_m"] = res_l["surface_ray_offset_m"]
        if "grasp_z_above_table_m" in res_l:
            applied["grasp_z_above_table_m"] = res_l["grasp_z_above_table_m"]
        return cand, applied

    target_arm = "left" if patch_arm == "left" else "right"
    applied = cand.apply_guarded_patch(
        target_arm,
        pinch_delta_local_m=[float(x) for x in delta_local] if has_delta else None,
        surface_ray_offset_m=ray_off,
        grasp_z_above_table_m=grasp_z,
        reason=reason,
    )
    return cand, applied


class PolicySafetyError(RuntimeError):
    """策略代码触发物理安全护栏或沙盒约束时抛出的结构化错误（直接喂回大模型反思修正）。"""


def validate_policy_ast(code: str) -> ast.Module:
    """静态 AST 安全审查：禁止 import、魔法属性与危险内建调用，确认存在 run_policy。"""
    if not isinstance(code, str) or not code.strip():
        raise PolicySafetyError("policy_code 为空，请编写 def run_policy(robot, scene):")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise PolicySafetyError(f"Python 语法错误（第 {exc.lineno} 行）：{exc.msg}") from None

    has_run_policy = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise PolicySafetyError("安全沙盒禁止 import 语句（已内置 math 和 np 可直接使用）")
        if isinstance(node, ast.FunctionDef) and node.name == "run_policy":
            has_run_policy = True
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            raise PolicySafetyError(f"安全沙盒禁止使用标识符：{node.id}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise PolicySafetyError(f"安全沙盒禁止访问双下划线属性：{node.attr}")
    if not has_run_policy:
        raise PolicySafetyError("策略代码必须定义 `def run_policy(robot, scene):` 函数")
    return tree


class GuardedPolicyCompiler:
    """受限沙盒里的 `robot` 代理：将模型代码实时编译为经 MuJoCo 校验的安全真机动作程序。"""

    def __init__(
        self,
        kin: KuavoKinematicsSolver,
        *,
        raw_rgb_path: Path,
        depth_m: np.ndarray,
        intr: Any,
        t_c2b: np.ndarray,
        depth_scale: float,
        table_z_m: float,
        hand_cal: HandCalibrationParams,
        table_floor_z_m: float | None = None,
        mesh_store: MeshAssetStore | None = None,
        sam_base_url: str | None = None,
    ) -> None:
        self.kin = kin
        self.raw_rgb_path = Path(raw_rgb_path)
        self.depth_m = depth_m
        self.intr = intr
        self.t_c2b = t_c2b
        self.depth_scale = float(depth_scale)
        self.table_z_m = float(table_z_m)
        # 独立于当帧深度噪声的机身坐标系绝对桌面底线（防止相机把桌面算低导致撞桌）
        if table_floor_z_m is not None and 0.02 <= float(table_floor_z_m) <= 0.25:
            self.guard_table_z_m = max(self.table_z_m, float(table_floor_z_m))
        else:
            self.guard_table_z_m = self.table_z_m
        self.hand_cal = hand_cal
        self.mesh_store = mesh_store or MeshAssetStore()
        self.sam_base_url = sam_base_url
        self.last_mesh_pose: dict[str, Any] | None = None

        mujoco.mj_resetData(kin.model, kin.data)
        mujoco.mj_forward(kin.model, kin.data)
        self._base_z = float(kin.data.body("base_link").xpos[2])
        self._wrist_ids = {
            "left": kin.model.body("zarm_l7_link").id,
            "right": kin.model.body("zarm_r7_link").id,
        }
        self._arm_body_ids = {
            "left": [
                i for i in range(kin.model.nbody)
                if "zarm_l" in (mujoco.mj_id2name(kin.model, mujoco.mjtObj.mjOBJ_BODY, i) or "")
            ],
            "right": [
                i for i in range(kin.model.nbody)
                if "zarm_r" in (mujoco.mj_id2name(kin.model, mujoco.mjtObj.mjOBJ_BODY, i) or "")
            ],
        }

        self._raised: dict[str, bool] = {"left": False, "right": False}
        self._cur_q: dict[str, np.ndarray] = {
            "left": np.zeros(7, dtype=np.float64),
            "right": np.zeros(7, dtype=np.float64),
        }
        self.steps: list[dict[str, Any]] = []
        self.waypoints_3d: list[dict[str, Any]] = []
        self.logs: list[str] = []
        self.max_ik_err_mm: float = 0.0
        self.right_max_abs_y_m: float = 0.0
        self.min_wrist_above_table_m: float = 9.0
        self.last_container_rim_z: float | None = None
        self.arms_used: set[str] = set()

    def _check_arm(self, arm: str) -> str:
        a = str(arm or "").strip().lower()
        if a not in ("left", "right"):
            raise PolicySafetyError(f"无效手臂参数 {arm!r}，只能是 'left' 或 'right'")
        return a

    def _check_step_budget(self) -> None:
        if len(self.steps) >= MAX_PROGRAM_STEPS:
            raise PolicySafetyError(f"单轮动作步骤数超过安全上限（{MAX_PROGRAM_STEPS} 步），请简化策略或拆分到多轮执行")

    def _fk(self, arm: str, q7: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
        qids = self.kin.arm_qpos[arm]
        pinch_local = self.hand_cal.pinch_local_for(arm)
        mujoco.mj_resetData(self.kin.model, self.kin.data)
        self.kin.data.qpos[qids] = q7
        mujoco.mj_forward(self.kin.model, self.kin.data)
        w = self.kin.data.xpos[self._wrist_ids[arm]].copy() - np.array([0.0, 0.0, self._base_z])
        r_mat = self.kin.data.xmat[self._wrist_ids[arm]].reshape(3, 3).copy()
        pinch = w + r_mat @ pinch_local
        curl_nz = float(-r_mat[2, 1]) if arm == "left" else float(r_mat[2, 1])
        max_y = max(abs(float(self.kin.data.xpos[bi][1])) for bi in self._arm_body_ids[arm])
        return pinch, w, r_mat, curl_nz, max_y

    def _solve_ik(self, arm: str, tgt: np.ndarray, *, palm_pitch_deg: float = -6.0) -> tuple[np.ndarray, np.ndarray, float, float]:
        limits = self.kin.arm_limits[arm]
        # 2026-12-16 真机 2 点探针实证：当 |j5| > 1.05 rad（如 -1.44 rad）时 Kuavo 4 Pro 真实手腕发生约 20–25° 物理偏摆（实拍手指偏离 FK 达 55 px / ~8 cm），
        # 而 |j5| ∈ [0.25, 1.00] 区间内 L4-L5-L7-指尖与实拍吻合至 < 3 mm；故硬限制 |j5| <= 1.00 rad，并放宽左肩外展 j2<=0.72 与肘伸直 j4<=-0.05。
        if arm == "left":
            lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.00]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.72, 0.60, -0.05, -0.25]))
            seeds = [
                self._cur_q["left"],
                np.array([-0.55, 0.35, -0.65, -1.15, -0.78, 0.0, 0.0]),
                np.array([-0.95, 0.20, -0.55, -0.25, -0.88, 0.0, 0.0]),
                np.array([-1.35, 0.10, -1.25, -1.10, -0.35, 0.0, 0.0]),
            ]
        else:
            lo = np.maximum(limits[0, :5], np.array([-2.2, -0.24, -0.60, -2.5, 0.25]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.05, 1.00]))
            seeds = [
                self._cur_q["right"],
                np.array([-0.35, -0.22, 0.22, -1.48, 0.85, 0.0, 0.0]),
                np.array([-0.95, -0.20, 0.55, -0.25, 0.88, 0.0, 0.0]),
                np.array([-1.35, -0.15, 1.35, -1.22, 0.35, 0.0, 0.0]),
            ]

        want_down = float(np.clip(math.sin(math.radians(palm_pitch_deg)), -0.35, 0.0))
        best: tuple[float, np.ndarray, np.ndarray, float, float] | None = None
        for seed in seeds:
            q0 = np.clip(seed[:5], lo + 1e-3, hi - 1e-3)

            def _res(q5: np.ndarray) -> np.ndarray:
                q7 = np.array([*q5, 0.0, 0.0], dtype=np.float64)
                pinch, _, r_mat, curl_nz, my = self._fk(arm, q7)
                fing_z = float(-r_mat[2, 2])
                up_pen = max(0.0, fing_z) * 20.0
                wall_pen = max(0.0, my - 0.352) * 140.0 if arm == "right" else 0.0
                return np.concatenate(
                    [
                        (pinch - tgt) * 220.0,
                        np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - want_down) * 1.8, up_pen, wall_pen]),
                        (q5 - q0) * 0.03,
                    ]
                )

            sol = least_squares(_res, q0, bounds=(lo, hi), max_nfev=160)
            q7 = np.array([*sol.x, 0.0, 0.0], dtype=np.float64)
            pinch, w, _, _, my = self._fk(arm, q7)
            err = float(np.linalg.norm(pinch - tgt))
            score = err + (max(0.0, my - 0.365) * 2.0 if arm == "right" else 0.0)
            if best is None or score < best[0]:
                best = (score, q7, pinch, err, float(w[2]))
            if err < 0.004 and (arm != "right" or my <= 0.362):
                break
        assert best is not None
        _, q7, pinch, err, wz = best
        return q7, pinch, err, wz

    def _validate_segment(self, arm: str, q0: np.ndarray, q1: np.ndarray, *, tag: str, check_table: bool = True) -> None:
        _, w0, _, _, _ = self._fk(arm, q0)
        _, w1, _, _, _ = self._fk(arm, q1)
        horiz_sweep_m = float(math.hypot(float(w1[0]) - float(w0[0]), float(w1[1]) - float(w0[1])))
        for alpha in np.linspace(0.0, 1.0, 15):
            qa = (1.0 - alpha) * q0 + alpha * q1
            _, w, _, _, my = self._fk(arm, qa)
            if arm == "right":
                self.right_max_abs_y_m = max(self.right_max_abs_y_m, my)
                if my > 0.368:
                    raise PolicySafetyError(
                        f"右臂运动到 {tag or '目标'} 时轨迹靠墙越界（max|y|={my:.3f} m > 0.368 m）。"
                        "请将目标 y 保持在 >= -0.34 m 或略微内收。"
                    )
            if check_table and float(w[0]) > 0.28:
                clearance = float(w[2]) - self.guard_table_z_m
                self.min_wrist_above_table_m = min(self.min_wrist_above_table_m, clearance)
                if clearance < 0.002:
                    raise PolicySafetyError(
                        f"{arm}臂运动到 {tag or '目标'} 途中腕部触及桌面（离安全桌底 {clearance * 100:.1f} cm < 0.2 cm），请适当抬高目标 z。"
                    )
                if horiz_sweep_m > 0.08 and clearance < 0.022:
                    raise PolicySafetyError(
                        f"{arm}臂横向移动({horiz_sweep_m * 100:.0f} cm)到 {tag or '目标'} 途中腕部过低（离安全桌底 {clearance * 100:.1f} cm < 2.2 cm）。"
                        "请先抬高 z 再做横向移动！"
                    )

    # --- 暴露给大模型 Python 策略的 API ---
    def log(self, msg: str) -> None:
        self.logs.append(str(msg)[:240])

    def locate_mesh(
        self,
        mesh_id: str,
        u_1000: float,
        v_1000: float,
        box_1000: list[float] | tuple[float, float, float, float] | None = None,
    ) -> list[float]:
        """用本机 SAM2 分割 + 已导入 3D Mesh 桌面 ICP 配准，返回精确抓取点 [x, y, z]。"""
        try:
            res = locate_mesh_in_rgbd(
                str(mesh_id),
                self.raw_rgb_path,
                self.depth_m,
                u_1000=float(u_1000),
                v_1000=float(v_1000),
                box_1000=[float(v) for v in box_1000] if box_1000 is not None else None,
                intr=self.intr,
                t_c2b=self.t_c2b,
                depth_scale=self.depth_scale,
                table_z_m=self.table_z_m,
                mesh_store=self.mesh_store,
                sam_base_url=self.sam_base_url,
            )
        except Exception as exc:
            raise PolicySafetyError(f"locate_mesh({mesh_id!r}) 定位失败：{exc}") from None
        self.last_mesh_pose = res
        src_tag = "SAM2" if res.get("used_sam") else "本地深度回退"
        gxyz = res["grasp_xyz"]
        sup_z = res.get("support_z_m")
        abv_tbl = float(res.get("above_table_m") or 0.0)
        elev_note = f", support_z={float(sup_z):.4f}m(高出桌面+{abv_tbl:.3f}m)" if (sup_z is not None and abv_tbl > 0.015) else ""
        self.log(
            f"Mesh配准[{res['mesh_id']}] ({src_tag}): grasp_base={[round(float(x), 4) for x in gxyz]} "
            f"(高于桌面 +{float(gxyz[2]) - self.table_z_m:.3f}m, table_z={self.table_z_m:.4f}m{elev_note}, "
            f"yaw={res['yaw_deg']}°, rmse={res['fit_rmse_mm']}mm, inlier={res['inlier_ratio']})"
        )
        return [float(v) for v in gxyz]

    def segment_3d(
        self,
        u_1000: float,
        v_1000: float,
        box_1000: list[float] | tuple[float, float, float, float] | None = None,
        z_above_table_m: float = 0.020,
    ) -> list[float]:
        """调用本机 SAM2 分割任意目标并返回 3D 点云中心（SAM 不可用时自动回退 snap_object）。"""
        z_abv = float(np.clip(float(z_above_table_m), 0.012, 0.45))
        try:
            seg = segment_3d_with_sam(
                self.raw_rgb_path,
                self.depth_m,
                u_1000=float(u_1000),
                v_1000=float(v_1000),
                box_1000=[float(v) for v in box_1000] if box_1000 is not None else None,
                intr=self.intr,
                t_c2b=self.t_c2b,
                depth_scale=self.depth_scale,
                table_z_m=self.table_z_m,
                sam_base_url=self.sam_base_url,
            )
            med = seg["cloud_median_xyz"]
            ray_xy = np.array(med[:2], dtype=np.float64) - self.t_c2b[:2, 3]
            rn = float(np.linalg.norm(ray_xy))
            off_xy = (ray_xy / rn) * 0.012 if rn > 1e-6 else np.zeros(2)
            out = [float(med[0] + off_xy[0]), float(med[1] + off_xy[1]), float(self.table_z_m + z_abv)]
            self.log(
                f"SAM2分割3D中心: {[round(x, 4) for x in out]} (高于桌面 +{z_abv:.3f}m, table_z={self.table_z_m:.4f}m, "
                f"score={seg.get('sam_score')}, area={seg.get('sam_area_px')}px, {seg.get('sam_latency_ms')}ms)"
            )
            return out
        except Exception as exc:
            self.log(f"SAM2分割回退本地snap_object: {exc}")
            return self.deproject(u_1000, v_1000, z_above_table_m=z_abv, snap_object=True)

    def deproject(
        self,
        u_1000: float,
        v_1000: float,
        z_above_table_m: float | None = None,
        *,
        snap_object: bool = False,
        snap_container: bool = False,
    ) -> list[float]:
        u_f, v_f = float(u_1000), float(v_1000)
        z_raw = self.hand_cal.grasp_z_above_table_m if z_above_table_m is None else float(z_above_table_m)
        z_abv = float(np.clip(z_raw, 0.012, 0.45))

        if snap_object:
            p_ref, meta = refine_pick_object_3d(
                u_f,
                v_f,
                self.depth_m,
                intr=self.intr,
                t_c2b=self.t_c2b,
                depth_scale=self.depth_scale,
                table_z_m=self.table_z_m,
                surface_ray_offset_m=self.hand_cal.surface_ray_offset_m,
                target_z_above_table_m=z_abv,
            )
            if p_ref is not None:
                top_z = meta.get("top_z_m")
                obj_h = meta.get("object_height_m")
                rel_desc = ""
                if top_z is not None and obj_h is not None:
                    above_tbl = float(top_z) - self.table_z_m
                    bot_z = float(top_z) - float(obj_h)
                    rel_desc = (
                        f", top_z_base={float(top_z):.3f}m(高于桌面table_z +{above_tbl:.3f}m), "
                        f"bottom_z_base={bot_z:.3f}m, height={float(obj_h):.3f}m"
                    )
                self.log(
                    f"3D精吸附物体中心: {[round(float(x), 4) for x in p_ref]} "
                    f"(area={meta.get('area_px')}px{rel_desc})"
                )
                return [float(x) for x in p_ref]

        if snap_container:
            p_box, rim_z, cmeta = refine_container_place_3d(
                u_f,
                v_f,
                self.raw_rgb_path,
                self.depth_m,
                intr=self.intr,
                t_c2b=self.t_c2b,
                depth_scale=self.depth_scale,
                table_z_m=self.table_z_m,
            )
            if p_box is not None and rim_z is not None:
                self.last_container_rim_z = float(rim_z)
                safe_x = min(float(p_box[0]), 0.585)
                out_z = max(float(self.table_z_m + z_abv), float(rim_z + 0.11))
                res = [safe_x, float(p_box[1]), out_z]
                self.log(f"3D精吸附容器中心: {[round(x, 4) for x in res]} (rim_z={rim_z:.3f}m, pts={cmeta.get('rim_pts')})")
                return res

        p, _ = deproject_pixel_to_base(
            u_f,
            v_f,
            self.depth_m,
            intr=self.intr,
            t_c2b=self.t_c2b,
            depth_scale=self.depth_scale,
            table_z_m=self.table_z_m,
            surface_ray_offset_m=self.hand_cal.surface_ray_offset_m if z_abv <= 0.05 else 0.0,
            target_z_above_table_m=z_abv,
        )
        return [float(x) for x in p]

    def raise_arm(self, arm: str) -> None:
        a = self._check_arm(arm)
        if self._raised[a]:
            return
        self.arms_used.add(a)
        tr = SAFE_TRANSIT_QPOS[a]
        for name in ("tuck_back", "lift_behind", "reach_high"):
            self._check_step_budget()
            q_tgt = np.asarray(tr[name], dtype=np.float64)
            self._validate_segment(a, self._cur_q[a], q_tgt, tag=f"{a}:{name}", check_table=(name == "reach_high"))
            self._cur_q[a] = q_tgt
            self.steps.append({
                "type": "move",
                "arm": a,
                "q": [round(float(v), 5) for v in q_tgt],
                "speed_rad_s": 0.16,
                "tag": name,
                "snap_camera": False,
            })
        self._raised[a] = True

    def lower_arm(self, arm: str) -> None:
        a = self._check_arm(arm)
        if not self._raised[a]:
            return
        tr = SAFE_TRANSIT_QPOS[a]
        seq = [("reach_high_ret", tr["reach_high"]), ("lift_behind_ret", tr["lift_behind"]), ("tuck_back_ret", tr["tuck_back"]), ("rest", [0.0] * 7)]
        for name, q_raw in seq:
            self._check_step_budget()
            q_tgt = np.asarray(q_raw, dtype=np.float64)
            self._validate_segment(a, self._cur_q[a], q_tgt, tag=f"{a}:{name}", check_table=(name == "reach_high_ret"))
            self._cur_q[a] = q_tgt
            self.steps.append({
                "type": "move",
                "arm": a,
                "q": [round(float(v), 5) for v in q_tgt],
                "speed_rad_s": 0.16,
                "tag": name,
                "snap_camera": False,
            })
        self._raised[a] = False

    def move_to(
        self,
        arm: str,
        xyz: Any,
        *,
        tag: str = "",
        palm_pitch_deg: float = -6.0,
        speed_rad_s: float = 0.16,
        snap_camera: bool = False,
    ) -> list[float]:
        a = self._check_arm(arm)
        if not self._raised[a]:
            self.raise_arm(a)
        self._check_step_budget()

        pt = np.asarray(xyz, dtype=np.float64).reshape(-1)
        if pt.size != 3 or not np.all(np.isfinite(pt)):
            raise PolicySafetyError(f"move_to({tag}) 坐标无效：{xyz}")
        x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
        if not (0.22 <= x <= 0.72 and -0.44 <= y <= 0.44):
            raise PolicySafetyError(
                f"move_to({tag}) 目标 [{x:.3f}, {y:.3f}, {z:.3f}] 超出安全桌面范围 x∈[0.22,0.72], y∈[-0.44,0.44]"
            )
        if z < self.guard_table_z_m + 0.005 or z > self.table_z_m + 0.55:
            raise PolicySafetyError(
                f"move_to({tag}) 目标高度 z={z:.3f} 超出安全范围 [{self.guard_table_z_m + 0.005:.3f}, {self.table_z_m + 0.55:.3f}]"
            )
        if a == "right" and y > 0.06:
            raise PolicySafetyError(f"右臂不应跨过胸前够左侧 y={y:.3f} m，请改用左臂 'left'")
        if a == "left" and y < -0.06:
            raise PolicySafetyError(f"左臂不应跨过胸前够右侧 y={y:.3f} m，请改用右臂 'right'")

        q7, achieved, err, wz = self._solve_ik(a, pt, palm_pitch_deg=float(palm_pitch_deg))
        if err > 0.028:
            raise PolicySafetyError(
                f"move_to({a}, {tag}) 目标 {[round(x,3), round(y,3), round(z,3)]} 超出{a}臂精确可达域（IK误差 {err*1000:.1f} mm > 28 mm，"
                f"实际仅能到达 {[round(float(v),3) for v in achieved]}）。"
                f"建议将 x 保持在 [0.34, 0.58]，{'y∈[-0.35, 0.02]' if a == 'right' else 'y∈[-0.02, 0.37]'}。"
            )
        if z < self.table_z_m + 0.06 and (float(achieved[2]) - z) > 0.012:
            raise PolicySafetyError(
                f"move_to({a}, {tag}) 抓取低位 Z 未压实：目标 z={z:.4f} m，但 IK 实际仅压到 z={float(achieved[2]):.4f} m（偏高 {(float(achieved[2])-z)*1000:.1f} mm > 12 mm）。"
                f"说明该位置 (x={x:.3f}, y={y:.3f}) 偏远；请微调 x/y 略收近或降低目标 z 5–8 mm 重试。"
            )
        if wz < self.guard_table_z_m + 0.002:
            raise PolicySafetyError(
                f"move_to({a}, {tag}) 腕部离安全桌底余量不足（wrist_z={wz:.3f} < {self.guard_table_z_m + 0.002:.3f}），请适当抬高目标 z"
            )
        self._validate_segment(a, self._cur_q[a], q7, tag=tag or f"{a}_move", check_table=True)

        self._cur_q[a] = q7
        self.max_ik_err_mm = max(self.max_ik_err_mm, err * 1000.0)
        spd = float(np.clip(float(speed_rad_s), 0.08, 0.22))
        clean_tag = str(tag or f"step_{len(self.waypoints_3d) + 1}")[:40]
        self.steps.append({
            "type": "move",
            "arm": a,
            "q": [round(float(v), 5) for v in q7],
            "speed_rad_s": round(spd, 3),
            "tag": clean_tag,
            "snap_camera": bool(snap_camera),
        })
        self.waypoints_3d.append({
            "idx": len(self.waypoints_3d) + 1,
            "arm": a,
            "tag": clean_tag,
            "xyz": [round(float(v), 4) for v in achieved],
            "ik_err_mm": round(err * 1000.0, 2),
        })
        return [float(v) for v in achieved]

    def set_hand(
        self,
        arm: str,
        fingers_6: Any,
        *,
        duration_s: float = 0.8,
        tag: str = "",
        snap_camera: bool = False,
    ) -> None:
        a = self._check_arm(arm)
        self._check_step_budget()
        if not isinstance(fingers_6, (list, tuple)) or len(fingers_6) != 6:
            raise PolicySafetyError("set_hand 必须传入长度为 6 的手指开合列表 [0..100]*6")
        cmd = [int(max(0, min(100, round(float(v))))) for v in fingers_6]
        dur = float(np.clip(float(duration_s), 0.2, 2.5))
        self.steps.append({
            "type": "hand",
            "arm": a,
            "fingers": cmd,
            "duration_s": round(dur, 2),
            "tag": str(tag or f"{a}_hand")[:40],
            "snap_camera": bool(snap_camera),
        })

    def wait(self, seconds: float) -> None:
        self._check_step_budget()
        dur = float(np.clip(float(seconds), 0.1, 3.0))
        self.steps.append({"type": "wait", "duration_s": round(dur, 2), "tag": "wait"})

    def finalize_safe_return(self) -> dict[str, Any]:
        """自动兜底：确保任何已举起的手臂在程序结束前张开手并安全回垂，并为漏写 snap_camera 的关键移动自动补拍。"""
        transit_tags = {"tuck_back", "lift_behind", "reach_high", "reach_high_ret", "lift_behind_ret", "tuck_back_ret", "rest"}
        work_moves = [st for st in self.steps if st.get("type") == "move" and st.get("tag") not in transit_tags]
        if work_moves and sum(1 for st in work_moves if st.get("snap_camera")) < 3:
            # 即使大模型漏写 snap_camera=True，也自动给最多 5 个均匀分布的关键移动步补拍，保证 6-9 格全景图完整
            if len(work_moves) <= 5:
                for st in work_moves:
                    st["snap_camera"] = True
            else:
                for k in range(5):
                    idx = round(k * (len(work_moves) - 1) / 4)
                    work_moves[idx]["snap_camera"] = True
        for a in ("left", "right"):
            if self._raised[a]:
                self.set_hand(a, list(REAL_HAND_OPEN), duration_s=0.6, tag=f"auto_open_{a}")
                self.lower_arm(a)
        if not self.waypoints_3d:
            raise PolicySafetyError("策略代码没有产生任何有效机械臂移动（未调用 robot.move_to）")
        return {
            "program_type": "action_program_v1",
            "arms_used": sorted(self.arms_used),
            "arm": sorted(self.arms_used)[0] if len(self.arms_used) == 1 else "both",
            "primitive": "code_as_policies",
            "step_count": len(self.steps),
            "max_ik_err_mm": round(self.max_ik_err_mm, 2),
            "max_abs_y_m": round(self.right_max_abs_y_m, 4),
            "wrist_above_table_m": round(self.min_wrist_above_table_m, 4) if self.min_wrist_above_table_m < 8.0 else 0.15,
            "waypoints_3d": self.waypoints_3d,
            "policy_logs": self.logs[:30],
            "steps": self.steps,
        }


def compile_policy_code(
    code: str,
    compiler: GuardedPolicyCompiler,
    scene_ctx: dict[str, Any],
) -> dict[str, Any]:
    """在受限 AST 沙盒中编译并校验大模型编写的 Python 策略代码，返回安全真机 action_program。"""
    tree = validate_policy_ast(code)
    compiled = compile(tree, "<aspire_policy>", "exec")
    ns: dict[str, Any] = {
        "__builtins__": dict(_SAFE_BUILTINS),
        "math": math,
        "np": np,
    }
    try:
        exec(compiled, ns, ns)
        fn = ns.get("run_policy")
        if not callable(fn):
            raise PolicySafetyError("run_policy 必须是可调用函数")
        fn(compiler, dict(scene_ctx))
        return compiler.finalize_safe_return()
    except PolicySafetyError:
        raise
    except Exception as exc:
        raise PolicySafetyError(f"策略代码运行异常（{type(exc).__name__}）：{exc}") from None


def render_code_policy_preview(
    raw_rgb_path: Path,
    out_path: Path,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    waypoints_3d: list[dict[str, Any]],
    task_stage: str,
    arms_used: list[str],
) -> Path:
    """将大模型策略编译出的全部 3D 航点按序号连线反投影绘制到转正头图上。"""
    t_b2c = np.linalg.inv(t_c2b)
    im = Image.open(raw_rgb_path).convert("RGB")
    w_img, h_img = im.size

    def _proj_up(pb: list[float]) -> tuple[float, float]:
        pc = t_b2c[:3, :3] @ np.asarray(pb, dtype=np.float64) + t_b2c[:3, 3]
        if pc[2] <= 0.05:
            return (w_img * 0.5, h_img * 0.5)
        u_raw = intr.fx * pc[0] / pc[2] + intr.cx
        v_raw = intr.fy * pc[1] / pc[2] + intr.cy
        return (w_img - 1.0 - u_raw, h_img - 1.0 - v_raw)

    im_up = im.rotate(180)
    draw = ImageDraw.Draw(im_up)
    font_sm = _load_ui_font(13)
    font_xs = _load_ui_font(11)

    pts_2d = [_proj_up(wp["xyz"]) for wp in waypoints_3d]
    for i in range(len(pts_2d) - 1):
        p1, p2 = pts_2d[i], pts_2d[i + 1]
        draw.line([p1, p2], fill=(255, 220, 45), width=3)
        vec = np.array([p2[0] - p1[0], p2[1] - p1[1]], dtype=np.float64)
        norm = float(np.linalg.norm(vec))
        if norm > 14.0:
            uvec = vec / norm
            perp = np.array([-uvec[1], uvec[0]])
            tip = np.array(p2)
            draw.polygon(
                [tuple(tip), tuple(tip - 10.0 * uvec + 5.0 * perp), tuple(tip - 10.0 * uvec - 5.0 * perp)],
                fill=(255, 220, 45),
            )

    n_wp = len(waypoints_3d)
    for i, (wp, (u, v)) in enumerate(zip(waypoints_3d, pts_2d)):
        col = (0, 240, 130) if i == 0 else ((0, 220, 255) if i == n_wp - 1 else (255, 175, 65))
        draw.ellipse([u - 9, v - 9, u + 9, v + 9], fill=(10, 18, 32), outline=col, width=3)
        draw.text((u - 4, v - 7), str(wp["idx"]), fill=col, font=font_xs)
        tag = f"{wp['idx']}:{wp['tag']}"[:14]
        bx = max(4, min(w_img - 125, int(u + 11)))
        by = max(30, min(h_img - 46, int(v - 9 + (i % 2) * 14 - 7)))
        draw.rectangle([bx, by, min(w_img - 2, bx + 120), by + 18], fill=(10, 18, 32))
        draw.text((bx + 3, by + 1), tag, fill=col, font=font_xs)

    draw.rectangle([0, 0, w_img, 28], fill=(10, 18, 32))
    arms_txt = "+".join(a.upper() for a in arms_used) if arms_used else "AUTO"
    draw.text((8, 6), f"L2 CODE-AS-POLICIES | ARMS={arms_txt} | {n_wp} WAYPOINTS", fill=(130, 245, 190), font=font_xs)
    if task_stage:
        draw.rectangle([0, h_img - 26, w_img, h_img], fill=(10, 18, 32))
        draw.text((8, h_img - 22), task_stage[:48], fill=(240, 244, 255), font=font_sm)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    im_up.save(out_path, quality=92)
    return out_path


def run_code_as_policies_loop(
    backend: RealRobotBackend,
    kin: KuavoKinematicsSolver,
    *,
    task_prompt: str,
    run_dir: Path,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
    hand_cal_path: Path = DEFAULT_HAND_CAL_PATH,
    memory_path: Path = DEFAULT_MEMORY_PATH,
    max_rounds: int = 3,
    arm_preference: str = "auto",
    dry_run: bool = False,
    model_fn: Callable[[dict[str, Any], list[tuple[str, Path]]], dict[str, Any]] | None = None,
    stop_check: Callable[[], bool] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    guidance_file: Path | None = None,
    mesh_store_dir: Path = DEFAULT_MESH_STORE_DIR,
    sam_base_url: str | None = None,
) -> dict[str, Any]:
    """L2 真机 Code-as-Policies 全自主多模态反思进化闭环。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    hand_cal = HandCalibrationParams.load(hand_cal_path)
    memory = ReflectionMemoryStore(memory_path)
    mesh_store = MeshAssetStore(mesh_store_dir)
    mesh_store.ensure_default_meshes()
    emit = on_event or (lambda _ev: None)
    history: list[dict[str, Any]] = []
    last_images: list[tuple[str, Path]] = []
    final_status = "dry_run_completed" if dry_run else "max_rounds_reached"
    max_r = 1 if dry_run else max(1, min(10, int(max_rounds)))
    live_state: dict[str, Any] = {"rnd": 0, "rec": None}
    guidance_cursor: dict[str, int] = {"lines": 0}
    bimanual_cal_count = 0
    stream_log = LiveStreamWriter(run_dir)
    save_gate: dict[str, float] = {"t": 0.0}

    def _save_summary(status_str: str, live_rec: dict[str, Any] | None = None) -> dict[str, Any]:
        rounds_all = list(history)
        if live_rec is not None:
            rounds_all.append(dict(live_rec))
        summary = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "engine_mode": "l2_code_as_policies",
            "task_prompt": task_prompt,
            "arm_preference": arm_preference,
            "dry_run": bool(dry_run),
            "status": status_str,
            "rounds_executed": len(rounds_all),
            "final_hand_calibration": hand_cal.to_dict(),
            "history": rounds_all,
        }
        target = run_dir / "run_summary.json"
        pending = run_dir / "run_summary.json.tmp"
        pending.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(target)
        return summary

    def _finalize_rec(r_obj: dict[str, Any]) -> None:
        for k in ("in_progress", "live_stage", "live_status_text", "live_reasoning_chars", "live_content_chars", "live_segment", "live_max_segments", "live_reasoning_tail"):
            r_obj.pop(k, None)

    def _fail_and_save(r_obj: dict[str, Any], exc: Exception) -> None:
        stage_before = str(r_obj.get("live_stage") or "")
        _finalize_rec(r_obj)
        r_obj["error"] = str(exc)
        if stage_before:
            r_obj["failed_stage"] = stage_before
        live_state["rec"] = None
        _save_summary("failed", r_obj)

    def _on_stream_progress(info: dict[str, Any]) -> None:
        rnd_now = int(live_state["rnd"])
        ev_type = info.get("event")
        seg = info.get("segment", 1)
        max_seg = info.get("max_segments", 5)
        r_ch = info.get("total_reasoning_chars", 0)
        c_ch = info.get("total_content_chars", 0)
        stream_log.append(rnd_now, str(info.get("reasoning_delta") or ""), str(info.get("content_delta") or ""))
        if ev_type == "continuing_reasoning":
            stream_log.marker(rnd_now, f"思维链达到单次上限，自动续想第 {seg}/{max_seg} 段")
        elif ev_type == "continuing_content":
            stream_log.marker(rnd_now, f"正文达到长度上限，自动续写第 {seg}/{max_seg} 段")
        now_t = time.monotonic()
        if ev_type not in ("continuing_reasoning", "continuing_content") and now_t - save_gate["t"] < 1.0:
            return
        save_gate["t"] = now_t
        if ev_type == "continuing_reasoning":
            msg = f"第 {rnd_now}/{max_r} 轮 [L2]：思维链达单次 32768 上限（已保留 {r_ch} 字思考），正在自动续想（第 {seg}/{max_seg} 段）…"
            emit({"stage": "thinking", "round": rnd_now, "message": msg})
        elif ev_type == "continuing_content":
            msg = f"第 {rnd_now}/{max_r} 轮 [L2]：代码/JSON 输出达长度上限（已收 {c_ch} 字），正在自动续写（第 {seg}/{max_seg} 段）…"
            emit({"stage": "thinking", "round": rnd_now, "message": msg})
        else:
            msg = f"第 {rnd_now}/{max_r} 轮 [L2]：流式深度思考中（第 {seg}/{max_seg} 段 · 思考 {r_ch} 字 / 正文 {c_ch} 字）…"
            emit({"stage": "thinking_stream", "round": rnd_now, "replace_last": True, "message": msg})
        lrec = live_state.get("rec")
        if isinstance(lrec, dict):
            lrec.update({
                "in_progress": True,
                "live_stage": "continuing" if ev_type in ("continuing_reasoning", "continuing_content") else "thinking",
                "live_status_text": msg,
                "live_reasoning_chars": r_ch,
                "live_content_chars": c_ch,
                "live_segment": seg,
                "live_max_segments": max_seg,
            })
            if info.get("reasoning_tail"):
                lrec["live_reasoning_tail"] = str(info["reasoning_tail"])[-1200:]
            _save_summary("running", lrec)

    llm_call = model_fn or (
        lambda payload, imgs: call_l2_multimodal_model(
            payload,
            imgs,
            on_progress=_on_stream_progress,
            stop_check=stop_check,
        )
    )

    for rnd in range(1, max_r + 1):
        live_state["rnd"] = rnd
        if stop_check and stop_check():
            final_status = "stopped_by_user"
            emit({"stage": "stopped", "round": rnd, "message": "已收到用户停止请求，安全结束轮次。"})
            break

        rdir = run_dir / f"round_{rnd:02d}"
        rdir.mkdir(parents=True, exist_ok=True)
        rec: dict[str, Any] = {
            "round": rnd,
            "engine_mode": "l2_code_as_policies",
            "in_progress": True,
            "live_stage": "capturing",
            "live_status_text": f"第 {rnd}/{max_r} 轮 [L2]：正在采集头部 RGB-D 与遥测…",
            "action": "in_progress",
        }
        live_state["rec"] = rec
        _save_summary("running", rec)
        emit({"stage": "capturing", "round": rnd, "message": f"第 {rnd}/{max_r} 轮 [L2]：正在采集头部 RGB-D 与遥测…"})

        try:
            raw_rgb, raw_depth, telemetry = backend.capture_scene(rdir)
        except Exception as exc:
            _fail_and_save(rec, exc)
            raise
        intr, t_c2b, cam_meta = load_camera_calibration_full(camera_cal_path)
        depth_scale = float(cam_meta.get("depth_scale", 1.0))
        cal_table_z = float(cam_meta["table_z_base_m"]) if cam_meta.get("table_z_base_m") is not None else 0.0884
        depth_m = np.load(raw_depth).astype(np.float64) / 1000.0
        table_z, live_tbl_meta = estimate_live_table_z(
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            calibrated_table_z_m=cal_table_z,
        )
        save_live_table_z(live_tbl_meta, camera_cal_path=camera_cal_path, source="l2_round")
        head_drift = check_head_pose_drift(telemetry, cam_meta)
        if head_drift.get("checked") and not head_drift.get("ok"):
            rec["head_pose_drift"] = head_drift
            emit({"stage": "warning", "round": rnd, "message": head_drift["message"]})
        # 机身坐标系绝对桌面安全底线（取已验收外参的 trusted_table_z_m 或合理范围内的 table_z_base_m 减 1.5 cm 容差）
        trusted_ref = cam_meta.get("trusted_table_z_m")
        if trusted_ref is None and 0.02 <= cal_table_z <= 0.25:
            trusted_ref = cal_table_z
        table_floor_z = (float(trusted_ref) - 0.015) if (trusted_ref is not None and 0.02 <= float(trusted_ref) <= 0.25) else None

        grid_img = render_grid_overlay_image(raw_rgb, rdir / "scene_grid.jpg")
        aux_scene = perceive_table_scene(
            raw_rgb,
            raw_depth,
            camera_cal_path=camera_cal_path,
            hand_cal=hand_cal,
            preview_out_path=rdir / "scene_aux.jpg",
        )
        scene_ctx = {
            "table_z": round(table_z, 5),
            "table_z_meta": live_tbl_meta,
            "head_pose_drift": head_drift,
            "grasp_z_above_table_m": round(float(hand_cal.grasp_z_above_table_m), 5),
            "surface_ray_offset_m": round(float(hand_cal.surface_ray_offset_m), 5),
            "optional_box_xy": aux_scene.box_ctr_xy,
            "optional_box_rim_z": round(aux_scene.box_rim_z_m, 5),
            "arm_preference": arm_preference,
            "meshes": mesh_store.summary_for_prompt(),
        }

        prompt_payload: dict[str, Any] = {
            "task_prompt": task_prompt,
            "round": rnd,
            "max_rounds": max_r,
            "dry_run": bool(dry_run),
            "scene_context": scene_ctx,
            "robot_telemetry": telemetry,
            "camera_calibration_meta": cam_meta,
            "hand_calibration": hand_cal.to_dict(),
            "reflection_memory": memory.recent_for_prompt(limit=12),
            "previous_rounds": [_compact_round_for_prompt(r) for r in history[-2:]],
        }
        imgs_for_llm: list[tuple[str, Path]] = [("当前带0-1000网格转正头部实拍图", grid_img), *last_images]

        compile_feedback: list[dict[str, Any]] = []
        decision: dict[str, Any] = {}
        action = "run_code"
        program_dict: dict[str, Any] | None = None
        policy_code = ""
        compiled_hand_cal: HandCalibrationParams | None = None
        compiled_patch_applied: dict[str, Any] | None = None
        rec["grid_image"] = str(grid_img.relative_to(run_dir))
        rec["live_stage"] = "thinking"
        rec["live_status_text"] = f"第 {rnd}/{max_r} 轮 [L2]：已采集头部实拍，大模型正在流式深度思考与编写策略代码…"
        _save_summary("running", rec)

        emit({"stage": "thinking", "round": rnd, "message": f"第 {rnd}/{max_r} 轮 [L2]：大模型正在流式反思并编写 Python 策略代码…"})
        stopped_mid_think = False
        round_guidances: list[dict[str, Any]] = []
        for retry_idx in range(4):
            if stop_check and stop_check():
                stopped_mid_think = True
                break
            new_guides = consume_guidance_queue(guidance_file, guidance_cursor)
            if new_guides:
                round_guidances.extend(new_guides)
                prompt_payload["human_guidance_for_next_thought"] = [g["text"] for g in round_guidances]
                rec["human_guidance_received"] = list(round_guidances)
                _save_summary("running", rec)
                emit({
                    "stage": "guidance_consumed",
                    "round": rnd,
                    "consumed_ids": [g["id"] for g in new_guides],
                    "message": f"第 {rnd}/{max_r} 轮 [L2] 已载入 {len(new_guides)} 条现场人工引导：{' ｜ '.join(g['text'] for g in new_guides)}",
                })
            if compile_feedback:
                prompt_payload["compile_retry_feedback"] = compile_feedback
                retry_msg = f"第 {rnd}/{max_r} 轮 [L2]：沙盒退回，大模型正在自主改代码重试（第 {retry_idx}/3 次）…"
                rec["live_stage"] = "compile_retry"
                rec["live_status_text"] = retry_msg
                _save_summary("running", rec)
                emit({"stage": "thinking", "round": rnd, "message": retry_msg})
            stream_log.begin_call(rnd, "首次思考" if not retry_idx else f"沙盒打回 · 第 {retry_idx} 次改代码")
            rec["stream_available"] = True
            rec["system_prompt_info"] = resolve_system_prompt("l2", CODE_AS_POLICIES_SYSTEM_PROMPT)[1]
            try:
                decision = llm_call(prompt_payload, imgs_for_llm)
            except UserStoppedError:
                stopped_mid_think = True
                break
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            (rdir / "deepseek_decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")

            action = str(decision.get("action", "run_code")).strip()
            task_stage = str(decision.get("task_stage", "")).strip()
            reflection = str(decision.get("reflection") or decision.get("diagnosis") or "").strip()
            root_cause = str(decision.get("root_cause") or "").strip()
            lesson = str(decision.get("lesson_learned") or "").strip()
            policy_code = str(decision.get("policy_code") or "").strip()

            rec.update({
                "task_stage": task_stage,
                "diagnosis": reflection,
                "root_cause": root_cause,
                "lesson_learned": lesson,
                "action": action,
                "policy_code": policy_code,
                "compile_retries": retry_idx,
                "decision": decision,
            })

            if action != "run_code":
                break

            # 先在本轮副本上应用带硬限幅的手部 calibration_patch，使其在本轮 MuJoCo 沙盒编译前即刻生效
            try:
                cand_hand_cal, cand_patch_applied = _apply_l2_calibration_patch(
                    hand_cal,
                    decision.get("calibration_patch"),
                    policy_code=policy_code,
                    arm_preference=arm_preference,
                )
            except (TypeError, ValueError) as exc:
                cand_hand_cal, cand_patch_applied = hand_cal.clone(), None
                rec["calibration_patch_ignored"] = str(exc)

            cand_scene_ctx = {
                **scene_ctx,
                "grasp_z_above_table_m": round(float(cand_hand_cal.grasp_z_above_table_m), 5),
                "surface_ray_offset_m": round(float(cand_hand_cal.surface_ray_offset_m), 5),
            }
            # 先尝试在 MuJoCo 沙盒编译校验代码（0.2 秒、零真机风险）
            compiler = GuardedPolicyCompiler(
                kin,
                raw_rgb_path=raw_rgb,
                depth_m=depth_m,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=depth_scale,
                table_z_m=table_z,
                hand_cal=cand_hand_cal,
                table_floor_z_m=table_floor_z,
                mesh_store=mesh_store,
                sam_base_url=sam_base_url,
            )
            try:
                program_dict = compile_policy_code(policy_code, compiler, cand_scene_ctx)
                compiled_hand_cal = cand_hand_cal
                compiled_patch_applied = cand_patch_applied
                rec["guard_check"] = {"ok": True, "reason": f"MuJoCo 沙盒编译通过（{program_dict['step_count']} 步，max IK={program_dict['max_ik_err_mm']} mm）"}
                rec.pop("plan_rejected", None)
                break
            except PolicySafetyError as exc:
                err_msg = str(exc)
                rec["guard_check"] = {"ok": False, "reason": err_msg}
                rec["plan_rejected"] = err_msg
                rec["live_stage"] = "compile_retry"
                rec["live_status_text"] = f"第 {rnd}/{max_r} 轮 [L2]：沙盒拦截（{err_msg[:80]}），等待模型改代码重试…"
                _save_summary("running", rec)
                compile_feedback.append({
                    "retry": retry_idx,
                    "error": err_msg,
                    "previous_code_snippet": policy_code[:1200],
                })

        if stopped_mid_think or (stop_check and stop_check()):
            final_status = "stopped_by_user"
            live_state["rec"] = None
            emit({"stage": "stopped", "round": rnd, "message": "已收到用户停止请求，中止本轮思考与执行（机器人未运动）。"})
            break

        # 应用大模型输出的自主记忆修订（评级/晋升/原地覆盖/删除/新增；首轮或 Dry-Run 尚未经真机实测验证，不自动晋升 verified）
        allow_promote = (not dry_run) and (rnd > 1 or action == "done")
        raw_mem_ops = decision.get("memory_ops")
        applied_mem_ops = memory.apply_model_ops(
            raw_mem_ops,
            task_tag=task_prompt[:40],
            allow_promote=allow_promote,
        )
        # 兼容旧字段 lesson_learned：若未被 memory_ops 写入则自动作为 candidate 候选经验登记
        if rec.get("lesson_learned"):
            already_covered = any(
                str(op.get("lesson") or op.get("new_lesson") or "").strip() == str(rec["lesson_learned"]).strip()
                for op in applied_mem_ops
            )
            if not already_covered:
                added = memory.add_lesson(
                    rec["lesson_learned"],
                    root_cause=rec.get("root_cause", ""),
                    task_tag=task_prompt[:40],
                    source="model_reflection",
                    status="candidate",
                )
                if added:
                    rec["memory_saved_id"] = added["id"]
                    applied_mem_ops.append({
                        "op": "add",
                        "id": added["id"],
                        "status": added["status"],
                        "lesson": added["lesson"],
                        "reason": rec.get("root_cause", ""),
                    })
        if applied_mem_ops:
            rec["memory_ops_applied"] = applied_mem_ops

        if action == "done":
            final_status = "done_verified_by_model"
            rec["stop_reason"] = str(decision.get("stop_reason", "模型视觉确认任务已完成"))
            rec["preview_image"] = str(grid_img.relative_to(run_dir))
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary(final_status)
            emit({"stage": "done", "round": rnd, "message": f"第 {rnd} 轮 [L2] 视觉终验完成：{rec['stop_reason']}"})
            break

        if action == "run_bimanual_calibration":
            if dry_run:
                rec["dry_run_note"] = "当前为仅规划预演（Dry-Run），已记录模型建议执行双臂 6 点直腕高空手眼联合标定，未触发真机运动。"
                rec["preview_image"] = str(grid_img.relative_to(run_dir))
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary("dry_run_completed")
                emit({"stage": "dry_run_done", "round": rnd, "message": "L2 预演完成：模型建议重做双臂 6 点手眼标定（Dry-Run 零运动）。"})
                break
            if bimanual_cal_count >= 1:
                rec["plan_rejected"] = "单次运行最多自动执行 1 次双臂 6 点手眼标定（防止循环标定）；请基于刚更新的外参直接编写策略代码。"
                rec["preview_image"] = str(grid_img.relative_to(run_dir))
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary("running")
                emit({"stage": "rejected", "round": rnd, "message": f"第 {rnd} 轮 [L2]：{rec['plan_rejected']}"})
                continue

            cal_msg = f"第 {rnd}/{max_r} 轮 [L2]：模型判断头部外参漂移，正在真机执行 6 点直腕高空双臂手眼联合标定…"
            rec["live_stage"] = "calibrating"
            rec["live_status_text"] = cal_msg
            rec.pop("live_reasoning_tail", None)
            _save_summary("running", rec)
            emit({"stage": "calibrating", "round": rnd, "message": cal_msg})
            cal_plan = build_bimanual_calibration_plan(kin)
            proof_path = rdir / "bimanual_cal_proof.jpg"
            try:
                cal_dir = backend.run_bimanual_calibration(cal_plan, rdir / "bimanual_cal")
                new_cal = solve_bimanual_calibration_from_dir(
                    cal_dir,
                    kin,
                    output_json=camera_cal_path,
                    proof_image_path=proof_path,
                )
            except CalibrationRejectedError as exc:
                rec["plan_rejected"] = str(exc)
                rec["calibration_rejected"] = exc.report
                if proof_path.is_file():
                    rec["preview_image"] = str(proof_path.relative_to(run_dir))
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                final_status = "calibration_rejected"
                _save_summary(final_status)
                emit({"stage": "rejected", "round": rnd, "message": str(exc)})
                break
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            bimanual_cal_count += 1
            rec["new_camera_calibration"] = {
                "depth_scale": new_cal["depth_scale"],
                "table_z_base_m": new_cal["table_z_base_m"],
                "table_std_mm": new_cal["table_std_mm"],
                "pitch_down_deg": new_cal["pitch_down_deg"],
                "yaw_deg": new_cal["yaw_deg"],
                "roll_deg": new_cal.get("roll_deg"),
            }
            if proof_path.is_file():
                rec["preview_image"] = str(proof_path.relative_to(run_dir))
                last_images = [("最新双臂6点标定骨架验证图", proof_path)]
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary("running")
            emit({
                "stage": "calibrated",
                "round": rnd,
                "message": (
                    f"第 {rnd} 轮 [L2] 双臂 6 点手眼标定完成：depth_scale={new_cal['depth_scale']}，"
                    f"table_z={new_cal['table_z_base_m']:.4f} m（std={new_cal['table_std_mm']:.2f} mm），已进入下一轮审核执行。"
                ),
            })
            continue

        if action == "run_code":
            if program_dict is None:
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary(final_status if dry_run else "running")
                emit({"stage": "rejected", "round": rnd, "message": f"第 {rnd} 轮代码经 3 次反思修改仍未通过物理护栏：{rec.get('plan_rejected')}"})
                continue

            # 提交已在本轮编译前生效的手部标定自修复（真机模式持久化，Dry-Run 仅本轮预演生效不落盘）
            if compiled_hand_cal is not None and compiled_patch_applied is not None:
                hand_cal = compiled_hand_cal
                if not dry_run:
                    hand_cal.save(hand_cal_path)
                rec["applied_calibration_patch"] = compiled_patch_applied

            (rdir / "policy.py").write_text(policy_code, encoding="utf-8")
            (rdir / "plan.json").write_text(json.dumps(program_dict, ensure_ascii=False, indent=2), encoding="utf-8")
            preview_path = render_code_policy_preview(
                raw_rgb,
                rdir / "scene_preview.jpg",
                intr=intr,
                t_c2b=t_c2b,
                waypoints_3d=program_dict["waypoints_3d"],
                task_stage=rec.get("task_stage", ""),
                arms_used=program_dict["arms_used"],
            )
            rec["preview_image"] = str(preview_path.relative_to(run_dir))
            rec["plan_summary"] = {k: v for k, v in program_dict.items() if k != "steps"}

            if dry_run:
                rec["dry_run_note"] = "L2 Python 策略代码已通过 MuJoCo 全轨迹物理护栏校验（Dry-Run 零运动）。"
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary("dry_run_completed")
                emit({"stage": "dry_run_done", "round": rnd, "message": f"L2 预演完成！代码通过沙盒校验（{program_dict['step_count']} 步，重试 {rec['compile_retries']} 次）。"})
                break

            if head_drift.get("blocked"):
                rec["plan_rejected"] = head_drift["message"]
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                final_status = "head_pose_drift_blocked"
                _save_summary(final_status)
                emit({"stage": "rejected", "round": rnd, "message": head_drift["message"]})
                break

            exec_msg = f"第 {rnd}/{max_r} 轮 [L2]：正在真机安全执行大模型策略（{program_dict['step_count']} 步）…"
            rec["live_stage"] = "executing"
            rec["live_status_text"] = exec_msg
            rec.pop("live_reasoning_tail", None)
            _save_summary("running", rec)
            emit({"stage": "executing", "round": rnd, "message": exec_msg})
            try:
                exec_res = backend.execute_grasp_plan(program_dict, rdir / "exec")
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            rec["execution"] = exec_res
            rec["grasp_feedback_diagnosis"] = diagnose_hand_grasp_feedback(exec_res)
            next_imgs: list[tuple[str, Path]] = []
            has_summary_grid = bool(exec_res.get("summary_grid_path") and Path(exec_res["summary_grid_path"]).is_file())
            if preview_path.is_file():
                next_imgs.append(("上一轮多步3D航点轨迹预览图", preview_path))
            for lbl, key in (
                ("上一轮执行多帧汇总图", "summary_grid_path"),
                ("上一轮腕部相机特写", "wrist_grasp_path"),
            ):
                p_str = exec_res.get(key)
                if p_str and Path(p_str).is_file():
                    next_imgs.append((lbl, Path(p_str)))
            if not has_summary_grid:
                p_final = exec_res.get("final_head_path")
                if p_final and Path(p_final).is_file():
                    next_imgs.append(("上一轮结束后头部实拍图", Path(p_final)))
            last_images = next_imgs
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary("running")
            continue

        rec["unknown_action"] = action
        _finalize_rec(rec)
        history.append(rec)
        live_state["rec"] = None
        _save_summary("running")

    return _save_summary(final_status)
