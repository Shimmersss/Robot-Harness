#!/usr/bin/env python3
"""Kuavo 4 Pro 真机 ASPIRE SSH 执行后端与独立 CLI 入口。

职责：
- 封装免密 SSH（支持复用 `web/robot_ssh.py` 生成的 `ssh_args`，或通过 `--ssh user@host` 传入，绝不硬编码 IP/密码）；
- 在下位机执行三类标准操作：
  1. `capture_scene`：纯只读健康体检（28 轴状态、电机故障码、双灵巧手）+ 头部 RGB-D 抓拍（零运动）；
  2. `execute_grasp_plan`：执行经过本地物理护栏校验的通用原语计划（`pick_and_place` / `pinch_and_fold` / `smooth_press`），
     实时监控故障码与跟踪误差、采集头部关键帧与腕部抓取特写并拼装 6 格过程图、安全回垂并恢复 `arm_ctrl_mode = 1`；
  3. `run_bimanual_calibration`：执行 6 点直腕高空双臂手眼联合标定采图并回传。
- 同时提供独立命令行入口，脱离 Web 也可直接驱动多模态 DeepSeek-V4.1-Flash 闭环。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Any, Callable, Sequence
import zlib

import numpy as np
from PIL import Image, ImageDraw

from pipeline.aspire.handeye_calibration import (
    DEFAULT_CAMERA_CAL_PATH,
    DEFAULT_HAND_CAL_PATH,
    build_bimanual_calibration_plan,
    solve_bimanual_calibration_from_dir,
)
from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver
from pipeline.aspire.camera_timing import CAMERA_TIMING_SOURCE
from pipeline.aspire.capture_checks import SENSOR_SOURCE
from pipeline.aspire.worktable import WORKTABLE_SOURCE
from pipeline.aspire.real_agent_loop import (
    GENERAL_TASK_PRESETS,
    run_general_multimodal_aspire_loop,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROBOT_XML = ROOT / ".venv/kuavo-assets/xml/biped_s45.xml"
DEFAULT_HAND_XML = ROOT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"

# 下位机纯只读体检 + 头部 RGB-D 采图脚本（零运动、不切模式）
REMOTE_CAPTURE_SCRIPT = CAMERA_TIMING_SOURCE + SENSOR_SOURCE + WORKTABLE_SOURCE + r"""
import base64, io, json, os, sys
import numpy as np
import rospy
from sensor_msgs.msg import CompressedImage, Image, CameraInfo, JointState
from std_msgs.msg import Float64MultiArray
from kuavo_msgs.msg import sensorsData

rospy.init_node("aspire_real_capture", anonymous=True)

finish_tf = collect_table_tf(rospy)
packets, timing = timed_snapshot(rospy, sensorsData, Float64MultiArray, JointState, CompressedImage, Image, CameraInfo)
out = sensor_summary(packets, timing)
out["table_tf"] = finish_tf(timing.get("joint_stamp"))
rgb = packets.get("head") if out["has_rgb"] else None
dep = packets.get("depth") if out["has_depth"] else None
cinfo = packets.get("cinfo")
out["has_cinfo"] = cinfo is not None
di = packets.get("depth_info")
if di is not None:
    out["depth_info"] = dict(K=list(di.K), D=list(di.D), model=di.distortion_model, width=di.width, height=di.height)
if rgb is not None:
    out["rgb_b64"] = base64.b64encode(bytes(rgb.data)).decode("ascii")
if dep is not None:
    arr = np.frombuffer(dep.data, dtype=np.uint16).reshape(dep.height, dep.width)
    buf = io.BytesIO()
    np.save(buf, arr)
    out["depth_npy_b64"] = base64.b64encode(buf.getvalue()).decode("ascii")
    out["depth_shape"] = [int(dep.height), int(dep.width)]
if cinfo is not None:
    out["camera_info"] = {"K": list(cinfo.K), "width": int(cinfo.width), "height": int(cinfo.height)}


print("__ASPIRE_JSON__" + json.dumps(out, ensure_ascii=False), flush=True)
sys.stderr.flush()
try:
    rospy.signal_shutdown("done")
except Exception:
    pass
os._exit(0)
"""

# 下位机通用原语安全执行器（从 stdin 读取 plan_json，实时故障/跟踪滞后急停，安全回垂并恢复 mode=1）
REMOTE_EXECUTE_SCRIPT = r"""
import base64, json, math, os, sys, time
import numpy as np
import rospy
from kuavo_msgs.msg import robotHandPosition, sensorsData
from kuavo_msgs.srv import changeArmCtrlMode
from sensor_msgs.msg import CompressedImage, JointState
from std_msgs.msg import Float64MultiArray

plan = json.loads(sys.stdin.read())
arm = plan["arm"]
is_left = (arm == "left")
primitive = plan.get("primitive", "pick_and_place")
HAND_OPEN = [int(v) for v in plan.get("hand_open", [0, 0, 0, 0, 0, 0])]
HAND_OPPOSE = [int(v) for v in plan.get("hand_oppose", [0, 100, 0, 0, 0, 0])]
HAND_PINCH = [int(v) for v in plan.get("hand_pinch", [100, 100, 100, 100, 100, 100])]

RATE_HZ = 20.0
SPEED_RAD_S = float(plan.get("speed_rad_s", 0.16))
MAX_STEP = max(0.05, min(0.24, SPEED_RAD_S)) / RATE_HZ
MAX_TRACK_ERR = 0.40
SETTLE_ERR = 0.16
SETTLE_STEPS = 40

class Monitor:
    def __init__(self):
        self.q_14 = None
        self.ts = 0.0
        self.errors = None
        self.hand_12 = None
        self.head_jpg = None
        self.lw_jpg = None  # ROS /left_wrist_camera = physical RIGHT wrist
        self.rw_jpg = None  # ROS /right_wrist_camera = physical LEFT wrist

    def cb_sd(self, msg):
        q = list(msg.joint_data.joint_q)
        if len(q) >= 26:
            self.q_14 = [float(v) for v in q[12:26]]
            self.ts = time.time()

    def cb_err(self, msg):
        self.errors = [float(v) for v in msg.data]

    def cb_hand(self, msg):
        if len(msg.position) >= 12:
            self.hand_12 = [float(v) for v in msg.position[:12]]

    def cb_head(self, msg):
        self.head_jpg = bytes(msg.data)

    def cb_lw(self, msg):
        self.lw_jpg = bytes(msg.data)

    def cb_rw(self, msg):
        self.rw_jpg = bytes(msg.data)

    def ensure_ok(self):
        if rospy.is_shutdown():
            raise RuntimeError("ROS 节点已关闭")
        if self.q_14 is None or (time.time() - self.ts) > 1.0:
            raise RuntimeError("/sensors_data_raw 超时无更新")
        if self.errors is not None:
            faults = [(i, int(round(v))) for i, v in enumerate(self.errors) if abs(v) > 0.5]
            if faults:
                raise RuntimeError(f"检测到电机故障码：{faults}")

def make_arm_msg(ql, qr):
    msg = JointState()
    msg.header.stamp = rospy.Time.now()
    msg.name = [f"arm_joint_{i + 1}" for i in range(14)]
    msg.position = [math.degrees(float(v)) for v in (list(ql) + list(qr))]
    return msg

def make_hand_swapped(phys_left_6, phys_right_6):
    msg = robotHandPosition()
    msg.left_hand_position = [int(max(0, min(100, round(v)))) for v in phys_right_6]
    msg.right_hand_position = [int(max(0, min(100, round(v)))) for v in phys_left_6]
    return msg

def max_diff(a, b):
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))

rospy.init_node("aspire_real_execute", anonymous=True)
mon = Monitor()
rospy.Subscriber("/sensors_data_raw", sensorsData, mon.cb_sd, queue_size=5)
rospy.Subscriber("/sensor_data_motor/motor_error_code", Float64MultiArray, mon.cb_err, queue_size=5)
rospy.Subscriber("/dexhand/state", JointState, mon.cb_hand, queue_size=5)
rospy.Subscriber("/head_camera/color/image_raw/compressed", CompressedImage, mon.cb_head, queue_size=1)
rospy.Subscriber("/left_wrist_camera/color/image_raw/compressed", CompressedImage, mon.cb_lw, queue_size=1)
rospy.Subscriber("/right_wrist_camera/color/image_raw/compressed", CompressedImage, mon.cb_rw, queue_size=1)
pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
pub_hand = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=10)

