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

from common import CONFIG, OPERATE, ROOT, RUN, outcome, read_json, write_json

sys.path.insert(0, str(OPERATE))
from h12_button_observer import ButtonObserver

# Strictly > vendor LONG_PRESS_THRESHOLD (1.0s) so early release never overlaps with vendor short-press.
ESTOP_HOLD_NS = 1_050_000_000
H12_GAP_NS = 250_000_000
# Verified conflict-free switch positions in stance (E中F左, E左F中); zero vendor D_PRESS/D_LONG_PRESS rules.
ESTOP_ALLOWED_SWITCHES = ((1002, 282), (282, 1002))
ESTOP_ALLOWED_STATES = ("stance",)

ESTOP_FEEDBACK_STALE_S = 0.5
ESTOP_ARM_VEL_MAX = 0.08
ESTOP_LEG_VEL_MAX = 0.10
ESTOP_CONFIRM_TIMEOUT_S = 2.5
ESTOP_POLL_INTERVAL_S = 0.12

ACTIONS = {
    ((1002, 282), "B"): "start-vr",
    ((1002, 282), "D"): "stop-vr",
    ((282, 1002), "B"): "record-start",
    ((282, 1002), "D"): "record-stop",
}


class DLongPressToggle:
    """Detect standalone D long-press (>= 1.05s) on verified switches and factory states with link-gap guard."""

    def __init__(
        self,
        threshold_ns=ESTOP_HOLD_NS,
        gap_ns=H12_GAP_NS,
        allowed_switches=ESTOP_ALLOWED_SWITCHES,
        allowed_states=ESTOP_ALLOWED_STATES,
    ):
        self.threshold_ns = threshold_ns
        self.gap_ns = gap_ns
        self.allowed_switches = tuple(allowed_switches)
        self.allowed_states = tuple(allowed_states)
        self.last_time = None
        self.last_epoch = None
        self.ready = False
        self.since = None
        self.switches = None
        self.fired = False

    def _reset(self):
        self.ready = False
        self.since = None
        self.switches = None
        self.fired = False

    def feed(
        self,
        stamp,
        switches,
        levels,
        sbus,
        link_epoch=None,
        factory="stance",
        route_approved=True,
    ):
        gap = self.last_time is not None and (
            stamp <= self.last_time or stamp - self.last_time > self.gap_ns
        )
        epoch_changed = (
            link_epoch is not None
            and self.last_epoch is not None
            and link_epoch != self.last_epoch
        )
        self.last_time = stamp
        if link_epoch is not None:
            self.last_epoch = link_epoch
        if gap or epoch_changed or sbus != 1:
            self._reset()
            return False
        if levels == (282, 282, 282, 282):
            self.ready = True
            self.since = None
            self.switches = None
            self.fired = False
            return False
        if not self.ready:
            return False
        context_ok = (
            route_approved
            and factory in self.allowed_states
            and switches in self.allowed_switches
        )
        if not context_ok or levels != (282, 282, 282, 1722):
            # Disallowed switch/state, switch change, or multi-key (including C+D factory stop) cancels hold.
            self._reset()
            return False
        if self.switches is not None and switches != self.switches:
            self._reset()
            return False
        if self.fired:
            return False
        if self.since is None:
            self.since = stamp
            self.switches = switches
            return False
        if stamp - self.since >= self.threshold_ns:
            self.fired = True
            return True
        return False


def idle_estop_status():
    return {
        "phase": "idle",
        "seq": 0,
        "requested_at": 0.0,
        "updated_at": 0.0,
        "inhibit_active": False,
        "commands_sent": False,
        "command_errors": [],
        "arm": {"ok": None, "detail": ""},
        "leg": {"ok": None, "detail": ""},
        "summary": "",
    }


