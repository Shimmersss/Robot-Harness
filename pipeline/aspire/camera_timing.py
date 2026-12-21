"""训练台与下位机共用的相机配对。只用标准库，远端兼容 ROS Noetic Python 3.8。"""

import inspect
import json
import math
import struct
import threading
import time
from collections import deque

from pipeline.aspire.camera_clock import CameraClock


class CameraSync:
    """按物理侧缓存。跨设备只比较 ROS 时间，单调钟仅用于本进程超时。"""

    WRISTS = (("right", "left_wrist_camera"), ("left", "right_wrist_camera"))
    MAX_AGE = 0.250
    MAX_FUTURE = 0.050
    MAX_SKEW = 0.100
    WINDOW = 5

    def __init__(self, ros=None):
        if ros is None:
            import rospy as ros
        self.ros = ros
        self.lock = threading.Lock()
        self.clock = CameraClock()
        self.frames = {k: deque(maxlen=10) for k in ("head", "depth", "left", "right")}
        self.meta = {k: deque(maxlen=20) for k, _ in self.WRISTS}
        self.joints = deque(maxlen=500)
        self.errors = {}
        self.last = {}

    def add(self, key, msg):
        tick = time.monotonic()
        now = self.ros.Time.now().to_sec()
        stamp = msg.header.stamp.to_sec()
        with self.lock:
            if not math.isfinite(stamp) or stamp <= 0:
                self.errors[key] = "无效时间戳"
            elif stamp <= self.last.get(key, 0):
                self.errors[key] = "时间戳重复或倒退"
            else:
                self.last[key] = stamp
                self.errors.pop(key, None)
                self.frames[key].append((stamp, tick, now, msg))
                return
            self.frames[key].clear()
            if key in self.meta:
                self.meta[key].clear()

    def add_joints(self, msg):
        stamp = msg.header.stamp.to_sec()
        if math.isfinite(stamp) and stamp > 0:
            with self.lock:
                self.joints.append((stamp, time.monotonic(), msg))

    def nearest_joints(self, timing, after=0.0, floor=0.0):
        group = timing.get("partial", timing)
        if not group["ok"]:
            return None
        stamp = group["streams"]["head"]["stamp"]
        with self.lock:
            tick = time.monotonic()
            near = min(
                (
                    r
                    for r in self.joints
                    if r[0] > floor
                    and r[1] > after
                    and 0 <= tick - r[1] <= self.MAX_AGE
                ),
                key=lambda r: abs(r[0] - stamp),
                default=None,
            )
        if (
            not near
            or abs(near[0] - stamp) + group["clock"]["uncertainty_s"] > self.MAX_SKEW
        ):
            return None
        timing["joint_stamp"] = near[0]
        timing["joint_offset_ms"] = round(1000 * (near[0] - stamp), 3)
        return near[2]

    def subscribe_metadata(self, repeat=False):
        # 下位机未必安装上位机 RealSense 消息包。按类型检查后读取 ROS1 Header + string。
        ros = self.ros
        self.clock.start(ros, repeat)
        return [
            ros.Subscriber(
                "/" + camera + "/color/metadata",
                ros.AnyMsg,
                lambda msg, key=key: self.add_metadata(key, msg),
                queue_size=5,
                tcp_nodelay=True,
            )
            for key, camera in self.WRISTS
        ]

    def add_metadata(self, key, msg):
        receipt = self.ros.Time.now().to_sec()
        try:
            if msg._connection_header["type"] != "realsense2_camera/Metadata":
                return
            buf = msg._buff
            _, sec, nsec, n = struct.unpack_from("<IIII", buf)
            size = struct.unpack_from("<I", buf, 16 + n)[0]
            if nsec >= 10**9 or len(buf) != 20 + n + size:
                return
            frame_id = buf[16 : 16 + n].decode()
            data = json.loads(buf[20 + n :])
            stamp = sec + nsec * 1e-9
            if (
                data["clock_domain"] != "global_time"
                or not frame_id
                or not abs(data["frame_timestamp"] / 1000 - stamp) <= 1e-6
            ):
                return
            arrival = data["time_of_arrival"] / 1000
            hw = data["hw_timestamp"] / 1e6
            counter = data["frame_counter"]
            if not all(math.isfinite(v) and v > 0 for v in (arrival, hw, counter)):
                return
        except (
            AttributeError,
            KeyError,
            ValueError,
            TypeError,
            struct.error,
            OverflowError,
        ):
            return
        with self.lock:
            self.clock.hints = self.clock.hints[-11:] + [
                (time.monotonic(), arrival - receipt)
            ]
            self.meta[key].append((sec * 10**9 + nsec, frame_id, arrival, hw, counter))

    def _driver_time(self, key, index, offset, error):
        # 对同一光学帧的连续样本，检查设备时钟、全局映射、驱动到达时间三个增量。
        # 不能拿下位机的 ROS 回调时间代替，也不能用到达时间挽救历史旧帧。
        if index + 1 < self.WINDOW:
            return None
        rows = []
        for i in range(index + 1 - self.WINDOW, index + 1):
            raw, _, receipt, msg = self.frames[key][i]
            ns = msg.header.stamp.to_nsec()
            matches = [
                m
                for m in self.meta[key]
                if m[0] == ns and m[1] == getattr(msg.header, "frame_id", None)
            ]
            if len(matches) != 1:
                return None
            _, _, arrival, hw, counter = matches[0]
            arrival -= offset
            if not (
                raw - offset - receipt > self.MAX_FUTURE
                and -error <= receipt - arrival <= self.MAX_AGE
            ):
                return None
            if rows and (
                counter != rows[-1][3] + 1
                or hw <= rows[-1][2]
                or arrival <= rows[-1][1]
            ):
                return None
            rows.append((raw, arrival, hw, counter))
        for column in (0, 1):
            offsets = [r[column] - r[2] for r in rows]
            if max(offsets) - min(offsets) > self.MAX_FUTURE:
                return None
        return rows[-1]

    def _candidates(self, key, now, tick, after, floor, allow_proxy, clock):
        offset, error = clock["offset_s"], clock["uncertainty_s"]
        latest = {
            "reason": self.errors.get(key, "未收到图像"),
            "source": "header",
            "age_ms": None,
            "raw_age_ms": None,
        }
        valid = []
        for i in reversed(range(len(self.frames[key]))):
            raw, received, receipt_ros, msg = self.frames[key][i]
            stamp = raw - offset
            row = {
                "source": "header",
                "raw_stamp": raw,
                "raw_age_ms": round((now - raw) * 1000, 3),
                "received_mono": received,
                "received_ros": receipt_ros,
                "reason": "",
            }
            pending_meta = False
            if stamp - receipt_ros > self.MAX_FUTURE:
                proxy = (
                    self._driver_time(key, i, offset, error)
                    if key in self.meta and allow_proxy
                    else None
                )
                if proxy is None:
                    # 只读预览允许元数据晚于图像到达。只回看已有独立同帧证据的帧。
                    pending_meta = (
                        allow_proxy
                        and key in self.meta
                        and not any(
                            t[0] == msg.header.stamp.to_nsec() for t in self.meta[key]
                        )
                    )
                    row["reason"] = (
                        "时间戳超前，缺少稳定的同帧元数据"
                        if allow_proxy
                        else "原始时间戳超前，动作复核不可用"
                    )
                else:
                    _, stamp, hw, counter = proxy
                    row.update(
                        source="time_of_arrival",
                        hw_timestamp_us=round(hw * 1e6),
                        frame_counter=counter,
                    )
            row.update(stamp=stamp, age_ms=round((now - stamp) * 1000, 3))
            if not row["reason"]:
                if not (
                    0 <= tick - received <= self.MAX_AGE
                    and -self.MAX_FUTURE + error <= now - stamp <= self.MAX_AGE - error
                    and -self.MAX_FUTURE + error
                    <= receipt_ros - stamp
                    <= self.MAX_AGE - error
                ):
                    row["reason"] = "图像过期或时钟异常"
                elif stamp - error <= floor or received <= after:
                    row["reason"] = "等待阶段后的新帧"
            if i == len(self.frames[key]) - 1:
                latest = row
                # 超前、变旧或跳变时不回退到异常前的快照。
                if row["reason"] and not pending_meta:
                    break
            if latest["reason"] and row["source"] != "time_of_arrival":
                continue
            if not row["reason"]:
                valid.append((row, msg))
        return valid, latest

    def snapshot(self, required, after=0.0, floor=0.0, allow_proxy=True):
        """兼顾整组新鲜度和跨度。动作复核显式禁用驱动到达时间代理。"""
        with self.lock:
            tick = time.monotonic()
            now = self.ros.Time.now().to_sec()
            senders = {
                getattr(frame[-1], "_connection_header", {}).get("callerid")
                for key in required
                for frame in self.frames[key]
            }
            clock = self.clock.read(now, tick, senders)
            choices, streams = {}, {}
            for key in required:
                choices[key], streams[key] = self._candidates(
                    key, now, tick, after, floor, allow_proxy, clock
                )
        report = {
            "ok": False,
            "clock": clock,
            "streams": streams,
            "skew_ms": None,
            "proxy_streams": [],
            "checked_ros": now,
            "checked_mono": tick,
            "reason": "",
        }
        if clock["source"] == "raw" and self.clock.estimate is not None:
            report["reason"] = "已测得的主机钟差失效，等待重新测量"
            return {}, report
        missing = [k + " " + streams[k]["reason"] for k in required if not choices[k]]
        if missing:
            report["reason"] = "，".join(missing)
            return {}, report
        # 小队列穷举。最小化最老帧年龄 + 组内跨度，避免新头图抢配上一帧深度。
        import itertools

        keys = [k for k in required if k != "head"]
        best = None
        for anchor in choices["head"]:
            ts = anchor[0]["stamp"]
            adjacent = [
                [f for f in choices[k] if abs(f[0]["stamp"] - ts) <= self.MAX_SKEW]
                for k in keys
            ]
            for group in itertools.product(*adjacent):
                stamps = [ts] + [f[0]["stamp"] for f in group]
                oldest = min(stamps)
                skew = max(stamps) - oldest
                score = (now - oldest + skew, skew, sum(abs(t - ts) for t in stamps))
                if skew <= self.MAX_SKEW and (best is None or score < best[0]):
                    best = (score, anchor, group)
        if best is not None:
            score, anchor, group = best
            selected = dict(zip(keys, group))
            selected["head"] = anchor
            report.update(
                ok=True,
                skew_ms=round(score[1] * 1000, 3),
                streams={k: f[0] for k, f in selected.items()},
                proxy_streams=[
                    k for k, f in selected.items() if f[0]["source"] != "header"
                ],
            )
            return {k: f[1] for k, f in selected.items()}, report
        report["reason"] = "没有跨度不超过 100 ms 的匹配帧"
        return {}, report

    def still_fresh(self, report):
        now = self.ros.Time.now().to_sec()
        tick = time.monotonic()
        return (
            report["ok"]
            and now >= report["checked_ros"]
            and abs(now - report["checked_ros"] - (tick - report["checked_mono"]))
            <= 0.010
            and all(
                -self.MAX_FUTURE + report["clock"]["uncertainty_s"]
                <= now - row["stamp"]
                <= self.MAX_AGE - report["clock"]["uncertainty_s"]
                and 0 <= tick - row["received_mono"] <= self.MAX_AGE
                for row in report["streams"].values()
            )
        )


