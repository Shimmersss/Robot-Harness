"""固定种子和成对摆位，在主实验之外检验两个模型的推理采样波动。"""
import argparse
import json
from pathlib import Path

from .audit import audit_service, check, read, records, replay_check, summary
from .protocol import CHECKPOINTS, repeat_plan, sample_plan


def design(root, model12):
    if model12 is None:
        return root/"repeat", repeat_plan()
    # 第四轮的计划及原始目录保留。看到部分结果后新增的第二轮对照独立锁定。
    return root/{"r4": "samples12", "r2": "baseline12"}[model12], sample_plan(model12)


def prepare(root, model12=None):
    output, expected = design(root, model12)
    output.mkdir(exist_ok=True)
    plan = output / "plan.json"
    if plan.exists():
        check(read(plan) == expected, "不允许事后更改补测计划")
    else:
        check(not list(output.glob("*/score/*")), "已开始补测，不能追加计划")
        with plan.open("x") as f:
            json.dump(expected, f, ensure_ascii=False, indent=2)
    return plan


def align(primary, trials, final, model12=None):
    """仅比较初始输入。不同种子从第一条预测开始就允许不同。"""
    expected = {(r["layout"], r["index"]): (r["initial_hash"], r["start"]) for r, _ in primary
                if r["mode"] == "h32"}
    plan = sample_plan(model12) if model12 else repeat_plan()
    models = [model12] if model12 else CHECKPOINTS
    planned = {(m, layout, mode, i) for m in models for layout in plan["layouts"]
               for mode in plan["modes"] for i in plan["indices"]}
    actual = set()
    for row, _ in trials:
        loc = row["layout"], row["index"]
        check(expected.get(loc) == (row["initial_hash"], row["start"]), "跨种子的摆位或起始观测不一致")
        actual.add((row["model"], row["layout"], row["mode"], row["index"]))
    check(len(trials) == len(actual) and actual <= planned, "补测设计以外的试次或重复记分")
    if final:
        check(planned == actual, "补测缺少试次")


def dataset(root, primary, *, final=False, video=True, model12=None):
    folder, plan = design(root, model12)
    if not final and not folder.exists():
        return
    check(read(folder / "plan.json") == plan, "事先固定的补测条件不符")
    for seed in plan["seeds"]:
        sub = folder / str(seed)
        trials = records(sub, video, seed, plan["samples"])
        align(primary, trials, final, model12)
        if final:
            for m in ([model12] if model12 else CHECKPOINTS):
                print(seed, "逐次对应", audit_service(sub, m, trials, branches=False, seed=seed,
                                                      samples=plan["samples"]))
        yield seed, sub, trials


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    which = cli.add_mutually_exclusive_group()
    which.add_argument("--samples12", dest="model12", action="store_const", const="r4", help="检查第四轮 12 组采样的独立补测")
    which.add_argument("--baseline12", dest="model12", action="store_const", const="r2", help="检查第二轮 12 组采样的配对对照")
    options = cli.add_mutually_exclusive_group()
    options.add_argument("--prepare", action="store_true")
    options.add_argument("--final", action="store_true")
    args = cli.parse_args()
    if args.prepare:
        print(prepare(args.root, args.model12))
        return
    from .report import physical

    primary = records(args.root, video=False)
    for seed, sub, rows in dataset(args.root, primary, final=args.final, model12=args.model12):
        print("推理种子", seed, len(rows), "个补测回合")
        for key, stats in summary(rows).items():
            print(*key, dict(stats))
        if args.final:
            check(all(replay_check(sub, r, tr) is not None for r, tr in rows), "补测缺少逐步重放")
            check(all(physical(sub, r, tr) for r, tr in rows if r["success"]), "补测缺少接触复盘")


if __name__ == "__main__":
    main()
