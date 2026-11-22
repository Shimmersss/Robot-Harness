#!/usr/bin/python3
"""站立采集右 B 独立长按切换头部跟随；--observe 只读取按键。"""
import json
import math
import sys
import time


class Button:
    def __init__(self):
        self.last = None
        self.released = False
        self.start = None
        self.modifiers = ()

    def update(self, msg, now):
        """返回 (发给现有节点的 B 按下状态, 切换头部)。一轮按压只选一次用途。"""
        if self.last is None or now - self.last > 0.25:
            self.released = False
            self.start = None
            self.modifiers = ()
        self.last = now
        if not msg.right_second_button_pressed:
            self.released = True
            self.start = None
            self.modifiers = ()
            return False, False

        modifiers = tuple(k for k in ("left_first_button_pressed", "left_second_button_pressed")
                          if getattr(msg, k))
        # 手柄跟随时扳机控制手指、握把握持手柄，二者不参与判断；原厂 B 组合只涉及 X、Y。
        neutral = not modifiers and not msg.right_first_button_pressed and all(
            abs(getattr(msg, side + "_" + key)) < 0.1
            for side in ("left", "right") for key in ("x", "y"))
        if self.released:
            self.released = False
            self.modifiers = modifiers
            self.start = now if neutral else None
        if self.modifiers and self.modifiers != modifiers:
            self.modifiers = ()
        if not neutral:
            self.start = None
        if self.start is not None and now - self.start >= 1.5:
            self.start = None
            return False, True
        return bool(self.modifiers), False


class TakeoverGate:
    """X+A：底层已在模式 2 且项目层在启动等待、等待或锁定时，原厂会翻到模式 1 使手臂复位。
    此时这次 A 不转给原厂，改为请求手柄直接接管；整次按压只决定一次。"""

    def __init__(self):
        self.last_a = False
        self.suppress = False

    def update(self, x, a, takeover_ready):
        """返回 (转发的 A 按下状态, 是否请求接管)。"""
        rising = a and not self.last_a
        self.last_a = a
        if not a:
            self.suppress = False
            return False, False
        if rising and x and takeover_ready:
            self.suppress = True
            return False, True
        return not self.suppress, False


