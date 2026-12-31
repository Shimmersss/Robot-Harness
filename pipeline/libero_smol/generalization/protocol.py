"""在不接触模型的情况下固定新场景与新噪声，另存每个原始物理状态。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random

import numpy as np


SCENES = tuple(range(1, 49))
SEEDS = (1069, 4723, 8963, 17737, 65089)
CONDITIONS = ("native", "far")
MOVES = ("cheese", "basket", "both")
ARMS = ("recap_head", "cal_lora", "cal_full")
TITLES = dict(zip(ARMS, ("A 动作头", "B LoRA", "B 全量"), strict=True))
MOVE_TITLES = dict(zip(MOVES, ("只移奶酪", "只移篮子", "两者都移"), strict=True))
TASK = "pick up the cream cheese and place it in the basket"
DIM = (58, 51)
GRIDS = tuple(range(1, 13))
BATCH = 4
ARCHIVE = "20261230-RL6"
REVIEW = "20261230-RECAP-Test"
CONTROL = dict(
    action_chunk=32,
    samples=4,
    hz=20,
    settle=10,
    limit=240,
    hold=20,
    tail=10,
    indicator=1.0,
)


# 4 个连续场景与一种策略构成一包，每包 40 回合。
def pack_order():
    for block in GRIDS:
        for m in range(3):
            yield f"r{block:02d}_" + ARMS[(block - 1 + m) % 3]


def group_keys(name):
    if name not in set(pack_order()):
        raise ValueError("评测包名有误")
    span, arm = name.split("_", 1)
    b = int(span[1:]) - 1
    for scene in SCENES[b * BATCH : (b + 1) * BATCH]:
        for seed in SEEDS:
            for condition in CONDITIONS:
                yield arm, scene, condition, seed


def key(arm, scene, condition, seed):
    if (
        arm not in ARMS
        or scene not in SCENES
        or condition not in CONDITIONS
        or seed not in SEEDS
    ):
        raise ValueError("未知的模型、场景、条件或种子")
    return f"{arm}/s{scene:02d}/{condition}/{seed}"


def log_copy(group):
    """封包时随收据保存的日志副本。"""
    if group not in set(pack_order()):
        raise ValueError("评测包名有误")
    return f"saved/{group}.progress.jsonl"


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(x):
    return hashlib.sha256(np.asarray(x).tobytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(obj, sort_keys=True, indent=2, allow_nan=False, ensure_ascii=False)
        + "\n"
    )
    tmp.replace(path)


def read(p):
    return json.loads(Path(p).read_text())


def plan(scene):
    """每连续三例分别移奶酪、篮子、两者。各组两个轴的方向事先平衡。"""
    require(scene in SCENES, "场景号越界")
    k, j = divmod(scene - 1, 3)
    rng = np.random.default_rng([671029, scene])
    shift = np.zeros((2, 2))
    # 各组横纵正负号均衡，双移组覆盖 16 种方向组合。
    if j != 1:
        shift[0] = rng.uniform([31.0, 8.0], [38.0, 14.0]) * [
            1 if k & 1 else -1,
            1 if k & 2 else -1,
        ]
    if j != 0:
        shift[1] = rng.uniform([71.0, 10.0], [82.0, 18.0]) * [
            1 if k & 4 else -1,
            1 if k & 8 else -1,
        ]
    return {
        "scene": scene,
        "reset_seed": 78024103 + scene * 7919,
        "noise_id": 1000 + scene,
        "move": MOVES[j],
        "delta_m": (shift / 1000.0).tolist(),
    }


def shifted(state, delta):
    q = state.copy()
    q[10:12] += delta[0]
    q[17:19] += delta[1]
    return q


def arm_noise(seed):
    # 本版直接 reset() 固定为标称关节角，任务自带的 50 个起姿各轴标准差约 0.016–0.021 弧度。
    return np.random.default_rng([582971, seed]).normal(0.0, 0.02, 7)


def objects(q):
    """检查初始自由体索引后，读出物体平面位置，单位为米。"""
    return np.asarray(q)[..., [10, 11, 17, 18]]


def check_world(model):
    require((model.nq, model.nv) == DIM, "仿真自由度改变")
    for name, x in (("cream_cheese_1_joint0", 10), ("basket_1_joint0", 17)):
        idx = model.joint_name2id(name)
        require(
            model.jnt_type[idx] == 0 and 1 + int(model.jnt_qposadr[idx]) == x,
            "自由体顺序改变",
        )


def generate(out):
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    original = np.asarray(suite.get_task_init_states(task))
    env = OffScreenRenderEnv(
        bddl_file_name=suite.get_task_bddl_file_path(task),
        camera_widths=256,
        camera_heights=256,
        hard_reset=False,
        control_freq=20,
    )

    def make(k):
        random.seed(k)
        np.random.seed(k)
        env.seed(k)
        env.reset()
        q = env.sim.get_state().flatten().copy()
        q[1:8] += arm_noise(k)
        return q

    try:
        make(13)
        check_world(env.sim.model)
        pairs = []
        for scene in SCENES:
            row = plan(scene)
            a = make(row["reset_seed"])
            b = shifted(a, row["delta_m"])
            require(a.shape == (110,) and np.isfinite(a).all(), "随机场景物理状态无效")
            pairs.append(np.stack([a, b]))
        raw = np.stack(pairs)
        for s in SCENES:
            q = make(plan(s)["reset_seed"])
            require(np.array_equal(raw[s - 1, 0], q), f"初态重复生成不一致 {s}")
        require(
            len({fingerprint(q[1:8]) for q in [*original, *raw[:, 0]]})
            == len(original) + len(raw),
            "初始关节有重复",
        )
        out.mkdir(exist_ok=True, parents=True)
        np.savez_compressed(out / "scenes.npz", scenes=raw, reference=original)
        write(
            out / "scenes.json",
            [
                dict(**plan(i), native=fingerprint(x), far=fingerprint(y))
                for i, (x, y) in zip(SCENES, raw, strict=True)
            ],
        )
        print("SCENE generated", raw.shape, original.shape, digest(out / "scenes.npz"))
        for k in range(2):
            x = objects(raw[:, k]) * 1000
            print("SCENE", k, x.min(0).round(1), x.max(0).round(1))
    finally:
        env.close()


if __name__ == "__main__":
    generate(Path("inputs"))
