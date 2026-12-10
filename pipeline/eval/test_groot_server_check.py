"""验收帧选取和指标的离线单元测试。不需要推理服务。

    python -m unittest pipeline.eval.test_groot_server_check
"""

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pipeline.eval.groot_server_check import hand_event_frames, window_metrics  # noqa: E402


def demo(n=100, close=(40,), dim=7):
    """手在 close 列出的帧依次闭合、张开，分两帧完成。"""
    a = np.zeros((n, 26))
    for i, f in enumerate(close):
        a[f:, dim] = 0.5
        a[f + 1:, dim] = 1.0 if i % 2 == 0 else 0.0
    return a


class HandEventTest(unittest.TestCase):
    def test_two_frame_change_is_one_event(self):
        self.assertEqual(hand_event_frames(demo()), [28, 36])

    def test_both_hands_and_release(self):
        self.assertEqual(hand_event_frames(demo(close=(40, 70), dim=20)), [28, 36, 58, 66])

    def test_window_must_fit_in_episode(self):
        self.assertEqual(hand_event_frames(demo(n=45)), [28])
        self.assertEqual(hand_event_frames(demo(n=50, close=(2,))), [])

    def test_no_hand_motion(self):
        self.assertEqual(hand_event_frames(np.zeros((50, 26))), [])

    def test_selected_windows_contain_the_event(self):
        a = demo(close=(40, 70))
        for f in hand_event_frames(a):
            w = window_metrics(a[f:f + 16], a[f:f + 16], np.zeros(26))
            self.assertTrue(w["covers_hand_event"], f)


class WindowMetricsTest(unittest.TestCase):
    def test_missed_grasp_is_visible(self):
        rec = demo()[30:46]
        w = window_metrics(np.zeros((16, 26)), rec, np.zeros(26))
        self.assertTrue(w["covers_hand_event"])
        self.assertEqual((w["hand_range_recorded"], w["hand_range_predicted"]), (1.0, 0.0))
        self.assertAlmostEqual(w["hand_mae"], w["hand_mae_hold_still"])

    def test_hold_still_baseline_uses_state(self):
        rec = np.zeros((16, 26))
        rec[:, 0:7] = 0.2
        w = window_metrics(rec, rec, np.zeros(26))
        self.assertEqual(w["arm_mae"], 0.0)
        self.assertAlmostEqual(w["arm_mae_hold_still"], 0.1)   # 14 个关节里 7 个差 0.2


if __name__ == "__main__":
    unittest.main()
