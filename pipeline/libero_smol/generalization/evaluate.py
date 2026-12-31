"""固定三个检查点完成闭环复测。只运行推理，按 40 回合一包保存可复核状态。"""

from pathlib import Path
import json
import os
import sys
import tarfile
import time

import numpy as np
import torch

# 云端将上一轮用过的推理、控制和仿真程序放到当前工作目录。
import actors
import field
import protocol as p
import restore
import sft
import vault


def note(event, **kw):
    line = json.dumps(
        dict(event=event, epoch=time.time(), **kw), allow_nan=False, ensure_ascii=False
    )
    with Path("progress.jsonl").open("a") as f:
        print(line, file=f)
    print(line, flush=True)


def task_assets():
    plan = p.read("inputs/protocol.json")
    p.require(
        os.path.ismount("/content/drive")
        and Path("vault/inputs/protocol.json").is_file(),
        "未找到 Drive 归档",
    )
    for file, sha in [
        ("scenes.npz", plan["master_state"]),
        ("scenes.json", plan["master_plan"]),
    ]:
        p.require(p.digest("inputs/" + file) == sha, "输入文件摘要改变")
    p.require(
        p.digest("inputs/protocol.json") == p.digest("vault/inputs/protocol.json"),
        "云盘方案不符",
    )
    p.require(
        tuple(plan["arms"]) == p.ARMS
        and tuple(plan["seeds"]) == p.SEEDS
        and plan["control"] == p.CONTROL,
        "推理配置不符",
    )
    p.require(p.read("weights-ready.json") == plan["required"], "权重记录不符")
    p.require(
        (field.H, field.LIMIT, field.collect.SETTLE, field.core.TASK)
        == (32, 240, 10, p.TASK),
        "动作或任务改变",
    )
    for name, sha in plan["required"].items():
        p.require(p.digest(name) == sha, "文件摘要不符 " + name)
    with np.load("inputs/scenes.npz") as z:
        return plan, z["scenes"], z["reference"], p.read("results/data/stats.json")


def load(arm):
    torch.manual_seed(2712)
    model = sft.load_saved(Path("results/full"))
    actors.restore(Path("results") / arm, model, arm.split("_")[1])
    p.require(
        not model.training and all(not t.requires_grad for t in model.parameters()),
        "未冻结策略",
    )
    return model


@torch.no_grad()
def trial(env, model, stats, start, seed, noise_id):
    """和前一轮一样在 20 Hz 执行 32 步后再观察，改变场景与流噪声索引。"""
    tick = time.monotonic()
    obs = field.reset(env, start)
    initial = field.fingerprint(obs)
    movie = [env.sim.get_state().flatten()]
    z0 = float(obs[field.OBJ][2])
    scale = np.asarray(stats["action"]["std"])
    center = np.asarray(stats["action"]["mean"])
    actions = []
    positions = []
    starts = []
    states = []
    means = []
    frames = []
    noise = []
    inputs = []
    done = hit = False
    while len(actions) < field.LIMIT and not done and not hit:
        t = len(actions)
        arm = field.collect.pack_state(obs)
        pair = np.stack(
            [
                field.serve.decode_rgb(field.rollout.jpeg(im))
                for im in field.collect.pack_images(obs)
            ]
        )
        inputs.append(field.fingerprint(obs))
        starts.append(t)
        states.append(arm)
        frames.append(pair[:, ::2, ::2])
        latent = field.noise(
            seed, noise_id, t, 4, model.config.max_action_dim, model.config.device
        )
        noise.append(p.fingerprint(latent.cpu().numpy()))
        pred = field.flow(model, stats, pair, arm, latent, 1.0)
        means.append(pred.mean(dim=0).cpu().numpy())
        command = (
            (pred.cpu().numpy() * scale + center)
            .astype(np.float32)
            .mean(0, dtype=np.float32)
        )
        p.require(command.shape == (32, 7) and np.isfinite(command).all(), "无效动作块")
        for cmd in command[: field.LIMIT - t]:
            a = np.clip(cmd, -1.0, 1.0).astype(np.float32)
            k = len(actions) + 1
            field.cameras(env, k % 32 == 0 and k < field.LIMIT)
            obs, reward, done, _ = env.step(a.astype(float))
            movie.append(env.sim.get_state().flatten())
            hit = bool(env.check_success())
            positions.append(
                np.r_[
                    field.collect.pack_state(obs),
                    obs[field.OBJ],
                    obs[field.BASKET],
                    float(reward),
                    float(hit),
                ]
            )
            actions.append(a)
            if done or hit:
                break
    hold = []
    if hit:
        field.cameras(env, False)
        for _ in range(20):
            obs, _, _, _ = env.step([0.0] * 6 + [float(actions[-1][-1])])
            hold.append(field.contact(env))
            movie.append(env.sim.get_state().flatten())
    state = np.stack(movie)
    positions = np.stack(positions)
    data = dict(
        actions=np.stack(actions),
        positions=positions,
        starts=np.asarray(starts),
        states=np.stack(states),
        means=np.stack(means),
        frames=np.stack(frames),
        settle=np.asarray(hold, dtype=bool).reshape(-1, 3),
        mjstate=state,
        nq_nv=np.array([env.sim.model.nq, env.sim.model.nv]),
    )
    info = dict(
        steps=len(actions),
        seed=seed,
        noise_id=noise_id,
        success=hit,
        stable=bool(hit and all(a for a, _, _ in hold[-10:])),
        released=bool(hit and all(a and b and not c for a, b, c in hold[-10:])),
        initial_hash=initial,
        movie_sha256=p.fingerprint(state),
        source_hash=p.fingerprint(start),
        noise=noise,
        observations=inputs,
        peak=float(positions[:, 10].max() - z0),
        z0=z0,
        decisions=len(starts),
        k=4,
        elapsed_s=round(time.monotonic() - tick, 4),
    )
    return info, data


