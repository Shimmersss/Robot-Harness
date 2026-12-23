"""用录好的 bag 离线核对部署映射：部署时从原始话题算出的模型输入、换算出的机器人指令，是否与训练数据一致。

    python -m pipeline.deploy.groot.check_against_bag --dataset <GR00T v2.1 或 LeRobot v3 数据集> \
        --bags <clean_bags 目录> --profile <profile.json> [--episodes 0 4] [--frames-per-episode 5]

对每个抽查帧：
1. 在 bag 的头部图像里找与数据集头部帧最像的一张，在它前后各一帧中取状态最吻合的一帧定下对应时刻；
2. 按 profile 取三路图像、处理成模型输入，与数据集视频帧比较（数据集是 H.264，允许有压缩误差）；
   同时计算"头部不旋转""腕部不交换"的误差作对照；
3. 取该时刻最近的 /sensors_data_raw、/dexhand/state，按 profile 算 26 维状态，与数据集状态比较；对照"左右手不交换"；
4. 取最近的 /kuavo_arm_traj、/control_robot_hand_position，算 26 维动作与数据集比较；
   再把数据集动作当作模型输出，经 robot_command 换算回指令，与录到的指令比较（手臂换成度，手指四舍五入到整数）。
不连机器人，不连推理服务。
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
import json
from pathlib import Path
import sys

import av
import numpy as np
import pandas as pd

from pipeline.deploy.groot import mapping as M

TOPICS_STATE = ("/sensors_data_raw", "/dexhand/state")
TOPICS_CMD = ("/kuavo_arm_traj", "/control_robot_hand_position")


def load_bag(path: Path, profile: M.DeployProfile):
    from rosbags.highlevel import AnyReader

    cams = {k: [] for k in M.CAMERA_KEYS}
    topic_key = {profile.topic_for(k): k for k in M.CAMERA_KEYS}
    other = {"/left_wrist_camera/color/image_raw/compressed", "/right_wrist_camera/color/image_raw/compressed"}
    raw_wrists = {t: [] for t in other}
    sig = {t: [] for t in TOPICS_STATE + TOPICS_CMD}
    with AnyReader([path]) as r:
        conns = [c for c in r.connections if c.topic in topic_key or c.topic in sig or c.topic in other]
        for c, stamp, raw in r.messages(connections=conns):
            msg = r.deserialize(raw, c.msgtype)
            if c.topic in sig:
                if c.topic == "/sensors_data_raw":
                    v = np.asarray(msg.joint_data.joint_q, dtype=np.float64)
                elif c.topic == "/control_robot_hand_position":
                    v = (np.asarray(msg.left_hand_position, dtype=np.float64), np.asarray(msg.right_hand_position, dtype=np.float64))
                else:
                    v = np.asarray(msg.position, dtype=np.float64)
                sig[c.topic].append((stamp, v))
            else:
                payload = msg.data.tobytes()
                if c.topic in topic_key:
                    cams[topic_key[c.topic]].append((stamp, payload))
                if c.topic in raw_wrists:
                    raw_wrists[c.topic].append((stamp, payload))
    return cams, raw_wrists, sig


def nearest(items, t):
    stamps = [s for s, _ in items]
    i = bisect_left(stamps, t)
    cand = [j for j in (i - 1, i) if 0 <= j < len(items)]
    j = min(cand, key=lambda j: abs(stamps[j] - t))
    return items[j][1], abs(stamps[j] - t) / 1e9


def video_frames(path: Path, wanted):
    out = {}
    with av.open(str(path)) as c:
        for i, f in enumerate(c.decode(video=0)):
            if i in wanted:
                out[i] = f.to_ndarray(format="rgb24")
            if len(out) == len(wanted):
                break
    return out


def mae(a, b):
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def small(img):
    return img[::8, ::8].astype(np.int16)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--bags", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--episodes", type=int, nargs="*", default=None)
    selection = ap.add_mutually_exclusive_group()
    selection.add_argument("--frames-per-episode", type=int, default=5)
    selection.add_argument("--frames", type=int, nargs="+", help="各段指定帧号，从 0 开始")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    profile = M.DeployProfile.load(args.profile)
    swapped = M.DeployProfile.load(args.profile)
    swapped.hand_feedback = {"physical_left": profile.hand_feedback["physical_right"],
                             "physical_right": profile.hand_feedback["physical_left"]}
    swapped.hand_command_field = {"physical_left": profile.hand_command_field["physical_right"],
                                  "physical_right": profile.hand_command_field["physical_left"]}
    ds = Path(args.dataset)
    info = json.loads((ds / "meta/info.json").read_text())
    src = json.loads((ds / "meta/kuavo_source.json").read_text())
    if src.get("task") != profile.task:
        sys.exit(f"profile 任务 {profile.task!r} 与数据集 {src.get('task')!r} 不同")
    eps = src["episodes"] if args.episodes is None else [e for e in src["episodes"] if e["episode_index"] in args.episodes]
    if not eps or (args.episodes and set(args.episodes) != {e["episode_index"] for e in eps}):
        ap.error("未找到全部指定示范")
    if args.frames_per_episode < 1:
        ap.error("每段至少检查一帧")
    report = []
    worst = {"head": 0.0, "wrist": 0.0, "state": 0.0, "action": 0.0, "arm_cmd_deg": 0.0, "hand_cmd": 0.0}
    for ep in eps:
        ei = ep["episode_index"]
        chunk = ei // info.get("chunks_size", 1000)
        df = pd.read_parquet(ds / info["data_path"].format(episode_chunk=chunk, episode_index=ei))
        n = len(df)
        if args.frames:
            picks = sorted(set(args.frames))
        else:
            picks = sorted({round(i * (n - 1) / max(1, args.frames_per_episode - 1)) for i in range(args.frames_per_episode)})
        if not n or picks[0] < 0 or picks[-1] >= n:
            ap.error(f"示范 {ei} 帧号越界，共 {n} 帧")
        vids = {k: video_frames(ds / info["video_path"].format(episode_chunk=chunk, video_key=f"observation.images.{k}", episode_index=ei), set(picks))
                for k in M.CAMERA_KEYS}
        cams, raw_wrists, sig = load_bag(Path(args.bags) / ep["clean_bag"], profile)
        head_small = [(s, small(M.model_image("head_cam_h", M.decode_jpeg(p), profile))) for s, p in cams["head_cam_h"]]
        for fi in picks:
            target = small(vids["head_cam_h"][fi])
            scores = [float(np.abs(h - target).mean()) for _, h in head_small]
            j0 = int(np.argmin(scores))
            st = np.asarray(df["observation.state"].iloc[fi], dtype=np.float32)

            def state_err(j):
                tj = cams["head_cam_h"][j][0]
                q, _ = nearest(sig["/sensors_data_raw"], tj)
                h, _ = nearest(sig["/dexhand/state"], tj)
                return float(np.abs(M.state_vector(q, h, profile) - st).max())

            # 相邻两帧头部画面可能几乎一样，在画面最像的一帧前后各一帧里取状态最吻合的一帧
            cand = [j for j in (j0 - 1, j0, j0 + 1) if 0 <= j < len(cams["head_cam_h"])]
            j = min(cand, key=state_err)
            t = cams["head_cam_h"][j][0]
            row = {"episode": ei, "clip": ep.get("clip_id"), "frame": fi, "bag_head_index": j,
                   "offset_from_best_image": j - j0}
            head_raw = M.decode_jpeg(cams["head_cam_h"][j][1])
            row["head_mae"] = mae(M.model_image("head_cam_h", head_raw, profile), vids["head_cam_h"][fi])
            row["head_mae_unrotated"] = mae(head_raw, vids["head_cam_h"][fi])
            for k in ("wrist_cam_l", "wrist_cam_r"):
                payload, dt = nearest(cams[k], t)
                row[f"{k}_mae"] = mae(M.model_image(k, M.decode_jpeg(payload), profile), vids[k][fi])
                other_topic = [x for x in raw_wrists if x != profile.topic_for(k)][0]
                payload2, _ = nearest(raw_wrists[other_topic], t)
                row[f"{k}_mae_other_topic"] = mae(M.decode_jpeg(payload2), vids[k][fi])
                row[f"{k}_dt_s"] = round(dt, 4)
            q, dq = nearest(sig["/sensors_data_raw"], t)
            h, dh = nearest(sig["/dexhand/state"], t)
            row["state_max_abs"] = float(np.abs(M.state_vector(q, h, profile) - st).max())
            row["state_max_abs_hands_unswapped"] = float(np.abs(M.state_vector(q, h, swapped) - st).max())
            row["state_dt_s"] = [round(dq, 4), round(dh, 4)]
            arm_deg, da = nearest(sig["/kuavo_arm_traj"], t)
            (lhp, rhp), dc = nearest(sig["/control_robot_hand_position"], t)
            act = np.asarray(df["action"].iloc[fi], dtype=np.float32)
            row["action_max_abs"] = float(np.abs(M.action_vector_from_commands(arm_deg, lhp, rhp, profile) - act).max())
            row["action_max_abs_hands_unswapped"] = float(np.abs(M.action_vector_from_commands(arm_deg, lhp, rhp, swapped) - act).max())
            arm_rad, fields = M.robot_command(act, profile)
            row["arm_cmd_max_abs_deg"] = float(np.abs(np.degrees(arm_rad) - arm_deg).max())
            u8l, u8r = M.hand_fields_u8(M.hand_command_12(fields))
            row["hand_cmd_max_abs"] = float(max(np.abs(np.array(u8l) - lhp).max(), np.abs(np.array(u8r) - rhp).max()))
            row["cmd_dt_s"] = [round(da, 4), round(dc, 4)]
            report.append(row)
            worst["head"] = max(worst["head"], row["head_mae"])
            worst["wrist"] = max(worst["wrist"], row["wrist_cam_l_mae"], row["wrist_cam_r_mae"])
            worst["state"] = max(worst["state"], row["state_max_abs"])
            worst["action"] = max(worst["action"], row["action_max_abs"])
            worst["arm_cmd_deg"] = max(worst["arm_cmd_deg"], row["arm_cmd_max_abs_deg"])
            worst["hand_cmd"] = max(worst["hand_cmd"], row["hand_cmd_max_abs"])
            print(json.dumps(row, ensure_ascii=False), flush=True)
    print("worst", json.dumps(worst))
    if args.out:
        Path(args.out).write_text(json.dumps({"worst": worst, "frames": report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
