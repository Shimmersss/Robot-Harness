"""在 5090 上测 Kuavo-VLA-1.0：加载耗时、显存、单次推理耗时和零样本开环误差。

只做离线推理，不连机器人。复用乐聚 LeTools-Learning 自带的 lingbot-vla-v2 部署代码，
不修改其源码，只在子类里改两处，适配共享训练机：
1. 官方先在内存里用 fp32 建整模（约 25 GB），再把全部权重读进内存。这里改为直接在显卡上
   按 bf16 建模，并逐个分片加载到显卡，内存占用只剩单个分片的索引。
2. 由调用方提供的 lingbotvla_cli.yaml 决定视觉编码器的注意力实现（未装 flash-attn 时用 sdpa）。

用法（在 lingbot-vla-v2 仓库根目录运行，PYTHONPATH 含仓库根和补充依赖目录）：
  python bench_infer.py --model weights/LET-KUAVO-VLA-1.0-models/model/hf_ckpt \
      --norm weights/LET-KUAVO-VLA-1.0.json --samples samples-left.npz --out evals/xxx
"""

from __future__ import annotations

import argparse
import json
import os
import time
from glob import glob
from pathlib import Path

import numpy as np
import torch
from safetensors import safe_open
from transformers import PreTrainedModel

from deploy.lingbot_vla_v2_policy import LingbotVLAv2Server

CAMERAS = ("head_cam_h", "wrist_cam_l", "wrist_cam_r")

# 上游把语言模型和动作专家写死成 flash_attention_2，但推理时的联合注意力走它自己的 eager 实现，
# 视觉编码器用 sdpa，都不调用 flash-attn。这里只跳过构造时“是否安装”的检查；真被调用仍会报错。
_check_attn = PreTrainedModel._check_and_adjust_attn_implementation


def _check_attn_skip_flash(self, attn_implementation, *args, **kwargs):
    if attn_implementation == "flash_attention_2":
        return attn_implementation
    return _check_attn(self, attn_implementation, *args, **kwargs)


PreTrainedModel._check_and_adjust_attn_implementation = _check_attn_skip_flash


class LowMemServer(LingbotVLAv2Server):
    def load_vla(self, path_to_pi_model):
        prev = torch.get_default_dtype()
        torch.set_default_dtype(torch.bfloat16)
        try:
            with torch.device("cuda"):
                return super().load_vla(path_to_pi_model)
        finally:
            torch.set_default_dtype(prev)

    def load_model_weights(self, path_to_pi_model, strict=True):
        expected = set(self.vla.state_dict().keys())
        seen: set[str] = set()
        for file_path in sorted(glob(os.path.join(path_to_pi_model, "*.safetensors"))):
            with safe_open(file_path, framework="pt", device="cuda") as f:
                part = {k: f.get_tensor(k) for k in f.keys()}
            result = self.vla.load_state_dict(part, strict=False)
            if result.unexpected_keys:
                raise RuntimeError(f"{file_path} 有模型里不存在的键：{result.unexpected_keys[:5]}")
            seen.update(part)
            del part
            torch.cuda.empty_cache()
        missing = expected - seen
        if strict and missing:
            raise RuntimeError(f"缺少 {len(missing)} 个权重，例如 {sorted(missing)[:5]}")


class PatchEmbedAsLinear(torch.nn.Module):
    """核与步长相同、每块只输出一个位置的 Conv3d，等价于把块拉平后做一次线性变换。"""

    def __init__(self, conv: torch.nn.Conv3d):
        super().__init__()
        plain = conv.kernel_size == conv.stride and conv.groups == 1 and set(conv.dilation) == {1}
        if not plain or any(conv.padding):
            raise ValueError(f"不能等价替换：{conv}")
        self.kernel_size = conv.kernel_size
        self.weight, self.bias = conv.weight, conv.bias

    def forward(self, x):
        if tuple(x.shape[2:]) != tuple(self.kernel_size):
            raise ValueError(f"输入块 {tuple(x.shape)} 与核 {self.kernel_size} 不符")
        out = torch.nn.functional.linear(x.flatten(1), self.weight.flatten(1), self.bias)
        return out[:, :, None, None, None]


def replace_patch_conv(model: torch.nn.Module) -> int:
    count = 0
    for module in list(model.modules()):
        for name, child in list(module.named_children()):
            if isinstance(child, torch.nn.Conv3d):
                setattr(module, name, PatchEmbedAsLinear(child))
                count += 1
    return count


