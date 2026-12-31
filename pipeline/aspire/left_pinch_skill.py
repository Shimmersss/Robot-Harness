"""左手低桌抓方块入盒的技能，真机和仿真跑同一份流程。大模型只决定抓哪个、放哪里。

近桌时按关节角推算的手比实际高 5–18 mm，不能直接照头部相机的坐标下手。这里每下降一段就停下，
用左腕相机重测方块顶面。相机和手装在同一节连杆上，测量和下一步指令带着相同的关节误差，两者抵消。
流程和各段限值取自 2026-12-30 的真机抓取。

处理异常分两种：检查不通过（SkillStop）时手臂仍受控，先撤离再收臂；运动故障（MotionFault）时
手臂停在原地，不自动回拉，交给现场的人处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
from scipy import ndimage

from pipeline.aspire.kuavo_box_env import KuavoBoxEnv
from pipeline.aspire.kuavo_real_aspire import SAFE_TRANSIT_QPOS
from pipeline.aspire.low_table_pinch import BACK_M, GRASP_Z_M, UP_M, PinchKinematics
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.torso_clearance import TorsoClearance

PROGRAM_TYPE = "left_pinch_v1"
PROFILE = "left_760"
COLORS = {"orange": "橙色", "yellow": "黄色"}
# 方块中心允许的范围，基座系。真机抓过 x 0.46–0.53、y 0.21–0.50，四周各放宽约 30 mm。
BLOCK_X, BLOCK_Y = (0.43, 0.56), (0.18, 0.53)
NEAR_UP_M = 0.022  # 降到桌边之前的中间停点
LIFT_M, CARRY_M, RELEASE_M = 0.03, 0.19, 0.15  # 提起量，搬运和松手时捏合点离桌高度
BACK_RISE_M = 0.015  # 撤离后退时的抬升。途中会撤掉静差补偿，手短暂下沉约 11 mm，只抬 5 mm 时拇指擦到桌面
RELEASE_OFFSET = np.array([-0.041, 0.092])  # 左臂够不到盒中心，松手点让向机器人和左侧
RELEASE_YAW = -0.4  # rad。盒口上方手转这么多并放开腕部，肘才能离开机身。不转时前臂离外壳只有几毫米
TORSO_GAP_M = 0.02  # 左臂离机身外壳的最小距离，不含跟踪误差。不够就不动
TORSO_WANT_M = 0.035  # 求解时争取的距离
CENTER_ARM = np.array([-0.8088, 0.72, -0.9721, -1.5093, -0.3362, 0.0, 0.0])  # 桌面上方的中转姿势
RETREAT_XY, RETREAT_M = np.array([0.54, 0.16]), 0.227
J3_SPEED = 0.045  # rad/s。J3 跟随最慢，再快会超过跟踪误差上限
PRE_CLOSE = [5, 100, 15, 15, 15, 15]
CLOSE_STEPS = [([8, 100, 30, 30, 30, 30], 0.5), ([8, 100, 44, 44, 44, 44], 0.5), ([14, 100, 58, 58, 58, 58], 1.0)]
RELEASE_HAND, OPEN_HAND = [0, 100, 0, 0, 0, 0], [0] * 6
FAR_LIMIT = [0.20, 0.12, 0.12, 0.20, 0.12, 0.12, 0.12]
CARRY_LIMIT = [0.15, 0.12, 0.12, 0.15, 0.12, 0.12, 0.12]
HOME_LIMIT = [0.15, 0.12, 0.20, 0.15, 0.12, 0.12, 0.12]  # 空手收臂。途中撤掉静差补偿，J3 会再多落后约 0.05
SIDE_MM = (42.0, 62.0)  # 方块顶面边长的可信范围，实际 48.6 mm
RISE_M = (-0.005, 0.025)  # 左腕测得的方块高度与头部桌面推算之差，超出说明测错了
TRANSIT_TOL = 0.10  # rad。空中过渡段不加补偿，J3 停下时常差 0.05–0.09
SERVO_TOL = 0.012  # rad。J3 静摩擦大，补偿时会滑过目标十几毫弧度。到位不必很准，每段之后都由左腕相机重测
PARTIAL_MM = 25.0  # 顶面被拇指挡住一角时，短边至少要看到这么多，才拿来测高


class SkillStop(Exception):
    """检查不通过，手臂仍受控。"""


class MotionFault(RuntimeError):
    """运动或反馈故障，手臂停在原地，需要现场处理。"""


def need(ok, message):
    if not ok:
        raise SkillStop(message)


@dataclass
class Look:
    """手臂停稳后的一次观测。joints 是反馈，command 是目标，顺序都是左臂 1–7。"""

    joints: np.ndarray
    command: np.ndarray
    fingers: list[float]
    rgb: np.ndarray | None = None
    depth_m: np.ndarray | None = None
    intrinsics: np.ndarray | None = None
    block: "Block | None" = None  # 只有规划预演会直接给出


@dataclass
class Block:
    center: np.ndarray  # 桌面系，桌面高度为 0
    yaw: float
    sides_mm: np.ndarray
    in_wrist: np.ndarray = field(default_factory=lambda: np.zeros(3))


def _color_mask(rgb, color):
    """按 OpenCV 的 HSV 刻度取色，阈值沿用真机抓取时的值。"""
    c = rgb.astype(np.float32)
    top, low = c.max(-1), c.min(-1)
    span = np.maximum(top - low, 1e-6)
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    hue = np.where(top == r, (g - b) / span % 6, np.where(top == g, (b - r) / span + 2, (r - g) / span + 4)) * 30
    sat = np.where(top > 0, (top - low) / np.maximum(top, 1) * 255, 0)
    if color == "orange":
        return ((hue < 19) | (hue > 175)) & (sat > 105) & (top > 60)
    return (hue >= 20) & (hue < 42) & (sat > 90) & (top > 60)


def find_blocks(rgb, depth_m, intrinsics, table_from_camera, color, half_height) -> list[Block]:
    """腕部单帧里同色方块的顶面。高度只取方块自己的点，不依赖桌面深度。"""
    mask = ndimage.binary_opening(_color_mask(rgb, color), np.ones((5, 5)))
    labels, count = ndimage.label(mask, np.ones((3, 3)))
    if not count:
        return []
    z = np.where(depth_m > 0.05, depth_m, np.nan)
    gy, gx = np.gradient(z)
    smooth = (z < 0.45) & ~(np.abs(gx) > 0.004) & ~(np.abs(gy) > 0.004)
    v, u = np.indices(z.shape)
    k = intrinsics
    camera = np.stack([(u - k[0, 2]) / k[0, 0] * z, (v - k[1, 2]) / k[1, 1] * z, z], -1)
    points = camera @ table_from_camera[:3, :3].T + table_from_camera[:3, 3]
    found = []
    for label in np.flatnonzero(np.bincount(labels.ravel())[1:] >= 1500) + 1:
        part = points[(labels == label) & smooth]
        if len(part) < 800:
            continue
        # 侧面也会入镜。取最靠上的密集层作为顶面，再拟合平面去掉边缘。
        heights = np.sort(part[:, 2])
        density = np.searchsorted(heights, heights + 0.006) - np.arange(len(heights))
        start = np.flatnonzero(density > 0.55 * density.max())[-1]
        level = np.median(heights[start:start + density[start]])
        near = part[np.abs(part[:, 2] - level) < 0.005]
        design = np.c_[near[:, :2], np.ones(len(near))]
        plane = np.linalg.lstsq(design, near[:, 2], rcond=None)[0]
        off = np.abs(part @ [-plane[0], -plane[1], 1.0] - plane[2])
        top = part[(off < 0.003) & (np.abs(part[:, 2] - level) < 0.012)]
        if len(top) < 800:
            continue
        best = None
        for angle in np.radians(np.arange(-45, 45)):
            c, s = np.cos(angle), np.sin(angle)
            turn = np.array([[c, s], [-s, c]])
            lo, hi = np.percentile(top[::3, :2] @ turn.T, [1.5, 98.5], axis=0)
            if best is None or np.prod(hi - lo) < best[0]:
                best = np.prod(hi - lo), angle, (lo + hi) / 2 @ turn, (hi - lo) / 0.97
        center = np.r_[best[2], np.median(top[:, 2]) - half_height]
        found.append(Block(center, float(best[1]), np.sort(best[3]) * 1000))
    return found


class Twin:
    """当次桌面、方块和纸盒位置下的几何模型。只算运动学和碰撞，不推进物理。"""

    def __init__(self, plane_in_base, block_xy, box_xy, robot_xml=ROBOT_XML, hand_xml=HAND_XML):
        case = {"id": "left-pinch", "profile": PROFILE, "expected_arm": "left", "block_yaw_deg": 0.0,
                "plane_in_base": list(plane_in_base), "block_xy": (0.0, 0.0), "box_xy": (0.0, 0.0)}
        plane = np.asarray(plane_in_base, float)
        up = plane[:3] / np.linalg.norm(plane[:3])
        forward = np.array([1.0, 0, 0]) - up * up[0]
        forward /= np.linalg.norm(forward)
        self.rotation = np.stack([forward, np.cross(up, forward), up])
        self.plane = plane
        case["block_xy"], case["box_xy"] = (tuple(self.table_xy(p)) for p in (block_xy, box_xy))
        self.env = KuavoBoxEnv(Path(robot_xml), Path(hand_xml), case, real_dynamics=True)
        self.kin = PinchKinematics(self.env)
        self.torso = TorsoClearance(self.env.model, Path(robot_xml).parent.parent / "meshes")
        self.height = self.env.scene.table_height
        self.half_height = self.env.scene.block_half[2]
        camera = self.env.scene.profile["left_wrist_camera"]["optical_in_l7"]
        self.wrist_from_camera = np.vstack([camera, [0, 0, 0, 1]])
        self.data = mujoco.MjData(self.env.model)
        self.data.qpos[:] = self.env.data.qpos
        self.worst_error_m = 0.0

    def close(self):
        self.env.close()

    def table_xy(self, xy_base):
        a, b, c, d = self.plane
        x, y = (float(v) for v in xy_base[:2])
        return (self.rotation @ [x, y, -(d + a * x + b * y) / c])[:2]

    def base_xyz(self, point_table):
        origin = np.array(self.env.scene.base_pos) - [0, 0, self.height]
        return self.rotation.T @ (np.asarray(point_table) - origin)

    def pinch(self, joints):
        return self.kin.point(joints) - [0, 0, self.height]

    def wrist_pose(self, joints):
        self.kin._tcp(joints)
        body = self.kin.data.body("zarm_l7_link")
        pose = np.eye(4)
        pose[:3, :3], pose[:3, 3] = body.xmat.reshape(3, 3), body.xpos - [0, 0, self.height]
        return pose

    def solve(self, point, yaw, seed, free):
        target = np.asarray(point) + [0, 0, self.height]
        q, error = self.kin.solve(target, yaw, seed, free, position_weight=100.0)
        if self.torso_gap(q, q)[0] < TORSO_WANT_M:  # 换一个肘离机身更远的姿势，手的朝向略让一点
            q, error = self.kin.solve(target, yaw, seed, free, position_weight=100.0,
                                      extra=lambda q: 20 * max(0.0, TORSO_WANT_M + 0.005 - self.torso_gap(q, q)[0]))
        need(error < 0.003, f"够不到 {np.round(np.asarray(point) * 1000)} mm，差 {error * 1000:.1f} mm")
        self.worst_error_m = max(self.worst_error_m, error)
        return q

    def torso_gap(self, start, goal) -> tuple[float, str]:
        """两组关节角之间，左臂离机身外壳的最近距离和对应连杆。"""
        best = np.inf, ""
        for w in np.linspace(0, 1, max(2, int(np.ceil(np.abs(goal - start).max() / 0.04)) + 1)):
            self.data.qpos[self.env.arm_qpos["left"]] = start + w * (goal - start)
            mujoco.mj_kinematics(self.env.model, self.data)
            best = min(best, self.torso.nearest(self.data))
        return best

    def collision(self, joints, fingers) -> str | None:
        """左臂和左手碰到桌面、纸盒或躯干的部位。方块不算。"""
        env = self.env
        self.data.qpos[env.arm_qpos["left"]] = joints
        self.data.qpos[env.finger_qpos["left"]] = env.real_left.finger_targets(fingers)
        mujoco.mj_forward(env.model, self.data)
        left, right = env.moving_geoms_by_arm["left"], env.moving_geoms_by_arm["right"]
        fixed = {env.table_geom} | env.box_geoms | (env.robot_geoms - left - right)
        for contact in self.data.contact:
            pair = {contact.geom1, contact.geom2}
            if contact.dist < -0.003 and pair & left and pair & fixed:
                names = [env.model.geom(g).name or env.model.body(env.model.geom_bodyid[g]).name for g in pair]
                return f"{' 与 '.join(sorted(names))} 重叠 {-contact.dist * 1000:.0f} mm"
        return None


class PlanPort:
    """预演用。手臂准确到位，方块就在头部相机给的位置，每段轨迹查碰撞。"""

    def __init__(self, twin: Twin, block: Block):
        self.twin, self.block = twin, block
        self.q = np.array([0.16, 0.0, 0.0, -0.4, 0.0, 0.0, 0.0])
        self.start, self.hand_level = self.q.copy(), list(OPEN_HAND)
        self.held = None
        self.steps: list[dict[str, Any]] = []

    def begin(self): ...
    def finish(self): ...
    def stop_requested(self): return False

    def move(self, name, joints, speed, **_):
        goal = self.start if joints is None else np.asarray(joints, float)
        for w in np.linspace(0, 1, max(2, int(np.ceil(np.abs(goal - self.q).max() / 0.03)) + 1))[1:]:
            hit = self.twin.collision(self.q + w * (goal - self.q), self.hand_level)
            need(hit is None, f"{name} 段会碰撞：{hit}")
        self.q = goal
        self.steps.append({"type": "move", "arm": "left", "tag": name, "q": np.round(goal, 5).tolist(),
                           "speed_rad_s": round(speed, 3)})

    def hand(self, levels, **_):
        self.hand_level = list(levels)
        self.steps.append({"type": "hand", "arm": "left", "fingers": list(levels), "tag": "hand"})
        return [13, 99, 48, 57, 57, 57] if max(levels[2:]) > 50 else [float(v) for v in levels]

    def look(self, name):
        block = Block(self.block.center.copy(), self.block.yaw, self.block.sides_mm)
        if max(self.hand_level[2:]) > 50:  # 夹住后方块跟着手走
            wrist = self.twin.wrist_pose(self.q)
            if self.held is None:
                self.held = wrist[:3, :3].T @ (block.center - wrist[:3, 3])
            block.center = wrist[:3, :3] @ self.held + wrist[:3, 3]
        return Look(self.q.copy(), self.q.copy(), [13, 99, 48, 57, 57, 57], block=block)


class LeftPinchSkill:
    def __init__(self, twin: Twin, port, color: str, block_xy, box_xy, *, correct=True):
        self.twin, self.port, self.color = twin, port, color
        self.expected = np.r_[twin.table_xy(block_xy), twin.half_height]
        self.release = twin.table_xy(np.asarray(box_xy, float) + RELEASE_OFFSET)
        self.correct = correct  # 关掉后只按头部坐标走，供对照实验使用
        self.start = np.array(port.start, float)  # 接管前实测的左臂关节角，最后也回到这里
        self.q = self.start.copy()
        self.yaw = 0.0
        self.stage, self.closed, self.near = "准备", False, False
        self.grasp_point = None  # 合拢时实测的捏合点，真正提起之后才有值
        self.views: list[dict[str, Any]] = []
        self.hand_events: list[dict[str, Any]] = []

    # 基本动作
    def _move(self, name, joints, speed, *, tol=0.03, limit=CARRY_LIMIT, trim=True, wait=8.0):
        goal = self.start if joints is None else np.asarray(joints, float)
        change = np.abs(goal - self.q)
        if change[2] > 1e-6:
            speed = min(speed, J3_SPEED * change.max() / change[2])
        self._check_torso(name, goal)
        self.q = goal
        self.port.move(name, None if joints is None else goal, speed, tol=tol, limit=limit, trim=trim, wait=wait)

    def _check_torso(self, name, goal):
        gap, link = self.twin.torso_gap(self.q, goal)
        need(gap >= TORSO_GAP_M, f"{name} 段 {link} 离机身外壳只有 {gap * 1000:.0f} mm")

    def _to(self, name, point, speed, *, free=5, yaw=None, **options):
        self._move(name, self.twin.solve(point, self.yaw if yaw is None else yaw, self.q, free), speed, **options)

    def _hand(self, tag, levels, **options):
        fingers = self.port.hand(levels, **options)
        self.hand_events.append({"at": tag, "arm": "left", "cmd": list(levels), "fb": fingers, "kind": "close"})
        return fingers

    def _at(self, back, up):
        """相对方块中心的捏合点位置，后退方向随方块转角。"""
        c, s = np.cos(self.yaw), np.sin(self.yaw)
        return self.expected + [-c * back, -s * back, up]

    def _find(self, look, wrist):
        if look.block is not None:
            return [look.block]
        found = find_blocks(look.rgb, look.depth_m, look.intrinsics, wrist @ self.twin.wrist_from_camera,
                            self.color, self.twin.half_height)
        return sorted(found, key=lambda b: np.linalg.norm(b.center[:2] - self.expected[:2]))

    def _see(self, name, reach=0.02, held=False, partial=False):
        """重测方块位置并更新目标。返回捏合点相对方块中心的偏差。"""
        look = self.port.look(name)
        wrist = self.twin.wrist_pose(look.joints)
        blocks = self._find(look, wrist)
        need(blocks, "腕部相机看不到方块")
        block = blocks[0]
        block.in_wrist = wrist[:3, :3].T @ (block.center - wrist[:3, 3])
        gap = self.twin.pinch(look.joints) - block.center
        self.views.append({"name": name, "hand_minus_block_mm": np.round(gap * 1000, 1).tolist(),
                           "above_nominal_mm": round(float(block.center[2] - self.twin.half_height) * 1000, 1),
                           "hand_mm": np.round(self.twin.pinch(look.joints) * 1000, 1).tolist(),
                           "yaw_deg": round(float(np.degrees(block.yaw)), 1),
                           "sides_mm": np.round(block.sides_mm).tolist()})
        if held:
            return gap, block, look
        if partial and PARTIAL_MM < block.sides_mm[0] <= SIDE_MM[0] < block.sides_mm[1] < SIDE_MM[1]:
            # 挡住的一侧会把中心带偏，水平位置沿用上一次，只更新高度。
            block.center[:2] = self.expected[:2]
            self.views[-1]["partial"] = True
        else:
            need(SIDE_MM[0] < block.sides_mm[0] and block.sides_mm[1] < SIDE_MM[1],
                 f"方块顶面边长 {np.round(block.sides_mm)} mm 不对，识别不可信")
        # 关节误差使推算高度偏高 5–18 mm。超出这个量级不能照着往下走。
        rise = block.center[2] - self.twin.half_height
        need(RISE_M[0] < rise < RISE_M[1], f"方块高度偏差 {rise * 1000:.0f} mm，超出已知范围")
        moved = float(np.linalg.norm(block.center[:2] - self.expected[:2]))
        need(moved < reach or not self.correct, f"方块位置与上次相差 {moved * 1000:.0f} mm")
        if self.correct:
            self.expected = block.center
        return gap, block, look

    # 各阶段
    def _raise(self):
        self.stage = "举臂"
        for name in ("tuck_back", "lift_behind", "reach_high"):
            self._move(name, SAFE_TRANSIT_QPOS["left"][name], 0.15, tol=TRANSIT_TOL, limit=FAR_LIMIT, trim=False)
        self._move("center", CENTER_ARM, 0.08, tol=0.05, limit=FAR_LIMIT)

    def _approach(self):
        self.stage = "接近"
        self._to("over", self._at(BACK_M, 0.173), 0.08, tol=0.04)
        self._hand("pre_close", PRE_CLOSE, must=6)
        self._to("above", self._at(BACK_M, 0.113), 0.06)
        self._to("hover", self._at(BACK_M, UP_M), 0.05, free=4, tol=0.015)
        _, block, _ = self._see("hover", reach=0.04)
        if self.correct:
            self.yaw = block.yaw
        self._to("hover_aligned", self._at(BACK_M, UP_M), 0.04, free=4, tol=0.015)
        self._see("hover_aligned", partial=True)

        self.near = True
        for name, up, speed in (("near", NEAR_UP_M, 0.04), ("low", GRASP_Z_M, 0.03)):
            self._servo(name, self._at(BACK_M, up), speed)
            self._see(name, reach=0.02 if name == "near" else 0.008, partial=True)
        for attempt in range(3):
            self._servo("slide", self._at(0.0, GRASP_Z_M), 0.03)
            gap, _, _ = self._see("slide", reach=0.008)
            error = gap - [0, 0, GRASP_Z_M]
            if np.abs(error).max() < 0.004 or not self.correct:
                break
        need(not self.correct or (np.abs(error[:2]).max() < 0.007 and -0.007 < error[2] < 0.004),
             f"合拢前位置误差 {np.round(error * 1000, 1)} mm")

    def _check_stop(self):
        need(not self.port.stop_requested(), "收到停止请求")

    def _servo(self, name, point, speed):
        self._check_stop()
        joints = self.twin.solve(point, self.yaw, self.q, 4)
        need(np.abs(joints - self.q).max() < 0.45, f"{name} 段关节变化过大")
        self._move(name, joints, speed, tol=SERVO_TOL, limit=[0.1] * 7, wait=14.0)

    def _grasp(self):
        self._check_stop()  # 开始合拢后手里可能有方块，不再中途停
        self.stage, self.closed = "合拢", True
        for levels, wait in CLOSE_STEPS:
            fingers = self._hand("grasp", levels, rate=25, wait=wait)
        # 食指或中指停在指令之前，说明被方块挡住。
        need(57 - min(fingers[2:4]) >= 3, f"手指没有受阻 {fingers}，没夹住")
        _, before, look = self._see("closed", held=True)
        self.stage = "提起"
        grasp_point = self.twin.pinch(look.joints)
        self._to("lift", grasp_point + [0, 0, LIFT_M], 0.03, tol=0.012, limit=[0.1] * 7)
        self.grasp_point = grasp_point
        _, after, look = self._see("lifted", held=True)
        slip = float(np.linalg.norm(after.in_wrist - before.in_wrist))
        self.hand_events.append({"at": "lifted", "arm": "left", "cmd": CLOSE_STEPS[-1][0],
                                 "fb": look.fingers, "kind": "move"})
        need(slip < 0.006, f"提起后方块在手中移动 {slip * 1000:.0f} mm")

    def _carry(self):
        self.stage = "搬运"
        start = self.twin.pinch(self.q)
        for up in (0.10, CARRY_M):
            self._to(f"up_{up}", np.r_[start[:2], up], 0.06, free=5, tol=0.04)
        for w in np.linspace(0, 1, 7)[1:]:
            xy = start[:2] * (1 - w) + self.release * w
            self._to(f"carry_{w:.2f}", np.r_[xy, CARRY_M], 0.10, free=7,
                     yaw=self.yaw * (1 - w) + RELEASE_YAW * w, tol=0.04 if w < 1 else 0.02)
        self.yaw = RELEASE_YAW
        look = self.port.look("over_box")
        held = 57 - min(look.fingers[2:4]) >= 3
        self.stage = "松手"
        self._to("down", np.r_[self.release, RELEASE_M], 0.06, free=7)
        # 手张不开时会报运动故障并停在盒口上方，绝不夹着方块往回收。
        self._hand("release", RELEASE_HAND, rate=60, wait=1.0, must=6)
        self.closed = self.near = False
        self.port.look("released")
        self._to("up_again", np.r_[self.release, CARRY_M], 0.08, free=7, tol=0.05)
        need(held, f"到盒口时手指反馈 {look.fingers}，方块可能途中掉落")

    def _leave_table(self):
        """抓取没成时撤离：放低、张手、后退、升起。"""
        if self.closed:
            if self.grasp_point is not None:
                # 没提起来时手还在抓取高度，再往下放会压到桌面，直接张手。
                rise = float((self.twin.pinch(self.port.look("before_put_down").joints) - self.grasp_point)[2])
                need(abs(rise - LIFT_M) < 0.015, f"实测提起 {rise * 1000:.0f} mm，与指令 {LIFT_M * 1000:.0f} mm 不符，不能放低")
                self._to("put_down", self.grasp_point + [0, 0, 0.003], 0.03, limit=[0.1] * 7)
            self._hand("let_go", PRE_CLOSE, wait=0.8, must=6)
            self.closed = False
        if self.near:
            here = self.twin.pinch(self.q)
            c, s = np.cos(self.yaw), np.sin(self.yaw)
            self._to("back", here + [-c * 0.028, -s * 0.028, BACK_RISE_M], 0.03)
            self._to("rise", np.r_[(here + [-c * 0.030, -s * 0.030, 0])[:2], 0.12], 0.05)
            self.near = False

    def _home(self):
        self._to("retreat", np.r_[self.twin.table_xy(RETREAT_XY), RETREAT_M], 0.10, yaw=0.0, tol=0.05)
        self._move("center_back", CENTER_ARM, 0.10, tol=0.05, limit=HOME_LIMIT)
        self._hand("open", OPEN_HAND, must=6)
        for name in ("reach_high", "lift_behind", "tuck_back"):
            self._move(name + "_back", SAFE_TRANSIT_QPOS["left"][name], 0.12, tol=TRANSIT_TOL, limit=HOME_LIMIT, trim=False)
        self._move("rest", None, 0.15, tol=TRANSIT_TOL, limit=FAR_LIMIT, trim=False)
        self.port.finish()

    def run(self) -> dict[str, Any]:
        """正常返回时手臂已收回。MotionFault 会原样抛出，此时手臂停在原地。"""
        error = ""
        # 起步和最后回垂臂走同一段，起点不合适就不接管手臂。
        need(self.start.shape == (7,) and np.isfinite(self.start).all(), f"左臂起点无效 {self.start}")
        self._check_torso("起步", SAFE_TRANSIT_QPOS["left"]["tuck_back"])
        self.port.begin()
        self._raise()
        try:
            self._approach()
            self._grasp()
            self._carry()
        except SkillStop as exc:
            error = f"{self.stage}：{exc}"
            if self.stage in ("搬运", "松手") and self.closed:
                raise MotionFault(f"{error}。手里可能还夹着方块，手臂停在原地") from exc
        try:
            self._leave_table()
            self._home()
        except SkillStop as exc:
            raise MotionFault(f"收臂时{exc}，手臂停在原地。此前：{error or '无异常'}") from exc
        return {"ok": not error, "error": error, "stage": self.stage, "views": self.views,
                "hand_events": self.hand_events, "arm_ctrl_mode_restored": True}


def plan_left_pinch(color, block_xy, box_xy, plane_in_base, robot_xml=ROBOT_XML, hand_xml=HAND_XML) -> dict[str, Any]:
    """按头部相机坐标预演整条路线，返回可执行的计划。够不到或会碰撞时抛出 SkillStop。"""
    need(color in COLORS, f"颜色只支持 {list(COLORS)}，收到 {color!r}")
    block_xy, box_xy = [[float(v) for v in p[:2]] for p in (block_xy, box_xy)]
    need(np.isfinite([*block_xy, *box_xy]).all(), "坐标无效")
    need(BLOCK_X[0] <= block_xy[0] <= BLOCK_X[1] and BLOCK_Y[0] <= block_xy[1] <= BLOCK_Y[1],
         f"方块 {np.round(block_xy, 3).tolist()} 超出左手低桌抓取范围 x {BLOCK_X}、y {BLOCK_Y}")
    twin = Twin(plane_in_base, block_xy, box_xy, robot_xml, hand_xml)
    try:
        center = np.r_[twin.table_xy(block_xy), twin.half_height]
        port = PlanPort(twin, Block(center, 0.0, np.array([48.6, 48.6])))
        skill = LeftPinchSkill(twin, port, color, block_xy, box_xy)
        report = skill.run()
        need(report["ok"], report["error"])
        shown = ("hover", "slide", "lift", "carry_1.00", "down", "center_back")
        waypoints = [{"arm": "left", "tag": s["tag"], "ik_err_mm": 0.0,
                      "xyz": np.round(twin.base_xyz(twin.pinch(s["q"])), 4).tolist()}
                     for s in port.steps if s["tag"] in shown]
    except MotionFault as exc:
        raise SkillStop(str(exc)) from exc
    finally:
        twin.close()
    return {"program_type": PROGRAM_TYPE, "arms_used": ["left"], "arm": "left", "primitive": "pinch_to_box",
            "skill": {"color": color, "block_xy": block_xy, "box_xy": box_xy,
                      "plane_in_base": [float(v) for v in plane_in_base]},
            "step_count": len(port.steps), "max_ik_err_mm": round(twin.worst_error_m * 1000, 2), "steps": port.steps,
            "waypoints_3d": [{"idx": i + 1, **w} for i, w in enumerate(waypoints)]}


def execute_left_pinch(plan, port, *, correct=True, robot_xml=ROBOT_XML, hand_xml=HAND_XML) -> dict[str, Any]:
    """用给定的接口执行计划。真机和仿真只差这个接口。"""
    s = plan["skill"]
    twin = Twin(s["plane_in_base"], s["block_xy"], s["box_xy"], robot_xml, hand_xml)
    try:
        return LeftPinchSkill(twin, port, s["color"], s["block_xy"], s["box_xy"], correct=correct).run()
    finally:
        twin.close()
