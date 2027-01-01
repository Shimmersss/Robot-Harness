import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pipeline.aspire import bag_quality

GOOD = dict(bump_mm=0.0, slip_mm=0.7, turn_deg=0.2, drop_mm=110.0, wall_mm=-35.0, box_shift_mm=0.0, gap_rad=0.14, jerk=1.9,
            torso_mm=-60.0, dark=97.0, seen_px=900, wrist_px=31000, contrast=100.0)


class GradeTest(unittest.TestCase):
    def test_clean_demonstration_gets_full_marks(self):
        self.assertEqual(bag_quality.grade(GOOD), (100.0, []))

    def test_each_defect_is_caught_in_the_right_direction(self):
        for key, value in dict(bump_mm=9, slip_mm=24, turn_deg=29, drop_mm=130, wall_mm=-4, box_shift_mm=6, gap_rad=0.26,
                               jerk=8, torso_mm=-34, dark=5, seen_px=0, wrist_px=100, contrast=3).items():
            score, bad = bag_quality.grade(GOOD | {key: value})
            self.assertEqual(bad, [key])
            self.assertLess(score, 100)
        self.assertEqual(set(GOOD), set(bag_quality.LIMITS))


class SpreadTest(unittest.TestCase):
    def test_every_region_keeps_one_even_when_it_scores_lower(self):
        points = np.array([[x, 0.0] for x in range(40)], float)
        scores = np.where(points[:, 0] < 20, 99.0, 60.0) + points[:, 0] % 5
        chosen = bag_quality.spread(points, scores, 8)
        self.assertEqual(len(set(chosen)), 8)
        self.assertEqual(sum(points[i, 0] < 20 for i in chosen), 4)
        self.assertTrue(all(points[i, 0] % 5 == 4 for i in chosen))

    def test_too_few_clean_demonstrations_is_an_error(self):
        with self.assertRaises(SystemExit):
            bag_quality.spread(np.zeros((3, 2)), np.zeros(3), 4)


class LoadTest(unittest.TestCase):
    def test_failed_scores_are_done_again(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = [{"group": "normal", "seed": 1, "error": "x"}, {"group": "normal", "seed": 2, **GOOD}]
            (Path(folder) / "quality.jsonl").write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(list(bag_quality.load(Path(folder))), [("normal", 2)])


if __name__ == "__main__":
    unittest.main()
