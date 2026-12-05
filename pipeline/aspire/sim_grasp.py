"""在固定底座的 Kuavo v45 仿真中，用 v49 左手验证接触抓瓶。"""

import argparse
from copy import deepcopy
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

ARM = tuple(f"zarm_l{i}_joint" for i in range(1, 8))
WRIST = "zarm_l7_link"
HAND = ("l_palm", "l_thumb_prox", "l_Index_prox", "l_middle_prox", "l_ring_prox", "l_little_prox")
BASE_HEIGHT = 0.98
TABLE_HEIGHT = 0.95
BOTTLE_RADIUS = 0.029
BOTTLE_HALF_HEIGHT = 0.095
BOTTLE = "test_bottle"
TABLE = "test_table"
CAMERA = "head_cam_h"
CASES = {"development": ((0.49, 0.32),), "held_out": ((0.45, 0.30), (0.47, 0.35), (0.51, 0.29), (0.52, 0.34))}
WRIST_BOTTLE_OFFSET = np.array([-0.070, -0.035, -0.145])
APPROACH = np.array([0.070, 0.035, 0.030])
MIN_CLEARANCE_M = 0.07
HOLD_SECONDS = 0.8


def grasp_model_xml(robot_xml, hand_xml, bottle_xy):
    """组装固定底座的抓瓶 MJCF，网格使用来源绝对路径。"""
    robot = ET.parse(robot_xml).getroot()
    donor = ET.parse(hand_xml).getroot()
    wrist = robot.find(f".//body[@name='{WRIST}']")
    donor_wrist = donor.find(f".//body[@name='{WRIST}']")
    for field in ("pos", "quat"):
        if wrist.get(field) != donor_wrist.get(field):
            raise ValueError(f"v45 与 v49 腕部的 {field} 不同")
    if wrist.find("joint").attrib != donor_wrist.find("joint").attrib:
        raise ValueError("v45 与 v49 的腕部关节定义不同")

    asset = robot.find("asset")
    for mesh in asset.findall("mesh"):
        mesh.set("file", str((robot_xml.parent / robot.find("compiler").get("meshdir") / mesh.get("file")).resolve()))
    robot.find("compiler").attrib.pop("meshdir")
    for geom in wrist.findall("geom"):
        if geom.get("contype") != "0":
            wrist.remove(geom)
    wrist.remove(wrist.find("inertial"))
    wrist.insert(0, deepcopy(donor_wrist.find("inertial")))
    hand_meshes = set()
    finger_names = []
    for name in HAND:
        part = deepcopy(donor_wrist.find(f"body[@name='{name}']"))
        hand_meshes.update(geom.get("mesh") for geom in part.iter("geom"))
        finger_names.extend(joint.get("name") for joint in part.iter("joint"))
        for geom in part.iter("geom"):
            if geom.get("contype") != "0":
                geom.attrib.update(name=geom.get("mesh") + "_contact", contype="8", conaffinity="31",
                                   friction="0.95 0.01 0.001", condim="4")
        wrist.append(part)
    palm = wrist.find("body[@name='l_palm']")
    ET.SubElement(palm, "geom", name="l_palm_contact", type="mesh", mesh="l_palm",
                  contype="8", conaffinity="31", group="3", friction="0.95 0.01 0.001", condim="4")
    for mesh in donor.find("asset").findall("mesh"):
        if mesh.get("name") in hand_meshes:
            imported = deepcopy(mesh)
            mesh_dir = hand_xml.parent / donor.find("compiler").get("meshdir")
            imported.set("file", str((mesh_dir / mesh.get("file")).resolve()))
            asset.append(imported)

    active = {*ARM, *finger_names}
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
    for name in ARM:
        ET.SubElement(drives, "position", name=name + "_drive", joint=name, kp="300", kv="18",
                      ctrlrange=robot.find(f".//joint[@name='{name}']").get("range"))
    for name in finger_names:
        motor = deepcopy(donor.find(f"actuator/position[@joint='{name}']"))
        motor.attrib.update(kp="9", kv="0.16", forcerange="-1.2 1.2")
        drives.append(motor)
    ET.SubElement(robot, "option", timestep="0.002", integrator="implicitfast", cone="elliptic",
                  iterations="80", noslip_iterations="5")
    head = base.find(".//body[@name='zhead_2_link']")
    ET.SubElement(head, "camera", name=CAMERA, pos="0.18 0.02 0.15",
                  xyaxes="0 -1 0 0.65 0 0.76", fovy="55")
    ET.SubElement(world, "light", pos="0.7 0 3", dir="0 0 -1", directional="true")
    ET.SubElement(world, "geom", name=TABLE, type="box", size="0.32 0.36 0.025",
                  pos=f"0.61 0.13 {TABLE_HEIGHT - 0.025}", rgba="0.65 0.55 0.44 1",
                  contype="16", conaffinity="31")
    bottle = ET.SubElement(world, "body", name=BOTTLE,
                           pos=f"{bottle_xy[0]} {bottle_xy[1]} {TABLE_HEIGHT + BOTTLE_HALF_HEIGHT}")
    ET.SubElement(bottle, "freejoint", name="bottle_free")
    ET.SubElement(bottle, "geom", name=BOTTLE, type="cylinder", mass="0.045",
                  size=f"{BOTTLE_RADIUS} {BOTTLE_HALF_HEIGHT}", rgba="0.8 0.08 0.06 1",
                  friction="0.85 0.01 0.001", contype="16", conaffinity="31", condim="4")
    return robot, tuple(finger_names)


