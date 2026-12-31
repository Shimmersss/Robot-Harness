"""把同一批 LIBERO 单任务实验的历史记录、推理实验和训练预算合成离线教材。"""
import argparse
import base64
from collections import Counter
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess


SRC = Path(__file__).parent
ROUNDS = ("first", "aspire", "dagger", "continue")
NAMES = ("普通示范", "加入受扰纠偏", "加入接管片段", "从第二轮续训")
GROUPS = ("32 条普通", "32 条受扰恢复", "200 条普通扩增", "200 条各半", "1,000 条各半")
LAYOUT = {"original": "原始", "shift": "变化", "lag": "受阻", "new1": "邻近 A", "new2": "邻近 B"}
SEEDS = (42, 31415, 27182)
METRICS = ("hit", "stable", "hold", "carry")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(file):
    return json.loads(file.read_text(encoding="utf-8"))


def file_hash(file):
    return sha256(file.read_bytes()).hexdigest()


def percent(n, d):
    return f"{n/d:.1%}"


def validation(folder):
    series = [json.loads(line) for line in (folder/"metrics.jsonl").read_text().splitlines() if line]
    return [v["validation"] for v in series if "validation" in v][-1]


def extract(file, step, *, full=False):
    # 页内图片直接取自本批次录像。全景位于左半幅，腕部相机位于右半幅。
    filters = f"select=eq(n\\,{step})" + ("" if full else ",crop=iw/2:ih:0:0")
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(file), "-vf", filters,
           "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]
    img = subprocess.check_output(cmd)
    require(img.startswith(b"\x89PNG"), f"无法从 {file.name} 读取第 {step} 帧")
    return "data:image/png;base64," + base64.b64encode(img).decode("ascii")


def history_trial(root, directory, family, model, layout, index, stable, training_steps):
    folder = directory/f"ep_{index:03d}"
    result = read(folder/"result.json")
    tr = read(folder/"trace.json")
    ss = tr["steps"]
    require(result["steps"] == len(ss) <= 240 and index == result["index"]
            and all(s["step"] == k for k, s in enumerate(ss)), "原始步数不一致")
    require(result["success"] == ss[-1]["success"] and not any(s["success"] for s in ss[:-1])
            and (result["success"] or len(ss) == 240 or ss[-1]["done"]), "成功标记或终止条件异常")
    require(result["success"] == (stable is not None), "原始成功与复验分母不一致")
    requests = [q["step"] for q in tr["requests"]]
    require(requests == list(range(0, len(ss), 32)), "参考实验的观察间隔有误")
    height0 = max(s["object"][2] for s in ss)-result["max_lift_m"]
    path = [[round(100*(s["object"][2]-height0), 3),
             round(100*math.dist(s["object"][:2], s["basket"][:2]), 3),
             round(s["action"][-1], 5)] for s in ss]
    return dict(family=family, model=model, layout=layout, index=index, seed=42, samples=4, mode="h32",
                training=training_steps, hit=result["success"], stable=bool(stable), hold=None, carry=None,
                peak=round(100*result["max_lift_m"], 3), requests=requests, path=path,
                movie=(folder/"rollout.mp4").relative_to(root).as_posix())


def verify_stable(records):
    result = {}
    for r in records:
        require(r["replay_success"] and r["success_flags_match"] and r["extra"]["steps"] == 20,
                "成功复验缺失")
        stable = all(r["extra"]["success"][-10:])
        key = r.get("test", "original"), r["index"]
        require(stable == r["extra"]["stable_last_10"] and key not in result, "保持判定不符")
        result[key] = stable
    return result


