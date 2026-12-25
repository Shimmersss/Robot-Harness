"""方块入盒现场观测。仅订阅 ROS 数据，可向本机策略请求预测，结果只写文件。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import threading
import time

import numpy as np

if __package__:
    from . import mapping as M
    from .client import PolicyClient
else:
    import mapping as M
    from client import PolicyClient

ARM = "/groot/observe/arm"
HAND = "/dexhand/state"
PROFILE = Path(__file__).resolve().parent / "profiles/foam-box-20261207.json"


def validate_service(info, profile):
    if (info.get("profile") != profile.to_json() or info.get("denoising_steps") != 4
            or info.get("model_path") != "/checkpoint"):
        raise ValueError("服务映射、去噪步数或挂载路径不符，请核对 V0 容器")


def observation(samples, profile, now):
    topics = list(profile.camera_topics.values()) + [ARM, HAND]
    ages = {k: now - samples[k][0] for k in topics}
    if any(not 0 <= age <= (0.1 if k == ARM else 0.5) for k, age in ages.items()):
        raise ValueError("观测过期 %s" % ages)
    state = M.state_vector_from_arm14(samples[ARM][2], samples[HAND][2], profile)
    images = {k: samples[k][2] for k in profile.camera_topics.values()}
    if not all(images.values()):
        raise ValueError("相机数据为空")
    return {"video_jpeg": images, "state26": state, "task": profile.task}, ages


def prediction_record(reply, data, ms):
    chunk = M.action_chunk(reply)
    if chunk.shape != (16, 26):
        raise ValueError("预测形状异常 %s" % (chunk.shape,))
    arms = np.r_[0:7, 13:20]
    gap = np.abs(chunk[:4, arms] - data["state26"][arms]).max()
    return {"chunk": chunk.tolist(), "rtt_ms": ms, "server": reply.get("_server", {}),
            "first4_max_gap_rad": float(gap)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, help="新建 JSONL，不覆盖已有文件")
    parser.add_argument("--predict", action="store_true", help="请求已核实的本机 V0 服务")
    args = parser.parse_args()
    import rospy
    from sensor_msgs.msg import CompressedImage, JointState

    profile = M.DeployProfile.load(PROFILE)
    samples = {}
    lock = threading.Lock()
    topics = list(profile.camera_topics.values()) + [ARM, HAND]

    def receive(msg, topic):
        payload = tuple(msg.position) if topic in (ARM, HAND) else bytes(msg.data)
        with lock:
            samples[topic] = (time.monotonic(), msg.header.stamp.to_nsec(), payload)

    with Path(args.log).expanduser().open("x", encoding="utf-8") as log:
        def write(**row):
            print(json.dumps(dict(row, t=time.time()), ensure_ascii=False, allow_nan=False),
                  file=log, flush=True)

        client = None
        try:
            write(mode="predict" if args.predict else "sensors",
                  profile_sha256=hashlib.sha256(PROFILE.read_bytes()).hexdigest())
            if args.predict:
                client = PolicyClient("127.0.0.1", 5555, timeout_ms=3000)
                info = client.call("info")
                write(service=info)
                validate_service(info, profile)
            rospy.init_node("groot_observe", anonymous=True, disable_rosout=True)
            subs = [rospy.Subscriber(k, JointState if k in (ARM, HAND) else CompressedImage,
                                     receive, callback_args=k, queue_size=1, buff_size=2**24,
                                     tcp_nodelay=True) for k in topics]
            deadline = time.monotonic() + 10
            previous = {}
            for i in range(10):
                while True:
                    if rospy.is_shutdown():
                        raise RuntimeError("ROS 已退出")
                    with lock:
                        snap = dict(samples)
                    missing = [k for k in topics if k not in snap or snap[k][0] <= previous.get(k, -1)]
                    if not missing:
                        break
                    if time.monotonic() > deadline:
                        raise RuntimeError("未收到新数据 %s" % missing)
                    time.sleep(0.02)
                previous = {k: v[0] for k, v in snap.items()}
                data, ages = observation(snap, profile, time.monotonic())
                if any(sub.get_num_connections() != 1 for sub in subs):
                    raise RuntimeError("观测发布者缺失或不唯一")
                stamps = {k: v[1] for k, v in snap.items()}
                write(sample=i, ages=ages, stamps_ns=stamps, state26=data["state26"].tolist(),
                      jpeg_bytes={k: len(v) for k, v in data["video_jpeg"].items()})
                if client:
                    start = time.monotonic()
                    reply = client.call("get_action", data)
                    elapsed = (time.monotonic() - start) * 1000
                    write(prediction=i, **prediction_record(reply, data, elapsed))
                deadline = time.monotonic() + 1
            write(completed=10)
        except Exception as exc:
            write(error=str(exc))
            raise
        finally:
            if client:
                client.close()


if __name__ == "__main__":
    main()
