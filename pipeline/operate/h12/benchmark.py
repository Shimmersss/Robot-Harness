"""Collect passive preview load measurements on the lower computer; prints JSONL."""

import argparse
import json
import re
import threading
import time
from pathlib import Path

import rospy
from rosgraph_msgs.msg import Log


def counters():
    values = [
        int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]
    ]
    return sum(values), values[3] + values[4]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "label", choices=["preview-off", "preview-on", "slow-client", "status-only"]
    )
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    rospy.init_node("h12_preview_metrics", anonymous=True)
    lock = threading.Lock()
    stats = {}

    def sample(_, topic):
        now = time.monotonic()
        with lock:
            item = stats.setdefault(
                topic, {"first": now, "last": now, "count": 0, "max_gap_s": 0}
            )
            item["max_gap_s"] = max(item["max_gap_s"], now - item["last"])
            item["last"] = now
            item["count"] += 1

    def logs(msg):
        if re.search("timeout|timed out|overrun|missed.*cycle|超时", msg.msg, re.I):
            print(
                json.dumps(
                    dict(
                        time=time.time(),
                        node=msg.name,
                        level=msg.level,
                        warning=msg.msg[:400],
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )

    topics = [
        "/humanoid_mpc_observation",
        "/leju_quest_bone_poses",
        "/quest_joystick_data",
    ]
    subs = [rospy.Subscriber(t, rospy.AnyMsg, sample, t, queue_size=50) for t in topics]
    subs.append(rospy.Subscriber("/rosout_agg", Log, logs, queue_size=100))
    before = counters()
    start = time.monotonic()
    while time.monotonic() - start < args.seconds and not rospy.is_shutdown():
        time.sleep(0.2)
    after = counters()
    elapsed = time.monotonic() - start
    with lock:
        report = {}
        for t in topics:
            item = stats.get(t, {})
            report[t] = dict(
                count=item.get("count", 0),
                hz=item.get("count", 0) / elapsed,
                max_gap_s=max(
                    item.get("max_gap_s", 0),
                    item.get("first", start) - start,
                    time.monotonic() - item.get("last", start),
                ),
            )
    print(
        json.dumps(
            dict(
                label=args.label,
                seconds=elapsed,
                topics=report,
                cpu_busy=1 - (after[1] - before[1]) / max(1, after[0] - before[0]),
            )
        ),
        flush=True,
    )
