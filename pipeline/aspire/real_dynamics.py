"""左臂左手的真机实测动态，供 MuJoCo 仿真选用（默认不启用）。

参数在 `real_dynamics_left.json`，来自 2026-12-30、12-31 的录包和逐级手指深度贴合：
- 手臂：指令延迟 → 一阶跟随，偏差小于摩擦死区时关节不动。用第二次录包的单关节往返加前 12 分钟抓取动作，
  和 2026-12-31 第 1–4 关节三档速度往返（最快 0.4 rad/s）一起拟合，两批权重相等。没参与拟合的录包上，手心误差（均方根）
  慢动作运动时 6.9–8.4 mm、停住时 4.8–10.1 mm，快动作 6.4–7.7 mm。
- 手指：六路指令到关节角的实测对应、指令延迟、手相对腕部的安装偏差、两节连杆、拇指不可被顶动。
- 接触：四指限矩和接触时间常数由 9 次抓取反推，不是力学实测，检验见 `real_grasp_replay.py`。
未包含：右侧、泡棉软硬、摩擦系数、近桌高度偏差。中指到小指没有实测，按食指处理。
"""

from __future__ import annotations

import json
from collections import deque
import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

PARAMS_PATH = Path(__file__).with_name("real_dynamics_left.json")


def add_finger_linkage(robot, params: dict | None = None) -> None:
    """四指每指一个电机，经连杆同时带动两节。让末节角随近节角走，不能单独被顶弯。"""
    h = (params or json.loads(PARAMS_PATH.read_text(encoding="utf-8")))["hand"]
    curve = np.polynomial.polynomial.polyfit(h["finger_mcp_rad"], h["finger_pip_rad"], 3)
    text = " ".join(f"{v:.6g}" for v in [*curve, 0.0])
    equality = robot.find("equality")
    if equality is None:
        equality = ET.SubElement(robot, "equality")
    for name in ("index", "middle", "ring", "little"):
        ET.SubElement(equality, "joint", name=f"l_{name}_linkage", joint1=f"l_{name}PIP",
                      joint2=f"l_{name}MCP", polycoef=text, solref="0.005 1")


def moved_hand(move=None) -> dict:
    """读实测参数。手的安装位姿是经左腕相机量的，相机外参重新标定后，手要跟着同样移动。

    move 是第 7 连杆系里的 3×4 刚体变换，为空时不动。
    """
    params = json.loads(PARAMS_PATH.read_text(encoding="utf-8"))
    if move is not None:
        move, h = np.array(move, float), params["hand"]
        turn = Rotation.from_matrix(move[:, :3])
        h["shell_moved"] = move.tolist()
        h["mount_shift_m"] = (turn.apply(h["mount_shift_m"]) + move[:, 3]).tolist()
        h["mount_rotvec_rad"] = (turn * Rotation.from_rotvec(h["mount_rotvec_rad"])).as_rotvec().tolist()
    return params


