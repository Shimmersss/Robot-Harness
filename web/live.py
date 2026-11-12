"""管理网页按需使用的下位机只读 SSH 订阅。"""

import base64
import binascii
from collections import deque
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import subprocess
from tempfile import TemporaryFile
from threading import Lock, Thread
from time import monotonic

from pipeline.convert.bag_episode import CAMERA_KEYS, InvalidBag, image_type

SCRIPT = Path(__file__).resolve().parents[1] / "pipeline/operate/live_ros.py"
REMOTE = """
set -e
source "$HOME/kuavo-ros-opensource/devel/setup.bash"
export ROS_MASTER_URI=http://kuavo_master:11311 ROS_IP=192.168.26.1
unset ROS_HOSTNAME
exec /usr/bin/python3 -u -
"""
DATA_KEYS = ("joints", "hands", "arm_command", "hand_command", "motor_errors", "arm_mode", "hardware_ready")


class LiveFeed:
    def __init__(self):
        self.lock = Lock()
        self.worker = None
        self.frames = {}
        self.values = {}
        self.serial = 0
        self.requested = 0
        self.retry = 0
        self.error = None
        self.received = None

    def status(self):
        target = os.environ.get("KUAVO_ROBOT_SSH")
        if not target:
            return {"state": "unconfigured", "cameras": {}, "data": {}}
        now = monotonic()
        with self.lock:
            self.requested = now
            if self.worker is None and now >= self.retry:
                self.frames.clear()
                self.values.clear()
                self.received = None
                self.worker = Thread(target=self.run, args=(target,), daemon=True)
                self.worker.start()
            fresh = self.received is not None and now - self.received < 5
            state = "connected" if fresh else "offline" if self.error or self.received is not None else "connecting"
            return {
                "state": state, "error": self.error,
                "cameras": {key: {"serial": history[-1][0], "age": round(now - history[-1][1], 2)}
                            for key, history in self.frames.items()},
                "data": {key: {"value": value, "age": round(now - stamp, 2)}
                         for key, (value, stamp) in self.values.items()},
            }

    def frame(self, key, serial):
        with self.lock:
            for item in reversed(self.frames.get(key, ())):
                if item[0] == serial and monotonic() - item[1] < 5:
                    return item[2:]

    def accept(self, line):
        item = json.loads(line)
        key = item.get("key")
        now = monotonic()
        if key in CAMERA_KEYS:
            payload = base64.b64decode(item["image"], validate=True)
            mime = image_type(payload)
            with self.lock:
                self.serial += 1
                self.frames.setdefault(key, deque(maxlen=6)).append((self.serial, now, mime, payload))
                self.received = now
                self.error = None
        elif key in DATA_KEYS:
            with self.lock:
                self.values[key] = (item["value"], now)
                self.received = now
                self.error = None

    def read(self, process):
        start = monotonic()
        buffer = b""
        with selectors.DefaultSelector() as select:
            select.register(process.stdout, selectors.EVENT_READ)
            while monotonic() - self.requested < 12:
                if monotonic() - (self.received or start) > 12:
                    raise TimeoutError("下位机未返回 ROS 数据")
                if not select.select(timeout=0.5):
                    continue
                data = os.read(process.stdout.fileno(), 65536)
                if not data:
                    return
                *lines, buffer = (buffer + data).split(b"\n")
                if len(buffer) > 8 * 1024 * 1024:
                    raise ValueError("相机消息超出读取上限")
                for line in lines:
                    try:
                        if line.startswith(b"{"):
                            self.accept(line)
                    except (KeyError, TypeError, ValueError, binascii.Error, InvalidBag):
                        continue

    def run(self, target):
        error = None
        try:
            if not re.fullmatch(r"[\w.-]+@[\w.-]+", target):
                raise ValueError("KUAVO_ROBOT_SSH 应为 用户@地址")
            args = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                    "-o", "ServerAliveInterval=4", "-o", "ServerAliveCountMax=2"]
            interface = os.environ.get("KUAVO_ROBOT_INTERFACE")
            alias = os.environ.get("KUAVO_ROBOT_HOST_KEY")
            # 直连的 Mac 网卡有机器人网段地址时，优先走网线。
            wired = os.environ.get("KUAVO_ROBOT_WIRED_IP")
            if wired:
                network = subprocess.run(["ifconfig", "-a"], capture_output=True, text=True, timeout=2)
                for block in re.split(r"(?m)^(?=\w+:)", network.stdout):
                    if "status: inactive" not in block and re.search(
                        r"\binet 192\.168\.26\.(?!1\s)\d+\s", block,
                    ):
                        alias = alias or target.rsplit("@", 1)[1]
                        target = f"{target.split('@', 1)[0]}@{wired}"
                        interface = block.split(":", 1)[0]
                        break
            if interface:
                args += ["-B", interface]
            if alias:
                args += ["-o", f"HostKeyAlias={alias}"]
            with TemporaryFile() as stderr, subprocess.Popen(
                [*args, "--", target, "bash -c " + shlex.quote(REMOTE)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            ) as process:
                try:
                    process.stdin.write(SCRIPT.read_bytes())
                    process.stdin.close()
                    self.read(process)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                if monotonic() - self.requested < 12:
                    stderr.seek(max(0, stderr.seek(0, os.SEEK_END) - 1400))
                    error = stderr.read().decode(errors="replace").strip() or "下位机连接已结束"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            error = str(exc)
        finally:
            with self.lock:
                self.frames.clear()
                self.values.clear()
                self.received = None
                self.error = error
                self.retry = monotonic() + 3
                self.worker = None


feed = LiveFeed()
