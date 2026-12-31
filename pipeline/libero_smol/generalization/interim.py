"""生成未完结的三方配对快照。正式终评仍用 compare.analyze 的全量检查。"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from pathlib import Path

import numpy as np

if __package__:
    from . import compare as c, protocol as p
else:
    import compare as c
    import protocol as p


def read_csv(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        for field in ["scene", "seed", "frames", "steps", "video_bytes"]:
            row[field] = int(row[field])
        for field in (*c.FIELDS, "floor"):
            p.require(row[field] in ("0", "1"), field + " 字段非法")
            row[field] = bool(int(row[field]))
    return rows


def prefix(rows):
    """只接受完整的连续封存包。按场景取三方交集，避免把未执行的回合填为失败。"""
    groups = list(p.pack_order())
    pack = len(list(p.group_keys(groups[0])))
    n, left = divmod(len(rows), pack)
    p.require(
        not left and len(p.ARMS) <= n < len(groups), "阶段表须至少配齐一轮且尚未终评"
    )
    lookup = {x["key"]: x for x in rows}
    expected = {p.key(*t) for g in groups[:n] for t in p.group_keys(g)}
    p.require(
        len(lookup) == len(rows) and set(lookup) == expected, "存在重复回合或缺包"
    )
    starts = {}
    scenes = {m: set() for m in p.ARMS}
    for x in rows:
        arm, s, t, seed = (x[k] for k in ("model", "scene", "test", "seed"))
        p.require(
            x["key"] == p.key(arm, s, t, seed) and x["move"] == p.plan(s)["move"],
            "回合编号与实验方案不符",
        )
        p.require(
            x["init_hash"] == starts.setdefault((s, t), x["init_hash"]), "初始画面失配"
        )
        p.require(
            isinstance(x["released"], bool)
            and (x["outcome"] == "placed") == x["released"]
            and (not x["released"] or x["success"] and x["stable"]),
            "放手与命中条件不一致",
        )
        scenes[arm].add(s)
    p.require(len(set(starts.values())) == len(starts), "初始画面重复")
    return groups[:n], sorted(set.intersection(*scenes.values())), lookup


def paired(rows, replicates=c.N_BOOT):
    groups, scenes, index = prefix(rows)
    selected = [x for x in rows if x["scene"] in scenes]
    strata = {
        v: np.array([i for i, s in enumerate(scenes) if p.plan(s)["move"] == v])
        for v in p.MOVES
    }
    rng = np.random.default_rng(c.BOOT_SEED)
    weights = np.zeros((replicates, len(scenes)), dtype=np.int64)
    for ix in strata.values():
        weights[:, ix] = rng.multinomial(
            len(ix), np.full(len(ix), 1 / len(ix)), size=replicates
        )
    by_arm = {}
    values = []
    for arm in p.ARMS:
        raw = [x for x in rows if x["model"] == arm]
        subset = [x for x in selected if x["model"] == arm]
        a = np.array(
            [
                [
                    [index[p.key(arm, s, t, seed)]["released"] for seed in p.SEEDS]
                    for t in p.CONDITIONS
                ]
                for s in scenes
            ],
            dtype=bool,
        )
        values.append(a)
        same = a.sum(-1)
        details = {}
        for j, cond in enumerate(p.CONDITIONS):
            current = [x for x in subset if x["test"] == cond]
            details[cond] = {
                **c.counts(a[:, j]),
                "ci": c.interval((weights @ a[:, j].sum(-1)) / a[:, j].size),
                "seed": a[:, j].sum(0).tolist(),
                "stages": dict(Counter(x["outcome"] for x in current)),
                "flags": {k: sum(x[k] for x in current) for k in (*c.FIELDS, "floor")},
                "by_move": {
                    m: {
                        **c.counts(a[ix, j]),
                        **{
                            k: sum(x[k] for x in current if x["move"] == m)
                            for k in ("touch", "lift", "high")
                        },
                    }
                    for m, ix in strata.items()
                },
            }
        d = a[:, 1].sum(-1) - a[:, 0].sum(-1)
        by_arm[arm] = dict(
            **c.counts(a),
            **details,
            ci=c.interval((weights @ a.sum((1, 2))) / a.size),
            gap=float(d.sum() / a[:, 1].size),
            gap_ci=c.interval((weights @ d) / a[:, 1].size),
            all_rows=c.counts(np.array([x["released"] for x in raw])),
            all_seed=int((same == 5).sum()),
            no_seed=int((same == 0).sum()),
            mixed=int(((same > 0) & (same < 5)).sum()),
            seed=a.sum((0, 1)).tolist(),
            scene=a.sum((1, 2)).tolist(),
        )
    pairs = []
    for i, j in c.PAIRS:
        a, b = values[i], values[j]
        d = a.sum((1, 2)) - b.sum((1, 2))
        # 按摆位拆开的差值仅用于诊断，三项主比较仍按两种条件等权统计。
        by_condition = {}
        for k, cond in enumerate(p.CONDITIONS):
            left, right = a[:, k], b[:, k]
            diff = left.sum(-1) - right.sum(-1)
            by_condition[cond] = dict(
                **c.relative_pair(left, right),
                delta=float(diff.sum() / left.size),
                ci=c.interval((weights @ diff) / left.size),
            )
        pairs.append(
            dict(
                a=p.ARMS[i],
                b=p.ARMS[j],
                **c.relative_pair(a, b),
                **c.exact_swap(d),
                delta=float(d.sum() / a.size),
                ci=c.interval((weights @ d) / a.size),
                by_condition=by_condition,
                wins=int((d > 0).sum()),
                ties=int((d == 0).sum()),
                losses=int((d < 0).sum()),
                seed=(a.sum((0, 1)) - b.sum((0, 1))).tolist(),
            )
        )
    for pair, q in zip(pairs, c.holm([x["p"] for x in pairs]), strict=True):
        pair["holm"] = q
    return dict(
        interim=True,
        saved=len(rows),
        target=sum(1 for g in p.pack_order() for _ in p.group_keys(g)),
        next_group=list(p.pack_order())[len(groups)],
        paired=len(selected),
        unmatched=len(rows) - len(selected),
        matched_scenes=scenes,
        by_move={name: len(ix) for name, ix in strata.items()},
        arms=by_arm,
        pairs=pairs,
        agreement=np.bincount(
            np.sum(values, axis=0).ravel(), minlength=len(p.ARMS) + 1
        ).tolist(),
        resampling={"seed": c.BOOT_SEED, "repetitions": replicates},
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("checkpoint", type=Path)
    root = ap.parse_args().checkpoint
    csv_file = root / "episodes.csv"
    snap = paired(read_csv(csv_file))
    snap["sha256"] = {
        item: p.digest(root / item)
        for item in ("episodes.csv", "scores.csv", "progress.jsonl", "audit.json")
    }
    p.require(p.read(root / "audit.json")["trials"] == snap["saved"], "审计回合数不符")
    p.write(root / "interim.json", snap)
