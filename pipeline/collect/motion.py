"""从 26 维关节状态里看手臂和手有没有动。阈值和导出时裁静止段的一致。"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import deque

ARM_STEP = HAND_STEP = 0.03  # 手臂弧度，手指满量程的 3%
WINDOW_S = 0.6
STILL_GAP_S = 1.0  # 停这么久再动，算新的一次动作
SIDES = {"left": (0, 7), "right": (13, 20)}
# 每只手第 2 个通道是拇指旋转，和开合无关。
FLEX = (0, 2, 3, 4, 5)
CLOSED, OPENED = 0.45, 0.30


def closure(state, side):
    """五指平均开合量，0 张开，1 握紧。"""
    start = SIDES[side][1]
    return sum(state[start + finger] for finger in FLEX) / len(FLEX)


def _changed(before, after):
    return any(abs(b - a) >= ARM_STEP for a, b in zip(before, after))


class Motion:
    """逐个收状态样本，记住最近一次动作从什么时候开始、到什么时候为止。"""

    def __init__(self, keep_s=90.0):
        self.samples = deque()
        self.keep_s = keep_s
        self.first = None
        self.last = None  # 最近一次看到在动
        self.runs = deque(maxlen=200)  # [开始, 结束]，中间停顿不超过 STILL_GAP_S

    def add(self, stamp, state):
        if self.samples and stamp <= self.samples[-1][0]:
            return
        self.first = stamp if self.first is None else self.first
        self.samples.append((stamp, state))
        while self.samples and self.samples[0][0] < stamp - self.keep_s:
            self.samples.popleft()
        reference = None
        for before, old in reversed(self.samples):
            if before < stamp - WINDOW_S:
                break
            reference = before, old
        if reference[0] < stamp and _changed(reference[1], state):
            if self.last is not None and stamp - self.last <= STILL_GAP_S and self.runs:
                self.runs[-1][1] = stamp
            else:
                self.runs.append([reference[0], stamp])
            self.last = stamp

    def still_for(self, now):
        since = self.last if self.last is not None else self.first
        return 0.0 if since is None else max(0.0, now - since)

    def moved_since(self, stamp):
        return self.last is not None and self.last > stamp

    def onset(self, stamp, limit_s=6.0):
        """stamp 那一刻手臂在动的话，往前找到动起来的时刻。已经连续动了很久（比如人在摆臂）就只往前留 2 秒。"""
        for begin, end in reversed(self.runs):
            if begin <= stamp:
                if stamp - end > STILL_GAP_S:
                    return stamp
                return begin if stamp - begin <= limit_s else stamp - 2
        return stamp

    def table(self, begin, end, step=1.0):
        samples = [item for item in self.samples if begin - WINDOW_S <= item[0] <= end]
        return summarize([s[0] for s in samples], [s[1] for s in samples], begin, end, step)


def summarize(times, states, begin, end, step):
    """每隔 step 秒给一行：两臂最大关节速度（弧度/秒）和两手开合量。"""
    rows = []
    for index in range(max(1, round((end - begin) / step))):
        low, high = begin + index * step, begin + (index + 1) * step
        first, last = bisect_left(times, low), bisect_right(times, high) - 1
        if last < first:
            continue
        span = max(times[last] - times[first], 1e-6)
        row = [round(low, 1)]
        for start, stop in SIDES.values():
            speed = max(abs(states[last][j] - states[first][j]) for j in range(start, stop)) / span if last > first else 0
            row.append(round(speed, 2))
        row += [round(closure(states[last], side), 2) for side in SIDES]
        rows.append(row)
    return rows


SUMMARY_COLUMNS = ["时间", "左臂速度", "右臂速度", "左手开合", "右手开合"]


def runs(times, states):
    """整段录制里的动作区间 [(开始, 结束)]。"""
    tracker = Motion(keep_s=WINDOW_S * 2)
    tracker.runs = deque()
    for stamp, state in zip(times, states):
        tracker.add(stamp, state)
    return [tuple(run) for run in tracker.runs]


def hand_events(times, states):
    """每只手的闭合和张开时刻，滞回判断避免抖动。"""
    events = []
    for side in SIDES:
        closed = None
        for stamp, state in zip(times, states):
            value = closure(state, side)
            now = True if value >= CLOSED else False if value <= OPENED else closed
            if closed is not None and now is not None and now != closed:
                events.append({"t": round(stamp, 2), "hand": side, "event": "close" if now else "open"})
            closed = now
    return sorted(events, key=lambda item: item["t"])