t0 = time.time()
while not rospy.is_shutdown() and (mon.q_14 is None or mon.errors is None):
    if time.time() - t0 > 5.0:
        raise RuntimeError("5 秒内未收到传感器或电机故障码话题")
    time.sleep(0.05)

mon.ensure_ok()
q_start_l, q_start_r = list(mon.q_14[:7]), list(mon.q_14[7:14])
tol = [0.42, 0.35, 0.35, 0.65, 0.40, 0.35, 0.35]
active_start = q_start_l if is_left else q_start_r
if not all(abs(q) <= t for q, t in zip(active_start, tol)):
    raise RuntimeError(f"{arm}臂起点不在安全垂臂范围内：{active_start}")

rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=5.0)
change_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
rate = rospy.Rate(RATE_HZ)

for _ in range(10):
    pub_arm.publish(make_arm_msg(q_start_l, q_start_r))
    pub_hand.publish(make_hand_swapped(HAND_OPEN, HAND_OPEN))
    rate.sleep()

resp = change_mode(control_mode=2)
if not resp.result:
    raise RuntimeError(f"切换 arm_ctrl_mode=2 失败：{resp.message}")

def phys_hand_fb():
    if mon.hand_12 is None:
        return None
    return [round(v, 1) for v in (mon.hand_12[6:12] if is_left else mon.hand_12[0:6])]

def active_wrist_jpg():
    return mon.rw_jpg if is_left else mon.lw_jpg

def send_targets(hl, hr, hand):
    # 每拍都发手指目标：录包转换会丢掉前后 0.1 秒内没有手指指令的帧
    pub_hand.publish(make_hand_swapped(hand, HAND_OPEN) if is_left else make_hand_swapped(HAND_OPEN, hand))
    pub_arm.publish(make_arm_msg(hl, hr))

def ramp_hand(hl, hr, cur_h, tgt_h, dur_s):
    steps = max(1, int(round(dur_s * RATE_HZ)))
    for i in range(1, steps + 1):
        mon.ensure_ok()
        a = float(i) / float(steps)
        cmd = [c + a * (t - c) for c, t in zip(cur_h, tgt_h)]
        send_targets(hl, hr, cmd)
        rate.sleep()
    return list(tgt_h)

snaps = {}
def capture(key, raw_bytes):
    if raw_bytes:
        snaps[key] = base64.b64encode(raw_bytes).decode("ascii")

report = {
    "ok": False,
    "arm": arm,
    "primitive": primitive,
    "segments": [],
    "hand_events": [],
    "arm_ctrl_mode_restored": False,
}

keyframes = [(n, list(q)) for n, q in plan["keyframes"]]
if keyframes:
    keyframes[0] = (keyframes[0][0], list(active_start))
    keyframes[-1] = (keyframes[-1][0], list(active_start))

cur_q = list(active_start)
cur_h = list(HAND_OPEN)
try:
    for idx in range(len(keyframes) - 1):
        n0, _ = keyframes[idx]
        n1, q1 = keyframes[idx + 1]
        dist = max_diff(cur_q, q1)
        steps = max(1, int(math.ceil(dist / MAX_STEP)))
        q0 = list(cur_q)
        seg_t0 = time.time()
        max_e = 0.0
        for s in range(1, steps + 1):
            mon.ensure_ok()
            a = float(s) / float(steps)
            cmd = [a0 + a * (a1 - a0) for a0, a1 in zip(q0, q1)]
            hl, hr = (cmd, q_start_r) if is_left else (q_start_l, cmd)
            send_targets(hl, hr, cur_h)
            rate.sleep()
            act = mon.q_14[:7] if is_left else mon.q_14[7:14]
            e = max_diff(act, cmd)
            if e > max_e:
                max_e = e
            if e > MAX_TRACK_ERR:
                raise RuntimeError(f"段 {n0}->{n1} 跟踪滞后超限 ({e:.3f} > {MAX_TRACK_ERR})")

        settle = 0
        end_e = 0.0
        hl, hr = (q1, q_start_r) if is_left else (q_start_l, q1)
        for _ in range(SETTLE_STEPS):
            mon.ensure_ok()
            send_targets(hl, hr, cur_h)
            rate.sleep()
            act = mon.q_14[:7] if is_left else mon.q_14[7:14]
            end_e = max_diff(act, q1)
            if end_e <= SETTLE_ERR:
                break
            settle += 1

        cur_q = list(q1)
        report["segments"].append({
            "name": f"{n0}->{n1}",
            "dur_s": round(time.time() - seg_t0, 2),
            "max_err": round(max_e, 4),
            "end_err": round(end_e, 4),
            "settle": settle,
        })

        if n1 == "pre_grasp":
            for _ in range(6):
                send_targets(hl, hr, HAND_OPEN)
                rate.sleep()
            capture("pre_grasp_head", mon.head_jpg)
            capture("pre_grasp_wrist", active_wrist_jpg())
            report["hand_events"].append({"at": n1, "cmd": list(HAND_OPEN), "fb": phys_hand_fb()})
        elif n1 == "grasp":
            if primitive != "smooth_press":
                cur_h = ramp_hand(hl, hr, cur_h, HAND_OPPOSE, 0.5)
                cur_h = ramp_hand(hl, hr, cur_h, HAND_PINCH, 1.0)
            for _ in range(8):
                send_targets(hl, hr, cur_h)
                rate.sleep()
            capture("at_grasp_head", mon.head_jpg)
            capture("at_grasp_wrist", active_wrist_jpg())
            report["hand_events"].append({"at": n1, "cmd": list(cur_h), "fb": phys_hand_fb()})
        elif n1 == "lift_post_grasp":
            for _ in range(6):
                send_targets(hl, hr, cur_h)
                rate.sleep()
            capture("lifted_head", mon.head_jpg)
            report["hand_events"].append({"at": n1, "cmd": list(cur_h), "fb": phys_hand_fb()})
        elif n1 == "drop_in_box":
            cur_h = ramp_hand(hl, hr, cur_h, HAND_OPEN, 0.8)
            for _ in range(8):
                send_targets(hl, hr, HAND_OPEN)
                rate.sleep()
            capture("dropped_head", mon.head_jpg)
            report["hand_events"].append({"at": n1, "cmd": list(HAND_OPEN), "fb": phys_hand_fb()})

    for _ in range(6):
        rate.sleep()
    capture("final_head", mon.head_jpg)
    r_back = change_mode(control_mode=1)
    report["arm_ctrl_mode_restored"] = bool(r_back.result)
    report["ok"] = True
except Exception as exc:
    report["error"] = str(exc)

report["snaps"] = snaps
print("__ASPIRE_JSON__" + json.dumps(report, ensure_ascii=False), flush=True)
sys.stderr.flush()
try:
    rospy.signal_shutdown("done")
except Exception:
    pass
os._exit(0)
"""


# 下位机 L2 通用多步双臂 action_program_v1 安全执行器
REMOTE_EXECUTE_PROGRAM_SCRIPT = r"""
import base64, json, math, os, sys, time
import rospy
from kuavo_msgs.msg import robotHandPosition, sensorsData
from kuavo_msgs.srv import changeArmCtrlMode
from sensor_msgs.msg import CompressedImage, JointState
from std_msgs.msg import Float64MultiArray

prog = json.loads(sys.stdin.read())
steps_cfg = prog["steps"]
arms_used = prog.get("arms_used") or ["right"]
RATE_HZ = 20.0
MAX_TRACK_ERR = 0.40
SETTLE_ERR = 0.05
SETTLE_STEPS = 50
HAND_OPEN = [0, 0, 0, 0, 0, 0]

class Monitor:
    def __init__(self):
        self.q_14 = None
        self.ts = 0.0
        self.errors = None
        self.hand_12 = None
        self.head_jpg = None
        self.lw_jpg = None  # ROS /left_wrist_camera = physical RIGHT wrist
        self.rw_jpg = None  # ROS /right_wrist_camera = physical LEFT wrist

    def cb_sd(self, msg):
        q = list(msg.joint_data.joint_q)
        if len(q) >= 26:
            self.q_14 = [float(v) for v in q[12:26]]
            self.ts = time.time()

    def cb_err(self, msg):
        self.errors = [float(v) for v in msg.data]

    def cb_hand(self, msg):
        if len(msg.position) >= 12:
            self.hand_12 = [float(v) for v in msg.position[:12]]

    def cb_head(self, msg):
        self.head_jpg = bytes(msg.data)

    def cb_lw(self, msg):
        self.lw_jpg = bytes(msg.data)

    def cb_rw(self, msg):
        self.rw_jpg = bytes(msg.data)

    def ensure_ok(self):
        if rospy.is_shutdown():
            raise RuntimeError("ROS 节点已关闭")
        if self.q_14 is None or (time.time() - self.ts) > 1.0:
            raise RuntimeError("/sensors_data_raw 超时无更新")
        if self.errors is not None:
            faults = [(i, int(round(v))) for i, v in enumerate(self.errors) if abs(v) > 0.5]
            if faults:
                raise RuntimeError(f"检测到电机故障码：{faults}")

