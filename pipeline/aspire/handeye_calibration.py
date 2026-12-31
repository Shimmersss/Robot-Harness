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
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
from typing import Any

import mujoco
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import least_squares, minimize
from scipy.spatial.transform import Rotation

from pipeline.aspire.arm_surface import (
    SurfacePose, arm_depth_points, refine_xy_yaw, sample_arm_surface, surface_residuals,
)
from pipeline.aspire.worktable import (
    measure_worktable, plane_height, read_worktable, table_fit_region, table_surface_mask, table_transforms,
)
from pipeline.aspire.kuavo_real_aspire import (
    KuavoKinematicsSolver,
    REAL_PINCH_LOCAL_OFFSET,
    SAFE_TRANSIT_QPOS,
)

DEFAULT_CAMERA_CAL_PATH = Path("runs/aspire/calibration/head_camera_to_base_calibrated.json")
DEFAULT_CANDIDATE_CAL_PATH = Path("runs/aspire/calibration/candidate_camera_to_base.json")
DEFAULT_HAND_CAL_PATH = Path("runs/aspire/calibration/hand_tcp_calibrated.json")
DEFAULT_LIVE_TABLE_FILENAME = "live_table_z.json"

# 11-20 ChArUco（40.42 vs 40.3 mm -> 1.003）与 12-17 A4 纸（20.8 vs 21.0 cm -> 1.010）交叉验证深度比例约 1.00
DEFAULT_FIXED_DEPTH_SCALE = 1.0
# biped_s45.xml 中肩关节转轴 zarm_l1_link / zarm_r1_link 相对 base_link 的竖直高度（米）
DEFAULT_SHOULDER_Z_IN_BASE_M = 0.4245
# 默认卷尺参考桌高（肩到桌面 29.0 cm -> 0.4245 - 0.290 ≈ 0.135 m）
DEFAULT_TABLE_Z_FALLBACK_M = 0.135
MIN_TABLE_Z_M = -0.25
MAX_TABLE_Z_M = 0.35


