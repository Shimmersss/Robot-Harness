"""开环结果的公共计量口径。每条演示分别切窗，末尾不补帧。"""
from __future__ import annotations

import math

from pipeline.convert.export_dataset import LAYOUTS

GROUPS = tuple(LAYOUTS[26])


def finite_error(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return float(value)
    return None


def weighted_errors(rows, key="mae"):
    result = {}
    for g in GROUPS:
        pairs = [(finite_error((r.get(key) or {}).get(g)), r.get("valid_frames", r["frames"])) for r in rows]
        valid = [(v, n) for v, n in pairs if v is not None and n > 0]
        result[g] = sum(v * n for v, n in valid) / sum(n for _, n in valid) if valid else None
    return result


def window_counts(state, record, prediction, horizon):
    import numpy as np

    if not len(record) or horizon < 1 or not (record.shape == prediction.shape == state.shape):
        raise ValueError("状态、预测、记录长度或窗口异常")
    valid = np.isfinite(state).all(axis=1) & np.isfinite(record).all(axis=1) & np.isfinite(prediction).all(axis=1)
    invalid = []
    for start in range(0, len(valid), horizon):
        segment = valid[start:start + horizon]
        if not segment.all():
            invalid.append(start // horizon)
            segment[:] = False
    return valid, {"valid_windows": math.ceil(len(valid) / horizon) - len(invalid),
                   "invalid_windows": len(invalid), "invalid_window_indices": invalid,
                   "valid_frames": int(valid.sum())}


def summary_windows(row, horizon):
    """仅有摘要时核对计数。旧版按整段汇总，出现失效窗时不能凭数量反推位置。"""
    frames = row["frames"]
    if type(frames) is not int or frames <= 0 or horizon <= 0:
        raise ValueError("帧数和执行窗口应为正整数")
    windows = math.ceil(frames / horizon)
    indices = row.get("invalid_window_indices")
    n, good, bad = (row.get(k) for k in ("valid_frames", "valid_windows", "invalid_windows"))
    for count, limit in ((n, frames), (good, windows), (bad, windows)):
        if count is not None and (type(count) is not int or not 0 <= count <= limit):
            raise ValueError("评测计数无效")
    if indices is not None:
        if (not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < windows for i in indices)
                or indices != sorted(set(indices))):
            raise ValueError("无效窗口序号异常")
        expected = frames - sum(min(horizon, frames - i * horizon) for i in indices)
        if n is not None and n != expected:
            raise ValueError("有效帧数与窗口序号不符")
        n = expected
    if n is None:
        count = bad or 0
        if good is not None:
            count = windows - good
        if 0 < count < windows and frames % horizon:
            raise ValueError("含无效窗口的摘要缺少有效帧数和窗口序号")
        n = max(0, frames - count * horizon)
    excluded = math.ceil((frames - n) / horizon)
    # 只有末窗可能短于 horizon。排除的帧数必须与完整窗口或含末窗的组合吻合。
    if ((frames - n) % horizon not in (0, frames % horizon)
            or (good is not None and good != windows - excluded)
            or (bad is not None and bad != excluded)):
        raise ValueError("评测窗口和有效帧计数不符")
    if indices is not None or good is not None or bad is not None or excluded:
        good, bad = windows - excluded, excluded
    return {"valid_frames": n, "valid_windows": good, "invalid_windows": bad,
            "invalid_window_indices": indices if excluded else []}


def frame_mask(frames, horizon, invalid_indices):
    """将摘要中的无效窗口还原成逐帧掩码，末窗不补齐。"""
    import numpy as np

    valid = np.ones(frames, dtype=bool)
    for index in invalid_indices:
        valid[index * horizon:(index + 1) * horizon] = False
    return valid


def group_error(record, prediction):
    import numpy as np

    if prediction is None or not len(record):
        return None
    if record.shape != prediction.shape or record.ndim != 2 or record.shape[1] not in LAYOUTS:
        raise ValueError("轨迹应为同形的 26 或 16 维矩阵")
    errors = np.abs(prediction.astype(np.float64) - record)
    return {g: finite_error(float(errors[:, a:b].mean())) for g, (a, b) in LAYOUTS[record.shape[1]].items()}


def hold_still(state, horizon):
    import numpy as np

    return np.repeat(state[::horizon], horizon, axis=0)[:len(state)]


def phase_boundaries(record, markers):
    """优先使用导出帧号。没有人工标记时只估计手部事件，不推断接触或真实成功。"""
    import numpy as np

    names = {"reach": "伸手", "close": "闭手", "arrive": "到达", "release": "松手"}
    points = [(markers[k], name) for k, name in names.items()
              if type(markers.get(k)) is int and 0 <= markers[k] < len(record)]
    if points:
        if any(j <= i for (i, _), (j, _) in zip(points, points[1:])):
            return [(0, "整段")], "unknown"
        if points[0][0] > 0:
            points.insert(0, (0, "起始"))
        return points, "markers"

    hands = []
    for group in ("left_hand", "right_hand"):
        a, b = LAYOUTS[record.shape[1]][group]
        block = record[:, a:b]
        if b - a == 6:
            block = block[:, [0, 2, 3, 4, 5]]
        hands.append(block.mean(axis=1))
    motion = max(hands, key=np.ptp)
    if np.ptp(motion) < 0.15 or not np.isfinite(motion).all():
        return [(0, "整段")], "unknown"
    high = motion >= motion.min() + 0.6 * np.ptp(motion)
    rises = np.flatnonzero(~high[:-1] & high[1:]) + 1
    falls = np.flatnonzero(high[:-1] & ~high[1:]) + 1
    points = [(0, "已闭手" if high[0] else "闭手前")]
    for i in sorted([*rises, *falls]):
        if high[i]:
            points.append((int(i), "闭手"))
            end = min(len(record), i + 6)
            if end < len(record) and high[i:end + 1].all():
                points.append((int(end), "保持闭手"))
        else:
            points.append((int(i), "松手后"))
    return points, "estimated"


def phase_errors(record, pred, hold, markers, valid=None):
    bounds, source = phase_boundaries(record, markers)
    phases = []
    for j, (i, name) in enumerate(bounds):
        end = bounds[j + 1][0] if j + 1 < len(bounds) else len(record)
        selection = slice(i, end)
        if valid is not None:
            selection = valid.copy()
            selection[:i] = selection[end:] = False
        sub = record[selection]
        phases.append({"name": name, "start": i, "end": end, "valid_frames": len(sub),
                       "mae": group_error(sub, pred[selection]) if pred is not None else None,
                       "baseline": group_error(sub, hold[selection])})
    return phases, source
