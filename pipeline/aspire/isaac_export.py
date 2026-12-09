"""从 Kuavo 的 MuJoCo 抓瓶场景导出可搬运的 Isaac Sim 输入。"""

import argparse
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

from pipeline.aspire.sim_grasp import (
    ARM, BASE_HEIGHT, BOTTLE, CAMERA, CASES, HOLD_SECONDS, MIN_CLEARANCE_M, TABLE, TABLE_HEIGHT,
    GraspTrial, grasp_model_xml, grasp_phases, grasp_result, plan,
)


def numbers(element, attribute):
    return [float(value) for value in element.attrib[attribute].split()]


def export_bundle(robot_xml, hand_xml, upstream, output):
    robot, fingers = grasp_model_xml(robot_xml, hand_xml, CASES["development"][0])
    world = robot.find("worldbody")
    bottle = world.find(f"body[@name='{BOTTLE}']")
    bottle_geom = bottle.find("geom")
    table = world.find(f"geom[@name='{TABLE}']")
    radius, half_height = numbers(bottle_geom, "size")
    joint_names = (*ARM, *fingers)
    task = {
        "task_name": "bottle-grasp",
        "target_source": "known_simulation_pose",
        "joint_names": joint_names,
        "physics_dt_s": float(robot.find("option").attrib["timestep"]),
        "base_height_m": BASE_HEIGHT,
        "camera_name": CAMERA,
        "table": {"top_m": TABLE_HEIGHT, "center_m": numbers(table, "pos"),
                  "half_extents_m": numbers(table, "size"), "rgb": numbers(table, "rgba")[:3]},
        "bottle": {"radius_m": radius, "height_m": 2 * half_height, "mass_kg": float(bottle_geom.attrib["mass"]),
                   "friction": numbers(bottle_geom, "friction")[0], "rgb": numbers(bottle_geom, "rgba")[:3]},
        "grasp_acceptance": {"clearance_m": MIN_CLEARANCE_M, "hold_s": HOLD_SECONDS},
        "cases": [],
    }
    bottle_z = numbers(bottle, "pos")[2]
    for split, locations in CASES.items():
        for index, (x, y) in enumerate(locations, 1):
            bottle.set("pos", f"{x} {y} {bottle_z}")
            model = mujoco.MjModel.from_xml_string(ET.tostring(robot, encoding="unicode"))
            trial = GraspTrial(model, fingers)
            mujoco.mj_forward(model, trial.data)
            center = trial.data.body(BOTTLE).xpos.copy()
            poses, errors = plan(trial, center)
            if poses is None or max(errors) > 0.008:
                raise ValueError(f"{split}-{index} 的逆运动学未达到误差要求：{errors}")
            closed = trial.finger_targets(0.8)
            opened = trial.finger_targets(0.)
            phases = [{"name": name, "positions_rad": np.r_[arm, hand].tolist(), "seconds": duration}
                      for name, arm, hand, duration in grasp_phases(poses, closed, opened)]
            stages, _ = trial.run(poses, closed, opened)
            task["cases"].append({"id": f"{split}-{index}", "bottle_xyz_m": center.tolist(), "phases": phases,
                                  "ik_residuals": errors, "mujoco_reference": grasp_result(stages)})

    output.mkdir(parents=True, exist_ok=False)
    meshes = output / "meshes"
    meshes.mkdir()
    for mesh in robot.findall("asset/mesh"):
        source = Path(mesh.attrib["file"])
        relative = Path("meshes") / (mesh.attrib["name"] + source.suffix)
        shutil.copyfile(source, output / relative)
        mesh.set("file", relative.as_posix())
    world.remove(bottle)
    world.remove(table)
    world.remove(world.find("light"))
    ET.indent(robot)
    ET.ElementTree(robot).write(output / "kuavo.xml", encoding="utf-8", xml_declaration=True)
    (output / "task.json").write_text(json.dumps(task, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("isaac_grasp.py"), output / "isaac_grasp.py")

    recorder = output / "cap_harness"
    recorder.mkdir()
    for name in ("__init__.py", "artifacts.py", "contracts.py", "errors.py"):
        shutil.copyfile(upstream / "src" / "cap_harness" / name, recorder / name)
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(upstream / name, recorder / name)
    return task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_xml", type=Path)
    parser.add_argument("--hand", type=Path, required=True)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    task = export_bundle(args.robot_xml, args.hand, args.upstream, args.output)
    print(json.dumps({case["id"]: case["mujoco_reference"] for case in task["cases"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
