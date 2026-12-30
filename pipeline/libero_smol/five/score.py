"""原始场景、新摆位及同摆位受阻场景。只运行模型，不调用教师。"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from pipeline.libero_smol import rollout as loop
if __package__:
    from .expand import scene, setup
else:
    from expand import scene, setup


def shifts(index):
    rng = np.random.default_rng([97621, index])
    return rng.uniform(-1, 1, (2, 2))*[[.017, .009], [.032, .017]]


class Perturb:
    def __init__(self, env, lag):
        self.env = env
        self.lag = lag
        self.step_id = -loop.SETTLE
        self.applied = []

    def __getattr__(self, name):
        return getattr(self.env, name)

    def reset(self):
        # robosuite 1.4 的 Panda 在 env.reset() 后保留夹爪积分量。恢复构造时的零值。
        gripper = self.env.env.robots[0].gripper
        gripper.current_action = np.zeros(gripper.dof)
        return self.env.reset()

    def step(self, cmd):
        applied = np.asarray(cmd, dtype=float).copy()
        if self.lag and 103 <= self.step_id < 118:
            applied[1] *= .55
        if self.step_id >= 0:
            self.applied.append(applied.tolist())
        self.step_id += 1
        result = self.env.step(applied)
        if self.step_id == 0:
            obs = result[0]
            self.fingerprint = hashlib.sha256(b"".join(
                x.tobytes() for x in (*loop.pack_images(obs), loop.pack_state(obs)))).hexdigest()
        return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--port", type=int, required=True)
    cli.add_argument("--tests", nargs="+", default=["original", "shift", "lag"],
                     choices=["original", "shift", "lag"])
    cli.set_defaults(horizon=32, max_steps=240)
    args = cli.parse_args()
    env, states = setup()
    try:
        for test in args.tests:
            folder = args.out/test
            folder.mkdir(parents=True, exist_ok=True)
            rows = []
            indices = list(range(36, 50 if test == "original" else 44))
            for i in indices:
                path = folder/f"ep_{i:03d}"
                if not (path/"result.json").exists():
                    path.mkdir()
                    delta = shifts(i) if test != "original" else np.zeros((2, 2))
                    start = scene(env, states[i], delta)
                    proxy = Perturb(env, test == "lag")
                    row = loop.rollout(proxy, start, i, args, path)
                    assert len(proxy.applied) == row["steps"]
                    row["offsets"] = delta.tolist()
                    row["initial_hash"] = proxy.fingerprint
                    loop.write_json(path/"applied.json", proxy.applied)
                    loop.write_json(path/"result.json", row)
                row = json.loads((path/"result.json").read_text())
                rows.append(row)
                wins = sum(r["success"] for r in rows)
                summary = dict(control_hz=loop.HZ, settle_steps=loop.SETTLE, task=loop.TASK, indices=indices,
                               episodes=rows, successes=wins, completed=len(rows), success_rate=wins/len(rows),
                               test=test, horizon=args.horizon, max_steps=args.max_steps)
                loop.write_json(folder/"summary.json", summary)
                print(test, i, row["success"], row["steps"], wins, len(rows), round(row["elapsed_s"], 2),
                      flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    main()

