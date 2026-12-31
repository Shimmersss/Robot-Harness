"""下位机端的左臂分步执行器，源码由 `left_pinch_ssh.py` 经 SSH 送过去运行，不在机器人上留文件。

从标准输入逐行读命令，每条执行完回一行结果。两条命令之间持续以 20 Hz 保持当前目标。
出现故障后只保持原地，后续命令一律拒绝，不自动回拉。
输入断开时，正在执行的动作也在下一个控制周期停下，随后退出，手臂停在最后发出的目标上。
由 2026-12-30 真机抓取用过的执行器整理而来。
"""

import base64
import json
import math
import os
import queue
import sys
import threading
import time
import zlib

import rospy
from kuavo_msgs.msg import robotHandPosition, sensorsData
from kuavo_msgs.srv import changeArmCtrlMode
from sensor_msgs.msg import CameraInfo, CompressedImage, Image, JointState
from std_msgs.msg import Float64, Float64MultiArray

HZ = 20.0
START_LIMIT = [0.4, 0.35, 0.35, 0.65, 0.4, 0.35, 0.35]
IMAGES = ("head_jpg", "wrist_jpg", "wrist_depth")

latest, faults = {}, []
lost = threading.Event()  # 命令输入已断开


class Disconnected(Exception):
    pass


def say(kind, **values):
    print(kind + " " + json.dumps(values, ensure_ascii=False), flush=True)


def keep(key, convert=lambda m: m):
    def callback(message):
        latest[key] = (time.monotonic(), convert(message))
    return callback


def open_depth():
    # 原始深度图很大，一直订阅会挤掉同时录包的彩色图，用完要 unregister
    return rospy.Subscriber("/right_wrist_camera/depth/image_rect_raw", Image, keep("wrist_depth"),
                            queue_size=1, buff_size=2 ** 22)


def on_motor_errors(message):
    values = [float(v) for v in message.data]
    latest["errors"] = (time.monotonic(), values)
    if len(values) != 28 or any(not math.isfinite(v) or abs(v) > 0.5 for v in values):
        faults.append("电机故障码 %s" % [(i, v) for i, v in enumerate(values) if v])


def on_stance(message):
    latest["stance"] = (time.monotonic(), message.data)
    if message.data != 1.0:
        faults.append("站立状态变化")


def check():
    if faults:
        raise RuntimeError(faults[0])
    now = time.monotonic()
    for key in ("joints", "errors", "hand"):
        if key not in latest or now - latest[key][0] > 0.6:
            raise RuntimeError("反馈超时 " + key)


def arm():
    return [float(v) for v in latest["joints"][1][12:19]]


def fingers():  # /dexhand/state 的后六路是物理左手
    return [float(v) for v in latest["hand"][1][6:12]]


