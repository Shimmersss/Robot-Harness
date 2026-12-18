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
import socket
import threading
import time
from typing import Any, Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.optimize import least_squares

from pipeline.aspire.agent_api import (
    build_api_opener,
    extract_http_error_detail,
    model_reasoning_effort,
    model_settings,
    resolve_highest_reasoning_effort,
)
from pipeline.aspire.live_stream import LiveStreamWriter
from pipeline.aspire.prompt_store import resolve_system_prompt
from pipeline.aspire.handeye_calibration import (
    CalibrationRejectedError,
    DEFAULT_CAMERA_CAL_PATH,
    DEFAULT_HAND_CAL_PATH,
    HandCalibrationParams,
    build_bimanual_calibration_plan,
    save_live_table_z,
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
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.00]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.72, 0.60, -0.05, -0.25]))
        seed_side = np.array([-0.55, 0.35, -0.65, -1.15, -0.78, 0.0, 0.0])
        seed_box = np.array([-1.35, 0.10, -1.25, -1.10, -0.35, 0.0, 0.0])
    else:
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.24, -0.60, -2.5, 0.25]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.05, 1.00]))
        seed_side = np.array([-0.35, -0.22, 0.22, -1.48, 0.85, 0.0, 0.0])
        seed_box = np.array([-1.35, -0.15, 1.35, -1.22, 0.35, 0.0, 0.0])

    def _solve(tgt: np.ndarray, seed: np.ndarray, *, want_down: float = -0.10) -> tuple[np.ndarray, np.ndarray, float, float]:
        q0 = np.clip(seed[:5], lo + 1e-3, hi - 1e-3)

        def _res(q5: np.ndarray) -> np.ndarray:
            q7 = np.array([*q5, 0.0, 0.0], dtype=np.float64)
            pinch, _, r_mat, curl_nz, my = _fk(q7)
            fing_z = float(-r_mat[2, 2])
            up_pen = max(0.0, fing_z) * 20.0
            wall_pen = max(0.0, my - 0.352) * 140.0 if arm == "right" else 0.0
            return np.concatenate(
                [
                    (pinch - tgt) * 220.0,
                    np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - want_down) * 2.0, up_pen, wall_pen]),
                    (q5 - q0) * 0.04,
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


class UserStoppedError(RuntimeError):
    """用户在模型流式思考或规划重试期间主动点击安全停止时抛出。"""


def consume_guidance_queue(guidance_file: Path | None, cursor: dict[str, int]) -> list[dict[str, Any]]:
    """消费本轮之前操作员新追加的实时引导（JSONL 文件队列），返回本次新增条目并推进游标。"""
    if guidance_file is None or not Path(guidance_file).is_file():
        return []
    try:
        lines = Path(guidance_file).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    start = int(cursor.get("lines", 0))
    if start >= len(lines):
        return []
    out: list[dict[str, Any]] = []
    for raw in lines[start:]:
        s = raw.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and str(obj.get("text") or "").strip():
                out.append({
                    "id": str(obj.get("id") or f"g_{start}"),
                    "time": str(obj.get("time") or ""),
                    "text": str(obj.get("text")).strip()[:600],
                })
        except ValueError:
            out.append({"id": f"g_{start}", "time": "", "text": s[:600]})
    cursor["lines"] = len(lines)
    return out


def _step_down_reasoning_effort(current: str | None) -> str | None:
    """当上游接口不支持当前 reasoning_effort 枚举值时逐级回退。"""
    if current == "very_high":
        return "high"
    chain = ("max", "xhigh", "high", None)
    if current in chain:
        idx = chain.index(current)
        return chain[idx + 1] if idx + 1 < len(chain) else None
    return None


def _trim_reasoning_for_continuation(text: str, max_chars: int = 24000) -> str:
    """保留思维链开头要点与最近尾部上下文，避免多次续想撑爆上下文窗口。"""
    s = (text or "").strip()
    if len(s) <= max_chars:
        return s
    head = s[:4000].rstrip()
    tail = s[-(max_chars - 4050) :].lstrip()
    return f"{head}\n\n...（中段已省略，以下为最近推理进度）...\n\n{tail}"


