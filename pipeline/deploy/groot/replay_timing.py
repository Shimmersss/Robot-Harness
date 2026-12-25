"""在仓库根目录执行 python -m pipeline.deploy.groot.replay_timing D01.bag E01.bag。
每个 bag 旁放对应的 upper-01.jsonl。仅在内存中计时，不初始化 ROS 或连接推理服务。
"""

import argparse
import json
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from rosbags.rosbag1 import Reader
from rosbags.typesys import Stores, get_typestore

from .upper_node import M, UpperNode


def load_steps(path):
    profile = M.DeployProfile.load(
        Path(__file__).parent / "profiles/foam-box-20261207.json"
    )
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    blocks = []
    for row in rows:
        steps = []
        for i, action in enumerate(row["chunk"][:4]):
            arm, hand = M.robot_command(action, profile)
            if "arm_steps" in row:
                arm = row["arm_steps"][i]
            steps.append((arm, M.hand_command_12(hand)))
        if len(steps) != 4 or not 0 < row["rtt_ms"] < 3000:
            raise ValueError("动作段长度或往返时间异常")
        blocks.append((row["rtt_ms"] / 1000, steps))
    return blocks


def recorded(path, blocks):
    store = get_typestore(Stores.ROS1_NOETIC)
    arms = np.array([arm for _, steps in blocks for arm, _ in steps])
    seen = {}
    with Reader(path) as reader:
        connections = [c for c in reader.connections if c.topic == "/groot/cmd/arm"]
        for c, _, raw in reader.messages(connections=connections):
            msg = store.deserialize_ros1(raw, c.msgtype)
            seq = msg.header.seq
            if not 1 <= seq <= len(arms) or seq in seen:
                raise ValueError(f"命令序号异常 {seq}")
            np.testing.assert_allclose(msg.position, arms[seq - 1], rtol=0, atol=1e-5)
            stamp = msg.header.stamp
            seen[seq] = stamp.sec * 10**9 + stamp.nanosec
    if not seen:
        raise ValueError("未录到臂命令")
    return seen


def measure(blocks):
    # 跳过 UpperNode.__init__ 的 ROS 注册和网络连接，只调用生产同步循环。
    pending = iter(blocks)
    sent = []

    def request(*args):
        delay, steps = next(pending)
        time.sleep(delay)
        return {"steps": steps}

    node = UpperNode.__new__(UpperNode)
    node.args = SimpleNamespace(action_hz=5, healthy_s=2)
    node.rospy = SimpleNamespace(is_shutdown=lambda: len(sent) >= 4 * len(blocks))
    node.core = SimpleNamespace(check_fresh=lambda ages: [], request=request)
    node._snapshot = lambda: ({}, (None, None), (None, None), {})
    node._record = lambda *args: None
    node._publish = lambda step: sent.append((time.monotonic_ns(), step))
    node._run_sync()
    expected = [step for _, steps in blocks for step in steps]
    if [step for _, step in sent] != expected:
        raise ValueError("动作内容或顺序变化")
    stamps = {i: t for i, (t, _) in enumerate(sent, 1)}
    for i in range(2, len(sent) + 1):
        lower = 200_000_000
        if i % 4 == 1:
            lower += int(blocks[(i - 1) // 4][0] * 1e9)
        if stamps[i] - stamps[i - 1] < lower:
            raise ValueError(f"第 {i} 步间隔不足")
    return stamps


def stats(stamps):
    gaps = {i: (t - stamps[i - 1]) / 1e6 for i, t in stamps.items() if i - 1 in stamps}
    if not gaps:
        raise ValueError("没有连续序号")
    result = {
        "count": len(stamps),
        "min_ms": min(gaps.values()),
        "max_ms": max(gaps.values()),
        "below_190ms": sum(v < 190 for v in gaps.values()),
    }
    for k in (1, 2, 3, 4):
        values = [v for i, v in gaps.items() if (i - 2) % 4 == k - 1]
        result[f"{k}->{k % 4 + 1}"] = {
            "n": len(values),
            "median_ms": float(np.median(values)) if values else None,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bags", type=Path, nargs="+")
    args = parser.parse_args()
    reports = []
    for path in args.bags:
        blocks = load_steps(path.with_name("upper-01.jsonl"))
        old = recorded(path, blocks)
        new = measure(blocks)
        reports.append(
            dict(
                bag=path.name,
                blocks=len(blocks),
                recorded=stats(old),
                local_replay=stats(new),
                elapsed_s=(new[len(new)] - new[1]) * 1e-9,
            )
        )
    print(json.dumps(reports, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
