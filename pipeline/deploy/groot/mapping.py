"""Kuavo ROS 话题与 GR00T 模型输入输出之间的映射。上位机、下位机和推理服务共用这一份。

规则与训练数据一致（见数据集 meta/kuavo_source.json 和 runs/demo-clean-2026-12-07/脚本/export_by_hand_v2.py）：

- 状态 26 维 = [左臂 7, 左手 6, 右臂 7, 右手 6]，左右指机器人的物理左右。
  - 手臂：/sensors_data_raw 的 joint_data.joint_q[12:19]（左）、[19:26]（右），弧度。
  - 手指：/dexhand/state 的 position，0–100 除以 100。物理左手是哪 6 路由 hand_channel_mapping 决定。
- 动作 26 维，排列同上。
  - 手臂：/kuavo_arm_traj 的 position，度换算成弧度，是绝对目标角。GR00T 推理时已经把相对动作还原成绝对角，
    部署时不能再加当前角度。
  - 手指：/control_robot_hand_position 的 left_hand_position / right_hand_position，0–100 除以 100。
    物理左手写哪个字段由 hand_channel_mapping 决定。
- 图像：三路 JPEG 解码成 RGB，不缩放。模型的 wrist_cam_l / wrist_cam_r 指物理左右腕，各自取哪个话题由 camera_topics 决定；
  头部图像按 head_export_rotation_degrees 旋转（训练时用 PIL 的 Image.rotate(180)）。

本模块只依赖 numpy；decode_jpeg 用到 PIL，只在推理服务和离线核对时调用。兼容 Python 3.8。
"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np

GROUPS = ("left_arm", "left_hand", "right_arm", "right_hand")
DIMS = {"left_arm": 7, "left_hand": 6, "right_arm": 7, "right_hand": 6}
CAMERA_KEYS = ("head_cam_h", "wrist_cam_l", "wrist_cam_r")
LANGUAGE_KEY = "annotation.human.action.task_description"
LEFT_ARM = slice(12, 19)
RIGHT_ARM = slice(19, 26)
HAND_FIELDS = ("left_hand_position", "right_hand_position")


class MappingError(ValueError):
    pass


class DeployProfile:
    """一套数据的部署映射。从数据集的 kuavo_source.json 或同结构的 profile JSON 读取。"""

    def __init__(self, task: str, camera_topics: Dict[str, str], head_rotation: int,
                 hand_feedback: Dict[str, Tuple[int, int]], hand_command_field: Dict[str, str],
                 arm_envelope: dict = None):
        if set(camera_topics) != set(CAMERA_KEYS):
            raise MappingError(f"camera_topics 必须正好包含 {CAMERA_KEYS}")
        if head_rotation not in (0, 180):
            raise MappingError("头部旋转只支持 0 或 180 度")
        for side in ("physical_left", "physical_right"):
            a, b = hand_feedback[side]
            if b - a != 6 or a not in (0, 6):
                raise MappingError(f"{side} 的反馈下标必须是 [0,6] 或 [6,12]")
            if hand_command_field[side] not in HAND_FIELDS:
                raise MappingError(f"{side} 的指令字段必须是 {HAND_FIELDS} 之一")
        if hand_feedback["physical_left"] == hand_feedback["physical_right"]:
            raise MappingError("左右手的反馈下标不能相同")
        if hand_command_field["physical_left"] == hand_command_field["physical_right"]:
            raise MappingError("左右手的指令字段不能相同")
        self.task = task
        self.camera_topics = dict(camera_topics)
        self.head_rotation = head_rotation
        self.hand_feedback = {k: tuple(v) for k, v in hand_feedback.items()}
        self.hand_command_field = dict(hand_command_field)
        # 训练数据里手臂动作的范围（[左7, 右7]，弧度）和允许外扩的余量；下位机据此拒绝超出范围的目标
        self.arm_envelope = None
        if arm_envelope:
            lo = _finite(arm_envelope["min"], 14, "arm_envelope_rad.min")
            hi = _finite(arm_envelope["max"], 14, "arm_envelope_rad.max")
            margin = float(arm_envelope.get("margin_rad", 0.0))
            if (lo > hi).any() or not 0 <= margin < 1:
                raise MappingError("arm_envelope_rad 不合法")
            self.arm_envelope = {"min": lo.tolist(), "max": hi.tolist(), "margin_rad": margin}

    @classmethod
    def load(cls, path) -> "DeployProfile":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        hm = d["hand_channel_mapping"]
        return cls(
            task=d["task"],
            camera_topics=d["camera_topics"],
            head_rotation=int(d.get("head_export_rotation_degrees", 0)),
            hand_feedback={k: tuple(v["feedback_indices"]) for k, v in hm.items()},
            hand_command_field={k: v["command_field"] for k, v in hm.items()},
            arm_envelope=d.get("arm_envelope_rad"),
        )

    def to_json(self) -> dict:
        out = {
            "task": self.task,
            "camera_topics": self.camera_topics,
            "head_export_rotation_degrees": self.head_rotation,
            "hand_channel_mapping": {
                side: {"feedback_indices": list(self.hand_feedback[side]),
                       "command_field": self.hand_command_field[side]}
                for side in ("physical_left", "physical_right")
            },
        }
        if self.arm_envelope:
            out["arm_envelope_rad"] = self.arm_envelope
        return out

    def topic_for(self, camera_key: str) -> str:
        return self.camera_topics[camera_key]


# ---------------------------------------------------------------- 状态

def _finite(values, n, name) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64).reshape(-1)
    if arr.shape[0] != n:
        raise MappingError(f"{name} 需要 {n} 维，收到 {arr.shape[0]} 维")
    if not np.isfinite(arr).all():
        raise MappingError(f"{name} 含非有限值")
    return arr


def state_vector(joint_q: Sequence[float], dexhand_position: Sequence[float],
                 profile: DeployProfile) -> np.ndarray:
    """/sensors_data_raw 的 joint_q 与 /dexhand/state 的 position → 26 维状态（与训练集 observation.state 相同）。"""
    q = np.asarray(joint_q, dtype=np.float64).reshape(-1)
    if q.shape[0] < 26 or not np.isfinite(q[12:26]).all():
        raise MappingError(f"joint_q 至少 26 维且手臂段有限，收到 {q.shape[0]} 维")
    hand = _finite(dexhand_position, 12, "/dexhand/state")
    if hand.min() < 0 or hand.max() > 100:
        raise MappingError("/dexhand/state 超出 0–100")
    la, lb = profile.hand_feedback["physical_left"]
    ra, rb = profile.hand_feedback["physical_right"]
    return np.concatenate([q[LEFT_ARM], hand[la:lb] * 0.01, q[RIGHT_ARM], hand[ra:rb] * 0.01]).astype(np.float32)


def state_vector_from_arm14(arm14: Sequence[float], dexhand_position: Sequence[float],
                            profile: DeployProfile) -> np.ndarray:
    """下位机转发的 /groot/state/arm（[左7, 右7] 弧度，取自 joint_q[12:26]）加 /dexhand/state → 26 维状态。"""
    arm = _finite(arm14, 14, "/groot/state/arm")
    return state_vector(np.concatenate([np.zeros(12), arm]), dexhand_position, profile)


def split_groups(vec26: Sequence[float]) -> Dict[str, np.ndarray]:
    v = np.asarray(vec26, dtype=np.float32).reshape(-1)
    if v.shape[0] != 26:
        raise MappingError(f"需要 26 维，收到 {v.shape[0]} 维")
    out, o = {}, 0
    for g in GROUPS:
        out[g] = v[o:o + DIMS[g]]
        o += DIMS[g]
    return out


def action_vector_from_commands(arm_traj_deg: Sequence[float], left_hand_position: Sequence[float],
                                right_hand_position: Sequence[float], profile: DeployProfile) -> np.ndarray:
    """录到的 /kuavo_arm_traj（度）和 /control_robot_hand_position → 26 维动作（与训练集 action 相同）。用于离线核对。"""
    arm = _finite(arm_traj_deg, 14, "/kuavo_arm_traj") * (math.pi / 180)
    fields = {"left_hand_position": _finite(left_hand_position, 6, "left_hand_position"),
              "right_hand_position": _finite(right_hand_position, 6, "right_hand_position")}
    lh = fields[profile.hand_command_field["physical_left"]] * 0.01
    rh = fields[profile.hand_command_field["physical_right"]] * 0.01
    return np.concatenate([arm[:7], lh, arm[7:], rh]).astype(np.float32)


# ---------------------------------------------------------------- 图像

def decode_jpeg(payload: bytes) -> np.ndarray:
    """JPEG/PNG → HxWx3 uint8 RGB。与训练导出相同，用 PIL 解码。"""
    from PIL import Image

    with Image.open(io.BytesIO(bytes(payload))) as im:
        return np.asarray(im.convert("RGB"))


def model_image(camera_key: str, rgb: np.ndarray, profile: DeployProfile) -> np.ndarray:
    """某个模型相机键对应话题的原始 RGB → 送入模型的图像（头部按训练时的方式旋转）。"""
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] != 3 or img.dtype != np.uint8:
        raise MappingError(f"{camera_key} 需要 HxWx3 uint8，收到 {img.shape}/{img.dtype}")
    if camera_key == "head_cam_h" and profile.head_rotation == 180:
        img = img[::-1, ::-1]  # 与 PIL Image.rotate(180) 逐像素相同
    return np.ascontiguousarray(img)


def build_observation(images: Dict[str, np.ndarray], state26: Sequence[float], task: str) -> dict:
    """模型相机键 → 已处理图像，加 26 维状态和任务描述，组成 Gr00tPolicy.get_action 需要的字典（批量 1）。"""
    groups = split_groups(state26)
    return {
        "video": {k: np.asarray(images[k], dtype=np.uint8)[None, None] for k in CAMERA_KEYS},
        "state": {g: groups[g][None, None, :].astype(np.float32) for g in GROUPS},
        "language": {LANGUAGE_KEY: [[task]]},
    }


# ---------------------------------------------------------------- 动作 → 机器人指令

def action_chunk(action: dict) -> np.ndarray:
    """推理服务返回的动作字典 → (T, 26)。键名带不带 "action." 前缀都认。"""
    parts = []
    for g in GROUPS:
        v = action.get(g, action.get("action." + g))
        if v is None:
            raise MappingError(f"动作缺少 {g}")
        v = np.asarray(v, dtype=np.float64)
        if v.ndim == 3:
            if v.shape[0] != 1:
                raise MappingError(f"{g} 批量维应为 1，收到 {v.shape}")
            v = v[0]
        if v.ndim != 2 or v.shape[1] != DIMS[g]:
            raise MappingError(f"{g} 形状应为 (T,{DIMS[g]})，收到 {v.shape}")
        parts.append(v)
    if len({p.shape[0] for p in parts}) != 1:
        raise MappingError("各组动作步数不一致")
    out = np.concatenate(parts, axis=1)
    if not np.isfinite(out).all():
        raise MappingError("动作含非有限值")
    return out


def robot_command(action26: Sequence[float], profile: DeployProfile) -> Tuple[List[float], Dict[str, List[float]]]:
    """一步 26 维绝对动作 → (/kuavo_arm_traj 用的 14 维弧度 [左7, 右7], {指令字段: 6 维 0–100})。

    手臂是绝对目标角，直接使用；弧度到度的换算在下位机出口做。手指乘 100 后按 hand_channel_mapping 放进 ROS 字段。
    """
    g = split_groups(action26)
    arm = np.concatenate([g["left_arm"], g["right_arm"]]).astype(np.float64)
    fields = {
        profile.hand_command_field["physical_left"]: (np.asarray(g["left_hand"], dtype=np.float64) * 100.0),
        profile.hand_command_field["physical_right"]: (np.asarray(g["right_hand"], dtype=np.float64) * 100.0),
    }
    return arm.tolist(), {k: v.tolist() for k, v in fields.items()}


def hand_command_12(fields: Dict[str, Sequence[float]]) -> List[float]:
    """{left_hand_position, right_hand_position} → 12 维 [left_hand_position 6, right_hand_position 6]（ROS 字段顺序）。"""
    return list(fields["left_hand_position"]) + list(fields["right_hand_position"])


def hand_fields_u8(cmd12: Sequence[float]) -> Tuple[List[int], List[int]]:
    """12 维 ROS 字段顺序的 0–100 → 两个 uint8[6]，截断到 0–100 后四舍五入。"""
    v = _finite(cmd12, 12, "dex_hand 指令")
    v = np.clip(np.rint(v), 0, 100).astype(int)
    return v[:6].tolist(), v[6:].tolist()
