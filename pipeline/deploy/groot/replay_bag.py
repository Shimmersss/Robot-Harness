"""用录好的 bag 走一遍完整部署链路（不连机器人）：上位机逻辑 → 推理服务 → 机器人指令 → 下位机安全闸门。

按 bag 时间推进，每隔 execution_horizon 个 15 Hz 步取一次最新的三路 JPEG、手臂角和手指反馈，经 UpperCore 请求推理，
把动作块换成 /kuavo_arm_traj（度）和 /control_robot_hand_position 字段；每一步再用该时刻录到的实测手臂角过一遍 LowerCore。
输出：与录到指令的误差、下位机判为故障或暂停的次数和原因、推理往返耗时。

    python -m pipeline.deploy.groot.replay_bag --bag <clean bag> --profile <profile.json> --port 15555 [--execution-horizon 8]

注意这是开环回放：机器人当时跟随的是人的遥操作，不是模型，所以"与实测差距"一项偏保守地反映模型和人的差别。
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
import json
from pathlib import Path

import numpy as np

from pipeline.deploy.groot import mapping as M
from pipeline.deploy.groot.client import PolicyClient
from pipeline.deploy.groot.lower_node import LowerCore
from pipeline.deploy.groot.upper_node import UpperCore

DT = 1.0 / 15


def load(path: Path, profile: M.DeployProfile):
    from rosbags.highlevel import AnyReader

    cams = {profile.topic_for(k): [] for k in M.CAMERA_KEYS}
    sig = {"/sensors_data_raw": [], "/dexhand/state": [], "/kuavo_arm_traj": [], "/control_robot_hand_position": []}
    with AnyReader([path]) as r:
        conns = [c for c in r.connections if c.topic in cams or c.topic in sig]
        for c, t, raw in r.messages(connections=conns):
            m = r.deserialize(raw, c.msgtype)
            if c.topic in cams:
                cams[c.topic].append((t, m.data.tobytes()))
            elif c.topic == "/sensors_data_raw":
                sig[c.topic].append((t, np.asarray(m.joint_data.joint_q, dtype=np.float64)[12:26]))
            elif c.topic == "/control_robot_hand_position":
                sig[c.topic].append((t, np.concatenate([np.asarray(m.left_hand_position, float), np.asarray(m.right_hand_position, float)])))
            else:
                sig[c.topic].append((t, np.asarray(m.position, dtype=np.float64)))
    return cams, sig


def latest(items, t):
    i = bisect_right([s for s, _ in items], t) - 1
    return None if i < 0 else items[i]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bag", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--execution-horizon", type=int, default=8)
    ap.add_argument("--max-speed", type=float, default=0.5)
    ap.add_argument("--max-gap", type=float, default=0.25)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    profile = M.DeployProfile.load(args.profile)
    cams, sig = load(Path(args.bag), profile)
    client = PolicyClient(args.host, args.port, timeout_ms=30000)
    assert client.ping(), "推理服务不通"
    info = client.call("info")
    upper = UpperCore(profile, client, args.execution_horizon)
    head = cams[profile.topic_for("head_cam_h")]
    t0 = max(items[0][0] for items in list(cams.values()) + list(sig.values()))
    t_end = min(items[-1][0] for items in list(cams.values()) + list(sig.values()))
    lower = LowerCore(profile, args.max_speed, args.max_gap, 0.5, 1.5, 0.1)
    rows, rtts, decisions, faults = [], [], {}, []
    t = t0
    while t + args.execution_horizon * DT * 1e9 <= t_end:
        jpeg = {topic: latest(items, t)[1] for topic, items in cams.items()}
        arm = latest(sig["/sensors_data_raw"], t)[1]
        hand = latest(sig["/dexhand/state"], t)[1]
        out = upper.request(jpeg, arm, hand)
        rtts.append(out["rtt_ms"])
        for k, (arm_cmd, hand12) in enumerate(out["steps"]):
            ts = t + int(k * DT * 1e9)
            rec_arm = latest(sig["/kuavo_arm_traj"], ts)[1]
            rec_hand = latest(sig["/control_robot_hand_position"], ts)[1]
            cur = latest(sig["/sensors_data_raw"], ts)[1]
            d = lower.step(ts / 1e9, cur, 0.0, arm_cmd, hand12, 0.0, 0.0, False)
            decisions[d["decision"]] = decisions.get(d["decision"], 0) + 1
            if d["decision"] == "fault":
                faults.append({"t_s": (ts - t0) / 1e9, "reason": d["reason"]})
                lower = LowerCore(profile, args.max_speed, args.max_gap, 0.5, 1.5, 0.1)
            u8l, u8r = M.hand_fields_u8(hand12)
            rows.append({
                "t_s": (ts - t0) / 1e9,
                "arm_err_deg": float(np.abs(np.degrees(arm_cmd) - rec_arm).max()),
                "arm_err_deg_mean": float(np.abs(np.degrees(arm_cmd) - rec_arm).mean()),
                "hand_err": float(np.abs(np.array(u8l + u8r) - rec_hand).mean()),
                "gap_to_current_rad": float(np.abs(np.asarray(arm_cmd) - cur).max()),
            })
        t += int(args.execution_horizon * DT * 1e9)
    summary = {
        "bag": Path(args.bag).name, "model_path": info.get("model_path"), "steps": len(rows),
        "requests": len(rtts), "rtt_ms_median": float(np.median(rtts)), "rtt_ms_max": float(np.max(rtts)),
        "arm_err_deg_mean": float(np.mean([r["arm_err_deg_mean"] for r in rows])),
        "arm_err_deg_p95_of_max": float(np.quantile([r["arm_err_deg"] for r in rows], 0.95)),
        "hand_err_mean_0_100": float(np.mean([r["hand_err"] for r in rows])),
        "gap_to_current_rad_max": float(max(r["gap_to_current_rad"] for r in rows)),
        "lower_decisions": decisions, "faults": faults,
    }
    print(json.dumps(summary, ensure_ascii=False))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "steps": rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
