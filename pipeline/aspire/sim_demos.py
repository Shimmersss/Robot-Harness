"""批量生成左手低桌抓方块入盒的仿真示范，导出训练数据集。不连接机器人，不占显卡训练机。

动作由仿真真值规划，全程连续，只在合拢和松手时停。真机左臂有 0.2–0.8 秒的滞后，这里按实测参数
提前下发指令，让手实际走过规划的路线，速度也限制在真机跟得上的范围。每回合随机变化位置、站位、
伸手时的机身移动、相机、关节读数误差、接触参数和画面。没成功或碰到桌面、盒壁的回合不导出。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.sim_demos --episodes 20 --name 试跑
"""

import argparse
import json
import tempfile
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

import av
import mujoco
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from pipeline.aspire.body_sway import sample_sway
from pipeline.aspire.export_sim_lerobot import TASK_TEXT, write_groot_v21, write_v3
from pipeline.aspire.kuavo_box_env import (HEAD_CAMERA, HEIGHT, LEFT_WRIST_CAMERA, RIGHT_WRIST_CAMERA, SIM_CAMERAS, WIDTH,
                                            KuavoBoxEnv, scene_spec)
from pipeline.aspire.left_pinch_skill import (CARRY_M, CENTER_ARM, CLOSE_STEPS, PRE_CLOSE, RELEASE_HAND, RELEASE_M,
                                              RELEASE_OFFSET, RETREAT_M, RETREAT_XY)
from pipeline.aspire.low_table_pinch import BACK_M, GRASP_Z_M, UP_M, PinchKinematics
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.real_dynamics import PARAMS_PATH
from pipeline.aspire.sim_appearance import camera_effects, hide_unseen, sample_look, set_clip
from pipeline.convert.bag_episode import FPS

ROOT = Path(__file__).resolve().parents[2]
# 关节速度上限，rad/s，低于 2026-12-07 遥操示范里实测到的峰值。第 2–4 关节跟随慢，再快指令与实测之差
# 会超过下位机的 0.25 rad 上限。
JOINT_SPEED = np.array([0.40, 0.27, 0.21, 0.27, 0.60, 0.60, 0.60])
MAX_GAP = 0.25
SMOOTH_S = 0.22  # 平滑时间，起停和拐角都由它决定
PLAN_DT = 0.01
RIGHT_REST = np.array([0.147, -0.012, 0.028, -0.41, 0.0, 0.0, 0.0])  # 真机垂臂的读数
# 搬运段的参考姿势：盒口上方、松手、退出。盒子上方有多组解，不指定的话有的回合肘部会伸直，示范也不一致。
ABOVE_ARM = np.array([-0.80, -0.05, -0.66, -0.84, -0.99, 0.0, 0.0])
DROP_ARM = np.array([-0.90, -0.08, -0.81, -0.62, -0.82, 0.0, 0.0])
AWAY_ARM = np.array([-0.53, 0.38, -0.61, -1.44, -0.85, 0.0, 0.0])
RELEASE_PULL_M = (0.0, 0.006, 0.012, 0.018, 0.024)
JOINT_ERROR = np.array([-0.020, 0, 0, -0.008, 0, 0, 0])  # 近桌推算偏高约 13 mm 时的读数误差


def _keep(new, old):
    """old 总要先算，随机数的消耗顺序才不变。"""
    return old if new is None else new


def _jitter_pose(matrix, rng, shift_m, turn_deg):
    pose = np.array(matrix, float)
    turn = Rotation.from_rotvec(np.radians(rng.normal(0, turn_deg, 3)))
    return np.c_[pose[:, :3] @ turn.as_matrix(), pose[:, 3] + rng.normal(0, shift_m, 3)].tolist()


def _mirror_left_camera(matrix):
    """右腕相机没有标定，按左腕镜像推出，画面方向与真机一致。"""
    pose = np.array(matrix, float)
    flip = np.diag([1.0, -1.0, 1.0])
    return np.c_[flip @ pose[:, :3] @ flip, flip @ pose[:, 3]].tolist()