def to_observation(samples, i: int, task: str | None) -> dict:
    obs = {f"observation.images.{cam}": samples[cam][i] for cam in CAMERAS}
    obs["observation.state"] = torch.from_numpy(samples["state"][i].astype(np.float32))
    obs["task"] = task or str(samples["task"][i])
    return obs


def to16(pred: dict) -> np.ndarray:
    """infer 已按 configs/robot_configs/kuavo.yaml 还原成数据集的 action：[左臂7, 左手1, 右臂7, 右手1]。"""
    out = np.asarray(pred["action"], dtype=np.float32)
    if out.shape != (50, 16):
        raise RuntimeError(f"输出形状 {out.shape}，应为 (50, 16)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--norm", required=True, help="发布权重自带的归一化统计 json")
    ap.add_argument("--samples", nargs="+", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--task", default=None, help="覆盖样本里的任务文本")
    ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--compile", action="store_true")
    ap.add_argument("--linear-patch", action="store_true", help="用等价线性层替换图像切块的 Conv3d，torch 2.9 下 bf16 极慢")
    ap.add_argument("--seed", type=int, default=0, help="去噪起始噪声的随机种子")
    ap.add_argument("--min-free-gb", type=float, default=18.0)
    args = ap.parse_args()

    free, total = torch.cuda.mem_get_info()
    if free / 2**30 < args.min_free_gb:
        raise SystemExit(f"显卡空闲 {free / 2**30:.1f} GB，低于 {args.min_free_gb} GB，未加载")
    args.out.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    server = LowMemServer(
        args.model,
        robot_norm_path=args.norm,
        use_length=50,
        chunk_ret=True,
        use_bf16=True,
        use_compile=args.compile,
    )
    server.reset(robo_name="kuavo")
    if args.linear_patch and replace_patch_conv(server.vla) != 1:
        raise RuntimeError("应恰好替换一个 Conv3d")
    torch.cuda.synchronize()
    load_s = time.time() - t0
    mem_after_load = torch.cuda.memory_allocated() / 2**30
    torch.cuda.reset_peak_memory_stats()

    report = {
        "model": args.model,
        "norm": args.norm,
        "compile": args.compile,
        "linear_patch": args.linear_patch,
        "seed": args.seed,
        "load_seconds": round(load_s, 1),
        "gpu_alloc_after_load_gb": round(mem_after_load, 2),
        "params_b": round(sum(p.numel() for p in server.vla.parameters()) / 1e9, 3),
        "groups": {},
    }
    if args.compile:
        # 让编译后的 randn 与未编译时取同一串随机数，才能逐帧比较两者输出。
        import torch._inductor.config as inductor_config

        inductor_config.fallback_random = True
    torch.manual_seed(args.seed)
    for path in args.samples:
        s = np.load(path, allow_pickle=False)
        n = len(s["state"])
        preds, lat = [], []
        for i in range(n):
            obs = to_observation(s, i, args.task)
            torch.cuda.synchronize()
            t = time.perf_counter()
            out = server.infer(obs)
            torch.cuda.synchronize()
            lat.append(time.perf_counter() - t)
            p = to16(out)  # 单帧且 chunk_ret 时，infer 已去掉批维，返回 (chunk, dim)
            if not np.isfinite(p).all():
                raise RuntimeError(f"{path} 第 {i} 帧输出非有限值")
            preds.append(p)
        preds = np.stack(preds)
        gt = s["gt_action"]
        err = np.abs(preds - gt)
        timed = lat[args.warmup:] if n > args.warmup else lat
        name = Path(path).stem
        np.savez_compressed(args.out / f"pred-{name}.npz", pred=preds, gt=gt, episode=s["episode"], frame=s["frame"])
        report["groups"][name] = {
            "frames": n,
            "latency_ms_median": round(1000 * float(np.median(timed)), 1),
            "latency_ms_max": round(1000 * float(np.max(timed)), 1),
            "latency_ms_first": round(1000 * lat[0], 1),
            "mae_left_arm": round(float(err[..., 0:7].mean()), 4),
            "mae_left_grip": round(float(err[..., 7].mean()), 4),
            "mae_right_arm": round(float(err[..., 8:15].mean()), 4),
            "mae_right_grip": round(float(err[..., 15].mean()), 4),
            "mae_first_step_arm": round(float(np.concatenate([err[:, 0, 0:7], err[:, 0, 8:15]], -1).mean()), 4),
        }
        print(name, json.dumps(report["groups"][name], ensure_ascii=False))
    report["gpu_peak_during_infer_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    report["gpu_reserved_gb"] = round(torch.cuda.memory_reserved() / 2**30, 2)
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "groups"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
