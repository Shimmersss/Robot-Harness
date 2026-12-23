"""从 16 维 grip1 数据集抽取 Kuavo-VLA 测试样本，存成一个 npz。

只在 Mac 上运行，只读数据集。每条示范按比例取几帧，保存三路原图、16 维状态，
以及按 10 Hz 重采样的未来 50 步动作，供 5090 上的加载、速度和开环误差测试使用。
数据集是 15 Hz，Kuavo-VLA 按 10 Hz、每块 50 步训练，所以第 k 步对应 1.5k 帧之后，
用线性插值取值，越过示范末尾时停在最后一帧。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import av
import numpy as np
import pyarrow.parquet as pq

CAMERAS = ("head_cam_h", "wrist_cam_l", "wrist_cam_r")


def future_actions(actions: np.ndarray, start: int, src_hz: float, dst_hz: float, steps: int) -> np.ndarray:
    """actions 为单条示范的 (T, D)，返回从 start 起按 dst_hz 采样的 (steps, D)。"""
    pos = start + np.arange(steps) * (src_hz / dst_hz)
    pos = np.clip(pos, 0, len(actions) - 1)
    lo = np.floor(pos).astype(int)
    hi = np.minimum(lo + 1, len(actions) - 1)
    w = (pos - lo)[:, None]
    return (1 - w) * actions[lo] + w * actions[hi]


def decode_frames(video: Path, wanted: set[int]) -> dict[int, np.ndarray]:
    out: dict[int, np.ndarray] = {}
    with av.open(str(video)) as box:
        box.streams.video[0].thread_type = "AUTO"
        for i, frame in enumerate(box.decode(video=0)):
            if i in wanted:
                out[i] = frame.to_ndarray(format="rgb24")
            if len(out) == len(wanted):
                break
    missing = wanted - out.keys()
    if missing:
        raise RuntimeError(f"{video} 缺少帧 {sorted(missing)[:5]}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", type=Path, help="lerobot-v3-grip 导出的数据集目录")
    ap.add_argument("out", type=Path)
    ap.add_argument("--fractions", default="0,0.25,0.5,0.75", help="每条示范取帧的相对位置")
    ap.add_argument("--episodes", help="只取这些示范编号，逗号分隔；默认全部")
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--dst-hz", type=float, default=10.0)
    args = ap.parse_args()

    root = args.dataset
    info = json.loads((root / "meta/info.json").read_text())
    src_hz = float(info["fps"])
    eps = pq.read_table(root / "meta/episodes/chunk-000/file-000.parquet").to_pandas()
    data = pq.read_table(root / "data/chunk-000/file-000.parquet").to_pandas()
    tasks = pq.read_table(root / "meta/tasks.parquet").to_pandas()
    task_text = {int(r.task_index): str(i) for i, r in tasks.iterrows()}
    state = np.stack(data["observation.state"].to_numpy()).astype(np.float32)
    action = np.stack(data["action"].to_numpy()).astype(np.float32)
    if state.shape[1] != 16:
        raise SystemExit(f"需要 16 维 grip1 数据集，实际 {state.shape[1]} 维")

    fractions = [float(x) for x in args.fractions.split(",")]
    if args.episodes:
        eps = eps[eps["episode_index"].isin([int(x) for x in args.episodes.split(",")])]
    picks = []
    for _, ep in eps.iterrows():
        a, b = int(ep["dataset_from_index"]), int(ep["dataset_to_index"])
        for f in fractions:
            picks.append((int(ep["episode_index"]), a, b, a + min(int(f * (b - a)), b - a - 1)))
    # 每条示范在各路相机里可能落在不同的视频文件，帧号由该文件内的起始时间戳换算。
    frames = {cam: {} for cam in CAMERAS}
    for cam in CAMERAS:
        key = f"videos/observation.images.{cam}"
        by_file: dict[tuple[int, int], dict[int, int]] = {}
        for _, ep in eps.iterrows():
            first = float(ep[f"{key}/from_timestamp"]) * src_hz
            if abs(first - round(first)) > 0.01:
                raise SystemExit("视频时间戳与帧号不对齐")
            a, b = int(ep["dataset_from_index"]), int(ep["dataset_to_index"])
            files = by_file.setdefault((int(ep[f"{key}/chunk_index"]), int(ep[f"{key}/file_index"])), {})
            files.update({round(first) + g - a: g for *_, g in picks if a <= g < b})
        for (chunk, file), local in by_file.items():
            got = decode_frames(root / f"{key}/chunk-{chunk:03d}/file-{file:03d}.mp4", set(local))
            frames[cam].update({local[i]: img for i, img in got.items()})

    gt = np.stack([future_actions(action[a:b], g - a, src_hz, args.dst_hz, args.steps) for _, a, b, g in picks])
    np.savez_compressed(
        args.out,
        **{cam: np.stack([frames[cam][g] for *_, g in picks]) for cam in CAMERAS},
        state=state[[g for *_, g in picks]],
        gt_action=gt.astype(np.float32),
        episode=np.array([e for e, *_ in picks]),
        frame=np.array([g - a for _, a, _, g in picks]),
        task=np.array([task_text[int(data["task_index"].iloc[g])] for *_, g in picks]),
        dataset=np.array(root.name),
    )
    print(f"{args.out}: {len(picks)} 帧，gt {gt.shape}")


if __name__ == "__main__":
    main()
