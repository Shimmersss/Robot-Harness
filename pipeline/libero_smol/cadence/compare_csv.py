"""只用 Python 标准库，从 trials.csv 复算 28 个摆位、3 个种子下的配对结果。"""
import argparse
import csv
from pathlib import Path


CRITERIA = {
    "hit": "首次入篮",
    "stable": "立即保持后持续入篮",
    "hold": "立即保持后放开且接触篮子",
    "carry": "用完当前计划再保持后放开且接触篮子",
}
CONTRASTS = [
    ("第二轮，32 步 → 4 步", ("r2", "h32", 4), ("r2", "h4", 4)),
    ("第四轮，32 步 → 4 步", ("r4", "h32", 4), ("r4", "h4", 4)),
    ("第二轮，4 组 → 12 组", ("r2", "h4", 4), ("r2", "h4", 12)),
    ("第四轮，4 组 → 12 组", ("r4", "h4", 4), ("r4", "h4", 12)),
    ("4 组，第二轮 → 第四轮", ("r2", "h4", 4), ("r4", "h4", 4)),
    ("12 组，第二轮 → 第四轮", ("r2", "h4", 12), ("r4", "h4", 12)),
]


def read_trials(file, criterion):
    # 每个条件下的同一摆位、同一种子只能出现一次。原摆位参与过选周期，另算。
    groups = {}
    for row in csv.DictReader(file):
        if row["摆位"] == "original" or row["计划"] == "once":
            continue
        condition = row["轮次"], row["计划"], int(row["每次采样组数"])
        point = int(row["推理种子"]), row["摆位"], int(row["初态"])
        group = groups.setdefault(condition, {})
        value = row[CRITERIA[criterion]]
        if point in group or value not in ("0", "1"):
            raise ValueError(f"{condition} {point} 重复或没有完成计分")
        group[point] = int(value)
    return groups


def paired(left, right, seeds):
    points = {(s, layout, i) for s in seeds for layout in ("new1", "new2") for i in range(36, 50)}
    if not points <= left.keys() or not points <= right.keys():
        raise ValueError("缺少配对回合，请检查导出的完整数据或指定已测完的种子")
    # 以同一起点为单位做减法。+1 表示从失败变为成功，-1 表示原来成功现在失败。
    changes = [right[k] - left[k] for k in points]
    return (len(points), sum(left[k] for k in points), sum(right[k] for k in points),
            changes.count(1), changes.count(-1))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("csv", type=Path)
    cli.add_argument("--criterion", choices=CRITERIA, default="hit")
    cli.add_argument("--seed", choices=[42, 31415, 27182], type=int)
    args = cli.parse_args()
    seeds = [args.seed] if args.seed else [42, 31415, 27182]
    with args.csv.open(encoding="utf-8-sig", newline="") as f:
        groups = read_trials(f, args.criterion)
    print(CRITERIA[args.criterion], "　", len(seeds), "组推理种子，沿用相同的 28 个摆位")
    for label, a, b in CONTRASTS:
        if ("r2", "h4", 12) in (a, b) and ("r2", "h4", 12) not in groups:
            print(f"{label}　第二轮未测 12 组，无法比较")
            continue
        n, old, new, gain, loss = paired(groups.get(a, {}), groups.get(b, {}), seeds)
        print(f"{label}　{old}/{n} → {new}/{n}　新增 {gain}，失去 {loss}，变化 {(new-old)/n*100:+.1f} 个百分点")


if __name__ == "__main__":
    main()
