#!/usr/bin/python3
"""右 B 独立长触切换头部跟随；--observe 只读取按键。"""
import json
import math
import sys
import time


class Touch:
    def __init__(self):
        self.ready = False
        self.start = None
        self.last = None

    def update(self, msg, now):
        if self.last is None or now - self.last > 0.25:
            self.ready = False
            self.start = None
        self.last = now
        neutral = all(abs(getattr(msg, side + "_" + key)) < 0.1
                      for side in ("left", "right") for key in ("x", "y", "grip", "trigger"))
        neutral &= not any(getattr(msg, side + "_" + button + "_button_" + state)
                           for side in ("left", "right") for button in ("first", "second")
                           for state in ("pressed", "touched")
                           if (side, button, state) != ("right", "second", "touched"))
        if not neutral or not msg.right_second_button_touched:
            self.ready = neutral
            self.start = None
        elif self.ready:
            if self.start is None:
                self.start = now
            elif now - self.start >= 1.5:
                self.ready = False
                return True
        return False


def main():
    import rospy
    from kuavo_msgs.msg import JoySticks, sensorsData
    from kuavo_ros_interfaces.msg import robotHeadMotionData
    import tf

    observe = "--observe" in sys.argv
    rospy.init_node("quest_head_probe" if observe else "quest_head_gesture")
    touch = Touch()
    if observe:
        def probe(msg):
            if touch.update(msg, time.monotonic()):
                rospy.loginfo("识别到一次独立 B 长触")
            rospy.loginfo_throttle(0.5, "B 触摸=%s 按下=%s", msg.right_second_button_touched,
                                   msg.right_second_button_pressed)
        rospy.Subscriber("/quest_joystick_data", JoySticks, probe, queue_size=1)
        rospy.spin()
        return

    with open(rospy.get_param("~limits")) as stream:
        ranges = json.load(stream)["head_motion_range"]
    limits = [ranges[key] for key in ("yaw", "pitch")]
    listener = tf.TransformListener()
    output = rospy.Publisher("/robot_head_motion_data", robotHeadMotionData, queue_size=1)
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
        nonlocal following, target
        now = time.monotonic()
        previous = touch.last
        toggle = touch.update(msg, now)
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
                rospy.logwarn("头显姿态不可用，已锁定；请重新长触开启")
            else:
                step = 30 * max(0, min(now - previous, 0.05))
                target = tuple(cur + max(-step, min(step, max(lo, min(hi, v)) - cur))
                               for cur, v, (lo, hi) in zip(target, desired, limits))
        if target is not None:
            output.publish(robotHeadMotionData(joint_data=list(target)))

    rospy.Subscriber("/sensors_data_raw", sensorsData, sensors, queue_size=1)
    rospy.Subscriber("/quest_joystick_data", JoySticks, joystick, queue_size=1)
    rospy.spin()


if __name__ == "__main__":
    main()
