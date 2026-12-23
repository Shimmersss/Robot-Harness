#!/usr/bin/env python3
"""Kuavo 4 Pro 真机「零侧展安全举臂 / 任意位置回举起态 / 安全放回下垂」专用脚本。

设计目标：
1. `--action raise`（默认）：从自然垂臂按零侧展纯前后平面轨迹（`tuck_back -> lift_behind -> reach_high -> pre_grasp`）
   安全举起左臂、右臂或双臂至抓取准备态；
2. `--action return-ready`：手臂在举起后若被其他程序/遥操带到**任意位置**，自动读取当前真实关节角，
   智能规划「就地安全拔高回正直腕 (`clear_above`) -> 高空安全枢纽 (`reach_high`) -> 抓取准备态 (`pre_grasp`)」
   （若手臂偏低在桌下，则自动先向后深度屈肘 `tuck_back` 再抬升）。须另行复核当次净空；
3. `--action return-and-lower`：先从**任意位置**安全回到举起准备态并短暂停稳，再从举起准备态按逆序
   （`reach_high -> lift_behind -> tuck_back -> rest`）平稳放回最开始的双手自然下垂，并自动恢复 `arm_ctrl_mode = 1`；
4. `--action lower`：从当前抬起态或任意位置安全放回自然垂臂并自动恢复 `arm_ctrl_mode = 1`。
5. `--pose vla-ready` / `h02` 过渡点相同，只把 raise 的最后一段终点换成 ASPIRE 离线筛选的 VLA 准备位（左右不镜像），
   须现场确认；`return-ready` 与 `return-and-lower` 只支持 `pre-grasp` 和 `high`；
6. 单文件零第三方依赖（除下位机 ROS1 标准消息外），也支持离线 `--print-poses` 查看关键帧角度。

安全红线（不可绕过）：
1. 启动前强制检查 `/sensors_data_raw`、`/sensor_data_motor/motor_error_code`（必须 0 故障）；
2. 过渡关键帧直腕，raise 同次回程末点复用实测初始臂角。脚本不能观测墙或桌面；
3. 运动中实时监控传感器新鲜度（1.0 s）、电机故障码与关节跟踪滞后误差（> 0.38 rad 立即中止）；
4. 回垂到位后自动调用 `/humanoid_change_arm_ctrl_mode` 恢复 `control_mode = 1`。
"""

from __future__ import annotations

import argparse
import math
import select
import sys
import time
from collections.abc import Sequence

RATE_HZ = 20.0
DEFAULT_SPEED_RAD_S = 0.15
MIN_SPEED_RAD_S = 0.06
MAX_SPEED_RAD_S = 0.25
MAX_TRACK_ERR_RAD = 0.38
SETTLE_ERR_RAD = 0.16
SETTLE_MAX_SEC = 2.0
SENSOR_STALE_SEC = 1.0

HAND_OPEN = [0, 0, 0, 0, 0, 0]

# 左臂 7 轴关节角（弧度）：与 pipeline/aspire/kuavo_real_aspire.py::SAFE_TRANSIT_QPOS 同源
# 已通过 MuJoCo 全连杆避碰验证与 Kuavo 4 Pro 真机双臂联调（零侧展，max|y| <= 0.356 m，全程 j6=j7=0）
LEFT_POSES_RAD: dict[str, list[float]] = {
    "rest": [0.0000, 0.0000, 0.0000, 0.0000, 0.0000, 0.0, 0.0],
    "tuck_back": [1.0000, 0.1200, 0.0000, -2.4000, 0.0000, 0.0, 0.0],
    "lift_behind": [-0.7000, 0.2000, 0.0000, -2.4000, 0.0000, 0.0, 0.0],
    "reach_high": [-0.6500, 0.1500, -0.1000, -1.7000, 0.0000, 0.0, 0.0],
    # 桌面上方约 15 cm、掌心朝下、直腕五指张开的抓取准备位：
    # 三指对捏中心约为 base_link [0.444, +0.239, 0.240] m，腕部 z=0.217 m，max|y|=0.356 m
    "pre_grasp": [-0.2644, 0.2400, -0.1993, -1.6531, -0.5074, 0.0, 0.0],
}

_MIRROR_L_TO_R = [1.0, -1.0, -1.0, 1.0, -1.0, 1.0, -1.0]
RIGHT_POSES_RAD: dict[str, list[float]] = {
    name: [round(v * s, 4) for v, s in zip(q, _MIRROR_L_TO_R)]
    for name, q in LEFT_POSES_RAD.items()
}

