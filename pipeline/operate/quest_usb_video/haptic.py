"""灵巧手接触判定与 Quest 手柄震动发送（无 ROS 依赖，下位机 Python 3.8 可用）。

Quest 侧接口：修改版乐聚 MR App 在头显 127.0.0.1:18000 监听 TCP，下位机经
`adb -d forward tcp:18000 tcp:18000` 连接。每帧 20 字节，小端：
magic "KHPT"、version 1、controller(1 左 2 右 3 双)、mode(0 停 1 连续 2 脉冲)、
reserved、frequency f32、amplitude f32、duration_ms u16、sequence u16。
服务端无应答；连续模式 250 ms 收不到新帧自动停。脉冲模式在服务端同步阻塞，
这里不用，短促提示改为连续模式加停止帧。

接触判定只用 /dexhand/state 的位置、速度和 effort：手指被物体挡住时停在指令之前、
速度为零、effort 持续处于高位；空握合到底时 effort 回落到零。张开的手指、掌面
碰撞无法感知。阈值来自 2026-12-02 叠方块 Bag 的离线标定，未在实机标定力值。
"""
import os
import socket
import struct
import subprocess
import time

MAGIC = b"KHPT"
VERSION = 1
PACKET = struct.Struct("<4sBBBBffHH")
LEFT, RIGHT, BOTH = 1, 2, 3
STOP, CONTINUOUS, PULSE = 0, 1, 2
PORT = 18000

# ROS 通道（/dexhand/state[0:6] 与 left_hand_position 为 ROS 侧 "left"）到物理手柄。
# 本机灵巧手左右通道互换，见 WORKLOG 2026-12-03；项目在 capture_ik.py 中已把操作者
# 左手指令换到 right_hand_position，所以物理手与操作者手一致。
HAND_PROFILES = {
    "standard": (LEFT, RIGHT),
    "swapped_hands": (RIGHT, LEFT),
}
DEFAULT_HAND_PROFILE = "swapped_hands"


def pack_command(controller, mode, frequency=0.0, amplitude=0.0, duration_ms=0, sequence=0):
    if controller not in (LEFT, RIGHT, BOTH) or mode not in (STOP, CONTINUOUS, PULSE):
        raise ValueError("无效的手柄或模式")
    clamp = lambda v: min(1.0, max(0.0, float(v)))
    return PACKET.pack(MAGIC, VERSION, controller, mode, 0, clamp(frequency), clamp(amplitude),
                       int(duration_ms) & 0xFFFF, int(sequence) & 0xFFFF)


def unpack_command(data):
    magic, version, controller, mode, _reserved, frequency, amplitude, duration, seq = PACKET.unpack(data)
    return {"magic": magic, "version": version, "controller": controller, "mode": mode,
            "frequency": frequency, "amplitude": amplitude, "duration_ms": duration, "sequence": seq}


