"""按原批次顺序复现指定历史回合，在同一物理时刻改变观测与采样噪声。"""
import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import time

import numpy as np

from pipeline.libero_smol.collect import pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, Policy, video, write_json
from .protocol import CHECKPOINTS, LIMIT, input_hash
from .run import clean, encode, setup

CASES = (37, 46)
BRANCHES = {"fresh": (132, 132), "fixed": (132, 128), "noise": (128, 132)}


def read(path):
    return json.loads(path.read_text())


def require(test, reason):
    if not test:
        raise ValueError(reason)


def play(env, pre, trace, result, *, frames=None):
    """验证记录的状态及物体轨迹。保留 128、132 步后的观测供分支预测。"""
    obs = pre
    for k, s in enumerate(trace["steps"][:result]):
        if frames is not None:
            frames.append(pack_images(obs))
        obs, _, _, _ = env.step(np.asarray(s["action"], float))
        require(np.array_equal(pack_state(obs), s["state_after"])
                and np.array_equal(obs[OBJECT], s["object"])
                and np.array_equal(obs["basket_1_pos"], s["basket"])
                and bool(env.check_success()) == s["success"], f"第 {k+1} 步没有完全复现")
        if k+1 in (128, 132):
            yield k+1, (pack_images(obs), pack_state(obs))
    if frames is not None:
        frames.append(pack_images(obs))


def original(source, i):
    return source / f"ep_{i:03d}" / "trace.json"


def reconstruct(env, states, source, output, model):
    """计算历史每回合进入 reset 前累计的夹指命令，不能只设官方初态。"""
    clean(env)
    rows = []
    for i in range(36, max(CASES)+1):
        trace = read(original(source, i))
        previous = np.asarray(env.env.robots[0].gripper.current_action).tolist()
        obs = reset(env, states[i])
        require(np.array_equal(trace["requests"][0]["state"], pack_state(obs)), f"初态 {i} 读数不匹配")
        inputs = dict(play(env, obs, trace, len(trace["steps"])))
        row = dict(model=model, index=i, before_reset=previous, steps=len(trace["steps"]),
                   trace_hash=sha256(original(source, i).read_bytes()).hexdigest(),
                   hashes={str(k): input_hash(*pair) for k, pair in inputs.items()})
        print(i, len(trace["steps"]), previous, "逐步一致", flush=True)
        rows.append(row)
    write_json(output / "history.json", rows)


def branch(env, states, trace, meta, port, mode, dest):
    i = meta["index"]
    env.env.robots[0].gripper.current_action = np.asarray(meta["before_reset"], dtype=float)
    initial = reset(env, states[i])
    require(np.array_equal(pack_state(initial), trace["requests"][0]["state"]), "起始读数不同")
    frames = []
    observations = dict(play(env, initial, trace, 132, frames=frames))
    require(all(input_hash(*pair) == meta["hashes"][str(k)] for k, pair in observations.items()),
            "分支观测未复现")
    steps, queries = [], []
    obs_time, noise_time = BRANCHES[mode]
    dest.mkdir(parents=True)
    with video(dest / "rollout.mp4") as encoder:
        for frame in frames:
            encode(encoder, frame)
        images, state = observations[obs_time]
        for t in (132, 160, 192, 224):
            camera, noise = (obs_time, noise_time) if t == 132 else (t, t)
            with closing(Policy(port)) as client:
                block, timing = client.predict(images, state, i, noise)
            first = t-camera
            queries.append(dict(step=t, observation=camera, noise=noise, state=state.tolist(),
                                input_hash=input_hash(images, state), prediction=block.tolist(), **timing))
            for raw in block[first:first+min(32-t%32, LIMIT-t)]:
                action = np.clip(raw, -1., 1.)
                obs, _, done, _ = env.step(action.astype(float))
                images, state = pack_images(obs), pack_state(obs)
                encode(encoder, images)
                success = bool(env.check_success())
                steps.append(dict(step=132+len(steps), action=action.tolist(), state_after=state.tolist(),
                                  object=obs[OBJECT].tolist(), basket=obs["basket_1_pos"].tolist(),
                                  success=success, done=bool(done)))
                if success or done:
                    break
            if success or done:
                break
    if encoder.returncode:
        raise RuntimeError("分支录像编码失败")
    check = []
    if success:
        hold = [0.]*6+[steps[-1]["action"][-1]]
        for _ in range(20):
            env.step(hold)
            check.append(bool(env.check_success()))
    with gzip.open(dest / "trace.json.gz", "wt") as f:
        json.dump(dict(requests=queries, steps=steps), f, allow_nan=False, separators=(",", ":"))
    write_json(dest / "result.json", dict(**meta, mode=mode, success=success, extra=check,
                                         branch_end=132+len(steps), queries=len(queries)))
    print(meta["model"], i, mode, success, len(queries), 132+len(steps), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", choices=CHECKPOINTS, required=True)
    cli.add_argument("--port", type=int)
    cli.add_argument("--out", type=Path, default=Path("historic"))
    cli.add_argument("--prepare", action="store_true")
    args = cli.parse_args()
    if not args.prepare and not args.port:
        cli.error("分支复测需要模型端口")
    folder = args.out/args.model
    folder.mkdir(exist_ok=True, parents=True)
    source = Path("../smol-continue" if args.model == "r4" else "../smol-aspire") / "eval-test32"
    env, states = setup()
    try:
        if args.prepare:
            require(not (folder/"history.json").exists(), "已有完整复现记录")
            reconstruct(env, states, source, folder, args.model)
        else:
            for meta in read(folder / "history.json"):
                i = meta["index"]
                if i not in CASES:
                    continue
                p = original(source, i)
                require(sha256(p.read_bytes()).hexdigest() == meta["trace_hash"], "历史轨迹有变化")
                for mode in BRANCHES:
                    dest = folder/f"ep_{i:03d}"/mode
                    if not dest.exists():
                        tmp = dest.with_name(dest.name+f".work-{time.time_ns()}")
                        branch(env, states, read(p), meta, args.port, mode, tmp)
                        tmp.rename(dest)
    finally:
        env.close()


if __name__ == "__main__":
    main()
