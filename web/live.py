"""管理网页按需使用的下位机只读 SSH 订阅。"""

import base64
import binascii
from collections import deque
import json
import os
from pathlib import Path
import selectors
import shlex
import subprocess
from tempfile import TemporaryFile
from threading import Lock, Thread
from time import monotonic

from web import robot_ssh

from pipeline.convert.bag_episode import CAMERA_KEYS, InvalidBag, image_type

SCRIPT = Path(__file__).resolve().parents[1] / "pipeline/operate/live_ros.py"
REMOTE = """
set -e
printf '%s\n' '{"key":"ssh_ready"}'
source "$HOME/kuavo-ros-opensource/devel/setup.bash"
export ROS_MASTER_URI=http://kuavo_master:11311 ROS_IP=192.168.26.1
unset ROS_HOSTNAME
exec /usr/bin/python3 -u -c 'import sys; exec(compile(sys.stdin.buffer.read(int(sys.argv[1])), "live_ros.py", "exec"))' "$1"
"""
DATA_KEYS = ("joints", "hands", "arm_command", "hand_command", "motor_errors", "arm_mode", "hardware_ready", "quest_frames", "triggers", "headless")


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
        self.selected = {}
        self.generation = 0
        self.cameras = ()
        self.ssh_ready = False

    def select(self, selected):
        with self.lock:
            self.selected = selected
            self.generation += 1
            self.frames.clear()
            self.values.clear()
            self.received = self.error = None
            self.ssh_ready = False
            self.retry = 0
            return self.generation

    def connection(self):
        with self.lock:
            return self.selected, self.generation

    def status(self, cameras=()):
        with self.lock:
            if not (self.selected or robot_ssh.default_profile()):
                return {"state": "unconfigured", "cameras": {}, "data": {}}
            now = monotonic()
            self.requested = now
            self.cameras = cameras
            for key in self.frames.keys() - set(cameras):
                del self.frames[key]
            if self.worker is None and now >= self.retry:
                self.frames.clear()
                self.values.clear()
                self.received = None
                self.ssh_ready = False
                self.worker = Thread(target=self.run, args=(self.selected, self.generation), daemon=True)
                self.worker.start()
            fresh = self.received is not None and now - self.received < 5
            state = "connected" if fresh else "offline" if self.error or self.received is not None else "connecting"
            ros = self.values.get("ros_topics")
            return {
                "state": state, "error": self.error,
                "ssh": "connected" if self.ssh_ready else "offline" if self.error else "connecting",
                "ros": {"age": round(now - ros[1], 2), "topics": ros[0]} if ros else None,
                "cameras": {key: {"serial": history[-1][0], "age": round(now - history[-1][1], 2)}
                            for key, history in self.frames.items()},
                "data": {key: {"value": value, "age": round(now - stamp, 2)}
                         for key, (value, stamp) in self.values.items() if key in DATA_KEYS},
            }

    def frame(self, key, serial):
        with self.lock:
            for item in reversed(self.frames.get(key, ())):
                if item[0] == serial and monotonic() - item[1] < 5:
                    return item[2:]

    def accept(self, line, generation):
        item = json.loads(line)
        key = item.get("key")
        now = monotonic()
        if key == "ssh_ready":
            with self.lock:
                if generation == self.generation:
                    self.ssh_ready = True
                    self.error = None
        elif key in CAMERA_KEYS:
            payload = base64.b64decode(item["image"], validate=True)
            mime = image_type(payload)
            with self.lock:
                if generation != self.generation or key not in self.cameras:
                    return
                self.serial += 1
                self.frames.setdefault(key, deque(maxlen=6)).append((self.serial, now, mime, payload))
                self.received = now
                self.error = None
        elif key in DATA_KEYS or key == "ros_topics":
            with self.lock:
                if generation != self.generation:
                    return
                self.values[key] = (item["value"], now)
                self.received = now
                self.error = None

    def read(self, process, generation):
        start = monotonic()
        buffer = b""
        previews = None
        with selectors.DefaultSelector() as select:
            select.register(process.stdout, selectors.EVENT_READ)
            while generation == self.generation and monotonic() - self.requested < 12:
                if monotonic() - (self.received or start) > 12:
                    raise TimeoutError("下位机未返回 ROS 数据")
                current = self.cameras
                if current != previews:
                    process.stdin.write((",".join(current) + "\n").encode("ascii"))
                    process.stdin.flush()
                    previews = current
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
                            self.accept(line, generation)
                    except (KeyError, TypeError, ValueError, binascii.Error, InvalidBag):
                        continue

    def run(self, selected, generation):
        error = None
        ssh_lost = False
        try:
            args = robot_ssh.ssh_args(selected)
            env = robot_ssh.ssh_env(selected)
            script = SCRIPT.read_bytes()
            with TemporaryFile() as stderr, subprocess.Popen(
                [*args, shlex.join(["bash", "-c", REMOTE, "kuavo-web", str(len(script))])],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, env=env,
            ) as process:
                try:
                    process.stdin.write(script)
                    process.stdin.flush()
                    self.read(process, generation)
                except BrokenPipeError:
                    pass  # Keep SSH's exit status and stderr for the connection diagnostics.
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                    ssh_lost = process.poll() == 255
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
                if ssh_lost:
                    self.ssh_ready = False
                self.error = error if generation == self.generation else None
                self.retry = monotonic() + 3 if generation == self.generation else 0
                self.worker = None


feed = LiveFeed()
