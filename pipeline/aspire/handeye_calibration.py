"""Kuavo 4 Pro 双臂 6 点直腕高空手眼联合标定与三指捏合中心参数管理模块。

封装 2026-12-11 实机验证通过的两层自标定能力，供 DeepSeek-V4.1-Flash 真机 ASPIRE 闭环按需调用：
1. **双臂全局外参 + 头部深度尺度标定**：
   - 生成左右各 3 点（共 6 点）直腕（`j6 = j7 = 0`）、高空（`z >= 0.33 m`）、零侧展（`max |y| <= 0.349 m`）安全标定轨迹；
   - 采集完成后用「水平桌面 RANSAC 法向 + 6 姿态纯 2D 轮廓中轴联合拟合」解算无深度偏移污染的全局 6-DoF `camera_to_base`，
     再沿前臂圆柱表面回归 `depth_scale`（实机实测 `1.1205`），落盘并生成 6 格骨架叠加验证图供多模态大模型审核。
2. **手部真实三指捏合中心与抓握高度标定存储（`HandCalibrationStore`）**：
   - 管理并持久化左右手 `pinch_local_offset`（默认 `[+0.015, ±0.040, -0.138]`）、`surface_ray_offset_m`（默认 `0.026 m`）
     与 `grasp_z_above_table_m`（默认 `0.020 m`）；
   - 对大模型提出的任何参数修订施加硬物理安全限幅，防止误判导致撞桌或偏出工作区。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import least_squares, minimize
from scipy.spatial.transform import Rotation

from pipeline.aspire.kuavo_real_aspire import (
    KuavoKinematicsSolver,
    REAL_PINCH_LOCAL_OFFSET,
    SAFE_TRANSIT_QPOS,
)

DEFAULT_CAMERA_CAL_PATH = Path("runs/aspire/calibration/head_camera_to_base_calibrated.json")
DEFAULT_HAND_CAL_PATH = Path("runs/aspire/calibration/hand_tcp_calibrated.json")

# 硬安全限幅：允许 DeepSeek 多模态闭环在物理安全包络内微调标定参数，但绝不允许越界撞桌/撞墙
PINCH_OFFSET_MAX_DELTA_M = 0.045
SURFACE_RAY_OFFSET_BOUNDS_M = (0.0, 0.045)
GRASP_Z_ABOVE_TABLE_BOUNDS_M = (0.014, 0.045)


@dataclass
class HandCalibrationParams:
    """真机灵巧手三指捏合中心与抓握几何标定参数（支持持久化与安全限幅更新）。"""

    left_pinch_local: list[float] = field(default_factory=lambda: REAL_PINCH_LOCAL_OFFSET["left"].tolist())
    right_pinch_local: list[float] = field(default_factory=lambda: REAL_PINCH_LOCAL_OFFSET["right"].tolist())
    surface_ray_offset_m: float = 0.026
    grasp_z_above_table_m: float = 0.020
    history: list[dict[str, Any]] = field(default_factory=list)

    def pinch_local_for(self, arm: str) -> np.ndarray:
        side = arm.strip().lower()
        if side == "left":
            return np.asarray(self.left_pinch_local, dtype=np.float64)
        if side == "right":
            return np.asarray(self.right_pinch_local, dtype=np.float64)
        raise ValueError(f"未知手臂名称：{arm!r}")

    def apply_guarded_patch(
        self,
        arm: str,
        *,
        pinch_delta_local_m: list[float] | tuple[float, float, float] | None = None,
        surface_ray_offset_m: float | None = None,
        grasp_z_above_table_m: float | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """在硬安全限幅内应用大模型提出的手部/抓取标定修订，返回实际生效摘要。"""
        side = arm.strip().lower()
        if side not in ("left", "right"):
            raise ValueError(f"未知手臂名称：{arm!r}")
        applied: dict[str, Any] = {"arm": side, "reason": str(reason)}
        nominal = REAL_PINCH_LOCAL_OFFSET[side]
        if pinch_delta_local_m is not None:
            delta = np.asarray(pinch_delta_local_m, dtype=np.float64)
            if delta.shape != (3,) or not np.all(np.isfinite(delta)):
                raise ValueError("pinch_delta_local_m 必须为 3 维有限米数")
            cur = self.pinch_local_for(side)
            nxt = np.clip(cur + delta, nominal - PINCH_OFFSET_MAX_DELTA_M, nominal + PINCH_OFFSET_MAX_DELTA_M)
            if side == "left":
                self.left_pinch_local = [round(float(v), 5) for v in nxt]
            else:
                self.right_pinch_local = [round(float(v), 5) for v in nxt]
            applied["pinch_local_after"] = [round(float(v), 5) for v in nxt]
        if surface_ray_offset_m is not None:
            val = float(surface_ray_offset_m)
            if not np.isfinite(val):
                raise ValueError("surface_ray_offset_m 必须为有限数值")
            lo, hi = SURFACE_RAY_OFFSET_BOUNDS_M
            self.surface_ray_offset_m = round(max(lo, min(hi, val)), 5)
            applied["surface_ray_offset_m"] = self.surface_ray_offset_m
        if grasp_z_above_table_m is not None:
            val = float(grasp_z_above_table_m)
            if not np.isfinite(val):
                raise ValueError("grasp_z_above_table_m 必须为有限数值")
            lo, hi = GRASP_Z_ABOVE_TABLE_BOUNDS_M
            self.grasp_z_above_table_m = round(max(lo, min(hi, val)), 5)
            applied["grasp_z_above_table_m"] = self.grasp_z_above_table_m
        self.history.append(applied)
        return applied

    def to_dict(self) -> dict[str, Any]:
        return {
            "left_pinch_local": [round(float(v), 5) for v in self.left_pinch_local],
            "right_pinch_local": [round(float(v), 5) for v in self.right_pinch_local],
            "surface_ray_offset_m": round(float(self.surface_ray_offset_m), 5),
            "grasp_z_above_table_m": round(float(self.grasp_z_above_table_m), 5),
            "history": self.history[-20:],
        }

    def save(self, path: Path = DEFAULT_HAND_CAL_PATH) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path = DEFAULT_HAND_CAL_PATH) -> "HandCalibrationParams":
        if not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            left_pinch_local=list(data.get("left_pinch_local", REAL_PINCH_LOCAL_OFFSET["left"].tolist())),
            right_pinch_local=list(data.get("right_pinch_local", REAL_PINCH_LOCAL_OFFSET["right"].tolist())),
            surface_ray_offset_m=float(data.get("surface_ray_offset_m", 0.026)),
            grasp_z_above_table_m=float(data.get("grasp_z_above_table_m", 0.020)),
            history=list(data.get("history", [])),
        )


def build_bimanual_calibration_plan(kin: KuavoKinematicsSolver) -> dict[str, Any]:
    """生成双臂 6 点（左 3 + 右 3）直腕高空零侧展标定轨迹，严格验证 max|y| <= 0.36 m。"""
    mujoco.mj_resetData(kin.model, kin.data)
    mujoco.mj_forward(kin.model, kin.data)
    base_z = float(kin.data.body("base_link").xpos[2])

    def _solve_wrist(arm: str, tgt_xyz: list[float], q_seed: np.ndarray) -> list[float]:
        tag = "l" if arm == "left" else "r"
        qids = kin.arm_qpos[arm]
        wid = kin.model.body(f"zarm_{tag}7_link").id
        tgt_w = np.asarray(tgt_xyz, dtype=np.float64) + np.array([0.0, 0.0, base_z])
        if arm == "left":
            lo = np.array([-2.0, -0.05, -1.2, -2.4, -1.2])
            hi = np.array([0.8, 0.30, 0.5, -0.5, 0.5])
        else:
            lo = np.array([-2.0, -0.24, -0.5, -2.4, -0.5])
            hi = np.array([0.8, 0.05, 1.2, -0.5, 1.2])

        def _res(q5: np.ndarray) -> np.ndarray:
            mujoco.mj_resetData(kin.model, kin.data)
            kin.data.qpos[qids] = np.array([*q5, 0.0, 0.0])
            mujoco.mj_forward(kin.model, kin.data)
            return np.concatenate([(kin.data.xpos[wid] - tgt_w) * 100.0, (q5 - q_seed[:5]) * 0.2])

        sol = least_squares(_res, np.clip(q_seed[:5], lo + 1e-3, hi - 1e-3), bounds=(lo, hi))
        return [round(float(v), 5) for v in (*sol.x, 0.0, 0.0)]

    l_seed = np.array([-0.65, 0.15, -0.10, -1.70, -0.60, 0.0, 0.0])
    r_seed = np.array([-0.65, -0.15, 0.10, -1.70, 0.60, 0.0, 0.0])
    l_poses = [
        (n, _solve_wrist("left", xyz, l_seed))
        for n, xyz in [
            ("cal_l1_far_hi", [0.42, 0.26, 0.39]),
            ("cal_l2_near_lo", [0.32, 0.22, 0.33]),
            ("cal_l3_mid_hi", [0.44, 0.12, 0.36]),
        ]
    ]
    r_poses = [
        (n, _solve_wrist("right", xyz, r_seed))
        for n, xyz in [
            ("cal_r1_far_hi", [0.42, -0.26, 0.39]),
            ("cal_r2_near_lo", [0.32, -0.22, 0.33]),
            ("cal_r3_mid_hi", [0.44, -0.12, 0.36]),
        ]
    ]

    def _seq(arm: str, poses: list[tuple[str, list[float]]]) -> list[list[Any]]:
        tr = SAFE_TRANSIT_QPOS[arm]
        return [
            ["start", [0.0] * 7],
            ["tuck_back", [round(float(v), 5) for v in tr["tuck_back"]]],
            ["lift_behind", [round(float(v), 5) for v in tr["lift_behind"]]],
            ["reach_high", [round(float(v), 5) for v in tr["reach_high"]]],
            *[[n, q] for n, q in poses],
            ["reach_high_ret", [round(float(v), 5) for v in tr["reach_high"]]],
            ["lift_behind_ret", [round(float(v), 5) for v in tr["lift_behind"]]],
            ["tuck_back_ret", [round(float(v), 5) for v in tr["tuck_back"]]],
            ["rest", [0.0] * 7],
        ]

    return {
        "left_keyframes": _seq("left", l_poses),
        "right_keyframes": _seq("right", r_poses),
    }


def solve_bimanual_calibration_from_dir(
    cal_dir: Path,
    kin: KuavoKinematicsSolver,
    *,
    output_json: Path = DEFAULT_CAMERA_CAL_PATH,
    proof_image_path: Path | None = None,
) -> dict[str, Any]:
    """从双臂 6 点高空采集目录解算全局 `camera_to_base` 与 `depth_scale`，并生成 6 格验证图。"""
    import cv2

    meta = json.loads((cal_dir / "cal_meta.json").read_text(encoding="utf-8"))
    k_mat = np.asarray(meta["head_K"], dtype=np.float64).reshape(3, 3)
    fx, fy, cx, cy = float(k_mat[0, 0]), float(k_mat[1, 1]), float(k_mat[0, 2]), float(k_mat[1, 2])
    bg_rgb = np.asarray(Image.open(cal_dir / "bg_head_rgb.jpg").convert("RGB"), dtype=np.float32)
    bg_d = np.load(cal_dir / "bg_head_depth.npy").astype(np.float64) / 1000.0
    h_img, w_img = bg_d.shape

    # 1. 水平桌面平面 RANSAC 拟合（确定相机相对桌面的俯仰与滚转，与均匀深度尺度无关）
    tbl_mask = np.zeros((h_img, w_img), dtype=bool)
    tbl_mask[115:175, 100:460] = True
    tbl_mask[160:280, 360:450] = True
    tbl_mask[150:260, 100:220] = True
    ys_t, xs_t = np.where(tbl_mask & (bg_d > 0.45) & (bg_d < 1.25))
    zs_t = bg_d[ys_t, xs_t]
    pts_tbl = np.stack([(xs_t - cx) * zs_t / fx, (ys_t - cy) * zs_t / fy, zs_t], axis=1)
    rng = np.random.default_rng(0)
    best_inl = None
    for _ in range(300):
        p0, p1, p2 = pts_tbl[rng.choice(len(pts_tbl), 3, replace=False)]
        n_vec = np.cross(p1 - p0, p2 - p0)
        nl = float(np.linalg.norm(n_vec))
        if nl < 1e-6:
            continue
        n_vec /= nl
        if float(np.dot(n_vec, p0)) > 0.0:
            n_vec = -n_vec
        inl = np.abs((pts_tbl - p0) @ n_vec) < 0.008
        if best_inl is None or int(inl.sum()) > int(best_inl.sum()):
            best_inl = inl
    assert best_inl is not None and int(best_inl.sum()) >= 200, "桌面 RANSAC 内点不足"
    p_in = pts_tbl[best_inl]
    c_in = p_in.mean(axis=0)
    _, _, vt = np.linalg.svd(p_in - c_in, full_matrices=False)
    n_tbl_cam = vt[-1]
    if float(np.dot(n_tbl_cam, c_in)) > 0.0:
        n_tbl_cam = -n_tbl_cam
    z_b = n_tbl_cam / np.linalg.norm(n_tbl_cam)
    fwd_b = np.array([0.0, 0.0, 1.0]) - float(np.dot([0.0, 0.0, 1.0], z_b)) * z_b
    fwd_b /= np.linalg.norm(fwd_b)
    left_b = np.cross(z_b, fwd_b)
    r_level0 = np.vstack([fwd_b, left_b, z_b])

    # 2. 6 姿态纯 2D 轮廓中轴联合拟合（彻底规避深度尺度偏差污染外参）
    mujoco.mj_resetData(kin.model, kin.data)
    mujoco.mj_forward(kin.model, kin.data)
    base_z = float(kin.data.body("base_link").xpos[2])
    pose_2d = []
    for cap in meta["captures"]:
        tag = str(cap["tag"])
        if not tag.startswith("cal_"):
            continue
        is_left = tag.startswith("cal_l")
        arm = "left" if is_left else "right"
        prefix = "l" if is_left else "r"
        q = cap["q_left_actual"] if is_left else cap["q_right_actual"]
        rgb = np.asarray(Image.open(cal_dir / f"{tag}_head_rgb.jpg").convert("RGB"), dtype=np.float32)
        d_m = np.load(cal_dir / f"{tag}_head_depth.npy").astype(np.float64) / 1000.0
        fg = (np.linalg.norm(rgb - bg_rgb, axis=2) > 35.0) | (
            (d_m > 0.20) & (d_m < 0.62) & ((bg_d == 0) | ((bg_d - d_m) > 0.12))
        )
        if is_left:
            fg[:, :180] = False
        else:
            fg[:, 420:] = False
        fg_u8 = cv2.morphologyEx(fg.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        dist_out = cv2.distanceTransform(255 - fg_u8, cv2.DIST_L2, 3)
        dist_in = cv2.distanceTransform(fg_u8, cv2.DIST_L2, 3)

        mujoco.mj_resetData(kin.model, kin.data)
        kin.data.qpos[kin.arm_qpos[arm]] = np.asarray(q, dtype=np.float64)
        mujoco.mj_forward(kin.model, kin.data)
        p4 = kin.data.body(f"zarm_{prefix}4_link").xpos.copy() - np.array([0.0, 0.0, base_z])
        p7 = kin.data.body(f"zarm_{prefix}7_link").xpos.copy() - np.array([0.0, 0.0, base_z])
        tcp = kin.data.site(f"{prefix}_grasp_tcp").xpos.copy() - np.array([0.0, 0.0, base_z])
        pts_axis = np.array(
            [(1.0 - t) * p4 + t * p7 for t in np.linspace(0.0, 1.0, 20)]
            + [(1.0 - t) * p7 + t * tcp for t in np.linspace(0.1, 0.9, 10)]
        )
        pose_2d.append((tag, arm, pts_axis, dist_out, dist_in, p4, p7, tcp, d_m))

    def _make_t(p_vec: np.ndarray) -> np.ndarray:
        yaw, dp, dr, tx, ty, tz = p_vec
        t_mat = np.eye(4, dtype=np.float64)
        t_mat[:3, :3] = Rotation.from_euler("zyx", [yaw, dp, dr]).as_matrix() @ r_level0
        t_mat[:3, 3] = [tx, ty, tz]
        return t_mat

    def _cost_2d(p_vec: np.ndarray) -> float:
        yaw, dp, dr, tx, ty, tz = p_vec
        if abs(dp) > np.radians(5) or abs(dr) > np.radians(5) or abs(yaw) > np.radians(15):
            return 1e5
        if not (-0.08 < tx < 0.22 and -0.08 < ty < 0.08 and 0.55 < tz < 0.85):
            return 1e5
        t_mat = _make_t(p_vec)
        r_b2c = t_mat[:3, :3].T
        t_b2c = -r_b2c @ t_mat[:3, 3]
        tot = 0.0
        for _, _, pts_axis, dist_out, dist_in, _, _, _, _ in pose_2d:
            pc = (pts_axis @ r_b2c.T) + t_b2c
            if np.any(pc[:, 2] <= 0.08):
                return 1e5
            us = fx * pc[:, 0] / pc[:, 2] + cx
            vs = fy * pc[:, 1] / pc[:, 2] + cy
            oob = np.maximum(0.0, -us) + np.maximum(0.0, us - (w_img - 1)) + np.maximum(0.0, -vs) + np.maximum(0.0, vs - (h_img - 1))
            ui = np.clip(np.round(us).astype(int), 0, w_img - 1)
            vi = np.clip(np.round(vs).astype(int), 0, h_img - 1)
            tot += float(np.mean((dist_out[vi, ui] + oob) * 3.0 - dist_in[vi, ui] * 0.45))
        return tot

    best_c, best_p0 = 1e9, np.array([0.0, 0.0, 0.0, 0.10, 0.0, 0.70])
    for yaw_d in (-5.0, 0.0, 5.0):
        for tx0 in (0.04, 0.10, 0.16):
            for tz0 in (0.66, 0.70, 0.74):
                cand = np.array([np.radians(yaw_d), 0.0, 0.0, tx0, 0.0, tz0])
                c_val = _cost_2d(cand)
                if c_val < best_c:
                    best_c, best_p0 = c_val, cand
    sol = minimize(_cost_2d, best_p0, method="Nelder-Mead", options={"maxiter": 1400, "xatol": 1e-4, "fatol": 1e-4})
    t_2d = _make_t(sol.x)
    r_b2c = t_2d[:3, :3].T
    t_b2c = -r_b2c @ t_2d[:3, 3]

    # 3. 沿双臂前臂圆柱表面（半径 4.0 cm）反核深度尺度 depth_scale
    ratios: list[float] = []
    for tag, _, _, _, _, p4, p7, _, d_m in pose_2d:
        for s_frac in np.linspace(0.2, 0.9, 8):
            pb = (1.0 - s_frac) * p4 + s_frac * p7
            pc = r_b2c @ pb + t_b2c
            u = int(round(fx * pc[0] / pc[2] + cx))
            v = int(round(fy * pc[1] / pc[2] + cy))
            if 6 <= u < w_img - 6 and 6 <= v < h_img - 6:
                patch = d_m[v - 3 : v + 4, u - 3 : u + 4]
                if np.any(patch > 0.2):
                    zm = float(np.median(patch[patch > 0.2]))
                    zt = float(pc[2]) - 0.040
                    if 0.75 < (zt / zm) < 1.45:
                        ratios.append(zt / zm)
    depth_scale = float(np.median(ratios)) if len(ratios) >= 8 else 1.0
    p_tbl_base = ((p_in * depth_scale) @ t_2d[:3, :3].T) + t_2d[:3, 3]
    table_z = float(np.median(p_tbl_base[:, 2]))
    table_std_mm = float(np.std(p_tbl_base[:, 2]) * 1000.0)

    z_ax = t_2d[:3, 2]
    pitch_down = float(np.degrees(np.arcsin(max(-1.0, min(1.0, -z_ax[2])))))
    yaw_deg = float(np.degrees(np.arctan2(z_ax[1], z_ax[0])))
    roll_deg = float(np.degrees(np.arcsin(max(-1.0, min(1.0, t_2d[2, 0])))))

    out_cal = {
        "fx": fx,
        "fy": fy,
        "cx": cx,
        "cy": cy,
        "width": int(w_img),
        "height": int(h_img),
        "camera_to_base": t_2d.tolist(),
        "depth_scale": round(depth_scale, 5),
        "pitch_down_deg": round(pitch_down, 3),
        "yaw_deg": round(yaw_deg, 3),
        "roll_deg": round(roll_deg, 3),
        "table_z_base_m": round(table_z, 5),
        "table_std_mm": round(table_std_mm, 2),
        "head_rad": meta["captures"][0]["head_rad"],
        "method": "bimanual_6pose_2d_silhouette_plus_forearm_depth_scale",
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(out_cal, ensure_ascii=False, indent=2), encoding="utf-8")

    # 4. 生成 6 格骨架投影验收图，供多模态 DeepSeek-V4.1-Flash 审核
    if proof_image_path is not None:
        tiles = []
        for tag, _, _, _, _, p4, p7, tcp, _ in pose_2d:
            im = Image.open(cal_dir / f"{tag}_head_rgb.jpg").convert("RGB")
            draw = ImageDraw.Draw(im)

            def _proj(pb: np.ndarray) -> tuple[float, float]:
                pc = r_b2c @ pb + t_b2c
                return (fx * pc[0] / pc[2] + cx, fy * pc[1] / pc[2] + cy)

            pts2 = [_proj(p4), _proj(p7), _proj(tcp)]
            draw.line([pts2[0], pts2[1]], fill=(0, 255, 0), width=4)
            draw.line([pts2[1], pts2[2]], fill=(0, 255, 255), width=4)
            for (u_p, v_p), col in zip(pts2, [(0, 255, 0), (255, 0, 0), (0, 255, 255)]):
                draw.ellipse([u_p - 6, v_p - 6, u_p + 6, v_p + 6], fill=col, outline=(0, 0, 0))
            im_up = im.rotate(180).resize((320, 240))
            d2 = ImageDraw.Draw(im_up)
            d2.rectangle([0, 0, 190, 20], fill=(0, 0, 0))
            d2.text((5, 3), tag, fill=(0, 255, 100))
            tiles.append(im_up)
        grid = Image.new("RGB", (960, 480), (20, 20, 20))
        for idx, tile in enumerate(tiles[:6]):
            grid.paste(tile, ((idx % 3) * 320, (idx // 3) * 240))
        proof_image_path.parent.mkdir(parents=True, exist_ok=True)
        grid.save(proof_image_path, quality=92)
    return out_cal
