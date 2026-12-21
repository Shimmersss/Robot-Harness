"""带真实纪元精度的时间对齐与异常拒绝。所有时间为整数纳秒。"""

import pytest

from pipeline.convert.collection_time import SourceClock

EPOCH = 1798000103000000000
S = 10**9
MS = 10**6


def _row(seconds, offset_ms=93):
    return {
        "controller_ns": EPOCH + seconds * S,
        "monotonic_ns": seconds * S,
        "offset_ns": offset_ms * MS,
        "uncertainty_ns": 2 * MS,
    }


def _clock(*refs, end=4):
    return SourceClock(
        {"source": "xmlrpc_date", "samples": list(refs)}, EPOCH + S, EPOCH + end * S
    )


def test_clock_subtracts_only_camera_offset_at_receipt_and_checks_expiry():
    reference = _clock(_row(0, 90), _row(2, 94), _row(4, 96))
    bag = [EPOCH + s * S for s in [1, 2, 3]]
    controller = [b - 31 * MS for b in bag]
    camera = [s + d * MS for s, d in zip(controller, [92, 94, 95])]
    assert list(reference.stamps("head", camera, bag, camera=True)) == controller
    assert list(reference.stamps("hand", controller, bag, camera=False)) == controller
    assert reference.report["receipt_minus_source_ms"]["head"]["p50"] == 31.0
    with pytest.raises(ValueError, match="没有覆盖"):
        _clock(_row(0), end=6)
    with pytest.raises(ValueError, match="中断"):
        _clock(_row(0), _row(7), end=8)
    with pytest.raises(ValueError, match="中断"):
        _clock(_row(0), _row(9), end=7)


@pytest.mark.parametrize(
    "bad",
    [
        dict(_row(2), monotonic_ns=2 * S + 11 * MS),
        dict(_row(2), uncertainty_ns=11 * MS),
        dict(_row(2), offset_ns=125 * MS),
        dict(_row(2), offset_ns=float("nan")),
        _row(0),
    ],
)
def test_rejects_clock_discontinuities(bad):
    with pytest.raises(ValueError):
        _clock(_row(0), bad)


@pytest.mark.parametrize("shift", [-49, 249])
def test_shift_must_fit_even_at_edge_of_uncertainty(shift):
    c = _clock(_row(0))
    stamp = EPOCH + 2 * S
    with pytest.raises(ValueError, match="时差异常"):
        c.stamps("head", [stamp + 93 * MS], [stamp + shift * MS], camera=True)


def test_stale_or_absent_headers_never_replaced_by_rosbag_times():
    c = _clock(_row(0))
    stamp = EPOCH + S
    for values in ([0], [stamp, stamp], [stamp + 10, stamp]):
        with pytest.raises(ValueError, match="无效"):
            c.stamps("state", values, [stamp] * len(values), camera=False)


def test_measured_snapshot_is_not_an_interpolated_or_future_offset():
    clock = _clock(_row(0, 90), _row(2, 94))
    t = EPOCH + S
    clock.check_measurement(t, 90 * MS, 2 * MS, S)
    assert clock.camera_interval(t + 92 * MS, t) == (t - 2 * MS, t + 2 * MS)
    for offset, half, age in [(92, 2, S), (94, 2, S), (90, 1, S), (90, 2, 0)]:
        with pytest.raises(ValueError, match="独立测钟"):
            clock.check_measurement(t, offset * MS, half * MS, age)
    with pytest.raises(ValueError, match="独立测钟"):
        clock.check_measurement(t + 5 * S, 90 * MS, 2 * MS)
