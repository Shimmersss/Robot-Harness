"""单任务 RECAP 适配。分布式价值预测、交叉拟合优势与带条件的流匹配训练。"""

import json
from pathlib import Path
import time

import numpy as np
import torch
from torch.nn import functional as F

if __package__:
    from . import actors, field, ppo, returns, sft
else:
    import actors
    import field
    import ppo
    import returns
    import sft

BINS = 201
BATCH = 8
UPDATES = 128
SEED = 2712
EXPERT, AUTO, TAKEOVER = 0, 1, 2


def data_arrays():
    root = Path("results/data")
    with np.load(root / "sampling.npz") as f:
        keys = f["keys"]
    with np.load(root / "arrays.npz") as f:
        states, actions, valid = f["state"], f["action"], f["valid"]
    manifest = json.loads((root / "manifest.json").read_text())
    images = np.memmap(
        root / "images.u8", mode="r", dtype=np.uint8, shape=(len(keys), 2, 256, 256, 3)
    )
    return manifest, keys, images, states, actions, valid


def transitions(t, length, success):
    t = np.asarray(t, dtype=int)
    if t[0] < 0 or t[-1] >= length or np.any(np.diff(t) <= 0):
        raise ValueError("片段起点时间异常")
    # 自主轨迹使用实际决策间隔。缓存的示范没有每一帧，使用其后第一个达到 32 步的观测。
    nxt = np.searchsorted(t, t + field.H)
    at_end = nxt >= len(t)
    after = np.r_[t, length][nxt]
    outcome = field.LIMIT * (not success)
    returns_ = -(length - 1 - t + outcome) / (2.0 * field.LIMIT)
    cost = -(after - t - at_end.astype(int) + outcome * at_end) / (2.0 * field.LIMIT)
    return returns_, cost, np.where(at_end, 0, nxt), at_end


def pool(out):
    manifest, keys, images, state, action, valid = data_arrays()
    indices, t = keys.T
    y, mask = sft.fit.window(action, valid, indices, t)
    if mask[:, 0].any():
        raise ValueError("示范越过故障边界")
    records = []
    frames = []

    def append(kind, src, arm, cmd, bad, start, length, success, rgb=None):
        field.guard(src, "train")
        mc, cost, follow, terminal = transitions(start, length, success)
        origin = len(records)
        for j in range(len(start)):
            idx = len(records)
            if rgb is not None:
                frames.append(rgb[j])
            records.append(
                (
                    kind,
                    src,
                    arm[j],
                    cmd[j],
                    bad[j],
                    start[j],
                    length,
                    success,
                    mc[j],
                    cost[j],
                    origin + follow[j],
                    terminal[j],
                    idx,
                )
            )

    for i, m in enumerate(manifest):
        take = np.flatnonzero(indices == i)
        if len(take):
            append(
                EXPERT,
                m["source"],
                state[i, t[take]],
                y[take],
                mask[take],
                t[take],
                m["steps"],
                True,
            )
    if len(records) != len(keys):
        raise ValueError("示范索引不完整")
    for j, (index, seed) in enumerate(ppo.train_schedule()):
        root = Path("results/experience") / f"{j:03d}"
        info = json.loads(root.with_suffix(".json").read_text())
        if [info["index"], info["seed"], info["split"]] != [index, seed, "train"]:
            raise ValueError("自主采集分组不符")
        with np.load(root.with_suffix(".npz")) as d:
            cmd = d["actions"][None]
            time_ids = d["starts"]
            actions, pad = sft.core.windows(cmd, np.zeros(len(time_ids), int), time_ids)
            append(
                AUTO,
                index,
                d["states"],
                actions,
                pad,
                time_ids,
                len(cmd[0]),
                info["success"],
                d["views"],
            )
    folder = Path("dagger")
    for m in sft.core.manifest(folder, dagger=True):
        with np.load(folder / m["filename"]) as d:
            n = m["valid_actions"]
            if not np.array_equal(d["action_valid"], np.arange(188) < n):
                raise ValueError("接管掩码不匹配")
            times = np.arange(0, n, 16)
            actions, pad = sft.core.windows(
                d["action"][None, :n], np.zeros(len(times), int), times
            )
            views = np.stack(
                [sft.core.unpack(d[k])[times] for k in ("main", "wrist")], axis=1
            )
            append(
                TAKEOVER,
                m["source_index"],
                d["state"][times],
                actions,
                pad,
                times,
                n,
                True,
                views,
            )
    fields = "kind source state action pad start length success mc cost nxt terminal row".split()
    d = {
        key: np.asarray(values)
        for key, values in zip(fields, zip(*records, strict=True), strict=True)
    }
    if d["pad"][:, 0].any() or d["mc"].min() < -1:
        raise ValueError("无效窗口或回报")
    np.savez(out / "buffer.npz", views=np.asarray(frames))
    mini = np.concatenate([images[:, :, ::8, ::8], np.asarray(frames)[:, :, ::8, ::8]])
    return d, mini


