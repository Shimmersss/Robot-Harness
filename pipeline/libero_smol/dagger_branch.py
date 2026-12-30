"""仅在 LIBERO 内重放提前松手时被替换的剩余动作块，不追加新推理。"""

import argparse
import json
from pathlib import Path

import numpy as np

from pipeline.libero_smol.collect import HZ, SIZE, TASK, pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, video, write_json


def replay(env, initial, trace, output):
    trial = trace["trial"]
    start = trial["teacher_start"]
    last = trace["requests"][-1]
    obs = reset(env, initial)
    z0 = obs[OBJECT][2]
    suffix = np.clip(np.array(last["prediction"])[start-last["step"]:], -1., 1.)
    prefix = [r["action"] for r in trace["student"]]
    expected = trace["checks"][-1]
    if (not 0 < len(suffix) <= 32 or len(prefix) != start or suffix[0, 6] >= 0
            or not np.array_equal(suffix[0], expected["proposed"])):
        raise ValueError("最后一块模型动作与被拦动作不对应")

    def write_frame():
        encoder.stdin.write(np.concatenate(pack_images(obs), axis=1).tobytes())

    result = dict(source_index=trial["source_index"], teacher_start=start, remaining=len(suffix))
    steps = []
    with video(output) as encoder:
        write_frame()
        for command in prefix:
            obs, _, _, _ = env.step(np.array(command, dtype=float))
            write_frame()
        # 重置和重放可能有极小残差，保留接管点偏差供核验。
        state = pack_state(obs)
        result["tcp_diff_m"] = float(np.linalg.norm(state[:3]-expected["state"][:3]))
        result["gripper_diff_m"] = float(np.max(abs(state[6:]-expected["state"][6:])))
        result["rotvec_diff"] = float(np.linalg.norm(state[3:6]-expected["state"][3:6]))
        result["height_at_switch_m"] = float(obs[OBJECT][2] - z0)
        for action in suffix:
            obs, _, done, _ = env.step(action)
            write_frame()
            steps.append(dict(height_m=float(obs[OBJECT][2]-z0), success=bool(env.check_success()),
                              distance_m=float(np.linalg.norm(obs[OBJECT][:2]-obs["basket_1_pos"][:2])),
                              action=action.tolist()))
            if done or steps[-1]["success"]:
                break
    if encoder.returncode:
        raise RuntimeError("重放录像写入失败")
    result.update(steps=steps, end_height_m=steps[-1]["height_m"], hit=steps[-1]["success"])
    return result


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--replay-history", action="store_true",
                     help="按原采集顺序重放同一分组的先前回合，复现控制器状态")
    args = cli.parse_args()
    sources = {}
    for folder in args.folders:
        rows = json.loads((folder / "summary.json").read_text())["trials"]
        history = []
        for row in rows:
            i = row["source_index"]
            if not 0 <= i < 32:
                raise ValueError("只能重放训练初态")
            source = folder / f"source_{i:03d}" / "trace.json"
            if row["reason"] == "early_release":
                if i in sources:
                    raise ValueError("初态重复或越界")
                sources[i] = source, list(history)
            history.append((i, source))
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    states = suite.get_task_init_states(task)
    args.out.mkdir(parents=True)
    trials = []
    for i, (source, history) in sorted(sources.items()):
        env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                                 camera_heights=SIZE, hard_reset=False, control_freq=HZ)
        try:
            if args.replay_history:
                for j, previous in history:
                    prior = json.loads(previous.read_text())
                    reset(env, states[j])
                    for step in prior["student"]:
                        env.step(np.asarray(step["action"], dtype=float))
                    for step in prior["teacher"]:
                        env.step(np.asarray(step["applied"], dtype=float))
            result = replay(env, states[i], json.loads(source.read_text()), args.out / f"source_{i:03d}.mp4")
            trials.append(result)
            print(i, result["tcp_diff_m"], result["remaining"], result["end_height_m"], result["hit"], flush=True)
        finally:
            env.close()
    write_json(args.out / "summary.json", dict(task=TASK, trials=trials, hz=HZ, replay_history=args.replay_history))


if __name__ == "__main__":
    main()
