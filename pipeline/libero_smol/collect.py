"""在 LIBERO-Object 中采集奶油奶酪盒入篮示范。只在仿真中读取物体坐标。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from scipy.spatial.transform import Rotation


TASK = "pick up the cream cheese and place it in the basket"
SIZE = 256
HZ = 20
FRAMES = 188
SETTLE = 10
OFFSET_X = -0.020


def pack_state(obs):
    """位置、旋转向量及两个夹指位置。保持向下抓取时旋转向量在同一分支。"""
    v = Rotation.from_quat(obs["robot0_eef_quat"]).as_rotvec()
    if v[0] < 0:
        v *= 1 - 2 * np.pi / np.linalg.norm(v)
    return np.concatenate((obs["robot0_eef_pos"], v, obs["robot0_gripper_qpos"])).astype(np.float32)


def pack_images(obs):
    """从 OpenGL 原点转换成左上角原点，两路均保持 RGB 通道顺序。"""
    images = []
    for key in ("agentview_image", "robot0_eye_in_hand_image"):
        rgb = obs[key]
        if rgb.shape != (SIZE, SIZE, 3) or rgb.dtype != np.uint8:
            raise ValueError(f"相机格式异常 {key}")
        images.append(np.ascontiguousarray(rgb[::-1]))
    return tuple(images)


def reset(env, initial):
    env.seed(42)
    env.reset()
    obs = env.set_init_state(initial)
    for _ in range(SETTLE):
        obs, _, _, _ = env.step([0., 0., 0., 0., 0., 0., -1.])
    return obs


def collect(env, initial):
    obs = reset(env, initial)
    p = np.r_[obs["cream_cheese_1_pos"][:2], .006]
    p[0] += OFFSET_X
    b = obs["basket_1_pos"].copy()
    orientation = Rotation.from_euler("x", np.pi)
    main = np.empty((FRAMES, SIZE, SIZE, 3), np.uint8)
    wrist = np.empty_like(main)
    state = np.empty((FRAMES, 8), np.float32)
    action = np.empty((FRAMES, 7), np.float32)
    z0 = obs["cream_cheese_1_pos"][2]
    lift = 0.
    dones = []
    for target, grip, count in [
        (p + [0, 0, .12], -1, 32), (p, -1, 22),
        (p, 1, 18), (p + [0, 0, .22], 1, 30),
        (b + [0, 0, .23], 1, 42), (b + [0, 0, .18], 1, 12),
        (b + [0, 0, .18], -1, 20), (b + [0, 0, .26], -1, 12),
    ]:
        for _ in range(count):
            # 动作与执行前的观测配对，执行后的观测只用于下一步。
            t = len(dones)
            main[t], wrist[t] = pack_images(obs)
            state[t] = pack_state(obs)
            delta = (target - obs["robot0_eef_pos"]) * 18
            angular = (orientation * Rotation.from_quat(obs["robot0_eef_quat"]).inv()).as_rotvec()
            action[t] = np.r_[np.clip(delta, -.65, .65), np.clip(angular * 2, -.5, .5), grip]
            obs, _, done, _ = env.step(action[t].astype(float))
            dones.append(bool(done))
            lift = max(lift, float(obs["cream_cheese_1_pos"][2] - z0))
    if len(dones) != FRAMES or not (np.isfinite(state).all() and np.isfinite(action).all()):
        raise ValueError("轨迹长度或数值异常")
    result = dict(inside=bool(env.check_success()), last_10_success=all(dones[-10:]), max_lift_m=lift)
    success = result["inside"] and result["last_10_success"] and lift > .1
    return dict(main=main, wrist=wrist, state=state, action=action, success=success), result


def save(output, index, arrays, metrics):
    path = output / f"ep_{index:03d}.npz"
    with NamedTemporaryFile(dir=output, delete=False) as f:
        np.savez_compressed(f, **arrays)
    temp = Path(f.name)
    digest = hashlib.sha256(temp.read_bytes()).hexdigest()
    temp.replace(path)
    row = dict(index=index, split="train" if index < 32 else "val", success=arrays["success"],
               filename=path.name, sha256=digest, **metrics)
    print(json.dumps(row, allow_nan=False), flush=True)
    return row


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="新建数据目录")
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=False)
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    initials = suite.get_task_init_states(task)
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                             camera_heights=SIZE, hard_reset=False, control_freq=HZ)
    episodes = []
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = None
            # 只生成训练及验证示范，36 起的初态留给独立闭环评测。
            for i in range(36):
                arrays, metrics = collect(env, initials[i])
                if pending is not None:
                    episodes.append(pending.result())
                pending = pool.submit(save, output, i, arrays, metrics)
            episodes.append(pending.result())
    finally:
        env.close()
    summary = dict(task=TASK, frames=FRAMES, hz=HZ, settle_steps=SETTLE, offset_x_m=OFFSET_X,
                   packages={p: version(p) for p in ("hf-libero", "robosuite", "mujoco")},
                   episodes=episodes)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    print("成功数", {s: sum(e["success"] for e in episodes if e["split"] == s) for s in ("train", "val")})


if __name__ == "__main__":
    main()
