"""把动作、相机、状态、保持结果和视频时间轴交叉核对后，输出按回合的分析表。"""

from __future__ import annotations

import csv
import json
import numpy as np

if __package__:
    from . import ingest, protocol as p
else:
    import ingest
    import protocol as p


def stamp(key, yes, note):
    p.require(yes, key + " · " + note)


def command_run(values, start=0):
    """连续三步符合时，返回从 1 开始的第一条指令编号。"""
    x = np.asarray(values[start:], dtype=bool)
    if len(x) < 3:
        return None
    found = np.flatnonzero(x[:-2] & x[1:-1] & x[2:])
    return int(found[0]) + start + 1 if len(found) else None


def check_release(hit, mask):
    h = np.asarray(mask)
    p.require(h.shape == (20 * int(hit), 3) and h.dtype == np.bool_, "保持段异常")
    stable = bool(hit and h[-10:, 0].all())
    return stable, bool(stable and h[-10:, 1].all() and not h[-10:, 2].any())


def features(key, raw, data, clip, scene, plan, stats):
    """主指标按在线记录判定。接触重算只用于讲解和补充分析。"""
    n = raw["steps"]
    hit = raw["success"]
    m = (n + 31) // 32
    t = n + 1 + 20 * int(hit)
    axes = {
        "actions": (n, 7),
        "positions": (n, 16),
        "states": (m, 8),
        "starts": (m,),
        "means": (m, 32, 7),
        "frames": (m, 2, 128, 128, 3),
        "settle": (t - n - 1, 3),
        "mjstate": (t, 110),
        "nq_nv": (2,),
    }
    stamp(key, set(data) == set(axes), "归档字段不一致")
    for name, shape in axes.items():
        stamp(
            key,
            data[name].shape == shape and np.isfinite(data[name]).all(),
            name + " 形状或有限性",
        )
    q = data["mjstate"]
    positions = data["positions"]
    hold = data["settle"]
    starts = data["starts"]
    actions = data["actions"]
    scene_num = raw["scene"]
    spec = p.plan(scene_num)
    stamp(
        key,
        (raw["move"], raw["noise_id"], raw["decisions"], raw["k"])
        == (spec["move"], spec["noise_id"], m, 4),
        "偏移类别、噪声序号或推理配置",
    )
    stamp(
        key,
        p.fingerprint(scene) == raw["source_hash"]
        and p.fingerprint(q) == raw["movie_sha256"] == clip["states"]
        and list(data["nq_nv"]) == list(p.DIM),
        "状态关联错误",
    )
    stamp(
        key,
        len(clip["objects"]) == t and set(clip["objects"]) <= set("0123456789abcdef"),
        "重算接触未对齐",
    )
    stamp(
        key,
        0 < n <= 240
        and (n == 240 or hit)
        and np.array_equal(starts, np.arange(0, n, 32))
        and np.allclose(q[:, 0], np.arange(t) * 0.05 + 0.5, atol=1e-8, rtol=0),
        "决策边界、控制步数或时间不符",
    )
    stamp(
        key,
        np.array_equal(data["states"][1:], positions[starts[1:] - 1, :8]),
        "决策时机器人状态不同",
    )
    stamp(
        key,
        len(raw["noise"]) == len(raw["observations"]) == m
        and raw["observations"][0] == raw["initial_hash"]
        and raw["initial_hash"] not in plan["previous_obs"],
        "历史输入重复或复核记录不全",
    )
    avg = data["means"].reshape(-1, 7)[:n]
    recovered = np.clip(
        avg * np.asarray(stats["std"]) + np.asarray(stats["mean"]), -1.0, 1.0
    )
    err = float(abs(recovered - actions).max())
    stamp(key, err < 2e-6 and abs(actions).max() <= 1.0, "动作与反归一化均值不符")
    stamp(
        key,
        (positions[:-1, 15] == 0).all()
        and positions[-1, 15] == float(hit)
        and np.array_equal(positions[:, -1], positions[:, -2]),
        "未按首次命中停下",
    )
    stable, released = check_release(hit, hold)
    stamp(
        key, (stable, released) == (raw["stable"], raw["released"]), "在线结果复算不同"
    )
    height = float(positions[:, 10].max() - raw["z0"])
    stamp(
        key,
        abs(height - raw["peak"]) < 1e-12 and abs(q[0, 12] - raw["z0"]) < 1e-6,
        "最高抬升不符",
    )
    C = np.array([int(k, 16) for k in clip["objects"]])
    touched = bool(np.any((C[1 : n + 1] & 1) > 0))
    floor = bool(hit and np.any(C[-10:] & 4))
    brush = bool(hit and (np.any(C[-10:] & 1) or not (C[-10:] & 2).all()))
    clean = released and not floor
    h10 = height >= 0.1
    outcome = (
        "placed"
        if released
        else "unreleased"
        if hit
        else ("low" if height < 0.02 else "partial" if not h10 else "transport")
    )
    close = command_run(actions[:, -1] > 0)
    opened = command_run(actions[:, -1] < 0, close + 2) if close else None
    place_d = np.linalg.norm(q[:, 10:12] - q[:, 17:19], axis=1) * 1000
    xy = tuple((p.objects(q[0]) * 1000).tolist())
    height_mm = (q[:, 12] - q[0, 12]) * 1000
    gap_mm = np.abs(q[:, 8] - q[:, 9]) * 1000
    high_frame = int(np.argmax(height_mm[: n + 1]))
    markers = [
        ["闭爪", close],
        ["抬升最高", high_frame if height >= 0.005 else None],
        ["开爪", opened],
        ["首次命中" if hit else "到时", n],
    ]
    track = dict(
        key=key,
        src=f"movie/{key}.mp4",
        model=raw["model"],
        scene=scene_num,
        test=raw["test"],
        seed=raw["seed"],
        move=raw["move"],
        steps=n,
        end=t - 1,
        success=hit,
        stable=stable,
        released=released,
        clean=clean,
        outcome=outcome,
        events=sorted([e for e in markers if e[1]], key=lambda x: x[1]),
        height=np.rint(height_mm).astype(int).tolist(),
        gap=np.rint(gap_mm).astype(int).tolist(),
        distance=np.rint(place_d).astype(int).tolist(),
        contacts=clip["objects"],
        grip=np.sign(actions[:, 6]).astype(int).tolist(),
        hold=hold.astype(int).tolist(),
    )
    obs_dist = np.linalg.norm(q[1 : n + 1, 10:13] - positions[:, 8:11], axis=1)
    info = dict(
        key=key,
        model=raw["model"],
        scene=scene_num,
        test=raw["test"],
        seed=raw["seed"],
        reset_seed=spec["reset_seed"],
        move=raw["move"],
        noise_id=raw["noise_id"],
        steps=n,
        decisions=m,
        success=hit,
        stable=stable,
        released=released,
        clean=clean,
        floor=floor,
        contact_disagree=brush and released,
        outcome=outcome,
        touch=touched,
        lift=height >= 0.02,
        high=h10,
        peak_mm=height * 1000,
        close_step=close,
        open_step=opened,
        opening_dist_mm=float(place_d[opened]) if opened else None,
        final_dist_mm=float(place_d[-1]),
        cheese_x_mm=xy[0],
        cheese_y_mm=xy[1],
        basket_x_mm=xy[2],
        basket_y_mm=xy[3],
        elapsed_s=raw["elapsed_s"],
        frames=t,
        init_hash=raw["initial_hash"],
        movie_sha256=raw["movie_sha256"],
        action_error=err,
        obs_delta_mm=float(obs_dist.max() * 1000),
        movie=f"movie/{key}.mp4",
    )
    signature = dict(
        scene=scene_num,
        test=raw["test"],
        seed=raw["seed"],
        arm=raw["model"],
        initial=raw["initial_hash"],
        first_state=p.fingerprint(q[0]),
        picture=p.fingerprint(data["frames"][0]),
        noise=raw["noise"],
        source=raw["source_hash"],
        q0=q[0].tolist(),
    )
    return info, track, signature


