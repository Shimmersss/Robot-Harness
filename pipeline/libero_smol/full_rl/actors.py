"""同一全量微调权重上的三种更新范围。仅保存发生训练的参数。"""

from pathlib import Path
import json
import math
import torch
from torch import nn
from safetensors.torch import load_file, save_file

if __package__:
    from . import sft
else:
    import sft


class LowRank(nn.Module):
    """冻结原线性层，增加秩为 r 的增量。零初始化第二个矩阵。"""

    def __init__(self, linear, rank=8):
        super().__init__()
        self.base = linear.requires_grad_(False)
        self.down = nn.Linear(
            linear.in_features,
            rank,
            bias=False,
            device=linear.weight.device,
            dtype=linear.weight.dtype,
        )
        self.up = nn.Linear(
            rank,
            linear.out_features,
            bias=False,
            device=linear.weight.device,
            dtype=linear.weight.dtype,
        )
        nn.init.kaiming_uniform_(self.down.weight, a=math.sqrt(5))
        nn.init.zeros_(self.up.weight)
        self.scale = 2.0

    @property
    def weight(self):
        return self.base.weight

    @property
    def bias(self):
        return self.base.bias

    def forward(self, x):
        return self.base(x) + self.scale * self.up(self.down(x))


def select(policy, scope):
    policy.eval().requires_grad_(False)
    if scope == "full":
        sft.configure(policy, "full")
    elif scope == "head":
        for name, p in policy.named_parameters():
            p.requires_grad_(sft.family(name) in ("expert", "projection"))
    elif scope == "lora":
        targets = {
            "q_proj",
            "v_proj",
            "state_proj",
            "action_in_proj",
            "action_out_proj",
        }
        paths = [
            name
            for name, layer in policy.named_modules()
            if isinstance(layer, nn.Linear) and name.rsplit(".", 1)[-1] in targets
        ]
        for name in paths:
            parent, key = name.rsplit(".", 1)
            module = policy.get_submodule(parent)
            setattr(module, key, LowRank(getattr(module, key)))
        if not paths:
            raise ValueError("没有找到低秩训练层")
    else:
        raise ValueError(scope)
    trainable = {n: p for n, p in policy.named_parameters() if p.requires_grad}
    groups = {sft.family(n) for n in trainable}
    expected = (
        {"projection", "expert"}
        if scope == "head"
        else {"projection", "expert", "vision", "language"}
    )
    if not groups >= expected or (scope == "head" and groups != expected):
        raise ValueError(str(groups))
    if scope == "lora" and not all(
        n.endswith((".up.weight", ".down.weight")) for n in trainable
    ):
        raise ValueError("训练范围有误")
    return trainable


def opt_groups(trainable, scope, method):
    # PPO 的一个动作是整块 224 维向量，概率比对参数变化敏感。
    rates = {
        "ppo": {"head": 1.0e-7, "lora": 6e-6, "full": 1.0e-7},
        "recap": {"head": 8e-6, "lora": 2e-4, "full": 8e-6},
    }
    lr = rates[method][scope]
    groups = {}
    for name, param in trainable.items():
        rate = (
            lr * 0.1
            if scope == "full" and sft.family(name) not in ("expert", "projection")
            else lr
        )
        groups.setdefault(rate, []).append(param)
    return [{"params": ps, "lr": k} for k, ps in groups.items()]


def settings(policy, scope, method, trainable, groups):
    return dict(
        method=method,
        scope=scope,
        base=sft.digest(Path("results/full/policy.safetensors")),
        updated=sum(p.numel() for p in trainable.values()),
        total=sum(p.numel() for p in policy.parameters()),
        lr=[
            dict(rate=g["lr"], parameters=sum(p.numel() for p in g["params"]))
            for g in groups
        ],
        rank=8 if scope == "lora" else None,
        alpha=16 if scope == "lora" else None,
    )


def save(path, policy, scope, initial):
    path.mkdir(exist_ok=True, parents=True)
    deltas = sft.audit(policy, initial)
    for group, r in deltas["groups"].items():
        if bool(r.get("enabled")) != bool(r.get("changed_scalars")):
            raise ValueError(f"实际更新模块不符 {group}")
    sft.core.save_json(path / "change.json", deltas)
    tensors = {
        n: p.detach().cpu().contiguous()
        for n, p in policy.named_parameters()
        if p.requires_grad
    }
    dst = path / "policy.safetensors"
    save_file(tensors, str(dst))
    sft.core.save_json(
        path / "weights.json",
        dict(scope=scope, sha256=sft.digest(dst), bytes=dst.stat().st_size),
    )


def restore(path, policy, scope):
    proof = json.loads((path / "weights.json").read_text())
    dst = path / "policy.safetensors"
    if proof["scope"] != scope or sft.digest(dst) != proof["sha256"]:
        raise ValueError("权重文件校验失败")
    if json.loads((path / "settings.json").read_text())["base"] != sft.digest(
        Path("results/full/policy.safetensors")
    ):
        raise ValueError("未匹配微调权重")
    params = select(policy, scope)
    tensors = load_file(dst, device="cpu")
    if set(params) != set(tensors):
        raise ValueError("参数集合不匹配")
    with torch.no_grad():
        for name, p in params.items():
            p.copy_(tensors[name])
    policy.eval().requires_grad_(False)
