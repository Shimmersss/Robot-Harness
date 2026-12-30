"""核对历史分支里松爪指令与盒子离开夹爪的实际时刻。只在仿真中重放已有动作。"""
import argparse
import gzip
import json
from pathlib import Path

import numpy as np

from pipeline.libero_smol.collect import pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, write_json
from .contact import contacts
from .history import BRANCHES, CASES, original, read, require
from .protocol import CHECKPOINTS
from .run import setup


def measurement(env, state, row, steps):
    env.env.robots[0].gripper.current_action = np.array(row["before_reset"], dtype=float)
    reset(env, state)
    records = []
    for s in steps:
        obs, _, _, _ = env.step(np.asarray(s["action"], float))
        require(np.array_equal(obs[OBJECT], s["object"]) and np.array_equal(obs["basket_1_pos"], s["basket"])
                and np.array_equal(pack_state(obs), s["state_after"])
                and bool(env.check_success()) == s["success"], "接触复盘的物理轨迹不同")
        active = contacts(env)
        records.append(dict(bodies=active, hand=any(x.startswith("gripper0_") for x in active),
                            basket="basket_1_main" in active))
    return records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path("historic"))
    cli.add_argument("--model", choices=CHECKPOINTS, required=True)
    args = cli.parse_args()
    folder = args.root / args.model
    source = Path("../smol-continue" if args.model == "r4" else "../smol-aspire") / "eval-test32"
    env, states = setup()
    try:
        records = {}
        for row in read(folder/"history.json"):
            i = row["index"]
            if i not in CASES:
                continue
            ss = read(original(source, i))["steps"]
            cases = {"keep": ss}
            for mode in BRANCHES:
                with gzip.open(folder/f"ep_{i:03d}"/mode/"trace.json.gz", "rt") as f:
                    cases[mode] = ss[:132] + json.load(f)["steps"]
            records[i] = {}
            for mode, steps in cases.items():
                values = measurement(env, states[i], row, steps)
                records[i][mode] = values
                end = max([k+1 for k, d in enumerate(values) if d["hand"]], default=None)
                print(i, mode, "最后接触", end, "共", len(steps), "步", flush=True)
            require(all(v[:132] == records[i]["keep"][:132] for v in records[i].values()), "分支点前接触不同")
        require(not (folder/"grasp.json").exists(), "该模型已有接触复盘")
        write_json(folder/"grasp.json", records)
    finally:
        env.close()


if __name__ == "__main__":
    main()