def make_arm_msg(ql, qr):
    msg = JointState()
    msg.header.stamp = rospy.Time.now()
    msg.name = [f"arm_joint_{i + 1}" for i in range(14)]
    msg.position = [math.degrees(float(v)) for v in (list(ql) + list(qr))]
    return msg

def make_hand_swapped(phys_left_6, phys_right_6):
    msg = robotHandPosition()
    msg.left_hand_position = [int(max(0, min(100, round(v)))) for v in phys_right_6]
    msg.right_hand_position = [int(max(0, min(100, round(v)))) for v in phys_left_6]
    return msg

def max_diff(a, b):
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))

rospy.init_node("aspire_real_execute_l2", anonymous=True)
mon = Monitor()
rospy.Subscriber("/sensors_data_raw", sensorsData, mon.cb_sd, queue_size=5)
rospy.Subscriber("/sensor_data_motor/motor_error_code", Float64MultiArray, mon.cb_err, queue_size=5)
rospy.Subscriber("/dexhand/state", JointState, mon.cb_hand, queue_size=5)
rospy.Subscriber("/head_camera/color/image_raw/compressed", CompressedImage, mon.cb_head, queue_size=1)
rospy.Subscriber("/left_wrist_camera/color/image_raw/compressed", CompressedImage, mon.cb_lw, queue_size=1)
rospy.Subscriber("/right_wrist_camera/color/image_raw/compressed", CompressedImage, mon.cb_rw, queue_size=1)
pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
pub_hand = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=10)

t0 = time.time()
while not rospy.is_shutdown() and (mon.q_14 is None or mon.errors is None):
    if time.time() - t0 > 5.0:
        raise RuntimeError("5 秒内未收到传感器或电机故障码话题")
    time.sleep(0.05)

mon.ensure_ok()
q_start = {"left": list(mon.q_14[:7]), "right": list(mon.q_14[7:14])}
tol = [0.42, 0.35, 0.35, 0.65, 0.40, 0.35, 0.35]
for a in arms_used:
    if not all(abs(q) <= t for q, t in zip(q_start[a], tol)):
        raise RuntimeError(f"{a}臂起点不在安全垂臂范围内：{q_start[a]}")

rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=5.0)
change_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
rate = rospy.Rate(RATE_HZ)

cur_q = {"left": list(q_start["left"]), "right": list(q_start["right"])}
cur_h = {"left": list(HAND_OPEN), "right": list(HAND_OPEN)}

def send_targets():
    # 每拍都发手指目标：录包转换会丢掉前后 0.1 秒内没有手指指令的帧
    pub_hand.publish(make_hand_swapped(cur_h["left"], cur_h["right"]))
    pub_arm.publish(make_arm_msg(cur_q["left"], cur_q["right"]))

for _ in range(10):
    send_targets()
    rate.sleep()

resp = change_mode(control_mode=2)
if not resp.result:
    raise RuntimeError(f"切换 arm_ctrl_mode=2 失败：{resp.message}")

def phys_hand_fb(arm):
    if mon.hand_12 is None:
        return None
    return [round(v, 1) for v in (mon.hand_12[6:12] if arm == "left" else mon.hand_12[0:6])]

def wrist_jpg(arm):
    return mon.rw_jpg if arm == "left" else mon.lw_jpg

def is_flexion_close(h):
    # 排除 index=1（拇指对掌 CMC 通道），防止 [0,100,0,0,0,0] 对掌/松手被误判成手指闭合
    return max(h[0], h[2], h[3], h[4], h[5]) >= 60

snaps = {}
head_frames = []
grasp_wrist_locked = False
report = {
    "ok": False,
    "program_type": "action_program_v1",
    "arms_used": arms_used,
    "segments": [],
    "hand_events": [],
    "arm_ctrl_mode_restored": False,
}

def push_head_snap(label, arm_name="", is_grasp_close=False):
    if mon.head_jpg and len(head_frames) < 12:
        head_frames.append({
            "tag": str(label),
            "arm": str(arm_name),
            "is_grasp_close": bool(is_grasp_close),
            "b64": base64.b64encode(mon.head_jpg).decode("ascii"),
        })

