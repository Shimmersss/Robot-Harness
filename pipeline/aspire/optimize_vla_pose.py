"""实验 B 专用离线姿态筛选。在仓库根目录运行，标准输出只给出分析报告。"""

import argparse
import json
from pathlib import Path

import cv2
import mujoco
import numpy as np
import pyarrow.parquet as pq
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation

from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver, TabletopSafetyZone
from pipeline.deploy.groot.lower_node import LowerCore, M
from pipeline.operate.raise_arms_to_grasp import get_arm_pose

ZONE = TabletopSafetyZone(table_z_m=0.0884)
# 实验 B 举臂前头图旋正后的方块和右侧标记，半径含定位余量。不是三维障碍模型。
TARGETS = [(166, 249), (445, 261)]
RADIUS = 30
CAMERA = Rotation.from_euler(
    "ZYX", [3.54, 51.92, 0], degrees=True
).as_matrix() @ np.array([[0, 0, 1], [-1, 0, 0], [0, -1, 0]])


def training():
    rows = {}
    ids = {"A2", "A3", "C2", "A4", "A6", "B6"}
    for p in sorted(Path("datasets").glob("kuavo-20261207-*-v3-groot-v21")):
        for ep in json.loads((p / "meta/kuavo_source.json").read_text())["episodes"]:
            key = ep["clip_id"]
            if key not in ids or ep["start_kind"] != "完整":
                continue
            if key in rows:
                raise ValueError(key)
            (path,) = p.glob("data/*/episode_%06d.parquet" % ep["episode_index"])
            state = (
                pq.ParquetFile(path)
                .read(columns=["observation.state"])["observation.state"][0]
                .as_py()
            )
            rows[key] = np.asarray(state)[np.r_[0:7, 13:20]]
    if rows.keys() != ids or not np.isfinite(list(rows.values())).all():
        raise ValueError("训练起点缺失或非有限值")
    return np.stack(list(rows.values()))


def meshes(model, side):
    root = model.body(f"zarm_{side[0]}4_link").id
    for i, b in enumerate(model.geom_bodyid):
        while b and b != root:
            b = model.body_parentid[b]
        if b and model.geom_type[i] == mujoco.mjtGeom.mjGEOM_MESH:
            m = model.geom_dataid[i]
            start = model.mesh_vertadr[m]
            vertices = model.mesh_vert[start : start + model.mesh_vertnum[m]].astype(
                float
            )
            yield i, vertices[ConvexHull(vertices).vertices]


def geometry(s, parts):
    bp, br = s._base_transform()
    return [
        (v @ s.data.geom_xmat[i].reshape(3, 3).T + s.data.geom_xpos[i] - bp) @ br
        for i, v in parts
    ]


def clipped_height(v, edge):
    """在 x-z 凸包上计算桌沿以远最低点，包括边与桌沿的交点。"""
    inside = v[:, 0] >= edge
    if not inside.any():
        return np.inf
    if inside.all():
        return float(v[:, 2].min())
    polygon = v[:, [0, 2]]
    a = polygon[ConvexHull(polygon).vertices]
    b = np.roll(a, 1, axis=0)
    cut = (a[:, 0] >= edge) != (b[:, 0] >= edge)
    a, b = a[cut], b[cut]
    heights = a[:, 1] + (edge - a[:, 0]) * (b[:, 1] - a[:, 1]) / (b[:, 0] - a[:, 0])
    return float(min(v[inside, 2].min(), heights.min()))


def final_segment(s, side, q, parts):
    # 每个网格单独裁剪凸包。只复核发生变化的高位到准备位，回程同路径。
    peak = 0.0
    lowest = np.inf
    for row in np.linspace(get_arm_pose(side, "reach_high"), q, 101):
        s.fk_arm_check_points(side, row)
        for v in geometry(s, parts):
            peak = max(peak, float(np.abs(v[:, 1]).max()))
            if v[:, 0].max() > ZONE.table_front_x_m - ZONE.x_clearance_m:
                lowest = min(
                    lowest, clipped_height(v, ZONE.table_front_x_m - ZONE.x_clearance_m)
                )
    return dict(mesh_y_m=peak, mesh_table_gap_m=lowest - ZONE.table_z_m)


