"""GR00T 推理服务检查：用不依赖 torch 的客户端，拿 GR00T v2.1 数据集里的真实帧请求动作。

不连机器人。检查：
1. ping 通；
2. 返回 left_arm/left_hand/right_arm/right_hand 四组（键名带不带 "action." 前缀都认，实际键名写进结果），形状 (1,16,7/6/7/6)，没有 NaN/Inf；
3. 手臂输出是绝对关节角还是相对增量：分别和记录的动作、"当前状态 + 输出"比较，看哪个对得上；
4. 单次请求耗时；
5. 手臂误差和“保持当前姿态不动”的误差对比，误差不比它小的帧说明不了模型好坏；
6. 验收帧有没有覆盖抓、放：动作窗口内录到的手部指令有变化才算。--hand-events 会自动在每次手部变化前加帧。

PASS 只看第 1、2 项。第 5、6 项另外报告，不改变 PASS。

    python groot_server_check.py --host 127.0.0.1 --port 5555 --dataset <groot-v21 数据集> --episode 4 \
        --frames 16 64 128 --hand-events

客户端沿用 reference/kuavo-groot-deploy/policy_client_lite.py（pickle + ZMQ）。依赖 numpy、pyzmq、pandas、pyarrow、av。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

import av
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
GROUPS = {"left_arm": 7, "left_hand": 6, "right_arm": 7, "right_hand": 6}
CAMS = ["head_cam_h", "wrist_cam_l", "wrist_cam_r"]
TASK_KEY = "annotation.human.action.task_description"
HORIZON = 16
HAND_IDX = np.r_[7:13, 20:26]
ARM_IDX = np.r_[0:7, 13:20]
HAND_MOVE = 0.1          # 手部指令（0–1）在窗口内变化超过这么多，算一次抓或放
EVENT_LEADS = (12, 4)    # 在手部变化前多少帧取观测


def hand_event_frames(action: np.ndarray, horizon: int = HORIZON, leads=EVENT_LEADS) -> list[int]:
    """手部指令每次变化之前的取帧位置。相隔不到 horizon 帧的变化算同一次。"""
    moved = np.flatnonzero(np.abs(np.diff(action[:, HAND_IDX], axis=0)).max(axis=1) > 0.02) + 1
    starts = [int(f) for i, f in enumerate(moved) if i == 0 or f - moved[i - 1] >= horizon]
    return sorted({f - lead for f in starts for lead in leads if 0 <= f - lead <= len(action) - horizon})


def window_metrics(pred: np.ndarray, rec: np.ndarray, state: np.ndarray) -> dict:
    """pred、rec 为 (T,26) 的预测和录到的动作，state 为取观测那一帧的 26 维状态。"""
    hand_range = lambda a: float(np.ptp(a[:, HAND_IDX], axis=0).max())  # noqa: E731
    rec_hand = rec[:, HAND_IDX]
    return {
        "arm_mae": float(np.abs(pred - rec)[:, ARM_IDX].mean()),
        "arm_mae_hold_still": float(np.abs(state - rec)[:, ARM_IDX].mean()),
        "hand_mae": float(np.abs(pred[:, HAND_IDX] - rec_hand).mean()),
        # 手部基线：整个窗口保持录到的第一步，用来看预测有没有跟上抓放
        "hand_mae_hold_still": float(np.abs(rec_hand[:1] - rec_hand).mean()),
        "hand_range_recorded": hand_range(rec),
        "hand_range_predicted": hand_range(pred),
        "covers_hand_event": hand_range(rec) > HAND_MOVE,
    }


def read_frames(path: Path, wanted: set[int]) -> dict[int, np.ndarray]:
    out = {}
    with av.open(str(path)) as c:
        for i, f in enumerate(c.decode(video=0)):
            if i in wanted:
                out[i] = f.to_ndarray(format="rgb24")
            if len(out) == len(wanted):
                break
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--episode", type=int, default=0)
    ap.add_argument("--frames", type=int, nargs="+", default=[0, 64, 128])
    ap.add_argument("--hand-events", action="store_true", help="另外加入抓、放之前的帧")
    ap.add_argument("--out", default=None, help="把结果写成 JSON")
    args = ap.parse_args()

    ds = Path(args.dataset)
    info = json.loads((ds / "meta" / "info.json").read_text())
    chunk = args.episode // info.get("chunks_size", 1000)
    df = pd.read_parquet(ds / f"data/chunk-{chunk:03d}/episode_{args.episode:06d}.parquet")
    tasks = {json.loads(l)["task_index"]: json.loads(l)["task"]
             for l in (ds / "meta" / "tasks.jsonl").read_text().splitlines() if l.strip()}
    state_all = np.stack(df["observation.state"].to_numpy()).astype(np.float32)
    action_all = np.stack(df["action"].to_numpy()).astype(np.float32)
    if args.hand_events:
        args.frames = sorted(set(args.frames) | set(hand_event_frames(action_all)))
        print("验收帧", args.frames, flush=True)
    outside = [f for f in args.frames if not 0 <= f < len(action_all)]
    if outside:
        ap.error("帧 %s 超出范围：这条示范只有 %d 帧" % (outside, len(action_all)))
    frames = {cam: read_frames(ds / f"videos/chunk-{chunk:03d}/observation.images.{cam}/episode_{args.episode:06d}.mp4",
                               set(args.frames)) for cam in CAMS}

    sys.path.insert(0, str(ROOT / "reference" / "kuavo-groot-deploy"))
    from policy_client_lite import PolicyClientLite  # 延迟导入：只用指标函数时不需要 pyzmq

    client = PolicyClientLite(args.host, args.port, timeout_ms=30000)
    result = {"ping": client.ping(), "frames": []}
    print("ping", result["ping"], flush=True)
    if not result["ping"]:
        sys.exit(1)

    ok = True
    for fi in args.frames:
        s = state_all[fi]
        state, o = {}, 0
        for g, d in GROUPS.items():
            state[g] = s[o:o + d][None, None, :]
            o += d
        obs = {
            "video": {cam: frames[cam][fi][None, None] for cam in CAMS},
            "state": state,
            "language": {TASK_KEY: [[tasks[int(df["task_index"].iloc[fi])]]]},
        }
        t0 = time.time()
        act = client.get_action(obs)
        ms = (time.time() - t0) * 1000
        rec = action_all[fi:fi + HORIZON]
        row = {"frame": fi, "ms": round(ms, 1), "returned_keys": sorted(act), "keys": {}}
        o = 0
        preds = []
        for g, d in GROUPS.items():
            k = f"action.{g}" if f"action.{g}" in act else g
            v = np.asarray(act.get(k), dtype=float) if k in act else np.zeros(0)
            good = v.shape == (1, 16, d) and np.isfinite(v).all()
            ok &= bool(good)
            entry = {"shape": list(v.shape), "finite": bool(np.isfinite(v).all())}
            if good:
                pred = v[0, : len(rec)]
                preds.append(pred)
                r = rec[:, o:o + d]
                entry["mae_as_absolute"] = float(np.abs(pred - r).mean())
                if g.endswith("_arm"):
                    entry["mae_as_state_plus_output"] = float(np.abs(s[o:o + d] + pred - r).mean())
            row["keys"][g] = entry
            o += d
        if len(preds) == len(GROUPS):
            row["window"] = window_metrics(np.concatenate(preds, axis=1), rec, s)
        result["frames"].append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    missing = {g for g in GROUPS if g not in act and f"action.{g}" not in act}
    result["pass"] = bool(ok and not missing)
    windows = {r["frame"]: r["window"] for r in result["frames"] if "window" in r}
    result["hand_event_frames"] = [f for f, w in windows.items() if w["covers_hand_event"]]
    result["not_better_than_hold_still"] = [f for f, w in windows.items() if w["arm_mae"] > 0.999 * w["arm_mae_hold_still"]]
    print("PASS" if result["pass"] else f"FAIL missing={missing}")
    if not result["hand_event_frames"]:
        print("注意：没有一帧覆盖抓或放，看不出对抓放的影响。加 --hand-events")
    if result["not_better_than_hold_still"]:
        print("注意：这些帧的手臂误差不比原地不动小：", result["not_better_than_hold_still"])
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
