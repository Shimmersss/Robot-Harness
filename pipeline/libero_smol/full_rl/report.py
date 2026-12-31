"""从取回的证据生成独立离线报告，缺失的实验保持空白。"""

import argparse
import base64
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path
import re

import av
from jinja2 import Environment, FileSystemLoader, StrictUndefined
import numpy as np
from PIL import Image

if __package__:
    from . import audit, diagnostics, signals, watch
else:
    import audit
    import diagnostics
    import signals
    import watch

HERE = Path(__file__).resolve().parent
CST = timezone(timedelta(hours=8))
GROUPS = {
    "original": "原始摆位",
    "shift": "平移",
    "lag": "平移受阻",
    "fresh": "新平移",
}
SCOPE = {"head": "动作头", "lora": "LoRA", "full": "全量"}
NAMES = {"head": "仅动作头监督", "full": "全量监督"}
for arm in audit.BRANCHES:
    m, s = arm.split("_")
    NAMES[arm] = ("RECAP A" if m == "recap" else m.upper()) + " · " + SCOPE[s]
for s in audit.SCOPES:
    NAMES["cal_" + s] = "RECAP B · " + SCOPE[s]
CATEGORY = {
    "vision": "视觉编码器",
    "connector": "视觉连接层",
    "language": "语言主干",
    "expert": "动作专家",
    "projection": "状态与动作映射",
}


def num(v):
    return f"{v:,}"


def rate(x, digits=1):
    return f"{x * 100:.{digits}f}%"


def pp(x):
    return f"{x:+.1f}" if x else "0.0"


def ts(t):
    return datetime.fromtimestamp(t, CST).strftime("%m 月 %d 日 %H:%M")


def duration(s):
    mins = int(round(s / 60))
    return f"{mins // 60} 小时 {mins % 60} 分钟" if mins >= 60 else f"{mins} 分钟"


def still(video, step):
    if not video.is_file():
        return None
    with av.open(str(video)) as stream:
        for i, frame in enumerate(stream.decode(video=0)):
            if i == step:
                buf = BytesIO()
                frame.to_image().save(buf, format="JPEG", quality=92)
                return (
                    "data:image/jpeg;base64,"
                    + base64.b64encode(buf.getvalue()).decode()
                )
    raise ValueError("录像不完整")


def film_stills(root, name="plate"):
    file = root / (name + ".json")
    if file.exists():
        item = audit.read(file)
    elif name != "plate":
        return None
    else:
        item = {
            "titles": ["初态 8 · 夹住奶酪", "初态 12 · 抓空"],
            "clips": ["examples/009", "examples/000"],
            "at": 80,
            "read": "这两条是同一监督模型在不同训练起点的自主采样。第 80 步，两侧都在合爪。左侧夹指间距约 42 毫米，奶酪抬高 11.4 厘米。右侧间距约 2 毫米，物体仍在桌面。",
        }
    item["images"] = [
        still(root / "movie" / (k + ".mp4"), item["at"]) for k in item["clips"]
    ]
    return item


def curves(stats):
    series = {}
    for k, rows in stats.items():
        series[k] = [(r["step"], r["loss"]) for r in rows if "loss" in r]
    high = 2.5
    left, top, w, h = 52, 10, 660, 168
    layers = []

    def xy(x, y):
        return left + w * x / 1200, top + h * (1 - y / high)

    for i in range(6):
        x, y = xy(0, i * 0.5)
        layers.append(
            f'<path d="M{x} {y}h{w}" stroke="#dfe3df"/><text x="{x - 10}" y="{y + 4}" text-anchor="end">{i / 2:.1f}</text>'
        )
    for i in range(0, 1201, 200):
        x, y = xy(i, 0)
        layers.append(f'<text x="{x}" y="{y + 21}" text-anchor="middle">{i}</text>')
    for name, points in series.items():
        if not points:
            continue
        color = "#19735e" if name == "full" else "#aa542a"
        poly = " ".join(f"{x:.2f},{y:.2f}" for x, y in (xy(*item) for item in points))
        x, y = xy(*points[-1])
        layers.append(
            f'<polyline points="{poly}" stroke="{color}" stroke-width="2.7" stroke-linejoin="round" fill="none"/>'
        )
        layers.append(f'<circle cx="{x}" cy="{y}" r="4" fill="{color}"/>')
        for step, score in points:
            x, y = xy(step, score)
            layers.append(
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="transparent"><title>{NAMES[name]} · 第 {step} 步 · {score:.4f}</title></circle>'
            )
    return (
        '<svg role="img" aria-label="监督训练损失，横轴步数，纵轴损失" viewBox="0 0 746 206">'
        + "".join(layers)
        + "</svg>"
    )


