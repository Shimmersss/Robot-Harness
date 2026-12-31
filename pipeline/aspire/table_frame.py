"""ASPIRE 离线桌面坐标系。根据当前机身姿态和实量高度建系，不读写真机标定。"""

from dataclasses import dataclass

import numpy as np

from pipeline.aspire.table_height import depth_optics, depth_points


def _rigid(value):
    t = np.array(value, dtype=float)
    if (
        t.shape != (4, 4)
        or not np.isfinite(t).all()
        or not np.allclose(t[3], [0, 0, 0, 1])
        or not np.allclose(t[:3, :3].T @ t[:3, :3], np.eye(3), atol=1e-6)
        or np.linalg.det(t[:3, :3]) < 0
    ):
        raise ValueError("需要有效的刚体变换")
    return t


@dataclass(frozen=True)
class TableFrame:
    """x 沿机身前向水平投影，y 向左，z 为离桌竖直高度。地面零点须与里程计一致。"""

    level_from_base: np.ndarray
    height_m: float

    def __post_init__(self):
        level = _rigid(self.level_from_base)
        height = float(self.height_m)
        if not np.isfinite(height) or height <= 0:
            raise ValueError("需要实量的地面到桌面上表面高度（米）")
        if level[2, 2] <= 0 or np.hypot(level[0, 0], level[1, 0]) < 1e-8:
            raise ValueError("机身前向或竖直方向无效")
        yaw = np.arctan2(level[1, 0], level[0, 0])
        c, s = np.cos(yaw), np.sin(yaw)
        level[:2, :3] = np.array([[c, s], [-s, c]]) @ level[:2, :3]
        level[:2, 3] = 0
        level.setflags(write=False)
        object.__setattr__(self, "level_from_base", level)
        object.__setattr__(self, "height_m", height)

    @property
    def table_from_base(self):
        pose = self.level_from_base.copy()
        pose[2, 3] -= self.height_m
        return pose

    def to_table(self, xyz_base):
        t = self.table_from_base
        return np.einsum("ij,...j->...i", t[:3, :3], xyz_base) + t[:3, 3]

    def to_base(self, xyz_table):
        t = self.table_from_base
        return np.einsum("ji,...j->...i", t[:3, :3], np.asarray(xyz_table) - t[:3, 3])

    def base_z_at(self, x_base, y_base, above_m=0.0):
        """给定基座系 x、y，求离桌竖直高度为 above_m 的局部 z。"""
        a, b, c, d = self.table_from_base[2]
        return (above_m - d - a * x_base - b * y_base) / c

    def check_depth(self, depth_m, *, base_from_camera, depth_info, surface_mask=None):
        """在水平系复核实量值。保留实际偏差和拟合法向，不用尺量值冒充深度结果。"""
        cam = _rigid(base_from_camera)
        depth = np.asarray(depth_m, dtype=float)
        if depth.ndim != 2 or depth_info is None:
            raise ValueError("需要二维米制深度图与同帧深度内参")
        intr, lens = depth_optics(None, depth.shape, depth_info)
        valid = (depth > 0.30) & (depth < 1.60)
        if surface_mask is not None:
            mask = np.asarray(surface_mask)
            if mask.shape != depth.shape or mask.dtype != np.bool_:
                raise ValueError("桌面区域须为与深度同形的布尔掩膜")
            valid &= mask
        y, x = np.nonzero(valid)
        rays = depth_points(x, y, depth[y, x], intr, lens)
        pose = self.table_from_base @ cam
        points = np.einsum("ij,nj->ni", pose[:3, :3], rays) + pose[:3, 3]
        x, y, z = points.T
        area = points[(x > 0.35) & (x < 0.72) & (abs(y) < 0.44) & (abs(z) < 0.085)]
        if len(area) < 800:
            raise ValueError("桌面附近深度点不足")
        counts, bins = np.histogram(area[:, 2], bins=85, range=(-0.085, 0.085))
        peak = bins[counts.argmax()] + 0.001
        support = area[abs(area[:, 2] - peak) <= 0.012]
        # 去掉盒底、物体边缘与深度毛刺，独立估计对水平面的倾角。
        for iteration in range(3):
            if len(support) < 800:
                raise ValueError("桌面峰值支持点不足")
            x, y, z = support.T
            design = np.column_stack((x, y, np.ones(len(x))))
            coeff, _, rank, _ = np.linalg.lstsq(design, z, rcond=None)
            if rank != 3:
                raise ValueError("桌面点不能确定平面")
            residual = z - np.einsum("ij,j->i", design, coeff)
            if iteration == 2:
                break
            mad = np.median(abs(residual - np.median(residual)))
            support = support[abs(residual) <= max(0.003, 3 * 1.4826 * mad)]
        delta = float(np.median(z))
        return dict(
            measured_height_m=self.height_m + delta,
            delta_mm=delta * 1000,
            inliers=len(support),
            tilt_to_gravity_deg=float(np.rad2deg(np.arctan(np.linalg.norm(coeff[:2])))),
            residual_p90_mm=float(np.percentile(abs(residual), 90) * 1000),
            approved_for_execution=False,
        )
