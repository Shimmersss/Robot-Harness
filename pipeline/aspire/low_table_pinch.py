"""低桌的掌心朝下捏取手姿，接在视觉闭环策略上使用。只用于仿真，不连接机器人。

默认腕姿拇指朝上、从侧面抓，低桌上够不到。这里改用 9 次真机抓取的手姿：
掌心朝下，腕部两轴归零，先停在方块后上方，降到桌边再向前滑，把方块套进手指间后合拢。
从正上方直下会让对掌的拇指压到方块。捏合点和平均朝向由场景文件里的真机关节角算出。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.low_table_pinch
"""

import argparse
import json
from multiprocessing import Pool

import mujoco
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from pipeline.aspire.feedback_rgbd_v3 import _points, _trim
from pipeline.aspire.feedback_v3 import _MotionError, _Simulation, run_episode
from pipeline.aspire.kuavo_box_env import HOME_ARM_QPOS, TCP_SITES, KuavoBoxEnv, real_cases
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.table_frame import TableFrame

ARM_SPEED = 0.4  # rad/s，关节指令的最大速度
STEP_M = 0.02  # 直线段的路点间隔
TOLERANCE_M = 0.008
OPEN_HAND = (0, 100, 0, 0, 0, 0)
SETTLE_S = 1.0
# 真机 9 次合拢前的共同路线，相对捏合点：后方 23 mm、上方 65 mm，降到底后前滑。
# 真机滑到位时高 0–4 mm，这里取 5 mm，拇指尖不再擦桌。
BACK_M, UP_M, GRASP_Z_M = 0.023, 0.065, 0.005
# 起始姿势把左肩外展，左臂才不会挡住最外侧的方块。
LOOK_ARM = np.array([HOME_ARM_QPOS["left"][0], 0.9, *HOME_ARM_QPOS["left"][2:]], dtype=float)
# 左臂够不到盒子正中，落点往机器人一侧和左侧让。方块距盒壁仍有 50 mm 以上。
RELEASE_OFFSET = np.array([-0.045, 0.055])
# 手跟随方块转角的比例。真机只略微跟随。仿真里不跟随时，转角 30° 会掉落。
YAW_FOLLOW = 1.0


def table_frame(env) -> TableFrame:
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = env.scene.base_rotation, env.scene.base_pos
    return TableFrame(pose, env.scene.table_height)


def block_yaw(frame) -> float | None:
    """方块顶面相对桌面 x 轴的转角，范围 ±45°。看不清顶面时返回 None。"""
    r, g, b = frame.rgb.astype(np.int16).transpose(2, 0, 1)
    orange = (r > 155) & (g > 55) & (g < 155) & (b < 75) & (r - g > 55) & (g - b > 25)
    points = _points(orange, frame.depth_m, frame.intrinsics, frame.base_from_camera)
    if len(points) < 100:
        return None
    points = _trim(points)
    top = points[points[:, 2] >= np.percentile(points[:, 2], 95) - 0.006]
    if len(top) < 60:
        return None
    # 逐度旋转，外接矩形面积最小时边与坐标轴平行。
    angles = np.radians(np.arange(-45, 45))
    c, s = np.cos(angles), np.sin(angles)
    sides = np.stack([np.ptp(np.outer(top[:, 0], c) + np.outer(top[:, 1], s), axis=0),
                      np.ptp(np.outer(top[:, 1], c) - np.outer(top[:, 0], s), axis=0)])
    best = int(np.argmin(sides.prod(axis=0)))
    if sides[:, best].min() < 0.7 * sides[:, best].max():
        return None  # 被手挡住一部分，边的方向不可信
    return float(angles[best])