def source_data(root, date):
    def dr(key):
        return root/f"{key}-{date}"
    cadence = dr("smol-cadence")
    five, budget = dr("five"), dr("budget")
    document = (cadence/"index.html").read_text()
    c = json.loads(document.split('id="evidence">', 1)[1].split("</script>", 1)[0])
    trials, val = [], {}
    sources = []
    for i, key in enumerate(ROUNDS, 1):
        folder = dr("smol-"+key)
        model = f"R{i}"
        val[model] = validation(folder/"v1")
        summary = read(folder/"eval-test32/summary.json")
        proof = verify_stable([r for r in read(folder/"verify.json")["episodes"] if r["source"] == "eval-test32"])
        run = c["training"][i-1]
        require(run["key"] == key and run["successes"] == [e["index"] for e in summary["episodes"] if e["success"]],
                "四轮历史汇总与原始记录不符")
        for j in range(36, 50):
            row = history_trial(root, folder/"eval-test32", "rounds", model, "original", j,
                                proof.get(("original", j)), 1600 if i == 4 else 1200)
            require(row["hit"] == (j in run["successes"]), "实际轨迹与四轮历史汇总不符")
            trials.append(row)
        sources.append((f"第 {i} 轮 · {NAMES[i-1]}", folder/("report", "compare", "dagger", "continue")[i-1]))
    sources = [(label, p.with_suffix(".html")) for label, p in sources]
    sources.extend([("示范对照 · A 至 E", five/"report.html"), ("训练步数 · E 至 H", budget/"report.html"),
                    ("观察周期与采样 · 逐步复盘", cadence/"index.html")])
    for _, f in sources:
        require(f.exists(), "缺少原报告")
    teacher = {}
    for name in ("extra", "no-feedback", "dagger", "branch"):
        folder = dr("smol-"+("aspire" if name in ("extra", "no-feedback") else "dagger"))/name
        teacher[name] = read(folder/"summary.json")["trials"]
    require(len(teacher["extra"]) == len(teacher["no-feedback"]) == len(teacher["dagger"]) == 32,
            "教师采集批次不完整")
    for a, b in zip(teacher["extra"], teacher["no-feedback"], strict=True):
        require(all(a[k] == b[k] for k in ("source_index", "bias_m", "empty_grasp", "lag")), "教师故障不配对")
    trains = read(budget/"comparison.json")
    shared = [p for p in (five/"score/E").rglob("*") if p.is_file() and not p.name.startswith(".")]
    require(len(shared) == 124 and all(file_hash(p) == file_hash(budget/p.relative_to(five)) for p in shared),
            "E 组复用文件有差异，不可直接合并")
    replay = read(budget/"long/replay.json")
    require(replay["identical"] and replay["mismatches"] == 0 and replay["max_prediction_error"] == 0,
            "未验证 E 组权重")
    initial, shifted = {}, {}
    for key in "ABCDEFGH":
        where = (five if key in "ABCDE" else budget)/"score"/key
        proof = verify_stable(read(where/"recheck.json"))
        val[key] = validation(five/key) if key in "ABCDE" else trains[key]["val"]
        if key in trains:
            require(val[key] == trains[key]["val"], "验证误差来源不符")
        steps = dict(F=5000, G=10000, H=20000).get(key, 1200)
        for mode, n in [("original", 14), ("shift", 8), ("lag", 8)]:
            for j in range(36, 36+n):
                folder = where/mode/f"ep_{j:03d}"
                raw = read(folder/"result.json")
                init = raw["initial_hash"]
                bank = initial if mode == "original" else shifted
                require(bank.setdefault(j, init) == init, "同位置的输入摘要不符")
                if mode == "lag":
                    base = where/"shift"/folder.name
                    require(read(base/"applied.json")[:103] == read(folder/"applied.json")[:103],
                            "受阻前 103 步动作不同")
                row = history_trial(root, where/mode, "series", key, mode, j, proof.get((mode, j)), steps)
                if key in trains:
                    t = next(v for v in trains[key]["tests"][mode] if v["index"] == j)
                    require(row["hit"] == t["success"] and len(row["path"]) == t["steps"]
                            and (not row["hit"] or row["stable"] == t["stable"]), "训练步数汇总有差异")
                trials.append(row)
    return trials, c, val, teacher, trains, sources, initial, shifted



def add_cadence(root, date, trials, c, original, shifted):
    folder = root/f"smol-cadence-{date}"
    with (folder/"trials.csv").open(encoding="utf-8-sig") as file:
        lines = list(csv.DictReader(file))
    require([len(c[key]) for key in ["rows", "repeat", "samples12", "baseline12"]] == [308, 224, 84, 0],
            "本版教材要求 308 个主测、224 个种子复测、84 个采样实验")
    positions = {}
    for row, rec in zip(c["rows"]+c["repeat"]+c["samples12"], lines, strict=True):
        m, layout, j = row["model"], row["layout"], row["index"]
        movie = folder/row["movie"]
        raw = read(movie.with_name("result.json"))
        require(rec["录像相对路径"] == row["movie"] and row["hit"] == bool(int(rec["首次入篮"]))
                and raw["success"] == row["hit"] and raw["steps"] == len(row["path"])
                and len(row["contacts"]) == len(row["path"]), "观察周期的逐回合记录不匹配")
        fp = raw["initial_hash"]
        if layout == "original":
            require(fp == original[j], "与五组的统一重置初始输入不同")
        else:
            require(positions.setdefault((layout, j), fp) == fp and fp != shifted.get(j), "偏移或摆位定义不匹配")
        values = {k: bool(row["hit"] and row["physical"][k]["released"]) for k in ("hold", "carry")}
        trials.append(dict(family="cadence", model=m.upper(), layout=layout, index=j, seed=row.get("seed", 42),
                           samples=row["samples"], mode=row["mode"], training=1200 if m == "r2" else 1600,
                           hit=row["hit"], stable=bool(row["stable"]), **values, early=row["raised100"],
                           peak=max(s[0] for s in row["path"]), requests=row["requests"],
                           path=[s[:3] for s in row["path"]], movie=movie.relative_to(root).as_posix()))
    require(len(positions) == 28 and len(set(list(original.values())+list(positions.values())
                                          +list(shifted.values()))) == 50, "重置后的摆位摘要数量不符")
    require(len(trials) == len({r["movie"] for r in trials}) == 912 and
            all((root/r["movie"]).is_file() for r in trials), "录像数量或路径不符")