def _read_chat_completion_response(
    resp: Any,
    *,
    stream: bool,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> tuple[str, str, str]:
    """统一读取 SSE 流式或常规 JSON Chat Completions 响应，返回 (content, reasoning, finish_reason)。"""
    headers = getattr(resp, "headers", None)
    ctype = ""
    if headers is not None and hasattr(headers, "get"):
        ctype = str(headers.get("Content-Type") or "").lower()

    # 若服务端返回常规 JSON（或测试替身未提供行迭代），按非流式 JSON 解析
    is_sse = stream and ("text/event-stream" in ctype or (not ctype and hasattr(resp, "__iter__")))
    if not is_sse:
        raw = resp.read(8 * 1024 * 1024).decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        choice = parsed["choices"][0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "")
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
        finish = str(choice.get("finish_reason") or "")
        return content, reasoning, finish

    r_parts: list[str] = []
    c_parts: list[str] = []
    finish = ""
    r_len = 0
    c_len = 0
    last_emit = 0.0
    sent = {"r": 0, "c": 0}
    non_sse_lines: list[str] = []
    saw_sse = False

    def _reasoning_tail(limit: int = 1200) -> str:
        out: list[str] = []
        n = 0
        for part in reversed(r_parts):
            out.append(part)
            n += len(part)
            if n >= limit:
                break
        return "".join(reversed(out))[-limit:]

    def _emit_progress() -> None:
        # 每次只携带上次以来新增的思考 / 正文片段，供闭环原样追加落盘、网页实时增量拉取
        r_delta = "".join(r_parts[sent["r"] :])
        c_delta = "".join(c_parts[sent["c"] :])
        sent["r"], sent["c"] = len(r_parts), len(c_parts)
        on_progress({
            "event": "streaming",
            "reasoning_chars": r_len,
            "content_chars": c_len,
            "reasoning_delta": r_delta,
            "content_delta": c_delta,
            "reasoning_tail": _reasoning_tail(),
        })

    for raw_line in resp:
        if stop_check and stop_check():
            raise UserStoppedError("已收到用户停止请求，已即时中止模型流式思考。")
        line = raw_line.decode("utf-8", errors="replace").strip() if isinstance(raw_line, (bytes, bytearray)) else str(raw_line).strip()
        if not line:
            continue
        if not line.startswith("data:"):
            if not saw_sse:
                non_sse_lines.append(line)
            continue
        saw_sse = True
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except ValueError:
            continue
        if isinstance(chunk, dict) and isinstance(chunk.get("error"), dict):
            err_msg = str(chunk["error"].get("message") or chunk["error"])
            raise RuntimeError(f"多模态模型流式返回错误：{err_msg[:280]}")
        choices = chunk.get("choices") or []
        if not choices:
            continue
        ch = choices[0] or {}
        if ch.get("finish_reason"):
            finish = str(ch["finish_reason"])
        delta = ch.get("delta") or ch.get("message") or {}
        r_tok = delta.get("reasoning_content") or delta.get("reasoning") or ""
        c_tok = delta.get("content") or ""
        if isinstance(r_tok, str) and r_tok:
            r_parts.append(r_tok)
            r_len += len(r_tok)
        if isinstance(c_tok, str) and c_tok:
            c_parts.append(c_tok)
            c_len += len(c_tok)
        now = time.monotonic()
        if on_progress and (last_emit == 0.0 or (now - last_emit) >= 0.12):
            last_emit = now
            _emit_progress()

    if not saw_sse and non_sse_lines:
        parsed = json.loads("\n".join(non_sse_lines))
        choice = parsed["choices"][0]
        msg = choice.get("message") or {}
        return (
            str(msg.get("content") or ""),
            str(msg.get("reasoning_content") or msg.get("reasoning") or ""),
            str(choice.get("finish_reason") or ""),
        )

    if on_progress and (sent["r"] < len(r_parts) or sent["c"] < len(c_parts)):
        _emit_progress()
    return "".join(c_parts), "".join(r_parts), finish


def call_multimodal_deepseek(
    payload_dict: dict[str, Any],
    images: list[tuple[str, Path]],
    *,
    settings: tuple[str, str, str] | None = None,
    timeout_s: int = 240,
    system_prompt: str = REAL_MULTIMODAL_SYSTEM_PROMPT,
    max_tokens: int = 32768,
    raw_text: bool = False,
    reasoning_effort: str | None = "profile",
    stream: bool = True,
    max_continuations: int = 4,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> Any:
    """调用多模态 Chat Completions 接口：默认流式输出（SSE）、max_tokens=32768、读取当前 API 配置的 think effort，思维链被截断时自动带着已有思考续想。"""
    endpoint, model, key = settings or model_settings()
    content_parts: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(payload_dict, ensure_ascii=False, indent=2)}
    ]
    for label, img_path in images:
        if img_path is not None and Path(img_path).is_file():
            b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
            content_parts.append({"type": "text", "text": f"[图像：{label}]"})
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content_parts},
    ]
    active_conns: list[Any] = []
    opener = build_api_opener(endpoint, active_conns=active_conns)
    cur_max_tokens = max(512, int(max_tokens))
    eff_req = reasoning_effort
    if eff_req == "profile":
        eff_req = model_reasoning_effort() if settings is None else "auto_max"
    if eff_req == "auto_max":
        cur_reasoning_effort = resolve_highest_reasoning_effort(endpoint, model, key)
    elif eff_req in (None, "", "default"):
        cur_reasoning_effort = None
    else:
        cur_reasoning_effort = str(eff_req).strip().lower()
    cur_stream = bool(stream)
    max_segs = max(1, int(max_continuations) + 1)

    total_reasoning: list[str] = []
    stitched_content: list[str] = []
    seg_idx = 0
    transient_retries = 0
    json_retries = 0
    last_http_err: str | None = None

    def _abort_in_flight(resp_holder: list[Any]) -> None:
        for conn in list(active_conns):
            try:
                sock = getattr(conn, "sock", None)
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                conn.close()
            except Exception:
                pass
        for r_obj in list(resp_holder):
            try:
                r_obj.close()
            except Exception:
                pass

    while seg_idx < max_segs:
        if stop_check and stop_check():
            raise UserStoppedError("已收到用户停止请求，已中止模型调用。")

        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0.15,
            "max_tokens": cur_max_tokens,
            "stream": cur_stream,
        }
        if cur_reasoning_effort:
            body["reasoning_effort"] = cur_reasoning_effort
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if cur_stream else "application/json",
        }
        req = Request(endpoint, json.dumps(body).encode("utf-8"), headers)
        if key:
            req.add_header("Authorization", "Bearer " + key)

        def _seg_progress(info: dict[str, Any]) -> None:
            if on_progress:
                prev_r = sum(len(x) for x in total_reasoning)
                prev_c = sum(len(x) for x in stitched_content)
                on_progress(
                    {
                        **info,
                        "segment": seg_idx + 1,
                        "max_segments": max_segs,
                        "total_reasoning_chars": prev_r + int(info.get("reasoning_chars", 0)),
                        "total_content_chars": prev_c + int(info.get("content_chars", 0)),
                    }
                )

        active_conns.clear()
        resp_holder: list[Any] = []
        watch_done = threading.Event()
        if stop_check is not None:
            def _watch_stop() -> None:
                while not watch_done.wait(0.2):
                    try:
                        if stop_check():
                            _abort_in_flight(resp_holder)
                            return
                    except Exception:
                        return
            threading.Thread(target=_watch_stop, daemon=True).start()

        try:
            with opener.open(req, timeout=timeout_s) as resp:
                resp_holder.append(resp)
                content, reasoning, finish_reason = _read_chat_completion_response(
                    resp,
                    stream=cur_stream,
                    on_progress=_seg_progress if on_progress else None,
                    stop_check=stop_check,
                )
        except UserStoppedError:
            raise
        except HTTPError as exc:
            watch_done.set()
            if stop_check and stop_check():
                raise UserStoppedError("已收到用户停止请求，已立即中断模型思考。") from None
            code = exc.code
            detail = extract_http_error_detail(exc)
            detail_l = detail.lower()
            last_http_err = f"多模态模型 API 返回 HTTP {code}" + (f"：{detail}" if detail else "")

            # 若上游接口不支持 stream=true，自动降级为非流式重试
            if code in (400, 422) and cur_stream and "stream" in detail_l:
                cur_stream = False
                continue

            # 若上游接口不认识当前 reasoning_effort 档位，逐级降档（max -> xhigh -> high -> 移除）后重试
            if (
                code in (400, 422)
                and cur_reasoning_effort
                and any(tok in detail_l for tok in ("reasoning_effort", "reasoning", "effort", "unknown", "unsupported", "unrecognized", "extra_forbidden", "invalid"))
            ):
                cur_reasoning_effort = _step_down_reasoning_effort(cur_reasoning_effort)
                continue

            # 若部分外部模型 max_tokens 上限小于 32768，自动降一档（32768 -> 16384 -> 8192）重试
            if (
                code in (400, 422)
                and cur_max_tokens > 8192
                and any(tok in detail_l for tok in ("max_tokens", "max_completion_tokens", "maximum", "exceeds", "range"))
            ):
                cur_max_tokens = max(8192, cur_max_tokens // 2)
                continue

            # 若非流式仍遇到推理耗尽型 502 空回复，确保额度并重试
            if (
                transient_retries < 2
                and code in (502, 503, 504)
                and any(tok in detail_l for tok in ("reasoning", "empty reply", "cut at its length", "max_tokens"))
            ):
                transient_retries += 1
                cur_max_tokens = min(65536, max(cur_max_tokens * 2, 32768))
                messages.append({"role": "user", "content": "请务必在输出额度内完成推理并给出最终要求的 JSON 与代码。"})
                continue

            # 偶发网关 429/502/503/504 短暂退避重试
            if transient_retries < 2 and code in (429, 502, 503, 504):
                transient_retries += 1
                time.sleep(1.5 * transient_retries)
                continue
            raise RuntimeError(last_http_err) from None
        except (URLError, OSError, ValueError) as exc:
            watch_done.set()
            if stop_check and stop_check():
                raise UserStoppedError("已收到用户停止请求，已立即中断模型思考。") from None
            if transient_retries < 2:
                transient_retries += 1
                time.sleep(1.5)
                continue
            raise RuntimeError(f"多模态模型 API 连接失败或超时：{exc}") from None
        except Exception:
            watch_done.set()
            if stop_check and stop_check():
                raise UserStoppedError("已收到用户停止请求，已立即中断模型思考。") from None
            raise
        finally:
            watch_done.set()

        if reasoning:
            total_reasoning.append(reasoning)
        if content:
            stitched_content.append(content)

        # 情况 1：思维链太长被截断（正文为空），带着已流式收到的完整思维链继续想！
        full_content = "".join(stitched_content)
        if not full_content.strip():
            if seg_idx + 1 < max_segs:
                seg_idx += 1
                accum_r = "\n".join(total_reasoning).strip()
                if on_progress:
                    on_progress(
                        {
                            "event": "continuing_reasoning",
                            "segment": seg_idx + 1,
                            "max_segments": max_segs,
                            "total_reasoning_chars": len(accum_r),
                            "total_content_chars": 0,
                        }
                    )
                if accum_r:
                    messages.append({"role": "assistant", "content": f"<thinking>\n{_trim_reasoning_for_continuation(accum_r)}\n</thinking>"})
                    messages.append(
                        {
                            "role": "user",
                            "content": "你的思维链刚才因达到单次输出长度上限被截断了。请紧接上面的思考结论继续往下想（不要从头重复已经推过的内容），完成思考后直接输出最终要求的 JSON 与代码。",
                        }
                    )
                else:
                    messages.append({"role": "user", "content": "刚才未收到有效正文输出，请继续完成思考并输出最终要求的 JSON 与代码。"})
                continue
            raise RuntimeError(f"多模态模型连续 {max_segs} 段思考后仍未输出正文（已累计思考 {sum(len(x) for x in total_reasoning)} 字）")

        # 情况 2：正文输出一半被 finish_reason == "length" 截断，紧接着续写剩余正文！
        if finish_reason == "length" and seg_idx + 1 < max_segs:
            seg_idx += 1
            if on_progress:
                on_progress(
                    {
                        "event": "continuing_content",
                        "segment": seg_idx + 1,
                        "max_segments": max_segs,
                        "total_reasoning_chars": sum(len(x) for x in total_reasoning),
                        "total_content_chars": len(full_content),
                    }
                )
            messages.append({"role": "assistant", "content": full_content[-16000:]})
            messages.append(
                {
                    "role": "user",
                    "content": "你的最终输出刚才因达到长度上限被截断了。请直接从刚才截断的位置无缝续写剩余部分（不要重复前面已经输出的内容）。",
                }
            )
            continue

        # 情况 3：完整收到正文！
        if raw_text:
            return full_content
        try:
            return _parse_json_response(full_content)
        except (ValueError, KeyError, IndexError):
            if json_retries < 1:
                json_retries += 1
                stitched_content.clear()
                messages.append({"role": "assistant", "content": full_content[-4000:]})
                messages.append({"role": "user", "content": "请只返回严格合法的 JSON 对象，不要附加任何解释或多余文本。"})
                continue
            raise RuntimeError("多模态模型未返回合法 JSON 决策")

    raise RuntimeError(last_http_err or "多模态模型调用失败")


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


# ---------------------------------------------------------------------------
# 通用任意任务 / 叠衣服多模态真机 ASPIRE 进化引擎（零 Cosmos、零 GPU）
# ---------------------------------------------------------------------------

GENERAL_TASK_PRESETS: dict[str, dict[str, Any]] = {
    "fold_clothes": {
        "id": "fold_clothes",
        "title": "双臂叠衣服（多步长程）",
        "summary": "先捏起左/右衣袖或衣角向中心翻折，再进行底边对折并抚平，每步由 DeepSeek 视觉复核。",
        "prompt": "将桌面上铺开的衣物按步骤折叠整齐：优先使用 pinch_and_fold 原语依次将左侧衣袖/衣边和右侧衣袖/衣边向中心折回，再将下摆向上对折，必要时用 smooth_press 轻压抚平，确认叠放整齐后输出 done。",
        "default_arm": "auto",
        "default_max_rounds": 5,
    },
    "block_in_box": {
        "id": "block_in_box",
        "title": "橙色泡棉方块入盒（已实机验证）",
        "summary": "定位桌面橙色泡棉方块与敞口纸盒，同侧选臂直腕抓取并稳妥投入盒内，视觉终验。",
        "prompt": "把桌面上的橙色泡棉方块抓起并稳妥放入桌面上的敞口瓦楞纸盒中；如果投递落偏或弹落，根据最新实拍自动切换合适手臂重试，亲眼确认方块已落在盒内且桌面已空后输出 done。",
        "default_arm": "auto",
        "default_max_rounds": 3,
    },
    "custom_pick_place": {
        "id": "custom_pick_place",
        "title": "任意物体抓取与整理",
        "summary": "纯靠 DeepSeek-V4.1-Flash 多模态视觉定位任意目标物体与放置区域，结合标定深度 3D 反投影执行。",
        "prompt": "根据头部实拍识别桌面上的目标物体，用 pick_and_place 原语抓取并平稳放置到指定目标区域，完成后通过下一轮头部实拍视觉验收。",
        "default_arm": "auto",
        "default_max_rounds": 3,
    },
}

GENERAL_MULTIMODAL_SYSTEM_PROMPT = """你是 Kuavo 4 Pro 真机人形机器人的通用多模态 ASPIRE 智能体，负责完成用户指定的**任意桌面操作任务（包括双臂叠衣服、抓取整理、方块入盒等）**，并具备视觉自诊断、硬件标定微调与多步自进化能力。

你会收到：
1. 当前**带 0–1000 归一化坐标网格的转正头部实拍图**（横向 u∈[0,1000] 从左到右，纵向 v∈[0,1000] 从上到下，每 100 格画有浅色辅助线和刻度数字）；
2. 上一轮执行后的 6 格过程图、**腕部相机抓取瞬间近景特写**（若有）以及标定验证图（若有）；
3. 结构化遥测：用户自然语言任务 `task_prompt`、当前标定参数、可选的颜色辅助感知（仅当任务涉及橙色方块与纸盒时可参考，其他任务请直接看图选点！）、上一轮执行报告与 `/dexhand/state` 阻滞值。

坐标系与动作原语规范：
- 图像 `[u_1000, v_1000]`：
  - `u_1000` 越小越靠画面左侧（对应机器人左臂 `+Y` 侧），越大越靠画面右侧（对应机器人右臂 `-Y` 侧，右侧靠墙！）；
  - `v_1000` 越小越靠桌面远端（`+X` 增大），越大越靠机器人胸前近端（`+X` 减小）。
- 支持的底层安全原语（全部自动走直腕 `j6=j7=0`、零侧展避墙、桌面避碰硬护栏）：
  1. `"pick_and_place"`：适合刚性/半刚性物体搬运与入盒（抓起 → 高举 → 移至目标上方 → 松手释放）。
  2. `"pinch_and_fold"`：**适合叠衣服/布料柔性操作**（五指张开停于衣角/袖口上方 → 下探贴近桌面 1.6–2.4 cm 捏住布料 → 低弧线微抬 `lift_above_table_m` 约 `0.10–0.16 m` → 平滑牵引翻折至 `place_px_1000` → 贴近桌面 `place_above_table_m` 约 `0.03–0.05 m` 轻放松手 → 抬离）。
  3. `"smooth_press"`：适合抚平衣物折痕（手掌保持张开在起点上方 → 轻降贴近表面 → 平滑推抚到终点 → 抬离）。
- 6 维强脑手推荐（0=全张，100=全闭）：
  - 抓取方块/刚性物：`hand_open=[0,0,0,0,0,0]`, `hand_oppose=[0,100,0,0,0,0]`, `hand_pinch=[100,100,100,100,100,100]`
  - 捏起衣物布料边角：`hand_open=[0,0,0,0,0,0]`, `hand_oppose=[0,100,0,0,0,0]`, `hand_pinch=[92,100,95,95,60,60]`
  - 抚平衣物：`hand_open=[0,0,0,0,0,0]`, `hand_oppose=[0,0,0,0,0,0]`, `hand_pinch=[0,0,0,0,0,0]`
- 选臂建议：画面左半侧（`u_1000 < 500`）优先 `"left"`，右半侧优先 `"right"`，或设为 `"auto"` 由 3D `y > 0` 自动选左臂。
- **严格循证与真正自进化原则**：
  - 只有在亲眼从最新头部图确认用户任务已经完整达成时，才输出 `"action": "done"`；
  - 同侧选臂硬约束（绝不跨胸前抓取！）：方块/目标在画面右侧（`u_1000 > 540` 或 `y < -0.05`）**必须用 `"right"`**（左臂够不到右侧！）；在画面左侧（`u_1000 < 460` 或 `y > +0.05`）**必须用 `"left"`**（右臂够不到左侧！）；
  - 当系统在 `previous_rounds` 里提示 `grasp_status: "SLIPPED_OR_EMPTY"`（空捏或抬升滑脱）时，务必**同时对照「上一轮带绿/青十字的3D落点预览图」和「上一轮腕部相机抓取特写」**找出真实横向偏差（例如绿十字偏在物体左上、或腕部图里物体偏在拇指外侧），下一轮通过调整 `pick_px_1000` 或显式设置 **`grasp_xy_offset_m: [dx, dy]`**（单位米，`+dx` 朝前远端、`-dx` 朝近端、`+dy` 朝左、`-dy` 朝右，限幅 `±0.05 m`）把抓取中心真正移回物体正心，而不是盲目压低高度！
  - 没有明确系统硬件偏差证据时，不要盲目修改 `calibration_patch`（留 `null` 或 `[0,0,0]`）；
  - 多步长程任务（如叠衣服）每次只输出当前最清晰安全的**一步**动作，执行完拍新图看真实形变后再决策下一步（视觉闭环！）。

请严格只返回一个合法 JSON 对象（不要输出额外散文）：
{
  "task_stage": "当前任务进度简述，例如：步骤 1/3 折叠左侧衣袖向中心",
  "diagnosis": "基于当前带网格头部图、上一轮绿/青十字落点预览图与腕部特写图的简洁中文分析（若上一轮滑脱，必须明确指出横向/纵向偏差方向与本轮修正策略）",
  "action": "execute_primitive" | "run_bimanual_calibration" | "done",
  "calibration_patch": {
    "pinch_delta_local_m": [0.0, 0.0, 0.0],
    "surface_ray_offset_m": null,
    "grasp_z_above_table_m": null,
    "reason": ""
  },
  "primitive_plan": {
    "primitive": "pick_and_place" | "pinch_and_fold" | "smooth_press",
    "arm": "auto" | "left" | "right",
    "pick_label": "抓取/起点语义名称（如：左衣袖角 / 黄色方块）",
    "place_label": "放置/折叠落点语义名称（如：衣物中心 / 纸盒中央）",
    "pick_px_1000": [320, 620],
    "place_px_1000": [520, 560],
    "grasp_xy_offset_m": [0.0, 0.0],
    "place_xy_offset_m": [0.0, 0.0],
    "use_color_block_hint": false,
    "pre_grasp_dz_m": 0.12,
    "lift_above_table_m": 0.24,
    "place_above_table_m": 0.18,
    "grasp_z_above_table_m": 0.020,
    "hand_open": [0, 0, 0, 0, 0, 0],
    "hand_oppose": [0, 100, 0, 0, 0, 0],
    "hand_pinch": [100, 100, 100, 100, 100, 100]
  },
  "stop_reason": ""
}"""


def _load_ui_font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for cand in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def estimate_live_table_z(
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    calibrated_table_z_m: float,
    max_abs_delta_m: float = 0.035,
) -> tuple[float, dict[str, Any]]:
    """从当帧头部深度图实时估计桌面在 base_link 下的真实高度（2 mm 直方图众数峰值抗箱体/地面干扰，带漂移上限门禁）。"""
    cal_z = float(calibrated_table_z_m)
    h_img, w_img = depth_m.shape
    ys, xs = np.mgrid[0:h_img, 0:w_img]
    d = depth_m.astype(np.float64) * float(depth_scale)
    valid = (d > 0.30) & (d < 1.60)
    if not np.any(valid):
        return cal_z, {"live_measured": False, "table_z_m": round(cal_z, 5), "calibrated_table_z_m": round(cal_z, 5), "reason": "no_valid_depth"}

    pts_c = np.stack([(xs[valid] - intr.cx) * d[valid] / intr.fx, (ys[valid] - intr.cy) * d[valid] / intr.fy, d[valid]], axis=-1)
    pts_b = pts_c @ t_c2b[:3, :3].T + t_c2b[:3, 3]
    # 搜索窗口始终跟随标定值对称展开（移除旧的 0.22 m 写死上限，避免标定偏高时搜索区间变空）
    z_lo, z_hi = max(-0.05, cal_z - 0.085), min(0.45, cal_z + 0.085)
    roi = (
        (pts_b[:, 0] > 0.35)
        & (pts_b[:, 0] < 0.72)
        & (np.abs(pts_b[:, 1]) < 0.44)
        & (pts_b[:, 2] >= z_lo)
        & (pts_b[:, 2] <= z_hi)
    )
    zs = pts_b[roi, 2]
    if zs.size < 800:
        return cal_z, {"live_measured": False, "table_z_m": round(cal_z, 5), "calibrated_table_z_m": round(cal_z, 5), "reason": f"too_few_pts({zs.size})"}

    bins = np.arange(z_lo, z_hi + 0.002, 0.002)
    hist, edges = np.histogram(zs, bins=bins)
    if hist.size == 0:
        return cal_z, {"live_measured": False, "table_z_m": round(cal_z, 5), "calibrated_table_z_m": round(cal_z, 5), "reason": "empty_hist"}
    peak_idx = int(np.argmax(hist))
    peak_z = 0.5 * float(edges[peak_idx] + edges[peak_idx + 1])
    inliers = zs[np.abs(zs - peak_z) <= 0.012]
    if inliers.size < 800:
        return cal_z, {"live_measured": False, "table_z_m": round(cal_z, 5), "calibrated_table_z_m": round(cal_z, 5), "reason": f"weak_peak({inliers.size})"}

    live_z = float(np.median(inliers))
    std_m = float(np.std(inliers))
    if std_m > 0.015:
        return cal_z, {"live_measured": False, "table_z_m": round(cal_z, 5), "calibrated_table_z_m": round(cal_z, 5), "reason": f"high_std({std_m*1000:.1f}mm)"}

    delta_m = live_z - cal_z
    delta_mm = round(delta_m * 1000.0, 1)
    if not (0.02 <= live_z <= 0.25) or abs(delta_m) > float(max_abs_delta_m):
        return cal_z, {
            "live_measured": False,
            "drift_rejected": True,
            "table_z_m": round(cal_z, 5),
            "measured_table_z_m": round(live_z, 5),
            "calibrated_table_z_m": round(cal_z, 5),
            "delta_mm": delta_mm,
            "inliers": int(inliers.size),
            "std_mm": round(std_m * 1000.0, 2),
            "reason": f"drift_exceeds_limit({delta_mm:+.1f}mm, measured={live_z:.4f}m)",
        }

    return live_z, {
        "live_measured": True,
        "table_z_m": round(live_z, 5),
        "calibrated_table_z_m": round(cal_z, 5),
        "delta_mm": delta_mm,
        "inliers": int(inliers.size),
        "std_mm": round(std_m * 1000.0, 2),
    }


def check_head_pose_drift(
    telemetry: dict[str, Any] | None,
    cam_meta: dict[str, Any] | None,
    *,
    warn_deg: float = 1.5,
    block_deg: float = 2.5,
) -> dict[str, Any]:
    """核对当前头部双关节角与外参标定时的 head_rad，检测头部是否被转动导致外参失效。"""
    cur_raw = None
    if isinstance(telemetry, dict):
        cur_raw = telemetry.get("head_q") if telemetry.get("head_q") is not None else telemetry.get("head_rad")
    cal_raw = cam_meta.get("head_rad") if isinstance(cam_meta, dict) else None
    if (
        not isinstance(cur_raw, (list, tuple))
        or not isinstance(cal_raw, (list, tuple))
        or len(cur_raw) < 2
        or len(cal_raw) < 2
    ):
        return {"checked": False, "ok": True, "blocked": False, "max_diff_deg": 0.0, "message": ""}
    cur = [float(cur_raw[0]), float(cur_raw[1])]
    cal = [float(cal_raw[0]), float(cal_raw[1])]
    diff_deg = [round(float(np.degrees(cur[0] - cal[0])), 2), round(float(np.degrees(cur[1] - cal[1])), 2)]
    max_diff = max(abs(diff_deg[0]), abs(diff_deg[1]))
    ok = max_diff <= float(warn_deg)
    blocked = max_diff > float(block_deg)
    msg = ""
    if blocked:
        msg = (
            f"头部关节角相对标定时偏转 {max_diff:.2f}°（yaw {diff_deg[0]:+.2f}°, pitch {diff_deg[1]:+.2f}° > {block_deg:.1f}°），"
            "当前头部外参已失效，已拦截运动！请将头部回正或先做外参重标定。"
        )
    elif not ok:
        msg = (
            f"提示：头部关节角相对标定时偏移 {max_diff:.2f}°（yaw {diff_deg[0]:+.2f}°, pitch {diff_deg[1]:+.2f}°），"
            "3D 落点可能存在轻微漂移。"
        )
    return {
        "checked": True,
        "ok": ok,
        "blocked": blocked,
        "max_diff_deg": round(max_diff, 2),
        "diff_deg": diff_deg,
        "current_head_rad": [round(cur[0], 5), round(cur[1], 5)],
        "calibrated_head_rad": [round(cal[0], 5), round(cal[1], 5)],
        "message": msg,
    }


def _is_hand_flexion_closing(cmd: Any, threshold: float = 60.0) -> bool:
    """判断 6 维强脑手指令是否处于真实弯曲闭合（排除 index=1 拇指对掌 CMC 通道，防止 [0,100,0,0,0,0] 被误判为闭合）。"""
    if not isinstance(cmd, (list, tuple)) or len(cmd) < 6:
        return False
    return max(float(cmd[0]), float(cmd[2]), float(cmd[3]), float(cmd[4]), float(cmd[5])) >= float(threshold)


def refine_pick_object_3d(
    u_1000: float,
    v_1000: float,
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
    surface_ray_offset_m: float = 0.024,
    target_z_above_table_m: float = 0.020,
) -> tuple[np.ndarray | None, dict[str, Any]]:
    """颜色无关 3D 局部高度精对齐：在 VLM 粗选点 ±65 px 内自动吸附到最近实体凸起物体的几何中心。"""
    import cv2

    h_img, w_img = depth_m.shape
    u_up = float(np.clip(u_1000, 0.0, 1000.0)) / 1000.0 * (w_img - 1)
    v_up = float(np.clip(v_1000, 0.0, 1000.0)) / 1000.0 * (h_img - 1)
    u_raw = int(round((w_img - 1) - u_up))
    v_raw = int(round((h_img - 1) - v_up))

    rad = 65
    x0, x1 = max(0, u_raw - rad), min(w_img, u_raw + rad + 1)
    y0, y1 = max(0, v_raw - rad), min(h_img, v_raw + rad + 1)
    sub_d = depth_m[y0:y1, x0:x1] * float(depth_scale)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    r_c2b, t_vec = t_c2b[:3, :3], t_c2b[:3, 3]
    valid = (sub_d > 0.25) & (sub_d < 1.25)
    pts_c = np.stack([(xs - intr.cx) * sub_d / intr.fx, (ys - intr.cy) * sub_d / intr.fy, sub_d], axis=-1)
    pts_b = pts_c @ r_c2b.T + t_vec
    obj_mask = (
        valid
        & (pts_b[..., 2] > table_z_m + 0.016)
        & (pts_b[..., 2] < table_z_m + 0.135)
        & (pts_b[..., 0] > 0.24)
        & (pts_b[..., 0] < 0.72)
        & (np.abs(pts_b[..., 1]) < 0.44)
    )
    n_lbl, labels, stats, centroids = cv2.connectedComponentsWithStats(obj_mask.astype(np.uint8), connectivity=8)
    best = None
    cx0, cy0 = float(u_raw - x0), float(v_raw - y0)
    for cid in range(1, n_lbl):
        area = int(stats[cid, cv2.CC_STAT_AREA])
        if area < 75:
            continue
        dist = float(np.hypot(centroids[cid][0] - cx0, centroids[cid][1] - cy0))
        if best is None or dist < best[0]:
            best = (dist, cid, area)
    if best is None:
        return None, {"refined": False, "reason": "局部窗口内未检测到高于桌面 1.6 cm 的立体凸起"}

    dist_px, cid, area = best
    sel = pts_b[labels == cid]
    p_surf = np.median(sel, axis=0)
    ray = p_surf - t_vec
    ray_u = ray / max(1e-6, float(np.linalg.norm(ray)))
    p_ray = p_surf + float(surface_ray_offset_m) * ray_u
    pick_xyz = np.array([float(p_ray[0]), float(p_ray[1]), float(table_z_m + target_z_above_table_m)], dtype=np.float64)
    top_z = float(np.percentile(sel[:, 2], 95))
    return pick_xyz, {
        "refined": True,
        "area_px": area,
        "snap_dist_px": round(dist_px, 1),
        "top_z_m": round(top_z, 4),
        "object_height_m": round(max(0.0, top_z - float(table_z_m)), 4),
    }


def refine_container_place_3d(
    u_1000: float,
    v_1000: float,
    raw_rgb_path: Path,
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
) -> tuple[np.ndarray | None, float | None, dict[str, Any]]:
    """当落点在敞口纸盒/容器附近时，自动按容器上沿 3D 包围盒中心定位，避免穿透盒口读到后壁/白板深度。"""
    h_img, w_img = depth_m.shape
    u_up = float(np.clip(u_1000, 0.0, 1000.0)) / 1000.0 * (w_img - 1)
    v_up = float(np.clip(v_1000, 0.0, 1000.0)) / 1000.0 * (h_img - 1)
    u_raw = int(round((w_img - 1) - u_up))
    v_raw = int(round((h_img - 1) - v_up))

    rad = 115
    x0, x1 = max(0, u_raw - rad), min(w_img, u_raw + rad + 1)
    y0, y1 = max(0, v_raw - rad), min(h_img, v_raw + rad + 1)
    rgb_raw = np.asarray(Image.open(raw_rgb_path).convert("RGB"))
    sub_g = rgb_raw[y0:y1, x0:x1].mean(axis=2)
    sub_d = depth_m[y0:y1, x0:x1] * float(depth_scale)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    r_c2b, t_vec = t_c2b[:3, :3], t_c2b[:3, 3]
    valid = (sub_d > 0.30) & (sub_d < 1.15) & (sub_g < 185)
    pts_c = np.stack([(xs - intr.cx) * sub_d / intr.fx, (ys - intr.cy) * sub_d / intr.fy, sub_d], axis=-1)
    pts_b = pts_c @ r_c2b.T + t_vec
    rim = (
        valid
        & (pts_b[..., 2] > table_z_m + 0.085)
        & (pts_b[..., 2] < table_z_m + 0.195)
        & (pts_b[..., 0] > 0.34)
        & (pts_b[..., 0] < 0.70)
        & (np.abs(pts_b[..., 1]) < 0.35)
    )
    pr = pts_b[rim]
    if pr.shape[0] < 60:
        return None, None, {"refined": False}
    box_x = 0.5 * (float(np.percentile(pr[:, 0], 3)) + float(np.percentile(pr[:, 0], 97)))
    box_y = 0.5 * (float(np.percentile(pr[:, 1], 3)) + float(np.percentile(pr[:, 1], 97)))
    rim_z = float(np.percentile(pr[:, 2], 95))
    return (
        np.array([box_x, box_y, rim_z + 0.12], dtype=np.float64),
        rim_z,
        {"refined": True, "rim_pts": int(pr.shape[0]), "rim_z_m": round(rim_z, 4)},
    )


def diagnose_hand_grasp_feedback(exec_res: dict[str, Any]) -> dict[str, Any]:
    """根据 /dexhand/state 在闭合抓取与抬升时的阻滞值判断是否空捏或滑脱（兼容 L1 与 L2 多步程序）。"""
    events = exec_res.get("hand_events") or []
    at_grasp = next((e.get("fb") for e in events if e.get("at") == "grasp" and isinstance(e.get("fb"), list)), None)
    at_lift = next((e.get("fb") for e in events if e.get("at") == "lift_post_grasp" and isinstance(e.get("fb"), list)), None)
    if at_grasp is None:
        # L2 模式：找最近一次真实弯曲闭合手指令（排除第 2 维拇指对掌 CMC 通道）及其后的第一个抬升/移动反馈
        for idx, ev in enumerate(events):
            cmd = ev.get("cmd")
            fb = ev.get("fb")
            if _is_hand_flexion_closing(cmd, 60.0) and isinstance(fb, list):
                at_grasp = fb
                at_lift = None
                if idx + 1 < len(events) and isinstance(events[idx + 1].get("fb"), list):
                    nxt_cmd = events[idx + 1].get("cmd")
                    if not isinstance(nxt_cmd, list) or _is_hand_flexion_closing(nxt_cmd, 60.0):
                        at_lift = events[idx + 1]["fb"]
    if not at_grasp or len(at_grasp) < 6:
        return {"grasp_status": "UNKNOWN", "detail": "本轮无闭合抓取动作或缺少手指阻滞反馈"}
    lift_fb = at_lift if (at_lift and len(at_lift) >= 6) else at_grasp
    fingers_closed_hard = sum(1 for v in lift_fb[2:6] if float(v) >= 94.0)
    if fingers_closed_hard >= 3:
        return {
            "grasp_status": "SLIPPED_OR_EMPTY",
            "at_grasp_fb": at_grasp,
            "at_lift_fb": lift_fb,
            "detail": f"闭合/抬升时手指阻滞 {lift_fb} 显示多数手指合死(>=94)，极大概率抓偏空捏或抬升滑脱！请务必对照上一轮轨迹预览图与腕部特写修正抓取位置或策略！",
        }
    return {
        "grasp_status": "HOLDING_OBJECT",
        "at_grasp_fb": at_grasp,
        "at_lift_fb": lift_fb,
        "detail": f"闭合/抬升时手指存在有效阻滞 {lift_fb}，疑似已夹持物体，请结合最新头部图确认是否成功完成任务。",
    }


def render_grid_overlay_image(raw_rgb_path: Path, out_path: Path) -> Path:
    """将 180° 倒装头部实拍图转正，并叠加 0-1000 归一化参考网格供多模态模型精准选点。"""
    im_up = Image.open(raw_rgb_path).convert("RGB").rotate(180)
    w, h = im_up.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for tick in range(100, 1000, 100):
        x = int(round(tick * w / 1000.0))
        y = int(round(tick * h / 1000.0))
        major = tick == 500
        col = (255, 230, 80, 150) if major else (255, 255, 255, 95)
        draw.line([(x, 0), (x, h)], fill=col, width=2 if major else 1)
        draw.line([(0, y), (w, y)], fill=col, width=2 if major else 1)
        draw.rectangle([x - 14, 2, x + 16, 16], fill=(0, 0, 0, 155))
        draw.text((x - 11, 3), str(tick), fill=(255, 240, 120, 245))
        draw.rectangle([2, y - 7, 30, y + 7], fill=(0, 0, 0, 155))
        draw.text((4, y - 6), str(tick), fill=(255, 240, 120, 245))
    merged = Image.alpha_composite(im_up.convert("RGBA"), overlay).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    merged.save(out_path, quality=92)
    return out_path


def deproject_pixel_to_base(
    u_1000: float,
    v_1000: float,
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
    surface_ray_offset_m: float = 0.0,
    target_z_above_table_m: float | None = None,
) -> tuple[np.ndarray, bool]:
    """将转正头图上的 [0..1000] 归一化像素反投影到 base_link 3D 坐标（带深度空洞桌面射线回退）。"""
    h_img, w_img = depth_m.shape
    u_up = float(np.clip(u_1000, 0.0, 1000.0)) / 1000.0 * (w_img - 1)
    v_up = float(np.clip(v_1000, 0.0, 1000.0)) / 1000.0 * (h_img - 1)
    # 头部相机原始帧倒装 180°
    u_raw = (w_img - 1) - u_up
    v_raw = (h_img - 1) - v_up

    r_c2b, t_vec = t_c2b[:3, :3], t_c2b[:3, 3]
    ray_cam = np.array([(u_raw - intr.cx) / intr.fx, (v_raw - intr.cy) / intr.fy, 1.0], dtype=np.float64)
    ray_base = r_c2b @ ray_cam

    ui, vi = int(round(u_raw)), int(round(v_raw))
    patch = depth_m[max(0, vi - 4) : min(h_img, vi + 5), max(0, ui - 4) : min(w_img, ui + 5)]
    valid = patch[(patch > 0.25) & (patch < 1.35)]
    used_depth = False
    if valid.size >= 5:
        z_cam = float(np.median(valid)) * float(depth_scale)
        p_surf = t_vec + z_cam * ray_base
        used_depth = True
        if abs(surface_ray_offset_m) > 1e-6:
            ray_u = ray_base / max(1e-6, float(np.linalg.norm(ray_base)))
            p_surf = p_surf + float(surface_ray_offset_m) * ray_u
    else:
        # 深度空洞时按相机射线与目标高度平面求交
        z_plane = table_z_m + (float(target_z_above_table_m) if target_z_above_table_m is not None else 0.02)
        if abs(float(ray_base[2])) < 1e-4:
            p_surf = np.array([0.48, 0.0, z_plane], dtype=np.float64)
        else:
            lam = (z_plane - float(t_vec[2])) / float(ray_base[2])
            p_surf = t_vec + max(0.25, min(1.35, lam)) * ray_base

    if target_z_above_table_m is not None:
        p_surf = np.array([float(p_surf[0]), float(p_surf[1]), float(table_z_m + target_z_above_table_m)], dtype=np.float64)
    return p_surf, used_depth


def render_general_task_preview(
    raw_rgb_path: Path,
    out_path: Path,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    pick_xyz: np.ndarray,
    place_xyz: np.ndarray,
    arm: str,
    primitive: str,
    task_stage: str,
    pick_label: str = "起点",
    place_label: str = "落点",
) -> Path:
    """在转正头部实拍图上绘制 3D 反投影抓取起点（绿）、落点（青）及运动箭头（黄）。"""
    t_b2c = np.linalg.inv(t_c2b)
    im = Image.open(raw_rgb_path).convert("RGB")
    w_img, h_img = im.size

    def _proj_up(pb: np.ndarray) -> tuple[float, float]:
        pc = t_b2c[:3, :3] @ pb + t_b2c[:3, 3]
        if pc[2] <= 0.05:
            return (w_img * 0.5, h_img * 0.5)
        u_raw = intr.fx * pc[0] / pc[2] + intr.cx
        v_raw = intr.fy * pc[1] / pc[2] + intr.cy
        return (w_img - 1.0 - u_raw, h_img - 1.0 - v_raw)

    im_up = im.rotate(180)
    draw = ImageDraw.Draw(im_up)
    font_sm = _load_ui_font(13)
    font_xs = _load_ui_font(12)
    p1 = _proj_up(pick_xyz)
    p2 = _proj_up(place_xyz)

    # 运动指向箭头
    draw.line([p1, p2], fill=(255, 220, 40), width=3)
    vec = np.array([p2[0] - p1[0], p2[1] - p1[1]], dtype=np.float64)
    norm = float(np.linalg.norm(vec))
    if norm > 12.0:
        uvec = vec / norm
        perp = np.array([-uvec[1], uvec[0]])
        tip = np.array(p2)
        left_wing = tip - 12.0 * uvec + 6.0 * perp
        right_wing = tip - 12.0 * uvec - 6.0 * perp
        draw.polygon([tuple(tip), tuple(left_wing), tuple(right_wing)], fill=(255, 220, 40))

    for pt, col, tag in ((p1, (0, 240, 120), f"抓:{pick_label}"), (p2, (0, 220, 255), f"放:{place_label}")):
        u, v = pt
        draw.ellipse([u - 8, v - 8, u + 8, v + 8], outline=col, width=3)
        draw.line([(u - 13, v), (u + 13, v)], fill=col, width=2)
        draw.line([(u, v - 13), (u, v + 13)], fill=col, width=2)
        txt = tag[:14]
        bx = max(4, min(w_img - 135, int(u + 10)))
        by = max(32, min(h_img - 46, int(v - 11)))
        draw.rectangle([bx, by, min(w_img - 2, bx + 132), by + 20], fill=(10, 18, 32))
        draw.text((bx + 4, by + 2), txt, fill=col, font=font_xs)

    draw.rectangle([0, 0, w_img, 28], fill=(10, 18, 32))
    banner = (
        f"{primitive.upper()} | ARM={arm.upper()} | "
        f"pick={[round(float(x), 3) for x in pick_xyz]} -> place={[round(float(x), 3) for x in place_xyz]}"
    )
    draw.text((8, 6), banner, fill=(130, 245, 190), font=font_xs)
    if task_stage:
        draw.rectangle([0, h_img - 26, w_img, h_img], fill=(10, 18, 32))
        draw.text((8, h_img - 22), task_stage[:48], fill=(240, 244, 255), font=font_sm)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    im_up.save(out_path, quality=92)
    return out_path


def plan_guarded_primitive_motion(
    kin: KuavoKinematicsSolver,
    *,
    primitive: str,
    arm: str,
    pick_xyz: np.ndarray,
    place_xyz: np.ndarray,
    table_z_m: float,
    hand_cal: HandCalibrationParams,
    policy: dict[str, Any],
    block_roi_upright: list[int] | None = None,
) -> tuple[bool, dict[str, Any] | None, str]:
    """通用原语（pick_and_place / pinch_and_fold / smooth_press）直腕安全轨迹规划与物理硬护栏检验。"""
    prim = str(primitive or "pick_and_place").strip().lower()
    if prim not in ("pick_and_place", "pinch_and_fold", "smooth_press"):
        return False, None, f"不支持的动作原语：{prim!r}"

    arm_norm = str(arm or "auto").strip().lower()
    if arm_norm == "auto":
        arm_norm = "left" if float(pick_xyz[1]) >= 0.0 else "right"
    if arm_norm not in ("left", "right"):
        return False, None, f"无效手臂参数：{arm_norm!r}"

    # 桌面工作区硬边界拦截
    for label, pt in (("起点", pick_xyz), ("落点", place_xyz)):
        if not (0.24 <= float(pt[0]) <= 0.72 and -0.44 <= float(pt[1]) <= 0.44):
            return (
                False,
                None,
                f"{label}坐标超出安全桌面工作区 x∈[0.24,0.72], y∈[-0.44,0.44]：{[round(float(v), 3) for v in pt]}",
            )

    pre_dz = float(np.clip(float(policy.get("pre_grasp_dz_m", 0.12)), 0.08, 0.18))
    grasp_z_above = float(
        np.clip(float(policy.get("grasp_z_above_table_m", hand_cal.grasp_z_above_table_m)), 0.015, 0.055)
    )
    if prim == "pinch_and_fold":
        lift_above = float(np.clip(float(policy.get("lift_above_table_m", 0.14)), 0.09, 0.28))
        place_above = float(np.clip(float(policy.get("place_above_table_m", 0.045)), 0.025, 0.16))
        default_pinch: tuple[int, ...] = (92, 100, 95, 95, 60, 60)
    elif prim == "smooth_press":
        lift_above = float(np.clip(float(policy.get("lift_above_table_m", 0.045)), 0.025, 0.10))
        place_above = float(np.clip(float(policy.get("place_above_table_m", 0.045)), 0.025, 0.10))
        default_pinch = REAL_HAND_OPEN
    else:
        lift_above = float(np.clip(float(policy.get("lift_above_table_m", 0.28)), 0.14, 0.36))
        place_above = float(np.clip(float(policy.get("place_above_table_m", 0.22)), 0.04, 0.32))
        default_pinch = REAL_HAND_CUBE_PINCH

    grasp_p = np.array([float(pick_xyz[0]), float(pick_xyz[1]), float(table_z_m + grasp_z_above)], dtype=np.float64)
    # 右臂抬升与预抓取靠近右侧靠墙极限时略微向内收 1.5 cm，保证全轨迹靠墙安全
    pre_y = max(grasp_p[1], -0.325) if arm_norm == "right" else grasp_p[1]
    pre_p = np.array([grasp_p[0], pre_y, float(grasp_p[2] + pre_dz)], dtype=np.float64)
    lift_p = np.array([grasp_p[0], pre_y, float(table_z_m + lift_above)], dtype=np.float64)
    abv_p = np.array([float(place_xyz[0]), float(place_xyz[1]), float(table_z_m + max(lift_above, place_above + 0.05))], dtype=np.float64)
    drp_p = np.array([float(place_xyz[0]), float(place_xyz[1]), float(table_z_m + place_above)], dtype=np.float64)

    pinch_local = hand_cal.pinch_local_for(arm_norm)
    tag = "l" if arm_norm == "left" else "r"
    qids = kin.arm_qpos[arm_norm]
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
        curl_nz = float(-r_mat[2, 1]) if arm_norm == "left" else float(r_mat[2, 1])
        max_y = max(abs(float(kin.data.xpos[bi][1])) for bi in arm_body_ids)
        return pinch, w, r_mat, curl_nz, max_y

    limits = kin.arm_limits[arm_norm]
    if arm_norm == "left":
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.05, -1.50, -2.5, -1.00]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.72, 0.60, -0.05, -0.25]))
        seed_side = np.array([-0.55, 0.35, -0.65, -1.15, -0.78, 0.0, 0.0])
        seed_mid = np.array([-1.20, 0.12, -1.10, -1.15, -0.40, 0.0, 0.0])
    else:
        lo = np.maximum(limits[0, :5], np.array([-2.2, -0.24, -0.60, -2.5, 0.25]))
        hi = np.minimum(limits[1, :5], np.array([1.2, 0.20, 1.50, -0.05, 1.00]))
        seed_side = np.array([-0.35, -0.22, 0.22, -1.48, 0.85, 0.0, 0.0])
        seed_mid = np.array([-1.20, -0.15, 1.15, -1.20, 0.40, 0.0, 0.0])

    def _solve(tgt: np.ndarray, seed: np.ndarray, *, want_down: float = -0.10) -> tuple[np.ndarray, np.ndarray, float, float]:
        q0 = np.clip(seed[:5], lo + 1e-3, hi - 1e-3)

        def _res(q5: np.ndarray) -> np.ndarray:
            q7 = np.array([*q5, 0.0, 0.0], dtype=np.float64)
            pinch, _, r_mat, curl_nz, my = _fk(q7)
            fing_z = float(-r_mat[2, 2])
            up_pen = max(0.0, fing_z) * 20.0
            wall_pen = max(0.0, my - 0.352) * 140.0 if arm_norm == "right" else 0.0
            return np.concatenate(
                [
                    (pinch - tgt) * 220.0,
                    np.array([(curl_nz - (-0.98)) * 7.0, (fing_z - want_down) * 2.0, up_pen, wall_pen]),
                    (q5 - q0) * 0.04,
                ]
            )

        sol = least_squares(_res, q0, bounds=(lo, hi), max_nfev=140)
        q7 = np.array([*sol.x, 0.0, 0.0], dtype=np.float64)
        pinch, w, _, _, _ = _fk(q7)
        return q7, pinch, float(np.linalg.norm(pinch - tgt)), float(w[2])

    q_pre, _, _, _ = _solve(pre_p, seed_side)
    q_grp, p_grp, err_grp, w_grp_z = _solve(grasp_p, q_pre)
    q_lift, _, _, _ = _solve(lift_p, q_pre)
    q_abv, _, _, _ = _solve(abv_p, seed_mid, want_down=-0.05)
    q_drp, p_drp, err_drp, w_drp_z = _solve(drp_p, q_abv, want_down=-0.05)

    if err_grp > 0.035:
        return False, None, f"起点超出{arm_norm}臂可达范围（IK 误差 {err_grp * 1000:.1f} mm > 35 mm）"
    if err_drp > 0.048:
        return False, None, f"落点超出{arm_norm}臂可达范围（IK 误差 {err_drp * 1000:.1f} mm > 48 mm）"
    if w_grp_z < table_z_m + 0.036:
        return False, None, f"起点腕部离桌安全余量不足（wrist_z={w_grp_z:.3f} < {table_z_m + 0.036:.3f}）"
    if w_drp_z < table_z_m + 0.036:
        return False, None, f"落点腕部离桌安全余量不足（wrist_z={w_drp_z:.3f} < {table_z_m + 0.036:.3f}）"

    tr = SAFE_TRANSIT_QPOS[arm_norm]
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

    max_abs_y = 0.0
    for (_, q0), (_, q1) in zip(keyframes[1:-2], keyframes[2:-1]):
        q0a, q1a = np.asarray(q0), np.asarray(q1)
        for alpha in np.linspace(0.0, 1.0, 20):
            _, _, _, _, my = _fk((1.0 - alpha) * q0a + alpha * q1a)
            if my > max_abs_y:
                max_abs_y = my
    if arm_norm == "right" and max_abs_y > 0.368:
        return False, None, f"右臂轨迹靠墙越界：max|y|={max_abs_y:.3f} m > 0.368 m"

    def _clean_hand(val: Any, default: tuple[int, ...]) -> list[int]:
        if isinstance(val, (list, tuple)) and len(val) == 6:
            return [int(max(0, min(100, round(float(x))))) for x in val]
        return list(default)

    plan_dict = {
        "primitive": prim,
        "arm": arm_norm,
        "autonomous_perception": True,
        "pinch_local": [round(float(v), 5) for v in pinch_local],
        "table_z_m": round(float(table_z_m), 5),
        "block_roi_upright": block_roi_upright,
        "grasp_tcp_xyz": [round(float(v), 5) for v in p_grp],
        "drop_tcp_xyz": [round(float(v), 5) for v in p_drp],
        "grasp_err_mm": round(err_grp * 1000.0, 2),
        "drop_err_mm": round(err_drp * 1000.0, 2),
        "max_abs_y_m": round(max_abs_y, 4),
        "wrist_above_table_m": round(min(w_grp_z, w_drp_z) - float(table_z_m), 4),
        "hand_open": _clean_hand(policy.get("hand_open"), REAL_HAND_OPEN),
        "hand_oppose": _clean_hand(policy.get("hand_oppose"), REAL_HAND_OPEN if prim == "smooth_press" else REAL_HAND_PRE_OPPOSE),
        "hand_pinch": _clean_hand(policy.get("hand_pinch"), default_pinch),
        "keyframes": keyframes,
    }
    return True, plan_dict, "安全校验通过"


