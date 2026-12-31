"""按背景对齐 LIBERO 单任务记录，复算论文表格。无须访问训练机或加载模型。"""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics

import numpy as np


METRICS = ("hit", "stable", "hold", "carry")
FLAGS = ("首次入篮", "保持后持续入篮", "立即保持后放开并接触篮子", "继续后放开并接触篮子")
SEEDS = (42, 31415, 27182)
BG = tuple(range(36, 50))
CELLS = ("R2/32/4", "R2/4/4", "R4/32/4", "R4/4/4", "R4/4/12")
PAIRS = ((0, 1), (2, 3), (1, 3), (3, 4), (2, 4))
NEAR = ("邻近 A", "邻近 B")


def check(ok, note):
    if not ok:
        raise ValueError(note)


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def read_table(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def trace(p):
    if (p / "trace.json").is_file():
        return read(p / "trace.json")
    with gzip.open(p / "trace.json.gz", "rt") as f:
        return json.load(f)


def cluster(values, per=6):
    """经验整簇自助法。整数卷积计算有放回等概率重抽的分布，无蒙特卡洛误差。"""
    n = len(values)
    check(n >= 2 and all(abs(v) <= per for v in values), "背景差值越界")
    freq = Counter(values)
    dist = {0: 1}
    for _ in range(n):
        updated = defaultdict(int)
        for old, ways in dist.items():
            for v, mult in freq.items():
                updated[old + v] += ways * mult
        dist = updated
    total = n ** n
    check(sum(dist.values()) == total, "整簇重抽总数错误")
    check(sum(v * w for v, w in dist.items()) == sum(values)*total, "整簇重抽均值有偏")

    def pick(numerator):
        run = 0
        for v in sorted(dist):
            run += dist[v]
            if 40 * run >= numerator * total:
                return 100 * v / (n * per)
        raise ValueError("未找到分位点")

    leave = [100 * (sum(values)-v) / ((n-1)*per) for v in values]
    return dict(estimate=100*sum(values)/(n*per), interval=[pick(1), pick(39)],
                leave=[min(leave), max(leave)], by_bg=values,
                signs=[sum(v > 0 for v in values), values.count(0), sum(v < 0 for v in values)])


def rate(rows, key):
    by_bg = [sum(r[key] for r in rows if r["bg"] == i) for i in BG]
    positions = [sum(r[key] for r in rows if (r["bg"], r["layout"]) == (i, layout))
                 for layout in NEAR for i in BG]
    return dict(**cluster(by_bg), total=sum(by_bg), by_pos=positions,
                seed=[sum(r[key] for r in rows if r["seed"] == s) for s in SEEDS],
                repeats=[positions.count(n) for n in range(4)])


def differences(xs, ys):
    check(len(xs) == len(ys), "对数不同")
    diff = [b-a for a, b in zip(xs, ys, strict=True)]
    return dict(before=sum(xs), after=sum(ys), gained=diff.count(1), lost=diff.count(-1),
                common=sum(a*b for a, b in zip(xs, ys, strict=True)),
                neither=sum(a == b == 0 for a, b in zip(xs, ys, strict=True)))


def pair(a, b, key):
    check([r["id"] for r in a] == [r["id"] for r in b], "起点不配对")
    change = differences([r[key] for r in a], [r[key] for r in b])
    delta = [r2[key] - r1[key] for r1, r2 in zip(a, b, strict=True)]
    totals = [sum(delta[j:j+6]) for j in range(0, 84, 6)]
    seeds = [sum(d for d, r in zip(delta, a, strict=True) if r["seed"] == s) for s in SEEDS]
    return dict(**change, **cluster(totals), seeds=seeds)


def timing(rows):
    times = [t for r in rows for t in r["times"]]
    dense = [t for t in times if 96 <= t[0] < 160]
    def stats(items):
        result = dict(n=len(items), over=sum(t[2] > .20 for t in items))
        for name, axis in (("inference", 1), ("roundtrip", 2)):
            x = sorted(t[axis] * 1000 for t in items)
            result[name] = [statistics.median(x), x[math.ceil(.95 * len(x))-1]]
        return result
    return dict(all=stats(times), transfer=stats(dense), decisions=sum(r["obs"] for r in rows),
                blocks=sum(r["obs"]*r["samples"] for r in rows))


def group(rows):
    d = {k: rate(rows, k) for k in (*METRICS, "early", "lift")}
    d["time"] = timing(rows)
    d["stages"] = [sum(not r["lift"] and not r["hit"] for r in rows),
                   sum(r["lift"] and not r["hit"] for r in rows),
                   sum(r["hit"] and not r["hold"] for r in rows), sum(r["hold"] for r in rows)]
    d["early_hits"] = [sum(r["hit"] for r in rows if r["early"] == x) for x in (1, 0)]
    return d


def load_near(out, table, root):
    other = {x["录像相对路径"]: x for x in read_table(root/"trials.csv")}
    groups = defaultdict(list)
    starts = {}
    for row in table:
        if row["摆位集"] not in NEAR or row["计划"] not in ("h32", "h4"):
            continue
        movie = (out/row["录像"]).resolve()
        aux = other[movie.relative_to(root.resolve()).as_posix()]
        folder = movie.parent
        record = read(folder/"result.json")
        path = trace(folder)
        flags = {k: int(row[label]) for k, label in zip(METRICS, FLAGS, strict=True)}
        bg, layout, seed = int(row["编号"]), row["摆位集"], int(row["推理种子"])
        mode = row["计划"]
        samples = int(row["采样组数"])
        cell = f"{row['模型']}/{mode[1:]}/{samples}"
        ident = (bg, layout, seed)
        check(bg in BG and seed in SEEDS and cell in CELLS, "意外的实验条件")
        check((record["index"], record["layout"], record["seed"]) == (bg, aux["摆位"], seed)
              and int(aux["初态"]) == bg and (layout == NEAR[0]) == (record["layout"] == "new1"), "起点标识不一致")
        check((record["model"].upper(), record["mode"], record["samples"]) == (row["模型"], mode, samples),
              "推理设置不匹配")
        check(starts.setdefault((bg, layout), record["initial_hash"]) == record["initial_hash"], "初态不一致")
        check(len(path["steps"]) == int(row["动作数"]) == record["steps"] and len(path["steps"]) >= 100,
              "轨迹长度不符")
        check(path["steps"][-1]["success"] == record["success"] == flags["hit"]
              and not any(t["success"] for t in path["steps"][:-1]), "首次入篮标记不一致")
        check(flags["hold"] <= flags["stable"] <= flags["hit"] and flags["carry"] <= flags["hit"], "计分矛盾")
        home = folder.parents[4]
        rel = folder.relative_to(home/"score")
        replay = read(home/"replay"/rel.with_suffix(".json"))
        digest = sha256((folder/"trace.json.gz").read_bytes()).hexdigest()
        check(replay["trace"] == digest and replay["inputs"] == [q["input_hash"] for q in path["requests"]]
              and len(replay["active"]) == record["steps"], "重放文件和轨迹不符")
        if flags["hit"]:
            contact = read(home/"contact"/rel/"check.json")
            check(contact["trace"] == digest, "接触记录来源有误")
            for key in ("hold", "carry"):
                states = contact[key]["states"][-10:]
                check(len(states) == 10, "接触记录缺失")
                released = all(s["hit"] and not s["gripper"] and s["basket"] for s in states)
                check(released == flags[key], "释放复验不符")
                if key == "hold":
                    check(all(s["hit"] for s in states) == flags["stable"], "保持计分不符")
        req = path["requests"]
        times = [(q["step"], q["inference_s"], q["roundtrip_s"]) for q in req if not q["memoized"]]
        check(len(req) == int(row["观察数"]) and len(times) == record["queries"], "请求条数不符")
        z0 = record["start"][0][2]
        heights = [step["object"][2] - z0 for step in path["steps"]]
        early = int(heights[99] > .1 and any(n.startswith("gripper0_") for n in replay["active"][99]))
        check(early == int(aux["第100步抬高超过10厘米且接触夹爪"]), "第 100 步抓取标记不符")
        lift = int(max(heights) > .1)
        check(lift == int(aux["曾抬高超过10厘米"]) and early <= lift, "抬升标记不符")
        nearest = min(math.dist(step["object"][:2], step["basket"][:2]) for step in path["steps"])
        groups[cell].append(dict(id=ident, bg=bg, layout=layout, seed=seed, obs=len(req), times=times,
                                  peak_cm=round(max(heights)*100, 3), closest_cm=round(nearest*100, 3),
                                  samples=samples, early=early, lift=lift, **flags))
    check(len(set(starts.values())) == 28, "实际初态数不符")
    cells = []
    for name in CELLS:
        rows = sorted(groups[name], key=lambda x:x["id"])
        check([r["id"] for r in rows] == [(i, p, s) for i in BG for p in NEAR for s in sorted(SEEDS)], "缺配对")
        cells.append(rows)
    for a, b in PAIRS[:2]:
        check(all(u["early"] == v["early"] for u, v in zip(cells[a], cells[b], strict=True)), "分支前状态组不同")
    return cells


def validation(dirs):
    baseline = None
    results = {}
    for name, (folder, step) in dirs.items():
        a = np.load(folder/f"eval-{step}.npz", allow_pickle=False)
        x, y = a["pred"], a["truth"]
        check(x.shape == y.shape == (64, 32, 7), "验证数组不完整")
        if baseline is None:
            baseline = a
        # fit.py 先抽取原始 32–35，再按长度为 4 的验证数组重新编号为 0–3。
        index = a["episode"] if name.startswith("R") else a["episode"] + 32
        check(np.array_equal(index, baseline["episode"]) and
              all(np.array_equal(a[k], baseline[k]) for k in ["start", "truth"]), "验证集不一致")
        mismatch = (x[:, :, 6] > 0) != (y[:, :, 6] > 0)
        switch = np.diff(y[:, :, 6] > 0, axis=1)
        events = [(int(i), int(j + 1)) for i, j in zip(*np.where(switch), strict=True)]
        check(len(events) == 24 and len({i for i, _ in events}) == 24, "切换窗口数不符")
        masks = []
        for half in [1, 2, 3, 4]:
            mask = np.zeros_like(mismatch, dtype=bool)
            for i, j in events:
                mask[i, max(0, j-half):j+half] = True
            masks.append([int(mask.sum()), int(mismatch[mask].sum())])
        side = []
        for sign in (True, False):
            subset = [(i, j) for i, j in events if (y[i, j, 6] > 0) == sign]
            side.append([int(sum(mismatch[i, j+d] for i, j in subset)) for d in range(-4, 4)])
        error = float(np.abs(x[:, :, :3] - y[:, :, :3]).mean())
        log = [json.loads(line) for line in (folder/"metrics.jsonl").read_text().splitlines() if line.strip()]
        logged = next(t for t in log if t["step"] == step and "validation" in t)
        check(abs(error-logged["validation"]["xyz_mae"]) < 1e-6 and
              abs(1-mismatch.mean()-logged["validation"]["grip_sign"]) < 1e-6, "验证日志与数组不一致")
        results[name] = dict(error=error, errors=int(mismatch.sum()), windows=masks, sides=side,
                             peak=logged["peak_mib"], elapsed=logged["elapsed_s"],
                             learning=[[t["step"], t["validation"]["xyz_mae"]] for t in log if "validation" in t])
    return results


def supervision(fourth, second):
    init, end = np.load(fourth/"eval-0.npz"), np.load(second/"eval-1200.npz")
    check(all(np.array_equal(init[key], end[key]) for key in init.files), "续训前预测不符")
    s, pre = read(fourth/"stats.json"), read(second/"stats.json")
    check(s["state"] == pre["state"] and s["action"] == pre["action"], "未继承归一化统计")
    plan = np.load(fourth/"sampling.npy", allow_pickle=False)
    check(plan.shape == (400, 12, 2), "训练起点数错误")
    excluded = {tuple(v) for v in s["invalid_actions"]}
    extra = {r["row"] for r in s["extra"]}
    dagger = {r["row"] for r in s["dagger"]}
    draws, targets = Counter(), Counter()
    for batch, chunk in enumerate(plan):
        for row, start in chunk.tolist():
            check(row in s["ids"]["train"] and (row, start) not in excluded, "无效窗口")
            label = "extra" if row in extra else "dagger" if row in dagger else "original"
            draws[label] += 1
            for i in range(start, min(start + 32, 188)):
                if (row, i) in excluded:
                    break
                targets[label] += 1
        if batch % 5 == 4:
            check(draws["dagger"] == (batch+1)*6//5, "接管抽样比例有误")
    check(sum(targets.values()) == 139779 and targets["dagger"] == 13713, "监督总量有误")
    return dict(draws=draws, targets=targets, valid=sum(t["valid_actions"] for t in s["dagger"]))


def aggregate(table, name, layout="原始"):
    values = [r for r in table if r["模型"] == name and r["摆位集"] == layout and r["实验"] != "观察周期及采样"]
    check(sorted(int(v["编号"]) for v in values) == list(range(36, 50 if layout == "原始" else 44)), "遗漏初态")
    values.sort(key=lambda v: int(v["编号"]))
    return dict(hit=[int(v["首次入篮"]) for v in values], stable=sum(int(v["保持后持续入篮"]) for v in values),
                raised=sum(float(v["峰值抬高厘米"]) > 10 for v in values))


def archive(table, runs, cad, five, budget):
    model = {f"R{i}": (d/"v1", 400 if i == 4 else 1200) for i, d in enumerate(runs, 1)}
    model.update({k: (five/k, 1200) for k in "BCDE"})
    model.update({k: (budget/"long", n) for k, n in zip("FGH", (5000, 10000, 20000), strict=True)})
    val = validation(model)
    hist = {name: aggregate(table, name) for name in ("R1", "R2", "R3", "R4")}
    for k, d in enumerate(runs[2:], 3):
        hit = hist[f"R{k}"]["hit"].copy()
        for episode in read(d/"matched/summary.json")["episodes"]:
            hit[episode["index"]-36] = int(episode["success"])
        hist[f"R{k}"]["matched"] = hit
    series = {k: [aggregate(table, k, g) for g in ("原始", "变化", "受阻")] for k in "ABCDEFGH"}
    coverage = {k: v["coverage"] for k, v in read(budget/"comparison.json").items()}
    check(read(budget/"long/replay.json") == dict(tensors=500, mismatches=0, max_prediction_error=0., identical=True),
          "E 组重放核对失败")
    trials = read(runs[2]/"dagger/summary.json")["trials"]
    causes = defaultdict(lambda: [0, 0])
    for r in trials:
        rec = causes[r["reason"]]
        rec[0] += 1
        rec[1] += int(r["success"])
    teacher = []
    for folder in ("no-feedback", "extra"):
        t = read(runs[1]/folder/"summary.json")["trials"]
        teacher.append([sum(r["success"] for r in t if r["empty_grasp"] == cond) for cond in (False, True)])
    plans = {k: read(cad/f"plan-{k}.json")["original"] for k in ("r2", "r4")}
    branches = []
    for name in ("r2", "r4"):
        for i in (37, 46):
            p = cad/"historic"/name/f"ep_{i:03d}"
            branches.append([name.upper(), i, hist[name.upper()]["hit"][i-36],
                             *(int(read(p/sub/"result.json")["success"]) for sub in ("noise", "fixed", "fresh"))])
    seq = {}
    for key in ("shift", "lag"):
        path = trace(budget/"score"/"H"/key/"ep_040")["steps"]
        seq[key] = [[i+1, round(math.dist(s["object"][:2], s["basket"][:2])*100, 3),
                     round(s["action"][-1], 4)] for i, s in enumerate(path) if 95 <= i < 145]
        check(all(s["action"][-1] >= 0 for s in path[103:137]) and path[137]["action"][-1] < 0, "松手时刻有变化")
    short = []
    for path in sorted((cad/"block").glob("*/*/block.json")):
        folder = cad/"score"/"r4"/path.parent.parent.name/"h4"/path.parent.name
        original = trace(folder)["steps"]
        z0 = read(folder/"result.json")["start"][0][2]
        branch = [s["step"] for s in read(path)["steps"]]
        check(len(branch) == 32 and len(original) >= 144, "分支不足 32 步")
        check(all(x["action"] == y["action"] and x["object"] == y["object"]
                  for x, y in zip(original[112:116], branch[:4], strict=True)), "共同前缀不一致")
        short.append([path.parent.parent.name, int(path.parent.name[-3:]),
                      *[round(100*(s["object"][2]-z0), 3) for s in (branch[-1], original[143])],
                      *[round(s["action"][-1], 4) for s in (branch[12], original[124])]])
    check(len(short) == 42, "短分支数量不对")
    return dict(val=val, sampling=supervision(runs[3]/"v1", runs[1]/"v1"), teacher=teacher,
                causes=causes, history=hist, series=series, coverage=coverage, plans=plans,
                branches=branches, trajectories=seq, short=short,
                training_composition=dict(Counter(r["kind"] for r in read(five/"E/manifest.json"))))


def calculate(out):
    root = out.parent
    d = out.name.removeprefix("study-")
    check(d == "20261229", "本篇文字对应固定归档日期")
    runs = [root/f"smol-{k}-{d}" for k in ("first", "aspire", "dagger", "continue")]
    cad, five, budget = [root/f"{k}-{d}" for k in ("smol-cadence", "five", "budget")]
    table = read_table(out/"episodes.csv")
    check(len(table) == 912 and sum(int(r["动作数"]) for r in table) == 192846, "正式评测合计有误")
    results = archive(table, runs, cad, five, budget)
    cells = load_near(out, table, cad)
    results["persistent_misses"] = [
        {k: row[k] for k in ("bg", "layout", "seed", "peak_cm", "closest_cm")}
        for row in cells[-1] if all(not q["hit"] for q in cells[-1] if q["id"][:2] == row["id"][:2])
    ]
    results["cells"] = {name: group(rows) for name, rows in zip(CELLS, cells, strict=True)}
    results["pairs"] = {f"{a}-{b}": {k: pair(cells[a], cells[b], k) for k in (*METRICS, "early")}
                        for a, b in PAIRS}
    results["inputs"] = {f.name: sha256(f.read_bytes()).hexdigest()
                         for f in (out/"episodes.csv", out/"evidence.json", cad/"trials.csv")}
    return results


def save(out):
    results = calculate(out)
    dest = out/"paper-statistics.json"
    tmp = dest.with_suffix(".json.new")
    tmp.write_text(json.dumps(results, ensure_ascii=False, allow_nan=False, indent=2)+"\n", encoding="utf-8")
    tmp.replace(dest)
    with (out/"paper-pairs.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["起始条件（轮次/搬运执行步数/采样组数）", "对照条件", "计分", "前", "后", "同时达标", "新增",
                    "失去", "均未达标", "差值（百分点）", "整簇重抽下限", "整簇重抽上限", "去一背景最小值",
                    "去一背景最大值", *[f"背景{i}净增" for i in BG]])
        for a, b in PAIRS:
            for k, label in zip(METRICS, FLAGS, strict=True):
                s = results["pairs"][f"{a}-{b}"][k]
                w.writerow([CELLS[a], CELLS[b], label, s["before"], s["after"], s["common"], s["gained"],
                            s["lost"], s["neither"], *(f"{x:.4f}" for x in [s["estimate"], *s["interval"], *s["leave"]]),
                            *s["by_bg"]])
    print("复算完成。闭环 912 回合，邻近摆位 5 组，配对计分 20 行，开环 11 份验证数组。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    save(parser.parse_args().out.resolve())
