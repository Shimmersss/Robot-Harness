"""实机工作台。只读采集可用头部测绘值，控制路径仍须使用正式手眼标定。"""

import inspect
import json
from pathlib import Path
from pipeline.aspire.table_height import depth_optics, depth_points

PROFILE_NAME = "worktable.json"


def read_worktable(camera_file):
    path = Path(camera_file).with_name(PROFILE_NAME)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("height_m") != 0.760:
        raise ValueError("当前工作台应为实测离地 760 mm 的桌面")
    return data


def collect_table_tf(ros):
    """只订阅本轮需要的三条变换，最后按已校时的关节时刻选取。"""
    import collections
    import threading
    from tf2_msgs.msg import TFMessage

    history = {
        k: collections.deque(maxlen=400)
        for k in ("base_link", "zhead_1_link", "zhead_2_link")
    }
    lock = threading.Lock()

    def callback(msg):
        with lock:
            for tf in msg.transforms:
                key = tf.child_frame_id.lstrip("/")
                if key in history:
                    v, q = tf.transform.translation, tf.transform.rotation
                    history[key].append(
                        [
                            tf.header.stamp.to_sec(),
                            [v.x, v.y, v.z],
                            [q.x, q.y, q.z, q.w],
                            tf.header.frame_id.lstrip("/"),
                        ]
                    )

    sub = ros.Subscriber("/tf", TFMessage, callback, queue_size=64)

    def finish(stamp):
        sub.unregister()
        with lock:
            return {
                k: min(rows, key=lambda row: abs(row[0] - stamp))
                for k, rows in history.items()
                if rows and stamp
            }

    return finish


