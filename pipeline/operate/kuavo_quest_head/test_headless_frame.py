"""不戴头显模式的离线测试。不需要 ROS、头显和机器人。

python3 -m unittest pipeline/operate/kuavo_quest_head/test_headless_frame.py
"""
import copy
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import headless_frame as hf  # noqa: E402

NS = types.SimpleNamespace
FORWARD = [(0.33, 0.18, -0.29), (0.33, -0.18, -0.29)]


def make_event(palms, x=False, a=False, trigger=0.0, yaw=0.0, origin=(0.0, 0.0, 1.3), bare=False):
    """palms 为操作者胸口坐标系下的双手。身体骨骼故意填入与操作者无关的值。"""
    poses = [NS(position=NS(x=9.0, y=-7.0, z=5.0), quaternion=NS(x=0.0, y=1.0, z=0.0, w=0.0))
             for _ in range(hf.BONES)]
    for index, palm in zip((hf.LEFT_PALM, hf.RIGHT_PALM), palms):
        world = tuple(i + j for i, j in zip(hf.rotate_z(palm, yaw), origin))
        hf.set_position(poses[index].position, world)
        hf.set_quaternion(poses[index].quaternion, hf.yaw_times(yaw, (0.0, 0.0, 0.0, 1.0)))
    stick = dict(x=0.0, y=0.0, trigger=trigger, grip=0.0, secondButtonPressed=False)
    return NS(poses=poses, IsHandTracking=bare, IsDataHighConfidence=True,
              left_joystick=NS(firstButtonPressed=x, **stick), right_joystick=NS(firstButtonPressed=a, **stick))


def vendor_relative(event, index):
    """原厂 compute_hand_pose 的换算：减去胸口位置，再去掉胸口偏航。"""
    chest = event.poses[hf.CHEST]
    qx, qy, qz, qw = hf.quat_to_ros(chest.quaternion)
    # 胸口局部 z 轴在世界中的水平朝向；CHEST_QUAT 对应 +x。
    fx, fy = 2 * (qx * qz + qw * qy), 2 * (qy * qz - qw * qx)
    offset = hf.sub(hf.to_ros(event.poses[index].position), hf.to_ros(chest.position))
    return hf.rotate_z(offset, -math.atan2(fy, fx))


class Session:
    """按 70 Hz 送帧。"""

    def __init__(self):
        self.frame = hf.OperatorFrame()
        self.now = 100.0

    def send(self, seconds=1 / 70, palms=FORWARD, following=None, starting=None, **kw):
        out = []
        for _ in range(max(1, round(seconds * 70))):
            self.now += 1 / 70
            event = make_event(palms, **kw)
            ready = self.frame.update(event, self.now, following, starting)
            out.append((ready, event.right_joystick.firstButtonPressed, event, self.frame.message))
        return out

    def calibrate(self, **kw):
        self.send(following=False, **kw)
        out = self.send(1.0, x=True, a=True, following=False, **kw)
        self.send(following=True, **kw)
        return out


