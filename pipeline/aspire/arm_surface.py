"""用头部深度点贴合手臂外壳网格，在标定板外参附近微调偏航和水平位置。只做离线计算。

俯仰、横滚和高度沿用标定板结果。2026-12-30 实测六自由度全放开时，留一结果会漂移 2 cm、2° 以上。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import mujoco
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

ARM_LINKS = (4, 5, 6, 7)
GATE_START_M = 0.08
GATE_END_M = 0.02
ROBUST_SCALE_M = 0.005
# 每块外壳 6,000 点时，不同随机种子在方块处相差可达 18 mm。60,000 点时约 1 mm。
SAMPLES_PER_MESH = 60_000


@dataclass
class SurfacePose:
    tag: str
    arm: str
    points: np.ndarray  # 相机系深度点，米
    surface: np.ndarray  # 基座系外壳采样点，米
    normals: np.ndarray
    _index: tuple | None = field(default=None, repr=False)

    def visible(self, camera: np.ndarray) -> tuple:
        """朝向相机的外壳点及其索引。微调只有几毫米，按首次相机位置建一次即可。"""
        if self._index is None:
            seen = np.einsum("ij,ij->i", self.normals, camera - self.surface) > 0
            surf = self.surface[seen]
            self._index = surf, self.normals[seen], cKDTree(surf)
        return self._index


def _to_base(t: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return np.einsum("ij,nj->ni", t[:3, :3], pts) + t[:3, 3]


def sample_arm_surface(kin, arm: str, q, rng, *, per_mesh: int = SAMPLES_PER_MESH) -> tuple[np.ndarray, np.ndarray]:
    """按面积在前臂和腕部外壳上采样，返回基座系的点与外法向。"""
    m, d = kin.model, kin.data
    mujoco.mj_resetData(m, d)
    d.qpos[kin.arm_qpos[arm]] = np.asarray(q, dtype=np.float64)
    mujoco.mj_forward(m, d)
    base = d.body("base_link").xpos.copy()
    names = {f"zarm_{arm[0]}{i}_link" for i in ARM_LINKS}
    pts, nrm = [], []
    for g in range(m.ngeom):
        if (
            m.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH
            or m.geom_group[g] != 1
            or m.body(m.geom_bodyid[g]).name not in names
        ):
            continue
        mesh = m.geom_dataid[g]
        vert = m.mesh_vert[m.mesh_vertadr[mesh]:][: m.mesh_vertnum[mesh]].astype(np.float64)
        tri = vert[m.mesh_face[m.mesh_faceadr[mesh]:][: m.mesh_facenum[mesh]]]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        area = np.linalg.norm(n, axis=1)
        ok = area > 1e-12
        tri, n, area = tri[ok], n[ok] / area[ok, None], area[ok]
        pick = rng.choice(len(area), per_mesh, p=area / area.sum())
        w = rng.random((per_mesh, 2))
        flip = w.sum(1) > 1
        w[flip] = 1 - w[flip]
        p = tri[pick, 0] + w[:, :1] * (tri[pick, 1] - tri[pick, 0]) + w[:, 1:] * (tri[pick, 2] - tri[pick, 0])
        rot = d.geom_xmat[g].reshape(3, 3)
        pts.append(np.einsum("ij,nj->ni", rot, p) + d.geom_xpos[g] - base)
        nrm.append(np.einsum("ij,nj->ni", rot, n[pick]))
    if not pts:
        raise RuntimeError("模型中没有前臂外壳网格")
    return np.vstack(pts), np.vstack(nrm)


def arm_depth_points(depth_m, background_m, k_mat, arm: str) -> np.ndarray:
    """相对背景帧提取手臂深度点，去掉深度跳变的边缘。"""
    z = np.asarray(depth_m, dtype=np.float64)
    bg = np.asarray(background_m, dtype=np.float64)
    fg = (z > 0.20) & (z < 0.75) & ((bg == 0) | (bg - z > 0.06))
    if arm == "left":
        fg[:, :180] = False
    else:
        fg[:, 420:] = False
    fg &= np.abs(np.gradient(z, axis=1)) + np.abs(np.gradient(z, axis=0)) < 0.02
    v, u = np.nonzero(fg)
    if len(v) < 500:
        raise RuntimeError(f"{arm} 臂有效深度点不足（{len(v)}）")
    d = z[v, u]
    return np.column_stack([(u - k_mat[0, 2]) * d / k_mat[0, 0], (v - k_mat[1, 2]) * d / k_mat[1, 1], d])


def _match(pose: SurfacePose, t: np.ndarray, limit: float):
    surf, nrm, tree = pose.visible(t[:3, 3])
    pb = _to_base(t, pose.points)
    dist, idx = tree.query(pb, distance_upper_bound=limit, workers=4)
    ok = np.isfinite(dist)
    pb, surf, nrm = pb[ok], surf[idx[ok]], nrm[idx[ok]]
    return pb, nrm, np.einsum("ij,ij->i", nrm, pb - surf), float(ok.mean())


def refine_xy_yaw(poses: list[SurfacePose], initial: np.ndarray, *, iterations: int = 40) -> np.ndarray:
    """点到面最小二乘，只更新绕基座竖轴的偏航和水平平移。各姿态权重相同。"""
    t = np.array(initial, dtype=np.float64)
    for step in range(iterations):
        limit = max(GATE_END_M, GATE_START_M * 0.8**step)
        rows, rhs = [], []
        for pose in poses:
            pb, nrm, err, _ = _match(pose, t, limit)
            if len(err) < 200:
                raise RuntimeError(f"{pose.tag} 与手臂外壳的匹配点不足")
            w = np.sqrt(1.0 / (1.0 + (err / ROBUST_SCALE_M) ** 2) / len(err))
            r = pb - t[:3, 3]
            jac = np.column_stack([r[:, 0] * nrm[:, 1] - r[:, 1] * nrm[:, 0], nrm[:, 0], nrm[:, 1]])
            rows.append(jac * w[:, None])
            rhs.append(err * w)
        dyaw, dx, dy = -np.linalg.lstsq(np.vstack(rows), np.hstack(rhs), rcond=None)[0]
        t[:3, :3] = np.einsum("ij,jk->ik", Rotation.from_euler("z", dyaw).as_matrix(), t[:3, :3])
        t[:2, 3] += [dx, dy]
        if limit == GATE_END_M and abs(dyaw) < 1e-6 and np.hypot(dx, dy) < 1e-6:
            break
    return t


def surface_residuals(poses: list[SurfacePose], t: np.ndarray) -> dict[str, dict[str, float]]:
    out = {}
    for pose in poses:
        _, _, err, cover = _match(pose, t, 0.03)
        out[pose.tag] = {
            "median_mm": round(float(np.median(err)) * 1000, 2),
            "abs_median_mm": round(float(np.median(np.abs(err))) * 1000, 2),
            "coverage": round(cover, 3),
        }
    return out