def timed_snapshot(
    ros, sensors, errors, hand, color, depth, camera_info=None, *, prefer_clock=False
):
    """并行订阅只读体检。缺腕可保留头部，失配的深度不能进入桌高计算。"""
    sync = CameraSync(ros)
    other = {}
    lock = threading.Lock()

    def telemetry(key, msg):
        with lock:
            if key == "joints":
                sync.add_joints(msg)
            else:
                other[key] = (time.monotonic(), msg)

    topics = {
        "head": ("/head_camera/color/image_raw/compressed", color),
        "depth": ("/head_camera/depth/image_raw", depth),
        "joints": ("/sensors_data_raw", sensors),
        "errors": ("/sensor_data_motor/motor_error_code", errors),
        "hand": ("/dexhand/state", hand),
    }
    if camera_info is not None:
        topics["cinfo"] = ("/head_camera/color/camera_info", camera_info)
        # 彩色有畸变、对齐深度可能已去畸变，两个内参不能隐式互用。
        # 缺深度内参时仍保留旧体检，不将补充信息变成整机就绪门限。
        topics["depth_info"] = ("/head_camera/depth/camera_info", camera_info)
    for key, name in sync.WRISTS:
        topics[key] = ("/" + name + "/color/image_raw/compressed", color)
    subs = sync.subscribe_metadata(repeat=True)
    try:
        for key, (topic, cls) in topics.items():
            callback = sync.add if key in sync.frames else telemetry
            subs.append(
                ros.Subscriber(
                    topic,
                    cls,
                    lambda msg, k=key, cb=callback: cb(k, msg),
                    queue_size=2,
                    tcp_nodelay=True,
                    buff_size=2**22,
                )
            )
        deadline = time.monotonic() + 4.0
        sync.clock.ready.wait(timeout=1.7)
        while True:
            packets, timing = sync.snapshot(("head", "depth", "left", "right"))
            done = time.monotonic() >= deadline or ros.is_shutdown()
            if done and not packets:
                for group in (
                    ("head", "depth", "left"),
                    ("head", "depth", "right"),
                    ("head", "depth"),
                    ("head",),
                ):
                    packets, partial = sync.snapshot(group)
                    if packets:
                        timing["partial"] = partial
                        break
            if packets or done:
                with lock:
                    tick = time.monotonic()
                    for key, (received, msg) in other.items():
                        if key in ("cinfo", "depth_info") or tick - received <= 1.0:
                            packets[key] = msg
                    if "head" in packets:
                        nearest = sync.nearest_joints(timing)
                        if nearest is not None:
                            packets["joints"] = nearest
                # 两路 CameraInfo 的回调顺序不固定。复用原 4 秒窗口，超时仍交还已有观测。
                # 首次跨秒采样偶尔错过。采集在同一超时窗口内等后台复测，
                # 仍然失败时原样报告，不能把原时标当作经过独立核查。
                clock_ready = (
                    not prefer_clock
                    or timing.get("clock", {}).get("source") == "xmlrpc_date"
                )
                if done or (clock_ready and all(k in packets for k in topics)):
                    return packets, timing
            time.sleep(0.02)
    finally:
        for sub in subs:
            sub.unregister()


