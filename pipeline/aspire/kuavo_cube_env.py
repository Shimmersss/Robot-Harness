"""Kuavo v45+v49 右臂抓/叠小方块 MuJoCo 仿真环境与 ASPIRE 公开工具适配层。

基于 2026-12-02 实机演示 Bag（右臂抓黄色小方块并叠放到红色小方块上）建模：
- 固定底座 Kuavo v45 + v49 右手（7 轴右臂 + 10 轴手指 + r_grasp_tcp 抓取中心点）。
- 桌面包含黄色待抓方块、红色底座方块，以及绿色/蓝色干扰方块，均为 5.2 cm 自由刚体。
- 通过上游 NVlabs/ASPIRE 的 ToolRegistry 与 ProgramExecutor 向生成代码仅暴露公开的
  头部 RGB-D 感知、点云几何与位姿/手部运动原语，禁止访问仿真真值状态。
"""

from __future__ import annotations

from copy import deepcopy
import math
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
from cap_harness.registry import ToolRegistry
from pipeline.aspire.qiangnao_mapping import (
    normalized_open_to_qiangnao_6,
    qiangnao_6_to_sim_10,
    sim_10_to_qiangnao_6,
)
from pipeline.aspire.sim_observe import software_egl_device

WIDTH, HEIGHT = 640, 480
BASE_FRAME = "base_link"
HEAD_CAMERA = "head_cam_h"
SIDE_CAMERA = "side_cam"
R_ARM = tuple(f"zarm_r{i}_joint" for i in range(1, 8))
R_HAND_BODIES = (
    "r_palm",
    "r_thumb_prox",
    "r_index_prox",
    "r_middle_prox",
    "r_ring_prox",
    "r_little_prox",
)
WRIST_BODY = "zarm_r7_link"
TCP_SITE = "r_grasp_tcp"
TCP_LOCAL_POS = (-0.020, 0.040, -0.148)
BASE_HEIGHT = 0.98
TABLE_HEIGHT = 0.96
CUBE_HALF = 0.026  # 5.2 cm cube
CUBE_SIZE = 2.0 * CUBE_HALF
CUBE_MASS = 0.040
MIN_LIFT_CLEARANCE_M = 0.05
STACK_MAX_DXY_M = 0.032
HOLD_SECONDS = 0.8

# 默认右臂抓握腕部姿态（手指朝前 +X，拇指朝上 +Z，掌心朝左 +Y）
DEFAULT_GRASP_ROT = np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]])
DEFAULT_GRASP_QUAT_WXYZ = tuple(
    float(x) for x in Rotation.from_matrix(DEFAULT_GRASP_ROT).as_quat(scalar_first=True)
)
HOME_ARM_QPOS = np.array([-0.55, -0.15, -0.15, -1.15, 0.0, 0.0, 0.0], dtype=np.float64)

# 开发场景与独立留出场景：每个场景给出 (yellow_xy, red_xy, green_xy, blue_xy)
SCENES = {
    "development": (
        {
            "id": "dev-1",
            "yellow_xy": (0.48, -0.30),
            "red_xy": (0.48, -0.18),
            "green_xy": (0.50, -0.47),
            "blue_xy": (0.50, -0.02),
        },
        {
            "id": "dev-2",
            "yellow_xy": (0.45, -0.28),
            "red_xy": (0.50, -0.16),
            "green_xy": (0.49, -0.46),
            "blue_xy": (0.47, -0.01),
        },
    ),
    "held_out": (
        {
            "id": "held_out-1",
            "yellow_xy": (0.50, -0.32),
            "red_xy": (0.46, -0.19),
            "green_xy": (0.48, -0.48),
            "blue_xy": (0.51, -0.03),
        },
        {
            "id": "held_out-2",
            "yellow_xy": (0.46, -0.31),
            "red_xy": (0.49, -0.19),
            "green_xy": (0.52, -0.48),
            "blue_xy": (0.48, -0.04),
        },
        {
            "id": "held_out-3",
            "yellow_xy": (0.49, -0.27),
            "red_xy": (0.45, -0.15),
            "green_xy": (0.47, -0.46),
            "blue_xy": (0.51, -0.01),
        },
    ),
}

