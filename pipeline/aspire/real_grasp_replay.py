"""用 9 次真机抓取检验低桌仿真：摆好实测的手和方块，按真机指令合拢、提起，看仿真能否夹住。

真机 9 次全部夹起。仿真复现得越多、手指停住的位置越接近，接触模型越可信。
手臂直接走真机关节角，只检验手和接触。方块位置来自腕部相机，误差约几毫米，
所以同时在 ±2.5 mm 内挪动方块，看结果是否稳定，单看零偏移的成功数没有意义。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.real_grasp_replay --offsets
"""

import argparse
import json
from multiprocessing import Pool

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, real_cases
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML

CLOSE_S, LIFT_S, HOLD_S = 5.0, 2.0, 1.8
OFFSETS_MM = ((0, 0, 0), (2.5, 0, 0), (-2.5, 0, 0), (0, 2.5, 0), (0, -2.5, 0), (0, 0, 2.5), (0, 0, -2.5))


def replay(index: int, offset_mm=(0, 0, 0), real_dynamics=True, prepare=None) -> dict:
    """回放一次抓取。prepare(env) 可在开始前改模型参数，用于接触参数对比。"""
    case = real_cases()[index]
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case, real_dynamics=real_dynamics)
    try:
        return _run(env, index, offset_mm, prepare)
    finally:
        env.close()


def _hand_levels(grasps):
    steps = grasps["hand_command_steps"]
    return [s[0] for s in steps], np.array([s[1] for s in steps], float)


def _place(env, item, offset_mm, prepare=None) -> np.ndarray:
    """手、方块、桌面和纸盒摆到合拢前的实测位置，返回方块中心。"""
    m, d, scene = env.model, env.data, env.scene
    half = scene.block_half[2]
    center = np.array(scene.base_pos) + scene.base_rotation @ np.array(item["block_center_base_m"])
    center += np.array(offset_mm) / 1000
    # 近桌时关节推算的手偏高。桌面跟着实测方块底面走，手和方块的相对位置才与真机一致。
    m.geom_pos[env.table_geom, 2] += center[2] - half - scene.table_height
    if prepare:
        prepare(env)
    mujoco.mj_resetData(m, d)
    if env.real_left is not None:
        env.real_left.reset()
    d.qpos[env.arm_qpos["right"]] = d.ctrl[env.arm_ctrl["right"]] = [0.2, -0.1, 0, -0.2, 0, 0, 0]
    d.qpos[env.arm_qpos["left"]] = d.ctrl[env.arm_ctrl["left"]] = item["arm_before_rad"]
    fingers = env._finger_targets_from_cmd6("left", _hand_levels(env.scene.profile["real_grasps"])[1][0])
    d.qpos[env.finger_qpos["left"]] = d.ctrl[env.finger_ctrl["left"]] = fingers
    block = m.jnt_qposadr[m.joint("foam_block_free").id]
    d.qpos[block:block + 3] = center
    d.qpos[block + 3:block + 7] = Rotation.from_euler("z", item["block_yaw_deg"], degrees=True).as_quat(scalar_first=True)
    d.qpos[m.jnt_qposadr[m.joint("cardboard_box_free").id] + 2] = center[2] - half
    mujoco.mj_forward(m, d)
    return center


def _run(env, index, offset_mm, prepare):
    m, d = env.model, env.data
    grasps = env.scene.profile["real_grasps"]
    item = grasps["items"][index]
    center = _place(env, item, offset_mm, prepare)
    arm_c, fin_q, fin_c = env.arm_ctrl["left"], env.finger_qpos["left"], env.finger_ctrl["left"]
    before, lifted = np.array(item["arm_before_rad"]), np.array(item["arm_lifted_rad"])
    times, levels = _hand_levels(grasps)

    def fingers(t):
        return env._finger_targets_from_cmd6("left", [np.interp(t, times, c) for c in levels.T])

    palm = d.body("zarm_l7_link")
    force = np.zeros(6)
    rows = []
    start_rot = None
    total = round((CLOSE_S + LIFT_S + HOLD_S) / m.opt.timestep)
    every = round(0.05 / m.opt.timestep)
    for i in range(total):
        t = i * m.opt.timestep
        w = np.clip((t - CLOSE_S) / LIFT_S, 0, 1)
        d.ctrl[arm_c] = before + w * (lifted - before)
        d.ctrl[fin_c] = fingers(t)
        mujoco.mj_step(m, d)
        if i % every:
            continue
        hand = palm.xmat.reshape(3, 3)
        body = d.body("foam_block")
        relative = hand.T @ body.xmat.reshape(3, 3)
        if start_rot is None:
            start_rot = relative.copy()
        thumb = others = 0.0
        for k, contact in enumerate(d.contact):
            pair = {contact.geom1, contact.geom2}
            if env.block_geom not in pair:
                continue
            other = (pair - {env.block_geom}).pop()
            if other in env.hand_geoms["left"]:
                mujoco.mj_contactForce(m, d, k, force)
                if "thumb" in m.geom(other).name:
                    thumb += force[0]
                else:
                    others += force[0]
        turned = np.degrees(np.linalg.norm(Rotation.from_matrix(start_rot.T @ relative).as_rotvec()))
        rows.append([t, body.xpos[2] - center[2], thumb, others, turned,
                     *(hand.T @ (body.xpos - palm.xpos)), *env._finger_reading("left", d.qpos[fin_q])])
    rows = np.array(rows)
    tail = rows[rows[:, 0] > CLOSE_S + LIFT_S + 0.5]
    held = bool((tail[:, 1] > 0.015).all() and (tail[:, 2] > 0.2).all() and (tail[:, 3] > 0.2).all())
    closed = rows[(rows[:, 0] > CLOSE_S - 1) & (rows[:, 0] < CLOSE_S)]
    slip = np.linalg.norm(tail[:, 5:8] - tail[0, 5:8], axis=1).max() * 1000
    return {
        "id": item["id"], "offset_mm": list(offset_mm), "held": held,
        "turned_deg": round(float(np.median(closed[:, 4])), 1), "slip_mm": round(float(slip), 2),
        "finger_force_n": round(float(np.median(tail[:, 3])), 1),
        "reading": np.median(closed[:, 8:], axis=0).round(1).tolist(), "real_reading": item["hand_closed"],
    }