def load_grasp_model(robot_xml, hand_xml, bottle_xy):
    robot, finger_names = grasp_model_xml(robot_xml, hand_xml, bottle_xy)
    spec = mujoco.MjSpec.from_string(ET.tostring(robot, encoding="unicode"))
    spec.visual.global_.offwidth = 640
    spec.visual.global_.offheight = 480
    return spec.compile(), finger_names


def grasp_phases(poses, finger_target, open_target):
    return (
        ("settle", poses[0], open_target, 0.25),
        ("approach", poses[1], open_target, 0.9),
        ("close", poses[1], finger_target, 0.9),
        ("lift", poses[2], finger_target, 1.0),
        ("hold", poses[2], finger_target, HOLD_SECONDS),
    )


class GraspTrial:
    """从腕部位姿求解关节轨迹，并用 MuJoCo 接触判定结果。"""

    def __init__(self, model, fingers):
        self.model = model
        self.data = mujoco.MjData(model)
        self.ik = mujoco.MjData(model)
        self.arm_qpos = np.array([model.joint(name).qposadr.item() for name in ARM])
        self.arm_ctrl = [model.actuator(name + "_drive").id for name in ARM]
        self.finger_ctrl = [model.actuator(name + "_motor").id for name in fingers]
        self.fingers = fingers
        self.finger_max = model.actuator_ctrlrange[self.finger_ctrl, 1]
        self.limits = model.jnt_range[[model.joint(name).id for name in ARM]].T
        self.bottle_geom = model.geom(BOTTLE).id
        self.table_geom = model.geom(TABLE).id
        self.hand_geoms = {geom for geom in range(model.ngeom) if model.geom(geom).name.endswith("_contact")}
        left_arm = model.body("zarm_l1_link").id
        moving = {left_arm}
        for body in range(left_arm + 1, model.nbody):
            if model.body_parentid[body] in moving:
                moving.add(body)
        self.moving_geoms = {g for g in range(model.ngeom) if model.geom_bodyid[g] in moving}
        self.palm = model.geom("l_palm_contact").id

    def finger_targets(self, grip):
        # 拇指保持在已检查的张开位置，另外四指与掌面对握。
        fractions = {"l_thumbCMC": 0.70, "l_thumbMCP": 0.10}
        return self.finger_max * [fractions.get(name, grip) for name in self.fingers]

    def solve(self, target, rotation, initial):
        def residual(qpos):
            self.ik.qpos[self.arm_qpos] = qpos
            mujoco.mj_kinematics(self.model, self.ik)
            wrist = self.ik.body(WRIST)
            position = wrist.xpos - target
            angle = Rotation.from_matrix(rotation.T @ wrist.xmat.reshape(3, 3)).as_rotvec()
            return np.r_[position, 0.15 * angle]

        result = least_squares(residual, np.clip(initial, *self.limits), bounds=self.limits,
                               max_nfev=65, ftol=1e-7)
        return result.x, float(np.linalg.norm(result.fun))

    def contacts(self):
        bottle = set()
        table_hits = False
        self_collisions = set()
        normal = np.zeros(6)
        for index, contact in enumerate(self.data.contact):
            if contact.dist > 0.0005:
                continue
            pair = {contact.geom1, contact.geom2}
            if self.bottle_geom in pair:
                mujoco.mj_contactForce(self.model, self.data, index, normal)
                if normal[0] > 0.01:
                    bottle.update(pair - {self.bottle_geom})
            elif self.table_geom in pair:
                table_hits = table_hits or bool(pair & self.moving_geoms)
            elif pair & self.moving_geoms and contact.dist < -0.002:
                labels = (self.model.geom(g).name or self.model.body(self.model.geom_bodyid[g]).name for g in pair)
                self_collisions.add(tuple(sorted(labels)))
        return bottle, table_hits, self_collisions

    def clearance(self):
        bottle = self.data.body(BOTTLE)
        axis_z = min(1., abs(bottle.xmat[8]))
        bottom = bottle.xpos[2] - axis_z * BOTTLE_HALF_HEIGHT - BOTTLE_RADIUS * np.sqrt(1 - axis_z**2)
        return float(bottom - TABLE_HEIGHT)

    def run(self, poses, finger_target, open_target):
        mujoco.mj_resetData(self.model, self.data)
        finger_qpos = self.model.jnt_qposadr[self.model.actuator_trnid[self.finger_ctrl, 0]]
        self.data.qpos[finger_qpos] = open_target
        self.data.ctrl[self.finger_ctrl] = open_target
        self.data.qpos[self.arm_qpos] = poses[0]
        self.data.ctrl[self.arm_ctrl] = poses[0]
        mujoco.mj_forward(self.model, self.data)
        stages = grasp_phases(poses, finger_target, open_target)
        starting_arm = poses[0]
        starting_fingers = open_target
        outcomes, trajectory = [], []
        for name, arm, goal, seconds in stages:
            lowest = np.inf
            hand_touch = set()
            table_hits = grip_steps = support_steps = 0
            self_collisions = set()
            steps = round(seconds / self.model.opt.timestep)
            for step, fraction in enumerate(np.linspace(0, 1, steps)):
                weight = fraction * fraction * (3 - 2 * fraction)
                self.data.ctrl[self.arm_ctrl] = (1 - weight) * starting_arm + weight * arm
                self.data.ctrl[self.finger_ctrl] = (1 - weight) * starting_fingers + weight * goal
                mujoco.mj_step(self.model, self.data)
                bottle, table_hit, collision = self.contacts()
                table_hits += table_hit
                self_collisions |= collision
                hand_touch |= bottle & self.hand_geoms
                grip_steps += self.palm in bottle and bool((bottle & self.hand_geoms) - {self.palm})
                support_steps += bool(bottle - self.hand_geoms)
                clearance = self.clearance()
                lowest = min(lowest, clearance)
                if step % 20 == 0 or step == steps - 1:
                    trajectory.append({
                        "phase": name, "time_s": round(self.data.time, 3), "clearance_m": round(clearance, 5),
                        "arm_rad": self.data.qpos[self.arm_qpos].round(5).tolist(),
                        "fingers_rad": self.data.qpos[finger_qpos].round(5).tolist(),
                    })
            starting_arm, starting_fingers = arm, goal
            outcomes.append({
                "phase": name, "min_clearance_m": round(float(lowest), 5), "robot_table_steps": table_hits,
                "bottle_xyz_m": self.data.body(BOTTLE).xpos.round(4).tolist(),
                "hand_contact": sorted(self.model.geom(g).name for g in hand_touch),
                "self_collisions": sorted(self_collisions), "steps": steps, "grip_steps": grip_steps,
                "other_support_steps": support_steps,
            })
        return outcomes, trajectory


