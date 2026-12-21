#!/usr/bin/env python3
"""仅左臂机械硬限位自动验零与断电跳圈恢复工具（Kuavo 4 Pro / biped_s45）。

背景：
  左臂部分锐沃电机（特别是 L3 / 0x02）在长时间断电后可能丢失多圈编码器的整数圈计数 k，
  但电机转子单圈绝对相位与机械硬限位位置保持不变。
  本工具在机器人站立状态下，保持右臂全程静止、仅让左臂垂臂微外展（L2=+14°, L4=-6°），
  对选定左臂关节（默认 L3, L5；可选加测 L6, L7）做原地慢速轻触机械硬限位探测，
  与原厂 kuavo_v45/kuavo.json 硬限位基准（L3=+90°, L5=+90°, L6=+40°, L7=+40°）比对，
  自动算出精确的整数圈跳变量 k = round((q_hit - limit_deg) / step_deg)：
    - --check（默认）：只探测并报告每个关节的实测限位角、误差与建议补圈数，不写盘；
    - --apply：备份 arms_zero.yaml，仅更新跳圈的左臂对应项（绝不改动右臂与头部零点）；
    - --apply --restart-stand：写盘后自动重启 humanoid_robot 控制器并重新站立使新零点生效。

安全说明：
  运行前必须获得现场用户同意，确认吊装/站立安全、左臂周围有约 25 cm 空间。
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "web"))
import robot_ssh  # noqa: E402


# 原厂 kuavo_v45/kuavo.json 硬限位基准与 config.yaml 减速比
# arm_idx: /kuavo_arm_traj 14 维索引 (0..6 为 L1..L7)
# yaml_idx: arms_zero.yaml 14 维索引 (0..5 为 L2..L7)
LEFT_JOINT_SPECS: dict[str, dict[str, Any]] = {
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


REMOTE_PROBE_PY = r'''
import json, math, sys, time
import rospy
from sensor_msgs.msg import JointState
from kuavo_msgs.msg import sensorsData
from kuavo_msgs.srv import changeArmCtrlMode, getMotorZeroPoints

specs = json.loads(sys.argv[1])
joints = json.loads(sys.argv[2])

rospy.init_node("left_arm_zero_restore_probe", anonymous=True)
latest_msg = [None]
rospy.Subscriber("/sensors_data_raw", sensorsData, lambda m: latest_msg.__setitem__(0, m), queue_size=1)
pub = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
set_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
get_zp = rospy.ServiceProxy("/hardware/get_motor_zero_points", getMotorZeroPoints)

t0 = time.time()
while latest_msg[0] is None and time.time() - t0 < 5.0:
    time.sleep(0.05)
if latest_msg[0] is None:
    raise RuntimeError("未收到 /sensors_data_raw，请确认控制器已启动并处于站立状态")

def get_arm():
    m = latest_msg[0]
    q = [math.degrees(m.joint_data.joint_q[12 + i]) for i in range(14)]
    tau = [float(m.joint_data.joint_torque[12 + i]) for i in range(14)]
    return q, tau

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

# 右臂严格锁定在当前站立角，左臂微外展避开躯干和大腿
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

probe_results = {}
try:
    smooth_move(q_base, duration=1.8)
    time.sleep(0.3)
    for name in joints:
        sp = specs[name]
        idx = sp["arm_idx"]
        pos = touch_dir(idx, sp["pos_target_deg"], sp["speed_dps"], sp["tau_stop"])
        # 若正向未触及实体限位（例如正偏超过 +25°），改探负向硬限位
        if pos["reason"] != "hard_stop_touch" and abs(pos["tau"]) < 2.0:
            neg = touch_dir(idx, sp["neg_target_deg"], sp["speed_dps"], sp["tau_stop"])
            ref_deg = sp["neg_limit_deg"]
            hit = neg
            side = "neg"
        else:
            ref_deg = sp["pos_limit_deg"]
            hit = pos
            side = "pos"
        step_deg = 360.0 / sp["ratio"]
        err_deg = hit["q_hit_deg"] - ref_deg
        turns = int(round(err_deg / step_deg))
        residual_deg = err_deg - turns * step_deg
        probe_results[name] = {
            "side": side,
            "ref_limit_deg": ref_deg,
            "q_hit_deg": round(hit["q_hit_deg"], 2),
            "tau": round(hit["tau"], 2),
            "reason": hit["reason"],
            "step_deg": round(step_deg, 3),
            "err_deg": round(err_deg, 2),
            "delta_turns": turns,
            "delta_deg": round(turns * step_deg, 3),
            "residual_after_fix_deg": round(residual_deg, 2),
            "yaml_idx": sp["yaml_idx"],
            "ratio": sp["ratio"],
        }
finally:
    smooth_move(q_init, duration=1.8)
    time.sleep(0.3)
    set_mode(1)

print("RESULT_JSON:" + json.dumps({
    "active_left_zero_deg": [round(zp[14 + i], 4) for i in range(6)],
    "probes": probe_results,
}, ensure_ascii=False))
'''


def load_robot_cfg() -> dict[str, Any]:
    cfg_path = REPO_ROOT / "web" / "robot.local.json"
    if not cfg_path.exists():
        raise FileNotFoundError(f"未找到机器人 SSH 配置文件: {cfg_path}")
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def run_ssh(cfg: dict[str, Any], remote_cmd: str, timeout: int = 120) -> str:
    proc = subprocess.run(
        robot_ssh.ssh_args(cfg) + [remote_cmd],
        env=robot_ssh.ssh_env(cfg),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"远端命令失败 (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def probe_left_arm(cfg: dict[str, Any], joints: list[str]) -> dict[str, Any]:
    specs_json = json.dumps({j: LEFT_JOINT_SPECS[j] for j in joints})
    joints_json = json.dumps(joints)
    remote_cmd = (
        "source /opt/ros/noetic/setup.bash && "
        "source /home/lab/kuavo-ros-opensource/devel/setup.bash && "
        "export ROS_MASTER_URI=http://kuavo_master:11311 && "
        f"python3 - {json.dumps(specs_json)} {json.dumps(joints_json)} <<'PY_EOF'\n"
        f"{REMOTE_PROBE_PY}\n"
        "PY_EOF"
    )
    out = run_ssh(cfg, remote_cmd, timeout=140)
    for line in out.splitlines():
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:"):])
    raise RuntimeError(f"未解析到探测结果，远端输出如下:\n{out}")


def apply_arms_zero_patch(cfg: dict[str, Any], updates: dict[str, dict[str, Any]]) -> str:
    payload = json.dumps(
        {
            name: {
                "yaml_idx": info["yaml_idx"],
                "delta_rad": info["delta_turns"] * (2.0 * math.pi / info["ratio"]),
            }
            for name, info in updates.items()
        }
    )
    remote_cmd = f"""set -e
