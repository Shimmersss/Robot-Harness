"""方块入盒的头部 RGB-D 感知与离线帧存取。无需仿真器、模型或网络。"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


def _points(mask, depth, k, transform):
    rows, cols = np.nonzero(mask & np.isfinite(depth) & (depth > 0.0))
    z = depth[rows, cols]
    camera = np.column_stack(((cols - k[0, 2]) * z / k[0, 0], (rows - k[1, 2]) * z / k[1, 1], z))
    # 逐点乘 3×3 旋转，避免对小矩阵使用依赖 BLAS 的乘法。
    return np.einsum("ij,nj->ni", transform[:3, :3], camera) + transform[:3, 3]


def _trim(points):
    low, high = np.percentile(points, [2, 98], axis=0)
    keep = np.all((points >= low) & (points <= high), axis=1)
    return points[keep] if np.count_nonzero(keep) >= 10 else points


def _block_center(points):
    # 手指遮挡时，可见点只够判断高度，不能用来重新对准抓取中心。
    if len(points) < 12:
        return None
    pts = _trim(points)
    top_z = float(np.percentile(pts[:, 2], 95))
    top = pts[pts[:, 2] >= top_z - 0.012]
    xy = np.median((top if len(top) >= 15 else pts)[:, :2], axis=0)
    lo, hi = np.percentile(pts[:, :2], [4, 96], axis=0)
    # 采用任务的泡棉块尺寸先验，边长仍由可见表面估算。
    half = np.clip(np.median(hi - lo), 0.046, 0.068) * 0.5
    return [*xy.tolist(), float(top_z - half)]


def _box_geometry(points):
    if len(points) < 100:
        return None, None, None
    pts = _trim(points)
    floor, rim = np.percentile(pts[:, 2], [3, 97])
    # 俯视很陡时盒底占满画面，盒沿只剩一圈细线，会被上面的分位数滤掉。
    counts, bins = np.histogram(points[:, 2], bins=np.arange(rim + 0.025, rim + 0.2, 0.005))
    if len(layers := np.flatnonzero(counts >= 40)):
        top = points[(points[:, 2] >= bins[layers[-1]] - 0.005) & (points[:, 2] <= bins[layers[-1] + 1])]
        rim, pts = np.median(top[:, 2]), top
    edge = pts[pts[:, 2] >= rim - 0.025]
    if len(edge) < 20:
        return None, None, None
    lo, hi = np.percentile(edge[:, :2], [2, 98], axis=0)
    center = [*((lo + hi) * 0.5).tolist(), float((floor + rim) * 0.5)]
    return center, float(rim), (hi - lo).tolist()


def analyze_rgbd(rgb, depth_m, intrinsics, base_from_camera) -> dict:
    """输入配准的 RGB、米制光轴深度、3×3 内参、光学系到基座的 4×4 齐次矩阵。"""
    rgb = np.asarray(rgb)
    depth = np.asarray(depth_m, dtype=np.float64)
    k = np.asarray(intrinsics, dtype=np.float64)
    t = np.asarray(base_from_camera, dtype=np.float64)
    if depth.ndim != 2 or rgb.shape != (*depth.shape, 3) or rgb.dtype != np.uint8:
        raise ValueError("需要与深度图对齐的 uint8 RGB 图像")
    if k.shape != (3, 3) or not np.isfinite(k).all() or min(k[0, 0], k[1, 1]) <= 0:
        raise ValueError("相机内参无效")
    if (t.shape != (4, 4) or not np.isfinite(t).all()
            or not np.allclose(t[3], (0, 0, 0, 1))
            or not np.allclose(t[:3, :3].T @ t[:3, :3], np.eye(3), atol=1e-4)
            or np.linalg.det(t[:3, :3]) < 0):
        raise ValueError("相机外参无效")

    # 与 KuavoBoxEnv 的橙色泡棉、牛皮纸颜色描述一致。两种目标来自同一帧。
    r, g, b = rgb.astype(np.int16).transpose(2, 0, 1)
    orange = (r > 155) & (g > 55) & (g < 155) & (b < 75) & (r - g > 55) & (g - b > 25)
    brown = ((r > 125) & (r < 225) & (g > 90) & (g < 185) & (b > 35) & (b < 115)
             & (r - g >= 15) & (r - g <= 55) & (g - b >= 25))
    block = _points(orange, depth, k, t)
    box = _points(brown, depth, k, t)
    center, rim_z, span = _box_geometry(box)
    return {
        "block_xyz": _block_center(block),
        "block_pixels": len(block),
        "box_xyz": center,
        "box_pixels": len(box),
        "rim_z": rim_z,
        "box_span_xy": span,
    }


@dataclass
class RGBDFrame:
    rgb: np.ndarray
    depth_m: np.ndarray
    intrinsics: np.ndarray
    base_from_camera: np.ndarray

    def analyze(self) -> dict:
        return analyze_rgbd(self.rgb, self.depth_m, self.intrinsics, self.base_from_camera)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for value in (self.rgb, self.depth_m, self.intrinsics, self.base_from_camera):
            array = np.asarray(value)
            digest.update(str((array.shape, array.dtype.str)).encode())
            digest.update(array.tobytes())
        return digest.hexdigest()

    def save(self, folder: Path, index: int) -> dict:
        key = f"frame_{index + 1:03d}"
        image, depth = folder / f"{key}.png", folder / f"{key}.npz"
        with image.open("xb") as f:
            Image.fromarray(self.rgb).save(f, format="PNG")
        with depth.open("xb") as f:
            np.savez_compressed(f, depth_m=self.depth_m, intrinsics=self.intrinsics,
                                base_from_camera=self.base_from_camera)
        return {"image": image.name, "depth": depth.name, "frame_sha256": self.fingerprint()}


def replay_episode(record_dir: Path | str) -> dict:
    """只读重算每帧感知，核对原记录。历史动作和验收结果不会重新执行。"""
    folder = Path(record_dir)
    record = json.loads((folder / "episode.json").read_text(encoding="utf-8"))
    if record.get("schema") != "aspire.feedback.v3" or not record.get("trace"):
        raise ValueError("无可回放的视觉闭环记录")
    frames = []
    for index, saved in enumerate(record["trace"]):
        key = f"frame_{index + 1:03d}"
        # 仅读固定顺序的本级文件，不把 JSON 中的路径传给打开操作。
        image, depth = folder / f"{key}.png", folder / f"{key}.npz"
        if (image.is_symlink() or depth.is_symlink() or saved.get("image") != image.name
                or saved.get("depth") != depth.name):
            raise ValueError(f"第 {index + 1} 帧的文件名与序号不符")
        with Image.open(image) as im, np.load(depth, allow_pickle=False) as data:
            frame = RGBDFrame(np.asarray(im.convert("RGB")), data["depth_m"],
                              data["intrinsics"], data["base_from_camera"])
        current = frame.analyze()
        same = saved.get("frame_sha256") == frame.fingerprint()
        for field, value in current.items():
            original = saved.get(field)
            if value is None or original is None:
                same = same and original is value and field in saved
            else:
                same = same and np.allclose(value, original, rtol=0.0, atol=1e-7)
        frames.append({**saved, **current, "matched": bool(same)})
    mismatch = [i for i, frame in enumerate(frames) if not frame["matched"]]
    return {"ok": not mismatch, "frame_count": len(frames), "mismatches": mismatch, "trace": frames}
