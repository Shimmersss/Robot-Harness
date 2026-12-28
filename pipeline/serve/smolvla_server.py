"""SmolVLA 离线推理服务。仅绑定本机回环地址，返回 16 步绝对目标，不使用 ROS。

    python -m pipeline.serve.smolvla_server --model-path <pretrained_model> --profile <kuavo_source.json>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.convert.export_dataset import THUMB_AUX, reduce_hands
from pipeline.deploy.groot import mapping as M
from pipeline.deploy.groot.policy_server import Server
from pipeline.smolvla.adapter import RENAME, load_policy

HORIZON = 16


def action_groups(prediction, dim, thumb_aux=None):
    """输入为反归一化的绝对动作。手臂不加减状态。压缩手的辅助通道复用训练集统计。"""
    values = np.asarray(prediction, dtype=np.float32)
    if (values.ndim != 3 or values.shape[0] != 1 or values.shape[1] < HORIZON
            or values.shape[2] != dim or dim not in (16, 26) or not np.isfinite(values).all()):
        raise ValueError("动作块应为一批至少 16 步的有限预测值")
    values = values[:, :HORIZON]
    if dim == 26:
        return dict(zip(M.GROUPS, np.split(values, [7, 13, 20], axis=-1)))
    left, grip_l, right, grip_r = np.split(values, [7, 8, 15], axis=-1)
    result = {"left_arm": left, "right_arm": right}
    for name, grip in (("left_hand", grip_l), ("right_hand", grip_r)):
        median = (thumb_aux or {}).get(name, {}).get("action_median")
        if not isinstance(median, (int, float)) or not 0 <= median <= 1:
            raise ValueError(f"缺少 {name} 拇指辅助通道训练中位数")
        result[name] = np.repeat(grip, 6, axis=-1)
        result[name][:, :, THUMB_AUX] = median
    return result


def as_batch(observation, task, dim):
    import torch

    if observation["language"][M.LANGUAGE_KEY] != [[task]]:
        raise ValueError("任务与模型配置不符")
    parts = []
    for g in M.GROUPS:
        values = np.asarray(observation["state"][g], dtype=np.float32)
        if values.shape != (1, 1, M.DIMS[g]) or not np.isfinite(values).all():
            raise ValueError(f"{g} 状态形状或值异常")
        parts.append(values[:, 0])
    state = np.concatenate(parts, axis=1)
    if dim == 16:
        state = reduce_hands(state)
    batch = {"observation.state": torch.from_numpy(state), "task": [task]}
    for key in M.CAMERA_KEYS:
        image = np.asarray(observation["video"][key])
        if image.ndim != 5 or image.shape[:2] != (1, 1) or image.shape[-1] != 3 or image.dtype != np.uint8:
            raise ValueError(f"{key} 应为一张 RGB uint8 图像")
        batch[RENAME[f"observation.images.{key}"]] = torch.from_numpy(image[:, 0].copy()).permute(0, 3, 1, 2).float() / 255
    return batch


class SmolPolicy:
    def __init__(self, model_path, device, task, thumb_aux):
        self.policy, self.pre, self.post = load_policy(model_path, device)
        self.dim = self.policy.config.action_feature.shape[0]
        self.task = task
        self.thumb_aux = thumb_aux
        if self.policy.config.chunk_size < HORIZON:
            raise ValueError("检查点的动作块少于 16 步")
        if self.dim == 16 and not thumb_aux:
            raise ValueError("16 维策略须使用 grip1 数据集的 kuavo_source.json")

    def get_action(self, obs):
        import torch

        batch = as_batch(obs, self.task, self.dim)
        self.policy.reset()
        with torch.inference_mode():
            values = self.post(self.policy.predict_action_chunk(self.pre(batch))).float().cpu().numpy()
        return action_groups(values, self.dim, self.thumb_aux), {}


class SmolServer(Server):
    """复用 GR00T 的端点、观测解码和耗时记录，推理后端独立。"""

    def __init__(self, args):
        self.args = args
        self.profile = M.DeployProfile.load(args.profile)
        data = json.loads(Path(args.profile).read_text(encoding="utf-8"))
        aux = data.get("hand_reduction", {}).get("thumb_aux")
        self.policy = SmolPolicy(args.model_path, args.device, self.profile.task, aux)
        self.args.host = "127.0.0.1"
        self.args.denoising_steps = self.policy.policy.config.num_steps
        self.map, self.calls, self.running = map, 0, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--port", type=int, default=5555)
    SmolServer(ap.parse_args()).run()


if __name__ == "__main__":
    main()
