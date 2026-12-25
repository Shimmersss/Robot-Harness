"""H 组投影及路径回归，不需要 GPU 或实机。"""

import unittest

import numpy as np

from .search_h import O
from .search_h import ORIGIN, project


class SearchTest(unittest.TestCase):
    def test_camera(self):
        rays = np.array([[0, 0, 1], [0.1, -0.2, 1]])
        xyz = ORIGIN + np.einsum("ij,kj->ik", rays, O.CAMERA)
        np.testing.assert_allclose(project(xyz), [[320, 240], [356.71, 166.57]])

    def test_invalid_reference(self):
        for x in [ORIGIN, ORIGIN - O.CAMERA[:, 2], np.full(3, np.nan)]:
            with self.assertRaises(ValueError):
                project(x[None, :])

    def test_original_wrist(self):
        for side in ("left", "right"):
            q = np.array(O.get_arm_pose(side, "vla_ready"))
            route = O.route(side, q)
            np.testing.assert_allclose(route, route[::-1])
            np.testing.assert_array_equal(route[:, 5:], 0)
