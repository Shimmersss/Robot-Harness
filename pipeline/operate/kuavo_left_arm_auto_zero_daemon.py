#!/usr/bin/env python3
"""Kuavo 4 Pro (biped_s45) 每次开机自动左臂硬限位复零守护脚本。

运行机制（每次冷开机仅自动执行 1 次）：
1. 标志文件 /run/kuavo_left_arm_auto_zero.done 位于 tmpfs（内存盘），
   断电/重启后自动清空；同一次开机内不会重复触发，也不会导致重启死循环。
2. 刚开机处于 initial（未站立）时完全静默、不驱动任何电机；
   被动等待机器人被用户/智能体正常启动并稳定站立（双膝 35°~65° 稳定持续 5 秒、
   双臂处于自然垂臂静止态、无电机故障）后才开始检测。
3. 仅对左臂 L3（+90°）与 L5（+90° / -90°）做原地轻触机械硬限位检测
   （右臂全程锁死静止，左臂仅 L2=+14°, L4=-6° 避开躯干）：
   - 若均为 0 圈偏差：直接写入 .done 标记退出，零重启、零打扰；
   - 若检测到整数圈跳变（|k| >= 1）：自动备份并仅更新 arms_zero.yaml 中
     跳圈的左臂对应项（绝不改动右臂与头部零点），先写入 .done 标记防循环；
     若环境变量 AUTO_RESTART_STAND=1（默认开启，适用于挂吊装开机场景），
     则自动重启控制器并重新站立使新零点立即生效。
"""

from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

DONE_FLAG = Path("/run/kuavo_left_arm_auto_zero.done")
STATUS_JSON = Path("/run/kuavo_left_arm_auto_zero.json")
LOG_FILE = Path("/tmp/kuavo_left_arm_auto_zero.log")
ARMS_ZERO_PATH = Path("/home/lab/.config/lejuconfig/arms_zero.yaml")

JOINTS_ENV = os.environ.get("AUTO_ZERO_JOINTS", "L3,L5")
AUTO_RESTART_STAND = os.environ.get("AUTO_RESTART_STAND", "1").strip().lower() in ("1", "true", "yes")
SETTLE_SECONDS = float(os.environ.get("AUTO_ZERO_SETTLE_SEC", "5.0"))

LEFT_JOINT_SPECS = {
    "L3": {
        "arm_idx": 2,
        "yaml_idx": 1,
        "ratio": 36.0,
        "pos_limit_deg": 90.0,
        "neg_limit_deg": -90.0,
        "pos_target_deg": 115.0,
        "neg_target_deg": -115.0,
        "speed_dps": 16.0,
        "tau_stop": 3.5,
    },
    "L5": {
        "arm_idx": 4,
        "yaml_idx": 3,
        "ratio": 25.0,
        "pos_limit_deg": 90.0,
        "neg_limit_deg": -90.0,
        "pos_target_deg": 115.0,
        "neg_target_deg": -115.0,
        "speed_dps": 16.0,
        "tau_stop": 3.0,
    },
    "L6": {
        "arm_idx": 5,
        "yaml_idx": 4,
        "ratio": 25.0,
        "pos_limit_deg": 40.0,
        "neg_limit_deg": -75.0,
        "pos_target_deg": 60.0,
        "neg_target_deg": -95.0,
        "speed_dps": 14.0,
        "tau_stop": 3.0,
    },
    "L7": {
        "arm_idx": 6,
        "yaml_idx": 5,
        "ratio": 25.0,
        "pos_limit_deg": 40.0,
        "neg_limit_deg": -40.0,
        "pos_target_deg": 60.0,
        "neg_target_deg": -60.0,
        "speed_dps": 14.0,
        "tau_stop": 3.0,
    },
}


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("kuavo_left_arm_auto_zero")
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


