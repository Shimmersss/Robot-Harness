"""左手低桌抓取技能的真机接口：保持一条 SSH 连接，一段一段下发，每段等结果再算下一段。"""

import base64
import io
import json
import queue
import shlex
import subprocess
import threading
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.aspire.left_pinch_skill import Look, MotionFault

SERVER = Path(__file__).with_name("left_arm_server.py")
CLOSED_LEVEL = 50


class SshPort:
    def __init__(self, ssh_cmd, ros_setup, out_dir, *, env=None, stop_check=None):
        self.out, self.stop_check = Path(out_dir), stop_check
        self.out.mkdir(parents=True, exist_ok=True)
        source = SERVER.read_text(encoding="utf-8")
        boot = ("import sys;n=int(sys.stdin.buffer.readline());s=sys.stdin.buffer.read(n);"
                "exec(compile(s,'left_arm_server','exec'))")
        remote = "bash -c " + shlex.quote(f"{ros_setup} && exec python3 -B -u -c {shlex.quote(boot)}")
        self.levels, self.shots, self.count = [0] * 6, [], 0
        self.log = (self.out / "session.log").open("a", encoding="utf-8", buffering=1)
        self.process = subprocess.Popen([*ssh_cmd, remote], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, env=env)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            raw = source.encode()
            self.process.stdin.write(b"%d\n" % len(raw) + raw)
            self.process.stdin.flush()
            self.start = np.array(self._wait(25)["start"], float)  # 下位机实测的左臂起点
            self.goal = self.start.copy()
        except BaseException:
            self.close()
            raise

    def _read(self):
        for line in self.process.stdout:
            self.lines.put(line.decode("utf-8", errors="replace").rstrip())
        self.lines.put(None)

    def _wait(self, seconds):
        """等一行结果。登录提示和 ROS 日志跳过，只留在记录里。"""
        while True:
            try:
                line = self.lines.get(timeout=seconds)
            except queue.Empty:
                raise MotionFault(f"下位机 {seconds:.0f} 秒没有回应，手臂可能停在原地") from None
            if line is None:
                raise MotionFault("与下位机的连接断开，手臂可能停在原地")
            kind, _, body = line.partition(" ")
            self.log.write(line[:400] + "\n")
            if kind in ("OK", "READY"):
                return json.loads(body)
            if kind == "REFUSED":
                raise RuntimeError(f"没有开始运动：{json.loads(body)['why']}")
            if kind == "FAULT":
                raise MotionFault(f"{json.loads(body)['why']}。手臂停在原地")

    def _call(self, seconds, **command):
        self.log.write("> " + json.dumps(command) + "\n")
        try:
            self.process.stdin.write(json.dumps(command).encode() + b"\n")
            self.process.stdin.flush()
        except OSError as exc:
            raise MotionFault("与下位机的连接断开，手臂可能停在原地") from exc
        return self._wait(seconds)

    def stop_requested(self):
        return bool(self.stop_check and self.stop_check())

    def begin(self):
        self._call(15, op="begin")

    def finish(self):
        self._call(15, op="finish")

    def move(self, name, joints, speed, *, tol, limit, trim, wait):
        goal = None if joints is None else [float(v) for v in joints]
        distance = float(np.abs((self.start if goal is None else np.array(goal)) - self.goal).max())
        self._call(distance / speed + wait + 10, op="arm", name=name, q=goal, speed=float(speed), tol=tol,
                   limit=list(limit), trim=bool(trim), wait=wait)
        self.goal = self.start.copy() if goal is None else np.array(goal)

    def hand(self, levels, *, rate=40, wait=0.6, must=None):
        self.levels = list(levels)
        return self._call(100 / rate + wait + 10, op="hand", levels=self.levels, rate=rate, wait=wait, must=must)["fingers"]

    def look(self, name):
        data = self._call(15, op="look")
        self.count += 1
        stem = f"{self.count:02d}_{name}"
        jpg = {k: base64.b64decode(data.pop(k)) for k in ("head_jpg", "wrist_jpg")}
        depth = np.frombuffer(zlib.decompress(base64.b64decode(data.pop("wrist_depth"))), "<u2").reshape(data["shape"])
        for key, raw in jpg.items():
            (self.out / f"{stem}_{key[:-4]}.jpg").write_bytes(raw)
        np.save(self.out / f"{stem}_wrist_depth.npy", depth)
        (self.out / f"{stem}.json").write_text(json.dumps(data), encoding="utf-8")
        self.shots.append({"tag": name, "closed": max(self.levels[2:]) > CLOSED_LEVEL, **jpg})
        rgb = np.array(Image.open(io.BytesIO(jpg["wrist_jpg"])).convert("RGB"))
        if rgb.shape[:2] != depth.shape:
            raise MotionFault("腕部彩色图与深度图尺寸不同。手臂停在原地")
        return Look(np.array(data["q"]), np.array(data["goal"]), data["fingers"], rgb, depth * 0.001,
                    np.array(data["K"], float).reshape(3, 3))

    def snaps(self):
        """整理成执行报告拼图用的格式。"""
        def text(raw):
            return base64.b64encode(raw).decode("ascii")
        if not self.shots:
            return {}
        frames = [{"tag": s["tag"], "arm": "left", "is_grasp_close": s["closed"], "b64": text(s["head_jpg"])}
                  for s in self.shots]
        grasp = next((s for s in self.shots if s["closed"]), self.shots[-1])
        return {"step_frames": frames, "final_head": frames[-1]["b64"], "at_grasp_wrist": text(grasp["wrist_jpg"]),
                "at_grasp_wrist_tag": f"left:{grasp['tag']}"}

    def close(self):
        """断开连接。下位机端随之退出，不会再发指令。"""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.log.close()