def run_estop_confirmation(
    seq,
    requested_at,
    *,
    is_active,
    get_mpc_fresh,
    send_stop_commands,
    call_stop_services,
    check_arm_feedback,
    check_leg_feedback,
    on_update,
    clock=time.monotonic,
    wall_clock=time.time,
    sleep=time.sleep,
    timeout_s=ESTOP_CONFIRM_TIMEOUT_S,
    poll_interval_s=ESTOP_POLL_INTERVAL_S,
):
    """Execute stop requests and wait for fresh arm/leg feedback before claiming confirmation."""

    def make_status(phase, commands_sent, command_errors, arm, leg, summary):
        return {
            "phase": phase,
            "seq": seq,
            "requested_at": requested_at,
            "updated_at": wall_clock(),
            "inhibit_active": True,
            "commands_sent": commands_sent,
            "command_errors": list(command_errors),
            "arm": dict(arm),
            "leg": dict(leg),
            "summary": summary,
        }

    command_errors = []
    arm = {"ok": None, "detail": "待确认"}
    leg = {"ok": None, "detail": "待确认"}

    if not is_active():
        return None

    if not get_mpc_fresh():
        arm_ok, arm_detail = check_arm_feedback()
        arm = {"ok": arm_ok, "detail": arm_detail}
        leg = {"ok": False, "detail": "MPC 观测过期，未确认底层控制器在线"}
        command_errors.append("MPC 观测过期，无法确认零速和 stance 请求生效")
        summary = (
            "全机急停未确认（已保持锁定）：MPC 观测过期；"
            "双臂：%s；双腿：%s。请现场确认并准备实体急停"
            % (arm_detail, leg["detail"])
        )
        status = make_status("failed", False, command_errors, arm, leg, summary)
        on_update(status, final=True)
        return status

    for _ in range(3):
        if not is_active():
            return None
        errs = send_stop_commands()
        if errs:
            command_errors.extend(errs)
        sleep(0.08)

    srv_errs = call_stop_services()
    if srv_errs:
        command_errors.extend(srv_errs)

    commands_sent = len(command_errors) == 0
    deadline = clock() + timeout_s
    while True:
        if not is_active():
            return None
        mpc_fresh = get_mpc_fresh()
        arm_ok, arm_detail = check_arm_feedback()
        leg_ok, leg_detail = check_leg_feedback()
        arm = {"ok": arm_ok, "detail": arm_detail}
        leg = {"ok": leg_ok, "detail": leg_detail}
        if not mpc_fresh:
            leg = {"ok": False, "detail": "MPC 观测过期"}
            leg_ok = False
        if commands_sent and mpc_fresh and arm_ok and leg_ok:
            summary = (
                "全机急停已确认（锁定中）：双臂：%s；双腿：%s；"
                "在 E中F左 或 E左F中 再次单独长按 D 键 1.1 秒解除"
                % (arm_detail, leg_detail)
            )
            status = make_status("confirmed", True, command_errors, arm, leg, summary)
            on_update(status, final=True)
            return status

        if clock() >= deadline:
            reasons = []
            if command_errors:
                reasons.append("停止请求异常：" + "；".join(command_errors[:3]))
            if not mpc_fresh:
                reasons.append("MPC 观测过期")
            if not arm_ok:
                reasons.append("双臂未确认锁定（%s）" % arm_detail)
            if not leg_ok:
                reasons.append("双腿未确认停稳（%s）" % leg_detail)
            summary = (
                "全机急停未确认（已保持锁定）：%s；请现场确认并准备实体急停"
                % ("；".join(reasons) or "反馈超时")
            )
            status = make_status(
                "failed", commands_sent, command_errors, arm, leg, summary
            )
            on_update(status, final=True)
            return status

        # Keep sending zero velocity / stance while waiting for convergence.
        if mpc_fresh:
            retry_errs = send_stop_commands()
            if retry_errs:
                command_errors.extend(retry_errs)
                commands_sent = False
        status = make_status(
            "requested",
            commands_sent,
            command_errors,
            arm,
            leg,
            "已请求全机急停（待反馈确认）：双臂：%s；双腿：%s"
            % (arm_detail, leg_detail),
        )
        on_update(status, final=False)
        sleep(poll_interval_s)


