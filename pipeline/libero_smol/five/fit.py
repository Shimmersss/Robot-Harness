"""五组对照的 B–E 训练入口。沿用基线的模型与验证，按训练抽样计划读取图像。"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import time

import av
import numpy as np
import torch

if __package__:
    from .. import train as core
else:
    import train as core


def files(root, group):
    sizes = {"B": 32, "C": 200, "D": 200, "E": 1000}
    for i in range(sizes[group]):
        use = "B" if group == "B" else ("C" if group == "C" and i % 20 >= 10 else "E")
        path = root/use/f"{i:04d}"
        meta = json.loads((path/"meta.json").read_text())
        assert meta["index"] == i and meta["group"] == use and meta["success"] and meta["stable"]
        assert meta["peak"] > .1 and 0 <= meta["source"] < 32 and 0 <= meta["template"] < 32
        assert (meta["kind"] == "clean") == (group == "C" or (group != "B" and i % 20 < 10))
        for name, key in (("views.mp4", "video_hash"), ("data.npz", "hash")):
            if hashlib.sha256((path/name).read_bytes()).hexdigest() != meta[key]:
                raise ValueError(f"{path} 内容不完整")
        yield path, meta


def schedule(rows, steps, batch, rng):
    plan = []
    for _ in range(steps):
        ids = rng.choice(len(rows), batch)
        times = [rng.choice(rows[e]["starts"]) for e in ids]
        plan.append(np.stack([ids, times], axis=-1))
    return np.array(plan)


def window(actions, masks, ep, t):
    pos = t[:, None] + np.arange(core.CHUNK)
    ix = ep[:, None], pos.clip(max=actions.shape[1]-1)
    pad = (pos >= actions.shape[1]) | ~masks[ix]
    # 不要求模型预知未来何时发生外力或夹爪故障。跨故障的后续动作只学新观测下的恢复。
    pad = np.maximum.accumulate(pad, axis=1)
    y = actions[ix]
    y[pad] = 0
    return y, pad


def prepare_arrays(args, rng=None):
    records = list(files(args.data, args.group))
    n = len(records)
    length = max(m["steps"] for _, m in records)
    state = np.zeros((n, length, 8), np.float32)
    action = np.zeros((n, length, 7), np.float32)
    valid = np.zeros((n, length), bool)
    rows = []
    for i, (path, m) in enumerate(records):
        size = m["steps"]
        with np.load(path/"data.npz", allow_pickle=False) as d:
            state[i, :size] = d["state"]
            action[i, :size] = d["action"]
            valid[i, :size] = d["valid"]
            assert d["success"][-10:].all() and valid[i].sum() == m["valid"] > 0
        rows.append(dict(starts=np.flatnonzero(valid[i])))
    assert np.isfinite(state).all() and np.isfinite(action).all() and np.abs(action).max() <= 1
    assert len({m["video_hash"] for _, m in records}) == n
    stats = dict(ids=dict(train=list(range(n)), val=[]), task=core.TASK, hz=20, chunk_size=32,
                 cameras=list(core.KEYS), group=args.group, valid=int(valid.sum()),
                 kinds=dict(Counter(m["kind"] for _, m in records)))
    for key, tensor in (("state", state), ("action", action)):
        x = tensor[valid].astype(np.float64)
        stats[key] = dict(mean=x.mean(axis=0).tolist(), std=x.std(axis=0).clip(min=.003).tolist())
    core.save_json(args.out/"manifest.json", [m for _, m in records])
    core.save_json(args.out/"stats.json", stats)
    if rng is None:
        rng = np.random.default_rng(args.seed)
    plan = schedule(rows, args.steps, args.batch, rng)
    keys, back = np.unique(plan.reshape(-1, 2), axis=0, return_inverse=True)
    np.savez_compressed(args.out/"sampling.npz", plan=plan, keys=keys)
    print("示范数、可用动作、抽样帧对、类别", n, valid.sum(), len(keys), stats["kinds"], flush=True)
    return records, keys, back.reshape(args.steps, args.batch), plan, state, action, valid, stats


def validation_data(args, stats):
    # 保持原有评测的初态序号、输入和噪声。
    meta = core.manifest(args.reference)
    x = np.zeros((4, 188, 2, 256, 256, 3), np.uint8)
    s, a = [], []
    for j, row in enumerate(meta[32:]):
        p = args.reference/row["filename"]
        assert row["split"] == "val" and row["index"] == j+32
        assert hashlib.sha256(p.read_bytes()).hexdigest() == row["sha256"]
        with np.load(p, allow_pickle=False) as d:
            x[j, 0:] = np.stack([core.unpack(d[k]) for k in ("main", "wrist")], axis=1)
            s.append(d["state"])
            a.append(d["action"])
    val_stats = dict(stats, ids={"val": list(range(4))})
    return x, np.stack(s), np.stack(a), val_stats


def prepare(args):
    records, keys, lookup, plan, state, action, valid, stats = prepare_arrays(args)
    rgb = np.memmap(args.out/"images.u8", mode="w+", dtype=np.uint8, shape=(len(keys), 2, 256, 256, 3))
    for i, (path, m) in enumerate(records):
        want = {int(keys[j, 1]): j for j in np.flatnonzero(keys[:, 0] == i)}
        count = 0
        with av.open(str(path/"views.mp4")) as container:
            container.streams.video[0].thread_count = 1
            for k, frame in enumerate(container.decode(video=0)):
                if abs(float(frame.pts*frame.time_base) - k/20) > 1e-5:
                    raise ValueError("视频时间异常")
                if k in want:
                    pair = frame.to_ndarray(format="rgb24")
                    j = want.pop(k)
                    rgb[j, 0], rgb[j, 1] = pair[:, :256], pair[:, 256:]
                count += 1
        assert count == m["steps"]+1 and not want
        if i % 100 == 99:
            print("视频已校验", i+1, flush=True)
    rgb.flush()
    return rgb, lookup, plan, state, action, valid, stats, validation_data(args, stats)


def update(policy, optimizer, params, stats, images, state, norm, valid, ep, t):
    batch = core.batch_inputs(policy, stats, images[:, 0], images[:, 1], state[ep, t])
    y, pad = window(norm, valid, ep, t)
    batch["action"] = torch.as_tensor(y, device="cuda")
    batch["action_is_pad"] = torch.as_tensor(pad, device="cuda")
    optimizer.zero_grad(set_to_none=True)
    with core.precision("cuda"):
        loss, _ = policy(batch)
    loss.backward()
    grad = torch.nn.utils.clip_grad_norm_(params, 10., error_if_nonfinite=True)
    optimizer.step()
    return float(loss.detach()), float(grad)


def train(args):
    start = time.monotonic()
    out = args.out
    out.mkdir(parents=True)
    core.save_json(out/"settings.json", dict(group=args.group, steps=args.steps, batch=args.batch,
                                            lr=1e-4, seed=args.seed, eval_every=400, base=core.BASE,
                                            memory_mib=args.memory_mib, val=[32, 33, 34, 35]))
    rgb, lookup, plan, state, action, valid, stats, validation = prepare(args)
    free, total = torch.cuda.mem_get_info()
    if free < (args.memory_mib+450)*2**20:
        raise RuntimeError("剩余显存已经变化")
    torch.cuda.set_per_process_memory_fraction(args.memory_mib*2**20/total)
    torch.manual_seed(args.seed)
    policy = core.load_policy(core.BASE, "cuda")
    params = [p for p in policy.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=1e-4, betas=(.9, .95), weight_decay=1e-10, foreach=False)
    norm = ((action-np.array(stats["action"]["mean"]))/np.array(stats["action"]["std"])).astype(np.float32)
    losses = []

    def log(**row):
        row.update(elapsed_s=round(time.monotonic()-start, 2), peak_mib=round(torch.cuda.max_memory_reserved()/2**20))
        print(json.dumps(row, allow_nan=False), flush=True)
        with (out/"metrics.jsonl").open("a") as f:
            print(json.dumps(row, allow_nan=False), file=f)

    for step in range(args.steps+1):
        if step:
            lr = 1e-4*min(1, step/60)*(.55+.45*math.cos(math.pi*max(0, step-60)/(args.steps-60)))
            optimizer.param_groups[0]["lr"] = lr
            ep, t = plan[step-1].T
            images = rgb[lookup[step-1]]
            loss, grad = update(policy, optimizer, params, stats, images, state, norm, valid, ep, t)
            losses.append(loss)
            if step == 1 or step % 20 == 0:
                log(step=step, loss=float(np.mean(losses)), mean_over=len(losses), grad_norm=float(grad), lr=lr)
                losses.clear()
        if step % 400 == 0:
            policy.eval()
            metrics = core.validate(policy, validation, 4, out/f"eval-{step}.npz")
            log(step=step, validation=metrics)
            if step == args.steps:
                folder = out/f"step-{step}"
                policy.save_pretrained(folder)
                core.save_json(folder/"stats.json", stats)
                core.save_json(folder/"validation.json", metrics)
            policy.train()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("group", choices=list("BCDE"))
    cli.add_argument("--reference", type=Path, required=True)
    cli.add_argument("--data", type=Path, default=Path("set"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--memory-mib", type=int, default=3600)
    cli.set_defaults(steps=1200, batch=12, seed=42)
    args = cli.parse_args()
    if args.out.exists():
        cli.error("输出目录已存在")
    try:
        train(args)
    finally:
        (args.out/"images.u8").unlink(missing_ok=True)
