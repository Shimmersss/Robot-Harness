"""在仿真里跑左手低桌抓取技能，和真机共用 `left_pinch_skill.py`。不连接机器人。

关节反馈里加入固定误差，复现「推算高度比实际高」的近桌偏差。`--no-correct` 关掉腕部相机修正作对照。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.left_pinch_sim --jobs 5
"""

import argparse
import json
from multiprocessing import Pool

import numpy as np

from pipeline.aspire.kuavo_box_env import LEFT_WRIST_CAMERA, KuavoBoxEnv, real_cases
from pipeline.aspire.left_pinch_skill import Look, MotionFault, SkillStop, execute_left_pinch, plan_left_pinch
from pipeline.aspire.low_table_pinch import sample_case
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML

REST = np.array([0.16, 0.0, 0.0, -0.4, 0.0, 0.0, 0.0])
# 反馈减实际，弧度。抓取姿势下推算高度依次约偏高 6、13、22 mm，真机为 5.5–17.6 mm，中位 8.5 mm。
JOINT_ERRORS = {"none": [0] * 7, "low": [-0.010, 0, 0, -0.004, 0, 0, 0],
                "median": [-0.020, 0, 0, -0.008, 0, 0, 0], "high": [-0.034, 0, 0, -0.014, 0, 0, 0]}


class SimPort:
    """把技能的动作落到物理仿真上。技能看到的关节角带误差，看不到仿真真值。"""

    def __init__(self, env, joint_error=JOINT_ERRORS["median"]):
        self.env, self.error = env, np.asarray(joint_error, float)
        # 仿真只有一盏顶灯，手的影子会把方块顶面压到近黑，真机画面没有这种情况。
        env.model.light_castshadow[:] = 0
        self.rest = REST.copy()
        self.start = REST + self.error  # 技能看到的起点和反馈一样带误差
        self.command = self.start.copy()
        env.data.qpos[env.arm_qpos["left"]] = REST
        env.data.ctrl[env.arm_ctrl["left"]] = REST
        env.real_left.reset()
        env._step_interpolate_cmd6("left", REST, [0.0] * 6, 1.0)
        env.arms_moved.add("left")

    def begin(self): ...
    def finish(self): ...
    def stop_requested(self): return False

    def move(self, name, joints, speed, *, trim=True, **_):
        env = self.env
        goal = self.rest if joints is None else np.asarray(joints, float) - self.error
        here = env.data.ctrl[env.arm_ctrl["left"]]
        env._step_interpolate_cmd6("left", goal, env.hand_cmd_6["left"], max(0.05, 1.5 * np.abs(goal - here).max() / speed))
        env._settle_real_left(goal)
        self.command = goal + self.error

    def hand(self, levels, *, rate=40, wait=0.6, must=None):
        env = self.env
        hold = env.data.ctrl[env.arm_ctrl["left"]].copy()
        change = np.abs(np.array(levels, float) - env.hand_cmd_6["left"]).max()
        env._step_interpolate_cmd6("left", hold, list(levels), max(0.05, change / rate))
        env._step_interpolate_cmd6("left", hold, list(levels), wait)
        fingers = self._fingers()
        # 仿真里无名指、小指全张时读数停在 6 左右，比真机多放 2 级。
        if must is not None and np.abs(np.array(fingers) - levels).max() > must + 2:
            raise MotionFault(f"手指未到位 {fingers}")
        return fingers

    def _fingers(self):
        env = self.env
        return env._finger_reading("left", env.data.qpos[env.finger_qpos["left"]])

    def look(self, name):
        env = self.env
        seen = env._camera_observation(LEFT_WRIST_CAMERA)
        return Look(env.data.qpos[env.arm_qpos["left"]] + self.error, self.command.copy(), self._fingers(),
                    seen.rgb, seen.depth_m, seen.intrinsics)


def make_plan(env, case, head_error_m=(0.0, 0.0)):
    """方块和纸盒坐标换到基座系，相当于头部相机给出的结果。head_error_m 是人为加入的定位误差。"""
    scene = env.scene

    def base(xy):
        point = np.array([*xy, scene.table_height]) - scene.base_pos
        return scene.base_rotation.T @ point

    return plan_left_pinch("orange", base(case["block_xy"])[:2] + head_error_m, base(case["box_xy"])[:2],
                           scene.profile["table"]["plane_in_base"])


def run_case(case, *, joint_error="median", correct=True, head_error_m=(0.0, 0.0), plan=None):
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case, real_dynamics=True)
    try:
        port = SimPort(env, JOINT_ERRORS[joint_error])
        plan = plan or make_plan(env, case, head_error_m)
        report = execute_left_pinch(plan, port, correct=correct)
        result = env.evaluate_episode()
        return {"id": case["id"], "success": result["success"], "report": report, "evaluation": result}
    finally:
        env.close()


def _job(args):
    case, options = args
    try:
        r = run_case(case, **options)
    except (SkillStop, MotionFault) as exc:
        return {"id": case["id"], "success": False, "error": f"{type(exc).__name__}: {exc}"}
    ev, views = r["evaluation"], r["report"]["views"]
    return {"id": case["id"], "success": r["success"], "error": r["report"]["error"],
            "rise_mm": [v["above_nominal_mm"] for v in views], "slide": [v["hand_minus_block_mm"] for v in views if v["name"] == "slide"],
            "table_steps": ev["table_collision_steps"], "box_wall_steps": ev["box_wall_hit_steps"],
            "box_shift_mm": round(ev["box_shift_m"] * 1000, 1),
            "block_in_box_mm": [round(v * 1000) for v in ev["block_in_box_xyz_m"]]}


def main():
    parser = argparse.ArgumentParser(description="仿真里跑左手低桌抓取技能，默认 9 个真机位置")
    parser.add_argument("--random", type=int, default=0, metavar="N", help="改跑 N 个随机位置")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--joint-error", choices=JOINT_ERRORS, default="median")
    parser.add_argument("--head-error-mm", type=float, default=0.0, help="头部定位误差，方向随机")
    parser.add_argument("--no-correct", action="store_true", help="关掉腕部相机修正")
    parser.add_argument("--jobs", type=int, default=5)
    args = parser.parse_args()
    cases = [sample_case(args.seed + i) for i in range(args.random)] or real_cases()
    jobs = []
    for i, case in enumerate(cases):
        angle = np.random.default_rng(i).uniform(0, 2 * np.pi)
        error = args.head_error_mm / 1000 * np.array([np.cos(angle), np.sin(angle)])
        jobs.append((case, {"joint_error": args.joint_error, "correct": not args.no_correct, "head_error_m": tuple(error)}))
    with Pool(args.jobs) as pool:
        for row in pool.imap(_job, jobs):
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
