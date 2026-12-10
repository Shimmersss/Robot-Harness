"""加载一个 SmolVLA 检查点，对数据集里的几帧做离线推理，检查动作块的形状并和记录值比较。

不连接机器人，不发布任何消息。用法：
    python smolvla_infer_check.py <检查点的 pretrained_model 目录> <LeRobot v3 数据集目录> [cpu|cuda]
"""
import sys

import torch
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from lerobot.policies.factory import make_pre_post_processors
from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy

RENAME = {
    "observation.images.head_cam_h": "observation.images.camera1",
    "observation.images.wrist_cam_l": "observation.images.camera2",
    "observation.images.wrist_cam_r": "observation.images.camera3",
}
# 按动作维度选分组：26 维每手 6 个手指通道，16 维每手 1 个开合量。
LAYOUTS = {
    26: {"left_arm": (0, 7), "left_hand": (7, 13), "right_arm": (13, 20), "right_hand": (20, 26)},
    16: {"left_arm": (0, 7), "left_hand": (7, 8), "right_arm": (8, 15), "right_hand": (15, 16)},
}


def main() -> None:
    ckpt, root = sys.argv[1], sys.argv[2]
    device = sys.argv[3] if len(sys.argv) > 3 else "cpu"

    policy = SmolVLAPolicy.from_pretrained(ckpt)
    policy.config.device = device
    policy.to(device).eval()
    pre, post = make_pre_post_processors(
        policy.config, pretrained_path=ckpt, preprocessor_overrides={"device_processor": {"device": device}}
    )
    chunk = policy.config.chunk_size
    ds = LeRobotDataset("local/check", root=root, video_backend="pyav")
    actions = torch.stack([ds.hf_dataset[i]["action"] for i in range(len(ds))])
    groups = LAYOUTS[actions.shape[1]]
    print(f"帧数 {len(ds)}，动作块长度 {chunk}，设备 {device}")

    for idx in (0, len(ds) // 2, len(ds) - chunk - 1):
        item = ds[idx]
        batch = {RENAME.get(k, k): (v.unsqueeze(0) if isinstance(v, torch.Tensor) else v) for k, v in item.items()}
        batch["task"] = [item["task"]]
        with torch.no_grad():
            pred = post(policy.predict_action_chunk(pre(batch)))
        pred = pred.cpu()[0]
        truth = actions[idx : idx + chunk]
        err = (pred[: len(truth)] - truth).abs()
        parts = "，".join(f"{name} {err[:, a:b].mean():.4f}" for name, (a, b) in groups.items())
        print(f"帧 {idx}：输出形状 {tuple(pred.shape)}，有限值 {bool(torch.isfinite(pred).all())}，平均绝对误差 {parts}")


if __name__ == "__main__":
    main()
