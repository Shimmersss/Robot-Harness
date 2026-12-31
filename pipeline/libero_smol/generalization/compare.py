"""按预定的 48 个场景配对做统计，不把同一场景的重复运行当作独立抽样。"""

from __future__ import annotations

from itertools import combinations
import numpy as np

if __package__:
    from . import protocol as p
else:
    import protocol as p

N_BOOT = 50000
BOOT_SEED = 294307
FIELDS = ("success", "stable", "released", "clean", "high", "touch", "lift")
PAIRS = tuple(combinations(range(len(p.ARMS)), 2))


def exact_swap(counts):
    """场景总分取整数，每个非零差的两种符号等可能。用动态规划枚举和的分布。"""
    a = np.asarray(counts)
    p.require(
        a.ndim == 1 and np.isfinite(a).all() and np.equal(a, np.rint(a)).all(),
        "需提供整数场景差",
    )
    a = a.astype(int)
    possible = {0: 1}
    threshold = abs(int(sum(a)))
    for delta in np.abs(a[a != 0]).tolist():
        after = {}
        for value, n in possible.items():
            for new in [value - delta, value + delta]:
                after[new] = after.get(new, 0) + n
        possible = after
    numerator = sum(weight for k, weight in possible.items() if abs(k) >= threshold)
    denominator = 2 ** int(np.count_nonzero(a))
    p.require(sum(possible.values()) == denominator, "符号置换计数丢失")
    return dict(
        p=numerator / denominator,
        enumerated=denominator,
        extreme=numerator,
        informative=int(np.count_nonzero(a)),
    )


def holm(values):
    values = np.asarray(values, dtype=float)
    p.require(values.ndim == 1 and ((0 <= values) & (values <= 1)).all(), "非法 p 值")
    idx = np.argsort(values, kind="stable")
    out = np.empty_like(values)
    out[idx] = np.minimum(
        1.0, np.maximum.accumulate(values[idx] * np.arange(len(values), 0, -1))
    )
    return out.tolist()


def subsets():
    return {
        m: np.flatnonzero([p.plan(s)["move"] == m for s in p.SCENES]) for m in p.MOVES
    }


def resamples(replicates=N_BOOT):
    """同一个场景权重同时作用于所有模型、条件和种子。每层有放回抽回 16 个。"""
    rng = np.random.default_rng(BOOT_SEED)
    sample = np.zeros((replicates, len(p.SCENES)), dtype=np.int16)
    for ix in subsets().values():
        sample[:, ix] = rng.multinomial(
            len(ix), np.full(len(ix), 1 / len(ix)), size=replicates
        )
    return sample


def interval(samples):
    a = np.asarray(samples)
    p.require(np.isfinite(a).all(), "自助抽样异常")
    return np.quantile(a, [0.025, 0.975]).tolist()


def relative_pair(a, b):
    return {
        "first_only": int((a & ~b).sum()),
        "other_only": int((b & ~a).sum()),
        "both": int((a & b).sum()),
        "neither": int((~a & ~b).sum()),
    }


def result_table(rows, flag):
    lookup = {r["key"]: r for r in rows}
    p.require(
        len(lookup)
        == len(rows)
        == len(p.SCENES) * len(p.SEEDS) * len(p.CONDITIONS) * len(p.ARMS),
        "主比较需要全部 1440 条不同记录",
    )
    return np.asarray(
        [
            [
                [
                    [lookup[p.key(arm, s, t, seed)][flag] for seed in p.SEEDS]
                    for t in p.CONDITIONS
                ]
                for s in p.SCENES
            ]
            for arm in p.ARMS
        ],
        dtype=bool,
    )


def counts(a):
    return {"n": int(a.size), "k": int(a.sum()), "rate": float(a.mean())}


