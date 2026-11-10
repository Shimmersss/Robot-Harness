#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=================================================================
 03_upper_machine_node.py — 上位机 GR00T 推理节点 (torch-free)
=================================================================
本版本与原版的区别:
  ▸ 不再 import gr00t / torch, 客户端用 policy_client_lite.PolicyClientLite
  ▸ 删除了 --local-policy 模式 (要 torch, 不符合"上位机零 torch")
    推理始终走远端服务 (policy_server_lite.py)
  ▸ 所有相机话题订阅 + ROS 转发逻辑保持不变

对应 examples/leju/leju_config.py 的 modality (T_action = 16):
    arm  动作: RELATIVE delta (NON_EEF 关节空间)
    hand 动作: ABSOLUTE
    模型不预测头部 / 不预测行走

部署链路：
  cam ROS topics  +  /sensors_data_raw  +  /dexhand/state
        │
        ▼
   组装 observation  ->  PolicyClientLite.get_action()  (纯 pickle / ZMQ)
        │
        ▼
  快照 anchor 关节角 + 把 arm delta 加到 anchor 上转成绝对值
        │
        ▼
  按 chunk 顺序发布:
        /groot/cmd/arm        (sensor_msgs/JointState 14 维, left+right)
        /groot/cmd/dex_hand   (Float32MultiArray 12 维)
        /groot/cmd/heartbeat  (Header)
=================================================================
ROS_MASTER 在下位机:
    export ROS_MASTER_URI=http://192.168.26.1:11311
    export ROS_IP=<上位机IP>
    python 03_upper_machine_node.py \
        --policy-host <GPU机IP> --policy-port 5555 \
        --task "deliver the card to the table" \
        --action-hz 10 --execution-horizon 8
