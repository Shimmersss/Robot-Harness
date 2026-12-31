"""E 组同一抽样计划下训练 SmolVLA。记录哪些权重真的收到梯度、发生变化。"""

import argparse
from collections import Counter
import gc
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace
import time

import numpy as np
import torch
from safetensors.torch import load_file, save_file

if __package__:
    from .. import train as core
    from ..five import fit
else:
    import train as core
    import fit


PLAN = "123bb22a0d2324349b958f5cbeaab032ed8ea0b9d95924d21d779ec4fa922e73"
TEACHERS = "7bf6ec625bd28e2d687d598424311bf50b803110f8bb351cb94001c5b7e6b119"
STEPS, BATCH = 1200, 12


def digest(path):
    with path.open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def folder_settings(root):
    return SimpleNamespace(
        reference=Path("packed"),
        data=Path("set"),
        group="E",
        out=root,
        seed=42,
        batch=BATCH,
        steps=STEPS,
    )


def prepare(root):
    root.mkdir(parents=True, exist_ok=True)
    args = folder_settings(root)
    # 在同一实例内复用两次训练的随机访问图像。先校验成品再允许复用。
    done = root / "prepared.json"
    if not done.exists():
        data = fit.prepare(args)
        np.savez(
            root / "arrays.npz",
            lookup=data[1],
            state=data[3],
            action=data[4],
            valid=data[5],
        )
        filenames = [
            "arrays.npz",
            "images.u8",
            "manifest.json",
            "sampling.npz",
            "stats.json",
        ]
        core.save_json(done, {f: digest(root / f) for f in filenames})
    else:
        for f, h in json.loads(done.read_text()).items():
            if digest(root / f) != h:
                raise ValueError("本机临时缓存不完整")
        stats = json.loads((root / "stats.json").read_text())
        with np.load(root / "sampling.npz") as s:
            plan = s["plan"]
            n = len(s["keys"])
        rgb = np.memmap(
            root / "images.u8", mode="r", dtype=np.uint8, shape=(n, 2, 256, 256, 3)
        )
        with np.load(root / "arrays.npz") as d:
            data = (
                rgb,
                d["lookup"],
                plan,
                d["state"],
                d["action"],
                d["valid"],
                stats,
                fit.validation_data(args, stats),
            )
    manifest = json.loads((root / "manifest.json").read_text())
    h = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if h != TEACHERS or hashlib.sha256(data[2].tobytes()).hexdigest() != PLAN:
        raise ValueError("示范清单或训练起点与上一轮 E 组不一致")
    if data[6]["valid"] != 206900 or np.any(~data[5][tuple(data[2].reshape(-1, 2).T)]):
        raise ValueError("训练数据中的有效动作数量或起点不符")
    return data


def family(name):
    if ".vlm." in name:
        if "vision_model" in name:
            return "vision"
        if "connector" in name:
            return "connector"
        return "language"
    if ".lm_expert." in name:
        return "expert"
    return "projection"


def configure(policy, mode):
    if mode == "full":
        vlm = policy.model.vlm_with_expert
        for obj in (policy.config, vlm):
            obj.train_expert_only = False
            obj.freeze_vision_encoder = False
        policy.requires_grad_(True)
    elif mode != "head":
        raise ValueError(mode)
    groups = {}
    for name, p in policy.named_parameters():
        if p.requires_grad:
            groups.setdefault(family(name), []).append(p)
    if (
        mode == "full"
        and not {"vision", "language", "expert", "projection"} <= groups.keys()
    ):
        raise ValueError("未找到全部模型模块")
    return [
        {
            "params": ps,
            "family": k,
            "peak_lr": 1e-4 if k in ("expert", "projection") else 1e-5,
        }
        for k, ps in groups.items()
    ]


def audit(policy, initial, grad=False):
    result = {}
    skipped = []
    for name, p in policy.named_parameters():
        k = family(name)
        row = result.setdefault(k, Counter())
        row["total"] += p.numel()
        if p.requires_grad:
            row["enabled"] += p.numel()
        if grad:
            if p.grad is not None:
                row["gradient_tensors_numel"] += p.numel()
                row["grad_sq"] += float(p.grad.detach().float().norm()) ** 2
            elif p.requires_grad:
                skipped.append(name)
        else:
            delta = p.detach().cpu().float() - initial[name].float()
            row["changed_scalars"] += int(torch.count_nonzero(delta))
            row["change_sq"] += float(delta.norm()) ** 2
    for k, d in result.items():
        a = "grad" if grad else "change"
        d[a + "_l2"] = math.sqrt(d.pop(a + "_sq", 0.0))
    return {"groups": result, "without_grad": skipped}


def load_saved(path):
    record = json.loads((path / "weights.json").read_text())
    src = path / "policy.safetensors"
    if digest(src) != record["sha256"]:
        raise ValueError("权重摘要不符")
    policy = core.load_policy(core.BASE, "cpu").float()
    configure(policy, record["mode"])
    named = dict(policy.named_parameters())
    tensors = load_file(src, device="cpu")
    if set(tensors) != {k for k, p in named.items() if p.requires_grad}:
        raise ValueError("权重模块不全")
    with torch.no_grad():
        for k, t in tensors.items():
            if named[k].shape != t.shape or named[k].dtype != t.dtype:
                raise ValueError(k)
            named[k].copy_(t)
    policy.to("cuda").eval().requires_grad_(False)
    policy.config.device = "cuda"
    return policy


