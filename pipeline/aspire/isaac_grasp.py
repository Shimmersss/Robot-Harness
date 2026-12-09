"""在 Isaac Sim 中复用 Kuavo 抓瓶场景和 ASPIRE 运行记录。"""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

PHYSICS_PATH = "/World/Physics"
TABLE_PATH = "/World/Table"
BOTTLE_PATH = "/World/Bottle"
ROBOT_PATH = "/World/Kuavo"
REPLAY_CAMERA_PATH = "/World/ReplayCamera"
VIDEO_SIZE = (640, 480)
VIDEO_FPS = 12


def make_scene(task, case, path):
    from pxr import Gf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade

    stage = Usd.Stage.CreateNew(str(path))
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    physics = UsdPhysics.Scene.Define(stage, PHYSICS_PATH)
    physics.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    physics.CreateGravityMagnitudeAttr(9.81)
    light = UsdLux.DistantLight.Define(stage, "/World/Light")
    light.CreateIntensityAttr(500)
    camera = UsdGeom.Camera.Define(stage, REPLAY_CAMERA_PATH)
    camera.CreateFocalLengthAttr(24)
    view = Gf.Matrix4d(1).SetLookAt(Gf.Vec3d(1.35, 1.25, 1.62), Gf.Vec3d(0.27, 0.25, 1.08), Gf.Vec3d(0, 0, 1))
    camera.AddTransformOp().Set(view.GetInverse())

    table = UsdGeom.Cube.Define(stage, TABLE_PATH)
    table.CreateSizeAttr(2)
    table.AddTranslateOp().Set(Gf.Vec3d(*task["table"]["center_m"]))
    table.AddScaleOp().Set(Gf.Vec3f(*task["table"]["half_extents_m"]))
    table.CreateDisplayColorAttr([Gf.Vec3f(*task["table"]["rgb"])])
    UsdPhysics.CollisionAPI.Apply(table.GetPrim())

    bottle_spec = task["bottle"]
    bottle = UsdGeom.Cylinder.Define(stage, BOTTLE_PATH)
    bottle.CreateAxisAttr(UsdGeom.Tokens.z)
    bottle.CreateRadiusAttr(bottle_spec["radius_m"])
    bottle.CreateHeightAttr(bottle_spec["height_m"])
    bottle.AddTranslateOp().Set(Gf.Vec3d(*case["bottle_xyz_m"]))
    bottle.CreateDisplayColorAttr([Gf.Vec3f(*bottle_spec["rgb"])])
    UsdPhysics.CollisionAPI.Apply(bottle.GetPrim())
    UsdPhysics.RigidBodyAPI.Apply(bottle.GetPrim())
    UsdPhysics.MassAPI.Apply(bottle.GetPrim()).CreateMassAttr(bottle_spec["mass_kg"])

    material = UsdShade.Material.Define(stage, "/World/BottleContact")
    friction = UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    friction.CreateStaticFrictionAttr(bottle_spec["friction"])
    friction.CreateDynamicFrictionAttr(bottle_spec["friction"])
    UsdShade.MaterialBindingAPI.Apply(bottle.GetPrim()).Bind(material, materialPurpose="physics")
    stage.GetRootLayer().Save()
    return stage


