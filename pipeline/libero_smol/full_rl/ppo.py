"""SmolVLA 的在线 PPO。给定独立的流噪声，动作块服从已知协方差的高斯分布。"""

from pathlib import Path
import json
import time

import numpy as np
import torch

if __package__:
    from . import actors, field, returns, sft
else:
    import actors
    import field
    import returns
    import sft

CYCLES = 8
EPISODES = 8
SEED = 2712
K_TRAIN = 1
BATCH = 8
EPOCHS = 2


def train_schedule():
    rng = np.random.default_rng(SEED)
    return [(int(index), 3000 + r) for r in range(2) for index in rng.permutation(32)]


def log(out, **fields):
    item = json.dumps(fields, allow_nan=False)
    with (out / "progress.jsonl").open("a") as f:
        print(item, file=f)
    print(item, flush=True)


def step_actor(
    model, stats, examples, advantage, indices, optimizer, params, out, first
):
    optimizer.zero_grad(set_to_none=True)
    values = []
    for idx in indices:
        row = examples[idx]
        z = field.noise(
            row["seed"],
            row["index"],
            row["start"],
            row["k"],
            model.config.max_action_dim,
            "cuda",
        )
        sampled = field.flow(model, stats, row["pair"], row["state"], z).mean(dim=0)
        old_mean = torch.as_tensor(row["mean"], device="cuda")
        if first:
            torch.testing.assert_close(sampled.detach(), old_mean, rtol=1e-4, atol=1e-5)
        raw = torch.as_tensor(row["sample"], device="cuda")
        loss, kl, ratio = returns.ppo_loss(
            sampled, old_mean, raw, float(advantage[idx])
        )
        # 固定协方差下 KL 有解析解。限幅损失之外再加轻量软惩罚。
        ((loss + 0.02 * kl) / len(indices)).backward()
        values.append(
            [
                float(loss.detach()),
                float(kl.detach()),
                float(abs(ratio.detach() - 1) > 0.2),
            ]
        )
    if first:
        report = sft.audit(model, {}, grad=True)
        sft.core.save_json(out / "grad-1.json", report)
        for key, row in report["groups"].items():
            if row.get("enabled", 0) > 0 and not row["grad_l2"] > 0:
                raise ValueError(f"无策略梯度 {key}")
    grad = torch.nn.utils.clip_grad_norm_(params, 0.5, error_if_nonfinite=True)
    optimizer.step()
    return [*np.mean(values, axis=0).tolist(), float(grad)]


def run(out, scope, model, stats, env, initials):
    out = Path(out)
    out.mkdir(parents=True)
    start = time.monotonic()
    torch.manual_seed(SEED)
    rng = np.random.default_rng(SEED + 1)
    perturb = torch.Generator(device="cuda").manual_seed(SEED + 2)
    trainable = actors.select(model, scope)
    initial = {n: p.detach().cpu().clone() for n, p in model.named_parameters()}
    params = list(trainable.values())
    groups = actors.opt_groups(trainable, scope, "ppo")
    config = actors.settings(model, scope, "ppo", trainable, groups)
    config.update(
        episodes=CYCLES * EPISODES,
        cycles=CYCLES,
        epochs=EPOCHS,
        clip=0.2,
        kl_weight=0.02,
        gamma=1.0,
        gae_lambda=0.95,
        seed=SEED,
        k=K_TRAIN,
        batch=BATCH,
        sigma=0.075,
        shared_sigma=0.026,
    )
    sft.core.save_json(out / "settings.json", config)
    policy_opt = torch.optim.AdamW(
        groups, betas=(0.9, 0.95), weight_decay=0.0, foreach=False
    )
    critic = returns.Value().cuda()
    value_opt = torch.optim.Adam(critic.parameters(), lr=1e-3)
    plan = train_schedule()
    updates = 0
    for cycle in range(CYCLES):
        batch = plan[cycle * EPISODES : (cycle + 1) * EPISODES]
        rows = []
        ends = []
        successes = 0
        for pos, (i, seed) in enumerate(batch):
            number = cycle * EPISODES + pos
            prefix = out / "episodes" / f"{number:03d}"
            item, obs, _ = field.episode(
                env,
                initials,
                model,
                stats,
                i,
                seed,
                "train",
                k=K_TRAIN,
                explore=lambda x: returns.sample_command(x, perturb),
                output=prefix,
                check=number == 0,
            )
            successes += int(item["success"])
            rows.extend(obs)
            ends.extend([False] * (len(obs) - 1) + [True])
            print(
                "PPO",
                scope,
                number,
                item["steps"],
                item["success"],
                item["elapsed_s"],
                flush=True,
            )
        x, s = returns.features(
            [r["pair"] for r in rows], [r["state"] for r in rows], stats, "cuda"
        )
        with torch.no_grad():
            baseline = critic(x, s).flatten().cpu().numpy()
        rewards = np.array([r["reward"] for r in rows])
        adv, targets = returns.gae(rewards, baseline, ends)
        z = (adv - adv.mean()) / max(adv.std(), 1e-6)
        y = torch.as_tensor(targets, device="cuda", dtype=torch.float32)
        for _ in range(8):
            value_opt.zero_grad(set_to_none=True)
            loss = torch.nn.functional.mse_loss(critic(x, s).flatten(), y)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(
                critic.parameters(), 1.0, error_if_nonfinite=True
            )
            value_opt.step()
        values = []
        for epoch in range(EPOCHS):
            order = rng.permutation(len(rows))
            # 分成大小接近的片段批次，每条记录每轮恰好训练一次。
            for idx in np.array_split(order, int(np.ceil(len(order) / BATCH))):
                result = step_actor(
                    model, stats, rows, z, idx, policy_opt, params, out, updates == 0
                )
                values.append(result)
                updates += 1
        policy_loss, kl, clip_rate, grad = np.mean(values, axis=0)
        np.savez_compressed(
            out / f"cycle-{cycle:02d}.npz",
            rewards=rewards,
            baseline=baseline,
            ends=ends,
            advantage=adv,
            targets=targets,
            standard=z,
            optimizer_steps=np.array(values),
        )
        log(
            out,
            cycle=cycle + 1,
            steps=updates,
            episodes=len(batch),
            successes=successes,
            chunks=len(rows),
            return_mean=float(rewards.sum() / len(batch)),
            value_mse=float(loss.detach()),
            policy_loss=float(policy_loss),
            kl=float(kl),
            clip_fraction=float(clip_rate),
            grad=float(grad),
            peak_mib=round(torch.cuda.max_memory_reserved() / 2**20),
            elapsed=round(time.monotonic() - start, 2),
        )
    torch.save(critic.state_dict(), out / "critic.pt")
    actors.save(out, model, scope, initial)