def fit_value(out, stats):
    out.mkdir(parents=True)
    start = time.monotonic()
    d, mini = pool(out)
    x = (
        torch.as_tensor(mini, device="cuda")
        .permute(0, 1, 4, 2, 3)
        .reshape(-1, 6, 32, 32)
        .float()
        / 127.5
        - 1
    )
    ss = stats["state"]
    state = (d["state"] - ss["mean"]) / ss["std"]
    s = torch.as_tensor(state, device="cuda", dtype=torch.float32).clamp(-6, 6)
    targets = torch.as_tensor(
        np.rint((1 + d["mc"]) * (BINS - 1)), device="cuda", dtype=torch.long
    )
    support = torch.linspace(-1.0, 0.0, BINS, device="cuda")
    values = np.full(len(x), np.nan)
    folds = d["source"] % 4
    rng = np.random.default_rng(SEED)
    groups = []
    for fold in range(4):
        torch.manual_seed(SEED + fold)
        train = np.flatnonzero(folds != fold)
        test = np.flatnonzero(folds == fold)
        subsets = [train[d["kind"][train] == k] for k in (EXPERT, AUTO, TAKEOVER)]
        critic = returns.Value(BINS).cuda()
        optimizer = torch.optim.AdamW(critic.parameters(), lr=0.0015)
        for step in range(400):
            idx = np.concatenate(
                [
                    rng.choice(sub, n)
                    for sub, n in zip(subsets, [32, 64, 32], strict=True)
                ]
            )
            optimizer.zero_grad(set_to_none=True)
            loss = F.cross_entropy(critic(x[idx], s[idx]), targets[idx])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(
                critic.parameters(), 1.0, error_if_nonfinite=True
            )
            optimizer.step()
        with torch.no_grad():
            for part in np.array_split(test, 16):
                logits = critic(x[part], s[part])
                values[part] = (logits.softmax(-1) @ support).cpu().numpy()
        torch.save(critic.state_dict(), out / f"critic-{fold}.pt")
        entry = dict(
            fold=fold,
            train=len(train),
            held=len(test),
            loss_last=float(loss.detach()),
            held_mae=float(np.abs(d["mc"][test] - values[test]).mean()),
        )
        groups.append(entry)
        print("价值交叉拟合", entry, flush=True)
    if not np.isfinite(values).all() or np.any(folds != folds[d["nxt"]]):
        raise ValueError("价值预测不完整")
    auto = d["kind"] == AUTO
    advantage, positive, threshold = returns.adv_tags(
        values, values[d["nxt"]], d["cost"], d["terminal"], d["kind"] == TAKEOVER, auto
    )
    if not 0 < positive[auto].sum() < auto.sum():
        raise ValueError("缺少正负优势对照")
    d.update(value=values, advantage=advantage, positive=positive, fold=folds)
    np.savez_compressed(out / "labeled.npz", **d)
    schedule = np.stack(
        [
            np.concatenate(
                [
                    rng.choice(np.flatnonzero(d["kind"] == k), n)
                    for k, n in enumerate((2, 4, 2))
                ]
            )
            for _ in range(UPDATES)
        ]
    )
    markers = np.where(positive[schedule], 1.0, -1.0).astype(np.float32)
    markers[rng.random(markers.shape) < 0.1] = 0
    np.savez_compressed(out / "schedule.npz", plan=schedule, markers=markers)
    details = dict(
        held_folds=groups,
        bins=BINS,
        threshold=threshold,
        count=[int((d["kind"] == i).sum()) for i in range(3)],
        positive=[int(positive[d["kind"] == i].sum()) for i in range(3)],
        auto_mae=float(np.abs(d["mc"][auto] - values[auto]).mean()),
        auto_constant_mae=float(np.abs(d["mc"][auto] - d["mc"][auto].mean()).mean()),
        seconds=time.monotonic() - start,
    )
    sft.core.save_json(out / "value.json", details)
    print(details, flush=True)


