"""自动采集的源时间换算。只从同一执行器保留的独立钟差估计恢复时间轴。"""

from array import array
from bisect import bisect_right
from statistics import median

# 和 CameraClock.read / CameraSync 一致。只在离线验收执行，不改设备时钟。
MAX_AGE = 5_000_000_000
MAX_DRIFT = 10_000_000
MAX_UNCERTAINTY = 10_000_000
MAX_LATE = 250_000_000
MAX_EARLY = 50_000_000


class SourceClock:
    """图像由上位机盖章，手臂和手指由下位机盖章。录包时间仅判断到达延迟。"""

    def __init__(self, record, begin, end):
        if not isinstance(record, dict) or record.get("source") != "xmlrpc_date":
            raise ValueError("自动采集缺少本次独立测钟记录")
        samples = record.get("samples")
        if not isinstance(samples, list) or not samples:
            raise ValueError("自动采集没有三路同机的跨秒测钟结果")
        fields = ("controller_ns", "monotonic_ns", "offset_ns", "uncertainty_ns")
        self.times = []
        self.offsets = []
        self.errors = []
        self.begin, self.end = begin, end
        prev_tick = None
        for row in samples:
            if not isinstance(row, dict) or any(
                type(row.get(f)) is not int for f in fields
            ):
                raise ValueError("测钟记录须为整数纳秒")
            t, tick, offset, half = (row[k] for k in fields)
            if t <= 0 or tick < 0 or not 0 <= half <= MAX_UNCERTAINTY:
                raise ValueError("本次测钟精度或时间无效")
            if prev_tick is not None:
                elapsed = t - self.times[-1]
                if (
                    elapsed <= 0
                    or tick <= prev_tick
                    or abs(elapsed - (tick - prev_tick)) > MAX_DRIFT
                ):
                    raise ValueError("控制机时间倒退或跳变")
                if abs(offset - self.offsets[-1]) > MAX_DRIFT + half + self.errors[-1]:
                    raise ValueError("相机跨机钟差跳变，无法连续对齐")
                if elapsed > MAX_AGE and self.times[-1] + MAX_AGE < end and t > begin:
                    raise ValueError("动作期间独立测钟中断")
            prev_tick = tick
            self.times.append(t)
            self.offsets.append(offset)
            self.errors.append(half)
        if self.times[0] > begin or end - self.times[-1] > MAX_AGE:
            raise ValueError("测钟记录没有覆盖完整执行")
        self.report = {
            "source": "xmlrpc_date",
            "samples": len(self.times),
            "offset_min_ms": min(self.offsets) / 1e6,
            "offset_max_ms": max(self.offsets) / 1e6,
            "max_uncertainty_ms": max(self.errors) / 1e6,
            "receipt_minus_source_ms": {},
        }

    def _reference(self, receipt):
        """同一时间轴上相邻两次有效测量间线性插值。边界只能用最近的有效实测。"""
        i = max(0, bisect_right(self.times, receipt) - 1)
        if i + 1 < len(self.times):
            span = self.times[i + 1] - self.times[i]
            dt = receipt - self.times[i]
            if 0 < dt < span <= MAX_AGE:
                delta = self.offsets[i + 1] - self.offsets[i]
                return self.offsets[i] + round(delta * dt / span), max(
                    self.errors[i : i + 2]
                )
        return self.offsets[i], self.errors[i]

    def camera_interval(self, raw, receipt):
        """同包原始相机时间换算到控制机后的闭区间，包含测钟半宽。"""
        offset, error = self._reference(receipt)
        center = raw - offset
        return center - error, center + error

    def check_measurement(self, checked, offset, half, age=None):
        """在线取帧用当时已完成的测量，离线插值可能还用了下一条测量。"""
        for i in range(bisect_right(self.times, checked + MAX_DRIFT) - 1, -1, -1):
            elapsed = checked - self.times[i]
            if elapsed > MAX_AGE + MAX_DRIFT:
                break
            if self.offsets[i] != offset or self.errors[i] != half:
                continue
            # CameraClock.read 报告的单调钟年龄四舍五入到 0.1 ms。
            if age is None or (
                0 <= age <= MAX_AGE and abs(elapsed - age) <= MAX_DRIFT + 50_000
            ):
                return
        raise ValueError("相机快照钟差或不确定度与当时的独立测钟不符")

    def stamps(self, topic, headers, received, *, camera):
        if len(headers) != len(received) or not headers:
            raise ValueError(f"{topic} 缺少源时间")
        result = array("q")
        delays = array("q")
        for raw, receipt in zip(headers, received, strict=True):
            shift, error = self._reference(receipt) if camera else (0, 0)
            t = raw - shift
            if raw <= 0 or t <= 0 or (result and t <= result[-1]):
                raise ValueError(f"{topic} 源时间无效、重复或倒退")
            result.append(t)
            # 起停时录制器先于控制端启动、晚于控制端退出。片头片尾不进训练。
            if self.begin - MAX_LATE <= t <= self.end + MAX_LATE:
                delay = receipt - t
                if not -MAX_EARLY + error <= delay <= MAX_LATE - error:
                    raise ValueError(f"{topic} 源时间和录包到达时差异常")
                delays.append(delay)
        if not delays:
            raise ValueError(f"{topic} 没有覆盖本次动作的源时间")
        self.report["receipt_minus_source_ms"][topic] = {
            "p50": median(delays) / 1e6,
            "min": min(delays) / 1e6,
            "max": max(delays) / 1e6,
        }
        return result