try:
    for idx, st in enumerate(steps_cfg):
        stype = st["type"]
        tag = str(st.get("tag") or f"s{idx+1}")
        if stype == "move":
            a = st["arm"]
            tgt = list(q_start[a]) if tag == "rest" else [float(v) for v in st["q"]]
            spd = max(0.06, min(0.35, float(st.get("speed_rad_s", 0.16))))
            max_step = spd / RATE_HZ
            q0 = list(cur_q[a])
            dist = max_diff(q0, tgt)
            n_steps = max(1, int(math.ceil(dist / max_step)))
            seg_t0 = time.time()
            max_e = 0.0
            for s in range(1, n_steps + 1):
                mon.ensure_ok()
                alpha = float(s) / float(n_steps)
                cmd = [x0 + alpha * (x1 - x0) for x0, x1 in zip(q0, tgt)]
                cur_q[a] = cmd
                send_targets()
                rate.sleep()
                act = mon.q_14[:7] if a == "left" else mon.q_14[7:14]
                e = max_diff(act, cmd)
                if e > max_e:
                    max_e = e
                if e > MAX_TRACK_ERR:
                    raise RuntimeError(f"步 {tag}({a}) 跟踪滞后超限 ({e:.3f} > {MAX_TRACK_ERR})")
            settle = 0
            end_e = 0.0
            prev_e = 999.0
            flat_ticks = 0
            is_work_seg = tag not in ("tuck_back", "lift_behind", "reach_high", "reach_high_ret", "lift_behind_ret", "tuck_back_ret", "rest")
            trim = [0.0] * 7
            cur_q[a] = list(tgt)
            act = mon.q_14[:7] if a == "left" else mon.q_14[7:14]
            settle_tol = 0.025 if is_work_seg else SETTLE_ERR
            for _ in range(SETTLE_STEPS):
                mon.ensure_ok()
                if is_work_seg and settle >= 6:
                    # 有界积分微调（±0.08 rad 内，仅 j1..j5，锁死手腕 j6/j7）：消除重力/静摩擦滞后导致的 1–2 cm 悬空偏差
                    for ji in range(5):
                        err_j = act[ji] - tgt[ji]
                        if abs(err_j) > 0.008:
                            trim[ji] = max(-0.08, min(0.08, trim[ji] - 0.16 * err_j))
                    cur_q[a] = [tgt[ji] + trim[ji] for ji in range(7)]
                send_targets()
                rate.sleep()
                act = mon.q_14[:7] if a == "left" else mon.q_14[7:14]
                end_e = max_diff(act, tgt)
                settle += 1
                if end_e <= settle_tol:
                    break
                if abs(end_e - prev_e) < 0.0020:
                    flat_ticks += 1
                else:
                    flat_ticks = 0
                prev_e = end_e
                if settle >= (26 if is_work_seg else 14) and flat_ticks >= 10:
                    break
            seg_rec = {
                "name": f"{a}:{tag}",
                "dur_s": round(time.time() - seg_t0, 2),
                "max_err": round(max_e, 4),
                "end_err": round(end_e, 4),
                "settle": settle,
            }
            if is_work_seg:
                seg_rec["q_actual"] = [round(float(v), 4) for v in act]
                seg_rec["q_err"] = [round(float(x - y), 4) for x, y in zip(act, tgt)]
                seg_rec["q_trim"] = [round(float(v), 4) for v in trim[:5]]
            report["segments"].append(seg_rec)
            if is_flexion_close(cur_h[a]) and is_work_seg:
                report["hand_events"].append({"at": f"after_{tag}", "arm": a, "cmd": list(cur_h[a]), "fb": phys_hand_fb(a)})
            if st.get("snap_camera"):
                for _ in range(5):
                    send_targets()
                    rate.sleep()
                push_head_snap(tag, a, is_grasp_close=False)
                if not grasp_wrist_locked and "at_grasp_wrist" not in snaps and wrist_jpg(a):
                    snaps["at_grasp_wrist"] = base64.b64encode(wrist_jpg(a)).decode("ascii")
                    snaps["at_grasp_wrist_tag"] = f"{a}:{tag}"
        elif stype == "move_both":
            tgt_l = [float(v) for v in st["q_left"]]
            tgt_r = [float(v) for v in st["q_right"]]
            spd = max(0.06, min(0.35, float(st.get("speed_rad_s", 0.16))))
            max_step = spd / RATE_HZ
            q0_l, q0_r = list(cur_q["left"]), list(cur_q["right"])
            dist = max(max_diff(q0_l, tgt_l), max_diff(q0_r, tgt_r))
            n_steps = max(1, int(math.ceil(dist / max_step)))
            seg_t0 = time.time()
            max_e = 0.0
            for s in range(1, n_steps + 1):
                mon.ensure_ok()
                alpha = float(s) / float(n_steps)
                cur_q["left"] = [x0 + alpha * (x1 - x0) for x0, x1 in zip(q0_l, tgt_l)]
                cur_q["right"] = [x0 + alpha * (x1 - x0) for x0, x1 in zip(q0_r, tgt_r)]
                send_targets()
                rate.sleep()
                el = max_diff(mon.q_14[:7], cur_q["left"])
                er = max_diff(mon.q_14[7:14], cur_q["right"])
                e = max(el, er)
                if e > max_e:
                    max_e = e
                if e > MAX_TRACK_ERR:
                    raise RuntimeError(f"双臂同步步 {tag} 跟踪滞后超限 (L={el:.3f}, R={er:.3f} > {MAX_TRACK_ERR})")
            cur_q["left"], cur_q["right"] = list(tgt_l), list(tgt_r)
            trim_l, trim_r = [0.0] * 7, [0.0] * 7
            settle = 0
            end_e = 0.0
            prev_e = 999.0
            flat_ticks = 0
            for _ in range(SETTLE_STEPS):
                mon.ensure_ok()
                act_l, act_r = mon.q_14[:7], mon.q_14[7:14]
                if settle >= 6:
                    for ji in range(5):
                        if abs(act_l[ji] - tgt_l[ji]) > 0.008:
                            trim_l[ji] = max(-0.08, min(0.08, trim_l[ji] - 0.16 * (act_l[ji] - tgt_l[ji])))
                        if abs(act_r[ji] - tgt_r[ji]) > 0.008:
                            trim_r[ji] = max(-0.08, min(0.08, trim_r[ji] - 0.16 * (act_r[ji] - tgt_r[ji])))
                    cur_q["left"] = [tgt_l[ji] + trim_l[ji] for ji in range(7)]
                    cur_q["right"] = [tgt_r[ji] + trim_r[ji] for ji in range(7)]
                send_targets()
                rate.sleep()
                end_e = max(max_diff(mon.q_14[:7], tgt_l), max_diff(mon.q_14[7:14], tgt_r))
                settle += 1
                if end_e <= 0.025:
                    break
                flat_ticks = flat_ticks + 1 if abs(end_e - prev_e) < 0.0020 else 0
                prev_e = end_e
                if settle >= 26 and flat_ticks >= 10:
                    break
            report["segments"].append({
                "name": f"both:{tag}",
                "dur_s": round(time.time() - seg_t0, 2),
                "max_err": round(max_e, 4),
                "end_err": round(end_e, 4),
                "settle": settle,
            })
            if st.get("snap_camera"):
                for _ in range(5):
                    send_targets()
                    rate.sleep()
                push_head_snap(tag, "both", is_grasp_close=False)
        elif stype == "hand_both":
            tgt_hl = [int(max(0, min(100, round(float(v))))) for v in st["fingers_left"]]
            tgt_hr = [int(max(0, min(100, round(float(v))))) for v in st["fingers_right"]]
            dur = max(0.2, min(2.5, float(st.get("duration_s", 0.8))))
            n_steps = max(1, int(round(dur * RATE_HZ)))
            hl0, hr0 = list(cur_h["left"]), list(cur_h["right"])
            for s in range(1, n_steps + 1):
                mon.ensure_ok()
                alpha = float(s) / float(n_steps)
                cur_h["left"] = [c0 + alpha * (c1 - c0) for c0, c1 in zip(hl0, tgt_hl)]
                cur_h["right"] = [c0 + alpha * (c1 - c0) for c0, c1 in zip(hr0, tgt_hr)]
                send_targets()
                rate.sleep()
            cur_h["left"], cur_h["right"] = list(tgt_hl), list(tgt_hr)
            for _ in range(12):
                send_targets()
                rate.sleep()
            report["hand_events"].append({"at": f"{tag}_L", "arm": "left", "cmd": list(cur_h["left"]), "fb": phys_hand_fb("left")})
            report["hand_events"].append({"at": f"{tag}_R", "arm": "right", "cmd": list(cur_h["right"]), "fb": phys_hand_fb("right")})
            if st.get("snap_camera") or is_flexion_close(tgt_hl) or is_flexion_close(tgt_hr):
                push_head_snap(tag, "both", is_grasp_close=(is_flexion_close(tgt_hl) or is_flexion_close(tgt_hr)))
        elif stype == "hand":
            a = st["arm"]
            tgt_h = [int(max(0, min(100, round(float(v))))) for v in st["fingers"]]
            dur = max(0.2, min(2.5, float(st.get("duration_s", 0.8))))
            n_steps = max(1, int(round(dur * RATE_HZ)))
            h0 = list(cur_h[a])
            for s in range(1, n_steps + 1):
                mon.ensure_ok()
                alpha = float(s) / float(n_steps)
                cur_h[a] = [c0 + alpha * (c1 - c0) for c0, c1 in zip(h0, tgt_h)]
                send_targets()
                rate.sleep()
            cur_h[a] = list(tgt_h)
            is_closing = is_flexion_close(tgt_h)
            is_thumb_oppose = (len(tgt_h) >= 2 and tgt_h[1] >= 60 and not is_closing)
            # 强脑手拇指对掌 CMC 电机响应较慢，单独对掌或满程闭合时多保持 0.7s 确保充分到位
            hold_ticks = 16 if (is_thumb_oppose or is_closing) else 6
            for _ in range(hold_ticks):
                send_targets()
                rate.sleep()
            report["hand_events"].append({"at": tag, "arm": a, "cmd": list(cur_h[a]), "fb": phys_hand_fb(a)})
            if st.get("snap_camera") or is_closing:
                push_head_snap(tag, a, is_grasp_close=is_closing)
                if is_closing and wrist_jpg(a) and not grasp_wrist_locked:
                    snaps["at_grasp_wrist"] = base64.b64encode(wrist_jpg(a)).decode("ascii")
                    snaps["at_grasp_wrist_tag"] = f"{a}:{tag}"
                    grasp_wrist_locked = True
                elif not grasp_wrist_locked and "at_grasp_wrist" not in snaps and wrist_jpg(a):
                    snaps["at_grasp_wrist"] = base64.b64encode(wrist_jpg(a)).decode("ascii")
                    snaps["at_grasp_wrist_tag"] = f"{a}:{tag}"
        elif stype == "wait":
            n_steps = max(1, int(round(max(0.05, min(5.0, float(st.get("duration_s", 0.5)))) * RATE_HZ)))
            for _ in range(n_steps):
                mon.ensure_ok()
                send_targets()
                rate.sleep()

    for _ in range(6):
        rate.sleep()
    if mon.head_jpg:
        snaps["final_head"] = base64.b64encode(mon.head_jpg).decode("ascii")
    snaps["step_frames"] = head_frames
    r_back = change_mode(control_mode=1)
    report["arm_ctrl_mode_restored"] = bool(r_back.result)
    report["ok"] = True
except Exception as exc:
    report["error"] = str(exc)
    if mon.head_jpg and "final_head" not in snaps:
        snaps["final_head"] = base64.b64encode(mon.head_jpg).decode("ascii")
    if head_frames and "step_frames" not in snaps:
        snaps["step_frames"] = head_frames

report["snaps"] = snaps
print("__ASPIRE_JSON__" + json.dumps(report, ensure_ascii=False), flush=True)
sys.stderr.flush()
try:
    rospy.signal_shutdown("done")
except Exception:
    pass