def run_general_multimodal_aspire_loop(
    backend: RealRobotBackend,
    kin: KuavoKinematicsSolver,
    *,
    task_prompt: str,
    run_dir: Path,
    camera_cal_path: Path = DEFAULT_CAMERA_CAL_PATH,
    hand_cal_path: Path = DEFAULT_HAND_CAL_PATH,
    max_rounds: int = 3,
    arm_preference: str = "auto",
    dry_run: bool = False,
    model_fn: Callable[[dict[str, Any], list[tuple[str, Path]]], dict[str, Any]] | None = None,
    stop_check: Callable[[], bool] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    guidance_file: Path | None = None,
) -> dict[str, Any]:
    """通用多模态 DeepSeek-V4.1-Flash 真机 ASPIRE 进化闭环（支持任意自然语言任务与叠衣服多步折衣）。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    hand_cal = HandCalibrationParams.load(hand_cal_path)
    emit = on_event or (lambda _ev: None)
    history: list[dict[str, Any]] = []
    last_images: list[tuple[str, Path]] = []
    final_status = "dry_run_completed" if dry_run else "max_rounds_reached"
    max_r = 1 if dry_run else max(1, min(10, int(max_rounds)))
    live_state: dict[str, Any] = {"rnd": 0, "rec": None}
    guidance_cursor: dict[str, int] = {"lines": 0}
    stream_log = LiveStreamWriter(run_dir)
    save_gate: dict[str, float] = {"t": 0.0}

    def _save_summary(status_str: str, live_rec: dict[str, Any] | None = None) -> dict[str, Any]:
        rounds_all = list(history)
        if live_rec is not None:
            rounds_all.append(dict(live_rec))
        summary = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "task_prompt": task_prompt,
            "arm_preference": arm_preference,
            "dry_run": bool(dry_run),
            "status": status_str,
            "rounds_executed": len(rounds_all),
            "final_hand_calibration": hand_cal.to_dict(),
            "history": rounds_all,
        }
        target = run_dir / "run_summary.json"
        pending = run_dir / "run_summary.json.tmp"
        pending.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(target)
        return summary

    def _on_stream_progress(info: dict[str, Any]) -> None:
        rnd_now = int(live_state["rnd"])
        ev_type = info.get("event")
        seg = info.get("segment", 1)
        max_seg = info.get("max_segments", 5)
        r_ch = info.get("total_reasoning_chars", 0)
        c_ch = info.get("total_content_chars", 0)
        stream_log.append(rnd_now, str(info.get("reasoning_delta") or ""), str(info.get("content_delta") or ""))
        if ev_type == "continuing_reasoning":
            stream_log.marker(rnd_now, f"思维链达到单次上限，自动续想第 {seg}/{max_seg} 段")
        elif ev_type == "continuing_content":
            stream_log.marker(rnd_now, f"正文达到长度上限，自动续写第 {seg}/{max_seg} 段")
        now_t = time.monotonic()
        if ev_type not in ("continuing_reasoning", "continuing_content") and now_t - save_gate["t"] < 1.0:
            return
        save_gate["t"] = now_t
        if ev_type == "continuing_reasoning":
            msg = f"第 {rnd_now}/{max_r} 轮：思维链达到单次 32768 上限（已保留 {r_ch} 字思考），正在自动续想（第 {seg}/{max_seg} 段）…"
            emit({"stage": "thinking", "round": rnd_now, "message": msg})
        elif ev_type == "continuing_content":
            msg = f"第 {rnd_now}/{max_r} 轮：正文输出达到长度上限（已收 {c_ch} 字），正在自动续写（第 {seg}/{max_seg} 段）…"
            emit({"stage": "thinking", "round": rnd_now, "message": msg})
        else:
            msg = f"第 {rnd_now}/{max_r} 轮：流式深度思考中（第 {seg}/{max_seg} 段 · 思考 {r_ch} 字 / 正文 {c_ch} 字）…"
            emit({"stage": "thinking_stream", "round": rnd_now, "replace_last": True, "message": msg})
        lrec = live_state.get("rec")
        if isinstance(lrec, dict):
            lrec.update({
                "in_progress": True,
                "live_stage": "continuing" if ev_type in ("continuing_reasoning", "continuing_content") else "thinking",
                "live_status_text": msg,
                "live_reasoning_chars": r_ch,
                "live_content_chars": c_ch,
                "live_segment": seg,
                "live_max_segments": max_seg,
            })
            if info.get("reasoning_tail"):
                lrec["live_reasoning_tail"] = str(info["reasoning_tail"])[-1200:]
            _save_summary("running", lrec)

    llm_call = model_fn or (
        lambda payload, imgs: call_multimodal_deepseek(
            payload,
            imgs,
            system_prompt=resolve_system_prompt("l1", GENERAL_MULTIMODAL_SYSTEM_PROMPT)[0],
            timeout_s=240,
            max_tokens=32768,
            reasoning_effort="profile",
            stream=True,
            max_continuations=4,
            on_progress=_on_stream_progress,
            stop_check=stop_check,
        )
    )

    def _finalize_rec(r_obj: dict[str, Any]) -> None:
        for k in ("in_progress", "live_stage", "live_status_text", "live_reasoning_chars", "live_content_chars", "live_segment", "live_max_segments", "live_reasoning_tail"):
            r_obj.pop(k, None)

    def _fail_and_save(r_obj: dict[str, Any], exc: Exception) -> None:
        stage_before = str(r_obj.get("live_stage") or "")
        _finalize_rec(r_obj)
        r_obj["error"] = str(exc)
        if stage_before:
            r_obj["failed_stage"] = stage_before
        live_state["rec"] = None
        _save_summary("failed", r_obj)

    for rnd in range(1, max_r + 1):
        live_state["rnd"] = rnd
        if stop_check and stop_check():
            final_status = "stopped_by_user"
            emit({"stage": "stopped", "round": rnd, "message": "已收到用户停止请求，安全结束轮次。"})
            break

        rdir = run_dir / f"round_{rnd:02d}"
        rdir.mkdir(parents=True, exist_ok=True)
        rec: dict[str, Any] = {
            "round": rnd,
            "in_progress": True,
            "live_stage": "capturing",
            "live_status_text": f"第 {rnd}/{max_r} 轮：正在采集真机头部 RGB-D 与遥测…",
            "action": "in_progress",
        }
        live_state["rec"] = rec
        _save_summary("running", rec)
        emit({"stage": "capturing", "round": rnd, "message": f"第 {rnd}/{max_r} 轮：正在采集真机头部 RGB-D 与遥测…"})

        try:
            raw_rgb, raw_depth, telemetry = backend.capture_scene(rdir)
        except Exception as exc:
            _fail_and_save(rec, exc)
            raise
        intr, t_c2b, cam_meta = load_camera_calibration_full(camera_cal_path)
        depth_scale = float(cam_meta.get("depth_scale", 1.0))
        cal_table_z = float(cam_meta["table_z_base_m"]) if cam_meta.get("table_z_base_m") is not None else 0.0884
        depth_m = np.load(raw_depth).astype(np.float64) / 1000.0
        table_z, live_tbl_meta = estimate_live_table_z(
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            calibrated_table_z_m=cal_table_z,
        )
        save_live_table_z(live_tbl_meta, camera_cal_path=camera_cal_path, source="l1_round")
        head_drift = check_head_pose_drift(telemetry, cam_meta)
        if head_drift.get("checked") and not head_drift.get("ok"):
            rec["head_pose_drift"] = head_drift
            emit({"stage": "warning", "round": rnd, "message": head_drift["message"]})

        grid_img = render_grid_overlay_image(raw_rgb, rdir / "scene_grid.jpg")
        # 仍附带一份可选的方块辅助感知，若任务涉及方块入盒可供参考
        aux_scene = perceive_table_scene(
            raw_rgb,
            raw_depth,
            camera_cal_path=camera_cal_path,
            hand_cal=hand_cal,
            preview_out_path=rdir / "scene_aux_block.jpg",
        )

        prompt_payload = {
            "task_prompt": task_prompt,
            "arm_preference": arm_preference,
            "round": rnd,
            "max_rounds": max_r,
            "dry_run": bool(dry_run),
            "robot_telemetry": telemetry,
            "camera_calibration_meta": cam_meta,
            "head_pose_drift": head_drift,
            "hand_calibration": hand_cal.to_dict(),
            "optional_block_box_hint": aux_scene.to_dict(),
            "previous_rounds": history[-3:],
        }
        imgs_for_llm: list[tuple[str, Path]] = [("当前带0-1000网格转正头部实拍图", grid_img), *last_images]

        rec["grid_image"] = str(grid_img.relative_to(run_dir))
        rec["live_stage"] = "thinking"
        rec["live_status_text"] = f"第 {rnd}/{max_r} 轮：已采集最新场景，大模型正在流式深度思考…"
        _save_summary("running", rec)
        emit({"stage": "thinking", "round": rnd, "message": f"第 {rnd}/{max_r} 轮：正在请求多模态模型流式决策…"})
        planning_feedback: list[dict[str, Any]] = []
        decision: dict[str, Any] = {}
        action = "execute_primitive"
        diagnosis = ""
        task_stage = ""
        plan_dict: dict[str, Any] | None = None

        # 同轮最多 2 次纯思考反思重试：若规划被物理安全护栏拦截，立刻把具体 3D 越界原因反馈给模型当场修正，绝不浪费真机轮次！
        stopped_mid_think = False
        round_guidances: list[dict[str, Any]] = []
        for retry_idx in range(3):
            if stop_check and stop_check():
                stopped_mid_think = True
                break
            new_guides = consume_guidance_queue(guidance_file, guidance_cursor)
            if new_guides:
                round_guidances.extend(new_guides)
                prompt_payload["human_guidance_for_next_thought"] = [g["text"] for g in round_guidances]
                rec["human_guidance_received"] = list(round_guidances)
                _save_summary("running", rec)
                emit({
                    "stage": "guidance_consumed",
                    "round": rnd,
                    "consumed_ids": [g["id"] for g in new_guides],
                    "message": f"第 {rnd}/{max_r} 轮已载入 {len(new_guides)} 条现场人工引导：{' ｜ '.join(g['text'] for g in new_guides)}",
                })
            if planning_feedback:
                prompt_payload["planning_retry_feedback"] = planning_feedback
                retry_msg = f"第 {rnd}/{max_r} 轮（同轮反思第 {retry_idx} 次）：正在根据安全护栏反馈修正落点/选臂…"
                rec["live_stage"] = "compile_retry"
                rec["live_status_text"] = retry_msg
                _save_summary("running", rec)
                emit({"stage": "thinking", "round": rnd, "message": retry_msg})
            stream_log.begin_call(rnd, "首次思考" if not retry_idx else f"护栏打回 · 第 {retry_idx} 次修正")
            rec["stream_available"] = True
            rec["system_prompt_info"] = resolve_system_prompt("l1", GENERAL_MULTIMODAL_SYSTEM_PROMPT)[1]
            try:
                decision = llm_call(prompt_payload, imgs_for_llm)
            except UserStoppedError:
                stopped_mid_think = True
                break
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            (rdir / "deepseek_decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")

            action = str(decision.get("action", "execute_primitive")).strip()
            diagnosis = str(decision.get("diagnosis", "")).strip()
            task_stage = str(decision.get("task_stage", "")).strip()
            rec.update({"task_stage": task_stage, "diagnosis": diagnosis, "action": action, "decision": decision})

            if action not in ("execute_primitive", "execute_grasp"):
                break

            patch = decision.get("calibration_patch") or {}
            prim_plan = dict(decision.get("primitive_plan") or decision.get("policy") or {})
            primitive = str(prim_plan.get("primitive", "pick_and_place")).strip().lower()
            arm_req = str(prim_plan.get("arm", arm_preference)).strip().lower()
            if arm_preference in ("left", "right"):
                arm_req = arm_preference

            # 可选：带硬限幅的手部标定自修复（仅在最终通过规划准备执行时落盘，避免无效拒单污染标定）
            pending_patch = None
            delta_local = patch.get("pinch_delta_local_m")
            has_delta = isinstance(delta_local, (list, tuple)) and len(delta_local) == 3 and any(
                abs(float(x)) > 1e-5 for x in delta_local
            )
            if has_delta or patch.get("surface_ray_offset_m") is not None or patch.get("grasp_z_above_table_m") is not None:
                pending_patch = {
                    "pinch_delta_local_m": delta_local if has_delta else None,
                    "surface_ray_offset_m": patch.get("surface_ray_offset_m"),
                    "grasp_z_above_table_m": patch.get("grasp_z_above_table_m"),
                    "reason": str(patch.get("reason", diagnosis)),
                }

            # 1) 解析起止点 3D 坐标：先用 VLM 像素，再用颜色无关 3D 实体质心与容器上沿中心精对齐！
            use_block_hint = bool(prim_plan.get("use_color_block_hint")) or (
                action == "execute_grasp" and "pick_px_1000" not in prim_plan
            )
            refinement_info: dict[str, Any] = {}
            if use_block_hint and aux_scene.block_center_xyz is not None:
                pick_xyz = np.asarray(aux_scene.block_center_xyz, dtype=np.float64)
                place_xyz = np.array([aux_scene.box_ctr_xy[0], aux_scene.box_ctr_xy[1], aux_scene.box_rim_z_m + 0.14], dtype=np.float64)
                used_depth_pick, used_depth_place = True, True
                roi_up = aux_scene.block_roi_upright
                if "lift_above_table_m" not in prim_plan:
                    prim_plan["lift_above_table_m"] = max(0.24, aux_scene.box_rim_z_m - table_z + 0.16)
                    prim_plan["place_above_table_m"] = max(0.18, aux_scene.box_rim_z_m - table_z + 0.14)
            else:
                p_px = prim_plan.get("pick_px_1000")
                d_px = prim_plan.get("place_px_1000")
                if not (isinstance(p_px, (list, tuple)) and len(p_px) == 2 and isinstance(d_px, (list, tuple)) and len(d_px) == 2):
                    planning_feedback.append({"retry": retry_idx, "error": "未提供合法的 pick_px_1000 / place_px_1000 像素坐标"})
                    continue

                ray_off = hand_cal.surface_ray_offset_m if primitive == "pick_and_place" else 0.008
                gz_above = float(prim_plan.get("grasp_z_above_table_m", hand_cal.grasp_z_above_table_m))
                pick_xyz_ref = None
                if primitive == "pick_and_place":
                    pick_xyz_ref, p_meta = refine_pick_object_3d(
                        float(p_px[0]),
                        float(p_px[1]),
                        depth_m,
                        intr=intr,
                        t_c2b=t_c2b,
                        depth_scale=depth_scale,
                        table_z_m=table_z,
                        surface_ray_offset_m=ray_off,
                        target_z_above_table_m=gz_above,
                    )
                    refinement_info["pick_3d_snap"] = p_meta
                if pick_xyz_ref is not None:
                    pick_xyz = pick_xyz_ref
                    used_depth_pick = True
                else:
                    pick_xyz, used_depth_pick = deproject_pixel_to_base(
                        float(p_px[0]),
                        float(p_px[1]),
                        depth_m,
                        intr=intr,
                        t_c2b=t_c2b,
                        depth_scale=depth_scale,
                        table_z_m=table_z,
                        surface_ray_offset_m=ray_off,
                        target_z_above_table_m=gz_above,
                    )

                # 若落点指向纸盒/容器附近，自动用容器四壁上沿 3D 中心防止穿透盒口读到后壁/白板
                place_label = str(prim_plan.get("place_label", ""))
                place_xyz_ref, rim_z_ref, c_meta = None, None, {"refined": False}
                if primitive == "pick_and_place" and any(k in (place_label + task_prompt) for k in ("盒", "箱", "篮", "杯", "box", "bin")):
                    place_xyz_ref, rim_z_ref, c_meta = refine_container_place_3d(
                        float(d_px[0]),
                        float(d_px[1]),
                        raw_rgb,
                        depth_m,
                        intr=intr,
                        t_c2b=t_c2b,
                        depth_scale=depth_scale,
                        table_z_m=table_z,
                    )
                    refinement_info["place_container_snap"] = c_meta
                if place_xyz_ref is not None and rim_z_ref is not None:
                    # 防止盒子偏远导致超臂长：保留在盒口安全可达范围 x <= 0.585 m
                    place_xyz = np.array([min(float(place_xyz_ref[0]), 0.585), float(place_xyz_ref[1]), float(place_xyz_ref[2])], dtype=np.float64)
                    used_depth_place = True
                    prim_plan["lift_above_table_m"] = max(float(prim_plan.get("lift_above_table_m", 0.25)), rim_z_ref - table_z + 0.14)
                    prim_plan["place_above_table_m"] = max(float(prim_plan.get("place_above_table_m", 0.20)), rim_z_ref - table_z + 0.11)
                else:
                    place_xyz, used_depth_place = deproject_pixel_to_base(
                        float(d_px[0]),
                        float(d_px[1]),
                        depth_m,
                        intr=intr,
                        t_c2b=t_c2b,
                        depth_scale=depth_scale,
                        table_z_m=table_z,
                        surface_ray_offset_m=0.0,
                        target_z_above_table_m=float(prim_plan.get("place_above_table_m", 0.045 if primitive == "pinch_and_fold" else 0.16)),
                    )
                roi_up = None

            # 应用 DeepSeek 跨轮演化的显式 XY 修正偏移（限幅 ±5 cm）
            for off_key, vec_ref in (("grasp_xy_offset_m", pick_xyz), ("place_xy_offset_m", place_xyz)):
                raw_off = prim_plan.get(off_key)
                if isinstance(raw_off, (list, tuple)) and len(raw_off) == 2:
                    dx = float(np.clip(float(raw_off[0]), -0.05, 0.05))
                    dy = float(np.clip(float(raw_off[1]), -0.05, 0.05))
                    vec_ref[0] += dx
                    vec_ref[1] += dy

            # 强制同侧选臂兜底：右侧 y < -0.06 绝不用左臂，左侧 y > 0.06 绝不用右臂（除非用户显式锁死单臂）
            if arm_preference == "auto":
                if float(pick_xyz[1]) < -0.06:
                    arm_resolved = "right"
                elif float(pick_xyz[1]) > 0.06:
                    arm_resolved = "left"
                else:
                    arm_resolved = arm_req if arm_req in ("left", "right") else "right"
            else:
                arm_resolved = arm_preference

            preview_path = render_general_task_preview(
                raw_rgb,
                rdir / "scene_preview.jpg",
                intr=intr,
                t_c2b=t_c2b,
                pick_xyz=pick_xyz,
                place_xyz=place_xyz,
                arm=arm_resolved,
                primitive=primitive,
                task_stage=task_stage,
                pick_label=str(prim_plan.get("pick_label", "起点")),
                place_label=str(prim_plan.get("place_label", "落点")),
            )
            rec["preview_image"] = str(preview_path.relative_to(run_dir))
            rec["resolved_3d"] = {
                "primitive": primitive,
                "arm": arm_resolved,
                "pick_xyz": [round(float(v), 4) for v in pick_xyz],
                "place_xyz": [round(float(v), 4) for v in place_xyz],
                "used_depth_pick": used_depth_pick,
                "used_depth_place": used_depth_place,
                **refinement_info,
            }

            emit({"stage": "planning", "round": rnd, "message": f"第 {rnd}/{max_r} 轮：正在做直腕 IK 与物理安全护栏核验（{arm_resolved}臂 / {primitive}）…"})
            ok_plan, cand_plan, reason = plan_guarded_primitive_motion(
                kin,
                primitive=primitive,
                arm=arm_resolved,
                pick_xyz=pick_xyz,
                place_xyz=place_xyz,
                table_z_m=table_z,
                hand_cal=hand_cal,
                policy=prim_plan,
                block_roi_upright=roi_up,
            )
            rec["guard_check"] = {"ok": ok_plan, "reason": reason}
            if ok_plan and cand_plan is not None:
                plan_dict = cand_plan
                if pending_patch is not None:
                    applied = hand_cal.apply_guarded_patch(
                        arm_resolved,
                        pinch_delta_local_m=pending_patch["pinch_delta_local_m"],
                        surface_ray_offset_m=pending_patch["surface_ray_offset_m"],
                        grasp_z_above_table_m=pending_patch["grasp_z_above_table_m"],
                        reason=pending_patch["reason"],
                    )
                    if not dry_run:
                        hand_cal.save(hand_cal_path)
                    rec["applied_calibration_patch"] = applied
                rec.pop("plan_rejected", None)
                break

            rec["plan_rejected"] = reason
            planning_feedback.append({
                "retry": retry_idx,
                "arm_tried": arm_resolved,
                "pick_xyz": [round(float(v), 4) for v in pick_xyz],
                "place_xyz": [round(float(v), 4) for v in place_xyz],
                "guard_rejected_reason": reason,
                "hint": "右臂安全可达域约 x∈[0.36,0.59], y∈[-0.36,0.02]；左臂约 x∈[0.36,0.59], y∈[-0.02,0.36]。若落点 x 偏远请略微减小 x 或增大 v_1000 向近端微调。",
            })

        if stopped_mid_think or (stop_check and stop_check()):
            final_status = "stopped_by_user"
            emit({"stage": "stopped", "round": rnd, "message": "已收到用户停止请求，中止本轮思考与执行（机器人未运动）。"})
            break

        if action == "done":
            final_status = "done_verified_by_model"
            rec["stop_reason"] = str(decision.get("stop_reason", "模型视觉确认任务已完成"))
            rec["preview_image"] = str(grid_img.relative_to(run_dir))
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary(final_status)
            emit({"stage": "done", "round": rnd, "message": f"第 {rnd} 轮 DeepSeek 视觉终验完成：{rec['stop_reason']}"})
            break

        if action == "run_bimanual_calibration":
            if dry_run:
                rec["dry_run_note"] = "当前为仅规划预演（Dry-Run），已记录模型建议重做双臂 6 点标定，未触发真机运动。"
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary(final_status)
                break
            rec["live_stage"] = "calibrating"
            rec["live_status_text"] = f"第 {rnd} 轮：正在执行双臂 6 点直腕手眼精标定…"
            _save_summary("running", rec)
            emit({"stage": "calibrating", "round": rnd, "message": f"第 {rnd} 轮：DeepSeek 触发双臂 6 点直腕手眼精标定…"})
            cal_plan = build_bimanual_calibration_plan(kin)
            proof_path = rdir / "bimanual_cal_proof.jpg"
            try:
                cal_dir = backend.run_bimanual_calibration(cal_plan, rdir / "bimanual_cal")
                new_cal = solve_bimanual_calibration_from_dir(
                    cal_dir, kin, output_json=camera_cal_path, proof_image_path=proof_path
                )
            except CalibrationRejectedError as exc:
                rec["plan_rejected"] = str(exc)
                rec["calibration_rejected"] = exc.report
                if proof_path.is_file():
                    rec["preview_image"] = str(proof_path.relative_to(run_dir))
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary("calibration_rejected")
                emit({"stage": "rejected", "round": rnd, "message": str(exc)})
                final_status = "calibration_rejected"
                break
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            rec["new_camera_calibration"] = {
                "depth_scale": new_cal["depth_scale"],
                "table_z_base_m": new_cal["table_z_base_m"],
                "table_std_mm": new_cal["table_std_mm"],
                "pitch_down_deg": new_cal["pitch_down_deg"],
                "yaw_deg": new_cal["yaw_deg"],
            }
            rec["preview_image"] = str(proof_path.relative_to(run_dir))
            last_images = [("最新双臂6点标定骨架验证图", proof_path)]
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary("running")
            continue

        if action in ("execute_primitive", "execute_grasp"):
            if plan_dict is None:
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary(final_status if dry_run else "running")
                emit({"stage": "rejected", "round": rnd, "message": f"第 {rnd} 轮重试后仍被安全护栏拦截：{rec.get('plan_rejected')}"})
                continue

            (rdir / "plan.json").write_text(json.dumps(plan_dict, ensure_ascii=False, indent=2), encoding="utf-8")
            rec["plan_summary"] = {k: v for k, v in plan_dict.items() if k != "keyframes"}

            if dry_run:
                rec["dry_run_note"] = "仅规划预演（Dry-Run）通过所有物理安全护栏，未向真机发送运动指令。"
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                _save_summary("dry_run_completed")
                emit({"stage": "dry_run_done", "round": rnd, "message": "仅规划预演完成！请检查 3D 预览落点与安全指标。"})
                break

            if head_drift.get("blocked"):
                rec["plan_rejected"] = head_drift["message"]
                _finalize_rec(rec)
                history.append(rec)
                live_state["rec"] = None
                final_status = "head_pose_drift_blocked"
                _save_summary(final_status)
                emit({"stage": "rejected", "round": rnd, "message": head_drift["message"]})
                break

            exec_msg = f"第 {rnd}/{max_r} 轮：正在真机安全执行（{plan_dict['arm']}臂 · {plan_dict['primitive']}）…"
            rec["live_stage"] = "executing"
            rec["live_status_text"] = exec_msg
            _save_summary("running", rec)
            emit({"stage": "executing", "round": rnd, "message": exec_msg})
            try:
                exec_res = backend.execute_grasp_plan(plan_dict, rdir / "exec")
            except Exception as exc:
                _fail_and_save(rec, exc)
                raise
            rec["execution"] = exec_res
            rec["grasp_feedback_diagnosis"] = diagnose_hand_grasp_feedback(exec_res)
            next_imgs: list[tuple[str, Path]] = []
            # 关键：把上一轮画着绿/青十字的落点预览图也发给模型，让模型亲眼看到绿十字偏了多少！
            if (rdir / "scene_preview.jpg").is_file():
                next_imgs.append(("上一轮绿/青十字3D落点预览图", rdir / "scene_preview.jpg"))
            for lbl, key in (
                ("上一轮执行6格汇总图", "summary_grid_path"),
                ("上一轮腕部相机抓取瞬间特写", "wrist_grasp_path"),
                ("上一轮结束后头部实拍图", "final_head_path"),
            ):
                p_str = exec_res.get(key)
                if p_str and Path(p_str).is_file():
                    next_imgs.append((lbl, Path(p_str)))
            last_images = next_imgs
            _finalize_rec(rec)
            history.append(rec)
            live_state["rec"] = None
            _save_summary("running")
            continue

        rec["unknown_action"] = action
        _finalize_rec(rec)
        history.append(rec)
        live_state["rec"] = None
        _save_summary("running")

    return _save_summary(final_status)