def timeline(root, name, row):
    i = row["index"]
    group = row["test"]
    source = root / "results" / ("test_" + name) / group / f"{i:03d}.npz"
    if not source.exists():
        return {}
    folder = root / "frames"
    folder.mkdir(exist_ok=True)
    file = folder / f"{name}-{group}-{i}.webp"
    with np.load(source) as z:
        if not file.exists() or file.stat().st_mtime < source.stat().st_mtime:
            frames = z["frames"]
            strip = np.concatenate(
                [np.concatenate(pair, axis=1) for pair in frames], axis=0
            )
            Image.fromarray(strip).save(file, "WEBP", quality=86, method=3)
        v = z["positions"]
        z0 = float(v[:, 10].max() - row["peak"])
        return {
            "img": "frames/" + file.name,
            "video": (
                root / "movie" / ("test_" + name) / group / f"{i:03d}.mp4"
            ).is_file(),
            "height": np.round((v[:, 10] - z0) * 100, 2).tolist(),
            "width": np.round(np.abs(v[:, 6] - v[:, 7]) * 1000, 1).tolist(),
        }


def paired_summary(evaluations):
    result = []
    for method in (*audit.METHODS, "cal"):
        left = method + "_head"
        right = method + "_full"
        if left not in evaluations or right not in evaluations:
            continue
        for condition in GROUPS:
            row = dict(
                method={"recap": "RECAP A", "cal": "RECAP B", "ppo": "PPO"}[method],
                group=condition,
            )
            for criterion in ("success", "released"):
                a, b = (
                    [q[criterion] for q in evaluations[arm][condition].values()]
                    for arm in (left, right)
                )
                data = audit.pair(a, b)
                data.update(
                    plus=[
                        i
                        for i, u, v in zip(
                            audit.CONDITIONS[condition], a, b, strict=True
                        )
                        if not u and v
                    ],
                    minus=[
                        i
                        for i, u, v in zip(
                            audit.CONDITIONS[condition], a, b, strict=True
                        )
                        if u and not v
                    ],
                )
                row[criterion] = data
            result.append(row)
    return result


def compare_methods(evaluations):
    rows = []
    for s in audit.SCOPES:
        ppo = "ppo_" + s
        if ppo not in evaluations:
            continue
        for condition in ["original", "fresh"]:
            source = [x["released"] for x in evaluations[ppo][condition].values()]
            row = dict(scope=s, group=condition, n=len(source), baseline=sum(source))
            for key in ("recap", "cal"):
                other = key + "_" + s
                if other not in evaluations:
                    row[key] = None
                    continue
                target = [x["released"] for x in evaluations[other][condition].values()]
                row[key] = audit.pair(source, target)
            rows.append(row)
    return rows


def compare_settings(evaluations):
    result = []
    for s in audit.SCOPES:
        a, b = "recap_" + s, "cal_" + s
        for g in GROUPS:
            out = dict(scope=s, group=g, left=a, right=b)
            for k in (a, b):
                rows = list(evaluations[k][g].values()) if k in evaluations else []
                out[k] = (
                    dict(
                        success=sum(x["success"] for x in rows),
                        released=sum(x["released"] for x in rows),
                    )
                    if rows
                    else None
                )
            if a in evaluations and b in evaluations:
                for target in ("success", "released"):
                    scores = [
                        [v[target] for v in evaluations[k][g].values()] for k in (a, b)
                    ]
                    out[target] = audit.pair(*scores)
            result.append(out)
    return result


