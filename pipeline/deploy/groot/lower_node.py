#!/usr/bin/env python3
"""下位机执行节点：检查上位机发来的指令，决定是否下发到 Kuavo 控制接口。

默认只记日志、不下发：不切手臂控制模式，不发布 /kuavo_arm_traj 和 /control_robot_hand_position。
加 --execute 才会真正控制机器人；这属于计划书任务 10 的人工关卡，必须用户在场、机器人挂在吊架上、急停在手。

订阅：/sensors_data_raw（kuavo_msgs/sensorsData）、/groot/cmd/arm、/groot/cmd/dex_hand、/groot/cmd/heartbeat、/groot/estop
发布：/groot/state/arm（14 维手臂角，弧度，始终发布，供上位机组观测）
      --execute 时：/kuavo_arm_traj（度）、/control_robot_hand_position（uint8 0–100）
      --execute --arm-only 时只发布 /kuavo_arm_traj，不发灵巧手指令，手保持原状（首次看手臂方向用）

每个周期的检查（任一不满足就不下发）：
  - H12 急停锁（下位机 ~/kuavo_vla/.h12-capture/estop，遥控器长按 D 触发）未上锁，且按键监听服务在运行；
  - /groot/estop 未触发；上位机心跳、指令、关节反馈都在时限内；
  - 目标角有限，在硬限位内，在训练数据范围外扩 margin 之内；
  - 目标与当前实测角之差不超过 --max-gap；
  - 目标相对本次运行首次放行时的实测角，累计偏移不超过 --max-travel（默认 0.3 rad，0 为关闭），防止缓慢单向漂移；
  - 下发的目标按 --max-speed 限速，从当前实测角开始逼近，不会跳变。
急停、上锁、超出范围、差距过大或累计偏移超限会锁定为故障，只能重启节点解除；心跳、数据或按键监听超时只暂停，恢复后从当前实测角重新开始。
H12 急停锁是软件锁，不切断电机，不能代替实体急停。只记日志时可用 --ignore-h12-lock 跳过它，--execute 时不允许。
暂停或故障时（--execute 下）切到保持姿态模式；退出时也切到保持姿态，不切自动摆臂。

    python3 lower_node.py --profile profiles/foam-box-20261207.json --log ~/kuavo_vla/deploy/logs/lower-<时间>.jsonl
    python3 lower_node.py --profile ... --execute --max-speed 0.3   # 人工关卡

兼容 Python 3.8。
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import threading
import time

import numpy as np

HERE = Path(__file__).resolve().parent
try:
    from pipeline.deploy.groot import mapping as M
except ImportError:
    sys.path.insert(0, str(HERE))
    import mapping as M  # type: ignore

# Kuavo 双臂 14 关节保守硬限位（弧度，[左7, 右7]），与 pipeline/aspire/kuavo_real_bridge.py 的 ARM_JOINT_LIMITS_RAD 相同
HARD_LIMITS = np.array([
    (-3.14, 1.57), (-0.35, 2.35), (-1.57, 1.57), (-2.61, 0.0), (-1.57, 1.57), (-1.30, 1.30), (-0.69, 0.69),
    (-3.14, 1.57), (-2.35, 0.35), (-1.57, 1.57), (-2.61, 0.0), (-1.57, 1.57), (-1.30, 1.30), (-0.69, 0.69),
])
ARM_MODE_KEEP_POSE, ARM_MODE_EXTERNAL = 0, 2
H12_RUN_DIR = Path("~/kuavo_vla/.h12-capture").expanduser()   # 与 pipeline/operate/h12/common.py 的 RUN 相同


class H12Lock:
    """读 H12 急停锁。check() 返回 (上锁原因, 暂停原因)，没有则为 None。

    只看 estop，不看 inhibit：inhibit 在解锁后仍保留，要等下次进入 VR 才清除。
    按键监听服务每 0.35 s 写一次 state.json；它停了，长按 D 就锁不上，所以按暂停处理。
    """

    def __init__(self, run_dir=H12_RUN_DIR, max_age: float = 1.5):
        self.estop, self.state = Path(run_dir) / "estop", Path(run_dir) / "state.json"
        self.max_age = max_age

    def check(self, now: float):
        try:
            self.estop.lstat()
            return "H12 急停锁定", None
        except FileNotFoundError:
            pass
        except OSError as e:
            return None, "读不到 H12 急停锁：%s" % e
        try:
            data = json.loads(self.state.read_text(encoding="utf-8"))
            age = now - float(data["time"])
            enabled = data["enabled"] is True
        except (OSError, ValueError, KeyError, TypeError):
            return None, "读不到 H12 按键监听状态"
        if not -0.1 <= age <= self.max_age:
            return None, "H12 按键监听未运行"
        if not enabled:
            return None, "H12 按键处于只记录模式，长按 D 不会上锁"
        return None, None


class LowerCore:
    """不依赖 ROS 的安全闸门和限速。step() 返回本周期的决定。"""

    def __init__(self, profile: M.DeployProfile, max_speed: float, max_gap: float,
                 heartbeat_timeout: float, cmd_timeout: float, state_timeout: float,
                 max_travel: float | None = None):
        if not (0 < max_speed <= 2.0 and 0 < max_gap <= 1.0):
            raise ValueError("max_speed 应在 (0, 2] rad/s，max_gap 应在 (0, 1] rad")
        self.max_speed, self.max_gap = max_speed, max_gap
        if max_travel is not None and not 0 <= max_travel <= 2.0:
            raise ValueError("max_travel 应在 [0, 2] rad，0 表示关闭")
        self.max_travel = max_travel or None
        self.anchor = None   # 本次运行首次放行时的实测臂角，累计偏移以它为基准，重启节点才重置
        self.hb_timeout, self.cmd_timeout, self.state_timeout = heartbeat_timeout, cmd_timeout, state_timeout
        lo, hi = HARD_LIMITS[:, 0].copy(), HARD_LIMITS[:, 1].copy()
        if profile.arm_envelope:
            m = profile.arm_envelope["margin_rad"]
            lo = np.maximum(lo, np.asarray(profile.arm_envelope["min"]) - m)
            hi = np.minimum(hi, np.asarray(profile.arm_envelope["max"]) + m)
        self.lo, self.hi = lo, hi
        self.fault = None
        self.target = None   # 上一周期实际下发（或将下发）的手臂目标，弧度
        self.last_t = None

    def step(self, now: float, current_arm, state_age, cmd_arm, cmd_hand, cmd_age, hb_age, estop: bool,
             lock_fault=None, lock_wait=None) -> dict:
        if self.fault is None and (estop or lock_fault):
            self.fault = lock_fault or "急停"
        if self.fault:
            self.target = None
            return {"decision": "fault", "reason": self.fault}
        waits = [lock_wait] if lock_wait else []
        if hb_age is None or hb_age > self.hb_timeout:
            waits.append("心跳超时")
        if cmd_arm is None or cmd_hand is None or cmd_age is None or cmd_age > self.cmd_timeout:
            waits.append("指令超时")
        if current_arm is None or state_age is None or state_age > self.state_timeout:
            waits.append("关节反馈超时")
        if waits:
            self.target, self.last_t = None, None
            return {"decision": "hold", "reason": "、".join(waits)}
        cur = np.asarray(current_arm, dtype=np.float64)
        cmd = np.asarray(cmd_arm, dtype=np.float64)
        hand = np.asarray(cmd_hand, dtype=np.float64)
        if cmd.shape != (14,) or hand.shape != (12,) or not np.isfinite(cmd).all() or not np.isfinite(hand).all():
            self.fault = "指令维度不对或含非有限值"
        elif ((cmd < self.lo) | (cmd > self.hi)).any():
            j = int(np.argmax(np.maximum(self.lo - cmd, cmd - self.hi)))
            self.fault = "第 %d 个手臂关节目标 %.3f 超出允许范围 [%.3f, %.3f]" % (j, cmd[j], self.lo[j], self.hi[j])
        elif np.abs(cmd - cur).max() > self.max_gap:
            j = int(np.argmax(np.abs(cmd - cur)))
            self.fault = "第 %d 个手臂关节目标与实测差 %.3f rad，超过 %.3f" % (j, cmd[j] - cur[j], self.max_gap)
        elif self.max_travel is not None:
            if self.anchor is None:
                self.anchor = cur.copy()
            travel = np.abs(cmd - self.anchor)
            if travel.max() > self.max_travel:
                j = int(np.argmax(travel))
                self.fault = "第 %d 个手臂关节目标相对本次起点偏移 %.3f rad，超过累计上限 %.3f" % (
                    j, cmd[j] - self.anchor[j], self.max_travel)
        if self.fault:
            self.target = None
            return {"decision": "fault", "reason": self.fault}
        base = cur if self.target is None else self.target
        dt = 0.0 if self.last_t is None else min(max(now - self.last_t, 0.0), 0.1)
        step = self.max_speed * dt
        self.target = base + np.clip(cmd - base, -step, step)
        self.last_t = now
        left, right = M.hand_fields_u8(hand.tolist())
        return {"decision": "forward", "arm_rad": self.target.tolist(),
                "arm_deg": [math.degrees(v) for v in self.target],
                "left_hand_position": left, "right_hand_position": right,
                "lag_rad": float(np.abs(cmd - self.target).max())}


class LowerNode:
    def __init__(self, args):
        import rospy
        from kuavo_msgs.msg import robotHandPosition, sensorsData
        from sensor_msgs.msg import JointState
        from std_msgs.msg import Bool, Float32MultiArray, Header

        self.rospy, self.JointState, self.robotHandPosition = rospy, JointState, robotHandPosition
        self.args = args
        self.profile = M.DeployProfile.load(args.profile)
        self.core = LowerCore(self.profile, args.max_speed, args.max_gap,
                              args.heartbeat_timeout, args.cmd_timeout, args.state_timeout,
                              max_travel=args.max_travel)
        self.lock = threading.Lock()
        self.arm = self.cmd_arm = self.cmd_hand = None
        self.t_arm = self.t_cmd = self.t_hb = None
        self.t_state_pub = 0.0
        self.estop = False
        self.h12_lock = None if args.ignore_h12_lock else H12Lock()
        self.mode = None
        self.srv = None
        self.log = open(Path(args.log).expanduser(), "a", encoding="utf-8") if args.log else None
        self.last_log = 0.0
        self.last_decision = None

        rospy.init_node("groot_lower_node", anonymous=False)
        self.pub_state = rospy.Publisher("/groot/state/arm", JointState, queue_size=5)
        if args.execute:
            from kuavo_msgs.srv import changeArmCtrlMode
            self.pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=5)
            self.pub_hand = None if args.arm_only else rospy.Publisher(
                "/control_robot_hand_position", robotHandPosition, queue_size=5)
            rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=10.0)
            self.srv = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
            rospy.on_shutdown(lambda: self._set_mode(ARM_MODE_KEEP_POSE))
        rospy.Subscriber("/sensors_data_raw", sensorsData, self._on_sensors, queue_size=10, tcp_nodelay=True)
        rospy.Subscriber("/groot/cmd/arm", JointState, self._on_cmd_arm, queue_size=5)
        rospy.Subscriber("/groot/cmd/dex_hand", Float32MultiArray, self._on_cmd_hand, queue_size=5)
        rospy.Subscriber("/groot/cmd/heartbeat", Header, self._on_hb, queue_size=5)
        rospy.Subscriber("/groot/estop", Bool, self._on_estop, queue_size=5)
        rospy.loginfo("groot_lower_node：%s", ("会下发指令（--execute%s）" % ("，仅手臂" if args.arm_only else ""))
                      if args.execute else "只记日志，不下发")

    def _on_sensors(self, msg):
        q = np.asarray(msg.joint_data.joint_q, dtype=np.float64)
        if q.shape[0] < 26:
            return
        now = time.time()
        with self.lock:
            self.arm, self.t_arm = q[12:26].copy(), now
        # /sensors_data_raw 约 1000 Hz；转发只需 50 Hz，避免给实时控制的下位机增加负担
        if now - self.t_state_pub < 0.02:
            return
        self.t_state_pub = now
        js = self.JointState()
        js.header.stamp = self.rospy.Time.now()
        js.name = ["left_arm_joint_%d" % k for k in range(1, 8)] + ["right_arm_joint_%d" % k for k in range(1, 8)]
        js.position = q[12:26].tolist()
        self.pub_state.publish(js)

    def _on_cmd_arm(self, msg):
        with self.lock:
            self.cmd_arm, self.t_cmd = list(msg.position), time.time()

    def _on_cmd_hand(self, msg):
        with self.lock:
            self.cmd_hand = list(msg.data)

    def _on_hb(self, _msg):
        with self.lock:
            self.t_hb = time.time()

    def _on_estop(self, msg):
        with self.lock:
            self.estop = self.estop or bool(msg.data)  # 急停锁定，重启节点才解除

    def _set_mode(self, mode):
        if self.srv is None or self.mode == mode:
            return
        try:
            if getattr(self.srv(control_mode=mode), "result", False):
                self.mode = mode
                self.rospy.loginfo("手臂控制模式 -> %d", mode)
        except Exception as e:  # noqa: BLE001
            self.rospy.logwarn_throttle(2.0, "切换手臂控制模式失败：%s" % e)

    def _forward(self, d):
        rospy = self.rospy
        js = self.JointState()
        js.header.stamp = rospy.Time.now()
        js.name = ["arm_joint_%d" % k for k in range(1, 15)]
        js.position = d["arm_deg"]
        self.pub_arm.publish(js)
        if self.pub_hand is None:   # --arm-only
            return
        h = self.robotHandPosition()
        h.header.stamp = rospy.Time.now()
        h.left_hand_position = d["left_hand_position"]
        h.right_hand_position = d["right_hand_position"]
        self.pub_hand.publish(h)

    def run(self):
        rospy = self.rospy
        rate = rospy.Rate(self.args.rate)
        while not rospy.is_shutdown():
            now = time.time()
            with self.lock:
                arm, cmd_arm, cmd_hand, estop = self.arm, self.cmd_arm, self.cmd_hand, self.estop
                age = lambda t: None if t is None else now - t  # noqa: E731
                state_age, cmd_age, hb_age = age(self.t_arm), age(self.t_cmd), age(self.t_hb)
            lock_fault, lock_wait = self.h12_lock.check(now) if self.h12_lock else (None, None)
            d = self.core.step(now, arm, state_age, cmd_arm, cmd_hand, cmd_age, hb_age, estop, lock_fault, lock_wait)
            if self.args.execute:
                if d["decision"] == "forward":
                    self._set_mode(ARM_MODE_EXTERNAL)
                    if self.mode == ARM_MODE_EXTERNAL:
                        self._forward(d)
                else:
                    self._set_mode(ARM_MODE_KEEP_POSE)
            changed = (d["decision"], d.get("reason")) != self.last_decision
            if changed:
                (rospy.logwarn if d["decision"] == "fault" else rospy.loginfo)("%s %s" % (d["decision"], d.get("reason", "")))
                self.last_decision = (d["decision"], d.get("reason"))
            if self.log and (changed or now - self.last_log >= 1.0 / self.args.log_hz):
                rec = {"t": now, "execute": self.args.execute, "arm_only": self.args.arm_only, "state_age": state_age, "cmd_age": cmd_age,
                       "hb_age": hb_age, "current_arm": None if arm is None else arm.tolist(),
                       "cmd_arm": cmd_arm, "cmd_hand": cmd_hand, **d}
                self.log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self.log.flush()
                self.last_log = now
            rate.sleep()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--execute", action="store_true", help="真正下发指令。人工关卡，默认关闭")
    ap.add_argument("--arm-only", action="store_true",
                    help="与 --execute 一起用：只下发手臂，不发布灵巧手指令，手保持原状")
    ap.add_argument("--rate", type=float, default=50.0, help="检查与下发频率（Hz）")
    ap.add_argument("--max-speed", type=float, default=0.5, help="手臂每个关节的最大角速度（rad/s）")
    ap.add_argument("--max-gap", type=float, default=0.25, help="目标与实测角之差上限（rad），超过即故障")
    ap.add_argument("--max-travel", type=float, default=0.3,
                    help="目标相对本次首次放行时实测角的累计偏移上限（rad），超过即故障；0 关闭")
    ap.add_argument("--heartbeat-timeout", type=float, default=0.5)
    ap.add_argument("--cmd-timeout", type=float, default=1.5)
    ap.add_argument("--state-timeout", type=float, default=0.1)
    ap.add_argument("--ignore-h12-lock", action="store_true", help="不检查 H12 急停锁，只能在只记日志时用")
    ap.add_argument("--log", default=None)
    ap.add_argument("--log-hz", type=float, default=10.0)
    args = ap.parse_args()
    if args.execute and args.ignore_h12_lock:
        ap.error("--execute 时必须检查 H12 急停锁，不能用 --ignore-h12-lock")
    LowerNode(args).run()


if __name__ == "__main__":
    main()