# 只嵌入纯标准库实现，远端不依赖项目安装或本机文件路径。
CAMERA_TIMING_SOURCE = (
    "import json, math, struct, threading, time\nfrom collections import deque\n"
    + inspect.getsource(CameraClock)
    + "\n"
    + inspect.getsource(CameraSync)
    + "\n"
    + inspect.getsource(timed_snapshot)
    + "\n"
)

# 从头、深度、双腕同时取样，不切控制模式，不传回图像或关节值。
REMOTE_TIMING_CHECK = (
    CAMERA_TIMING_SOURCE
    + r"""
import os, rospy
from sensor_msgs.msg import CompressedImage, Image
rospy.init_node("aspire_camera_time_check", anonymous=True)
sync = CameraSync(rospy)
subs = sync.subscribe_metadata(repeat=True)
topics = {"head": "/head_camera/color/image_raw/compressed",
          "depth": "/head_camera/depth/image_raw"}
for side, camera in sync.WRISTS:
    topics[side] = "/" + camera + "/color/image_raw/compressed"
for key, topic in topics.items():
    subs.append(rospy.Subscriber(topic, Image if key=="depth" else CompressedImage,
        lambda msg,k=key: sync.add(k,msg), queue_size=2, tcp_nodelay=True, buff_size=2**22))
sync.clock.ready.wait(1.7)
observations = []
start = time.monotonic()
while not rospy.is_shutdown() and time.monotonic() - start < 6.0:
    _, row = sync.snapshot(tuple(topics))
    observations.append(row)
    time.sleep(0.1)
for sub in subs:
    sub.unregister()
print("__ASPIRE_JSON__"+json.dumps({"samples": observations},allow_nan=False),flush=True)
os._exit(0)
"""
)


def timing_summary(samples):
    """诊断不代表动作许可。完整记录随只读 CLI 存放。"""
    matched = [r for r in samples if r["ok"]]
    offsets = [
        r["clock"]["offset_s"] * 1000
        for r in samples
        if r["clock"]["source"] == "xmlrpc_date"
    ]
    return {
        "samples": len(samples),
        "matched": len(matched),
        "distinct_frames": {
            key: len({r["streams"][key]["raw_stamp"] for r in matched})
            for key in ("head", "depth", "left", "right")
        },
        "header_only": sum(not r["proxy_streams"] for r in matched),
        "host_clock_samples": len(offsets),
        "host_offset_ms_min_max": [min(offsets), max(offsets)] if offsets else None,
        "max_skew_ms": max((r["skew_ms"] for r in matched), default=None),
        "proxy_streams": sorted({k for r in matched for k in r["proxy_streams"]}),
        "problems": sorted({r["reason"] for r in samples if not r["ok"]}),
    }
