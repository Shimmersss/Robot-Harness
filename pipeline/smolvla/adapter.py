"""按短训使用的三路相机和检查点处理器，在本机加载 SmolVLA。"""
from __future__ import annotations

import os
from pathlib import Path

from pipeline.convert.export_dataset import CAMERA_KEYS

RENAME = {f"observation.images.{camera}": f"observation.images.camera{i}"
          for i, camera in enumerate(CAMERA_KEYS, start=1)}


def load_policy(checkpoint, device):
    path = Path(checkpoint).expanduser()
    if not (path / "config.json").is_file() or not (path / "model.safetensors").is_file():
        raise ValueError("缺少本地 SmolVLA 检查点，请指定 pretrained_model 目录")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    from lerobot.configs.policies import PreTrainedConfig
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy

    config = PreTrainedConfig.from_pretrained(path, local_files_only=True)
    config.device = device
    if (config.type != "smolvla" or config.adapt_to_pi_aloha or config.use_delta_joint_actions_aloha
            or config.action_feature.shape[0] not in (16, 26)
            or config.input_features["observation.state"].shape != config.action_feature.shape):
        raise ValueError("检查点需要使用 Kuavo 16 或 26 维绝对动作")
    policy = SmolVLAPolicy.from_pretrained(path, config=config, local_files_only=True)
    pre, post = make_pre_post_processors(
        config, pretrained_path=str(path), preprocessor_overrides={"device_processor": {"device": device}},
    )
    return policy, pre, post