def make_joystick_filter():
    import rospy
    import tf
    from kuavo_msgs.msg import JoySticks, sensorsData
    from kuavo_ros_interfaces.msg import robotHeadMotionData
    from std_msgs.msg import Empty, Float64MultiArray, String

    gate = TakeoverGate()
    capture_state = [None, float("-inf")]
    arm_mode = [None, float("-inf")]

    def on_capture(msg):
        capture_state[:] = msg.data, time.monotonic()

    def on_arm_mode(msg):
        arm_mode[:] = (tuple(msg.data) if len(msg.data) == 2 else None), time.monotonic()

    def takeover_ready(now):
        # 与原厂状态机相同，按反馈第二项判断当前手臂模式。
        return (capture_state[0] in ("starting", "waiting", "hold") and now - capture_state[1] <= .5
                and arm_mode[0] is not None and int(arm_mode[0][1]) == 2 and now - arm_mode[1] <= .5)

    rospy.Subscriber("/kuavo_vla/arm_capture_mode", String, on_capture, queue_size=1)
    rospy.Subscriber("/humanoid/mpc/arm_control_mode", Float64MultiArray, on_arm_mode, queue_size=1)
    takeover = rospy.Publisher("/kuavo_vla/controller_takeover", Empty, queue_size=1)

    from capture_link import CaptureLink
    link = CaptureLink()
    resume = rospy.Publisher('/kuavo_vla/operator_resume', Empty, queue_size=1)
    xa_ready = False
    button = Button()
    with open(rospy.get_param("~limits")) as stream:
        ranges = json.load(stream)["head_motion_range"]
    limits = [ranges[key] for key in ("yaw", "pitch")]
    listener = tf.TransformListener()
    output = rospy.Publisher("/robot_head_motion_data", robotHeadMotionData, queue_size=1)
    relay = rospy.Publisher("/quest_joystick_data", JoySticks, queue_size=10)
    feedback = None
    following = False
    target = None

    def sensors(msg):
        nonlocal feedback
        joints = msg.joint_data.joint_q
        if len(joints) == 28:
            feedback = (time.monotonic(), tuple(map(math.degrees, joints[26:28])))
        else:
            feedback = None

    def joystick(msg):
        nonlocal following, target, xa_ready
        now = time.monotonic()
        previous = button.last
        if link.unavailable():
            following, target, xa_ready = False, None, False
            button.last = None
            return
        if previous is None or now - previous > .25:
            xa_ready = False
        if not msg.left_first_button_pressed and not msg.right_first_button_pressed:
            xa_ready = True
        if link.enabled and msg.left_first_button_pressed and msg.right_first_button_pressed:
            if xa_ready:
                resume.publish(Empty())
                xa_ready = False
            elif previous is None or now - previous > .25:
                return
        forward, toggle = button.update(msg, now)
        msg.right_second_button_pressed = forward
        a_forward, request = gate.update(msg.left_first_button_pressed, msg.right_first_button_pressed,
                                         takeover_ready(now))
        msg.right_first_button_pressed = a_forward
        if request:
            takeover.publish(Empty())
            rospy.loginfo("X+A：底层已在模式 2，请求手柄直接接管双臂")
        relay.publish(msg)
        sample = feedback
        if (previous is None or now - previous > 0.25 or sample is None or now - sample[0] > 0.25
                or not all(lo <= v <= hi for v, (lo, hi) in zip(sample[1], limits))):
            following, target = False, None
            return
        if toggle:
            following = not following
            target = sample[1]
            rospy.loginfo("头部跟随已开启" if following else "已锁住当前头部角度")
        if following:
            try:
                stamp = listener.getLatestCommonTime("Chest", "Head")
                if not 0 <= (rospy.Time.now() - stamp).to_sec() <= 0.25:
                    raise ValueError("头显姿态过期")
                _, quat = listener.lookupTransform("Chest", "Head", stamp)
                pitch, yaw, _ = tf.transformations.euler_from_quaternion(quat)
                desired = [math.degrees(yaw), math.degrees(pitch)]
                if not all(map(math.isfinite, desired)):
                    raise ValueError("头显姿态无效")
            except (tf.Exception, ValueError):
                following, target = False, sample[1]
                rospy.logwarn("头显姿态不可用，已锁定；请重新长按开启")
            else:
                step = 30 * max(0, min(now - previous, 0.05))
                target = tuple(cur + max(-step, min(step, max(lo, min(hi, v)) - cur))
                               for cur, v, (lo, hi) in zip(target, desired, limits))
        if target is not None:
            output.publish(robotHeadMotionData(joint_data=list(target)))

    rospy.Subscriber("/sensors_data_raw", sensorsData, sensors, queue_size=1)
    return joystick


def main():
    import rospy
    from kuavo_msgs.msg import JoySticks
    if "--observe" in sys.argv:
        rospy.init_node("quest_head_probe")
        button = Button()
        def probe(msg):
            forward, toggle = button.update(msg, time.monotonic())
            if toggle:
                rospy.loginfo("识别到一次独立 B 长按")
            rospy.loginfo_throttle(0.5, "B 预计透传=%s 按下=%s", forward,
                                   msg.right_second_button_pressed)
        rospy.Subscriber("/quest_joystick_data", JoySticks, probe, queue_size=1)
        rospy.spin()
        return

    import rospkg
    import hashlib
    from pathlib import Path
    src = Path(rospkg.RosPack().get_path("noitom_hi5_hand_udp_python")) / "scripts/monitor_quest3.py"
    if len(sys.argv) < 2 or Path(sys.argv[1]).name != src.name:
        raise RuntimeError("仅支持作为 Quest 接收器的启动前缀")
    source = src.read_bytes()
    if hashlib.sha256(source).hexdigest() != "1bb4955aa82bd928002eeb076723fc0ed38279e92e384146930c69a1ac11ad68":
        raise RuntimeError("Quest 接收器版本变化，请重新核对手柄发布路径")
    code = source.decode().replace(
        "self.joysticks_pub = rospy.Publisher('quest_joystick_data', JoySticks, queue_size=2)",
        "self.filter_joystick = make_joystick_filter()",
    ).replace("self.joysticks_pub.publish(joysticks_msg)", "self.filter_joystick(joysticks_msg)")
    sys.argv = [str(src), *sys.argv[2:]]
    sys.path.insert(0, str(src.parent))
    exec(compile(code, str(src), "exec"), {"__name__": "__main__", "__file__": str(src),
                                          "make_joystick_filter": make_joystick_filter})


if __name__ == "__main__":
    main()
