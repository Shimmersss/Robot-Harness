"""站立采集中控制双臂的裸手手势。输入反馈为弧度，输出为角度。"""
import math
import threading
import time

from sensor_msgs.msg import JointState
import rospy


class ArmCapture:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.RLock()
        self.mode = "controller"
        self.pose_at = self.feedback_at = float("-inf")
        self.feedback = self.held = self.blend = None
        self.gesture = None
        self.since = self.sent_at = 0.0

    def joints(self, q):
        with self.lock:
            self.feedback = (tuple(map(math.degrees, q[12:26]))
                             if len(q) == 28 and all(map(math.isfinite, q[12:26])) else None)
            self.feedback_at = self.clock()

    def snapshot(self, now):
        return self.feedback if now - self.feedback_at <= 0.25 else None

    def hold(self, now):
        self.mode = "hold"
        self.held = self.snapshot(now)
        self.blend = self.gesture = None

    def pose(self, bare, confident, left, right):
        with self.lock:
            now = self.clock()
            gap = now - self.pose_at > 0.25
            self.pose_at = now
            if not bare:
                if self.mode == "follow":
                    self.hold(now)
                elif self.mode == "waiting":
                    self.mode = "controller"
                self.gesture = None
                return
            if self.mode == "controller":
                self.mode = "waiting"
            if self.mode == "follow" and (gap or not confident):
                self.hold(now)
            valid = confident and all(hand is not None and len(hand) == 6 and all(map(math.isfinite, hand))
                                      for hand in (left, right))
            action = None
            if valid:
                if all(h[2] > 1 and h[3] < .5 and h[4] < .5 for h in (left, right)):
                    action = "follow"
                elif all(h[2] < .5 and h[3] > 1 and h[4] > 1 for h in (left, right)):
                    action = "hold"
            if gap or self.gesture != action:
                self.gesture, self.since = action, now
            if not action or action == self.mode or now - self.since < 1:
                return
            if action == "hold":
                if self.mode == "waiting":
                    return
                self.hold(now)
                rospy.loginfo("停止手势：锁住双臂反馈角")
            elif self.snapshot(now) is not None:
                self.mode = "follow"
                self.blend, self.sent_at = self.feedback, now
                self.held = None
                rospy.loginfo("双手 OK：开始跟随")

    def tick(self, node):
        """每个 IK 周期检查锁定，即使没有可解的新腕部目标也保持。"""
        with self.lock:
            now = self.clock()
            if self.mode == "follow" and (now - self.pose_at > .25 or self.snapshot(now) is None):
                self.hold(now)
            if self.mode == "waiting":
                return True
            if self.mode != "hold":
                return False
            if self.held is None:
                self.held = self.snapshot(now)
            if self.held is not None and node.hold_arm_timer is None and not node.collision_check_control:
                msg = JointState()
                msg.header.stamp = rospy.Time.now()
                msg.name = ["arm_joint_" + str(i) for i in range(1, 15)]
                msg.position = self.held
                node.pub.publish(msg)
            return True

    def publish(self, node, msg):
        with self.lock:
            if self.mode in ("waiting", "hold"):
                return
            if self.mode == "follow" and self.blend is not None:
                dest = tuple(msg.position)
                if len(dest) != 14 or not all(map(math.isfinite, dest)):
                    return
                now = self.clock()
                step = 30 * min(.05, max(0, now - self.sent_at))
                self.sent_at = now
                delta = [v - old for old, v in zip(self.blend, dest)]
                largest = max(map(abs, delta))
                if largest > step:
                    msg.position = tuple(old + d * step / largest for old, d in zip(self.blend, delta))
                    self.blend = msg.position
                else:
                    self.blend = None
            node.pub.publish(msg)