def tone(device, result):
    """Short local PCM cues. Never block the H12 callback or command worker."""
    notes = {
        "ready": (440, 660),
        "start-vr": (660,),
        "record-start": (880, 880),
        "record-stop": (880, 660),
        "stop-vr": (660, 440),
        "estop-requested": (330, 330),
        "estop-confirmed": (520, 440, 330),
        "estop-failed": (220, 220, 220),
        "estop-clear": (440, 660),
    }
    action = result.get("action")
    if action in notes:
        seq = notes[action]
    else:
        seq = (660,) if result.get("ok") else (220, 220, 220)
    samples = array.array("h")
    for hz in seq:
        samples.extend(
            int(4500 * math.sin(2 * math.pi * hz * n / 16000)) for n in range(2240)
        )
        samples.extend([0] * 1200)
    payload = samples.tobytes()
    candidates = []
    for dev in (device, "plughw:CARD=Device,DEV=0", "default"):
        if dev and dev not in candidates:
            candidates.append(dev)
    last_exc = None
    for dev in candidates:
        try:
            subprocess.run(
                ["aplay", "-q", "-D", dev, "-t", "raw", "-f", "S16_LE", "-r", "16000"],
                input=payload,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=4,
            )
            return
        except (OSError, subprocess.SubprocessError) as exc:
            last_exc = exc
    rospy.logwarn("离线声音反馈失败：%s", last_exc)


