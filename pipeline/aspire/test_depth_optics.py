"""对照相机原始深度几何。只计算合成倾斜平面。"""

from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from pipeline.aspire.real_perception import CameraIntrinsics
from pipeline.aspire.table_height import estimate_live_table_z


def sloping_camera(distortion):
    t_c2b = np.eye(4)
    t_c2b[:3, :3] = np.diag([1, -1, -1]) @ Rotation.from_euler("y", 0.24).as_matrix()
    t_c2b[:3, 3] = [0.34, 0, 0.76]
    k = np.array([[200.0, 0, 100.0], [0, 200.0, 80.0], [0, 0, 1.0]])
    d = np.array([-0.14, 0.03, 0.001, -0.002, 0.0]) if distortion else np.zeros(5)
    depth_info = {
        "K": k.ravel().tolist(),
        "D": d.tolist(),
        "model": "plumb_bob",
        "width": 240,
        "height": 160,
        "frame": "depth_optical",
    }
    v, u = np.indices((160, 240))
    xy = cv2.undistortPoints(np.c_[u.ravel(), v.ravel()].astype(float), k, d).reshape(
        v.shape + (2,)
    )
    rays = np.concatenate([xy, np.ones(v.shape + (1,))], axis=-1)
    table_z_m = 0.16
    depth_m = (table_z_m - t_c2b[2, 3]) / (rays @ t_c2b[2, :3])
    c = SimpleNamespace(
        intr=CameraIntrinsics(fx=200.0, fy=200.0, cx=120.0, cy=80.0, width=240, height=160),
        t_c2b=t_c2b,
        depth_scale=1.0,
        table_z_m=table_z_m,
        depth_m=depth_m,
        depth_info=depth_info,
    )
    return c, rays


def _measure(c, info):
    return estimate_live_table_z(
        c.depth_m,
        intr=c.intr,
        t_c2b=c.t_c2b,
        depth_scale=c.depth_scale,
        calibrated_table_z_m=c.table_z_m,
        depth_info=info,
    )


@pytest.mark.parametrize("distortion", [False, True])
def test_table_uses_depth_optics(distortion):
    c, _ = sloping_camera(distortion)
    old, _ = _measure(c, None)
    measured, quality = _measure(c, c.depth_info)
    assert abs(old - c.table_z_m) > 0.010
    assert quality["live_measured"] and abs(measured - c.table_z_m) < 0.00001


@pytest.mark.parametrize(
    "bad", [{"model": "unknown"}, {"D": [0] * 3}, {"width": 999}, {"K": [0] * 9}]
)
def test_malformed_live_optics_not_replaced_by_old_calibration(bad):
    c, _ = sloping_camera(False)
    c.depth_info.update(bad)
    _, quality = _measure(c, c.depth_info)
    assert not quality["live_measured"] and quality["reason"] == "invalid_depth_optics"
