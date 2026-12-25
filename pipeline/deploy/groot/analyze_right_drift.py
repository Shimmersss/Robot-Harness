"""实验 F 离线诊断。只读现场记录和训练数据，无 ROS、推理或控制接口。

在仓库根目录执行 python -m pipeline.deploy.groot.analyze_right_drift <现场目录> <报告目录>。
角度均为 rad。按推理轮次比较，不把同一段内的预测步或下位机周期视作独立实验。
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

RIGHT = slice(13, 20)


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def training(root):
    clips = {}
    for ds in sorted(
        root.glob("kuavo-20261207-put-the-foam-block-in-the-box-*-v3-groot-v21")
    ):
        for ep in json.loads((ds / "meta/kuavo_source.json").read_text())["episodes"]:
            clip = ep["clip_id"]
            if clip in ("B2", "C5"):
                continue
            if clip in clips:
                raise ValueError(clip)
            (path,) = ds.glob("data/*/episode_%06d.parquet" % ep["episode_index"])
            table = pq.read_table(path, columns=["observation.state", "action"])
            q, a = [
                np.array(table[k].to_pylist(), float)[:, RIGHT]
                for k in table.column_names
            ]
            if q.shape != a.shape or not np.isfinite([q, a]).all():
                raise ValueError(path)
            clips[clip] = (q, a, ep["start_kind"] == "完整")
    if len(clips) != 13 or sum(len(q) for q, _, _ in clips.values()) != 3883:
        raise ValueError("未匹配 V0 训练集")
    return clips


def nearest(query, bank):
    squared = ((query[:, None, :] - bank[None, :, :]) ** 2).mean(axis=2)
    i = squared.argmin(axis=1)
    return i, np.sqrt(squared[np.arange(len(query)), i])


def observations(base, name):
    if name in ("B", "C"):
        (path,) = base.glob(
            "B-*/predictB01.jsonl" if name == "B" else "C-vla-ready/predictC02.jsonl"
        )
        log = read(path)
        states = {r["sample"]: r["state26"] for r in log if "sample" in r}
        predictions = [r for r in log if "prediction" in r]
        q = [states[r["prediction"]] for r in predictions]
    else:
        predictions = read(base / (name + "-exec") / "upper-01.jsonl")
        q = [r["state26"] for r in predictions]
        for r in predictions:
            if "arm_steps" in r:
                np.testing.assert_allclose(
                    np.array(r["arm_steps"])[:, 7:],
                    np.array(r["chunk"])[:, RIGHT],
                    atol=1e-6,
                )
    q = np.array(q)[:, RIGHT]
    a = np.array([r["chunk"] for r in predictions])[:, :4, RIGHT]
    if not np.isfinite(q).all() or not np.isfinite(a).all():
        raise ValueError(name)
    return q, a - q[:, None, :]


def forwarded(base, name, delta, q):
    # 日志抽样可能被重复记录。用全右臂七轴目标反查来源轮次，剔除锁定后的推理。
    rows = read(base / (name + "-exec") / "lower-01.jsonl")
    fw = [r for r in rows if r["decision"] == "forward"]
    cmd = q[:, None, :] + delta
    indices = set()
    for r in fw:
        matches = np.argwhere(np.abs(cmd - r["cmd_arm"][7:]).max(axis=2) < 1e-5)
        if len(matches) != 1:
            raise ValueError("放行指令无法唯一对应到推理步")
        indices.add(int(matches[0, 0]))
    if indices != set(range(len(indices))):
        raise ValueError("存在整轮未放行")
    return len(indices), fw


def describe(x):
    return dict(
        n=len(x),
        first=float(x[:, 0, 2].mean()),
        fourth=float(x[:, 3, 2].mean()),
        fourth_positive=int((x[:, 3, 2] > 0).sum()),
        r1_fourth=float(x[:, 3, 0].mean()),
    )


def variants(state, reference):
    """仅供输入敏感性分析。固定 R3 和其他轴，独立替换 R2/R5/R7。"""
    for mask in range(8):
        x = list(state)
        replaced = []
        for bit, axis in enumerate((2, 5, 7)):
            if mask & (1 << bit):
                x[13 + axis - 1] = float(reference[axis - 1])
                replaced.append(f"R{axis}")
        yield {"replace": replaced, "state26": x}


def prepare_inputs(folder, first_time, reference, out):
    # 用录包接收时间选放行前静止帧，非上位机原请求的精确图像。
    from rosbags.rosbag1 import Reader
    from rosbags.typesys import Stores, get_typestore

    state = read(folder / "upper-01.jsonl")[0]["state26"]
    profile = json.loads(
        (Path(__file__).parent / "profiles/foam-box-20261207.json").read_text()
    )
    topics = list(profile["camera_topics"].values())
    wanted = topics + ["/groot/state/arm"]
    store = get_typestore(Stores.ROS1_NOETIC)
    (path,) = folder.glob("*01-20261214.bag")
    groups = []
    out.mkdir(parents=True, exist_ok=True)
    with Reader(path) as bag:
        connections = [c for c in bag.connections if c.topic in wanted]
        for i, offset in enumerate((-1.5, -1.0, -0.5)):
            center = int((first_time + offset) * 1e9)
            closest = {}
            for c, t, raw in bag.messages(
                connections=connections,
                start=center - 100000000,
                stop=center + 100000000,
            ):
                if c.topic not in closest or abs(t - center) < abs(
                    closest[c.topic][0] - center
                ):
                    closest[c.topic] = (t, store.deserialize_ros1(raw, c.msgtype))
            if set(closest) != set(wanted):
                raise ValueError("缺少相机或手臂状态")
            q = closest["/groot/state/arm"][1].position
            err = float(np.max(np.abs(q - np.asarray(state)[np.r_[0:7, 13:20]])))
            if err > 0.01:
                raise ValueError(f"放行前静止状态偏差 {err}")
            images = {}
            for topic in topics:
                data = bytes(closest[topic][1].data)
                if not data.startswith(b"\xff\xd8"):
                    raise ValueError(topic)
                name = f"{i}_{topic.split('/')[1]}.jpg"
                (out / name).write_bytes(data)
                images[topic] = name
            groups.append(
                dict(
                    video_jpeg_files=images,
                    max_arm_error=err,
                    relative_s={
                        k: t * 1e-9 - first_time for k, (t, _) in closest.items()
                    },
                )
            )
    manifest = dict(
        offline_only=True,
        task=profile["task"],
        bag=path.name,
        frames=groups,
        reference="B6",
        variants=list(variants(state, reference)),
    )
    (out / "inputs.json").write_text(
        json.dumps(manifest, indent=2, allow_nan=False) + "\n"
    )


def analyze(base, root, out):
    clips = training(root)
    bank = np.vstack([q for q, _, _ in clips.values()])
    starts = {k: q[0] for k, (q, _, full) in clips.items() if full}
    if set(starts) != {"A2", "A3", "C2", "A4", "A6", "B6"}:
        raise ValueError("完整起点不匹配")
    initial = np.stack(list(starts.values()))
    limit = bank[:, 4].max()
    report = {
        "training_max_r5": limit,
        "start_min": initial.min(0).tolist(),
        "start_max": initial.max(0).tolist(),
    }
    logs = {k: observations(base, k) for k in "BCDE"}
    count = {}
    feedback = {}
    for k in "DE":
        q, d = logs[k]
        count[k], feedback[k] = forwarded(base, k, d, q)
    n = min(count.values())
    report["forwarded_rounds"] = count
    summaries = {}
    records = []
    for name, (q, d) in logs.items():
        size = n if name in count else len(q)
        q, d = q[:size], d[:size]
        j, dist = nearest(q, initial)
        _, all_dist = nearest(q, bank)
        summaries[name] = dict(
            **describe(d),
            q0=q[0].tolist(),
            r5_out=int((q[:, 4] > limit).sum()),
            nearest_start=list(starts)[j[0]],
            start_distance=[dist[0], dist[-1]],
            frame_distance=[all_dist[0], all_dist[-1]],
        )
        for i, x in enumerate(q):
            records.append(
                dict(
                    run=name,
                    round=i + 1,
                    **{f"R{k + 1}": v for k, v in enumerate(x)},
                    nearest_start=list(starts)[j[i]],
                    start_rmse=dist[i],
                    all_frame_rmse=all_dist[i],
                    **{f"R3_step{k + 1}": v for k, v in enumerate(d[i, :, 2])},
                )
            )
    report["groups"] = summaries
    # 同轮次对照：D/E 均在 R5 范围外，以及仅 E 回到范围内。
    qd, dd = logs["D"]
    qe, de = logs["E"]
    both_out = qd[:n, 4] > limit
    for tag, mask in [
        ("both_above", both_out & (qe[:n, 4] > limit)),
        ("E_inside", both_out & (qe[:n, 4] <= limit)),
    ]:
        idx = np.flatnonzero(mask)
        if not len(idx):
            raise ValueError(tag)
        report[tag] = dict(
            rounds=(idx + 1).tolist(),
            D=describe(dd[idx]),
            E=describe(de[idx]),
            E_minus_D_r5=float((qe[idx, 4] - qd[idx, 4]).mean()),
            E_minus_D_r3_step4=float((de[idx, 3, 2] - dd[idx, 3, 2]).mean()),
        )
    report["start_difference_max_DE"] = float(np.abs(qd[0] - qe[0]).max())
    for name, rows in feedback.items():
        sec = feedback["E"][-1]["t"] - feedback["E"][0]["t"]
        window = [r for r in rows if r["t"] - rows[0]["t"] <= sec + 1e-5]
        report[name + "_feedback"] = dict(
            seconds=window[-1]["t"] - window[0]["t"],
            displacement=(
                np.array(window[-1]["current_arm"])[7:] - window[0]["current_arm"][7:]
            ).tolist(),
        )
    # 首帧以及每条示范中与 E 起点最接近的四步窗口。只比较示范标签，不能当作同模型预测。
    compare = {}
    for k, (q, a, full) in clips.items():
        idx, dist = nearest(qe[:1], q[:-3])
        i = int(idx[0])
        compare[k] = dict(
            frame=i,
            rmse=dist[0],
            label_delta4=a[i + 3, 2] - q[i, 2],
            start_delta4=a[3, 2] - q[0, 2] if full else None,
        )
    for name in "DE":
        if summaries[name]["nearest_start"] != "B6":
            raise ValueError("最近完整起点变化")
        prepare_inputs(
            base / (name + "-exec"), feedback[name][0]["t"], starts["B6"], out / name
        )
    report["training_labels"] = compare
    out.mkdir(parents=True, exist_ok=True)
    with (out / "rounds.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    analyze(args.base, Path("datasets"), args.out)