def inspect(root, final):
    r = root / "results"
    history = audit.lines(root / "history.jsonl")
    params = audit.read(r / "full/settings.json")
    resume = audit.lines(root / "meter.jsonl")
    stamp = float((root / "metadata/epoch.txt").read_text())
    start = next(x for x in resume if x.get("assigned"))
    meter = next(x for x in resume if x.get("phase") == "assigned")
    t0 = datetime.fromisoformat(start["at"]).timestamp()
    last = next((x for x in reversed(resume) if x.get("phase") == "released"), None)
    t1 = datetime.fromisoformat(last["at"]).timestamp() if last else stamp
    cost = dict(
        cu_h=meter["cu_h"],
        begin=ts(t0),
        end=ts(t1),
        elapsed=duration(t1 - t0),
        estimate=(t1 - t0) / 3600 * meter["cu_h"],
        balance=resume[0]["balance"],
        after=last["balance"] if last else None,
        live=not last,
    )
    if history[-1].get("included") == "additional" and history[-1]["state"] == "done":
        begin = max(e["epoch"] for e in history if e.get("state") == "additional")
        seconds = history[-1]["epoch"] - begin
        cost["extra_time"] = duration(seconds)
        cost["extra_cu"] = seconds / 3600 * meter["cu_h"]
    if final:
        audit.audit(r, True, root)
    sft = {
        k: audit.lines(r / k / "metrics.jsonl")
        for k in ("head", "full")
        if (r / k / "metrics.jsonl").exists()
    }
    test = {}
    counts = {}
    progress = {}
    online = {}
    activity = {}
    arrivals = {e["stage"]: e["epoch"] for e in history if e.get("state") == "start"}
    elapsed = {
        e["stage"]: e["elapsed"] for e in history if e.get("state") == "computed"
    }
    elapsed.update(
        {
            k: seq[-1]["elapsed_s"]
            for k, seq in sft.items()
            if seq and seq[-1]["step"] == 1200
        }
    )
    for name in NAMES:
        parts = r / name
        path = r / ("test_" + name) / "episodes.json"
        if (parts / "settings.json").exists():
            metadata = audit.read(parts / "settings.json")
            activity[name] = dict(
                count=metadata.get("trainable", metadata.get("updated")),
                file_mib=(
                    audit.read(parts / "weights.json")["bytes"] / (1024 * 1024)
                    if (parts / "weights.json").is_file()
                    else None
                ),
                peak=None,
                changed=None,
                active=None,
            )
            if (parts / "grad-1.json").exists():
                grad = audit.read(parts / "grad-1.json")["groups"]
                activity[name]["active"] = sum(
                    q.get("gradient_tensors_numel", 0) for q in grad.values()
                )
            if (parts / "change.json").exists():
                changes = audit.read(parts / "change.json")["groups"]
                activity[name]["changed"] = sum(
                    q.get("changed_scalars", 0) for q in changes.values()
                )
        if name in sft:
            progress[name] = f"{sft[name][-1]['step']:,} / 1,200 步"
            activity[name]["peak"] = max(r["peak_mib"] for r in sft[name])
        elif (parts / "progress.jsonl").exists():
            online[name] = audit.lines(parts / "progress.jsonl")
            q = online[name][-1]
            activity[name]["peak"] = max(r["peak_mib"] for r in online[name])
            if (parts / "completed.json").exists():
                activity[name]["peak"] = max(
                    activity[name]["peak"],
                    audit.read(parts / "completed.json")["peak_mib"],
                )
            progress[name] = (
                f"{q['cycle']} / 8 轮" if "cycle" in q else f"{q['step']} / 128 步"
            )
        elif name in arrivals:
            progress[name] = "已启动"
        else:
            progress[name] = "等待训练"
        if not path.exists():
            continue
        if final and not (root / "saved" / ("test_" + name + ".ok")).exists():
            raise ValueError("缺少已核验的回合包")
        rows = audit.read(path)
        require = tuple(
            (g, i) for g, indices in audit.CONDITIONS.items() for i in indices
        )
        if tuple((v["test"], v["index"]) for v in rows) != require:
            raise ValueError("回合数不符")
        test[name] = {group: {} for group in GROUPS}
        for v in rows:
            q = {
                k: v[k]
                for k in (
                    "success",
                    "released",
                    "steps",
                    "stable",
                    "peak",
                    "initial_hash",
                )
            }
            q.update(timeline(root, name, v))
            test[name][v["test"]][v["index"]] = q
        counts[name] = {
            g: {
                k: sum(int(q[k]) for q in series.values())
                for k in ["success", "released", "stable"]
            }
            for g, series in test[name].items()
        }
        progress[name] = (
            "已复核"
            if (root / "saved" / ("test_" + name + ".ok")).exists()
            else "已评测"
        )
    for arm in test:
        for g in GROUPS:
            for i, row in test[arm][g].items():
                if row["initial_hash"] != test["full"][g][i]["initial_hash"]:
                    raise ValueError("跨组初态不一致")
    gradient = audit.read(r / "full/grad-1.json")["groups"]
    updates = (
        audit.read(r / "full/change.json")["groups"]
        if (r / "full/change.json").exists()
        else {}
    )
    selection = (
        audit.read(r / "value/value.json")
        if (r / "value/value.json").exists()
        else None
    )
    experience = (
        audit.read(r / "experience/episodes.json")
        if (r / "experience/episodes.json").exists()
        else []
    )
    validations = [
        dict(method=k, step=j["step"], **j["validation"])
        for k, logs in sft.items()
        for j in logs
        if "validation" in j
    ]
    for row in validations:
        with np.load(r / row["method"] / f"eval-{row['step']}.npz") as val:
            grip = val["truth"][:, :, 6] > 0
            wrong = (val["pred"][:, :, 6] > 0) != grip
            near = np.zeros_like(wrong)
            for ex, t in np.argwhere(np.diff(grip, axis=1)):
                near[ex, max(t - 1, 0) : t + 3] = True
            row.update(
                misses=int(wrong.sum()),
                near_wrong=int((wrong & near).sum()),
                near_total=int(near.sum()),
                total=int(wrong.size),
            )
    verified = audit.read(root / "audit.json") if final else {}
    flips = None
    origins = {}
    if (r / "calibration/schedule.npz").is_file():
        with (
            np.load(r / "value/schedule.npz") as old,
            np.load(r / "calibration/schedule.npz") as new,
            np.load(r / "value/labeled.npz") as sets,
        ):
            before, after = old["markers"], new["markers"]
            audit.require(np.array_equal(old["plan"], new["plan"]), "两套抽样不匹配")
            for name, markers in (("A", before), ("B", after)):
                by_source = signals.source_counts(sets["kind"], old["plan"], markers)
                shown = [row[0] for row in by_source]
                audit.require(sum(shown) > 0, "未抽到正条件")
                origins[name] = dict(counts=by_source, positive=shown, total=sum(shown))
            flips = {
                key: int(((before == a) & (after == b)).sum())
                for key, a, b in [
                    ("relabel", 1, -1),
                    ("hide_positive", 1, 0),
                    ("hide_negative", -1, 0),
                ]
            }
            audit.require(
                sum(flips.values()) == int((before != after).sum()), "标记流向不符"
            )
    backbone = {}
    for k in ("ppo_full", "recap_full", "cal_full"):
        if (root / "saved" / (k + ".ok")).is_file():
            groups = audit.read(r / k / "change.json")["groups"]
            backbone[k] = {
                key: groups[key].get("changed_scalars", 0) for key in CATEGORY
            }
    return dict(
        final=final,
        date=ts(t1 if final else stamp),
        cost=cost,
        recorded=ts(stamp),
        params=params,
        sft=sft,
        loss_chart=curves(sft),
        progress=progress,
        full_step=sft["full"][-1]["step"],
        test=test,
        counts=counts,
        online=online,
        comparison=paired_summary(test),
        cross=compare_methods(test),
        profiles=compare_settings(test),
        primary=audit.PRIMARY,
        alt=audit.read(r / "calibration/calibration.json")
        if (r / "calibration/calibration.json").exists()
        else None,
        scopes=SCOPE,
        names=NAMES,
        groups=GROUPS,
        indices=audit.CONDITIONS,
        methods=audit.METHODS,
        grad=gradient,
        changed=updates,
        category=CATEGORY,
        backbone=backbone,
        flips=flips,
        origins=origins,
        activity=activity,
        elapsed=elapsed,
        examples=experience,
        critic=selection,
        open_loop=validations,
        hero=still(root.parent / "five-20261229/set/E/0000/views.mp4", 101),
        camera=audit.read(r / "cameras/proof.json"),
        motion_n=sum(len(x) for arm in test.values() for x in arm.values()),
        verified=verified,
    )


