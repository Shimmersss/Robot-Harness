"""验证双视角视频并制作离线同步回放。每帧等于一个控制步。"""

import argparse
import json
from pathlib import Path

import av
from jinja2 import Environment, FileSystemLoader, StrictUndefined
import numpy as np

if __package__:
    from . import audit, catalog, contactmap, intervention
else:
    import audit
    import catalog
    import contactmap
    import intervention

HERE = Path(__file__).resolve().parent
HZ = 20


def first_run(mask, start=0, n=3):
    """返回第一组持续 n 步的起始动作编号，1 起计。"""
    if len(mask) - start < n:
        return None
    runs = np.convolve(mask[start:], np.ones(n, dtype=int), mode="valid")
    matches = np.flatnonzero(runs == n)
    return int(start + matches[0] + 1) if matches.size else None


def describe(row, positions, applied, hold):
    steps = row["steps"]
    if (
        positions.shape != (steps, 16)
        or applied.shape != (steps, 7)
        or hold.shape != (20 * int(row["success"]), 3)
    ):
        raise ValueError("回合与动作、观测或保持记录不匹配")
    grip = applied[:, 6]
    close = first_run(grip > 0)
    opened = first_run(grip < 0, close + 2) if close else None
    h = positions[:, 10]
    height = h - (np.max(h) - row["peak"])
    gap = np.abs(positions[:, 6] - positions[:, 7])
    # 只看水平方向，避免把抬升误当成离篮子更远。
    distance = np.linalg.norm(positions[:, 8:10] - positions[:, 11:13], axis=1)
    peak = int(np.argmax(h)) + 1
    # 物体几乎没有离桌时，不把浮点噪声标为一次抬升。
    marks = [
        ("闭爪", close),
        ("最高点", peak if row["peak"] >= 0.005 else None),
        ("开爪", opened),
        ("命中" if row["success"] else "结束", steps),
    ]
    return dict(
        steps=steps,
        end=steps + len(hold),
        success=row["success"],
        stable=row["stable"],
        released=row["released"],
        peak=round(100 * row["peak"], 1),
        events=sorted([[k, t] for k, t in marks if t], key=lambda x: x[1]),
        height=np.round(height * 1000).astype(int).tolist(),
        gap=np.round(gap * 1000).astype(int).tolist(),
        distance=np.round(distance * 1000).astype(int).tolist(),
        # -1、0、1 对应打开、保持、合拢的控制指令。实际开度由关节测量。
        grip=np.sign(grip).astype(int).tolist(),
        hold=hold.astype(int).tolist(),
        index=row["index"],
        offset=np.round(np.array(row["offset"]) * 1000).astype(int).tolist(),
    )


def clip(root, key, verify):
    src = root / "results" / (key + ".npz")
    path = root / "movie" / (key + ".mp4")
    row = audit.read(src.with_suffix(".json"))
    proof = audit.read(path.with_suffix(".json"))
    audit.require(
        all(
            row[k] == proof[k]
            for k in ("movie_sha256", "index", "steps", "seed", "success", "released")
        )
        and path.stat().st_size == proof["size"]
        and proof["fps"] == HZ,
        "视频与轨迹不匹配",
    )
    with np.load(src, allow_pickle=False) as z:
        item = describe(row, z["positions"], z["applied"], z["settle"])
    audit.require(item["end"] + 1 == proof["frames"], "视频帧数错误")
    if verify:
        audit.require(audit.sha(path) == proof["video_sha256"], "视频摘要不匹配")
        with av.open(str(path)) as media:
            v = media.streams.video[0]
            audit.require(
                (v.frames, v.width, v.height, v.average_rate, v.codec_context.name)
                == (item["end"] + 1, 1024, 512, HZ, "h264")
                and not media.streams.audio,
                "视频编码不匹配",
            )
    item["src"] = path.relative_to(root).as_posix()
    return item, row["initial_hash"], proof


def teaching(root, examples):
    """把自主样本、四折价值估计和训练抽样逐条接起来。"""
    src = root / "results"
    with np.load(src / "value/labeled.npz") as raw:
        d = {
            k: raw[k]
            for k in (
                "kind",
                "source",
                "start",
                "length",
                "success",
                "cost",
                "terminal",
                "nxt",
                "state",
                "value",
                "advantage",
                "positive",
            )
        }
    with np.load(src / "value/schedule.npz") as draw:
        plan, markers = draw["plan"], draw["markers"]
    secondary = (src / "calibration/schedule.npz").is_file()
    if secondary:
        with (
            np.load(src / "calibration/labeled.npz") as other,
            np.load(src / "calibration/schedule.npz") as draw,
        ):
            audit.require(
                np.array_equal(d["advantage"], other["advantage"])
                and np.array_equal(plan, draw["plan"]),
                "教学样本的基准计划不同",
            )
            labels_b = other["positive"]
            markers_b = draw["markers"]
    autonomous = d["kind"] == 1
    indices = np.flatnonzero(autonomous & (d["start"] == 0))
    audit.require(len(indices) == 64, "教学轨迹对应的训练回合数错误")
    for key, item in examples.items():
        begin = indices[int(key)]
        with np.load(src / "experience" / (key + ".npz")) as sample:
            rows = begin + np.arange(len(sample["starts"]))
            audit.require(
                np.all(autonomous[rows])
                and np.all(d["source"][rows] == item["index"])
                and np.all(d["length"][rows] == item["steps"])
                and np.all(d["success"][rows] == item["success"])
                and np.array_equal(d["start"][rows], sample["starts"])
                and np.array_equal(d["state"][rows], sample["states"]),
                "优势记录和自主采样不一致",
            )
            np.testing.assert_allclose(d["cost"][rows], sample["rewards"], atol=1e-10)
        item["lessons"] = []
        for ix in rows:
            shown = markers[plan == ix]
            nextvalue = 0 if d["terminal"][ix] else d["value"][d["nxt"][ix]]
            item["lessons"].append(
                dict(
                    start=int(d["start"][ix]),
                    end=min(int(d["start"][ix]) + 32, item["steps"]),
                    value=float(d["value"][ix]),
                    next=float(nextvalue),
                    reward=float(d["cost"][ix]),
                    adv=float(d["advantage"][ix]),
                    positive=bool(d["positive"][ix]),
                    shown=int(np.count_nonzero(shown)),
                    dropped=int(np.count_nonzero(shown == 0)),
                )
            )
            if secondary:
                second = markers_b[plan == ix]
                item["lessons"][-1].update(
                    positiveB=bool(labels_b[ix]),
                    shownB=int(np.count_nonzero(second)),
                    droppedB=int(np.count_nonzero(second == 0)),
                )
    success, failure = (autonomous & (d["success"] == y) for y in (True, False))
    return {
        "alt": float(np.quantile(d["advantage"][autonomous], 0.60))
        if secondary
        else None,
        "threshold": float(np.quantile(d["advantage"][autonomous], 0.3)),
        "success": [int(d["positive"][success].sum()), int(success.sum())],
        "failure": [int(d["positive"][failure].sum()), int(failure.sum())],
    }