def proof(env, model, stats, reference, arm, plan):
    """用封存的上一轮第 42 号原始回合验收重放，永不计入新样本。"""
    info, z = trial(env, model, stats, reference[42], 42, 42)
    target = plan["matched_controls"][arm]
    checks = {k: p.fingerprint(z[k]) == sha for k, sha in target.items()}
    out = dict(model=arm, info=info, checks=checks)
    p.write(f"proof/{arm}.json", out)
    p.require(all(checks.values()), "旧回合未逐字节重现 " + str(checks))
    vault.stage(Path(f"proof/{arm}.json"), Path(f"vault/proof/{arm}.json"))
    note("control", model=arm, steps=info["steps"], same=all(checks.values()))


def seal(group):
    parent = Path("saved")
    parent.mkdir(exist_ok=True)
    pack = parent / (group + ".tar")
    tmp = pack.with_suffix(".partial")
    hashes = {}
    with tarfile.open(tmp, "w") as tf:
        for tags in p.group_keys(group):
            path = Path("results") / p.key(*tags)
            for ext in [".json", ".npz"]:
                f = path.with_suffix(ext)
                hashes[str(f)] = p.digest(f)
                tf.add(f, arcname=str(f), recursive=False)
    tmp.replace(pack)
    total = pack.stat().st_size
    sha = vault.stage(pack, Path("vault") / pack)
    note("sealed", group=group, bytes=total)
    # 收据是唯一的发布点，最后才写。它登记这一刻的完整日志副本，
    # 之后更新 progress.jsonl 时中断，restore.py 可以用副本补齐。
    log = vault.stage(Path("progress.jsonl"), Path("vault") / p.log_copy(group))
    receipt = pack.with_suffix(".json")
    p.write(
        receipt,
        dict(
            phase=group,
            hashes=hashes,
            bytes=total,
            sha256=sha,
            log=log,
            protocol=p.digest("inputs/protocol.json"),
        ),
    )
    vault.stage(receipt, Path("vault") / receipt)
    vault.stage(Path("progress.jsonl"), Path("vault/progress.jsonl"))


def resume(group):
    receipt = Path("saved") / (group + ".json")
    saved = Path("vault") / receipt
    if not saved.is_file():
        return False
    plan = p.read("restored.json") if Path("restored.json").exists() else {}
    if group in plan.get("raw", {}):
        p.require(
            p.digest(receipt) == p.digest(saved) == plan["raw"][group]
            and p.digest(receipt.with_suffix(".tar")) == p.read(receipt)["sha256"],
            "已验收的旧批次发生变化",
        )
    else:
        restore.recover_group(Path("."), Path("vault"), group)
    note("restored", group=group)
    return True


def run(phase):
    plan, scenes, ref, stats = task_assets()
    if (
        phase == "evaluate"
        and (Path("vault/saved") / (next(p.pack_order()) + ".json")).is_file()
    ):
        if not Path("restored.json").is_file():
            restore.run(Path("."), Path("vault"))
        p.require(bool(restore.archived(Path("."))), "已有批次尚未恢复")
    note(
        "start",
        phase=phase,
        protocol=p.digest("inputs/protocol.json"),
        model_seeds=list(p.SEEDS),
    )
    env, official = field.build()
    models = {}
    try:
        p.check_world(env.sim.model)
        p.require(np.array_equal(np.asarray(official), ref), "初态库版本不一致")
        for arm in p.ARMS:
            models[arm] = load(arm)
            proof(env, models[arm], stats, ref, arm, plan)
        note("validated", peak_mib=round(torch.cuda.max_memory_reserved() / 2**20))
        if phase == "verify":
            return
        for group in p.pack_order():
            if resume(group):
                continue
            note("opening", group=group)
            for arm, scene, condition, seed in p.group_keys(group):
                name = p.key(arm, scene, condition, seed)
                folder = Path("results") / name
                row = p.plan(scene)
                start = scenes[scene - 1, p.CONDITIONS.index(condition)]
                info, arrays = trial(
                    env, models[arm], stats, start, seed, row["noise_id"]
                )
                p.require(
                    info["initial_hash"] not in plan["previous_obs"],
                    "初始输入与历史评测重复",
                )
                p.require(info["source_hash"] == p.fingerprint(start), "源状态变化")
                info.update(
                    model=arm,
                    scene=scene,
                    index=scene,
                    test=condition,
                    move=row["move"],
                    group=group,
                )
                folder.parent.mkdir(exist_ok=True, parents=True)
                np.savez_compressed(folder.with_suffix(".npz"), **arrays)
                p.write(folder.with_suffix(".json"), info)
                note(
                    "row",
                    group=group,
                    key=name,
                    n=info["steps"],
                    hit=info["success"],
                    release=info["released"],
                    sec=info["elapsed_s"],
                )
            seal(group)
        note(
            "done",
            groups=len(list(p.pack_order())),
            trials=sum(1 for name in p.pack_order() for _ in p.group_keys(name)),
        )
        vault.stage(Path("progress.jsonl"), Path("vault/progress.jsonl"))
    finally:
        env.close()


if __name__ == "__main__":
    run(sys.argv[1])