os._exit(0)
"""


# 下位机 6 点直腕高空双臂手眼联合标定安全采图脚本（零侧展、高空 z>=0.33m、自动回垂并恢复 mode=1）
REMOTE_BIMANUAL_CAL_SCRIPT = CAMERA_TIMING_SOURCE + SENSOR_SOURCE + WORKTABLE_SOURCE + r"""
import base64, json, math, os, sys, time, zlib
import numpy as np
import rospy
from kuavo_msgs.msg import robotHandPosition, sensorsData
from kuavo_msgs.srv import changeArmCtrlMode
from sensor_msgs.msg import CameraInfo, CompressedImage, Image, JointState
from std_msgs.msg import Float64MultiArray

plan = json.loads(sys.stdin.read())
left_kfs = [(str(n), [float(v) for v in q]) for n, q in (plan.get("left_keyframes") or [])]
right_kfs = [(str(n), [float(v) for v in q]) for n, q in (plan.get("right_keyframes") or [])]
if not left_kfs or not right_kfs:
    raise RuntimeError("双臂标定计划缺少 left_keyframes 或 right_keyframes")

RATE_HZ = 20.0
SPEED_RAD_S = 0.16
MAX_STEP = SPEED_RAD_S / RATE_HZ
MAX_TRACK_ERR = 0.40
SETTLE_ERR = 0.05
SETTLE_STEPS = 45
HAND_OPEN = [0, 0, 0, 0, 0, 0]

class CalMonitor:
    def __init__(self):
        self.q_14 = None
        self.tau_14 = None
        self.head_2 = [0.0, 0.0]
        self.ts = 0.0
        self.errors = None
        self.head_jpg = None
        self.depth_bytes = None
        self.depth_shape = None
        self.head_K = None

    def cb_sd(self, msg):
        q = list(msg.joint_data.joint_q)
        if len(q) >= 26:
            self.q_14 = [float(v) for v in q[12:26]]
            tau = list(msg.joint_data.joint_torque)
            if len(tau) >= 26:
                self.tau_14 = [float(v) for v in tau[12:26]]
            if len(q) >= 28:
                self.head_2 = [float(v) for v in q[26:28]]
            self.ts = time.time()

    def cb_err(self, msg):
        self.errors = [float(v) for v in msg.data]

    def cb_head(self, msg):
        self.head_jpg = bytes(msg.data)

    def cb_dep(self, msg):
        self.depth_bytes = bytes(msg.data)
        self.depth_shape = [int(msg.height), int(msg.width)]

    def cb_cinfo(self, msg):
        self.head_K = [float(v) for v in msg.K]

    def ensure_ok(self):
        if rospy.is_shutdown():
            raise RuntimeError("ROS 节点已关闭")
        if self.q_14 is None or (time.time() - self.ts) > 1.0:
            raise RuntimeError("/sensors_data_raw 超时无更新")
        if self.errors is not None:
            faults = [(i, int(round(v))) for i, v in enumerate(self.errors) if abs(v) > 0.5]
            if faults:
                raise RuntimeError(f"检测到电机故障码：{faults}")

def make_arm_msg(ql, qr):
    msg = JointState()
    msg.header.stamp = rospy.Time.now()
    msg.name = [f"arm_joint_{i + 1}" for i in range(14)]
    msg.position = [math.degrees(float(v)) for v in (list(ql) + list(qr))]
    return msg

def make_hand_open():
    msg = robotHandPosition()
    msg.left_hand_position = list(HAND_OPEN)
    msg.right_hand_position = list(HAND_OPEN)
    return msg

def max_diff(a, b):
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))

def pack_depth(raw_bytes):
    return base64.b64encode(zlib.compress(raw_bytes, level=3)).decode("ascii")

rospy.init_node("aspire_real_bimanual_cal", anonymous=True)
mon = CalMonitor()
rospy.Subscriber("/sensors_data_raw", sensorsData, mon.cb_sd, queue_size=5)
rospy.Subscriber("/sensor_data_motor/motor_error_code", Float64MultiArray, mon.cb_err, queue_size=5)
rospy.Subscriber("/head_camera/color/image_raw/compressed", CompressedImage, mon.cb_head, queue_size=1)
rospy.Subscriber("/head_camera/depth/image_raw", Image, mon.cb_dep, queue_size=1)
rospy.Subscriber("/head_camera/color/camera_info", CameraInfo, mon.cb_cinfo, queue_size=1)
pub_arm = rospy.Publisher("/kuavo_arm_traj", JointState, queue_size=10)
pub_hand = rospy.Publisher("/control_robot_hand_position", robotHandPosition, queue_size=10)

t0 = time.time()
while not rospy.is_shutdown() and (
    mon.q_14 is None
    or mon.errors is None
    or mon.head_jpg is None
    or mon.depth_bytes is None
    or mon.head_K is None
):
    if time.time() - t0 > 6.0:
        raise RuntimeError("6 秒内未收到完整的传感器/电机故障码/头部 RGB-D 话题")
    time.sleep(0.05)

mon.ensure_ok()
q_start = {"left": list(mon.q_14[:7]), "right": list(mon.q_14[7:14])}
tol = [0.42, 0.35, 0.35, 0.65, 0.40, 0.35, 0.35]
for a in ("left", "right"):
    if not all(abs(q) <= t for q, t in zip(q_start[a], tol)):
        raise RuntimeError(f"{a}臂起点不在安全垂臂范围内：{q_start[a]}")

# 用背景图对应的关节时刻选姿态，不能在采图之后用当前时间代替。
finish_tf = collect_table_tf(rospy)
packets, timing = timed_snapshot(rospy, sensorsData, Float64MultiArray, JointState, CompressedImage, Image, CameraInfo, prefer_clock=True)
stamp = timing.get("joint_stamp")
table_tf = finish_tf(stamp)
di = packets.get("depth_info")
bg = packets.get("depth")
table_pose = None
if timing.get("ok") and stamp and di is not None and valid_depth(bg):
    table_pose = dict(stamp=stamp, tf=table_tf, camera_timing=timing,
                      depth_info=dict(K=list(di.K), D=list(di.D), model=di.distortion_model, width=di.width, height=di.height))
    bg_rgb, bg_depth, bg_shape = bytes(packets["head"].data), bytes(bg.data), [bg.height, bg.width]
else:
    bg_rgb, bg_depth, bg_shape = mon.head_jpg, mon.depth_bytes, list(mon.depth_shape)
mon.ensure_ok()

rospy.wait_for_service("/humanoid_change_arm_ctrl_mode", timeout=5.0)
change_mode = rospy.ServiceProxy("/humanoid_change_arm_ctrl_mode", changeArmCtrlMode)
rate = rospy.Rate(RATE_HZ)

cur_q = {"left": list(q_start["left"]), "right": list(q_start["right"])}
report = {
    "ok": False,
    "head_K": list(mon.head_K),
    "depth_shape": bg_shape,
    "table_pose": table_pose,
    "bg_rgb_b64": base64.b64encode(bg_rgb).decode("ascii"),
    "bg_depth_zlib_b64": pack_depth(bg_depth),
    "captures": [],
    "segments": [],
    "arm_ctrl_mode_restored": False,
}

for _ in range(10):
    pub_arm.publish(make_arm_msg(cur_q["left"], cur_q["right"]))
    pub_hand.publish(make_hand_open())
    rate.sleep()

resp = change_mode(control_mode=2)
if not resp.result:
    raise RuntimeError(f"切换 arm_ctrl_mode=2 失败：{resp.message}")

current_seg = {"arm": "", "tag": ""}

