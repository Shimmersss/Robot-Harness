"""离线桌面系和旧实时桌高判定互不代替。"""

from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from pipeline.aspire.table_frame import TableFrame
from pipeline.aspire.table_height import estimate_live_table_z, TABLE_HEIGHT_SOURCE


def test_local_z_and_vertical_motion():
    odom = np.eye(4)
    odom[:3, :3] = Rotation.from_euler("xyz", [-0.6, 2, 34], degrees=True).as_matrix()
    odom[:3, 3] = [1.2, -3, 0.825]
    frame = TableFrame(odom, 0.76)
    table = np.array([[0.43, 0.28, 0], [0.58, -0.06, 0], [0.43, 0.28, 0.14]])
    base = frame.to_base(table)
    np.testing.assert_allclose(frame.to_table(base), table, atol=1e-12)
    assert np.isclose(frame.level_from_base[1, 0], 0)
    assert np.allclose(frame.level_from_base[:2, 3], 0)
    assert not np.isclose(base[0, 2], base[1, 2])
    np.testing.assert_allclose(
        frame.base_z_at(base[:, 0], base[:, 1], table[:, 2]), base[:, 2]
    )
    np.testing.assert_allclose((odom[:3, :3] @ base.T)[2] + 0.825, table[:, 2] + 0.76)
    assert np.allclose(odom[:2, 3], [1.2, -3])


def test_measured_surface_and_unsupported_depth():
    odom = np.eye(4)
    odom[2, 3] = 0.825
    odom[:3, :3] = Rotation.from_euler("y", 2, degrees=True).as_matrix()
    frame = TableFrame(odom, 0.76)
    pose = np.diag([1.0, -1.0, -1.0, 1.0])
    pose[:3, 3] = [0.51, 0, 0.60]
    cam = np.linalg.inv(frame.table_from_base) @ pose
    info = dict(
        K=[320, 0, 60, 0, 320, 40, 0, 0, 1],
        D=[0] * 5,
        model="plumb_bob",
        width=120,
        height=80,
    )
    depth = np.full((80, 120), 0.596)
    depth[:50] = 0.54
    use = np.indices(depth.shape)[0] >= 50
    result = frame.check_depth(
        depth, base_from_camera=cam, depth_info=info, surface_mask=use
    )
    assert result["measured_height_m"] == pytest.approx(0.764)
    assert result["delta_mm"] == pytest.approx(4)
    assert result["tilt_to_gravity_deg"] == pytest.approx(0, abs=1e-9)
    assert not result["approved_for_execution"]
    for bad in (np.zeros_like(depth), np.full_like(depth, np.nan), np.ones((10, 10))):
        with pytest.raises(ValueError):
            frame.check_depth(bad, base_from_camera=cam, depth_info=info)
    with pytest.raises(ValueError):
        TableFrame(np.zeros((4, 4)), 0.76)
    with pytest.raises(ValueError):
        TableFrame(np.eye(4), np.nan)


@pytest.mark.parametrize(
    "ref,live,reason",
    [
        (0.140, 0.141, None),
        (0.140, 0.180, "drift_exceeds_limit"),
        (-0.044, -0.041, None),
        (0.340, 0.360, "outside_base_height_range"),
    ],
)
def test_existing_realtime_contract_and_remote_source(ref, live, reason):
    intr = SimpleNamespace(fx=300, fy=300, cx=24, cy=24)
    pose = np.diag([1.0, -1.0, -1.0, 1.0])
    pose[:3, 3] = [0.5, 0, live + 0.5]  # 相机随桌面抬升，深度保持在有效范围内
    namespace = {}
    exec(TABLE_HEIGHT_SOURCE, namespace)
    for estimate in [estimate_live_table_z, namespace["estimate_live_table_z"]]:
        value, meta = estimate(
            np.full((48, 48), 0.5),
            intr=intr,
            t_c2b=pose,
            depth_scale=1,
            calibrated_table_z_m=ref,
        )
        assert meta["live_measured"] == (reason is None)
        assert value == pytest.approx(ref if reason else live)
        if reason:
            assert meta["reason"].startswith(reason)
            assert meta["measured_table_z_m"] == pytest.approx(live)
            assert meta["drift_rejected"] == (reason == "drift_exceeds_limit")