def lr_ratio(step):
    return min(1.0, step / 60) * (
        0.55 + 0.45 * math.cos(math.pi * max(0, step - 60) / (STEPS - 60))
    )


def train(mode, root, data, micro):
    rgb, lookup, plan, state, action, valid, stats, validation = data
    start = time.monotonic()
    out = root / mode
    out.mkdir(parents=True)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    torch.manual_seed(42)
    policy = core.load_policy(core.BASE, "cuda").float()
    groups = configure(policy, mode)
    params = [p for g in groups for p in g["params"]]
    initial = {k: p.detach().cpu().clone() for k, p in policy.named_parameters()}
    settings = dict(
        mode=mode,
        epochs=None,
        steps=STEPS,
        seed=42,
        batch=BATCH,
        micro=micro,
        optimizer="AdamW",
        weights="float32",
        peak_lr={g["family"]: g["peak_lr"] for g in groups},
        trainable=sum(p.numel() for p in params),
        total=sum(p.numel() for p in policy.parameters()),
        bf16=torch.cuda.is_bf16_supported(including_emulation=False),
        cuda=torch.cuda.get_device_name(),
        torch=torch.__version__,
        teachers=TEACHERS,
        plan=PLAN,
        base=core.BASE,
        valid=stats["valid"],
    )
    core.save_json(out / "settings.json", settings)
    print(json.dumps(settings), flush=True)
    optimizer = torch.optim.AdamW(
        groups, betas=(0.9, 0.95), weight_decay=1e-10, foreach=False
    )
    norm = (
        (action - np.array(stats["action"]["mean"])) / np.array(stats["action"]["std"])
    ).astype(np.float32)
    losses = []

    def log(**row):
        row.update(
            elapsed_s=round(time.monotonic() - start, 3),
            peak_mib=round(torch.cuda.max_memory_reserved() / 2**20),
        )
        s = json.dumps(row, allow_nan=False)
        with (out / "metrics.jsonl").open("a") as f:
            print(s, file=f)
        print(mode, s, flush=True)

    for step in range(STEPS + 1):
        if step:
            for g in optimizer.param_groups:
                g["lr"] = g["peak_lr"] * lr_ratio(step)
            ep, t = plan[step - 1].T
            targets, pad = fit.window(norm, valid, ep, t)
            optimizer.zero_grad(set_to_none=True)
            value = 0.0
            for j in range(0, BATCH, micro):
                idx = slice(j, j + micro)
                pair = rgb[lookup[step - 1, idx]]
                inputs = core.batch_inputs(
                    policy, stats, pair[:, 0], pair[:, 1], state[ep[idx], t[idx]]
                )
                inputs["action"] = torch.as_tensor(targets[idx], device="cuda")
                inputs["action_is_pad"] = torch.as_tensor(pad[idx], device="cuda")
                with core.precision("cuda"):
                    loss, _ = policy(inputs)
                    loss = loss * (micro / BATCH)
                loss.backward()
                value += float(loss.detach())
            if step in (1, STEPS):
                report = audit(policy, initial, grad=True)
                core.save_json(out / f"grad-{step}.json", report)
                if any(report["groups"][g["family"]]["grad_l2"] <= 0 for g in groups):
                    raise ValueError("已解冻模块未收到梯度")
            grad = torch.nn.utils.clip_grad_norm_(params, 10.0, error_if_nonfinite=True)
            optimizer.step()
            losses.append(value)
            if step in (1, 5, 10) or step % 20 == 0:
                log(
                    step=step,
                    loss=float(np.mean(losses)),
                    mean_over=len(losses),
                    grad_norm=float(grad),
                    head_lr=1e-4 * lr_ratio(step),
                    backbone_lr=1e-5 * lr_ratio(step) if mode == "full" else 0,
                )
                losses.clear()
        if step % 400 == 0:
            policy.eval()
            scores = core.validate(policy, validation, 4, out / f"eval-{step}.npz")
            log(step=step, validation=scores)
            policy.train()
    report = audit(policy, initial)
    core.save_json(out / "change.json", report)
    for k, row in report["groups"].items():
        if bool(row.get("enabled")) != bool(row.get("changed_scalars")):
            raise ValueError(f"更新范围异常 {k}")
    del optimizer, initial
    target = out / "policy.safetensors"
    save_file(
        {
            n: p.detach().cpu().contiguous()
            for n, p in policy.named_parameters()
            if p.requires_grad
        },
        str(target),
    )
    core.save_json(
        out / "weights.json",
        dict(mode=mode, sha256=digest(target), bytes=target.stat().st_size),
    )
    print("保存并核验完成", mode, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("head", "full", "both"), default="both")
    parser.add_argument("--micro", type=int, choices=(1, 2, 3, 4, 6, 12))
    args = parser.parse_args()
    root = Path("results")
    data = prepare(root / "data")
    micro = args.micro or (
        6 if torch.cuda.get_device_properties(0).total_memory > 18 * 2**30 else 3
    )
    for mode in ["full", "head"] if args.mode == "both" else [args.mode]:
        train(mode, root, data, micro)
        gc.collect()
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