def write_csv(out, trials):
    with (out/"episodes.csv.new").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["实验", "模型", "累计训练步数", "摆位集", "编号", "推理种子", "计划", "采样组数", "首次入篮",
                         "保持后持续入篮", "立即保持后放开并接触篮子", "继续后放开并接触篮子",
                         "动作数", "观察数", "峰值抬高厘米", "录像"])
        for r in trials:
            family = dict(rounds="历史四轮", series="示范及训练步数", cadence="观察周期及采样")[r["family"]]
            flags = [int(r[k]) if r[k] is not None else "" for k in METRICS]
            writer.writerow([family, r["model"], r["training"], LAYOUT[r["layout"]], r["index"], r["seed"],
                             r["mode"], r["samples"], *flags, len(r["path"]), len(r["requests"]),
                             round(r["peak"], 3), "../"+r["movie"]])
    (out/"episodes.csv.new").replace(out/"episodes.csv")



def figures(root, date, c):
    folder = root/f"smol-cadence-{date}"
    hero = next(r for r in c["samples12"] if r["seed"] == 31415 and r["layout"] == "new1" and r["index"] == 37)
    def original(i):
        return next(r for r in c["rows"] if r["layout"] == "original" and r["model"] == "r4"
                    and r["mode"] == "h4" and r["index"] == i)
    case, touch = original(41), original(38)
    require(round(case["path"][143][0], 1) == 16.7 and abs(case["full"]["path"][143][0]) < .05,
            "整块示例的抬升有变化")
    require(len(touch["path"]) == 175 and touch["physical"]["carry"]["suffix"] == 17, "核对入篮示例")
    pictures = {"cover": (folder/hero["movie"], 122, True),
                "plan": (folder/case["full"]["movie"], 144, True),
                "acted": (folder/case["movie"], 144, True)}
    for suffix, item in touch["physical"].items():
        pictures[suffix] = (folder/item["movie"], item["before"]+len(item["states"])-1, True)
    for mode in ("shift", "lag"):
        path = root/f"budget-{date}/score/H"/mode/"ep_040"
        ss = read(path/"trace.json")["steps"]
        require(ss[136]["action"][-1] > 0 > ss[137]["action"][-1] and
                round(100*math.dist(ss[137]["object"][:2], ss[137]["basket"][:2]), 1)
                == (5.0 if mode == "shift" else 10.6), "第 138 步对齐失败")
        pictures[mode] = (path/"rollout.mp4", 138, True)
    for k in (0, 65, 105, 164):
        pictures["seq"+str(k)] = (folder/hero["movie"], k, False)
    for label, sub in (("aspon", "extra"), ("aspoff", "no-feedback")):
        pictures[label] = (root/f"smol-aspire-{date}"/sub/"source_000/rollout.mp4", 100, True)
    return pictures