# 实验 B 后用 ASPIRE + MuJoCo 离线筛选的 GR00T/VLA 准备位，只替换最后一段终点，左右各自搜索、不镜像。
# 数值逐位取自 runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/pose-offline.json
# 的 candidate.rad；往返 rest->tuck_back->lift_behind->reach_high->vla_ready 已离线检查关节范围、
# 桌沿和 |y| <= 0.3563 m。右臂第 5 轴 0.2603 rad，低于 V0 部署上限 0.413 rad。尚未真机举臂验证。
VLA_READY_RAD: dict[str, list[float]] = {
    "left": [-0.4115, 0.1843, 0.0287, -1.6228, -0.2669, 0.0, 0.0],
    "right": [-0.3806, -0.2195, 0.0968, -1.6563, 0.2603, 0.0, 0.0],
}
LEFT_POSES_RAD["vla_ready"] = list(VLA_READY_RAD["left"])
RIGHT_POSES_RAD["vla_ready"] = list(VLA_READY_RAD["right"])

# 实验 H 的 H02。左臂沿用 vla-ready，右臂仅替换最后一段终点。
LEFT_POSES_RAD["h02"] = list(VLA_READY_RAD["left"])
RIGHT_POSES_RAD["h02"] = [-0.1292, -0.1603, 0.0870, -1.9318, 0.2928, 0.0, 0.0]

# 自然垂臂起点允许偏差上限（弧度）
START_REST_TOL_RAD = [0.40, 0.35, 0.35, 0.65, 0.40, 0.35, 0.35]


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def get_arm_pose(arm: str, pose_name: str) -> list[float]:
    table = LEFT_POSES_RAD if arm == "left" else RIGHT_POSES_RAD
    return list(table[pose_name])


def build_raise_sequence(pose: str) -> list[str]:
    if pose == "high":
        return ["tuck_back", "lift_behind", "reach_high"]
    if pose == "pre-grasp":
        return ["tuck_back", "lift_behind", "reach_high", "pre_grasp"]
    if pose == "vla-ready":
        return ["tuck_back", "lift_behind", "reach_high", "vla_ready"]
    if pose == "h02":
        return ["tuck_back", "lift_behind", "reach_high", "h02"]
    raise ValueError(f"未知目标姿态：{pose}")


def build_lower_sequence() -> list[str]:
    return ["reach_high", "lift_behind", "tuck_back", "rest"]


def raise_return_waypoints(arm: str, start: Sequence[float]) -> list[tuple[str, list[float]]]:
    """仅用于同一次从垂臂发起的抬放，结束时回到实测起点。"""
    if len(start) != 7 or not is_near_rest(start):
        raise ValueError("同次抬放缺少有效的垂臂起点")
    return [
        (tag, list(start) if tag == "rest" else get_arm_pose(arm, tag))
        for tag in build_lower_sequence()
    ]


def max_abs_diff(a: Sequence[float], b: Sequence[float]) -> float:
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))


def is_near_rest(q_arm: Sequence[float]) -> bool:
    return all(abs(float(q)) <= tol for q, tol in zip(q_arm, START_REST_TOL_RAD))


def is_low_below_table(q_arm: Sequence[float]) -> bool:
    """判断手臂是否处于较低位置（大臂偏垂且肘部未充分弯曲），直接前抬可能顶到桌沿。"""
    return float(q_arm[0]) > 0.25 and float(q_arm[3]) > -0.85


def build_clear_above_pose(arm: str, q_cur: Sequence[float]) -> list[float]:
    """根据任意当前关节角构造就地安全拔高、靠墙内收且回正直腕的中继姿态。"""
    q = [float(v) for v in q_cur[:7]]
    j1 = _clamp(min(q[0], -0.65), -1.55, -0.65)
    if arm == "left":
        j2 = _clamp(q[1], 0.08, 0.26)
    else:
        j2 = _clamp(q[1], -0.22, -0.08)
    j3 = _clamp(q[2], -0.45, 0.45)
    j4 = _clamp(min(q[3], -1.65), -2.35, -1.65)
    j5 = 0.5 * _clamp(q[4], -1.10, 1.10)
    return [round(j1, 4), round(j2, 4), round(j3, 4), round(j4, 4), round(j5, 4), 0.0, 0.0]


