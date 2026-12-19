#!/usr/bin/env python3
"""Kuavo 4 Pro 真机「零侧展安全举臂至抓取准备态」专用脚本。

设计目标：
- 只做一件事：将 Kuavo 4 Pro 的左臂、右臂或双臂，按真机已验证的**零侧展纯前后平面轨迹**
  （先向后深度屈肘 `tuck_back` -> 贴身抬高越过桌面 `lift_behind` -> 高空前伸 `reach_high`
  -> 可选降至桌面上方掌心朝下抓取准备位 `pre_grasp`），平稳安全地举起到准备抓取状态；
- `--pose vla-ready` 是独立选项：过渡点相同，只把最后一段终点换成 ASPIRE 离线筛选的 VLA 准备位
  `vla_ready`（左右不镜像）。该终点仅离线验证，默认仍为 `pre-grasp`；
- 默认到位后在当前位置稳住手臂，按 `Enter` 或 `Ctrl+C` 即自动按逆序安全放回自然垂臂并恢复
  `arm_ctrl_mode = 1`；
- 也支持 `--leave-raised` 保持举臂状态退出（便于接管调试），并配套 `--action lower` 随时安全放下；
- 单文件零第三方依赖（除下位机 ROS1 标准消息外），可直接部署到下位机运行，也支持离线 `--print-poses`
  查看关键帧角度。

安全红线（不可绕过）：
1. 启动前强制检查 `/sensors_data_raw`、`/sensor_data_motor/motor_error_code`（必须 0 故障）；
2. `raise` 前强制核验目标臂处于自然垂臂安全起点，防止异常姿态下硬冲；
3. 全程锁死直腕 `j6 = j7 = 0`，最大侧展 `|y| <= 0.356 m`（适配右侧靠墙场景）；
4. 运动中实时监控传感器新鲜度、电机故障码与关节跟踪滞后误差（> 0.38 rad 立即中止）；
5. 回垂到位后自动调用 `/humanoid_change_arm_ctrl_mode` 恢复 `control_mode = 1`。
"""

from __future__ import annotations

import argparse
import math
import select
import sys
import time
from typing import Sequence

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


def max_abs_diff(a: Sequence[float], b: Sequence[float]) -> float:
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))


def is_near_rest(q_arm: Sequence[float]) -> bool:
    return all(abs(float(q)) <= tol for q, tol in zip(q_arm, START_REST_TOL_RAD))