def lesson(root, date):
    trials, c, val, teacher, trains, sources, initial, shifted = source_data(root, date)
    add_cadence(root, date, trials, c, initial, shifted)
    for k, v in val.items():
        require(v["windows"] == 64 and 0 < v["xyz_mae"] < 1, f"{k} 验证窗口数量不符")
    original = [r for r in trials if r["family"] == "rounds"]
    abridged = {k: {name: d[name] for name in ("xyz_mae", "grip_sign")} for k, d in val.items()}
    rates = {k: v["coverage"] for k, v in trains.items()}
    teacher_counts = {k: sum(bool(t.get("success", t.get("hit"))) for t in v) for k, v in teacher.items()}
    causes = Counter(t["reason"] for t in teacher["dagger"])
    require(teacher_counts == {"extra": 32, "no-feedback": 2, "dagger": 31, "branch": 1}
            and causes == {"off_center": 11, "none": 8, "early_release": 5, "empty_grasp": 5, "low_lift": 3},
            "教师记录与当前讲义不符")
    require(len(original) == 56 and c["training"][-1]["sampling"]["dagger"] == 480, "续训抽样或原测试缺失")
    conditions = Counter(r["family"] for r in trials)
    require(conditions == {"rounds": 56, "series": 240, "cadence": 616}, "闭环计数不符")
    for r in trials:
        r["path"] = [[round(v, 2) for v in x] for x in r["path"]]
    data = dict(trials=trials, date=date, coverage=rates, val=abridged, training=c["training"],
                methods=NAMES, groups=GROUPS, layouts=LAYOUT,
                sources=[[label, p.relative_to(root).as_posix()] for label, p in sources])
    return data, c


def recap_links(root, date):
    """只在阶段报告、合订本和本地回放均在时显示第三篇入口。"""
    study = root / "recap-generalization-20261230"
    files = ("report.html", "watch.html", "handbook-880.pdf", "metadata/check-0880/interim.json")
    if date != "20261229" or not all((study / name).is_file() for name in files):
        return ""
    return ('<p class="note screen"><b>泛化复测</b>　'
            f'<a href="../{study.name}/report.html">880 回合阶段报告</a>　'
            f'<a href="../{study.name}/watch.html">同步回放三组录像</a>　'
            f'<a href="../{study.name}/handbook-880.pdf">三篇合订 PDF</a>'
            '　已配齐的 840 回合用于比较。</p>')


def build(out):
    match = re.fullmatch("study-([0-9]{8})", out.name)
    require(match, "请以 study-年月日 命名")
    date = match[1]
    root = out.parent
    data, c = lesson(root, date)
    out.mkdir(parents=True, exist_ok=True)
    content = (SRC/"book.html").read_text()
    followup = root / "colab-full-rl-20261230"
    links = ""
    if date == "20261229" and all((followup/file).is_file() for file in ("report.html", "watch.html")):
        combined = ('<a href="../colab-full-rl-20261230/handbook.pdf">两轮合订 PDF</a>　'
                    if (followup/"handbook.pdf").is_file() else "")
        links = ('<p class="note screen"><b>续篇</b>　'
                 + combined +
                 '<a href="../colab-full-rl-20261230/report.html">全量微调、PPO 和 RECAP 对照</a>　'
                 '<a href="../colab-full-rl-20261230/watch.html">逐帧看夹爪和奶酪 ↗</a>'
                 '　新一轮仿真单独统计。</p>')
    content = content.replace("{{FOLLOWUP_LINK}}", links + recap_links(root, date))
    paper = all((out/f"paper.{ext}").is_file() for ext in ("html", "pdf", "docx"))
    content = content.replace("{{PAPER_LINK}}", '<a href="paper.html">论文版</a>' if paper else "")
    files = ('<a href="paper.pdf" download>论文 PDF</a><a href="paper.docx" download>论文 Word</a>')
    content = content.replace("{{PAPER_FILES}}", files if paper else "")
    for code, file in (("STYLES", "book.css"), ("SCRIPT", "book.js")):
        content = content.replace("{{"+code+"}}", (SRC/file).read_text())
    content = content.replace("{{DATA}}", json.dumps(data, ensure_ascii=False, separators=(",", ":"),
                                                      allow_nan=False).replace("<", "\\u003c"))
    frames = {}
    for label, (p, t, full) in figures(root, date, c).items():
        key = "{{"+label+"}}"
        require(key in content, f"版面未引用图片 {label}")
        src = extract(p, t, full=full)
        frames[label] = dict(movie=p.relative_to(root).as_posix(), frame=t, full=full,
                             png_sha256=sha256(base64.b64decode(src.split(",")[1])).hexdigest())
        content = content.replace(key, src)
    require(not re.search(r"\{\{[A-Za-z0-9_-]+\}\}", content), "讲义有缺失字段")
    write_csv(out, data["trials"])
    metadata = dict(trials=len(data["trials"]), sources={u: file_hash(root/u) for _, u in data["sources"]},
                    frames=frames, shared_group="E", repeated_files=124, controlled_inputs=50)
    (out/"evidence.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    (out/"index.html.new").write_text(content, encoding="utf-8")
    (out/"index.html.new").replace(out/"index.html")
    print("已合并", len(data["trials"]), "个闭环回合，原始报告", len(data["sources"]), "份，录像帧", len(frames), "张")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    build(parser.parse_args().out)