def describe(a, sample):
    """a 按 48 个背景、2 个条件、5 个噪声种子排列。"""
    p.require(a.shape == (48, 2, 5), "单模型格子数不全")
    scene = a.sum(axis=(1, 2))
    native, far = a[:, 0, :], a[:, 1, :]
    score = sample @ scene
    same = a.sum(-1)
    leave_seed = (a.sum() - a.sum(axis=(0, 1))) / (a.size - a.shape[0] * a.shape[1])
    leave_scene = (a.sum() - scene) / (a.size - a.shape[1] * a.shape[2])
    diff = far.sum(-1) - native.sum(-1)
    return dict(
        **counts(a),
        ci=interval(score / a.size),
        scene=scene.tolist(),
        seed=a.sum(axis=(0, 1)).tolist(),
        all_seed=int((same == 5).sum()),
        no_seed=int((same == 0).sum()),
        mixed=int(((same > 0) & (same < 5)).sum()),
        histogram=np.bincount(same.ravel(), minlength=6).tolist(),
        variation_pair=float((same * (5 - same)).sum() / (10 * len(same.ravel()))),
        leave_seed=leave_seed.tolist(),
        leave_scene=[float(leave_scene.min()), float(leave_scene.max())],
        native={
            **counts(native),
            "ci": interval((sample @ native.sum(-1)) / native.size),
            "seed": native.sum(0).tolist(),
        },
        far={
            **counts(far),
            "ci": interval((sample @ far.sum(-1)) / far.size),
            "seed": far.sum(0).tolist(),
        },
        shift={
            "delta": float(diff.sum() / native.size),
            "ci": interval((sample @ diff) / native.size),
            **relative_pair(native, far),
        },
        by_move={
            name: dict(
                native=counts(native[ix]),
                far=counts(far[ix]),
                delta=float(far[ix].mean() - native[ix].mean()),
                ci=interval((sample[:, ix] @ diff[ix]) / far[ix].size),
                **relative_pair(native[ix], far[ix]),
            )
            for name, ix in subsets().items()
        },
    )


def analyze(rows, replicates=N_BOOT):
    primary = result_table(rows, "released")
    sample = resamples(replicates).astype(np.int64)
    records = {}
    for k, arm in enumerate(p.ARMS):
        model = [r for r in rows if r["model"] == arm]
        stages = {
            category: sum(r["outcome"] == category for r in model)
            for category in ["low", "partial", "transport", "unreleased", "placed"]
        }
        p.require(
            sum(stages.values()) == 480 and stages["placed"] == int(primary[k].sum()),
            "分阶段计数不符",
        )
        d = describe(primary[k], sample)
        d.update(stages=stages)
        for field in FIELDS:
            if field == "released":
                continue
            flag = result_table(rows, field)[k]
            d[field] = {
                "all": counts(flag),
                "native": counts(flag[:, 0, :]),
                "far": counts(flag[:, 1, :]),
            }
        records[arm] = d
    pairs = []
    sums = primary.sum(axis=(2, 3))
    boot = sample @ sums.T
    for left, right in PAIRS:
        a, b = primary[left], primary[right]
        delta = sums[left] - sums[right]
        signed = exact_swap(delta)
        pairs.append(
            dict(
                a=p.ARMS[left],
                b=p.ARMS[right],
                delta=float(delta.sum() / a.size),
                ci=interval((boot[:, left] - boot[:, right]) / a.size),
                **signed,
                **relative_pair(a, b),
                wins=int((delta > 0).sum()),
                losses=int((delta < 0).sum()),
                ties=int((delta == 0).sum()),
                native=float(a[:, 0].mean() - b[:, 0].mean()),
                far=float(a[:, 1].mean() - b[:, 1].mean()),
                seed=(a.sum(axis=(0, 1)) - b.sum(axis=(0, 1))).tolist(),
            )
        )
    for row, adjusted in zip(pairs, holm([pair["p"] for pair in pairs]), strict=True):
        row["holm"] = adjusted
    order = sorted(p.ARMS, key=lambda a: -records[a]["k"])
    leaders = [a for a in order if records[a]["k"] == records[order[0]]["k"]]
    top = boot == boot.max(axis=1, keepdims=True)
    exclusive = (top & (top.sum(axis=1, keepdims=True) == 1)).sum(0).tolist()
    victors = [r["a"] if r["delta"] > 0 else r["b"] for r in pairs if r["holm"] < 0.05]
    return dict(
        n=len(rows),
        arms=records,
        pairs=pairs,
        order=order,
        leaders=leaders,
        decisive=len(leaders) == 1 and victors.count(leaders[0]) == 2,
        resampling=dict(
            seed=BOOT_SEED,
            repetitions=replicates,
            exclusive=exclusive,
            tied=int((top.sum(1) > 1).sum()),
        ),
        scenes=len(p.SCENES),
        seeds=list(p.SEEDS),
    )
