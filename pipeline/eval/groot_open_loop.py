"""GR00T 检查点开环评测：逐段示范每隔 execution_horizon 帧推理一次，把预测动作和记录动作对齐比较。

在训练机的 GR00T 环境里运行（需要 torch、gr00t，视频解码需要 FFmpeg 4–7）：

    python groot_open_loop.py --model-path <checkpoint-N> --dataset-path <groot-v21 数据集> [...] --out-dir <目录>

推理和取帧沿用 GR00T 仓库 gr00t/eval/open_loop_eval.py 的流程；
另外按左臂、左手、右臂、右手四组算平均绝对误差，每段示范存一张 26 维对比图，汇总写入 summary.json 和 summary.md。
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import importlib.util
import json
import logging
from pathlib import Path
import sys
import time

import numpy as np


GROUPS = ["left_arm", "left_hand", "right_arm", "right_hand"]


def register_modality(path: str) -> None:
    spec = importlib.util.spec_from_file_location("kuavo_leju_config", str(Path(path).resolve()))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kuavo_leju_config"] = mod
    spec.loader.exec_module(mod)


def run_episode(policy, loader, traj_id, embodiment_tag, horizon):
    from gr00t.data.dataset.sharded_single_step_dataset import extract_step_data
    from gr00t.data.utils import parse_observation_gr00t

    traj = loader[traj_id]
    length = len(traj)
    cfgs = deepcopy(loader.modality_configs)
    cfgs.pop("action")
    preds, times = [], []
    for step in range(0, length, horizon):
        dp = extract_step_data(traj, step, cfgs, embodiment_tag)
        obs = {f"state.{k}": v for k, v in dp.states.items()}
        obs.update({f"video.{k}": np.array(v) for k, v in dp.images.items()})
        for key in loader.modality_configs["language"].modality_keys:
            obs[key] = dp.text
        parsed = parse_observation_gr00t(obs, loader.modality_configs)
        t0 = time.time()
        chunk, _ = policy.get_action(parsed)
        times.append(time.time() - t0)
        for j in range(horizon):
            preds.append(np.concatenate([np.atleast_1d(chunk[k][0][j]) for k in GROUPS]))
    stack = lambda cols: np.concatenate([np.vstack(list(traj[c])) for c in cols], axis=-1)
    gt = stack([f"action.{k}" for k in GROUPS])
    state = stack([f"state.{k}" for k in GROUPS])
    pred = np.array(preds)[:length]
    return state, gt, pred, times


def plot(state, gt, pred, slices, title, path, horizon):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(7, 4, figsize=(20, 18), sharex=True)
    for col, g in enumerate(GROUPS):
        a, b = slices[g]
        for row in range(7):
            ax = axes[row][col]
            d = a + row
            if d >= b:
                ax.axis("off")
                continue
            ax.plot(state[:, d], color="0.7", lw=1, label="state")
            ax.plot(gt[:, d], color="C0", lw=1.2, label="record")
            ax.plot(pred[:, d], color="C1", lw=1.2, label="pred")
            for x in range(0, len(gt), horizon):
                ax.axvline(x, color="0.9", lw=0.5, zorder=0)
            ax.set_title(f"{g}[{row}]", fontsize=9)
            ax.tick_params(labelsize=7)
    axes[0][0].legend(fontsize=7)
    fig.suptitle(title)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=80)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    ap.add_argument("--dataset-path", nargs="+", required=True)
    ap.add_argument("--episodes", nargs="*", default=None,
                    help="只评这些示范，写成 <数据集序号>:<episode>，如 0:3 1:5；缺省评全部")
    ap.add_argument("--modality-config-path", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--execution-horizon", type=int, default=16)
    ap.add_argument("--denoising-steps", type=int, default=4)
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING)
    register_modality(args.modality_config_path)
    import torch
    from gr00t.data.dataset.lerobot_episode_loader import LeRobotEpisodeLoader
    from gr00t.data.embodiment_tags import EmbodimentTag
    from gr00t.policy.gr00t_policy import Gr00tPolicy

    tag = EmbodimentTag.NEW_EMBODIMENT
    policy = Gr00tPolicy(embodiment_tag=tag, model_path=args.model_path,
                         device="cuda" if torch.cuda.is_available() else "cpu")
    policy.model.action_head.num_inference_timesteps = args.denoising_steps
    modality = policy.get_modality_config()

    wanted = None
    if args.episodes:
        wanted = {tuple(int(x) for x in e.split(":")) for e in args.episodes}

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, all_err, all_times = [], [], []
    for di, dpath in enumerate(args.dataset_path):
        loader = LeRobotEpisodeLoader(dataset_path=dpath, modality_configs=modality)
        meta = json.loads((Path(dpath) / "meta" / "modality.json").read_text())["action"]
        slices = {g: (meta[g]["start"], meta[g]["end"]) for g in GROUPS}
        src = json.loads((Path(dpath) / "meta" / "kuavo_source.json").read_text())
        clips = {e["episode_index"]: e.get("clip_id", "") for e in src.get("episodes", [])}
        for ep in range(len(loader)):
            if wanted is not None and (di, ep) not in wanted:
                continue
            state, gt, pred, times = run_episode(policy, loader, ep, tag, args.execution_horizon)
            err = np.abs(gt - pred)
            all_err.append(err)
            all_times += times[1:]
            row = {"dataset": Path(dpath).name, "dataset_index": di, "episode": ep,
                   "clip": clips.get(ep, ""), "frames": len(gt),
                   "mae": {g: float(err[:, a:b].mean()) for g, (a, b) in slices.items()},
                   "max_abs": {g: float(err[:, a:b].max()) for g, (a, b) in slices.items()},
                   "record_range": {g: float(np.ptp(gt[:, a:b], axis=0).max()) for g, (a, b) in slices.items()}}
            rows.append(row)
            name = f"d{di}-ep{ep:02d}-{row['clip'] or 'clip'}"
            plot(state, gt, pred, slices, f"{args.label} {Path(dpath).name} ep{ep} {row['clip']}",
                 out / f"{name}.png", args.execution_horizon)
            np.savez_compressed(out / f"{name}.npz", state=state, record=gt, pred=pred)
            print(name, json.dumps(row["mae"]), flush=True)

    err = np.concatenate(all_err)
    summary = {
        "model_path": args.model_path, "label": args.label,
        "execution_horizon": args.execution_horizon, "denoising_steps": args.denoising_steps,
        "episodes": rows,
        "overall_mae": {g: float(err[:, slices[g][0]:slices[g][1]].mean()) for g in GROUPS},
        "infer_ms_mean": float(np.mean(all_times) * 1000) if all_times else None,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    lines = [f"# 开环评测 {args.label}", "", f"- 检查点：`{args.model_path}`",
             f"- 每 {args.execution_horizon} 帧推理一次，去噪 {args.denoising_steps} 步；单次推理平均 {summary['infer_ms_mean']:.0f} ms", "",
             "| 数据集 | 示范 | 帧数 | 左臂 | 左手 | 右臂 | 右手 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['dataset']} | {r['episode']} {r['clip']} | {r['frames']} | "
                     + " | ".join(f"{r['mae'][g]:.4f}" for g in GROUPS) + " |")
    lines.append("| 全部 |  | " + str(len(err)) + " | "
                 + " | ".join(f"{summary['overall_mae'][g]:.4f}" for g in GROUPS) + " |")
    lines += ["", "数值是平均绝对误差，手臂单位为弧度，手指与数据集中记录的单位相同。"]
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary["overall_mae"]), "infer_ms", summary["infer_ms_mean"])


if __name__ == "__main__":
    main()
