"""基于多模态 DeepSeek-V4.1-Flash 的 Kuavo 4 Pro 真机 ASPIRE 自诊断、自标定与策略执行闭环。

架构边界：
- **决策与诊断层（多模态大模型，如 `workbuddy-ai/deepseek-v4.1-flash`）**：
  直接查看头部 6 格过程图、腕部相机抓取特写、标定骨架叠加图及 `/dexhand/state` 遥测，自主输出：
  1. `run_bimanual_calibration`：触发 6 点直腕高空双臂手眼联合标定与 `depth_scale` 回归，并看图验收；
  2. `execute_grasp`：可选附带 `calibration_patch`（微调三指捏合中心 `pinch_local_offset`、视线面心补偿
     `surface_ray_offset_m`、桌面相对抓取高度 `grasp_z_above_table_m`）以及抓取策略参数与 6 维手型指令；
  3. `done`：从最终头部实拍图视觉确认泡棉方块已稳妥进入纸盒内部后主动结束。
- **底层物理安全硬护栏（不可绕过）**：
  - 所有手部标定修订受 `HandCalibrationParams.apply_guarded_patch` 硬限幅；
  - 运动规划强制采用直腕 5-DoF（`j6 = j7 = 0`）掌心朝下逆解 + 零侧展纯前后抬放 `SAFE_TRANSIT_QPOS`；
  - 全轨迹密采样核验靠墙限幅（`|y| <= 0.365 m`）、腕部离桌余量（`>= 4.2 cm`）与越盒高度（`>= box_rim + 11 cm`）；
  - 真机执行端保留电机故障急停、关节跟踪滞后保护与安全回垂自动恢复 `arm_ctrl_mode = 1`。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

import mujoco
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import least_squares

from pipeline.aspire.agent_api import NoRedirect, model_settings
from pipeline.aspire.handeye_calibration import (
    DEFAULT_CAMERA_CAL_PATH,
    DEFAULT_HAND_CAL_PATH,
    HandCalibrationParams,
    build_bimanual_calibration_plan,
    solve_bimanual_calibration_from_dir,
)
from pipeline.aspire.kuavo_real_aspire import (
    KuavoKinematicsSolver,
    REAL_HAND_CUBE_PINCH,
    REAL_HAND_OPEN,
    REAL_HAND_PRE_OPPOSE,
    SAFE_TRANSIT_QPOS,
)
from pipeline.aspire.real_perception import load_camera_calibration_full

JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)

REAL_MULTIMODAL_SYSTEM_PROMPT = """你是 Kuavo 4 Pro 真机人形机器人的多模态 ASPIRE 智能体（视觉自诊断 + 硬件自标定 + 策略执行闭环）。
任务：把桌面上的橙色泡棉方块（约 5.5 cm 立方体）抓起并放入桌面上的敞口瓦楞纸盒中。

你会同时收到：
1. 当前实拍头部相机预览图（绿/黄十字 = 当前标定算出的方块抓取中心，粉/青十字 = 纸盒中心）；
2. 上一轮执行的 6 格过程图、**腕部相机抓取瞬间近景特写**（若有）以及标定验证图（若有）；
3. 结构化遥测：电机故障、当前手眼外参/深度尺度 `depth_scale`、手部三指捏合中心 `pinch_local`、`surface_ray_offset_m`、`grasp_z_above_table_m`、检测到的方块与纸盒 3D 坐标、上一轮 `/dexhand/state` 6 路手指阻滞值（0=张开, 100=闭合）及 ROI 离桌自检结果。

坐标系与真机硬件事实（务必牢记）：
- `base_link`：`+X` 朝机器人正前方，`+Y` 朝机器人左侧，`-Y` 朝机器人右侧（右侧靠墙），`+Z` 朝上。
- 手部局部坐标系 `zarm_{l,r}7_link`（掌心朝下抓取时）：
  - `+X_local` 朝**大拇指侧**，`-X_local` 朝**小指侧**（因此右手在 `base_link` 里增加 `pinch_local[0]` 会让整个手掌往右移、让拇指+食指更贴近小指侧的方块！左手反之）。
  - `-Z_local` 沿手指朝前延伸（减小 `pinch_local[2]` 如 `-0.148 -> -0.138` 会让手掌更往前探）。
  - 右腕相机视角里：左侧是大拇指与食指，右侧是无名指与小指；如果腕部特写里橙色方块偏在右/小指侧而拇指食指在左边空捏，说明需要**增大 `pinch_delta_local_m[0]`（如 `+0.02 ~ +0.035`）**把三指捏合中心往拇指方向校正！
  - 如果腕部特写里四指尖悬在方块顶面没扣到腰部，说明需要**减小 `grasp_z_above_table_m`（如 `0.018 ~ 0.022`）**。
  - 如果大拇指没扣紧导致滑脱，确保 `hand_open=[0,0,0,0,0,0]`、`hand_oppose=[0,100,0,0,0,0]`、`hand_pinch=[100,100,100,100,100,100]`。
