"""Kuavo v45+v49 双臂「方块入盒」MuJoCo 仿真环境与 ASPIRE 公开工具适配层。

基于 2026-12-07 实机清洗数据集（`kuravo_bags/clean/20261207-put-foam-block-in-box/`，19 段
`put the foam block in the box` 左右手真机演示 + B5 撞盒 / C1 落盒外失败特征）建模：
- 固定底座 Kuavo v45 + v49 双手（左/右 7 轴臂 + 左/右 10 轴灵巧手 + l/r_grasp_tcp）。
- 桌面中央放置可倾倒的开放式纸盒（自由刚体 `freejoint`，可真实复现 B5 撞盒倾倒），
  橙色泡棉方块摆放在桌面左侧或右侧摆位点，要求自动选择同侧手臂抓取、抬高越过盒沿、
  居中释放入盒并安全撤离。
- 严格遵循 ASPIRE 沙箱边界：仅暴露公开头部 RGB-D 感知、点云几何与双臂/双手运动原语，
  不向生成代码暴露任何仿真真值状态。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import imageio.v2 as imageio
import mujoco
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from cap_harness.contracts import (
    CameraObservation,
    ExecutionResult,
    ExecutionStatus,
    IKResult,
    LocalizationResult,
    ObjectGeometry,
    Observation,
    PointCloud,
    Pose,
    RobotState,
    Segmentation,
    SegmentationSet,
    TaskContext,
)
from cap_harness.errors import ApiError, ErrorCode
from cap_harness.geometry import mask_to_point_cloud as cap_mask_to_point_cloud
from cap_harness.geometry import matrix_to_pose
from cap_harness.registry import SHARED_PUBLIC_TOOL_NAMES, ToolRegistry
from pipeline.aspire.body_sway import BodySway, add_sway_joints
from pipeline.aspire.qiangnao_mapping import (
    HAND_PRESETS,
    QIANGNAO_CHANNEL_NAMES,
    coerce_qiangnao_6,
    normalized_open_to_qiangnao_6,
    qiangnao_6_to_normalized_open,
    qiangnao_6_to_sim_10,
    sim_10_to_qiangnao_6,
)
from pipeline.aspire.real_dynamics import LeftRealDynamics, add_finger_linkage, moved_hand
from pipeline.aspire.sim_observe import software_egl_device

WIDTH, HEIGHT = 640, 480
BASE_FRAME = "base_link"
HEAD_CAMERA = "head_cam_h"
LEFT_WRIST_CAMERA = "wrist_cam_l"
RIGHT_WRIST_CAMERA = "wrist_cam_r"
SIDE_CAMERA = "side_cam"
SIM_CAMERAS = (HEAD_CAMERA, LEFT_WRIST_CAMERA, RIGHT_WRIST_CAMERA)

L_ARM = tuple(f"zarm_l{i}_joint" for i in range(1, 8))
R_ARM = tuple(f"zarm_r{i}_joint" for i in range(1, 8))
ARM_JOINTS = {"left": L_ARM, "right": R_ARM}

L_HAND_BODIES = (
    "l_palm",
    "l_thumb_prox",
    "l_Index_prox",  # biped_s49.xml 原始命名大写 I
    "l_middle_prox",
    "l_ring_prox",
    "l_little_prox",
)
R_HAND_BODIES = (
    "r_palm",
    "r_thumb_prox",
    "r_index_prox",
    "r_middle_prox",
    "r_ring_prox",
    "r_little_prox",
)
HAND_BODIES = {"left": L_HAND_BODIES, "right": R_HAND_BODIES}
WRIST_BODIES = {"left": "zarm_l7_link", "right": "zarm_r7_link"}
TCP_SITES = {"left": "l_grasp_tcp", "right": "r_grasp_tcp"}
TCP_LOCAL_POS = {
    "left": (-0.020, -0.040, -0.148),
    "right": (-0.020, 0.040, -0.148),
}

BASE_HEIGHT = 0.98
TABLE_HEIGHT = 0.96
BLOCK_HALF = 0.028  # 5.6 cm 橙色泡棉方块（兼顾真机尺寸与 v49 灵巧手夹持开口）
BLOCK_SIZE = 2.0 * BLOCK_HALF
BLOCK_MASS = 0.026  # 轻量泡棉方块（26 g）

# 纸盒自由刚体参数（对应 2026-12-07 实机桌面中央纸盒，撞击侧壁会真实倾倒/移位）
BOX_OUTER_X = 0.176
BOX_OUTER_Y = 0.176
BOX_HEIGHT = 0.128
BOX_WALL = 0.008
BOX_FLOOR = 0.008
BOX_INNER_HALF_X = BOX_OUTER_X / 2.0 - BOX_WALL
BOX_INNER_HALF_Y = BOX_OUTER_Y / 2.0 - BOX_WALL
BOX_MASS = 0.24

HOLD_SECONDS = 0.8
BOX_MAX_TILT_DEG = 15.0
BOX_MAX_SHIFT_M = 0.055

# left_760_cal1231 与 left_760 是同一场景，关节、相机、手和桌面按 2026-12-31 左臂标定成套换算。
SCENE_PROFILES = {name: Path(__file__).with_name(f"scene_{name}.json") for name in ("left_760", "left_760_cal1231")}


@dataclass(frozen=True)
class SceneSpec:
    """桌面、方块、纸盒和相机的几何参数。默认值就是上面的常量，实测场景从 JSON 读取。"""

    table_height: float
    block_half: tuple[float, float, float]
    block_mass: float
    box_outer: tuple[float, float]
    box_height: float
    box_wall: float
    box_floor: float
    box_mass: float
    base_pos: tuple[float, float, float]
    profile: dict | None = None

    @property
    def base_rotation(self) -> np.ndarray:
        """让实测桌面法向与世界 +Z 重合的机身姿态，机身前向仍在世界 XZ 平面。"""
        if self.profile is None:
            return np.eye(3)
        up = np.array(self.profile["table"]["plane_in_base"][:3], dtype=float)
        up /= np.linalg.norm(up)
        forward = np.array([1.0, 0.0, 0.0]) - up * up[0]
        forward /= np.linalg.norm(forward)
        return np.stack([forward, np.cross(up, forward), up])

    def world_xy(self, x_base: float, y_base: float) -> tuple[float, float]:
        """基座系 x、y 处的桌面点，换到世界系。"""
        a, b, c, d = self.profile["table"]["plane_in_base"]
        point = np.array([x_base, y_base, -(d + a * x_base + b * y_base) / c])
        world = self.base_rotation @ point
        return float(world[0]), float(world[1])


def scene_spec(case: dict) -> SceneSpec:
    """case 带 `profile` 时用实测场景，否则沿用模块常量。"""
    name = case.get("profile")
    if name is None:
        return SceneSpec(
            table_height=TABLE_HEIGHT, block_half=(BLOCK_HALF,) * 3, block_mass=BLOCK_MASS,
            box_outer=(BOX_OUTER_X, BOX_OUTER_Y), box_height=BOX_HEIGHT, box_wall=BOX_WALL,
            box_floor=BOX_FLOOR, box_mass=BOX_MASS, base_pos=(0.0, 0.0, BASE_HEIGHT),
        )
    if name not in SCENE_PROFILES:
        raise ValueError(f"没有名为 {name!r} 的实测场景，可选 {sorted(SCENE_PROFILES)}")
    p = json.loads(SCENE_PROFILES[name].read_text(encoding="utf-8"))
    if "plane_in_base" in case:  # 机器人重新站位后，桌面平面以当次测量为准
        p["table"]["plane_in_base"] = [float(v) for v in case["plane_in_base"]]
    for section, values in case.get("overrides", {}).items():  # 批量生成时在实测值附近随机变化
        p[section].update(values)
    table, block, box = p["table"], p["block"], p["box"]
    normal = np.linalg.norm(table["plane_in_base"][:3])
    return SceneSpec(
        table_height=table["height_m"], block_half=tuple(block["half_size_m"]), block_mass=block["mass_kg"],
        box_outer=tuple(box["outer_m"]), box_height=box["height_m"], box_wall=box["wall_m"],
        box_floor=box["floor_m"], box_mass=box["mass_kg"],
        base_pos=(0.0, 0.0, table["height_m"] + table["plane_in_base"][3] / normal), profile=p,
    )


def real_cases(name: str = "left_760") -> tuple[dict, ...]:
    """实测场景里真机抓过的方块位置。"""
    spec = scene_spec({"profile": name})
    box = spec.world_xy(*spec.profile["box"]["center_xy_base_m"])
    return tuple(
        {
            "id": f"{name}-{item['id']}",
            "profile": name,
            "expected_arm": "left",
            "block_xy": spec.world_xy(*item["block_center_base_m"][:2]),
            "block_yaw_deg": item["block_yaw_deg"],
            "box_xy": box,
        }
        for item in spec.profile["real_grasps"]["items"]
    )


# 左右手共用同一腕部抓握姿态：手指朝前 +X，拇指朝上 +Z，掌心朝内（左掌 -Y、右掌 +Y）
DEFAULT_GRASP_ROT = np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]])
DEFAULT_GRASP_QUAT_WXYZ = tuple(
    float(x) for x in Rotation.from_matrix(DEFAULT_GRASP_ROT).as_quat(scalar_first=True)
)
HOME_ARM_QPOS = {
    "left": np.array([-0.55, 0.15, 0.15, -1.15, 0.0, 0.0, 0.0], dtype=np.float64),
    "right": np.array([-0.55, -0.15, -0.15, -1.15, 0.0, 0.0, 0.0], dtype=np.float64),
}

# 依据 2026-12-07 19 段清洗 Bag（A/B/C 三批左右手实测摆位分布）划分开发集与独立留出评测集
SCENES = {
    "development": (
        {
            "id": "dev-right-1",
            "expected_arm": "right",
            "block_xy": (0.48, -0.30),
            "box_xy": (0.49, 0.00),
            "head_pitch_deg": -5.0,
        },
        {
            "id": "dev-left-1",
            "expected_arm": "left",
            "block_xy": (0.48, 0.30),
            "box_xy": (0.49, 0.00),
            "head_pitch_deg": -5.0,
        },
        {
            "id": "dev-right-2",
            "expected_arm": "right",
            "block_xy": (0.45, -0.27),
            "box_xy": (0.50, -0.02),
            "head_pitch_deg": -8.0,
        },
        {
            "id": "dev-left-2",
            "expected_arm": "left",
            "block_xy": (0.45, 0.27),
            "box_xy": (0.50, 0.02),
            "head_pitch_deg": -8.0,
        },
    ),
    "held_out": (
        {
            "id": "held_out-right-1",
            "expected_arm": "right",
            "block_xy": (0.50, -0.32),
            "box_xy": (0.49, -0.01),
            "head_pitch_deg": -10.0,
        },
        {
            "id": "held_out-left-1",
            "expected_arm": "left",
            "block_xy": (0.50, 0.32),
            "box_xy": (0.49, 0.01),
            "head_pitch_deg": -10.0,
        },
        {
            "id": "held_out-right-2",
            "expected_arm": "right",
            "block_xy": (0.46, -0.31),
            "box_xy": (0.48, 0.01),
            "head_pitch_deg": -3.0,
        },
        {
            "id": "held_out-left-2",
            "expected_arm": "left",
            "block_xy": (0.46, 0.31),
            "box_xy": (0.48, -0.01),
            "head_pitch_deg": -3.0,
        },
    ),
    # 难场景基准（旋转方块 + 不同盒高 + 桌面干扰物 + 偏置盒位，用于多代进化搜索筛选更鲁棒的策略）
    "hard_eval": (
        {
            "id": "hard-right-1",
            "expected_arm": "right",
            "block_xy": (0.51, -0.33),
            "block_yaw_deg": 28.0,
            "box_xy": (0.48, 0.02),
            "box_height": 0.140,
            "head_pitch_deg": -10.5,
            "distractors": ((0.52, 0.25, "blue"), (0.43, -0.17, "green")),
        },
        {
            "id": "hard-left-1",
            "expected_arm": "left",
            "block_xy": (0.51, 0.33),
            "block_yaw_deg": -32.0,
            "box_xy": (0.48, -0.02),
            "box_height": 0.140,
            "head_pitch_deg": -10.5,
            "distractors": ((0.52, -0.25, "green"), (0.43, 0.17, "blue")),
        },
        {
            "id": "hard-right-2",
            "expected_arm": "right",
            "block_xy": (0.44, -0.25),
            "block_yaw_deg": -24.0,
            "box_xy": (0.52, -0.03),
            "box_height": 0.136,
            "head_pitch_deg": 0.5,
            "distractors": ((0.46, 0.28, "blue"),),
        },
        {
            "id": "hard-left-2",
            "expected_arm": "left",
            "block_xy": (0.44, 0.25),
            "block_yaw_deg": 25.0,
            "box_xy": (0.52, 0.03),
            "box_height": 0.136,
            "head_pitch_deg": 0.5,
            "distractors": ((0.46, -0.28, "green"),),
        },
        # 对应随机压力测试暴露的浅俯角滑脱边界场景（seed=104 / 113 几何）
        {
            "id": "hard-left-3",
            "expected_arm": "left",
            "block_xy": (0.450, 0.298),
            "block_yaw_deg": -5.0,
            "box_xy": (0.475, -0.017),
            "box_height": 0.140,
            "head_pitch_deg": -4.5,
            "distractors": ((0.445, -0.325, "blue"),),
        },
        {
            "id": "hard-right-3",
            "expected_arm": "right",
            "block_xy": (0.450, -0.298),
            "block_yaw_deg": 5.0,
            "box_xy": (0.475, 0.017),
            "box_height": 0.140,
            "head_pitch_deg": -4.5,
            "distractors": ((0.445, 0.325, "green"),),
        },
    ),
}


def sample_randomized_case(seed: int, side: str | None = None) -> dict:
    """按随机种子生成带域随机化的双臂方块入盒场景（用于自动批量采数与鲁棒性评测）。"""
    rng = np.random.default_rng(seed)
    arm = side if side in ("left", "right") else ("left" if int(rng.integers(0, 2)) == 0 else "right")
    sign = 1.0 if arm == "left" else -1.0
    box_x = float(rng.uniform(0.47, 0.52))
    box_y = float(rng.uniform(-0.025, 0.025))
    blk_x = float(rng.uniform(0.44, 0.51))
    blk_y = float(sign * rng.uniform(0.25, 0.33))
    block_yaw = float(rng.uniform(-35.0, 35.0))
    box_h = float(rng.uniform(0.122, 0.140))
    head_pitch = float(rng.uniform(-10.5, 1.0))
    distractors = []
    if rng.random() < 0.55:
        other = -sign
        distractors.append((
            round(float(rng.uniform(0.44, 0.53)), 3),
            round(float(other * rng.uniform(0.24, 0.36)), 3),
            "blue" if rng.random() < 0.5 else "green",
        ))
    return {
        "id": f"sim-{arm}-{seed:04d}",
        "expected_arm": arm,
        "block_xy": (round(blk_x, 4), round(blk_y, 4)),
        "block_yaw_deg": round(block_yaw, 2),
        "box_xy": (round(box_x, 4), round(box_y, 4)),
        "box_height": round(box_h, 4),
        "head_pitch_deg": round(head_pitch, 2),
        "distractors": tuple(distractors),
    }

# RGB 颜色分割规则（仅使用头相机 RGB，不读取仿真真值）
COLOR_RULES = {
    # 橙色泡棉方块：高红、中绿、低蓝
    "orange_block": lambda r, g, b: (r > 155) & (g > 55) & (g < 155) & (b < 75) & ((r - g) > 55) & ((g - b) > 25),
    # 纸盒（浅牛皮纸/青灰区分桌面）：在白垫纸上方呈现稳定的中饱和暖棕，排除高饱和橙色
    "cardboard_box": lambda r, g, b: (r > 125) & (r < 225) & (g > 90) & (g < 185) & (b > 35) & (b < 115) & ((r - g) >= 15) & ((r - g) <= 55) & ((g - b) >= 25),
}


def _normalize_arm(arm: str | None) -> str:
    val = str(arm or "right").strip().lower()
    if val in ("right", "primary", "r"):
        return "right"
    if val in ("left", "secondary", "l"):
        return "left"
    raise ValueError(f"不支持的机械臂参数 {arm!r}，请使用 'left' 或 'right'")


def _parse_object_query(query: str) -> str | None:
    q = str(query or "").lower()
    if any(tok in q for tok in ("box", "cardboard", "bin", "container", "盒", "箱")):
        return "cardboard_box"
    if any(tok in q for tok in ("orange", "foam", "block", "cube", "橙", "泡棉", "方块")):
        return "orange_block"
    return None


def _coerce_pose(target_pose) -> Pose:
    if isinstance(target_pose, Pose):
        return target_pose
    if isinstance(target_pose, dict):
        pos = target_pose.get("position")
        frame = target_pose.get("frame", BASE_FRAME)
        if "quaternion_wxyz" in target_pose:
            quat = target_pose["quaternion_wxyz"]
        elif "rpy_deg" in target_pose:
            r, p, y = [float(v) for v in target_pose["rpy_deg"]]
            rot = Rotation.from_euler("xyz", [r, p, y], degrees=True)
            quat = rot.as_quat(scalar_first=True)
        else:
            quat = DEFAULT_GRASP_QUAT_WXYZ
        return Pose(
            position=np.asarray(pos, dtype=np.float64),
            quaternion_wxyz=np.asarray(quat, dtype=np.float64),
            frame=frame,
        )
    raise ValueError("target_pose 必须是 Pose 或含 position/frame 的字典")


def _ensure_software_egl():
    if os.environ.get("MUJOCO_GL") == "egl" and os.environ.get("LIBGL_ALWAYS_SOFTWARE") == "1":
        os.environ["MUJOCO_EGL_DEVICE_ID"] = software_egl_device()


def _numbers(values) -> str:
    return " ".join(f"{float(v):.6g}" for v in values)


def _quat_text(matrix) -> str:
    return " ".join(f"{v:.8f}" for v in Rotation.from_matrix(matrix).as_quat(scalar_first=True))


def _camera_attributes(optical_in_link, focal_px: float) -> dict:
    """实测外参用光学坐标（z 朝前、y 朝下），MuJoCo 相机朝 −z、y 朝上。"""
    pose = np.array(optical_in_link, dtype=float)
    # 外参只保留六位小数，先还原成严格的旋转矩阵。
    rot = Rotation.from_matrix(pose[:3, :3]).as_matrix() @ np.diag([1.0, -1.0, -1.0])
    return {"pos": _numbers(pose[:3, 3]), "quat": _quat_text(rot),
            "fovy": f"{math.degrees(2 * math.atan(HEIGHT / 2 / focal_px)):.4f}"}


def build_box_model_xml(
    robot_xml: Path,
    hand_xml: Path,
    case: dict,
) -> tuple[ET.Element, dict[str, tuple[str, ...]]]:
    """组装固定底座 Kuavo v45 + v49 双手与「橙色泡棉方块 + 中央纸盒」桌面场景 MJCF。"""
    robot = ET.parse(robot_xml).getroot()
    donor = ET.parse(hand_xml).getroot()

    asset = robot.find("asset")
    meshdir = robot.find("compiler").get("meshdir")
    for mesh in asset.findall("mesh"):
        mesh.set("file", str((robot_xml.parent / meshdir / mesh.get("file")).resolve()))
    robot.find("compiler").attrib.pop("meshdir")

    hand_meshes: set[str] = set()
    fingers_by_arm: dict[str, tuple[str, ...]] = {}
    for arm in ("left", "right"):
        wname = WRIST_BODIES[arm]
        wrist = robot.find(f".//body[@name='{wname}']")
        donor_wrist = donor.find(f".//body[@name='{wname}']")
        for field in ("pos", "quat"):
            if wrist.get(field) != donor_wrist.get(field):
                raise ValueError(f"v45 与 v49 {arm} 腕的 {field} 不同")
        if wrist.find("joint").attrib != donor_wrist.find("joint").attrib:
            raise ValueError(f"v45 与 v49 {arm} 腕关节定义不同")

        for geom in wrist.findall("geom"):
            if geom.get("contype") != "0":
                wrist.remove(geom)
        wrist.remove(wrist.find("inertial"))
        wrist.insert(0, deepcopy(donor_wrist.find("inertial")))

        arm_fingers: list[str] = []
        for bname in HAND_BODIES[arm]:
            part = deepcopy(donor_wrist.find(f"body[@name='{bname}']"))
            hand_meshes.update(geom.get("mesh") for geom in part.iter("geom") if geom.get("mesh"))
            arm_fingers.extend(joint.get("name") for joint in part.iter("joint"))
            for geom in part.iter("geom"):
                if geom.get("contype") != "0":
                    geom.attrib.update(
                        name=geom.get("mesh") + "_contact",
                        contype="8",
                        conaffinity="31",
                        friction="1.20 0.02 0.002",
                        condim="4",
                    )
            wrist.append(part)
        fingers_by_arm[arm] = tuple(arm_fingers)

        palm_name = "l_palm" if arm == "left" else "r_palm"
        palm = wrist.find(f"body[@name='{palm_name}']")
        ET.SubElement(
            palm,
            "geom",
            name=f"{palm_name}_contact",
            type="mesh",
            mesh=palm_name,
            contype="8",
            conaffinity="31",
            group="3",
            friction="1.20 0.02 0.002",
            condim="4",
        )
        ET.SubElement(
            wrist,
            "site",
            name=TCP_SITES[arm],
            pos=" ".join(f"{v:.4f}" for v in TCP_LOCAL_POS[arm]),
            size="0.004",
            rgba="0 1 1 0.0",
        )
        # 腕部仿真相机（与真机 wrist_cam_l / wrist_cam_r 对应，安装在腕背侧斜向前下方覆盖手指与桌面工作区）
        wcam_name = LEFT_WRIST_CAMERA if arm == "left" else RIGHT_WRIST_CAMERA
        # 在 zarm_{l,r}7_link 局部坐标中：-Z 沿手指朝前，+X 朝拇指/上方；
        # xyaxes="0 -1 0 0.85 0 -0.52" 满足 -z_cam = -(x×y) = (-0.52, 0, -0.85)，越过手指斜向下覆盖掌心与桌面目标
        wcam_pos = "0.088 -0.015 0.015" if arm == "left" else "0.088 0.015 0.015"
        wcam_xyaxes = "0 -1 0 0.85 0 -0.52"
        ET.SubElement(
            wrist,
            "camera",
            name=wcam_name,
            pos=wcam_pos,
            xyaxes=wcam_xyaxes,
            fovy="72",
        )

    donor_meshdir = hand_xml.parent / donor.find("compiler").get("meshdir")
    for mesh in donor.find("asset").findall("mesh"):
        if mesh.get("name") in hand_meshes:
            imported = deepcopy(mesh)
            imported.set("file", str((donor_meshdir / mesh.get("file")).resolve()))
            asset.append(imported)

    active = {*L_ARM, *R_ARM, *fingers_by_arm["left"], *fingers_by_arm["right"]}
    world = robot.find("worldbody")
    base = world.find("body[@name='base_link']")
    scene = scene_spec(case)
    profile = scene.profile
    base.set("pos", " ".join(str(v) if v else "0" for v in scene.base_pos))
    if profile is not None:
        base.set("quat", _quat_text(scene.base_rotation))
    base.remove(base.find("freejoint"))
    for link in base.iter("body"):
        link.set("gravcomp", "1")
        for joint in link.findall("joint"):
            if joint.get("name") not in active:
                link.remove(joint)
    if "body_sway" in case:
        add_sway_joints(base)

    for tag in ("actuator", "sensor"):
        robot.remove(robot.find(tag))
    drives = ET.SubElement(robot, "actuator")
    for arm in ("left", "right"):
        for name in ARM_JOINTS[arm]:
            ET.SubElement(
                drives,
                "position",
                name=name + "_drive",
                joint=name,
                kp="300",
                kv="18",
                ctrlrange=robot.find(f".//joint[@name='{name}']").get("range"),
            )
        for name in fingers_by_arm[arm]:
            motor = deepcopy(donor.find(f"actuator/position[@joint='{name}']"))
            motor.attrib.update(kp="12", kv="0.20", forcerange="-1.8 1.8")
            drives.append(motor)

    ET.SubElement(
        robot,
        "option",
        timestep="0.002",
        integrator="implicitfast",
        cone="elliptic",
        iterations="80",
        noslip_iterations="5",
    )

    # 头部主相机：按实机俯视角度微调，使左右 X 标记与中央纸盒全部落在视野内
    pitch_deg = float(case.get("head_pitch_deg", -6.0))
    tilt_rad = math.radians(53.0 + max(-12.0, min(6.0, -pitch_deg * 0.35)))
    y_ax_x = math.sin(tilt_rad)
    y_ax_z = math.cos(tilt_rad)
    head = base.find(".//body[@name='zhead_2_link']")
    head_view = {"pos": "0.18 0.00 0.16", "xyaxes": f"0 -1 0 {y_ax_x:.4f} 0 {y_ax_z:.4f}", "fovy": "64"}
    if profile is not None:
        # 头部关节已从模型里去掉，按实测角度把连杆转过去。
        for link, axis, angle in zip(("zhead_1_link", "zhead_2_link"), "zy", profile["head"]["joints_rad"]):
            body = base.find(f".//body[@name='{link}']")
            old = Rotation.from_quat(np.array(body.get("quat", "1 0 0 0").split(), float), scalar_first=True)
            body.set("quat", _quat_text((old * Rotation.from_euler(axis, angle)).as_matrix()))
        head_view = _camera_attributes(profile["head"]["camera_optical_in_zhead2"], profile["head"]["focal_px"])
        wrist_view = base.find(f".//camera[@name='{LEFT_WRIST_CAMERA}']")
        wrist_view.attrib.clear()
        wrist = profile["left_wrist_camera"]
        wrist_view.attrib.update(name=LEFT_WRIST_CAMERA, **_camera_attributes(wrist["optical_in_l7"], wrist["focal_px"]))
    ET.SubElement(head, "camera", name=HEAD_CAMERA, **head_view)
    # 侧前方俯视观察相机（仅用于人工关键帧与证据拼图，不暴露给感知接口）
    ET.SubElement(
        world,
        "camera",
        name=SIDE_CAMERA,
        pos="1.12 -0.68 1.56",
        xyaxes="0.52 0.85 0 -0.49 0.30 0.82",
        fovy="48",
    )
    ET.SubElement(world, "light", pos="0.65 0.0 2.8", dir="0 0 -1", directional="true")

    # 桌面：中性深灰蓝工作台，与白垫纸、浅棕纸盒、高饱和橙色泡棉方块清晰区分
    table_shape = {"size": "0.34 0.56 0.025", "pos": f"0.54 0.00 {scene.table_height - 0.025}"}
    if profile is not None:
        t = profile["table"]
        half = t["half_size_m"]
        turn = Rotation.from_euler("z", t["yaw_deg"], degrees=True).as_matrix()
        center = turn @ [t["near_edge_x_m"] + half[0], 0.0, 0.0] + [0.0, 0.0, scene.table_height - half[2]]
        table_shape = {"size": _numbers(half), "pos": _numbers(center), "quat": _quat_text(turn)}
    ET.SubElement(
        world,
        "geom",
        name="table",
        type="box",
        **table_shape,
        rgba="0.30 0.33 0.37 1",
        contype="16",
        conaffinity="31",
        friction="0.9 0.01 0.001",
    )

    box_x, box_y = case["box_xy"]
    box_turn = {} if profile is None else {
        "quat": _quat_text(Rotation.from_euler("z", profile["box"]["yaw_deg"], degrees=True).as_matrix())
    }
    # 纸盒下方白色定位垫纸（仅视觉参考，无碰撞）
    ET.SubElement(
        world,
        "geom",
        name="box_paper_pad",
        type="box",
        size="0.13 0.13 0.0005",
        pos=f"{box_x:.4f} {box_y:.4f} {scene.table_height + 0.0005:.4f}",
        rgba="0.93 0.93 0.92 1",
        contype="0",
        conaffinity="0",
    )

    # 开放式纸盒（5 片几何体组成自由刚体，支持每场景不同盒高，碰撞侧壁可真实倾斜/移位）
    box_height = float(case.get("box_height", scene.box_height))
    box_body = ET.SubElement(
        world,
        "body",
        name="cardboard_box",
        pos=f"{box_x:.4f} {box_y:.4f} {scene.table_height:.4f}",
        **box_turn,
    )
    ET.SubElement(box_body, "freejoint", name="cardboard_box_free")
    wall, floor = scene.box_wall, scene.box_floor
    wall_h = box_height - floor
    wall_zc = floor + wall_h / 2.0
    hx = scene.box_outer[0] / 2.0
    hy = scene.box_outer[1] / 2.0
    box_rgba = "0.73 0.55 0.28 1"
    wall_mass = scene.box_mass / 6.0
    floor_mass = scene.box_mass / 3.0
    box_parts = (
        ("box_floor", f"0 0 {floor / 2.0:.4f}", f"{hx:.4f} {hy:.4f} {floor / 2.0:.4f}", floor_mass),
        ("box_wall_near", f"{-(hx - wall / 2.0):.4f} 0 {wall_zc:.4f}", f"{wall / 2.0:.4f} {hy:.4f} {wall_h / 2.0:.4f}", wall_mass),
        ("box_wall_far", f"{(hx - wall / 2.0):.4f} 0 {wall_zc:.4f}", f"{wall / 2.0:.4f} {hy:.4f} {wall_h / 2.0:.4f}", wall_mass),
        ("box_wall_left", f"0 {(hy - wall / 2.0):.4f} {wall_zc:.4f}", f"{hx - wall:.4f} {wall / 2.0:.4f} {wall_h / 2.0:.4f}", wall_mass),
        ("box_wall_right", f"0 {-(hy - wall / 2.0):.4f} {wall_zc:.4f}", f"{hx - wall:.4f} {wall / 2.0:.4f} {wall_h / 2.0:.4f}", wall_mass),
    )
    for gname, gpos, gsize, gmass in box_parts:
        ET.SubElement(
            box_body,
            "geom",
            name=gname,
            type="box",
            pos=gpos,
            size=gsize,
            mass=f"{gmass:.4f}",
            rgba=box_rgba,
            friction="1.05 0.02 0.002",
            contype="16",
            conaffinity="31",
            condim="4",
        )

    # 橙色泡棉方块（支持随机水平偏航角）
    bx, by = case["block_xy"]
    yaw_rad = math.radians(float(case.get("block_yaw_deg", 0.0)))
    block_quat = f"{math.cos(yaw_rad / 2.0):.5f} 0 0 {math.sin(yaw_rad / 2.0):.5f}"
    block_body = ET.SubElement(
        world,
        "body",
        name="foam_block",
        pos=f"{bx:.4f} {by:.4f} {scene.table_height + scene.block_half[2]:.4f}",
        quat=block_quat,
    )
    ET.SubElement(block_body, "freejoint", name="foam_block_free")
    ET.SubElement(
        block_body,
        "geom",
        name="foam_block",
        type="box",
        mass=f"{scene.block_mass:.4f}",
        size=" ".join(f"{v:.4f}" for v in scene.block_half) if profile is None else _numbers(scene.block_half),
        rgba="0.96 0.42 0.10 1",
        friction="1.25 0.02 0.002",
        contype="16",
        conaffinity="31",
        condim="4",
    )

    # 可选桌面干扰物（蓝/绿方块，检验感知分割抗干扰与避障）
    distractor_rgba = {"blue": "0.14 0.36 0.85 1", "green": "0.14 0.66 0.24 1"}
    for idx, spec in enumerate(case.get("distractors", ())):
        dx, dy, col = spec
        dbody = ET.SubElement(
            world,
            "body",
            name=f"distractor_{idx}",
            pos=f"{float(dx):.4f} {float(dy):.4f} {scene.table_height + 0.024:.4f}",
        )
        ET.SubElement(dbody, "freejoint", name=f"distractor_{idx}_free")
        ET.SubElement(
            dbody,
            "geom",
            name=f"distractor_{idx}",
            type="box",
            mass="0.04",
            size="0.024 0.024 0.024",
            rgba=distractor_rgba.get(col, "0.20 0.50 0.70 1"),
            friction="1.0 0.02 0.002",
            contype="16",
            conaffinity="31",
            condim="4",
        )

    if "look" in case:
        from pipeline.aspire.sim_appearance import apply_look

        apply_look(robot, case["look"], scene)
    return robot, fingers_by_arm


class KuavoBoxEnv:
    """Kuavo v45+v49 双臂「方块入盒」单回合仿真环境，提供公开 ASPIRE 工具与独立物理验收。"""

    def __init__(
        self,
        robot_xml: Path,
        hand_xml: Path,
        case: dict,
        keyframe_dir: Path | None = None,
        record_fps: int = 0,
        real_dynamics: bool = False,
    ):
        self.case = case
        self.scene = scene_spec(case)
        self.keyframe_dir = keyframe_dir
        self.record_fps = max(0, int(record_fps))
        self.recorded_frames: list[dict] = []
        self._next_record_step = 0
        self._record_stride = 0
        robot, self.fingers = build_box_model_xml(robot_xml, hand_xml, case)
        if real_dynamics:
            add_finger_linkage(robot)
        spec = mujoco.MjSpec.from_string(ET.tostring(robot, encoding="unicode"))
        spec.visual.global_.offwidth = WIDTH
        spec.visual.global_.offheight = HEIGHT
        self.model = spec.compile()
        self.data = mujoco.MjData(self.model)
        self.ik_data = mujoco.MjData(self.model)

        self.arm_qpos = {
            arm: np.array([self.model.joint(n).qposadr.item() for n in ARM_JOINTS[arm]])
            for arm in ("left", "right")
        }
        self.arm_qvel = {
            arm: np.array([self.model.joint(n).dofadr.item() for n in ARM_JOINTS[arm]])
            for arm in ("left", "right")
        }
        self.arm_ctrl = {
            arm: [self.model.actuator(n + "_drive").id for n in ARM_JOINTS[arm]]
            for arm in ("left", "right")
        }
        self.finger_ctrl = {
            arm: [self.model.actuator(n + "_motor").id for n in self.fingers[arm]]
            for arm in ("left", "right")
        }
        self.finger_qpos = {
            arm: self.model.jnt_qposadr[self.model.actuator_trnid[self.finger_ctrl[arm], 0]]
            for arm in ("left", "right")
        }
        self.finger_max = {
            arm: self.model.actuator_ctrlrange[self.finger_ctrl[arm], 1]
            for arm in ("left", "right")
        }
        self.arm_limits = {
            arm: self.model.jnt_range[[self.model.joint(n).id for n in ARM_JOINTS[arm]]].T
            for arm in ("left", "right")
        }

        # 可选：左侧改用真机实测的滞后、摩擦死区和手指角度。默认关闭，已有评测结果不变。
        self.real_left = (
            LeftRealDynamics(self.model, self.arm_ctrl["left"], self.finger_ctrl["left"],
                             moved_hand((self.scene.profile or {}).get("calibration", {}).get("hand_in_l7_moved")))
            if real_dynamics else None
        )

        self.sway = BodySway(self.model, self.arm_qpos["left"], case["body_sway"]) if "body_sway" in case else None

        self.table_geom = self.model.geom("table").id
        self.block_geom = self.model.geom("foam_block").id
        self.box_geoms = {
            self.model.geom(n).id
            for n in ("box_floor", "box_wall_near", "box_wall_far", "box_wall_left", "box_wall_right")
        }
        self.box_wall_geoms = self.box_geoms - {self.model.geom("box_floor").id}

        self.hand_geoms: dict[str, set[int]] = {"left": set(), "right": set()}
        self.palm_geom = {
            "left": self.model.geom("l_palm_contact").id,
            "right": self.model.geom("r_palm_contact").id,
        }
        self.moving_geoms_by_arm: dict[str, set[int]] = {}
        for arm in ("left", "right"):
            prefix = "l_" if arm == "left" else "r_"
            for g in range(self.model.ngeom):
                gname = self.model.geom(g).name or ""
                if gname.endswith("_contact") and gname.lower().startswith(prefix):
                    self.hand_geoms[arm].add(g)
            root_body = self.model.body(f"zarm_{'l' if arm == 'left' else 'r'}1_link").id
            moving = {root_body}
            for body in range(root_body + 1, self.model.nbody):
                if self.model.body_parentid[body] in moving:
                    moving.add(body)
            self.moving_geoms_by_arm[arm] = {
                g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in moving
            }
        self.all_moving_geoms = self.moving_geoms_by_arm["left"] | self.moving_geoms_by_arm["right"]
        self.all_hand_geoms = self.hand_geoms["left"] | self.hand_geoms["right"]

        base_id = self.model.body(BASE_FRAME).id
        robot_bodies = {base_id}
        for body in range(base_id + 1, self.model.nbody):
            if self.model.body_parentid[body] in robot_bodies:
                robot_bodies.add(body)
        self.robot_geoms = {g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in robot_bodies}

        self.gripper_open_level = {"left": 1.0, "right": 1.0}
        self.last_qiangnao_cmd_6: dict[str, list[int]] = {}
        self.arms_moved: set[str] = set()
        self.total_steps = 0
        self.ik_failures = 0
        self.max_block_lift_m = 0.0
        self.hand_grasped_steps = {"left": 0, "right": 0}
        self.table_collision_steps = 0
        self.box_wall_hit_steps = 0
        self.self_collisions: set[tuple[str, str]] = set()
        self.captured_frames: list[str] = []
        self._frame_seq = 0
        self._renderer: mujoco.Renderer | None = None
        self.initial_box_pos = np.zeros(3)
        self.initial_friction = self.model.geom_friction[:, 0].copy()
        self.reset()

    def close(self):
        if self._renderer is not None:
            self._renderer.close()
            self._renderer = None

    def set_block_friction(self, value: float) -> None:
        """设定方块与手、桌面、纸盒之间的滑动摩擦系数。

        MuJoCo 取接触双方中较大的系数。只调低方块会被手指的 1.2 盖住，所以其余表面也压到不高于它。
        因此调低时，手与桌面、纸盒与桌面等不涉及方块的接触也会变滑。
        每次都从模型初始值算起，重复设置不会累积。
        """
        friction = self.model.geom_friction
        friction[:, 0] = np.minimum(self.initial_friction, value)
        friction[self.block_geom, 0] = value

    def _mj_step(self):
        if self.sway is not None:
            self.sway.step(self.data)
        if self.real_left is None:
            mujoco.mj_step(self.model, self.data)
        else:
            self.real_left.step(self.data)

    def _finger_reading(self, arm: str, q_10) -> list[float]:
        if arm == "left" and self.real_left is not None:
            return self.real_left.finger_reading(q_10)
        return sim_10_to_qiangnao_6(q_10.tolist(), finger_max_rad=self.finger_max[arm].tolist())

    def _finger_targets_from_cmd6(self, arm: str, cmd_6: list[float]) -> np.ndarray:
        self.last_qiangnao_cmd_6[arm] = [int(round(v)) for v in cmd_6]
        if arm == "left" and self.real_left is not None:
            return self.real_left.finger_targets(cmd_6)
        return np.asarray(
            qiangnao_6_to_sim_10(cmd_6, finger_max_rad=self.finger_max[arm].tolist()),
            dtype=np.float64,
        )

    def _finger_targets(self, arm: str, open_level: float, *, preset: str = "cube_grasp") -> np.ndarray:
        cmd_6 = normalized_open_to_qiangnao_6(open_level, preset=preset)
        return self._finger_targets_from_cmd6(arm, [float(v) for v in cmd_6])

    def reset(self) -> RobotState:
        mujoco.mj_resetData(self.model, self.data)
        if self.real_left is not None:
            self.real_left.reset()
        if self.sway is not None:
            self.sway.reset()
        self.gripper_open_level = {"left": 1.0, "right": 1.0}
        self.hand_cmd_6 = {
            "left": [float(v) for v in normalized_open_to_qiangnao_6(1.0, preset="cube_grasp")],
            "right": [float(v) for v in normalized_open_to_qiangnao_6(1.0, preset="cube_grasp")],
        }
        for arm in ("left", "right"):
            init_arm = np.clip(HOME_ARM_QPOS[arm], *self.arm_limits[arm])
            init_fingers = self._finger_targets_from_cmd6(arm, self.hand_cmd_6[arm])
            self.data.qpos[self.arm_qpos[arm]] = init_arm
            self.data.ctrl[self.arm_ctrl[arm]] = init_arm
            self.data.qpos[self.finger_qpos[arm]] = init_fingers
            self.data.ctrl[self.finger_ctrl[arm]] = init_fingers
        mujoco.mj_forward(self.model, self.data)
        for _ in range(60):
            self._mj_step()
        self.initial_box_pos = self.data.body("cardboard_box").xpos.copy()
        self.arms_moved.clear()
        self.total_steps = 0
        self.ik_failures = 0
        self.max_block_lift_m = 0.0
        self.hand_grasped_steps = {"left": 0, "right": 0}
        self.table_collision_steps = 0
        self.box_wall_hit_steps = 0
        self.self_collisions.clear()
        self.recorded_frames.clear()
        self._record_stride = (
            max(1, round((1.0 / self.record_fps) / self.model.opt.timestep))
            if self.record_fps > 0
            else 0
        )
        self._next_record_step = 0
        return self.get_robot_state()

    def _state_and_action_26(self) -> tuple[np.ndarray, np.ndarray]:
        """按 Kuavo 26 维约定返回 (observation.state, action)：左臂7 + 左手6(0..1) + 右臂7 + 右手6(0..1)。"""
        l_arm_q = self.data.qpos[self.arm_qpos["left"]]
        r_arm_q = self.data.qpos[self.arm_qpos["right"]]
        l_hand_q = np.asarray(
            self._finger_reading("left", self.data.qpos[self.finger_qpos["left"]]),
            dtype=np.float32,
        ) / 100.0
        r_hand_q = np.asarray(
            self._finger_reading("right", self.data.qpos[self.finger_qpos["right"]]),
            dtype=np.float32,
        ) / 100.0
        state_26 = np.concatenate([l_arm_q, l_hand_q, r_arm_q, r_hand_q]).astype(np.float32)

        l_arm_c = self.data.ctrl[self.arm_ctrl["left"]]
        r_arm_c = self.data.ctrl[self.arm_ctrl["right"]]
        l_hand_c = np.asarray(
            self._finger_reading("left", self.data.ctrl[self.finger_ctrl["left"]]),
            dtype=np.float32,
        ) / 100.0
        r_hand_c = np.asarray(
            self._finger_reading("right", self.data.ctrl[self.finger_ctrl["right"]]),
            dtype=np.float32,
        ) / 100.0
        action_26 = np.concatenate([l_arm_c, l_hand_c, r_arm_c, r_hand_c]).astype(np.float32)
        return state_26, action_26

    def _capture_recorded_frame(self):
        state_26, action_26 = self._state_and_action_26()
        images = {}
        for cam_name in SIM_CAMERAS:
            rgb, _ = self._render_camera(cam_name, with_depth=False)
            images[cam_name] = rgb
        self.recorded_frames.append({
            "timestamp_s": float(self.total_steps * self.model.opt.timestep),
            "state": state_26,
            "action": action_26,
            "images": images,
        })

    def _base_transform(self) -> tuple[np.ndarray, np.ndarray]:
        base = self.data.body(BASE_FRAME)
        return base.xpos.copy(), base.xmat.reshape(3, 3).copy()

    def _base_to_world_pose(self, pose: Pose) -> tuple[np.ndarray, np.ndarray]:
        if pose.frame != BASE_FRAME:
            raise ValueError(f"当前 Kuavo 环境只支持 {BASE_FRAME} 坐标系，收到 {pose.frame}")
        bp, br = self._base_transform()
        rot_b = Rotation.from_quat(pose.quaternion_wxyz, scalar_first=True).as_matrix()
        return bp + br @ pose.position, br @ rot_b

    def _render_camera(self, camera_name: str, with_depth: bool = True) -> tuple[np.ndarray, np.ndarray | None]:
        _ensure_software_egl()
        if self._renderer is None:
            self._renderer = mujoco.Renderer(self.model, height=HEIGHT, width=WIDTH)
        renderer = self._renderer
        renderer.disable_depth_rendering()
        renderer.update_scene(self.data, camera=camera_name)
        rgb = renderer.render().copy()
        if not with_depth:
            return rgb, None
        renderer.enable_depth_rendering()
        depth = renderer.render().copy()
        renderer.disable_depth_rendering()
        return rgb, depth

    def save_keyframe(self, label: str) -> str | None:
        if self.keyframe_dir is None:
            return None
        self.keyframe_dir.mkdir(parents=True, exist_ok=True)
        head_rgb, _ = self._render_camera(HEAD_CAMERA, with_depth=False)
        side_rgb, _ = self._render_camera(SIDE_CAMERA, with_depth=False)
        combo = np.concatenate([head_rgb, side_rgb], axis=1)
        fname = f"{self.case['id']}-{self._frame_seq:02d}-{label}.png"
        self._frame_seq += 1
        imageio.imwrite(self.keyframe_dir / fname, combo)
        self.captured_frames.append(fname)
        return fname

    def _camera_observation(self, camera_name: str = HEAD_CAMERA) -> CameraObservation:
        rgb, depth = self._render_camera(camera_name, with_depth=True)
        cam = self.data.cam(camera_name)
        bp, br = self._base_transform()
        optical_to_gl = np.diag([1.0, -1.0, -1.0])
        transform = np.eye(4)
        transform[:3, :3] = br.T @ cam.xmat.reshape(3, 3) @ optical_to_gl
        transform[:3, 3] = br.T @ (cam.xpos - bp)
        focal = HEIGHT / (2.0 * np.tan(np.deg2rad(self.model.cam(camera_name).fovy.item()) / 2.0))
        intrinsics = np.array(
            [[focal, 0.0, (WIDTH - 1) / 2.0], [0.0, focal, (HEIGHT - 1) / 2.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        return CameraObservation(
            rgb=rgb,
            depth_m=depth,
            intrinsics=intrinsics,
            frame=f"{camera_name}_optical",
            camera_pose=matrix_to_pose(transform, frame=BASE_FRAME),
            timestamp_s=float(self.data.time),
        )

    def _record_step_telemetry(self):
        self.total_steps += 1
        b_pos = self.data.body("foam_block").xpos
        b_clr = float(b_pos[2] - self.scene.block_half[2] - self.scene.table_height)

        block_contacts: set[int] = set()
        normal = np.zeros(6)
        for idx, contact in enumerate(self.data.contact):
            if contact.dist > 0.0005:
                continue
            pair = {contact.geom1, contact.geom2}
            if self.block_geom in pair:
                mujoco.mj_contactForce(self.model, self.data, idx, normal)
                if normal[0] > 0.005:
                    block_contacts.update(pair - {self.block_geom})
            elif self.table_geom in pair and (pair & self.all_moving_geoms):
                self.table_collision_steps += 1
            elif (pair & self.box_wall_geoms) and (pair & self.all_moving_geoms):
                self.box_wall_hit_steps += 1
            elif (
                (pair & self.all_moving_geoms)
                and pair.issubset(self.robot_geoms)
                and not pair.issubset(self.hand_geoms["left"])
                and not pair.issubset(self.hand_geoms["right"])
                and contact.dist < -0.003
            ):
                labels = tuple(
                    sorted(
                        self.model.geom(g).name or self.model.body(self.model.geom_bodyid[g]).name
                        for g in pair
                    )
                )
                self.self_collisions.add(labels)

        for arm in ("left", "right"):
            hand_touch = block_contacts & self.hand_geoms[arm]
            non_hand = block_contacts - self.hand_geoms[arm]
            enclosed = self.palm_geom[arm] in hand_touch and bool(hand_touch - {self.palm_geom[arm]})
            if self.scene.profile is not None:
                # 真机低桌用拇指和手指对捏，方块不贴手掌。原场景的标准不变，成绩才可比。
                thumb = {g for g in hand_touch if "thumb" in self.model.geom(g).name}
                enclosed = enclosed or bool(thumb and hand_touch - thumb - {self.palm_geom[arm]})
            if enclosed and not non_hand:
                self.hand_grasped_steps[arm] += 1
                self.max_block_lift_m = max(self.max_block_lift_m, b_clr)

        if self._record_stride > 0 and self.total_steps >= self._next_record_step:
            self._capture_recorded_frame()
            self._next_record_step = self.total_steps + self._record_stride

    def _step_interpolate_cmd6(self, arm: str, target_arm: np.ndarray, target_cmd_6: list[float], seconds: float) -> int:
        start_arm = self.data.ctrl[self.arm_ctrl[arm]].copy()
        start_fingers = self.data.ctrl[self.finger_ctrl[arm]].copy()
        goal_fingers = self._finger_targets_from_cmd6(arm, target_cmd_6)
        steps = max(1, round(seconds / self.model.opt.timestep))
        for fraction in np.linspace(0.0, 1.0, steps):
            w = fraction * fraction * (3.0 - 2.0 * fraction)
            self.data.ctrl[self.arm_ctrl[arm]] = (1.0 - w) * start_arm + w * target_arm
            self.data.ctrl[self.finger_ctrl[arm]] = (1.0 - w) * start_fingers + w * goal_fingers
            self._mj_step()
            self._record_step_telemetry()
        self.hand_cmd_6[arm] = [float(v) for v in target_cmd_6]
        self.gripper_open_level[arm] = float(qiangnao_6_to_normalized_open(target_cmd_6))
        return steps

    def _settle_real_left(self, target: np.ndarray) -> int:
        """真机滞后明显，停点还有摩擦静差。与现场操作一致：等停稳，再按剩余误差补一次指令。"""
        ctrl, qpos = self.arm_ctrl["left"], self.arm_qpos["left"]
        block = max(1, round(0.1 / self.model.opt.timestep))
        steps = 0
        for correction in range(3):
            for waited in range(40):
                before = self.data.qpos[qpos].copy()
                for _ in range(block):
                    self._mj_step()
                    self._record_step_telemetry()
                steps += block
                # 指令要先过延迟才见效，补偿后的前 0.3 秒不能当作已停稳。
                if waited >= 3 and np.abs(self.data.qpos[qpos] - before).max() < 1e-3:
                    break
            error = target - self.data.qpos[qpos]
            if correction == 2 or np.abs(error).max() < 0.006:
                break
            limit = self.arm_limits["left"]
            self.data.ctrl[ctrl] = np.clip(self.data.ctrl[ctrl] + np.clip(error, -0.05, 0.05), *limit)
        return steps

    def _step_interpolate(self, arm: str, target_arm: np.ndarray, target_open: float, seconds: float) -> int:
        cmd_6 = [float(v) for v in normalized_open_to_qiangnao_6(target_open, preset="cube_grasp")]
        return self._step_interpolate_cmd6(arm, target_arm, cmd_6, seconds)

    # ---- Public ASPIRE Tools (injected into ProgramExecutor) ----

    def get_task_context(self) -> TaskContext:
        return TaskContext(
            suite="mujoco",
            task_id=1,
            task_name="put-foam-block-in-box",
            language="put the foam block in the box",
            family="bimanual-tabletop-manipulation",
            metadata={
                "arms": ["left", "right"],
                "base_frame": BASE_FRAME,
                "camera": HEAD_CAMERA,
                "default_grasp_quat_wxyz": list(DEFAULT_GRASP_QUAT_WXYZ),
                "hand_channels": list(QIANGNAO_CHANNEL_NAMES),
                "hand_range": [0, 100],
                "hand_presets": list(HAND_PRESETS),
            },
        )

    def get_robot_state(self) -> RobotState:
        bp, br = self._base_transform()
        ee_poses = {}
        for arm in ("left", "right"):
            tcp = self.data.site(TCP_SITES[arm])
            t_base = np.eye(4)
            t_base[:3, :3] = br.T @ tcp.xmat.reshape(3, 3)
            t_base[:3, 3] = br.T @ (tcp.xpos - bp)
            ee_poses[arm] = matrix_to_pose(t_base, frame=BASE_FRAME)
        ee_poses["primary"] = ee_poses["right"]
        return RobotState(
            joint_positions={
                "left": self.data.qpos[self.arm_qpos["left"]].copy(),
                "right": self.data.qpos[self.arm_qpos["right"]].copy(),
                "primary": self.data.qpos[self.arm_qpos["right"]].copy(),
            },
            joint_velocities={
                "left": self.data.qvel[self.arm_qvel["left"]].copy(),
                "right": self.data.qvel[self.arm_qvel["right"]].copy(),
                "primary": self.data.qvel[self.arm_qvel["right"]].copy(),
            },
            end_effector_poses=ee_poses,
            gripper_positions={
                "left": self.gripper_open_level["left"],
                "right": self.gripper_open_level["right"],
                "primary": self.gripper_open_level["right"],
            },
            base_frame=BASE_FRAME,
            joint_names={"left": L_ARM, "right": R_ARM, "primary": R_ARM},
            timestamp_s=float(self.data.time),
            embodiment="robosuite",
        )

    def get_observation(self, camera_names=None) -> Observation:
        cams = camera_names or (HEAD_CAMERA,)
        cameras = {name: self._camera_observation(name) for name in cams if name == HEAD_CAMERA}
        return Observation(
            cameras=cameras,
            robot_state=self.get_robot_state(),
            task_context=self.get_task_context(),
            timestamp_s=float(self.data.time),
        )

    def segment_text(self, camera_name: str, text: str) -> SegmentationSet:
        if camera_name != HEAD_CAMERA:
            return SegmentationSet(
                ok=False,
                error=ApiError(ErrorCode.INVALID_REQUEST, f"仅支持相机 {HEAD_CAMERA}"),
            )
        key = _parse_object_query(text)
        if key is None:
            return SegmentationSet(
                ok=False,
                error=ApiError(ErrorCode.PERCEPTION_FAILED, f"无法识别目标查询：{text}"),
            )
        obs = self._camera_observation(HEAD_CAMERA)
        r, g, b = obs.rgb.astype(np.float32).transpose(2, 0, 1)
        mask = COLOR_RULES[key](r, g, b)
        count = int(np.count_nonzero(mask))
        if count < 40:
            return SegmentationSet(
                ok=False,
                error=ApiError(ErrorCode.PERCEPTION_FAILED, f"未检测到 {text}（仅 {count} 像素）"),
            )
        ys, xs = np.nonzero(mask)
        box = np.array([xs.min(), ys.min(), xs.max(), ys.max()], dtype=np.float64)
        seg = Segmentation(
            mask=mask,
            label=text,
            score=1.0,
            camera_name=HEAD_CAMERA,
            frame=obs.frame,
            box_xyxy=box,
        )
        return SegmentationSet(
            ok=True,
            segmentations=(seg,),
            diagnostics={"provider": "kuavo_rgb_color", "target_key": key, "pixel_count": count},
        )

    def mask_to_point_cloud(self, mask, camera_name: str = HEAD_CAMERA, target_frame: str = BASE_FRAME) -> PointCloud:
        obs = self._camera_observation(camera_name)
        seg = Segmentation(mask=np.asarray(mask, dtype=bool), label="segment", score=1.0, camera_name=camera_name, frame=obs.frame)
        return cap_mask_to_point_cloud(obs, seg, target_frame=target_frame)

    def estimate_geometry(self, point_cloud: PointCloud, *, target_key: str | None = None) -> ObjectGeometry:
        pts = point_cloud.points
        if len(pts) < 20:
            raise ValueError("点云点数不足，无法估计几何")
        lo = np.percentile(pts, 2, axis=0)
        hi = np.percentile(pts, 98, axis=0)
        inliers = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
        if len(inliers) < 10:
            inliers = pts

        if target_key == "cardboard_box":
            # 开放纸盒：用盒沿 96% Z 近似盒口高度，用盒沿附近像素估计盒口水平中心与尺寸
            rim_z = float(np.percentile(inliers[:, 2], 97))
            floor_z = float(np.percentile(inliers[:, 2], 3))
            rim_pts = inliers[inliers[:, 2] >= (rim_z - 0.025)]
            ref = rim_pts if len(rim_pts) >= 20 else inliers
            x_lo, x_hi = float(np.percentile(ref[:, 0], 2)), float(np.percentile(ref[:, 0], 98))
            y_lo, y_hi = float(np.percentile(ref[:, 1], 2)), float(np.percentile(ref[:, 1], 98))
            cx = 0.5 * (x_lo + x_hi)
            cy = 0.5 * (y_lo + y_hi)
            dx = float(np.clip(x_hi - x_lo, 0.12, 0.24))
            dy = float(np.clip(y_hi - y_lo, 0.12, 0.24))
            dz = float(np.clip(rim_z - floor_z, 0.08, 0.20))
            cz = rim_z - 0.5 * dz
            center = np.array([cx, cy, cz], dtype=np.float64)
            extents = np.array([dx, dy, dz], dtype=np.float64)
        else:
            top_z = float(np.percentile(inliers[:, 2], 95))
            span_xy = np.percentile(inliers[:, :2], 96, axis=0) - np.percentile(inliers[:, :2], 4, axis=0)
            est_size = float(np.clip(np.median(span_xy), 0.046, 0.068))
            half = est_size / 2.0
            top_pts = inliers[inliers[:, 2] >= (top_z - 0.012)]
            if len(top_pts) >= 15:
                cx, cy = float(np.median(top_pts[:, 0])), float(np.median(top_pts[:, 1]))
            else:
                cx, cy = float(np.median(inliers[:, 0])), float(np.median(inliers[:, 1]))
            cz = top_z - half
            center = np.array([cx, cy, cz], dtype=np.float64)
            extents = np.array([est_size, est_size, est_size], dtype=np.float64)

        pose = Pose(
            position=center,
            quaternion_wxyz=np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64),
            frame=point_cloud.frame,
        )
        return ObjectGeometry(pose=pose, extents=extents, point_count=int(len(inliers)))

    def localize_object(
        self,
        query: str,
        *,
        camera_name: str | None = None,
        target_frame: str | None = None,
    ) -> LocalizationResult:
        cam = camera_name or HEAD_CAMERA
        frame = target_frame or BASE_FRAME
        segs = self.segment_text(cam, query)
        if not segs.ok or not segs.segmentations:
            return LocalizationResult(ok=False, segmentation=None, error=segs.error)
        obs = self._camera_observation(cam)
        cloud = cap_mask_to_point_cloud(obs, segs.segmentations[0], target_frame=frame)
        target_key = segs.diagnostics.get("target_key")
        geom = self.estimate_geometry(cloud, target_key=target_key)
        return LocalizationResult(
            ok=True,
            segmentation=segs.segmentations[0],
            point_cloud=cloud,
            geometry=geom,
            diagnostics={"provider": "kuavo_rgbd_box", "query": query, "target_key": target_key},
        )

    def solve_ik(self, target_pose, seed_joints=None, *, arm: str = "right") -> IKResult:
        try:
            arm_key = _normalize_arm(arm)
        except ValueError as exc:
            return IKResult(ok=False, arm=str(arm), error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)))
        pose = _coerce_pose(target_pose)
        target_pos_w, target_rot_w = self._base_to_world_pose(pose)
        q_idx = self.arm_qpos[arm_key]
        limits = self.arm_limits[arm_key]
        tcp_name = TCP_SITES[arm_key]

        current = self.data.qpos[q_idx].copy() if seed_joints is None else np.asarray(seed_joints, dtype=np.float64)
        alt = np.array([-0.8, 0.1, 0.2, -1.3, 0.0, 0.0, 0.0]) if arm_key == "left" else np.array([-0.8, -0.1, -0.2, -1.3, 0.0, 0.0, 0.0])
        guesses = [
            np.clip(current, *limits),
            np.clip(HOME_ARM_QPOS[arm_key], *limits),
            np.clip(alt, *limits),
        ]

        def residual(q: np.ndarray) -> np.ndarray:
            self.ik_data.qpos[:] = self.data.qpos
            self.ik_data.qpos[q_idx] = q
            mujoco.mj_forward(self.model, self.ik_data)
            site = self.ik_data.site(tcp_name)
            pos_err = (site.xpos - target_pos_w) * 18.0
            rot_err = Rotation.from_matrix(target_rot_w.T @ site.xmat.reshape(3, 3)).as_rotvec() * 1.4
            reg = (q - current) * 0.04
            return np.concatenate([pos_err, rot_err, reg])

        best_q = None
        best_pos_err = float("inf")
        best_rot_err = float("inf")
        for guess in guesses:
            sol = least_squares(residual, guess, bounds=limits, max_nfev=120)
            self.ik_data.qpos[:] = self.data.qpos
            self.ik_data.qpos[q_idx] = sol.x
            mujoco.mj_forward(self.model, self.ik_data)
            site = self.ik_data.site(tcp_name)
            pos_err = float(np.linalg.norm(site.xpos - target_pos_w))
            rot_err = float(np.linalg.norm(Rotation.from_matrix(target_rot_w.T @ site.xmat.reshape(3, 3)).as_rotvec()))
            if pos_err < best_pos_err:
                best_q = sol.x.copy()
                best_pos_err = pos_err
                best_rot_err = rot_err
            if pos_err < 0.008 and rot_err < 0.18:
                break

        ok = best_q is not None and best_pos_err < 0.015 and best_rot_err < 0.35
        if not ok:
            self.ik_failures += 1
            return IKResult(
                ok=False,
                arm=arm_key,
                error=ApiError(
                    ErrorCode.IK_FAILED,
                    f"{arm_key} 臂 IK 未收敛：位置误差 {best_pos_err:.4f} m，姿态误差 {best_rot_err:.3f} rad",
                    details={"position_error_m": round(best_pos_err, 5), "orientation_error_rad": round(best_rot_err, 4)},
                ),
                diagnostics={"position_error_m": round(best_pos_err, 5), "orientation_error_rad": round(best_rot_err, 4)},
            )
        return IKResult(
            ok=True,
            arm=arm_key,
            joint_positions=best_q,
            diagnostics={"position_error_m": round(best_pos_err, 5), "orientation_error_rad": round(best_rot_err, 4)},
        )

    def move_to_pose(
        self,
        target_pose,
        tolerance: float = 0.015,
        max_steps: int = 120,
        *,
        arm: str = "right",
        strategy=None,
    ) -> ExecutionResult:
        del max_steps, strategy
        try:
            arm_key = _normalize_arm(arm)
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={str(arm): 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        pose = _coerce_pose(target_pose)
        ik = self.solve_ik(pose, arm=arm_key)
        if not ik.ok or ik.joint_positions is None:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.PLANNER_FAILED,
                steps_executed=0,
                final_errors={arm_key: float((ik.diagnostics or {}).get("position_error_m", 1.0))},
                error=ik.error,
            )
        self.arms_moved.add(arm_key)
        delta = float(np.max(np.abs(ik.joint_positions - self.data.qpos[self.arm_qpos[arm_key]])))
        seconds = float(np.clip(0.32 + 0.55 * delta, 0.35, 1.25))
        steps = self._step_interpolate_cmd6(arm_key, ik.joint_positions, self.hand_cmd_6[arm_key], seconds)
        if arm_key == "left" and self.real_left is not None:
            steps += self._settle_real_left(ik.joint_positions)
        target_pos_w, _ = self._base_to_world_pose(pose)
        achieved_err = float(np.linalg.norm(self.data.site(TCP_SITES[arm_key]).xpos - target_pos_w))
        ok = achieved_err <= max(tolerance, 0.018)
        return ExecutionResult(
            ok=ok,
            status=ExecutionStatus.SUCCESS if ok else ExecutionStatus.CONTROLLER_FAILED,
            steps_executed=steps,
            final_errors={arm_key: round(achieved_err, 5)},
            final_observation=None,
            error=None if ok else ApiError(ErrorCode.EXECUTION_FAILED, f"{arm_key} 臂末端到位误差 {achieved_err:.4f} m"),
            diagnostics={"arm": arm_key, "achieved_error_m": round(achieved_err, 5)},
        )

    def set_gripper(self, position: float, *, arm: str = "right") -> ExecutionResult:
        try:
            arm_key = _normalize_arm(arm)
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={str(arm): 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        val = float(position)
        if not (0.0 <= val <= 1.0):
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={arm_key: 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, "position 必须在 [0, 1] 之间（0=闭合, 1=张开）"),
            )
        self.arms_moved.add(arm_key)
        hold_arm = self.data.ctrl[self.arm_ctrl[arm_key]].copy()
        steps = self._step_interpolate(arm_key, hold_arm, val, 0.65)
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=steps,
            final_errors={arm_key: 0.0},
            final_observation=None,
            diagnostics={
                "arm": arm_key,
                "gripper_open_level": round(self.gripper_open_level[arm_key], 3),
                "qiangnao_cmd_6": list(self.last_qiangnao_cmd_6.get(arm_key, [])),
                "qiangnao_state_6": self._finger_reading(arm_key, self.data.qpos[self.finger_qpos[arm_key]]),
            },
        )

    def open_gripper(self, *, arm: str = "right") -> ExecutionResult:
        return self.set_gripper(1.0, arm=arm)

    def close_gripper(self, *, arm: str = "right") -> ExecutionResult:
        return self.set_gripper(0.0, arm=arm)

    def set_hand_fingers(
        self,
        fingers_6,
        *,
        arm: str = "right",
        duration_s: float = 0.55,
    ) -> ExecutionResult:
        """6 维逐指控制强脑灵巧手：`[thumb, thumb_aux, index, middle, ring, pinky]`（0=张开, 100=闭合），也支持按手指名传字典。"""
        try:
            arm_key = _normalize_arm(arm)
            cmd_6 = coerce_qiangnao_6(fingers_6, fallback=self.hand_cmd_6[arm_key])
            dur = float(duration_s)
            if not math.isfinite(dur) or not (0.05 <= dur <= 3.0):
                raise ValueError("duration_s 必须在 [0.05, 3.0] 秒范围内")
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={str(arm): 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        self.arms_moved.add(arm_key)
        hold_arm = self.data.ctrl[self.arm_ctrl[arm_key]].copy()
        steps = self._step_interpolate_cmd6(arm_key, hold_arm, cmd_6, dur)
        state_6 = self._finger_reading(arm_key, self.data.qpos[self.finger_qpos[arm_key]])
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=steps,
            final_errors={arm_key: 0.0},
            final_observation=None,
            diagnostics={
                "arm": arm_key,
                "channels": list(QIANGNAO_CHANNEL_NAMES),
                "qiangnao_cmd_6": list(self.last_qiangnao_cmd_6[arm_key]),
                "qiangnao_state_6": state_6,
                "gripper_open_level": round(self.gripper_open_level[arm_key], 3),
            },
        )

    def set_hand_preset(
        self,
        preset: str,
        open_level: float = 0.0,
        *,
        arm: str = "right",
        duration_s: float = 0.55,
    ) -> ExecutionResult:
        """按命名手型预设（cube_grasp / bag_tripod / pinch / flat_spread）设置 6 维灵巧手。"""
        try:
            cmd_6 = normalized_open_to_qiangnao_6(open_level, preset=str(preset))
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={str(arm): 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        return self.set_hand_fingers(cmd_6, arm=arm, duration_s=duration_s)

    def get_hand_state(self, *, arm: str = "right") -> dict:
        """读取指定物理手当前 6 维手指反馈（0..100）与目标指令。"""
        arm_key = _normalize_arm(arm)
        state_6 = self._finger_reading(arm_key, self.data.qpos[self.finger_qpos[arm_key]])
        return {
            "arm": arm_key,
            "channels": list(QIANGNAO_CHANNEL_NAMES),
            "position_6": state_6,
            "target_6": [round(float(v), 2) for v in self.hand_cmd_6[arm_key]],
            "open_level": round(float(self.gripper_open_level[arm_key]), 4),
        }

    def go_home(self, *, arm: str = "right") -> ExecutionResult:
        try:
            arm_key = _normalize_arm(arm)
        except ValueError as exc:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={str(arm): 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, str(exc)),
            )
        self.arms_moved.add(arm_key)
        target = np.clip(HOME_ARM_QPOS[arm_key], *self.arm_limits[arm_key])
        steps = self._step_interpolate_cmd6(arm_key, target, self.hand_cmd_6[arm_key], 0.75)
        err = float(np.max(np.abs(self.data.qpos[self.arm_qpos[arm_key]] - target)))
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=steps,
            final_errors={arm_key: round(err, 5)},
            final_observation=None,
            diagnostics={"arm": arm_key},
        )

    def build_registry(self) -> ToolRegistry:
        registry = ToolRegistry(
            shared_public_names=SHARED_PUBLIC_TOOL_NAMES | {"set_hand_fingers", "set_hand_preset", "get_hand_state"}
        )
        tools = (
            ("get_task_context", self.get_task_context, "shared_atomic", "context"),
            ("get_observation", self.get_observation, "shared_atomic", "observation"),
            ("get_robot_state", self.get_robot_state, "shared_atomic", "state"),
            ("segment_text", self.segment_text, "shared_atomic", "perception"),
            ("mask_to_point_cloud", self.mask_to_point_cloud, "shared_atomic", "geometry"),
            ("estimate_geometry", self.estimate_geometry, "shared_atomic", "geometry"),
            ("localize_object", self.localize_object, "shared_high_level", "perception"),
            ("solve_ik", self.solve_ik, "shared_atomic", "kinematics"),
            ("move_to_pose", self.move_to_pose, "shared_high_level", "motion"),
            ("set_gripper", self.set_gripper, "shared_atomic", "gripper"),
            ("open_gripper", self.open_gripper, "shared_high_level", "gripper"),
            ("close_gripper", self.close_gripper, "shared_high_level", "gripper"),
            ("set_hand_fingers", self.set_hand_fingers, "shared_atomic", "dexterous_hand"),
            ("set_hand_preset", self.set_hand_preset, "shared_high_level", "dexterous_hand"),
            ("get_hand_state", self.get_hand_state, "shared_atomic", "state"),
            ("go_home", self.go_home, "shared_high_level", "motion"),
        )
        for name, fn, layer, cap in tools:
            registry.add(name, fn, layer=layer, capability=cap, public=True)
        return registry

    # ---- Independent Physics Evaluator (NOT exposed to agent code) ----

    def evaluate_episode(self) -> dict:
        """在程序结束后保持 0.8 s 静止，给出独立的「方块入盒」物理验收与失败诊断。"""
        hold_steps = max(1, round(HOLD_SECONDS / self.model.opt.timestep))
        for _ in range(hold_steps):
            self._mj_step()
            self._record_step_telemetry()

        b_pos = self.data.body("foam_block").xpos.copy()
        box_body = self.data.body("cardboard_box")
        box_pos = box_body.xpos.copy()
        box_rot = box_body.xmat.reshape(3, 3).copy()

        # 纸盒倾角与水平漂移（捕捉 B5 型撞盒倾倒/推偏）
        box_up_z = float(np.clip(box_rot[2, 2], -1.0, 1.0))
        box_tilt_deg = float(math.degrees(math.acos(box_up_z)))
        box_shift_m = float(np.linalg.norm(box_pos[:2] - self.initial_box_pos[:2]))
        box_upright = box_tilt_deg <= BOX_MAX_TILT_DEG and box_shift_m <= BOX_MAX_SHIFT_M

        scene = self.scene
        box_height = float(self.case.get("box_height", scene.box_height))
        # 方块在纸盒局部坐标系中的位置（判断方块是否真正落在盒内而非盒外/盒沿）
        block_in_box = box_rot.T @ (b_pos - box_pos)
        inside_xy = (
            abs(float(block_in_box[0])) <= (scene.box_outer[0] / 2.0 - scene.box_wall - scene.block_half[0] * 0.25)
            and abs(float(block_in_box[1])) <= (scene.box_outer[1] / 2.0 - scene.box_wall - scene.block_half[1] * 0.25)
        )
        inside_z = (
            float(block_in_box[2]) >= (scene.box_floor + scene.block_half[2] * 0.45)
            and float(block_in_box[2]) <= (box_height - scene.block_half[2] * 0.15)
        )
        inside_box = bool(inside_xy and inside_z)

        # 检查是否松手且未夹持方块
        hand_still_touching = False
        for contact in self.data.contact:
            if contact.dist > 0.001:
                continue
            pair = {contact.geom1, contact.geom2}
            if self.block_geom in pair and (pair & self.all_hand_geoms):
                hand_still_touching = True
                break

        expected_arm = self.case["expected_arm"]
        grasped_by_expected = self.hand_grasped_steps[expected_arm] >= 15
        grasped = any(v >= 15 for v in self.hand_grasped_steps.values())
        lifted_over_rim = self.max_block_lift_m >= (box_height - 0.01)
        correct_arm_used = expected_arm in self.arms_moved and (
            self.hand_grasped_steps[expected_arm] >= self.hand_grasped_steps["left" if expected_arm == "right" else "right"]
        )
        no_self_collision = len(self.self_collisions) == 0

        success = bool(
            grasped_by_expected
            and lifted_over_rim
            and inside_box
            and box_upright
            and not hand_still_touching
            and correct_arm_used
            and no_self_collision
        )

        # 连续进度分（0..1）与多目标进化适应度（兼顾成功率、居中度、无撞壁与效率）
        dist_xy = float(np.linalg.norm(block_in_box[:2]))
        progress = 0.0
        if grasped_by_expected:
            progress += 0.25
        elif grasped:
            progress += 0.10
        progress += 0.20 * min(1.0, max(0.0, self.max_block_lift_m / box_height))
        progress += 0.20 * max(0.0, 1.0 - dist_xy / 0.35)
        if inside_box:
            progress += 0.20
        if box_upright:
            progress += 0.10
        if inside_box and not hand_still_touching:
            progress += 0.05

        centering_bonus = max(0.0, 1.0 - dist_xy / 0.08) * 0.06 if inside_box else 0.0
        efficiency_bonus = max(0.0, 1.0 - self.total_steps / 6000.0) * 0.04 if success else 0.0
        penalty = (
            min(0.15, self.box_wall_hit_steps * 0.004)
            + min(0.15, self.table_collision_steps * 0.004)
            + min(0.10, box_tilt_deg * 0.01)
            + (0.15 if self.self_collisions else 0.0)
        )
        fitness_score = max(0.0, min(1.10, (1.0 if success else progress * 0.85) + centering_bonus + efficiency_bonus - penalty))

        diagnoses: list[str] = []
        if not correct_arm_used:
            diagnoses.append(f"未使用同侧手臂：期望 {expected_arm} 臂，实际动臂 {sorted(self.arms_moved)}")
        if not grasped:
            diagnoses.append("抓空：手指未稳定夹起橙色泡棉方块（请检查预抓取退让和抓握中心对齐）")
        elif not lifted_over_rim:
            diagnoses.append(
                f"B5型风险：抬升高度不足（最大离桌 {self.max_block_lift_m:.3f} m < 盒高 {box_height:.3f} m），搬运易撞盒沿"
            )
        if not box_upright:
            diagnoses.append(
                f"B5型失败：撞倒或推偏纸盒（倾角 {box_tilt_deg:.1f}°，移位 {box_shift_m:.3f} m，撞壁 {self.box_wall_hit_steps} 步）"
            )
        if grasped and not inside_box:
            diagnoses.append(
                f"C1型失败：方块未落入纸盒内（盒局部坐标 [{block_in_box[0]:.3f}, {block_in_box[1]:.3f}, {block_in_box[2]:.3f}] m，检查盒口对齐与释放高度）"
            )
        if hand_still_touching:
            diagnoses.append("松手后手部仍接触方块，需张开灵巧手并竖直向上撤离")
        if self.table_collision_steps > 0:
            diagnoses.append(f"手臂/手部与桌面发生碰撞（{self.table_collision_steps} 步）")
        if self.box_wall_hit_steps > 0 and box_upright:
            diagnoses.append(f"机械臂/手部轻微擦碰盒壁（{self.box_wall_hit_steps} 步）")
        if self.self_collisions:
            diagnoses.append(f"发生自碰撞：{sorted(self.self_collisions)[:3]}")

        return {
            "success": success,
            "progress_score": round(min(1.0, progress), 4),
            "fitness_score": round(float(fitness_score), 4),
            "expected_arm": expected_arm,
            "arms_moved": sorted(self.arms_moved),
            "correct_arm_used": correct_arm_used,
            "grasped": grasped,
            "grasped_by_expected": grasped_by_expected,
            "hand_grasped_steps": dict(self.hand_grasped_steps),
            "max_block_lift_m": round(self.max_block_lift_m, 4),
            "lifted_over_rim": lifted_over_rim,
            "inside_box": inside_box,
            "block_in_box_xyz_m": [round(float(v), 4) for v in block_in_box],
            "box_upright": box_upright,
            "box_tilt_deg": round(box_tilt_deg, 2),
            "box_shift_m": round(box_shift_m, 4),
            "box_wall_hit_steps": self.box_wall_hit_steps,
            "hand_still_touching_block": hand_still_touching,
            "table_collision_steps": self.table_collision_steps,
            "self_collision_count": len(self.self_collisions),
            "ik_failures": self.ik_failures,
            "total_steps": self.total_steps,
            "qiangnao_hand_q_6": {
                arm: self._finger_reading(arm, self.data.qpos[self.finger_qpos[arm]])
                for arm in ("left", "right")
            },
            "diagnoses": diagnoses,
        }
