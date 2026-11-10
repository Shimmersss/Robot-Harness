#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
04_lower_machine_node.py

下位机节点作用：
1. 订阅 /sensors_data_raw，类型 kuavo_msgs/sensorsData
2. 从 msg.joint_data.joint_q 中提取双臂关节角 (弧度)
3. 发布 /groot/state/arm 给上位机 (弧度, 与训练数据一致)
4. 接收上位机返回的 /groot/cmd/arm、/groot/cmd/dex_hand、/groot/cmd/heartbeat
5. 安全检查后转发到 Kuavo 控制接口：
   - /kuavo_arm_traj                (单位: degree, 需要 rad -> deg)
   - /control_robot_hand_position   (值域: 0~100)

关键修复:
  ▸ /kuavo_arm_traj 的 position 单位是 **degree**，下位机 forward 前要把上位机
    发来的弧度 np.rad2deg 一下
  ▸ 启动时通过 /humanoid_change_arm_ctrl_mode 服务切手臂控制模式到 external_control,
    否则 /kuavo_arm_traj 不会被 controller 消费
  ▸ /control_robot_hand_position 值域是 [0, 100]，不是 [0, 255]
  ▸ 心跳超时 / 急停 时切回 keep_pose (mode=0)，让 controller 接管保持姿态;
    节点退出时切回 auto_swing_arm (mode=1)，恢复默认行为
