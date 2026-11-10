#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=================================================================
 kuavo_groot_adapter.py
   Kuavo (P4 + dex_hand) ROS  <->  GR00T leju_bimanual_dex_config
=================================================================
modality (来自 examples/leju/leju_config.py):

  video    : head_cam_h, wrist_cam_l, wrist_cam_r           (T=1)
  state    : left_arm(7), left_hand(6),
             right_arm(7), right_hand(6)                    (T=1)
  action   : 同 state, T=16
             arm  -> RELATIVE delta(NON_EEF 关节空间)
             hand -> ABSOLUTE
  language : annotation.human.action.task_description

数据集 state/action 拼接顺序 (从 modality.json):
  [left_arm 0:7] [left_hand 7:13] [right_arm 13:20] [right_hand 20:26]

机器人侧:
  /sensors_data_raw (sensor_msgs/JointState).position 排列(28维):
       [左腿6][右腿6][左臂7][右臂7][头2]   <-- 也就是 [0:6][6:12][12:19][19:26][26:28]
  /dexhand/state(JointState 或 Float32MultiArray) 排列(12维):
       [左手6][右手6]
=================================================================
"""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np

# ---------------------------------------------------------------
# 1. Kuavo /sensors_data_raw 切片
# ---------------------------------------------------------------
LEG_SLICE       = slice(0, 12)
LEFT_ARM_SLICE  = slice(12, 19)
RIGHT_ARM_SLICE = slice(19, 26)
HEAD_SLICE      = slice(26, 28)   # 模型不预测头部，仅供调试

DIM_LEFT_ARM   = 7
DIM_RIGHT_ARM  = 7
DIM_LEFT_HAND  = 6
DIM_RIGHT_HAND = 6
DIM_HAND_TOTAL = DIM_LEFT_HAND + DIM_RIGHT_HAND  # 12
DIM_ARM_TOTAL  = DIM_LEFT_ARM + DIM_RIGHT_ARM    # 14
ACTION_HORIZON = 16


# ---------------------------------------------------------------
# 2. 数据类
# ---------------------------------------------------------------
@dataclass
class KuavoState:
    left_arm: np.ndarray    # (7,)  弧度
    left_hand: np.ndarray   # (6,)
    right_arm: np.ndarray   # (7,)
    right_hand: np.ndarray  # (6,)


@dataclass
class KuavoArmCmd:
    """一帧已经折算成绝对值的双臂关节目标"""
    left_arm: np.ndarray    # (7,) 绝对弧度
    right_arm: np.ndarray   # (7,) 绝对弧度


@dataclass
class KuavoHandCmd:
    """一帧灵巧手目标 (绝对)"""
    left_hand: np.ndarray   # (6,)
    right_hand: np.ndarray  # (6,)


# ---------------------------------------------------------------
# 3. ROS msg -> KuavoState
# ---------------------------------------------------------------
def parse_sensors_data_raw(joint_state_msg) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回 (left_arm7, right_arm7, head2)"""
    pos = np.asarray(joint_state_msg.position, dtype=np.float32)
    if pos.shape[0] < 28:
        raise ValueError(
            f"/sensors_data_raw position dim {pos.shape[0]} < 28; "
            "请确认 ROBOT_VERSION 与下位机 controller 已正常启动"
        )
    return (
        pos[LEFT_ARM_SLICE].copy(),
        pos[RIGHT_ARM_SLICE].copy(),
        pos[HEAD_SLICE].copy(),
    )

def parse_groot_arm_state(joint_state_msg) -> Tuple[np.ndarray, np.ndarray]:
    """
    解析下位机发布给上位机的 /groot/state/arm。

    约定：
      /groot/state/arm 是 sensor_msgs/JointState
      position 长度 = 14
      排列 = [left_arm7, right_arm7]
    """
    pos = np.asarray(joint_state_msg.position, dtype=np.float32)

    if pos.shape[0] < DIM_ARM_TOTAL:
        raise ValueError(
            f"/groot/state/arm position dim {pos.shape[0]} < 14; "
            "下位机发布的双臂状态维度不正确"
        )

    left_arm = pos[:DIM_LEFT_ARM].copy()
    right_arm = pos[DIM_LEFT_ARM:DIM_ARM_TOTAL].copy()

    return left_arm, right_arm