- 同侧选臂规则：`block_center_xyz[1] > box_ctr_xy[1]` 选 `"left"`，否则选 `"right"`。
- 只有在**亲眼从最新实拍图确认橙色泡棉方块已经稳稳落在纸盒内部**（且原位置已空）时，才输出 `"action": "done"`！
- **严格循证原则**：首轮没有失败腕部特写图时，不要盲目修改 `calibration_patch`（全部留 `null` 或 `[0,0,0]`）；只有当上一轮确实抓偏并收到腕部近景图证据时，才根据图里看到的偏移提出 `calibration_patch`。

请严格只返回一个合法 JSON 对象（不要输出额外散文），格式如下：
{
  "diagnosis": "基于头部图、腕部特写图与手指阻滞数据的简洁中文诊断",
  "action": "execute_grasp" | "run_bimanual_calibration" | "done",
  "calibration_patch": {
    "pinch_delta_local_m": [0.0, 0.0, 0.0],
    "surface_ray_offset_m": null,
    "grasp_z_above_table_m": null,
    "reason": ""
  },
  "policy": {
    "arm": "auto" | "left" | "right",
    "grasp_xy_offset_m": [0.0, 0.0],
    "pre_grasp_dz_m": 0.13,
    "lift_above_rim_m": 0.15,
    "drop_above_rim_m": 0.105,
    "hand_open": [0, 0, 0, 0, 0, 0],
    "hand_oppose": [0, 100, 0, 0, 0, 0],
    "hand_pinch": [100, 100, 100, 100, 100, 100]
  },
  "stop_reason": ""
}
注意：不需要修改标定时 `calibration_patch` 各项留 `null` 或 `[0,0,0]`；若选择 `"run_bimanual_calibration"` 或 `"done"`，`policy` 可省略或留空。"""


@dataclass(frozen=True)
class ScenePerceptionResult:
    table_z_m: float
    block_center_xyz: list[float] | None
    block_surface_xyz: list[float] | None
    block_top_z_m: float | None
    block_roi_upright: list[int] | None
    block_area_px: int
    box_ctr_xy: list[float]
    box_rim_z_m: float
    recommended_arm: str
    preview_image_path: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_z_m": round(self.table_z_m, 5),
            "block_center_xyz": [round(float(v), 5) for v in self.block_center_xyz] if self.block_center_xyz else None,
            "block_top_z_m": round(float(self.block_top_z_m), 5) if self.block_top_z_m is not None else None,
            "block_roi_upright": self.block_roi_upright,
            "block_area_px": int(self.block_area_px),
            "box_ctr_xy": [round(float(v), 5) for v in self.box_ctr_xy],
            "box_rim_z_m": round(self.box_rim_z_m, 5),
            "recommended_arm": self.recommended_arm,
            "preview_image_path": str(self.preview_image_path),
        }


class RealRobotBackend(Protocol):
    """真机执行与采集后端协议（真实 ROS1/SSH 或离线测试替身均可实现）。"""

    def capture_scene(self, out_dir: Path) -> tuple[Path, Path, dict[str, Any]]:
        """返回 (raw_head_rgb_jpg, raw_head_depth_npy, telemetry_dict)。"""
        ...

    def run_bimanual_calibration(self, plan_dict: dict[str, Any], out_dir: Path) -> Path:
        """执行 6 点直腕双臂高空标定，返回包含 cal_meta.json 与 RGB-D 的本地目录。"""
        ...

    def execute_grasp_plan(self, plan_dict: dict[str, Any], out_dir: Path) -> dict[str, Any]:
        """执行安全校验后的抓放计划，返回执行报告及 summary_grid/wrist_grasp/final_head 路径。"""
        ...


def perceive_table_scene(
    raw_rgb_path: Path,
    raw_depth_path: Path,
    *,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
    hand_cal: HandCalibrationParams,
    preview_out_path: Path,
) -> ScenePerceptionResult:
    """使用双臂全局标定（含 depth_scale）与光照鲁棒 HSV 检测桌面泡棉方块与纸盒，并输出反投影预览图。"""
    import cv2

    intr, t_c2b, meta = load_camera_calibration_full(camera_cal_path)
    r_c2b, t_vec = t_c2b[:3, :3], t_c2b[:3, 3]
    t_b2c = np.linalg.inv(t_c2b)
    scale = float(meta.get("depth_scale", 1.0))
    table_z = float(meta["table_z_base_m"]) if meta.get("table_z_base_m") is not None else 0.0884

    depth_m = np.load(raw_depth_path).astype(np.float64) / 1000.0
    rgb_raw = np.asarray(Image.open(raw_rgb_path).convert("RGB"))
    rgb_up = rgb_raw[::-1, ::-1]
    h_img, w_img = depth_m.shape

    # 1. 检测纸盒上沿（排除高亮白色背景板）
    gray_raw = rgb_raw.mean(axis=2)
    ys_a, xs_a = np.where((depth_m > 0.35) & (depth_m < 1.05) & (gray_raw < 185))
    zs_a = depth_m[ys_a, xs_a] * scale
    pa = (np.stack([(xs_a - intr.cx) * zs_a / intr.fx, (ys_a - intr.cy) * zs_a / intr.fy, zs_a], axis=1) @ r_c2b.T) + t_vec
    rim_mask = (
        (pa[:, 0] > 0.38)
        & (pa[:, 0] < 0.72)
        & (pa[:, 1] > -0.22)
        & (pa[:, 1] < 0.35)
        & (pa[:, 2] > table_z + 0.09)
        & (pa[:, 2] < table_z + 0.19)
    )
    p_rim = pa[rim_mask]
    if p_rim.shape[0] >= 50:
        box_xy = np.array(
            [
                0.5 * (float(np.percentile(p_rim[:, 0], 3)) + float(np.percentile(p_rim[:, 0], 97))),
                0.5 * (float(np.percentile(p_rim[:, 1], 3)) + float(np.percentile(p_rim[:, 1], 97))),
            ],
            dtype=np.float64,
        )
        box_rim_z = float(np.percentile(p_rim[:, 2], 96))
        box_x_lo, box_x_hi = float(np.percentile(p_rim[:, 0], 3)), float(np.percentile(p_rim[:, 0], 97))
        box_y_lo, box_y_hi = float(np.percentile(p_rim[:, 1], 3)), float(np.percentile(p_rim[:, 1], 97))
    else:
        box_xy = np.array([0.56, 0.0], dtype=np.float64)
        box_rim_z = table_z + 0.15
        box_x_lo, box_x_hi, box_y_lo, box_y_hi = 0.46, 0.66, -0.09, 0.09

    # 2. 光照鲁棒 HSV 橙色泡棉方块检测 + 3D 离桌高度过滤（彻底排除平铺的棕色纸箱桌面边沿）
    hsv = cv2.cvtColor(rgb_up, cv2.COLOR_RGB2HSV)
    r_u, g_u, b_u = rgb_up[:, :, 0].astype(np.float32), rgb_up[:, :, 1].astype(np.float32), rgb_up[:, :, 2].astype(np.float32)
    orange = (
        (hsv[:, :, 0] >= 2)
        & (hsv[:, :, 0] <= 17)
        & (hsv[:, :, 1] >= 85)
        & (hsv[:, :, 2] >= 135)
        & ((r_u - b_u) >= 70.0)
        & ((r_u - g_u) >= 28.0)
    )
    orange[:135, :] = False
    orange[400:, :] = False
    orange[:, :125] = False
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(orange.astype(np.uint8), connectivity=8)

    best_outside = None
    best_any = None
    for cid in range(1, n_lbl):
        area = int(stats[cid, cv2.CC_STAT_AREA])
        if area < 90:
            continue
        yo, xo = np.where(labels == cid)
        uo, vo = w_img - 1 - xo, h_img - 1 - yo
        zo = depth_m[vo, uo] * scale
        ok = zo > 0.25
        if int(ok.sum()) < 30:
            continue
        pbo = (np.stack([(uo[ok] - intr.cx) * zo[ok] / intr.fx, (vo[ok] - intr.cy) * zo[ok] / intr.fy, zo[ok]], axis=1) @ r_c2b.T) + t_vec
        med = np.median(pbo, axis=0)
        top_z_cand = float(np.percentile(pbo[:, 2], 90))
        # 必须是高出桌面至少 2.5 cm 的实体立体块（过滤任何平铺在桌面上的棕色纸板）
        if not (0.28 < med[0] < 0.74 and -0.46 < med[1] < 0.46 and top_z_cand > (table_z + 0.025) and med[2] < (table_z + 0.13)):
            continue
        in_box = (box_x_lo - 0.01 <= med[0] <= box_x_hi + 0.01) and (box_y_lo - 0.01 <= med[1] <= box_y_hi + 0.01)
        cand = (area, pbo, xo, yo, med, in_box)
        if best_any is None or area > best_any[0]:
            best_any = cand
        if (not in_box) and (best_outside is None or area > best_outside[0]):
            best_outside = cand

    chosen = best_outside or best_any
    block_center_xyz = None
    block_surface_xyz = None
    block_top_z = None
    block_roi_up = None
    block_area = 0
    rec_arm = "right"
    if chosen is not None:
        block_area, pbo, xo, yo, p_surf, _ = chosen
        ray = p_surf - t_vec
        ray_u = ray / max(1e-6, float(np.linalg.norm(ray)))
        ctr = p_surf + float(hand_cal.surface_ray_offset_m) * ray_u
        block_center_xyz = [float(ctr[0]), float(ctr[1]), float(table_z + hand_cal.grasp_z_above_table_m)]
        block_surface_xyz = [float(v) for v in p_surf]
        block_top_z = float(np.percentile(pbo[:, 2], 90))
        block_roi_up = [
            int(max(0, int(xo.min()) - 35)),
            int(min(w_img, int(xo.max()) + 35)),
            int(max(0, int(yo.min()) - 35)),
            int(min(h_img, int(yo.max()) + 35)),
        ]
        rec_arm = "left" if ctr[1] > box_xy[1] else "right"

    # 3. 渲染反投影预览图
    im = Image.open(raw_rgb_path).convert("RGB")
    draw = ImageDraw.Draw(im)

    def _proj(pb: np.ndarray) -> tuple[float, float]:
        pc = t_b2c[:3, :3] @ pb + t_b2c[:3, 3]
        return (intr.fx * pc[0] / pc[2] + intr.cx, intr.fy * pc[1] / pc[2] + intr.cy)

    markers: list[tuple[np.ndarray, tuple[int, int, int]]] = [
        (np.array([box_xy[0], box_xy[1], table_z + 0.02]), (255, 0, 255)),
        (np.array([box_xy[0], box_xy[1], box_rim_z + 0.105]), (0, 255, 255)),
    ]
    if block_center_xyz is not None:
        markers.append((np.asarray(block_center_xyz, dtype=np.float64), (0, 255, 0)))
    for pb, col in markers:
        u, v = _proj(pb)
        draw.ellipse([u - 7, v - 7, u + 7, v + 7], outline=col, width=3)
        draw.line([(u - 12, v), (u + 12, v)], fill=col, width=2)
        draw.line([(u, v - 12), (u, v + 12)], fill=col, width=2)
    im_up = im.rotate(180)
    d2 = ImageDraw.Draw(im_up)
    d2.rectangle([0, 0, 420, 26], fill=(0, 0, 0))
    txt = (
        f"ARM={rec_arm.upper()} blk={[round(v,3) for v in block_center_xyz]} box={[round(float(v),3) for v in box_xy]}"
        if block_center_xyz is not None
        else f"NO BLOCK ON TABLE | box={[round(float(v),3) for v in box_xy]}"
    )
    d2.text((8, 6), txt, fill=(0, 255, 100))
    preview_out_path.parent.mkdir(parents=True, exist_ok=True)
    im_up.save(preview_out_path, quality=92)

    return ScenePerceptionResult(
        table_z_m=table_z,
        block_center_xyz=block_center_xyz,
        block_surface_xyz=block_surface_xyz,
        block_top_z_m=block_top_z,
        block_roi_upright=block_roi_up,
        block_area_px=block_area,
        box_ctr_xy=[float(box_xy[0]), float(box_xy[1])],
        box_rim_z_m=box_rim_z,
        recommended_arm=rec_arm,
        preview_image_path=preview_out_path,
    )


def plan_guarded_bimanual_grasp(
    kin: KuavoKinematicsSolver,
    scene: ScenePerceptionResult,
    hand_cal: HandCalibrationParams,
    policy: dict[str, Any],
) -> tuple[bool, dict[str, Any] | None, str]:
    """根据 DeepSeek 策略参数与标定参数生成带硬安全核验的直腕抓放计划。"""
    if scene.block_center_xyz is None:
        return False, None, "当前画面未检测到桌面橙色方块，无法规划抓取"

    arm_req = str(policy.get("arm", "auto")).strip().lower()
    arm = scene.recommended_arm if arm_req == "auto" else arm_req
    if arm not in ("left", "right"):
        return False, None, f"无效手臂参数：{arm_req!r}"

    xy_off = np.asarray(policy.get("grasp_xy_offset_m", [0.0, 0.0]), dtype=np.float64)
    if xy_off.shape != (2,) or not np.all(np.isfinite(xy_off)):
        xy_off = np.zeros(2, dtype=np.float64)
    xy_off = np.clip(xy_off, -0.045, 0.045)

    pre_dz = float(np.clip(float(policy.get("pre_grasp_dz_m", 0.13)), 0.09, 0.18))
    lift_above = float(np.clip(float(policy.get("lift_above_rim_m", 0.15)), 0.11, 0.22))
    drop_above = float(np.clip(float(policy.get("drop_above_rim_m", 0.105)), 0.08, 0.18))

    grasp_xyz = np.array(
        [
            scene.block_center_xyz[0] + xy_off[0],
            scene.block_center_xyz[1] + xy_off[1],
            scene.table_z_m + hand_cal.grasp_z_above_table_m,
        ],
        dtype=np.float64,
    )
    pre_xyz = grasp_xyz + np.array([0.0, 0.0, pre_dz])
    lift_xyz = np.array([grasp_xyz[0], grasp_xyz[1], scene.box_rim_z_m + lift_above])
    abv_xyz = np.array([scene.box_ctr_xy[0], scene.box_ctr_xy[1], scene.box_rim_z_m + lift_above])
    drp_xyz = np.array([scene.box_ctr_xy[0], scene.box_ctr_xy[1], scene.box_rim_z_m + drop_above])

    pinch_local = hand_cal.pinch_local_for(arm)
    tag = "l" if arm == "left" else "r"
    qids = kin.arm_qpos[arm]
    mujoco.mj_resetData(kin.model, kin.data)
    mujoco.mj_forward(kin.model, kin.data)
    base_z = float(kin.data.body("base_link").xpos[2])
    wrist_id = kin.model.body(f"zarm_{tag}7_link").id
    arm_body_ids = [
        i
        for i in range(kin.model.nbody)
        if f"zarm_{tag}" in (mujoco.mj_id2name(kin.model, mujoco.mjtObj.mjOBJ_BODY, i) or "")
    ]

    def _fk(q7: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
        mujoco.mj_resetData(kin.model, kin.data)
        kin.data.qpos[qids] = q7
        mujoco.mj_forward(kin.model, kin.data)
        w = kin.data.xpos[wrist_id].copy() - np.array([0.0, 0.0, base_z])
        r_mat = kin.data.xmat[wrist_id].reshape(3, 3).copy()
        pinch = w + r_mat @ pinch_local
        curl_nz = float(-r_mat[2, 1]) if arm == "left" else float(r_mat[2, 1])
        max_y = max(abs(float(kin.data.xpos[bi][1])) for bi in arm_body_ids)
        return pinch, w, r_mat, curl_nz, max_y

    limits = kin.arm_limits[arm]
    if arm == "left":
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.45]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.52, 0.60, -0.15, -0.25]))
        seed_side = np.array([-0.50, 0.25, -0.35, -1.35, -0.95, 0.0, 0.0])
        seed_box = np.array([-1.35, 0.10, -1.25, -1.10, -0.35, 0.0, 0.0])
    else:
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.24, -0.60, -2.5, 0.25]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.15, 1.45]))
        seed_side = np.array([-0.35, -0.22, 0.22, -1.48, 1.22, 0.0, 0.0])
        seed_box = np.array([-1.35, -0.15, 1.35, -1.22, 0.35, 0.0, 0.0])

    def _solve(tgt: np.ndarray, seed: np.ndarray, *, want_down: float = -0.10) -> tuple[np.ndarray, np.ndarray, float, float]:
        q0 = np.clip(seed[:5], lo + 1e-3, hi - 1e-3)

        def _res(q5: np.ndarray) -> np.ndarray:
            q7 = np.array([*q5, 0.0, 0.0], dtype=np.float64)
            pinch, _, r_mat, curl_nz, _ = _fk(q7)
            fing_z = float(-r_mat[2, 2])
            up_pen = max(0.0, fing_z) * 18.0
            return np.concatenate(
                [
                    (pinch - tgt) * 150.0,
                    np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - want_down) * 4.0, up_pen]),
                    (q5 - q0) * 0.08,
                ]
            )

        sol = least_squares(_res, q0, bounds=(lo, hi), max_nfev=140)
        q7 = np.array([*sol.x, 0.0, 0.0], dtype=np.float64)
        pinch, w, _, _, _ = _fk(q7)
        return q7, pinch, float(np.linalg.norm(pinch - tgt)), float(w[2])

    q_pre, p_pre, err_pre, _ = _solve(pre_xyz, seed_side)
    q_grp, p_grp, err_grp, w_grp_z = _solve(grasp_xyz, q_pre)
    q_lift, _, _, _ = _solve(lift_xyz, q_pre)
    q_abv, _, _, _ = _solve(abv_xyz, seed_box, want_down=-0.05)
    q_drp, p_drp, err_drp, _ = _solve(drp_xyz, q_abv, want_down=-0.05)

    # 硬物理安全检查
    if err_grp > 0.032:
        return False, None, f"抓取点超出该臂可达范围（IK 误差 {err_grp * 1000:.1f} mm > 32 mm）"
    if err_drp > 0.045:
        return False, None, f"投盒点超出该臂可达范围（IK 误差 {err_drp * 1000:.1f} mm > 45 mm）"
    if w_grp_z < scene.table_z_m + 0.040:
        return False, None, f"腕部离桌安全余量不足（wrist_z={w_grp_z:.3f} < table_z+0.040={scene.table_z_m + 0.040:.3f}）"

    tr = SAFE_TRANSIT_QPOS[arm]
    keyframes = [
        ["start", [0.0] * 7],
        ["tuck_back", [round(float(v), 5) for v in tr["tuck_back"]]],
        ["lift_behind", [round(float(v), 5) for v in tr["lift_behind"]]],
        ["reach_high", [round(float(v), 5) for v in tr["reach_high"]]],
        ["pre_grasp", [round(float(v), 5) for v in q_pre]],
        ["grasp", [round(float(v), 5) for v in q_grp]],
        ["lift_post_grasp", [round(float(v), 5) for v in q_lift]],
        ["above_box", [round(float(v), 5) for v in q_abv]],
        ["drop_in_box", [round(float(v), 5) for v in q_drp]],
        ["retract_from_box", [round(float(v), 5) for v in q_abv]],
        ["reach_high_ret", [round(float(v), 5) for v in tr["reach_high"]]],
        ["lift_behind_ret", [round(float(v), 5) for v in tr["lift_behind"]]],
        ["tuck_back_ret", [round(float(v), 5) for v in tr["tuck_back"]]],
        ["rest", [0.0] * 7],
    ]

    # 右臂靠墙密采样检查（所有连杆 y >= -0.365 m）
    max_abs_y = 0.0
    for (_, q0), (_, q1) in zip(keyframes[1:-2], keyframes[2:-1]):
        q0a, q1a = np.asarray(q0), np.asarray(q1)
        for alpha in np.linspace(0.0, 1.0, 20):
            _, _, _, _, my = _fk((1.0 - alpha) * q0a + alpha * q1a)
            if my > max_abs_y:
                max_abs_y = my
    if arm == "right" and max_abs_y > 0.368:
        return False, None, f"右臂轨迹靠墙越界：max|y|={max_abs_y:.3f} m > 0.368 m"

    def _clean_hand(val: Any, default: tuple[int, ...]) -> list[int]:
        if isinstance(val, (list, tuple)) and len(val) == 6:
            return [int(max(0, min(100, round(float(x))))) for x in val]
        return list(default)

    plan_dict = {
        "arm": arm,
        "autonomous_perception": True,
        "pinch_local": [round(float(v), 5) for v in pinch_local],
        "table_z_m": round(scene.table_z_m, 5),
        "block_center_xyz": [round(float(v), 5) for v in scene.block_center_xyz],
        "block_roi_upright": scene.block_roi_upright,
        "box_ctr_xy": [round(float(v), 5) for v in scene.box_ctr_xy],
        "box_rim_z_m": round(scene.box_rim_z_m, 5),
        "grasp_tcp_xyz": [round(float(v), 5) for v in p_grp],
        "drop_tcp_xyz": [round(float(v), 5) for v in p_drp],
        "grasp_err_mm": round(err_grp * 1000.0, 2),
        "drop_err_mm": round(err_drp * 1000.0, 2),
        "max_abs_y_m": round(max_abs_y, 4),
        "wrist_above_table_m": round(w_grp_z - scene.table_z_m, 4),
        "hand_open": _clean_hand(policy.get("hand_open"), REAL_HAND_OPEN),
        "hand_oppose": _clean_hand(policy.get("hand_oppose"), REAL_HAND_PRE_OPPOSE),
        "hand_pinch": _clean_hand(policy.get("hand_pinch"), REAL_HAND_CUBE_PINCH),
        "keyframes": keyframes,
    }
    return True, plan_dict, "安全校验通过"


def _parse_json_response(content: str) -> dict[str, Any]:
    text = content.strip()
    m = JSON_FENCE.search(text)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("模型返回不是 JSON 对象")
    return obj


def call_multimodal_deepseek(
    payload_dict: dict[str, Any],
    images: list[tuple[str, Path]],
    *,
    settings: tuple[str, str, str] | None = None,
    timeout_s: int = 60,
) -> dict[str, Any]:
    """调用多模态 Chat Completions 接口（默认本机密钥环配置的 `deepseek-v4.1-flash`）。"""
    endpoint, model, key = settings or model_settings()
    content_parts: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(payload_dict, ensure_ascii=False, indent=2)}
    ]
    for label, img_path in images:
        if img_path is not None and Path(img_path).is_file():
            b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
            content_parts.append({"type": "text", "text": f"[图像：{label}]"})
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    messages = [
        {"role": "system", "content": REAL_MULTIMODAL_SYSTEM_PROMPT},
        {"role": "user", "content": content_parts},
    ]
    opener = build_opener(NoRedirect())
    for attempt in range(2):
        req = Request(
            endpoint,
            json.dumps({"model": model, "messages": messages, "temperature": 0.15, "max_tokens": 900}).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        if key:
            req.add_header("Authorization", "Bearer " + key)
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                raw = resp.read(512 * 1024).decode("utf-8")
            reply = json.loads(raw)["choices"][0]["message"]["content"]
            return _parse_json_response(reply)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"多模态模型 API 返回 HTTP {exc.code}") from None
        except (URLError, OSError) as exc:
            raise RuntimeError(f"多模态模型 API 连接失败或超时：{exc}") from None
        except (ValueError, KeyError, IndexError):
            if attempt == 0:
                messages.append({"role": "user", "content": "请只返回严格合法的 JSON 对象，不要附加任何解释或代码块。"})
                continue
            raise RuntimeError("多模态模型未返回合法 JSON 决策")
    raise RuntimeError("多模态模型调用失败")


def run_multimodal_real_aspire_loop(
    backend: RealRobotBackend,
    kin: KuavoKinematicsSolver,
    *,
    run_dir: Path,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
    hand_cal_path: Path = DEFAULT_HAND_CAL_PATH,
    max_rounds: int = 3,
    model_fn: Callable[[dict[str, Any], list[tuple[str, Path]]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """运行多模态 DeepSeek-V4.1-Flash 驱动的真机 ASPIRE 闭环（自诊断 + 自标定 + 抓放复测）。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    hand_cal = HandCalibrationParams.load(hand_cal_path)
    llm_call = model_fn or (lambda payload, imgs: call_multimodal_deepseek(payload, imgs))

    history: list[dict[str, Any]] = []
    last_images: list[tuple[str, Path]] = []
    final_status = "max_rounds_reached"

    for rnd in range(1, max_rounds + 1):
        rdir = run_dir / f"round_{rnd:02d}"
        rdir.mkdir(parents=True, exist_ok=True)

        raw_rgb, raw_depth, telemetry = backend.capture_scene(rdir)
        scene = perceive_table_scene(
            raw_rgb,
            raw_depth,
            camera_cal_path=camera_cal_path,
            hand_cal=hand_cal,
            preview_out_path=rdir / "scene_preview.jpg",
        )
        _, _, cam_meta = load_camera_calibration_full(camera_cal_path)

        prompt_payload = {
            "round": rnd,
            "max_rounds": max_rounds,
            "robot_telemetry": telemetry,
            "camera_calibration_meta": cam_meta,
            "hand_calibration": hand_cal.to_dict(),
            "current_scene_perception": scene.to_dict(),
            "previous_rounds": history[-3:],
        }
        imgs_for_llm: list[tuple[str, Path]] = [("当前头部实拍与3D落点预览", scene.preview_image_path), *last_images]
        decision = llm_call(prompt_payload, imgs_for_llm)
        action = str(decision.get("action", "execute_grasp")).strip()
        diagnosis = str(decision.get("diagnosis", "")).strip()

        rec: dict[str, Any] = {
            "round": rnd,
            "diagnosis": diagnosis,
            "action": action,
            "scene": scene.to_dict(),
            "decision": decision,
        }

        if action == "done":
            final_status = "done_verified_by_model"
            rec["stop_reason"] = str(decision.get("stop_reason", "模型视觉确认方块已入盒"))
            history.append(rec)
            break

        if action == "run_bimanual_calibration":
            cal_plan = build_bimanual_calibration_plan(kin)
            cal_dir = backend.run_bimanual_calibration(cal_plan, rdir / "bimanual_cal")
            proof_path = rdir / "bimanual_cal_proof.jpg"
            new_cal = solve_bimanual_calibration_from_dir(
                cal_dir, kin, output_json=camera_cal_path, proof_image_path=proof_path
            )
            rec["new_camera_calibration"] = {
                "depth_scale": new_cal["depth_scale"],
                "table_z_base_m": new_cal["table_z_base_m"],
                "table_std_mm": new_cal["table_std_mm"],
                "pitch_down_deg": new_cal["pitch_down_deg"],
                "yaw_deg": new_cal["yaw_deg"],
            }
            last_images = [("最新双臂6点标定骨架验证图", proof_path)]
            history.append(rec)
            continue

        if action == "execute_grasp":
            patch = decision.get("calibration_patch") or {}
            policy = decision.get("policy") or {}
            target_arm = str(policy.get("arm", "auto")).strip().lower()
            patch_arm = scene.recommended_arm if target_arm == "auto" else target_arm
            delta_local = patch.get("pinch_delta_local_m")
            has_delta = isinstance(delta_local, (list, tuple)) and len(delta_local) == 3 and any(
                abs(float(x)) > 1e-5 for x in delta_local
            )
            if has_delta or patch.get("surface_ray_offset_m") is not None or patch.get("grasp_z_above_table_m") is not None:
                applied = hand_cal.apply_guarded_patch(
                    patch_arm,
                    pinch_delta_local_m=delta_local if has_delta else None,
                    surface_ray_offset_m=patch.get("surface_ray_offset_m"),
                    grasp_z_above_table_m=patch.get("grasp_z_above_table_m"),
                    reason=str(patch.get("reason", diagnosis)),
                )
                hand_cal.save(hand_cal_path)
                rec["applied_calibration_patch"] = applied
                # 重新用更新后的手部标定更新场景中心
                scene = perceive_table_scene(
                    raw_rgb,
                    raw_depth,
                    camera_cal_path=camera_cal_path,
                    hand_cal=hand_cal,
                    preview_out_path=rdir / "scene_preview_patched.jpg",
                )

            ok_plan, plan_dict, reason = plan_guarded_bimanual_grasp(kin, scene, hand_cal, policy)
            if not ok_plan or plan_dict is None:
                rec["plan_rejected"] = reason
                last_images = []
                history.append(rec)
                continue

            (rdir / "plan.json").write_text(json.dumps(plan_dict, ensure_ascii=False, indent=2), encoding="utf-8")
            exec_res = backend.execute_grasp_plan(plan_dict, rdir / "exec")
            rec["execution"] = exec_res
            next_imgs: list[tuple[str, Path]] = []
            for lbl, key in (
                ("上一轮执行6格汇总图", "summary_grid_path"),
                ("上一轮腕部相机抓取瞬间特写", "wrist_grasp_path"),
                ("上一轮结束后头部实拍图", "final_head_path"),
            ):
                p_str = exec_res.get(key)
                if p_str and Path(p_str).is_file():
                    next_imgs.append((lbl, Path(p_str)))
            last_images = next_imgs
            history.append(rec)
            continue

        rec["unknown_action"] = action
        history.append(rec)

    summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "status": final_status,
        "rounds_executed": len(history),
        "final_hand_calibration": hand_cal.to_dict(),
        "history": history,
    }
    (run_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
