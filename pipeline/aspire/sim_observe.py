"""用乐聚 v45 MuJoCo 模型验证 ASPIRE 的 RGB-D 观测与点云接口。"""

import argparse
from functools import cache
import os
from pathlib import Path

import imageio.v2 as imageio
import mujoco
import numpy as np

from cap_harness.artifacts import RunRecorder
from cap_harness.contracts import CameraObservation, Segmentation
from cap_harness.geometry import mask_to_point_cloud, matrix_to_pose

WIDTH, HEIGHT = 640, 480
BASE = "base_link"
CAMERA = "head_cam_h"
BOTTLE = "test_bottle"
BOTTLE_POSITION = np.array([0.65, 0.02, 0.86])
BOTTLE_RADIUS, BOTTLE_HALF_HEIGHT = 0.032, 0.10
ARM_JOINTS = {
    side: tuple(f"zarm_{side[0]}{index}_joint" for index in range(1, 8))
    for side in ("left", "right")
}


def build_scene(scene, bottle_position=BOTTLE_POSITION, bottle_color=(0.8, 0.08, 0.06, 1)):
    spec = mujoco.MjSpec.from_file(str(scene))
    spec.visual.global_.offwidth = WIDTH
    spec.visual.global_.offheight = HEIGHT
    head = spec.body("zhead_2_link")
    # 在仿真头部安装一台朝前下方的相机，使用仿真内参和外参。
    head.add_camera(
        name=CAMERA, pos=[0.18, 0.02, 0.15], xyaxes=[0, -1, 0, 0.65, 0, 0.76],
        fovy=55,
    )
    spec.worldbody.add_geom(
        name="test_table", type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[0.67, 0, 0.73], size=[0.25, 0.36, 0.03], rgba=[0.65, 0.55, 0.44, 1],
    )
    spec.worldbody.add_geom(
        name=BOTTLE, type=mujoco.mjtGeom.mjGEOM_CYLINDER, pos=bottle_position,
        size=[BOTTLE_RADIUS, BOTTLE_HALF_HEIGHT, 0], rgba=bottle_color,
    )
    model = spec.compile()
    data = mujoco.MjData(model)
    mujoco.mj_resetDataKeyframe(model, data, model.key("home").id)
    mujoco.mj_forward(model, data)
    return model, data


@cache
def software_egl_device():
    from OpenGL import EGL
    from OpenGL.EGL.EXT.device_enumeration import eglQueryDevicesEXT
    from OpenGL.EGL.EXT.device_query import eglQueryDeviceStringEXT

    count = EGL.EGLint()
    if eglQueryDevicesEXT(0, None, count) and count.value:
        devices = (EGL.EGLDeviceEXT * count.value)()
        if eglQueryDevicesEXT(len(devices), devices, count):
            for index, device in enumerate(devices[:count.value]):
                extensions = eglQueryDeviceStringEXT(device, EGL.EGL_EXTENSIONS) or b""
                if b"EGL_MESA_device_software" in extensions.split():
                    return str(index)
    raise RuntimeError("未找到可用的 Mesa EGL 软件渲染设备")


def capture(model, data):
    # MuJoCo 默认尝试 EGL 设备列表的首项，必须显式选择 Mesa 软件设备。
    if os.environ.get("MUJOCO_GL") == "egl" and os.environ.get("LIBGL_ALWAYS_SOFTWARE") == "1":
        os.environ["MUJOCO_EGL_DEVICE_ID"] = software_egl_device()
    with mujoco.Renderer(model, height=HEIGHT, width=WIDTH) as renderer:
        renderer.update_scene(data, camera=CAMERA)
        rgb = renderer.render()
        renderer.enable_depth_rendering()
        depth = renderer.render()
        renderer.enable_segmentation_rendering()
        segmentation = renderer.render()

    camera = data.cam(CAMERA)
    base = data.body(BASE)
    base_from_world = base.xmat.reshape(3, 3).T
    optical_to_gl = np.diag([1, -1, -1])
    transform = np.eye(4)
    transform[:3, :3] = base_from_world @ camera.xmat.reshape(3, 3) @ optical_to_gl
    transform[:3, 3] = base_from_world @ (camera.xpos - base.xpos)
    focal = HEIGHT / (2 * np.tan(np.deg2rad(model.cam(CAMERA).fovy.item()) / 2))
    intrinsics = np.array([[focal, 0, (WIDTH - 1) / 2], [0, focal, (HEIGHT - 1) / 2], [0, 0, 1]])
    observation = CameraObservation(
        rgb=rgb, depth_m=depth, intrinsics=intrinsics, frame=f"{CAMERA}_optical",
        camera_pose=matrix_to_pose(transform, frame=BASE), timestamp_s=data.time,
    )
    bottle_id = model.geom(BOTTLE).id
    mask = (segmentation[..., 0] == bottle_id) & (segmentation[..., 1] == mujoco.mjtObj.mjOBJ_GEOM)
    return observation, mask


