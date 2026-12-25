"""不戴头显、只用手柄遥操时的操作者坐标系。

原厂 IK 把手腕目标换算到 Chest 骨骼下，而 Chest、肩、肘都由头显位姿推算。头显放在支架或桌上时，
这些骨骼不代表操作者的身体，朝向甚至可能相反。这里只采信两只手柄对应的手掌位姿：
按住左 X + 右 A 时以双手连线定左右、以约定姿势定胸口，之后身体固定在该处，肩和肘按人体臂长合成。

只依赖标准库，兼容 Python 3.8。直接运行可只读观察，不连 ROS、不控制机器人：
    python3 headless_frame.py --observe [--host 127.0.0.1]
"""
import math

BONES = 26
LEFT_UPPER, LEFT_LOWER, RIGHT_UPPER, RIGHT_LOWER, LEFT_PALM, RIGHT_PALM = range(6)
ROOT, CHEST, NECK, HEAD = 22, 23, 24, 25

# 人体尺寸（米）。原厂 IK 会按上臂、前臂各自的长度归一化到机器人臂长，这里只需比例合理。
SHOULDER_HALF = 0.18
UPPER_ARM = 0.29
FOREARM = 0.33          # 肘到手掌
CHEST_HEIGHT = 1.3      # 合成身体的胸口高度，恒定
CHEST_QUAT = (0.5, 0.5, 0.5, 0.5)  # 原厂 init_R_wC，对应朝向正前方

HOLD_S = 0.5            # X+A 需保持静止的时间
SETTLE_S = 0.25         # 新坐标系的位姿先送达 IK，再放行 A
STILL_M = 0.03
JUMP_M = 0.30           # 相邻两帧手掌位移超过它，视为追踪原点变化
LOST_S = 1.0


def to_ros(p):
    """与接收器 convert_position_to_right_hand 相同：x 前、y 左、z 上。"""
    return (-p.z, -p.x, p.y)


def set_position(p, v):
    p.x, p.y, p.z = -v[1], v[2], -v[0]


def quat_to_ros(q):
    return (-q.z, -q.x, q.y, q.w)


def set_quaternion(q, v):
    q.x, q.y, q.z, q.w = -v[1], v[2], -v[0], v[3]


def rotate_z(v, yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1], v[2])


def yaw_times(yaw, q):
    """Rz(yaw) 左乘四元数 (x, y, z, w)。"""
    s, c = math.sin(yaw / 2), math.cos(yaw / 2)
    x, y, z, w = q
    return (c * x - s * y, c * y + s * x, c * z + s * w, c * w - s * z)


def sub(a, b):
    return tuple(i - j for i, j in zip(a, b))


def norm(v):
    return math.sqrt(sum(i * i for i in v))


def solve_elbow(shoulder, palm, side):
    """二连杆定肘，肘朝下、略向外向后。side 左为 +1，右为 -1。"""
    reach = sub(palm, shoulder)
    length = norm(reach)
    if length < 1e-6:
        reach, length = (1.0, 0.0, 0.0), 1.0
    axis = tuple(i / length for i in reach)
    span = min(max(length, abs(FOREARM - UPPER_ARM) + 1e-3), UPPER_ARM + FOREARM)
    along = (UPPER_ARM ** 2 - FOREARM ** 2 + span ** 2) / (2 * span)
    height = math.sqrt(max(0.0, UPPER_ARM ** 2 - along ** 2))
    bend = (0.0, 0.0, 0.0)
    for pole in ((-0.35, 0.5 * side, -0.8), (-1.0, 0.0, 0.0)):
        dot = sum(i * j for i, j in zip(pole, axis))
        side_way = tuple(i - dot * j for i, j in zip(pole, axis))
        if norm(side_way) > 0.05:
            bend = tuple(i / norm(side_way) for i in side_way)
            break
    return tuple(s + along * a + height * b for s, a, b in zip(shoulder, axis, bend))


