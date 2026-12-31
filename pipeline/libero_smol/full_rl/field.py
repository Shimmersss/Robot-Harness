"""仿真与策略的接口。模型只能看到双视角、手臂状态和任务指令。"""

from pathlib import Path
import hashlib
import time

import numpy as np
import torch

if __package__:
    from .. import collect, rollout, serve, train as core
else:
    import collect
    import rollout
    import serve
    import train as core

LIMIT = 240
H = 32
OBJ = "cream_cheese_1_pos"
BASKET = "basket_1_pos"


def build():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(core.TASK.replace(" ", "_"))
    env = OffScreenRenderEnv(
        bddl_file_name=suite.get_task_bddl_file_path(task),
        camera_widths=256,
        camera_heights=256,
        hard_reset=False,
        control_freq=20,
    )
    return env, suite.get_task_init_states(task)


def shift(env, start, index, test):
    state = start.copy()
    offset = np.zeros((2, 2))
    if test in ("shift", "lag", "fresh"):
        rng = np.random.default_rng([97621 if test != "fresh" else 703159, index])
        offset = rng.uniform(-1, 1, (2, 2)) * [[0.017, 0.009], [0.032, 0.017]]
        for obj, delta in zip(("cream_cheese_1", "basket_1"), offset, strict=True):
            model = env.sim.model
            joint = model.joint_name2id(obj + "_joint0")
            pos = 1 + model.jnt_qposadr[joint]
            state[pos : pos + 2] += delta
    return state, offset


def cameras(env, enable):
    # 没有新决策的物理步无需读取相机。末步仍由原始传感器在同一时刻渲染。
    for key in ("agentview_image", "robot0_eye_in_hand_image"):
        sensor = env.env._observables[key]
        if sensor.is_enabled() != enable:
            # robosuite 1.4 的 set_enabled 会把采样计时归零，但留下 sampled 标志。
            # 暂停整数个控制周期时仅暂停时钟，保留上一次采样相位。
            sensor._enabled = enable


def reset(env, start, fast=True):
    gripper = env.env.robots[0].gripper
    gripper.current_action = np.zeros(gripper.dof)
    env.seed(42)
    cameras(env, True)
    env.reset()
    env.set_init_state(start)
    for j in range(collect.SETTLE):
        cameras(env, not fast or j == collect.SETTLE - 1)
        obs, _, _, _ = env.step([0.0] * 6 + [-1.0])
    return obs


def fingerprint(obs):
    return hashlib.sha256(
        b"".join(
            a.tobytes() for a in (*collect.pack_images(obs), collect.pack_state(obs))
        )
    ).hexdigest()


def probe():
    env, states = build()
    try:
        records = []
        for fast in (False, True):
            t = time.monotonic()
            obs = reset(env, states[0], fast)
            hashes = [fingerprint(obs)]
            vectors = []
            for step in range(8):
                cameras(env, not fast or step == 7)
                obs, _, _, _ = env.step([0.1, 0.05, -0.1, 0.0, 0.0, 0.0, -1.0])
                vectors.append(collect.pack_state(obs))
            hashes += [
                fingerprint(obs),
                hashlib.sha256(np.asarray(vectors).tobytes()).hexdigest(),
            ]
            print("按需相机", fast, round(time.monotonic() - t, 3), hashes, flush=True)
            records.append(hashes)
        if records[0] != records[1]:
            raise ValueError("相机按需读取与逐步读取有差异")
    finally:
        env.close()


def contact(env):
    model, data = env.sim.model, env.sim.data
    target = model.body_name2id("cream_cheese_1_main")
    bodies = set()
    for i in range(data.ncon):
        c = data.contact[i]
        if c.efc_address < 0:
            continue
        a, b = (model.geom_bodyid[j] for j in (c.geom1, c.geom2))
        if target in (a, b):
            bodies.add(model.body_id2name(b if a == target else a))
    return [
        bool(env.check_success()),
        "basket_1_main" in bodies,
        any(x.startswith("gripper0_") for x in bodies),
    ]


def condition(batch, indicator):
    if indicator is not None:
        x = batch["observation.state"]
        # 原 SmolVLA 会补零到 32 维。第 9 个槽只传一个优势标记。
        c = (
            torch.as_tensor(indicator, device=x.device, dtype=x.dtype)
            .expand(len(x))
            .reshape(-1, 1)
        )
        batch["observation.state"] = torch.cat([x, c], dim=1)
    return batch


def noise(seed, index, step, k, dim, device):
    number = int(
        np.random.SeedSequence([seed, index, step]).generate_state(1, np.uint64)[0]
    )
    gen = torch.Generator(device=device).manual_seed(number)
    return torch.randn((k, H, dim), device=device, generator=gen)


def flow(policy, stats, pair, state, latent, indicator=None):
    k = len(latent)
    inputs = core.batch_inputs(
        policy, stats, *[np.repeat(x[None], k, axis=0) for x in (*pair, state)]
    )
    condition(inputs, indicator)
    # 直接走可微的采样器，PPO 可以沿所有去噪步反传。无推理队列。
    images, masks = policy.prepare_images(inputs)
    out = policy.model.sample_actions(
        images,
        masks,
        inputs["observation.language.tokens"],
        inputs["observation.language.attention_mask"],
        policy.prepare_state(inputs),
        noise=latent,
    )
    return out[:, :, :7].float()


def reward(steps, terminal, success):
    # RECAP 的负剩余时间加终局失败惩罚。以物理步计时，缩放到 [-1,0]。
    if not 1 <= steps <= H or (success and not terminal):
        raise ValueError("片段边界异常")
    return -(steps - int(terminal) + LIMIT * int(terminal and not success)) / (
        2 * LIMIT
    )