def plan_return_to_ready_waypoints(
    arm: str, q_cur: Sequence[float], pose: str = "pre-grasp"
) -> list[tuple[str, list[float]]]:
    """规划从任意当前姿态安全回到目标举起准备态（`pre-grasp` 或 `high`）的关键帧列表。"""
    if pose not in ("pre-grasp", "high"):
        raise ValueError(f"未知目标姿态：{pose}")
    q = [float(v) for v in q_cur[:7]]

    # 情况 1：本身处于自然垂臂附近或低位桌沿下方 -> 必须先向后深度屈肘绕过桌沿再抬高
    if is_near_rest(q) or is_low_below_table(q):
        return [(name, get_arm_pose(arm, name)) for name in build_raise_sequence(pose)]

    # 情况 2：已经处于标准准备态附近且手腕已直 -> 仅微调归位
    target_name = "pre_grasp" if pose == "pre-grasp" else "reach_high"
    target_q = get_arm_pose(arm, target_name)
    if max_abs_diff(q, target_q) <= 0.14 and abs(q[5]) <= 0.08 and abs(q[6]) <= 0.08:
        return [(target_name, target_q)]

    # 情况 3：桌面上方任意外部操作位置 -> 先就地拔高回正直腕 -> 高空枢纽 reach_high -> 目标准备态
    waypoints: list[tuple[str, list[float]]] = []
    q_clear = build_clear_above_pose(arm, q)
    if max_abs_diff(q, q_clear) > 0.08:
        waypoints.append(("clear_above", q_clear))
    q_high = get_arm_pose(arm, "reach_high")
    if not waypoints or max_abs_diff(waypoints[-1][1], q_high) > 0.05:
        waypoints.append(("reach_high", q_high))
    if pose == "pre-grasp":
        waypoints.append(("pre_grasp", get_arm_pose(arm, "pre_grasp")))
    return waypoints


def plan_safe_lower_from_any_waypoints(
    arm: str, q_cur: Sequence[float]
) -> list[tuple[str, list[float]]]:
    """规划从任意当前姿态安全放回自然垂臂（`rest`）的关键帧列表。"""
    q = [float(v) for v in q_cur[:7]]
    if is_near_rest(q):
        return [("rest", get_arm_pose(arm, "rest"))]
    if is_low_below_table(q):
        # 低位偏离垂臂时，先就地向后屈肘贴身再垂落，防止前臂擦碰桌沿
        return [
            ("tuck_back", get_arm_pose(arm, "tuck_back")),
            ("rest", get_arm_pose(arm, "rest")),
        ]
    waypoints: list[tuple[str, list[float]]] = []
    q_clear = build_clear_above_pose(arm, q)
    if max_abs_diff(q, q_clear) > 0.08 and max_abs_diff(q, get_arm_pose(arm, "pre_grasp")) > 0.18:
        waypoints.append(("clear_above", q_clear))
    for name in build_lower_sequence():
        q_tgt = get_arm_pose(arm, name)
        if not waypoints or max_abs_diff(waypoints[-1][1], q_tgt) > 0.04:
            waypoints.append((name, q_tgt))
    return waypoints


def plan_return_and_lower_waypoints(
    arm: str, q_cur: Sequence[float], pose: str = "pre-grasp"
) -> tuple[list[tuple[str, list[float]]], list[tuple[str, list[float]]]]:
    """规划两阶段安全轨迹：阶段 1 从任意位置回到举起准备态；阶段 2 从举起准备态安全放回自然垂臂。"""
    stage1 = plan_return_to_ready_waypoints(arm, q_cur, pose=pose)
    stage2 = [(name, get_arm_pose(arm, name)) for name in build_lower_sequence()]
    return stage1, stage2