def _sample_stance(rng, base) -> tuple[dict, dict, np.ndarray, np.ndarray]:
    """机器人每次站的位置不同。返回桌子、纸盒的参数，以及基座系里纸盒和方块的位置。

    范围覆盖两天的实测：桌沿 36.3–41.8 cm，桌子朝向 7.7° 和 −1.9°。桌面相对机身的倾斜和高度按
    2026-12-31 标定后的头部外参换算，范围写在场景配置里。桌沿再远，左臂就够不到桌上足够大的区域。
    """
    edge, yaw = float(rng.uniform(0.335, 0.44)), float(rng.uniform(-6.0, 12.0))
    stance = base["calibration"]["stance"]
    normal = np.array([rng.uniform(*stance["tilt_x"]), rng.normal(*stance["tilt_y"]), 1.0])
    normal /= np.linalg.norm(normal)
    table = {"plane_in_base": [*normal.tolist(), float(rng.uniform(*stance["down_m"]))], "near_edge_x_m": edge, "yaw_deg": yaw}
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    half_width = base["table"]["half_size_m"][1]

    def draw(low, high, margin):
        """只取整个物体都在桌面上的位置。"""
        for _ in range(1000):
            x, y = rng.uniform(low, high)
            if c * x + s * y >= edge + margin and abs(c * y - s * x) <= half_width - margin:
                return np.array([x, y])
        raise ValueError("桌面上没有够得到的位置")

    center = np.array(base["box"]["center_xy_base_m"])
    return table, {"yaw_deg": yaw + float(rng.normal(0, 4))}, draw(center - 0.025, center + 0.025, 0.13), \
        draw([0.455, 0.20], [0.545, 0.50], 0.045)


def sample_episode(seed: int, wide_stance: bool = True) -> dict:
    """一回合的全部随机量，以实测值为中心。

    wide_stance=True 使用 2026-12-31 的左臂标定和加宽的站位。
    wide_stance=False 是那之前的标定和范围，机身不动，用来复现那时的数据和评测场景。
    两种情况下其余随机量相同。
    """
    rng = np.random.default_rng(seed)
    profile = "left_760_cal1231" if wide_stance else "left_760"
    base = scene_spec({"profile": profile}).profile
    a, b, c, d = base["table"]["plane_in_base"]
    normal = np.array([a, b, c]) + [*np.tan(np.radians(rng.normal(0, 0.4, 2))), 0]
    normal /= np.linalg.norm(normal)
    wrist = base["left_wrist_camera"]
    overrides = {
        "table": {"plane_in_base": [*normal.tolist(), d + float(rng.normal(0, 0.004))],
                  "near_edge_x_m": 0.365 + float(rng.uniform(-0.02, 0.01)), "yaw_deg": 7.7 + float(rng.normal(0, 2.5))},
        "block": {"half_size_m": (np.array(base["block"]["half_size_m"]) + rng.normal(0, 0.0004, 3)).tolist(),
                  "mass_kg": float(rng.uniform(0.02, 0.06))},
        "box": {"height_m": float(rng.uniform(0.084, 0.096)), "yaw_deg": 7.5 + float(rng.normal(0, 4)),
                "mass_kg": float(rng.uniform(0.12, 0.35))},
        "head": {"camera_optical_in_zhead2": _jitter_pose(base["head"]["camera_optical_in_zhead2"], rng, 0.004, 0.6),
                 "focal_px": base["head"]["focal_px"] * float(rng.normal(1, 0.008))},
        "left_wrist_camera": {"optical_in_l7": _jitter_pose(wrist["optical_in_l7"], rng, 0.003, 0.8),
                              "focal_px": wrist["focal_px"] * float(rng.normal(1, 0.008))},
    }
    if wide_stance:
        stance_rng = np.random.default_rng([seed, 2])
        table, box, box_at, block_at = _sample_stance(stance_rng, base)
        overrides["table"], overrides["box"] = table, overrides["box"] | box
    case = {"id": f"sim-left-{seed:06d}", "profile": profile, "expected_arm": "left", "overrides": overrides,
            "look": sample_look(rng)}
    scene = scene_spec(case)
    box_base = np.array(base["box"]["center_xy_base_m"]) + rng.uniform(-0.02, 0.02, 2)
    case.update(block_xy=scene.world_xy(rng.uniform(0.455, 0.535), rng.uniform(0.20, 0.50)),
                block_yaw_deg=float(rng.uniform(-35, 35)), box_xy=scene.world_xy(*box_base))
    if wide_stance:
        box_base = box_at
        case.update(block_xy=scene.world_xy(*block_at), box_xy=scene.world_xy(*box_at), body_sway=sample_sway(stance_rng))
    offset, joint_error = np.zeros(7), None
    if wide_stance:  # 规划和物理都用真实关节角，读数和指令再减去标定出的偏差
        offset = np.array(base["calibration"]["reading_to_true_rad"])
        joint_error = (-offset + stance_rng.normal(0, base["calibration"]["reading_spread_rad"])).tolist()
    wobble = np.cos(rng.uniform(0, np.pi)), rng.normal(0, 1, 2)
    return {
        "seed": seed, "case": case,
        "start_arm": (CENTER_ARM + rng.normal(0, 0.05, 7) * [1, 1, 1, 1, 1, 0.6, 0.6] + offset).tolist(),
        "hover_shift_m": [float(rng.normal(0, 0.007)), float(rng.normal(0, 0.010)), float(rng.uniform(-0.008, 0.015))],
        "grasp_shift_m": [float(v) for v in np.clip(wobble[1] * 0.0015, -0.003, 0.003)],
        "release_base": (box_base + RELEASE_OFFSET + rng.uniform(-0.012, 0.012, 2)).tolist(),
        "carry_m": CARRY_M + float(rng.uniform(-0.01, 0.02)),
        "pace": float(rng.uniform(0.8, 1.05)),
        # 旧标定下近桌偏差的来源没分清，读数误差的大小和方向都放宽。
        "joint_error": _keep(joint_error, (JOINT_ERROR * rng.uniform(-0.4, 1.5) + rng.normal(0, 0.003, 7)).tolist()),
        "friction": float(rng.uniform(0.8, 1.3)),
        # 单关节实测的滞后偏大：2026-12-07 遥操示范拟合出的第 2–4 关节只有它的 55–75%，静止偏差也不同。
        "lag": [float(rng.uniform(0.5, 1.15)), float(rng.uniform(0.85, 1.15))],
        "bias_rad": rng.normal(0, 0.012, 7).tolist(),
    }


