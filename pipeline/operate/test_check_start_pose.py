import ast
import contextlib
import copy
import io
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline.operate import check_start_pose as c

TARGET = c.target_deg("h02")
HEAD = [-12.0, 5.0]


def sample():
    joints = [0.0] * 12 + [math.radians(v) for v in [*TARGET, *HEAD]]
    return {"joints": [0.01, joints], "hands": [0.01, [0, 99, 0, 0, 0, 0] * 2], "errors": [0.01, [0.0] * 28]}


def quiet(function, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        return function(*args), out.getvalue()


class CheckStartPoseTest(unittest.TestCase):
    def check(self, *samples, head=HEAD):
        return c.check(list(samples), TARGET, head, 5.0)

    def one(self, change):
        s = sample()
        change(s)
        problems = self.check(sample(), sample(), sample(), s)
        return problems

    def test_good_pose_passes(self):
        self.assertEqual(self.check(*[sample()] * 4), [])

    def test_arm_error_is_named_on_physical_side(self):
        bad = sample()
        bad["joints"][1][12 + 7 + 3] += math.radians(12)
        problems = self.check(*[bad] * 4)
        self.assertEqual(len(problems), 1)
        self.assertIn("右臂4", problems[0])
        self.assertIn("+12.0", problems[0])
        bad = sample()
        bad["joints"][1][12] -= math.radians(4.9)
        self.assertEqual(self.check(*[bad] * 4), [])

    def test_hand_channels_are_swapped(self):
        problems = self.one(lambda s: s["hands"][1].__setitem__(2, 60))
        self.assertEqual(problems, ["右手没有张开到位：食指"])
        problems = self.one(lambda s: s["hands"][1].__setitem__(7, 0))
        self.assertEqual(problems, ["左手没有张开到位：拇指对掌"])

    def test_missing_stale_or_faulty_feedback_never_passes(self):
        for key in ("joints", "hands", "errors"):
            with self.subTest(key):
                self.assertTrue(self.one(lambda s: s.pop(key)))
                self.assertTrue(self.one(lambda s: s[key].__setitem__(0, 2.0)))
                self.assertTrue(self.one(lambda s: s[key].__setitem__(1, [])))
                self.assertTrue(self.one(lambda s: s[key][1].__setitem__(20 if key != "hands" else 3, math.nan)))
        self.assertIn("21", self.one(lambda s: s["errors"][1].__setitem__(20, 5.0))[0])

    def test_moving_or_head_shift_fails(self):
        def turn(s):
            s["joints"][1][12] += math.radians(2)
        self.assertEqual(self.one(turn), ["手臂或头部还在动"])
        self.assertTrue(self.check(sample()))
        self.assertTrue(self.check(*[sample()] * 4, head=None))
        self.assertTrue(self.check(*[sample()] * 4, head=[-12.0, 3.0]))

    def test_watch_and_save_head(self):
        self.assertEqual(quiet(c.watch, iter([sample()] * 4), TARGET, HEAD, 5.0, False)[0], 0)
        bad = copy.deepcopy(sample())
        bad["joints"][1][12] += 1
        self.assertEqual(quiet(c.watch, iter([bad] * 9), TARGET, HEAD, 5.0, False)[0], 1)
        self.assertEqual(quiet(c.watch, iter([bad] * 9), TARGET, HEAD, 5.0, True)[0], 1)
        self.assertEqual(quiet(c.watch, iter([]), TARGET, HEAD, 5.0, False)[0], 1)
        with TemporaryDirectory() as tmp, patch.object(c, "HEAD_FILE", Path(tmp) / "a/head.json"):
            self.assertEqual(quiet(c.save_head, iter([sample()] * 4))[0], 0)
            self.assertIn("-12.0", c.HEAD_FILE.read_text())
            self.assertEqual(quiet(c.save_head, iter([{}] * 4))[0], 1)

    def test_remote_part_only_subscribes(self):
        tree = ast.parse(c.REMOTE)
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "rospy"}
        self.assertEqual(used, {"init_node", "Subscriber", "is_shutdown"})


if __name__ == "__main__":
    unittest.main()
