#!/usr/bin/env python3
"""Kuavo 4 Pro (biped_s45) 每次开机/重启控制器站立后自动低头到默认工作视角守护脚本。

设计要点：
1. 不改动 ~/kuavo-ros-opensource/ 原厂代码与 arms_zero.yaml（保持真实机械零点 0° 不变）。
2. 外层 watcher 仅按 PID 监测真实控制器进程 humanoid_sqp_mpc（几乎零 CPU/内存占用）；
   每次检测到新的控制器 PID（冷开机、遥控器起立、智能体重启或左臂自动复零后重启），
   启动短生命周期子进程 `--apply-for-pid <pid>` 接入当次 ROS master，彻底避免跨 roscore 重启的僵尸句柄。
3. 子进程严格等待机器人进入稳定站立（双膝 35°~65° 持续 HEAD_SETTLE_SEC 秒且无急停/故障），
   随后以受控角速度（默认 15°/s）平滑插值发布 `/robot_head_motion_data` 至目标姿态
   （默认 yaw=0°, pitch=+22°），全程监测头部力矩（超限立即中止保护）。
4. 每个控制器 PID 仅执行一次：完成后立即释放发布者并静默休眠，绝不与后续 ASPIRE / VR / 手动控头冲突。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

STATUS_JSON = Path("/run/kuavo_head_default_pose.json")
LOG_FILE = Path("/tmp/kuavo_head_default_pose.log")

YAW_MIN_DEG, YAW_MAX_DEG = -60.0, 60.0
PITCH_MIN_DEG, PITCH_MAX_DEG = -25.0, 28.0

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONTROLLER_GONE = 2


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def clamp_head_target(yaw_deg: float, pitch_deg: float) -> tuple[float, float]:
    yaw = max(YAW_MIN_DEG, min(YAW_MAX_DEG, float(yaw_deg)))
    pitch = max(PITCH_MIN_DEG, min(PITCH_MAX_DEG, float(pitch_deg)))
    return yaw, pitch


def load_config() -> dict[str, float]:
    yaw, pitch = clamp_head_target(
        _env_float("DEFAULT_HEAD_YAW_DEG", 0.0),
        _env_float("DEFAULT_HEAD_PITCH_DEG", 22.0),
    )
    return {
        "yaw_deg": yaw,
        "pitch_deg": pitch,
        "ramp_speed_dps": max(3.0, min(40.0, _env_float("HEAD_RAMP_SPEED_DPS", 15.0))),
        "settle_sec": max(0.5, min(20.0, _env_float("HEAD_SETTLE_SEC", 2.0))),
        "tolerance_deg": max(0.3, min(5.0, _env_float("HEAD_TOLERANCE_DEG", 1.5))),
        "max_torque_nm": max(0.8, min(3.0, _env_float("HEAD_MAX_TORQUE_NM", 2.0))),
        "poll_sec": max(0.5, min(5.0, _env_float("HEAD_POLL_SEC", 1.0))),
        "rate_hz": max(10.0, min(50.0, _env_float("HEAD_RAMP_RATE_HZ", 25.0))),
    }


def build_ramp_points(
    start_yaw: float,
    start_pitch: float,
    target_yaw: float,
    target_pitch: float,
    *,
    speed_dps: float = 15.0,
    rate_hz: float = 25.0,
) -> list[tuple[float, float]]:
    dy = float(target_yaw) - float(start_yaw)
    dp = float(target_pitch) - float(start_pitch)
    dist = max(abs(dy), abs(dp))
    if dist <= 1e-6:
        return [(float(target_yaw), float(target_pitch))]
    duration = max(0.2, dist / max(1.0, float(speed_dps)))
    steps = max(2, int(math.ceil(duration * max(5.0, float(rate_hz)))))
    points: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        alpha = i / float(steps)
        # 余弦缓入缓出，起停更柔和
        s = 0.5 * (1.0 - math.cos(math.pi * alpha))
        points.append((float(start_yaw) + dy * s, float(start_pitch) + dp * s))
    points[-1] = (float(target_yaw), float(target_pitch))
    return points


def is_standing_knees_deg(left_knee_deg: float, right_knee_deg: float) -> bool:
    return (35.0 <= left_knee_deg <= 65.0) and (35.0 <= right_knee_deg <= 65.0)


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("kuavo_head_default_pose")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def write_status(payload: dict) -> None:
    data = dict(payload)
    data["timestamp"] = datetime.now().isoformat(timespec="seconds")
    try:
        tmp = STATUS_JSON.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(STATUS_JSON)
    except OSError:
        pass


def get_controller_pid() -> Optional[int]:
    proc = subprocess.run(
        ["pgrep", "-f", "devel/lib/humanoid_interface_ros/humanoid_sqp_m[p]c"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    pids: list[int] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return min(pids) if pids else None


def pid_alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").is_dir()


def apply_default_head_for_pid(pid: int, cfg: dict[str, float], logger: logging.Logger) -> int:
    import rospy
    from kuavo_msgs.msg import robotHeadMotionData, sensorsData

    target_yaw = cfg["yaw_deg"]
    target_pitch = cfg["pitch_deg"]
    settle_sec = cfg["settle_sec"]
    tol_deg = cfg["tolerance_deg"]
    max_tau = cfg["max_torque_nm"]

    logger.info(
        "检测到新控制器 PID=%d，等待稳定站立 %.1fs 后低头至 (yaw=%.1f°, pitch=%.1f°)",
        pid,
        settle_sec,
        target_yaw,
        target_pitch,
    )
    write_status({
        "state": "waiting_stance",
        "controller_pid": pid,
        "target_deg": [target_yaw, target_pitch],
    })

    # 等待 ROS master 就绪
    master_ok = False
    while pid_alive(pid):
        try:
            rospy.get_master().getPid()
            master_ok = True
            break
        except Exception:
            time.sleep(0.5)
    if not master_ok:
        logger.info("等待 ROS master 期间控制器 PID=%d 已退出。", pid)
        return EXIT_CONTROLLER_GONE

    rospy.init_node("kuavo_head_default_pose", anonymous=True, disable_signals=True)

    latest: dict[str, object] = {"t": 0.0, "q": None, "tau": None}

    def _on_sensors(msg: sensorsData) -> None:
        q = list(msg.joint_data.joint_q)
        tau = list(getattr(msg.joint_data, "joint_torque", ()) or ())
        if len(q) >= 28:
            latest["t"] = time.monotonic()
            latest["q"] = q
            latest["tau"] = tau

    sub = rospy.Subscriber("/sensors_data_raw", sensorsData, _on_sensors, queue_size=5)
    try:
        stance_since: Optional[float] = None
        while pid_alive(pid):
            now = time.monotonic()
            q = latest["q"]
            if q is None or (now - float(latest["t"])) > 1.0:
                stance_since = None
                time.sleep(0.2)
                continue
            lk_deg = math.degrees(float(q[3]))
            rk_deg = math.degrees(float(q[9]))
            if is_standing_knees_deg(lk_deg, rk_deg):
                if stance_since is None:
                    stance_since = now
                elif (now - stance_since) >= settle_sec:
                    break
            else:
                stance_since = None
            time.sleep(0.2)

        if not pid_alive(pid):
            logger.info("等待稳定站立期间控制器 PID=%d 已退出。", pid)
            return EXIT_CONTROLLER_GONE

        q0 = latest["q"]
        assert q0 is not None
        cur_yaw = math.degrees(float(q0[26]))
        cur_pitch = math.degrees(float(q0[27]))
        err_yaw = abs(cur_yaw - target_yaw)
        err_pitch = abs(cur_pitch - target_pitch)

        if err_yaw <= tol_deg and err_pitch <= tol_deg:
            logger.info(
                "PID=%d 站立后头部已在目标附近 (实测 [%.2f°, %.2f°]，目标 [%.1f°, %.1f°])，无需动作。",
                pid,
                cur_yaw,
                cur_pitch,
                target_yaw,
                target_pitch,
            )
            write_status({
                "state": "already_at_target",
                "controller_pid": pid,
                "target_deg": [target_yaw, target_pitch],
                "actual_deg": [round(cur_yaw, 2), round(cur_pitch, 2)],
                "moved": False,
            })
            return EXIT_OK

        pub = rospy.Publisher("/robot_head_motion_data", robotHeadMotionData, queue_size=1)
        time.sleep(0.35)

        pts = build_ramp_points(
            cur_yaw,
            cur_pitch,
            target_yaw,
            target_pitch,
            speed_dps=cfg["ramp_speed_dps"],
            rate_hz=cfg["rate_hz"],
        )
        dt = 1.0 / cfg["rate_hz"]
        logger.info(
            "PID=%d 稳定站立已确认，开始平滑调整头姿：[%.2f°, %.2f°] -> [%.1f°, %.1f°] (%d 步)",
            pid,
            cur_yaw,
            cur_pitch,
            target_yaw,
            target_pitch,
            len(pts),
        )
        aborted_torque = False
        peak_tau = [0.0, 0.0]
        for y_cmd, p_cmd in pts:
            if not pid_alive(pid):
                logger.warning("调整头姿期间控制器 PID=%d 退出。", pid)
                return EXIT_CONTROLLER_GONE
            tau_now = latest["tau"]
            if tau_now is not None and len(tau_now) >= 28:
                ty = abs(float(tau_now[26]))
                tp = abs(float(tau_now[27]))
                peak_tau[0] = max(peak_tau[0], ty)
                peak_tau[1] = max(peak_tau[1], tp)
                if ty > max_tau or tp > max_tau:
                    aborted_torque = True
                    q_hold = latest["q"]
                    if q_hold is not None:
                        hold_msg = robotHeadMotionData(
                            joint_data=[math.degrees(float(q_hold[26])), math.degrees(float(q_hold[27]))]
                        )
                        pub.publish(hold_msg)
                    logger.warning(
                        "头部力矩超限 (|tau|=[%.2f, %.2f] > %.2f N·m)，立即停止插值保护！",
                        ty,
                        tp,
                        max_tau,
                    )
                    break
            pub.publish(robotHeadMotionData(joint_data=[float(y_cmd), float(p_cmd)]))
            time.sleep(dt)

        if not aborted_torque:
            for _ in range(8):
                pub.publish(robotHeadMotionData(joint_data=[float(target_yaw), float(target_pitch)]))
                time.sleep(0.05)

        time.sleep(0.3)
        qf = latest["q"] or q0
        tauf = latest["tau"] or [0.0] * 28
        fin_yaw = math.degrees(float(qf[26]))
        fin_pitch = math.degrees(float(qf[27]))
        fin_tau = [round(float(tauf[26]), 3), round(float(tauf[27]), 3)]

        state = "aborted_torque" if aborted_torque else "applied"
        logger.info(
            "PID=%d 默认头姿结束 (%s)：实测 [%.2f°, %.2f°]，保持力矩 %s N·m，峰值力矩 [%.2f, %.2f] N·m。",
            pid,
            state,
            fin_yaw,
            fin_pitch,
            fin_tau,
            peak_tau[0],
            peak_tau[1],
        )
        write_status({
            "state": state,
            "controller_pid": pid,
            "target_deg": [target_yaw, target_pitch],
            "start_deg": [round(cur_yaw, 2), round(cur_pitch, 2)],
            "actual_deg": [round(fin_yaw, 2), round(fin_pitch, 2)],
            "hold_torque_nm": fin_tau,
            "peak_torque_nm": [round(peak_tau[0], 3), round(peak_tau[1], 3)],
            "moved": True,
        })
        pub.unregister()
        return EXIT_OK
    finally:
        sub.unregister()
        try:
            rospy.signal_shutdown("kuavo_head_default_pose_done")
        except Exception:
            pass


def watch_loop(cfg: dict[str, float], logger: logging.Logger) -> int:
    logger.info(
        "启动 Kuavo 开机默认头姿守护进程：目标=(yaw=%.1f°, pitch=%.1f°), 站稳等待=%.1fs, 速度=%.1f°/s",
        cfg["yaw_deg"],
        cfg["pitch_deg"],
        cfg["settle_sec"],
        cfg["ramp_speed_dps"],
    )
    write_status({
        "state": "watching",
        "target_deg": [cfg["yaw_deg"], cfg["pitch_deg"]],
    })

    handled_pid: Optional[int] = None
    attempts_for_pid: dict[int, int] = {}

    while True:
        pid = get_controller_pid()
        if pid is None:
            if handled_pid is not None:
                logger.info("控制器 PID=%d 已退出，恢复待命监听下次启动。", handled_pid)
                handled_pid = None
                attempts_for_pid.clear()
                write_status({
                    "state": "watching",
                    "target_deg": [cfg["yaw_deg"], cfg["pitch_deg"]],
                })
            time.sleep(cfg["poll_sec"])
            continue

        if pid == handled_pid:
            time.sleep(cfg["poll_sec"])
            continue

        tries = attempts_for_pid.get(pid, 0) + 1
        attempts_for_pid[pid] = tries
        rc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--apply-for-pid", str(pid)],
            check=False,
        ).returncode
        if rc == EXIT_OK:
            handled_pid = pid
        elif rc == EXIT_CONTROLLER_GONE:
            handled_pid = None
            attempts_for_pid.pop(pid, None)
        else:
            logger.warning("PID=%d 应用默认头姿失败 (exit=%d, 第 %d 次)", pid, rc, tries)
            if tries >= 3:
                logger.error("PID=%d 连续 3 次失败，本次控制器周期不再重试。", pid)
                handled_pid = pid
            else:
                time.sleep(3.0)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Kuavo 开机默认低头守护进程")
    parser.add_argument("--apply-for-pid", type=int, default=None, help="内部参数：为指定控制器 PID 执行一次默认头姿")
    args = parser.parse_args(argv)

    cfg = load_config()
    logger = setup_logging()
    try:
        if args.apply_for_pid is not None:
            return apply_default_head_for_pid(args.apply_for_pid, cfg, logger)
        return watch_loop(cfg, logger)
    except KeyboardInterrupt:
        return EXIT_OK
    except Exception as exc:
        logger.exception("默认头姿守护异常: %s", exc)
        write_status({"state": "error", "error": str(exc)})
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