def is_safe_to_lower_directly(q_arm: Sequence[float]) -> bool:
    """检查当前手臂是否已处于桌面上方抬起态（j1 < 0.15 且肘部弯曲 j4 < -0.60），适合走逆序安全收回。"""
    return float(q_arm[0]) < 0.15 and float(q_arm[3]) < -0.60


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
        description="Kuavo 4 Pro 真机零侧展安全举臂至抓取准备态脚本",
    )
    parser.add_argument(
        "--action",
        choices=("raise", "lower"),
        default="raise",
        help="执行动作：raise=从垂臂举起到抓取准备态（默认）；lower=从当前抬起态安全放回垂臂并恢复模式 1",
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
        help="举起到位后自动保持指定秒数再安全放回垂臂（不填则默认等待按 Enter 或 Ctrl+C 后放回）",
    )
    parser.add_argument(
        "--leave-raised",
        action="store_true",
        help="举起到位并稳住 1 秒后直接退出脚本，保持 arm_ctrl_mode=2 不放回（后续可用 --action lower 放回）",
    )
    parser.add_argument(
        "--keep-hand",
        action="store_true",
        help="不向灵巧手下发张开指令（默认举臂前会将灵巧手设为全张 [0,0,0,0,0,0]）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行只读体检（打印当前关节角、电机故障码和计划路径），不切换控制模式、不动机器人",
    )
    parser.add_argument(
        "--print-poses",
        action="store_true",
        help="纯离线打印全部关键帧角度表后退出（无需连接 ROS）",
    )
    return parser.parse_args(argv)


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

        def cb_sensors(self, msg: sensorsData) -> None:
            q = list(msg.joint_data.joint_q)
            if len(q) >= 26:
                self.q_14 = [float(v) for v in q[12:26]]
                self.sensor_ts = time.time()

        def cb_errors(self, msg: Float64MultiArray) -> None:
            self.motor_errors = [float(v) for v in msg.data]

        def nonzero_faults(self) -> list[tuple[int, int]]:
            if self.motor_errors is None:
                return []
            return [(i, int(round(v))) for i, v in enumerate(self.motor_errors) if abs(v) > 0.5]

        def ensure_healthy(self) -> None:
            if rospy.is_shutdown():
                raise RuntimeError("ROS 节点已关闭")
            if self.q_14 is None or (time.time() - self.sensor_ts) > SENSOR_STALE_SEC:
                raise RuntimeError("传感器 /sensors_data_raw 超时无更新，中止运动")
            faults = self.nonzero_faults()
            if faults:
                raise RuntimeError(f"检测到电机故障码：{faults}")

        def current_lr(self) -> tuple[list[float], list[float]]:
            assert self.q_14 is not None
            return list(self.q_14[:7]), list(self.q_14[7:14])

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
    pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
    pub_hand = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=10)

    t0 = time.time()
    while not rospy.is_shutdown() and (mon.q_14 is None or mon.motor_errors is None):
        if time.time() - t0 > 5.0:
            print("[ERROR] 5 秒内未收到 /sensors_data_raw 或 /sensor_data_motor/motor_error_code，请确认控制器已启动。", file=sys.stderr)
            return 1
        time.sleep(0.05)

    faults = mon.nonzero_faults()
    q_start_l, q_start_r = mon.current_lr()
    print(f"[CHECK] 电机故障码: {faults if faults else '无（0 故障）'}")
    print(f"[CHECK] 当前左臂 (rad): {[round(v, 3) for v in q_start_l]}")
    print(f"[CHECK] 当前右臂 (rad): {[round(v, 3) for v in q_start_r]}")
    print(f"[CHECK] 动作={args.action} | 手臂={args.arm} | 姿态={args.pose} | 速度={speed:.2f} rad/s")

    if faults:
        print(f"[ERROR] 存在非零电机故障码 {faults}，拒绝执行任何动作。", file=sys.stderr)
        return 1

    # 校验起点姿态安全性
    if args.action == "raise":
        for a in active_arms:
            qa = q_start_l if a == "left" else q_start_r
            if not is_near_rest(qa):
                print(
                    f"[ERROR] {a}臂当前不在自然垂臂起点（q={[round(v, 3) for v in qa]}）。"
                    "若手臂已举起，请先使用 `--action lower` 安全放回，或手动切回 stance。",
                    file=sys.stderr,
                )
                return 1
        seq = build_raise_sequence(args.pose)
    else:
        for a in active_arms:
            qa = q_start_l if a == "left" else q_start_r
            if is_near_rest(qa):
                print(f"[INFO] {a}臂已处于自然垂臂附近。")
            elif not is_safe_to_lower_directly(qa):
                print(
                    f"[ERROR] {a}臂当前姿态不在安全高位区（q={[round(v, 3) for v in qa]}），"
                    "为避免扫桌，拒绝自动执行 lower；请现场人工检查后恢复。",
                    file=sys.stderr,
                )
                return 1
        seq = build_lower_sequence()

    print(f"[PLAN] 目标关键帧序列: {' -> '.join(seq)}")
    if args.dry_run:
        print("[DRY-RUN] 只读预检通过，未切换控制模式、未下发任何运动指令。")
        return 0

    rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=5.0)
    change_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
    rate = rospy.Rate(RATE_HZ)

    # 先发布当前实际位置作为平滑接管起点，再切到 arm_ctrl_mode=2
    cur_l, cur_r = list(q_start_l), list(q_start_r)
    for _ in range(10):
        pub_arm.publish(make_arm_msg(cur_l, cur_r))
        if not args.keep_hand:
            pub_hand.publish(make_hand_open_msg())
        rate.sleep()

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
        steps = max(1, int(math.ceil(dist / max_step_rad)))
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
            if err > max_err:
                max_err = err
            if err > MAX_TRACK_ERR_RAD:
                raise RuntimeError(f"段 {seg_name} 跟踪滞后超限（err={err:.3f} rad > {MAX_TRACK_ERR_RAD}），紧急中止！")

        # 终点稳态收敛
        settle_steps = 0
        end_err = 0.0
        for _ in range(int(SETTLE_MAX_SEC * RATE_HZ)):
            mon.ensure_healthy()
            pub_arm.publish(make_arm_msg(tgt_l, tgt_r))
            rate.sleep()
            act_l, act_r = mon.current_lr()
            end_err = 0.0
            if "left" in active_arms:
                end_err = max(end_err, max_abs_diff(act_l, tgt_l))
            if "right" in active_arms:
                end_err = max(end_err, max_abs_diff(act_r, tgt_r))
            if end_err <= SETTLE_ERR_RAD:
                break
            settle_steps += 1

        cur_l, cur_r = list(tgt_l), list(tgt_r)
        print(
            f"[OK] -> {seg_name:12s} | dur={time.time() - seg_t0:4.1f}s | "
            f"max_err={max_err:.3f} rad | end_err={end_err:.3f} rad | settle={settle_steps}",
            flush=True,
        )

    def execute_sequence(names: Sequence[str]) -> None:
        for name in names:
            tgt_l = get_arm_pose("left", name) if "left" in active_arms else list(cur_l)
            tgt_r = get_arm_pose("right", name) if "right" in active_arms else list(cur_r)
            move_segment(name, tgt_l, tgt_r)

    def restore_mode_1() -> None:
        try:
            r = change_mode(control_mode=1)
            print(f"[INFO] 已恢复 arm_ctrl_mode=1: result={r.result}", flush=True)
        except Exception as exc:
            print(f"[WARN] 恢复 arm_ctrl_mode=1 失败：{exc}", file=sys.stderr)

    try:
        if args.action == "lower":
            execute_sequence(seq)
            restore_mode_1()
            print("[DONE] 手臂已安全放回自然垂臂。", flush=True)
            return 0

        # action == "raise"
        execute_sequence(seq)
        print(f"[READY] 手臂已安全到达抓取准备态（pose={args.pose}, arm={args.arm}）！", flush=True)

        if args.leave_raised:
            for _ in range(int(RATE_HZ)):
                mon.ensure_healthy()
                pub_arm.publish(make_arm_msg(cur_l, cur_r))
                rate.sleep()
            print(
                "[DONE] 已按 --leave-raised 保持当前举臂状态退出（arm_ctrl_mode=2 保持）。\n"
                "       需要放回时请运行：python3 pipeline/operate/raise_arms_to_grasp.py "
                f"--action lower --arm {args.arm}",
                flush=True,
            )
            return 0

        if args.hold_seconds is not None:
            hold_s = max(0.0, float(args.hold_seconds))
            print(f"[HOLD] 将在准备态保持 {hold_s:.1f} 秒后自动安全放回（按 Ctrl+C 可提前放回）...", flush=True)
            t_hold = time.time()
            try:
                while time.time() - t_hold < hold_s:
                    mon.ensure_healthy()
                    pub_arm.publish(make_arm_msg(cur_l, cur_r))
                    rate.sleep()
            except KeyboardInterrupt:
                print("\n[INFO] 收到 Ctrl+C，提前执行安全回垂...", flush=True)
        else:
            print("[HOLD] 手臂正稳住在抓取准备态。按 Enter（或 Ctrl+C）立即按原路安全放回垂臂...", flush=True)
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

        # 安全逆序放回垂臂
        print("[INFO] 正在按逆序安全放回自然垂臂...", flush=True)
        execute_sequence(build_lower_sequence())
        restore_mode_1()
        print("[DONE] 已安全放回自然垂臂并恢复 arm_ctrl_mode=1。", flush=True)
        return 0

    except Exception as exc:
        print(f"[ABORT] 运动中止：{exc}", file=sys.stderr)
        print("[WARN] 为防止盲目回拉碰桌，脚本已停止发新目标并保持现场；请先确认四周无遮挡后用 --action lower 或 H12 恢复。", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_poses:
        print_poses_table()
        return 0
    return run_ros_flow(args)


if __name__ == "__main__":
    raise SystemExit(main())