def guard(index, split):
    limits = {"train": range(32), "val": range(32, 36), "test": range(36, 50)}
    if index not in limits[split]:
        raise ValueError("初态分组越界")


@torch.no_grad()
def episode(
    env,
    states,
    model,
    stats,
    index,
    seed,
    split,
    *,
    test="original",
    k=4,
    indicator=None,
    explore=None,
    output=None,
    save_pixels=False,
    check=False,
):
    guard(index, split)
    if (
        (test != "original" or explore is not None)
        and split != "test"
        and (test != "original" or split != "train")
    ):
        raise ValueError("训练和验证仅使用原始摆位")
    if split == "test" and explore is not None:
        raise ValueError("测试禁止探索")
    started = time.monotonic()
    start, offset = shift(env, states[index], index, test)
    obs = reset(env, start)
    fp = fingerprint(obs)
    # 决策输入保持原分辨率。另记每个控制步的时间、位置和速度以供离线渲染。
    movie = [env.sim.get_state().flatten()] if save_pixels else None
    z0 = float(obs[OBJ][2])
    scale = np.asarray(stats["action"]["std"])
    center = np.asarray(stats["action"]["mean"])
    model.eval()
    steps = 0
    rows = []
    acts, physics, positions, summary_frames = [], [], [], []
    done = False
    success = False
    while steps < LIMIT and not done and not success:
        pair = np.stack(
            [serve.decode_rgb(rollout.jpeg(a)) for a in collect.pack_images(obs)]
        )
        arm = collect.pack_state(obs)
        latent = noise(
            seed, index, steps, k, model.config.max_action_dim, model.config.device
        )
        pred = flow(model, stats, pair, arm, latent, indicator)
        if check and steps == 0 and indicator is None:
            inputs = core.batch_inputs(
                model, stats, *[np.repeat(x[None], k, axis=0) for x in (*pair, arm)]
            )
            model.reset()
            target = model.predict_action_chunk(inputs, noise=latent)
            torch.testing.assert_close(pred, target, rtol=1e-5, atol=1e-6)
        mu = pred.mean(dim=0)
        if explore is not None:
            sample = explore(mu)
            command = sample.cpu().numpy() * scale + center
        else:
            sample = mu
            command = (
                (pred.cpu().numpy() * scale + center)
                .astype(np.float32)
                .mean(0, dtype=np.float32)
            )
        if not np.isfinite(command).all():
            raise ValueError("模型动作无效")
        first = steps
        if save_pixels:
            summary_frames.append(pair[:, ::2, ::2])
        for a in command[: LIMIT - steps]:
            action = np.clip(a, -1.0, 1.0).astype(np.float32)
            applied = action.astype(float)
            if test == "lag" and 103 <= steps < 118:
                applied[1] *= 0.55
            cameras(env, (steps + 1) % H == 0 and steps + 1 < LIMIT)
            obs, env_reward, done, _ = env.step(applied)
            if movie is not None:
                movie.append(env.sim.get_state().flatten())
            success = bool(env.check_success())
            steps += 1
            acts.append(action)
            physics.append(applied)
            positions.append(
                np.r_[
                    collect.pack_state(obs),
                    obs[OBJ],
                    obs[BASKET],
                    float(env_reward),
                    float(success),
                ]
            )
            if done or success:
                break
        terminal = bool(done or success or steps >= LIMIT)
        rows.append(
            dict(
                pair=pair,
                state=arm,
                start=first,
                count=steps - first,
                mean=mu.cpu().numpy(),
                sample=sample.cpu().numpy(),
                reward=reward(steps - first, terminal, success),
                index=index,
                seed=seed,
                k=k,
            )
        )
    settle = []
    if success:
        grip = float(physics[-1][-1])
        cameras(env, False)
        for _ in range(20):
            obs, _, _, _ = env.step([0.0] * 6 + [grip])
            settle.append(contact(env))
            if movie is not None:
                movie.append(env.sim.get_state().flatten())
    released = bool(success and all(a and b and not c for a, b, c in settle[-10:]))
    stable = bool(success and all(a for a, _, _ in settle[-10:]))
    info = dict(
        split=split,
        index=index,
        seed=seed,
        test=test,
        steps=steps,
        decisions=len(rows),
        k=k,
        initial_hash=fp,
        offset=offset.tolist(),
        success=success,
        stable=stable,
        released=released,
        peak=float(np.max(np.stack(positions)[:, 10]) - z0),
        reward=float(sum(r["reward"] for r in rows)),
        elapsed_s=round(time.monotonic() - started, 3),
    )
    arrays = dict(
        actions=np.stack(acts),
        applied=np.stack(physics),
        positions=np.stack(positions),
        settle=np.asarray(settle, dtype=bool).reshape(-1, 3),
        starts=np.array([r["start"] for r in rows]),
        rewards=np.array([r["reward"] for r in rows]),
        states=np.stack([r["state"] for r in rows]),
        means=np.stack([r["mean"] for r in rows]),
        samples=np.stack([r["sample"] for r in rows]),
    )
    if summary_frames:
        arrays["frames"] = np.stack(summary_frames)
        replay = np.stack(movie)
        if len(replay) != 1 + steps + len(settle) or not np.isfinite(replay).all():
            raise ValueError("渲染状态缺失")
        arrays["mjstate"] = replay
        arrays["nq_nv"] = np.array([env.sim.model.nq, env.sim.model.nv])
        info["movie_sha256"] = hashlib.sha256(replay.tobytes()).hexdigest()
    if split == "train":
        arrays["views"] = np.stack([r["pair"] for r in rows])
    if output is not None:
        dst = Path(output)
        dst.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(dst.with_suffix(".npz"), **arrays)
        core.save_json(dst.with_suffix(".json"), info)
    return info, rows, arrays


if __name__ == "__main__":
    probe()
