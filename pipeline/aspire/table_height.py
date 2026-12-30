"""体检、预演与规划共用一份桌高估计。Web 导入时不加载 NumPy 或运动学模块。"""

import inspect
from typing import Any


def depth_optics(intr, shape, depth_info):
    """原始深度像素始终使用深度流自己的 K、D。旧档仅在无 CameraInfo 时回退。"""
    from types import SimpleNamespace

    import numpy as np

    if depth_info is None:
        return intr, None
    k = np.asarray(depth_info["K"], dtype=float).reshape(3, 3)
    d = np.asarray(depth_info["D"], dtype=float)
    models = {"plumb_bob": (4, 5), "rational_polynomial": (8,)}
    if (
        shape != (depth_info["height"], depth_info["width"])
        or d.ndim != 1
        or len(d) not in models.get(depth_info.get("model"), ())
        or not np.isfinite(k).all()
        or not np.isfinite(d).all()
        or k[0, 1]
        or k[1, 0]
        or min(k[0, 0], k[1, 1]) <= 0
        or not np.allclose(k[2], [0, 0, 1])
    ):
        raise ValueError("深度相机的图像尺寸、内参或畸变不符")
    return SimpleNamespace(
        fx=float(k[0, 0]),
        fy=float(k[1, 1]),
        cx=float(k[0, 2]),
        cy=float(k[1, 2]),
        width=shape[1],
        height=shape[0],
    ), (k, d) if np.any(d) else None


def depth_points(xs, ys, z, intr, lens):
    """有效的原始深度回波直接反投影，不通过插值补洞。"""
    import numpy as np

    if lens is None:
        return np.stack(
            [(xs - intr.cx) * z / intr.fx, (ys - intr.cy) * z / intr.fy, z], axis=1
        )
    import cv2

    if not len(z):
        return np.empty((0, 3))
    xy = cv2.undistortPoints(np.column_stack((xs, ys)).astype(float), *lens).reshape(
        -1, 2
    )
    if not np.isfinite(xy).all():
        raise ValueError("深度相机无法恢复有效射线")
    return np.column_stack((xy * z[:, None], z))


def estimate_live_table_z(
    depth_m: Any,
    *,
    intr: Any,
    t_c2b: Any,
    depth_scale: float,
    calibrated_table_z_m: float,
    max_abs_delta_m: float = 0.035,
    depth_info: Any = None,
) -> "tuple[float, dict[str, Any]]":
    """从当帧头部深度图实时估计桌面在 base_link 下的真实高度（2 mm 直方图众数峰值抗箱体/地面干扰，带漂移上限门禁）。"""
    import numpy as np

    cal_z = float(calibrated_table_z_m)
    if not np.isfinite(cal_z):
        raise ValueError("缺少有限的标定桌高")
    t_c2b = np.asarray(t_c2b, dtype=float)
    values = [intr.fx, intr.fy, intr.cx, intr.cy, depth_scale, max_abs_delta_m]
    if (
        t_c2b.shape != (4, 4)
        or not np.isfinite(t_c2b).all()
        or not np.isfinite(values).all()
        or min(intr.fx, intr.fy, depth_scale) <= 0
        or max_abs_delta_m < 0
    ):
        raise ValueError("无效相机参数或深度比例")
    h_img, w_img = depth_m.shape
    if (getattr(intr, "width", w_img), getattr(intr, "height", h_img)) != (
        w_img,
        h_img,
    ):
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": "depth_shape_mismatch",
        }
    ys, xs = np.mgrid[0:h_img, 0:w_img]
    d = depth_m.astype(np.float64) * float(depth_scale)
    valid = (d > 0.30) & (d < 1.60)
    if not np.any(valid):
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": "no_valid_depth",
        }

    try:
        intr, lens = depth_optics(intr, depth_m.shape, depth_info)
        pts_c = depth_points(xs[valid], ys[valid], d[valid], intr, lens)
    except (ImportError, KeyError, TypeError, ValueError, OverflowError):
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": "invalid_depth_optics",
        }
    pts_b = np.einsum("ij,nj->ni", t_c2b[:3, :3], pts_c) + t_c2b[:3, 3]
    # 搜索窗口始终跟随标定值对称展开（移除旧的 0.22 m 写死上限，避免标定偏高时搜索区间变空）
    z_lo, z_hi = max(-0.05, cal_z - 0.085), min(0.45, cal_z + 0.085)
    roi = (
        (pts_b[:, 0] > 0.35)
        & (pts_b[:, 0] < 0.72)
        & (np.abs(pts_b[:, 1]) < 0.44)
        & (pts_b[:, 2] >= z_lo)
        & (pts_b[:, 2] <= z_hi)
    )
    zs = pts_b[roi, 2]
    if zs.size < 800:
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": f"too_few_pts({zs.size})",
        }

    bins = np.arange(z_lo, z_hi + 0.002, 0.002)
    hist, edges = np.histogram(zs, bins=bins)
    if hist.size == 0:
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": "empty_hist",
        }
    peak_idx = int(np.argmax(hist))
    peak_z = 0.5 * float(edges[peak_idx] + edges[peak_idx + 1])
    inliers = zs[np.abs(zs - peak_z) <= 0.012]
    if inliers.size < 800:
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": f"weak_peak({inliers.size})",
        }

    live_z = float(np.median(inliers))
    std_m = float(np.std(inliers))
    if std_m > 0.015:
        return cal_z, {
            "live_measured": False,
            "table_z_m": round(cal_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "reason": f"high_std({std_m * 1000:.1f}mm)",
        }

    delta_m = live_z - cal_z
    delta_mm = round(delta_m * 1000.0, 1)
    outside = not -0.25 <= live_z <= 0.35
    drift = abs(delta_m) > float(max_abs_delta_m)
    if outside or drift:
        reason = "outside_base_height_range" if outside else "drift_exceeds_limit"
        return cal_z, {
            "live_measured": False,
            "drift_rejected": drift,
            "outside_base_height_range": outside,
            "table_z_m": round(cal_z, 5),
            "measured_table_z_m": round(live_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "delta_mm": delta_mm,
            "inliers": int(inliers.size),
            "std_mm": round(std_m * 1000.0, 2),
            "reason": f"{reason}({delta_mm:+.1f}mm, measured={live_z:.4f}m)",
        }

    return live_z, {
        "live_measured": True,
        "table_z_m": round(live_z, 5),
        "calibrated_table_z_m": round(cal_z, 5),
        "delta_mm": delta_mm,
        "inliers": int(inliers.size),
        "std_mm": round(std_m * 1000.0, 2),
    }


# 通过已有 SSH 体检脚本内嵌，远端 Python 3.8 无需安装本仓库。
TABLE_HEIGHT_SOURCE = (
    "from typing import Any\n"
    + inspect.getsource(depth_optics)
    + inspect.getsource(depth_points)
    + inspect.getsource(estimate_live_table_z)
    + "\n"
)