def grasp_result(outcomes):
    hold = outcomes[-1]
    violations = []
    if hold["min_clearance_m"] < MIN_CLEARANCE_M:
        violations.append("bottle_below_clearance")
    if hold["grip_steps"] != hold["steps"] or hold["other_support_steps"]:
        violations.append("bottle_not_held_by_hand")
    if any(stage["robot_table_steps"] or stage["self_collisions"] for stage in outcomes):
        violations.append("robot_collision")
    return {"success": not violations, "failure_reasons": violations, "hold_clearance_m": hold["min_clearance_m"]}


def wrist_targets(center):
    rotation = np.array([[0., 0., -1.], [0., 1., 0.], [1., 0., 0.]])
    wrist = center - rotation @ WRIST_BOTTLE_OFFSET
    targets = (wrist + rotation @ APPROACH, wrist, wrist + [0, 0, 0.12])
    return rotation, targets


def plan(trial, center):
    rotation, targets = wrist_targets(center)
    rng = np.random.default_rng(45)
    lower, upper = trial.limits
    guesses = [np.clip(np.array([-.8, .1, .2, -1.3, .0, .0, .0]), lower, upper)]
    guesses.extend(rng.uniform(lower, upper, size=(5, len(ARM))))
    best = min((trial.solve(targets[1], rotation, guess) for guess in guesses), key=lambda result: result[1])
    if best[1] > 0.008:
        return None, [best[1]]
    pre = trial.solve(targets[0], rotation, best[0])
    lift = trial.solve(targets[2], rotation, best[0])
    return [pre[0], best[0], lift[0]], [pre[1], best[1], lift[1]]


