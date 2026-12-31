"""只读复核 LIBERO 频率实验记录，逐项对齐相同起点、相同预测与执行前缀。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import numpy as np

from .protocol import (CHECKPOINTS, CHUNK, INDICES, LAYOUTS, LIMIT, MODES, SAMPLES, SEED, offsets,
                       schedule, select_period)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(file):
    return json.loads(file.read_text(encoding="utf-8"))


@lru_cache(maxsize=2048)
def video_info(filename, digest):
    data = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                    "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
                                    "-of", "json", str(filename)])
    info = json.loads(data)["streams"][0]
    return info["width"], info["height"], info["r_frame_rate"], int(info["nb_frames"])


def release(steps):
    """最长连续合爪段之后第一条负指令，返回从 1 开始的动作编号。"""
    spans = []
    for k, row in enumerate(steps):
        if row["action"][-1] > 0:
            if spans and spans[-1][1] == k:
                spans[-1][1] += 1
            else:
                spans.append([k, k+1])
    if not spans:
        return None
    end = max(spans, key=lambda s: s[1]-s[0])[1]
    return next((k+1 for k in range(end, len(steps)) if steps[k]["action"][-1] < 0), None)


def check_trace(row, trace):
    ss, rr = trace["steps"], trace["requests"]
    n = row["steps"]
    times = [t for t in row["schedule"] if t < n]
    check(0 < n <= LIMIT and n == len(ss) and len(rr) == row["requests"], "步数或请求数不符")
    check([r["step"] for r in rr] == times, "实际重观察时刻不符")
    check([s["step"] for s in ss] == list(range(n)), "缺少动作或时序有误")
    check(row["success"] == ss[-1]["success"] and not any(s["success"] or s["done"] for s in ss[:-1])
          and (row["success"] or n == LIMIT or ss[-1]["done"]), "回合结束或首次命中标记有误")
    check(sum(not r["memoized"] for r in rr) == row["queries"], "未记录实际调用次数")
    check(row["initial_hash"] == rr[0]["input_hash"], "初始输入摘要不符")
    for r, t, end in zip(rr, times, times[1:]+[n], strict=True):
        pred = np.asarray(r["prediction"])
        check(pred.shape == (CHUNK, 7) and np.isfinite(pred).all(), "无效预测")
        check(np.array_equal(np.clip(pred[:end-t], -1., 1.), [s["action"] for s in ss[t:end]]),
              "执行动作与相应块不匹配")
        check(len(r["state"]) == 8 and np.isfinite(r["state"]).all()
              and (not t or r["state"] == ss[t-1]["state_after"]), "重观察时手臂状态不连续")
        check(len(r["input_hash"]) == 64, "缺少观测记录")
    for name, dims in (("state_after", 8), ("object", 3), ("basket", 3)):
        x = np.array([s[name] for s in ss])
        check(x.shape == (n, dims) and np.isfinite(x).all(), "轨迹状态有误")
    check(abs(row["max_lift_m"]-(max(s["object"][2] for s in ss)-row["start"][0][2])) < 1e-10,
          "抬升值与轨迹不符")


def replay_check(root, row, trace):
    path = root / "replay" / row["model"] / row["layout"] / row["mode"] / f'ep_{row["index"]:03d}.json'
    if not path.exists():
        return None
    result = read(path)
    check(result["trace"] == row["hashes"]["trace.json.gz"] and len(result["active"]) == row["steps"],
          "重放动作来源或接触步数有误")
    check(result["inputs"] == [q["input_hash"] for q in trace["requests"]], "重放的双视角或手臂输入不符")
    check(all(isinstance(x, list) and x == sorted(set(x)) and all(isinstance(k, str) for k in x)
              for x in result["active"]), "重放接触对象有误")
    return result["active"]


def inspect(folder, video=True, seed=SEED, samples=SAMPLES):
    row = read(folder / "result.json")
    model, layout, mode = folder.parts[-4:-1]
    i = int(folder.name[3:])
    expect = dict(model=model, layout=layout, mode=mode, index=i, schedule=schedule(mode),
                  checkpoint=CHECKPOINTS[model], seed=seed, samples=samples,
                  task="pick up the cream cheese and place it in the basket", hz=20, settle=10, limit=LIMIT)
    check(all(row[k] == v for k, v in expect.items()), "评测条件与路径不符")
    check(np.array_equal(row["offset"], offsets(layout, i)), "场景偏移不符")
    files = {"rollout.mp4", "trace.json.gz"}
    if row["success"]:
        files.add("verify.json")
    check(files == set(row["hashes"]), "证据清单有误")
    for name, digest in row["hashes"].items():
        check(sha256((folder / name).read_bytes()).hexdigest() == digest, f"{name} 摘要不匹配")
    if video:
        info = video_info(folder / "rollout.mp4", row["hashes"]["rollout.mp4"])
        check(info == (512, 256, "20/1", row["steps"]+1), "帧数、帧率或分辨率有误")
    with gzip.open(folder / "trace.json.gz", "rt") as f:
        trace = json.load(f)
    check_trace(row, trace)
    if row["success"]:
        proof = read(folder / "verify.json")
        check(proof["steps"] == row["steps"], "复放步数不符")
        if proof["extra"]:
            flags = proof["extra"]["success"]
            check(len(flags) == 20 and all(flags[-10:]) == proof["extra"]["stable_last_10"],
                  "稳定性记录错误")
        row["verify"] = proof
    return row, trace


def paired_check(rows):
    """按时间表找首次不同的决策，在此之前动作及物理轨迹必须完全相同。"""
    model, layout, index = {}, {}, {}
    memo = {}
    for r, tr in rows:
        key = r["layout"], r["index"]
        fp = (r["initial_hash"], r["start"])
        check(index.setdefault(key, fp) == fp, "同一摆位的初始画面、状态或物体位置不同")
        scene = r["model"], *key
        records = model.setdefault(scene, [])
        for u, other in records:
            different = set(r["schedule"]) ^ set(u["schedule"])
            n = min(different) if different else LIMIT
            check(tr["steps"][:n] == other["steps"][:n], f"{scene} 在首次计划差异前轨迹不一致")
        records.append((r, tr))
        for q in tr["requests"]:
            k = *scene, q["step"], q["input_hash"]
            val = q["prediction"]
            check(memo.setdefault(k, val) == val, "同一完全相同的模型输入出现不同预测")
            if not q["memoized"]:
                layout[k] = True
    check(set(memo) == set(layout), "有复用预测缺少实际推理来源")


def records(root, video=True, seed=SEED, samples=SAMPLES):
    def load(file):
        try:
            return inspect(file.parent, video, seed, samples)
        except Exception as exc:
            raise ValueError(f"{file.relative_to(root)} 复核失败：{exc}") from exc
    files = sorted((root / "score").glob("*/*/*/ep_???/result.json"))
    if video:
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(load, files))
    else:
        rows = list(map(load, files))
    paired_check(rows)
    return rows


def request_key(index, q):
    """把服务端时间也纳入配对，区分同一步号发出的不同请求。"""
    return (index, q.get("noise", q["step"]), q["request_bytes"], q["inference_s"], q["server_s"])


def audit_service(root, model, rows, *, branches=True, seed=SEED, samples=SAMPLES):
    """比对两端逐次请求，不把历史回放和复用查询算作新推理。"""
    log = root / "service" / f"{model}.jsonl"
    events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    starts = [e for e in events if e["event"] == "ready"]
    check(starts and all(x["seed"] == seed and x["samples"] == samples and not x["zero_noise"]
                         and x["device"] == "cuda" for x in starts), "服务端的推理设置不一致")
    check(all(x["event"] in ("ready", "predict", "idle_timeout") for x in events), "有未检查的服务端事件")
    logged = Counter(request_key(q["index"], q) for q in events if q["event"] == "predict")
    expected = Counter(request_key(r["index"], q) for r, t in rows if r["model"] == model
                       for q in t["requests"] if not q["memoized"])
    n = expected.total()
    if branches:
        for p in sorted((root / "historic" / model).glob("ep_???/*/trace.json.gz")):
            with gzip.open(p, "rt") as f:
                extra = json.load(f)["requests"]
            expected.update(request_key(int(p.parent.parent.name[3:]), q) for q in extra)
    check(logged == expected, f"{model} 服务端与仿真请求不同，缺失 {(expected-logged).total()} 额外 {(logged-expected).total()}")
    return dict(model=model, main=n, branches=expected.total()-n, total=logged.total())


def summary(rows):
    acc = {}
    for row, _ in rows:
        key = row["model"], row["layout"], row["mode"]
        v = acc.setdefault(key, Counter())
        v.update(n=1, success=int(row["success"]), lift=int(row["max_lift_m"]>.1),
                 requests=row["requests"], calls=row["queries"], steps=row["steps"])
        if row["success"]:
            proof = row["verify"]
            v.update(replayed=int(proof["replay_success"]), matched=int(proof["success_flags_match"]),
                     stable=int(bool(proof["extra"] and proof["extra"]["stable_last_10"])))
    return acc


def lock(root, rows, model):
    base = [(r, t) for r, t in rows if r["model"] == model and r["layout"] == "original"]
    check({(r["index"], r["mode"]) for r, _ in base} == {(i, m) for i in INDICES for m in MODES},
          "探索组未完成")
    scores = {mode: value["success"] for (_, _, mode), value in summary(base).items()}
    plan = dict(model=model, original=scores, modes=["h32", "once", select_period(scores)],
                layouts=list(LAYOUTS[1:]), indices=INDICES, seed=SEED)
    path = root / f"plan-{model}.json"
    if path.exists():
        check(read(path) == plan, "复核计划与原计划不同")
    else:
        check(not any(r["model"] == model and r["layout"] != "original" for r, _ in rows),
              "已有复核数据，不允许事后制定计划")
        with path.open("x") as f:
            json.dump(plan, f, indent=2, ensure_ascii=False)
    return plan


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--lock", choices=CHECKPOINTS)
    cli.add_argument("--final", action="store_true")
    args = cli.parse_args()
    rows = records(args.root)
    for key, val in summary(rows).items():
        print(*key, *[f"{k}={v}" for k, v in val.items()])
    if args.lock:
        print(lock(args.root, rows, args.lock))
    if args.final:
        from .report import full_block, historical, physical

        check(len(rows) == len(CHECKPOINTS)*len(INDICES)*(len(MODES)+3*(len(LAYOUTS)-1)),
              "主实验数量不符")
        check(all(replay_check(args.root, r, tr) is not None for r, tr in rows), "缺少完整的逐步重放")
        check(all(full_block(args.root, r, tr, replay_check(args.root, r, tr)) for r, tr in rows
                  if r["model"] == "r4" and r["mode"] == "h4"), "整块实验不完整")
        check(all(physical(args.root, r, tr) is not None for r, tr in rows if r["success"]),
              "接触复盘未完成")
        cases = historical(args.root)
        check({(h["model"], h["index"]) for h in cases} == {(m, i) for m in CHECKPOINTS for i in (37, 46)}
              and all("contacts" in c for h in cases for c in h["cases"].values()), "历史接触分支不完整")
        for model in CHECKPOINTS:
            check((args.root / f"plan-{model}.json").is_file(), "缺少先前锁定的选择")
            plan = lock(args.root, rows, model)
            target = {(layout, mode, i) for layout in plan["layouts"] for mode in plan["modes"] for i in INDICES}
            actual = {(r["layout"], r["mode"], r["index"]) for r, _ in rows
                      if r["model"] == model and r["layout"] != "original"}
            check(target == actual, f"{model} 复核组不完整")
            print("服务端逐条对照", audit_service(args.root, model, rows))
    print("合计", len(rows), "个回合")


if __name__ == "__main__":
    main()