def preflight(bundle, output, task, cases):
    import mujoco
    from pxr import Usd, UsdGeom, UsdPhysics
    from cap_harness.artifacts import RunRecorder

    model = mujoco.MjModel.from_xml_path(str(bundle / "kuavo.xml"))
    assert model.nq == model.nv == model.nu == len(task["joint_names"])
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    assert np.allclose(data.body("base_link").xpos, [0, 0, task["base_height_m"]])
    assert model.camera(task["camera_name"]).id >= 0
    joints = [model.joint(name).id for name in task["joint_names"]]
    lower, upper = model.jnt_range[joints].T
    for case in cases:
        for phase in case["phases"]:
            targets = np.asarray(phase["positions_rad"])
            assert targets.shape == lower.shape and np.all((targets >= lower) & (targets <= upper))
        path = output / (case["id"] + ".usda")
        make_scene(task, case, path)
        stage = Usd.Stage.Open(str(path))
        assert UsdGeom.Camera.Get(stage, REPLAY_CAMERA_PATH).GetFocalLengthAttr().Get() == 24
        table_prim = stage.GetPrimAtPath(TABLE_PATH)
        bottle_prim = stage.GetPrimAtPath(BOTTLE_PATH)
        table_top = task["table"]["center_m"][2] + task["table"]["half_extents_m"][2]
        assert math.isclose(table_top, task["table"]["top_m"])
        assert table_prim.HasAPI(UsdPhysics.CollisionAPI)
        assert bottle_prim.HasAPI(UsdPhysics.RigidBodyAPI) and bottle_prim.HasAPI(UsdPhysics.CollisionAPI)
        assert math.isclose(UsdPhysics.MassAPI(bottle_prim).GetMassAttr().Get(), task["bottle"]["mass_kg"], rel_tol=1e-6)
        assert np.allclose(UsdGeom.Xformable(bottle_prim).GetLocalTransformation().ExtractTranslation(),
                           case["bottle_xyz_m"])
    report = {"metric": "isaac_preflight", "joint_count": model.nq, "mesh_count": model.nmesh,
              "openusd_version": Usd.GetVersion(), "case_ids": [case["id"] for case in cases]}
    recorder = RunRecorder(output_root=output, benchmark="kuavo", suite="isaacsim", task_id=0,
                           task_name=task["task_name"], seed=0, max_steps=0, capture_videos=False,
                           init_mode="cpu_preflight")
    with recorder.span("validate_isaac_inputs", category="setup", inputs={"cases": report["case_ids"]}) as span:
        span.output(report)
    recorder.finalize(program_ok=True, task_success=None, termination_reason="program_completed", program_result=report)
    return {**report, "aspire_run": str(recorder.root)}


def bottle_clearance(task, point, quaternion):
    # PhysX 返回 wxyz。圆柱轴的世界 z 分量决定瓶底的最低高度。
    axis_z = min(1., abs(1 - 2 * (quaternion[1]**2 + quaternion[2]**2)))
    spec = task["bottle"]
    below_center = spec["height_m"] / 2 * axis_z + spec["radius_m"] * math.sqrt(1 - axis_z**2)
    return float(point[2] - below_center - task["table"]["top_m"])


class ReplayVideo:
    """从 Isaac Sim 的侧视相机抓帧，再写入浏览器可播放的 MP4。"""

    def __init__(self, directory):
        import omni.replicator.core as rep

        self.rep = rep
        self.directory = directory
        self.directory.mkdir()
        self.frames = 0
        rep.orchestrator.set_capture_on_play(False)
        self.product = rep.create.render_product(REPLAY_CAMERA_PATH, VIDEO_SIZE)
        self.rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        self.rgb.attach([self.product])

    def capture(self, time_s):
        if time_s < self.frames / VIDEO_FPS:
            return
        import imageio.v2 as imageio

        self.rep.orchestrator.step(rt_subframes=1, delta_time=0., pause_timeline=False)
        frame = np.asarray(self.rgb.get_data())
        if frame.shape[:2] != VIDEO_SIZE[::-1] or frame.ndim != 3 or frame.shape[2] not in (3, 4):
            raise RuntimeError(f"Isaac Sim 返回了尺寸异常的 RGB 帧：{frame.shape}")
        imageio.imwrite(self.directory / f"{self.frames:04d}.png", frame[..., :3])
        self.frames += 1

    def finish(self, recorder):
        relative = "media/videos/isaac-replay.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-framerate", str(VIDEO_FPS), "-i", str(self.directory / "%04d.png"),
             "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
             str(recorder.root / relative)],
            check=True, timeout=15,
        )
        return {"path": relative, "camera": REPLAY_CAMERA_PATH, "fps": VIDEO_FPS, "frames": self.frames}

    def close(self):
        self.rgb.detach([self.product])
        self.product.destroy()