def check_projection(model, data, observation, mask):
    selection = Segmentation(mask=mask, label=BOTTLE, score=1.0, camera_name=CAMERA, frame=observation.frame)
    cloud = mask_to_point_cloud(observation, selection, target_frame=BASE)
    # 用模型圆柱的表面检查 ASPIRE 点云，侧壁与上下圆面各自计算距离。
    base = data.body(BASE)
    center = base.xmat.reshape(3, 3).T @ (data.geom(BOTTLE).xpos - base.xpos)
    local = cloud.points - center
    radius = np.linalg.norm(local[:, :2], axis=1)
    height = np.abs(local[:, 2])
    side = np.hypot(radius - BOTTLE_RADIUS, np.maximum(height - BOTTLE_HALF_HEIGHT, 0))
    cap = np.hypot(height - BOTTLE_HALF_HEIGHT, np.maximum(radius - BOTTLE_RADIUS, 0))
    p95 = float(np.percentile(np.minimum(side, cap), 95))
    if len(cloud.points) < 100 or p95 > 0.005:
        raise RuntimeError(f"瓶子点云投影检查失败：{len(cloud.points)} 点，P95 {p95:.4f} 米")
    return cloud.points, {
        "points": len(cloud.points), "surface_error_p95_m": p95, "frame": cloud.frame,
        "bottle_geom": model.geom(BOTTLE).name,
    }


def record_observation(scene, output):
    model, data = build_scene(scene)
    recorder = RunRecorder(
        output_root=output, benchmark="kuavo", suite="mujoco", task_id=0,
        task_name="rgbd-observation", seed=0, max_steps=0, camera_width=WIDTH,
        camera_height=HEIGHT, capture_videos=False, init_mode="mujoco_home",
    )
    try:
        with recorder.span("capture_rgbd", category="observation", inputs={"scene": scene.name}) as span:
            observation, mask = capture(model, data)
            media = Path("media/keyframes")
            imageio.imwrite(recorder.root / media / "head-rgb.png", observation.rgb)
            imageio.imwrite(recorder.root / media / "bottle-mask.png", mask.astype(np.uint8) * 255)
            np.save(recorder.root / media / "head-depth-m.npy", observation.depth_m, allow_pickle=False)
            near, far = 0.5, 2.0
            intensity = np.clip((far - observation.depth_m) / (far - near), 0, 1)
            imageio.imwrite(recorder.root / media / "head-depth.png", (intensity * 255).astype(np.uint8))
            span.output({
                "camera": observation,
                "arm_joints_rad": {
                    arm: {name: data.joint(name).qpos.item() for name in names}
                    for arm, names in ARM_JOINTS.items()
                },
                "hand_joints_available": False,
            })
        with recorder.span("mask_to_point_cloud", category="validation", inputs={"mask_source": "mujoco_geom_id"}) as span:
            points, result = check_projection(model, data, observation, mask)
            recorder.serializer.dump(recorder.root / media / "bottle-cloud.json", {
                "points": points.round(6).tolist(), "frame": result["frame"],
            })
            span.output(result)
        recorder.finalize(
            program_ok=True, task_success=None, termination_reason="program_completed",
            program_result=result,
        )
    except BaseException as exc:
        recorder.close_incomplete(exc)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="乐聚 biped_s45 的 xml/scene.xml")
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/sim"))
    args = parser.parse_args()
    print(record_observation(args.scene.resolve(), args.output))


if __name__ == "__main__":
    main()