def widest(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


class Server:
    def __init__(self):
        joints = latest["joints"][1]
        self.start, self.right = arm(), [float(v) for v in joints[19:26]]
        if (any(abs(a) > b for a, b in zip(self.start, START_LIMIT))
                or any(abs(a) > b for a, b in zip(self.right, START_LIMIT)) or max(latest["hand"][1]) > 5):
            raise RuntimeError("起点不是双臂下垂、双手张开")
        self.arm_topic = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=5)
        self.hand_topic = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=5)
        rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", 5)
        self.mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
        self.goal, self.offset, self.grip = list(self.start), [0.0] * 7, [0.0] * 6
        self.live, self.due = False, time.monotonic()

    def tick(self, checked=True):
        if lost.is_set():  # 先于发布检查，断开后不再送出新目标
            raise Disconnected
        if checked:
            check()
        if self.live:
            message = JointState()
            message.header.stamp = rospy.Time.now()
            message.name = ["arm_joint_%d" % (i + 1) for i in range(14)]
            left = [a + b for a, b in zip(self.goal, self.offset)]
            message.position = [math.degrees(v) for v in left + self.right]
            self.arm_topic.publish(message)
            hand = robotHandPosition()
            hand.header.stamp = rospy.Time.now()
            hand.left_hand_position = [0] * 6
            hand.right_hand_position = [int(round(min(100, max(0, v)))) for v in self.grip]  # 物理左手
            self.hand_topic.publish(hand)
        self.due = max(self.due + 1 / HZ, time.monotonic())
        time.sleep(max(0, self.due - time.monotonic()))

    def begin(self, c):
        check()
        if "stance" not in latest or latest["stance"][1] != 1.0:
            raise RuntimeError("没有确认站立")
        self.live = True
        for _ in range(10):
            self.tick()
        if not self.mode(control_mode=2).result:
            raise RuntimeError("切换到手臂外部控制失败")
        return {}

    def arm(self, c):
        if not self.live:
            raise RuntimeError("还没有接管手臂")
        name, limit = c["name"], c["limit"]
        target = list(self.start) if c.get("q") is None else [float(v) for v in c["q"]]
        speed = float(c["speed"])
        if len(target) != 7 or not all(math.isfinite(v) for v in target) or not 0 < speed <= 0.16:
            raise RuntimeError("%s 目标或速度无效" % name)
        first, first_offset = list(self.goal), list(self.offset)
        # 大动作途中撤掉上一停点的补偿。小修正时保留，否则会先掉下去再补回来。
        last_offset = [0.0] * 7 if widest(first, target) > 0.05 else first_offset
        count = max(1, math.ceil(widest(first, target) / (speed / HZ)))
        worst = 0.0
        for i in range(1, count + 1):
            w = i / count
            self.goal = [a + (b - a) * w for a, b in zip(first, target)]
            self.offset = [a + (b - a) * w for a, b in zip(first_offset, last_offset)]
            self.tick()
            lag = [abs(a - b) for a, b in zip(arm(), self.goal)]
            worst = max(worst, max(lag))
            if any(a > b for a, b in zip(lag, limit)):
                raise RuntimeError("%s 跟踪误差超限 %s" % (name, [round(v, 3) for v in lag]))
        self.goal = target
        good, needed = 0, 6 if c.get("trim") else 1
        for _ in range(int(c["wait"] * HZ)):
            self.tick()
            gap = [b - a for a, b in zip(arm(), target)]
            if c.get("trim"):
                self.offset = [max(-0.09, min(0.09, a + 0.06 * b)) for a, b in zip(self.offset, gap)]
            good = good + 1 if max(abs(v) for v in gap) <= c["tol"] else 0
            if good >= needed:
                return dict(max_lag=round(worst, 3), end=[round(v, 4) for v in gap])
        raise RuntimeError("%s 未到位 %s" % (name, [round(v, 3) for v in gap]))

    def hand(self, c):
        target, first = [float(v) for v in c["levels"]], list(self.grip)
        if not self.live or len(target) != 6 or not all(0 <= v <= 100 for v in target):
            raise RuntimeError("手指指令无效")
        count = max(1, math.ceil(widest(first, target) / (c["rate"] / HZ)))
        for i in range(1, count + 1):
            self.grip = [a + (b - a) * i / count for a, b in zip(first, target)]
            self.tick()
        for _ in range(int(c["wait"] * HZ)):
            self.tick()
        if c.get("must") is not None and widest(fingers(), target) > c["must"]:
            raise RuntimeError("手指未到位 %s" % fingers())
        return dict(fingers=fingers())

    def look(self, c):
        # 只用停稳之后到达的画面，关节角在画面到齐后再取。
        asked = time.monotonic() + 0.15
        stream = open_depth()
        try:
            while any(k not in latest or latest[k][0] < asked for k in IMAGES):
                if time.monotonic() - asked > 2.0:
                    raise RuntimeError("相机画面没有更新")
                self.tick()
        finally:
            stream.unregister()
        depth, info = latest["wrist_depth"][1], latest["wrist_info"][1]
        if depth.encoding not in ("16UC1", "mono16") or [info.height, info.width] != [depth.height, depth.width]:
            raise RuntimeError("腕部深度图格式不符")
        return dict(q=arm(), goal=self.goal, fingers=fingers(), K=list(info.K), shape=[depth.height, depth.width],
                    head_jpg=base64.b64encode(bytes(latest["head_jpg"][1].data)).decode(),
                    wrist_jpg=base64.b64encode(bytes(latest["wrist_jpg"][1].data)).decode(),
                    wrist_depth=base64.b64encode(zlib.compress(bytes(depth.data), 1)).decode())

    def finish(self, c):
        if widest(arm(), self.start) > 0.12:
            raise RuntimeError("未回到垂臂")
        if not self.mode(control_mode=1).result:
            raise RuntimeError("恢复原厂控制模式失败")
        self.live = False
        return {}


def main():
    rospy.init_node("left_pinch_steps", anonymous=True, disable_signals=True)
    subscribe = rospy.Subscriber
    subscribe("/sensors_data_raw", sensorsData, keep("joints", lambda m: list(m.joint_data.joint_q)), queue_size=3)
    subscribe("/sensor_data_motor/motor_error_code", Float64MultiArray, on_motor_errors, queue_size=3)
    subscribe("/state_estimate/estimate/is_stance", Float64, on_stance, queue_size=3)
    subscribe("/dexhand/state", JointState, keep("hand", lambda m: list(m.position)), queue_size=1)
    # ROS 里的 right_wrist_camera 装在物理左腕
    for key, topic, kind in (("head_jpg", "/head_camera/color/image_raw/compressed", CompressedImage),
                             ("wrist_jpg", "/right_wrist_camera/color/image_raw/compressed", CompressedImage),
                             ("wrist_info", "/right_wrist_camera/depth/camera_info", CameraInfo)):
        subscribe(topic, kind, keep(key), queue_size=1, buff_size=2 ** 22)
    wanted = ("joints", "errors", "hand", "stance", "wrist_info") + IMAGES
    stream = open_depth()  # 接管手臂前先确认深度图能收到
    started = time.monotonic()
    while time.monotonic() - started < 6 and not all(k in latest for k in wanted):
        time.sleep(0.05)
    stream.unregister()
    try:
        missing = [k for k in wanted if k not in latest]
        if missing:
            raise RuntimeError("收不到 %s" % missing)
        check()
        server = Server()
    except Exception as exc:
        say("REFUSED", why=str(exc))
        return
    commands = queue.Queue()

    def read():
        try:
            for line in sys.stdin:
                if line.strip():
                    commands.put(json.loads(line))
        finally:  # 正常断开、读失败和收到坏数据都算断开
            lost.set()

    threading.Thread(target=read, daemon=True).start()
    say("READY", start=server.start)
    fault = None
    while not lost.is_set():
        try:
            command = commands.get_nowait()
        except queue.Empty:
            try:
                server.tick(fault is None)
            except Disconnected:
                break
            except Exception as exc:
                fault = str(exc)
            continue
        if fault is None:
            try:
                if command["op"] not in ("begin", "arm", "hand", "look", "finish"):
                    raise RuntimeError("未知命令")
                say("OK", **getattr(server, command["op"])(command))
                continue
            except Disconnected:
                break
            except Exception as exc:
                fault = str(exc)
        say("FAULT", why=fault, q=arm(), fingers=fingers())


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