def replay(stage, task, case, recorder, video=None):
    from isaacsim.core.api import World
    from isaacsim.core.prims import Articulation, RigidPrim
    from pxr import Usd, UsdPhysics

    root = stage.GetPrimAtPath(ROBOT_PATH)
    paths = [str(prim.GetPath()) for prim in Usd.PrimRange(root)
             if prim.HasAPI(UsdPhysics.ArticulationRootAPI)]
    if len(paths) != 1:
        raise RuntimeError(f"需要一个 Kuavo articulation，发现 {paths}")

    dt = task["physics_dt_s"]
    world = World(physics_dt=dt, rendering_dt=dt, physics_prim_path=PHYSICS_PATH, set_defaults=False)
    robot = world.scene.add(Articulation(paths[0], name="kuavo", reset_xform_properties=False))
    bottle = world.scene.add(RigidPrim(BOTTLE_PATH, name="bottle", reset_xform_properties=False,
                                      prepare_contact_sensors=False))
    world.reset()
    names = task["joint_names"]
    if set(robot.dof_names) != set(names):
        raise RuntimeError(f"Isaac 关节名与任务不符：{robot.dof_names}")
    indices = np.array([robot.dof_names.index(name) for name in names], dtype=np.int32)

    initial = np.array([case["phases"][0]["positions_rad"]], dtype=np.float32)
    robot.set_joint_positions(initial, joint_indices=indices)
    if video is not None:
        video.capture(0.)
    previous = initial
    trajectory = []
    time_s = 0.
    results = []
    for phase in case["phases"]:
        goal = np.array([phase["positions_rad"]], dtype=np.float32)
        steps = round(phase["seconds"] / dt)
        minimum = math.inf
        with recorder.span(phase["name"], category="execution", inputs=phase) as span:
            for step, fraction in enumerate(np.linspace(0., 1., steps)):
                weight = fraction * fraction * (3 - 2 * fraction)
                target = (1 - weight) * previous + weight * goal
                robot.set_joint_position_targets(target, joint_indices=indices)
                world.step(render=False)
                time_s += dt
                points, quaternions = bottle.get_world_poses()
                actual = robot.get_joint_positions(joint_indices=indices)
                if not np.isfinite(np.r_[points[0], quaternions[0], actual[0]]).all():
                    raise ValueError("PhysX 步进出现非有限值")
                clearance = bottle_clearance(task, points[0], quaternions[0])
                minimum = min(minimum, clearance)
                if video is not None:
                    video.capture(time_s)
                if step % 20 == 0 or step == steps - 1:
                    trajectory.append({"phase": phase["name"], "time_s": round(time_s, 3),
                                       "clearance_m": clearance, "bottle_xyz_m": points[0].tolist(),
                                       "joint_positions_rad": actual[0].tolist(),
                                       "joint_targets_rad": target[0].tolist()})
            result = {"phase": phase["name"], "steps": steps, "min_clearance_m": minimum,
                      "final_joint_error_rad": float(np.max(np.abs(actual - goal))),
                      "bottle_xyz_m": points[0].tolist()}
            span.output(result)
        results.append(result)
        previous = goal
    recorder.serializer.dump(recorder.root / "episode/trajectory.json", trajectory)
    hold = results[-1]["min_clearance_m"]
    return {"metric": "isaac_replay", "case_id": case["id"], "target_source": task["target_source"], "phases": results,
            "hold_clearance_m": hold, "clearance_met": hold >= task["grasp_acceptance"]["clearance_m"]}