def assert_pairs(signs):
    def agree(d, k, v):
        p.require(d.setdefault(k, v) == v, "未按同条件配对 " + str(k))

    images = {}
    states = {}
    starts = {}
    shared = {}
    matrix = set()
    for row in signs:
        key = (row["scene"], row["test"])
        slot = (*key, row["seed"], row["arm"])
        p.require(slot not in matrix, "重复回合")
        matrix.add(slot)
        agree(images, key, (row["initial"], row["picture"]))
        agree(states, key, row["first_state"])
        agree(starts, key, row["source"])
        for i, value in enumerate(row["noise"]):
            agree(shared, (row["scene"], row["seed"], i), value)
    for d, name in [
        (images, "输入"),
        (states, "初状态"),
        (starts, "构造状态"),
        (shared, "噪声"),
    ]:
        p.require(len(d) == len(set(d.values())), f"{name} 在不同编号上重复")
    p.require(len({v[0] for v in images.values()}) == len(images), "策略的初始输入重复")
    return dict(
        trials=len(matrix),
        layouts=len(images),
        noise_blocks=len(shared),
        noise_streams=len({k[:2] for k in shared}),
    )


def check_group(root, g, stats, verify=True):
    plan = p.read(root / "inputs/protocol.json")
    with np.load(root / "inputs/scenes.npz") as z:
        master = z["scenes"]
    clips = p.read(root / f"saved/contacts-{g}.json")
    decoded = p.read(root / f"saved/decoded-{g}.json")
    receipt = p.read(root / f"saved/study-{g}.json")
    p.require(
        p.digest(root / f"saved/contacts-{g}.json")
        == receipt[f"study/saved/contacts-{g}.json"]
        and p.digest(root / f"saved/decoded-{g}.json")
        == receipt[f"study/saved/decoded-{g}.json"],
        "保持或录像复核摘要不符",
    )
    rows, tracks, signs = [], [], []
    for key, raw, file in ingest.group_results(root, g, verify):
        scene = master[raw["scene"] - 1, p.CONDITIONS.index(raw["test"])]
        with np.load(file) as data:
            row, track, sig = features(
                key, raw, dict(data), clips[key], scene, plan, stats
            )
        vid_key = f"study/movie/{key}.mp4"
        video = p.read(root / f"movie/{key}.json")
        stamp(
            key,
            decoded["hashes"][key] == receipt[vid_key] == video["video_sha256"]
            and video["movie_sha256"] == row["movie_sha256"]
            and video["frames"] == row["frames"],
            "录像清单有误",
        )
        row.update(video_sha256=video["video_sha256"], video_bytes=video["size"])
        rows.append(row)
        tracks.append(track)
        signs.append(sig)
    assert_pairs(signs)
    return rows, tracks, signs


