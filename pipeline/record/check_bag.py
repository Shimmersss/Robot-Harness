#!/usr/bin/env python3
"""检查 Kuavo 演示 bag，输出各话题的录制时间和频率。"""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

CAMERAS = (
    "/head_camera/color/image_raw/compressed",
    "/left_wrist_camera/color/image_raw/compressed",
    "/right_wrist_camera/color/image_raw/compressed",
)
STATES = ("/sensors_data_raw", "/dexhand/state")
COMMANDS = ("/kuavo_arm_traj", "/control_robot_hand_position")
MAX_GAP_NS = 1_000_000_000


@dataclass
class TopicStats:
    count: int = 0
    first_ns: int = 0
    last_ns: int = 0
    max_gap_ns: int = 0

    def add(self, stamp_ns):
        if self.count == 0:
            self.first_ns = stamp_ns
        else:
            self.max_gap_ns = max(self.max_gap_ns, stamp_ns - self.last_ns)
        self.last_ns = stamp_ns
        self.count += 1


def format_stamp(stamp_ns):
    return datetime.fromtimestamp(stamp_ns / 1e9, timezone.utc).isoformat(
        timespec="milliseconds"
    )


def check_bag(bag, require_continuous=False, require_actions=False):
    stats = {topic: TopicStats() for topic in CAMERAS + STATES + COMMANDS}
    for topic, _, stamp in bag.read_messages(raw=True):
        if topic not in stats:
            stats[topic] = TopicStats()
        stats[topic].add(stamp.to_nsec())

    for topic, entry in stats.items():
        span_ns = entry.last_ns - entry.first_ns
        rate = f"{(entry.count - 1) * 1e9 / span_ns:.2f} Hz" if span_ns > 0 else "—"
        start = format_stamp(entry.first_ns) if entry.count else "—"
        end = format_stamp(entry.last_ns) if entry.count else "—"
        print(f"{topic}  {entry.count} 条  {rate}  最大间隔 {entry.max_gap_ns / 1e9:.3f} 秒  {start} ~ {end}")

    errors = []
    missing = [topic for topic in CAMERAS + STATES if not stats[topic].count]
    if require_actions:
        missing.extend(topic for topic in COMMANDS if not stats[topic].count)
    if missing:
        errors.append("缺少必需话题：" + "、".join(missing))
    if any(entry.count for entry in stats.values()):
        duration = bag.get_end_time() - bag.get_start_time()
    else:
        duration = 0.0
    print(f"录制时长：{duration:.3f} 秒")
    if duration <= 2:
        errors.append("录制时长必须大于 2 秒")
    if all(stats[topic].count for topic in CAMERAS):
        camera_start = max(stats[topic].first_ns for topic in CAMERAS)
        camera_end = min(stats[topic].last_ns for topic in CAMERAS)
        overlap_ns = camera_end - camera_start
        print(f"三路相机共同覆盖：{max(0, overlap_ns) / 1e9:.3f} 秒")
        if overlap_ns <= 0:
            errors.append("三路相机没有共同覆盖的时间段")
        if require_continuous:
            if 0 < overlap_ns <= 2_000_000_000:
                errors.append("三路相机共同覆盖必须大于 2 秒")
            for topic in CAMERAS + STATES:
                entry = stats[topic]
                if entry.count and max(
                    entry.max_gap_ns,
                    entry.first_ns - camera_start,
                    camera_end - entry.last_ns,
                ) > MAX_GAP_NS:
                    errors.append(f"{topic} 中断超过 1 秒或未覆盖相机录制时段")

    for error in errors:
        print(f"失败：{error}")
    if not errors:
        print("通过")
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bag", type=Path, help="已关闭的 .bag 文件")
    parser.add_argument(
        "--require-continuous", action="store_true", help="检查图像和状态的连续性"
    )
    parser.add_argument("--require-actions", action="store_true", help="动作采集验收时要求双臂和手指指令话题均有样本")
    args = parser.parse_args()
    if args.bag.suffix != ".bag" or not args.bag.is_file():
        parser.error("请提供已关闭的 .bag 文件")

    try:
        import rosbag
    except ImportError as exc:
        parser.exit(1, f"请先加载 ROS Noetic 环境：{exc}\n")
    try:
        with rosbag.Bag(str(args.bag), "r") as bag:
            return check_bag(bag, args.require_continuous, args.require_actions)
    except (OSError, rosbag.ROSBagException) as exc:
        parser.exit(1, f"读取 bag 失败：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