class PinchKinematics:
    """由真机合拢前的关节角得到捏合点和手的朝向，再为新位置求左臂关节角。"""

    def __init__(self, env):
        self.env, self.model, self.data = env, env.model, mujoco.MjData(env.model)
        self.index = env.arm_qpos["left"]
        self.low, self.high = env.arm_limits["left"]
        self.margin = 1e-3  # 关节角离限位的最小距离
        self.sway = None  # 捏合点由真机关节角算出，这一步不计机身移动
        scene = env.scene
        points, rotations = [], []
        for item in scene.profile["real_grasps"]["items"]:
            tcp, rotation = self._tcp(item["arm_before_rad"])
            block = np.array(scene.base_pos) + scene.base_rotation @ np.array(item["block_center_base_m"])
            points.append(rotation.T @ (block - tcp))
            rotations.append(rotation)
        self.pinch_in_tcp = np.mean(points, axis=0)
        self.pinch_spread_m = np.std(points, axis=0)
        self.palm_down = Rotation.from_matrix(rotations).mean()
        self.grasp_arm = np.mean([i["arm_before_rad"] for i in scene.profile["real_grasps"]["items"]], axis=0)
        # 抓取时后三个关节固定在真机用过的值，只留肩和肘。
        self.wrist = np.round(self.grasp_arm[4:], 2) + 0.0  # 末两轴的读数是 0，用标定后的真实角时不是
        self.sway = env.sway

    def _tcp(self, joints):
        self.data.qpos[self.index] = joints
        mujoco.mj_kinematics(self.model, self.data)
        site = self.data.site(TCP_SITES["left"])
        point, rotation = site.xpos.copy(), site.xmat.reshape(3, 3).copy()
        if self.sway is None:
            return point, rotation
        mujoco.mj_comPos(self.model, self.data)
        return self.sway.carry_along(self.data, point, rotation)

    def point(self, joints) -> np.ndarray:
        tcp, rotation = self._tcp(joints)
        return tcp + rotation @ self.pinch_in_tcp

    def solve(self, target_world, yaw, seed, free=4, position_weight=20.0, extra=None):
        """返回关节角和捏合点误差。free 是放开的关节数：抓取段 4，其余 5 或 7，剩下的保持抓取时的值。

        extra 由关节角给出附加残差，例如离机身太近的惩罚。
        """
        goal = Rotation.from_euler("z", yaw) * self.palm_down
        seed = np.asarray(seed, float)
        fixed = np.r_[np.zeros(4), self.wrist][free:]

        def joints(x):
            return np.r_[x, fixed]

        def residual(x):
            tcp, rotation = self._tcp(joints(x))
            turn = (goal.inv() * Rotation.from_matrix(rotation)).as_rotvec()
            position = (tcp + rotation @ self.pinch_in_tcp - target_world) * position_weight
            more = [] if extra is None else [extra(joints(x))]
            return np.r_[position, 0.1 * turn, 0.01 * (x - seed[:free]), more]

        margin = np.broadcast_to(self.margin, 7)[:free]
        low, high = self.low[:free] + margin, self.high[:free] - margin
        found = least_squares(residual, np.clip(seed[:free], low, high), bounds=(low, high), max_nfev=80)
        q = joints(found.x)
        return q, float(np.linalg.norm(self.point(q) - target_world))


class PinchSimulation(_Simulation):
    """替换运动原语。坐标都是方块中心在桌面系的位置，策略的判断和重试逻辑不变。"""

    def __init__(self, env, disturbance="none"):
        super().__init__(env, disturbance, table_frame(env))
        self.kinematics = PinchKinematics(env)
        if env.real_left is not None:
            # 停点要靠指令越过目标才能克服摩擦和固定偏差，目标贴着限位时指令会被截住，差十几毫弧度停下。
            self.kinematics.margin = env.real_left.band + np.abs(env.real_left.bias) + 0.003
        self.yaw = 0.0
        self.yaw_locked = False
        self.holding = False
        self.block_in_view = True
        steps = env.scene.profile["real_grasps"]["hand_command_steps"]
        self.close_times = [s[0] for s in steps]
        self.close_levels = np.array([s[1] for s in steps], float)
        self.arm = "left"
        self.home()

    def observe(self):
        frame, state, stamp = super().observe()
        if not self.holding and not self.yaw_locked:
            yaw = block_yaw(frame)
            self.block_in_view = yaw is not None
            if yaw is not None:
                self.yaw = yaw * YAW_FOLLOW
        return frame, state, stamp

    release_offset = RELEASE_OFFSET

    def _along(self, back, up) -> np.ndarray:
        c, s = np.cos(self.yaw), np.sin(self.yaw)
        return np.array([-c * back, -s * back, up])

    @property
    def approach_offset(self) -> np.ndarray:
        return self._along(BACK_M, UP_M)

    def reach(self, xyz):
        """从预抓位降到桌边，再前滑到捏合点。"""
        self.move(xyz + self._along(BACK_M, GRASP_Z_M))
        self.move(xyz + self._along(0.0, GRASP_Z_M))

    def tool_xyz(self) -> np.ndarray:
        """当前捏合点，桌面系。"""
        world = self.kinematics.point(self.env.data.qpos[self.env.arm_qpos["left"]])
        return world - [0, 0, self.table_frame.height_m]

    def _record(self, action, ok, steps, target=None, error=""):
        self.actions.append({"action": action, "arm": self.arm, "ok": ok, "target_xyz": target,
                             "steps": steps, "error": error})
        if not ok:
            raise _MotionError(f"{action} 未完成，{error}")

    def _arm_to(self, joints) -> int:
        env = self.env
        delta = float(np.abs(joints - env.data.ctrl[env.arm_ctrl["left"]]).max())
        # 平滑插值的峰值速度是平均值的 1.5 倍。
        seconds = max(0.05, 1.5 * delta / ARM_SPEED)
        return env._step_interpolate_cmd6("left", joints, env.hand_cmd_6["left"], seconds)

    def move(self, xyz):
        target = [float(v) for v in xyz]
        env = self.env
        if self.arm != "left":
            self._record("move", False, 0, target, "低桌手姿只有左手的实测数据")
        env.arms_moved.add("left")
        goal = np.array(target) + [0, 0, self.table_frame.height_m]
        joints = env.data.qpos[env.arm_qpos["left"]].copy()
        start = self.kinematics.point(joints)
        count = max(1, int(np.ceil(np.linalg.norm(goal - start) / STEP_M)))
        # 松手后要从盒口上方撤回，腕部同样放开，回家后才归零。
        free = self.holding or self.yaw_locked
        path, seed = [], joints if free else self.kinematics.grasp_arm
        for w in np.linspace(0, 1, count + 1)[1:]:
            # 离家动作的起点手姿不同，直接转到预抓位，其余走直线。
            point = start + w * (goal - start) if free or self._near_grasp_pose(joints) else goal
            seed, error = self.kinematics.solve(point, self.yaw, seed, 7 if free else 4)
            if error > TOLERANCE_M:
                env.ik_failures += 1
                self._record("move", False, 0, target, f"逆解误差 {error * 1000:.1f} 毫米")
            path.append(seed)
            if point is goal:
                break
        steps = sum(self._arm_to(q) for q in path)
        for _ in range(3):
            if env.real_left is not None:
                steps += env._settle_real_left(path[-1])
            reached = self.kinematics.point(env.data.qpos[env.arm_qpos["left"]])
            error = float(np.linalg.norm(reached - goal))
            if error < 0.003 or env.real_left is None:
                break
        self._record("move", error <= 0.012, steps, target, "" if error <= 0.012 else f"到位误差 {error * 1000:.1f} 毫米")

    def _near_grasp_pose(self, joints):
        return bool(np.abs(joints[4:] - self.kinematics.wrist).max() < 0.1)

    def _hand(self, levels, seconds) -> int:
        env = self.env
        return env._step_interpolate_cmd6("left", env.data.ctrl[env.arm_ctrl["left"]].copy(), list(levels), seconds)

    def open(self):
        levels = OPEN_HAND if self.holding else self.close_levels[0]
        steps = self._hand(levels, 1.0) + self._hand(levels, 0.5)
        self.yaw_locked = self.holding  # 松手后竖直撤离，回家后再重新看转角
        self.holding = False
        self._record("open", True, steps)

    def close(self):
        if self.disturbance == "empty_grasp":
            self.disturbance = "none"
            self._record("hold_open", True, self._hand(self.close_levels[0], 1.0))
            return
        steps = 0
        for t0, t1, level in zip(self.close_times, self.close_times[1:], self.close_levels[1:]):
            steps += self._hand(level, t1 - t0)
        steps += self._hand(self.close_levels[-1], SETTLE_S)
        self.holding = True
        self._record("close", True, steps)

    def after_lift(self):
        if self.disturbance == "drop":
            self.disturbance = "none"
            self._record("early_release", True, self._hand(OPEN_HAND, 1.0))

    def home(self):
        env = self.env
        env.arms_moved.add("left")
        steps = self._arm_to(np.clip(LOOK_ARM, *env.arm_limits["left"]))
        if env.real_left is not None:
            steps += env._settle_real_left(LOOK_ARM)
        self._record("home", True, steps)
        self.yaw_locked = self.holding = False


