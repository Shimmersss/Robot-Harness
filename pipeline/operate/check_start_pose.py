#!/usr/bin/env python3
"""只读检查：开录前双臂、手指和头部是否在统一起点。

在 Mac 上运行，通过 SSH 读取下位机的关节、手指和故障码反馈，不发布话题，也不调用服务。
通过只说明起点合格，不代表相机正常、周围无人或可以运动。

    python3 pipeline/operate/check_start_pose.py --save-head   # 锁好头部后执行一次
    python3 pipeline/operate/check_start_pose.py               # 每条开录前执行，合格后自动结束
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import shlex
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import robot_ssh  # noqa: E402

from pipeline.operate.raise_arms_to_grasp import get_arm_pose  # noqa: E402

HEAD_FILE = ROOT / "runs/start_pose/head.json"
ARM_NAMES = [f"{side}臂{i}" for side in ("左", "右") for i in range(1, 8)]
FINGERS = ("拇指", "拇指对掌", "食指", "中指", "无名指", "小指")
HEAD_TOL_DEG = 1.0
STILL_DEG = 1.0  # 连续几次读数之间允许的变化
STILL_SAMPLES = 4
STALE_S = 0.5
OPEN_MAX = 10.0  # 四指和拇指弯曲，0 为张开
OPPOSE_MIN = 90.0  # 遥操作张手时拇指保持对掌

# 只订阅。每 0.2 秒输出一行，SSH 断开后写输出失败即退出。
REMOTE = r"""
import json, sys, time
import rospy
from kuavo_msgs.msg import sensorsData
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64MultiArray

latest = {}
def keep(name, pick):
    def callback(msg):
        latest[name] = (time.monotonic(), pick(msg))
    return callback

rospy.init_node("check_start_pose", anonymous=True, disable_signals=True)
rospy.Subscriber("/sensors_data_raw", sensorsData, keep("joints", lambda m: [float(v) for v in m.joint_data.joint_q]), queue_size=1)
rospy.Subscriber("/dexhand/state", JointState, keep("hands", lambda m: [float(v) for v in m.position]), queue_size=1)
rospy.Subscriber("/sensor_data_motor/motor_error_code", Float64MultiArray, keep("errors", lambda m: [float(v) for v in m.data]), queue_size=1)
end = time.monotonic() + SECONDS
time.sleep(0.5)
while time.monotonic() < end and not rospy.is_shutdown():
    now = time.monotonic()
    print("POSE " + json.dumps({k: [round(now - t, 3), v] for k, (t, v) in latest.items()}), flush=True)
    time.sleep(0.2)