def parse_dexhand_state(dexhand_msg) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (left_hand6, right_hand6)。
    Leju 不同固件版本的消息类型不一样，这里兼容几种。"""
    if hasattr(dexhand_msg, "data"):                    # Float32MultiArray
        data = np.asarray(dexhand_msg.data, dtype=np.float32)
    elif hasattr(dexhand_msg, "position"):              # JointState
        data = np.asarray(dexhand_msg.position, dtype=np.float32)
    elif hasattr(dexhand_msg, "left_hand_position") and hasattr(
        dexhand_msg, "right_hand_position"
    ):
        data = np.concatenate([
            np.asarray(dexhand_msg.left_hand_position, dtype=np.float32),
            np.asarray(dexhand_msg.right_hand_position, dtype=np.float32),
        ])
    else:
        raise TypeError(f"unsupported dexhand msg type: {type(dexhand_msg)}")

    if data.shape[0] < DIM_HAND_TOTAL:
        data = np.pad(data, (0, DIM_HAND_TOTAL - data.shape[0]))
    data = data[:DIM_HAND_TOTAL]
    return data[:DIM_LEFT_HAND].copy(), data[DIM_LEFT_HAND:].copy()


# ---------------------------------------------------------------
# 4. 组装 policy 输入
# ---------------------------------------------------------------
def build_groot_observation(
    state: KuavoState,
    head_cam_rgb: np.ndarray,
    wrist_l_cam_rgb: np.ndarray,
    wrist_r_cam_rgb: np.ndarray,
    task_text: str,
) -> Dict:
    """构造 Gr00tPolicy.get_action() / PolicyClient.get_action() 的输入。
    图像必须是 HxWx3 uint8 **RGB** (注意不是 BGR)。
    """
    def _to_video(img: np.ndarray) -> np.ndarray:
        assert img.dtype == np.uint8 and img.ndim == 3 and img.shape[2] == 3, \
            f"camera image must be HxWx3 uint8 RGB, got {img.shape}/{img.dtype}"
        return img[None, None, ...]   # (B=1, T=1, H, W, 3)

    obs = {
        "video": {
            "head_cam_h":  _to_video(head_cam_rgb),
            "wrist_cam_l": _to_video(wrist_l_cam_rgb),
            "wrist_cam_r": _to_video(wrist_r_cam_rgb),
        },
        "state": {
            "left_arm":   state.left_arm[None, None, :].astype(np.float32),     # (1,1,7)
            "left_hand":  state.left_hand[None, None, :].astype(np.float32),    # (1,1,6)
            "right_arm":  state.right_arm[None, None, :].astype(np.float32),    # (1,1,7)
            "right_hand": state.right_hand[None, None, :].astype(np.float32),   # (1,1,6)
        },
        "language": {
            "annotation.human.action.task_description": [[task_text]],
        },
    }
    return obs


# ---------------------------------------------------------------
# 5. policy 输出 chunk -> 绝对关节角序列
#    这是最关键的一步：左/右臂是 RELATIVE delta，需要加 anchor
# ---------------------------------------------------------------
def decode_action_chunk(
    action_dict: Dict,
    anchor_state: KuavoState,
) -> Tuple[list, list]:
    """
    Args:
      action_dict   : policy 返回，包含
                      action.left_arm  (1,16,7) RELATIVE
                      action.left_hand (1,16,6) ABSOLUTE
                      action.right_arm (1,16,7) RELATIVE
                      action.right_hand(1,16,6) ABSOLUTE
      anchor_state  : 推理瞬间 (t=0) 的真实关节状态，
                      arm 的绝对目标 = anchor.arm + delta
    Returns:
      arm_cmds  : list[KuavoArmCmd]   长度 T(=16) 绝对值
      hand_cmds : list[KuavoHandCmd]  长度 T(=16) 绝对值
    """
    def _get(k: str, dim: int, T: int) -> np.ndarray:
        if k in action_dict:
            v = np.asarray(action_dict[k])
        else:
            # 兼容不同命名风格
            for kk in action_dict.keys():
                if kk.endswith(k.replace("action.", "")):
                    v = np.asarray(action_dict[kk])
                    break
            else:
                return np.zeros((T, dim), dtype=np.float32)
        return v[0].astype(np.float32)   # (T, dim)

    # 推断 chunk 长度
    T = None
    for v in action_dict.values():
        T = int(np.asarray(v).shape[1])
        break
    if T is None:
        T = ACTION_HORIZON

    la_delta = _get("action.left_arm",  DIM_LEFT_ARM,  T)
    lh_abs   = _get("action.left_hand", DIM_LEFT_HAND, T)
    ra_delta = _get("action.right_arm", DIM_RIGHT_ARM, T)
    rh_abs   = _get("action.right_hand",DIM_RIGHT_HAND,T)

    # arm: target[t] = anchor + delta[t]   (anchor 固定为推理时的关节角)
    la_abs = anchor_state.left_arm[None, :]  + la_delta
    ra_abs = anchor_state.right_arm[None, :] + ra_delta

    arm_cmds  = [KuavoArmCmd(left_arm=la_abs[t], right_arm=ra_abs[t]) for t in range(T)]
    hand_cmds = [KuavoHandCmd(left_hand=lh_abs[t], right_hand=rh_abs[t]) for t in range(T)]
    return arm_cmds, hand_cmds


# ---------------------------------------------------------------
# 6. 安全限位
# ---------------------------------------------------------------
# 双臂 14 关节软上下限 (参考 Kuavo URDF + 一般 7-DOF 协作臂范围, 按需收窄)
ARM_LIMITS_RAD = np.array(
    [
        # 左臂 7
        [-3.14,  3.14],   # 前摆
        [ 0.0,   2.50],   # 侧摆 (左臂只能向外)
        [-3.14,  3.14],   # 旋转
        [-2.27,  0.0 ],   # 肘
        [-3.14,  3.14],   # 腕旋转
        [-1.40,  1.40],   # 腕前摆
        [-1.40,  1.40],   # 腕侧摆
        # 右臂 7
        [-3.14,  3.14],
        [-2.50,  0.0 ],   # 右臂只能向外(对称符号相反)
        [-3.14,  3.14],
        [-2.27,  0.0 ],
        [-3.14,  3.14],
        [-1.40,  1.40],
        [-1.40,  1.40],
    ],
    dtype=np.float32,
)
LEFT_ARM_LIMITS  = ARM_LIMITS_RAD[:7]
RIGHT_ARM_LIMITS = ARM_LIMITS_RAD[7:]

# 灵巧手 0~1 归一化 (若你训练数据用的是角度，把这里改成对应角度上下限)
HAND_LIMITS = np.array([[0.0, 1.0]] * DIM_LEFT_HAND, dtype=np.float32)


def clip_arm(cmd: KuavoArmCmd) -> KuavoArmCmd:
    cmd.left_arm  = np.clip(cmd.left_arm,  LEFT_ARM_LIMITS[:, 0],  LEFT_ARM_LIMITS[:, 1])
    cmd.right_arm = np.clip(cmd.right_arm, RIGHT_ARM_LIMITS[:, 0], RIGHT_ARM_LIMITS[:, 1])
    return cmd


def clip_hand(cmd: KuavoHandCmd) -> KuavoHandCmd:
    cmd.left_hand  = np.clip(cmd.left_hand,  HAND_LIMITS[:, 0], HAND_LIMITS[:, 1])
    cmd.right_hand = np.clip(cmd.right_hand, HAND_LIMITS[:, 0], HAND_LIMITS[:, 1])
    return cmd


def smooth_arm(prev: Optional[KuavoArmCmd], cur: KuavoArmCmd, alpha: float = 0.5) -> KuavoArmCmd:
    if prev is None:
        return cur
    cur.left_arm  = alpha * cur.left_arm  + (1 - alpha) * prev.left_arm
    cur.right_arm = alpha * cur.right_arm + (1 - alpha) * prev.right_arm
    return cur


def smooth_hand(prev: Optional[KuavoHandCmd], cur: KuavoHandCmd, alpha: float = 0.5) -> KuavoHandCmd:
    if prev is None:
        return cur
    cur.left_hand  = alpha * cur.left_hand  + (1 - alpha) * prev.left_hand
    cur.right_hand = alpha * cur.right_hand + (1 - alpha) * prev.right_hand
    return cur


# ---------------------------------------------------------------
# 7. 拼接成 /kuavo_arm_traj 所需的 14 维顺序
# ---------------------------------------------------------------
def arm_cmd_to_14(cmd: KuavoArmCmd) -> np.ndarray:
    """ /kuavo_arm_traj 里 left=[1..7] right=[8..14] """
    return np.concatenate([cmd.left_arm, cmd.right_arm]).astype(np.float32)


def hand_cmd_to_12(cmd: KuavoHandCmd) -> np.ndarray:
    """ /control_robot_hand_position [left6, right6] """
    return np.concatenate([cmd.left_hand, cmd.right_hand]).astype(np.float32)
