"""举臂脚本的离线检查：新增 vla-ready 选项，原姿态保持不变。不连接 ROS。"""

import json
import unittest
from pathlib import Path

from pipeline.operate import raise_arms_to_grasp as r

POSE_JSON = Path(
    "runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/"
    "B-1797245276623/pose-offline.json"
)

# 修改前的左臂关键帧，右臂由镜像得到。
OLD_LEFT = {
    "rest": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "tuck_back": [1.0, 0.12, 0.0, -2.4, 0.0, 0.0, 0.0],
    "lift_behind": [-0.7, 0.2, 0.0, -2.4, 0.0, 0.0, 0.0],
    "reach_high": [-0.65, 0.15, -0.1, -1.7, 0.0, 0.0, 0.0],
    "pre_grasp": [-0.2644, 0.24, -0.1993, -1.6531, -0.5074, 0.0, 0.0],
}


class RaiseArmsTest(unittest.TestCase):
    def test_original_poses_unchanged(self):
        mirror = [1, -1, -1, 1, -1, 1, -1]
        for name, q in OLD_LEFT.items():
            self.assertEqual(r.get_arm_pose("left", name), q)
            self.assertEqual(
                r.get_arm_pose("right", name), [round(v * s, 4) for v, s in zip(q, mirror)]
            )
        self.assertEqual(
            r.build_raise_sequence("pre-grasp"),
            ["tuck_back", "lift_behind", "reach_high", "pre_grasp"],
        )
        self.assertEqual(r.build_raise_sequence("high"), ["tuck_back", "lift_behind", "reach_high"])
        self.assertEqual(r.parse_args([]).pose, "pre-grasp")

    def test_h02(self):
        self.assertEqual(r.parse_args(["--pose", "h02"]).pose, "h02")
        self.assertEqual(r.build_raise_sequence("h02"), r.build_raise_sequence("high") + ["h02"])
        self.assertEqual(r.get_arm_pose("left", "h02"), r.get_arm_pose("left", "vla_ready"))
        right = r.get_arm_pose("right", "h02")
        self.assertEqual(right, [-0.1292, -0.1603, 0.087, -1.9318, 0.2928, 0., 0.])
        self.assertTrue(r.is_safe_to_lower_directly(right))
        report = Path("runs/foam-box/H-offline-20261214/poses.json")
        if report.exists():
            self.assertEqual(right, json.loads(report.read_text())["poses"][2]["q"])

    def test_vla_ready_option(self):
        self.assertEqual(r.parse_args(["--pose", "vla-ready"]).pose, "vla-ready")
        seq = r.build_raise_sequence("vla-ready")
        self.assertEqual(seq, ["tuck_back", "lift_behind", "reach_high", "vla_ready"])
        # 放回走同一组过渡点的逆序，与离线检查的往返路径一致。
        self.assertEqual(r.build_lower_sequence(), seq[-2::-1] + ["rest"])
        for side in ("left", "right"):
            q = r.get_arm_pose(side, "vla_ready")
            self.assertEqual(q[5:], [0.0, 0.0])
            self.assertTrue(r.is_safe_to_lower_directly(q))
            self.assertFalse(r.is_near_rest(q))

    def test_matches_offline_result(self):
        if not POSE_JSON.exists():
            self.skipTest("本地没有离线结果文件")
        report = json.loads(POSE_JSON.read_text())
        for side in ("left", "right"):
            self.assertEqual(r.get_arm_pose(side, "vla_ready"), report[side]["candidate"]["rad"])
            self.assertEqual(r.get_arm_pose(side, "pre_grasp"), report[side]["old"]["rad"])

    def test_within_deploy_limits(self):
        try:
            from pipeline.deploy.groot.lower_node import LowerCore, M
        except ImportError as exc:
            self.skipTest(f"缺少部署依赖：{exc}")
        prof = M.DeployProfile.load("pipeline/deploy/groot/profiles/foam-box-20261207.json")
        core = LowerCore(prof, 0.3, 0.25, 0.5, 1.5, 0.1)
        for side, sl in (("left", slice(0, 7)), ("right", slice(7, 14))):
            lo, hi = core.lo[sl], core.hi[sl]
            q = r.get_arm_pose(side, "vla_ready")
            margin = min(min(v - a, b - v) for v, a, b in zip(q, lo, hi))
            self.assertGreaterEqual(margin, 0.10, side)
        # 原右臂准备位第 5 轴越过 V0 上限，这是新增选项的原因。
        self.assertGreater(r.get_arm_pose("right", "pre_grasp")[4], core.hi[11])


if __name__ == "__main__":
    unittest.main()