def run_isaac(bundle, output, task, case, record_video):
    from cap_harness.artifacts import RunRecorder

    dt = task["physics_dt_s"]
    recorder = RunRecorder(output_root=output, benchmark="kuavo", suite="isaacsim", task_id=0,
                           task_name=task["task_name"], seed=0, control_frequency_hz=1 / dt,
                           max_steps=sum(round(p["seconds"] / dt) for p in case["phases"]), capture_videos=False,
                           init_mode="fixed_base_left_arm_known_pose")
    print(f"ASPIRE run: {recorder.root}", flush=True)
    app = None
    video = None
    try:
        from isaacsim import SimulationApp

        cli_args = sys.argv
        try:
            sys.argv = [cli_args[0], "--portable-root", str(output / "kit")]
            app = SimulationApp({"headless": True, "disable_viewport_updates": not record_video,
                                 "width": VIDEO_SIZE[0], "height": VIDEO_SIZE[1], "fast_shutdown": True})
        finally:
            sys.argv = cli_args
        import omni.usd
        from isaacsim.core.utils.extensions import enable_extension
        from pxr import Usd, UsdGeom

        for extension in ("isaacsim.asset.importer.mjcf", "isaacsim.core.api", "isaacsim.core.prims"):
            enable_extension(extension)
        app.update()
        from isaacsim.asset.importer.mjcf import MJCFImporter, MJCFImporterConfig

        with recorder.span("import_kuavo", category="setup", inputs={"mjcf": "kuavo.xml"}) as span:
            model_dir = output / "model"
            model_dir.mkdir()
            config = MJCFImporterConfig(mjcf_path=str(bundle / "kuavo.xml"), usd_path=str(model_dir),
                                        import_scene=False, fix_base=True, allow_self_collision=True, merge_mesh=False)
            robot_usd = MJCFImporter().import_mjcf(config)
            imported = Usd.Stage.Open(robot_usd)
            if not imported or not imported.GetDefaultPrim():
                raise RuntimeError("导入的 Kuavo USD 缺少默认根 prim")
            scene_path = output / "scene.usda"
            stage = make_scene(task, case, scene_path)
            asset = Path(robot_usd).relative_to(output).as_posix()
            stage.OverridePrim(ROBOT_PATH).GetReferences().AddReference("./" + asset)
            stage.GetRootLayer().Save()
            if not omni.usd.get_context().open_stage(str(scene_path)):
                raise RuntimeError(f"Isaac Sim 无法打开 {scene_path}")
            stage = omni.usd.get_context().get_stage()
            robot = stage.GetPrimAtPath(ROBOT_PATH)
            bases = [prim for prim in Usd.PrimRange(robot) if prim.GetName() == "base_link"]
            if len(bases) != 1:
                raise RuntimeError("导入的 Kuavo USD 缺少唯一的 base_link")
            base_xyz = UsdGeom.Xformable(bases[0]).ComputeLocalToWorldTransform(Usd.TimeCode.Default()).ExtractTranslation()
            if not np.allclose(base_xyz, [0, 0, task["base_height_m"]], atol=1e-4):
                raise RuntimeError(f"Isaac Sim 中 base_link 初始位置与 MJCF 不同：{base_xyz}")
            span.output({"robot_usd": asset, "scene": scene_path.name, "base_xyz_m": list(base_xyz)})
        if record_video:
            enable_extension("omni.replicator.core")
            app.update()
            video = ReplayVideo(output / "rgb")
        result = replay(stage, task, case, recorder, video=video)
        if video is not None:
            result["video"] = video.finish(recorder)
            video.close()
            video = None
        # 达到净空后仍需检查手指、掌面及其他接触对象。
        recorder.finalize(program_ok=True, task_success=None if result["clearance_met"] else False,
                          termination_reason="program_completed",
                          program_result=result)
        return {**result, "aspire_run": str(recorder.root)}
    except BaseException as error:
        recorder.close_incomplete(error)
        raise
    finally:
        try:
            if video is not None:
                video.close()
        finally:
            if app is not None:
                app.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", action="store_true", help="启动 Isaac Sim，需先确认共享显卡可用")
    parser.add_argument("--case", help="回放单个场景，默认 development-1")
    parser.add_argument("--record-video", action="store_true", help="捕获 Isaac Sim 侧视 RGB 回放")
    args = parser.parse_args()
    if args.record_video and not args.run:
        parser.error("--record-video 需与 --run 同用")
    bundle = args.bundle.resolve()
    output = args.output.resolve()
    task = json.loads((bundle / "task.json").read_text(encoding="utf-8"))
    case_id = args.case or ("development-1" if args.run else None)
    cases = [case for case in task["cases"] if not case_id or case["id"] == case_id]
    if not cases:
        parser.error(f"场景不存在：{case_id}")
    output.mkdir(parents=True, exist_ok=False)
    if args.run:
        for variable, folder in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"),
                                 ("XDG_CONFIG_HOME", "config"), ("TMPDIR", "tmp")):
            path = output / folder
            path.mkdir()
            os.environ[variable] = str(path)
        result = run_isaac(bundle, output, task, cases[0], args.record_video)
    else:
        result = preflight(bundle, output, task, cases)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