class FrameTest(unittest.TestCase):
    def test_direction_is_independent_of_headset(self):
        reach = [(0.50, 0.25, -0.10), (0.20, -0.10, 0.05)]
        for degrees in (0, 90, 180, -135):
            for origin in ((0.0, 0.0, 1.3), (-1.2, 0.8, 0.1)):
                where = dict(yaw=math.radians(degrees), origin=origin)
                session = Session()
                session.calibrate(**where)
                for step in range(1, 11):
                    palms = [tuple(p + (q - p) * step / 10 for p, q in zip(*pair)) for pair in zip(FORWARD, reach)]
                    ready, _, event, _ = session.send(palms=palms, following=True, **where)[0]
                self.assertTrue(ready)
                for index, palm in zip((hf.LEFT_PALM, hf.RIGHT_PALM), reach):
                    for got, want in zip(vendor_relative(event, index), palm):
                        self.assertAlmostEqual(got, want, places=6)
                    # 手的朝向同样换算到操作者正前方。
                    self.assertAlmostEqual(abs(hf.quat_to_ros(event.poses[index].quaternion)[3]), 1, places=6)

    def test_synthetic_elbow(self):
        for side in (1, -1):
            shoulder = (0.0, side * hf.SHOULDER_HALF, 0.0)
            elbow = hf.solve_elbow(shoulder, (0.33, side * 0.18, -0.29), side)
            self.assertAlmostEqual(hf.norm(hf.sub(elbow, shoulder)), hf.UPPER_ARM, places=6)
            self.assertLess(elbow[2], -0.2)
            for palm in [(x / 10, side * y / 10, z / 10) for x in range(0, 7) for y in range(-1, 6)
                         for z in range(-6, 5)] + [shoulder]:
                elbow = hf.solve_elbow(shoulder, palm, side)
                self.assertTrue(all(map(math.isfinite, elbow)))
                self.assertAlmostEqual(hf.norm(hf.sub(elbow, shoulder)), hf.UPPER_ARM, places=6)

    def test_nothing_reaches_ik_before_calibration(self):
        session = Session()
        for ready, a, event, _ in session.send(1.0, trigger=1.0, starting=True):
            self.assertFalse(ready)
            self.assertEqual(len(event.poses), 0)
            self.assertEqual((event.left_joystick.trigger, event.right_joystick.trigger), (0.0, 0.0))
        self.assertTrue(session.frame.relay)
        session.send(trigger=1.0)
        self.assertFalse(session.frame.relay)       # IK 状态未知时不转发
        event = session.send(trigger=0.7, starting=False)[0][2]
        self.assertEqual(event.left_joystick.trigger, 0.7)  # IK 已启动，接收器重启后不能松手

    def test_a_is_released_after_new_poses(self):
        out = Session().calibrate(starting=True)
        first_pose = next(i for i, item in enumerate(out) if item[0])
        first_a = next(i for i, item in enumerate(out) if item[1])
        self.assertGreaterEqual(first_pose, 34)
        self.assertGreaterEqual(first_a - first_pose, 16)

    def test_short_or_moving_press_is_rejected(self):
        session = Session()
        session.send(0.3, x=True, a=True)
        self.assertFalse(any(a for _, a, _, _ in session.send(x=False, a=True)))
        session.send()
        out = []
        for step in range(70):
            palms = [(x + step * 0.004, y, z) for x, y, z in FORWARD]
            out += session.send(palms=palms, x=True, a=True)
        self.assertFalse(any(ready or a for ready, a, _, _ in out))
        self.assertTrue(any(m and "移动" in m for *_, m in out))
        session.send()
        out = session.send(1.0, palms=[(0.3, 0.05, 0.0), (0.3, -0.05, 0.0)], x=True, a=True)
        self.assertFalse(any(ready or a for ready, a, _, _ in out))

    def test_a_alone_always_passes_but_not_as_combo(self):
        session = Session()
        self.assertTrue(session.send(a=True)[0][1])
        self.assertFalse(session.send(x=True, a=True)[0][1])

    def test_exit_while_following_does_not_recalibrate(self):
        session = Session()
        session.calibrate()
        before = session.frame.frame
        moved = [(x + 0.1, y, z + 0.1) for x, y, z in FORWARD]
        session.send(palms=moved, following=True)
        self.assertTrue(session.send(palms=moved, x=True, a=True, following=True)[0][1])
        self.assertEqual(session.frame.frame, before)

    def test_recalibrates_after_lock(self):
        session = Session()
        session.calibrate()
        session.send(following=False)
        session.send(1.0, x=True, a=True, following=False, yaw=0.2)
        self.assertAlmostEqual(session.frame.frame[1], 0.2, places=6)

    def test_jump_and_gap_stop_output(self):
        for disturb in ("jump", "gap", "bare"):
            session = Session()
            session.calibrate()
            if disturb == "jump":
                ready = session.send(palms=[(x, y, z + 0.5) for x, y, z in FORWARD], following=True)[0][0]
            elif disturb == "gap":
                session.now += 1.5
                ready = session.send(following=True)[0][0]
            else:
                ready = session.send(bare=True, following=True)[0][0]
            self.assertFalse(ready, disturb)
            if disturb != "bare":
                self.assertFalse(session.send(following=True)[0][0], disturb)

    def test_untracked_controller_is_not_used(self):
        session = Session()
        session.calibrate()
        event = make_event(FORWARD)
        event.poses[hf.LEFT_PALM].position = NS(x=0.0, y=0.0, z=0.0)
        self.assertFalse(session.frame.update(event, session.now + .01, True, False))