def table_transforms(samples, stamp):
    """返回去除平面位移、偏航后的机身位姿和当前头关节到基座的变换。"""
    import numpy as np

    def transform(child, parent):
        when, pos, quat, frame = samples[child]
        if (
            frame != parent
            or not np.isfinite([when, stamp, *pos, *quat]).all()
            or stamp <= 0
            or abs(when - stamp) > 0.1
            or abs(np.linalg.norm(quat) - 1) > 1e-4
        ):
            raise ValueError("缺少与本帧匹配的机身或头部位姿")
        x, y, z, w = np.asarray(quat) / np.linalg.norm(quat)
        mat = np.eye(4)
        mat[:3, :3] = [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
        mat[:3, 3] = pos
        return mat

    level = transform("base_link", "odom")
    yaw = np.arctan2(level[1, 0], level[0, 0])
    c, s = np.cos(yaw), np.sin(yaw)
    level[:2, :3] = np.array([[c, s], [-s, c]]) @ level[:2, :3]
    level[:2, 3] = 0
    head = transform("zhead_1_link", "base_link") @ transform(
        "zhead_2_link", "zhead_1_link"
    )
    return level, head


def table_surface_mask(shape, profile):
    """固定机位裸桌区域。排除拍摄参考帧里的盒、板、方块和圆筒。"""
    import numpy as np

    if list(shape) != profile["depth_shape"]:
        raise ValueError("桌面采样区与深度图尺寸不一致")
    v, u = np.indices(shape)
    mask = np.ones(shape, dtype=bool)
    corners = profile["surface_uv"]
    if len(corners) != 4:
        raise ValueError("桌面区域应有四个角")
    for (x, y), (a, b) in zip(corners, corners[1:] + corners[:1]):
        mask &= (a - x) * (v - y) >= (b - y) * (u - x)
    for x, y, a, b in profile["exclude_uv"]:
        mask[y:b, x:a] = False
    return mask


def table_fit_region(points):
    """测高与标定共用的水平范围。深度桌面有轻微弯曲，两处须取同一段。"""
    x, y = points[:, 0], points[:, 1]
    return (x > 0.35) & (x < 0.72) & (abs(y) < 0.44)


def plane_height(plane, x, y):
    a, b, c, d = plane
    return -(a * x + b * y + d) / c


def table_envelope(plane):
    """只接收一个标量的保护逻辑取整个规划工作区的最高点。"""
    return max(plane_height(plane, x, y) for x in (0.24, 0.72) for y in (-0.44, 0.44))


def measure_worktable(
    depth_m,
    *,
    depth_info,
    profile,
    level,
    camera_to_base,
    scale,
    calibrated_z=None,
    max_delta=0.035,
):
    """在重力坐标系对尺量值做独立校验，按当帧姿态返回实际基座系平面。"""
    import numpy as np

    def reject(reason):
        raise ValueError(reason)

    if profile["height_m"] != 0.760 or depth_info is None:
        reject("未识别工作台或缺少深度内参")
    level = np.asarray(level, dtype=float)
    camera_to_base = np.asarray(camera_to_base, dtype=float)
    for mat in (level, camera_to_base):
        if (
            mat.shape != (4, 4)
            or not np.isfinite(mat).all()
            or not np.allclose(mat[3], [0, 0, 0, 1])
            or not np.allclose(mat[:3, :3].T @ mat[:3, :3], np.eye(3), atol=1e-6)
            or np.linalg.det(mat[:3, :3]) <= 0
        ):
            reject("工作台坐标变换无效")
    if not (0.90 <= scale <= 1.15 and 0 <= max_delta <= 0.035 and level[2, 2] > 0):
        reject("深度比例、姿态或漂移上限无效")
    depth = np.asarray(depth_m, dtype=float) * scale
    intr, lens = depth_optics(None, depth.shape, depth_info)
    mask = table_surface_mask(depth.shape, profile)
    y, x = np.nonzero(mask & (depth > 0.30) & (depth < 1.60))
    pc = depth_points(x, y, depth[y, x], intr, lens)
    tc = level @ camera_to_base
    pts = np.einsum("ij,nj->ni", tc[:3, :3], pc) + tc[:3, 3]
    x, y, z = pts.T
    ref = profile["height_m"]
    support = pts[table_fit_region(pts) & (abs(z - ref) < 0.085)]
    bins, edges = np.histogram(support[:, 2], bins=85, range=(ref - 0.085, ref + 0.085))
    peak = edges[bins.argmax()] + 0.001
    support = support[np.abs(support[:, 2] - peak) <= 0.012]
    for step in range(3):
        if len(support) < 800:
            reject("裸桌有效深度不足")
        x, y, z = support.T
        X = np.column_stack((x, y, np.ones(len(z))))
        coeff, _, rank, _ = np.linalg.lstsq(X, z, rcond=None)
        if rank != 3:
            reject("桌面采样点不能确定平面")
        residual = z - np.einsum("ij,j->i", X, coeff)
        if step < 2:
            mad = np.median(abs(residual - np.median(residual)))
            support = support[abs(residual) <= max(0.003, 3 * 1.4826 * mad)]
    tilt = float(np.degrees(np.arctan(np.linalg.norm(coeff[:2]))))
    std = float(np.std(residual))
    if not (tilt <= 1 and std <= 0.010):
        reject("桌面相对重力倾角或平面残差超限")
    normal = np.r_[-coeff[:2], 1.0, -coeff[2]]
    base = level.T @ normal / np.linalg.norm(normal[:3])
    if base[2] <= 0:
        reject("桌面法向异常")
    anchor = float(plane_height(base, 0.5, 0))
    measured = float(np.median(z))
    trusted = level.T @ np.array([0.0, 0.0, 1.0, -ref])
    reference = float(plane_height(trusted, 0.5, 0))
    if abs(measured - ref) > max_delta or abs(anchor - reference) > 0.030:
        reject("实测桌高与卷尺或机身参考不一致")
    if calibrated_z is not None and not abs(anchor - float(calibrated_z)) <= max_delta:
        reject("桌面相对标定漂移超限")
    return dict(
        live_measured=True,
        table_z_m=anchor,
        calibrated_table_z_m=reference if calibrated_z is None else float(calibrated_z),
        height_m=measured,
        reference_height_m=ref,
        delta_mm=1000
        * (anchor - (reference if calibrated_z is None else float(calibrated_z))),
        std_mm=std * 1000,
        tilt_to_gravity_deg=tilt,
        inliers=len(z),
        base_plane=base.tolist(),
        upper_z_m=float(table_envelope(base)),
        trusted_upper_z_m=float(table_envelope(trusted)),
    )


def observed_worktable(
    depth_m,
    profile,
    timing,
    transforms,
    info,
    camera=None,
    scale=1.0,
    calibrated_z=None,
):
    if not timing.get("ok"):
        raise ValueError("工作台画面与关节时序未通过")
    level, head = table_transforms(transforms, timing["joint_stamp"])
    if camera is None:
        camera = head @ profile["survey_head_from_camera"]
    measured = measure_worktable(
        depth_m,
        depth_info=info,
        profile=profile,
        level=level,
        camera_to_base=camera,
        scale=scale,
        calibrated_z=calibrated_z,
    )
    measured["survey_only"] = calibrated_z is None
    return measured


WORKTABLE_SOURCE = "\n".join(
    inspect.getsource(f)
    for f in (
        collect_table_tf,
        table_transforms,
        table_surface_mask,
        table_fit_region,
        plane_height,
        table_envelope,
        measure_worktable,
        observed_worktable,
    )
)


def planning_table(depth_m, *, intr, t_c2b, camera_file, meta, telemetry):
    """两条实机规划路径共用。测绘值不充当已经验收的控制外参。"""
    from pipeline.aspire.table_height import estimate_live_table_z

    profile = read_worktable(camera_file)
    z = meta.get("table_z_base_m")
    scale = float(meta.get("depth_scale", 1.0))
    if profile is None:
        return estimate_live_table_z(
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=scale,
            calibrated_table_z_m=float(z) if z is not None else 0.0884,
            depth_info=telemetry.get("depth_info"),
        )
    if (
        meta.get("worktable_height_m") != profile["height_m"]
        or z is None
        or meta.get("approved_for_execution") is False
    ):
        raise ValueError("当前低桌缺少对应手眼标定，不能使用旧桌或测绘外参")
    result = observed_worktable(
        depth_m,
        profile,
        telemetry["camera_timing"],
        telemetry["table_tf"],
        telemetry["depth_info"],
        camera=t_c2b,
        scale=scale,
        calibrated_z=z,
    )
    # 旧原语只接受一个标量，取工作区高侧，并保留独立高度下限。
    return max(result["upper_z_m"], result["trusted_upper_z_m"] - 0.015), result