=================================================================
"""

import argparse
import threading
import time
from typing import Optional, Tuple

import numpy as np

import rospy
import cv2
from sensor_msgs.msg import CompressedImage, JointState
from std_msgs.msg import Float32MultiArray, Header, MultiArrayDimension

from kuavo_groot_adapter import (
    KuavoState,
    build_groot_observation,
    decode_action_chunk,
    parse_groot_arm_state,
    parse_dexhand_state,
    clip_arm, clip_hand,
    smooth_arm, smooth_hand,
    arm_cmd_to_14, hand_cmd_to_12,
    DIM_HAND_TOTAL,
)
from policy_client_lite import PolicyClientLite


# ---------------------------------------------------------------
class GrootUpperNode:
    def __init__(self, args):
        self.args = args

        # 缓存
        self._lock = threading.Lock()
        self._head_bgr: Optional[np.ndarray] = None
        self._wl_bgr: Optional[np.ndarray] = None
        self._wr_bgr: Optional[np.ndarray] = None
        self._arm_state_msg: Optional[JointState] = None
        self._dex_msg = None

        # 动作 chunk
        self._arm_chunk = None      # list[KuavoArmCmd]
        self._hand_chunk = None     # list[KuavoHandCmd]
        self._chunk_step = 0
        self._exec_horizon = args.execution_horizon
        self._last_arm_published = None    # 平滑用
        self._last_hand_published = None

        rospy.init_node("groot_upper_node", anonymous=False)

        # === 订阅 ===
        rospy.Subscriber(args.cam_head_topic,  CompressedImage,
                         self._cb_head_cam, queue_size=1, buff_size=2**24)
        rospy.Subscriber(args.cam_left_topic,  CompressedImage,
                         self._cb_wl_cam,   queue_size=1, buff_size=2**24)
        rospy.Subscriber(args.cam_right_topic, CompressedImage,
                         self._cb_wr_cam,   queue_size=1, buff_size=2**24)
        rospy.Subscriber("/groot/state/arm", JointState, self._cb_arm_state, queue_size=5)
        rospy.Subscriber("/dexhand/state",    JointState, self._cb_dex,     queue_size=5)
        rospy.Subscriber("/dexhand/state_array", Float32MultiArray, self._cb_dex, queue_size=5)

        # === 发布 ===
        self.pub_arm = rospy.Publisher("/groot/cmd/arm",      JointState,        queue_size=1)
        self.pub_dex = rospy.Publisher("/groot/cmd/dex_hand", Float32MultiArray, queue_size=1)
        self.pub_hb  = rospy.Publisher("/groot/cmd/heartbeat",Header,            queue_size=5)

        # === policy (torch-free) ===
        self.policy = self._build_policy()
        rospy.loginfo("groot_upper_node ready.")

    # -----------------------------------------------------------
    def _build_policy(self) -> PolicyClientLite:
        client = PolicyClientLite(
            host=self.args.policy_host,
            port=self.args.policy_port,
            timeout_ms=self.args.policy_timeout_ms,
        )
        rospy.loginfo(
            f"[policy] waiting for server @ {self.args.policy_host}:"
            f"{self.args.policy_port} ..."
        )
        if not client.wait_for_server(retries=self.args.policy_retries,
                                      interval_s=1.0):
            raise RuntimeError(
                f"PolicyServerLite @ {self.args.policy_host}:"
                f"{self.args.policy_port} unreachable"
            )
        rospy.loginfo(
            f"[policy] connected to {self.args.policy_host}:{self.args.policy_port}"
        )
        return client

    # -----------------------------------------------------------
    # ROS 回调
    # -----------------------------------------------------------
    def _cb_head_cam(self, msg): self._set_img("head", msg)
    def _cb_wl_cam(self, msg):   self._set_img("wl",   msg)
    def _cb_wr_cam(self, msg):   self._set_img("wr",   msg)

    def _set_img(self, which: str, msg: CompressedImage):
        arr = np.frombuffer(msg.data, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        with self._lock:
            if which == "head": self._head_bgr = img
            elif which == "wl": self._wl_bgr = img
            elif which == "wr": self._wr_bgr = img

    def _cb_arm_state(self, msg):
        with self._lock:
            self._arm_state_msg = msg

    def _cb_dex(self, msg):
        with self._lock:
            self._dex_msg = msg

    # -----------------------------------------------------------
    # 当前观测快照 (含 anchor)
    # -----------------------------------------------------------
    def _snapshot(self) -> Tuple[Optional[dict], Optional[KuavoState]]:
        with self._lock:
            ok = (
                self._head_bgr is not None
                and self._wl_bgr is not None
                and self._wr_bgr is not None
                and self._arm_state_msg is not None
            )
            if not ok:
                return None, None

            head_rgb = cv2.cvtColor(self._head_bgr, cv2.COLOR_BGR2RGB)
            wl_rgb   = cv2.cvtColor(self._wl_bgr,   cv2.COLOR_BGR2RGB)
            wr_rgb   = cv2.cvtColor(self._wr_bgr,   cv2.COLOR_BGR2RGB)

            arm_state_msg = self._arm_state_msg
            dex_msg = self._dex_msg

        # 双臂状态来自下位机整理后的 /groot/state/arm
        l_arm, r_arm = parse_groot_arm_state(arm_state_msg)

        # 灵巧手状态仍由上位机直接采集
        if dex_msg is None:
            l_hand = np.zeros(DIM_HAND_TOTAL // 2, dtype=np.float32)
            r_hand = np.zeros(DIM_HAND_TOTAL // 2, dtype=np.float32)
        else:
            l_hand, r_hand = parse_dexhand_state(dex_msg)

        state = KuavoState(
            left_arm=l_arm,
            left_hand=l_hand,
            right_arm=r_arm,
            right_hand=r_hand,
        )

        obs = build_groot_observation(
            state=state,
            head_cam_rgb=head_rgb,
            wrist_l_cam_rgb=wl_rgb,
            wrist_r_cam_rgb=wr_rgb,
            task_text=self.args.task,
        )

        return obs, state

    # -----------------------------------------------------------
    # 主循环
    # -----------------------------------------------------------
    def run(self):
        rate = rospy.Rate(self.args.action_hz)
        while not rospy.is_shutdown():
            # 1) 需要新 chunk？
            need_new = (
                self._arm_chunk is None
                or self._chunk_step >= min(self._exec_horizon, len(self._arm_chunk))
            )
            if need_new:
                obs, anchor = self._snapshot()
                if obs is None:
                    rospy.logwarn_throttle(2.0, "等待相机/状态话题就绪 ...")
                    rate.sleep()
                    continue
                t0 = time.time()
                try:
                    raw_action = self.policy.get_action(obs)
                except Exception as e:
                    rospy.logerr(f"policy.get_action failed: {e}")
                    rate.sleep()
                    continue
                infer_ms = (time.time() - t0) * 1000

                # anchor 是这次推理瞬间的关节角；arm delta 加 anchor 得到绝对值
                self._arm_chunk, self._hand_chunk = decode_action_chunk(raw_action, anchor)
                self._chunk_step = 0
                rospy.loginfo_throttle(
                    1.0, f"[infer] {infer_ms:.0f} ms  chunk_len={len(self._arm_chunk)}"
                )

            # 2) 取一帧
            arm_cmd  = self._arm_chunk[self._chunk_step]
            hand_cmd = self._hand_chunk[self._chunk_step]
            self._chunk_step += 1

            # 限位 + 平滑
            arm_cmd  = clip_arm(arm_cmd)
            hand_cmd = clip_hand(hand_cmd)
            arm_cmd  = smooth_arm(self._last_arm_published, arm_cmd,
                                  alpha=self.args.smooth_alpha)
            hand_cmd = smooth_hand(self._last_hand_published, hand_cmd,
                                   alpha=self.args.smooth_alpha)
            self._last_arm_published  = arm_cmd
            self._last_hand_published = hand_cmd

            # 3) 发布
            self._publish(arm_cmd, hand_cmd)

            rate.sleep()

    def _publish(self, arm_cmd, hand_cmd):
        # arm
        js = JointState()
        js.header.stamp = rospy.Time.now()
        js.name = [f"arm_joint_{i+1}" for i in range(14)]
        js.position = arm_cmd_to_14(arm_cmd).tolist()
        js.velocity = [0.0] * 14
        js.effort   = [0.0] * 14
        self.pub_arm.publish(js)

        # dex hand
        m = Float32MultiArray()
        m.layout.dim.append(MultiArrayDimension(label="dex", size=DIM_HAND_TOTAL, stride=DIM_HAND_TOTAL))
        m.data = hand_cmd_to_12(hand_cmd).tolist()
        self.pub_dex.publish(m)

        # heartbeat
        hb = Header()
        hb.stamp = rospy.Time.now()
        hb.frame_id = "groot_upper"
        self.pub_hb.publish(hb)


# ---------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task",
                    default="pick up the card and place it on the table",
                    help="自然语言任务，必须与微调数据集中的描述风格一致")

    ap.add_argument("--action-hz", type=float, default=10.0,
                    help="该节点发布 /groot/cmd/* 的频率")
    ap.add_argument("--execution-horizon", type=int, default=8,
                    help="每次推理后从 16 步 chunk 中实际执行多少步再重新推理")
    ap.add_argument("--smooth-alpha", type=float, default=0.5)

    # 相机话题（按你的实际启动名修改）
    ap.add_argument("--cam-head-topic",  default="/cam_h/color/image_raw/compressed")
    ap.add_argument("--cam-left-topic",  default="/cam_l/color/image_raw/compressed")
    ap.add_argument("--cam-right-topic", default="/cam_r/color/image_raw/compressed")

    # 远端推理服务 (torch 留在 GPU 机上)
    ap.add_argument("--policy-host", default="127.0.0.1",
                    help="policy_server_lite 所在 GPU 机的 IP")
    ap.add_argument("--policy-port", type=int, default=5555)
    ap.add_argument("--policy-timeout-ms", type=int, default=15000)
    ap.add_argument("--policy-retries", type=int, default=30,
                    help="启动时等服务端就绪的最多次数 (每次间隔 1s)")

    args = ap.parse_args()
    GrootUpperNode(args).run()


if __name__ == "__main__":
    main()