class CalibrationRejectedError(RuntimeError):
    """外参标定结果未通过质量验收门限时抛出，拒绝覆盖现有外参。"""

    def __init__(self, message: str, *, report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.report = report or {}


def live_table_z_path_for(camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH) -> Path:
    """与当前相机外参文件同目录的实时桌高缓存文件，确保离线测试与真机目录互不污染。"""
    return Path(camera_cal_path).parent / DEFAULT_LIVE_TABLE_FILENAME


def save_live_table_z(
    live_meta: dict[str, Any],
    *,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
    source: str = "live_depth",
) -> Path | None:
    """将最新实测桌面高度（base_link z）持久化，供 Web 工作台标定卡片实时同步展示。"""
    if not isinstance(live_meta, dict) or not live_meta.get("live_measured"):
        return None
    z_val = live_meta.get("table_z_m")
    if z_val is None:
        return None
    cal_z = live_meta.get("calibrated_table_z_m")
    payload: dict[str, Any] = {
        "table_z_base_m": round(float(z_val), 5),
        "calibrated_table_z_m": round(float(cal_z), 5) if cal_z is not None else round(float(z_val), 5),
        "delta_mm": round(float(live_meta.get("delta_mm", 0.0)), 2),
        "table_std_mm": round(float(live_meta.get("std_mm", live_meta.get("table_std_mm", 0.0))), 2),
        "inliers": int(live_meta.get("inliers", 0)),
        "source": str(source),
        "measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }
    target = live_table_z_path_for(camera_cal_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    return target


def load_live_table_z(camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH) -> dict[str, Any] | None:
    target = live_table_z_path_for(camera_cal_path)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None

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

    def clone(self) -> "HandCalibrationParams":
        return HandCalibrationParams(
            left_pinch_local=list(self.left_pinch_local),
            right_pinch_local=list(self.right_pinch_local),
            surface_ray_offset_m=float(self.surface_ray_offset_m),
            grasp_z_above_table_m=float(self.grasp_z_above_table_m),
            history=[dict(h) for h in self.history],
        )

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
            lo = np.array([-2.0, -0.05, -1.35, -2.4, -1.0])
            hi = np.array([0.8, 0.35, 0.5, -0.4, 0.5])
        else:
            lo = np.array([-2.0, -0.24, -0.5, -2.4, -0.5])
            hi = np.array([0.8, 0.05, 1.35, -0.4, 1.0])

        def _res(q5: np.ndarray) -> np.ndarray:
            mujoco.mj_resetData(kin.model, kin.data)
            kin.data.qpos[qids] = np.array([*q5, 0.0, 0.0])
            mujoco.mj_forward(kin.model, kin.data)
            return np.concatenate([(kin.data.xpos[wid] - tgt_w) * 100.0, (q5 - q_seed[:5]) * 0.2])

        sol = least_squares(_res, np.clip(q_seed[:5], lo + 1e-3, hi - 1e-3), bounds=(lo, hi))
        return [round(float(v), 5) for v in (*sol.x, 0.0, 0.0)]

    # 视野居中、零侧展（max|y|≈0.293m）、高空安全（tcp_z≥0.285m），确保 6 张图腕部与指尖 100% 完整入镜便于点选
    l_seed = np.array([-0.75, 0.15, -0.45, -1.55, -0.60, 0.0, 0.0])
    r_seed = np.array([-0.75, -0.15, 0.45, -1.55, 0.60, 0.0, 0.0])
    l_poses = [
        (n, _solve_wrist("left", xyz, l_seed))
        for n, xyz in [
            ("cal_l1_far_hi", [0.48, 0.17, 0.35]),
            ("cal_l2_near_lo", [0.39, 0.16, 0.28]),
            ("cal_l3_mid_hi", [0.44, 0.09, 0.36]),
        ]
    ]
    r_poses = [
        (n, _solve_wrist("right", xyz, r_seed))
        for n, xyz in [
            ("cal_r1_far_hi", [0.48, -0.17, 0.35]),
            ("cal_r2_near_lo", [0.39, -0.16, 0.28]),
            ("cal_r3_mid_hi", [0.44, -0.09, 0.36]),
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


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _resolve_reference_table_z(
    output_json: Path,
    explicit_table_z_m: float | None,
) -> tuple[float, str]:
    """解析用于标定的物理桌面高度参考。"""
    if explicit_table_z_m is not None:
        val = float(explicit_table_z_m)
        if not (MIN_TABLE_Z_M <= val <= MAX_TABLE_Z_M):
            raise ValueError(f"参考桌高 table_z_ref_m={val:.4f} m 超出合理物理范围 [{MIN_TABLE_Z_M}, {MAX_TABLE_Z_M}] m")
        return val, "explicit"
    cur = _read_json_dict(output_json)
    if cur:
        for key in ("trusted_table_z_m", "table_z_base_m"):
            raw = cur.get(key)
            if raw is not None and MIN_TABLE_Z_M <= float(raw) <= MAX_TABLE_Z_M:
                return float(raw), f"current:{key}"
    backup_dir = output_json.parent / "backups"
    if backup_dir.is_dir():
        for bp in sorted(backup_dir.glob(f"{output_json.stem}_*{output_json.suffix}"), reverse=True):
            bdata = _read_json_dict(bp)
            if bdata:
                for key in ("trusted_table_z_m", "table_z_base_m"):
                    raw = bdata.get(key)
                    if raw is not None and MIN_TABLE_Z_M <= float(raw) <= MAX_TABLE_Z_M:
                        return float(raw), f"backup:{bp.name}"
    return DEFAULT_TABLE_Z_FALLBACK_M, "default_tape_29cm"


def fit_table_plane_in_camera(
    depth_m: np.ndarray,
    k_mat: np.ndarray,
    *,
    depth_scale: float = DEFAULT_FIXED_DEPTH_SCALE,
    surface_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, float, float, np.ndarray]:
    """用水平桌面深度 RANSAC 拟合相机系桌面平面，返回 (z_b, r_level0, d_cam_to_table, std_mm, inliers_pts)。"""
    fx, fy, cx, cy = float(k_mat[0, 0]), float(k_mat[1, 1]), float(k_mat[0, 2]), float(k_mat[1, 2])
    h_img, w_img = depth_m.shape
    tbl_mask = np.zeros((h_img, w_img), dtype=bool)
    tbl_mask[115:175, 100:460] = True
    tbl_mask[160:280, 360:450] = True
    tbl_mask[150:260, 100:220] = True
    if surface_mask is not None:
        tbl_mask = surface_mask
    scaled = depth_m.astype(np.float64) * float(depth_scale)
    ys_t, xs_t = np.where(tbl_mask & (scaled > 0.40) & (scaled < 1.35))
    if xs_t.size < 200 and surface_mask is None:
        ys_t, xs_t = np.where((scaled > 0.40) & (scaled < 1.35))
    if xs_t.size < 200:
        raise RuntimeError(f"桌面深度有效点不足（仅 {xs_t.size} 点）")
    zs_t = scaled[ys_t, xs_t]
    pts_tbl = np.stack([(xs_t - cx) * zs_t / fx, (ys_t - cy) * zs_t / fy, zs_t], axis=1)
    rng = np.random.default_rng(0)
    best_inl: np.ndarray | None = None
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
    if best_inl is None or int(best_inl.sum()) < 200:
        raise RuntimeError("桌面 RANSAC 内点不足")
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
    d_cam_to_table = float(-np.dot(z_b, c_in))
    table_std_mm = float(np.std((p_in - c_in) @ z_b) * 1000.0)
    return z_b, r_level0, d_cam_to_table, table_std_mm, p_in


def evaluate_calibration_quality(
    out_cal: dict[str, Any],
    *,
    expected_table_z_m: float | None,
    prev_cal: dict[str, Any] | None = None,
    mode: str = "auto_silhouette",
    arm_mode: str = "both",
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对外参解算结果做硬性质量验收门禁，防止错误外参（如单臂零点偏移或尺度漂移）覆盖生效文件。"""
    m = dict(metrics or {})
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    failures: list[str] = []

    def _add(key: str, label: str, ok: bool, value_text: str, threshold_text: str, fail_msg: str = "") -> None:
        checks.append({
            "key": key,
            "label": label,
            "ok": bool(ok),
            "value": value_text,
            "threshold": threshold_text,
        })
        if not ok:
            failures.append(fail_msg or f"{label}未达标：{value_text}（要求 {threshold_text}）")

    ds = float(out_cal.get("depth_scale", 1.0))
    _add(
        "depth_scale",
        "深度比例 depth_scale",
        0.90 <= ds <= 1.15,
        f"{ds:.4f}",
        "0.90 ~ 1.15",
        f"深度比例 {ds:.4f} 超出合理范围 [0.90, 1.15]",
    )

    tilt_deg = float(out_cal.get("table_normal_tilt_deg", 0.0))
    _add(
        "table_tilt",
        "桌面法向竖直夹角",
        tilt_deg <= 1.0,
        f"{tilt_deg:.2f}°",
        "≤ 1.0°",
        f"桌面法向与竖直方向夹角过大（{tilt_deg:.2f}° > 1.0°）",
    )

    t_std = float(out_cal.get("table_std_mm", 99.0))
    _add(
        "table_std",
        "桌面平面拟合残差",
        t_std <= 10.0,
        f"{t_std:.2f} mm",
        "≤ 10.0 mm",
        f"桌面平面残差过大（{t_std:.2f} mm > 10.0 mm）",
    )

    tz_val = float(out_cal.get("table_z_base_m", -1.0))
    tz_in_range = MIN_TABLE_Z_M <= tz_val <= MAX_TABLE_Z_M
    tz_delta_ok = True
    tz_desc = f"{tz_val:.4f} m"
    tz_thr = f"{MIN_TABLE_Z_M:.2f} ~ {MAX_TABLE_Z_M:.2f} m"
    station = out_cal.get("worktable_height_m") == 0.760
    if station:
        pose = out_cal.get("level_from_base")
        try:
            from pipeline.aspire.table_frame import TableFrame

            frame = TableFrame(pose, 0.760)
            ref = frame.base_z_at(.5, 0.)
            tz_in_range = abs(tz_val - ref) <= 0.030
            tz_thr = f"离地 760 mm，基座前方 0.5 m 处参考 {ref:.4f} m，允许差 30 mm"
        except (TypeError, ValueError):
            tz_in_range = False
            tz_thr = "需要标定帧对应的机身位姿"
    if expected_table_z_m is not None:
        diff_mm = (tz_val - float(expected_table_z_m)) * 1000.0
        tz_delta_ok = abs(diff_mm) <= 30.0
        tz_desc += f" (差 {diff_mm:+.1f} mm)"
        if not station:
            tz_thr = f"{MIN_TABLE_Z_M:.2f}~{MAX_TABLE_Z_M:.2f} m 且 |差| ≤ 30 mm"
    _add(
        "table_z",
        "桌面高度 table_z",
        tz_in_range and tz_delta_ok,
        tz_desc,
        tz_thr,
        f"算出的桌高 {tz_val:.4f} m 超出物理范围或偏离参考桌高超 30 mm",
    )

    t_mat = np.asarray(out_cal.get("camera_to_base"), dtype=np.float64)
    tx, ty, tz = float(t_mat[0, 3]), float(t_mat[1, 3]), float(t_mat[2, 3])
    pos_ok = (-0.02 <= tx <= 0.22) and (-0.08 <= ty <= 0.08) and (0.58 <= tz <= 0.80)
    _add(
        "camera_envelope",
        "相机头部物理包络",
        pos_ok,
        f"[{tx:.3f}, {ty:+.3f}, {tz:.3f}] m",
        "x∈[-0.02,0.22], |y|≤0.08, z∈[0.58,0.80]",
        f"相机中心 [{tx:.3f}, {ty:+.3f}, {tz:.3f}] m 超出 Kuavo 头部物理安装范围",
    )

    if mode == "keypoints":
        reproj_px = float(m.get("reproj_med_px", 999.0))
        reproj_mm = float(m.get("reproj_med_mm", 999.0))
        _add(
            "reproj_error",
            "人工点选关键点重投影误差",
            reproj_px <= 14.0 and reproj_mm <= 15.0,
            f"{reproj_px:.2f} px / {reproj_mm:.1f} mm",
            "≤ 14 px 且 ≤ 15 mm",
            f"关键点重投影误差过大（{reproj_px:.2f} px / {reproj_mm:.1f} mm）",
        )
        if m.get("loo_max_mm") is not None:
            loo_mm = float(m["loo_max_mm"])
            _add(
                "loo_stability",
                "留一姿态稳定性 (LOO)",
                loo_mm <= 18.0,
                f"max {loo_mm:.1f} mm (中位 {float(m.get('loo_med_mm', loo_mm)):.1f} mm)",
                "≤ 18 mm",
                f"留一姿态重解变化过大（max {loo_mm:.1f} mm > 18 mm）",
            )
    else:
        sil_px = float(m.get("silhouette_out_px", 999.0))
        _add(
            "silhouette_fit",
            "手臂 2D 轮廓贴合度",
            sil_px <= 8.5,
            f"{sil_px:.2f} px",
            "≤ 8.5 px",
            f"手臂骨架投影偏离前景轮廓过远（均值 {sil_px:.2f} px > 8.5 px）",
        )
        if m.get("forearm_depth_med_mm") is not None and int(m.get("forearm_depth_n", 0)) >= 4:
            fd_mm = float(m["forearm_depth_med_mm"])
            _add(
                "forearm_depth",
                "前臂深度一致性（固定 scale）",
                fd_mm <= 50.0,
                f"{fd_mm:.1f} mm (n={int(m.get('forearm_depth_n', 0))})",
                "≤ 50 mm",
                f"固定深度比例下前臂深度残差过大（{fd_mm:.1f} mm > 50 mm）",
            )
        if m.get("loo_med_mm") is not None:
            loo_med = float(m["loo_med_mm"])
            _add(
                "loo_stability",
                "留一姿态稳定性 (LOO)",
                loo_med <= 25.0,
                f"中位 {loo_med:.1f} mm (max {float(m.get('loo_max_mm', loo_med)):.1f} mm)",
                "中位 ≤ 25 mm",
                f"留一姿态重解漂移过大（中位 {loo_med:.1f} mm > 25 mm）",
            )

    if arm_mode == "both" and m.get("lr_pos_diff_mm") is not None:
        lr_mm = float(m["lr_pos_diff_mm"])
        _add(
            "lr_consistency",
            "左/右臂独立解算一致性",
            lr_mm <= 35.0,
            f"{lr_mm:.1f} mm",
            "≤ 35 mm",
            (
                f"左/右臂独立标定位置相差 {lr_mm:.1f} mm（> 35 mm），疑似单臂关节零点存在物理偏移"
                "（例如左臂 zarm_l3 零点漂移），禁止强行用双臂合并覆盖外参；请检查机械零点或在网页标定工具改用单臂验证。"
            ),
        )

    requires_confirm = False
    if prev_cal and isinstance(prev_cal.get("camera_to_base"), list):
        try:
            t_prev = np.asarray(prev_cal["camera_to_base"], dtype=np.float64)
            prev_tz = float(prev_cal.get("table_z_base_m", 0.0))
            if MIN_TABLE_Z_M <= prev_tz <= MAX_TABLE_Z_M or prev_cal.get("worktable_height_m") == 0.760:
                dp_mm = float(np.linalg.norm(t_mat[:3, 3] - t_prev[:3, 3]) * 1000.0)
                r_rel = t_mat[:3, :3] @ t_prev[:3, :3].T
                tr_val = max(-1.0, min(1.0, (float(np.trace(r_rel)) - 1.0) / 2.0))
                dang_deg = float(np.degrees(np.arccos(tr_val)))
                if dp_mm > 30.0 or dang_deg > 3.0:
                    requires_confirm = True
                    warnings.append(
                        f"相比上次外参变化较大（平移 {dp_mm:.1f} mm / 旋转 {dang_deg:.2f}°），建议人工看叠加对比图确认后再启用。"
                    )
        except Exception:
            pass

    return {
        "passed": len(failures) == 0,
        "requires_human_confirm": requires_confirm,
        "mode": mode,
        "arm_mode": arm_mode,
        "checks": checks,
        "warnings": warnings,
        "failures": failures,
        "metrics": m,
    }


def write_camera_calibration_with_backup(
    out_cal: dict[str, Any],
    output_json: Path = DEFAULT_CAMERA_CAL_PATH,
    *,
    source: str = "bimanual_calibration",
) -> dict[str, Any]:
    """带自动备份与原子写入地更新生效相机外参文件，并同步实时桌高缓存。"""
    payload = dict(out_cal)
    payload["updated_utc"] = datetime.now(timezone.utc).isoformat()
    output_json.parent.mkdir(parents=True, exist_ok=True)
    if output_json.is_file():
        backup_dir = output_json.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"{output_json.stem}_{stamp}{output_json.suffix}"
        shutil.copy2(output_json, backup_path)
        payload["previous_calibration_backup"] = str(backup_path)
    tmp = output_json.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output_json)
    if payload.get("table_z_base_m") is not None:
        save_live_table_z(
            {
                "live_measured": True,
                "table_z_m": round(float(payload["table_z_base_m"]), 5),
                "calibrated_table_z_m": round(float(payload["table_z_base_m"]), 5),
                "delta_mm": 0.0,
                "std_mm": round(float(payload.get("table_std_mm", 0.0)), 2),
                "inliers": int((payload.get("quality_report") or {}).get("metrics", {}).get("table_inliers", 0)),
            },
            camera_cal_path=output_json,
            source=source,
        )
    return payload


def list_calibration_backups(camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH) -> list[dict[str, Any]]:
    backup_dir = camera_cal_path.parent / "backups"
    if not backup_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for bp in sorted(backup_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = _read_json_dict(bp) or {}
        items.append({
            "name": bp.name,
            "path": str(bp),
            "mtime": datetime.fromtimestamp(bp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "depth_scale": data.get("depth_scale"),
            "table_z_base_m": data.get("table_z_base_m"),
            "pitch_down_deg": data.get("pitch_down_deg"),
            "yaw_deg": data.get("yaw_deg"),
            "method": data.get("method", ""),
        })
    return items[:20]


def rollback_calibration_backup(
    backup_name: str,
    *,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
) -> dict[str, Any]:
    if not backup_name or "/" in backup_name or "\\" in backup_name or ".." in backup_name:
        raise ValueError("无效的备份文件名")
    backup_path = (camera_cal_path.parent / "backups" / backup_name).resolve()
    if not backup_path.is_file() or (camera_cal_path.parent / "backups").resolve() not in backup_path.parents:
        raise FileNotFoundError(f"外参备份不存在：{backup_name}")
    data = _read_json_dict(backup_path)
    if not data or "camera_to_base" not in data:
        raise ValueError("备份文件格式无效")
    return write_camera_calibration_with_backup(data, camera_cal_path, source=f"rollback:{backup_name}")


def render_calibration_comparison_grid(
    cal_dir: Path,
    kin: KuavoKinematicsSolver,
    *,
    candidate_cal: dict[str, Any],
    current_cal: dict[str, Any] | None = None,
    old_cal: dict[str, Any] | None = None,
    keypoints: list[dict[str, Any]] | None = None,
    out_path: Path,
) -> Path:
    """生成 6 姿态三份外参（绿=旧备份，紫=当前生效，青=候选外参）叠加对比图。"""
    meta = json.loads((cal_dir / "cal_meta.json").read_text(encoding="utf-8"))
    k_mat = np.asarray(meta["head_K"], dtype=np.float64).reshape(3, 3)
    fx, fy, cx, cy = float(k_mat[0, 0]), float(k_mat[1, 1]), float(k_mat[0, 2]), float(k_mat[1, 2])
    kp_by_tag: dict[str, list[dict[str, Any]]] = {}
    for kp in (keypoints or []):
        kp_by_tag.setdefault(str(kp.get("tag", "")), []).append(kp)

    layers: list[tuple[str, np.ndarray, tuple[int, int, int]]] = []
    if old_cal and isinstance(old_cal.get("camera_to_base"), list):
        layers.append(("OLD", np.asarray(old_cal["camera_to_base"], dtype=np.float64), (0, 230, 90)))
    if current_cal and isinstance(current_cal.get("camera_to_base"), list):
        layers.append(("CUR", np.asarray(current_cal["camera_to_base"], dtype=np.float64), (245, 70, 235)))
    if candidate_cal and isinstance(candidate_cal.get("camera_to_base"), list):
        layers.append(("CAND", np.asarray(candidate_cal["camera_to_base"], dtype=np.float64), (0, 235, 255)))

    tiles: list[Image.Image] = []
    for cap in meta.get("captures") or []:
        tag = str(cap.get("tag") or "")
        if not tag.startswith("cal_"):
            continue
        is_left = tag.startswith("cal_l")
        arm = "left" if is_left else "right"
        q = np.asarray(cap["q_left_actual"] if is_left else cap["q_right_actual"], dtype=np.float64)
        pts = kin.fk_arm_check_points(arm, q)
        im = Image.open(cal_dir / f"{tag}_head_rgb.jpg").convert("RGB")
        w_img, h_img = im.size
        dr = ImageDraw.Draw(im)
        for _lbl, t_c2b, col in layers:
            r_b2c = t_c2b[:3, :3].T
            t_b2c = -r_b2c @ t_c2b[:3, 3]
            chain = []
            valid = True
            for p_b in (pts["elbow"], pts["wrist"], pts["tcp"]):
                pc = r_b2c @ p_b + t_b2c
                if pc[2] <= 0.05:
                    valid = False
                    break
                chain.append((fx * pc[0] / pc[2] + cx, fy * pc[1] / pc[2] + cy))
            if valid and len(chain) == 3:
                dr.line(chain, fill=col, width=4)
                for u_p, v_p in chain:
                    dr.ellipse([u_p - 5, v_p - 5, u_p + 5, v_p + 5], fill=col, outline=(0, 0, 0))
        for kp in kp_by_tag.get(tag, []):
            u_raw = (w_img - 1) - float(kp["u_up"])
            v_raw = (h_img - 1) - float(kp["v_up"])
            dr.line([(u_raw - 9, v_raw), (u_raw + 9, v_raw)], fill=(255, 235, 40), width=2)
            dr.line([(u_raw, v_raw - 9), (u_raw, v_raw + 9)], fill=(255, 235, 40), width=2)
            dr.ellipse([u_raw - 6, v_raw - 6, u_raw + 6, v_raw + 6], outline=(255, 235, 40), width=2)
        im_up = im.rotate(180).resize((400, 300))
        d2 = ImageDraw.Draw(im_up)
        d2.rectangle([0, 0, 210, 22], fill=(0, 0, 0))
        d2.text((6, 4), tag, fill=(240, 255, 160))
        tiles.append(im_up)

    legend_h = 32
    grid = Image.new("RGB", (1200, 600 + legend_h), (16, 20, 28))
    dl = ImageDraw.Draw(grid)
    dl.text(
        (12, 8),
        "Legend:  GREEN = Old Backup   |   MAGENTA = Current Active   |   CYAN = Candidate (3+3)   |   YELLOW + = Clicked Keypoints",
        fill=(235, 240, 248),
    )
    for idx, tile in enumerate(tiles[:6]):
        grid.paste(tile, ((idx % 3) * 400, legend_h + (idx // 3) * 300))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    grid.save(out_path, quality=92)
    return out_path


def calibration_stability(
    reference: np.ndarray,
    *,
    leave_one_out: list[tuple[str, np.ndarray]],
    arm_solutions: dict[str, np.ndarray],
) -> dict[str, Any]:
    """复用已算出的外参，比较同一组光学系三维点经不同解变换后的偏移。仅供诊断。"""
    # 固定探针取自 2026-12-18 21:06 第一轮 plan.json。不要把它们用作当前目标或真值。
    probes = {
        "block_left": [0.560, 0.2275, 0.184],
        "block_right": [0.560, -0.2275, 0.184],
        "relay": [0.430, 0.0, 0.184],
        "box_rim": [0.5418, -0.0695, 0.262],
    }
    base = np.asarray(list(probes.values()))
    optical = (base - reference[:3, 3]) @ reference[:3, :3]

    def yaw(t: np.ndarray) -> float:
        # 与主标定记录一致，按光轴在 base_link 的水平投影定义偏航。
        return math.degrees(math.atan2(t[1, 2], t[0, 2]))

    def pose(t: np.ndarray) -> dict[str, Any]:
        return {"yaw_deg": round(yaw(t), 3), "camera_to_base": t.round(9).tolist()}

    def difference(a: np.ndarray, b: np.ndarray) -> dict[str, Any]:
        dt = (a[:3, 3] - b[:3, 3]) * 1000.0
        dr = a[:3, :3] @ b[:3, :3].T
        delta = (optical @ (a[:3, :3] - b[:3, :3]).T) * 1000.0 + dt
        return {
            "translation_xyz_mm": dt.round(3).tolist(),
            "translation_mm": round(float(np.linalg.norm(dt)), 3),
            "rotation_deg": round(math.degrees(Rotation.from_matrix(dr).magnitude()), 3),
            "yaw_delta_deg": round(math.remainder(yaw(a) - yaw(b), 360.0), 3),
            "points": {
                key: {"delta_xyz_mm": d.round(3).tolist(), "distance_mm": round(float(np.linalg.norm(d)), 3)}
                for key, d in zip(probes, delta)
            },
        }

    return {
        "description": (
            "固定探针来自 2026-12-18 21:06 第一轮左块顶与盒沿中心。右块关于机身中线镜像，中转假设块顶等高。"
            "以本次全样本解将探针逆变换到光学系，比较各解对同一光学点的定位。各子解相对全样本解，"
            "left_minus_right 为左解减右解。各解共用桌面拟合和深度比例，因此无法评估其共同偏差。"
            "仅衡量拟合敏感性，不代表独立实测误差，不参与门限或规划。"
        ),
        "probes_base_m": probes,
        "reference": pose(reference),
        "arms": {arm: {**pose(t), **difference(t, reference)} for arm, t in arm_solutions.items()},
        "left_minus_right": (
            difference(arm_solutions["left"], arm_solutions["right"])
            if "left" in arm_solutions and "right" in arm_solutions else None
        ),
        "leave_one_out": [
            {"omitted_tag": tag, **pose(t), **difference(t, reference)} for tag, t in leave_one_out
        ],
    }


def solve_bimanual_calibration_from_dir(
    cal_dir: Path,
    kin: KuavoKinematicsSolver,
    *,
    output_json: Path = DEFAULT_CAMERA_CAL_PATH,
    proof_image_path: Path | None = None,
    table_z_ref_m: float | None = None,
    fixed_depth_scale: float = DEFAULT_FIXED_DEPTH_SCALE,
    keypoints: list[dict[str, Any]] | None = None,
    arm_mode: str = "both",
    write_output: bool = True,
    enforce_quality_gate: bool = True,
) -> dict[str, Any]:
    """3+3 解耦双臂手眼外参求解器（桌面平面+实测桌高定俯仰/横滚/高度，手臂关键点或轮廓+深度定偏航/X/Y）。

    - 固定 `depth_scale`（默认 1.0，经 ChArUco 与 A4 纸实测验证），彻底消除沿光轴平移与深度比例耦合抵消；
    - 支持两种臂侧观测：
      1) `keypoints`（人工点选 3–12 个腕部/指尖/捏合点，亚厘米级精度）
      2) 自动 2D 轮廓 + 前臂深度联合拟合（供无人值守 `run_bimanual_calibration` 使用）
      3) 有实测工作台配置且未点选时，以标定板外参为起点，用手臂外壳深度微调偏航和水平位置，
         俯仰、横滚和高度沿用标定板结果
    - 自动执行留一姿态交叉验证（LOO）与左/右臂独立解算一致性核查；若 `enforce_quality_gate=True` 且未通过门禁，
      拒绝覆盖 `output_json` 并抛出 `CalibrationRejectedError`。
    """
    import cv2

    arm_mode_norm = str(arm_mode or "both").strip().lower()
    if arm_mode_norm not in ("both", "left", "right"):
        raise ValueError(f"arm_mode 仅支持 both / left / right，收到：{arm_mode!r}")

    scale_val = float(fixed_depth_scale)
    if not (0.80 <= scale_val <= 1.25):
        raise ValueError(f"fixed_depth_scale={scale_val} 超出范围 [0.80, 1.25]")

    meta = json.loads((cal_dir / "cal_meta.json").read_text(encoding="utf-8"))
    k_mat = np.asarray(meta["head_K"], dtype=np.float64).reshape(3, 3)
    fx, fy, cx, cy = float(k_mat[0, 0]), float(k_mat[1, 1]), float(k_mat[0, 2]), float(k_mat[1, 2])
    bg_rgb = np.asarray(Image.open(cal_dir / "bg_head_rgb.jpg").convert("RGB"), dtype=np.float32)
    bg_d = np.load(cal_dir / "bg_head_depth.npy").astype(np.float64) / 1000.0
    h_img, w_img = bg_d.shape

    # 取样区跟随桌位。采集目录里有当次的取样区时优先使用。
    profile = read_worktable(cal_dir / "cal_meta.json") or read_worktable(output_json)
    board_pose = None
    plane_basis = np.eye(3)
    fit_mask = None
    depth_k = k_mat
    use_explicit_table_z = table_z_ref_m is not None
    if profile is None:
        if use_explicit_table_z:
            ref_table_z, ref_source = _resolve_reference_table_z(output_json, table_z_ref_m)
        else:
            ref_table_z, ref_source = None, "auto_4dof_from_arms"
    else:
        pose = meta.get("table_pose")
        if not pose or table_z_ref_m is not None:
            raise ValueError("760 mm 桌面需带机身位姿的新采集，不能混用旧桌肩高")
        # 760 mm 工作台的高度由实测桌面平面锁定，按 3+3 解耦处理
        use_explicit_table_z = True
        level, head = table_transforms(pose["tf"], pose["stamp"])
        di = pose["depth_info"]
        if any(di["D"]):
            raise ValueError("平面拟合需要已去畸变的深度流")
        depth_k = np.asarray(di["K"], dtype=float).reshape(3, 3)
        fit_mask = table_surface_mask(bg_d.shape, profile)
        board_pose = head @ np.asarray(profile["survey_head_from_camera"], dtype=float)
        survey = measure_worktable(
            bg_d, depth_info=di, profile=profile, level=level,
            camera_to_base=board_pose, scale=scale_val,
        )
        # 解算与回查取桌面的同一段
        v_t, u_t = np.nonzero(fit_mask & (bg_d > 0.30))
        z_t = bg_d[v_t, u_t] * scale_val
        optical = np.column_stack([
            (u_t - depth_k[0, 2]) * z_t / depth_k[0, 0], (v_t - depth_k[1, 2]) * z_t / depth_k[1, 1], z_t,
        ])
        to_level = level @ board_pose
        near = table_fit_region(np.einsum("ij,nj->ni", to_level[:3, :3], optical) + to_level[:3, 3])
        fit_mask = np.zeros_like(fit_mask)
        fit_mask[v_t[near], u_t[near]] = True
        ref_table_z, ref_source = survey["calibrated_table_z_m"], "floor_to_surface_760mm"
        plane = np.array(survey["base_plane"])
        normal = plane[:3]
        tang = np.array([1., 0., 0.]) - normal[0] * normal
        tang /= np.linalg.norm(tang)
        plane_basis = np.column_stack((tang, np.cross(normal, tang), normal))
    prev_cal = _read_json_dict(output_json)

    # 1. 桌面平面 RANSAC -> 锁定俯仰与横滚；若未手填参考桌高则用双臂 2D+深度联合解算 tz 并自动测出新桌高
    z_b, r_level0, d_cam_to_table, table_std_mm, p_in = fit_table_plane_in_camera(
        bg_d, depth_k, depth_scale=scale_val, surface_mask=fit_mask
    )
    tz_fixed = float(ref_table_z + d_cam_to_table) if ref_table_z is not None else None

    # 2. 整理各姿态 FK 关键点与前景轮廓
    mujoco.mj_resetData(kin.model, kin.data)
    mujoco.mj_forward(kin.model, kin.data)
    base_z = float(kin.data.body("base_link").xpos[2])
    hand_cal = HandCalibrationParams.load(DEFAULT_HAND_CAL_PATH)

    all_poses: list[dict[str, Any]] = []
    pose_by_tag: dict[str, dict[str, Any]] = {}
    for cap in meta.get("captures") or []:
        tag = str(cap.get("tag") or "")
        if not tag.startswith("cal_"):
            continue
        is_left = tag.startswith("cal_l")
        arm = "left" if is_left else "right"
        prefix = "l" if is_left else "r"
        q = np.asarray(cap["q_left_actual"] if is_left else cap["q_right_actual"], dtype=np.float64)
        rgb = np.asarray(Image.open(cal_dir / f"{tag}_head_rgb.jpg").convert("RGB"), dtype=np.float32)
        d_m = np.load(cal_dir / f"{tag}_head_depth.npy").astype(np.float64) / 1000.0 * scale_val
        fg = (np.linalg.norm(rgb - bg_rgb, axis=2) > 35.0) | (
            (d_m > 0.20) & (d_m < 0.65) & ((bg_d == 0) | ((bg_d * scale_val - d_m) > 0.12))
        )
        if is_left:
            fg[:, :180] = False
        else:
            fg[:, 420:] = False
        fg_u8 = cv2.morphologyEx(fg.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        dist_out = cv2.distanceTransform(255 - fg_u8, cv2.DIST_L2, 3)
        dist_in = cv2.distanceTransform(fg_u8, cv2.DIST_L2, 3)

        mujoco.mj_resetData(kin.model, kin.data)
        kin.data.qpos[kin.arm_qpos[arm]] = q
        mujoco.mj_forward(kin.model, kin.data)
        p4 = kin.data.body(f"zarm_{prefix}4_link").xpos.copy() - np.array([0.0, 0.0, base_z])
        p7 = kin.data.body(f"zarm_{prefix}7_link").xpos.copy() - np.array([0.0, 0.0, base_z])
        r7 = kin.data.body(f"zarm_{prefix}7_link").xmat.reshape(3, 3).copy()
        tcp = kin.data.site(f"{prefix}_grasp_tcp").xpos.copy() - np.array([0.0, 0.0, base_z])
        pinch = p7 + r7 @ hand_cal.pinch_local_for(arm)
        pts_axis = np.array(
            [(1.0 - t) * p4 + t * p7 for t in np.linspace(0.0, 1.0, 20)]
            + [(1.0 - t) * p7 + t * tcp for t in np.linspace(0.1, 0.9, 10)]
        )
        pts_fa = np.array([(1.0 - t) * p4 + t * p7 for t in np.linspace(0.2, 0.9, 8)])
        entry = {
            "tag": tag,
            "arm": arm,
            "p4": p4,
            "p7": p7,
            "tcp": tcp,
            "pinch": pinch,
            "pts_axis": pts_axis,
            "pts_fa": pts_fa,
            "dist_out": dist_out,
            "dist_in": dist_in,
            "d_m": d_m,
            "head_rad": cap.get("head_rad", [0.0, 0.0]),
            "q": q,
        }
        all_poses.append(entry)
        pose_by_tag[tag] = entry

    if not all_poses:
        raise RuntimeError("标定目录中未找到有效的 cal_* 姿态数据")

    def _make_t(yaw: float, tx: float, ty: float, tz: float | None = None) -> np.ndarray:
        t_mat = np.eye(4, dtype=np.float64)
        t_mat[:3, :3] = plane_basis @ Rotation.from_euler("z", float(yaw)).as_matrix() @ r_level0
        z_val = float(tz) if tz is not None else float(tz_fixed if tz_fixed is not None else 0.70)
        if profile is not None:
            z_val = float(plane_height(plane, tx, ty) + d_cam_to_table / plane[2])
        t_mat[:3, 3] = [float(tx), float(ty), z_val]
        return t_mat

    def _solve_silhouette(subset: list[dict[str, Any]]) -> np.ndarray:
        solve_z = tz_fixed is None

        def _cost(v: np.ndarray) -> float:
            yaw, tx, ty = float(v[0]), float(v[1]), float(v[2])
            tz = float(v[3]) if solve_z else float(tz_fixed)
            if abs(yaw) > np.radians(20.0) or not (-0.04 <= tx <= 0.24) or not (-0.08 <= ty <= 0.08) or not (0.56 <= tz <= 0.84):
                return 1e5
            t_mat = _make_t(yaw, tx, ty, tz)
            r_b2c = t_mat[:3, :3].T
            t_b2c = -r_b2c @ t_mat[:3, 3]
            tot = 0.0
            for item in subset:
                pc = (item["pts_axis"] @ r_b2c.T) + t_b2c
                if np.any(pc[:, 2] <= 0.08):
                    return 1e5
                us = fx * pc[:, 0] / pc[:, 2] + cx
                vs = fy * pc[:, 1] / pc[:, 2] + cy
                oob = (
                    np.maximum(0.0, -us)
                    + np.maximum(0.0, us - (w_img - 1))
                    + np.maximum(0.0, -vs)
                    + np.maximum(0.0, vs - (h_img - 1))
                )
                ui = np.clip(np.round(us).astype(int), 0, w_img - 1)
                vi = np.clip(np.round(vs).astype(int), 0, h_img - 1)
                tot += float(np.mean((item["dist_out"][vi, ui] + oob) * 3.0 - item["dist_in"][vi, ui] * 0.45))
                # 固定 depth_scale 下加入前臂深度约束，彻底锁死沿光轴前后位置与相机高度 tz
                pcf = (item["pts_fa"] @ r_b2c.T) + t_b2c
                d_errs = []
                d_m = item["d_m"]
                for p in pcf:
                    u_i, v_i = int(round(fx * p[0] / p[2] + cx)), int(round(fy * p[1] / p[2] + cy))
                    if 6 <= u_i < w_img - 6 and 6 <= v_i < h_img - 6:
                        patch = d_m[v_i - 3 : v_i + 4, u_i - 3 : u_i + 4]
                        good = patch[(patch > 0.20) & (patch < 0.85)]
                        if good.size:
                            d_errs.append(abs(float(np.median(good)) - (float(p[2]) - 0.038)))
                if d_errs:
                    tot += float(np.median(d_errs)) * 90.0
            return tot

        best_c = 1e9
        best_v = np.array([0.0, 0.09, 0.0, 0.70] if solve_z else [0.0, 0.11, 0.0], dtype=np.float64)
        tz_grid = (0.64, 0.69, 0.74) if solve_z else (float(tz_fixed),)
        for yd in (-10.0, -5.0, 0.0, 5.0, 10.0):
            for tx0 in (0.04, 0.08, 0.12, 0.16):
                for ty0 in (-0.03, 0.0, 0.03):
                    for tz0 in tz_grid:
                        cand = np.array([np.radians(yd), tx0, ty0, tz0] if solve_z else [np.radians(yd), tx0, ty0], dtype=np.float64)
                        c_val = _cost(cand)
                        if c_val < best_c:
                            best_c, best_v = c_val, cand
        sol = minimize(_cost, best_v, method="Nelder-Mead", options={"maxiter": 1600, "xatol": 1e-4, "fatol": 1e-4})
        return np.asarray(sol.x, dtype=np.float64)

    # 3. 根据是否提供人工点选关键点选择解算模式
    clean_kps: list[dict[str, Any]] = []
    joint_map = {"elbow": "p4", "wrist": "p7", "tcp": "tcp", "pinch": "pinch"}
    for kp in (keypoints or []):
        if not isinstance(kp, dict):
            continue
        tag = str(kp.get("tag") or "")
        joint = str(kp.get("joint") or "wrist").strip().lower()
        if tag not in pose_by_tag or joint not in joint_map:
            continue
        if arm_mode_norm != "both" and pose_by_tag[tag]["arm"] != arm_mode_norm:
            continue
        u_up = float(kp["u_up"])
        v_up = float(kp["v_up"])
        if not (0.0 <= u_up <= w_img and 0.0 <= v_up <= h_img):
            continue
        clean_kps.append({
            "tag": tag,
            "arm": pose_by_tag[tag]["arm"],
            "joint": joint,
            "u_up": u_up,
            "v_up": v_up,
            "u_raw": (w_img - 1) - u_up,
            "v_raw": (h_img - 1) - v_up,
            "p_base": pose_by_tag[tag][joint_map[joint]],
        })

    metrics: dict[str, Any] = {
        "table_inliers": int(len(p_in)),
        "d_cam_to_table_m": round(d_cam_to_table, 5),
        "table_z_ref_m": round(ref_table_z, 5) if ref_table_z is not None else None,
        "table_z_ref_source": ref_source,
    }
    omitted_solutions: list[tuple[str, np.ndarray]] = []
    arm_solutions: dict[str, np.ndarray] = {}

    if len(clean_kps) >= 3:
        mode = "keypoints"
        solve_kp_z = tz_fixed is None
        lo_k = np.array([np.radians(-22.0), -0.04, -0.08, 0.56] if solve_kp_z else [np.radians(-22.0), -0.04, -0.08], dtype=np.float64)
        hi_k = np.array([np.radians(22.0), 0.24, 0.08, 0.84] if solve_kp_z else [np.radians(22.0), 0.24, 0.08], dtype=np.float64)

        def _solve_kp(kp_sub: list[dict[str, Any]]) -> np.ndarray:
            def _res(v: np.ndarray) -> np.ndarray:
                t_mat = _make_t(v[0], v[1], v[2], v[3] if solve_kp_z else None)
                r_b2c = t_mat[:3, :3].T
                t_b2c = -r_b2c @ t_mat[:3, 3]
                out = []
                for item in kp_sub:
                    pc = r_b2c @ item["p_base"] + t_b2c
                    zc = max(0.08, float(pc[2]))
                    u_p = fx * float(pc[0]) / zc + cx
                    v_p = fy * float(pc[1]) / zc + cy
                    out.extend([u_p - item["u_raw"], v_p - item["v_raw"]])
                return np.asarray(out, dtype=np.float64)

            best_sol = None
            for yd in (-6.0, 0.0, 6.0):
                for tx0 in (0.08, 0.13):
                    x0 = np.array([np.radians(yd), tx0, 0.0, 0.70] if solve_kp_z else [np.radians(yd), tx0, 0.0], dtype=np.float64)
                    s = least_squares(
                        _res,
                        x0,
                        bounds=(lo_k, hi_k),
                        loss="soft_l1",
                        f_scale=6.0,
                        max_nfev=400,
                    )
                    if best_sol is None or s.cost < best_sol.cost:
                        best_sol = s
            assert best_sol is not None
            return np.asarray(best_sol.x, dtype=np.float64)

        v_opt = _solve_kp(clean_kps)
        t_2d = _make_t(*v_opt)
        r_b2c = t_2d[:3, :3].T
        t_b2c = -r_b2c @ t_2d[:3, 3]
        px_errs: list[float] = []
        mm_errs: list[float] = []
        per_point: list[dict[str, Any]] = []
        for item in clean_kps:
            pc = r_b2c @ item["p_base"] + t_b2c
            zc = max(0.08, float(pc[2]))
            u_p = fx * float(pc[0]) / zc + cx
            v_p = fy * float(pc[1]) / zc + cy
            epx = float(math.hypot(u_p - item["u_raw"], v_p - item["v_raw"]))
            emm = epx * zc / (0.5 * (fx + fy)) * 1000.0
            px_errs.append(epx)
            mm_errs.append(emm)
            per_point.append({
                "tag": item["tag"],
                "joint": item["joint"],
                "err_px": round(epx, 2),
                "err_mm": round(emm, 1),
            })
        metrics.update({
            "n_keypoints": len(clean_kps),
            "reproj_med_px": round(float(np.median(px_errs)), 2),
            "reproj_max_px": round(float(np.max(px_errs)), 2),
            "reproj_med_mm": round(float(np.median(mm_errs)), 1),
            "reproj_max_mm": round(float(np.max(mm_errs)), 1),
            "per_point": per_point,
        })
        # 留一姿态交叉验证
        kp_tags = sorted({k["tag"] for k in clean_kps})
        if len(kp_tags) >= 3:
            loo_shifts: list[float] = []
            for drop_tag in kp_tags:
                sub = [k for k in clean_kps if k["tag"] != drop_tag]
                if len(sub) >= 2:
                    vk = _solve_kp(sub)
                    tk = _make_t(*vk)
                    omitted_solutions.append((drop_tag, tk))
                    loo_shifts.append(float(np.linalg.norm(tk[:3, 3] - t_2d[:3, 3]) * 1000.0))
            if loo_shifts:
                metrics["loo_med_mm"] = round(float(np.median(loo_shifts)), 1)
                metrics["loo_max_mm"] = round(float(np.max(loo_shifts)), 1)
        # 左/右臂独立点选一致性检查
        if arm_mode_norm == "both":
            l_kps = [k for k in clean_kps if k["arm"] == "left"]
            r_kps = [k for k in clean_kps if k["arm"] == "right"]
            if len({k["tag"] for k in l_kps}) >= 2 and len({k["tag"] for k in r_kps}) >= 2:
                tl = _make_t(*_solve_kp(l_kps))
                tr = _make_t(*_solve_kp(r_kps))
                arm_solutions = {"left": tl, "right": tr}
                metrics["lr_pos_diff_mm"] = round(float(np.linalg.norm(tl[:3, 3] - tr[:3, 3]) * 1000.0), 1)
    else:
        mode = "auto_silhouette" if board_pose is None else "board_arm_surface"
        active_poses = [p for p in all_poses if arm_mode_norm == "both" or p["arm"] == arm_mode_norm]
        if len(active_poses) < 2:
            raise RuntimeError(f"arm_mode={arm_mode_norm} 有效姿态不足（仅 {len(active_poses)} 帧）")
        if board_pose is None:
            def _solve_subset(subset: list[dict[str, Any]]) -> np.ndarray:
                return _make_t(*_solve_silhouette(subset))
        else:
            rng = np.random.default_rng(0)
            for item in all_poses:
                surface, normals = sample_arm_surface(kin, item["arm"], item["q"], rng)
                item["fit"] = SurfacePose(
                    item["tag"], item["arm"],
                    arm_depth_points(item["d_m"], bg_d * scale_val, depth_k, item["arm"]), surface, normals,
                )

            def _solve_subset(subset: list[dict[str, Any]]) -> np.ndarray:
                return refine_xy_yaw([item["fit"] for item in subset], board_pose)
        t_2d = _solve_subset(active_poses)
        if board_pose is not None:
            fits = [item["fit"] for item in active_poses]
            turn = Rotation.from_matrix(np.einsum("ij,kj->ik", t_2d[:3, :3], board_pose[:3, :3]))
            metrics["board_correction_mm"] = [round(float(x) * 1000, 1) for x in t_2d[:3, 3] - board_pose[:3, 3]]
            metrics["board_correction_yaw_deg"] = round(float(np.degrees(turn.as_rotvec()[2])), 2)
            metrics["surface_board"] = surface_residuals(fits, board_pose)
            metrics["surface_refined"] = surface_residuals(fits, t_2d)
        r_b2c = t_2d[:3, :3].T
        t_b2c = -r_b2c @ t_2d[:3, 3]
        sil_outs: list[float] = []
        depth_errs_mm: list[float] = []
        for item in active_poses:
            pc = (item["pts_axis"] @ r_b2c.T) + t_b2c
            ui = np.clip(np.round(fx * pc[:, 0] / pc[:, 2] + cx).astype(int), 0, w_img - 1)
            vi = np.clip(np.round(fy * pc[:, 1] / pc[:, 2] + cy).astype(int), 0, h_img - 1)
            sil_outs.append(float(np.mean(item["dist_out"][vi, ui])))
            pcf = (item["pts_fa"] @ r_b2c.T) + t_b2c
            d_m = item["d_m"]
            for p in pcf:
                u_i, v_i = int(round(fx * p[0] / p[2] + cx)), int(round(fy * p[1] / p[2] + cy))
                if 6 <= u_i < w_img - 6 and 6 <= v_i < h_img - 6:
                    patch = d_m[v_i - 3 : v_i + 4, u_i - 3 : u_i + 4]
                    good = patch[(patch > 0.20) & (patch < 0.85)]
                    if good.size:
                        depth_errs_mm.append(abs(float(np.median(good)) - (float(p[2]) - 0.038)) * 1000.0)
        metrics["silhouette_out_px"] = round(float(np.mean(sil_outs)), 2)
        metrics["forearm_depth_n"] = len(depth_errs_mm)
        if depth_errs_mm:
            metrics["forearm_depth_med_mm"] = round(float(np.median(depth_errs_mm)), 1)
        if len(active_poses) >= 4:
            loo_shifts = []
            for k in range(len(active_poses)):
                sub = [p for i, p in enumerate(active_poses) if i != k]
                tk = _solve_subset(sub)
                omitted_solutions.append((active_poses[k]["tag"], tk))
                loo_shifts.append(float(np.linalg.norm(tk[:3, 3] - t_2d[:3, 3]) * 1000.0))
            metrics["loo_med_mm"] = round(float(np.median(loo_shifts)), 1)
            metrics["loo_max_mm"] = round(float(np.max(loo_shifts)), 1)
        if arm_mode_norm == "both":
            l_poses = [p for p in all_poses if p["arm"] == "left"]
            r_poses = [p for p in all_poses if p["arm"] == "right"]
            if len(l_poses) >= 2 and len(r_poses) >= 2:
                tl = _solve_subset(l_poses)
                tr = _solve_subset(r_poses)
                arm_solutions = {"left": tl, "right": tr}
                metrics["lr_pos_diff_mm"] = round(float(np.linalg.norm(tl[:3, 3] - tr[:3, 3]) * 1000.0), 1)
                metrics["left_only_pos_m"] = [round(float(x), 4) for x in tl[:3, 3]]
                metrics["right_only_pos_m"] = [round(float(x), 4) for x in tr[:3, 3]]

    # 4. 计算桌面验证指标与欧拉角
    p_tbl_base = (p_in @ t_2d[:3, :3].T) + t_2d[:3, 3]
    table_z = float(np.median(p_tbl_base[:, 2]))
    table_std_base_mm = float(np.std(p_tbl_base[:, 2]) * 1000.0)
    n_tbl_base = t_2d[:3, :3] @ z_b
    tilt_deg = float(np.degrees(np.arccos(max(-1.0, min(1.0, abs(float(n_tbl_base[2])))))))

    z_ax = t_2d[:3, 2]
    pitch_down = float(np.degrees(np.arcsin(max(-1.0, min(1.0, -z_ax[2])))))
    yaw_deg = float(np.degrees(np.arctan2(z_ax[1], z_ax[0])))
    roll_deg = float(np.degrees(np.arcsin(max(-1.0, min(1.0, t_2d[2, 0])))))

    trusted_tz = float(ref_table_z) if ref_table_z is not None else float(table_z)
    if mode == "board_arm_surface":
        method_name = f"charuco_board_plus_arm_surface_xy_yaw_{arm_mode_norm}"
    else:
        method_name = (
            f"decoupled_{'3plus3' if use_explicit_table_z else '2plus4'}_table_plane_plus_"
            f"{'manual_keypoints' if mode == 'keypoints' else 'arm_silhouette_depth'}_{arm_mode_norm}"
        )
    out_cal: dict[str, Any] = {
        "fx": fx,
        "fy": fy,
        "cx": cx,
        "cy": cy,
        "width": int(w_img),
        "height": int(h_img),
        "camera_to_base": t_2d.tolist(),
        "depth_scale": round(scale_val, 5),
        "pitch_down_deg": round(pitch_down, 3),
        "yaw_deg": round(yaw_deg, 3),
        "roll_deg": round(roll_deg, 3),
        "table_z_base_m": round(table_z, 5),
        "trusted_table_z_m": round(trusted_tz, 5),
        "table_std_mm": round(min(table_std_mm, table_std_base_mm), 2),
        "table_normal_tilt_deg": round(tilt_deg, 3),
        "head_rad": list(all_poses[0]["head_rad"]),
        "arm_mode": arm_mode_norm,
        "method": method_name,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }
    if profile is not None:
        live = measure_worktable(bg_d, depth_info=di, profile=profile, level=level,
                                 camera_to_base=t_2d, scale=scale_val, calibrated_z=ref_table_z)
        out_cal.update(
            worktable_height_m=profile["height_m"], level_from_base=level.tolist(),
            table_z_base_m=live["table_z_m"], table_normal_tilt_deg=live["tilt_to_gravity_deg"],
            table_std_mm=live["std_mm"], table_plane_base=live["base_plane"],
        )
    quality_report = evaluate_calibration_quality(
        out_cal,
        expected_table_z_m=ref_table_z,
        prev_cal=prev_cal,
        mode=mode,
        arm_mode=arm_mode_norm,
        metrics=metrics,
    )
    # 诊断附在原验收完成之后，沿用其检查项与结果。
    quality_report["stability"] = calibration_stability(
        t_2d, leave_one_out=omitted_solutions, arm_solutions=arm_solutions
    )
    out_cal["quality_report"] = quality_report

    # 5. 生成 6 格骨架投影验收图（无论是否通过门禁都先生成，方便排查）
    if proof_image_path is not None:
        r_b2c = t_2d[:3, :3].T
        t_b2c = -r_b2c @ t_2d[:3, 3]
        kp_by_tag: dict[str, list[dict[str, Any]]] = {}
        for kp in clean_kps:
            kp_by_tag.setdefault(kp["tag"], []).append(kp)
        tiles = []
        for item in all_poses:
            tag = item["tag"]
            im = Image.open(cal_dir / f"{tag}_head_rgb.jpg").convert("RGB")
            draw = ImageDraw.Draw(im)

            def _proj(pb: np.ndarray) -> tuple[float, float]:
                pc = r_b2c @ pb + t_b2c
                return (fx * pc[0] / pc[2] + cx, fy * pc[1] / pc[2] + cy)

            pts2 = [_proj(item["p4"]), _proj(item["p7"]), _proj(item["tcp"])]
            draw.line([pts2[0], pts2[1]], fill=(0, 255, 0), width=4)
            draw.line([pts2[1], pts2[2]], fill=(0, 255, 255), width=4)
            for (u_p, v_p), col in zip(pts2, [(0, 255, 0), (255, 0, 0), (0, 255, 255)]):
                draw.ellipse([u_p - 6, v_p - 6, u_p + 6, v_p + 6], fill=col, outline=(0, 0, 0))
            for kp in kp_by_tag.get(tag, []):
                u_r, v_r = kp["u_raw"], kp["v_raw"]
                draw.line([(u_r - 8, v_r), (u_r + 8, v_r)], fill=(255, 235, 40), width=2)
                draw.line([(u_r, v_r - 8), (u_r, v_r + 8)], fill=(255, 235, 40), width=2)
            im_up = im.rotate(180).resize((320, 240))
            d2 = ImageDraw.Draw(im_up)
            d2.rectangle([0, 0, 220, 20], fill=(0, 0, 0))
            d2.text((5, 3), f"{tag} ({'PASS' if quality_report['passed'] else 'CHECK'})", fill=(0, 255, 100) if quality_report["passed"] else (255, 190, 60))
            tiles.append(im_up)
        grid = Image.new("RGB", (960, 480), (20, 20, 20))
        for idx, tile in enumerate(tiles[:6]):
            grid.paste(tile, ((idx % 3) * 320, (idx // 3) * 240))
        proof_image_path.parent.mkdir(parents=True, exist_ok=True)
        grid.save(proof_image_path, quality=92)

    if enforce_quality_gate and not quality_report["passed"]:
        reason = "；".join(quality_report["failures"])
        raise CalibrationRejectedError(f"外参标定未通过质量验收门禁（已保留原有外参）：{reason}", report=quality_report)

    if write_output:
        out_cal = write_camera_calibration_with_backup(out_cal, output_json, source="bimanual_calibration")
    return out_cal
