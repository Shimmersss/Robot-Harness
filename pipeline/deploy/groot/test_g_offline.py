"""输入区域切换与配对方向的回归检查。"""

from pathlib import Path
import unittest
import numpy as np
from .run_g_offline import cases, regions


class RegionsTest(unittest.TestCase):
    def setUp(self):
        self.inputs = [np.full((480, 640, 3), v, dtype=np.uint8) for v in (0, 255, 100)]

    def test_partition_and_endpoints(self):
        labels = regions()
        self.assertEqual(set(np.unique(labels)), set(range(5)))
        self.assertEqual(
            [
                labels[y, x]
                for y, x in [(140, 120), (244, 167), (156, 571), (48, 161), (240, 302)]
            ],
            list(range(5)),
        )
        names = []
        for name, tensor in cases("main", self.inputs, Path(".")):
            names.append(name)
            for bit in range(5):
                self.assertTrue(
                    (
                        tensor[labels == bit]
                        == (255 if int(name[1:]) & (1 << bit) else 0)
                    ).all()
                )
        self.assertEqual(len(set(names)), 32)

    def test_subregions(self):
        right = dict(cases("right", self.inputs, Path(".")))
        self.assertEqual(len(right), 16)
        np.testing.assert_array_equal(right["B1"][[130, 270, 420], 580, 0], [255, 0, 0])
        np.testing.assert_array_equal(
            right["C6"][[130, 270, 420], 580, 0], [0, 255, 255]
        )
        detail = dict(cases("detail", self.inputs, Path(".")))
        self.assertEqual(len(detail), 17)
        np.testing.assert_array_equal(
            detail["high_B"] + detail["low_B"], detail["tips_B"]
        )
        self.assertEqual(detail["high_C"][148, 578, 0], 0)
        self.assertEqual(detail["Ehigh_B"][148, 578, 0], 100)
        self.assertEqual(detail["Blow_E"][199, 502, 0], 0)
        self.assertTrue(((detail["soft_B"] > 0) & (detail["soft_B"] < 255)).any())