def render(root, final=False):
    context = inspect(root, final)
    context["videos"] = watch.render(root, NAMES, GROUPS, final)
    context["paired"] = (root / "paired.mp4").is_file()
    context["finish"] = (root / "finish.mp4").is_file()
    context["modes"], records = diagnostics.collect(root, final)
    releases = [
        r for r in records if r["released"] and r["table_contact_last10"] is not None
    ]
    context["checked_releases"] = len(releases)
    context["table_flags"] = [r for r in releases if r["table_contact_last10"]]
    for row in context["table_flags"]:
        item = context["test"][row["model"]][row["condition"]][row["initial"]]
        item["table_tail"] = row["table_contact_last10"]
    context["movement"] = diagnostics.motion_change(records)
    context["worked"] = None
    if "recap_head" in context["test"]:
        first, second = (
            context["test"][arm]["original"] for arm in ("full", "recap_head")
        )
        ids = list(audit.CONDITIONS["original"])
        before, after = ([data[i]["released"] for i in ids] for data in (first, second))
        context["worked"] = dict(
            **audit.pair(before, after),
            outcomes=[
                (i, int(b) - int(a), a and b)
                for i, a, b in zip(ids, before, after, strict=True)
            ],
        )
    context["plate"] = film_stills(root)
    context["cover"] = film_stills(root, "cover")
    context["buckets"] = diagnostics.LABELS
    context["threshold"] = signals.details(root)
    context["ppo_demo"] = signals.ppo_example(root)
    context["ppo_signs"] = {
        scope: signals.terminal_signs(root, "ppo_" + scope) for scope in audit.SCOPES
    }
    context["film"] = next(
        (n for n in ("lesson.mp4", "intro.mp4") if (root / n).is_file()), None
    )
    context["has_ppo"] = any(k.startswith("ppo_") for k in context["online"])
    env = Environment(
        loader=FileSystemLoader(HERE), autoescape=True, undefined=StrictUndefined
    )
    env.filters.update(number=num, percent=rate, pp=pp, duration=duration)
    env.policies["json.dumps_kwargs"] = {
        "ensure_ascii": False,
        "allow_nan": False,
        "separators": (",", ":"),
    }
    context["css"] = (HERE / "report.css").read_text()
    context["js"] = (HERE / "report.js").read_text()
    context["findings"] = (
        (root / "findings.html").read_text()
        if final and (root / "findings.html").is_file()
        else ""
    )
    context["profile_findings"] = (
        (root / "profile_findings.html").read_text()
        if final and (root / "profile_findings.html").is_file()
        else ""
    )
    cover_clip = root / "movie/test_recap_full/fresh/042.mp4"
    context["handbook"] = (
        cover_clip.is_file() and (root.parent / "study-20261229/report.pdf").is_file()
    )
    if context["handbook"]:
        (root / "staging").mkdir(exist_ok=True)
        frames = [still(cover_clip, t) for t in (72, 128, 196)]
        (root / "staging/front.html").write_text(
            env.get_template("handbook.jinja").render(frames=frames)
        )
    text = env.get_template("report.jinja").render(**context)
    if re.search(r"/Users/|/content/|\.ssh/|\d{1,3}(?:\.\d{1,3}){3}:\d+", text):
        raise ValueError("报告含本机标识")
    dst = root / "report.html"
    tmp = dst.with_suffix(".html.tmp")
    tmp.write_text(text)
    tmp.replace(dst)
    print("报告已生成", context["full_step"], context["motion_n"], dst.stat().st_size)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("--final", action="store_true")
    args = cli.parse_args()
    render(args.root, args.final)
