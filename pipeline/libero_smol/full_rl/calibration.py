"""复用主实验的全部价值估计和抽样，只改变二值标记阈值、标记省略率。"""

import hashlib
import json

import numpy as np

SEED = 2712
SCOPES = ("head", "lora", "full")
ARMS = tuple("cal_" + s for s in SCOPES)
QUEUE = ("calibration",) + tuple(y for a in ARMS for y in (a, "test_" + a))


def digest(p):
    with p.open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def check(x, message):
    if not x:
        raise ValueError(message)


def uniforms(d, original, markers):
    """重放价值网络与策略采样的 NumPy 生成器，找回同一组丢弃随机数。"""
    rng = np.random.default_rng(SEED)
    for fold in range(4):
        train = np.flatnonzero(d["fold"] != fold)
        subsets = [train[d["kind"][train] == k] for k in range(3)]
        for _ in range(400):
            for ids, n in zip(subsets, (32, 64, 32), strict=True):
                rng.choice(ids, n)
    pools = [np.flatnonzero(d["kind"] == k) for k in range(3)]
    plan = np.stack(
        [
            np.concatenate(
                [rng.choice(ids, n) for ids, n in zip(pools, (2, 4, 2), strict=True)]
            )
            for _ in range(128)
        ]
    )
    check(np.array_equal(plan, original), "无法重现策略抽样")
    u = rng.random(plan.shape)
    expected = np.where(u < 0.10, 0, np.where(d["positive"][plan], 1, -1))
    check(np.array_equal(markers, expected), "标记省略随机数与原记录不符")
    return u


def recode(d, plan, markers):
    auto = d["kind"] == 1
    forced = d["kind"] == 2
    advantage = d["advantage"]
    old, cut = np.quantile(advantage[auto], [0.30, 0.60])
    check(np.array_equal(d["positive"], (advantage > old) | forced), "原条件不匹配")
    u = uniforms(d, plan, markers)
    positive = (advantage > cut) | forced
    new_markers = np.where(u < 0.30, 0, np.where(positive[plan], 1, -1)).astype(
        np.float32
    )
    check(not np.any((markers == 0) & (new_markers != 0)), "条件省略不嵌套")
    check(not np.any(positive & ~d["positive"]), "标签不嵌套")
    failed = auto & ~d["success"]
    terminal = failed & d["terminal"]
    summary = dict(
        seed=SEED,
        threshold=float(cut),
        quantile=0.60,
        dropout=0.30,
        original_threshold=float(old),
        original_dropout=0.10,
        count=np.bincount(d["kind"]).tolist(),
        positive=np.bincount(d["kind"][positive]).tolist(),
        markers=[int((new_markers == s).sum()) for s in (-1, 0, 1)],
        kept_same=int(np.sum(markers == new_markers)),
        failure_positive=int(np.sum(positive & failed)),
        terminal_failure_positive=int(np.sum(positive & terminal)),
        plan_hash=hashlib.sha256(plan.tobytes()).hexdigest(),
        uniform_hash=hashlib.sha256(u.tobytes()).hexdigest(),
    )
    return positive, new_markers, summary


def prepare(root):
    folder = root / "value"
    target = root / "calibration"
    target.mkdir(exist_ok=True)
    with np.load(folder / "labeled.npz") as x:
        d = {k: x[k] for k in x.files}
    with np.load(folder / "schedule.npz") as draw:
        plan, markers = draw["plan"], draw["markers"]
    positive, mark, info = recode(d, plan, markers)
    d["positive"] = positive
    np.savez_compressed(target / "labeled.npz", **d)
    np.savez_compressed(target / "schedule.npz", plan=plan, markers=mark)
    info.update(
        old_labels=digest(folder / "labeled.npz"),
        old_plan=digest(folder / "schedule.npz"),
    )
    (target / "calibration.json").write_text(
        json.dumps(info, indent=2, allow_nan=False)
    )
    print("第二套标记", info, flush=True)


def verify(root):
    original = root / "value"
    target = root / "calibration"
    with (
        np.load(original / "labeled.npz") as a,
        np.load(target / "labeled.npz") as b,
        np.load(original / "schedule.npz") as p,
        np.load(target / "schedule.npz") as q,
    ):
        check(a.files == b.files, "标签缓存字段改变")
        for k in a.files:
            if k != "positive":
                check(np.array_equal(a[k], b[k]), "复用价值缓存不符 " + k)
        check(np.array_equal(p["plan"], q["plan"]), "抽样计划改变")
        d = {k: a[k] for k in a.files}
        pos, mask, info = recode(d, p["plan"], p["markers"])
        check(
            np.array_equal(pos, b["positive"]) and np.array_equal(mask, q["markers"]),
            "二次标签与抽样不匹配",
        )
        info.update(
            old_labels=digest(original / "labeled.npz"),
            old_plan=digest(original / "schedule.npz"),
        )
        check(
            info == json.loads((target / "calibration.json").read_text()),
            "标签统计复算不符",
        )
        return info
