"""训练 ACT，或 ACT 加训练用的 JEPA 预测器。两者除预测器和它带来的损失外完全相同。

    python -m pipeline.act.train <v3 数据集> <输出目录> --steps 50000 [--jepa 1.0] [--device cuda]

JEPA：编码器把当前画面和关节压成特征，预测器按示范动作分 6 段往后推，猜 2 秒后的特征，再与 2 秒后画面算出的特征比对。
2 秒后的画面同时再学一次之后的动作，防止特征坍缩。预测器只在训练时用，保存的检查点就是普通 ACT。
`--jepa 0` 只保留“之后的动作”这一项，用来排除多看一倍画面带来的好处。
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

CHUNK, SEGMENTS, FPS = 30, 6, 15
STD_FLOOR = 0.01  # 仿真里右臂不动，标准差接近 0，不设下限会把极小的差别放大成千上万倍


class Predictor(nn.Module):
    """压缩层加逐段推演。每路画面和关节各压成一个向量。"""

    def __init__(self, dim, action_dim, views, width=128):
        super().__init__()
        self.views, size = views, width * (views + 1)
        self.squeeze = nn.Linear(dim, width)
        self.norm = nn.LayerNorm(size, elementwise_affine=False)
        self.step = nn.Sequential(nn.Linear(size + action_dim * CHUNK // SEGMENTS, 512), nn.GELU(),
                                  nn.Linear(512, 512), nn.GELU(), nn.Linear(512, size))

    def feature(self, tokens):
        """tokens 是编码器输出：隐变量、关节、逐路画面。隐变量看过示范动作，不用。"""
        views = tokens[2:].chunk(self.views)
        return self.norm(self.squeeze(torch.stack([tokens[1], *[v.mean(0) for v in views]], 1)).flatten(1))

    def forward(self, now, actions):
        for part in actions.chunk(SEGMENTS, 1):
            now = self.norm(now + self.step(torch.cat([now, part.flatten(1)], -1)))
        return now


class Trainer(nn.Module):
    def __init__(self, policy, jepa):
        super().__init__()
        self.policy, self.weight, self.tokens = policy, jepa, None
        config = policy.config
        self.predictor = None
        if jepa:
            self.predictor = Predictor(config.dim_model, config.action_feature.shape[0], len(config.image_features))
        policy.model.encoder.register_forward_hook(lambda _, __, out: setattr(self, "tokens", out))

    def split(self, batch):
        """现在和 2 秒后两份输入。末尾不足 2 秒的样本没有后一份。"""
        keys = ["observation.state", *self.policy.config.image_features]
        now = {k: batch[k][:, 0] for k in keys} | {k: batch[k][:, :CHUNK] for k in ("action", "action_is_pad")}
        valid = ~batch["observation.state_is_pad"][:, 1]
        later = {k: batch[k][valid, 1] for k in keys} | {k: batch[k][valid, CHUNK:] for k in ("action", "action_is_pad")}
        return now, later, valid

    def forward(self, batch):
        if self.weight is None:
            loss, logs = self.policy(batch)
            return loss, logs
        now, later, valid = self.split(batch)
        loss, logs = self.policy(now)
        tokens = self.tokens
        if not valid.any():
            return loss, logs
        after, more = self.policy(later)
        loss, logs["later_l1"] = loss + after, more["l1_loss"]
        if self.predictor is not None:
            start, target = self.predictor.feature(tokens[:, valid]), self.predictor.feature(self.tokens).detach()
            guess = self.predictor(start, now["action"][valid])
            jepa = F.smooth_l1_loss(guess, target)
            loss = loss + self.weight * jepa
            with torch.no_grad():  # 小于 1 说明猜得比“假设什么都没变”好。spread 接近 0 说明特征坍缩
                still = F.smooth_l1_loss(start, target)
                logs.update(jepa=jepa.item(), jepa_vs_still=(jepa / still.clamp_min(1e-8)).item())
                if len(target) > 1:
                    logs["spread"] = target.std(0).mean().item()
        return loss, logs


def floor_std(stats):
    for key in ("observation.state", "action"):
        stats[key]["std"] = np.maximum(np.asarray(stats[key]["std"], dtype=np.float32), STD_FLOOR)
    return stats


def load_data(root, jepa):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata

    name = f"local/{Path(root).name}"
    meta = LeRobotDatasetMetadata(name, root=root)
    if meta.fps != FPS or meta.features["action"]["shape"][0] != 26:
        raise SystemExit("需要 15 Hz、26 维的训练集")
    times = {"action": [i / FPS for i in range(CHUNK * (1 if jepa is None else 2))]}
    if jepa is not None:
        times |= {k: [0.0, CHUNK / FPS] for k in ("observation.state", *meta.camera_keys)}
    data = LeRobotDataset(name, root=root, delta_timestamps=times, video_backend="pyav")
    floor_std(data.meta.stats)
    return data


def make(data, device, small=False, pretrained=True):
    from lerobot.configs.types import FeatureType
    from lerobot.datasets.utils import dataset_to_policy_features
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors

    features = dataset_to_policy_features(data.meta.features)
    outputs = {k: v for k, v in features.items() if v.type is FeatureType.ACTION}
    size = dict(dim_model=64, dim_feedforward=128, n_heads=4, n_encoder_layers=1, n_vae_encoder_layers=1) if small else {}
    config = ACTConfig(input_features={k: v for k, v in features.items() if k not in outputs}, output_features=outputs,
                       chunk_size=CHUNK, n_action_steps=CHUNK, device=device, push_to_hub=False,
                       pretrained_backbone_weights="ResNet18_Weights.IMAGENET1K_V1" if pretrained else None, **size)
    policy = ACTPolicy(config).to(device)
    return policy, *make_pre_post_processors(config, dataset_stats=data.meta.stats)


def train(args):
    torch.manual_seed(args.seed)
    data = load_data(args.dataset, args.jepa)
    policy, pre, post = make(data, args.device, args.small, not args.no_pretrained)
    torch.manual_seed(args.seed + 1)  # 三种设置的 ACT 初值和取样顺序一致
    model = Trainer(policy, args.jepa).to(args.device).train()
    groups = policy.get_optim_params()
    if model.predictor is not None:
        groups.append({"params": list(model.predictor.parameters())})
    optimizer = torch.optim.AdamW(groups, lr=policy.config.optimizer_lr, weight_decay=policy.config.optimizer_weight_decay)
    order = torch.Generator().manual_seed(args.seed)
    loader = torch.utils.data.DataLoader(data, args.batch, shuffle=True, drop_last=True, generator=order,
                                         num_workers=args.workers, persistent_workers=args.workers > 0,
                                         pin_memory=args.device == "cuda")
    args.out.mkdir(parents=True, exist_ok=False)
    source = json.loads((Path(args.dataset) / "meta/kuavo_source.json").read_text(encoding="utf-8"))
    info = {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()} | {
        "dataset_name": source["dataset"], "episodes": data.num_episodes, "frames": len(data), "chunk": CHUNK,
        "parameters": sum(p.numel() for p in policy.parameters())}
    (args.out / "train.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    step, began = 0, time.time()
    with open(args.out / "log.jsonl", "a", encoding="utf-8") as log:
        while step < args.steps:
            for batch in loader:
                extra = {k: v.to(args.device) for k, v in batch.items() if k.endswith("_is_pad")}
                batch = pre(batch) | extra
                with torch.autocast(args.device, torch.bfloat16, enabled=args.device == "cuda"):
                    loss, logs = model(batch)
                if not torch.isfinite(loss):
                    raise SystemExit(f"第 {step} 步损失不是有限值，停止训练")
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                norm = nn.utils.clip_grad_norm_(model.parameters(), 10.0)
                optimizer.step()
                step += 1
                if step % args.log_every == 0 or step == 1:
                    row = {"step": step, "loss": loss.item(), **logs, "grad": norm.item(), "seconds": round(time.time() - began, 1)}
                    log.write(json.dumps(row) + "\n")
                    log.flush()
                    print(" ".join(f"{k}={v:.4g}" for k, v in row.items()), flush=True)
                if step % args.save_every == 0 or step == args.steps:
                    save(args.out / f"step-{step:06d}", policy, pre, post, model.predictor)
                if step >= args.steps:
                    break
    return args.out / f"step-{step:06d}"


def save(folder, policy, pre, post, predictor=None):
    policy.save_pretrained(folder)
    pre.save_pretrained(folder)
    post.save_pretrained(folder)
    if predictor is not None:  # 留作检查，部署不用
        torch.save(predictor.state_dict(), folder / "predictor.pt")


def load(folder, device):
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors

    from lerobot.configs.policies import PreTrainedConfig

    config = PreTrainedConfig.from_pretrained(folder, local_files_only=True)
    config.device = device
    config.pretrained_backbone_weights = None  # 权重在检查点里，不再下载
    policy = ACTPolicy.from_pretrained(folder, config=config, local_files_only=True).to(device).eval()
    pre, post = make_pre_post_processors(config, pretrained_path=str(folder),
                                         preprocessor_overrides={"device_processor": {"device": device}})
    return policy, pre, post


def main():
    parser = argparse.ArgumentParser(description="训练 ACT 或 ACT 加 JEPA 预测器")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--steps", type=int, default=50_000)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--jepa", type=float, help="JEPA 损失权重。不写就是普通 ACT")
    parser.add_argument("--device", default="cuda", choices=["cpu", "cuda", "mps"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--log-every", type=int, default=50)
    parser.add_argument("--save-every", type=int, default=10_000)
    parser.add_argument("--small", action="store_true", help="缩小模型，只用来检查流程")
    parser.add_argument("--no-pretrained", action="store_true", help="不用 ImageNet 预训练的 ResNet-18")
    train(parser.parse_args())


if __name__ == "__main__":
    main()
