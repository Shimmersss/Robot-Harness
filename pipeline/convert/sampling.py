"""用录制索引做只读复核。给导出和预检共用，所有帧号均从零开始。"""

from bisect import bisect_left
from dataclasses import dataclass
import io
import json
from math import degrees

from pipeline.convert.bag_episode import CAMERA_KEYS, FPS, JOINT_NAMES, SIGNAL_TOLERANCE_NS

STAGES = ("reach", "close", "arrive", "release")


class SamplingError(ValueError):
    pass


@dataclass
class SamplingPlan:
    rows: list
    state: object
    action: object
    indices: list
    report: dict

    def require_complete(self):
        if not self.report["ready"]:
            raise SamplingError(self.report["reason"])

    @property
    def trimmed(self):
        return self.indices[0], len(self.rows) - 1 - self.indices[-1]


def sample(db, start=None, end=None):
    """自动裁首尾静止段或取人工选择的闭区间。缺帧定位在最近可回看的对齐帧。"""
    import numpy as np

    rows = db.execute(
        "SELECT id, stamp_ns, head, left_wrist, right_wrist, state, action FROM frames ORDER BY id"
    ).fetchall()
    if not rows:
        raise SamplingError("没有可导出的对齐帧")
    stamps = [row[1] for row in rows]
    if any(row[0] != i or (i and stamps[i - 1] > stamps[i]) for i, row in enumerate(rows)):
        raise SamplingError("对齐帧编号不连续或时间倒退")
    state = np.array([json.loads(row[5]) for row in rows], dtype=np.float32)
    action = np.array([json.loads(row[6]) for row in rows], dtype=np.float32)
    for values in (state, action):
        if values.shape != (len(rows), len(JOINT_NAMES)) or not np.isfinite(values).all():
            raise SamplingError("对齐帧状态或动作须为 26 维有限值")

    auto = start is None and end is None
    reason = ""
    if auto:
        # 沿用原导出规则。4 帧内至少一个关节变化 0.03 rad 或手部变化 3%。
        window = round(FPS / 4)
        active = np.flatnonzero((np.abs(state[window:] - state[:-window]) >= np.float64(.03)).any(axis=1))
        if not active.size:
            reason = "有效录制太短" if len(rows) <= window else "未检测到足够的关节或手部动作"
            start, end = 0, len(rows) - 1
        else:
            start, end = int(active[0]), int(active[-1]) + window
    elif type(start) is not int or type(end) is not int or not 0 <= start < end < len(rows):
        raise SamplingError(f"片段须含起止帧，范围 0 到 {len(rows) - 1}，起点须早于终点")

    count = round((stamps[end] - stamps[start]) / 1e9 * FPS) + 1
    if count < 2:
        reason = reason or "片段时长不足两帧"
    # 无法填补的超长时戳跳变不应分配海量目标帧。
    if count > 16 * len(rows) + FPS:
        reason = "时间戳存在大段中断，无法按 15 Hz 取样"
    events, indices = [], []
    gaps = repeats = 0
    for i in range(0 if reason else count):
        target = stamps[start] + round(i * 1e9 / FPS)
        right = bisect_left(stamps, target, start, end + 1)
        choices = range(max(start, right - 1), min(end + 1, right + 1))
        selected = min(choices, key=lambda idx: abs(stamps[idx] - target))
        missing = abs(stamps[selected] - target) > SIGNAL_TOLERANCE_NS
        repeated = bool(indices and indices[-1] == selected)
        if missing or repeated:
            gaps += int(missing)
            repeats += int(repeated and not missing)
            events.append({
                "kind": "gap" if missing else "repeat", "frame": selected, "output_frame": i,
                "time_s": target / 1e9, "distance_ms": round(abs(stamps[selected] - target) / 1e6, 3),
            })
        indices.append(None if missing else selected)
    if gaps:
        first = next(event for event in events if event["kind"] == "gap")
        reason = f"录制第 {first['time_s']:.2f} 秒附近缺少对齐帧，共 {gaps} 个取样缺口"
    report = {
        "ready": not reason, "reason": reason, "fps": FPS, "auto_trim": auto,
        "start": start, "end": end, "frames": len(indices), "missing": gaps,
        "reused": repeats, "events": events,
    }
    return SamplingPlan(rows, state, action, indices, report)


