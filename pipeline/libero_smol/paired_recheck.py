"""对动作前手臂读数有差异的初态，先重放基准轮历史，再独立运行待测策略。"""

import argparse
import json
from pathlib import Path

import numpy as np

from pipeline.libero_smol.collect import HZ, SETTLE, SIZE, TASK, reset
from pipeline.libero_smol.rollout import rollout, write_json


def read(path):
    return json.loads(path.read_text())


def trace(folder, i):
    return read(folder / f"ep_{i:03d}" / "trace.json")


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--candidate", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--port", type=int, required=True)
    cli.add_argument("--full-history", action="store_true", help="重放从首回合起的全部历史，默认只重放前一回合")
    args = cli.parse_args()
    ref = read(args.baseline / "summary.json")
    alt = read(args.candidate / "summary.json")
    indices = list(range(36, 50))
    config = dict(task=TASK, control_hz=HZ, settle_steps=SETTLE, horizon=32, max_steps=240)
    for data in (ref, alt):
        if (any(data[k] != v for k, v in config.items()) or data["indices"] != indices
                or [row["index"] for row in data["episodes"]] != indices):
            raise ValueError("复测任务、顺序或执行参数不符")
    args.horizon, args.max_steps = config["horizon"], config["max_steps"]
    targets = [i for i in indices if trace(args.baseline, i)["requests"][0]["state"]
               != trace(args.candidate, i)["requests"][0]["state"]]
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    states = suite.get_task_init_states(task)
    args.out.mkdir(parents=True)
    results = []
    for i in targets:
        env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_heights=SIZE,
                                 camera_widths=SIZE, hard_reset=False, control_freq=HZ)
        try:
            previous = [j for j in indices if j < i and (args.full_history or j == i - 1)]
            for j in previous:
                reset(env, states[j])
                for step in trace(args.baseline, j)["steps"]:
                    env.step(np.asarray(step["action"], dtype=float))
            folder = args.out / f"ep_{i:03d}"
            folder.mkdir()
            result = rollout(env, states[i], i, args, folder)
            write_json(folder / "result.json", result)
            if trace(args.out, i)["requests"][0]["state"] != trace(args.baseline, i)["requests"][0]["state"]:
                raise ValueError(f"初态 {i} 读数仍有差异，请用 --full-history 复查")
            results.append(result)
            print(i, "起始读数完全一致", result["success"], result["steps"], flush=True)
        finally:
            env.close()
    write_json(args.out / "summary.json", dict(**config, indices=targets, episodes=results,
                                               full_history=args.full_history))


if __name__ == "__main__":
    main()
