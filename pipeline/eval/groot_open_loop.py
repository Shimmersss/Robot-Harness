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


if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.eval.metrics import GROUPS, group_error, hold_still, phase_errors, weighted_errors, window_counts
from pipeline.gr00t.experiment import load_manifest, select_episodes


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
    def stack(cols):
        return np.concatenate([np.vstack(list(traj[c])) for c in cols], axis=-1)

    gt = stack([f"action.{k}" for k in GROUPS])
    state = stack([f"state.{k}" for k in GROUPS])
    pred = np.array(preds)[:length]
    return state, gt, pred, times


def plot(state, gt, pred, slices, title, path, horizon):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(7, 4, figsize=(20, 18), sharex=True)
    hold = hold_still(state, horizon)
    for col, g in enumerate(GROUPS):
        a, b = slices[g]
        for row in range(7):
            ax = axes[row][col]
            d = a + row
            if d >= b:
                ax.axis("off")
                continue
            ax.plot(state[:, d], color="0.7", lw=1, label="state")
            ax.plot(hold[:, d], color="C2", lw=0.8, label="hold")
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


def resolve_inputs(args, out):
    manifest = None
    if args.manifest:
        if not args.datasets_root or any(v is not None for v in (args.episodes, args.execution_horizon, args.denoising_steps)):
            raise ValueError("请指定 --datasets-root，清单模式下不另行指定片段、执行窗口或去噪步数")
        manifest = load_manifest(args.manifest, args.datasets_root)
        saved = Path(args.model_path).parent / "experiment.json"
        if not saved.is_file() or json.loads(saved.read_text()) != manifest:
            raise ValueError("检查点的训练清单缺失或与评测清单不符")
        args.dataset_path = [str(Path(args.datasets_root) / name) for name in manifest["eval_datasets"]]
        args.episodes, args.execution_horizon = manifest["requested"], manifest["horizon"]
        args.denoising_steps = manifest["denoising_steps"]
    if args.execution_horizon is None:
        args.execution_horizon = 16
    if args.denoising_steps is None:
        args.denoising_steps = 4
    if not 1 <= args.execution_horizon <= 16 or args.denoising_steps < 1:
        raise ValueError("执行窗口应为 1 至 16，去噪步数应为正整数")

    info = [json.loads((Path(d) / "meta/info.json").read_text()) for d in args.dataset_path]
    if len({(d["fps"], d["features"]["action"]["shape"][0]) for d in info}) != 1:
        raise ValueError("不同布局或帧率不能合并评测")
    available = [f"{di}:{ep}" for di, d in enumerate(info) for ep in range(d["total_episodes"])]
    found, missing = select_episodes(args.episodes, available)
    report = {"requested": args.episodes or available, "matched": found, "missing": missing}
    (out / "selection.json").write_text(json.dumps(report, indent=2))
    if missing or not found:
        raise ValueError(f"评测清单命中 {len(found)} 条，缺少 {missing}")
    return manifest, report, info