def add_variant(ep: dict, kind: str) -> dict:
    """在普通回合上加一种纠偏起点。用单独的随机流，不改动原来的随机量。

    off：接近时手偏了或转偏了，再对准。midway：从桌面上方的任意姿势开始。miss：合拢抓空，张开抬起后重抓。
    """
    rng = np.random.default_rng([ep["seed"], 3])
    variant = {"kind": kind}
    if kind == "off":
        angle, turned = rng.uniform(0, 2 * np.pi), rng.random() < 0.5
        shift = rng.uniform(0.015, 0.040) * np.array([np.cos(angle), np.sin(angle)])
        turn = rng.choice([-1, 1]) * rng.uniform(10, 25)
        variant.update(shift_m=shift.tolist(), turn_deg=float(turn if turned else 0.0), up_m=float(rng.uniform(0.045, 0.09)))
    elif kind == "midway":
        variant.update(xy_base_m=[float(rng.uniform(0.42, 0.54)), float(rng.uniform(0.20, 0.46))],
                       up_m=float(rng.uniform(0.14, 0.21)), turn_deg=float(rng.uniform(-30, 30)))
    elif kind == "miss":  # 左右偏开，或者合拢得太高。停在方块后面不行，手指合拢时会往前扫到方块
        high, left = rng.random() < 0.5, rng.random() < 0.5
        side, low = float(rng.uniform(0.040, 0.060) if left else rng.uniform(-0.080, -0.065)), float(rng.uniform(0.060, 0.075))
        variant.update(back_m=float(rng.uniform(0.0, 0.02)), side_m=0.0 if high else side, low_m=low if high else GRASP_Z_M)
    else:
        raise ValueError(f"未知的纠偏类型 {kind}")
    return {**ep, "variant": variant}


