"""将 ASPIRE 自进化控制程序在随机化 MuJoCo 双臂场景中批量 rollout，导出 GR00T v2.1 合成数据集。

流程：
1. 加载 ASPIRE 闭环选出的 Python 控制程序；
2. 交替采样左右手域随机化场景（方块随机旋转/位置、纸盒偏移/变高、头角变化、干扰物），
   以 15 Hz 同步录制 3 路仿真相机（head_cam_h / wrist_cam_l / wrist_cam_r）与 26 维状态/动作；
3. 严格过滤仅保留物理验收 `success=True` 的轨迹；
4. 写出与真机完全同构的 GR00T v2.1 数据集，并调用 `pipeline.gr00t.training.validate_dataset` 自检。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from cap_harness.runtime import ProgramExecutor
from pipeline.aspire.kuavo_box_env import (
    HEIGHT,
    KuavoBoxEnv,
    SIM_CAMERAS,
    WIDTH,
    sample_randomized_case,
)
from pipeline.convert.bag_episode import FPS, JOINT_NAMES
from pipeline.convert.export_dataset import LANGUAGE_KEY, PARTS, image_key, write_json
from pipeline.gr00t.training import validate_dataset

TASK_TEXT = "put the foam block in the box"
CHUNK_SIZE = 1000


def _encode_mp4(frames_rgb: list[np.ndarray], out_path: Path, fps: int = FPS):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    container = av.open(str(out_path), mode="w")
    try:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = WIDTH
        stream.height = HEIGHT
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "22", "preset": "fast"}
        for img in frames_rgb:
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    finally:
        container.close()


def _column_stats(arr: np.ndarray) -> dict:
    # arr shape: (N, D)
    return {
        "min": arr.min(axis=0).astype(float).tolist(),
        "max": arr.max(axis=0).astype(float).tolist(),
        "mean": arr.mean(axis=0).astype(float).tolist(),
        "std": arr.std(axis=0).astype(float).tolist(),
        "q01": np.percentile(arr, 1, axis=0).astype(float).tolist(),
        "q99": np.percentile(arr, 99, axis=0).astype(float).tolist(),
    }


def _scalar_stats(arr: np.ndarray) -> dict:
    return {
        "min": [float(arr.min())],
        "max": [float(arr.max())],
        "mean": [float(arr.mean())],
        "std": [float(arr.std())],
        "q01": [float(np.percentile(arr, 1))],
        "q99": [float(np.percentile(arr, 99))],
    }


def _image_stats(images: np.ndarray) -> dict:
    """抽样画面按颜色通道统计，0 到 1，形状与 LeRobot 一致。"""
    pixels = images.reshape(-1, 3).astype(np.float64) / 255
    stats = {key: [[[v]] for v in value] for key, value in _column_stats(pixels).items()}
    return {**stats, "count": [len(images)]}


def _rollout_one_worker(task: tuple[str, str, str, int, str, str]) -> dict:
    """单回合 MuJoCo rollout 工作函数（可安全在多进程中并行渲染与编码）。"""
    robot_xml_s, hand_xml_s, code, seed, desired_side, stage_dir_s = task
    case = sample_randomized_case(seed, side=desired_side)
    env = KuavoBoxEnv(Path(robot_xml_s), Path(hand_xml_s), case, record_fps=FPS)
    try:
        exec_res = ProgramExecutor(env.build_registry()).execute_program(code)
        phys = env.evaluate_episode()
        ok = bool(exec_res.ok and phys["success"] and len(env.recorded_frames) >= 16)
        item = {
            "seed": seed,
            "case_id": case["id"],
            "expected_arm": case["expected_arm"],
            "kept": ok,
            "frames": len(env.recorded_frames),
            "fitness_score": phys.get("fitness_score"),
            "box_tilt_deg": phys.get("box_tilt_deg"),
            "max_block_lift_m": phys.get("max_block_lift_m"),
            "diagnoses": phys.get("diagnoses", []),
        }
        if not ok:
            return item

        frames = env.recorded_frames
        stage_dir = Path(stage_dir_s)
        stage_dir.mkdir(parents=True, exist_ok=True)
        states = np.stack([f["state"] for f in frames], axis=0).astype(np.float32)
        actions = np.stack([f["action"] for f in frames], axis=0).astype(np.float32)
        npz_path = stage_dir / f"seed_{seed}.npz"
        np.savez(npz_path, states=states, actions=actions)
        video_paths: dict[str, str] = {}
        for cam_name in SIM_CAMERAS:
            vpath = stage_dir / f"seed_{seed}_{cam_name}.mp4"
            _encode_mp4([f["images"][cam_name] for f in frames], vpath, fps=FPS)
            video_paths[cam_name] = str(vpath)
        item["npz_path"] = str(npz_path)
        item["video_paths"] = video_paths
        return item
    finally:
        env.close()


def write_groot_v21(output_dir: Path, items: list[dict], provenance: dict) -> None:
    """把各回合的 npz 和 mp4 写成 GR00T v2.1 数据集并自检。items 每项含 npz 和 videos 两个路径，视频会被移走。"""
    meta = output_dir / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    all_states, all_actions, all_times = [], [], []
    episodes, episode_stats = [], []
    total = 0
    for index, item in enumerate(items):
        with np.load(item["npz"]) as data:
            states, actions = data["states"].astype(np.float32), data["actions"].astype(np.float32)
            samples = {cam: data[f"image_{cam}"] for cam in SIM_CAMERAS if f"image_{cam}" in data}
        n, chunk = len(states), f"chunk-{index // CHUNK_SIZE:03d}"
        columns = {
            "timestamp": np.arange(n, dtype=np.float32) / FPS,
            "frame_index": np.arange(n, dtype=np.int64),
            "episode_index": np.full(n, index, dtype=np.int64),
            "index": np.arange(total, total + n, dtype=np.int64),
            "task_index": np.zeros(n, dtype=np.int64),
        }
        table = pa.table({
            "observation.state": pa.FixedSizeListArray.from_arrays(pa.array(states.reshape(-1)), 26),
            "action": pa.FixedSizeListArray.from_arrays(pa.array(actions.reshape(-1)), 26),
            **{key: pa.array(value) for key, value in columns.items()},
        })
        path = output_dir / "data" / chunk / f"episode_{index:06d}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path)
        for cam in SIM_CAMERAS:
            video = output_dir / "videos" / chunk / image_key(cam) / f"episode_{index:06d}.mp4"
            video.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(item["videos"][cam], video)
        all_states.append(states)
        all_actions.append(actions)
        all_times.append(columns["timestamp"])
        episodes.append({"episode_index": index, "tasks": [TASK_TEXT], "length": n})
        if samples:
            stats = {"observation.state": _column_stats(states), "action": _column_stats(actions),
                     **{key: _scalar_stats(value) for key, value in columns.items()}}
            for value in stats.values():
                value["count"] = [n]
            stats.update({image_key(cam): _image_stats(images) for cam, images in samples.items()})
            episode_stats.append({"episode_index": index, "stats": stats})
        total += n

    vector = {"dtype": "float32", "shape": [26], "names": list(JOINT_NAMES)}
    video_feature = {
        "dtype": "video", "shape": [HEIGHT, WIDTH, 3], "names": ["height", "width", "channels"],
        "info": {"video.height": HEIGHT, "video.width": WIDTH, "video.codec": "h264", "video.pix_fmt": "yuv420p",
                 "video.is_depth_map": False, "video.fps": FPS, "video.channels": 3, "has_audio": False},
    }
    features = {
        "observation.state": vector, "action": dict(vector),
        **{image_key(cam): video_feature for cam in SIM_CAMERAS},
        "timestamp": {"dtype": "float32", "shape": [1], "names": None},
        **{key: {"dtype": "int64", "shape": [1], "names": None}
           for key in ("frame_index", "episode_index", "index", "task_index")},
    }
    write_json(meta / "info.json", {
        "codebase_version": "v2.1", "robot_type": "kuavo_4_pro", "total_episodes": len(items),
        "total_frames": total, "total_tasks": 1, "chunks_size": CHUNK_SIZE, "fps": FPS,
        "splits": {"train": f"0:{len(items)}"},
        "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
        "video_path": "videos/chunk-{episode_chunk:03d}/{video_key}/episode_{episode_index:06d}.mp4",
        "features": features, "total_chunks": (len(items) - 1) // CHUNK_SIZE + 1,
        "total_videos": len(items) * len(SIM_CAMERAS),
    })
    spans = {name: {"start": start, "end": end} for name, (start, end) in PARTS.items()}
    write_json(meta / "modality.json", {
        "state": spans, "action": spans,
        "video": {cam: {"original_key": image_key(cam)} for cam in SIM_CAMERAS},
        "annotation": {LANGUAGE_KEY: {"original_key": "task_index"}},
    })
    write_json(meta / "stats.json", {
        "observation.state": _column_stats(np.concatenate(all_states)),
        "action": _column_stats(np.concatenate(all_actions)),
        "timestamp": _scalar_stats(np.concatenate(all_times)),
    })
    for name, rows in (("tasks", [{"task_index": 0, "task": TASK_TEXT}]), ("episodes", episodes),
                       ("episodes_stats", episode_stats)):
        if rows:
            (meta / f"{name}.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    write_json(meta / "kuavo_source.json", provenance)
    validate_dataset(output_dir)


def write_v3(source: Path, destination: Path) -> None:
    """由上面写出的 v2.1 生成 LeRobot v3，供 SmolVLA 使用。视频只拼接，不重新编码。"""
    from lerobot.datasets.v30.convert_dataset_v21_to_v30 import convert_dataset

    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".v3-") as work:
        copy = Path(work) / "dataset"
        shutil.copytree(source, copy)
        # 每回合一个文件，与真机数据集和网页回放的读取方式一致。
        convert_dataset(copy.name, root=work, push_to_hub=False, video_file_size_in_mb=1e-6)
        shutil.copy2(source / "meta" / "kuavo_source.json", copy / "meta")
        copy.rename(destination)


def export_sim_groot_v21(
    robot_xml: Path,
    hand_xml: Path,
    program_path: Path,
    output_dir: Path,
    *,
    num_episodes: int = 12,
    seed_start: int = 100,
    max_attempts: int = 32,
    workers: int = 1,
) -> dict:
    code = program_path.read_text(encoding="utf-8")
    code_sha = sha256(code.encode("utf-8")).hexdigest()
    items: list[dict] = []
    rollout_log: list[dict] = []

    global_index = 0
    ep_idx = 0
    attempt = 0
    side_counts = {"left": 0, "right": 0}
    target_per_side = num_episodes // 2
    max_workers = max(1, int(workers))

    def _accept_result(res: dict) -> None:
        nonlocal ep_idx, global_index
        log_item = {k: v for k, v in res.items() if k not in ("npz_path", "video_paths")}
        rollout_log.append(log_item)
        if not res["kept"]:
            print(
                f"[skip] seed={res['seed']} {res['case_id']} frames={res['frames']} diag={res.get('diagnoses')}",
                flush=True,
            )
            return

        need_side = res["expected_arm"]
        side_cap = target_per_side if need_side == "left" else (num_episodes - target_per_side)
        if ep_idx >= num_episodes or side_counts[need_side] >= side_cap:
            return

        with np.load(res["npz_path"]) as data:
            n = len(data["states"])
        items.append({"npz": res["npz_path"], "videos": res["video_paths"]})
        side_counts[need_side] += 1
        global_index += n
        print(
            f"[kept] ep={ep_idx} ({res['case_id']}) frames={n} tilt={res['box_tilt_deg']:.2f}deg lift={res['max_block_lift_m']:.3f}m",
            flush=True,
        )
        ep_idx += 1

    with tempfile.TemporaryDirectory(prefix="kuavo_sim_stage_") as stage_tmp:
        while ep_idx < num_episodes and attempt < max_attempts:
            left_need = max(0, target_per_side - side_counts["left"])
            right_need = max(0, (num_episodes - target_per_side) - side_counts["right"])
            batch_sides: list[str] = []
            l_rem, r_rem = left_need, right_need
            batch_cap = min(max_workers if max_workers > 1 else 1, max_attempts - attempt, l_rem + r_rem)
            for _ in range(batch_cap):
                if l_rem >= r_rem and l_rem > 0:
                    batch_sides.append("left")
                    l_rem -= 1
                elif r_rem > 0:
                    batch_sides.append("right")
                    r_rem -= 1
            if not batch_sides:
                break

            tasks = []
            for side in batch_sides:
                seed = seed_start + attempt
                attempt += 1
                tasks.append((str(robot_xml), str(hand_xml), code, seed, side, stage_tmp))

            if max_workers == 1 or len(tasks) == 1:
                for t in tasks:
                    _accept_result(_rollout_one_worker(t))
            else:
                with ProcessPoolExecutor(max_workers=min(max_workers, len(tasks))) as pool:
                    for res in pool.map(_rollout_one_worker, tasks):
                        _accept_result(res)

        if ep_idx == 0:
            raise RuntimeError("没有任何仿真轨迹通过物理验收，无法导出数据集")
        provenance = {
            "source": "aspire_mujoco_dual_arm_rollout",
            "task": TASK_TEXT,
            "program_path": str(program_path),
            "program_sha256": code_sha,
            "episodes_kept": ep_idx,
            "attempts": attempt,
            "side_counts": side_counts,
            "total_frames": global_index,
            "rollouts": rollout_log,
        }
        write_groot_v21(output_dir, items, provenance)
    return provenance


def main():
    parser = argparse.ArgumentParser(description="用 ASPIRE 自进化程序批量生成 GR00T v2.1 双臂仿真数据集")
    parser.add_argument("robot_xml", type=Path, help="Kuavo v45 biped_s45.xml")
    parser.add_argument("--hand", type=Path, required=True, help="Kuavo v49 biped_s49.xml")
    parser.add_argument("--program", type=Path, required=True, help="ASPIRE 选中的控制程序 .py")
    parser.add_argument("--output", type=Path, default=Path("datasets/kuavo-aspire-sim-foam-box-groot-v21"))
    parser.add_argument("--episodes", type=int, default=12, help="导出的成功回合数（左右手各半）")
    parser.add_argument("--seed-start", type=int, default=100)
    parser.add_argument("--max-attempts", type=int, default=32)
    parser.add_argument("--workers", type=int, default=1, help="并行 MuJoCo 渲染与编码进程数")
    args = parser.parse_args()
    summary = export_sim_groot_v21(
        args.robot_xml.resolve(),
        args.hand_xml if hasattr(args, "hand_xml") else args.hand.resolve(),
        args.program.resolve(),
        args.output.resolve(),
        num_episodes=args.episodes,
        seed_start=args.seed_start,
        max_attempts=args.max_attempts,
        workers=args.workers,
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "rollouts"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