def locate(observation):
    from cap_harness.contracts import Segmentation
    from cap_harness.geometry import mask_to_point_cloud
    from pipeline.aspire.sim_observe import BASE

    red, green, blue = observation.rgb.astype(np.float32).transpose(2, 0, 1)
    mask = (red > 45) & (red > 1.6 * np.maximum(green, blue))
    if np.count_nonzero(mask) < 100:
        raise ValueError("瓶子掩膜像素不足")
    selection = Segmentation(mask=mask, label=BOTTLE, score=1., camera_name=CAMERA, frame=observation.frame)
    points = mask_to_point_cloud(observation, selection, target_frame=BASE).points
    # 只拟合圆柱侧面，避免瓶顶像素使二维圆拟合偏向图像中的近侧。
    expected_z = TABLE_HEIGHT + BOTTLE_HALF_HEIGHT - BASE_HEIGHT
    side = points[np.abs(points[:, 2] - expected_z) < 0.70 * BOTTLE_HALF_HEIGHT, :2]
    if len(side) < 100:
        raise ValueError("瓶子侧面深度样本不足")
    mean = side.mean(axis=0)
    away = mean - np.asarray(observation.camera_pose.position)[:2]
    first = mean + BOTTLE_RADIUS * away / np.linalg.norm(away)
    estimate = least_squares(lambda xy: np.linalg.norm(side - xy, axis=1) - BOTTLE_RADIUS, first,
                             loss="soft_l1", f_scale=0.002)
    if not estimate.success or np.median(np.abs(estimate.fun)) > 0.008:
        raise ValueError("瓶子侧面圆拟合未达到误差要求")
    return np.r_[estimate.x, expected_z], mask


