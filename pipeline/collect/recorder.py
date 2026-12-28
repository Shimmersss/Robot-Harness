"""通过 SSH 启停下位机上已有的 record_episode.sh。只录制，不发布任何控制指令。

远端脚本随 SSH 连接运行，不在机器人上安装文件。收到 finish 或连接断开时正常收尾并保留 bag；
收到 discard 时只删除本次刚录的这一个文件，用于换掉没有动作的空闲缓冲。
"""

from __future__ import annotations

import json
from queue import Empty, Queue
import re
import shlex
import subprocess
from tempfile import TemporaryFile
from threading import Thread
import time

from web import robot_ssh

SETUP = """
set -e
source "$HOME/kuavo-ros-opensource/devel/setup.bash"
exec /usr/bin/python3 -u -c "$1" "$2" "$3"
"""

# 兼容 ROS Noetic 的 Python 3.8。
REMOTE = r"""
import hashlib, json, os, re, select, signal, subprocess, sys, tempfile, time
from pathlib import Path


def send(**data):
    print("@" + json.dumps(data), flush=True)


name, limit = sys.argv[1], sys.argv[2]
home = Path.home() / "kuavo_vla"
folder = home / "bags" / name
with tempfile.TemporaryFile() as log:
    def output():
        log.seek(0)
        return log.read().decode("utf-8", "replace")

    proc = subprocess.Popen(["bash", str(home / "record/record_episode.sh"), name, limit],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    bag = None
    action = "finish"
    try:
        deadline = time.monotonic() + 25
        while True:
            if proc.poll() is not None or time.monotonic() > deadline:
                text = output().strip()
                send(event="error", busy="已有演示在录制" in text, message=text[-400:] or "录制没有启动")
                sys.exit(1)
            if bag is None:
                found = re.search(r"录制文件：(\S+[.]bag)\s", output())
                bag = Path(found.group(1)) if found else None
                if bag is not None and (bag.parent != folder or not bag.name.startswith(name + "_")):
                    send(event="error", busy=False, message="录制脚本返回的文件不在本次目录：" + str(bag))
                    sys.exit(1)
            active = Path(str(bag) + ".active") if bag else None
            if active and active.is_file() and active.stat().st_size > 4096:
                break
            time.sleep(0.05)
        send(event="ready", file=name + "/" + bag.name, time=time.time())
        while proc.poll() is None:
            if select.select([sys.stdin], [], [], 0.25)[0]:
                action = sys.stdin.readline().strip() or "finish"
                break
        else:
            send(event="ended", message=output().strip()[-400:])
            action = sys.stdin.readline().strip() or "finish"
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
        proc.wait(timeout=90)
    if Path(str(bag) + ".active").exists() or not bag.is_file() or not bag.stat().st_size:
        send(event="error", busy=False, message="bag 没有正常封存：" + str(bag))
        sys.exit(1)
    if action == "discard":
        bag.unlink()
        send(event="discarded", file=name + "/" + bag.name)
        sys.exit(0)
    checked = subprocess.run(["rosbag", "info", "--yaml", "-k", "duration", str(bag)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if checked.returncode:
        send(event="error", busy=False, message="bag 无法读取：" + str(bag))
        sys.exit(1)
    digest = hashlib.sha256()
    with bag.open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            digest.update(block)
    send(event="saved", file=name + "/" + bag.name, bytes=bag.stat().st_size, sha256=digest.hexdigest())
"""


class RecorderError(RuntimeError):
    def __init__(self, message, busy=False):
        super().__init__(message)
        self.busy = busy


class RemoteRecorder:
    """一个实例对应下位机上的一个 bag。"""

    def __init__(self, selected, name, seconds):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
            raise RecorderError("任务名限 1–64 个字母、数字、下划线或连字符，以字母或数字开头")
        self.selected, self.name, self.seconds = selected, name, int(seconds)
        self.process = None
        self.events = Queue()
        self.file = None
        self.offset = None  # 下位机时钟减本机单调时钟
        self.ended = None

    def command(self):
        remote = shlex.join(["bash", "-c", SETUP, "kuavo-collect", REMOTE, self.name, str(self.seconds)])
        return [*robot_ssh.ssh_args(self.selected), remote]

    def _read(self):
        for line in self.process.stdout:
            if line.startswith(b"@"):
                try:
                    self.events.put((time.monotonic(), json.loads(line[1:])))
                except ValueError:
                    continue
        self.events.put((time.monotonic(), None))

    def _next(self, timeout_s, wanted):
        limit = time.monotonic() + timeout_s
        while True:
            try:
                stamp, event = self.events.get(timeout=max(0.0, limit - time.monotonic()))
            except Empty:
                raise RecorderError(f"下位机 {timeout_s} 秒内没有应答") from None
            if event is None:
                self.events.put((stamp, None))
                self.errors.seek(0)
                detail = self.errors.read().decode("utf-8", "replace").strip()[-300:]
                raise RecorderError("和下位机的连接断开" + (f"：{detail}" if detail else ""))
            if event["event"] == "error":
                raise RecorderError(event["message"], event.get("busy", False))
            if event["event"] == "ended":
                self.ended = event["message"] or "录制到达时长上限"
                continue
            if event["event"] == wanted or event["event"] in wanted:
                return stamp, event

    def start(self):
        """等到 bag 里真的写进数据才返回。"""
        self.errors = TemporaryFile()
        self.process = subprocess.Popen(
            self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors,
            env=robot_ssh.ssh_env(self.selected), start_new_session=True,
        )
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            stamp, event = self._next(45, ("ready",))
        except BaseException:
            self.close()
            raise
        self.file = event["file"]
        self.offset = event["time"] - stamp

    def bag_time(self, stamp):
        """本机单调时钟换算成 bag 里的纳秒时间，误差约为一次网络往返。"""
        return round((stamp + self.offset) * 1e9)

    def running(self):
        """远端录制意外结束时返回 False，bag 仍会正常收尾。"""
        if self.ended is None:
            pending = []
            while True:
                try:
                    pending.append(self.events.get_nowait())
                except Empty:
                    break
            for item in pending:
                if item[1] is None:
                    self.ended = "和下位机的连接断开"
                    self.events.put(item)
                elif item[1]["event"] == "ended":
                    self.ended = item[1]["message"] or "录制到达时长上限"
                else:
                    self.events.put(item)
        return self.ended is None

    def finish(self, keep=True):
        """收尾。keep 为 False 时删除这一段空闲缓冲，返回 None。"""
        try:
            try:
                self.process.stdin.write(b"finish\n" if keep else b"discard\n")
                self.process.stdin.flush()
            except OSError:
                pass  # 连接已断，远端会自行收尾并保留
            try:
                _, event = self._next(180, ("saved", "discarded"))
            except RecorderError as exc:
                raise RecorderError(f"{exc}。录制留在下位机的 {self.file}，可在「录制与回放」核对和下载") from exc
            return {k: event[k] for k in ("file", "bytes", "sha256")} if event["event"] == "saved" else None
        finally:
            self.close()

    def close(self):
        if self.process is None:
            return
        try:
            self.process.stdin.close()  # EOF 等同 finish，不会丢数据
        except OSError:
            pass
        try:
            self.process.wait(timeout=100 if self.process.poll() is None and self.file else 5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
        self.reader.join(5)
        if not self.reader.is_alive():
            self.process.stdout.close()
        self.errors.close()
