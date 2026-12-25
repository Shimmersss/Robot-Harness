"""实验 H。只输出右臂离线候选及投影，不写运动配置。"""

from pathlib import Path
import json
import numpy as np
from . import optimize_vla_pose as O

OUT = Path("runs/foam-box/H-offline-20261214")
ORIGIN = np.array([0.118, 0, 0.697])


def project(x):
    p = np.einsum("ij,jk->ik", x - ORIGIN, O.CAMERA)
    if not np.isfinite(p).all() or p[:, 2].min() <= 0:
        raise ValueError("投影无效")
    return p[:, :2] / p[:, 2:] * [367.1, 367.15] + [320, 240]


def solver():
    return O.KuavoKinematicsSolver(
        Path(".venv/kuavo-assets/xml/biped_s45.xml"),
        Path(".venv/kuavo-hand-s49/xml/biped_s49.xml"),
    )


def pose(s, parts, q):
    points = s.fk_arm_check_points("right", q)
    vs = O.geometry(s, parts)
    xyz = np.vstack(vs)
    project(xyz)  # 检查整个网格的有限性和深度
    tip = project(
        np.vstack(
            [
                v
                for (i, _), v in zip(parts, vs)
                if s.model.body(s.model.geom_bodyid[i]).name
                in ("r_middle_dist", "r_index_dist")
            ]
        )
    )
    top = tip[tip[:, 1] < tip[:, 1].min() + 5].mean(0)
    gap = O.silhouette(s, parts)[0]
    return dict(
        q=q.tolist(),
        tcp=points["tcp"].tolist(),
        tip=top.tolist(),
        gap=gap,
        peak=abs(xyz[:, 1]).max(),
    )


def main():
    s = solver()
    side = "right"
    parts = list(O.meshes(s.model, side))
    q0 = np.array(O.get_arm_pose(side, "vla_ready"))
    core = O.LowerCore(
        O.M.DeployProfile.load("pipeline/deploy/groot/profiles/foam-box-20261207.json"),
        0.3,
        0.25,
        0.5,
        1.5,
        0.1,
    )
    limit = O.final_segment(
        s, side, np.array(O.get_arm_pose(side, "pre_grasp")), parts
    )["mesh_y_m"]
    base = pose(s, parts, q0)
    print("base", base, "mesh cap", limit, flush=True)
    rng = np.random.default_rng(20261214)
    pool = []
    qs = np.round(
        rng.uniform(
            [-0.59, -0.24, 0.015, -1.96, 0.25, 0, 0],
            [-0.10, -0.07, 0.32, -1.42, 0.31, 0, 0],
            (18000, 7),
        ),
        4,
    )
    for q in qs:
        margin = np.minimum(q - core.lo[7:], core.hi[7:] - q).min()
        if margin < 0.10:
            continue
        pts = s.fk_arm_check_points(side, q)
        x, y, z = pts["tcp"]
        if not (0.38 <= x <= 0.50 and 0.28 <= z <= 0.32 and -0.36 <= y <= -0.23):
            continue
        if any(
            abs(p[1]) > 0.3563 or not O.ZONE.check_point(p)[0] for p in pts.values()
        ):
            continue
        m = pose(s, parts, q)
        if m["peak"] > limit or m["gap"] < 10:
            continue
        m["margin"] = margin
        pool.append(m)
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / "pool.json").write_text(json.dumps(pool, allow_nan=False))
    print(
        "pool",
        len(pool),
        np.percentile([m["tip"] for m in pool], [0, 25, 50, 75, 100], axis=0),
    )
    select(s, parts, core, limit, base, pool)


def select(s, parts, core, limit, base, pool):
    def check(m):
        q = np.array(m["q"])
        peak = O.validate(s, "right", q)
        if peak is None:
            return False
        seg = O.final_segment(s, "right", q, parts)
        if seg["mesh_table_gap_m"] < 0.075 or seg["mesh_y_m"] > limit:
            return False
        m.update(
            seg,
            route_peak_y=peak,
            margin=np.minimum(q - core.lo[7:], core.hi[7:] - q).min(),
        )
        return True

    left = np.array(O.get_arm_pose("left", "vla_ready"))
    lp = list(O.meshes(s.model, "left"))
    ls = O.final_segment(s, "left", left, lp)
    s.fk_arm_check_points("left", left)
    ls.update(gap=O.silhouette(s, lp)[0], route_peak_y=O.validate(s, "left", left))
    if (
        ls["gap"] < 10
        or ls["route_peak_y"] is None
        or ls["mesh_table_gap_m"] < 0.075
        or not check(base)
    ):
        raise ValueError("基线检查失败")
    chosen = [base]
    for v in (185, 175, 165, 155, 145):
        for u in (516, 536, 556):
            goal = np.array([u, v])

            def loss(m):
                return np.linalg.norm(m["tip"] - goal) + 7 * np.linalg.norm(
                    np.subtract(m["q"], base["q"])
                )

            for m in sorted(pool, key=loss):
                if loss(m) > 16:
                    break
                if (
                    min(np.linalg.norm(np.subtract(m["tip"], t["tip"])) for t in chosen)
                    < 8
                ):
                    continue
                if check(m):
                    chosen.append(m)
                    print(len(chosen) - 1, m["tip"], m["mesh_table_gap_m"], flush=True)
                    break
    (OUT / "poses.json").write_text(
        json.dumps(
            dict(offline_only=True, left=ls, limit=limit, poses=chosen),
            allow_nan=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
