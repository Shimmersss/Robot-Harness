"""第 112 步末的预测如果全部执行，盒子会怎样？仅在仿真器内执行一段已有预测。"""
from argparse import ArgumentParser
import gzip
from hashlib import sha256
import json
from pathlib import Path
import time

import numpy as np

from pipeline.libero_smol.collect import pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, video, write_json
from .contact import contacts
from .history import require
from .protocol import CHUNK, SEED, input_hash, shifted
from .run import clean, encode, setup

START = 112


def play(env, states, path, dest):
    row = json.loads(path.read_text())
    original = path.with_name("trace.json.gz")
    digest = sha256(original.read_bytes()).hexdigest()
    require(row["mode"] == "h4" and row["model"] == "r4" and row["seed"] == SEED
            and digest == row["hashes"]["trace.json.gz"], "原始轨迹不符")
    with gzip.open(original, "rt") as f:
        src = json.load(f)
    q = next(x for x in src["requests"] if x["step"] == START)
    proposed = np.clip(np.asarray(q["prediction"]), -1., 1.)
    require(proposed.shape == (CHUNK, 7) and np.isfinite(proposed).all(), "动作不是有效的预测")
    clean(env)
    obs = reset(env, shifted(env, states[row["index"]], row["offset"]))
    prefix = [x["action"] for x in src["steps"][:START]]
    result = []
    with video(dest/"plan.mp4") as encoder:
        encode(encoder, pack_images(obs))
        for t, a in enumerate(prefix+proposed.tolist()):
            if t == START:
                require(input_hash(pack_images(obs), pack_state(obs)) == q["input_hash"], "分支起点未重现")
            obs, reward, done, _ = env.step(np.asarray(a, float))
            encode(encoder, pack_images(obs))
            entry = dict(step=t, action=a, state_after=pack_state(obs).tolist(), object=obs[OBJECT].tolist(),
                         basket=obs["basket_1_pos"].tolist(), done=bool(done), success=bool(env.check_success()),
                         reward=float(reward))
            if t < START+4:
                require(entry == src["steps"][t], "共同物理轨迹不一致")
            if t >= START:
                result.append(dict(step=entry, contacts=contacts(env)))
            if done or entry["success"]:
                break
    require(encoder.returncode == 0 and len(result) >= 4, "分支录像不完整")
    write_json(dest/"block.json", dict(trace=digest, start=START, input_hash=q["input_hash"], steps=result,
                                      video=sha256((dest/"plan.mp4").read_bytes()).hexdigest()))


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path("."))
    args = cli.parse_args()
    env, states = setup()
    try:
        for path in sorted((args.root/"score/r4").glob("*/h4/ep_???/result.json")):
            layout, name = path.parents[2].name, path.parent.name
            dest = args.root / "block" / layout / name
            if dest.exists():
                continue
            temp = dest.with_name(dest.name+f".work-{time.time_ns()}")
            temp.mkdir(parents=True)
            play(env, states, path, temp)
            temp.rename(dest)
            print(layout, name, flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    main()