COLOR_RULES = {
    "yellow": lambda r, g, b: (r > 135) & (g > 115) & (b < 95) & ((r - b) > 70) & ((g - b) > 55),
    "red": lambda r, g, b: (r > 110) & (r > 1.75 * g) & (r > 1.75 * b),
    "green": lambda r, g, b: (g > 95) & (g > 1.45 * r) & (g > 1.35 * b),
    "blue": lambda r, g, b: (b > 100) & (b > 1.45 * r) & (b > 1.25 * g),
}


def build_cube_model_xml(robot_xml: Path, hand_xml: Path, case: dict) -> tuple[ET.Element, tuple[str, ...]]:
    """组装固定底座 Kuavo v45 + v49 右手与多色小方块桌面场景 MJCF。"""
    robot = ET.parse(robot_xml).getroot()
    donor = ET.parse(hand_xml).getroot()
    wrist = robot.find(f".//body[@name='{WRIST_BODY}']")
    donor_wrist = donor.find(f".//body[@name='{WRIST_BODY}']")
    for field in ("pos", "quat"):
        if wrist.get(field) != donor_wrist.get(field):
            raise ValueError(f"v45 与 v49 右腕的 {field} 不同")
    if wrist.find("joint").attrib != donor_wrist.find("joint").attrib:
        raise ValueError("v45 与 v49 右腕关节定义不同")

    asset = robot.find("asset")
    meshdir = robot.find("compiler").get("meshdir")
    for mesh in asset.findall("mesh"):
        mesh.set("file", str((robot_xml.parent / meshdir / mesh.get("file")).resolve()))
    robot.find("compiler").attrib.pop("meshdir")

    for geom in wrist.findall("geom"):
        if geom.get("contype") != "0":
            wrist.remove(geom)
    wrist.remove(wrist.find("inertial"))
    wrist.insert(0, deepcopy(donor_wrist.find("inertial")))

    hand_meshes = set()
    finger_names = []
    for name in R_HAND_BODIES:
        part = deepcopy(donor_wrist.find(f"body[@name='{name}']"))
        hand_meshes.update(geom.get("mesh") for geom in part.iter("geom"))
        finger_names.extend(joint.get("name") for joint in part.iter("joint"))
        for geom in part.iter("geom"):
            if geom.get("contype") != "0":
                geom.attrib.update(
                    name=geom.get("mesh") + "_contact",
                    contype="8",
                    conaffinity="31",
                    friction="1.15 0.02 0.002",
                    condim="4",
                )
        wrist.append(part)

    palm = wrist.find("body[@name='r_palm']")
    ET.SubElement(
        palm,
        "geom",
        name="r_palm_contact",
        type="mesh",
        mesh="r_palm",
        contype="8",
        conaffinity="31",
        group="3",
        friction="1.15 0.02 0.002",
        condim="4",
    )
    ET.SubElement(
        wrist,
        "site",
        name=TCP_SITE,
        pos=" ".join(f"{v:.4f}" for v in TCP_LOCAL_POS),
        size="0.004",
        rgba="0 1 1 0.0",
    )

    donor_meshdir = hand_xml.parent / donor.find("compiler").get("meshdir")
    for mesh in donor.find("asset").findall("mesh"):
        if mesh.get("name") in hand_meshes:
            imported = deepcopy(mesh)
            imported.set("file", str((donor_meshdir / mesh.get("file")).resolve()))
            asset.append(imported)

    active = {*R_ARM, *finger_names}
    world = robot.find("worldbody")
    base = world.find("body[@name='base_link']")
    base.set("pos", f"0 0 {BASE_HEIGHT}")
    base.remove(base.find("freejoint"))
    for link in base.iter("body"):
        link.set("gravcomp", "1")
        for joint in link.findall("joint"):
            if joint.get("name") not in active:
                link.remove(joint)

    for tag in ("actuator", "sensor"):
        robot.remove(robot.find(tag))
    drives = ET.SubElement(robot, "actuator")
    for name in R_ARM:
        ET.SubElement(
            drives,
            "position",
            name=name + "_drive",
            joint=name,
            kp="300",
            kv="18",
            ctrlrange=robot.find(f".//joint[@name='{name}']").get("range"),
        )
    for name in finger_names:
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
    head = base.find(".//body[@name='zhead_2_link']")
    ET.SubElement(
        head,
        "camera",
        name=HEAD_CAMERA,
        pos="0.18 0.00 0.15",
        xyaxes="0 -1 0 0.80 0 0.60",
        fovy="58",
    )
    # 侧前方俯视观察相机（仅用于人工关键帧检查，不暴露给感知接口）
    ET.SubElement(
        world,
        "camera",
        name=SIDE_CAMERA,
        pos="1.05 -0.78 1.48",
        xyaxes="0.68 0.73 0 -0.42 0.39 0.82",
        fovy="46",
    )
    ET.SubElement(world, "light", pos="0.7 -0.1 2.8", dir="0 0 -1", directional="true")
    ET.SubElement(
        world,
        "geom",
        name="table",
        type="box",
        size="0.32 0.42 0.025",
        pos=f"0.56 -0.15 {TABLE_HEIGHT - 0.025}",
        rgba="0.65 0.52 0.38 1",
        contype="16",
        conaffinity="31",
        friction="0.9 0.01 0.001",
    )

    cube_specs = (
        ("yellow_cube", case["yellow_xy"], "0.94 0.84 0.10 1"),
        ("red_cube", case["red_xy"], "0.86 0.12 0.10 1"),
        ("green_cube", case["green_xy"], "0.14 0.68 0.22 1"),
        ("blue_cube", case["blue_xy"], "0.14 0.35 0.86 1"),
    )
    for cname, xy, rgba in cube_specs:
        body = ET.SubElement(
            world,
            "body",
            name=cname,
            pos=f"{xy[0]} {xy[1]} {TABLE_HEIGHT + CUBE_HALF}",
        )
        ET.SubElement(body, "freejoint", name=cname + "_free")
        ET.SubElement(
            body,
            "geom",
            name=cname,
            type="box",
            mass=str(CUBE_MASS),
            size=f"{CUBE_HALF} {CUBE_HALF} {CUBE_HALF}",
            rgba=rgba,
            friction="1.1 0.02 0.002",
            contype="16",
            conaffinity="31",
            condim="4",
        )
    return robot, tuple(finger_names)


