"""实验 F 的状态维度和放行轮次回归。"""

from unittest import TestCase
from unittest.mock import patch
from pathlib import Path

import numpy as np

from . import analyze_right_drift as drift


class DriftTest(TestCase):
    def test_variants(self):
        cases = list(drift.variants(list(range(26)), np.arange(7) + 50))
        matrix = np.array([c["state26"] for c in cases])
        self.assertEqual(len(np.unique(matrix, axis=0)), 8)
        np.testing.assert_array_equal(
            np.flatnonzero(np.ptp(matrix, axis=0)), [14, 17, 19]
        )
        np.testing.assert_array_equal(matrix[-1, 13:20], [13, 51, 15, 16, 54, 18, 56])

    def test_forwarded_only(self):
        q = np.zeros((3, 7))
        d = np.arange(84).reshape(3, 4, 7) / 100
        rows = [
            dict(decision=decision, cmd_arm=[0] * 7 + d[i, 3].tolist())
            for i, decision in enumerate(["forward", "forward", "fault"])
        ]
        with patch.object(drift, "read", return_value=rows):
            self.assertEqual(drift.forwarded(Path("."), "E", d, q)[0], 2)
            with self.assertRaises(ValueError):
                drift.forwarded(Path("."), "E", np.zeros_like(d), q)

    def test_nearest(self):
        idx, dist = drift.nearest(
            np.array([[1, 1], [4, 4]]), np.array([[3, 3], [1, 1]])
        )
        np.testing.assert_array_equal(idx, [1, 0])
        np.testing.assert_allclose(dist, [0, 1])
