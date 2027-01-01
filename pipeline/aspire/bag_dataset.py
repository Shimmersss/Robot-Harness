"""把 sim_batch 录的 bag 转成 15 Hz、26 维训练集，供 SmolVLA、ACT 和 JEPA 使用。原始 bag 不改动。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.bag_dataset runs/<目录> \
        --take normal=250 weak=30 --name kuavo-sim-普通组

每组按种子号从小到大取前 N 条，所以小集合总是大集合的子集。--pick 改用 bag_quality 挑好的清单。纠偏示范从 train_start_s 之后开始取。
每条都用转换后的动作回放：先重放教师的原始指令到起点，再接上数据集动作，仍能入盒才收。
"""

import argparse
import io
import json
import tempfile
from functools import partial
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.aspire import sim_bag, sim_batch
from pipeline.aspire.export_sim_lerobot import TASK_TEXT, _encode_mp4, write_groot_v21, write_v3
from pipeline.aspire.kuavo_box_env import SIM_CAMERAS, KuavoBoxEnv
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.sim_demos import configure_scene, plan, read_state, settle_scene
from pipeline.convert.bag_episode import CAMERA_KEYS, FPS
from pipeline.convert.provenance import capture_profile
from pipeline.convert.sampling import sample


def replay(row: dict, trace: np.ndarray, start_s: float, actions: np.ndarray, state: np.ndarray) -> str:
    """返回不合格原因，空字符串为通过。state 是数据集首帧，用来核对接续点。"""
    ep = row["episode"]
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, ep["case"], real_dynamics=True)
    try:
        configure_scene(env, ep)
        path = plan(env, ep)[0]
        settle_scene(env, path[0], trace[0, :7], trace[0, 7:])
        error, dt = np.array(ep["joint_error"]), env.model.opt.timestep
        first = round(start_s / dt)
        for step in range(len(trace)):
            if step < first:
                command, level = trace[step, :7], trace[step, 7:]
            else:
                if step == first and np.abs(read_state(env, error) - state).max() > 1e-3:
                    return "接续点状态不一致"
                at = min((step * dt - start_s) * FPS, len(actions) - 1.0)
                i, j = int(at), min(int(at) + 1, len(actions) - 1)
                mixed = actions[i] + (at - i) * (actions[j] - actions[i])
                command, level = mixed[:7] - error, mixed[7:13] * 100
            env.data.ctrl[env.arm_ctrl["left"]] = command
            env.data.ctrl[env.finger_ctrl["left"]] = env._finger_targets_from_cmd6("left", level)
            env._mj_step()
            env._record_step_telemetry()
        result = env.evaluate_episode()
        failed = {"没入盒": not result["success"], "碰桌面": result["table_collision_steps"], "碰盒壁": result["box_wall_hit_steps"]}
        return "、".join(k for k, bad in failed.items() if bad)
    finally:
        env.close()


def convert(source: Path, stage: Path, row: dict) -> dict:
    bag = source / row["bag"]
    if sim_bag.digest(bag) != row["sha256"]:
        return {"row": row, "reason": "校验值不符"}
    db, _ = sim_bag.open_episode(bag)
    try:
        stamps = [s for (s,) in db.execute("SELECT stamp_ns FROM frames ORDER BY id")]
        first = next(i for i, s in enumerate(stamps) if s / 1e9 >= row["train_start_s"] - 1e-6)
        picked = sample(db, first, len(stamps) - 1)
        picked.require_complete()
        states, actions = picked.state[picked.indices], picked.action[picked.indices]
        with np.load(bag.with_suffix(".npz")) as data:
            reason = replay(row, data["commands"], stamps[first] / 1e9, actions.astype(float), states[0])
        if reason:
            return {"row": row, "reason": f"回放：{reason}"}
        name, videos, small = f"{row['group']}-{row['seed']}", {}, {}
        for column, (key, camera) in enumerate(zip(CAMERA_KEYS, SIM_CAMERAS), 2):
            frames = []
            for index in picked.indices:
                data = db.execute("SELECT data FROM images WHERE camera = ? AND id = ?", (key, picked.rows[index][column])).fetchone()[0]
                image = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
                frames.append(np.ascontiguousarray(image[::-1, ::-1]) if key == "head_cam_h" else image)
            videos[camera] = str(stage / f"{name}-{key}.mp4")
            _encode_mp4(frames, Path(videos[camera]))
            small[f"image_{camera}"] = np.stack([f[::4, ::4] for f in frames[::10]])
        npz = stage / f"{name}.npz"
        np.savez_compressed(npz, states=states, actions=actions, **small)
        return {"row": row, "reason": "", "frames": len(states), "start_s": stamps[first] / 1e9,
                "files": {"npz": str(npz), "videos": videos}}
    finally:
        db.close()