TS=$(date +%Y%m%d_%H%M%S)
cp -a /home/lab/.config/lejuconfig/arms_zero.yaml "/home/lab/.config/lejuconfig/arms_zero.yaml.bak_left_restore_${{TS}}"
python3 - {json.dumps(payload)} <<'PY_PATCH'
import json, sys, yaml
updates = json.loads(sys.argv[1])
path = "/home/lab/.config/lejuconfig/arms_zero.yaml"
with open(path, "r") as f:
    data = yaml.safe_load(f)
vals = list(data["arms_zero_position"])
for name, info in updates.items():
    idx = int(info["yaml_idx"])
    vals[idx] = float(vals[idx]) + float(info["delta_rad"])
out_lines = ["arms_zero_position:"] + [f"  - {{v:.7g}}" for v in vals]
with open("/tmp/arms_zero_left_restore.yaml", "w") as f:
    f.write("\\n".join(out_lines) + "\\n")
PY_PATCH
sudo cp /tmp/arms_zero_left_restore.yaml /home/lab/.config/lejuconfig/arms_zero.yaml
diff -u "/home/lab/.config/lejuconfig/arms_zero.yaml.bak_left_restore_${{TS}}" /home/lab/.config/lejuconfig/arms_zero.yaml || true
"""
    return run_ssh(cfg, remote_cmd, timeout=30)


def restart_and_stand(cfg: dict[str, Any]) -> str:
    remote_cmd = r'''set -e
if sudo tmux has-session -t humanoid_robot 2>/dev/null; then
  sudo tmux send-keys -t humanoid_robot C-c
  sleep 4
  sudo tmux kill-session -t humanoid_robot 2>/dev/null || true
fi
sleep 2
rm -f /tmp/kuavo_real_left_restore.log
sudo tmux new-session -d -s humanoid_robot "bash -lc '
export HOME=/home/lab
export ROBOT_VERSION=45
export LD_LIBRARY_PATH=/opt/drake/lib:\$LD_LIBRARY_PATH
export PATH=/opt/drake/bin:\$PATH
export ROS_MASTER_URI=http://kuavo_master:11311
export ROS_HOSTNAME=kuavo_master
export ROS_IP=kuavo_master
source /opt/ros/noetic/setup.bash
source /home/lab/kuavo-ros-opensource/devel/setup.bash
roslaunch humanoid_controllers load_kuavo_real.launch joystick_type:=h12 start_way:=auto 2>&1 | tee /tmp/kuavo_real_left_restore.log
'"
source /opt/ros/noetic/setup.bash
source /home/lab/kuavo-ros-opensource/devel/setup.bash
export ROS_MASTER_URI=http://kuavo_master:11311
for i in $(seq 1 40); do
  sleep 1
  if grep -q "ready_joint_pos_\|Moved to ready\|请调用" /tmp/kuavo_real_left_restore.log 2>/dev/null; then
    if rosservice call /hardware/get_hardware_ready "{}" 2>/dev/null | grep -q "Hardware is ready"; then
      echo "Controller ready at ${i}s"
      break
    fi
  fi
done
sleep 2
rosservice call /humanoid_controller/real_initial_start "{}"
sleep 4
rosservice call /joy_node/sync_state "{}" 2>/dev/null || true
'''
    return run_ssh(cfg, remote_cmd, timeout=90)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="仅左臂机械硬限位自动验零与断电跳圈恢复（右臂全程静止）"
    )
    parser.add_argument(
        "--joints",
        default="L3,L5",
        help="要检测的左臂关节（逗号分隔，可选 L3,L5,L6,L7，默认 L3,L5）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="检测到整数圈跳变时自动备份并更新 arms_zero.yaml（默认仅检测不写盘）",
    )
    parser.add_argument(
        "--restart-stand",
        action="store_true",
        help="配合 --apply 使用：写盘后自动重启控制器并重新站立使新零点立即生效",
    )
    args = parser.parse_args()

    joints = [j.strip().upper() for j in args.joints.split(",") if j.strip()]
    invalid = [j for j in joints if j not in LEFT_JOINT_SPECS]
    if invalid:
        parser.error(f"不支持的关节: {invalid}，仅支持 {list(LEFT_JOINT_SPECS)}")

    cfg = load_robot_cfg()
    print(f"[left-arm-restore] 开始左臂单侧硬限位探测: {joints}（右臂保持静止）...")
    result = probe_left_arm(cfg, joints)
    probes = result["probes"]

    print("\n=== 左臂机械硬限位探测结果 ===")
    updates: dict[str, dict[str, Any]] = {}
    for name in joints:
        p = probes[name]
        status = "正常 (0 圈)" if p["delta_turns"] == 0 else f"跳变 {p['delta_turns']:+d} 圈 ({p['delta_deg']:+.2f}°)"
        print(
            f"  {name}: 实测{p['side']}限位={p['q_hit_deg']:+6.2f}° "
            f"(原厂基准 {p['ref_limit_deg']:+5.1f}°, tau={p['tau']:+.2f} N·m) -> "
            f"误差 {p['err_deg']:+6.2f}° => {status} (修正后残差 {p['residual_after_fix_deg']:+.2f}°)"
        )
        if p["delta_turns"] != 0:
            if abs(p["residual_after_fix_deg"]) > 4.5:
                print(f"    [WARN] {name} 修正后残差较大 ({p['residual_after_fix_deg']:+.2f}°)，建议现场复核！")
            updates[name] = p

    if not updates:
        print("\n所有受检左臂关节均为 0 圈误差，无需修改 arms_zero.yaml。")
        return 0

    if not args.apply:
        print("\n当前为只读探测模式（未修改文件）。确认无误后加 --apply（及可选 --restart-stand）执行写入。")
        return 0

    print("\n[left-arm-restore] 正在备份并更新 arms_zero.yaml（仅修改跳圈左臂项）...")
    diff_out = apply_arms_zero_patch(cfg, updates)
    print(diff_out)

    if args.restart_stand:
        print("[left-arm-restore] 正在重启控制器并重新站立使新零点生效...")
        print(restart_and_stand(cfg))
        print("[left-arm-restore] 完成！新零点已生效。")
    else:
        print("[left-arm-restore] arms_zero.yaml 已更新，下次重启控制器站立时自动生效（或加 --restart-stand 立即生效）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
