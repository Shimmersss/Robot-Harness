"""Observe H12 on the robot. Explicit enablement is required to dispatch commands."""

import array
import math
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import rosgraph
import rospy
from h12pro_controller_node.msg import h12proRemoteControllerChannel
from gate import factory_route
from storage import saved_state

from common import CONFIG, OPERATE, ROOT, RUN, read_json, write_json

sys.path.insert(0, str(OPERATE))
from h12_button_observer import ButtonObserver

ACTIONS = {
    ((1002, 282), "B"): "start-vr",
    ((1002, 282), "D"): "stop-vr",
    ((282, 1002), "B"): "record-start",
    ((282, 1002), "D"): "record-stop",
}


def tone(device, result):
    """Short local PCM cues. Never block the H12 callback or command worker."""
    notes = {
        "ready": (440, 660),
        "start-vr": (660,),
        "record-start": (880, 880),
        "record-stop": (880, 660),
        "stop-vr": (660, 440),
    }
    notes = (
        notes.get(result.get("action"), (660,)) if result.get("ok") else (220, 220, 220)
    )
    samples = array.array("h")
    for hz in notes:
        samples.extend(
            int(4500 * math.sin(2 * math.pi * hz * n / 16000)) for n in range(2240)
        )
        samples.extend([0] * 1200)
    try:
        subprocess.run(
            ["aplay", "-q", "-D", device, "-t", "raw", "-f", "S16_LE", "-r", "16000"],
            input=samples.tobytes(),
            check=True,
            timeout=4,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        rospy.logwarn("离线声音反馈失败：%s", exc)


class Listener:
    def __init__(self):
        self.config = read_json(CONFIG)
        self.observer = ButtonObserver()
        self.lock = threading.Lock()
        self.link_epoch = time.time_ns()
        self.arm = (0, "unknown")
        self.raw_frame = None
        self.context = None
        self.last_h12 = 0
        self.sbus = False
        self.latest = {}
        self.jobs = {}
        self.audio_stamp = time.time()
        self.was_ready = False
        self.orphans = []
        self.disk_scan = -60
        self.record_log = ROOT / ".console-record/record.log"
        self.subs = [
            rospy.Subscriber(
                "/h12pro_channel",
                h12proRemoteControllerChannel,
                self.channel,
                queue_size=50,
            )
        ]
        for topic in (
            "/humanoid_mpc_observation",
            "/leju_quest_bone_poses",
            "/quest_joystick_data",
            "/sensors_data_raw",
        ):
            self.subs.append(
                rospy.Subscriber(topic, rospy.AnyMsg, self.sample, topic, queue_size=1)
            )
        from std_msgs.msg import String

        self.subs.append(
            rospy.Subscriber(
                "/kuavo_vla/arm_capture_mode", String, self.arm_mode, queue_size=1
            )
        )
        self.fault_handled = False
        self.subs.append(
            rospy.Subscriber(
                "/kuavo_vla/capture_fault", String, self.fault, queue_size=1
            )
        )
        self.master = rosgraph.Master(rospy.get_name())
        self.master_pid = self.master.getPid()

    def fault(self, msg):
        if (
            msg.data != "feedback_stale"
            or msg._connection_header.get("callerid") != "/ik_ros_uni"
            or not self.config.get("enable_actions")
        ):
            return
        with self.lock:
            if not self.fault_handled:
                self.fault_handled = True
                self.jobs["fault-stop"] = subprocess.Popen(
                    [sys.executable, str(OPERATE / "h12/dispatch.py"), "fault-stop"]
                )

    def arm_mode(self, msg):
        if msg._connection_header.get("callerid") == "/ik_ros_uni":
            self.arm = time.monotonic(), msg.data

    def sample(self, msg, topic):
        if (
            topic == "/quest_joystick_data"
            and msg._connection_header.get("callerid") != "/quest_filtered_monitor"
        ):
            return
        self.latest[topic] = time.monotonic()

    def channel(self, msg):
        if msg._connection_header.get("callerid") != "/h12pro_channel_publisher":
            return
        with self.lock:
            now = time.monotonic()
            valid = msg.sbus_state == 1 and len(msg.channels) >= 10
            if now - self.last_h12 > 0.25 or (self.sbus and not valid):
                self.link_epoch += 1
            self.last_h12 = now
            self.sbus = valid
            frame = (tuple(msg.channels[4:10]), int(valid))
            if frame != self.raw_frame:
                self.raw_frame = frame
                rospy.loginfo("H12 E/F/A/B/C/D=%s SBUS=%d", *frame)
            event = self.observer.feed(
                time.monotonic_ns(),
                tuple(msg.channels[4:6]),
                tuple(msg.channels[6:10]),
                int(self.sbus),
            )
            if not event:
                return
            switches, key, length = event
            action = ACTIONS[switches, key]
            rospy.loginfo(
                "H12 松开 %s %s %.0f ms -> %s", switches, key, length / 1e6, action
            )
            if not self.config.get("enable_actions"):
                return
            self.jobs = {
                name: proc for name, proc in self.jobs.items() if proc.poll() is None
            }
            if action in self.jobs or (self.jobs and action != "stop-vr"):
                return
            args = [sys.executable, str(OPERATE / "h12/dispatch.py"), "--h12", action]
            if action == "record-start":
                args.append(self.config["task"])
            if action == "start-vr":
                args.append("--usb")
            self.jobs[action] = subprocess.Popen(args)

    def state(self):
        now = time.monotonic()
        pubs, subs, services = self.master.getSystemState()
        pubs, subs, services = dict(pubs), dict(subs), dict(services)
        nodes = {n for names in pubs.values() for n in names}
        joy = set(subs.get("/joy", []))
        raw = set(subs.get("/h12pro_channel", []))
        factory, approved = factory_route(self.config, pubs, subs, services)
        fresh = {key: now - stamp < 0.5 for key, stamp in self.latest.copy().items()}
        h12 = self.sbus and now - self.last_h12 < 0.25
        vr = "/quest_filtered_monitor" in nodes
        if not vr:
            self.fault_handled = False
        ik = "/ik_ros_uni" in nodes
        bones = fresh.get("/leju_quest_bone_poses", False)
        joystick = fresh.get("/quest_joystick_data", False)
        bag = ""
        try:
            with self.record_log.open() as log:
                for line in log:
                    if line.startswith("录制文件："):
                        bag = line.strip()[5:]
                        break
        except FileNotFoundError:
            pass
        recording = (
            subprocess.run(
                [
                    "tmux",
                    "-L",
                    "kuavo_console_capture",
                    "has-session",
                    "-t",
                    "=kuavo_capture",
                ],
                capture_output=True,
            ).returncode
            == 0
        )
        disk = shutil.disk_usage(ROOT / "bags")
        if now - self.disk_scan > 15:
            self.disk_scan = now
            self.orphans = sorted(
                str(f) for f in (ROOT / "bags").glob("*/*.bag.active")
            )
        incomplete = bool(bag and Path(bag + ".active").exists())
        record = "空闲"
        if recording:
            record = "录制中" if incomplete else "启动或保存中"
        elif incomplete:
            record = "录制中断"
        elif bag and Path(bag).is_file():
            record = saved_state(bag)
        return dict(
            time=time.time(),
            factory=factory,
            h12=h12,
            h12_epoch=self.link_epoch,
            arm_mode=self.arm[1] if now - self.arm[0] < 0.5 else "unknown",
            route_approved=approved,
            eligible=bool(
                factory == "stance"
                and approved
                and h12
                and fresh.get("/humanoid_mpc_observation")
            ),
            joy_subscribers=sorted(joy),
            channel_subscribers=sorted(raw),
            vr_present=vr,
            vr_ready=vr and ik and bones and joystick,
            ik=ik,
            bones=bones,
            joystick=joystick,
            mpc=fresh.get("/humanoid_mpc_observation", False),
            usb=self.usb,
            record=record,
            bag=bag,
            free_gib=round(disk.free / 2**30, 1),
            interrupted=[
                p for p in self.orphans if not recording or p != bag + ".active"
            ],
            task=self.config.get("task"),
            enabled=self.config.get("enable_actions", False),
            result=read_json(RUN / "result.json"),
        )

    def loop(self):
        adb = ROOT / "quest_video/platform-tools/usr/bin/adb"
        import os

        lib = str(ROOT / "quest_video/platform-tools/usr/lib/x86_64-linux-gnu")
        self.adb_env = dict(
            os.environ,
            LD_LIBRARY_PATH=lib + ":" + os.environ.get("LD_LIBRARY_PATH", ""),
        )
        last_usb = -10
        self.usb = "未知"
        while not rospy.is_shutdown():
            try:
                if time.monotonic() - last_usb >= 4:
                    last_usb = time.monotonic()
                    try:
                        out = subprocess.run(
                            [str(adb), "-d", "shell", "getprop", "ro.product.device"],
                            timeout=1,
                            capture_output=True,
                            env=self.adb_env,
                        )
                        self.usb = (
                            "Quest 3 在线"
                            if out.stdout.strip() == b"eureka"
                            else "未确认"
                        )
                    except (OSError, subprocess.TimeoutExpired):
                        self.usb = "未确认"
                if self.master.getPid() != self.master_pid:
                    raise SystemExit("ROS master 已切换，重新注册只读监听")
                state = self.state()
                context = (
                    state["factory"],
                    state["vr_ready"],
                    state["joy_subscribers"],
                    state["channel_subscribers"],
                )
                if context != self.context:
                    self.context = context
                    rospy.loginfo(
                        "H12 原厂=%s VR就绪=%s joy订阅=%s 通道订阅=%s", *context
                    )
                write_json(RUN / "state.json", state)
                result = state["result"]
                ready = state["eligible"] and self.config.get("enable_actions")
                if (
                    ready
                    and not self.was_ready
                    and result.get("time", 0) <= self.audio_stamp
                ):
                    if self.config.get("audio_device"):
                        threading.Thread(
                            target=tone,
                            args=(
                                self.config["audio_device"],
                                {"ok": True, "action": "ready"},
                            ),
                            daemon=True,
                        ).start()
                self.was_ready = ready
                if result.get("time", 0) > self.audio_stamp:
                    self.audio_stamp = result["time"]
                    if self.config.get("audio_device"):
                        threading.Thread(
                            target=tone,
                            args=(self.config["audio_device"], result),
                            daemon=True,
                        ).start()
            except Exception as exc:
                rospy.logwarn_throttle(5, "H12 状态未更新：%s", exc)
            time.sleep(0.35)


if __name__ == "__main__":
    rospy.init_node("kuavo_h12_capture")
    Listener().loop()
