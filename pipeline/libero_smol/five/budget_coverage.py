"""核对 E 组抽样计划，区分作为观测的起点与作为标签的动作。"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def extract(root, data):
    records = json.loads((root/"manifest.json").read_text())
    mask = np.zeros((len(records), max(m["steps"] for m in records)), dtype=bool)
    for i, m in enumerate(records):
        path = data/f"{i:04d}"/"data.npz"
        assert m["group"] == "E" and i == m["index"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != m["hash"]:
            raise ValueError(f"动作包摘要不符 {i}")
        with np.load(path, allow_pickle=False) as episode:
            mask[i, :m["steps"]] = episode["valid"]
        assert mask[i].sum() == m["valid"]
    np.savez_compressed(root/"valid.npz", mask=mask)


def coverage(mask, plan, steps, chunk=32):
    # 起点是观测帧。标签还包括该样本中直到尾端或首次无效位置之前的动作。
    counts = np.zeros(mask.shape, dtype=np.int32)
    starts = np.zeros_like(mask)
    result = {}
    previous = 0
    for end in steps:
        assert previous < end <= len(plan)
        for start in range(previous, end, 500):
            ep, t = plan[start:min(start+500, end)].reshape(-1, 2).T
            assert np.all(ep >= 0) and np.all(t >= 0) and np.all(mask[ep, t])
            starts[ep, t] = True
            active = np.ones(len(ep), dtype=bool)
            for delta in range(chunk):
                pos = t + delta
                active &= pos < mask.shape[1]
                active[active] = mask[ep[active], pos[active]]
                np.add.at(counts, (ep[active], pos[active]), 1)
        assert np.all(counts[starts] > 0) and not np.any(counts[~mask])
        result[end] = dict(draws=int(end*plan.shape[1]), observations=int(starts.sum()),
                           targets=int((counts > 0).sum()), exposures=int(counts.sum()),
                           valid=int(mask.sum()))
        previous = end
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--data", type=Path, default=Path("set/E"))
    args = cli.parse_args()
    extract(args.root, args.data)
    with np.load(args.root/"sampling.npz") as d, np.load(args.root/"valid.npz") as valid:
        plan, mask = d["plan"], valid["mask"]
    print(json.dumps(coverage(mask, plan, (1200, 5000, 10000, 20000)), indent=2))