def run(out, scope, policy, stats, *, calibration=False):
    start = time.monotonic()
    out.mkdir(parents=True)
    torch.manual_seed(SEED)
    trainable = actors.select(policy, scope)
    initial = {n: p.detach().cpu().clone() for n, p in policy.named_parameters()}
    params = list(trainable.values())
    groups = actors.opt_groups(trainable, scope, "recap")
    cfg = actors.settings(policy, scope, "recap", trainable, groups)
    root = Path("results/calibration" if calibration else "results/value")
    cfg.update(
        steps=UPDATES,
        batch=BATCH,
        seed=SEED,
        labels=sft.digest(root / "labeled.npz"),
        plan=sft.digest(root / "schedule.npz"),
        conditioning="state[8]",
        dropout=0.3 if calibration else 0.1,
    )
    if calibration:
        cfg.update(variant="cal", quantile=0.6)
    sft.core.save_json(out / "settings.json", cfg)
    optimizer = torch.optim.AdamW(
        groups, betas=(0.9, 0.95), foreach=False, weight_decay=0.0
    )
    with np.load(root / "labeled.npz") as buf:
        d = {k: buf[k] for k in buf.files}
    with np.load(Path("results/value/buffer.npz")) as buf:
        other = buf["views"]
    with np.load(root / "schedule.npz") as buf:
        plan, markers = buf["plan"], buf["markers"]
    images = data_arrays()[2]
    if len(other) + len(images) != len(d["kind"]):
        raise ValueError("训练图像不完整")
    labels = ((d["action"] - stats["action"]["mean"]) / stats["action"]["std"]).astype(
        np.float32
    )
    labels[d["pad"]] = 0.0
    policy.train()
    for step, (examples, indicator) in enumerate(zip(plan, markers, strict=True), 1):
        lr = 0.55 + 0.45 * np.cos(np.pi * (step - 1) / UPDATES)
        for g, r in zip(optimizer.param_groups, cfg["lr"], strict=True):
            g["lr"] = r["rate"] * lr
        optimizer.zero_grad(set_to_none=True)
        total = 0.0
        for j in range(0, BATCH, 2):
            ids = examples[j : j + 2]
            pairs = np.stack(
                [images[i] if i < len(images) else other[i - len(images)] for i in ids]
            )
            batch = sft.core.batch_inputs(
                policy, stats, pairs[:, 0], pairs[:, 1], d["state"][ids]
            )
            field.condition(batch, indicator[j : j + 2])
            batch["action"] = torch.as_tensor(labels[ids], device="cuda")
            batch["action_is_pad"] = torch.as_tensor(d["pad"][ids], device="cuda")
            loss, _ = policy(batch)
            loss = loss * (len(ids) / BATCH)
            loss.backward()
            total += float(loss.detach())
        if step == 1:
            proof = sft.audit(policy, {}, grad=True)
            sft.core.save_json(out / "grad-1.json", proof)
            if any(
                r.get("enabled", 0) > 0 and not r["grad_l2"] > 0
                for r in proof["groups"].values()
            ):
                raise ValueError("条件策略无梯度")
        grad = torch.nn.utils.clip_grad_norm_(params, 10.0, error_if_nonfinite=True)
        optimizer.step()
        if step == 1 or step % 8 == 0:
            ppo.log(
                out,
                step=step,
                loss=total,
                grad=float(grad),
                elapsed=round(time.monotonic() - start, 2),
                peak_mib=round(torch.cuda.max_memory_reserved() / 2**20),
            )
    actors.save(out, policy, scope, initial)
