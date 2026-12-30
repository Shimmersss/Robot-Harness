"""共享成功奖惩下的回报、优势和策略目标。"""

import numpy as np
import torch
from torch import nn


class Value(nn.Module):
    def __init__(self, bins=1):
        super().__init__()
        self.cnn = nn.Sequential(
            nn.Conv2d(6, 24, 5, 2, 2),
            nn.SiLU(),
            nn.Conv2d(24, 32, 3, 2, 1),
            nn.SiLU(),
            nn.Conv2d(32, 32, 3, 2, 1),
            nn.SiLU(),
            nn.Flatten(),
        )
        self.mlp = nn.Sequential(
            nn.Linear(32 * 4 * 4 + 8, 128), nn.SiLU(), nn.Linear(128, bins)
        )

    def forward(self, x, s):
        return self.mlp(torch.cat([self.cnn(x), s], dim=-1))


def features(pairs, states, stats, device):
    # 只读取本回合在决策点已获得的输入。
    x = np.ascontiguousarray(np.asarray(pairs)[:, :, ::8, ::8])
    rgb = (
        torch.as_tensor(x, device=device)
        .permute(0, 1, 4, 2, 3)
        .reshape(-1, 6, 32, 32)
        .float()
        / 127.5
        - 1
    )
    ss = stats["state"]
    s = (np.asarray(states) - ss["mean"]) / ss["std"]
    return rgb, torch.as_tensor(s, dtype=torch.float32, device=device).clamp(-6, 6)


def gae(rewards, values, ends, lam=0.95):
    if not (len(rewards) == len(values) == len(ends)) or not ends[-1]:
        raise ValueError("回合边界不完整")
    a = np.zeros(len(rewards), dtype=np.float64)
    tail = value = 0.0
    for t in range(len(a) - 1, -1, -1):
        if ends[t]:
            tail = value = 0.0
        tail = rewards[t] + value - values[t] + lam * tail
        value = values[t]
        a[t] = tail
    return a, a + np.asarray(values)


def adv_tags(start, end, cost, terminal, override, population):
    adv = cost + np.where(terminal, 0.0, end) - start
    threshold = float(np.quantile(adv[population], 0.30))
    return adv, (adv > threshold) | override, threshold


def sample_command(mu, rng, sigma=0.075, common=0.026):
    # 每个动作独立扰动和同一块共享的扰动，均在标准化动作空间采样。
    return (
        mu
        + sigma * torch.randn(mu.shape, device=mu.device, generator=rng)
        + common * torch.randn((1, mu.shape[-1]), device=mu.device, generator=rng)
    )


def quadratic(diff, sigma=0.075, common=0.026):
    # 每条轴的协方差为 sigma² I + common² 11ᵀ，按常量方向和正交方向分解。
    avg = diff.mean(dim=-2, keepdim=True)
    n = diff.shape[-2]
    return ((diff - avg) / sigma).square().sum((-1, -2)) + n * avg.square().sum(
        (-1, -2)
    ) / (sigma**2 + n * common**2)


def ppo_loss(mean, old_mean, sample, adv, clip=0.2):
    # 概率在限幅前的随机变量上计算。环境的限幅是确定性映射。
    log_ratio = 0.5 * (quadratic(sample - old_mean) - quadratic(sample - mean))
    ratio = log_ratio.clamp(-30, 30).exp()
    surrogate = torch.minimum(ratio * adv, ratio.clamp(1 - clip, 1 + clip) * adv)
    kl = 0.5 * quadratic(mean - old_mean)
    return -surrogate.mean(), kl.mean(), ratio
