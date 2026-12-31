"""用上轮归档和独立几何检查给新摆位提供可解释的参照，不选择、删除或调整主评测回合。"""

from __future__ import annotations

import argparse
from pathlib import Path
import numpy as np

if __package__:
    from . import protocol as p
else:
    import protocol as p

EXTRAS = (
    ("feasibility", 0.0, -17),
    ("tilt", -0.22, -17),
    ("tilt40", -0.4, -17),
    ("nearer", -0.4, -27),
)


def prior(root, old):
    spec = p.read(root / "inputs/protocol.json")
    archive = old / "results"
    meta = {}
    for arm in p.ARMS:
        for f in ("settings.json", "weights.json"):
            item = f"results/{arm}/{f}"
            p.require(p.digest(old / item) == spec["required"][item], "模型信息有变")
        cfg = p.read(archive / arm / "settings.json")
        p.require(
            cfg["base"] == spec["required"]["results/full/policy.safetensors"]
            and cfg["steps"] == 128
            and cfg["batch"] == 8
            and cfg["seed"] == 2712,
            "训练设置发生变化",
        )
        tests = p.read(archive / f"test_{arm}/episodes.json")
        meta[arm] = {
            k: cfg[k]
            for k in [
                "scope",
                "updated",
                "total",
                "rank",
                "dropout",
                "steps",
                "lr",
                "batch",
                "seed",
            ]
        }
        meta[arm]["original"] = {
            k: sum(r["released"] for r in tests if r["test"] == k)
            for k in ["original", "shift", "lag", "fresh"]
        }
    historic = p.read(old / "contacts.json")["clips"]["test_cal_lora/original/049"][
        "objects"
    ][-10:]
    p.require(all(int(ch, 16) & 4 for ch in historic), "历史桌面复核有变")
    labeled = {}
    for name in ["value", "calibration"]:
        d = p.read(archive / name / (name + ".json"))
        labeled[name] = dict(
            positive=d["positive"], count=d["count"], threshold=d["threshold"]
        )
    records = p.read(archive / "data/manifest.json")
    positions = np.asarray([x["start"] for x in records])[:, :, :2].reshape(-1, 4)
    p.require(
        len(records) == spec["training_n"] == 1000
        and all(x["group"] == "E" for x in records)
        and p.digest(archive / "data/manifest.json")
        == p.read(old / "saved/data.json")["hashes"]["results/data/manifest.json"],
        "示范布局与归档不同",
    )
    with np.load(root / "inputs/scenes.npz") as z:
        q, ref = z["scenes"], z["reference"]
    auto = p.read(archive / "experience/episodes.json")
    old_seeds = {x["seed"] for x in auto} | {42}
    p.require(
        len(auto) == 64
        and not set(p.SEEDS) & old_seeds
        and len({p.fingerprint(x[1:8]) for x in [*ref, *q[:, 0]]}) == 98,
        "初始姿态或种子冲突",
    )
    teach = []
    poses = None
    for name, angle, dx in EXTRAS:
        desc = p.read(root / name / "check.json")
        states = {}
        teacher = []
        for rec in desc:
            s, v = rec["scene"], rec["test"]
            k = p.CONDITIONS.index(v)
            p.require(
                (s, v) not in states
                and (rec.get("tilt_rad", 0), rec.get("grasp_dx_m", -0.017) * 1000)
                == (angle, dx),
                "辅助配置改变或重复",
            )
            with np.load(root / name / f"s{s:02d}-{v}.npz") as z:
                path, contacts, actions = z["mjstate"], z["contacts"], z["actions"]
            mask = contacts[-10:]
            result = bool(mask[:, :2].all() and not mask[:, 2:].any())
            p.require(
                rec["start_sha"] == p.fingerprint(q[s - 1, k])
                and rec["states_sha"] == p.fingerprint(path)
                and result == rec["released_off_table"]
                and len(path) == len(contacts) == len(actions) + 21
                and np.array_equal(path[0], rec["pose"]),
                "可行性回合核对失败",
            )
            states[(s, v)] = path[0]
            teacher.append(
                dict(
                    scene=s,
                    test=v,
                    good=result,
                    steps=rec["steps"],
                    reason=rec["end_reason"],
                )
            )
        p.require(len(states) == 96, "可行性试验未包括全部初态")
        new = np.array([[states[s, v] for v in p.CONDITIONS] for s in p.SCENES])
        if poses is not None:
            p.require(np.array_equal(new, poses), "辅助试验初始状态改变")
        poses = new
        teach.append(
            dict(
                angle=angle,
                dx=dx,
                config=name,
                records=teacher,
                native=sum(x["good"] and x["test"] == "native" for x in teacher),
                far=sum(x["good"] and x["test"] == "far" for x in teacher),
            )
        )
    feasible = len(
        {(v["scene"], v["test"]) for z in teach for v in z["records"] if v["good"]}
    )
    delta = np.array([p.plan(s)["delta_m"] for s in p.SCENES]).reshape(48, 4)
    points = p.objects(poses)
    np.testing.assert_allclose(points[:, 1] - points[:, 0], delta, rtol=0, atol=5e-6)
    t = points.reshape(-1, 4)
    dist = np.linalg.norm(t[:, None] - positions, axis=2).min(axis=1)
    outside = ((t < positions.min(0)) | (t > positions.max(0))).any(1)
    p.require(
        not outside[::2].any() and outside[1::2].all() and min(dist) > 1.0e-5,
        "静置后的坐标有误",
    )
    stats = dict(
        arms=meta,
        labeled=labeled,
        teacher=teach,
        possible=feasible,
        previous_seeds=sorted(old_seeds),
        templates=len({x["template"] for x in records}),
        min_train=float(1000 * min(dist)),
        nearest_mm=(dist.reshape(48, 2) * 1000).tolist(),
        min_previous=float(np.min(spec["nearest_prior_mm"])),
        bounds=np.round(np.asarray(spec["training_bounds"]) * 1000, 5).tolist(),
        offsets_mm=(1000 * delta).tolist(),
        points_mm=(1000 * points).tolist(),
        reset_trial_delta_mm=float(
            np.max(np.abs(t - p.objects(q).reshape(-1, 4))) * 1000
        ),
        noise_origin=np.std(ref[:, 1:8], axis=0).tolist(),
        noise_new=np.std(q[:, 0, 1:8], axis=0).tolist(),
        train_positions=(positions * 1000).tolist(),
        dataset_size=len(records),
    )
    p.write(root / "support.json", stats)
    return stats


def compare_starts(rows, stats):
    diff = []
    for row in rows:
        s, t = row["scene"], p.CONDITIONS.index(row["test"])
        xy = [
            row[k] for k in ("cheese_x_mm", "cheese_y_mm", "basket_x_mm", "basket_y_mm")
        ]
        diff.append(np.max(np.abs(np.asarray(stats["points_mm"][s - 1][t]) - xy)))
    p.require(max(diff) < 1e-4, "在线和几何对照静置后的初态不同")
    return float(max(diff))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("previous", type=Path)
    args = ap.parse_args()
    info = prior(args.root, args.previous)
    print(
        "可行性", [(s["native"], s["far"]) for s in info["teacher"]], info["possible"]
    )
    print("静置后最短距离 mm", info["min_train"])