def sample_case(seed: int) -> dict:
    """真机抓过的桌面范围内的随机位置。方块转角 ±35°，纸盒中心 ±15 mm。"""
    rng = np.random.default_rng(seed)
    box = np.array(real_cases()[0]["box_xy"]) + rng.uniform(-0.015, 0.015, 2)
    return {
        "id": f"left_760-random-{seed:04d}", "profile": "left_760", "expected_arm": "left",
        "block_xy": (float(rng.uniform(0.46, 0.53)), float(rng.uniform(0.21, 0.48))),
        "block_yaw_deg": float(rng.uniform(-35, 35)), "box_xy": tuple(box.tolist()),
    }


def run_case(case, *, real_dynamics=True, **options) -> dict:
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case, real_dynamics=real_dynamics)
    try:
        return run_episode(env, simulation=PinchSimulation, **options)
    finally:
        env.close()


def _job(args):
    case, options = args
    result = run_case(case, **options)
    ev = result["evaluation"]
    return {"id": case["id"], "success": result["success"], "attempts": result["attempts"],
            "failure_reason": result["failure_reason"], "table_steps": ev["table_collision_steps"],
            "box_wall_steps": ev["box_wall_hit_steps"], "box_shift_mm": round(ev["box_shift_m"] * 1000, 1),
            "block_in_box_mm": [round(v * 1000) for v in ev["block_in_box_xyz_m"]],
            "errors": [a["error"] for a in result["actions"] if not a["ok"]],
            "events": [e["type"] for e in result["events"]]}


def main():
    parser = argparse.ArgumentParser(description="低桌掌心朝下捏取，跑 9 个真机位置")
    parser.add_argument("--random", type=int, default=0, metavar="N", help="改跑 N 个随机位置")
    parser.add_argument("--seed", type=int, default=0, help="随机位置的起始种子")
    parser.add_argument("--jobs", type=int, default=5)
    args = parser.parse_args()
    cases = [sample_case(args.seed + i) for i in range(args.random)] or real_cases()
    with Pool(args.jobs) as pool:
        for row in pool.imap(_job, [(c, {}) for c in cases]):
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
