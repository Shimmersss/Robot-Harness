"""左臂到机身外壳的真实距离。

原厂模型的机身外壳只用于显示，碰撞用两个较细的胶囊代替，也没有胸前、腰部和手腕的相机。
只查碰撞会漏掉肘部贴近机身的姿势，2026-12-31 有四次真机抓取因此只差 2–13 mm。
这里在原始网格表面取点，不用会偏胖的凸包。机身周围的距离先算成网格，之后只做插值。
"""

from pathlib import Path

import mujoco
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

LINKS = tuple(f"zarm_l{i}_link" for i in range(3, 8))
FAR_M = 0.06  # 更远的不求精确值
CELL_M = 0.008
_FIELDS: dict[tuple, tuple] = {}  # 同一台机器人的机身距离网格只算一次
# 原厂模型缺的部件：挂在哪一节、位置、四元数（w x y z）。取自机器人的 URDF。
TORSO_PARTS = {
    "torso-camera": ([0.1155353, 0.0175, 0.2883441], [0.9336471, 0, 0.3581942, 0]),
    "waist_camera": ([0.1687175, 0, 0.013556], [1, 0, 0, 0]),
}
WRIST_PARTS = {"l_hand_tripod": ([0, 0, 0], [1, 0, 0, 0])}


def _rotation(quat):
    out = np.zeros(9)
    mujoco.mju_quat2Mat(out, np.asarray(quat, float))
    return out.reshape(3, 3)


def _sample(triangles, step, rng):
    """按面积在三角面上取点，点距约 step。"""
    a, b, c = triangles.transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
    index = np.repeat(np.arange(len(a)), rng.poisson(area * 2 / step ** 2))
    u, v = rng.random((2, len(index), 1))
    flip = u + v > 1
    u, v = np.where(flip, 1 - u, u), np.where(flip, 1 - v, v)
    return a[index] + u * (b - a)[index] + v * (c - a)[index]


def _stl(path):
    raw = np.fromfile(path, np.uint8)
    count = int(raw[80:84].view("<u4")[0])
    faces = raw[84:84 + 50 * count].reshape(count, 50)[:, 12:48].copy()
    return faces.view("<f4").reshape(count, 3, 3).astype(float)


class TorsoClearance:
    def __init__(self, model, mesh_dir: Path, torso_step=0.004, link_step=0.007):
        self.model, self.rng = model, np.random.default_rng(0)
        self.base = model.body("base_link").id
        key = (str(mesh_dir), torso_step)
        if key not in _FIELDS:
            _FIELDS[key] = self._field(np.concatenate([
                self._body("base_link", torso_step), *self._parts(mesh_dir, TORSO_PARTS, torso_step)]))
        self.low, self.field = _FIELDS[key]
        self.links = {}
        for name in LINKS:
            clouds = [self._body(name, link_step)]
            if name == "zarm_l7_link":
                clouds += self._parts(mesh_dir, WRIST_PARTS, link_step)
            self.links[model.body(name).id] = np.concatenate(clouds)

    @staticmethod
    def _field(torso):
        """机身坐标系里每个网格点到外壳的距离，封顶 FAR_M。"""
        low = torso.min(0) - FAR_M - CELL_M
        shape = np.ceil((torso.max(0) + FAR_M + CELL_M - low) / CELL_M).astype(int) + 1
        points = low + np.stack(np.indices(shape), -1).reshape(-1, 3) * CELL_M
        distance = cKDTree(torso).query(points, distance_upper_bound=FAR_M)[0]
        return low, np.minimum(distance, FAR_M).reshape(shape)

    def _distance(self, points):
        grid = (points - self.low) / CELL_M
        if not np.isfinite(grid).all():
            raise ValueError("左臂位置含无效数值，不能判断离机身多远")
        grid = grid[((grid >= 0) & (grid < np.array(self.field.shape) - 1)).all(1)]
        if not len(grid):
            return FAR_M
        return float(ndimage.map_coordinates(self.field, grid.T, order=1, prefilter=False).min())

    def _body(self, name, step):
        """该连杆所有外形网格上的点，连杆坐标系。"""
        m, clouds = self.model, []
        body = m.body(name).id
        for g in np.flatnonzero(m.geom_bodyid == body):
            if m.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH:
                continue
            k = m.geom_dataid[g]
            points = m.mesh_vert[m.mesh_vertadr[k]:][:m.mesh_vertnum[k]]
            faces = m.mesh_face[m.mesh_faceadr[k]:][:m.mesh_facenum[k]]
            clouds.append(_sample(points[faces].astype(float), step, self.rng) @ _rotation(m.geom_quat[g]).T
                          + m.geom_pos[g])
        return np.concatenate(clouds)

    def _parts(self, mesh_dir, parts, step):
        return [_sample(_stl(Path(mesh_dir) / f"{name}.STL"), step, self.rng) @ _rotation(quat).T + pos
                for name, (pos, quat) in parts.items()]

    def nearest(self, data):
        """返回（最近距离 m，连杆名）。data 须已完成运动学计算。"""
        rotation, origin = data.xmat[self.base].reshape(3, 3), data.xpos[self.base]
        best = FAR_M, ""
        for body, points in self.links.items():
            local = (points @ data.xmat[body].reshape(3, 3).T + data.xpos[body] - origin) @ rotation
            best = min(best, (self._distance(local), self.model.body(body).name))
        return best