"""


def target_deg(pose: str) -> list[float]:
    name = pose.replace("-", "_")
    return [math.degrees(v) for arm in ("left", "right") for v in get_arm_pose(arm, name)]


def read_values(sample: dict) -> tuple[dict[str, list[float]], list[str]]:
    """取出新鲜且完整的读数，返回 (读数, 问题)。"""
    values, problems = {}, []
    for key, label, size in (("joints", "关节", 28), ("hands", "手指", 12), ("errors", "电机故障码", 28)):
        if key not in sample:
            problems.append(f"没有收到{label}反馈")
            continue
        age, data = sample[key]
        if age > STALE_S:
            problems.append(f"{label}反馈已中断 {age:.1f} 秒")
        elif len(data) != size or not all(math.isfinite(v) for v in data):
            problems.append(f"{label}反馈不完整")
        else:
            values[key] = data
    return values, problems


def check(samples: list[dict], target: list[float], head: list[float] | None, tol: float) -> list[str]:
    """返回所有不合格项，空列表表示起点合格。samples 按时间排列，最后一个是当前读数。"""
    values, problems = read_values(samples[-1])
    if "errors" in values:
        faults = [i + 1 for i, v in enumerate(values["errors"]) if v]
        if faults:
            problems.insert(0, f"电机故障码非零：第 {faults} 号电机")
    if "joints" in values:
        now = [math.degrees(v) for v in values["joints"][12:28]]
        off = [(abs(q - t), name, q, t) for name, q, t in zip(ARM_NAMES, now, target) if abs(q - t) > tol]
        problems += [f"{name} {q:.1f}°，目标 {t:.1f}°，差 {q - t:+.1f}°" for _, name, q, t in sorted(off, reverse=True)]
        if head is None:
            problems.append("还没有头部基准，锁好头部后先运行 --save-head")
        else:
            problems += [
                f"头部{name} {q:.1f}°，基准 {t:.1f}°"
                for name, q, t in zip(("偏航", "俯仰"), now[14:], head) if abs(q - t) > HEAD_TOL_DEG
            ]
        recent = [read_values(s)[0].get("joints") for s in samples[-STILL_SAMPLES:]]
        if len(recent) < STILL_SAMPLES or None in recent:
            problems.append("还在确认手臂是否停稳")
        elif max(math.degrees(max(c) - min(c)) for c in zip(*(q[12:28] for q in recent))) > STILL_DEG:
            problems.append("手臂或头部还在动")
    if "hands" in values:
        # 本机灵巧手通道左右互换：前 6 路是物理右手。
        for side, hand in (("左手", values["hands"][6:]), ("右手", values["hands"][:6])):
            bad = [n for i, (n, v) in enumerate(zip(FINGERS, hand)) if (v < OPPOSE_MIN if i == 1 else v > OPEN_MAX)]
            if bad:
                problems.append(f"{side}没有张开到位：{'、'.join(bad)}")
    return problems


def load_connection():
    path = ROOT / "web/robot.local.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    if robot_ssh.default_profile() is None:
        raise SystemExit("还没有下位机连接。请先在训练台「设备现场」保存连接，或设置 KUAVO_ROBOT_SSH。")
    return None


def stream(seconds: float):
    """逐条返回下位机读数。结束时关闭 SSH。"""
    selected = load_connection()
    code = base64.b64encode(REMOTE.replace("SECONDS", repr(float(seconds))).encode()).decode()
    inner = (
        'source "$HOME/kuavo-ros-opensource/devel/setup.bash" && '
        "export ROS_MASTER_URI=http://kuavo_master:11311 ROS_IP=192.168.26.1 && unset ROS_HOSTNAME && "
        f"exec python3 -c 'import base64; exec(base64.b64decode(\"{code}\").decode())'"
    )
    proc = subprocess.Popen(
        [*robot_ssh.ssh_args(selected), f"bash -c {shlex.quote(inner)}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=robot_ssh.ssh_env(selected),
    )
    # SSH 或 ROS 主节点无响应时也要按时退出，不能一直等输出。
    timer = threading.Timer(seconds + 10, proc.kill)
    timer.start()
    received = False
    try:
        for line in proc.stdout:
            if line.startswith("POSE "):
                received = True
                yield json.loads(line[5:])
        if not received:
            raise SystemExit(f"没有读到下位机数据：{proc.stderr.read().strip()[-400:] or '连接超时'}")
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()


def save_head(samples) -> int:
    recent: list[dict] = []
    for sample in samples:
        recent = [*recent, sample][-STILL_SAMPLES:]
        heads = [read_values(s)[0].get("joints") for s in recent]
        if len(heads) < STILL_SAMPLES or None in heads:
            continue
        axes = [[math.degrees(q[i]) for q in heads] for i in (26, 27)]
        if max(max(a) - min(a) for a in axes) > STILL_DEG / 2:
            continue
        yaw, pitch = (round(sum(a) / len(a), 2) for a in axes)
        HEAD_FILE.parent.mkdir(parents=True, exist_ok=True)
        HEAD_FILE.write_text(json.dumps(
            {"yaw_deg": yaw, "pitch_deg": pitch, "saved_at": datetime.now().isoformat(timespec="seconds")}
        ) + "\n", encoding="utf-8")
        print(f"已保存头部基准：偏航 {yaw}°，俯仰 {pitch}°。请填进补采计划。")
        return 0
    print("没有读到稳定的头部角度，未保存。")
    return 1


def watch(samples, target, head, tol: float, once: bool) -> int:
    recent: list[dict] = []
    shown = None
    last_print = 0.0
    problems = ["没有读到数据"]
    for sample in samples:
        recent = [*recent, sample][-STILL_SAMPLES:]
        problems = check(recent, target, head, tol)
        if not problems:
            print("\a✅ 起点合格，可以开录。请保持姿势。", flush=True)
            return 0
        if once:
            if len(recent) < STILL_SAMPLES:
                continue
            print("❌ 起点不合格：\n  " + "\n  ".join(problems))
            return 1
        # 每秒最多刷新一次，只列最该先处理的 4 项。
        if problems != shown and time.monotonic() - last_print >= 1:
            more = f"\n  另有 {len(problems) - 4} 项" if len(problems) > 4 else ""
            print("… 还不合格：\n  " + "\n  ".join(problems[:4]) + more, flush=True)
            shown, last_print = problems, time.monotonic()
    print("❌ 到时间仍不合格：\n  " + "\n  ".join(problems))
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="只读检查开录前的统一起点，不控制机器人")
    parser.add_argument("--pose", choices=("h02", "vla-ready"), default="h02", help="目标起点，全批固定用同一个")
    parser.add_argument("--tol", type=float, default=5.0, help="每个臂关节的允许偏差，单位度，默认 5")
    parser.add_argument("--seconds", type=float, default=120, help="最长等待秒数，默认 120")
    parser.add_argument("--once", action="store_true", help="只查一次，列出全部不合格项")
    parser.add_argument("--save-head", action="store_true", help="把当前头部角度存为本批基准")
    args = parser.parse_args()
    if not 0 < args.tol <= 15 or not 2 <= args.seconds <= 600:
        parser.error("--tol 须在 0 到 15 度之间，--seconds 须在 2 到 600 之间")
    samples = stream(args.seconds)
    try:
        if args.save_head:
            return save_head(samples)
        head = None
        if HEAD_FILE.is_file():
            saved = json.loads(HEAD_FILE.read_text(encoding="utf-8"))
            head = [saved["yaw_deg"], saved["pitch_deg"]]
            print(f"头部基准保存于 {saved['saved_at']}：偏航 {head[0]}°，俯仰 {head[1]}°")
        return watch(samples, target_deg(args.pose), head, args.tol, args.once)
    except KeyboardInterrupt:
        print("\n已取消。")
        return 130
    finally:
        samples.close()


if __name__ == "__main__":
    raise SystemExit(main())
