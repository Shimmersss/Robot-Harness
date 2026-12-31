"""近桌手高修正的测试。"""

import unittest

import numpy as np

from pipeline.aspire.near_table_height import HeightModel, errors_mm, report
from pipeline.aspire.paired_v3 import ROBOT_XML


@unittest.skipUnless(ROBOT_XML.exists(), "缺少机器人模型")
class NearTableHeightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.heights = HeightModel()
        cls.stops = cls.heights.source["block_top"]["stops"]

    def test_known_joint_offset_is_recovered(self):
        offset = np.array([0, -0.03, 0, 0.03, 0, 0, 0])
        stops = [{**s, "measured_m": self.heights.height(np.array(s["arm_rad"]) + offset)} for s in self.stops]
        before = errors_mm(self.heights.height, stops)
        after = errors_mm(self.heights.fit(stops, "joints"), stops)
        self.assertGreater(np.abs(before).max(), 5)
        self.assertLess(np.abs(after).max(), 1)

    def test_recorded_conclusions(self):
        rows = report(self.heights)
        rms = [rows[m]["held_out"]["rms_mm"] for m in ("none", "constant", "side", "joints")]
        self.assertEqual(rms, sorted(rms, reverse=True))
        # 空手段没有通过。若数据更新后这条不再成立，要同时改文档里的限制说明。
        self.assertGreater(rows["joints"]["empty_hand"]["rms_mm"], rows["none"]["empty_hand"]["rms_mm"])

    def test_unknown_method_is_rejected(self):
        with self.assertRaises(ValueError):
            self.heights.fit(self.stops, "magic")


if __name__ == "__main__":
    unittest.main()