def diagnose(plan, info):
    """候选仅基于关节和手指。不能证明抓到物体、到达盒口或成功投放。"""
    import numpy as np
    from pipeline.operate.raise_arms_to_grasp import get_arm_pose

    # 取五指开合均值，去掉独立控制的拇指对掌通道。
    grip = {
        side: plan.action[:, [offset + i for i in (0, 2, 3, 4, 5)]].mean(axis=1)
        for side, offset in (("left", 7), ("right", 20))
    }
    requested = info.get("annotations", {}).get("arm")
    dynamic = max(grip, key=lambda k: float(np.ptp(grip[k])))
    other = "right" if dynamic == "left" else "left"
    signal_arm = dynamic if np.ptp(grip[dynamic]) >= .12 and np.ptp(grip[dynamic]) > np.ptp(grip[other]) else None
    side = requested if requested in grip else dynamic
    signal = grip[side]
    arm = plan.state[:, :7] if side == "left" else plan.state[:, 13:20]
    span = float(np.ptp(signal))
    markers = {}
    if span >= .12:
        threshold = float(signal.min()) + span * .5
        # 连续两帧过阈值，选第一轮完整闭合的候选。不能把开录时已闭合当作抓握。
        closed = signal >= threshold
        close = next((i for i in range(1, len(closed) - 1)
                      if not closed[i - 1] and closed[i] and closed[i + 1]), None)
        if close is not None:
            markers["close"] = close
            release = next((i for i in range(close + 1, len(closed) - 1)
                            if not closed[i] and not closed[i + 1]), None)
            if release is not None:
                markers["release"] = release
                # 到盒口的候选为搬运后臂角首次接近释放位置的时刻。
                distance = np.max(np.abs(arm[close:release] - arm[release]), axis=1)
                if distance.max() >= .06:
                    outside = np.flatnonzero(distance > .03)
                    arrive = close + int(outside[-1]) + 1
                    if arrive < release:
                        markers["arrive"] = arrive
    reach = np.flatnonzero(np.abs(arm - arm[0]).max(axis=1) >= .03)
    if reach.size and int(reach[0]) < markers.get("close", len(arm)):
        markers["reach"] = int(reach[0])

    references = {}
    for pose in ("h02", "vla_ready"):
        ref = get_arm_pose("left", pose) + get_arm_pose("right", pose)
        diff = [round(degrees(float(v) - target), 2)
                for v, target in zip([*plan.state[0, :7], *plan.state[0, 13:20]], ref)]
        references[pose] = {"error_deg": diff, "max_abs_deg": max(map(abs, diff))}
    return {
        "sampling": plan.report, "candidate_arm": side if requested in grip else signal_arm, "signal_arm": signal_arm,
        "candidates": markers, "start_pose": references, "action_sources": info.get("action_sources", {}),
    }


def keyframe_rgb(db, plan, info, candidates):
    """只汇报关键帧图像的可读性、亮度和相邻关键帧变化，不返回像素或判断抓取成败。"""
    import numpy as np
    from PIL import Image

    manual = info.get("annotations", {}).get("markers", {})
    marks = {**candidates, **manual}
    previous, rows = {}, []
    for stage, frame in sorted(marks.items(), key=lambda pair: pair[1]):
        channels = {}
        rows.append(dict(stage=stage, frame=frame, manual=stage in manual, cameras=channels))
        for camera, index in zip(CAMERA_KEYS, plan.rows[frame][2:5], strict=True):
            result = db.execute("SELECT payload FROM images WHERE camera=? AND id=?", (camera, index)).fetchone()
            if not result:
                channels[camera] = {"issues": ["缺少图像"]}
                continue
            try:
                with Image.open(io.BytesIO(result[0])) as image:
                    image.draft("RGB", (96, 72))
                    thumb = image.convert("RGB").resize((64, 48), Image.Resampling.BOX)
                    luma = np.asarray(thumb.convert("L"))
                    rgb = np.asarray(thumb, dtype=np.float32)
            except (OSError, ValueError, Image.DecompressionBombError):
                channels[camera] = {"issues": ["解码失败"]}
                continue
            issues = []
            mean = float(luma.mean())
            if mean <= 12:
                issues.append("偏暗")
            elif mean >= 243:
                issues.append("偏亮")
            if luma.std() < 4:
                issues.append("亮度变化小")
            delta = None
            if camera in previous:
                old_index, old_image = previous[camera]
                delta = round(float(np.abs(rgb - old_image).mean()), 2)
                if index == old_index:
                    issues.append("复用上次图像")
                elif delta == 0:
                    issues.append("缩略图未变")
            previous[camera] = (index, rgb)
            channels[camera] = {"mean_luma": round(mean, 1), "rgb_change": delta, "issues": issues}
    return rows