def silhouette(s, parts):
    xyz = np.vstack(geometry(s, parts))
    cam = (xyz - [0.118, 0, 0.697]) @ CAMERA
    if np.min(cam[:, 2]) <= 0:
        raise ValueError("网格超出相机前方")
    uv = cam[:, :2] / cam[:, 2:] * [367.10, 367.15] + [320, 240]
    hull = cv2.convexHull(uv.astype(np.float32))
    gap = min(-cv2.pointPolygonTest(hull, p, True) for p in TARGETS) - RADIUS
    return gap, cv2.approxPolyDP(hull, 1, True).reshape(-1, 2).astype(float).round(
        1
    ).tolist()


def route(side, q):
    keys = [
        get_arm_pose(side, k)
        for k in ("rest", "tuck_back", "lift_behind", "reach_high")
    ] + [q]
    path = np.vstack(
        [np.linspace(a, b, 101)[:-1] for a, b in zip(keys, keys[1:])] + [q]
    )
    return np.vstack([path, path[-2::-1]])


def validate(s, side, q):
    # 四点侧展不超过旧路径约 0.3563 m，区别于外壳网格范围。
    peak = 0.0
    lo, hi = s.arm_limits[side]
    for row in route(side, q):
        if not np.all((lo <= row) & (row <= hi)) or row[5:].any():
            return None
        for point in s.fk_arm_check_points(side, row).values():
            peak = max(peak, abs(point[1]))
            if peak > 0.3563 or not ZONE.check_point(point)[0]:
                return None
    return peak


def search(s, side, starts, lo, hi):
    parts = list(meshes(s.model, side))
    old = np.array(get_arm_pose(side, "pre_grasp"))

    def metrics(q):
        pts = s.fk_arm_check_points(side, q)
        gap, hull = silhouette(s, parts)
        return dict(
            rad=q.tolist(),
            tcp_m=pts["tcp"].tolist(),
            gap_px=gap,
            hull_px=hull,
            margin_rad=float(np.minimum(q - lo, hi - q).min()),
            rmse_rad=float(np.mean((starts - q) ** 2) ** 0.5),
        )

    baseline = metrics(old)
    baseline.update(final_segment(s, side, old, parts))
    # 仅改最后一段终点。限定伸手范围，保持直腕，避免通过收回双手获得视野。
    rng = np.random.default_rng(45)
    # 保留抓取 IK 的第五轴方向和肩部外展约束，右第五轴同时留出部署余量。
    sign = 1 if side == "left" else -1
    qs = rng.uniform(
        [-0.46, 0.13, -0.10, -1.82, 0.25, 0, 0],
        [-0.22, 0.24, 0.08, -1.42, 0.31, 0, 0],
        (1500, 7),
    )
    qs *= [1, sign, sign, 1, -sign, 1, 1]
    qs = np.round(qs, 4)
    valid = []
    for q in qs:
        if np.minimum(q - lo, hi - q).min() < 0.10:
            continue
        pts = s.fk_arm_check_points(side, q)
        x, y, z = pts["tcp"]
        if not (0.38 <= x <= 0.50 and 0.28 <= z <= 0.32 and 0.23 <= abs(y) <= 0.36):
            continue
        if any(abs(p[1]) > 0.3563 or not ZONE.check_point(p)[0] for p in pts.values()):
            continue
        m = metrics(q)
        if m["gap_px"] >= 10:
            valid.append(m)
    for m in sorted(valid, key=lambda a: a["rmse_rad"]):
        peak = validate(s, side, np.array(m["rad"]))
        if peak is not None:
            m.update(final_segment(s, side, np.array(m["rad"]), parts))
            if (
                m["mesh_table_gap_m"] < ZONE.z_clearance_m + 0.020
                or m["mesh_y_m"] > baseline["mesh_y_m"]
            ):
                continue
            return dict(
                old=baseline, candidate=m, peak_y_m=peak, shortlisted=len(valid)
            )
    raise RuntimeError(f"{side} 无合格候选，原姿态 {baseline}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("--robot-xml", "--hand-xml"):
        p.add_argument(arg, type=Path, required=True)
    args = p.parse_args()
    s = KuavoKinematicsSolver(args.robot_xml, args.hand_xml)
    prof = M.DeployProfile.load("pipeline/deploy/groot/profiles/foam-box-20261207.json")
    core = LowerCore(prof, 0.3, 0.25, 0.5, 1.5, 0.1)
    starts = training()
    report = {"offline_only": True, "targets_px": TARGETS, "radius_px": RADIUS}
    for side, sl in [("left", slice(0, 7)), ("right", slice(7, 14))]:
        report[side] = search(s, side, starts[:, sl], core.lo[sl], core.hi[sl])
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