def _ensure_software_egl():
    import os

    if os.environ.get("MUJOCO_GL") == "egl" and os.environ.get("LIBGL_ALWAYS_SOFTWARE") == "1":
        os.environ["MUJOCO_EGL_DEVICE_ID"] = software_egl_device()


def _parse_color_query(query: str) -> str | None:
    q = str(query or "").lower()
    for key, aliases in (
        ("yellow", ("yellow", "黄")),
        ("red", ("red", "红")),
        ("green", ("green", "绿")),
        ("blue", ("blue", "蓝")),
    ):
        if any(tok in q for tok in aliases):
            return key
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
        return Pose(position=np.asarray(pos, dtype=np.float64), quaternion_wxyz=np.asarray(quat, dtype=np.float64), frame=frame)
    raise ValueError("target_pose 必须是 Pose 或含 position/frame 的字典")


class KuavoCubeEnv:
    """单次 Kuavo 右臂抓/叠方块仿真回合，提供公开工具与独立物理评测。"""

    def __init__(self, robot_xml: Path, hand_xml: Path, case: dict, keyframe_dir: Path | None = None):
        self.case = case
        self.keyframe_dir = keyframe_dir
        robot, self.fingers = build_cube_model_xml(robot_xml, hand_xml, case)
        spec = mujoco.MjSpec.from_string(ET.tostring(robot, encoding="unicode"))
        spec.visual.global_.offwidth = WIDTH
        spec.visual.global_.offheight = HEIGHT
        self.model = spec.compile()
        self.data = mujoco.MjData(self.model)
        self.ik_data = mujoco.MjData(self.model)

        self.arm_qpos = np.array([self.model.joint(n).qposadr.item() for n in R_ARM])
        self.arm_qvel = np.array([self.model.joint(n).dofadr.item() for n in R_ARM])
        self.arm_ctrl = [self.model.actuator(n + "_drive").id for n in R_ARM]
        self.finger_ctrl = [self.model.actuator(n + "_motor").id for n in self.fingers]
        self.finger_qpos = self.model.jnt_qposadr[self.model.actuator_trnid[self.finger_ctrl, 0]]
        self.finger_max = self.model.actuator_ctrlrange[self.finger_ctrl, 1]
        self.arm_limits = self.model.jnt_range[[self.model.joint(n).id for n in R_ARM]].T

        self.table_geom = self.model.geom("table").id
        self.yellow_geom = self.model.geom("yellow_cube").id
        self.red_geom = self.model.geom("red_cube").id
        self.hand_geoms = {
            g for g in range(self.model.ngeom) if self.model.geom(g).name.endswith("_contact")
        }
        self.palm_geom = self.model.geom("r_palm_contact").id
        right_arm_root = self.model.body("zarm_r1_link").id
        moving = {right_arm_root}
        for body in range(right_arm_root + 1, self.model.nbody):
            if self.model.body_parentid[body] in moving:
                moving.add(body)
        self.moving_geoms = {g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in moving}
        base_id = self.model.body(BASE_FRAME).id
        robot_bodies = {base_id}
        for body in range(base_id + 1, self.model.nbody):
            if self.model.body_parentid[body] in robot_bodies:
                robot_bodies.add(body)
        self.robot_geoms = {g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in robot_bodies}

        self.gripper_open_level = 1.0  # ASPIRE 约定：1.0=张开, 0.0=闭合
        self.total_steps = 0
        self.ik_failures = 0
        self.max_yellow_lift_m = 0.0
        self.hand_grasped_yellow_steps = 0
        self.table_collision_steps = 0
        self.self_collisions: set[tuple[str, str]] = set()
        self.captured_frames: list[str] = []
        self._frame_seq = 0
        self._renderer: mujoco.Renderer | None = None
        self.reset()

    def close(self):
        if self._renderer is not None:
            self._renderer.close()
            self._renderer = None

    def _finger_targets(self, open_level: float) -> np.ndarray:
        """经强脑手 6 路真机语义 [0..100] 映射为 v49 仿真 10 轴手指目标角。"""
        cmd_6 = normalized_open_to_qiangnao_6(open_level, preset="cube_grasp")
        self.last_qiangnao_cmd_6 = cmd_6
        return np.asarray(
            qiangnao_6_to_sim_10(cmd_6, finger_max_rad=self.finger_max.tolist()),
            dtype=np.float64,
        )

    def reset(self) -> Observation:
        mujoco.mj_resetData(self.model, self.data)
        self.gripper_open_level = 1.0
        init_arm = np.clip(HOME_ARM_QPOS, *self.arm_limits)
        init_fingers = self._finger_targets(1.0)
        self.data.qpos[self.arm_qpos] = init_arm
        self.data.ctrl[self.arm_ctrl] = init_arm
        self.data.qpos[self.finger_qpos] = init_fingers
        self.data.ctrl[self.finger_ctrl] = init_fingers
        mujoco.mj_forward(self.model, self.data)
        # 短暂稳定 50 步确保方块自然落稳在桌面
        for _ in range(50):
            mujoco.mj_step(self.model, self.data)
        self.total_steps = 0
        self.ik_failures = 0
        self.max_yellow_lift_m = 0.0
        self.hand_grasped_yellow_steps = 0
        self.table_collision_steps = 0
        self.self_collisions.clear()
        return self.get_robot_state()

    def _base_transform(self) -> tuple[np.ndarray, np.ndarray]:
        base = self.data.body(BASE_FRAME)
        return base.xpos.copy(), base.xmat.reshape(3, 3).copy()

    def _world_to_base_point(self, point_w: np.ndarray) -> np.ndarray:
        bp, br = self._base_transform()
        return br.T @ (point_w - bp)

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
        out = self.keyframe_dir / fname
        imageio.imwrite(out, combo)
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
        y_pos = self.data.body("yellow_cube").xpos
        y_clr = float(y_pos[2] - CUBE_HALF - TABLE_HEIGHT)

        yellow_contacts = set()
        normal = np.zeros(6)
        for idx, contact in enumerate(self.data.contact):
            if contact.dist > 0.0005:
                continue
            pair = {contact.geom1, contact.geom2}
            if self.yellow_geom in pair:
                mujoco.mj_contactForce(self.model, self.data, idx, normal)
                if normal[0] > 0.005:
                    yellow_contacts.update(pair - {self.yellow_geom})
            elif self.table_geom in pair and (pair & self.moving_geoms):
                self.table_collision_steps += 1
            elif (pair & self.moving_geoms) and pair.issubset(self.robot_geoms) and contact.dist < -0.003:
                labels = tuple(
                    sorted(
                        self.model.geom(g).name or self.model.body(self.model.geom_bodyid[g]).name
                        for g in pair
                    )
                )
                self.self_collisions.add(labels)

        hand_touch = yellow_contacts & self.hand_geoms
        non_hand = yellow_contacts - self.hand_geoms
        if self.palm_geom in hand_touch and bool(hand_touch - {self.palm_geom}) and not non_hand:
            self.hand_grasped_yellow_steps += 1
            self.max_yellow_lift_m = max(self.max_yellow_lift_m, y_clr)

    def _step_interpolate(self, target_arm: np.ndarray, target_open: float, seconds: float) -> int:
        start_arm = self.data.ctrl[self.arm_ctrl].copy()
        start_fingers = self.data.ctrl[self.finger_ctrl].copy()
        goal_fingers = self._finger_targets(target_open)
        steps = max(1, round(seconds / self.model.opt.timestep))
        for fraction in np.linspace(0.0, 1.0, steps):
            w = fraction * fraction * (3.0 - 2.0 * fraction)
            self.data.ctrl[self.arm_ctrl] = (1.0 - w) * start_arm + w * target_arm
            self.data.ctrl[self.finger_ctrl] = (1.0 - w) * start_fingers + w * goal_fingers
            mujoco.mj_step(self.model, self.data)
            self._record_step_telemetry()
        self.gripper_open_level = float(np.clip(target_open, 0.0, 1.0))
        return steps

    # ---- Public ASPIRE Tools (injected into ProgramExecutor) ----

    def get_task_context(self) -> TaskContext:
        return TaskContext(
            suite="mujoco",
            task_id=0,
            task_name="cube-stack",
            language="pick up the yellow cube and stack it on top of the red cube",
            family="tabletop-manipulation",
            metadata={
                "arm": "primary (right 7-DoF + v49 dexterous hand)",
                "base_frame": BASE_FRAME,
                "camera": HEAD_CAMERA,
                "default_grasp_quat_wxyz": list(DEFAULT_GRASP_QUAT_WXYZ),
            },
        )

    def get_robot_state(self) -> RobotState:
        bp, br = self._base_transform()
        tcp = self.data.site(TCP_SITE)
        t_base = np.eye(4)
        t_base[:3, :3] = br.T @ tcp.xmat.reshape(3, 3)
        t_base[:3, 3] = br.T @ (tcp.xpos - bp)
        return RobotState(
            joint_positions={"primary": self.data.qpos[self.arm_qpos].copy()},
            joint_velocities={"primary": self.data.qvel[self.arm_qvel].copy()},
            end_effector_poses={"primary": matrix_to_pose(t_base, frame=BASE_FRAME)},
            gripper_positions={"primary": self.gripper_open_level},
            base_frame=BASE_FRAME,
            joint_names={"primary": R_ARM},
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
        color = _parse_color_query(text)
        if color is None:
            return SegmentationSet(
                ok=False,
                error=ApiError(ErrorCode.PERCEPTION_FAILED, f"无法识别目标颜色查询：{text}"),
            )
        obs = self._camera_observation(HEAD_CAMERA)
        r, g, b = obs.rgb.astype(np.float32).transpose(2, 0, 1)
        mask = COLOR_RULES[color](r, g, b)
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
            diagnostics={"provider": "kuavo_rgb_color", "pixel_count": count},
        )

    def mask_to_point_cloud(self, mask, camera_name: str = HEAD_CAMERA, target_frame: str = BASE_FRAME) -> PointCloud:
        obs = self._camera_observation(camera_name)
        seg = Segmentation(mask=np.asarray(mask, dtype=bool), label="segment", score=1.0, camera_name=camera_name, frame=obs.frame)
        return cap_mask_to_point_cloud(obs, seg, target_frame=target_frame)

    def estimate_geometry(self, point_cloud: PointCloud) -> ObjectGeometry:
        pts = point_cloud.points
        if len(pts) < 20:
            raise ValueError("点云点数不足，无法估计几何")
        # 过滤极端飞点（按各轴 2%–98% 分位裁剪）
        lo = np.percentile(pts, 2, axis=0)
        hi = np.percentile(pts, 98, axis=0)
        inliers = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
        if len(inliers) < 10:
            inliers = pts
        # 单视角仅看到顶面与近侧面：用顶面 95% Z 减去半边长，并用视向补偿估计方块 3D 中心
        top_z = float(np.percentile(inliers[:, 2], 95))
        span_xy = np.percentile(inliers[:, :2], 96, axis=0) - np.percentile(inliers[:, :2], 4, axis=0)
        est_size = float(np.clip(np.median(span_xy), 0.042, 0.062))
        half = est_size / 2.0
        # 顶面像素（距离顶面 < 1.0 cm）的 XY 中心直接对应立方体水平中心，无近侧遮挡偏差
        top_pts = inliers[inliers[:, 2] >= (top_z - 0.010)]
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
        return ObjectGeometry(
            pose=pose,
            extents=extents,
            point_count=int(len(inliers)),
        )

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
        geom = self.estimate_geometry(cloud)
        return LocalizationResult(
            ok=True,
            segmentation=segs.segmentations[0],
            point_cloud=cloud,
            geometry=geom,
            diagnostics={"provider": "kuavo_rgbd_topface", "query": query},
        )

    def solve_ik(self, target_pose, seed_joints=None, *, arm: str = "primary") -> IKResult:
        if arm not in ("primary", "right"):
            return IKResult(
                ok=False,
                arm=arm,
                error=ApiError(ErrorCode.INVALID_REQUEST, f"不支持机械臂 {arm}，请使用 primary"),
            )
        pose = _coerce_pose(target_pose)
        target_pos_w, target_rot_w = self._base_to_world_pose(pose)
        current = self.data.qpos[self.arm_qpos].copy() if seed_joints is None else np.asarray(seed_joints, dtype=np.float64)
        guesses = [
            np.clip(current, *self.arm_limits),
            np.clip(HOME_ARM_QPOS, *self.arm_limits),
            np.clip(np.array([-0.8, -0.1, -0.2, -1.3, 0.0, 0.0, 0.0]), *self.arm_limits),
        ]

        def residual(q):
            self.ik_data.qpos[self.arm_qpos] = q
            mujoco.mj_kinematics(self.model, self.ik_data)
            site = self.ik_data.site(TCP_SITE)
            pos_err = site.xpos - target_pos_w
            ang_err = Rotation.from_matrix(target_rot_w.T @ site.xmat.reshape(3, 3)).as_rotvec()
            return np.r_[pos_err, 0.15 * ang_err]

        best_q, best_err = None, math.inf
        for guess in guesses:
            sol = least_squares(residual, guess, bounds=self.arm_limits, max_nfev=80, ftol=1e-7)
            err = float(np.linalg.norm(sol.fun))
            if err < best_err:
                best_q, best_err = sol.x, err
            if best_err < 0.004:
                break

        if best_q is None or best_err > 0.015:
            self.ik_failures += 1
            return IKResult(
                ok=False,
                arm="primary",
                error=ApiError(
                    ErrorCode.IK_FAILED,
                    f"右臂 IK 未收敛（残差 {best_err:.4f} > 0.015）",
                    details={"residual": round(best_err, 5), "target_position": pose.position.round(4).tolist()},
                ),
            )
        return IKResult(
            ok=True,
            arm="primary",
            joint_positions=best_q,
            diagnostics={"residual": round(best_err, 5)},
        )

    def move_to_pose(
        self,
        target_pose,
        tolerance: float = 0.015,
        max_steps: int = 120,
        *,
        arm: str = "primary",
        strategy=None,
    ) -> ExecutionResult:
        del strategy
        pose = _coerce_pose(target_pose)
        ik = self.solve_ik(pose, arm=arm)
        if not ik.ok or ik.joint_positions is None:
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.PLANNER_FAILED,
                steps_executed=0,
                final_errors={"primary": float("inf")},
                final_observation=None,
                error=ik.error,
            )
        cur_pos = self.get_robot_state().end_effector_poses["primary"].position
        dist = float(np.linalg.norm(pose.position - cur_pos))
        seconds = float(np.clip(0.35 + dist * 3.0, 0.45, min(1.5, max_steps * 0.015)))
        steps = self._step_interpolate(ik.joint_positions, self.gripper_open_level, seconds)
        final_state = self.get_robot_state()
        final_err = float(np.linalg.norm(final_state.end_effector_poses["primary"].position - pose.position))
        ok = final_err <= max(tolerance, 0.030)
        return ExecutionResult(
            ok=ok,
            status=ExecutionStatus.SUCCESS if ok else ExecutionStatus.CONTROLLER_FAILED,
            steps_executed=steps,
            final_errors={"primary": round(final_err, 5)},
            final_observation=None,
            error=None if ok else ApiError(ErrorCode.EXECUTION_FAILED, f"末端位置误差 {final_err:.4f} m 超过容差"),
            diagnostics={"tcp_error_m": round(final_err, 5)},
        )

    def set_gripper(self, position: float, *, arm: str = "primary") -> ExecutionResult:
        if arm not in ("primary", "right"):
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={"primary": 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, f"不支持机械臂 {arm}"),
            )
        val = float(position)
        if not (0.0 <= val <= 1.0):
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={"primary": 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, "position 必须在 [0, 1] 之间（0=闭合, 1=张开）"),
            )
        steps = self._step_interpolate(self.data.ctrl[self.arm_ctrl].copy(), val, 0.70)
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=steps,
            final_errors={"primary": 0.0},
            final_observation=None,
            diagnostics={
                "gripper_open_level": round(self.gripper_open_level, 3),
                "qiangnao_cmd_6": list(getattr(self, "last_qiangnao_cmd_6", [])),
                "qiangnao_state_6": sim_10_to_qiangnao_6(
                    self.data.qpos[self.finger_qpos].tolist(),
                    finger_max_rad=self.finger_max.tolist(),
                ),
            },
        )

    def open_gripper(self, *, arm: str = "primary") -> ExecutionResult:
        return self.set_gripper(1.0, arm=arm)

    def close_gripper(self, *, arm: str = "primary") -> ExecutionResult:
        return self.set_gripper(0.0, arm=arm)

    def go_home(self, *, arm: str = "primary") -> ExecutionResult:
        if arm not in ("primary", "right"):
            return ExecutionResult(
                ok=False,
                status=ExecutionStatus.INVALID_REQUEST,
                steps_executed=0,
                final_errors={"primary": 1.0},
                error=ApiError(ErrorCode.INVALID_REQUEST, f"不支持机械臂 {arm}"),
            )
        target = np.clip(HOME_ARM_QPOS, *self.arm_limits)
        steps = self._step_interpolate(target, self.gripper_open_level, 0.80)
        err = float(np.max(np.abs(self.data.qpos[self.arm_qpos] - target)))
        return ExecutionResult(
            ok=True,
            status=ExecutionStatus.SUCCESS,
            steps_executed=steps,
            final_errors={"primary": round(err, 5)},
            final_observation=None,
        )

    def build_registry(self) -> ToolRegistry:
        """注册允许生成代码调用的公开 ASPIRE 工具集。"""
        registry = ToolRegistry()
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
            ("go_home", self.go_home, "shared_high_level", "motion"),
        )
        for name, fn, layer, cap in tools:
            registry.add(name, fn, layer=layer, capability=cap, public=True)
        return registry

    def evaluate_episode(self) -> dict:
        """独立物理验收（不暴露给生成代码）：保持 0.8s 后检查抓起、叠放、接触与碰撞。"""
        hold_steps = round(HOLD_SECONDS / self.model.opt.timestep)
        yr_contact_steps = 0
        hand_still_touching_steps = 0
        yellow_table_hold_steps = 0
        min_dz_hold = math.inf
        max_dxy_hold = 0.0
        normal = np.zeros(6)
        for _ in range(hold_steps):
            mujoco.mj_step(self.model, self.data)
            self._record_step_telemetry()
            yp = self.data.body("yellow_cube").xpos
            rp = self.data.body("red_cube").xpos
            min_dz_hold = min(min_dz_hold, float(yp[2] - rp[2]))
            max_dxy_hold = max(max_dxy_hold, float(np.hypot(yp[0] - rp[0], yp[1] - rp[1])))
            y_contacts = set()
            for idx, c in enumerate(self.data.contact):
                if c.dist > 0.001:
                    continue
                pair = {c.geom1, c.geom2}
                if self.yellow_geom in pair:
                    mujoco.mj_contactForce(self.model, self.data, idx, normal)
                    if normal[0] > 0.005:
                        y_contacts.update(pair - {self.yellow_geom})
            if self.red_geom in y_contacts:
                yr_contact_steps += 1
            if y_contacts & self.hand_geoms:
                hand_still_touching_steps += 1
            if self.table_geom in y_contacts:
                yellow_table_hold_steps += 1

        yp = self.data.body("yellow_cube").xpos.copy()
        rp = self.data.body("red_cube").xpos.copy()
        final_dz = float(yp[2] - rp[2])
        final_dxy = float(np.hypot(yp[0] - rp[0], yp[1] - rp[1]))
        red_clr = float(rp[2] - CUBE_HALF - TABLE_HEIGHT)

        failures = []
        if self.max_yellow_lift_m < MIN_LIFT_CLEARANCE_M or self.hand_grasped_yellow_steps < 50:
            failures.append(
                f"yellow_not_grasped_and_lifted(max_lift={self.max_yellow_lift_m*100:.1f}cm,grasp_steps={self.hand_grasped_yellow_steps})"
            )
        if not (CUBE_SIZE - 0.010 <= min_dz_hold <= CUBE_SIZE + 0.015):
            failures.append(f"yellow_not_at_stack_height(min_dz={min_dz_hold*100:.1f}cm,expected={CUBE_SIZE*100:.1f}cm)")
        if max_dxy_hold > STACK_MAX_DXY_M:
            failures.append(f"yellow_red_xy_misaligned(max_dxy={max_dxy_hold*100:.1f}cm,limit={STACK_MAX_DXY_M*100:.1f}cm)")
        if yr_contact_steps < int(0.8 * hold_steps):
            failures.append(f"no_sustained_yellow_red_contact({yr_contact_steps}/{hold_steps})")
        if hand_still_touching_steps > 0:
            failures.append(f"hand_not_released_or_retreated({hand_still_touching_steps}/{hold_steps})")
        if yellow_table_hold_steps > 0:
            failures.append(f"yellow_touching_table_during_hold({yellow_table_hold_steps}/{hold_steps})")
        if abs(red_clr) > 0.012:
            failures.append(f"red_base_cube_displaced_vertically({red_clr*100:.1f}cm)")
        if self.table_collision_steps > 0:
            failures.append(f"robot_hit_table({self.table_collision_steps}_steps)")
        if self.self_collisions:
            failures.append(f"robot_self_collision({sorted(self.self_collisions)[:3]})")

        # 0–1 连续进度分（用于候选排序与智能体诊断，不替代二元 success 验收）
        progress = 0.0
        progress += 0.25 * min(1.0, self.max_yellow_lift_m / 0.08)
        progress += 0.15 * min(1.0, self.hand_grasped_yellow_steps / 120.0)
        progress += 0.25 * max(0.0, 1.0 - final_dxy / 0.12)
        progress += 0.20 * max(0.0, 1.0 - abs(final_dz - CUBE_SIZE) / CUBE_SIZE)
        progress += 0.15 * (yr_contact_steps / max(1, hold_steps))
        if hand_still_touching_steps > 0:
            progress *= 0.7
        if self.table_collision_steps > 0:
            progress *= 0.85

        return {
            "case_id": self.case["id"],
            "success": not failures,
            "progress_score": round(float(progress), 4),
            "failure_reasons": failures,
            "max_yellow_lift_m": round(self.max_yellow_lift_m, 4),
            "hand_grasped_yellow_steps": self.hand_grasped_yellow_steps,
            "final_dz_m": round(final_dz, 4),
            "final_dxy_m": round(final_dxy, 4),
            "yellow_red_contact_ratio": round(yr_contact_steps / max(1, hold_steps), 3),
            "hand_touching_hold_steps": hand_still_touching_steps,
            "table_collision_steps": self.table_collision_steps,
            "ik_failures": self.ik_failures,
            "total_physics_steps": self.total_steps,
            "keyframes": list(self.captured_frames),
        }