def run_arm_seq(arm, keyframes):
    for idx in range(1, len(keyframes)):
        tag, q_raw = keyframes[idx]
        current_seg["arm"] = arm
        current_seg["tag"] = tag
        tgt = list(q_start[arm]) if tag == "rest" else list(q_raw)
        q0 = list(cur_q[arm])
        dist = max_diff(q0, tgt)
        n_steps = max(1, int(math.ceil(dist / MAX_STEP)))
        seg_t0 = time.time()
        max_e = 0.0
        for s in range(1, n_steps + 1):
            mon.ensure_ok()
            alpha = float(s) / float(n_steps)
            cur_q[arm] = [x0 + alpha * (x1 - x0) for x0, x1 in zip(q0, tgt)]
            pub_arm.publish(make_arm_msg(cur_q["left"], cur_q["right"]))
            rate.sleep()
            act = mon.q_14[:7] if arm == "left" else mon.q_14[7:14]
            diffs = [abs(float(x) - float(y)) for x, y in zip(act, cur_q[arm])]
            e = max(diffs)
            if e > max_e:
                max_e = e
            if e > MAX_TRACK_ERR:
                wj = diffs.index(e)
                tau_str = ""
                if mon.tau_14 is not None:
                    tau_arm = mon.tau_14[:7] if arm == "left" else mon.tau_14[7:14]
                    tau_str = f", tau={tau_arm[wj]:+.2f} Nm"
                raise RuntimeError(
                    f"标定段 {arm}:{tag} 关节 j{wj + 1} 跟踪滞后超限 "
                    f"(act={act[wj]:.3f}, cmd={cur_q[arm][wj]:.3f}, err={e:.3f} > {MAX_TRACK_ERR}{tau_str})"
                )
        cur_q[arm] = list(tgt)
        end_e = 0.0
        for _ in range(SETTLE_STEPS):
            mon.ensure_ok()
            pub_arm.publish(make_arm_msg(cur_q["left"], cur_q["right"]))
            rate.sleep()
            act = mon.q_14[:7] if arm == "left" else mon.q_14[7:14]
            end_e = max_diff(act, tgt)
            if end_e <= SETTLE_ERR:
                break
        report["segments"].append({
            "name": f"{arm}:{tag}",
            "dur_s": round(time.time() - seg_t0, 2),
            "max_err": round(max_e, 4),
            "end_err": round(end_e, 4),
        })
        if tag.startswith("cal_"):
            for _ in range(12):
                mon.ensure_ok()
                pub_arm.publish(make_arm_msg(cur_q["left"], cur_q["right"]))
                rate.sleep()
            report["captures"].append({
                "tag": tag,
                "q_left_actual": [round(float(v), 5) for v in mon.q_14[:7]],
                "q_right_actual": [round(float(v), 5) for v in mon.q_14[7:14]],
                "head_rad": [round(float(v), 5) for v in mon.head_2],
                "rgb_b64": base64.b64encode(mon.head_jpg).decode("ascii"),
                "depth_zlib_b64": pack_depth(mon.depth_bytes),
            })

try:
    run_arm_seq("left", left_kfs)
    run_arm_seq("right", right_kfs)
    for _ in range(6):
        rate.sleep()
    r_back = change_mode(control_mode=1)
    report["arm_ctrl_mode_restored"] = bool(r_back.result)
    report["ok"] = len(report["captures"]) >= 6
except Exception as exc:
    report["error"] = str(exc)
    # 安全保护：异常时立即以当前实际关节角覆盖指令瞬时卸力；
    # 若在首个后收段 tuck_back 尚未越桌时中断，则平滑退回起点并恢复 arm_ctrl_mode=1。
    try:
        if mon.q_14 is not None and not rospy.is_shutdown():
            q_hold_l = list(mon.q_14[:7])
            q_hold_r = list(mon.q_14[7:14])
            for _ in range(10):
                pub_arm.publish(make_arm_msg(q_hold_l, q_hold_r))
                rate.sleep()
            if current_seg.get("tag") == "tuck_back":
                q_ret_l = list(q_start["left"])
                q_ret_r = list(q_start["right"])
                unwind_steps = 75
                for s in range(1, unwind_steps + 1):
                    w = 0.5 * (1.0 - math.cos(math.pi * float(s) / float(unwind_steps)))
                    ul = [x0 + w * (x1 - x0) for x0, x1 in zip(q_hold_l, q_ret_l)]
                    ur = [x0 + w * (x1 - x0) for x0, x1 in zip(q_hold_r, q_ret_r)]
                    pub_arm.publish(make_arm_msg(ul, ur))
                    rate.sleep()
                for _ in range(10):
                    pub_arm.publish(make_arm_msg(q_ret_l, q_ret_r))
                    rate.sleep()
                r_back = change_mode(control_mode=1)
                report["arm_ctrl_mode_restored"] = bool(r_back.result)
                report["error"] = f"{exc}（已自动卸力平滑退回自然垂臂）"
            else:
                report["error"] = f"{exc}（已自动锁当前实际角度卸力）"
    except Exception:
        pass

print("__ASPIRE_JSON__" + json.dumps(report, ensure_ascii=False), flush=True)
sys.stderr.flush()
try:
    rospy.signal_shutdown("done")
except Exception:
    pass
