"""推理加速的耗时与精度对比。在上位机断网容器里跑，直接调用策略，不连机器人。

第一个方案作为精度参考，其余方案依次叠加。每个方案：预热 → 各帧固定随机种子取动作、与参考比 →
用三路 JPEG 连续请求（含解码）测耗时。结果随时写盘。

    python -m pipeline.deploy.groot.bench --dataset /dataset /dataset-c5 --episode 4 4 \
        --cases raw linear vision_cg dit_cg lang_cg decode3 --requests 100 --out /evidence/bench.json
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace

import numpy as np

from pipeline.deploy.groot import mapping as M

ARM = np.r_[0:7, 13:20]
HAND = np.r_[7:13, 20:26]
ARM_TOL, HAND_TOL = 0.002, 0.01


def load_frames(dataset: Path, episode: int, frames: list[int]):
    import pandas as pd

    from pipeline.eval.groot_server_check import hand_event_frames, read_frames

    df = pd.read_parquet(dataset / f"data/chunk-000/episode_{episode:06d}.parquet")
    state = np.stack(df["observation.state"].to_numpy()).astype(np.float32)
    action = np.stack(df["action"].to_numpy()).astype(np.float32)
    wanted = sorted(set(frames) | set(hand_event_frames(action)))
    video = {c: read_frames(dataset / f"videos/chunk-000/observation.images.{c}/episode_{episode:06d}.mp4", set(wanted))
             for c in M.CAMERA_KEYS}
    return [{"name": f"{dataset.name}:{f}", "seed": 1457 + f, "state": state[f], "recorded": action[f:f + 16],
             "images": {c: video[c][f] for c in M.CAMERA_KEYS}} for f in wanted]


def jpeg_request(sample, profile):
    """还原成上位机会发的请求：三路话题的 JPEG。数据集里头部图像已旋转过，先转回去。"""
    from PIL import Image

    out = {}
    for cam in M.CAMERA_KEYS:
        buf = io.BytesIO()
        Image.fromarray(M.model_image(cam, sample["images"][cam], profile)).save(buf, "JPEG", quality=90)
        out[profile.topic_for(cam)] = buf.getvalue()
    return {"video_jpeg": out, "state26": sample["state"], "task": profile.task}


def stage_times(policy, run, n: int) -> dict:
    """分段计时（毫秒，中位数）。每段结束都等 GPU 算完，所以总和会比正常请求略长。"""
    import torch

    model, vlm = policy.model, policy.model.backbone.model
    targets = {"processor": (type(policy.processor), "__call__"), "collate": (policy, "collate_fn"),
               "backbone": (model.backbone, "forward"), "vision": (vlm.visual, "forward"),
               "language": (vlm.language_model, "forward"), "action_head": (model.action_head, "get_action"),
               "dit_x4": (model.action_head.model, "forward")}
    total, saved = {}, []

    def wrap(name, fn):
        def timed(*a, **k):
            torch.cuda.synchronize()
            t = time.perf_counter()
            out = fn(*a, **k)
            torch.cuda.synchronize()
            total.setdefault(name, []).append((time.perf_counter() - t) * 1000)
            return out
        return timed

    for name, (obj, attr) in targets.items():
        fn = getattr(obj, attr)
        saved.append((obj, attr, fn))
        setattr(obj, attr, wrap(name, fn))
    rows = []
    for i in range(n):
        total.clear()
        t = time.perf_counter()
        run(i)
        rows.append({"total": (time.perf_counter() - t) * 1000, **{k: sum(v) for k, v in total.items()}})
    for obj, attr, fn in saved:
        setattr(obj, attr, fn)
    return {k: round(float(np.median([r[k] for r in rows])), 1) for k in rows[0]}


def soak(args):
    """经 ZMQ 连续请求真实推理服务，计客户端看到的完整往返时间，逐分钟记录。"""
    import sys

    sys.path.insert(0, "reference/kuavo-groot-deploy")
    from policy_client_lite import PolicyClientLite

    profile = M.DeployProfile.load("pipeline/deploy/groot/profiles/foam-box-20261207.json")
    samples = [s for d, e in zip(args.dataset, args.episode) for s in load_frames(Path(d), e, args.frames)]
    requests = [jpeg_request(s, profile) for s in samples]
    client = PolicyClientLite(port=args.port)
    deadline = time.time() + 180   # 等模型加载和编译
    while True:
        try:
            if client.ping():
                break
        except Exception:
            pass
        if time.time() > deadline:
            raise SystemExit("推理服务 180 秒内没有就绪")
        time.sleep(1)
    minutes, errors, t_start, count = [], 0, time.time(), 0
    everything = []
    while time.time() - t_start < args.soak_minutes * 60:
        lat, t_min = [], time.time()
        while time.time() - t_min < 60:
            t = time.perf_counter()
            try:
                out = client.get_action(requests[count % len(requests)])
                errors += not all(np.isfinite(out[g]).all() for g in M.GROUPS)
            except RuntimeError as e:
                errors += 1
                print("[错误]", e, flush=True)
            lat.append((time.perf_counter() - t) * 1000)
            count += 1
        everything += lat
        minutes.append([round(float(v)) for v in (np.median(lat), np.percentile(lat, 95), np.max(lat))])
        done = {"requests": count, "errors": errors, "minutes_p50_p95_max": minutes,
                "first10": [round(v) for v in everything[:10]],
                "p50": round(float(np.median(everything))), "p95": round(float(np.percentile(everything, 95))),
                "p99": round(float(np.percentile(everything, 99))), "max": round(max(everything)),
                "over_450": sum(v > 450 for v in everything), "over_500": sum(v > 500 for v in everything)}
        args.out.write_text(json.dumps(done, ensure_ascii=False, indent=2))
        print(len(minutes), minutes[-1], "errors", errors, flush=True)
    print("SOAK_COMPLETE", json.dumps({k: v for k, v in done.items() if k != "minutes_p50_p95_max"}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", nargs="+", required=True)
    ap.add_argument("--episode", nargs="+", type=int, required=True)
    ap.add_argument("--frames", nargs="+", type=int, default=[16, 64, 128])
    ap.add_argument("--cases", nargs="+", default=["raw", "linear", "vision_cg", "dit_cg", "lang_cg", "decode3"])
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--requests", type=int, default=100)
    ap.add_argument("--warmup", type=int, default=6)
    ap.add_argument("--soak-minutes", type=float, default=0, help="改为连接已启动的推理服务，连续请求这么多分钟")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    if args.soak_minutes:
        return soak(args)

    import torch

    from pipeline.deploy.groot import accel
    from pipeline.deploy.groot.policy_server import Server

    server = Server(SimpleNamespace(
        profile="pipeline/deploy/groot/profiles/foam-box-20261207.json",
        modality_config_path="pipeline/gr00t/leju_config.py", model_path="/checkpoint", device="cuda:0",
        denoising_steps=4, threads=args.threads))
    policy = server.policy
    samples = [s for d, e in zip(args.dataset, args.episode) for s in load_frames(Path(d), e, args.frames)]
    requests = [jpeg_request(s, server.profile) for s in samples]
    apply = {
        "raw": lambda: None,   # 完全没改的原版
        "linear": lambda: accel.linear_vision_patch(policy),
        "vision": lambda: accel.batch_vision(policy),
        "vision_cg": lambda: accel.batch_vision(policy, "cudagraphs"),
        "dit": lambda: accel.cache_dit(policy),
        "dit_cg": lambda: accel.cache_dit(policy, "cudagraphs"),
        "lang": lambda: accel.fast_backbone(policy),
        "lang_cg": lambda: accel.fast_backbone(policy, "cudagraphs"),
        "decode3": lambda: server.parallel_decode(3),
    }

    def act(s, images=None, seed=None):
        torch.manual_seed(s["seed"] if seed is None else seed)
        out, _ = policy.get_action(M.build_observation(images or s["images"], s["state"], server.profile.task))
        return np.concatenate([np.asarray(out[g], np.float64)[0] for g in M.GROUPS], axis=1)

    report = {"torch_threads": torch.get_num_threads(), "frames": [s["name"] for s in samples], "cases": {}}
    ref = None
    for case in args.cases:
        apply[case]()
        warm = []
        for i in range(args.warmup):
            t = time.perf_counter()
            act(samples[i % len(samples)])
            warm.append(round((time.perf_counter() - t) * 1000))
        acts = [act(s) for s in samples]
        repeat = [act(s) for s in samples]   # 同一方案跑两遍，量出自身波动；也能发现缓存了旧画面
        ref = ref if ref is not None else acts
        # 反向检查：喂进别的画面、换随机种子，差值必须明显不为零，否则说明对比本身测不出问题
        n = len(samples)
        stale = [act(s, images=samples[(i + n // 2) % n]["images"]) for i, s in enumerate(samples)]
        reseed = [act(s, seed=s["seed"] + 1) for s in samples]
        diff = [np.abs(a - r) for a, r in zip(acts, ref)]
        self_diff = max(float(np.abs(a - b).max()) for a, b in zip(acts, repeat))
        err = [np.abs(a - s["recorded"])[:len(s["recorded"])] for a, s in zip(acts, samples)]
        lat, dec = [], []
        for i in range(args.requests):
            t = time.perf_counter()
            r = server.get_action(requests[i % len(requests)])
            lat.append((time.perf_counter() - t) * 1000)
            dec.append(r["_server"]["decode_ms"])
        row = {
            "warmup_ms": warm,
            "arm_diff_max": max(float(d[:, ARM].max()) for d in diff),
            "hand_diff_max": max(float(d[:, HAND].max()) for d in diff),
            "repeat_diff_max": self_diff,
            "wrong_image_arm_diff_min": min(float(np.abs(a - r)[:, ARM].max()) for a, r in zip(stale, ref)),
            "other_seed_arm_diff_min": min(float(np.abs(a - r)[:, ARM].max()) for a, r in zip(reseed, ref)),
            "arm_err_first_half": float(np.mean([e[:8, ARM].mean() for e in err])),
            "arm_err_second_half": float(np.mean([e[8:, ARM].mean() for e in err])),
            "gpu_mem_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        }
        row["stages_ms"] = stage_times(policy, lambda i: server.get_action(requests[i % len(requests)]), 20)
        row["accuracy_ok"] = row["arm_diff_max"] <= ARM_TOL and row["hand_diff_max"] <= HAND_TOL
        if lat:
            row["latency_ms"] = {k: round(float(v)) for k, v in zip(
                ("p50", "p95", "max", "decode_p50"),
                (np.median(lat), np.percentile(lat, 95), np.max(lat), np.median(dec)))}
        report["cases"][case] = row
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(case, json.dumps(row), flush=True)
    print("BENCH_COMPLETE")


if __name__ == "__main__":
    main()
