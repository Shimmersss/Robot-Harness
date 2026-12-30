"""从统一初态重放每条完整轨迹，复核所有推理输入，补记每一步的有效接触。"""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import time

import numpy as np

from pipeline.libero_smol.collect import pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, write_json
from .contact import contacts
from .protocol import CHECKPOINTS, LAYOUTS, input_hash, shifted
from .run import clean, setup


def verify(env, states, row, tr):
    clean(env)
    start = shifted(env, states[row["index"]], row["offset"])
    obs = reset(env, start)
    queries = {q["step"]: q["input_hash"] for q in tr["requests"]}
    inputs, active = [], []
    for k, entry in enumerate(tr["steps"]):
        if k in queries:
            digest = input_hash(pack_images(obs), pack_state(obs))
            if digest != queries[k]:
                raise ValueError(f"第 {k} 步末的画面或手臂输入未复现")
            inputs.append(digest)
        obs, _, done, _ = env.step(np.asarray(entry["action"], float))
        if (entry["step"] != k or not np.array_equal(obs[OBJECT], entry["object"])
                or not np.array_equal(obs["basket_1_pos"], entry["basket"])
                or not np.array_equal(pack_state(obs), entry["state_after"])
                or bool(done) != entry["done"] or bool(env.check_success()) != entry["success"]):
            raise ValueError(f"第 {k+1} 步物理轨迹有差异")
        active.append(contacts(env))
    return dict(trace=row["hashes"]["trace.json.gz"], inputs=inputs, active=active)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path("."))
    cli.add_argument("--model", choices=CHECKPOINTS, required=True)
    cli.add_argument("--layouts", nargs="+", choices=LAYOUTS, default=LAYOUTS)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--worker", type=int, default=0)
    args = cli.parse_args()
    if not 0 <= args.worker < args.jobs:
        cli.error("检查工作进程与总数")
    env, states = setup()
    try:
        origin = args.root / "score"
        for layout in args.layouts:
            for path in sorted((origin/args.model/layout).glob("*/ep_???/result.json")):
                if (int(path.parent.name[3:])-36) % args.jobs != args.worker:
                    continue
                dest = args.root / "replay" / path.parent.relative_to(origin).with_suffix(".json")
                if dest.is_file():
                    continue
                row = json.loads(path.read_text())
                file = path.with_name("trace.json.gz")
                if sha256(file.read_bytes()).hexdigest() != row["hashes"][file.name]:
                    raise ValueError("主实验轨迹摘要不符")
                with gzip.open(file, "rt") as f:
                    tr = json.load(f)
                result = verify(env, states, row, tr)
                dest.parent.mkdir(exist_ok=True, parents=True)
                temp = dest.with_suffix(f".work-{time.time_ns()}")
                write_json(temp, result)
                temp.rename(dest)
                print(layout, row["mode"], row["index"], len(result["inputs"]), len(result["active"]), flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    main()
