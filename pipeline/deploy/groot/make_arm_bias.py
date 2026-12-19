#!/usr/bin/env python3
"""从训练示范统计手臂“动作−状态”的固定偏差，生成部署端扣除用的 JSON。只读数据集，不连机器人。

遥操数据里手臂指令与实测之间有稳态差（2026-12-14 D01 漂移分析：左肩 L1 约 -0.05 rad）。
模型学到“当前实测 + 偏差”，真机上每次重新推理都会在新实测上再加一次，累积成单向漂移。
这里只用近静止帧（相邻帧各关节变化都小于 --still-rad），按关节取中位数，避免把正常运动算进去。
绝对值小于 --min-abs 的关节不校正（置 0）：D01 中这些关节的偏移与训练统计对不上，扣除反而更偏。

    python -m pipeline.deploy.groot.make_arm_bias \\
        --dataset datasets/kuavo-20261207-put-the-foam-block-in-the-box-left-v3-groot-v21 \\
        --dataset datasets/kuavo-20261207-put-the-foam-block-in-the-box-right-v3-groot-v21 \\
        --exclude B2 --exclude C5 --min-abs 0.03 --out pipeline/deploy/groot/profiles/foam-box-20261207-arm-bias.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

ARM_COLS = list(range(0, 7)) + list(range(13, 20))   # 26 维中的 [左臂 7, 右臂 7]


def load_episodes(dataset: Path, exclude: set):
    import pyarrow.parquet as pq

    src = json.loads((dataset / "meta/kuavo_source.json").read_text(encoding="utf-8"))
    for e in src["episodes"]:
        if e["clip_id"] in exclude:
            continue
        (path,) = dataset.glob("data/*/episode_%06d.parquet" % e["episode_index"])
        t = pq.read_table(path, columns=["observation.state", "action"])
        state = np.asarray(t["observation.state"].to_pylist(), dtype=np.float64)[:, ARM_COLS]
        action = np.asarray(t["action"].to_pylist(), dtype=np.float64)[:, ARM_COLS]
        yield e["clip_id"], path, state, action


def still_mask(state: np.ndarray, still_rad: float) -> np.ndarray:
    """相邻帧各关节变化都小于 still_rad 的帧。最后一帧与前一帧比较。"""
    if len(state) < 2:
        return np.zeros(len(state), dtype=bool)
    d = np.abs(np.diff(state, axis=0)).max(axis=1)
    return np.concatenate([d, d[-1:]]) < still_rad


def arm_bias(episodes, still_rad: float):
    diffs, still, clips, files = [], [], [], []
    for clip, path, s, a in episodes:
        diffs.append(a - s)
        still.append(still_mask(s, still_rad))
        clips.append(clip)
        files.append((path, hashlib.sha256(Path(path).read_bytes()).hexdigest()))
    if not diffs:
        raise ValueError("没有可用示范")
    d = np.concatenate(diffs)
    m = np.concatenate(still)
    if m.sum() < 100:
        raise ValueError("近静止帧太少：%d" % m.sum())
    return {
        "bias": np.median(d[m], axis=0),
        "all_median": np.median(d, axis=0),
        "still_frames": int(m.sum()),
        "frames": int(len(d)),
        "clips": clips,
        "files": files,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", action="append", required=True, type=Path)
    ap.add_argument("--exclude", action="append", default=[], help="留出示范的 clip_id，不参与统计")
    ap.add_argument("--still-rad", type=float, default=0.003)
    ap.add_argument("--min-abs", type=float, default=0.03, help="小于此绝对值的关节偏差置 0，不校正")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    if args.out.exists():
        ap.error("%s 已存在，不覆盖" % args.out)
    eps = [ep for ds in args.dataset for ep in load_episodes(ds, set(args.exclude))]
    r = arm_bias(eps, args.still_rad)
    applied = np.where(np.abs(r["bias"]) >= args.min_abs, r["bias"], 0.0)
    out = {
        "arm_bias_rad": [round(float(v), 4) for v in applied],
        "still_median_all_joints_rad": [round(float(v), 4) for v in r["bias"]],
        "min_abs": args.min_abs,
        "order": "[左臂 7, 右臂 7]，与 /groot/cmd/arm 相同",
        "meaning": "训练示范近静止帧中 动作−状态 的逐关节中位数；部署时从预测手臂动作中减去",
        "all_frames_median_rad": [round(float(v), 4) for v in r["all_median"]],
        "still_rad": args.still_rad,
        "still_frames": r["still_frames"],
        "frames": r["frames"],
        "clips": r["clips"],
        "excluded": sorted(args.exclude),
        "sources": [{"path": str(p), "sha256": h} for p, h in r["files"]],
    }
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("arm_bias_rad", "still_frames", "frames", "clips")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