def evaluate_case(robot_xml, hand_xml, xy, split, index, target, recorder):
    import imageio.v2 as imageio
    from pipeline.aspire.sim_observe import capture

    model, fingers = load_grasp_model(robot_xml, hand_xml, xy)
    trial = GraspTrial(model, fingers)
    mujoco.mj_forward(model, trial.data)
    reference = trial.data.body(BOTTLE).xpos.copy()
    base = trial.data.body("base_link")
    media = recorder.root / "media/keyframes"
    tag = f"{split}-{index + 1}"
    case = {"split": split, "case": index + 1}
    result = {**case, "bottle_xyz_m": reference.tolist(), "success": False}
    with recorder.span("locate_bottle", category="observation", inputs={**case, "source": target}) as span:
        center = reference
        if target == "vision":
            observation, truth = capture(model, trial.data)
            imageio.imwrite(media / f"{tag}-before.png", observation.rgb)
            try:
                center_base, mask = locate(observation)
            except ValueError as error:
                result["failure_reasons"] = [str(error)]
                span.output(result, ok=False)
                return result
            center = base.xpos + base.xmat.reshape(3, 3) @ center_base
            result["mask_iou"] = float(np.count_nonzero(mask & truth) / np.count_nonzero(mask | truth))
            imageio.imwrite(media / f"{tag}-mask.png", mask.astype(np.uint8) * 255)
        result["localization_error_m"] = float(np.linalg.norm(reference - center))
        span.output({"estimate_xyz_m": center.tolist(), **result})
    with recorder.span("plan_left_arm", category="planning", inputs={**case, "target_xyz_m": center.tolist()}) as span:
        poses, errors = plan(trial, center)
        valid_plan = poses is not None and max(errors) <= 0.008
        span.output({"residuals": errors, "arm_waypoints_rad": poses}, ok=valid_plan)
    if not valid_plan:
        result["failure_reasons"] = ["arm_ik_did_not_converge"]
        return result
    with recorder.span("execute_grasp", category="execution", inputs={**case, "hold_s": HOLD_SECONDS}) as span:
        stages, trajectory = trial.run(poses, trial.finger_targets(0.8), trial.finger_targets(0.))
        trajectory_file = f"episode/{tag}-trajectory.json"
        recorder.serializer.dump(recorder.root / trajectory_file, trajectory)
        result.update(grasp_result(stages))
        result["physics_steps"] = sum(stage["steps"] for stage in stages)
        span.output({"stages": stages, "evaluation": result, "trajectory": trajectory_file}, ok=result["success"])
    if target == "vision":
        final, _ = capture(model, trial.data)
        imageio.imwrite(media / f"{tag}-after.png", final.rgb)
    return result


def evaluate(robot_xml, hand_xml, output, target="vision"):
    from cap_harness.artifacts import RunRecorder

    recorder = RunRecorder(
        output_root=output, benchmark="kuavo", suite="mujoco", task_id=0, task_name="bottle-grasp",
        seed=0, max_steps=0, capture_videos=False, init_mode="fixed_base_left_arm",
    )
    results = []
    try:
        for split, cases in CASES.items():
            for index, xy in enumerate(cases):
                case = evaluate_case(robot_xml, hand_xml, xy, split, index, target, recorder)
                print(case, flush=True)
                results.append(case)
        summary = {
            "metric": "bottle_grasp", "target_source": target, "cases": results,
            "hold_s": HOLD_SECONDS, "required_clearance_m": MIN_CLEARANCE_M,
        }
        recorder.finalize(program_ok=True, task_success=all(case["success"] for case in results),
                          termination_reason="program_completed", program_result=summary)
    except BaseException as error:
        recorder.close_incomplete(error)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_xml", type=Path)
    parser.add_argument("--hand", type=Path, required=True)
    parser.add_argument("--target", choices=("vision", "known"), default="vision")
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/grasp"))
    args = parser.parse_args()
    print(evaluate(args.robot_xml.resolve(), args.hand.resolve(), args.output, args.target))


if __name__ == "__main__":
    main()