def solve_frame(left, right):
    """由约定姿势求 (胸口位置, 朝向)。姿势：大臂自然下垂，小臂水平向前，双手与肩同宽。"""
    across = sub(left, right)
    width = math.hypot(across[0], across[1])
    if not 0.2 <= width <= 0.6:
        raise ValueError("双手水平间距 %.0f 厘米，应在 20–60 厘米之间" % (width * 100))
    if abs(across[2]) > 0.12:
        raise ValueError("双手高度相差 %.0f 厘米，请放平" % (abs(across[2]) * 100))
    yaw = math.atan2(across[1], across[0]) - math.pi / 2
    yaw = math.atan2(math.sin(yaw), math.cos(yaw))
    middle = tuple((i + j) / 2 for i, j in zip(left, right))
    return sub(middle, rotate_z((FOREARM, 0.0, -UPPER_ARM), yaw)), yaw


class OperatorFrame:
    """逐帧改写 LejuHandPoseEvent。未校准时不输出骨骼，也不放行 X+A。"""

    def __init__(self):
        self.frame = None
        self.last_palms = None
        self.last_at = float("-inf")
        self.press = None       # calibrate / settle / pass / alone / reject
        self.since = 0.0
        self.samples = []
        self.relay = False      # 本帧手柄消息能否转发
        self.message = None     # 本帧新产生的提示
        self.palms = None       # 操作者坐标系下的双手，供显示

    def invalidate(self, reason):
        if self.frame is not None:
            self.message = reason + "，双臂目标已停发，请重新按住 X+A 校准"
        self.frame = self.palms = None
        if self.press in ("calibrate", "settle", "pass"):
            self.press = "reject"

    def read_palms(self, event):
        if event.IsHandTracking or len(event.poses) != BONES:
            return None
        palms = []
        for index in (LEFT_PALM, RIGHT_PALM):
            pose = event.poses[index]
            values = (*to_ros(pose.position), *quat_to_ros(pose.quaternion))
            # 未追踪的手柄会给出全零位置或全零四元数。
            if not all(map(math.isfinite, values)) or norm(values[:3]) < 1e-6 or norm(values[3:]) < 0.5:
                return None
            palms.append(values[:3])
        return palms

    def track(self, palms, now):
        if self.frame is not None and now - self.last_at > LOST_S:
            self.invalidate("手柄追踪中断")
        if palms is None:
            return
        if self.last_palms is not None and max(
                norm(sub(a, b)) for a, b in zip(palms, self.last_palms)) > JUMP_M:
            self.invalidate("手柄位置跳变")
        self.last_palms, self.last_at = palms, now

    def button(self, x, a, palms, now, following):
        """返回转发的 A。following 为 None 表示手臂状态未知。"""
        if not a:
            self.press = None
            return False
        need = self.frame is None or following is False
        if self.press is None:
            # 单独按 A 是原厂的回到站立，始终放行。
            self.press = ("calibrate" if need else "pass") if x else "alone"
            self.since, self.samples = now, []
        elif self.press == "alone" and x and need:
            self.press = "reject"
            self.message = "请先按住 X，再按 A"
        if self.press == "calibrate":
            self.calibrate(x, palms, now)
        elif self.press == "settle":
            if not x:
                self.press = "reject"
            elif now - self.since >= SETTLE_S:
                self.press = "pass"
        return self.press in ("pass", "alone")

    def calibrate(self, x, palms, now):
        if not x or palms is None:
            self.press = "reject"
            self.message = "校准未完成：" + ("X+A 需保持约 1 秒" if not x else "没有收到两只手柄的有效位置")
            return
        self.samples.append(palms)
        if max(norm(sub(p, q)) for p, q in zip(palms, self.samples[0])) > STILL_M:
            self.press = "reject"
            self.message = "校准未完成：手柄在移动，请保持静止后重按"
            return
        if now - self.since < HOLD_S:
            return
        mean = [tuple(sum(axis) / len(self.samples) for axis in zip(*(s[i] for s in self.samples)))
                for i in (0, 1)]
        try:
            self.frame = solve_frame(*mean)
        except ValueError as error:
            self.press = "reject"
            self.message = "校准未完成：%s" % error
            return
        self.press, self.since = "settle", now
        self.message = "已按双手位置校准正前方（相对头显追踪系 %.0f°），校准后请勿走动" % math.degrees(self.frame[1])

    def rewrite(self, event):
        chest, yaw = self.frame
        base = (0.0, 0.0, CHEST_HEIGHT)
        for pose in event.poses:
            local = rotate_z(sub(to_ros(pose.position), chest), -yaw)
            set_position(pose.position, tuple(i + j for i, j in zip(local, base)))
            set_quaternion(pose.quaternion, yaw_times(-yaw, quat_to_ros(pose.quaternion)))
        self.palms = [sub(to_ros(event.poses[i].position), base) for i in (LEFT_PALM, RIGHT_PALM)]
        body = {ROOT: (0.0, 0.0, 0.0), CHEST: base, NECK: (0.0, 0.0, CHEST_HEIGHT + 0.15),
                HEAD: (0.0, 0.0, CHEST_HEIGHT + 0.25)}
        for side, upper, lower, palm in ((1, LEFT_UPPER, LEFT_LOWER, self.palms[0]),
                                         (-1, RIGHT_UPPER, RIGHT_LOWER, self.palms[1])):
            shoulder = (0.0, side * SHOULDER_HALF, 0.0)
            body[upper] = tuple(i + j for i, j in zip(shoulder, base))
            body[lower] = tuple(i + j for i, j in zip(solve_elbow(shoulder, palm, side), base))
        for index, position in body.items():
            set_position(event.poses[index].position, position)
            set_quaternion(event.poses[index].quaternion, CHEST_QUAT)

    def update(self, event, now, following=None, starting=None):
        """改写 event，返回骨骼是否可以发布。starting 表示 IK 仍在等启动确认，None 为未知。"""
        self.message = None
        palms = self.read_palms(event)
        self.track(palms, now)
        left, right = event.left_joystick, event.right_joystick
        right.firstButtonPressed = self.button(
            left.firstButtonPressed, right.firstButtonPressed, palms, now, following)
        self.relay = self.frame is not None or starting is not None
        if self.frame is None and starting is not False:
            # 双扳机过半也是原厂 IK 的启动确认；校准前不让它启动。
            left.trigger = right.trigger = 0.0
        if self.frame is None or palms is None:
            del event.poses[:]
            return False
        self.rewrite(event)
        return True

    def state(self):
        if self.frame is None or self.palms is None:
            return "等待校准"
        return "已校准 左手 前%.0f 左%.0f 高%.0f｜右手 前%.0f 左%.0f 高%.0f（厘米，相对胸口）" % tuple(
            100 * v for palm in self.palms for v in palm)


def observe(host, port=10019):
    """直接读取姿态流并打印换算结果。不能与正在运行的 VR 会话同时使用。"""
    import socket
    import time
    import protos.hand_pose_pb2 as pb

    frame = OperatorFrame()
    shown = 0.0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(1)
        sock.sendto(b"hi", (host, port))
        print("只读检查，不控制机器人。大臂下垂、小臂向前、双手与肩同宽，按住 X+A 约 1 秒。按 Ctrl+C 结束。", flush=True)
        while True:
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                print("没有收到手柄数据，正在重连…", flush=True)
                sock.sendto(b"hi", (host, port))
                continue
            if data == b"Message received":
                continue
            event = pb.LejuHandPoseEvent()
            event.ParseFromString(data)
            confident = event.IsDataHighConfidence
            now = time.monotonic()
            # 检查时每次 X+A 都重新校准。
            frame.update(event, now, following=False, starting=True)
            if frame.message:
                print(frame.message, flush=True)
            if now - shown >= 0.5:
                shown = now
                print(frame.state() + ("" if confident else " 追踪置信度低"), flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--observe", action="store_true", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    try:
        observe(parser.parse_args().host)
    except KeyboardInterrupt:
        pass