def choose(source: Path, take: dict[str, int]) -> list[dict]:
    rows, picked = [r for r in sim_batch.load(source) if r["kept"] and r.get("bag")], []
    for group, count in take.items():
        mine = sorted((r for r in rows if r["group"] == group), key=lambda r: r["seed"])
        if len(mine) < count:
            raise SystemExit(f"{group} 只有 {len(mine)} 条，不够 {count} 条")
        picked += mine[:count]
    return picked


def chosen(source: Path, listing: Path) -> list[dict]:
    """按 bag_quality select 写的清单取，顺序也照清单。"""
    rows = {(r["group"], r["seed"]): r for r in sim_batch.load(source) if r["kept"] and r.get("bag")}
    return [rows[p["group"], p["seed"]] for p in json.loads(listing.read_text(encoding="utf-8"))["picked"]]


def build(source: Path, take: dict[str, int] | None, name: str, out: Path, jobs=6, listing: Path | None = None) -> dict:
    if any((out / f"{name}-{suffix}").exists() for suffix in ("v3", "groot-v21")):
        raise SystemExit(f"{name} 已存在，请换一个名字")
    rows = chosen(source, listing) if listing else choose(source, take)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".bag-dataset-") as work:
        stage = Path(work)
        with Pool(jobs, maxtasksperchild=20) as pool:
            done = list(pool.imap(partial(convert, source, stage), rows))
        good, bad = [d for d in done if not d["reason"]], [d for d in done if d["reason"]]
        for item in bad:
            print(f"剔除 {item['row']['group']}-{item['row']['seed']}：{item['reason']}", flush=True)
        if not good:
            raise SystemExit("没有一条通过")
        base = capture_profile({"camera_profile": "swapped_wrists", "hand_profile": "swapped_hands",
                                "annotations": {"head_export_rotation_degrees": 180}, "action_sources": {"arm": "sim", "hand": "sim"}})
        base = {k: v for k, v in base.items() if k not in ("bag_sha256", "mapping_defaults")}
        episodes = [{"episode_index": i, "clip_id": f"sim-{d['row']['seed']}", "source_group": f"sim-{d['row']['seed']}",
                     "group": d["row"]["group"], "frames": d["frames"], "start_s": d["start_s"], "bag_sha256": d["row"]["sha256"],
                     "operating_hand": "physical_left", "outcome": "success", "randomization": d["row"]["episode"]}
                    for i, d in enumerate(good)]
        source_info = {**base, "source": "mujoco_left_pinch_demos", "recorded_via": "bag", "simulated": True, "task": TASK_TEXT, "dataset": name,
                       "operating_hand": "physical_left", "video_layout": "full_mp4_per_episode", "take": take, "selection": listing.name if listing else None,
                       "rejected": [f"{d['row']['group']}-{d['row']['seed']} {d['reason']}" for d in bad],
                       "assumed": "摩擦、泡棉软硬、方块和纸盒质量未实测；右腕相机按左腕镜像推出", "episodes": episodes}
        write_groot_v21(stage / "groot", [d["files"] for d in good], source_info)
        write_v3(stage / "groot", stage / "v3")
        (stage / "v3").rename(out / f"{name}-v3")
        (stage / "groot").rename(out / f"{name}-groot-v21")
    result = {"kept": len(good), "rejected": len(bad), "frames": sum(d["frames"] for d in good)}
    print(json.dumps(result, ensure_ascii=False))
    return result


def main():
    parser = argparse.ArgumentParser(description="仿真 bag 转 15 Hz 训练集")
    parser.add_argument("source", type=Path)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--take", nargs="+", metavar="组=条数")
    which.add_argument("--pick", type=Path, help="bag_quality select 写出的清单")
    parser.add_argument("--name", required=True)
    parser.add_argument("--out", type=Path, default=sim_bag.ROOT / "datasets")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    take = {k: int(v) for k, _, v in (item.partition("=") for item in args.take)} if args.take else None
    build(args.source, take, args.name, args.out, args.jobs, args.pick)


if __name__ == "__main__":
    main()
