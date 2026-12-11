"""乐聚 Kuavo 强脑手（qiangnao）6 路真机指令/反馈 ↔ v49 仿真 10 关节双向映射。

实机依据（已离线核对 2026-11-12 与 2026-12-02 两份真实 Bag）：
- `/dexhand/state` 顺序为每手 6 路 `[thumb, thumb_aux, index, middle, ring, pinky]`，
  数值范围 0（张开）到 100（闭合），对应 `/control_robot_hand_position` 的 `uint8[6]`。
- v49 仿真手每侧有 10 个位置驱动关节：
  `thumbCMC`（对掌旋转，`thumb_aux`）、`thumbMCP`（拇指弯曲，`thumb`），
  以及食/中/无名/小指各自的 `MCP + PIP` 耦合欠驱动对（共 8 轴）。
- 当前设备实测左右灵巧手 ROS 通道与物理左右手互换（`hand_profile="swapped_hands"`），
  详见 `pipeline/operate/kuavo_quest_head/capture_ik.py` 与 `WORKLOG.md`。
- 本模块的标称线性耦合系数来自 v49 MJCF 关节限位与 12-02 实机抓方块读数，
  `calibrated_on_hardware=False` 标明尚待真机开机后做单指低幅标定。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from pipeline.convert.bag_episode import DEFAULT_HAND_PROFILE, resolve_hand_profile

QIANGNAO_CHANNEL_NAMES = ("thumb", "thumb_aux", "index", "middle", "ring", "pinky")
HAND_PRESETS = ("cube_grasp", "bag_tripod", "pinch", "flat_spread")


def coerce_qiangnao_6(
    fingers: Sequence[float] | dict[str, float],
    *,
    fallback: Sequence[float] | None = None,
    name: str = "fingers_6",
) -> list[float]:
    """将 6 维列表或按手指名索引的字典规整为 6 路强脑手指令 `[0..100]`。"""
    base = _validate_six(fallback, "fallback") if fallback is not None else [0.0] * 6
    if isinstance(fingers, dict):
        unknown = set(fingers.keys()) - set(QIANGNAO_CHANNEL_NAMES)
        if unknown:
            raise ValueError(f"{name} 包含未知手指通道：{sorted(unknown)}，允许 {QIANGNAO_CHANNEL_NAMES}")
        merged = [float(fingers.get(ch, base[idx])) for idx, ch in enumerate(QIANGNAO_CHANNEL_NAMES)]
        return _validate_six(merged, name)
    return _validate_six(fingers, name)

SIM_10_JOINTS = {
    "left": (
        "l_thumbCMC",
        "l_thumbMCP",
        "l_indexMCP",
        "l_indexPIP",
        "l_middleMCP",
        "l_middlePIP",
        "l_ringMCP",
        "l_ringPIP",
        "l_littleMCP",
        "l_littlePIP",
    ),
    "right": (
        "r_thumbCMC",
        "r_thumbMCP",
        "r_indexMCP",
        "r_indexPIP",
        "r_middleMCP",
        "r_middlePIP",
        "r_ringMCP",
        "r_ringPIP",
        "r_littleMCP",
        "r_littlePIP",
    ),
}

# v49 MJCF 各手指关节最大角（弧度），与 `.venv/kuavo-hand-s49/xml/biped_s49.xml` 一致
SIM_10_MAX_RAD = (
    1.5708,  # thumbCMC (thumb_aux)
    0.8727,  # thumbMCP (thumb)
    1.3090,  # indexMCP
    2.0944,  # indexPIP
    1.3090,  # middleMCP
    2.0944,  # middlePIP
    1.3090,  # ringMCP
    2.0944,  # ringPIP
    1.3090,  # littleMCP
    2.0944,  # littlePIP
)


@dataclass(frozen=True)
class QiangnaoCalibration:
    """标称 6↔10 关节映射参数。真机标定前保持 calibrated_on_hardware=False。"""

    thumb_cmc_scale: float = 1.0
    thumb_mcp_scale: float = 1.0
    finger_mcp_scale: float = 1.0
    finger_pip_scale: float = 1.0
    calibrated_on_hardware: bool = False


DEFAULT_CALIBRATION = QiangnaoCalibration()


def _validate_six(values: Sequence[float], name: str = "qiangnao_6") -> list[float]:
    if len(values) != 6:
        raise ValueError(f"{name} 必须为 6 维，收到 {len(values)} 维")
    out = []
    for v in values:
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError(f"{name} 包含非有限值")
        out.append(max(0.0, min(100.0, fv)))
    return out


def qiangnao_6_to_sim_10(
    cmd_6: Sequence[float],
    *,
    finger_max_rad: Sequence[float] = SIM_10_MAX_RAD,
    calibration: QiangnaoCalibration = DEFAULT_CALIBRATION,
) -> list[float]:
    """将 6 路强脑手值 [0..100] 映射为 v49 仿真 10 关节目标角（弧度）。"""
    c = _validate_six(cmd_6, "cmd_6")
    if len(finger_max_rad) != 10:
        raise ValueError(f"finger_max_rad 必须为 10 维，收到 {len(finger_max_rad)} 维")
    frac = [v / 100.0 for v in c]
    thumb, thumb_aux, index_f, middle_f, ring_f, pinky_f = frac
    raw_fracs = (
        thumb_aux * calibration.thumb_cmc_scale,
        thumb * calibration.thumb_mcp_scale,
        index_f * calibration.finger_mcp_scale,
        index_f * calibration.finger_pip_scale,
        middle_f * calibration.finger_mcp_scale,
        middle_f * calibration.finger_pip_scale,
        ring_f * calibration.finger_mcp_scale,
        ring_f * calibration.finger_pip_scale,
        pinky_f * calibration.finger_mcp_scale,
        pinky_f * calibration.finger_pip_scale,
    )
    return [
        max(0.0, min(float(mx), float(mx) * max(0.0, min(1.0, f))))
        for f, mx in zip(raw_fracs, finger_max_rad)
    ]


def sim_10_to_qiangnao_6(
    qpos_10: Sequence[float],
    *,
    finger_max_rad: Sequence[float] = SIM_10_MAX_RAD,
    calibration: QiangnaoCalibration = DEFAULT_CALIBRATION,
) -> list[float]:
    """将 v49 仿真 10 关节角（弧度）反算为 6 路强脑手读数 [0..100]。"""
    if len(qpos_10) != 10 or len(finger_max_rad) != 10:
        raise ValueError("qpos_10 与 finger_max_rad 必须均为 10 维")
    norm = [
        max(0.0, min(1.0, float(q) / float(mx))) if float(mx) > 0 else 0.0
        for q, mx in zip(qpos_10, finger_max_rad)
    ]
    thumb_aux = norm[0] / max(1e-6, calibration.thumb_cmc_scale)
    thumb = norm[1] / max(1e-6, calibration.thumb_mcp_scale)
    four = []
    for base in (2, 4, 6, 8):
        f_mcp = norm[base] / max(1e-6, calibration.finger_mcp_scale)
        f_pip = norm[base + 1] / max(1e-6, calibration.finger_pip_scale)
        four.append(0.5 * (f_mcp + f_pip))
    return [round(max(0.0, min(100.0, 100.0 * v)), 2) for v in (thumb, thumb_aux, *four)]


def normalized_open_to_qiangnao_6(open_level: float, *, preset: str = "cube_grasp") -> list[int]:
    """将 ASPIRE 归一化夹爪开合度（1.0=全开, 0.0=闭合）换算为真机 uint8[6]（0–100）。

    - `cube_grasp`：保持拇指预对掌位（thumb_aux=70, thumb=10），四指按开合度 0–92 联动，
      在 MuJoCo 抓/叠小方块与真机对掌夹持语义一致。
    - `bag_tripod`：按 12-02 实机抓方块 Bag 读数模式，闭合时拇指同步收紧（thumb=83, thumb_aux=99）。
    """
    if not math.isfinite(float(open_level)):
        raise ValueError("open_level 必须为有限数值")
    grip = max(0.0, min(1.0, 1.0 - float(open_level)))
    if preset == "cube_grasp":
        four = int(round(92.0 * grip))
        return [10, 70, four, four, four, four]
    if preset == "bag_tripod":
        thumb = int(round(83.0 * grip))
        four = int(round(92.0 * grip))
        return [thumb, 99, four, four, four, four]
    if preset == "pinch":
        # 精细对指捏取（拇指对掌 + 食指闭合，中/无名/小指轻弯退让，适配衣角/薄件）
        thumb = int(round(78.0 * grip))
        index_f = int(round(76.0 * grip))
        rest = int(round(15.0 * grip))
        return [thumb, 95, index_f, rest, rest, rest]
    if preset == "flat_spread":
        # 五指展平手型（适配抚平衣物/轻推）
        return [0, 15, 0, 0, 0, 0]
    raise ValueError(f"未知的强脑手抓取预设：{preset}（支持 {HAND_PRESETS}）")


def qiangnao_6_to_normalized_open(values_6: Sequence[float]) -> float:
    """从 6 路强脑手状态 [0..100] 反算 ASPIRE 归一化开合度（1.0=全开, 0.0=闭合）。"""
    c = _validate_six(values_6, "values_6")
    # 以四指平均弯曲度为主反映抓握开合状态（与 12-02 Bag 中食/中指受方块阻挡的规律一致）
    four_mean = sum(c[2:6]) / 4.0
    return round(max(0.0, min(1.0, 1.0 - four_mean / 92.0)), 4)


def physical_to_ros_hands(
    physical_left_6: Sequence[float],
    physical_right_6: Sequence[float],
    *,
    hand_profile: str = DEFAULT_HAND_PROFILE,
) -> tuple[list[int], list[int]]:
    """将物理左/右手 6 路指令 [0..100] 转换为 ROS `/control_robot_hand_position` 的左右字段。"""
    profile, _ = resolve_hand_profile(hand_profile)
    left = [int(round(v)) for v in _validate_six(physical_left_6, "physical_left_6")]
    right = [int(round(v)) for v in _validate_six(physical_right_6, "physical_right_6")]
    if profile == "swapped_hands":
        return right, left
    return left, right


def ros_to_physical_hands(
    ros_state_12: Sequence[float],
    *,
    hand_profile: str = DEFAULT_HAND_PROFILE,
) -> tuple[list[float], list[float]]:
    """将 ROS `/dexhand/state` 12 维反馈拆解为物理 `(left_6, right_6)`（范围 0..100）。"""
    if len(ros_state_12) != 12:
        raise ValueError(f"ros_state_12 必须为 12 维，收到 {len(ros_state_12)} 维")
    ros_left = _validate_six(ros_state_12[0:6], "ros_left_6")
    ros_right = _validate_six(ros_state_12[6:12], "ros_right_6")
    profile, _ = resolve_hand_profile(hand_profile)
    if profile == "swapped_hands":
        return ros_right, ros_left
    return ros_left, ros_right
