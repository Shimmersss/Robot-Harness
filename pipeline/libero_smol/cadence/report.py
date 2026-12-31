"""生成可离线打开的实验讲义。只有经核验且有完整录像的回合才能进入统计。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

from .audit import audit_service, check, read, records, release, replay_check, video_info
from .protocol import CHECKPOINTS, INDICES, LAYOUTS, MODES, MORE_SAMPLES, REPEAT_SEEDS, SAMPLES, SEED, schedule
from .repeat import dataset

SOURCE = Path(__file__).parent
OLD = {"r2": "aspire", "r4": "continue"}
METHODS = {"fresh": (132, 132), "fixed": (132, 128), "noise": (128, 132)}


def archive(root, key):
    return root.with_name(root.name.replace("smol-cadence-", "smol-" + key + "-", 1))


def training_history(root):
    """从四轮原始汇总读取成绩，训练行号只用来查回示范来源。"""
    result = []
    for key in ("first", "aspire", "dagger", "continue"):
        folder = archive(root, key)
        settings = read(folder / "v1/settings.json")
        stats = read(folder / "v1/stats.json")
        summary = read(folder / "eval-test32/summary.json")
        wins = [e["index"] for e in summary["episodes"] if e["success"]]
        check([e["index"] for e in summary["episodes"]] == INDICES and summary["successes"] == len(wins)
              and summary["horizon"] == 32 and summary["max_steps"] == 240, "历史评测范围不一致")
        source = {x["row"]: x["source_index"] for k in ("extra", "dagger") for x in stats.get(k, [])}
        ids = stats["ids"]["train"]
        check(set(source.get(i, i) for i in ids) == set(range(32))
              and stats["ids"]["val"] == [32, 33, 34, 35], "示范来源或验证划分不符")
        record = dict(key=key, steps=settings["steps"], lr=settings["lr"], n=len(ids),
                      successes=wins, demos=len(stats.get("dagger", [])))
        if key == "continue":
            sampling = read(folder/"v1/sampling.json")
            check(settings["init_sha256"] == CHECKPOINTS["r2"]
                  and settings["steps"]*settings["batch"] == sampling["total"]
                  and sampling["dagger"]/sampling["total"] == settings["dagger_fraction"],
                  "第四轮初始权重或接管采样量不匹配")
            record["sampling"] = sampling
        result.append(record)
    return result


def output_summary(steps, requests, movie, z0, stable=None):
    path = [[round(100*(r["object"][2]-z0), 3),
             round(100*math.dist(r["basket"][:2], r["object"][:2]), 3),
             round(r["action"][6], 5),
             round(1000*abs(r["state_after"][6]-r["state_after"][7]), 3)] for r in steps]
    return dict(path=path, requests=[q["step"] for q in requests], movie=movie, stable=stable,
                hit=steps[-1]["success"], opened=release(steps),
                lift=max(r["object"][2] for r in steps) - z0 > .1)


def physical(root, row, tr):
    p = root / "contact" / row["model"] / row["layout"] / row["mode"] / f'ep_{row["index"]:03d}'
    if not (p/"check.json").exists():
        return None
    raw = read(p/"check.json")
    check(row["success"] and raw["trace"] == row["hashes"]["trace.json.gz"], "接触复盘与原始录像不符")
    check(raw["hold"]["states"][0] == raw["carry"]["states"][0], "两次接触复盘起点不同")
    result = {}
    n = row["steps"]
    last = tr["requests"][-1]
    stop = next((t for t in row["schedule"] if t > last["step"]), row["limit"])
    for key in ("hold", "carry"):
        item = raw[key]
        seq = item["states"]
        count = 0 if key == "hold" else stop - n
        check(item["suffix"] == count and item["before"] == min(40, n-1) and len(seq) == 21+count,
              "接触复盘长度异常")
        stable = all(x["hit"] for x in seq[-10:])
        released = stable and all(x["basket"] and not x["gripper"] for x in seq[-10:])
        check((item["released"], item["stable"]) == (released, stable), "接触复盘汇总不符")
        for s in seq:
            check(s["basket"] == ("basket_1_main" in s["bodies"])
                  and s["gripper"] == any(b.startswith("gripper0_") for b in s["bodies"]), "接触对象不符")
        if key == "hold":
            check([s["hit"] for s in seq[1:]] == row["verify"]["extra"]["success"], "保持复盘不符")
        suffix = np.asarray(last["prediction"])[n-last["step"]:n-last["step"]+count]
        grips = [tr["steps"][-1]["action"][-1], *np.clip(suffix[:, 6], -1., 1.).tolist()]
        check([x["command"] for x in seq] == grips + [grips[-1]]*20, "夹爪指令与模型已预测的余量不同")
        movie = p / (key+".mp4")
        check(video_info(movie, movie.stat().st_size) == (512, 256, "20/1", item["before"]+len(seq)),
              "接触录像缺帧")
        result[key] = dict(released=released, stable=stable, movie=movie.relative_to(root).as_posix(),
                           suffix=count, before=item["before"],
                           states=[[x["hit"], x["gripper"], x["basket"], round(x["width"]*1000, 2),
                                    round(x["z"]*100, 2)] for x in seq])
    return result


def full_block(root, row, tr, timeline):
    """核对真正执行过的整块预测，计到这 32 步结束，不当成完整回合。"""
    if row["model"] != "r4" or row["mode"] != "h4":
        return None
    folder = root / "block" / row["layout"] / f'ep_{row["index"]:03d}'
    if not (folder/"block.json").exists():
        return None
    raw = read(folder/"block.json")
    start = raw["start"]
    check(start == 112 and raw["trace"] == row["hashes"]["trace.json.gz"], "整块实验来源不符")
    requests = [q for q in tr["requests"] if q["step"] <= start]
    q = requests[-1]
    check(q["step"] == start and q["input_hash"] == raw["input_hash"], "分支前观测不符")
    ss = [x["step"] for x in raw["steps"]]
    n = len(ss)
    end = start+n
    check(4 <= n <= 32 and (n == 32 or ss[-1]["done"] or ss[-1]["success"])
          and not any(x["done"] or x["success"] for x in ss[:-1]), "整块实验终止时间不符")
    check([x["step"] for x in ss] == list(range(start, end))
          and ss[:4] == tr["steps"][start:start+4]
          and np.array_equal([x["action"] for x in ss], np.clip(q["prediction"][:n], -1., 1.)),
          "原预测或共同前缀不符")
    contacts = [x["contacts"] for x in raw["steps"]]
    check(timeline is not None and timeline[start:start+4] == contacts[:4], "分支前夹爪接触不符")
    movie = folder/"plan.mp4"
    check(sha256(movie.read_bytes()).hexdigest() == raw["video"]
          and video_info(movie, raw["video"]) == (512, 256, "20/1", 1+end), "分支视频缺帧或内容变化")
    steps = tr["steps"][:start]+ss
    out = output_summary(steps, requests, movie.relative_to(root).as_posix(), row["start"][0][2])
    contact_timeline([dict(bodies=v, hand=any(x.startswith("gripper0_") for x in v),
                           basket="basket_1_main" in v) for v in timeline[:start]+contacts], out)
    out["grips"] = [[round(min(1., max(-1., a[6])), 5) for a in item["prediction"]] for item in requests]
    return out


def standard(root, row, tr):
    file = "/".join(("score", row["model"], row["layout"], row["mode"], f'ep_{row["index"]:03d}', "rollout.mp4"))
    extra = row.get("verify", {}).get("extra")
    stable = bool(extra and extra["stable_last_10"]) if row["success"] else None
    data = output_summary(tr["steps"], tr["requests"], file, row["start"][0][2], stable)
    # 使用环境限幅后的开合值，保留没被送去执行的预测，便于核对重规划。
    data["grips"] = [[round(min(1., max(-1., a[6])), 5) for a in q["prediction"]] for q in tr["requests"]]
    data["samples"] = row["samples"]
    data["inference"] = [round(q["inference_s"]*1000, 2) for q in tr["requests"] if not q["memoized"]]
    data["physical"] = physical(root, row, tr)
    log = replay_check(root, row, tr)
    if log is not None:
        contact_timeline([dict(bodies=v, hand=any(x.startswith("gripper0_") for x in v),
                               basket="basket_1_main" in v) for v in log], data)
        if data["physical"]:
            check(data["contacts"][-1] == data["physical"]["hold"]["states"][0][1:3], "两次接触复盘不符")
        data["raised100"] = (len(log) >= 100 and data["contacts"][99][0]
                             and tr["steps"][99]["object"][2]-row["start"][0][2] > .1)
        data["full"] = full_block(root, row, tr, log)
    data.update(model=row["model"], layout=row["layout"], mode=row["mode"], index=row["index"],
                position=[round(1000*x, 1) for o in row["offset"] for x in o])
    check(data["lift"] == (row["max_lift_m"] > .1), "抬升标记不一致")
    return data


def reset_comparison(root, rows):
    """与旧批次的起始读数及结果分开比较，不往本次样本里增加历史回合。"""
    result = {}
    for model, key in OLD.items():
        subset = [(r, tr) for r, tr in rows if r["model"] == model and r["mode"] == "h32"
                  and r["layout"] == "original"]
        if len(subset) != len(INDICES):
            continue
        changes, old, fresh = [], [], []
        for r, tr in subset:
            i = r["index"]
            p = archive(root, key) / "eval-test32" / f"ep_{i:03d}"
            before = read(p / "trace.json")
            if before["steps"][-1]["success"]:
                old.append(i)
            if r["success"]:
                fresh.append(i)
            delta = np.subtract(tr["requests"][0]["state"], before["requests"][0]["state"])
            changes.append(dict(index=i, changed=bool(delta.any()), finger=round(max(abs(delta[-2:]))*1000, 6)))
        result[model] = dict(old=old, fresh=fresh, changes=changes)
    return result


def contact_timeline(records, case):
    """标出松爪指令后首次无接触，和此后任何重接触，避免把碰回去误认成长时间抓持。"""
    check(len(records) == len(case["path"]), "历史接触记录长度不符")
    for x in records:
        check(x["basket"] == ("basket_1_main" in x["bodies"])
              and x["hand"] == any(name.startswith("gripper0_") for name in x["bodies"]), "历史接触对象不符")
    case["contacts"] = [[x["hand"], x["basket"]] for x in records]
    opened = case["opened"]
    if opened is None:
        return
    detached = next((i for i, r in enumerate(records, 1) if i >= opened and not r["hand"]), None)
    case["out"] = detached
    case["again"] = (next((i for i, r in enumerate(records, 1) if i > detached and r["hand"]), None)
                     if detached else None)


def historical(root):
    """核对历史记录与分支实际执行，历史数据不并入统一重置统计。"""
    items = []
    for model, key in OLD.items():
        history = root / "historic" / model
        if not (history / "history.json").exists():
            continue
        base = archive(root, key)
        previous = read(history / "history.json")
        contacts = read(history / "grasp.json") if (history / "grasp.json").exists() else None
        check([e["index"] for e in previous] == list(range(36, 47)), "历史回合不连续")
        for meta in previous:
            i = meta["index"]
            seq = f"ep_{i:03d}"
            p = base / "eval-test32" / seq
            check(sha256((p/"trace.json").read_bytes()).hexdigest() == meta["trace_hash"]
                  and meta["model"] == model, "历史文件不一致")
            if i not in (37, 46):
                continue
            old = read(p / "trace.json")
            ss, rr = old["steps"], old["requests"]
            z0 = max(s["object"][2] for s in ss) - read(p/"result.json")["max_lift_m"]
            original = output_summary(ss, rr, f"../{base.name}/eval-test32/{seq}/rollout.mp4", z0)
            cases = dict(keep=original)
            for mode, (obs, noise) in METHODS.items():
                folder = history / seq / mode
                if not (folder / "result.json").exists():
                    continue
                r = read(folder / "result.json")
                check(all(r[k] == meta[k] for k in meta) and r["mode"] == mode, "分支来源不符")
                with gzip.open(folder/"trace.json.gz", "rt") as f:
                    data = json.load(f)
                sub, req = data["steps"], data["requests"]
                check(r["branch_end"] == 132+len(sub) <= 240 and [q["step"] for q in req] ==
                      [t for t in (132, 160, 192, 224) if t < r["branch_end"]] and r["queries"] == len(req),
                      "分支请求数有误")
                check([s["step"] for s in sub] == list(range(132, r["branch_end"]))
                      and r["success"] == sub[-1]["success"] and not any(s["success"] for s in sub[:-1])
                      and (r["success"] or r["branch_end"] == 240 or sub[-1]["done"]), "分支步号或结果不符")
                check(req[0]["input_hash"] == meta["hashes"][str(obs)] and req[0]["state"] == ss[obs-1]["state_after"],
                      "分支起点输入不一致")
                for q in req:
                    t = q["step"]
                    camera, key_step = (obs, noise) if t == 132 else (t, t)
                    check((q["observation"], q["noise"]) == (camera, key_step), "分支条件不符")
                    if t > 132:
                        check(q["state"] == sub[t-133]["state_after"], "分支状态不连续")
                    used = sub[t-132:t-132+32-t%32]
                    block = np.asarray(q["prediction"])
                    check(block.shape == (32, 7) and np.isfinite(block).all()
                          and np.array_equal(np.clip(block[t-camera:t-camera+len(used)], -1., 1.),
                                             [s["action"] for s in used]), "分支执行区间不符")
                movie = folder / "rollout.mp4"
                check(video_info(movie, movie.stat().st_size) == (512, 256, "20/1", 133+len(sub)), "分支视频缺帧")
                check(len(r["extra"]) == (20 if r["success"] else 0), "分支稳定性检查不完整")
                cases[mode] = output_summary(ss[:132]+sub, [q for q in rr if q["step"] < 132]+req,
                                             movie.relative_to(root).as_posix(), z0,
                                             all(r["extra"][-10:]) if r["success"] else None)
            if len(cases) == 4:
                if contacts:
                    group = contacts[str(i)]
                    for label, case in cases.items():
                        check(group[label][:132] == group["keep"][:132], "分支前接触状态不同")
                        contact_timeline(group[label], case)
                items.append(dict(model=model, index=i, cases=cases))
    return items


def metrics(rows):
    all_queries = [q for _, t in rows for q in t["requests"] if not q["memoized"]]
    proof = [r["verify"] for r, _ in rows if r["success"]]
    return dict(n=len(rows), steps=sum(r["steps"] for r, _ in rows), hits=len(proof),
                stable=sum(bool(x["extra"] and x["extra"]["stable_last_10"]) for x in proof),
                replayed=sum(q["replay_success"] for q in proof), matched=sum(q["success_flags_match"] for q in proof),
                maxError=round(1000*max((q["max_object_error_m"] for q in proof), default=0.), 4),
                decisions=sum(r["requests"] for r, _ in rows), calls=len(all_queries),
                retries=sum(q["retries"] for q in all_queries),
                inference=round(1000*np.median([q["inference_s"] for q in all_queries]), 1),
                roundtrip=round(1000*np.median([q["roundtrip_s"] for q in all_queries]), 1))


def repeat_rows(root, primary, model12=None):
    out = []
    for seed, folder, rows in dataset(root, primary, model12=model12):
        for item in summarize_trials(folder, rows):
            item["seed"] = seed
            prefix = folder.relative_to(root).as_posix()+"/"
            item["movie"] = prefix + item["movie"]
            if item["physical"]:
                for sub in item["physical"].values():
                    sub["movie"] = prefix + sub["movie"]
            out.append(item)
        for model in ([model12] if model12 else CHECKPOINTS):
            if (folder / "service" / f"{model}.jsonl").is_file():
                audit_service(folder, model, rows, branches=False, seed=seed,
                              samples=MORE_SAMPLES if model12 else SAMPLES)
    return out


def summarize_trials(root, rows):
    # 并行读取补充录像的帧数，保留原始排序。
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda item: standard(root, *item), rows))


def write_table(root, data):
    """一行一回合。未完成的复盘保留空白，原始未入篮不计为放置成功。"""
    tmp = root / "trials.csv.new"
    with tmp.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["组别", "轮次", "推理种子", "每次采样组数", "摆位", "初态", "计划", "盒子X偏移毫米", "盒子Y偏移毫米",
                         "篮子X偏移毫米", "篮子Y偏移毫米", "执行步数", "观察次数", "曾抬高超过10厘米",
                         "第100步抬高超过10厘米且接触夹爪", "第一条松爪指令步号", "首次入篮", "立即保持后持续入篮",
                         "立即保持后放开且接触篮子", "用完当前计划再保持后放开且接触篮子", "录像相对路径"])
        for r in [*data["rows"], *data["repeat"], *data["samples12"], *data["baseline12"]]:
            def released(key):
                if not r["hit"]:
                    return 0
                return int(r["physical"][key]["released"]) if r["physical"] else None

            group = "补测" if "seed" in r else "主测"
            if r["samples"] == MORE_SAMPLES:
                group = "12 组采样" if r["model"] == "r4" else "12 组采样对照"
            writer.writerow([group, r["model"], r.get("seed", SEED), r["samples"], r["layout"],
                             r["index"], r["mode"], *r["position"], len(r["path"]), len(r["requests"]),
                             int(r["lift"]), int(r["raised100"]) if "raised100" in r else None,
                             r["opened"], int(r["hit"]), int(bool(r["stable"])), released("hold"),
                             released("carry"), r["movie"]])
    tmp.replace(root / "trials.csv")


def build(root):
    rows = records(root)
    check(rows, "尚无完整回合")
    plan = {k: read(root / f"plan-{k}.json")["modes"] for k in CHECKPOINTS if (root/f"plan-{k}.json").exists()}
    for r, _ in rows:
        if r["layout"] != LAYOUTS[0]:
            check(r["model"] in plan and r["mode"] in plan[r["model"]], "缺少事先锁定的复核计划")
    proof = [audit_service(root, model, rows) for model in CHECKPOINTS
             if (root/"service"/f"{model}.jsonl").is_file()]
    data = dict(rows=summarize_trials(root, rows), stats=metrics(rows),
                training=training_history(root),
                resets=reset_comparison(root, rows), service=proof,
                repeat=repeat_rows(root, rows), samples12=repeat_rows(root, rows, "r4"),
                baseline12=repeat_rows(root, rows, "r2"), seeds=REPEAT_SEEDS,
                indices=INDICES, plans=plan, schedules={m: schedule(m) for m in MODES},
                history=historical(root), suffix=root.name.rsplit('-', 1)[-1], stamp=datetime.now().strftime("%Y-%m-%d %H:%M"))
    content = (SOURCE/"study.html").read_text()
    if (root/"review.pdf").is_file():
        content = content.replace("<nav>", '<nav><a href="review.pdf">两页复习笔记 PDF</a>', 1)
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    content = content.replace("/*STYLES*/", (SOURCE/"study.css").read_text()).replace("/*SCRIPT*/", (SOURCE/"study.js").read_text())
    content = content.replace("/*EVIDENCE*/", text)
    write_table(root, data)
    tmp = root / "index.html.new"
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(root / "index.html")
    print(root / "index.html", data["stats"], "历史分支案例", len(data["history"]), "补测", len(data["repeat"]),
          "12 组采样", len(data["samples12"]), "第二轮对照", len(data["baseline12"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    build(parser.parse_args().root)
