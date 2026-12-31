"""手臂伸出时机身的小幅移动，供仿真选用（场景 case 带 `body_sway` 时启用）。

依据 2026-12-30 和 12-31 的实测：双脚不动，用腿部编码器推算机身位置，12-31 的推算与头部画面里标定板的
位移方向一致、大小接近。左臂前伸时机身后移，12-30 约 1–3 mm，12-31 约 6–15 mm。编码器还推算出约 0.3° 的
后仰，但只有 12-31 的画面支持，12-30 的不支持，所以从 0 开始随机。
12-31 途中机身还向右转了约 0.3°，手臂收回后没有复原。
机身跟随的快慢没有实测。

机身做成真正的关节，每步直接给定位置和速度。夹着的方块由摩擦带着走，不会因为机身瞬移而滑开。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

JOINTS = (("sway_x", "slide", "1 0 0"), ("sway_pitch", "hinge", "0 1 0"), ("sway_yaw", "hinge", "0 0 1"))
ARM_DOWN = np.array([0.149, 0.010, -0.019, -0.418, 0.0, 0.0, 0.0])  # 桌面平面都在垂臂时测，以此为零点
PITCH_FULL_KGM = 0.3  # 重心矩超过它以后，后仰基本不再增加
DRIFT_S = 1.5


def add_sway_joints(base: ET.Element) -> None:
    """等效惯量取得很大，手臂和接触的反力推不动机身。"""
    for name, kind, axis in JOINTS:
        ET.SubElement(base, "joint", name=name, type=kind, axis=axis, armature="100000", limited="false",
                      damping="0", frictionloss="0", stiffness="0")


def sample_sway(rng) -> dict:
    """范围覆盖两天的实测值。"""
    return {
        "back_m_per_kgm": float(rng.uniform(0.001, 0.011)),
        "lean_back_deg": float(rng.uniform(0.0, 0.40)),
        "lag_s": float(rng.uniform(0.3, 1.0)),
        # 站姿缓慢变化，手臂收回也不恢复。在接近方块之前完成。
        "drift_back_m": float(rng.uniform(0.0, 0.005)),
        "drift_yaw_deg": float(np.clip(rng.normal(-0.1, 0.15), -0.4, 0.3)),
        "drift_start_s": float(rng.uniform(0.0, 2.0)),
    }


class BodySway:
    def __init__(self, model: mujoco.MjModel, arm_qpos, params: dict):
        self.model, self.arm_qpos, self.p = model, np.asarray(arm_qpos), params
        self.qpos = np.array([model.joint(n).qposadr.item() for n, *_ in JOINTS])
        self.dofs = np.array([model.joint(n).dofadr.item() for n, *_ in JOINTS])
        self.base, self.root = model.body("base_link").id, model.body("zarm_l1_link").id
        self.nominal = model.body_pos[self.base].copy(), Rotation.from_quat(
            model.body_quat[self.base], scalar_first=True).as_matrix()
        self.zero = 0.0
        data = mujoco.MjData(model)
        data.qpos[self.arm_qpos] = ARM_DOWN
        mujoco.mj_kinematics(model, data)
        mujoco.mj_comPos(model, data)
        self.zero = self.moment(data)
        self.reset()

    def reset(self) -> None:
        self.load: float | None = None  # 滞后后的重心矩
        self.clock: float | None = None  # 开始记录后才走

    def start(self) -> None:
        self.clock = 0.0

    def moment(self, data) -> float:
        """左臂重心相对垂臂时的前移，乘以左臂质量，单位 kg·m。data 须已算过 mj_comPos。"""
        ahead = data.xmat[self.base].reshape(3, 3)[:, 0] @ (data.subtree_com[self.root] - data.xpos[self.base])
        return float(ahead * self.model.body_subtreemass[self.root]) - self.zero

    def offsets(self, moment: float, drift: float = 1.0) -> np.ndarray:
        """机身相对垂臂站姿的 [前后 m, 俯仰 rad, 转向 rad]。前移、低头、左转为正。"""
        p = self.p
        return np.array([-p["back_m_per_kgm"] * max(moment, 0.0) - p["drift_back_m"] * drift,
                         -np.radians(p["lean_back_deg"]) * np.tanh(max(moment, 0.0) / PITCH_FULL_KGM),
                         np.radians(p["drift_yaw_deg"]) * drift])

    def carry_along(self, data, point, rotation):
        """data 里机身在原位，返回机身移动稳定后手的位置和朝向。规划时用。"""
        x, pitch, yaw = self.offsets(self.moment(data))
        origin, turn = self.nominal
        move = turn @ Rotation.from_euler("YZ", [pitch, yaw]).as_matrix() @ turn.T
        return origin + move @ (point - origin) + turn[:, 0] * x, move @ rotation

    def step(self, data) -> None:
        """在 mj_step 之前调用。"""
        dt, now = self.model.opt.timestep, self.moment(data)
        first = self.load is None
        self.load = now if first else self.load + dt / self.p["lag_s"] * (now - self.load)
        drift = 0.0
        if self.clock is not None:
            self.clock += dt
            w = np.clip((self.clock - self.p["drift_start_s"]) / DRIFT_S, 0.0, 1.0)
            drift = w * w * (3 - 2 * w)
        goal = self.offsets(self.load, drift)
        if first:
            data.qpos[self.qpos] = goal
        data.qvel[self.dofs] = (goal - data.qpos[self.qpos]) / dt
