"""ASPIRE 3.0 仿真视觉闭环与自主恢复。默认适配 KuavoBoxEnv 方块入盒。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS, DISTURBANCES, PARAM_BOUNDS, validate_params
from pipeline.aspire.feedback_rgbd_v3 import RGBDFrame, analyze_rgbd, replay_episode
from pipeline.aspire.table_frame import TableFrame

__all__ = ["DEFAULT_PARAMS", "PARAM_BOUNDS", "DISTURBANCES", "FeedbackController",
           "run_episode", "replay_episode", "analyze_rgbd"]


class _MotionError(Exception):
    pass


class _Simulation:
    """仅使用公开观测和运动原语。试验扰动在此施加，决策器不读取扰动标签。"""

    def __init__(self, env, disturbance, table_frame=None):
        self.table_frame = table_frame
        context = env.get_task_context()
        self.camera = context.metadata["camera"]
        self.frame = context.metadata["base_frame"]
        self.quat = context.metadata["default_grasp_quat_wxyz"]
        self.env = env
        self.disturbance = disturbance
        self.actions = []
        self.arm = None

    def observe(self):
        obs = self.env.get_observation(camera_names=(self.camera,))
        camera = obs.cameras[self.camera]
        transform = camera.camera_pose.as_matrix().copy()
        if self.table_frame is not None:
            transform = self.table_frame.table_from_base @ transform
        if self.disturbance == "offset":
            transform[0, 3] -= 0.075  # 首帧有 75 mm 外参平移误差，下一帧恢复标定
            self.disturbance = "none"
        frame = RGBDFrame(camera.rgb, camera.depth_m, camera.intrinsics, transform)
        return frame, obs.robot_state, float(obs.timestamp_s)

    def _check(self, action, outcome, xyz=None):
        self.actions.append({
            "action": action, "arm": self.arm, "ok": bool(outcome.ok),
            "target_xyz": xyz, "steps": int(outcome.steps_executed),
            "error": str(outcome.error) if not outcome.ok else "",
        })
        if not outcome.ok:
            raise _MotionError(f"{action} 未完成，{outcome.error}")

    def move(self, xyz):
        target = list(map(float, xyz))
        # 仿真位移按桌面竖直方向规划。腕姿预设和 IK 接口仍使用基座系。
        base = self.table_frame.to_base(target).tolist() if self.table_frame is not None else target
        pose = {"position": base, "frame": self.frame, "quaternion_wxyz": self.quat}
        self._check("move", self.env.move_to_pose(pose, arm=self.arm), target)

    def home(self):
        self._check("home", self.env.go_home(arm=self.arm))

    def open(self):
        self._check("open", self.env.open_gripper(arm=self.arm))

    def close(self):
        if self.disturbance == "empty_grasp":
            # 模拟第一次闭合命令失效，手指保持张开，仍然按计划抬升。
            self.disturbance = "none"
            self._check("hold_open", self.env.open_gripper(arm=self.arm))
        else:
            self._check("close", self.env.close_gripper(arm=self.arm))

    def after_lift(self):
        if self.disturbance == "drop":
            # 在抬升观测后提前松手，方块通过引擎重力和碰撞自然落下。
            self.disturbance = "none"
            self._check("early_release", self.env.open_gripper(arm=self.arm))


def _visible(frame):
    return (frame["block_pixels"] >= 100 and frame["block_xyz"] is not None
            and frame["box_span_xy"] is not None and min(frame["box_span_xy"]) >= 0.12)


def _on_table(frame):
    # 只有“看见方块在盒外低处”才判定脱手。夹持时手指可挡住大部分方块。
    block, box, rim = frame["block_xyz"], frame["box_xyz"], frame["rim_z"]
    return (block is not None and frame["block_pixels"] >= 60 and box is not None
            and block[2] < rim - 0.03 and np.linalg.norm(np.subtract(block[:2], box[:2])) > 0.115)


class FeedbackController:
    """仿真控制器。其他场景可覆盖 observe，提供场景定位和对应的运动原语。"""
    def __init__(self, sim, params, feedback, folder):
        self.sim = sim
        self.table_frame = getattr(sim, "table_frame", None)
        self.params = params
        self.feedback = feedback
        self.folder = folder
        self.trace = []
        self.events = []
        self.attempt = 0

    def event(self, kind, message, **details):
        self.events.append({
            "type": kind, "attempt": self.attempt, "message": message,
            "stage": self.trace[-1]["stage"] if self.trace else "initial",
            "frame_index": len(self.trace) - 1, **details,
        })

    def observe(self, stage, message, *, target=None):
        rgbd, state, timestamp = self.sim.observe()
        frame = rgbd.analyze()
        if stage in ("initial", "retry") and _visible(frame):
            self.sim.arm = "left" if frame["block_xyz"][1] > frame["box_xyz"][1] else "right"
        arm = self.sim.arm
        tcp = state.end_effector_poses[arm].position.tolist() if arm else None
        if tcp is not None and self.table_frame is not None:
            tcp = self.table_frame.to_table(tcp).tolist()
        if tcp is not None and hasattr(self.sim, "tool_xyz"):
            tcp = self.sim.tool_xyz().tolist()
        files = {"image": "", "depth": ""}
        if self.folder:
            files = rgbd.save(self.folder, len(self.trace))
        frame.update(
            stage=stage, attempt=self.attempt, message=message, arm=arm,
            timestamp_s=timestamp, tcp_xyz=tcp, target_xyz=target, correction_xyz=None,
            action_count=len(self.sim.actions), **files,
        )
        self.trace.append(frame)
        return frame

    def approach(self, frame, side):
        sim, p = self.sim, self.params
        # 桌面系的抓高已按指尖对捏配置。重试复测中心，避免再叠加基座系的抬高补偿。
        dz = p["grasp_dz"]
        if self.attempt > 1:
            if self.table_frame is None:
                dz = min(PARAM_BOUNDS["grasp_dz"][1], dz + 0.005)
            self.event("retry", "按撤离后的新位置重新选臂和规划", grasp_dz=dz)
        offset = np.array([p["grasp_dx"], side * p["grasp_dy"], dz])
        approach = np.array([-p["approach_back"], side * p["approach_side"], p["approach_up"]])
        if getattr(sim, "approach_offset", None) is not None:
            approach = sim.approach_offset  # 手姿自带的进入方向
        target = frame["block_xyz"] + offset
        frame["target_xyz"] = target.tolist()
        sim.open()
        sim.move(target + approach)
        fresh = self.observe("approach", "预抓位复测抓取中心和盒沿", target=target.tolist())
        # 近处手指会挡住方块的一侧，看不全时沿用上一次的中心。
        if not self.feedback or not _visible(fresh) or not getattr(sim, "block_in_view", True):
            return target, frame
        revised = fresh["block_xyz"] + offset
        delta = revised - target
        fresh.update(target_xyz=revised.tolist(), correction_xyz=delta.tolist())
        distance = float(np.linalg.norm(delta))
        if distance > 0.002:
            self.event("correction", f"按新观测修正抓取中心 {distance * 1000:.1f} 毫米",
                       correction_xyz=delta.tolist(), distance_m=distance)
        if distance > 0.015:
            sim.move(revised + approach)
            self.observe("realign", "重新到达预抓位", target=revised.tolist())
        return revised, fresh

    def pick_and_place(self, frame):
        sim, p = self.sim, self.params
        side = 1 if sim.arm == "left" else -1
        target, frame = self.approach(frame, side)
        getattr(sim, "reach", sim.move)(target)
        sim.close()
        self.observe("grasp", "发出闭合指令后复核近场遮挡", target=target.tolist())
        lift = frame["rim_z"] + p["lift_clearance"]
        raised = [float(target[0]), float(target[1]), lift]
        sim.move(raised)
        held = self.observe("lift", "抬升后检查方块是否仍留在桌面", target=raised)
        sim.after_lift()
        reason = ""
        if _on_table(held):
            reason = "empty_grasp"
            self.event(reason, "抬升后仍在桌面看见方块，判为空抓")
            if self.feedback:
                return reason

        # 低桌场景横移后前臂可能挡住原抓点，先在抬升处复看。只用图像判断。
        if self.feedback and self.table_frame is not None:
            before = self.observe("pre_transfer", "横移前复查方块是否掉回桌面", target=raised)
            if _on_table(before):
                self.event("drop", "横移前在盒外低处重新看见方块")
                return "drop"

        # 先在手臂未遮挡盒口时复测，搬运后不以半边可见的盒沿反推中心。
        if self.feedback and held["box_span_xy"] and min(held["box_span_xy"]) >= 0.12:
            frame = held
        x = frame["box_xyz"][0] + p["release_dx"]
        y = frame["box_xyz"][1] + side * p["release_dy"]
        if getattr(sim, "release_offset", None) is not None:
            x, y = x + sim.release_offset[0], y + sim.release_offset[1]
        rim = frame["rim_z"]
        above = [x, y, max(lift, rim + p["lift_clearance"])]
        sim.move(above)
        carry = self.observe("transfer", "抵达盒口上方，复查途中掉落", target=above)
        if not reason and _on_table(carry):
            reason = "drop"
            self.event(reason, "搬运后在盒外低处重新看见方块")
            if self.feedback:
                return reason

        place = [x, y, rim + p["release_clearance"]]
        sim.move(place)
        sim.open()
        self.observe("release", "盒口上方松手，准备撤离", target=place)
        sim.move([x, y, above[2] + 0.04])
        sim.home()
        end = self.observe("finish", "撤离后复查盒外是否仍有方块")
        if not reason and _on_table(end):
            reason = "miss_box"
            self.event(reason, "释放后在盒外发现方块")
        return reason

    def run(self, max_attempts):
        for attempt in range(1, max_attempts + 1):
            self.attempt = attempt
            frame = self.observe("initial" if attempt == 1 else "retry", "从头部 RGB-D 定位泡棉块和盒沿")
            if not _visible(frame):
                self.event("perception", "未能同时定位方块和完整盒沿")
                return "perception"
            reason = self.pick_and_place(frame)
            if not reason or not self.feedback:
                return reason
            if reason in ("empty_grasp", "drop"):
                self.sim.open()
                self.sim.home()
                if attempt == max_attempts:
                    self.observe("retreat", "张手撤离，让出头部相机视野")
            if attempt == max_attempts:
                return reason


def _failure(evaluation, reason):
    if evaluation["success"]:
        return ""
    if reason in ("motion", "perception"):
        return reason
    if not evaluation["box_upright"]:
        return "box_moved"
    if evaluation["self_collision_count"]:
        return "self_collision"
    if not evaluation["correct_arm_used"]:
        return "wrong_arm"
    if reason:
        return reason
    if not evaluation["grasped"]:
        return "empty_grasp"
    if not evaluation["lifted_over_rim"]:
        return "low_lift"
    if evaluation["hand_still_touching_block"]:
        return "unreleased"
    if not evaluation["inside_box"]:
        return "miss_box"
    return "evaluation"


def run_episode(env, params=None, *, seed=None, feedback=True, max_attempts=2,
                disturbance="none", record_dir=None, table_frame: TableFrame | None = None,
                simulation=None) -> dict:
    """调用方准备并关闭仿真环境。可选桌面系只适用于回合中基座固定的模型。

    simulation 可换成自带手姿和桌面系的运动原语，例如 low_table_pinch.PinchSimulation。
    """
    params = validate_params(params)
    if disturbance not in DISTURBANCES:
        raise ValueError(f"未知的仿真扰动 {disturbance}")
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("max_attempts 须为正整数")
    if type(feedback) is not bool:
        raise ValueError("feedback 须为布尔值")
    folder = Path(record_dir) if record_dir is not None else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        if (folder / "episode.json").exists() or any(folder.glob("frame_*")):
            raise FileExistsError("记录目录已包含视觉闭环帧，请为本回合使用独立目录")
    sim = simulation(env, disturbance) if simulation else _Simulation(env, disturbance, table_frame)
    table_frame = sim.table_frame
    controller = FeedbackController(sim, params, feedback, folder)
    try:
        reason = controller.run(max_attempts)
    except _MotionError as exc:
        reason = "motion"
        controller.event(reason, str(exc))
    # 仅在全部决策结束后调用一次物理验收。真值不回流到本回合策略。
    ev = env.evaluate_episode()
    success = bool(ev["success"])
    result = {
        "schema": "aspire.feedback.v3", "seed": seed, "params": params,
        "feedback": feedback, "disturbance": disturbance, "max_attempts": max_attempts,
        "success": success, "fitness_score": ev["fitness_score"], "evaluation": ev,
        "failure_reason": _failure(ev, reason), "arm": sim.arm, "attempts": controller.attempt,
        "recovered": success and controller.attempt > 1, "events": controller.events,
        "trace": controller.trace, "actions": sim.actions,
    }
    if table_frame is not None:
        result["planning_frame"] = {
            "name": "table_level", "height_m": table_frame.height_m,
            "table_from_base": table_frame.table_from_base.tolist(),
        }
    if folder:
        with (folder / "episode.json").open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
    return result