class Listener:
    def __init__(self):
        self.config = read_json(CONFIG)
        self.observer = ButtonObserver()
        self.estop_detector = DLongPressToggle()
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
        self.factory_snapshot = (0.0, "unknown", False)
        self.sensors_vel = (0.0, None, None)  # (stamp, leg_v[0:12], arm_v[12:26])
        self.mpc_arm_modes = (0.0, ())
        self.estop_seq = 0
        self.estop_status = self._load_initial_estop_status()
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
        ):
            self.subs.append(
                rospy.Subscriber(topic, rospy.AnyMsg, self.sample, topic, queue_size=1)
            )
        try:
            from kuavo_msgs.msg import sensorsData

            self.subs.append(
                rospy.Subscriber(
                    "/sensors_data_raw", sensorsData, self.on_sensors, queue_size=1
                )
            )
        except ImportError:
            self.subs.append(
                rospy.Subscriber(
                    "/sensors_data_raw",
                    rospy.AnyMsg,
                    self.sample,
                    "/sensors_data_raw",
                    queue_size=1,
                )
            )
        from std_msgs.msg import Float64MultiArray, String

        self.subs.append(
            rospy.Subscriber(
                "/humanoid/mpc/arm_control_mode",
                Float64MultiArray,
                self.on_mpc_arm_mode,
                queue_size=1,
            )
        )
        self.subs.append(
            rospy.Subscriber(
                "/kuavo_vla/arm_capture_mode", String, self.arm_mode, queue_size=1
            )
        )
        self.headless = (0, "")
        self.subs.append(
            rospy.Subscriber(
                "/kuavo_vla/headless_state", String, self.headless_state, queue_size=1
            )
        )
        self.fault_handled = False
        self.subs.append(
            rospy.Subscriber(
                "/kuavo_vla/capture_fault", String, self.fault, queue_size=1
            )
        )
        from geometry_msgs.msg import Twist

        self._twist_cls = Twist
        self.cmd_vel_pub = rospy.Publisher("/cmd_vel", Twist, queue_size=5)
        try:
            from kuavo_msgs.msg import switchGaitByName

            self._gait_msg_cls = switchGaitByName
            self.gait_pub = rospy.Publisher(
                "/humanoid_switch_gait_by_name", switchGaitByName, queue_size=5
            )
        except ImportError:
            self._gait_msg_cls = None
            self.gait_pub = None
        try:
            from kuavo_msgs.srv import getCurrentGaitName

            self._get_gait_srv = getCurrentGaitName
        except ImportError:
            self._get_gait_srv = None
        self.master = rosgraph.Master(rospy.get_name())
        self.master_pid = self.master.getPid()

    def _load_initial_estop_status(self):
        if not (RUN / "estop").exists():
            return idle_estop_status()
        saved = read_json(RUN / "estop_status.json")
        if isinstance(saved, dict) and saved.get("phase") in (
            "requested",
            "confirmed",
            "failed",
        ):
            self.estop_seq = int(saved.get("seq") or 0)
            return saved
        return {
            "phase": "failed",
            "seq": 0,
            "requested_at": 0.0,
            "updated_at": time.time(),
            "inhibit_active": True,
            "commands_sent": False,
            "command_errors": [],
            "arm": {"ok": None, "detail": "重启后未重新确认"},
            "leg": {"ok": None, "detail": "重启后未重新确认"},
            "summary": "检测到残留急停锁文件（未确认当前反馈），已保持锁定；请现场确认后长按 D 解除",
        }

    def on_sensors(self, msg):
        now = time.monotonic()
        self.latest["/sensors_data_raw"] = now
        try:
            vel = list(msg.joint_data.joint_v)
            if len(vel) >= 26 and all(math.isfinite(v) for v in vel[:26]):
                self.sensors_vel = (now, tuple(vel[:12]), tuple(vel[12:26]))
                return
        except AttributeError:
            pass
        self.sensors_vel = (now, None, None)

    def on_mpc_arm_mode(self, msg):
        try:
            modes = tuple(int(round(v)) for v in msg.data)
            self.mpc_arm_modes = (time.monotonic(), modes)
        except (TypeError, ValueError, AttributeError):
            pass

    def publish_zero_vel(self):
        try:
            self.cmd_vel_pub.publish(self._twist_cls())
            return None
        except Exception as exc:
            rospy.logwarn_throttle(5, "急停发送零速失败：%s", exc)
            return "发送零速失败：%s" % exc

    def request_stance(self):
        if self.gait_pub is None or self._gait_msg_cls is None:
            return "步态发布器不可用"
        try:
            msg = self._gait_msg_cls()
            msg.header.stamp = rospy.Time.now()
            msg.gait_name = "stance"
            self.gait_pub.publish(msg)
            return None
        except Exception as exc:
            rospy.logwarn_throttle(5, "急停请求 stance 失败：%s", exc)
            return "请求 stance 失败：%s" % exc

    def _send_stop_commands(self):
        errors = []
        err = self.publish_zero_vel()
        if err:
            errors.append(err)
        err = self.request_stance()
        if err:
            errors.append(err)
        return errors

    def _call_stop_services(self):
        from std_srvs.srv import Empty, Trigger

        errors = []
        try:
            _, _, services = self.master.getSystemState()
            advertised = dict(services)
        except Exception as exc:
            return ["无法核对停止服务列表：%s" % exc]

        for srv_name, srv_type in (
            ("/humanoid_stop_single_step_control", Empty),
            ("/interrupt_arm_traj", Trigger),
            ("/bezier/stop_plan_arm_trajectory", Trigger),
            ("/cubic_spline/stop_plan_arm_trajectory", Trigger),
        ):
            if srv_name not in advertised:
                continue
            try:
                rospy.wait_for_service(srv_name, timeout=0.4)
                resp = rospy.ServiceProxy(srv_name, srv_type)()
                if hasattr(resp, "success") and not resp.success:
                    msg = getattr(resp, "message", "") or "返回失败"
                    errors.append("%s 失败（%s）" % (srv_name, msg))
            except Exception as exc:
                errors.append("%s 调用失败：%s" % (srv_name, exc))
        return errors

    def _check_arm_feedback(self):
        from std_srvs.srv import Trigger

        now = time.monotonic()
        try:
            pubs, _, services = self.master.getSystemState()
            pubs_dict = dict(pubs)
            services_dict = dict(services)
            nodes = {n for names in pubs_dict.values() for n in names}
        except Exception as exc:
            return False, "无法查询 ROS 节点状态：%s" % exc

        ik_present = "/ik_ros_uni" in nodes
        if ik_present or "/ik_ros_uni/capture_hold_status" in services_dict:
            try:
                rospy.wait_for_service("/ik_ros_uni/capture_hold_status", timeout=0.4)
                resp = rospy.ServiceProxy("/ik_ros_uni/capture_hold_status", Trigger)()
                if not resp.success:
                    return False, resp.message or "IK 锁臂反馈未确认"
            except Exception as exc:
                return False, "查询 IK 锁臂反馈失败：%s" % exc
            s_at, _leg_v, arm_v = self.sensors_vel
            if arm_v is None or now - s_at > ESTOP_FEEDBACK_STALE_S:
                return False, "双臂关节速度反馈过期"
            max_arm_v = max(abs(v) for v in arm_v)
            if max_arm_v > ESTOP_ARM_VEL_MAX:
                return False, "双臂仍在运动（最大角速度 %.3f rad/s）" % max_arm_v
            return True, "%s，最大角速度 %.3f rad/s" % (resp.message or "已锁定", max_arm_v)

        mode_at, modes = self.mpc_arm_modes
        if not modes or now - mode_at > ESTOP_FEEDBACK_STALE_S:
            return False, "手臂控制模式反馈过期"
        s_at, _leg_v, arm_v = self.sensors_vel
        if arm_v is None or now - s_at > ESTOP_FEEDBACK_STALE_S:
            return False, "双臂关节速度反馈过期"
        max_arm_v = max(abs(v) for v in arm_v)
        if max_arm_v > ESTOP_ARM_VEL_MAX:
            return False, "双臂仍在运动（最大角速度 %.3f rad/s）" % max_arm_v
        return True, "无 VR 接管，手臂模式 %s，最大角速度 %.3f rad/s" % (
            list(modes),
            max_arm_v,
        )

    def _check_leg_feedback(self):
        now = time.monotonic()
        if now - self.latest.get("/humanoid_mpc_observation", 0) >= ESTOP_FEEDBACK_STALE_S:
            return False, "MPC 观测过期"
        s_at, leg_v, _arm_v = self.sensors_vel
        if leg_v is None or now - s_at > ESTOP_FEEDBACK_STALE_S:
            return False, "双腿关节速度反馈过期"
        max_leg_v = max(abs(v) for v in leg_v)
        if max_leg_v > ESTOP_LEG_VEL_MAX:
            return False, "双腿仍在运动（最大角速度 %.3f rad/s）" % max_leg_v
        if self._get_gait_srv is None:
            return False, "缺少步态查询服务类型"
        try:
            rospy.wait_for_service("/humanoid_get_current_gait_name", timeout=0.4)
            resp = rospy.ServiceProxy(
                "/humanoid_get_current_gait_name", self._get_gait_srv
            )()
            if not getattr(resp, "success", True):
                return False, "步态查询返回失败"
            gait = getattr(resp, "gait_name", "")
            if gait != "stance":
                return False, "当前步态为 %s（尚未回 stance）" % (gait or "unknown")
        except Exception as exc:
            return False, "步态查询失败：%s" % exc
        return True, "步态 stance，最大关节速度 %.3f rad/s" % max_leg_v

    def _run_estop_worker(self, seq, requested_at):
        def is_active():
            with self.lock:
                return self.estop_seq == seq and (RUN / "estop").exists()

        def get_mpc_fresh():
            return (
                time.monotonic() - self.latest.get("/humanoid_mpc_observation", 0)
                < ESTOP_FEEDBACK_STALE_S
            )

        def on_update(status, final=False):
            with self.lock:
                if self.estop_seq != seq or not (RUN / "estop").exists():
                    return
                self.estop_status = status
            write_json(RUN / "estop_status.json", status)
            if final:
                if status["phase"] == "confirmed":
                    rospy.loginfo(
                        "H12 全机急停确认完成 seq=%d req=%.3f done=%.3f arm=%s leg=%s",
                        seq,
                        requested_at,
                        status["updated_at"],
                        status["arm"]["detail"],
                        status["leg"]["detail"],
                    )
                    outcome("estop-confirmed", True, status["summary"])
                else:
                    rospy.logwarn(
                        "H12 全机急停未确认 seq=%d req=%.3f fail=%.3f summary=%s",
                        seq,
                        requested_at,
                        status["updated_at"],
                        status["summary"],
                    )
                    outcome("estop-failed", False, status["summary"])

        run_estop_confirmation(
            seq,
            requested_at,
            is_active=is_active,
            get_mpc_fresh=get_mpc_fresh,
            send_stop_commands=self._send_stop_commands,
            call_stop_services=self._call_stop_services,
            check_arm_feedback=self._check_arm_feedback,
            check_leg_feedback=self._check_leg_feedback,
            on_update=on_update,
        )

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

    def headless_state(self, msg):
        if msg._connection_header.get("callerid") == "/quest_filtered_monitor":
            self.headless = time.monotonic(), msg.data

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
            stamp_ns = time.monotonic_ns()
            switches = tuple(msg.channels[4:6])
            levels = tuple(msg.channels[6:10])
            snap_at, snap_factory, snap_approved = self.factory_snapshot
            if now - snap_at > 1.5:
                snap_factory, snap_approved = "unknown", False
            if self.estop_detector.feed(
                stamp_ns,
                switches,
                levels,
                int(self.sbus),
                link_epoch=self.link_epoch,
                factory=snap_factory,
                route_approved=snap_approved,
            ):
                self.observer.pending = None
                self.observer.ready = False
                if not self.config.get("enable_actions"):
                    rospy.loginfo("H12 长按 D（只记录模式，未切换快速急停）")
                    return
                RUN.mkdir(mode=0o700, exist_ok=True)
                estop_file = RUN / "estop"
                if estop_file.exists():
                    estop_file.unlink(missing_ok=True)
                    self.estop_seq += 1
                    self.estop_status = idle_estop_status()
                    write_json(RUN / "estop_status.json", self.estop_status)
                    rospy.loginfo(
                        "H12 长按 D -> 解除全机快速急停（双臂保持锁定、双腿保持站立）"
                    )
                    outcome(
                        "estop-clear",
                        True,
                        "已解除快速急停，双臂保持锁定、双腿保持站立，需人工重新接管",
                    )
                else:
                    estop_file.touch()
                    self.estop_seq += 1
                    seq = self.estop_seq
                    requested_at = time.time()
                    self.estop_status = {
                        "phase": "requested",
                        "seq": seq,
                        "requested_at": requested_at,
                        "updated_at": requested_at,
                        "inhibit_active": True,
                        "commands_sent": False,
                        "command_errors": [],
                        "arm": {"ok": None, "detail": "等待双臂反馈确认"},
                        "leg": {"ok": None, "detail": "等待双腿步态与速度反馈确认"},
                        "summary": "已请求全机急停（已禁止新接管），正在发送停控并等待双臂/双腿反馈确认",
                    }
                    write_json(RUN / "estop_status.json", self.estop_status)
                    rospy.logwarn(
                        "H12 长按 D -> 请求全机快速急停 seq=%d（已禁止新接管，等待反馈确认）",
                        seq,
                    )
                    outcome("estop-requested", False, self.estop_status["summary"])
                    threading.Thread(
                        target=self._run_estop_worker,
                        args=(seq, requested_at),
                        daemon=True,
                    ).start()
                return
            event = self.observer.feed(
                stamp_ns,
                switches,
                levels,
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
                # 佩戴方式由采集状态页选择，见 preview.set_headless。
                args.append("--headless" if (RUN / "headless").exists() else "--usb")
            self.jobs[action] = subprocess.Popen(args)

    def state(self):
        now = time.monotonic()
        pubs, subs, services = self.master.getSystemState()
        pubs, subs, services = dict(pubs), dict(subs), dict(services)
        nodes = {n for names in pubs.values() for n in names}
        joy = set(subs.get("/joy", []))
        raw = set(subs.get("/h12pro_channel", []))
        factory, approved = factory_route(self.config, pubs, subs, services)
        with self.lock:
            self.factory_snapshot = (now, factory, approved)
            estop_exists = (RUN / "estop").exists()
            if estop_exists:
                estop_status = dict(self.estop_status)
            else:
                estop_status = idle_estop_status()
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
            headless_state=self.headless[1] if now - self.headless[0] < 1 else "",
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
            estop=estop_exists,
            estop_status=estop_status,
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
                if (
                    state["estop"]
                    and state["mpc"]
                    and self.config.get("enable_actions")
                ):
                    self.publish_zero_vel()
                    if state["factory"] != "stance":
                        self.request_stance()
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