os._exit(0)
"""


def _extract_marked_json(stdout: str) -> dict[str, Any]:
    marker = "__ASPIRE_JSON__"
    idx = stdout.rfind(marker)
    if idx < 0:
        raise RuntimeError(f"下位机未返回标准 JSON 标记，原始输出：{stdout[-800:]}")
    return json.loads(stdout[idx + len(marker) :].strip())


def _select_key_step_frames(step_frames: list[dict[str, Any]], max_keep: int = 7) -> list[dict[str, Any]]:
    """当 L2 步骤抓拍超过 max_keep 帧时，保序保留首帧、所有抓取闭合帧与尾帧，并在中间均匀抽样。"""
    n = len(step_frames)
    if n <= max_keep:
        return list(step_frames)
    must = {0, n - 1}
    for i, item in enumerate(step_frames):
        if item.get("is_grasp_close"):
            must.add(i)
    picked = set(must)
    # 均匀补齐其余槽位，确保全程（抓前 → 抓握 → 抬升 → 放置 → 松手）全部覆盖
    if len(picked) < max_keep:
        for k in range(max_keep):
            idx = round(k * (n - 1) / max(1, max_keep - 1))
            picked.add(idx)
            if len(picked) >= max_keep:
                break
    return [step_frames[i] for i in sorted(picked)[:max_keep]]


def _load_grid_font(size: int = 14):
    from PIL import ImageFont

    for cand in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        str(Path.home() / ".local/share/fonts/MiSans/MiSans-Medium.ttf"),
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def stitch_execution_photos(exec_dir: Path, snaps_b64: dict[str, Any], arm: str) -> dict[str, str]:
    """将下位机回传的 base64 快照落盘、头部图转正 180° 并拼装过程全景图（L2 按真实步骤名动态贴标签，绝不错位或覆盖抓取腕图）。"""
    exec_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}
    tiles: list[Image.Image] = []
    title_font = _load_grid_font(14)

    def _save_and_tile(b64_str: str, raw_name: str, out_name: str, title: str, rot180: bool, save_key: str) -> None:
        raw_path = exec_dir / raw_name
        raw_path.write_bytes(base64.b64decode(b64_str))
        im = Image.open(raw_path).convert("RGB")
        if rot180:
            im = im.rotate(180)
        out_path = exec_dir / out_name
        im.save(out_path, quality=92)
        saved[save_key] = str(out_path)
        tile = im.resize((480, 360))
        dr = ImageDraw.Draw(tile)
        dr.rectangle([0, 0, 440, 26], fill=(0, 0, 0))
        dr.text((8, 4), title[:44], fill=(100, 250, 170), font=title_font)
        tiles.append(tile)

    step_frames = snaps_b64.get("step_frames")
    if isinstance(step_frames, list) and step_frames:
        chosen = _select_key_step_frames([f for f in step_frames if isinstance(f, dict) and f.get("b64")], max_keep=7)
        for i, item in enumerate(chosen, start=1):
            tag = str(item.get("tag") or f"step_{i}")[:24]
            arm_lbl = str(item.get("arm") or "").strip()
            title = f"{i}. {tag}" + (f" [{arm_lbl}]" if arm_lbl else "") + " (Head)"
            safe_tag = "".join(c if (c.isalnum() or c in "_-") else "_" for c in tag)[:24] or f"step_{i}"
            _save_and_tile(
                str(item["b64"]),
                f"raw_step_{i:02d}_{safe_tag}.jpg",
                f"step_{i:02d}_{safe_tag}_up.jpg",
                title,
                True,
                f"step_{i:02d}_{safe_tag}",
            )
        if snaps_b64.get("final_head"):
            idx_f = len(tiles) + 1
            _save_and_tile(
                str(snaps_b64["final_head"]),
                "raw_final_head.jpg",
                "final_head_up.jpg",
                f"{idx_f}. Final Rest (Head)",
                True,
                "final_head",
            )
        if snaps_b64.get("at_grasp_wrist"):
            idx_w = len(tiles) + 1
            w_tag = str(snaps_b64.get("at_grasp_wrist_tag") or f"{arm}:grasp")[:26]
            _save_and_tile(
                str(snaps_b64["at_grasp_wrist"]),
                "raw_at_grasp_wrist.jpg",
                "wrist_grasp_up.jpg",
                f"{idx_w}. Grasp Wrist ({w_tag})",
                False,
                "at_grasp_wrist",
            )
    else:
        specs = [
            ("pre_grasp_head", "1_pre_grasp_up.jpg", "1. Pre-Grasp (Head)", True),
            ("at_grasp_head", "2_at_grasp_up.jpg", "2. At Grasp (Head)", True),
            ("lifted_head", "3_lifted_up.jpg", "3. Lifted (Head)", True),
            ("dropped_head", "4_dropped_up.jpg", "4. Released (Head)", True),
            ("final_head", "5_final_up.jpg", "5. Final (Head)", True),
            ("at_grasp_wrist", "6_wrist_grasp_up.jpg", f"6. At Grasp ({arm.title()} Wrist)", False),
        ]
        for key, fname, title, rot180 in specs:
            b64 = snaps_b64.get(key)
            if not b64:
                continue
            _save_and_tile(str(b64), f"raw_{key}.jpg", fname, title, rot180, key)

    if tiles:
        cols = 3
        rows = (len(tiles) + cols - 1) // cols
        grid = Image.new("RGB", (480 * cols, 360 * rows), (12, 18, 30))
        for i, t in enumerate(tiles):
            grid.paste(t, ((i % cols) * 480, (i // cols) * 360))
        grid_path = exec_dir / "summary_grid.jpg"
        grid.save(grid_path, quality=92)
        saved["summary_grid_path"] = str(grid_path)
    if "at_grasp_wrist" in saved:
        saved["wrist_grasp_path"] = saved["at_grasp_wrist"]
    if "final_head" in saved:
        saved["final_head_path"] = saved["final_head"]
    return saved


class SSHRealRobotBackend:
    """基于免密 SSH（或可选临时 SSH_ASKPASS 环境）的 Kuavo 4 Pro 真机执行后端（实现 RealRobotBackend 协议）。"""

    def __init__(
        self,
        ssh_cmd: Sequence[str],
        *,
        ros_setup: str | None = None,
        ssh_env: dict[str, str] | None = None,
    ) -> None:
        self.ssh_cmd = list(ssh_cmd)
        self.ssh_env = dict(ssh_env) if ssh_env is not None else None
        self.ros_setup = ros_setup or (
            "source /opt/ros/noetic/setup.bash && "
            "{ source ~/kuavo-ros-opensource/devel/setup.bash 2>/dev/null || true; }"
        )

    def _run_remote_python(
        self, script: str, *, stdin_text: str | None = None, timeout_s: int = 45
    ) -> dict[str, Any]:
        # 将脚本以 base64 传入远端 python3，避免引号转义问题
        script_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
        remote_cmd = (
            f"bash -lc {shlex.quote(self.ros_setup + ' && python3 -c ' + shlex.quote(f'import base64; exec(base64.b64decode({script_b64!r}).decode())'))}"
        )
        try:
            proc = subprocess.run(
                [*self.ssh_cmd, remote_cmd],
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=self.ssh_env,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"下位机 SSH 执行超过 {timeout_s} 秒未返回（已超时中止等待）；请先在工作台点击「只读体检」确认双臂姿态后再继续。"
            ) from exc
        if proc.returncode != 0:
            raise RuntimeError(
                f"下位机 SSH 执行失败（exit={proc.returncode}）：{(proc.stderr or proc.stdout).strip()[-600:]}"
            )
        return _extract_marked_json(proc.stdout)

    def health_check_and_capture(self, out_dir: Path) -> dict[str, Any]:
        """只读体检并采集一帧头部 RGB-D 与转正预览图（绝不动机器人）。"""
        out_dir.mkdir(parents=True, exist_ok=True)
        res = self._run_remote_python(REMOTE_CAPTURE_SCRIPT, timeout_s=25)
        rgb_path = out_dir / "head_rgb.jpg"
        depth_path = out_dir / "head_depth.npy"
        up_path = out_dir / "head_rgb_upright.jpg"

        if res.get("rgb_b64"):
            rgb_path.write_bytes(base64.b64decode(res["rgb_b64"]))
            Image.open(rgb_path).convert("RGB").rotate(180).save(up_path, quality=92)
        if res.get("depth_npy_b64"):
            depth_path.write_bytes(base64.b64decode(res["depth_npy_b64"]))
        if res.get("camera_info"):
            (out_dir / "camera_info.json").write_text(
                json.dumps(res["camera_info"], ensure_ascii=False, indent=2), encoding="utf-8"
            )

        telemetry = {k: v for k, v in res.items() if k not in ("rgb_b64", "depth_npy_b64")}
        telemetry["rgb_path"] = str(rgb_path) if rgb_path.is_file() else None
        telemetry["depth_path"] = str(depth_path) if depth_path.is_file() else None
        telemetry["upright_rgb_path"] = str(up_path) if up_path.is_file() else None
        return telemetry

    def capture_scene(self, out_dir: Path) -> tuple[Path, Path, dict[str, Any]]:
        telemetry = self.health_check_and_capture(out_dir)
        if not telemetry.get("ok") or not telemetry.get("rgb_path") or not telemetry.get("depth_path"):
            raise RuntimeError(f"下位机传感器或头部相机未就绪：{telemetry}")
        if telemetry.get("motor_faults"):
            raise RuntimeError(f"下位机存在非零电机故障码：{telemetry['motor_faults']}")
        return Path(telemetry["rgb_path"]), Path(telemetry["depth_path"]), telemetry

    @staticmethod
    def _estimate_exec_timeout_s(plan_dict: dict[str, Any]) -> int:
        """按动作程序步数与速度动态估算 SSH 执行超时（双臂长程交接/叠衣可超过 260s）。"""
        if plan_dict.get("program_type") != "action_program_v1":
            return 300
        steps = plan_dict.get("steps") or []
        est_s = 15.0
        last_q: dict[str, list[float]] = {
            "left": [0.0] * 7,
            "right": [0.0] * 7,
        }
        for st in steps:
            if not isinstance(st, dict):
                continue
            stype = st.get("type")
            if stype == "move":
                arm = str(st.get("arm") or "right")
                q = st.get("q")
                spd = max(0.06, min(0.35, float(st.get("speed_rad_s", 0.16))))
                if isinstance(q, list) and len(q) == 7:
                    prev = last_q.get(arm, [0.0] * 7)
                    dist = max(abs(float(a) - float(b)) for a, b in zip(prev, q))
                    last_q[arm] = [float(v) for v in q]
                else:
                    dist = 1.2
                est_s += dist / spd + 3.0 + (0.5 if st.get("snap_camera") else 0.0)
            elif stype == "move_both":
                ql, qr = st.get("q_left"), st.get("q_right")
                spd = max(0.06, min(0.35, float(st.get("speed_rad_s", 0.16))))
                dl = max(abs(float(a) - float(b)) for a, b in zip(last_q["left"], ql)) if isinstance(ql, list) and len(ql) == 7 else 1.2
                dr = max(abs(float(a) - float(b)) for a, b in zip(last_q["right"], qr)) if isinstance(qr, list) and len(qr) == 7 else 1.2
                if isinstance(ql, list) and len(ql) == 7:
                    last_q["left"] = [float(v) for v in ql]
                if isinstance(qr, list) and len(qr) == 7:
                    last_q["right"] = [float(v) for v in qr]
                est_s += max(dl, dr) / spd + 3.0 + (0.5 if st.get("snap_camera") else 0.0)
            elif stype in ("hand", "hand_both"):
                est_s += float(st.get("duration_s", 0.8)) + 1.2
            elif stype == "wait":
                est_s += float(st.get("duration_s", 0.5))
        return int(max(300, min(900, round(est_s * 1.6 + 120.0))))

    stop_check: Callable[[], bool] | None = None

    def _execute_left_pinch(self, plan_dict: dict[str, Any], out_dir: Path) -> dict[str, Any]:
        """左手低桌技能边看边走，不能像普通动作程序那样一次下发。没抓成但已收回手臂时正常返回，供下一轮重试。"""
        from pipeline.aspire.left_pinch_skill import execute_left_pinch
        from pipeline.aspire.left_pinch_ssh import SshPort

        port = SshPort(self.ssh_cmd, self.ros_setup, out_dir, env=self.ssh_env, stop_check=self.stop_check)
        res: dict[str, Any] = {"ok": False}
        try:
            res = execute_left_pinch(plan_dict, port)
        except Exception as exc:
            res["error"] = str(exc)
            raise RuntimeError(f"真机执行中止：{exc}") from exc
        finally:
            port.close()
            res.update(program_type=plan_dict["program_type"], arm="left", arms_used=["left"])
            res.update(stitch_execution_photos(out_dir, port.snaps(), "left"))
            (out_dir / "report.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return res

    def execute_grasp_plan(self, plan_dict: dict[str, Any], out_dir: Path) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        if plan_dict.get("program_type") == "left_pinch_v1":
            return self._execute_left_pinch(plan_dict, out_dir)
        script = (
            REMOTE_EXECUTE_PROGRAM_SCRIPT
            if plan_dict.get("program_type") == "action_program_v1"
            else REMOTE_EXECUTE_SCRIPT
        )
        timeout_s = self._estimate_exec_timeout_s(plan_dict)
        res = self._run_remote_python(
            script,
            stdin_text=json.dumps(plan_dict, ensure_ascii=False),
            timeout_s=timeout_s,
        )
        snaps = res.pop("snaps", {}) or {}
        saved = stitch_execution_photos(out_dir, snaps, str(plan_dict.get("arm", "right")))
        res.update(saved)
        (out_dir / "report.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        if not res.get("ok"):
            raise RuntimeError(f"真机执行中止：{res.get('error', '未知错误')}")
        return res

    def run_bimanual_calibration(self, plan_dict: dict[str, Any], out_dir: Path) -> Path:
        """在下位机执行 6 点直腕高空双臂手眼联合标定采图并将 RGB-D + 实际关节角落盘至 out_dir。"""
        out_dir.mkdir(parents=True, exist_ok=True)
        res = self._run_remote_python(
            REMOTE_BIMANUAL_CAL_SCRIPT,
            stdin_text=json.dumps(plan_dict, ensure_ascii=False),
            timeout_s=420,
        )
        if not res.get("ok"):
            raise RuntimeError(f"双臂 6 点手眼标定采图失败：{res.get('error', '采集点数不足或异常中止')}")
        shape = res.get("depth_shape") or [480, 640]
        h_img, w_img = int(shape[0]), int(shape[1])

        def _save_depth(zlib_b64: str, target_path: Path) -> None:
            raw = zlib.decompress(base64.b64decode(zlib_b64))
            arr = np.frombuffer(raw, dtype=np.uint16).reshape(h_img, w_img)
            np.save(target_path, arr)

        if res.get("bg_rgb_b64"):
            (out_dir / "bg_head_rgb.jpg").write_bytes(base64.b64decode(res["bg_rgb_b64"]))
        if res.get("bg_depth_zlib_b64"):
            _save_depth(str(res["bg_depth_zlib_b64"]), out_dir / "bg_head_depth.npy")

        meta_captures: list[dict[str, Any]] = []
        for cap in res.get("captures") or []:
            tag = str(cap.get("tag") or "").strip()
            if not tag:
                continue
            if cap.get("rgb_b64"):
                (out_dir / f"{tag}_head_rgb.jpg").write_bytes(base64.b64decode(cap["rgb_b64"]))
            if cap.get("depth_zlib_b64"):
                _save_depth(str(cap["depth_zlib_b64"]), out_dir / f"{tag}_head_depth.npy")
            meta_captures.append({
                "tag": tag,
                "q_left_actual": list(cap.get("q_left_actual") or []),
                "q_right_actual": list(cap.get("q_right_actual") or []),
                "head_rad": list(cap.get("head_rad") or [0.0, 0.0]),
            })

        if len(meta_captures) < 6:
            raise RuntimeError(f"双臂手眼标定有效采集帧不足（仅 {len(meta_captures)}/6 帧）")
        cal_meta = {
            "table_pose": res.get("table_pose"),
            "head_K": list(res.get("head_K") or []),
            "depth_shape": [h_img, w_img],
            "captures": meta_captures,
            "segments": list(res.get("segments") or []),
            "arm_ctrl_mode_restored": bool(res.get("arm_ctrl_mode_restored")),
        }
        (out_dir / "cal_meta.json").write_text(json.dumps(cal_meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return out_dir


def build_default_ssh_cmd(target: str, port: int = 22, interface: str = "") -> list[str]:
    cmd = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=5",
        "-p",
        str(int(port)),
    ]
    if interface:
        cmd.extend(["-B", interface])
    cmd.extend(["--", target])
    return cmd


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kuavo 4 Pro 通用多模态 DeepSeek-V4.1-Flash 真机 ASPIRE 独立入口")
    parser.add_argument("--ssh", default="", help="下位机 SSH 目标（格式 user@host，见 machines.md）")
    parser.add_argument("--ssh-args-json", default="", help="可选：JSON 数组格式的完整 ssh 命令前缀（供 Web 后端复用）")
    parser.add_argument("--port", type=int, default=22, help="SSH 端口（默认 22）")
    parser.add_argument("--interface", default="", help="可选绑定网卡名")
    parser.add_argument(
        "--preset",
        choices=tuple(GENERAL_TASK_PRESETS.keys()),
        default="block_in_box",
        help="任务预设（可与 --task 组合，--task 优先）",
    )
    parser.add_argument("--task", default="", help="自定义任意自然语言任务指令（如叠衣服或抓取任意物体）")
    parser.add_argument("--arm", choices=("auto", "left", "right"), default="auto", help="手臂策略")
    parser.add_argument("--engine", choices=("l2", "l1"), default="l2", help="进化引擎：l2=Code-as-Policies自主写代码(默认)，l1=结构化原语")
    parser.add_argument("--max-rounds", type=int, default=3, help="最大自进化轮次（1–8）")
    parser.add_argument("--dry-run", action="store_true", help="仅采图+规划预演，绝不动机器人（默认推荐先跑一次）")
    parser.add_argument("--run-dir", type=Path, default=None, help="运行产物目录（默认 runs/aspire/real_loop/<timestamp>）")
    parser.add_argument("--stop-file", type=Path, default=None, help="可选：检测到该文件存在时在轮次间安全中止")
    parser.add_argument("--guidance-file", type=Path, default=None, help="可选：操作员运行中实时追加的引导提示 JSONL 文件")
    parser.add_argument("--robot-xml", type=Path, default=DEFAULT_ROBOT_XML)
    parser.add_argument("--hand-xml", type=Path, default=DEFAULT_HAND_XML)
    args = parser.parse_args(argv)

    if args.ssh_args_json:
        ssh_cmd = [str(x) for x in json.loads(args.ssh_args_json)]
    elif args.ssh:
        ssh_cmd = build_default_ssh_cmd(args.ssh, args.port, args.interface)
    else:
        raise SystemExit("请提供 --ssh user@host 或 --ssh-args-json")

    task_prompt = args.task.strip() or GENERAL_TASK_PRESETS[args.preset]["prompt"]
    run_dir = args.run_dir or (ROOT / "runs/aspire/real_loop" / f"cli_{int(os.getpid())}")
    backend = SSHRealRobotBackend(ssh_cmd)
    kin = KuavoKinematicsSolver(args.robot_xml, args.hand_xml)

    def _log(ev: dict[str, Any]) -> None:
        print("__ASPIRE_EVENT__" + json.dumps(ev, ensure_ascii=False), flush=True)

    stop_check = (lambda: bool(args.stop_file and args.stop_file.exists())) if args.stop_file else None
    if args.engine == "l2":
        from pipeline.aspire.real_code_policy import run_code_as_policies_loop

        summary = run_code_as_policies_loop(
            backend,
            kin,
            task_prompt=task_prompt,
            run_dir=run_dir,
            camera_cal_path=DEFAULT_CAMERA_CAL_PATH,
            hand_cal_path=DEFAULT_HAND_CAL_PATH,
            max_rounds=args.max_rounds,
            arm_preference=args.arm,
            dry_run=args.dry_run,
            stop_check=stop_check,
            on_event=_log,
            guidance_file=args.guidance_file,
        )
    else:
        summary = run_general_multimodal_aspire_loop(
            backend,
            kin,
            task_prompt=task_prompt,
            run_dir=run_dir,
            camera_cal_path=DEFAULT_CAMERA_CAL_PATH,
            hand_cal_path=DEFAULT_HAND_CAL_PATH,
            max_rounds=args.max_rounds,
            arm_preference=args.arm,
            dry_run=args.dry_run,
            stop_check=stop_check,
            on_event=_log,
            guidance_file=args.guidance_file,
        )
    print(json.dumps({k: v for k, v in summary.items() if k != "history"}, ensure_ascii=False, indent=2))
    print(f"结果已保存至：{run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