class ReceiverTest(unittest.TestCase):
    """用替身 ROS 模块运行真实的 make_joystick_filter。"""

    def build(self, headless):
        clock, published, subscribers = [100.0], {}, {}

        class Publisher:
            def __init__(self, topic, *_args, **_kw):
                self.out = published.setdefault(topic, [])

            def publish(self, msg):
                self.out.append(copy.deepcopy(msg))

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as limits:
            limits.write('{"head_motion_range": {"yaw": [-80, 80], "pitch": [-25, 25]}}')
        self.addCleanup(os.unlink, limits.name)
        values = {"~limits": limits.name, "/kuavo_vla/headless": headless}
        quiet = lambda *_a, **_k: None  # noqa: E731
        rospy = NS(Publisher=Publisher, get_param=lambda k, d=None: values.get(k, d),
                   Subscriber=lambda topic, _t, cb, **_k: subscribers.setdefault(topic, cb),
                   loginfo=quiet, logwarn=quiet)
        message = lambda data=None, **kw: NS(data=data, **kw)  # noqa: E731
        modules = {
            "rospy": rospy, "tf": NS(TransformListener=lambda: None),
            "kuavo_msgs": NS(), "kuavo_msgs.msg": NS(JoySticks=NS, sensorsData=NS),
            "kuavo_ros_interfaces": NS(), "kuavo_ros_interfaces.msg": NS(robotHeadMotionData=message),
            "std_msgs": NS(), "std_msgs.msg": NS(Empty=message, Float64MultiArray=NS, String=message),
            "capture_link": NS(CaptureLink=lambda: NS(enabled=False, unavailable=lambda: False)),
        }
        import head_gesture
        patches = [mock.patch.dict(sys.modules, modules),
                   mock.patch.object(head_gesture.time, "monotonic", lambda: clock[0])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        joystick, operator_frame = head_gesture.make_joystick_filter()

        def step(state, modes, seconds=1 / 70, **kw):
            ready = []
            for _ in range(max(1, round(seconds * 70))):
                clock[0] += 1 / 70
                if state:
                    subscribers["/kuavo_vla/arm_capture_mode"](NS(data=state))
                    subscribers["/humanoid/mpc/arm_control_mode"](NS(data=modes))
                event = make_event(FORWARD, **kw)
                ready.append(operator_frame(event))
                left, right = event.left_joystick, event.right_joystick
                joystick(NS(left_first_button_pressed=left.firstButtonPressed,
                            left_second_button_pressed=False, left_x=0, left_y=0, right_x=0, right_y=0,
                            left_trigger=left.trigger, right_trigger=right.trigger,
                            right_first_button_pressed=right.firstButtonPressed,
                            right_second_button_pressed=False))
            return ready

        return step, published

    def test_headless_first_takeover(self):
        step, published = self.build(True)
        relay = published["/quest_joystick_data"]
        step(None, None)
        self.assertEqual(relay, [])
        self.assertFalse(any(step("starting", (1, 1), 0.5, trigger=1.0)))
        self.assertEqual(max(m.left_trigger for m in relay), 0.0)
        ready = step("starting", (1, 1), 1.0, x=True, a=True)
        self.assertTrue(ready[-1])
        self.assertTrue(relay[-1].right_first_button_pressed)
        self.assertEqual(published["/kuavo_vla/controller_takeover"], [])
        self.assertTrue(published["/kuavo_vla/headless_state"][-1].data.startswith("已校准"))

    def test_leftover_mode_2_uses_direct_takeover(self):
        step, published = self.build(True)
        step("starting", (2, 2), 0.2)
        step("starting", (2, 2), 1.0, x=True, a=True)
        self.assertEqual(len(published["/kuavo_vla/controller_takeover"]), 1)
        self.assertFalse(any(m.right_first_button_pressed for m in published["/quest_joystick_data"]))

    def test_worn_mode_is_unchanged(self):
        step, published = self.build(False)
        self.assertTrue(all(step("controller", (1, 1), trigger=0.6)))
        self.assertTrue(all(step("controller", (1, 1), x=True, a=True)))
        relay = published["/quest_joystick_data"]
        self.assertEqual(relay[0].left_trigger, 0.6)
        self.assertTrue(relay[-1].right_first_button_pressed)
        self.assertNotIn("/kuavo_vla/headless_state", published)


class AwakeTest(unittest.TestCase):
    """用替身 adb 运行 USB 会话脚本中与保持唤醒有关的分支。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.runtime = self.home / "kuavo_vla/quest_video"
        tools = self.runtime / "platform-tools/usr/bin"
        tools.mkdir(parents=True)
        self.trace = self.home / "trace"
        self.trace.touch()
        adb = tools / "adb"
        adb.write_text('#!/bin/bash\necho "$*" >> "$TRACE"\ncase "$*" in\n'
                       '  *get-state) echo "$STATE" ;;\n'
                       '  *"dumpsys power") echo "mWakefulness=$WAKE"; seq 40000 ;;\nesac\n')
        adb.chmod(0o755)

    def run_script(self, *args, state="device", wake="Awake", timeout=10):
        env = dict(os.environ, HOME=str(self.home), TRACE=str(self.trace), STATE=state, WAKE=wake,
                   KUAVO_AWAKE_INTERVAL="0.1")
        try:
            result = subprocess.run(["bash", str(HERE.parent / "quest_usb_video/session.sh"), *args],
                                    env=env, capture_output=True, text=True, timeout=timeout)
            return result.returncode, result.stderr, self.trace.read_text()
        except subprocess.TimeoutExpired:
            return None, "", self.trace.read_text()

    def test_stop_restores_sensor(self):
        (self.runtime / "headless.on").touch()
        code, _, trace = self.run_script("stop")
        self.assertEqual(code, 0)
        self.assertIn("automation_disable", trace)
        self.assertFalse((self.runtime / "headless.on").exists())

    def test_stop_without_usb_keeps_reminder(self):
        (self.runtime / "headless.on").touch()
        code, stderr, trace = self.run_script("stop", state="")
        self.assertEqual(code, 0)
        self.assertNotIn("automation_disable", trace)
        self.assertIn("尚未恢复", stderr)
        self.assertTrue((self.runtime / "headless.on").exists())

    def test_worn_session_does_not_touch_sensor(self):
        self.assertNotIn("vrpowermanager", self.run_script("stop")[2])

    def test_keep_awake_only_acts_when_asleep(self):
        self.assertNotIn("prox_close", self.run_script("_keep-awake", timeout=1)[2])
        self.assertIn("prox_close", self.run_script("_keep-awake", wake="Asleep", timeout=1)[2])


if __name__ == "__main__":
    unittest.main()