def print_poses_table() -> None:
    print("=== Kuavo 4 Pro 零侧展举臂关键帧（单位：弧度 / 角度）===")
    for name in ("rest", "tuck_back", "lift_behind", "reach_high", "pre_grasp", "vla_ready", "h02"):
        ql = LEFT_POSES_RAD[name]
        qr = RIGHT_POSES_RAD[name]
        print(f"\n[{name}]")
        print(f"  LEFT  rad: {[round(v, 4) for v in ql]}")
        print(f"  LEFT  deg: {[round(math.degrees(v), 1) for v in ql]}")
        print(f"  RIGHT rad: {[round(v, 4) for v in qr]}")
        print(f"  RIGHT deg: {[round(math.degrees(v), 1) for v in qr]}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Kuavo 4 Pro 真机零侧展安全举臂、任意位置回举起态与安全回垂脚本",
    )
    parser.add_argument(
        "--action",
        choices=("raise", "return-ready", "return-and-lower", "lower"),
        default="raise",
        help=(
            "执行动作："
            "raise=从垂臂举起到抓取准备态（默认）；"
            "return-ready=从当前任意位置安全回到举起准备态；"
            "return-and-lower=先从任意位置安全回到举起准备态，稳住后再安全放回双手下垂并恢复模式 1；"
            "lower=从当前任意位置安全放回自然垂臂并恢复模式 1"
        ),
    )
    parser.add_argument(
        "--arm",
        choices=("both", "left", "right"),
        default="both",
        help="要动作的手臂：both=双臂同步（默认），left=仅左臂，right=仅右臂",
    )
    parser.add_argument(
        "--pose",
        choices=("pre-grasp", "high", "vla-ready", "h02"),
        default="pre-grasp",
        help=(
            "目标姿态：pre-grasp=桌面上方约 15 cm 掌心朝下准备抓取位（默认）；high=高空前伸约 38 cm；"
            "vla-ready=VLA 准备位；h02=实验 H 候选，须现场确认"
        ),
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=DEFAULT_SPEED_RAD_S,
        help=f"关节最大插值速度（rad/s，默认 {DEFAULT_SPEED_RAD_S}，硬限幅 [{MIN_SPEED_RAD_S}, {MAX_SPEED_RAD_S}]）",
    )
    parser.add_argument(
        "--hold-seconds",
        type=float,
        default=None,
        help="在举起准备态保持的秒数（return-and-lower 默认 0.8 秒；raise/return-ready 不填则交互等待按 Enter 后放回）",
    )
    parser.add_argument(
        "--leave-raised",
        action="store_true",
        help="raise 或 return-ready 到达准备态并稳住 1 秒后直接退出，保持 arm_ctrl_mode=2 不放回",
    )
    parser.add_argument(
        "--keep-hand",
        action="store_true",
        help="不向灵巧手下发张开指令（默认动作前会将灵巧手设为全张 [0,0,0,0,0,0]）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行只读体检（打印当前关节角、电机故障码和计划轨迹），不切换控制模式、不动机器人",
    )
    parser.add_argument(
        "--print-poses",
        action="store_true",
        help="纯离线打印全部关键帧角度表后退出（无需连接 ROS）",
    )
    args = parser.parse_args(argv)
    if args.action in ("return-ready", "return-and-lower") and args.pose not in ("pre-grasp", "high"):
        parser.error(f"--action {args.action} 只支持 --pose pre-grasp 或 high，未提供 {args.pose} 的回位规划")
    return args


def _sync_dual_waypoints(
    left_wps: list[tuple[str, list[float]]],
    right_wps: list[tuple[str, list[float]]],
    cur_l: list[float],
    cur_r: list[float],
    active_arms: tuple[str, ...],
) -> list[tuple[str, list[float], list[float]]]:
    """将左右臂各自的关键帧对齐成同步段列表，确保单臂或双臂异构恢复路径都能顺滑同步。"""
    if active_arms == ("left",):
        return [(n, q, list(cur_r)) for n, q in left_wps]
    if active_arms == ("right",):
        return [(n, list(cur_l), q) for n, q in right_wps]

    # 双臂可能处于不对称起点（如一只手在半空、一只手在垂臂），先对齐长度或分段执行：
    # 若两臂均走相同阶段名序列，直接逐帧同步；否则补齐较短侧保持末帧同步推进
    l_names = [n for n, _ in left_wps]
    r_names = [n for n, _ in right_wps]
    if l_names == r_names:
        return [(n, ql, qr) for (n, ql), (_, qr) in zip(left_wps, right_wps)]

    # 若两臂处于不同分支（如一臂在桌下需 tuck_back，一臂在桌上需 clear_above），
    # 为防止相互干扰，先分别安全到达共同的 reach_high，再同步执行后续段！
    synced: list[tuple[str, list[float], list[float]]] = []
    l_pos = list(cur_l)
    r_pos = list(cur_r)
    l_pre = []
    l_post = []
    r_pre = []
    r_post = []
    seen_l = False
    for n, q in left_wps:
        if n == "reach_high" and not seen_l:
            l_pre.append((n, q))
            seen_l = True
        elif seen_l:
            l_post.append((n, q))
        else:
            l_pre.append((n, q))
    seen_r = False
    for n, q in right_wps:
        if n == "reach_high" and not seen_r:
            r_pre.append((n, q))
            seen_r = True
        elif seen_r:
            r_post.append((n, q))
        else:
            r_pre.append((n, q))

    max_pre = max(len(l_pre), len(r_pre))
    for i in range(max_pre):
        if i < len(l_pre):
            ln, l_pos = l_pre[i]
        else:
            ln = "hold"
        if i < len(r_pre):
            rn, r_pos = r_pre[i]
        else:
            rn = "hold"
        seg_name = ln if ln == rn else f"L:{ln}/R:{rn}"
        synced.append((seg_name, list(l_pos), list(r_pos)))

    max_post = max(len(l_post), len(r_post))
    for i in range(max_post):
        if i < len(l_post):
            ln, l_pos = l_post[i]
        else:
            ln = "hold"
        if i < len(r_post):
            rn, r_pos = r_post[i]
        else:
            rn = "hold"
        seg_name = ln if ln == rn else f"L:{ln}/R:{rn}"
        synced.append((seg_name, list(l_pos), list(r_pos)))
    return synced


