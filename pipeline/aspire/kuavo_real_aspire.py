"""Kuavo 4 Pro 真机 ASPIRE 统一适配层（代码即策略 Sim2Real 桥 + 真实 Bag 离线 Dry-Run 回放）。

核心设计：
- 向 ASPIRE 生成的 `selected_program.py` 暴露与 MuJoCo 仿真（`kuavo_box_env.py`）**完全一致**的公开工具集合：
  `get_task_context`, `get_robot_state`, `localize_object`, `move_to_pose`,
  `open_gripper`, `close_gripper`, `go_home`。
- 感知侧接入 `RealScenePerception`（支持 `5090-2` 的 `Cosmos-Reason2-2B` HTTP `/segment` 服务或离线标定分割）；
- 规划侧复用 Kuavo v45 7 轴运动学逆解（纯 FK/IK，不运行物理步进），按 `max_joint_step_rad` 切分平滑航点；
- 执行侧强制经过 `KuavoRealBridge`（默认 `allow_physical_motion=False` 只读互锁、`swapped_hands` 物理映射、
  观测新鲜度与急停检查）；
- 默认 `dry_run=True`：完整跑通 `selected_program.py` 的感知、选臂、IK 规划、安全限幅校验与互锁验证，
  保证 `bridge.command_publish_count == 0`（零物理运动）。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
from typing import Any

import mujoco
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

REPO_ROOT = Path(__file__).resolve().parents[2]
UPSTREAM_SRC = REPO_ROOT / ".venv" / "aspire-upstream" / "src"
for _p in (REPO_ROOT, UPSTREAM_SRC):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from cap_harness.contracts import (
    ExecutionResult,
    ExecutionStatus,
    LocalizationResult,
    ObjectGeometry,
    Pose,
    RobotState,
    TaskContext,
)
from cap_harness.errors import ApiError, ErrorCode
from cap_harness.geometry import matrix_to_pose
from cap_harness.registry import SHARED_PUBLIC_TOOL_NAMES, ToolRegistry
from cap_harness.runtime import ProgramExecutor

from pipeline.aspire.kuavo_box_env import (
    ARM_JOINTS,
    BASE_FRAME,
    DEFAULT_GRASP_QUAT_WXYZ,
    HOME_ARM_QPOS,
    L_ARM,
    R_ARM,
    TCP_SITES,
    _coerce_pose,
    _normalize_arm,
    build_box_model_xml,
)
from pipeline.aspire.kuavo_real_bridge import (
    ARM_JOINT_LIMITS_RAD,
    KuavoBridgeConfig,
    KuavoLiveSnapshot,
    KuavoRealBridge,
    KuavoTransport,
    StreamSample,
)
from pipeline.aspire.qiangnao_mapping import (
    HAND_PRESETS,
    QIANGNAO_CHANNEL_NAMES,
    coerce_qiangnao_6,
    normalized_open_to_qiangnao_6,
    physical_to_ros_hands,
    qiangnao_6_to_normalized_open,
)
from pipeline.aspire.real_perception import (
    CameraIntrinsics,
    ObjectSegmenter,
    RealScenePerception,
    kuavo_head_camera_to_base,
)


@dataclass
class PlannedAction:
    kind: str
    arm: str
    details: dict[str, Any]


@dataclass(frozen=True)
class TabletopSafetyZone:
    """真机桌面与桌沿 3D 禁入区（base_link 坐标系，米）。

    凡 `x > table_front_x_m - x_clearance_m` 且 `z < table_z_m + z_clearance_m`
    均属于桌面/桌沿碰撞禁入区；过渡轨迹的指尖(TCP)、腕部、前臂中点、肘部四处均不得闯入。
    """

    table_z_m: float = 0.183
    table_front_x_m: float = 0.30
    z_clearance_m: float = 0.055
    x_clearance_m: float = 0.055

    def check_point(self, pt_xyz: np.ndarray, *, z_margin_override: float | None = None) -> tuple[bool, str]:
        zm = self.z_clearance_m if z_margin_override is None else float(z_margin_override)
        x_lim = self.table_front_x_m - self.x_clearance_m
        z_lim = self.table_z_m + zm
        x, y, z = float(pt_xyz[0]), float(pt_xyz[1]), float(pt_xyz[2])
        if x > x_lim and z < z_lim:
            return (
                False,
                f"闯入桌面禁入区：pos=[{x:.3f}, {y:.3f}, {z:.3f}] m（x>{x_lim:.3f} 且 z<{z_lim:.3f}）",
            )
        return True, ""


# 经 FK 全连杆零碰撞 + 零侧展（|y| <= 0.35 m，仅比肩宽多 5.6 cm，适配右侧靠墙）验证的
# 纯前后平面「先往后深度屈肘 -> 贴身前摆抬高 -> 高空前伸」真机安全过渡关键帧（弧度）
_LEFT_SAFE_TRANSIT = {
    "tuck_back": np.array([1.00, 0.12, 0.00, -2.40, 0.0, 0.0, 0.0], dtype=np.float64),
    "lift_behind": np.array([-0.70, 0.20, 0.00, -2.40, 0.0, 0.0, 0.0], dtype=np.float64),
    "reach_high": np.array([-0.65, 0.15, -0.10, -1.70, 0.0, 0.0, 0.0], dtype=np.float64),
}
_MIRROR_L_TO_R = np.array([1.0, -1.0, -1.0, 1.0, -1.0, 1.0, -1.0], dtype=np.float64)
SAFE_TRANSIT_QPOS: dict[str, dict[str, np.ndarray]] = {
    "left": _LEFT_SAFE_TRANSIT,
    "right": {k: v * _MIRROR_L_TO_R for k, v in _LEFT_SAFE_TRANSIT.items()},
}

# 2026-12-16 真机实抓入盒精标定（含最外侧 y=0.3735 m 一次稳抓入盒验证，位于 zarm_{l,r}7_link 局部坐标系）：
# +X_local=0.035 对齐拇指-食指对捏中线；±Y_local=∓0.020 对应真实掌心捏合深度（消除旧 -0.040 带来的 2 cm 抓高）；
# -Z_local=-0.168 对齐真实指尖捏合前伸距离（消除旧 -0.138 带来的 3 cm 前冲顶偏方块）
REAL_PINCH_LOCAL_OFFSET: dict[str, np.ndarray] = {
    "left": np.array([0.035, -0.020, -0.168], dtype=np.float64),
    "right": np.array([0.035, 0.020, -0.168], dtype=np.float64),
}

# 真机实测验证的两段式安全抓取手型（下降全程全张，到位后先对掌再闭合，避免掌心朝下时提前折拇指）
REAL_HAND_OPEN: tuple[int, ...] = (0, 0, 0, 0, 0, 0)
REAL_HAND_PRE_OPPOSE: tuple[int, ...] = (0, 100, 0, 0, 0, 0)
REAL_HAND_CUBE_PINCH: tuple[int, ...] = (100, 100, 100, 100, 100, 100)


class KuavoKinematicsSolver:
    """基于 Kuavo v45+v49 MJCF 的纯运动学正/逆解器（无物理步进，面向真机规划与离线 Dry-Run）。"""

    def __init__(self, robot_xml: Path, hand_xml: Path) -> None:
        dummy_case = {
            "id": "kinematics-only",
            "expected_arm": "right",
            "block_xy": (0.48, -0.25),
            "box_xy": (0.50, 0.0),
            "head_pitch_deg": -6.0,
        }
        robot, _ = build_box_model_xml(robot_xml, hand_xml, dummy_case)
        import xml.etree.ElementTree as ET

        spec = mujoco.MjSpec.from_string(ET.tostring(robot, encoding="unicode"))
        self.model = spec.compile()
        self.data = mujoco.MjData(self.model)
        self.arm_qpos = {
            arm: np.array([self.model.joint(n).qposadr.item() for n in ARM_JOINTS[arm]])
            for arm in ("left", "right")
        }
        self.arm_qvel = {
            arm: np.array([self.model.joint(n).dofadr.item() for n in ARM_JOINTS[arm]])
            for arm in ("left", "right")
        }
        self.arm_limits = {}
        for arm, offset in (("left", 0), ("right", 7)):
            xml_lim = self.model.jnt_range[[self.model.joint(n).id for n in ARM_JOINTS[arm]]].T
            bridge_lo = np.array([ARM_JOINT_LIMITS_RAD[offset + i][0] for i in range(7)], dtype=np.float64)
            bridge_hi = np.array([ARM_JOINT_LIMITS_RAD[offset + i][1] for i in range(7)], dtype=np.float64)
            # 严格取 XML 限位与 KuavoRealBridge 安全限位的交集，避免 IK 解踩在限位边界外
            self.arm_limits[arm] = np.vstack([np.maximum(xml_lim[0], bridge_lo), np.minimum(xml_lim[1], bridge_hi)])

    def _base_transform(self) -> tuple[np.ndarray, np.ndarray]:
        base = self.data.body(BASE_FRAME)
        return base.xpos.copy(), base.xmat.reshape(3, 3).copy()

    def fk_ee_poses(self, left_arm_rad: np.ndarray, right_arm_rad: np.ndarray) -> dict[str, Pose]:
        mujoco.mj_resetData(self.model, self.data)
        self.data.qpos[self.arm_qpos["left"]] = np.asarray(left_arm_rad, dtype=np.float64)
        self.data.qpos[self.arm_qpos["right"]] = np.asarray(right_arm_rad, dtype=np.float64)
        mujoco.mj_forward(self.model, self.data)
        bp, br = self._base_transform()
        poses: dict[str, Pose] = {}
        for arm in ("left", "right"):
            tcp = self.data.site(TCP_SITES[arm])
            t_base = np.eye(4, dtype=np.float64)
            t_base[:3, :3] = br.T @ tcp.xmat.reshape(3, 3)
            t_base[:3, 3] = br.T @ (tcp.xpos - bp)
            poses[arm] = matrix_to_pose(t_base, frame=BASE_FRAME)
        return poses

    def fk_arm_check_points(self, arm: str, q_7: np.ndarray) -> dict[str, np.ndarray]:
        """计算单臂 4 处关键连杆（指尖 TCP、腕部、前臂中点、肘部）在 base_link 下的 3D 坐标。"""
        side = _normalize_arm(arm)
        mujoco.mj_resetData(self.model, self.data)
        self.data.qpos[self.arm_qpos[side]] = np.asarray(q_7, dtype=np.float64)
        mujoco.mj_forward(self.model, self.data)
        bp, br = self._base_transform()
        tag = "l" if side == "left" else "r"
        p_tcp = br.T @ (self.data.site(TCP_SITES[side]).xpos - bp)
        p_wrist = br.T @ (self.data.body(f"zarm_{tag}7_link").xpos - bp)
        p_elbow = br.T @ (self.data.body(f"zarm_{tag}4_link").xpos - bp)
        p_mid = 0.5 * (p_elbow + p_wrist)
        return {
            "tcp": p_tcp,
            "wrist": p_wrist,
            "forearm_mid": p_mid,
            "elbow": p_elbow,
        }

    def validate_arm_trajectory_clearance(
        self,
        arm: str,
        waypoints_14: list[list[float]],
        safety_zone: TabletopSafetyZone,
        *,
        tcp_z_margin_override: float | None = None,
    ) -> tuple[bool, str]:
        """对整段插值轨迹的每一步做 4 连杆 3D 桌面禁入区核验，任一步碰撞即拒绝。"""
        side = _normalize_arm(arm)
        sl = slice(0, 7) if side == "left" else slice(7, 14)
        for step_idx, wp in enumerate(waypoints_14):
            pts = self.fk_arm_check_points(side, np.asarray(wp[sl], dtype=np.float64))
            for link_name, pt in pts.items():
                z_ov = tcp_z_margin_override if link_name == "tcp" else None
                ok, reason = safety_zone.check_point(pt, z_margin_override=z_ov)
                if not ok:
                    return False, f"第 {step_idx} 步 {side}.{link_name} {reason}"
        return True, "全轨迹 4 连杆桌面避碰通过"

    @staticmethod
    def plan_safe_raise_keyframes(arm: str) -> list[tuple[str, np.ndarray]]:
        """返回「先往后屈肘 -> 原地抬高越过桌面 -> 再往前伸」三段式抬臂关键帧。"""
        side = _normalize_arm(arm)
        t = SAFE_TRANSIT_QPOS[side]
        return [
            ("tuck_back", t["tuck_back"].copy()),
            ("lift_behind", t["lift_behind"].copy()),
            ("reach_high", t["reach_high"].copy()),
        ]

    @staticmethod
    def plan_safe_lower_keyframes(arm: str, q_rest_7: np.ndarray) -> list[tuple[str, np.ndarray]]:
        """返回逆序安全收臂关键帧：「先高空退至桌沿后方 -> 再后屈肘下放回自然垂臂」。"""
        side = _normalize_arm(arm)
        t = SAFE_TRANSIT_QPOS[side]
        return [
            ("lift_behind", t["lift_behind"].copy()),
            ("tuck_back", t["tuck_back"].copy()),
            ("rest", np.asarray(q_rest_7, dtype=np.float64).copy()),
        ]

    def solve_arm_ik(
        self,
        arm: str,
        target_pose: Pose,
        seed_q_7: np.ndarray,
        *,
        tolerance: float = 0.015,
        max_iters: int = 120,
    ) -> tuple[bool, np.ndarray, float]:
        if target_pose.frame != BASE_FRAME:
            raise ValueError(f"仅支持 {BASE_FRAME} 坐标系，收到 {target_pose.frame}")
        mujoco.mj_resetData(self.model, self.data)
        self.data.qpos[self.arm_qpos[arm]] = np.asarray(seed_q_7, dtype=np.float64)
        mujoco.mj_forward(self.model, self.data)
        bp, br = self._base_transform()
        target_pos_w = bp + br @ np.asarray(target_pose.position, dtype=np.float64)
        target_rot_w = br @ Rotation.from_quat(target_pose.quaternion_wxyz, scalar_first=True).as_matrix()

        site_id = self.model.site(TCP_SITES[arm]).id
        qpos_idx = self.arm_qpos[arm]
        limits = self.arm_limits[arm]
        current = np.clip(np.asarray(seed_q_7, dtype=np.float64), *limits)
        alt = (
            np.array([-0.8, 0.1, 0.2, -1.3, 0.0, 0.0, 0.0])
            if arm == "left"
            else np.array([-0.8, -0.1, -0.2, -1.3, 0.0, 0.0, 0.0])
        )
        guesses = [current, np.clip(HOME_ARM_QPOS[arm], *limits), np.clip(alt, *limits)]

        def residual(q: np.ndarray) -> np.ndarray:
            self.data.qpos[qpos_idx] = q
            mujoco.mj_forward(self.model, self.data)
            site = self.data.site(site_id)
            pos_err = (site.xpos - target_pos_w) * 18.0
            rot_err = Rotation.from_matrix(target_rot_w.T @ site.xmat.reshape(3, 3)).as_rotvec() * 1.4
            reg = (q - current) * 0.04
            return np.concatenate([pos_err, rot_err, reg])

        best_q = current.copy()
        best_pos_err = math.inf
        best_rot_err = math.inf
        for guess in guesses:
            sol = least_squares(residual, guess, bounds=limits, max_nfev=max_iters)
            self.data.qpos[qpos_idx] = sol.x
            mujoco.mj_forward(self.model, self.data)
            site = self.data.site(site_id)
            pos_err = float(np.linalg.norm(site.xpos - target_pos_w))
            rot_err = float(np.linalg.norm(Rotation.from_matrix(target_rot_w.T @ site.xmat.reshape(3, 3)).as_rotvec()))
            if pos_err < best_pos_err:
                best_q = sol.x.copy()
                best_pos_err = pos_err
                best_rot_err = rot_err
            if pos_err <= min(tolerance, 0.01) and rot_err <= 0.18:
                break

        ok = best_pos_err <= max(tolerance, 0.018) and best_rot_err <= 0.38
        return ok, best_q, best_pos_err

    def fk_pinch_pose(self, arm: str, q_7: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
        """计算单臂在 `base_link` 下的真实三指对捏中心、腕部位置、腕部姿态矩阵及手指卷曲法向 Z 分量。"""
        side = _normalize_arm(arm)
        mujoco.mj_resetData(self.model, self.data)
        self.data.qpos[self.arm_qpos[side]] = np.asarray(q_7, dtype=np.float64)
        mujoco.mj_forward(self.model, self.data)
        bp, br = self._base_transform()
        tag = "l" if side == "left" else "r"
        wrist_body = self.data.body(f"zarm_{tag}7_link")
        p_wrist = br.T @ (wrist_body.xpos - bp)
        r_wrist = br.T @ wrist_body.xmat.reshape(3, 3)
        p_pinch = p_wrist + r_wrist @ REAL_PINCH_LOCAL_OFFSET[side]
        # 左手手指卷曲法向为 -Y_local，右手为 +Y_local；掌心正朝下时 curl_nz ≈ -1.0
        curl_nz = float(-r_wrist[2, 1]) if side == "left" else float(r_wrist[2, 1])
        return p_pinch, p_wrist, r_wrist, curl_nz

    def solve_straight_wrist_pinch_ik(
        self,
        arm: str,
        target_xyz: np.ndarray,
        seed_q_7: np.ndarray,
        *,
        wall_safe_right_j2_min: float = -0.24,
        want_down_pitch: float = -0.10,
        tolerance: float = 0.015,
        max_iters: int = 120,
    ) -> tuple[bool, np.ndarray, float, dict[str, float]]:
        """真机验证的直腕 5-DoF（锁死 j6=j7=0）掌心朝下三指对捏逆解器。

        - 锁死 j6=0、j7=0：规避真机手腕 j6 符号与 biped_s45.xml 反向导致的 ~10 cm 偏移；
        - 强制真掌心朝下（左臂 j5<0、右臂 j5>0，curl_nz ≈ -0.98）并惩罚手指上翘；
        - 右臂默认限制肩外展 j2 >= -0.24 rad，保证右侧靠墙安全余量（|y| <= 0.36 m）。
        """
        side = _normalize_arm(arm)
        tgt = np.asarray(target_xyz, dtype=np.float64)
        if tgt.shape != (3,) or not np.all(np.isfinite(tgt)):
            raise ValueError("target_xyz 必须为 3 维有限坐标")
        limits = self.arm_limits[side]
        if side == "left":
            lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.00]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.72, 0.60, -0.05, -0.25]))
        else:
            lo = np.maximum(limits[0, :5], np.array([-2.2, float(wall_safe_right_j2_min), -0.60, -2.5, 0.25]))
            hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.05, 1.00]))
        q_seed5 = np.clip(np.asarray(seed_q_7, dtype=np.float64)[:5], lo + 1e-4, hi - 1e-4)

        def residual(q5: np.ndarray) -> np.ndarray:
            q7 = np.array([q5[0], q5[1], q5[2], q5[3], q5[4], 0.0, 0.0], dtype=np.float64)
            p_pinch, _, r_wrist, curl_nz = self.fk_pinch_pose(side, q7)
            fing_z = float(-r_wrist[2, 2])
            up_pen = max(0.0, fing_z) * 20.0
            return np.concatenate(
                [
                    (p_pinch - tgt) * 220.0,
                    np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - float(want_down_pitch)) * 2.0, up_pen]),
                    (q5 - q_seed5) * 0.04,
                ]
            )

        sol = least_squares(residual, q_seed5, bounds=(lo, hi), max_nfev=max_iters)
        q7 = np.array([*sol.x, 0.0, 0.0], dtype=np.float64)
        p_pinch, p_wrist, r_wrist, curl_nz = self.fk_pinch_pose(side, q7)
        pos_err = float(np.linalg.norm(p_pinch - tgt))
        pts = self.fk_arm_check_points(side, q7)
        max_abs_y = max(abs(float(v[1])) for v in pts.values())
        info = {
            "pos_err_m": pos_err,
            "curl_nz": curl_nz,
            "fing_z": float(-r_wrist[2, 2]),
            "wrist_z_m": float(p_wrist[2]),
            "max_abs_y_m": max_abs_y,
        }
        return pos_err <= tolerance, q7, pos_err, info


class KuavoRealAspireAdapter:
    """面向真机或真实 Bag 离线 Dry-Run 的 ASPIRE 代码策略执行适配器。"""

    def __init__(
        self,
        bridge: KuavoRealBridge,
        perception: RealScenePerception,
        kinematics: KuavoKinematicsSolver,
        intrinsics: CameraIntrinsics,
        camera_to_base: np.ndarray,
        *,
        dry_run: bool = True,
        depth_scale: float = 1.0,
        safety_zone: TabletopSafetyZone | None = None,
    ) -> None:
        self.bridge = bridge
        self.perception = perception
        self.kinematics = kinematics
        self.intrinsics = intrinsics
        self.camera_to_base = np.asarray(camera_to_base, dtype=np.float64)
        self.dry_run = bool(dry_run)
        self.depth_scale = float(depth_scale)
        self.safety_zone = safety_zone

        state = self.bridge.read_physical_state()
        self.virtual_arm_q = {
            "left": np.asarray(state["left_arm_rad"], dtype=np.float64),
            "right": np.asarray(state["right_arm_rad"], dtype=np.float64),
        }
        self.virtual_hand_u8 = {
            "left": [float(v) for v in state["left_hand_u8"]],
            "right": [float(v) for v in state["right_hand_u8"]],
        }
        self.virtual_hand_open = {
            "left": float(state["left_gripper_open"]),
            "right": float(state["right_gripper_open"]),
        }
        self.planned_actions: list[PlannedAction] = []
        self.interlock_checks: list[dict[str, Any]] = []

    def _get_live_rgbd(self) -> tuple[np.ndarray, np.ndarray]:
        snap = self.bridge.transport.read_snapshot()
        gate = self.bridge.check_freshness(snap, require_camera=True)
        if not gate.ok:
            raise RuntimeError(f"相机观测未通过时效检查：{gate.code}: {gate.message}")
        return np.asarray(snap.head_rgb.value), np.asarray(snap.head_depth.value)

    def get_task_context(self) -> TaskContext:
        return TaskContext(
            suite="kuavo_real",
            task_id=1,
            task_name="put-foam-block-in-box",
            language="put the foam block in the box",
            family="bimanual-tabletop-manipulation",
            metadata={
                "arms": ["left", "right"],
                "base_frame": BASE_FRAME,
                "camera": "head_cam_h",
                "default_grasp_quat_wxyz": list(DEFAULT_GRASP_QUAT_WXYZ),
                "hand_channels": list(QIANGNAO_CHANNEL_NAMES),
                "hand_range": [0, 100],
                "hand_presets": list(HAND_PRESETS),
                "dry_run": self.dry_run,
                "hand_profile": self.bridge.config.hand_profile,
                "camera_profile": self.bridge.config.camera_profile,
            },
        )

    def get_robot_state(self) -> RobotState:
        if not self.dry_run:
            state = self.bridge.read_physical_state()
            self.virtual_arm_q["left"] = np.asarray(state["left_arm_rad"], dtype=np.float64)
            self.virtual_arm_q["right"] = np.asarray(state["right_arm_rad"], dtype=np.float64)
            self.virtual_hand_u8["left"] = [float(v) for v in state["left_hand_u8"]]
            self.virtual_hand_u8["right"] = [float(v) for v in state["right_hand_u8"]]
            self.virtual_hand_open["left"] = float(state["left_gripper_open"])
            self.virtual_hand_open["right"] = float(state["right_gripper_open"])
        ee = self.kinematics.fk_ee_poses(self.virtual_arm_q["left"], self.virtual_arm_q["right"])
        ee["primary"] = ee["right"]
        zeros = np.zeros(7, dtype=np.float64)
        return RobotState(
            joint_positions={
                "left": self.virtual_arm_q["left"].copy(),
                "right": self.virtual_arm_q["right"].copy(),
                "primary": self.virtual_arm_q["right"].copy(),
            },
            joint_velocities={"left": zeros, "right": zeros, "primary": zeros},
            end_effector_poses=ee,
            gripper_positions={
                "left": self.virtual_hand_open["left"],
                "right": self.virtual_hand_open["right"],
                "primary": self.virtual_hand_open["right"],
            },
            base_frame=BASE_FRAME,
            joint_names={"left": L_ARM, "right": R_ARM, "primary": R_ARM},
            timestamp_s=float(self.bridge.transport.read_snapshot().now_s),
            embodiment="robosuite",
        )

    def localize_object(
        self,
        query: str,
        *,
        camera_name: str | None = None,
        target_frame: str | None = None,
    ) -> LocalizationResult:
        del camera_name, target_frame
        try:
            rgb, depth = self._get_live_rgbd()
            det = self.perception.locate_object(
                rgb,
                depth,
                self.intrinsics,
                self.camera_to_base,
                query,
                depth_scale=self.depth_scale,
            )
        except Exception as exc:
            return LocalizationResult(
                ok=False,
                segmentation=None,
                error=ApiError(ErrorCode.PERCEPTION_FAILED, str(exc)),
            )

        pose = Pose(
            position=det.center.copy(),
            quaternion_wxyz=np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64),
            frame=BASE_FRAME,
        )
        geom = ObjectGeometry(pose=pose, extents=det.size_xyz.copy(), point_count=det.point_count)
        return LocalizationResult(
            ok=True,
            segmentation=None,
            geometry=geom,
            diagnostics=det.to_dict(),
        )

    def _interpolate_waypoints(self, start_14: np.ndarray, goal_14: np.ndarray) -> list[list[float]]:
        max_step = max(1e-4, self.bridge.config.max_joint_step_rad * 0.85)
        max_delta = float(np.max(np.abs(goal_14 - start_14)))
        n_steps = max(1, int(math.ceil(max_delta / max_step)))
        waypoints: list[list[float]] = []
        for i in range(1, n_steps + 1):
            frac = i / float(n_steps)
            wp = (1.0 - frac) * start_14 + frac * goal_14
            for idx, (val, (lo, hi)) in enumerate(zip(wp, ARM_JOINT_LIMITS_RAD)):
                if not (lo <= float(val) <= hi):
                    raise ValueError(f"规划航点关节 {idx}={val:.3f} 超出真机安全限位 [{lo}, {hi}]")
            waypoints.append([float(v) for v in wp])
        return waypoints

    def move_to_pose(
        self,
        target_pose: Pose | dict,
        *,
        tolerance: float = 0.015,
        max_steps: int = 150,
        arm: str = "right",
    ) -> ExecutionResult:
        del max_steps
        side = _normalize_arm(arm)
        pose = _coerce_pose(target_pose)
        ok_ik, q_goal_7, err_m = self.kinematics.solve_arm_ik(
            side,
            pose,
            self.virtual_arm_q[side],
            tolerance=tolerance,
        )
        if not ok_ik:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.FAILED,
                steps_executed=0,
                final_errors={"position_m": err_m},
                error=ApiError(ErrorCode.IK_FAILED, f"{side} 臂真机 IK 未收敛（残差 {err_m:.4f} m）"),
            )

        start_14 = np.concatenate([self.virtual_arm_q["left"], self.virtual_arm_q["right"]])
        goal_14 = start_14.copy()
        if side == "left":
            goal_14[0:7] = q_goal_7
        else:
            goal_14[7:14] = q_goal_7
        waypoints = self._interpolate_waypoints(start_14, goal_14)
        if self.safety_zone is not None:
            # 抓取目标点允许指尖贴近桌面 +1.5cm，但腕部/前臂/肘部仍强制留足完整安全裕量
            ok_clr, msg_clr = self.kinematics.validate_arm_trajectory_clearance(
                side,
                waypoints,
                self.safety_zone,
                tcp_z_margin_override=0.015,
            )
            if not ok_clr:
                return ExecutionResult(
                    ok=False,
                    status=ExecutionStatus.FAILED,
                    steps_executed=0,
                    final_errors={"position_m": err_m},
                    error=ApiError(ErrorCode.EXECUTION_FAILED, f"桌面禁入区碰撞拦截：{msg_clr}"),
                )

        if self.dry_run:
            # 显式验证默认只读互锁确实拦截下发（command_publish_count 必须保持 0）
            probe = self.bridge.publish_arm_step(waypoints[0])
            self.interlock_checks.append({"op": "move_to_pose", "arm": side, "ok": probe.ok, "code": probe.code})
            self.virtual_arm_q[side] = q_goal_7
        else:
            res = self.bridge.execute_arm_trajectory(waypoints, require_camera=True)
            if not res.ok:
                return ExecutionResult(
                    ok=False,
                    status=ExecutionStatus.FAILED,
                    steps_executed=res.steps_published,
                    final_errors={"position_m": err_m},
                    error=ApiError(ErrorCode.EXECUTION_FAILED, f"{res.code}: {res.message}"),
                )
            self.virtual_arm_q[side] = q_goal_7

        self.planned_actions.append(
            PlannedAction(
                kind="move_to_pose",
                arm=side,
                details={
                    "target_pos": [round(float(v), 4) for v in pose.position],
                    "ik_error_m": round(err_m, 5),
                    "waypoints": len(waypoints),
                },
            )
        )
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=len(waypoints),
            final_errors={"position_m": err_m},
        )

    def set_hand_fingers(
        self,
        fingers_6,
        *,
        arm: str = "right",
        duration_s: float = 0.55,
    ) -> ExecutionResult:
        """6 维逐指控制真机强脑手：`[thumb, thumb_aux, index, middle, ring, pinky]`（0=张开, 100=闭合），也支持按手指名传字典。"""
        del duration_s
        try:
            arm_name = _normalize_arm(arm)
            cmd_6 = coerce_qiangnao_6(fingers_6, fallback=self.virtual_hand_u8[arm_name])
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )

        phys_l = cmd_6 if arm_name == "left" else list(self.virtual_hand_u8["left"])
        phys_r = cmd_6 if arm_name == "right" else list(self.virtual_hand_u8["right"])
        ros_l, ros_r = physical_to_ros_hands(phys_l, phys_r, hand_profile=self.bridge.config.hand_profile)

        if self.dry_run:
            probe = self.bridge.set_physical_hands(phys_l, phys_r)
            self.interlock_checks.append(
                {"op": "set_hand_fingers", "arm": arm_name, "ok": probe.ok, "code": probe.code}
            )
            self.virtual_hand_u8[arm_name] = list(cmd_6)
            self.virtual_hand_open[arm_name] = qiangnao_6_to_normalized_open(cmd_6)
        else:
            res = self.bridge.set_physical_hands(phys_l, phys_r, require_camera=True)
            if not res.ok:
                return ExecutionResult(
                    ok=False,
                    status=ExecutionStatus.FAILED,
                    steps_executed=0,
                    error=ApiError(ErrorCode.EXECUTION_FAILED, f"{res.code}: {res.message}"),
                )
            self.virtual_hand_u8[arm_name] = list(cmd_6)
            self.virtual_hand_open[arm_name] = qiangnao_6_to_normalized_open(cmd_6)

        self.planned_actions.append(
            PlannedAction(
                kind="hand_fingers",
                arm=arm_name,
                details={
                    "physical_cmd_6": [int(round(v)) for v in cmd_6],
                    "ros_left_6": ros_l,
                    "ros_right_6": ros_r,
                    "hand_profile": self.bridge.config.hand_profile,
                },
            )
        )
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=1,
            diagnostics={
                "arm": arm_name,
                "channels": list(QIANGNAO_CHANNEL_NAMES),
                "qiangnao_cmd_6": [int(round(v)) for v in cmd_6],
                "ros_left_6": ros_l,
                "ros_right_6": ros_r,
            },
        )

    def set_hand_preset(
        self,
        preset: str,
        open_level: float = 0.0,
        *,
        arm: str = "right",
        duration_s: float = 0.55,
    ) -> ExecutionResult:
        """按命名手型预设（cube_grasp / bag_tripod / pinch / flat_spread）设置 6 维灵巧手。"""
        try:
            cmd_6 = normalized_open_to_qiangnao_6(open_level, preset=str(preset))
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        return self.set_hand_fingers(cmd_6, arm=arm, duration_s=duration_s)

    def get_hand_state(self, *, arm: str = "right") -> dict:
        """读取指定物理手当前 6 维手指状态（0..100）。"""
        arm_name = _normalize_arm(arm)
        if not self.dry_run:
            state = self.bridge.read_physical_state()
            self.virtual_hand_u8["left"] = [float(v) for v in state["left_hand_u8"]]
            self.virtual_hand_u8["right"] = [float(v) for v in state["right_hand_u8"]]
            self.virtual_hand_open["left"] = float(state["left_gripper_open"])
            self.virtual_hand_open["right"] = float(state["right_gripper_open"])
        cur = [round(float(v), 2) for v in self.virtual_hand_u8[arm_name]]
        return {
            "arm": arm_name,
            "channels": list(QIANGNAO_CHANNEL_NAMES),
            "position_6": cur,
            "target_6": cur,
            "open_level": round(float(self.virtual_hand_open[arm_name]), 4),
        }

    def _set_gripper(self, side: str, open_level: float) -> ExecutionResult:
        return self.set_hand_preset("cube_grasp", open_level, arm=side)

    def open_gripper(self, arm: str = "right") -> ExecutionResult:
        return self._set_gripper(arm, 1.0)

    def close_gripper(self, arm: str = "right") -> ExecutionResult:
        return self._set_gripper(arm, 0.0)

    def set_gripper(self, open_level: float, *, arm: str = "right") -> ExecutionResult:
        return self._set_gripper(arm, float(np.clip(open_level, 0.0, 1.0)))

    def go_home(self, arm: str = "right") -> ExecutionResult:
        side = _normalize_arm(arm)
        start_14 = np.concatenate([self.virtual_arm_q["left"], self.virtual_arm_q["right"]])
        goal_14 = start_14.copy()
        home_q = SAFE_TRANSIT_QPOS[side]["reach_high"] if self.safety_zone is not None else HOME_ARM_QPOS[side]
        if side == "left":
            goal_14[0:7] = home_q
        else:
            goal_14[7:14] = home_q
        waypoints = self._interpolate_waypoints(start_14, goal_14)
        if self.safety_zone is not None:
            ok_clr, msg_clr = self.kinematics.validate_arm_trajectory_clearance(side, waypoints, self.safety_zone)
            if not ok_clr:
                return ExecutionResult(
                    ok=False,
                    status=ExecutionStatus.FAILED,
                    steps_executed=0,
                    error=ApiError(ErrorCode.EXECUTION_FAILED, f"桌面禁入区碰撞拦截：{msg_clr}"),
                )
        if self.dry_run:
            probe = self.bridge.publish_arm_step(waypoints[0])
            self.interlock_checks.append({"op": "go_home", "arm": side, "ok": probe.ok, "code": probe.code})
            self.virtual_arm_q[side] = home_q.copy()
        else:
            res = self.bridge.execute_arm_trajectory(waypoints, require_camera=False)
            if not res.ok:
                return ExecutionResult(
                    ok=False,
                    status=ExecutionStatus.FAILED,
                    steps_executed=res.steps_published,
                    error=ApiError(ErrorCode.EXECUTION_FAILED, res.message),
                )
            self.virtual_arm_q[side] = home_q.copy()
        self.planned_actions.append(PlannedAction(kind="go_home", arm=side, details={"waypoints": len(waypoints)}))
        return ExecutionResult(ok=True, status=ExecutionStatus.SUCCESS, steps_executed=len(waypoints))

    def build_registry(self) -> ToolRegistry:
        reg = ToolRegistry(
            shared_public_names=SHARED_PUBLIC_TOOL_NAMES | {"set_hand_fingers", "set_hand_preset", "get_hand_state"}
        )
        reg.add("get_task_context", self.get_task_context, layer="context", capability="read", public=True)
        reg.add("get_robot_state", self.get_robot_state, layer="state", capability="read", public=True)
        reg.add("localize_object", self.localize_object, layer="perception", capability="read", public=True)
        reg.add("move_to_pose", self.move_to_pose, layer="control", capability="act", public=True)
        reg.add("open_gripper", self.open_gripper, layer="control", capability="act", public=True)
        reg.add("close_gripper", self.close_gripper, layer="control", capability="act", public=True)
        reg.add("set_gripper", self.set_gripper, layer="control", capability="act", public=True)
        reg.add("set_hand_fingers", self.set_hand_fingers, layer="dexterous_hand", capability="act", public=True)
        reg.add("set_hand_preset", self.set_hand_preset, layer="dexterous_hand", capability="act", public=True)
        reg.add("get_hand_state", self.get_hand_state, layer="state", capability="read", public=True)
        reg.add("go_home", self.go_home, layer="control", capability="act", public=True)
        return reg


class _StaticSnapshotTransport:
    def __init__(self, snapshot: KuavoLiveSnapshot) -> None:
        self._snapshot = snapshot

    def read_snapshot(self) -> KuavoLiveSnapshot:
        return self._snapshot

    def publish_arm_deg(self, joints_14_deg: list[float]) -> None:
        raise AssertionError("离线 Dry-Run 不应触达 publish_arm_deg")

    def publish_hand_u8(self, ros_left_6: list[int], ros_right_6: list[int]) -> None:
        raise AssertionError("离线 Dry-Run 不应触达 publish_hand_u8")


class PrecomputedBboxSegmenter:
    """使用离线 VLM（如 Cosmos-Reason2-2B）预先定位的 2D 框做确定性掩码细化。"""

    def __init__(self, bboxes_by_kind: dict[str, list[int]]) -> None:
        self.bboxes = dict(bboxes_by_kind)

    def segment(self, rgb: np.ndarray, prompt: str) -> tuple[np.ndarray, float]:
        from pipeline.aspire.vlm_perception_server import bbox_to_refined_mask

        key = prompt.lower()
        if any(tok in key for tok in ("orange", "foam", "block", "cube", "橙", "泡棉", "方块")):
            bbox = self.bboxes["block"]
        elif any(tok in key for tok in ("box", "cardboard", "bin", "纸盒", "盒")):
            bbox = self.bboxes["box"]
        else:
            raise ValueError(f"未配置提示词 {prompt!r} 的离线检测框")
        mask = bbox_to_refined_mask(rgb, bbox, prompt)
        return mask, 0.92


def synthesize_plane_depth(
    intrinsics: CameraIntrinsics,
    camera_to_base: np.ndarray,
    *,
    table_z_base: float = -0.02,
    box_bbox: list[int] | None = None,
    box_height_m: float = 0.128,
    block_bbox: list[int] | None = None,
    block_height_m: float = 0.056,
) -> np.ndarray:
    """当真实 Bag 缺少深度话题时，按桌面平面几何合成射线求交深度图用于离线 Dry-Run 验证。"""
    h, w = intrinsics.height, intrinsics.width
    u, v = np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64))
    dirs_opt = np.stack([(u - intrinsics.cx) / intrinsics.fx, (v - intrinsics.cy) / intrinsics.fy, np.ones_like(u)], axis=-1)
    r = camera_to_base[:3, :3]
    origin_z = float(camera_to_base[2, 3])
    dir_z = dirs_opt[..., 0] * r[2, 0] + dirs_opt[..., 1] * r[2, 1] + dirs_opt[..., 2] * r[2, 2]

    def _intersect(plane_z: float) -> np.ndarray:
        safe = np.where(dir_z < -1e-4, dir_z, -1e-4)
        t = (plane_z - origin_z) / safe
        return np.clip(t, 0.20, 2.50).astype(np.float32)

    depth = _intersect(table_z_base)
    if box_bbox is not None:
        x1, y1, x2, y2 = box_bbox
        # 纸盒占据桌面至 +box_height_m，像素中值高度取半高附近以还原中心与高度
        ys = np.linspace(box_height_m, 0.01, max(1, y2 - y1))[:, None]
        patch = _intersect(table_z_base + box_height_m * 0.5)
        depth[y1:y2, x1:x2] = np.clip(patch[y1:y2, x1:x2] - (ys - box_height_m * 0.5) * 0.35, 0.25, 2.0)
    if block_bbox is not None:
        x1, y1, x2, y2 = block_bbox
        depth[y1:y2, x1:x2] = _intersect(table_z_base + block_height_m * 0.5)[y1:y2, x1:x2]
    return depth


def dry_run_on_real_eval_clip(
    robot_xml: Path,
    hand_xml: Path,
    program_path: Path,
    frames_dir: Path,
    cosmos_eval_json: Path,
    clip_ids: list[str],
) -> list[dict[str, Any]]:
    from PIL import Image

    code = program_path.read_text(encoding="utf-8")
    eval_data = json.loads(cosmos_eval_json.read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in eval_data["clips"]}
    kin = KuavoKinematicsSolver(robot_xml, hand_xml)
    intr = CameraIntrinsics(fx=605.0, fy=605.0, cx=319.5, cy=239.5, width=640, height=480)
    # 与实机头部 D435i 大俯视视角一致（桌面中心位于机器人正前方 ~0.50 m）
    cam_to_base = kuavo_head_camera_to_base(
        head_yaw_rad=0.0,
        head_pitch_rad=0.0,
        head_mount_pos=np.array([0.16, 0.0, 0.62], dtype=np.float64),
        cam_offset_in_head=np.array([0.04, 0.0, 0.02], dtype=np.float64),
        base_tilt_deg=58.0,
    )

    reports = []
    for cid in clip_ids:
        clip = by_id[cid]
        rgb = np.asarray(Image.open(frames_dir / f"{cid}_start.jpg").convert("RGB"))
        blk_bb = clip["block"]["bbox_xyxy"]
        box_bb = clip["box"]["bbox_xyxy"]
        depth = synthesize_plane_depth(intr, cam_to_base, box_bbox=box_bb, block_bbox=blk_bb)

        snap = KuavoLiveSnapshot(
            now_s=100.0,
            arm_state=StreamSample(99.98, np.concatenate([HOME_ARM_QPOS["left"], HOME_ARM_QPOS["right"]]).tolist()),
            dexhand_state=StreamSample(99.98, [10, 70, 0, 0, 0, 0, 10, 70, 0, 0, 0, 0]),
            motor_error_code=StreamSample(99.99, [0.0] * 28),
            head_rgb=StreamSample(99.97, rgb),
            head_depth=StreamSample(99.97, depth),
        )
        bridge = KuavoRealBridge(
            _StaticSnapshotTransport(snap),
            KuavoBridgeConfig(
                allow_physical_motion=False,
                camera_profile="swapped_wrists",
                hand_profile="swapped_hands",
            ),
        )
        perc = RealScenePerception(PrecomputedBboxSegmenter({"block": blk_bb, "box": box_bb}))
        adapter = KuavoRealAspireAdapter(bridge, perc, kin, intr, cam_to_base, dry_run=True)
        exec_res = ProgramExecutor(adapter.build_registry()).execute_program(code)
        arms_used = sorted({a.arm for a in adapter.planned_actions})
        expected_arm = "left" if clip["hand"] == "physical_left" else "right"
        reports.append({
            "clip_id": cid,
            "expected_arm": expected_arm,
            "arms_planned": arms_used,
            "arm_match": arms_used == [expected_arm],
            "program_ok": bool(exec_res.ok),
            "program_error": exec_res.error,
            "planned_action_count": len(adapter.planned_actions),
            "total_waypoints": sum(a.details.get("waypoints", 0) for a in adapter.planned_actions),
            "all_interlocks_blocked": all((not c["ok"]) and c["code"] == "safety_interlock" for c in adapter.interlock_checks),
            "command_publish_count": bridge.command_publish_count,
        })
    return reports


def main() -> None:
    parser = argparse.ArgumentParser(description="用真实 Kuavo 画面与 Cosmos 定位对 ASPIRE 控制程序执行只读 Dry-Run")
    parser.add_argument("robot_xml", type=Path)
    parser.add_argument("--hand", type=Path, required=True)
    parser.add_argument("--program", type=Path, required=True)
    parser.add_argument("--frames-dir", type=Path, required=True)
    parser.add_argument("--cosmos-eval", type=Path, required=True)
    parser.add_argument("--clips", nargs="+", default=["A1", "A4", "B2", "C5"])
    args = parser.parse_args()
    reports = dry_run_on_real_eval_clip(
        args.robot_xml.resolve(),
        args.hand.resolve(),
        args.program.resolve(),
        args.frames_dir.resolve(),
        args.cosmos_eval.resolve(),
        args.clips,
    )
    print(json.dumps(reports, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