def write_status(payload: dict) -> None:
    payload = dict(payload)
    payload["timestamp"] = datetime.now().isoformat(timespec="seconds")
    STATUS_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def controller_is_running() -> bool:
    rc = subprocess.run(["pgrep", "-f", "nodelet_man[a]ger"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    return rc == 0


def wait_until_standing_and_probe(logger: logging.Logger, joints: list[str]) -> dict:
    import rospy
    from sensor_msgs.msg import JointState
    from kuavo_msgs.msg import sensorsData
    from kuavo_msgs.srv import changeArmCtrlMode, getMotorZeroPoints
    from rospy.msg import AnyMsg

    logger.info("等待 ROS master 与站立控制器就绪...")
    while True:
        if DONE_FLAG.exists():
            logger.info("检测到 %s 已存在，本次开机不再重复运行。", DONE_FLAG)
            return {"skipped": True, "reason": "done_flag_exists"}
        if not controller_is_running():
            time.sleep(2.0)
            continue
        # 检查是否处于标定模式（若是 cali:=true 进程，绝不干预）
        ps_out = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        if "cali:=true" in ps_out or "cali_arm:=true" in ps_out:
            time.sleep(3.0)
            continue
        try:
            rospy.init_node("kuavo_left_arm_auto_zero", anonymous=True, disable_signals=True)
            break
        except Exception:
            time.sleep(2.0)

    latest = [None]
    latest_ts = [0.0]
    mpc_obs_ts = [0.0]

    def cb(msg):
        latest[0] = msg
        latest_ts[0] = time.time()

    def mpc_cb(_msg):
        mpc_obs_ts[0] = time.time()

    sub = rospy.Subscriber("/sensors_data_raw", sensorsData, cb, queue_size=1)
    mpc_sub = rospy.Subscriber("/humanoid_mpc_observation", AnyMsg, mpc_cb, queue_size=1)
    pub = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
    set_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
    get_zp = rospy.ServiceProxy("/hardware/get_motor_zero_points", getMotorZeroPoints)

    def get_full_deg_tau():
        m = latest[0]
        q_all = [math.degrees(x) for x in m.joint_data.joint_q]
        tau_all = [float(x) for x in m.joint_data.joint_torque]
        return q_all, tau_all

    # 等待机器人进入 stance（/humanoid_mpc_observation 活跃）且稳定站立 SETTLE_SECONDS 秒
    logger.info("控制器已运行，等待机器人进入 stance 并稳定站立 %.1f 秒后再自动验零...", SETTLE_SECONDS)
    steady_since = None
    prev_q = None
    while True:
        if DONE_FLAG.exists():
            return {"skipped": True, "reason": "done_flag_exists"}
        now = time.time()
        if (
            not controller_is_running()
            or latest[0] is None
            or (now - latest_ts[0] > 2.0)
            or (now - mpc_obs_ts[0] > 1.5)
        ):
            steady_since = None
            prev_q = None
            time.sleep(0.5)
            continue
        q_all, _ = get_full_deg_tau()
        if len(q_all) < 26:
            time.sleep(0.5)
            continue
        lknee, rknee = q_all[3], q_all[9]
        l_arm = q_all[12:19]
        standing_pose = (
            35.0 <= lknee <= 65.0
            and 35.0 <= rknee <= 65.0
            and abs(l_arm[0]) < 25.0
            and abs(l_arm[1]) < 15.0
            and abs(l_arm[2]) < 18.0
            and -45.0 <= l_arm[3] <= 5.0
            and abs(l_arm[4]) < 18.0
        )
        still = prev_q is not None and max(abs(q_all[i] - prev_q[i]) for i in range(26)) < 1.5
        prev_q = q_all[:26]
        if standing_pose and still:
            if steady_since is None:
                steady_since = time.time()
            elif time.time() - steady_since >= SETTLE_SECONDS:
                logger.info("已确认稳定站立（双膝 %.1f° / %.1f°），开始左臂单侧硬限位检测: %s", lknee, rknee, joints)
                break
        else:
            steady_since = None
        time.sleep(0.5)

    def get_arm():
        q_all, tau_all = get_full_deg_tau()
        return q_all[12:26], tau_all[12:26]

    def pub_deg(q):
        js = JointState()
        js.header.stamp = rospy.Time.now()
        js.name = [f"arm_joint_{i + 1}" for i in range(14)]
        js.position = [float(x) for x in q]
        pub.publish(js)

    def smooth_move(q_target, duration=1.6):
        q_start, _ = get_arm()
        steps = max(10, int(duration * 20))
        for k in range(1, steps + 1):
            a = 0.5 - 0.5 * math.cos(math.pi * k / steps)
            pub_deg([q_start[i] + a * (q_target[i] - q_start[i]) for i in range(14)])
            time.sleep(duration / steps)

    q_init, _ = get_arm()
    zp = list(get_zp().zero_points)
    res = set_mode(2)
    if not res.result:
        raise RuntimeError("切换手臂外部控制模式 (control_mode=2) 失败")
    time.sleep(0.3)

    q_base = list(q_init)
    q_base[0] = 5.0
    q_base[1] = 14.0
    q_base[2] = 0.0
    q_base[3] = -6.0
    q_base[4] = 0.0
    q_base[5] = 0.0
    q_base[6] = 0.0

    def touch_dir(idx, target_deg, speed_dps, tau_stop):
        cmd = list(q_base)
        q_now, _ = get_arm()
        cur = q_now[idx]
        direction = 1.0 if target_deg > cur else -1.0
        dt = 0.05
        reason = "reached_target"
        q_hit, tau_hit = cur, 0.0
        while True:
            if (direction > 0 and cur >= target_deg) or (direction < 0 and cur <= target_deg):
                cur = target_deg
                cmd[idx] = cur
                pub_deg(cmd)
                time.sleep(0.25)
                qm, tm = get_arm()
                q_hit, tau_hit = qm[idx], tm[idx]
                break
            cur += direction * speed_dps * dt
            cmd[idx] = cur
            pub_deg(cmd)
            time.sleep(dt)
            qm, tm = get_arm()
            if abs(tm[idx]) >= tau_stop:
                reason = "hard_stop_touch"
                q_hit, tau_hit = qm[idx], tm[idx]
                break
        qm, _ = get_arm()
        cmd_rel = list(q_base)
        cmd_rel[idx] = qm[idx]
        pub_deg(cmd_rel)
        time.sleep(0.1)
        smooth_move(q_base, duration=1.6)
        time.sleep(0.25)
        return {"reason": reason, "q_hit_deg": q_hit, "tau": tau_hit}

    probes = {}
    try:
        smooth_move(q_base, duration=1.8)
        time.sleep(0.3)
        for name in joints:
            sp = LEFT_JOINT_SPECS[name]
            idx = sp["arm_idx"]
            pos = touch_dir(idx, sp["pos_target_deg"], sp["speed_dps"], sp["tau_stop"])
            if pos["reason"] != "hard_stop_touch" and abs(pos["tau"]) < 2.0:
                neg = touch_dir(idx, sp["neg_target_deg"], sp["speed_dps"], sp["tau_stop"])
                ref_deg, hit, side = sp["neg_limit_deg"], neg, "neg"
            else:
                ref_deg, hit, side = sp["pos_limit_deg"], pos, "pos"
            step_deg = 360.0 / sp["ratio"]
            err_deg = hit["q_hit_deg"] - ref_deg
            turns = int(round(err_deg / step_deg))
            residual_deg = err_deg - turns * step_deg
            probes[name] = {
                "side": side,
                "ref_limit_deg": ref_deg,
                "q_hit_deg": round(hit["q_hit_deg"], 2),
                "tau": round(hit["tau"], 2),
                "reason": hit["reason"],
                "err_deg": round(err_deg, 2),
                "delta_turns": turns,
                "delta_deg": round(turns * step_deg, 3),
                "residual_deg": round(residual_deg, 2),
                "yaml_idx": sp["yaml_idx"],
                "ratio": sp["ratio"],
            }
            logger.info(
                "  %s: %s限位实测=%+.2f° (基准 %+.1f°, tau=%+.2f) -> 误差 %+.2f°, 补 %+d 圈 (残差 %+.2f°)",
                name, side, hit["q_hit_deg"], ref_deg, hit["tau"], err_deg, turns, residual_deg,
            )
    finally:
        smooth_move(q_init, duration=1.8)
        time.sleep(0.3)
        set_mode(1)
        sub.unregister()
        mpc_sub.unregister()

    return {
        "skipped": False,
        "active_left_zero_deg": [round(zp[14 + i], 4) for i in range(6)],
        "probes": probes,
    }


def patch_arms_zero(logger: logging.Logger, updates: dict) -> str:
    import yaml

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_path = ARMS_ZERO_PATH.with_name(f"arms_zero.yaml.bak_auto_zero_{ts}")
    bak_path.write_bytes(ARMS_ZERO_PATH.read_bytes())

    data = yaml.safe_load(ARMS_ZERO_PATH.read_text(encoding="utf-8"))
    vals = list(data["arms_zero_position"])
    for name, info in updates.items():
        idx = int(info["yaml_idx"])
        delta_rad = info["delta_turns"] * (2.0 * math.pi / info["ratio"])
        old_v = float(vals[idx])
        vals[idx] = old_v + delta_rad
        logger.info("更新 arms_zero[%d] (%s): %.7g -> %.7g rad (%+d 圈)", idx, name, old_v, vals[idx], info["delta_turns"])

    out_lines = ["arms_zero_position:"] + [f"  - {v:.7g}" for v in vals]
    ARMS_ZERO_PATH.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return str(bak_path)


def restart_and_stand(logger: logging.Logger) -> None:
    logger.info("AUTO_RESTART_STAND=1: 正在平滑重启控制器并重新站立使新零点生效...")
    subprocess.run(
        ["bash", "-lc", r"""
set -e
if tmux has-session -t humanoid_robot 2>/dev/null; then
  tmux send-keys -t humanoid_robot C-c
  sleep 4
  tmux kill-session -t humanoid_robot 2>/dev/null || true
else
  pkill -INT -f "load_kuavo_r[e]al.launch" 2>/dev/null || true
  sleep 4
fi
sleep 2
rm -f /tmp/kuavo_real_auto_zero_restart.log
LAUNCH_SCRIPT="
export HOME=/home/lab
export ROBOT_VERSION=45
export LD_LIBRARY_PATH=/opt/drake/lib:\$LD_LIBRARY_PATH
export PATH=/opt/drake/bin:\$PATH
export ROS_MASTER_URI=http://kuavo_master:11311
export ROS_HOSTNAME=kuavo_master
export ROS_IP=kuavo_master
source /opt/ros/noetic/setup.bash
source /home/lab/kuavo-ros-opensource/devel/setup.bash
roslaunch humanoid_controllers load_kuavo_real.launch joystick_type:=h12 start_way:=auto 2>&1 | tee /tmp/kuavo_real_auto_zero_restart.log
"
if command -v systemd-run >/dev/null 2>&1; then
  systemd-run --quiet --property=KillMode=process --unit="kuavo-controller-restarted-$(date +%s)" --description="Kuavo Real Controller (restarted by auto-zero)" \
    tmux new-session -d -s humanoid_robot "bash -lc '${LAUNCH_SCRIPT}'"
else
  tmux new-session -d -s humanoid_robot "bash -lc '${LAUNCH_SCRIPT}'"
fi
source /opt/ros/noetic/setup.bash
source /home/lab/kuavo-ros-opensource/devel/setup.bash
export ROS_MASTER_URI=http://kuavo_master:11311
for i in $(seq 1 40); do
  sleep 1
  if grep -q "ready_joint_pos_\|Moved to ready\|请调用" /tmp/kuavo_real_auto_zero_restart.log 2>/dev/null; then
    if rosservice call /hardware/get_hardware_ready "{}" 2>/dev/null | grep -q "Hardware is ready"; then
      break
    fi
  fi
done
sleep 2
rosservice call /humanoid_controller/real_initial_start "{}"
sleep 4
rosservice call /joy_node/sync_state "{}" 2>/dev/null || true
"""],
        check=True,
    )
    logger.info("重启并重新站立完成，新左臂零点已生效！")


def main() -> int:
    logger = setup_logging()
    if DONE_FLAG.exists():
        logger.info("本次开机已完成过左臂自动复零（%s 存在），直接退出。", DONE_FLAG)
        return 0

    joints = [j.strip().upper() for j in JOINTS_ENV.split(",") if j.strip() in LEFT_JOINT_SPECS]
    if not joints:
        joints = ["L3", "L5"]

    try:
        res = wait_until_standing_and_probe(logger, joints)
        if res.get("skipped"):
            return 0

        probes = res["probes"]
        updates = {k: v for k, v in probes.items() if v["delta_turns"] != 0}

        if not updates:
            DONE_FLAG.write_text("ok_zero_drift\n", encoding="utf-8")
            write_status({"state": "ok_zero_drift", "probes": probes, "restarted": False})
            logger.info("所有受检左臂关节均为 0 圈偏差，无需修改 arms_zero.yaml。")
            return 0

        bak = patch_arms_zero(logger, updates)
        # 务必先写 .done 标记再重启，防止任何情况下重复循环
        DONE_FLAG.write_text("patched\n", encoding="utf-8")
        write_status({
            "state": "patched",
            "backup": bak,
            "updates": updates,
            "probes": probes,
            "auto_restart_stand": AUTO_RESTART_STAND,
        })

        if AUTO_RESTART_STAND:
            restart_and_stand(logger)
            write_status({
                "state": "patched_and_restarted",
                "backup": bak,
                "updates": updates,
                "probes": probes,
                "restarted": True,
            })
        else:
            logger.info("AUTO_RESTART_STAND=0: 已写盘 arms_zero.yaml，下次重启控制器后生效。")
        return 0
    except Exception as exc:
        logger.exception("开机左臂自动复零异常: %s", exc)
        write_status({"state": "error", "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
