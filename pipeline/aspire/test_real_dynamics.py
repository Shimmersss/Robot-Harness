"""真机实测动态：死区、延迟、手指对应，以及默认关闭时环境不变。"""
import copy
import json
import sys
import unittest
from pathlib import Path

import mujoco
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / ".venv/aspire-upstream/src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
from pipeline.aspire import kuavo_box_env as kb  # noqa: E402

ROBOT_XML = ROOT / ".venv/kuavo-assets/xml/biped_s45.xml"
HAND_XML = ROOT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"


@unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺本机机器人模型")
class RealDynamicsTest(unittest.TestCase):
    def make(self, on):
        return kb.KuavoBoxEnv(ROBOT_XML, HAND_XML, kb.SCENES["development"][1], real_dynamics=on)

    def test_default_env_keeps_plain_servo(self):
        env = self.make(False)
        other = copy.copy(env.data)
        env._mj_step()
        mujoco.mj_step(env.model, other)
        np.testing.assert_array_equal(env.data.qpos, other.qpos)
        self.assertIsNone(env.real_left)

    def test_finger_map_round_trip(self):
        r = self.make(True).real_left
        for cmd in ([5, 100, 15, 15, 15, 15], [14, 100, 58, 58, 58, 58], [0, 0, 0, 0, 0, 0]):
            np.testing.assert_allclose(r.finger_reading(r.finger_targets(cmd)), cmd, atol=0.02)

    def test_small_command_stays_inside_friction_band_and_large_one_lags(self):
        env = self.make(True)
        q, c, r = env.arm_qpos["left"], env.arm_ctrl["left"], env.real_left
        for _ in range(2500):
            env._mj_step()
        y0, base = r.y.copy(), env.data.ctrl[c].copy()
        env.data.ctrl[c[2]] = y0[2] + r.bias[2]
        for _ in range(500):
            env._mj_step()
        self.assertAlmostEqual(r.y[2], y0[2], places=9)
        env.data.ctrl[c[2]] = y0[2] + r.bias[2] + 0.2
        want = env.data.ctrl.copy()
        for _ in range(250):
            env._mj_step()
        moved = env.data.qpos[q[2]] - y0[2]
        self.assertTrue(0.02 < moved < 0.12, moved)
        np.testing.assert_array_equal(env.data.ctrl, want)
        for _ in range(4000):
            env._mj_step()
        self.assertAlmostEqual(r.y[2] - y0[2], 0.2 - r.band[2], delta=0.002)
        self.assertEqual(len(base), 7)

    def test_params_are_complete(self):
        p = json.loads((Path(__file__).with_name("real_dynamics_left.json")).read_text(encoding="utf-8"))
        self.assertTrue(all(len(v) == 7 for v in p["arm"].values()))
        self.assertTrue(np.all(np.diff(np.add(p["hand"]["finger_mcp_rad"], p["hand"]["finger_pip_rad"])) > 0))


if __name__ == "__main__":
    unittest.main()
