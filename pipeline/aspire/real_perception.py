"""面向 Kuavo 4 Pro 真机 Sim2Real 的 RGB-D 感知与 3D 几何反投影模块（离线可测，不依赖机器人在线）。

职责：
1. 相机外参：按 Kuavo v45 头部 (yaw, pitch) 运动学或手眼标定矩阵给出 `camera_optical -> base_link` 4×4 变换；
   支持实机倒装头相机（`head_rotation_180=True`）的像素坐标系对齐。
2. 深度反投影：将 2D 实例掩码 + 深度图（米或毫米 uint16）+ 相机内参反投影到 `base_link` 点云，
   并裁剪至桌面有效工作空间，过滤 RealSense 边缘飞点。
3. 可插拔分割后端：
   - `CalibratedColorSegmenter`：无需外网/GPU 服务的轻量 HSV+RGB 颜色分割器（适配橙色泡棉方块与浅棕纸盒）；
   - `HttpOpenVocabSegmenter`：面向 Grounded-SAM2 / SAM3 等开放词汇分割 HTTP 服务的标准适配器。
4. 稳健 3D 几何估计：基于分位数裁剪（默认 10%–90%）输出物体中心、尺寸与顶部高度，
   直接对接 ASPIRE 控制程序的 `get_object_geometry` 接口。
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Protocol
from urllib import request as urllib_request

import numpy as np


BASE_FRAME = "base_link"

# Kuavo v45 头部相机相对 base_link 的默认名义装配（来源于 biped_s45.xml + 实机 D435i 安装方向）
# 上真机前应通过手眼标定覆盖为实测 4×4 矩阵。
DEFAULT_HEAD_MOUNT_POS_BASE = np.array([0.08, 0.0, 0.56], dtype=np.float64)
DEFAULT_HEAD_CAMERA_OFFSET_IN_HEAD = np.array([0.10, 0.0, 0.08], dtype=np.float64)
DEFAULT_HEAD_TILT_DEG = 37.0  # 相对水平面下俯角度

# 桌面有效工作空间 ROI（base_link 坐标系，米）
DEFAULT_WORKSPACE_BOUNDS = (
    (0.15, 0.95),   # x：机身前方桌面范围
    (-0.65, 0.65),  # y：左右双臂可达宽度
    (-0.20, 0.85),  # z：桌面附近到抬升上限
)


@dataclass(frozen=True)
class CameraIntrinsics:
    """针孔相机内参。"""

    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int

    def as_matrix(self) -> np.ndarray:
        return np.array(
            [
                [float(self.fx), 0.0, float(self.cx)],
                [0.0, float(self.fy), float(self.cy)],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

    @classmethod
    def from_matrix(cls, mat: np.ndarray, width: int, height: int) -> "CameraIntrinsics":
        m = np.asarray(mat, dtype=np.float64)
        if m.shape != (3, 3):
            raise ValueError(f"相机内参必须为 3×3 矩阵，收到 {m.shape}")
        return cls(
            fx=float(m[0, 0]),
            fy=float(m[1, 1]),
            cx=float(m[0, 2]),
            cy=float(m[1, 2]),
            width=int(width),
            height=int(height),
        )


@dataclass(frozen=True)
class DetectedObject3D:
    """在 base_link 下估计出的物体 3D 几何信息。"""

    name: str
    frame: str
    center: np.ndarray        # (3,)
    size_xyz: np.ndarray      # (3,)
    bbox_min: np.ndarray      # (3,)
    bbox_max: np.ndarray      # (3,)
    top_z: float
    point_count: int
    confidence: float
    mask_pixels: int

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "frame": self.frame,
            "center": [round(float(v), 4) for v in self.center],
            "size_xyz": [round(float(v), 4) for v in self.size_xyz],
            "bbox_min": [round(float(v), 4) for v in self.bbox_min],
            "bbox_max": [round(float(v), 4) for v in self.bbox_max],
            "top_z": round(float(self.top_z), 4),
            "point_count": int(self.point_count),
            "confidence": round(float(self.confidence), 4),
            "mask_pixels": int(self.mask_pixels),
        }


class ObjectSegmenter(Protocol):
    """2D 实例分割后端协议：输入 RGB 图与文本提示，返回 (bool mask, confidence)。"""

    def segment(self, rgb: np.ndarray, prompt: str) -> tuple[np.ndarray, float]:
        ...


def _rot_y(rad: float) -> np.ndarray:
    c, s = math.cos(rad), math.sin(rad)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def _rot_z(rad: float) -> np.ndarray:
    c, s = math.cos(rad), math.sin(rad)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def kuavo_head_camera_to_base(
    head_yaw_rad: float = 0.0,
    head_pitch_rad: float = 0.0,
    *,
    head_mount_pos: np.ndarray = DEFAULT_HEAD_MOUNT_POS_BASE,
    cam_offset_in_head: np.ndarray = DEFAULT_HEAD_CAMERA_OFFSET_IN_HEAD,
    base_tilt_deg: float = DEFAULT_HEAD_TILT_DEG,
    head_rotation_180: bool = False,
) -> np.ndarray:
    """计算 Kuavo 头部相机光学坐标系 (`+Z` 前、`+X` 右、`+Y` 下) 到 `base_link` 的 4×4 齐次变换。

    - `base_link`: `+X` 前、`+Y` 左、`+Z` 上。
    - `head_rotation_180=True`：当实机头相机倒装且输入图像尚未做 180° 翻转时，绕光轴旋转 180° 对齐像素方向。
    """
    r_head = _rot_z(float(head_yaw_rad)) @ _rot_y(float(head_pitch_rad) + math.radians(base_tilt_deg))
    # 相机光学坐标系到机器人前(+X)/左(+Y)/上(+Z)基座坐标系的固定轴映射：
    # cam +Z -> +X, cam +X -> -Y, cam +Y -> -Z
    r_opt_to_robot = np.array(
        [
            [0.0, 0.0, 1.0],
            [-1.0, 0.0, 0.0],
            [0.0, -1.0, 0.0],
        ],
        dtype=np.float64,
    )
    if head_rotation_180:
        r_opt_to_robot = r_opt_to_robot @ np.diag([-1.0, -1.0, 1.0])

    t = np.eye(4, dtype=np.float64)
    t[:3, :3] = r_head @ r_opt_to_robot
    t[:3, 3] = np.asarray(head_mount_pos, dtype=np.float64) + r_head @ np.asarray(
        cam_offset_in_head, dtype=np.float64
    )
    return t


def align_camera_extrinsics_to_table_plane(
    depth: np.ndarray,
    table_mask: np.ndarray,
    intrinsics: CameraIntrinsics | np.ndarray,
    raw_camera_to_base: np.ndarray,
    *,
    depth_scale: float = 0.001,
    min_depth_m: float = 0.25,
    max_depth_m: float = 2.0,
    min_points: int = 100,
    ransac_threshold_m: float = 0.010,
    ransac_iters: int = 80,
    max_plane_rms_mm: float = 15.0,
    min_pitch_down_deg: float | None = 10.0,
    max_pitch_down_deg: float | None = 85.0,
    max_correction_angle_deg: float | None = 75.0,
) -> tuple[np.ndarray, dict]:
    """用水平桌面深度点云的法向量校正线上 TF 的相机俯仰/横滚偏差（不动原厂 TF 节点）。

    实机（2026-12-10）核验发现线上 `/head_camera_calibrated_mount` 下俯角比真实相机少约 +45.7°；
    本函数先用确定性 RANSAC 剔除桌沿立面或桌面杂物离群点，再用内点 SVD 拟合水平桌面在相机光学
    坐标系中的法向量，将 `raw_camera_to_base` 旋转至与 `base_link +Z` 严格垂直，同时保留相机
    原点位置与水平航向角，并对平面残差与校正后俯角做硬性合理性检查。
    """
    t_raw = np.asarray(raw_camera_to_base, dtype=np.float64).copy()
    if t_raw.shape != (4, 4) or not np.all(np.isfinite(t_raw)):
        raise ValueError("raw_camera_to_base 必须为有限 4×4 齐次矩阵")

    depth_m = np.asarray(depth, dtype=np.float64) * float(depth_scale)
    mask = np.asarray(table_mask, dtype=bool)
    if depth_m.ndim != 2 or mask.shape != depth_m.shape:
        raise ValueError(f"depth {depth_m.shape} 与 table_mask {mask.shape} 尺寸不匹配")

    if isinstance(intrinsics, CameraIntrinsics):
        fx, fy, cx, cy = intrinsics.fx, intrinsics.fy, intrinsics.cx, intrinsics.cy
    else:
        k = np.asarray(intrinsics, dtype=np.float64)
        fx, fy, cx, cy = float(k[0, 0]), float(k[1, 1]), float(k[0, 2]), float(k[1, 2])

    valid = mask & np.isfinite(depth_m) & (depth_m >= min_depth_m) & (depth_m <= max_depth_m)
    ys, xs = np.nonzero(valid)
    if xs.size < min_points:
        raise RuntimeError(f"桌面有效深度点不足：{xs.size} < {min_points}")

    z = depth_m[ys, xs]
    pts_opt = np.stack([(xs.astype(np.float64) - cx) * z / fx, (ys.astype(np.float64) - cy) * z / fy, z], axis=1)

    # 确定性 RANSAC：过滤掉意外落入 ROI 的桌沿立面或杂物离群点
    inlier_pts = pts_opt
    if ransac_iters > 0 and pts_opt.shape[0] >= max(min_points, 12):
        rng = np.random.default_rng(42)
        if pts_opt.shape[0] > 4000:
            sub_idx = rng.choice(pts_opt.shape[0], size=4000, replace=False)
            pts_sub = pts_opt[sub_idx]
        else:
            pts_sub = pts_opt
        n_sub = pts_sub.shape[0]
        best_count = -1
        best_model: tuple[np.ndarray, float] | None = None
        for _ in range(int(ransac_iters)):
            tri = pts_sub[rng.choice(n_sub, size=3, replace=False)]
            n_cand = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            norm = float(np.linalg.norm(n_cand))
            if norm < 1e-6:
                continue
            n_cand = n_cand / norm
            d_cand = -float(np.dot(n_cand, tri[0]))
            residual = np.einsum("ij,j->i", pts_sub, n_cand) + d_cand
            cnt = int(np.count_nonzero(np.abs(residual) <= ransac_threshold_m))
            if cnt > best_count:
                best_count = cnt
                best_model = (n_cand, d_cand)
        if best_model is not None:
            n_cand, d_cand = best_model
            inlier_mask = np.abs(np.einsum("ij,j->i", pts_opt, n_cand) + d_cand) <= ransac_threshold_m
            if int(np.count_nonzero(inlier_mask)) >= min_points:
                inlier_pts = pts_opt[inlier_mask]

    mean_p = inlier_pts.mean(axis=0)
    _, _, vt = np.linalg.svd(inlier_pts - mean_p, full_matrices=False)
    n_opt = vt[-1]
    # 相机只能看到水平桌面的上表面：在相机光学坐标系中，法向量必须朝向相机原点（即与视线向量 mean_p 呈钝角）
    if float(np.dot(n_opt, mean_p)) > 0.0:
        n_opt = -n_opt
    n_base_raw = t_raw[:3, :3] @ n_opt
    n_base_raw = n_base_raw / max(1e-12, float(np.linalg.norm(n_base_raw)))

    target_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    axis = np.cross(n_base_raw, target_z)
    axis_norm = float(np.linalg.norm(axis))
    angle = math.acos(max(-1.0, min(1.0, float(np.dot(n_base_raw, target_z)))))
    if axis_norm > 1e-8 and angle > 1e-6:
        k_hat = axis / axis_norm
        kx = np.array(
            [
                [0.0, -k_hat[2], k_hat[1]],
                [k_hat[2], 0.0, -k_hat[0]],
                [-k_hat[1], k_hat[0], 0.0],
            ],
            dtype=np.float64,
        )
        r_align = np.eye(3) + math.sin(angle) * kx + (1.0 - math.cos(angle)) * (kx @ kx)
    else:
        r_align = np.eye(3)

    t_corr = t_raw.copy()
    t_corr[:3, :3] = r_align @ t_raw[:3, :3]

    plane_residuals = np.einsum("ij,j->i", inlier_pts - mean_p, n_opt)
    plane_rms_mm = float(np.sqrt(np.mean(plane_residuals**2))) * 1000.0
    correction_angle_deg = math.degrees(angle)
    corrected_pitch_down_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(-t_corr[2, 2])))))
    if plane_rms_mm > max_plane_rms_mm:
        raise RuntimeError(
            f"桌面平面拟合残差过大：{plane_rms_mm:.2f} mm > {max_plane_rms_mm:.1f} mm（请检查 table_mask 是否混入立面/物体）"
        )
    if max_correction_angle_deg is not None and correction_angle_deg > max_correction_angle_deg:
        raise RuntimeError(
            f"桌面法向校正角过大：{correction_angle_deg:.2f}° > {max_correction_angle_deg:.1f}°（疑似误拟合立面而非水平桌面）"
        )
    if min_pitch_down_deg is not None and corrected_pitch_down_deg < min_pitch_down_deg:
        raise RuntimeError(
            f"校正后相机下俯角异常：{corrected_pitch_down_deg:.2f}° < {min_pitch_down_deg:.1f}°（疑似误拟合立面而非水平桌面）"
        )
    if max_pitch_down_deg is not None and corrected_pitch_down_deg > max_pitch_down_deg:
        raise RuntimeError(
            f"校正后相机下俯角异常：{corrected_pitch_down_deg:.2f}° > {max_pitch_down_deg:.1f}°"
        )

    pts_base_corr = np.einsum("ij,nj->ni", t_corr[:3, :3], inlier_pts) + t_corr[:3, 3]
    info = {
        "table_points": int(inlier_pts.shape[0]),
        "total_points": int(pts_opt.shape[0]),
        "inlier_ratio": round(float(inlier_pts.shape[0]) / max(1, int(pts_opt.shape[0])), 3),
        "correction_angle_deg": round(correction_angle_deg, 2),
        "raw_pitch_down_deg": round(math.degrees(math.asin(max(-1.0, min(1.0, float(-t_raw[2, 2]))))), 2),
        "corrected_pitch_down_deg": round(corrected_pitch_down_deg, 2),
        "plane_rms_mm": round(plane_rms_mm, 2),
        "table_z_base_m": round(float(np.median(pts_base_corr[:, 2])), 4),
    }
    return t_corr, info


def load_camera_calibration_full(path: Path) -> tuple[CameraIntrinsics, np.ndarray, dict]:
    """从 JSON 手眼标定文件加载内参、`camera_to_base` 外参及扩展元数据（如 `depth_scale`、`table_z_base_m`）。"""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    intr = CameraIntrinsics(
        fx=float(payload["fx"]),
        fy=float(payload["fy"]),
        cx=float(payload["cx"]),
        cy=float(payload["cy"]),
        width=int(payload["width"]),
        height=int(payload["height"]),
    )
    ext = np.asarray(payload["camera_to_base"], dtype=np.float64)
    if ext.shape != (4, 4) or not np.all(np.isfinite(ext)):
        raise ValueError("camera_to_base 必须为有限 4×4 齐次矩阵")
    meta = {
        "depth_scale": float(payload.get("depth_scale", 1.0)),
        "table_z_base_m": float(payload["table_z_base_m"]) if "table_z_base_m" in payload else None,
        "pitch_down_deg": float(payload["pitch_down_deg"]) if "pitch_down_deg" in payload else None,
        "yaw_deg": float(payload["yaw_deg"]) if "yaw_deg" in payload else None,
        "roll_deg": float(payload["roll_deg"]) if "roll_deg" in payload else None,
        "method": payload.get("method"),
    }
    # 透传现场已保存的参考值。老文件缺字段时仍交给原有兼容路径处理。
    for key in ("head_rad", "trusted_table_z_m", "worktable_height_m", "approved_for_execution"):
        if payload.get(key) is not None:
            meta[key] = payload[key]
    return intr, ext, meta


def load_camera_calibration(path: Path) -> tuple[CameraIntrinsics, np.ndarray]:
    """从 JSON 手眼标定文件加载相机内参与 `camera_to_base` 4×4 外参矩阵。"""
    intr, ext, _ = load_camera_calibration_full(path)
    return intr, ext


def depth_mask_to_base_points(
    depth: np.ndarray,
    mask: np.ndarray,
    intrinsics: CameraIntrinsics | np.ndarray,
    camera_to_base: np.ndarray,
    *,
    depth_scale: float = 1.0,
    min_depth_m: float = 0.15,
    max_depth_m: float = 2.0,
    workspace_bounds: tuple[tuple[float, float], tuple[float, float], tuple[float, float]] | None = DEFAULT_WORKSPACE_BOUNDS,
) -> np.ndarray:
    """将掩码区域内的有效深度像素反投影至 `base_link` 3D 点云 `(N, 3)`。"""
    depth_arr = np.asarray(depth, dtype=np.float64) * float(depth_scale)
    mask_arr = np.asarray(mask, dtype=bool)
    if depth_arr.ndim != 2 or mask_arr.shape != depth_arr.shape:
        raise ValueError(f"depth {depth_arr.shape} 与 mask {mask_arr.shape} 尺寸不匹配")

    if isinstance(intrinsics, CameraIntrinsics):
        fx, fy, cx, cy = intrinsics.fx, intrinsics.fy, intrinsics.cx, intrinsics.cy
    else:
        k = np.asarray(intrinsics, dtype=np.float64)
        if k.shape != (3, 3):
            raise ValueError(f"内参矩阵必须为 3×3，收到 {k.shape}")
        fx, fy, cx, cy = float(k[0, 0]), float(k[1, 1]), float(k[0, 2]), float(k[1, 2])
    if fx <= 0 or fy <= 0:
        raise ValueError("相机焦距 fx/fy 必须为正数")

    t_c2b = np.asarray(camera_to_base, dtype=np.float64)
    if t_c2b.shape != (4, 4) or not np.all(np.isfinite(t_c2b)):
        raise ValueError("camera_to_base 必须为有限 4×4 齐次矩阵")

    valid = mask_arr & np.isfinite(depth_arr) & (depth_arr >= min_depth_m) & (depth_arr <= max_depth_m)
    ys, xs = np.nonzero(valid)
    if xs.size == 0:
        return np.zeros((0, 3), dtype=np.float64)

    z = depth_arr[ys, xs]
    x_opt = (xs.astype(np.float64) - cx) * z / fx
    y_opt = (ys.astype(np.float64) - cy) * z / fy
    pts_opt = np.stack([x_opt, y_opt, z], axis=1)
    pts_base = np.einsum("ij,nj->ni", t_c2b[:3, :3], pts_opt) + t_c2b[:3, 3]

    if workspace_bounds is not None:
        (x0, x1), (y0, y1), (z0, z1) = workspace_bounds
        keep = (
            (pts_base[:, 0] >= x0) & (pts_base[:, 0] <= x1)
            & (pts_base[:, 1] >= y0) & (pts_base[:, 1] <= y1)
            & (pts_base[:, 2] >= z0) & (pts_base[:, 2] <= z1)
        )
        pts_base = pts_base[keep]
    return pts_base


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.max() > 1.0:
        arr = arr / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    h = np.zeros_like(cmax)
    nz = delta > 1e-6
    r_max = nz & (cmax == r)
    g_max = nz & (cmax == g)
    b_max = nz & (cmax == b)
    h[r_max] = (60.0 * (((g[r_max] - b[r_max]) / delta[r_max]) % 6.0))
    h[g_max] = (60.0 * (((b[g_max] - r[g_max]) / delta[g_max]) + 2.0))
    h[b_max] = (60.0 * (((r[b_max] - g[b_max]) / delta[b_max]) + 4.0))
    s = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)
    return h, s, cmax


class CalibratedColorSegmenter:
    """面向「橙色泡棉方块 / 浅棕纸盒」的离线颜色分割器（无需外部模型服务）。"""

    def segment(self, rgb: np.ndarray, prompt: str) -> tuple[np.ndarray, float]:
        arr = np.asarray(rgb)
        if arr.ndim != 3 or arr.shape[2] != 3:
            raise ValueError(f"rgb 必须为 (H, W, 3)，收到 {arr.shape}")
        h, s, v = _rgb_to_hsv(arr)
        key = prompt.strip().lower()
        if any(tok in key for tok in ("foam", "block", "cube", "orange", "方块", "泡棉")):
            # 橙色泡棉方块：兼容近端强顶光泛白（S >= 0.31）与侧影暗面（V >= 0.30）
            mask = (h >= 6.0) & (h <= 42.0) & (s >= 0.31) & (v >= 0.30)
        elif any(tok in key for tok in ("box", "cardboard", "bin", "纸盒", "盒")):
            # 浅棕瓦楞纸盒：H in [20°, 50°], 中低饱和度 S in [0.18, 0.52], V in [0.28, 0.85]
            mask = (h >= 20.0) & (h <= 50.0) & (s >= 0.18) & (s <= 0.52) & (v >= 0.28) & (v <= 0.85)
        else:
            raise ValueError(f"CalibratedColorSegmenter 暂不支持提示词：{prompt!r}")

        pixels = int(mask.sum())
        conf = min(1.0, pixels / 400.0) if pixels >= 20 else 0.0
        return mask, float(conf)


class HttpOpenVocabSegmenter:
    """开放词汇分割 HTTP 适配器（可接 Grounded-SAM2 / Florence2-SAM / SAM3 服务端）。"""

    def __init__(self, endpoint_url: str, *, timeout_s: float = 3.0) -> None:
        if not endpoint_url.startswith(("http://", "https://")):
            raise ValueError(f"无效的分割服务地址：{endpoint_url}")
        self.endpoint_url = endpoint_url
        self.timeout_s = float(timeout_s)

    def segment(self, rgb: np.ndarray, prompt: str) -> tuple[np.ndarray, float]:
        import base64
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.fromarray(np.asarray(rgb, dtype=np.uint8)).save(buf, format="PNG")
        payload = json.dumps(
            {
                "prompt": prompt,
                "image_png_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
            }
        ).encode("utf-8")
        req = urllib_request.Request(
            self.endpoint_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib_request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        mask = np.asarray(data["mask"], dtype=bool)
        if mask.shape != rgb.shape[:2]:
            raise RuntimeError(f"服务端返回 mask 尺寸 {mask.shape} 与输入图像 {rgb.shape[:2]} 不一致")
        return mask, float(data.get("confidence", 1.0))


class RealScenePerception:
    """将真机 RGB-D 观测转换为 ASPIRE 控制程序所需的 `base_link` 3D 物体几何。"""

    def __init__(
        self,
        segmenter: ObjectSegmenter | None = None,
        *,
        min_points: int = 20,
        quantile_trim: float = 0.10,
        workspace_bounds: tuple[tuple[float, float], tuple[float, float], tuple[float, float]] | None = DEFAULT_WORKSPACE_BOUNDS,
    ) -> None:
        self.segmenter = segmenter or CalibratedColorSegmenter()
        self.min_points = int(min_points)
        self.quantile_trim = float(quantile_trim)
        self.workspace_bounds = workspace_bounds

    def locate_object(
        self,
        rgb: np.ndarray,
        depth: np.ndarray,
        intrinsics: CameraIntrinsics | np.ndarray,
        camera_to_base: np.ndarray,
        prompt: str,
        *,
        depth_scale: float = 1.0,
        surface_ray_offset_m: float = 0.0,
    ) -> DetectedObject3D:
        mask, conf = self.segmenter.segment(rgb, prompt)
        pts = depth_mask_to_base_points(
            depth,
            mask,
            intrinsics,
            camera_to_base,
            depth_scale=depth_scale,
            workspace_bounds=self.workspace_bounds,
        )
        if pts.shape[0] < self.min_points:
            raise RuntimeError(
                f"未检测到足够有效的 3D 物体点云：{prompt!r}（mask={int(mask.sum())}px, valid_pts={pts.shape[0]} < {self.min_points}）"
            )

        q_lo = max(0.0, min(0.25, self.quantile_trim))
        q_hi = 1.0 - q_lo
        lo = np.quantile(pts, q_lo, axis=0)
        hi = np.quantile(pts, q_hi, axis=0)
        inliers = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
        if inliers.shape[0] < max(5, self.min_points // 4):
            inliers = pts

        bbox_min = inliers.min(axis=0)
        bbox_max = inliers.max(axis=0)
        center = np.median(inliers, axis=0)
        if float(surface_ray_offset_m) != 0.0:
            cam_origin = np.asarray(camera_to_base, dtype=np.float64)[:3, 3]
            ray = center - cam_origin
            ray_norm = float(np.linalg.norm(ray))
            if ray_norm > 1e-6:
                center = center + float(surface_ray_offset_m) * (ray / ray_norm)
        size_xyz = np.maximum(bbox_max - bbox_min, 1e-3)
        top_z = float(np.quantile(inliers[:, 2], 0.95))
        return DetectedObject3D(
            name=prompt,
            frame=BASE_FRAME,
            center=center,
            size_xyz=size_xyz,
            bbox_min=bbox_min,
            bbox_max=bbox_max,
            top_z=top_z,
            point_count=int(inliers.shape[0]),
            confidence=float(conf),
            mask_pixels=int(mask.sum()),
        )
