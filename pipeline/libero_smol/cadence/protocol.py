"""LIBERO 搬运期间的固定重观察计划。步号为决策前已经执行的动作数。"""
from hashlib import sha256

import numpy as np


CHECKPOINTS = {
    "r2": "afa7df07ed7adec8f8530150ad5226e2f8fd4026b29798e2a60714b8e792b3c1",
    "r4": "285ed8f711778fc9abb18a5b5eff9b72e2f1ddc737ec93ca8f04af330757093d",
}
CHUNK, LIMIT, SEED, SAMPLES = 32, 240, 42, 4
INDICES = list(range(36, 50))
MODES = ("h32", "once", "h16", "h8", "h4")
PERIODS = ("h16", "h8", "h4")
LAYOUTS = ("original", "new1", "new2")
REPEAT_SEEDS = (31415, 27182)
REPEAT_MODES = ("h32", "h4")
MORE_SAMPLES = 12


def repeat_plan():
    return dict(seeds=list(REPEAT_SEEDS), modes=list(REPEAT_MODES), layouts=list(LAYOUTS[1:]),
                indices=INDICES, weights=CHECKPOINTS, samples=SAMPLES, limit=LIMIT)


def sample_plan(model="r4"):
    return dict(seeds=[SEED, *REPEAT_SEEDS], modes=["h4"], layouts=list(LAYOUTS[1:]), indices=INDICES,
                model=model, checkpoint=CHECKPOINTS[model], samples=MORE_SAMPLES, limit=LIMIT)


def schedule(mode):
    """所有条件在 t=160 回到同一时钟，不给策略提供物体真值。"""
    if mode not in MODES:
        raise ValueError("未知观察频率")
    extra = [132] if mode == "once" else range(96, 160, int(mode[1:]))
    return sorted(set(range(0, LIMIT, CHUNK)).union(extra))


def offsets(layout, index):
    if layout not in LAYOUTS or index not in INDICES:
        raise ValueError("摆位或初态编号不符")
    if layout == "original":
        return np.zeros((2, 2))
    rng = np.random.default_rng([704231, LAYOUTS.index(layout), index])
    return rng.uniform(-1, 1, (2, 2)) * np.array([[.015, .008], [.030, .016]])


def shifted(env, state, delta):
    q = state.copy()
    model = env.sim.model
    for name, xy in zip(("cream_cheese_1", "basket_1"), delta, strict=True):
        joint = model.joint_name2id(name + "_joint0")
        if model.jnt_type[joint] != 0 or len(q) != 1 + model.nq + model.nv:
            raise ValueError("场景物体不是自由体，无法施加平移")
        start = 1 + model.jnt_qposadr[joint]
        q[start:start+2] += xy
    return q


def input_hash(images, state):
    """固定尺寸、数据类型与顺序，校验进入 JPEG 编码前的相机和手臂输入。"""
    digest = sha256()
    for value in (*images, state):
        digest.update(value.tobytes())
    return digest.hexdigest()


def select_period(scores):
    if not all(name in scores for name in PERIODS):
        raise ValueError("要先完整比较三个缩短周期")
    return max(PERIODS, key=lambda name: (scores[name], -len(schedule(name))))
