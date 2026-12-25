"""只读联调输入与拒绝条件。"""
import unittest
import numpy as np
from . import observe as O
from .observe_arm import arm_positions


class ObserveTests(unittest.TestCase):
    def setUp(self):
        self.profile = O.M.DeployProfile.load(O.PROFILE)
        self.snap = {k: (1., 0, b"data") for k in self.profile.camera_topics.values()}
        self.snap[O.ARM] = (1., 0, arm_positions(range(28)))
        self.snap[O.HAND] = (1., 0, list(range(12)))

    def test_channels(self):
        data, _ = O.observation(self.snap, self.profile, 1.01)
        np.testing.assert_allclose(data["state26"], np.r_[12:19, np.arange(6,12)/100, 19:26, np.arange(6)/100])

    def test_bad_arm(self):
        for q in [range(25), [float("nan")] * 28]:
            with self.assertRaises(ValueError):
                arm_positions(q)

    def test_stale_or_empty(self):
        for now in [0.9, 1.11]:
            with self.assertRaises(ValueError):
                O.observation(self.snap, self.profile, now)
        self.snap[self.profile.topic_for("head_cam_h")] = (1., 0, b"")
        with self.assertRaises(ValueError):
            O.observation(self.snap, self.profile, 1.)

    def test_profile(self):
        info = dict(profile=self.profile.to_json(), denoising_steps=4, model_path="/checkpoint")
        O.validate_service(info, self.profile)
        for key, val in [("denoising_steps", 2), ("model_path", "/other"), ("profile", {})]:
            with self.assertRaises(ValueError):
                O.validate_service(dict(info, **{key: val}), self.profile)

    def test_output_contract(self):
        data, _ = O.observation(self.snap, self.profile, 1.01)
        states = O.M.split_groups(data["state26"])
        for size in (4, 16):
            reply = {k: np.tile(v, (1, size, 1)) for k, v in states.items()}
            if size == 4:
                with self.assertRaises(ValueError):
                    O.prediction_record(reply, data, 1)
            else:
                self.assertEqual(O.prediction_record(reply, data, 1)["first4_max_gap_rad"], 0)
                reply["left_arm"][0, 0, 0] = float("nan")
                with self.assertRaises(ValueError):
                    O.prediction_record(reply, data, 1)
