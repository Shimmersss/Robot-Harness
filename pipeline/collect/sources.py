"""起停判断的画面和关节来源：下位机实时订阅，或拿已导入的录制试跑。两者都只读。"""

from __future__ import annotations

from bisect import bisect_right
import json
from pathlib import Path
import sqlite3
import time

from pipeline.convert.bag_episode import CAMERA_KEYS, CAMERA_PROFILES, interleave
from pipeline.record.check_bag import CAMERAS
from web.live import LiveFeed

FEED_KEYS = dict(zip(CAMERAS, CAMERA_KEYS))  # 实时订阅按话题命名，和物理左右无关
HEAD = CAMERA_KEYS[:1]


class LiveSource:
    """自己开一路只读订阅，不和网页监看抢相机选择。"""

    live = True
    finished = False

    def __init__(self, selected, camera_profile, hand_profile):
        self.feed = LiveFeed()
        self.feed.select(selected)
        self.topics = {key: FEED_KEYS[topic] for key, topic in CAMERA_PROFILES[camera_profile].items()}
        self.hand_profile = hand_profile
        self.serials = {}
        self.state_stamp = 0.0
        self.origin = time.monotonic()
        self.problem = ""

    def now(self):
        return time.monotonic()

    def sleep(self, seconds):
        time.sleep(seconds)

    def read(self, cameras):
        """返回新到的画面 {相机: (时间, JPEG)} 和一份关节样本 (时间, 26 维)，没有新数据时为空。"""
        now = time.monotonic()
        status = self.feed.status(tuple(self.topics[key] for key in cameras))
        images = {}
        for key in cameras:
            item = status["cameras"].get(self.topics[key])
            if item and self.serials.get(key) != item["serial"]:
                frame = self.feed.frame(self.topics[key], item["serial"])
                if frame:
                    self.serials[key] = item["serial"]
                    images[key] = (now - item["age"], frame[1])
        data = status.get("data") or {}
        joints, hands = data.get("joints"), data.get("hands")
        state = None
        if joints and hands and joints["age"] < 1 and hands["age"] < 1:
            stamp = now - joints["age"]
            values = [*joints["value"][12:26], *hands["value"][:12]]
            if stamp > self.state_stamp + 0.02 and len(values) == 26 and None not in values:
                self.state_stamp = stamp
                state = stamp, interleave(values[:14], [v * 0.01 for v in values[14:]], self.hand_profile)
        self.problem = "" if status["state"] == "connected" else status.get("error") or (
            "正在连接下位机" if status["state"] == "connecting" else "没有收到下位机的数据")
        return images, state

    def missing(self, images):
        """开始前确认三路相机和两路反馈都真的有数据。"""
        lost = [name for key, name in zip(CAMERA_KEYS, ("头部相机", "左腕相机", "右腕相机")) if key not in images]
        return lost + ([] if self.state_stamp else ["关节或灵巧手反馈"])


class ReplaySource:
    """按原来的快慢重放一段已导入的录制，用来试模型判断得准不准，不连接机器人。"""

    live = False
    problem = ""

    def __init__(self, path, speed=1.0):
        self.db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        self.rows = self.db.execute("SELECT stamp_ns, head, left_wrist, right_wrist, state FROM frames ORDER BY id").fetchall()
        self.stamps = [row[0] / 1e9 for row in self.rows]
        self.speed = speed
        self.origin = 0.0
        self.began = time.monotonic()
        self.last = -1

    def now(self):
        return (time.monotonic() - self.began) * self.speed

    def sleep(self, seconds):
        time.sleep(seconds / self.speed)

    @property
    def finished(self):
        return not self.stamps or self.now() > self.stamps[-1] + 3

    def read(self, cameras):
        index = bisect_right(self.stamps, self.now()) - 1
        if index < 0 or index == self.last:
            return {}, None
        self.last = index
        row, stamp = self.rows[index], self.stamps[index]
        images = {}
        for key, image in zip(CAMERA_KEYS, row[1:4]):
            if key in cameras:
                (payload,) = self.db.execute(
                    "SELECT payload FROM images WHERE camera = ? AND id = ?", (key, image)).fetchone()
                images[key] = (stamp, payload)
        return images, (stamp, json.loads(row[4]))

    def missing(self, images):
        return []


class ReplayRecorder:
    """试跑时代替下位机录制，只记时间。"""

    file = None

    def start(self):
        pass

    def running(self):
        return True

    def bag_time(self, stamp):
        return round(stamp * 1e9)

    def finish(self, keep=True):
        return {} if keep else None