class LeftRealDynamics:
    """按仿真步推进。`data.ctrl` 对外始终是期望指令，只在积分的一步内换成滞后后的值。"""

    def __init__(self, model: mujoco.MjModel, arm_ctrl, finger_ctrl, params: dict | None = None):
        p = params or json.loads(PARAMS_PATH.read_text(encoding="utf-8"))
        self.model, self.arm, self.fingers = model, np.asarray(arm_ctrl), np.asarray(finger_ctrl)
        self.dt = float(model.opt.timestep)
        a = p["arm"]
        delay, tau = np.array(a["delay_s"]), np.array(a["tau_s"])
        self.band, self.bias = np.array(a["friction_band_rad"]), np.array(a["bias_rad"])
        # 仿真位置伺服自带 kv/kp 的滞后，先从实测值里扣掉，时间常数不够扣时再扣延迟。
        servo = -model.actuator_biasprm[self.arm, 2] / model.actuator_gainprm[self.arm, 0]
        self.tau = np.maximum(tau - servo, 0.01)
        self.arm_delay = np.rint(np.maximum(delay - np.maximum(servo - tau + 0.01, 0), 0) / self.dt).astype(int)
        h = p["hand"]
        self.level = np.array(h["level"], dtype=float)
        self.mcp, self.pip = np.array(h["finger_mcp_rad"]), np.array(h["finger_pip_rad"])
        self.thumb_slope, self.thumb_zero = h["thumb_mcp_rad_per_level"], h["thumb_mcp_zero_rad"]
        self.cmc = float(h["thumb_cmc_rad_at_100"])
        d = np.array(h["delay_s"])[[1, 0, 2, 2, 3, 3, 4, 4, 5, 5]]
        self.finger_delay = np.rint(d / self.dt).astype(int)
        self._apply_hand(h)
        self._apply_contact(p["contact"])
        # 质量和安装位置都改过，子树质量、等效惯量等派生量要重算。
        mujoco.mj_setConst(model, mujoco.MjData(model))
        self.history: deque = deque(maxlen=int(max(self.arm_delay.max(), self.finger_delay.max())) + 1)
        self.y: np.ndarray | None = None

    def _apply_hand(self, h: dict) -> None:
        m = self.model
        rot, shift = Rotation.from_rotvec(h["mount_rotvec_rad"]), np.array(h["mount_shift_m"])
        wrist = m.body("zarm_l7_link").id
        for name in ("l_palm", "l_thumb_prox", "l_Index_prox", "l_middle_prox", "l_ring_prox", "l_little_prox"):
            b = m.body(name).id
            if m.body_parentid[b] != wrist:
                raise ValueError(f"{name} 不是左腕的直接子部件，安装偏差不能套用")
            m.body_pos[b] = rot.apply(m.body_pos[b]) + shift
            m.body_quat[b] = (rot * Rotation.from_quat(m.body_quat[b], scalar_first=True)).as_quat(scalar_first=True)
        if "shell_moved" in h:  # 腕部外壳网格里带着手的外形，不跟着移动会在左腕画面里露出来
            move = np.array(h["shell_moved"])
            turn = Rotation.from_matrix(move[:, :3])
            for g in np.flatnonzero(m.geom_bodyid == wrist):
                m.geom_pos[g] = turn.apply(m.geom_pos[g]) + move[:, 3]
                m.geom_quat[g] = (turn * Rotation.from_quat(m.geom_quat[g], scalar_first=True)).as_quat(scalar_first=True)
        for act in self.fingers:
            m.jnt_range[m.actuator_trnid[act, 0]] = m.actuator_ctrlrange[act] = (-0.35, 2.2)
        k = float(h["thumb_stiffness_scale"])
        for act in self.fingers[:2]:
            m.actuator_gainprm[act, 0] *= k
            m.actuator_biasprm[act, 1] *= k
            m.actuator_biasprm[act, 2] *= k**0.5
            m.actuator_forcerange[act] *= max(1.0, k / 3)

        # 原模型的腕部质量已含整只手，手指又单独计一次。按现场描述文件的整手总量改回。
        ratio = float(h["wrist_link_mass_kg"]) / m.body_mass[wrist]
        m.body_mass[wrist] *= ratio
        m.body_inertia[wrist] *= ratio

    def _apply_contact(self, c: dict) -> None:
        m, limit = self.model, float(c["finger_torque_limit_nm"])
        m.actuator_forcerange[self.fingers[2:]] = (-limit, limit)
        for g in range(m.ngeom):
            name = m.geom(g).name
            if name == "foam_block" or (name.lower().startswith("l_") and name.endswith("_contact")):
                m.geom_solref[g, 0] = float(c["solref_time_s"])

    def finger_targets(self, cmd_6) -> np.ndarray:
        """六路指令（0–100）→ 仿真 10 关节角。超出实测的 0–70 级时按端点取值。"""
        c = np.asarray(cmd_6, dtype=float)
        out = [self.cmc * c[1] / 100, self.thumb_zero + self.thumb_slope * c[0]]
        for v in c[2:]:
            out += [np.interp(v, self.level, self.mcp), np.interp(v, self.level, self.pip)]
        return np.array(out)

    def finger_reading(self, q_10) -> list[float]:
        """仿真关节角 → 六路读数，与 `finger_targets` 互逆（0–70 级内）。"""
        q = np.asarray(q_10, dtype=float)
        r = [(q[1] - self.thumb_zero) / self.thumb_slope, q[0] / self.cmc * 100]
        r += [np.interp(q[i] + q[i + 1], self.mcp + self.pip, self.level) for i in (2, 4, 6, 8)]
        return [round(float(v), 2) for v in np.clip(r, 0, 100)]

    def reset(self) -> None:
        self.history.clear()
        self.y = None

    def step(self, data: mujoco.MjData) -> None:
        want = data.ctrl.copy()
        arm, fingers = want[self.arm], want[self.fingers]
        if self.y is None:
            self.y = data.qpos[self.model.jnt_qposadr[self.model.actuator_trnid[self.arm, 0]]].copy()
        self.history.append((arm, fingers))
        n = len(self.history) - 1
        past = np.array([self.history[max(n - d, 0)][0][j] for j, d in enumerate(self.arm_delay)])
        e = past - self.bias - self.y
        self.y += self.dt / self.tau * np.sign(e) * np.maximum(np.abs(e) - self.band, 0)
        data.ctrl[self.arm] = self.y
        data.ctrl[self.fingers] = [self.history[max(n - d, 0)][1][j] for j, d in enumerate(self.finger_delay)]
        mujoco.mj_step(self.model, data)
        data.ctrl[:] = want