def run_ros_flow(args: argparse.Namespace) -> int:
    try:
        import rospy
        from kuavo_msgs.msg import robotHandPosition, sensorsData
        from kuavo_msgs.srv import changeArmCtrlMode
        from sensor_msgs.msg import JointState
        from std_msgs.msg import Float64MultiArray
    except ImportError as exc:
        print(
            f"[ERROR] 缺少 ROS1 依赖（{exc}）。请在下位机执行，并先 source "
            "/opt/ros/noetic/setup.bash 与 ~/kuavo-ros-opensource/devel/setup.bash。",
            file=sys.stderr,
        )
        return 2

    speed = max(MIN_SPEED_RAD_S, min(MAX_SPEED_RAD_S, float(args.speed)))
    max_step_rad = speed / RATE_HZ
    active_arms = ("left", "right") if args.arm == "both" else (args.arm,)

    class Monitor:
        def __init__(self) -> None:
            self.q_14: list[float] | None = None
            self.sensor_ts: float = 0.0
            self.motor_errors: list[float] | None = None
            self.error_ts = 0.0
            self.failure = None

        def cb_sensors(self, msg: sensorsData) -> None:
            q = list(msg.joint_data.joint_q)
            if len(q) != 28 or not all(math.isfinite(v) for v in q):
                self.failure = "28 轴传感器反馈不完整或无效"
                return
            self.q_14 = [float(v) for v in q[12:26]]
            self.sensor_ts = time.monotonic()

        def cb_errors(self, msg: Float64MultiArray) -> None:
            self.motor_errors = [float(v) for v in msg.data]
            self.error_ts = time.monotonic()
            if len(self.motor_errors) != 28 or not all(math.isfinite(v) for v in self.motor_errors):
                self.failure = "28 路电机故障码不完整或无效"
            elif self.nonzero_faults():
                self.failure = f"检测到电机故障码：{self.nonzero_faults()}"

        def nonzero_faults(self) -> list[tuple[int, int]]:
            if self.motor_errors is None:
                return []
            return [(i, round(v)) for i, v in enumerate(self.motor_errors) if abs(v) > 0.5]

        def ensure_healthy(self) -> None:
            if rospy.is_shutdown():
                raise RuntimeError("ROS 节点已关闭")
            if self.failure:
                raise RuntimeError(self.failure)
            if self.q_14 is None or (time.monotonic() - self.sensor_ts) > SENSOR_STALE_SEC:
                raise RuntimeError("传感器 /sensors_data_raw 超时无更新，中止运动")
            if self.motor_errors is None or time.monotonic() - self.error_ts > SENSOR_STALE_SEC:
                raise RuntimeError("电机故障码超时无更新，中止运动")
            faults = self.nonzero_faults()
            if faults:
                raise RuntimeError(f"检测到电机故障码：{faults}")

        def current_lr(self) -> tuple[list[float], list[float]]:
            assert self.q_14 is not None
            q = self.q_14
            return q[:7], q[7:14]

    def make_arm_msg(q_left_rad: Sequence[float], q_right_rad: Sequence[float]) -> JointState:
        msg = JointState()
        msg.header.stamp = rospy.Time.now()
        msg.name = [f"arm_joint_{i + 1}" for i in range(14)]
        msg.position = [math.degrees(float(v)) for v in (list(q_left_rad) + list(q_right_rad))]
        return msg

    def make_hand_open_msg() -> robotHandPosition:
        msg = robotHandPosition()
        msg.left_hand_position = list(HAND_OPEN)
        msg.right_hand_position = list(HAND_OPEN)
        return msg

    rospy.init_node("kuavo_raise_arms_to_grasp", anonymous=True)
    mon = Monitor()
    rospy.Subscriber("/sensors_data_raw", sensorsData, mon.cb_sensors, queue_size=5)
    rospy.Subscriber("/sensor_data_motor/motor_error_code", Float64MultiArray, mon.cb_errors, queue_size=5)

    t0 = time.time()
    while not rospy.is_shutdown() and (mon.q_14 is None or mon.motor_errors is None):
        if mon.failure:
            print("[ERROR] " + mon.failure, file=sys.stderr)
            return 1
        if time.time() - t0 > 5.0:
            print("[ERROR] 5 秒内未收到 /sensors_data_raw 或 /sensor_data_motor/motor_error_code，请确认控制器已启动。", file=sys.stderr)
            return 1
        time.sleep(0.05)

    try:
        mon.ensure_healthy()
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    faults = mon.nonzero_faults()
    q_start_l, q_start_r = mon.current_lr()
    print(f"[CHECK] 电机故障码: {faults if faults else '无（0 故障）'}")
    print(f"[CHECK] 当前左臂 (rad): {[round(v, 3) for v in q_start_l]}")
    print(f"[CHECK] 当前右臂 (rad): {[round(v, 3) for v in q_start_r]}")
    print(f"[CHECK] 动作={args.action} | 手臂={args.arm} | 姿态={args.pose} | 速度={speed:.2f} rad/s")

    if faults:
        print(f"[ERROR] 存在非零电机故障码 {faults}，拒绝执行任何动作。", file=sys.stderr)
        return 1

    stage1_segs: list[tuple[str, list[float], list[float]]] = []
    stage2_segs: list[tuple[str, list[float], list[float]]] = []

    if args.action == "raise":
        for a in active_arms:
            qa = q_start_l if a == "left" else q_start_r
            if not is_near_rest(qa):
                print(
                    f"[ERROR] {a}臂当前不在自然垂臂起点（q={[round(v, 3) for v in qa]}）。"
                    "若手臂已举起或在任意操作位，请改用 `--action return-ready` 或 `--action return-and-lower`。",
                    file=sys.stderr,
                )
                return 1
        l_wps = [(n, get_arm_pose("left", n)) for n in build_raise_sequence(args.pose)] if "left" in active_arms else []
        r_wps = [(n, get_arm_pose("right", n)) for n in build_raise_sequence(args.pose)] if "right" in active_arms else []
        stage1_segs = _sync_dual_waypoints(l_wps, r_wps, q_start_l, q_start_r, active_arms)
    elif args.action == "return-ready":
        l_wps = plan_return_to_ready_waypoints("left", q_start_l, pose=args.pose) if "left" in active_arms else []
        r_wps = plan_return_to_ready_waypoints("right", q_start_r, pose=args.pose) if "right" in active_arms else []
        stage1_segs = _sync_dual_waypoints(l_wps, r_wps, q_start_l, q_start_r, active_arms)
    elif args.action == "return-and-lower":
        l1, l2 = plan_return_and_lower_waypoints("left", q_start_l, pose=args.pose) if "left" in active_arms else ([], [])
        r1, r2 = plan_return_and_lower_waypoints("right", q_start_r, pose=args.pose) if "right" in active_arms else ([], [])
        stage1_segs = _sync_dual_waypoints(l1, r1, q_start_l, q_start_r, active_arms)
        mid_l = stage1_segs[-1][1] if stage1_segs else list(q_start_l)
        mid_r = stage1_segs[-1][2] if stage1_segs else list(q_start_r)
        stage2_segs = _sync_dual_waypoints(l2, r2, mid_l, mid_r, active_arms)
    else:  # lower
        l_wps = plan_safe_lower_from_any_waypoints("left", q_start_l) if "left" in active_arms else []
        r_wps = plan_safe_lower_from_any_waypoints("right", q_start_r) if "right" in active_arms else []
        stage1_segs = _sync_dual_waypoints(l_wps, r_wps, q_start_l, q_start_r, active_arms)

    print(f"[PLAN] 阶段 1 序列: {' -> '.join(n for n, _, _ in stage1_segs) or '(原地)'}")
    if stage2_segs:
        print(f"[PLAN] 阶段 2 放回序列: {' -> '.join(n for n, _, _ in stage2_segs)}")
    if args.dry_run:
        print("[DRY-RUN] 只读预检通过，未切换控制模式、未下发任何运动指令。")
        return 0

    pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
    if not args.keep_hand:
        pub_hand = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=10)

    rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=5.0)
    change_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
    rate = rospy.Rate(RATE_HZ)

    cur_l, cur_r = list(q_start_l), list(q_start_r)
    for _ in range(10):
        mon.ensure_healthy()
        pub_arm.publish(make_arm_msg(cur_l, cur_r))
        if not args.keep_hand:
            pub_hand.publish(make_hand_open_msg())
        rate.sleep()

    mon.ensure_healthy()
    resp = change_mode(control_mode=2)
    if not resp.result:
        print(f"[ERROR] 切换 arm_ctrl_mode=2 失败：{resp.message}", file=sys.stderr)
        return 1
    print("[INFO] 已切换 arm_ctrl_mode=2（外部轨迹控制）", flush=True)

    def move_segment(seg_name: str, tgt_l: list[float], tgt_r: list[float]) -> None:
        nonlocal cur_l, cur_r
        dist_l = max_abs_diff(cur_l, tgt_l) if "left" in active_arms else 0.0
        dist_r = max_abs_diff(cur_r, tgt_r) if "right" in active_arms else 0.0
        dist = max(dist_l, dist_r)
        steps = max(1, math.ceil(dist / max_step_rad))
        q0_l, q0_r = list(cur_l), list(cur_r)
        seg_t0 = time.time()
        max_err = 0.0

        for i in range(1, steps + 1):
            mon.ensure_healthy()
            alpha = float(i) / float(steps)
            cmd_l = [q0 + alpha * (q1 - q0) for q0, q1 in zip(q0_l, tgt_l)] if "left" in active_arms else list(q0_l)
            cmd_r = [q0 + alpha * (q1 - q0) for q0, q1 in zip(q0_r, tgt_r)] if "right" in active_arms else list(q0_r)
            pub_arm.publish(make_arm_msg(cmd_l, cmd_r))
            rate.sleep()

            act_l, act_r = mon.current_lr()
            err = 0.0
            if "left" in active_arms:
                err = max(err, max_abs_diff(act_l, cmd_l))
            if "right" in active_arms:
                err = max(err, max_abs_diff(act_r, cmd_r))
            max_err = max(max_err, err)
            if err > MAX_TRACK_ERR_RAD:
                raise RuntimeError(f"段 {seg_name} 跟踪滞后超限（err={err:.3f} rad > {MAX_TRACK_ERR_RAD}），紧急中止！")

        settle_steps = 0
        end_err = 0.0
        for _ in range(int(SETTLE_MAX_SEC * RATE_HZ)):
            mon.ensure_healthy()
            pub_arm.publish(make_arm_msg(tgt_l, tgt_r))
            rate.sleep()
            mon.ensure_healthy()
            act_l, act_r = mon.current_lr()
            end_err = 0.0
            if "left" in active_arms:
                end_err = max(end_err, max_abs_diff(act_l, tgt_l))
            if "right" in active_arms:
                end_err = max(end_err, max_abs_diff(act_r, tgt_r))
            if end_err <= SETTLE_ERR_RAD:
                break
            settle_steps += 1
        else:
            raise RuntimeError(
                f"段 {seg_name} 到位超时，末端关节误差 {end_err:.3f} rad，停止后续段"
            )

        cur_l, cur_r = list(tgt_l), list(tgt_r)
        print(
            f"[OK] -> {seg_name:18s} | dur={time.time() - seg_t0:4.1f}s | "
            f"max_err={max_err:.3f} rad | end_err={end_err:.3f} rad | settle={settle_steps}",
            flush=True,
        )

    def execute_segments(segs: Sequence[tuple[str, list[float], list[float]]]) -> None:
        for seg_name, tl, tr in segs:
            move_segment(seg_name, tl, tr)

    def hold_current(seconds: float) -> None:
        t_hold = time.time()
        while time.time() - t_hold < max(0.0, seconds):
            mon.ensure_healthy()
            pub_arm.publish(make_arm_msg(cur_l, cur_r))
            rate.sleep()

    def restore_mode_1() -> None:
        mon.ensure_healthy()
        r = change_mode(control_mode=1)
        if not r.result:
            raise RuntimeError("控制器未确认恢复 arm_ctrl_mode=1，需现场核对")
        print("[INFO] 已恢复 arm_ctrl_mode=1", flush=True)

    try:
        if args.action == "lower":
            execute_segments(stage1_segs)
            restore_mode_1()
            print("[DONE] 手臂已安全放回自然垂臂。", flush=True)
            return 0

        if args.action == "return-and-lower":
            execute_segments(stage1_segs)
            pause_s = 0.8 if args.hold_seconds is None else max(0.0, float(args.hold_seconds))
            print(f"[READY] 已从任意位置安全回到举起准备态（pose={args.pose}），稳住 {pause_s:.1f} 秒后开始放回双手下垂…", flush=True)
            hold_current(pause_s)
            execute_segments(stage2_segs)
            restore_mode_1()
            print("[DONE] 已按「任意位置 -> 举起准备态 -> 双手自然下垂」完整安全复位并恢复 arm_ctrl_mode=1。", flush=True)
            return 0

        # raise 或 return-ready
        execute_segments(stage1_segs)
        print(f"[READY] 手臂已安全到达举起准备态（action={args.action}, pose={args.pose}, arm={args.arm}）！", flush=True)

        if args.leave_raised:
            hold_current(1.0)
            print(
                "[DONE] 已按 --leave-raised 保持当前举臂状态退出（arm_ctrl_mode=2 保持）。\n"
                "       任意操作后想回举起态再放回下垂，可运行：python3 pipeline/operate/raise_arms_to_grasp.py "
                f"--action return-and-lower --arm {args.arm}",
                flush=True,
            )
            return 0

        if args.hold_seconds is not None:
            hold_s = max(0.0, float(args.hold_seconds))
            print(f"[HOLD] 将在准备态保持 {hold_s:.1f} 秒后自动安全放回下垂（按 Ctrl+C 可提前放回）...", flush=True)
            try:
                hold_current(hold_s)
            except KeyboardInterrupt:
                print("\n[INFO] 收到 Ctrl+C，提前执行安全回垂...", flush=True)
        else:
            print("[HOLD] 手臂正稳住在抓取准备态。按 Enter（或 Ctrl+C）立即按逆序安全放回双手下垂...", flush=True)
            try:
                while not rospy.is_shutdown():
                    mon.ensure_healthy()
                    pub_arm.publish(make_arm_msg(cur_l, cur_r))
                    if sys.stdin.isatty():
                        ready_in, _, _ = select.select([sys.stdin], [], [], 0.0)
                        if ready_in:
                            sys.stdin.readline()
                            break
                    rate.sleep()
            except KeyboardInterrupt:
                print("\n[INFO] 收到 Ctrl+C，开始安全回垂...", flush=True)

        print("[INFO] 正在从举起准备态按逆序安全放回自然垂臂...", flush=True)
        def descent(arm, start):
            if arm not in active_arms:
                return []
            if args.action == "raise":
                return raise_return_waypoints(arm, start)
            return [(n, get_arm_pose(arm, n)) for n in build_lower_sequence()]

        l_down = descent("left", q_start_l)
        r_down = descent("right", q_start_r)
        execute_segments(_sync_dual_waypoints(l_down, r_down, cur_l, cur_r, active_arms))
        restore_mode_1()
        print("[DONE] 已安全放回自然垂臂并恢复 arm_ctrl_mode=1。", flush=True)
        return 0

    except Exception as exc:  # noqa: BLE001 故障时统一退出，不自动回拉或切换模式。
        print(f"[ABORT] 运动中止：{exc}", file=sys.stderr)
        print("[WARN] 已停止发送新目标，当前模式和姿态未知，请现场按原厂流程处理。", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_poses:
        print_poses_table()
        return 0
    return run_ros_flow(args)


if __name__ == "__main__":
    raise SystemExit(main())
