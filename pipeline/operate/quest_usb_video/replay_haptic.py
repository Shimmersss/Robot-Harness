"""离线回放 Bag，输出手柄震动的接触时段和发送统计，用于调阈值。不连机器人和头显。

    python3 replay_haptic.py <bag> [--hand-profile swapped_hands]

需要 rosbags（训练台环境里已有）。时间按 Bag 消息时间推进，每 30 ms 一拍。
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from haptic import BOTH, LEFT, RIGHT, STOP, DEFAULT_HAND_PROFILE, HAND_PROFILES, HandHaptics  # noqa: E402

TICK_S = 0.03
NAMES = {LEFT: "左手柄", RIGHT: "右手柄"}


def replay(path, profile):
    from rosbags.highlevel import AnyReader
    from rosbags.typesys import Stores, get_typestore
    h = HandHaptics(profile)
    intervals = {LEFT: [], RIGHT: []}
    open_at = {LEFT: None, RIGHT: None}
    frames = stops = 0
    with AnyReader([Path(path)], default_typestore=get_typestore(Stores.ROS1_NOETIC)) as reader:
        topics = {"/dexhand/state", "/control_robot_hand_position"}
        conns = [c for c in reader.connections if c.topic in topics]
        t0 = reader.start_time
        next_tick = 0.0
        for conn, stamp, raw in reader.messages(connections=conns):
            now = (stamp - t0) / 1e9
            while next_tick <= now:
                cmds = h.tick(next_tick)
                frames += len(cmds)
                stops += sum(1 for c in cmds if c[:2] == (BOTH, STOP))
                contacts = h.contacts(next_tick) or {}
                for ctl in (LEFT, RIGHT):
                    active = contacts.get(ctl, (False, 0))[0]
                    if active and open_at[ctl] is None:
                        open_at[ctl] = next_tick
                    elif not active and open_at[ctl] is not None:
                        intervals[ctl].append((open_at[ctl], next_tick))
                        open_at[ctl] = None
                next_tick += TICK_S
            msg = reader.deserialize(raw, conn.msgtype)
            if conn.topic == "/dexhand/state":
                h.on_state(now, list(msg.position), list(msg.velocity), list(msg.effort))
            else:
                h.on_command(now, list(msg.left_hand_position), list(msg.right_hand_position))
        for ctl in (LEFT, RIGHT):
            if open_at[ctl] is not None:
                intervals[ctl].append((open_at[ctl], next_tick))
    return intervals, frames, stops, next_tick


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bag")
    ap.add_argument("--hand-profile", default=DEFAULT_HAND_PROFILE, choices=sorted(HAND_PROFILES))
    args = ap.parse_args()
    intervals, frames, stops, duration = replay(args.bag, args.hand_profile)
    print("%s  时长 %.1f s  映射 %s" % (Path(args.bag).name, duration, args.hand_profile))
    for ctl in (LEFT, RIGHT):
        spans = intervals[ctl]
        total = sum(b - a for a, b in spans)
        print("  %s：%d 段，共 %.1f s" % (NAMES[ctl], len(spans), total))
        for a, b in spans:
            print("    %6.2f – %6.2f s（%.2f s）" % (a, b, b - a))
    print("  发送 %d 帧，其中停止帧 %d" % (frames, stops))


if __name__ == "__main__":
    main()
