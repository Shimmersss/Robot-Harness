"""用 SmolVLA 本地检查点核对 LeRobot v3 首、中、尾三个窗口，窗口绝不跨演示。

    python smolvla_infer_check.py <pretrained_model 目录> <LeRobot v3 数据集目录> [cpu|cuda]
"""
from pathlib import Path
import sys

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.convert.export_dataset import LAYOUTS
from pipeline.smolvla.adapter import RENAME, load_policy


def probe_windows(episodes, length, chunk):
    """返回不重复的 [start,end) 窗口。短演示只使用实际存在的帧。"""
    if length < 1 or chunk < 1:
        raise ValueError("数据集帧数和动作块长度必须为正")
    anchors = (0, length // 2, length - 1)
    windows = []
    cursor = 0
    for row in episodes:
        a, b = int(row["dataset_from_index"]), int(row["dataset_to_index"])
        if not cursor == a < b <= length:
            raise ValueError("示范索引范围不连续")
        cursor = b
        for pos in anchors:
            if a <= pos < b:
                start = max(a, min(pos, b - chunk))
                window = start, min(b, start + chunk)
                if window not in windows:
                    windows.append(window)
    if cursor != length:
        raise ValueError("示范索引未覆盖数据集")
    return windows


def main() -> None:
    import os

    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import torch
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    ckpt, root = sys.argv[1], sys.argv[2]
    device = sys.argv[3] if len(sys.argv) > 3 else "cpu"
    policy, pre, post = load_policy(ckpt, device)
    chunk = policy.config.chunk_size
    ds = LeRobotDataset("local/check", root=root, video_backend="pyav")
    dim = ds.meta.info["features"]["action"]["shape"][0]
    groups = LAYOUTS[dim]
    if policy.config.action_feature.shape[0] != dim:
        raise ValueError("检查点与数据集维度不匹配")
    print(f"帧数 {len(ds)}，动作块长度 {chunk}，设备 {device}，布局 {dim}")

    for idx, end in probe_windows(ds.meta.episodes, len(ds), chunk):
        item = ds[idx]
        batch = {RENAME.get(k, k): v.unsqueeze(0) for k, v in item.items()
                 if k in RENAME or k == "observation.state"}
        batch["task"] = [item["task"]]
        policy.reset()
        with torch.no_grad():
            pred = post(policy.predict_action_chunk(pre(batch))).cpu()[0]
        if tuple(pred.shape) != (chunk, dim):
            raise ValueError(f"动作块形状异常 {tuple(pred.shape)}")
        truth = torch.stack([ds.hf_dataset[i]["action"] for i in range(idx, end)])
        err = (pred[: len(truth)] - truth).abs()
        finite = bool(torch.isfinite(pred).all() and torch.isfinite(truth).all())
        parts = "，".join(f"{name} {err[:, a:b].mean():.4f}" for name, (a, b) in groups.items())
        print(f"帧 {idx}：输出形状 {tuple(pred.shape)}，有限值 {finite}，平均绝对误差 {parts}")


if __name__ == "__main__":
    main()
