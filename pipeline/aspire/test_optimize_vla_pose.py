"""实验 B 的离线几何与路径回归检查。"""

import unittest

import numpy as np

from pipeline.aspire.optimize_vla_pose import clipped_height, route
from pipeline.operate.raise_arms_to_grasp import get_arm_pose


class PoseTest(unittest.TestCase):
    def test_table_edge_intersection(self):
        v = np.array([[0, 0, 0], [2, 0, 2], [0, 0, 3]], dtype=float)
        self.assertAlmostEqual(clipped_height(v, 1), 1)
        self.assertEqual(clipped_height(v, 3), np.inf)
        self.assertEqual(clipped_height(v, 0), 0)

    def test_round_trip(self):
        for side in ("left", "right"):
            q = np.array(get_arm_pose(side, "pre_grasp"))
            path = route(side, q)
            self.assertEqual(path.shape, (801, 7))
            np.testing.assert_array_equal(path, path[::-1])
            np.testing.assert_array_equal(path[400], q)
            for i, k in enumerate(("rest", "tuck_back", "lift_behind", "reach_high")):
                np.testing.assert_array_equal(path[i * 100], get_arm_pose(side, k))
