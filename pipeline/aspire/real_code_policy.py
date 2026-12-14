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
    DEFAULT_CAMERA_CAL_PATH,
    DEFAULT_HAND_CAL_PATH,
    HandCalibrationParams,
)
from pipeline.aspire.kuavo_real_aspire import (
    KuavoKinematicsSolver,
    REAL_HAND_CUBE_PINCH,
    REAL_HAND_OPEN,
    REAL_HAND_PRE_OPPOSE,
    SAFE_TRANSIT_QPOS,
)
from pipeline.aspire.real_agent_loop import (
    RealRobotBackend,
    _load_ui_font,
    call_multimodal_deepseek,
    deproject_pixel_to_base,
    diagnose_hand_grasp_feedback,
    perceive_table_scene,
    refine_container_place_3d,
    refine_pick_object_3d,
    render_grid_overlay_image,
)
from pipeline.aspire.real_perception import load_camera_calibration_full

DEFAULT_MEMORY_PATH = Path("runs/aspire/reflection_memory.json")
MAX_MEMORY_ITEMS = 30
MAX_PROGRAM_STEPS = 45
MAX_CODE_LINES = 220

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
- `scene["table_z"]`：标定桌面高度（米，约 `0.0884`）
- `scene["optional_box_xy"]`、`scene["optional_box_rim_z"]`：可选的纸盒参考（若场景无纸盒勿强用）
- `scene["arm_preference"]`：用户手臂偏好（`"auto"` / `"left"` / `"right"`）

`robot` 提供的带物理安全护栏的真机控制 API：
1. `xyz = robot.deproject(u_1000, v_1000, z_above_table_m=0.020, snap_object=False, snap_container=False)`
   - 把头图 `[u_1000, v_1000]` 反投影为 `base_link` 3D `[x, y, z]`（单位米）。
   - **强烈建议**：抓刚性/泡棉立体物体时传 `snap_object=True`（颜色无关 3D 高度连通域精吸附，自动把粗像素点校准到物体几何正中心！）；
   - **强烈建议**：投向敞口纸盒/容器时传 `snap_container=True`（自动按容器四壁上沿取 3D 中心，绝不会穿透盒口读到后壁！同时自动把容器上沿高度写进 `robot.last_container_rim_z`，直接用 `rim_z = robot.last_container_rim_z or (table_z + 0.14)` 读取，不要用 `getattr`）。
   - 若上一轮实拍发现仍存在微小偏差，你可以直接在返回的三维坐标上加减微调，例如：`pick[0] += 0.015; pick[1] -= 0.010`！
2. `robot.raise_arm(arm)`：`arm` 为 `"left"` 或 `"right"`，执行零侧展纯前后安全举臂（`move_to` 也会自动调用）。
3. `robot.move_to(arm, xyz, tag="", speed_rad_s=0.16, snap_camera=False)`：
   - 移动指定手臂的三指对捏中心到 `xyz = [x, y, z]`（自动走直腕 `j6=j7=0` 掌心朝下 IK 与防撞护栏）。
   - 关键位置（如抓取前、抓取瞬间、抬升后、松手后）可设 `snap_camera=True` 采集头部与腕部实拍用于下一轮自检！
   - 可达工作区参考：右臂 `x∈[0.34, 0.59], y∈[-0.36, 0.02]`；左臂 `x∈[0.34, 0.59], y∈[-0.02, 0.36]`。右侧靠墙，目标在右侧（`y < -0.05`）务必用 `"right"`，在左侧（`y > 0.05`）务必用 `"left"`！
4. `robot.set_hand(arm, fingers_6, duration_s=0.8, tag="", snap_camera=False)`：
   - 6 维强脑手逐指控制 `[拇指弯曲, 拇指对掌CMC, 食指, 中指, 无名指, 小指]`，范围 `0..100`（0=全张，100=全闭）。
   - **本机真机铁律**：下降到物体上方和下探过程中**必须保持全张 `[0,0,0,0,0,0]`**；手臂停稳后再分两步先对掌 `[0,100,0,0,0,0]`（0.5 s）→ 闭合捏紧（刚性/泡棉块用 `[100,100,100,100,100,100]`，布料衣角用 `[92,100,95,95,60,60]`，抚平用 `[0,0,0,0,0,0]`）。
