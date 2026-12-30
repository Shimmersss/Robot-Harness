"""同一套权重、两次相同摆位。分离执行器扰动和下一次策略更新的时刻。"""

import csv

import numpy as np

if __package__:
    from . import audit
else:
    import audit


def contrast(a, b):
    """第 103 步后改变指令执行量，第 128 步后才重新观察。"""
    left, right = a["positions"], b["positions"]
    length = min(len(left), len(right))
    audit.require(length > 128, "缺少干预后的第一次决策")
    for field, count in (
        ("positions", 103),
        ("mjstate", 104),  # 第 0 帧是第一次动作前的状态
        ("applied", 103),
        ("actions", 128),
        ("means", 4),
    ):
        audit.require(
            np.array_equal(a[field][:count], b[field][:count]),
            "干预前状态或同一批预定动作不一致 " + field,
        )
    expected = a["applied"][:128].copy()
    expected[103:118, 1] *= 0.55
    audit.require(np.array_equal(expected, b["applied"][:128]), "干预执行量不符")

    def gap(t, start):
        section = slice(start, start + 3)
        return float(
            np.linalg.norm(left[t - 1, section] - right[t - 1, section]) * 1000
        )

    return dict(
        effector_128_mm=gap(128, 0),
        object_128_mm=gap(128, 8),
        object_160_mm=gap(160, 8) if length >= 160 else None,
        next_block_mae=float(
            np.abs(a["means"][4].astype(float) - b["means"][4].astype(float)).mean()
        ),
    )


def collect(root, final=False):
    rows = []
    for name in audit.NAMES:
        stage = "test_" + name
        if not (root / "saved" / (stage + ".ok")).exists():
            continue
        folder = root / "results" / stage
        for index in audit.CONDITIONS["lag"]:
            paths = [folder / k / f"{index:03d}.npz" for k in ("shift", "lag")]
            x, y = (audit.read(f.with_suffix(".json")) for f in paths)
            audit.require(x["initial_hash"] == y["initial_hash"], "平移初态不同")
            with np.load(paths[0]) as a, np.load(paths[1]) as b:
                row = contrast(a, b)
            rows.append(
                dict(
                    model=name,
                    initial=index,
                    **row,
                    normal_steps=x["steps"],
                    reduced_steps=y["steps"],
                    normal_released=int(x["released"]),
                    reduced_released=int(y["released"]),
                )
            )
    if final:
        audit.require(len(rows) == len(audit.NAMES) * 8, "成对干预记录不全")
        with (root / "interventions.csv").open("w", newline="") as f:
            out = csv.DictWriter(f, fieldnames=list(rows[0]))
            out.writeheader()
            out.writerows(rows)
    return rows


def summary(rows):
    if not rows:
        return None
    diff = [r["reduced_released"] - r["normal_released"] for r in rows]
    return {
        "n": len(rows),
        "gained": diff.count(1),
        "lost": diff.count(-1),
        "moved": sum(r["object_128_mm"] >= 10 for r in rows),
        "median": float(np.median([r["effector_128_mm"] for r in rows])),
        "changed": sum(r["next_block_mae"] > 0 for r in rows),
    }
