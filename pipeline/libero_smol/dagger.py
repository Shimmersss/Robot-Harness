"""在真实的 SmolVLA 仿真轨迹上触发 ASPIRE 接管，采集一轮干预式 DAgger。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from pipeline.libero_smol.aspire_teacher import Panda, PandaController, localize
from pipeline.libero_smol.collect import FRAMES, HZ, SIZE, TASK, pack_images, pack_state
from pipeline.libero_smol.pack import encode
from pipeline.libero_smol.rollout import Policy, video, write_json


def decide(t, tcp, width, block, basket, proposal, closed):
    """只看当前视觉、手臂反馈与下一个待执行动作，不读仿真真值或测试初态。"""
    if block is not None:
        offset = np.abs(np.subtract(tcp[:2], block[:2]))
        if not closed and block[2] < .04 and (offset[0] > .037 or offset[1] > .017):
            return "off_center"
        if closed and block[2] < .04 and (tcp[2] - block[2] > .045 or width < .012):
            return "empty_grasp"
    if closed:
        if t >= 96 and tcp[2] < .045:
            return "empty_grasp"
        center = block if block is not None else tcp
        if proposal[6] < 0 and np.linalg.norm(np.subtract(center[:2], basket[:2])) > .060:
            return "early_release" if tcp[2] > .035 and width >= .012 else "empty_grasp"
        if (.035 < tcp[2] < .157 and tcp[1] < basket[1] - .105
                and proposal[1] > .32 and proposal[2] < .22 and width >= .012):
            return "low_lift"
    if (t >= 96 and not closed) or t >= 192:
        return "stalled"
    return "none"


def recover(sim, reason, sense, initial):
    """从交接时的同一个物理状态继续。仍夹持则继续搬运，否则让 ASPIRE 重新抓取。"""
    tcp = sim.obs["robot0_eef_pos"].copy()
    params = dict(grasp_dx=-.017, grasp_dy=0., grasp_dz=-.003,
                  approach_back=0., approach_side=0., approach_up=.12,
                  lift_clearance=.09, release_clearance=.041, release_dx=-.005, release_dy=0.)
    controller = PandaController(sim, params, True, None)
    controller.attempt = 1
    if reason in ("early_release", "low_lift"):
        sim.grip = 1.
        sim.stage = "hold"
        # 已经抬起时继续夹持，估计盒子中心相对末端的偏移，先过篮沿再下降。
        above = float(initial["rim_z"]) + .087
        if tcp[2] < above - .015:
            sim.drive(np.r_[tcp[:2], above], int(np.ceil((above-tcp[2])/.008)) + 6)
        held = controller.observe("lift", "接管后复测夹持位置")
        block = held["block_xyz"] or sense["block_xyz"]
        xy = sim.obs["robot0_eef_pos"][:2]
        delta = np.clip(np.subtract(block[:2], xy), -.035, .035) if block else np.zeros(2)
        target = np.array(initial["box_xyz"][:2]) - delta
        count = int(np.ceil(np.max(abs(target-xy))/.008)) + 9
        sim.drive(np.r_[target, above], count)
        controller.observe("transfer", "夹持搬运至篮心上方")
        sim.move(np.r_[target, initial["rim_z"] + .041])
        sim.open()
        controller.observe("release", "复核释放")
        sim.move(np.r_[target, above+.04])
    else:
        sim.stage = "retreat"
        sim.grip = -1.
        if tcp[2] < .095 or reason != "off_center":
            if reason != "off_center":
                sim.drive(tcp, 6)
            sim.drive(np.r_[tcp[:2], .136], int(np.ceil(abs(.136 - tcp[2])/.008)) + 6)
        frame = controller.observe("retry", "根据学生留下的状态重新估计抓点")
        if frame["block_xyz"] and frame["box_xyz"] and frame["rim_z"]:
            controller.pick_and_place(frame)
    return controller


def run(env, initial, index, port, out):
    if not 0 <= index < 32:
        raise ValueError("仅允许从训练摆位采集")
    path = out / f"source_{index:03d}"
    path.mkdir()
    # Panda 在此唯一一次重置，无定位偏移、空闭合或执行阻滞。
    sim = Panda(env, initial, np.zeros(3), False, 1.)
    origin = localize(env.sim, False)
    if not origin["box_xyz"] or not origin["rim_z"]:
        raise ValueError("起始篮子不可见")
    student, requests, checks = [], [], []
    reason, start, controller = "none", None, None
    streak, closed, success = 0, False, False
    with closing(Policy(port)) as policy, video(path / "rollout.mp4") as encoder:
        images = pack_images(sim.obs)
        encoder.stdin.write(np.concatenate(images, axis=1).tobytes())
        while len(student) < 240 and not success and start is None:
            state = pack_state(sim.obs)
            block, timing = policy.predict(images, state, index, len(student))
            if block.shape != (32, 7):
                raise ValueError("需要 32 步模型输出")
            requests.append(dict(step=len(student), state=state.tolist(), prediction=block.tolist(), **timing))
            for proposal in block[:240-len(student)]:
                t = len(student)
                state = pack_state(sim.obs)
                step = np.clip(proposal, -1., 1.)
                # 每个动作块及开合转换前观察，按实际执行顺序做决定。
                if t >= 32 and (t % 32 == 0 or (step[-1] < 0 if closed else step[-1] > 0)):
                    sense = localize(env.sim, not closed and state[2] > .065)
                    reason = decide(t, state[:3], np.ptp(state[6:]), sense["block_xyz"],
                                    origin["box_xyz"], step, closed)
                    checks.append(dict(step=t, state=state.tolist(), vision=sense, proposed=step.tolist(),
                                       reason=reason, closed=closed))
                    if reason != "none":
                        start = t
                        policy.close()
                        controller = recover(sim, reason, sense, origin)
                        for pair in sim.frames[1:] + [pack_images(sim.obs)] if sim.frames else []:
                            encoder.stdin.write(np.concatenate(pair, axis=1).tobytes())
                        success = len(sim.actions) >= 10 and all(a["success"] for a in sim.actions[-10:])
                        break
                sim.obs, _, done, _ = env.step(step.astype(float))
                images = pack_images(sim.obs)
                encoder.stdin.write(np.concatenate(images, axis=1).tobytes())
                success = bool(env.check_success())
                student.append(dict(state=state.tolist(), action=step.tolist(), success=success))
                streak = streak + 1 if step[6] > 0 else 0
                closed = closed or streak >= 4
                if success or done:
                    break
            if start is None and done:
                break
    if encoder.returncode:
        raise RuntimeError("采集录像不完整")
    trial = dict(source_index=index, teacher_start=start, reason=reason, success=success,
                 steps=len(student)+len(sim.actions), student_steps=len(student), teacher_steps=len(sim.actions),
                 requests=len(requests))
    trace = dict(trial=trial, initial=origin, requests=requests, checks=checks, student=student,
                 teacher=sim.actions, teacher_observations=controller.trace if controller else [],
                 events=controller.events if controller else [])
    if start is not None and sim.actions:
        if not np.array_equal(sim.states[0], checks[-1]["state"]):
            raise ValueError("交接时手臂状态不连续")
    write_json(path / "trace.json", trace)
    return trial, sim


def save(out, trial, sim, index):
    """从接管的第一步开始取老师标签，填充只用于维持原有视频格式。"""
    if trial["teacher_start"] is None or not trial["success"]:
        return None
    n = min(FRAMES, len(sim.actions))
    if n == 0 or trial["teacher_start"] <= 0:
        raise ValueError("缺少学生或教师动作")
    take = np.arange(FRAMES).clip(max=n-1)
    values = dict(state=np.stack(sim.states[:n])[take], success=True, action_valid=np.arange(FRAMES) < n,
                  action=np.array([a["command"] for a in sim.actions[:n]], np.float32)[take])
    path = out / f"ep_{index:03d}.npz"
    errors = {}
    with TemporaryDirectory(dir=out) as tmp:
        for j, key in enumerate(("main", "wrist")):
            frames = np.stack([sim.frames[t][j] for t in take])
            values[key], errors[key] = encode(frames, Path(tmp) / f"{key}.mp4")
        temp = Path(tmp) / "episode.npz"
        np.savez(temp, **values)
        temp.replace(path)
    return dict(**trial, index=index, filename=path.name, split="train", valid_actions=n,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(), max_frame_mae=errors)


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--port", required=True, type=int)
    cli.add_argument("--indices", type=int, nargs="+", default=list(range(32)))
    args = cli.parse_args()
    if len(set(args.indices)) != len(args.indices) or not all(0 <= i < 32 for i in args.indices):
        cli.error("采集仅用 0–31，不重复")
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    states = suite.get_task_init_states(task)
    args.out.mkdir(parents=True)
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                             camera_heights=SIZE, hard_reset=False, control_freq=HZ)
    trials, rows = [], []
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = None
            for i in args.indices:
                trial, sim = run(env, states[i], i, args.port, args.out)
                trials.append(trial)
                print(json.dumps(trial), flush=True)
                if pending and (row := pending.result()):
                    rows.append(row)
                pending = pool.submit(save, args.out, trial, sim, len(rows))
            if pending and (row := pending.result()):
                rows.append(row)
    finally:
        env.close()
    write_json(args.out / "summary.json",
               dict(task=TASK, hz=HZ, frames=FRAMES, trials=trials, episodes=rows, samples=4, seed=42))
    print("完成", len(trials), "干预", sum(t["teacher_start"] is not None for t in trials),
          "加入训练", len(rows))


if __name__ == "__main__":
    main()
