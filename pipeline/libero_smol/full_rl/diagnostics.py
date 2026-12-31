"""按观测值描述失误发生的阶段，保留连续量供修改分界后复算。"""

import csv
from pathlib import Path
import numpy as np

if __package__:
    from . import audit, watch
else:
    import audit
    import watch

LABELS = {
    "low": "未抬高 2 cm",
    "partial": "抬高 2–10 cm",
    "moved": "抬高 ≥10 cm",
    "contact": "仅命中",
    "released": "稳定放手",
}


def bucket(peak, success, released):
    if released:
        if not success:
            raise ValueError("未命中却放手")
        return "released"
    if success:
        return "contact"
    if peak < 0.02:
        return "low"
    return "partial" if peak < 0.10 else "moved"


def measures(root, arm, row):
    number = row["index"]
    key = f"test_{arm}/{row['test']}/{number:03d}"
    path = root / "results" / (key + ".npz")
    with np.load(path) as z:
        p = z["positions"]
        cmd = z["applied"][:, 6]
        hold = z["settle"]
        first = z["means"][0].astype(np.float64)
        state = z["states"][0]
    reference = root / "results/test_full" / row["test"] / f"{number:03d}.npz"
    with np.load(reference) as z:
        delta = np.abs(first - z["means"][0].astype(np.float64))
        audit.require(
            np.array_equal(state, z["states"][0]) and delta.shape == (32, 7),
            "相同起点的动作块不匹配",
        )
    close = watch.first_run(cmd > 0)
    opened = watch.first_run(cmd < 0, close + 2) if close else None
    gap = np.abs(p[:, 6] - p[:, 7])
    height = p[:, 10] - (p[:, 10].max() - row["peak"])
    distance = np.linalg.norm(p[:, 8:10] - p[:, 11:13], axis=1)
    touches = hold[-10:].sum(axis=0)

    def first(mask):
        indices = np.flatnonzero(mask)
        return int(indices[0]) + 1 if len(indices) else None

    return dict(
        model=arm,
        condition=row["test"],
        initial=number,
        steps=row["steps"],
        success=int(row["success"]),
        released=int(row["released"]),
        class_name=bucket(row["peak"], row["success"], row["released"]),
        first_block_mae=float(delta.mean()),
        close=close,
        opened=opened,
        lift_2cm=first(height >= 0.02),
        lift_10cm=first(height >= 0.10),
        peak_cm=round(100 * row["peak"], 4),
        peak_step=int(np.argmax(height)) + 1 if row["peak"] >= 0.005 else None,
        width_step80_mm=round(1000 * gap[79], 2) if len(gap) >= 80 else None,
        final_xy_cm=round(100 * distance[-1], 3),
        closest_xy_cm=round(100 * distance.min(), 3),
        basket_contact_last10=int(touches[1]) if len(hold) else None,
        finger_contact_last10=int(touches[2]) if len(hold) else None,
        goal_last10=int(touches[0]) if len(hold) else None,
        video=f"movie/{key}.mp4",
    )


def table_contacts(clip, steps, success):
    """统计保持末段的桌面接触，仅用于事后诊断。未命中时没有保持段。"""
    if clip is None or not success:
        return None
    masks = clip["objects"]
    audit.require(len(masks) == 1 + steps + 20, "帧末接触与保持期长度不符")
    return sum(bool(int(v, 16) & 4) for v in masks[-10:])


def collect(root: Path, final=False):
    totals, records = {}, []
    path = root / "contacts.json"
    clips = audit.read(path)["clips"] if path.exists() else {}
    for model in audit.NAMES:
        if not (root / "saved" / ("test_" + model + ".ok")).exists():
            if final:
                raise ValueError("缺少评测组 " + model)
            continue
        table = {}
        for g, ids in audit.CONDITIONS.items():
            table[g] = {key: 0 for key in LABELS}
        items = audit.read(root / "results" / ("test_" + model) / "episodes.json")
        unique = [r["initial_hash"] for r in items if r["test"] != "lag"]
        audit.require(len(unique) == len(set(unique)) == 36, "初始观测重复")
        for r in items:
            sample = measures(root, model, r)
            key = f"test_{model}/{r['test']}/{r['index']:03d}"
            clip = clips.get(key)
            if final:
                audit.require(
                    clip is not None and clip["states"] == r["movie_sha256"],
                    "接触记录缺失或错位",
                )
            sample["table_contact_last10"] = table_contacts(
                clip, r["steps"], r["success"]
            )
            table[sample["condition"]][sample["class_name"]] += 1
            records.append(sample)
        for g, ids in audit.CONDITIONS.items():
            if sum(table[g].values()) != len(ids):
                raise ValueError("分组诊断缺少回合")
        totals[model] = table
    if final:
        with (root / "diagnostics.csv").open("w", newline="") as stream:
            out = csv.DictWriter(stream, fieldnames=list(records[0]))
            out.writeheader()
            out.writerows(records)
    return totals, records


def motion_change(records):
    """先按输入去重，再求同一批初始观测下的动作块平均绝对差值。"""
    return {
        model: float(
            np.mean(
                [
                    r["first_block_mae"]
                    for r in records
                    if r["model"] == model and r["condition"] != "lag"
                ]
            )
        )
        for model in sorted({r["model"] for r in records})
    }