def replay_into_box(real_dynamics=True) -> dict:
    """首次入盒的整回合：夹取、搬运、松手。手臂只给指令，由实测动态决定实际走到哪里。"""
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0], real_dynamics=real_dynamics)
    try:
        m, d, scene = env.model, env.data, env.scene
        grasps = scene.profile["real_grasps"]
        item, route = grasps["items"][0], np.array(grasps["carry_to_box"]["arm_rad"])
        center = _place(env, item, (0, 0, 0))
        times, levels = _hand_levels(grasps)
        arm_c, fin_c = env.arm_ctrl["left"], env.finger_ctrl["left"]
        for t in np.arange(0, CLOSE_S, m.opt.timestep):
            d.ctrl[arm_c] = np.array(item["arm_before_rad"])
            d.ctrl[fin_c] = env._finger_targets_from_cmd6("left", [np.interp(t, times, c) for c in levels.T])
            env._mj_step()
        held = False
        for target in route:
            start = d.ctrl[arm_c].copy()
            count = max(1, round(float(np.abs(target - start).max()) / 0.2 / m.opt.timestep))
            for w in np.linspace(0, 1, count):
                d.ctrl[arm_c] = start + w * (target - start)
                env._mj_step()
            held = held or d.body("foam_block").xpos[2] - center[2] > 0.05
        env._settle_real_left(route[-1]) if env.real_left else None
        d.ctrl[fin_c] = env._finger_targets_from_cmd6("left", [0, 100, 0, 0, 0, 0])
        for _ in range(round(2.0 / m.opt.timestep)):
            env._mj_step()
        box = d.body("cardboard_box")
        inside = box.xmat.reshape(3, 3).T @ (d.body("foam_block").xpos - box.xpos)
        half = np.array(scene.box_outer) / 2 - scene.box_wall
        return {
            "lifted": bool(held), "block_in_box_mm": (inside * 1000).round().tolist(),
            "in_box": bool((np.abs(inside[:2]) < half).all() and 0 < inside[2] < scene.box_height),
            "box_shift_mm": round(float(np.linalg.norm(box.xpos[:2] - env.case["box_xy"])) * 1000, 1),
        }
    finally:
        env.close()


def _job(args):
    return replay(*args)


def summarize(rows: list[dict]) -> dict:
    held = [r for r in rows if r["held"]]
    pick = lambda key: round(float(np.median([r[key] for r in held])), 1) if held else None
    return {
        "held": len(held), "total": len(rows),
        "by_offset": {str(o): sum(r["held"] for r in rows if tuple(r["offset_mm"]) == o)
                      for o in dict.fromkeys(tuple(r["offset_mm"]) for r in rows)},
        "turned_deg": pick("turned_deg"), "slip_mm": pick("slip_mm"), "finger_force_n": pick("finger_force_n"),
        "index_reading_error": round(float(np.median([r["reading"][2] - r["real_reading"][2] for r in held])), 1)
        if held else None,
    }


def main():
    parser = argparse.ArgumentParser(description="用真机抓取检验低桌仿真的手和接触")
    parser.add_argument("--offsets", action="store_true", help="把方块在 ±2.5 mm 内挪动，共 63 次")
    parser.add_argument("--plain", action="store_true", help="关闭实测手部参数，作对照")
    parser.add_argument("--place", action="store_true", help="只跑首次入盒的整回合")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--json", action="store_true", help="输出逐次结果")
    args = parser.parse_args()
    if args.place:
        print(json.dumps(replay_into_box(not args.plain), ensure_ascii=False))
        return
    count = len(real_cases())
    offsets = OFFSETS_MM if args.offsets else OFFSETS_MM[:1]
    work = [(i, o, not args.plain) for o in offsets for i in range(count)]
    with Pool(args.jobs) as pool:
        rows = pool.map(_job, work, chunksize=1)
    print(json.dumps(rows if args.json else summarize(rows), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