class Planner:
    """把捏合点路线变成随时间变化的关节角。坐标都在世界系，高度从桌面算起。"""

    def __init__(self, env, episode):
        self.env, self.ep, self.scene = env, episode, env.scene
        self.kin = PinchKinematics(env)
        self.block = np.array([*env.data.body("foam_block").xpos[:2], self.scene.block_half[2]])
        yaw = np.radians(episode["case"]["block_yaw_deg"])
        self.yaw = (yaw + np.pi / 4) % (np.pi / 2) - np.pi / 4
        self.worst_m = 0.0
        self.variant = episode.get("variant") or {"kind": None}
        self.recover_s = None  # 接近段里开始纠偏的时刻

    def _at(self, back, up, side=0.0):
        c, s = np.cos(self.yaw), np.sin(self.yaw)
        return self.block + [-c * back - s * side, -s * back + c * side, up]

    def _solve(self, point, seed, turn=0.0):
        """抓取段：手掌朝下、跟随方块转角，腕部三轴固定。"""
        q, error = self.kin.solve(point + [0, 0, self.scene.table_height], self.yaw + turn, seed, 4, 60.0)
        self.worst_m = max(self.worst_m, error)
        return q

    def _near(self, point, posture):
        """搬运段：捏合点到位即可，关节角尽量靠近参考姿势，末两轴保持抓取时的值。"""
        goal = point + [0, 0, self.scene.table_height]
        def arm(x):
            return np.r_[x, self.kin.wrist[1:]]

        found = least_squares(lambda x: np.r_[60 * (self.kin.point(arm(x)) - goal), 0.2 * (x - posture[:5])],
                              posture[:5], bounds=(self.kin.low[:5] + 0.02, self.kin.high[:5] - 0.02), max_nfev=80)
        self.worst_m = max(self.worst_m, float(np.linalg.norm(self.kin.point(arm(found.x)) - goal)))
        return arm(found.x)

    def _line(self, begin, start, stop, speed, turn=(0.0, 0.0)):
        """直线段，返回关节角和每步的最短用时。turn 是首尾相对方块转角的偏差。"""
        count = max(2, int(np.ceil(np.linalg.norm(stop - start) / 0.01)) + 1)
        rows = [begin]
        for w in np.linspace(0, 1, count)[1:]:
            rows.append(self._solve(start + w * (stop - start), rows[-1], turn[0] + w * (turn[1] - turn[0])))
        return rows[1:], [np.linalg.norm(stop - start) / (count - 1) / speed] * (count - 1)

    def _through(self, joints, postures, speed=0.22):
        """依次经过几个姿势，关节同步插值。speed 是捏合点的最大速度。"""
        joints, least = list(joints), []
        for goal in postures:
            rows = joints[-1] + np.linspace(0, 1, 25)[1:, None] * (goal - joints[-1])
            points = np.array([self.kin.point(q) for q in [joints[-1], *rows]])
            least += list(np.linalg.norm(np.diff(points, axis=0), axis=1) / speed)
            joints += list(rows)
        return joints, least

    def _timed(self, joints, least, mark=None):
        """按速度上限定时，再整体平滑。首尾静止。mark 是路点编号，对应的时刻存到 recover_s。"""
        joints = np.array(joints)
        pace = self.ep["pace"] / max(1.0, self.ep["lag"][0])  # 跟随更慢的回合放慢，指令才不会超前过多
        need = np.maximum(np.array(least), (np.abs(np.diff(joints, axis=0)) / JOINT_SPEED).max(1)) / pace
        t = np.r_[0, np.cumsum(np.maximum(need, 1e-4))]
        grid = np.arange(0, t[-1] + PLAN_DT, PLAN_DT)
        path = np.stack([np.interp(grid, t, j) for j in joints.T], 1)
        pad = int(3 * SMOOTH_S / PLAN_DT)
        if mark is not None:
            self.recover_s = float(t[mark] + (pad - pad // 2) * PLAN_DT)
        path = np.r_[np.repeat(path[:1], pad, 0), path, np.repeat(path[-1:], pad, 0)]
        path = gaussian_filter1d(path, SMOOTH_S / PLAN_DT, axis=0, mode="nearest", truncate=3)
        return path[pad // 2: -pad // 2]

    def approach(self):
        ep = self.ep
        start = np.array(ep["start_arm"])
        dx, dy, dz = ep["hover_shift_m"]
        sx, sy = ep["grasp_shift_m"]
        hover = self._at(BACK_M + dx, UP_M + dz, dy)
        over = self._at(BACK_M + dx, 0.12, dy)
        mark, v = None, self.variant
        if v["kind"] == "midway":
            start = self._solve(np.array([*self.scene.world_xy(*v["xy_base_m"]), v["up_m"]]), self.kin.grasp_arm,
                                np.radians(v["turn_deg"]))
        # 从起始姿势到方块上方走关节直线，桌面以上有余量。先由抓取姿势反解，腕部归零。
        if v["kind"] == "off":
            turn, shift = np.radians(v["turn_deg"]), np.array([*v["shift_m"], 0.0])
            wrong = self._at(BACK_M + dx, v["up_m"], dy) + shift
            joints, least = self._through([start], [self._solve(over + shift, self.kin.grasp_arm, turn)], speed=0.25)
            rows, dt = self._line(joints[-1], over + shift, wrong, 0.12, (turn, turn))
            joints, least = joints + rows + [rows[-1]], least + dt + [0.3]  # 停一下，偏差完全形成后再纠正
            mark = len(joints) - 1
            rows, dt = self._line(joints[-1], wrong, hover, 0.08, (turn, 0.0))
            joints, least = joints + rows, least + dt
            points = [(hover, 0.12)]
        else:
            over_q = self._solve(over, self.kin.grasp_arm)
            joints, least = self._through([start], [over_q], speed=0.25)
            points = [(over, 0.15), (hover, 0.12)]
        self._descend(joints, least, points, [sx, sy, 0])
        self.last = joints[-1]
        return self._timed(joints, least, mark)

    def _descend(self, joints, least, points, shift):
        points = [*points, (self._at(BACK_M, 0.022), 0.08), (self._at(BACK_M, GRASP_Z_M), 0.04),
                  (self._at(0.0, GRASP_Z_M) + shift, 0.035)]
        for (a, _), (b, speed) in zip(points, points[1:]):
            rows, dt = self._line(joints[-1], a, b, speed)
            joints += rows
            least += dt

    def miss(self):
        """走到偏离方块的地方，在那里合拢会抓空。"""
        back, side, low = (self.variant[k] for k in ("back_m", "side_m", "low_m"))
        over = self._at(back, 0.12, side)
        joints, least = self._through([np.array(self.ep["start_arm"])], [self._solve(over, self.kin.grasp_arm)], speed=0.25)
        points = [(over, 0.15), (self._at(back, max(UP_M, low + 0.02), side), 0.12), (self._at(back, low + 0.017, side), 0.08),
                  (self._at(back, low, side), 0.04)]
        for (a, _), (b, speed) in zip(points, points[1:]):
            rows, dt = self._line(joints[-1], a, b, speed)
            joints += rows
            least += dt
        self.last = joints[-1]
        return self._timed(joints, least)

    def retry(self):
        """抓空后抬起，重新对准再下去。"""
        dx, dy, dz = self.ep["hover_shift_m"]
        sx, sy = self.ep["grasp_shift_m"]
        low = self._at(self.variant["back_m"], self.variant["low_m"], self.variant["side_m"])
        up, hover = low + [0, 0, max(UP_M + 0.02 - self.variant["low_m"], 0.02)], self._at(BACK_M + dx, UP_M + dz, dy)
        joints, least = self._line(self.last, low, up, 0.08)
        joints, least = [self.last, *joints], list(least)
        rows, dt = self._line(joints[-1], up, hover, 0.10)
        joints, least = joints + rows, least + dt
        self._descend(joints, least, [(hover, 0.12)], [sx, sy, 0])
        self.last = joints[-1]
        return self._timed(joints, least)

    def carry(self):
        start = self.kin.point(self.last) - [0, 0, self.scene.table_height]
        height = self.ep["carry_m"]
        rows, least = self._line(self.last, start, start + [0, 0, 0.04], 0.05)
        joints = [self.last, *rows]
        # 机身后移时原定松手点可能差一点够不到，就在盒内往机器人一侧收，方块离近侧盒壁仍有余量。
        before = self.worst_m
        for pull in RELEASE_PULL_M if self.env.sway is not None else (0.0,):
            self.worst_m = before
            release = np.array([*self.scene.world_xy(*self.ep["release_base"] - np.array([pull, 0.0])), 0.0])
            self.above = self._near(release + [0, 0, height], ABOVE_ARM)
            self.last = self._near(release + [0, 0, RELEASE_M], DROP_ARM)
            if self.worst_m <= 0.004:
                break
        self.pull_m = pull
        # 先升到盒沿以上再横移。
        lifted = self._near(np.r_[start[:2], height - 0.02], rows[-1] + 0.15 * (self.above - rows[-1]))
        joints, more = self._through(joints, [lifted, self.above, self.last])
        return self._timed(joints, least + more)

    def leave(self):
        away = self._near(np.r_[self.scene.world_xy(*RETREAT_XY), RETREAT_M], AWAY_ARM)
        return self._timed(*self._through([self.last], [self.above, away]))


def plan(env, episode):
    """返回等间隔的期望关节角和手指指令，以及各阶段的起始时刻。"""
    planner = Planner(env, episode)
    hand = [np.array(RELEASE_HAND, float)]
    arm, marks = [], {}

    def hold(q, target, seconds, ramp=None):
        count, ramp = round(seconds / PLAN_DT), round((ramp or seconds) / PLAN_DT)
        weights = np.minimum(np.arange(1, count + 1) / ramp, 1)[:, None]
        arm.append(np.repeat(q[None], count, 0))
        levels.append(hand[-1] + weights * (np.array(target, float) - hand[-1]))
        hand.append(np.array(target, float))

    levels = []

    def reach(path):
        arm.append(path)
        # 接近途中把手指收到预备开度，到方块上方前完成。
        shape = np.clip((np.linspace(0, 1, len(path)) - 0.15) / 0.3, 0, 1)[:, None]
        levels.append(hand[-1] + shape * (np.array(PRE_CLOSE, float) - hand[-1]))
        hand.append(np.array(PRE_CLOSE, float))

    def close(q):
        hold(q, PRE_CLOSE, 0.15)
        for target, _ in CLOSE_STEPS:
            hold(q, target, 0.6)
        hold(q, CLOSE_STEPS[-1][0], 0.5)

    if planner.variant["kind"] == "miss":
        reach(planner.miss())
        close(arm[-1][-1])
        marks["recover"] = sum(map(len, arm)) * PLAN_DT
        hold(arm[-1][-1], RELEASE_HAND, 0.6, ramp=0.5)
        reach(planner.retry())
    else:
        reach(planner.approach())
        if planner.recover_s is not None:
            marks["recover"] = planner.recover_s
    path = arm[-1]
    marks["close"] = sum(map(len, arm)) * PLAN_DT
    close(path[-1])
    marks["lift"] = sum(map(len, arm)) * PLAN_DT
    path = planner.carry()
    arm.append(path)
    levels.append(np.repeat(hand[-1][None], len(path), 0))
    marks["release"] = sum(map(len, arm)) * PLAN_DT
    hold(path[-1], RELEASE_HAND, 0.9, ramp=0.6)
    path = planner.leave()
    arm.append(path)
    levels.append(np.repeat(hand[-1][None], len(path), 0))
    hold(path[-1], RELEASE_HAND, episode.get("tail_s", 0.4))
    return np.concatenate(arm), np.concatenate(levels), marks, planner.worst_m


def apply_dynamics(left, episode):
    left.tau, left.band = left.tau * episode["lag"][0], left.band * episode["lag"][1]
    left.bias = left.bias + episode["bias_rad"]


def lead_commands(path, delays, tau, band, bias):
    """由期望轨迹反推指令，抵消延迟、一阶滞后和摩擦死区。"""
    speed = np.gradient(path, PLAN_DT, axis=0)
    wanted = path + bias + tau * speed + band * np.tanh(speed / 0.02)
    steps = np.arange(len(path))
    return np.stack([np.interp(steps + delay / PLAN_DT, steps, wanted[:, j])
                     for j, delay in enumerate(delays)], 1)


def configure_scene(env, ep):
    """示范与策略评测共用腕部视角、摩擦和左侧动力学。每个新场景只调用一次。"""
    model = env.model
    right_cam = model.cam(RIGHT_WRIST_CAMERA)
    pose = np.array(_mirror_left_camera(env.scene.profile["left_wrist_camera"]["optical_in_l7"]))
    right_cam.pos[:] = pose[:, 3]
    right_cam.quat[:] = Rotation.from_matrix(pose[:, :3] @ np.diag([1, -1, -1])).as_quat(scalar_first=True)
    right_cam.fovy[:] = model.cam(LEFT_WRIST_CAMERA).fovy
    env.set_block_friction(model.geom_friction[env.block_geom, 0] * ep["friction"])
    apply_dynamics(env.real_left, ep)


def settle_scene(env, arm, command, levels):
    """按示范约定固定右侧，左侧在正式记录前稳定半秒。"""
    data = env.data
    data.qpos[env.arm_qpos["left"]] = arm
    data.ctrl[env.arm_ctrl["left"]] = command
    data.qpos[env.arm_qpos["right"]] = data.ctrl[env.arm_ctrl["right"]] = RIGHT_REST
    zero = env._finger_targets_from_cmd6("right", [0.0] * 6)
    data.qpos[env.finger_qpos["right"]] = data.ctrl[env.finger_ctrl["right"]] = zero
    start = env._finger_targets_from_cmd6("left", levels)
    data.qpos[env.finger_qpos["left"]] = data.ctrl[env.finger_ctrl["left"]] = start
    data.qvel[:] = 0
    env.real_left.reset()
    if env.sway is not None:
        env.sway.reset()
        mujoco.mj_forward(env.model, data)
    for _ in range(round(0.5 / env.model.opt.timestep)):
        env._mj_step()
    env.arms_moved.add("left")
    if env.sway is not None:
        env.sway.start()


def read_state(env, error):
    """以训练时的物理左右顺序读关节和手指，关节读数包含本回合的零点偏差。"""
    q = env.data.qpos
    fingers = env._finger_reading("left", q[env.finger_qpos["left"]])
    return np.r_[q[env.arm_qpos["left"]] + error, np.clip(np.rint(fingers), 0, 99) / 100,
                 q[env.arm_qpos["right"]], np.zeros(6)].astype(np.float32)


class SceneCameras:
    """左手任务的三路 RGB，输出已按数据集方向转正。"""

    def __init__(self, env, look, seed):
        self.env, self.look, self.rng = env, look, np.random.default_rng([seed, 1])
        set_clip(env.model)
        # 右臂全程不动，右腕画面只渲染一次，逐帧只变噪声。
        self.still = env._render_camera(RIGHT_WRIST_CAMERA, with_depth=False)[0]
        hide_unseen(env.model)

    def read(self):
        images = {}
        for cam in SIM_CAMERAS:
            rgb = self.still if cam == RIGHT_WRIST_CAMERA else self.env._render_camera(cam, with_depth=False)[0]
            rgb = camera_effects(rgb, self.look["image"][cam], self.rng)
            if cam == HEAD_CAMERA:
                rgb = np.ascontiguousarray(rgb[::-1, ::-1])
            images[cam] = rgb
        return images


class _Recorder:
    """边渲染边编码，内存里不留整回合的画面。"""

    def __init__(self, env, folder, look, seed):
        self.cameras = SceneCameras(env, look, seed)
        self.paths = {cam: folder / f"{seed:06d}_{cam}.mp4" for cam in SIM_CAMERAS}
        self.files = {cam: av.open(str(path), mode="w") for cam, path in self.paths.items()}
        self.streams, self.samples = {}, {cam: [] for cam in SIM_CAMERAS}
        for cam, file in self.files.items():
            s = self.streams[cam] = file.add_stream("libx264", rate=FPS)
            s.width, s.height, s.pix_fmt = WIDTH, HEIGHT, "yuv420p"
            s.options = {"crf": "23", "preset": "veryfast", "g": str(FPS), "threads": "2"}
        self.count = 0

    def add(self):
        for cam, rgb in self.cameras.read().items():
            if self.count % 10 == 0:
                self.samples[cam].append(rgb[::4, ::4].copy())
            for packet in self.streams[cam].encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")):
                self.files[cam].mux(packet)
        self.count += 1

    def close(self):
        for cam, file in self.files.items():
            for packet in self.streams[cam].encode():
                file.mux(packet)
            file.close()


def run_episode(seed: int, folder: Path | None = None, *, episode: dict | None = None, tap=None) -> dict:
    """跑一回合。folder 为空时只做物理检查，不渲染。

    tap(env, episode, marks) 在开始前调用，返回的对象每个物理步收到 step(时间, 指令, 手指)，
    结束后由 verdict() 给出额外的不合格原因。
    """
    ep = sample_episode(seed) if episode is None else episode
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, ep["case"], real_dynamics=True)
    recorder = None
    row = {"seed": seed, "kept": False, "reason": ""}
    try:
        model, data, left = env.model, env.data, env.real_left
        dynamics = json.loads(PARAMS_PATH.read_text(encoding="utf-8"))["arm"]
        servo = np.array(dynamics["tau_s"]) - left.tau
        configure_scene(env, ep)
        path, levels, marks, worst = plan(env, ep)
        row.update(marks_s={k: round(v, 2) for k, v in marks.items()}, ik_error_mm=round(worst * 1000, 1))
        if worst > 0.006:
            row["reason"] = "够不到"
            return row
        commands = lead_commands(path, dynamics["delay_s"], left.tau + servo, left.band, left.bias)
        commands = np.clip(commands, *env.arm_limits["left"])

        settle_scene(env, path[0], commands[0], levels[0])

        if folder is not None:
            recorder = _Recorder(env, folder, ep["case"]["look"], seed)
        watcher = None if tap is None else tap(env, ep, marks)
        error, states, actions, off = np.array(ep["joint_error"]), [], [], []
        dt, frame, gap = model.opt.timestep, 0, 0.0
        for step in range(round(len(path) * PLAN_DT / dt)):
            at = min(step * dt / PLAN_DT, len(path) - 1.0)
            i = int(at)
            j, w = min(i + 1, len(path) - 1), at - i
            command = commands[i] * (1 - w) + commands[j] * w
            level = levels[i] * (1 - w) + levels[j] * w
            data.ctrl[env.arm_ctrl["left"]] = command
            data.ctrl[env.finger_ctrl["left"]] = env._finger_targets_from_cmd6("left", level)
            if step * dt >= frame / FPS - 1e-9:
                arm = data.qpos[env.arm_qpos["left"]].copy()
                gap = max(gap, float(np.abs(command - arm).max()))
                off.append(np.abs(arm - path[i]).max())
                states.append(read_state(env, error))
                actions.append(np.r_[command + error, np.rint(level) / 100, RIGHT_REST, np.zeros(6)])
                if recorder is not None:
                    recorder.add()
                frame += 1
            if watcher is not None:
                watcher.step(step, command, level)
            env._mj_step()
            env._record_step_telemetry()
        result = env.evaluate_episode()
        states, actions = np.array(states, np.float32), np.array(actions, np.float32)
        row.update(frames=frame, gap_rad=round(gap, 3), track_rad=round(float(np.max(off)), 3),
                   table_steps=result["table_collision_steps"], box_wall_steps=result["box_wall_hit_steps"],
                   joint_speed=round(float(np.abs(np.diff(states[:, :7], axis=0)).max() * FPS), 2))
        checks = {"没入盒": result["success"], "碰桌面": not result["table_collision_steps"],
                  "碰盒壁": not result["box_wall_hit_steps"], "指令超前过多": gap <= MAX_GAP}
        failed = [name for name, ok in checks.items() if not ok] + ([] if watcher is None else watcher.verdict())
        row.update(kept=not failed, reason="、".join(failed))
        if recorder is not None and row["kept"]:
            recorder.close()
            np.savez_compressed(folder / f"{seed:06d}.npz", states=states, actions=actions,
                                **{f"image_{cam}": np.stack(v) for cam, v in recorder.samples.items()})
            recorder = None
            row["files"] = {"npz": str(folder / f"{seed:06d}.npz"),
                            "videos": {cam: str(folder / f"{seed:06d}_{cam}.mp4") for cam in SIM_CAMERAS}}
        elif folder is None:
            row["arrays"] = (states, actions)
            row["block_end"] = data.body("foam_block").xpos.copy()
        row["episode"] = ep
        return row
    finally:
        if recorder is not None:
            recorder.close()
            for path in recorder.paths.values():
                path.unlink(missing_ok=True)
        env.close()


def _job(args):
    seed, folder = args
    try:
        row = run_episode(seed, folder)
        row.pop("arrays", None)
        return row
    except Exception as exc:  # 单回合出错不拖垮整批，原因写进清单
        return {"seed": seed, "kept": False, "reason": f"程序出错 {type(exc).__name__}: {exc}"}


def _source(rows, kept, name):
    """与真机数据集同样的来源说明，部署映射可直接读取。"""
    from pipeline.convert.provenance import capture_profile

    base = capture_profile({"camera_profile": "swapped_wrists", "hand_profile": "swapped_hands",
                            "annotations": {"head_export_rotation_degrees": 180}, "action_sources": {"arm": "sim", "hand": "sim"}})
    base = {k: v for k, v in base.items() if k not in ("bag_sha256", "mapping_defaults")}
    reasons = Counter(r["reason"] for r in rows if not r["kept"])
    episodes = [{"episode_index": i, "clip_id": f"sim-{r['seed']:06d}", "source_group": f"sim-{r['seed']:06d}",
                 "frames": r["frames"], "operating_hand": "physical_left", "outcome": "success",
                 "markers_s": r["marks_s"], "randomization": r["episode"]} for i, r in enumerate(kept)]
    return {**base, "source": "mujoco_left_pinch_demos", "simulated": True, "task": TASK_TEXT, "dataset": name,
            "operating_hand": "physical_left", "video_layout": "full_mp4_per_episode",
            "attempts": len(rows), "rejected": dict(reasons),
            "assumed": "摩擦、泡棉软硬、方块和纸盒质量未实测；右腕相机按左腕镜像推出", "episodes": episodes}


def generate(name, episodes, *, seed=0, jobs=4, out=ROOT / "datasets", v3=True):
    """生成到凑够 episodes 条为止，最多试 2 倍加 10 次。"""
    out = Path(out)
    target = out / f"{name}-groot-v21"
    for path in (target, out / f"{name}-v3"):
        if path.exists():
            raise SystemExit(f"{path} 已存在，请换一个名字")
    out.mkdir(parents=True, exist_ok=True)
    rows, began = [], time.time()
    with tempfile.TemporaryDirectory(dir=out, prefix=".sim-demos-") as work:
        stage = Path(work)
        next_seed, last_seed = seed, seed + 2 * episodes + 10
        with Pool(jobs, maxtasksperchild=20) as pool:
            done = 0
            while done < episodes and next_seed < last_seed:  # 先跑够数量，再按不合格的条数补
                batch = range(next_seed, min(next_seed + episodes - done, last_seed))
                next_seed = batch.stop
                for row in pool.imap(_job, [(s, stage) for s in batch]):
                    rows.append(row)
                    done += row["kept"]
                    shown = {k: v for k, v in row.items() if k not in ("episode", "files")}
                    print(f"[{done}/{episodes} {time.time() - began:.0f}s] {json.dumps(shown, ensure_ascii=False)}", flush=True)
        kept = [r for r in rows if r["kept"]]
        if not kept:
            raise SystemExit("没有一回合合格")
        built = stage / "groot"
        write_groot_v21(built, [r["files"] for r in kept], _source(rows, kept, name))
        if v3:
            write_v3(built, stage / "v3")
            (stage / "v3").rename(out / f"{name}-v3")
        built.rename(target)
    print(f"合格 {len(kept)}/{len(rows)}，共 {sum(r['frames'] for r in kept)} 帧，用时 {time.time() - began:.0f} 秒，写入 {target}")
    return kept, rows


def main():
    parser = argparse.ArgumentParser(description="批量生成左手低桌抓放的仿真示范")
    parser.add_argument("--episodes", type=int, default=20, help="要凑够的合格条数")
    parser.add_argument("--name", help="数据集名前缀，写到 datasets/ 下")
    parser.add_argument("--seed", type=int, default=0, help="起始种子，不同批次用不重叠的种子")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--no-v3", action="store_true", help="只写 GR00T v2.1，不写 LeRobot v3")
    parser.add_argument("--check", action="store_true", help="只跑物理检查，不渲染也不写数据集")
    args = parser.parse_args()
    if args.check:
        with Pool(args.jobs) as pool:
            rows = []
            for row in pool.imap(_job, [(s, None) for s in range(args.seed, args.seed + args.episodes)]):
                rows.append(row)
                print(json.dumps({k: v for k, v in row.items() if k != "episode"}, ensure_ascii=False), flush=True)
        print(f"合格 {sum(r['kept'] for r in rows)}/{len(rows)}")
        return
    if not args.name:
        parser.error("请用 --name 指定数据集名")
    generate(args.name, args.episodes, seed=args.seed, jobs=args.jobs, v3=not args.no_v3)


if __name__ == "__main__":
    main()
