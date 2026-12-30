"""事后复盘。入篮判定时夹爪是否脱离？执行已预测的余下动作是否影响稳定性？"""
import argparse
from collections import deque
import gzip
from pathlib import Path
import json
import time

import numpy as np

from pipeline.libero_smol.collect import pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, video, write_json
from .protocol import CHECKPOINTS, LAYOUTS, LIMIT, input_hash, shifted
from .run import clean, encode, setup


def contacts(env):
    """只计已进入 MuJoCo 约束系统的目标物体接触。"""
    model, data = env.sim.model, env.sim.data
    target = model.body_name2id("cream_cheese_1_main")
    ids = model.geom_bodyid
    others = set()
    for k in range(data.ncon):
        c = data.contact[k]
        if c.efc_address < 0:
            continue
        a, b = ids[c.geom1], ids[c.geom2]
        if target in (a, b):
            others.add(model.body_id2name(b if a == target else a))
    return sorted(others)


def mark(env, obs, grip):
    active = contacts(env)
    return dict(hit=bool(env.check_success()), bodies=active,
                gripper=any(b.startswith("gripper0_") for b in active), basket="basket_1_main" in active,
                width=float(np.ptp(obs["robot0_gripper_qpos"])), command=float(grip), z=float(obs[OBJECT][2]))


def tail(row, tr):
    n = row["steps"]
    req = tr["requests"][-1]
    t = req["step"]
    end = next((x for x in row["schedule"] if x > t), LIMIT)
    if not t < n <= end <= t + 32:
        raise ValueError("停止时刻超出动作块")
    return np.clip(np.array(req["prediction"])[n-t:end-t], -1., 1.)


def measure(env, start, row, tr, extra, folder, name, keep_video):
    clean(env)
    obs = reset(env, start)
    if row["initial_hash"] != input_hash(pack_images(obs), pack_state(obs)):
        raise ValueError("重放初始输入不一致")
    frames = deque(maxlen=41)
    for s in tr["steps"]:
        obs, _, _, _ = env.step(np.asarray(s["action"], float))
        if not (np.array_equal(pack_state(obs), s["state_after"])
                and np.array_equal(obs[OBJECT], s["object"])
                and bool(env.check_success()) == s["success"]):
            raise ValueError(f"未复现第 {s['step']+1} 步")
        frames.append(pack_images(obs))
    grip = tr["steps"][-1]["action"][6]
    first = mark(env, obs, grip)
    hits = [first]
    images = list(frames)
    for cmd in extra:
        grip = cmd[6]
        obs, _, _, _ = env.step(cmd)
        hits.append(mark(env, obs, grip))
        images.append(pack_images(obs))
    for _ in range(20):
        obs, _, _, _ = env.step([0.]*6+[float(grip)])
        hits.append(mark(env, obs, grip))
        images.append(pack_images(obs))
    stable = all(x["hit"] for x in hits[-10:])
    released = stable and all(not x["gripper"] and x["basket"] for x in hits[-10:])
    # 两种复盘都保留完整的末段视频，原始回合完全不变。
    if keep_video:
        with video(folder / f"{name}.mp4") as encoder:
            for pair in images:
                encode(encoder, pair)
        if encoder.returncode:
            raise RuntimeError("末段视频未正确写入")
    return dict(states=hits, stable=stable, released=released, suffix=len(extra), before=len(frames)-1)


def run_one(env, states, score, dest):
    row = json.loads((score/"result.json").read_text())
    if not row["success"] or dest.exists():
        return False
    with gzip.open(score/"trace.json.gz", "rt") as f:
        tr = json.load(f)
    start = shifted(env, states[row["index"]], row["offset"])
    temp = dest.with_name(dest.name + f".work-{time.time_ns()}")
    temp.mkdir(parents=True)
    keep = measure(env, start, row, tr, [], temp, "hold", True)
    future = tail(row, tr)
    carry = measure(env, start, row, tr, future, temp, "carry", True)
    original = json.loads((score/"verify.json").read_text())
    if ([s["hit"] for s in keep["states"][1:]] != original["extra"]["success"]
            or keep["states"][0] != carry["states"][0]):
        raise ValueError("复验与原保持动作或分支点不一致")
    write_json(temp / "check.json", dict(trace=row["hashes"]["trace.json.gz"], hold=keep, carry=carry))
    temp.rename(dest)
    print(row["model"], row["layout"], row["mode"], row["index"], keep["states"][0]["gripper"],
          keep["released"], len(future), carry["released"], flush=True)
    return True


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path("."))
    cli.add_argument("--model", choices=CHECKPOINTS, required=True)
    cli.add_argument("--layouts", nargs="+", choices=LAYOUTS, default=["original"])
    cli.add_argument("--worker", type=int, default=0)
    cli.add_argument("--jobs", type=int, default=1)
    args = cli.parse_args()
    if not 0 <= args.worker < args.jobs:
        cli.error("检查分组编号")
    env, states = setup()
    try:
        root = args.root / "score" / args.model
        for layout in args.layouts:
            for path in sorted((root/layout).glob("*/ep_???/result.json")):
                if (int(path.parent.name[3:])-36) % args.jobs == args.worker:
                    run_one(env, states, path.parent, args.root / "contact" / args.model / path.parent.relative_to(root))
    finally:
        env.close()


if __name__ == "__main__":
    main()