5. `robot.wait(seconds)`：停顿 `0.1..3.0` 秒。
6. `robot.lower_arm(arm)`：按安全逆序放回自然垂臂（未显式调用时系统也会自动补全安全回垂）。
7. `robot.log(text)`：记录中文步骤说明。

反思与进化准则：
- 如果上一轮失败或滑脱（`SLIPPED_OR_EMPTY`），先认真对照「上一轮多步 3D 航点预览图 + 腕部特写 + 手指阻滞」找出**根本原因**，写入 `root_cause`，提炼一条简洁通用经验写入 `lesson_learned`，然后在新的 `policy_code` 中**实质性地改进策略**（例如修正偏移、加预推/双段抬升、调高越盒高度、换手臂、改多步折衣路径等）！
- 如果本轮在沙盒编译校验时被物理护栏退回，根据 `compile_retry_feedback` 中的精确报错信息直接修改 `policy_code` 直到通过！
- 只有在**亲眼从最新头部实拍确认用户任务已完全达成**时，才输出 `"action": "done"`！

请严格按以下**双代码块格式**回复（将反思决策 JSON 与 Python 策略代码分开，避免引号转义出错）：

```json
{
  "task_stage": "当前阶段简述，例如：第1步 抓取黄色方块入盒 / 折叠左袖",
  "reflection": "结合最新实拍与上一轮证据的简洁中文反思分析",
  "root_cause": "若上一轮失败/未达标，写明根因；首轮或已成功留空",
  "lesson_learned": "值得沉淀到本机长期记忆库的一句话经验（没有新教训留空字符串）",
  "action": "run_code",
  "calibration_patch": {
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
注意：当 `action` 为 `"done"` 时无需输出 python 代码块。"""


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


def call_l2_multimodal_model(payload: dict[str, Any], images: list[tuple[str, Path]]) -> dict[str, Any]:
    reply = call_multimodal_deepseek(
        payload,
        images,
        system_prompt=CODE_AS_POLICIES_SYSTEM_PROMPT,
        timeout_s=90,
        max_tokens=4096,
        raw_text=True,
    )
    return parse_l2_model_reply(str(reply))


class PolicySafetyError(RuntimeError):
    """策略代码触发物理安全护栏或沙盒约束时抛出的结构化错误（直接喂回大模型反思修正）。"""


class ReflectionMemoryStore:
    """持久化本机反思记忆库（`runs/aspire/reflection_memory.json`），让 ASPIRE 越跑越懂真机。"""

    def __init__(self, path: Path = DEFAULT_MEMORY_PATH) -> None:
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict) and x.get("lesson")]
        except (OSError, ValueError):
            pass
        return []

    def save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        trimmed = items[:MAX_MEMORY_ITEMS]
        self.path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_lesson(
        self,
        lesson: str,
        *,
        root_cause: str = "",
        task_tag: str = "",
        source: str = "model",
    ) -> dict[str, Any] | None:
        text = str(lesson or "").strip()
        if len(text) < 4:
            return None
        text = text[:300]
        items = self.load()
        # 去重（相同或高度重复教训不重复堆叠）
        if any(str(it.get("lesson", "")).strip() == text for it in items):
            return None
        entry = {
            "id": f"mem_{int(time.time() * 1000)}_{len(items)}",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "task_tag": str(task_tag or "")[:60],
            "root_cause": str(root_cause or "").strip()[:240],
            "lesson": text,
            "source": source,
        }
        items.insert(0, entry)
        self.save(items)
        return entry

    def delete_lesson(self, lesson_id: str) -> list[dict[str, Any]]:
        items = [it for it in self.load() if it.get("id") != lesson_id]
        self.save(items)
        return items

    def recent_for_prompt(self, limit: int = 12) -> list[dict[str, Any]]:
        return [
            {
                "created_at": it.get("created_at", ""),
                "task_tag": it.get("task_tag", ""),
                "root_cause": it.get("root_cause", ""),
                "lesson": it.get("lesson", ""),
            }
            for it in self.load()[:limit]
        ]


def validate_policy_ast(code: str) -> ast.Module:
    """静态 AST 安全审查：禁止 import、魔法属性与危险内建调用，确认存在 run_policy。"""
    if not isinstance(code, str) or not code.strip():
        raise PolicySafetyError("policy_code 为空，请编写 def run_policy(robot, scene):")
    lines = code.splitlines()
    if len(lines) > MAX_CODE_LINES:
        raise PolicySafetyError(f"策略代码过长（{len(lines)} 行 > {MAX_CODE_LINES} 行），请精简代码")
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
    ) -> None:
        self.kin = kin
        self.raw_rgb_path = Path(raw_rgb_path)
        self.depth_m = depth_m
        self.intr = intr
        self.t_c2b = t_c2b
        self.depth_scale = float(depth_scale)
        self.table_z_m = float(table_z_m)
        self.hand_cal = hand_cal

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
        if arm == "left":
            lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.45]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.52, 0.60, -0.15, -0.25]))
            seeds = [
                self._cur_q["left"],
                np.array([-0.50, 0.25, -0.35, -1.35, -0.95, 0.0, 0.0]),
                np.array([-1.35, 0.10, -1.25, -1.10, -0.35, 0.0, 0.0]),
            ]
        else:
            lo = np.maximum(limits[0, :5], np.array([-2.2, -0.24, -0.60, -2.5, 0.25]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.15, 1.45]))
            seeds = [
                self._cur_q["right"],
                np.array([-0.35, -0.22, 0.22, -1.48, 1.22, 0.0, 0.0]),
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
                up_pen = max(0.0, fing_z) * 18.0
                wall_pen = max(0.0, my - 0.352) * 140.0 if arm == "right" else 0.0
                return np.concatenate(
                    [
                        (pinch - tgt) * 150.0,
                        np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - want_down) * 4.0, up_pen, wall_pen]),
                        (q5 - q0) * 0.06,
                    ]
                )

            sol = least_squares(_res, q0, bounds=(lo, hi), max_nfev=120)
            q7 = np.array([*sol.x, 0.0, 0.0], dtype=np.float64)
            pinch, w, _, _, my = self._fk(arm, q7)
            err = float(np.linalg.norm(pinch - tgt))
            score = err + (max(0.0, my - 0.365) * 2.0 if arm == "right" else 0.0)
            if best is None or score < best[0]:
                best = (score, q7, pinch, err, float(w[2]))
            if err < 0.005 and (arm != "right" or my <= 0.362):
                break
        assert best is not None
        _, q7, pinch, err, wz = best
        return q7, pinch, err, wz

    def _validate_segment(self, arm: str, q0: np.ndarray, q1: np.ndarray, *, tag: str, check_table: bool = True) -> None:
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
                clearance = float(w[2]) - self.table_z_m
                self.min_wrist_above_table_m = min(self.min_wrist_above_table_m, clearance)
                if clearance < 0.034:
                    raise PolicySafetyError(
                        f"{arm}臂运动到 {tag or '目标'} 途中腕部过低接近桌面（离桌 {clearance * 100:.1f} cm < 3.4 cm）。"
                        "请先抬高 z 再做横向移动！"
                    )

    # --- 暴露给大模型 Python 策略的 API ---
    def log(self, msg: str) -> None:
        self.logs.append(str(msg)[:240])

    def deproject(
        self,
        u_1000: float,
        v_1000: float,
        z_above_table_m: float = 0.020,
        *,
        snap_object: bool = False,
        snap_container: bool = False,
    ) -> list[float]:
        u_f, v_f = float(u_1000), float(v_1000)
        z_abv = float(np.clip(float(z_above_table_m), 0.012, 0.45))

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
                self.log(f"3D精吸附物体中心: {[round(float(x), 4) for x in p_ref]} (area={meta.get('area_px')}px)")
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
        if z < self.table_z_m + 0.012 or z > self.table_z_m + 0.55:
            raise PolicySafetyError(
                f"move_to({tag}) 目标高度 z={z:.3f} 超出安全范围 [{self.table_z_m + 0.012:.3f}, {self.table_z_m + 0.55:.3f}]"
            )
        if a == "right" and y > 0.06:
            raise PolicySafetyError(f"右臂不应跨过胸前够左侧 y={y:.3f} m，请改用左臂 'left'")
        if a == "left" and y < -0.06:
            raise PolicySafetyError(f"左臂不应跨过胸前够右侧 y={y:.3f} m，请改用右臂 'right'")

        q7, achieved, err, wz = self._solve_ik(a, pt, palm_pitch_deg=float(palm_pitch_deg))
        if err > 0.038:
            raise PolicySafetyError(
                f"move_to({a}, {tag}) 目标 {[round(x,3), round(y,3), round(z,3)]} 超出{a}臂可达域（IK误差 {err*1000:.1f} mm > 38 mm）。"
                f"建议将 x 保持在 [0.34, 0.585]，{'y∈[-0.35, 0.02]' if a == 'right' else 'y∈[-0.02, 0.35]'}。"
            )
        if wz < self.table_z_m + 0.036:
            raise PolicySafetyError(
                f"move_to({a}, {tag}) 腕部离桌余量不足（wrist_z={wz:.3f} < {self.table_z_m + 0.036:.3f}），请适当抬高目标 z"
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
        """自动兜底：确保任何已举起的手臂在程序结束前张开手并安全回垂。"""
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
) -> dict[str, Any]:
    """L2 真机 Code-as-Policies 全自主多模态反思进化闭环。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    hand_cal = HandCalibrationParams.load(hand_cal_path)
    memory = ReflectionMemoryStore(memory_path)
    llm_call = model_fn or call_l2_multimodal_model
    emit = on_event or (lambda _ev: None)

    history: list[dict[str, Any]] = []
    last_images: list[tuple[str, Path]] = []
    final_status = "dry_run_completed" if dry_run else "max_rounds_reached"
    max_r = 1 if dry_run else max(1, min(10, int(max_rounds)))

    def _save_summary(status_str: str) -> dict[str, Any]:
        summary = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "engine_mode": "l2_code_as_policies",
            "task_prompt": task_prompt,
            "arm_preference": arm_preference,
            "dry_run": bool(dry_run),
            "status": status_str,
            "rounds_executed": len(history),
            "final_hand_calibration": hand_cal.to_dict(),
            "history": history,
        }
        (run_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    for rnd in range(1, max_r + 1):
        if stop_check and stop_check():
            final_status = "stopped_by_user"
            emit({"stage": "stopped", "round": rnd, "message": "已收到用户停止请求，安全结束轮次。"})
            break

        rdir = run_dir / f"round_{rnd:02d}"
        rdir.mkdir(parents=True, exist_ok=True)
        emit({"stage": "capturing", "round": rnd, "message": f"第 {rnd}/{max_r} 轮 [L2]：正在采集头部 RGB-D 与遥测…"})

        raw_rgb, raw_depth, telemetry = backend.capture_scene(rdir)
        intr, t_c2b, cam_meta = load_camera_calibration_full(camera_cal_path)
        depth_scale = float(cam_meta.get("depth_scale", 1.0))
        table_z = float(cam_meta["table_z_base_m"]) if cam_meta.get("table_z_base_m") is not None else 0.0884
        depth_m = np.load(raw_depth).astype(np.float64) / 1000.0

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
            "optional_box_xy": aux_scene.box_ctr_xy,
            "optional_box_rim_z": round(aux_scene.box_rim_z_m, 5),
            "arm_preference": arm_preference,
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
            "previous_rounds": history[-3:],
        }
        imgs_for_llm: list[tuple[str, Path]] = [("当前带0-1000网格转正头部实拍图", grid_img), *last_images]

        compile_feedback: list[dict[str, Any]] = []
        decision: dict[str, Any] = {}
        action = "run_code"
        program_dict: dict[str, Any] | None = None
        policy_code = ""
        rec: dict[str, Any] = {"round": rnd, "engine_mode": "l2_code_as_policies", "grid_image": str(grid_img.relative_to(run_dir))}

        emit({"stage": "thinking", "round": rnd, "message": f"第 {rnd}/{max_r} 轮 [L2]：大模型正在自主反思并编写 Python 策略代码…"})
        for retry_idx in range(4):
            if compile_feedback:
                prompt_payload["compile_retry_feedback"] = compile_feedback
                emit({
                    "stage": "thinking",
                    "round": rnd,
                    "message": f"第 {rnd}/{max_r} 轮 [L2]：沙盒退回，大模型正在自主改代码重试（第 {retry_idx}/3 次）…",
                })
            decision = llm_call(prompt_payload, imgs_for_llm)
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

            # 先尝试在 MuJoCo 沙盒编译校验代码（0.2 秒、零真机风险）
            compiler = GuardedPolicyCompiler(
                kin,
                raw_rgb_path=raw_rgb,
                depth_m=depth_m,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=depth_scale,
                table_z_m=table_z,
                hand_cal=hand_cal,
            )
            try:
                program_dict = compile_policy_code(policy_code, compiler, scene_ctx)
                rec["guard_check"] = {"ok": True, "reason": f"MuJoCo 沙盒编译通过（{program_dict['step_count']} 步，max IK={program_dict['max_ik_err_mm']} mm）"}
                rec.pop("plan_rejected", None)
                break
            except PolicySafetyError as exc:
                err_msg = str(exc)
                rec["guard_check"] = {"ok": False, "reason": err_msg}
                rec["plan_rejected"] = err_msg
                compile_feedback.append({
                    "retry": retry_idx,
                    "error": err_msg,
                    "previous_code_snippet": policy_code[:1200],
                })

        # 持久化本轮反思沉淀的长期教训
        if rec.get("lesson_learned"):
            added = memory.add_lesson(
                rec["lesson_learned"],
                root_cause=rec.get("root_cause", ""),
                task_tag=task_prompt[:40],
                source="model_reflection",
            )
            if added:
                rec["memory_saved_id"] = added["id"]

        if action == "done":
            final_status = "done_verified_by_model"
            rec["stop_reason"] = str(decision.get("stop_reason", "模型视觉确认任务已完成"))
            rec["preview_image"] = str(grid_img.relative_to(run_dir))
            history.append(rec)
            _save_summary(final_status)
            emit({"stage": "done", "round": rnd, "message": f"第 {rnd} 轮 [L2] 视觉终验完成：{rec['stop_reason']}"})
            break

        if action == "run_code":
            if program_dict is None:
                history.append(rec)
                _save_summary(final_status if dry_run else "running")
                emit({"stage": "rejected", "round": rnd, "message": f"第 {rnd} 轮代码经 3 次反思修改仍未通过物理护栏：{rec.get('plan_rejected')}"})
                continue

            # 可选：应用带硬限幅的手部标定自修复
            patch = decision.get("calibration_patch") or {}
            delta_local = patch.get("pinch_delta_local_m")
            has_delta = isinstance(delta_local, (list, tuple)) and len(delta_local) == 3 and any(
                abs(float(x)) > 1e-5 for x in delta_local
            )
            if has_delta or patch.get("surface_ray_offset_m") is not None or patch.get("grasp_z_above_table_m") is not None:
                patch_arm = program_dict["arms_used"][0] if program_dict["arms_used"] else "right"
                applied = hand_cal.apply_guarded_patch(
                    patch_arm,
                    pinch_delta_local_m=delta_local if has_delta else None,
                    surface_ray_offset_m=patch.get("surface_ray_offset_m"),
                    grasp_z_above_table_m=patch.get("grasp_z_above_table_m"),
                    reason=str(patch.get("reason", rec.get("diagnosis", ""))),
                )
                if not dry_run:
                    hand_cal.save(hand_cal_path)
                rec["applied_calibration_patch"] = applied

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
                history.append(rec)
                _save_summary("dry_run_completed")
                emit({"stage": "dry_run_done", "round": rnd, "message": f"L2 预演完成！代码通过沙盒校验（{program_dict['step_count']} 步，重试 {rec['compile_retries']} 次）。"})
                break

            emit({"stage": "executing", "round": rnd, "message": f"第 {rnd}/{max_r} 轮 [L2]：正在真机安全执行大模型策略（{program_dict['step_count']} 步）…"})
            exec_res = backend.execute_grasp_plan(program_dict, rdir / "exec")
            rec["execution"] = exec_res
            rec["grasp_feedback_diagnosis"] = diagnose_hand_grasp_feedback(exec_res)
            next_imgs: list[tuple[str, Path]] = []
            if preview_path.is_file():
                next_imgs.append(("上一轮多步3D航点轨迹预览图", preview_path))
            for lbl, key in (
                ("上一轮执行多帧汇总图", "summary_grid_path"),
                ("上一轮腕部相机特写", "wrist_grasp_path"),
                ("上一轮结束后头部实拍图", "final_head_path"),
            ):
                p_str = exec_res.get(key)
                if p_str and Path(p_str).is_file():
                    next_imgs.append((lbl, Path(p_str)))
            last_images = next_imgs
            history.append(rec)
            _save_summary("running")
            continue

        rec["unknown_action"] = action
        history.append(rec)
        _save_summary("running")

    return _save_summary(final_status)