def save_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for row in rows:
            w.writerow(
                {k: (int(v) if isinstance(v, bool) else v) for k, v in row.items()}
            )


def tracks_json(path, tracks):
    path.write_text(
        json.dumps(tracks, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    )


def audit(root, stats, *, limit=36, cache=None):
    ingest.controls(root)
    plan = p.read(root / "inputs/protocol.json")
    p.require(
        p.digest(root / "inputs/scenes.npz") == plan["master_state"]
        and p.digest(root / "inputs/scenes.json") == plan["master_plan"],
        "输入摘要改变",
    )
    rows = []
    tracks = []
    signs = []
    for g in list(p.pack_order())[:limit]:
        key = None if cache is None else cache / (g + ".json")
        if key is not None and key.exists():
            group = p.read(key)
        else:
            group = check_group(root, g, stats)
            if key is not None:
                key.parent.mkdir(parents=True, exist_ok=True)
                tracks_json(key, group)
        rows.extend(group[0])
        tracks.extend(group[1])
        signs.extend(group[2])
    audit = assert_pairs(signs)
    audit.update(
        protocol=p.digest(root / "inputs/protocol.json"),
        groups=limit,
        controls=18,
        elapsed_s=sum(r["elapsed_s"] for r in rows),
        steps=sum(r["steps"] for r in rows),
        decisions=sum(r["decisions"] for r in rows),
        frames=sum(r["frames"] for r in rows),
        video_bytes=sum(r["video_bytes"] for r in rows),
        max_action_error=max(r["action_error"] for r in rows),
        max_obs_delta_mm=max(r["obs_delta_mm"] for r in rows),
        floor_released=sum(r["released"] and r["floor"] for r in rows),
        held_difference=sum(r["contact_disagree"] for r in rows),
        hold_changes=sum(
            p.read(root / f"saved/decoded-{g}.json")["changes"]
            for g in list(p.pack_order())[:limit]
        ),
        last10_changes=sum(
            p.read(root / f"saved/decoded-{g}.json")["tail_changes"]
            for g in list(p.pack_order())[:limit]
        ),
    )
    if limit == 36:
        p.require(
            (audit["trials"], audit["layouts"], audit["noise_streams"])
            == (1440, 96, 240),
            "配对验收不全",
        )
    return rows, tracks, signs, audit