"""

import argparse
import atexit
import threading
import time
from typing import Optional

import numpy as np
import rospy

from sensor_msgs.msg import JointState
from std_msgs.msg import Float32MultiArray, Header, Bool
from kuavo_msgs.msg import sensorsData, robotHandPosition
from kuavo_msgs.srv import changeArmCtrlMode


# ---------------------------------------------------------------
# Kuavo joint_q 切片 (默认 ROBOT_VERSION=42 实物布局)
# ---------------------------------------------------------------
LEFT_ARM_SLICE = slice(12, 19)
RIGHT_ARM_SLICE = slice(19, 26)

DIM_LEFT_ARM = 7
DIM_RIGHT_ARM = 7
DIM_ARM_TOTAL = 14
DIM_HAND_TOTAL = 12


# ---------------------------------------------------------------
# 手臂控制模式枚举 (与 /humanoid_change_arm_ctrl_mode 对应)
# ---------------------------------------------------------------
ARM_MODE_KEEP_POSE = 0       # 保持当前姿势, 由 controller 维持
ARM_MODE_AUTO_SWING = 1      # 行走时自动摆手 (默认启动模式)
ARM_MODE_EXTERNAL = 2        # 外部控制, /kuavo_arm_traj 才会生效


# ---------------------------------------------------------------
def parse_arm_from_sensors_data(msg: sensorsData):
    """
    从 kuavo_msgs/sensorsData 中提取双臂关节角 (弧度).

    默认关节顺序 (joint_q):
        [0:12]   左/右腿 12 关节
        [12:19]  左臂 7 关节
        [19:26]  右臂 7 关节
        [26:28]  头部 2 关节
    """
    joint_q = np.asarray(msg.joint_data.joint_q, dtype=np.float32).reshape(-1)

    if joint_q.shape[0] < 26:
        raise ValueError(f"joint_q length {joint_q.shape[0]} < 26, cannot extract arms")

    left_arm = joint_q[LEFT_ARM_SLICE].copy()
    right_arm = joint_q[RIGHT_ARM_SLICE].copy()

    if left_arm.shape[0] != 7 or right_arm.shape[0] != 7:
        raise ValueError(
            f"invalid arm dim: left={left_arm.shape[0]}, right={right_arm.shape[0]}"
        )

    return left_arm, right_arm


def convert_groot_hand_to_robot_hand(msg: Float32MultiArray) -> robotHandPosition:
    """
    将上位机发布的 /groot/cmd/dex_hand 转换为机器人真实手部控制消息.

    输入:
        /groot/cmd/dex_hand  (std_msgs/Float32MultiArray)
        data 长度 = 12, 范围 0~1
        data[0:6]  = left_hand
        data[6:12] = right_hand

    输出:
        /control_robot_hand_position (kuavo_msgs/robotHandPosition)
        left_hand_position:  uint8[], 值域 [0, 100], 0=张开, 100=闭合
        right_hand_position: uint8[], 同上

    注: 模型输出 0~1, 这里按 *100 映射到 Kuavo 官方约定的 0~100.
    """
    data = np.asarray(msg.data, dtype=np.float32).reshape(-1)

    if data.shape[0] < DIM_HAND_TOTAL:
        raise ValueError(f"dex hand cmd dim {data.shape[0]} < {DIM_HAND_TOTAL}")

    left = data[:6]
    right = data[6:12]

    # 模型输出 0~1 -> Kuavo 灵巧手 0~100
    left_u8 = np.clip(left * 100.0, 0, 100).astype(np.uint8)
    right_u8 = np.clip(right * 100.0, 0, 100).astype(np.uint8)

    out = robotHandPosition()
    out.header.stamp = rospy.Time.now()
    out.header.frame_id = "groot_lower_hand_cmd"

    out.left_hand_position = left_u8.tolist()
    out.right_hand_position = right_u8.tolist()

    return out


def rad_position_to_deg(position_rad) -> list:
    """把弧度的 position 列表/数组转成度数列表 (供 /kuavo_arm_traj 使用)."""
    arr = np.asarray(position_rad, dtype=np.float64)
    return np.rad2deg(arr).tolist()


class GrootLowerNode:
    def __init__(self, args):
        self.args = args
        self._lock = threading.Lock()

        self._current_arm_14: Optional[np.ndarray] = None       # 实测关节角 (弧度)
        self._last_arm_cmd: Optional[JointState] = None         # 上位机最新一帧 (弧度)
        self._last_hand_cmd: Optional[Float32MultiArray] = None
        self._last_heartbeat_time: Optional[float] = None
        self._estop = False
        self._last_pub_arm_state_time = 0.0
        self.arm_state_pub_rate = 50.0

        # 当前已成功切换到的手臂模式, 用来避免每次循环都重复调 service
        self._arm_mode_current: Optional[int] = None

        rospy.init_node("groot_lower_node", anonymous=False)

        # ============================================================
        # 1. 发布给上位机的双臂状态 (单位: 弧度, 与训练 state 一致)
        # ============================================================
        self.pub_arm_state = rospy.Publisher(
            "/groot/state/arm",
            JointState,
            queue_size=5,
        )

        # ============================================================
        # 2. 最终控制 Kuavo 的话题
        # ============================================================
        self.pub_kuavo_arm = rospy.Publisher(
            "/kuavo_arm_traj",
            JointState,
            queue_size=5,
        )

        self.pub_kuavo_hand = rospy.Publisher(
            "/control_robot_hand_position",
            robotHandPosition,
            queue_size=5,
        )

        # ============================================================
        # 3. 订阅
        # ============================================================
        rospy.Subscriber(
            "/sensors_data_raw",
            sensorsData,
            self._cb_sensors_data_raw,
            queue_size=10,
        )

        rospy.Subscriber(
            "/groot/cmd/arm",
            JointState,
            self._cb_arm_cmd,
            queue_size=5,
        )

        rospy.Subscriber(
            "/groot/cmd/dex_hand",
            Float32MultiArray,
            self._cb_hand_cmd,
            queue_size=5,
        )

        rospy.Subscriber(
            "/groot/cmd/heartbeat",
            Header,
            self._cb_heartbeat,
            queue_size=5,
        )

        rospy.Subscriber(
            "/groot/estop",
            Bool,
            self._cb_estop,
            queue_size=5,
        )

        # ============================================================
        # 4. 手臂控制模式 service
        # ============================================================
        self._change_arm_mode_srv = None
        self._init_arm_mode_service()

        # 退出时尽量恢复 controller 默认 (自动摆手)
        atexit.register(self._on_shutdown_restore_mode)
        rospy.on_shutdown(self._on_shutdown_restore_mode)

        rospy.loginfo("groot_lower_node ready.")
        rospy.loginfo("sub: /sensors_data_raw")
        rospy.loginfo("pub: /groot/state/arm (rad)")
        rospy.loginfo("sub: /groot/cmd/arm (rad), /groot/cmd/dex_hand, /groot/cmd/heartbeat")
        rospy.loginfo("pub: /kuavo_arm_traj (deg), /control_robot_hand_position (0~100)")

    # ---------------------------------------------------------------
    # arm ctrl mode service
    # ---------------------------------------------------------------
    def _init_arm_mode_service(self):
        """阻塞等待 /humanoid_change_arm_ctrl_mode 上线."""
        svc_name = "/humanoid_change_arm_ctrl_mode"
        rospy.loginfo(f"waiting for service {svc_name} ...")
        try:
            rospy.wait_for_service(svc_name, timeout=self.args.arm_mode_srv_timeout)
        except rospy.ROSException:
            rospy.logwarn(
                f"service {svc_name} not available within "
                f"{self.args.arm_mode_srv_timeout}s; will retry lazily."
            )
            return
        self._change_arm_mode_srv = rospy.ServiceProxy(svc_name, changeArmCtrlMode)
        rospy.loginfo(f"connected to {svc_name}")

    def _set_arm_mode(self, mode: int) -> bool:
        """
        调用 /humanoid_change_arm_ctrl_mode 切手臂模式.
        相同模式不重复下发. 失败时打 warn 但不抛.
        """
        if self._arm_mode_current == mode:
            return True

        if self._change_arm_mode_srv is None:
            # service 尚未上线, 重试一次
            self._init_arm_mode_service()
            if self._change_arm_mode_srv is None:
                rospy.logwarn_throttle(
                    2.0, "arm ctrl mode service unavailable, can't switch mode"
                )
                return False

        try:
            resp = self._change_arm_mode_srv(control_mode=mode)
            ok = bool(getattr(resp, "result", False))
        except rospy.ServiceException as e:
            rospy.logwarn_throttle(2.0, f"change_arm_ctrl_mode({mode}) call failed: {e}")
            self._change_arm_mode_srv = None  # 强制下次重连
            return False

        if ok:
            self._arm_mode_current = mode
            label = {0: "keep_pose", 1: "auto_swing", 2: "external_control"}.get(mode, str(mode))
            rospy.loginfo(f"arm ctrl mode -> {mode} ({label})")
        else:
            rospy.logwarn_throttle(2.0, f"change_arm_ctrl_mode({mode}) returned result=False")
        return ok

    def _on_shutdown_restore_mode(self):
        """节点退出时把手臂还给 controller 的自动摆手, 避免影响后续手柄/VR 操作."""
        if self._change_arm_mode_srv is None:
            return
        try:
            self._change_arm_mode_srv(control_mode=ARM_MODE_AUTO_SWING)
            rospy.loginfo("arm ctrl mode -> 1 (auto_swing) on shutdown")
        except Exception:
            pass

    # ---------------------------------------------------------------
    # 回调
    # ---------------------------------------------------------------
    def _cb_sensors_data_raw(self, msg: sensorsData):
        try:
            left_arm, right_arm = parse_arm_from_sensors_data(msg)
            arm_14 = np.concatenate([left_arm, right_arm]).astype(np.float32)
        except Exception as e:
            rospy.logerr_throttle(1.0, f"parse /sensors_data_raw failed: {e}")
            return

        with self._lock:
            self._current_arm_14 = arm_14

        # 节流到 50 Hz 再 publish 给上位机
        now = time.time()
        if now - self._last_pub_arm_state_time < 1.0 / self.arm_state_pub_rate:
            return
        self._last_pub_arm_state_time = now

        out = JointState()
        out.header.stamp = rospy.Time.now()
        out.header.frame_id = "groot_lower_arm_state"
        out.name = (
            [f"left_arm_joint_{i + 1}" for i in range(7)]
            + [f"right_arm_joint_{i + 1}" for i in range(7)]
        )
        out.position = arm_14.tolist()           # 弧度, 与训练 state 一致
        out.velocity = [0.0] * DIM_ARM_TOTAL
        out.effort = [0.0] * DIM_ARM_TOTAL

        self.pub_arm_state.publish(out)

    def _cb_arm_cmd(self, msg: JointState):
        if len(msg.position) < DIM_ARM_TOTAL:
            rospy.logwarn_throttle(
                1.0,
                f"/groot/cmd/arm position dim {len(msg.position)} < 14, ignored",
            )
            return
        with self._lock:
            self._last_arm_cmd = msg

    def _cb_hand_cmd(self, msg: Float32MultiArray):
        if len(msg.data) < DIM_HAND_TOTAL:
            rospy.logwarn_throttle(
                1.0,
                f"/groot/cmd/dex_hand data dim {len(msg.data)} < 12, ignored",
            )
            return
        with self._lock:
            self._last_hand_cmd = msg

    def _cb_heartbeat(self, msg: Header):
        with self._lock:
            self._last_heartbeat_time = time.time()

    def _cb_estop(self, msg: Bool):
        with self._lock:
            self._estop = bool(msg.data)
        if self._estop:
            rospy.logwarn("GROOT estop ON")
        else:
            rospy.loginfo("GROOT estop OFF")

    # ---------------------------------------------------------------
    # 闸门
    # ---------------------------------------------------------------
    def _execution_enabled(self) -> bool:
        with self._lock:
            estop = self._estop
            last_hb = self._last_heartbeat_time

        if estop:
            return False
        if last_hb is None:
            return False
        if time.time() - last_hb > self.args.heartbeat_timeout:
            return False
        return True

    # ---------------------------------------------------------------
    # 主循环
    # ---------------------------------------------------------------
    def run(self):
        rate = rospy.Rate(self.args.execute_rate)

        while not rospy.is_shutdown():
            enabled = self._execution_enabled()

            with self._lock:
                arm_cmd = self._last_arm_cmd
                hand_cmd = self._last_hand_cmd
                current_arm_14 = (
                    None
                    if self._current_arm_14 is None
                    else self._current_arm_14.copy()
                )

            if enabled:
                # 上位机活着 -> 切到 external_control, 转发命令
                self._set_arm_mode(ARM_MODE_EXTERNAL)

                if arm_cmd is not None:
                    self._publish_arm_cmd_in_degrees(arm_cmd)

                if hand_cmd is not None:
                    try:
                        robot_hand_msg = convert_groot_hand_to_robot_hand(hand_cmd)
                        self.pub_kuavo_hand.publish(robot_hand_msg)
                    except Exception as e:
                        rospy.logerr_throttle(1.0, f"convert hand cmd failed: {e}")
            else:
                # 没心跳 / 急停 -> 把手臂还给 controller 保持姿态.
                # 注意: 一旦切到 keep_pose, controller 会自己用当前位姿保持,
                # 我们就不要再 publish /kuavo_arm_traj 了, 否则两个源会打架.
                self._set_arm_mode(ARM_MODE_KEEP_POSE)
                # 不再人工发 hold 帧, 留给 controller

            rate.sleep()

    def _publish_arm_cmd_in_degrees(self, arm_cmd_rad: JointState):
        """
        把上位机发来的弧度 JointState 转成度数后 publish 到 /kuavo_arm_traj.
        Kuavo 官方文档明确 /kuavo_arm_traj.position 单位是 degree.
        """
        out = JointState()
        out.header.stamp = rospy.Time.now()
        out.header.frame_id = arm_cmd_rad.header.frame_id or "groot_lower_arm_cmd"
        # 名字直接沿用上位机, 没有就生成
        out.name = list(arm_cmd_rad.name) if arm_cmd_rad.name else [
            f"arm_joint_{i+1}" for i in range(DIM_ARM_TOTAL)
        ]
        out.position = rad_position_to_deg(arm_cmd_rad.position[:DIM_ARM_TOTAL])
        out.velocity = [0.0] * DIM_ARM_TOTAL
        out.effort = [0.0] * DIM_ARM_TOTAL
        self.pub_kuavo_arm.publish(out)


def main():
    ap = argparse.ArgumentParser()

    ap.add_argument(
        "--execute-rate",
        type=float,
        default=50.0,
        help="下位机向 Kuavo 控制接口转发命令的频率 (Hz)",
    )

    ap.add_argument(
        "--heartbeat-timeout",
        type=float,
        default=0.5,
        help="超过该时间没有收到 /groot/cmd/heartbeat, 则停止执行上位机命令 (s)",
    )

    ap.add_argument(
        "--arm-mode-srv-timeout",
        type=float,
        default=10.0,
        help="启动时等待 /humanoid_change_arm_ctrl_mode 服务上线的超时 (s)",
    )

    args = ap.parse_args()

    node = GrootLowerNode(args)
    node.run()


if __name__ == "__main__":
    main()
