"""六个强化学习主分支、三组标签设置对照和共同起点，每次只用一个模型。"""

from pathlib import Path
import argparse
import json
import time

import numpy as np
import torch

if __package__:
    from . import actors, field, ppo, recap, sft, calibration
else:
    import actors
    import calibration
    import field
    import ppo
    import recap
    import sft

ROOT = Path("results")
SCOPES = ("head", "lora", "full")
ARMS = [f"{method}_{scope}" for scope in SCOPES for method in ["recap", "ppo"]]
TESTS = {
    "original": range(36, 50),
    "shift": range(36, 44),
    "lag": range(36, 44),
    "fresh": range(36, 50),
}


def stats():
    return json.loads((ROOT / "data/stats.json").read_text())


def policy_for(name):
    if name in ["full", "head"]:
        return sft.load_saved(ROOT / name)
    if name not in ARMS and name not in calibration.ARMS:
        raise ValueError("分支名不正确")
    model = sft.load_saved(ROOT / "full")
    actors.restore(ROOT / name, model, name.split("_")[1])
    return model


def collect(model, env, initials):
    folder = ROOT / "experience"
    folder.mkdir(exist_ok=True)
    records = []
    for j, (idx, seed) in enumerate(ppo.train_schedule()):
        path = folder / f"{j:03d}"
        if path.with_suffix(".json").exists() and path.with_suffix(".npz").exists():
            info = json.loads(path.with_suffix(".json").read_text())
        else:
            info, _, _ = field.episode(
                env,
                initials,
                model,
                stats(),
                idx,
                seed,
                "train",
                k=ppo.K_TRAIN,
                output=path,
                check=j == 0,
            )
        records.append(info)
        if (idx, seed, "train") != (info["index"], info["seed"], info["split"]):
            raise ValueError("训练初态不符")
        print(
            "经验",
            j,
            idx,
            info["success"],
            info["steps"],
            info["elapsed_s"],
            flush=True,
        )
    sft.core.save_json(folder / "episodes.json", records)


def evaluate(name, model, env, initials):
    folder = ROOT / f"test_{name}"
    folder.mkdir(exist_ok=True)
    results = []
    ref = {}
    if name != "full":
        for row in json.loads((ROOT / "test_full/episodes.json").read_text()):
            ref[row["test"], row["index"]] = row["initial_hash"]
    for group, indices in TESTS.items():
        for index in indices:
            seed = 42
            path = folder / group / f"{index:03d}"
            if path.with_suffix(".json").exists() and path.with_suffix(".npz").exists():
                info = json.loads(path.with_suffix(".json").read_text())
            else:
                info, _, _ = field.episode(
                    env,
                    initials,
                    model,
                    stats(),
                    index,
                    seed,
                    "test",
                    test=group,
                    k=4,
                    indicator=1.0 if name.startswith(("recap_", "cal_")) else None,
                    output=path,
                    save_pixels=True,
                    check=not results,
                )
            if (info["seed"], info["split"], info["index"], info["test"]) != (
                42,
                "test",
                index,
                group,
            ):
                raise ValueError("评测配置不符")
            if name != "full" and info["initial_hash"] != ref[group, index]:
                raise ValueError("评测初态摘要不符")
            if group == "lag":
                with (
                    np.load(path.with_suffix(".npz")) as p,
                    np.load(folder / "shift" / f"{index:03d}.npz") as q,
                ):
                    if not np.array_equal(p["applied"][:103], q["applied"][:103]):
                        raise ValueError("受阻前动作不一致")
            results.append(info)
            print(
                "评测",
                name,
                group,
                index,
                info["steps"],
                info["success"],
                info["released"],
                info["elapsed_s"],
                flush=True,
            )
    sft.core.save_json(folder / "episodes.json", results)
    totals = {
        k: sum(int(r["success"]) for r in results if r["test"] == k) for k in TESTS
    }
    print("汇总", name, totals, flush=True)


def probe():
    # 完整回传到视觉层，核对可微采样、LoRA 零起点和原生推理。
    from torch.nn import functional as F

    model = policy_for("full")
    st = stats()
    _, keys, images, state, _, _ = recap.data_arrays()
    e, t = keys[0]
    pair = np.array(images[0])
    arm = state[e, t]
    latent = field.noise(3000, 0, 0, 1, model.config.max_action_dim, "cuda")
    batch = sft.core.batch_inputs(model, st, pair[:1], pair[1:], arm[None])
    y = model.predict_action_chunk(batch, noise=latent).clone()
    report = {}
    for mode in ["head", "full", "lora"]:
        model.zero_grad(set_to_none=True)
        params = actors.select(model, mode)
        flow = field.flow(model, st, pair, arm, latent)
        torch.testing.assert_close(flow, y, rtol=1e-5, atol=1e-6)
        F.mse_loss(flow, torch.zeros_like(flow)).backward()
        audit = sft.audit(model, {}, grad=True)
        if not all(
            r["grad_l2"] > 0 for r in audit["groups"].values() if r.get("enabled")
        ):
            raise ValueError(mode)
        report[mode] = dict(
            audit=audit,
            params=sum(p.numel() for p in params.values()),
            max_error=float((flow.detach() - y).abs().max()),
            peak_mib=round(torch.cuda.max_memory_reserved() / 2**20),
        )
        print(
            "采样对照",
            mode,
            report[mode]["params"],
            report[mode]["max_error"],
            report[mode]["peak_mib"],
            flush=True,
        )
    root = ROOT / "probe"
    root.mkdir(exist_ok=True)
    sft.core.save_json(root / "audit.json", report)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    stage = parser.parse_args().stage
    torch.manual_seed(2712)
    now = time.monotonic()
    if stage == "probe":
        probe()
    elif stage == "value":
        recap.fit_value(ROOT / stage, stats())
    elif stage == "calibration":
        calibration.prepare(ROOT)
        calibration.verify(ROOT)
    elif stage in calibration.ARMS:
        recap.run(
            ROOT / stage,
            stage.split("_")[1],
            policy_for("full"),
            stats(),
            calibration=True,
        )
    elif stage.startswith("recap_") and stage in ARMS:
        recap.run(ROOT / stage, stage.split("_")[1], policy_for("full"), stats())
    else:
        model = policy_for(stage[5:] if stage.startswith("test_") else "full")
        env, initials = field.build()
        try:
            if stage == "experience":
                collect(model, env, initials)
            elif stage.startswith("test_"):
                evaluate(stage[5:], model, env, initials)
            elif stage in ARMS and stage.startswith("ppo_"):
                ppo.run(
                    ROOT / stage, stage.split("_")[1], model, stats(), env, initials
                )
            else:
                raise ValueError(stage)
        finally:
            env.close()
    sft.core.save_json(
        ROOT / stage / "completed.json",
        dict(
            stage=stage,
            elapsed=time.monotonic() - now,
            peak_mib=round(torch.cuda.max_memory_reserved() / 2**20),
        ),
    )


if __name__ == "__main__":
    main()
