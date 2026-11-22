"""站立采集中控制双臂的裸手手势。输入反馈为弧度，输出为角度。"""
import math
import threading
import time
import xml.etree.ElementTree as ET

from sensor_msgs.msg import JointState
import rospy
from capture_link import CaptureLink

# 与 head_gesture.py 的手柄过滤共用：发布项目层状态，接收 X+A 接管请求。
STATE_TOPIC = "/kuavo_vla/arm_capture_mode"
TAKEOVER_TOPIC = "/kuavo_vla/controller_takeover"


def arm_limits(model_file):
    joints = {joint.get("name"): joint for joint in ET.parse(model_file).findall("joint")}
    bounds = []
    for side in ("l", "r"):
        for i in range(1, 8):
            limit = joints[f"zarm_{side}{i}_joint"].find("limit")
            lo, hi = (math.degrees(float(limit.attrib[k])) for k in ("lower", "upper"))
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                raise ValueError("无效的双臂关节限位")
            bounds.append((lo, hi))
    return tuple(bounds)


class ArmCapture:
    def __init__(self, bounds, clock=time.monotonic):
        self.bounds = bounds
        self.input_origin = self.output_origin = self.previous_input = None
        self.clock = clock
        self.lock = threading.RLock()
        self.mode = "controller"
        self.align_since = None
        self.mpc_modes = ()
        self.mode_at = self.echo_at = float("-inf")
        self.echo = None
        self.switch_id = 0
        self.worker = None
        self.confirmed_at = None
        self.require_release = True
        self.controller_pose = False
        self.pose_at = self.feedback_at = float("-inf")
        self.feedback = self.held = self.blend = None
        self.gesture = None
        self.since = self.sent_at = 0.0
        self.state_pub = None
        self.state_sent_at = float("-inf")
        self.start_requested = False
        self.capture_link = CaptureLink()
        self.link_interrupted = False
        self.fault_pub = None

    def link_ros(self):
        from std_msgs.msg import Empty, String
        self.state_pub = rospy.Publisher(STATE_TOPIC, String, queue_size=1)
        from std_srvs.srv import Trigger, TriggerResponse
        def hold_status(_request):
            ok, detail = self.hold_feedback()
            return TriggerResponse(ok, detail)
        if self.capture_link.enabled:
            self.hold_service = rospy.Service('~capture_hold_status', Trigger, hold_status)
        self.fault_pub = rospy.Publisher('/kuavo_vla/capture_fault', String, queue_size=1, latch=True)
        rospy.Subscriber('/kuavo_vla/operator_resume', Empty, self.operator_resume, queue_size=1)
        rospy.Subscriber(TAKEOVER_TOPIC, Empty, lambda _msg: self.controller_takeover(), queue_size=1)

    def share_state(self, starting=False):
        """约 10 Hz 告诉手柄过滤当前模式；IK 停止调用时消息过期，过滤保持原厂行为。
        starting 表示原厂 IK 仍在等待启动确认。"""
        from std_msgs.msg import String
        if self.state_pub is None:
            self.link_ros()
        wall = time.monotonic()
        if wall - self.state_sent_at >= .1:
            self.state_sent_at = wall
            with self.lock:
                mode = "starting" if starting else self.mode
            self.state_pub.publish(String(mode))

    def hold_feedback(self):
        with self.lock:
            now = self.clock()
            actual = self.snapshot(now)
            if actual is None or now - self.mode_at > .25:
                return False, '双臂反馈或底层模式过期'
            if self.mpc_modes == (1, 1):
                return True, '已确认双臂均不在外部跟随模式'
            if (self.mode != 'hold' or self.held is None or self.echo is None
                    or self.mpc_modes != (2, 2) or now - self.echo_at > .25):
                return False, '未确认锁定模式或桥接目标'
            error = max(max(abs(a-h), abs(e-h)) for a,e,h in zip(actual,self.echo,self.held))
            return error <= 2, '实测关节和桥接目标相对锁定角的最大误差 %.2f°' % error

    def operator_resume(self, _msg=None):
        with self.lock:
            if not self.capture_link.unavailable() and self.snapshot(self.clock()) is not None:
                self.link_interrupted = False

    def controller_takeover(self):
        """底层已在模式 2 时，X+A 不经原厂翻转，直接按原接管条件交给手柄。"""
        self.operator_resume()
        self.controller_request(2)
        with self.lock:
            taken = self.mode == "controller"
        if not taken:
            rospy.logwarn("X+A 接管未执行：需要手柄姿态和双臂反馈都在更新，请拿稳手柄后重按")

    def joints(self, q):
        with self.lock:
            self.feedback = (tuple(map(math.degrees, q[12:26]))
                             if len(q) == 28 and all(map(math.isfinite, q[12:26])) else None)
            self.feedback_at = self.clock()

    def snapshot(self, now):
        return self.feedback if now - self.feedback_at <= 0.25 else None

    def observe_echo(self, msg):
        with self.lock:
            states = msg.stateTrajectory
            values = states[-1].value if states else ()
            from_bridge = msg._connection_header.get("callerid") == "/humanoid_VR_hand_control"
            self.echo = (tuple(map(math.degrees, values)) if from_bridge and len(values) == 14
                         and all(map(math.isfinite, values)) else None)
            self.echo_at = self.clock()

    def observe_mode(self, modes):
        with self.lock:
            self.mpc_modes = tuple(modes)
            self.mode_at = self.clock()
            if self.mode == "follow" and self.mpc_modes != (2, 2):
                self.hold(self.mode_at)
                rospy.logwarn("底层退出外部控制，已暂停跟随")

    def hold(self, now):
        self.input_origin = self.output_origin = self.previous_input = None
        self.switch_id += 1
        self.confirmed_at = None
        self.require_release = True
        self.mode = "hold"
        self.held = self.snapshot(now)
        self.align_since = None
        self.blend = self.gesture = None

    def pose(self, bare, confident, left, right):
        with self.lock:
            now = self.clock()
            gap = now - self.pose_at > 0.25
            if gap and self.controller_pose and self.mode == "controller":
                self.hold(now)
            self.pose_at = now
            self.controller_pose = not bare
            if not bare:
                if self.mode in ("align", "switch", "follow"):
                    self.hold(now)
                    rospy.logwarn("追踪来源切换为手柄，裸手跟随已暂停")
                self.gesture = None
                return
            if self.mode == "controller":
                self.mode = "waiting"
            if self.mode in ("align", "switch", "follow") and (gap or not confident):
                self.hold(now)
                rospy.logwarn("裸手骨骼断流或置信度下降，已暂停")
            valid = confident and all(hand is not None and len(hand) == 6 and all(map(math.isfinite, hand))
                                      for hand in (left, right))
            action = None
            if valid:
                if all(h[2] > 1 and h[3] < .5 and h[4] < .5 for h in (left, right)):
                    action = "follow"
                elif all(h[2] < .5 and h[3] > 1 and h[4] > 1 for h in (left, right)):
                    action = "hold"
            if self.capture_link.unavailable():
                self.require_release = True
                return
            if valid and action != "follow":
                self.require_release = False
                self.link_interrupted = False
            if gap or self.gesture != action:
                self.gesture, self.since = action, now
            if not action or action == self.mode or now - self.since < 1:
                return
            if action == "hold":
                if self.mode == "waiting":
                    return
                self.hold(now)
                rospy.loginfo("停止手势：锁住双臂反馈角")
            elif (self.mode in ("waiting", "hold") and not self.require_release
                  and self.snapshot(now) is not None and not (self.worker and self.worker.is_alive())):
                self.input_origin = self.output_origin = self.previous_input = None
                self.mode = "align"
                self.held = self.feedback
                self.align_since = self.confirmed_at = None
                self.sent_at = now
                rospy.loginfo("已识别 OK，正在对齐双臂当前反馈角")

    def request_external(self, generation):
        from kuavo_msgs.srv import changeArmCtrlMode
        try:
            # VR 服务会回调 IK，再转发给 MPC；不能占用解算线程或状态锁。
            with self.lock:
                if self.mode != "switch" or generation != self.switch_id:
                    return
            result = rospy.ServiceProxy("/change_arm_ctrl_mode", changeArmCtrlMode)(2)
            query = rospy.ServiceProxy("/humanoid_get_arm_ctrl_mode", changeArmCtrlMode)
            accepted = False
            deadline = time.monotonic() + 2
            while result.result and time.monotonic() < deadline and not rospy.is_shutdown():
                with self.lock:
                    if self.mode != "switch" or generation != self.switch_id:
                        return
                actual = query(0)
                if actual.result and actual.mode == 2:
                    accepted = True
                    break
                time.sleep(.05)
        except rospy.ServiceException as exc:
            rospy.logwarn("手臂接管服务失败：%s", exc)
            accepted = False
        with self.lock:
            if generation != self.switch_id or self.mode != "switch":
                return
            if accepted:
                self.confirmed_at = self.clock()
            else:
                self.hold(self.clock())
                rospy.logwarn("底层未确认模式 2，保持暂停，请松开 OK")

    def controller_request(self, mode):
        """只在原控制链明确进入外部控制且已收到手柄姿态时交还 IK。"""
        with self.lock:
            now = self.clock()
            if self.link_interrupted or self.capture_link.unavailable():
                return
            if mode == 2 and not self.start_requested:
                # X+A 请求手臂控制，等同原厂的启动确认。
                self.start_requested = True
                rospy.loginfo("X+A 已作为启动确认，原厂 IK 开始运行")
            if (mode == 2 and self.mode in ("waiting", "hold") and self.controller_pose
                    and now - self.pose_at <= .25 and self.snapshot(now) is not None):
                self.mode = "controller"
                self.held = self.gesture = None
                self.blend, self.sent_at = self.feedback, now
                rospy.loginfo("手柄已接管双臂")

    def tick(self, node):
        """每个 IK 周期检查锁定，即使没有可解的新腕部目标也保持。"""
        try:
            return self._tick(node)
        finally:
            self.share_state()

    def _tick(self, node):
        with self.lock:
            now = self.clock()
            if self.capture_link.unavailable() and self.mode != "hold":
                self.hold(now)
                self.link_interrupted = self.capture_link.enabled
            if ((self.mode in ("align", "switch", "follow") or self.mode == "controller" and self.controller_pose)
                    and (now - self.pose_at > .25 or self.snapshot(now) is None)):
                self.hold(now)
                self.link_interrupted = self.capture_link.enabled
            if self.mode in ("align", "switch", "follow") and (
                    node.collision_check_control or node.hold_arm_timer is not None
                    or (self.mode == "switch" and now - self.switch_at > 3)
                    or (self.mode == "follow" and now - self.mode_at > .25)):
                self.hold(now)
                rospy.logwarn("接管条件失效或确认超时，保持暂停")
            if self.mode == "waiting":
                return True
            aligning = self.mode in ("align", "switch")
            if aligning:
                self.held = self.feedback
            if self.mode != "hold" and not aligning:
                return False
            if self.capture_link.enabled and self.mode == "hold" and self.snapshot(now) is None:
                if self.fault_pub is not None and not getattr(self, 'fault_sent', False):
                    from std_msgs.msg import String
                    self.fault_pub.publish(String('feedback_stale'))
                    self.fault_sent = True
                return True
            if self.held is None:
                self.held = self.snapshot(now)
            if self.held is not None and node.hold_arm_timer is None and not node.collision_check_control:
                msg = JointState()
                msg.header.stamp = rospy.Time.now()
                msg.name = ["arm_joint_" + str(i) for i in range(1, 15)]
                msg.position = self.held
                node.pub.publish(msg)
            return not aligning

    def publish(self, node, msg, solved=None):
        with self.lock:
            if self.mode in ("waiting", "hold") or self.capture_link.unavailable():
                return
            now = self.clock()
            if self.mode in ("align", "switch", "follow") and (
                    self.snapshot(now) is None or now - self.pose_at > .25
                    or node.collision_check_control or node.hold_arm_timer is not None):
                self.hold(now)
                return
            dest = tuple(msg.position)
            if len(dest) != 14 or not all(map(math.isfinite, dest)):
                return
            if self.mode in ("align", "switch", "follow"):
                raw = tuple(map(math.degrees, solved)) if solved is not None else dest
                if len(raw) != 14 or not all(map(math.isfinite, raw)):
                    self.hold(now)
                    return
            if self.mode in ("align", "switch"):
                def max_error(angles):
                    if angles is None or len(angles) != 14 or not all(map(math.isfinite, angles)):
                        return float("inf")
                    return max(abs(a-b) for a,b in zip(angles, self.feedback))

                # 以手势确认后的稳定 IK 解作输入零点。输出零点始终取自实测角。
                if (self.input_origin is None or now-self.sent_at > .15 or
                        any(abs(a-b) > 2 for a,b in zip(raw, self.input_origin))):
                    self.input_origin = raw
                    self.align_since = None
                echo_error = max_error(self.echo)
                in_limits = all(lo <= q <= hi for q,(lo,hi) in zip(self.feedback,self.bounds))
                ready = (in_limits and echo_error <= 2 and now-self.echo_at <= .15
                         and now-self.mode_at <= .25 and self.mpc_modes in ((1, 1), (2, 2)))
                self.sent_at = now
                if not ready:
                    self.align_since = None
                    rospy.loginfo_throttle(2, "等待对齐：反馈在限位内=%s，桥接目标误差 %.1f°，"
                                           "目标距今 %.2f 秒，模式 %s（%.2f 秒前）",
                                           in_limits, echo_error, now-self.echo_at,
                                           self.mpc_modes, now-self.mode_at)
                    return
                if self.align_since is None:
                    self.align_since = now
                if now-self.align_since < .2:
                    return
                if self.mode == "align":
                    self.mode = "switch"
                    self.align_since = None
                    self.switch_at = now
                    self.worker = threading.Thread(target=self.request_external,
                                                   args=(self.switch_id,), daemon=True)
                    self.worker.start()
                    return
                if (self.confirmed_at is None or self.mode_at <= self.confirmed_at
                        or self.mpc_modes != (2, 2)):
                    return
                self.mode = "follow"
                self.output_origin = self.blend = self.feedback
                self.input_origin = self.previous_input = raw
                self.sent_at = now
                self.held = None
                rospy.loginfo("底层模式 2 已确认，双臂开始跟随")
            if self.mode == "follow":
                if any(abs(a-b) > 10 for a,b in zip(raw, self.previous_input)):
                    self.hold(now)
                    rospy.logwarn("IK 输入跳变，保持暂停，请重新做 OK")
                    return
                self.previous_input = raw
                dest = tuple(max(lo, min(hi, start + current - origin))
                             for (lo,hi),start,current,origin in
                             zip(self.bounds,self.output_origin,raw,self.input_origin))
                msg.position = dest
            if self.blend is not None:
                step = 30 * min(.05, max(0, now - self.sent_at))
                self.sent_at = now
                delta = [v - old for old, v in zip(self.blend, dest)]
                largest = max(map(abs, delta))
                if largest > step:
                    msg.position = tuple(old + d * step / largest for old, d in zip(self.blend, delta))
                    self.blend = msg.position
                else:
                    self.blend = dest if self.mode == "follow" else None
            node.pub.publish(msg)