def episode_metrics(state, gt, pred, horizon, markers):
    valid, counts = window_counts(state, gt, pred, horizon)
    hold = hold_still(state, horizon)
    phases, origin = phase_errors(gt, pred, hold, markers, valid)
    return {
        **counts, "mae": group_error(gt[valid], pred[valid]) or dict.fromkeys(GROUPS),
        "baseline": group_error(gt[valid], hold[valid]), "markers": markers,
        "phase_source": origin, "phases": phases,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--dataset-path", nargs="+")
    source.add_argument("--manifest")
    ap.add_argument("--datasets-root")
    ap.add_argument("--episodes", nargs="+", help="只评这些示范，如 0:3 1:5，缺省评全部")
    ap.add_argument("--modality-config-path", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--execution-horizon", type=int)
    ap.add_argument("--denoising-steps", type=int)
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "summary.json").exists():
        ap.error("输出目录已有评测报告，请选择新的目录")
    try:
        manifest, selection, info = resolve_inputs(args, out)
    except (ValueError, KeyError, OSError) as exc:
        ap.error(str(exc))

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
    wanted = set(selection["matched"])
    resolved = {(e["dataset_index"], e["episode"]): e for e in manifest["evaluation"]} if manifest else {}
    rows, all_times, measured = [], [], []
    for di, dpath in enumerate(args.dataset_path):
        loader = LeRobotEpisodeLoader(dataset_path=dpath, modality_configs=modality)
        meta = json.loads((Path(dpath) / "meta/modality.json").read_text())["action"]
        slices = {g: (meta[g]["start"], meta[g]["end"]) for g in GROUPS}
        prov = Path(dpath) / "meta/kuavo_source.json"
        src = json.loads(prov.read_text()) if prov.is_file() else {}
        clips = {e["episode_index"]: e for e in src.get("episodes", [])}
        for ep in range(len(loader)):
            if f"{di}:{ep}" not in wanted:
                continue
            state, gt, pred, times = run_episode(policy, loader, ep, tag, args.execution_horizon)
            err = np.abs(gt - pred)
            all_times += times
            clip = clips.get(ep, {})
            name = f"d{di}-ep{ep:02d}"
            row = {**resolved.get((di, ep), {}), "dataset": Path(dpath).name, "dataset_index": di, "episode": ep,
                   "clip": clip.get("clip_id") or f"{Path(dpath).name}#{ep}", "frames": len(gt), "fps": info[di]["fps"],
                   "trace_file": name + ".npz", "holdout": True if manifest else None,
                   **episode_metrics(state, gt, pred, args.execution_horizon, clip.get("markers") or {}),
                   "max_abs": {g: float(err[:, a:b].max()) if np.isfinite(err[:, a:b]).all() else None
                               for g, (a, b) in slices.items()},
                   "record_range": {g: float(np.ptp(gt[:, a:b], axis=0).max()) for g, (a, b) in slices.items()}}
            if manifest and len(gt) != resolved[(di, ep)]["frames"]:
                raise ValueError(f"{di}:{ep} 的实测帧数与清单不一致")
            rows.append(row)
            measured.append(f"{di}:{ep}")
            plot(state, gt, pred, slices, f"{args.label} {Path(dpath).name} ep{ep} {row['clip']}",
                 out / f"{name}.png", args.execution_horizon)
            np.savez_compressed(out / row["trace_file"], state=state, record=gt, pred=pred)
            print(name, json.dumps(row["mae"]), flush=True)

    selection.update(matched=measured, missing=sorted(wanted - set(measured)))
    (out / "selection.json").write_text(json.dumps(selection, indent=2))
    if selection["missing"]:
        ap.error(f"实际读取器缺少 {selection['missing']}")
    summary = {
        "model_path": args.model_path, "label": args.label, "experiment": manifest["id"] if manifest else None,
        "execution_horizon": args.execution_horizon, "denoising_steps": args.denoising_steps,
        "episodes": rows, **selection,
        "overall_mae": weighted_errors(rows), "overall_baseline": weighted_errors(rows, "baseline"),
        "infer_ms_mean": float(np.mean(all_times[1:] or all_times) * 1000),
    }

    def cells(values):
        return " | ".join(f"{values[g]:.4f}" if values[g] is not None else "—" for g in GROUPS)

    lines = [f"# 开环评测 {args.label}", "", f"- 检查点为 `{Path(args.model_path).name}`",
             f"- 每 {args.execution_horizon} 帧推理一次，去噪 {args.denoising_steps} 步，"
             f"单次推理平均 {summary['infer_ms_mean']:.0f} ms", "",
             "| 数据集 | 示范 | 有效帧 | 左臂 | 左手 | 右臂 | 右手 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['dataset']} | {r['episode']} {r['clip']} | {r['valid_frames']} / {r['frames']} | "
                     + cells(r["mae"]) + " |")
    total = sum(r["valid_frames"] for r in rows)
    lines += [f"| 全部 |  | {total} | {cells(summary['overall_mae'])} |",
              f"| 保持段首状态 |  | {total} | {cells(summary['overall_baseline'])} |",
              "", "数值是平均绝对误差，手臂单位为弧度，手指与数据集中记录的单位相同。"]
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    # 汇总最后发布，监看器仅把写完的报告认作已完成。
    pending = out / ".summary.json.tmp"
    pending.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
    pending.replace(out / "summary.json")
    print(json.dumps(summary["overall_mae"]), "infer_ms", summary["infer_ms_mean"])


if __name__ == "__main__":
    main()