class QuestHapticClient:
    """单连接 TCP 客户端。发送失败即断开，按节流间隔重连，必要时重建 adb forward。"""

    def __init__(self, host="127.0.0.1", port=PORT, adb=None, retry_s=1.0, forward_s=5.0,
                 clock=time.monotonic, log=print):
        self.host, self.port = host, port
        self.adb = adb if adb is not None else os.environ.get("ADB")
        self.retry_s, self.forward_s = retry_s, forward_s
        self.clock, self.log = clock, log
        self.sock = None
        self.seq = 0
        self.next_try = float("-inf")
        self.next_forward = float("-inf")
        self.failures = 0

    @property
    def connected(self):
        return self.sock is not None

    def ensure_forward(self):
        if not self.adb:
            return
        now = self.clock()
        if now < self.next_forward:
            return
        self.next_forward = now + self.forward_s
        try:
            subprocess.run([self.adb, "-d", "forward", "tcp:%d" % self.port, "tcp:%d" % self.port],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    def connect(self):
        if self.sock is not None:
            return True
        now = self.clock()
        if now < self.next_try:
            return False
        self.next_try = now + self.retry_s
        try:
            sock = socket.create_connection((self.host, self.port), timeout=1.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(0.5)
        except OSError as exc:
            self.failures += 1
            if self.failures in (1, 10) or self.failures % 60 == 0:
                self.log("手柄震动：连接 %s:%d 失败（第 %d 次）：%s" % (self.host, self.port, self.failures, exc))
            if self.failures >= 3:
                self.ensure_forward()
            return False
        self.sock = sock
        if self.failures:
            self.log("手柄震动：已连接 %s:%d（此前失败 %d 次）" % (self.host, self.port, self.failures))
        else:
            self.log("手柄震动：已连接 %s:%d" % (self.host, self.port))
        self.failures = 0
        return True

    def disconnect(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def send(self, controller, mode, frequency=0.0, amplitude=0.0, duration_ms=0):
        if not self.connect():
            return False
        self.seq = (self.seq + 1) & 0xFFFF
        try:
            self.sock.sendall(pack_command(controller, mode, frequency, amplitude, duration_ms, self.seq))
            return True
        except OSError as exc:
            # 断开后 Quest 侧 250 ms 内自动停震。
            self.log("手柄震动：发送失败，已断开：%s" % exc)
            self.disconnect()
            return False

    def stop(self):
        return self.send(BOTH, STOP)

    def close(self):
        if self.sock is not None:
            try:
                self.stop()
            finally:
                self.disconnect()


class ContactDetector:
    """一只手 6 路手指的接触判定。输入为 /dexhand/state 的 0–100 原始量。"""

    def __init__(self, effort_on=250.0, effort_off=150.0, effort_full=450.0, velocity_max=5.0,
                 gap_min=8.0, on_s=0.04, off_s=0.06):
        self.effort_on, self.effort_off, self.effort_full = effort_on, effort_off, effort_full
        self.velocity_max, self.gap_min = velocity_max, gap_min
        self.on_s, self.off_s = on_s, off_s
        self.reset()

    def reset(self):
        self.contact = [False] * 6
        self.pending = [None] * 6
        self.effort = [0.0] * 6

    def finger_blocked(self, i, pos, vel, eff, cmd, holding):
        threshold = self.effort_off if holding else self.effort_on
        if eff < threshold or abs(vel) > self.velocity_max:
            return False
        # 指令缺失时只看 effort 和速度；有指令时要求手指停在指令之前，排除合到底的情况。
        return cmd is None or cmd - pos >= (self.gap_min / 2 if holding else self.gap_min)

    def update(self, now, position, velocity, effort, command=None):
        for i in range(6):
            cmd = None if command is None else float(command[i])
            blocked = self.finger_blocked(i, float(position[i]), float(velocity[i]), float(effort[i]),
                                          cmd, self.contact[i])
            self.effort[i] = float(effort[i])
            if blocked == self.contact[i]:
                self.pending[i] = None
                continue
            if self.pending[i] is None:
                self.pending[i] = now
            if now - self.pending[i] >= (self.on_s if blocked else self.off_s):
                self.contact[i] = blocked
                self.pending[i] = None
        return self.active

    @property
    def active(self):
        return any(self.contact)

    @property
    def strength(self):
        values = [e for c, e in zip(self.contact, self.effort) if c]
        if not values:
            return 0.0
        span = max(1.0, self.effort_full - self.effort_on)
        return min(1.0, max(0.0, (max(values) - self.effort_on) / span))


class HapticPolicy:
    """把每只手柄的接触状态变成每个节拍要发的命令。

    - 接触开始：burst_s 内以 burst_amp 连续震动；
    - 保持接触：hold_amp_min..hold_amp_max 随 effort 变化，每拍重发（心跳）；
    - 单手松开：对该手柄发一次 amplitude=0（服务端视为停止）；
    - 全部松开、数据过期或被禁用：发一次 mode=0。
    """

    def __init__(self, frequency=0.5, burst_amp=0.8, burst_s=0.12, hold_amp_min=0.25, hold_amp_max=0.6):
        self.frequency, self.burst_amp, self.burst_s = frequency, burst_amp, burst_s
        self.hold_amp_min, self.hold_amp_max = hold_amp_min, hold_amp_max
        self.onset = {LEFT: None, RIGHT: None}
        self.vibrating = False

    def tick(self, now, contacts):
        """contacts: {LEFT: (active, strength), RIGHT: (...)}；None 表示必须停止。返回命令列表。"""
        out = []
        if contacts is None:
            contacts = {}
        any_active = False
        for controller in (LEFT, RIGHT):
            active, strength = contacts.get(controller, (False, 0.0))
            if active:
                any_active = True
                if self.onset[controller] is None:
                    self.onset[controller] = now
                if now - self.onset[controller] < self.burst_s:
                    amp = self.burst_amp
                else:
                    amp = self.hold_amp_min + (self.hold_amp_max - self.hold_amp_min) * strength
                out.append((controller, CONTINUOUS, self.frequency, amp))
            elif self.onset[controller] is not None:
                self.onset[controller] = None
                out.append((controller, CONTINUOUS, 0.0, 0.0))
        if any_active:
            self.vibrating = True
        elif self.vibrating:
            out = [(BOTH, STOP, 0.0, 0.0)]
            self.vibrating = False
        return out


class HandHaptics:
    """汇总两只手的判定、数据时效和启用开关，产出本拍命令。"""

    def __init__(self, hand_profile=DEFAULT_HAND_PROFILE, stale_s=0.2, detector_args=None, policy_args=None):
        if hand_profile not in HAND_PROFILES:
            raise ValueError("未知的手部映射：%s" % hand_profile)
        self.routes = HAND_PROFILES[hand_profile]
        self.stale_s = stale_s
        args = detector_args or {}
        self.detectors = (ContactDetector(**args), ContactDetector(**args))
        self.policy = HapticPolicy(**(policy_args or {}))
        self.state_at = float("-inf")
        self.command = None
        self.command_at = float("-inf")

    def on_command(self, now, left, right):
        """left/right 为 /control_robot_hand_position 的 ROS 侧 left/right，0–100。"""
        if len(left) >= 6 and len(right) >= 6:
            self.command = (list(left[:6]), list(right[:6]))
            self.command_at = now

    def on_state(self, now, position, velocity, effort):
        if not (len(position) >= 12 and len(velocity) >= 12 and len(effort) >= 12):
            return
        command = self.command if now - self.command_at <= 0.5 else None
        for side in (0, 1):
            sl = slice(6 * side, 6 * side + 6)
            self.detectors[side].update(now, position[sl], velocity[sl], effort[sl],
                                        None if command is None else command[side])
        self.state_at = now

    def contacts(self, now):
        if now - self.state_at > self.stale_s:
            for d in self.detectors:
                d.reset()
            return None
        return {self.routes[side]: (d.active, d.strength) for side, d in enumerate(self.detectors)}

    def tick(self, now, enabled=True):
        return self.policy.tick(now, self.contacts(now) if enabled else None)