def render(root, names, groups, final=False):
    if not (root / "movie/examples/009.mp4").exists() and not final:
        return None
    data, ref, proofs = {}, {}, {}
    for name in names:
        tag = "test_" + name
        folder = root / "movie" / tag
        count = sum(len(x) for x in audit.CONDITIONS.values())
        if len(list(folder.glob("*/*.mp4"))) != count and not final:
            continue
        data[name] = {}
        for g, ids in audit.CONDITIONS.items():
            data[name][g] = {}
            for i in ids:
                key = f"{tag}/{g}/{i:03d}"
                rec, fingerprint, proof = clip(root, key, final)
                audit.require(
                    ref.setdefault((g, i), fingerprint) == fingerprint
                    and rec["index"] == i
                    and proof["scene"] == g,
                    "配对的初态或组别不同",
                )
                data[name][g][i] = rec
                proofs[key] = proof
    examples = {}
    for k in ("009", "000", "008"):
        key = "examples/" + k
        examples[k], _, proofs[key] = clip(root, key, final)
        row = audit.read(root / "results" / (key + ".json"))
        audit.require(
            row["exact_physics"]
            and row["exact_contacts"]
            and row["checked_inputs"] == row["decisions"]
            and row["split"] == "train",
            "教学样本重放检查不完整",
        )
    lessons = (
        teaching(root, examples)
        if final
        or all(
            (root / "saved" / (stage + ".ok")).exists()
            for stage in ("experience", "value")
        )
        else None
    )
    n = len(proofs) - len(examples)
    films = catalog.read(root, proofs, final)
    all_clips = [
        row
        for arm in data.values()
        for condition in arm.values()
        for row in condition.values()
    ] + list(examples.values())
    contacts = contactmap.attach(root, all_clips, proofs, final)
    contrasts = intervention.collect(root, final)
    for trial in contrasts:
        if trial["model"] in data:
            data[trial["model"]]["lag"][trial["initial"]]["intervention"] = trial
    summary = {
        "tests": n,
        "training": len(examples),
        "disturbance": intervention.summary(contrasts),
        "contacts": contacts,
        "films": [
            dict(
                file=f["src"],
                seconds=f["seconds"],
                chapters=len(f["parts"]),
                sha256=audit.sha(root / f["src"]) if final else None,
            )
            for f in films
        ],
        "frames": sum(p["frames"] for p in proofs.values()),
        "bytes": sum(p["size"] for p in proofs.values()),
        "max_displacement_mm": max(
            p["max_object_time_difference_m"] * 1000 for p in proofs.values()
        ),
        "max_camera_mae": np.concatenate([p["input_distance"] for p in proofs.values()])
        .max(axis=0)
        .tolist(),
    }
    if final:
        audit.require(set(names) == set(audit.NAMES) and n == 484, "评测录像缺失")
        (root / "movies.json").write_text(
            json.dumps(dict(summary=summary, clips=proofs), allow_nan=False, indent=2)
        )
    env = Environment(
        loader=FileSystemLoader(HERE), autoescape=True, undefined=StrictUndefined
    )
    env.policies["json.dumps_kwargs"] = {
        "ensure_ascii": False,
        "allow_nan": False,
        "separators": (",", ":"),
    }
    text = env.get_template("watch.jinja").render(
        films=films,
        highlights=audit.read(root / "highlights.json")
        if (root / "highlights.json").is_file()
        else [],
        paired=(root / "paired.mp4").is_file(),
        lessons=lessons,
        css=(HERE / "watch.css").read_text(),
        js=(HERE / "watch.js").read_text(),
        n=n,
        final=final,
        groups=groups,
        names=names,
        data=data,
        examples=examples,
        summary=summary,
    )
    tmp = root / "watch.html.tmp"
    tmp.write_text(text)
    tmp.replace(root / "watch.html")
    return summary


if __name__ == "__main__":
    from report import GROUPS, NAMES

    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--final", action="store_true")
    args = p.parse_args()
    print(render(args.root, NAMES, GROUPS, args.final))
