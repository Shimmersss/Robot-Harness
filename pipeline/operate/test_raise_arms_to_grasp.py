"""举臂脚本的离线检查：故障处理、姿态选项与放回规划。不加载 ROS，不连接设备。"""

import json
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline.operate import raise_arms_to_grasp as guide

Q = [0.145, 0, 0, -0.387, 0, 0, 0] + [0.147, 0, 0, -0.386, 0, 0, 0]


def run(monkeypatch, fault="", dry=False):
    now = [123.0]
    history = []
    modes = []
    callbacks = {}
    publishers = []

    def sensors(values):
        callbacks["/sensors_data_raw"](
            NS(joint_data=NS(joint_q=[0] * 12 + values + [0, 0]))
        )

    def errors(values):
        callbacks["/sensor_data_motor/motor_error_code"](NS(data=values))

    def subscribe(topic, _kind, callback, **_):
        callbacks[topic] = callback
        if topic == "/sensors_data_raw":
            sensors(Q if fault != "short" else Q[:-1])
        else:
            errors([math.nan] * 28 if fault == "nan" else [0] * 28)

    def advertise(topic, _kind, **_):
        publishers.append(topic)
        assert topic == "/kuavo_arm_traj"
        return NS(
            publish=lambda msg: history.append(list(map(math.radians, msg.position)))
        )

    def pause():
        now[0] += 1 / guide.RATE_HZ
        q = history[-1].copy()
        if fault == "lag" and modes:
            q[10] += 0.2
        if fault == "fault" and modes:
            errors([4] + [0] * 27)
        if fault != "stale" or not modes:
            errors([0] * 28)
        sensors(q)

    def switch(control_mode):
        modes.append(control_mode)
        return NS(result=not (fault == "restore" and control_mode == 1))

    ros = NS(
        init_node=lambda *_a, **_k: None,
        is_shutdown=lambda: False,
        Subscriber=subscribe,
        Publisher=advertise,
        Time=NS(now=lambda: now[0]),
        Rate=lambda _: NS(sleep=pause),
        wait_for_service=lambda *_a, **_k: None,
        ServiceProxy=lambda *_: switch,
    )
    modules = {
        "rospy": ros,
        "kuavo_msgs.msg": NS(robotHandPosition=NS, sensorsData=NS),
        "kuavo_msgs.srv": NS(changeArmCtrlMode=NS),
        "sensor_msgs.msg": NS(JointState=lambda: NS(header=NS())),
        "std_msgs.msg": NS(Float64MultiArray=NS),
    }
    for key, v in modules.items():
        monkeypatch.setitem(sys.modules, key, v)
    monkeypatch.setattr(
        guide,
        "time",
        NS(monotonic=lambda: now[0], time=lambda: now[0], sleep=lambda _: None),
    )
    args = guide.parse_args(
        ["--arm", "right", "--pose", "high", "--keep-hand", "--hold-seconds", "0"]
    )
    args.dry_run = dry
    code = guide.run_ros_flow(args)
    return code, history, modes, publishers


def test_measurement_round_trip(monkeypatch):
    code, history, modes, _ = run(monkeypatch)
    assert code == 0 and modes == [2, 1]
    assert history[-1] == pytest.approx(Q)
    assert all(row[:7] == pytest.approx(Q[:7]) for row in history)
    assert min(row[10] for row in history) == pytest.approx(-2.4)
    assert max(row[10] for row in history) < -0.38


def test_preview_no_publishers(monkeypatch):
    assert run(monkeypatch, dry=True) == (0, [], [], [])


@pytest.mark.parametrize("fault", ["short", "nan"])
def test_invalid_blocks_before_control(monkeypatch, fault):
    assert run(monkeypatch, fault) == (1, [], [], [])


@pytest.mark.parametrize("fault", ["lag", "fault", "stale"])
def test_first_segment_failure_cannot_reach_lift(monkeypatch, fault, capsys):
    code, history, modes, _ = run(monkeypatch, fault)
    assert code == 1 and modes == [2]
    assert all(row[7] >= Q[7] - 1e-7 for row in history)
    captured = capsys.readouterr()
    assert "[READY]" not in captured.out and "[ABORT]" in captured.err


def test_unconfirmed_restore_cannot_be_success(monkeypatch, capsys):
    code, _, modes, _ = run(monkeypatch, "restore")
    assert code == 1 and modes == [2, 1]
    assert "[DONE]" not in capsys.readouterr().out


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
    def assert_lowers_from_above(self, side, q):
        """放回须先到 reach_high，不得从准备位直接后收或下落。"""
        self.assertFalse(guide.is_low_below_table(q))
        names = [name for name, _ in guide.plan_safe_lower_from_any_waypoints(side, q)]
        self.assertEqual(names[-4:], ["reach_high", "lift_behind", "tuck_back", "rest"])
        self.assertIn(names[:-4], ([], ["clear_above"]))

    def test_return_actions_reject_vla_poses(self):
        for action in ("return-ready", "return-and-lower"):
            for pose in ("vla-ready", "h02"):
                with self.assertRaises(SystemExit):
                    guide.parse_args(["--action", action, "--pose", pose])
            self.assertEqual(guide.parse_args(["--action", action]).pose, "pre-grasp")

    def test_original_poses_unchanged(self):
        mirror = [1, -1, -1, 1, -1, 1, -1]
        for name, q in OLD_LEFT.items():
            self.assertEqual(guide.get_arm_pose("left", name), q)
            self.assertEqual(
                guide.get_arm_pose("right", name), [round(v * s, 4) for v, s in zip(q, mirror)]
            )
        self.assertEqual(
            guide.build_raise_sequence("pre-grasp"),
            ["tuck_back", "lift_behind", "reach_high", "pre_grasp"],
        )
        self.assertEqual(guide.build_raise_sequence("high"), ["tuck_back", "lift_behind", "reach_high"])
        self.assertEqual(guide.parse_args([]).pose, "pre-grasp")

    def test_h02(self):
        self.assertEqual(guide.parse_args(["--pose", "h02"]).pose, "h02")
        self.assertEqual(guide.build_raise_sequence("h02"), guide.build_raise_sequence("high") + ["h02"])
        self.assertEqual(guide.get_arm_pose("left", "h02"), guide.get_arm_pose("left", "vla_ready"))
        right = guide.get_arm_pose("right", "h02")
        self.assertEqual(right, [-0.1292, -0.1603, 0.087, -1.9318, 0.2928, 0., 0.])
        self.assert_lowers_from_above("right", right)
        report = Path("runs/foam-box/H-offline-20261214/poses.json")
        if report.exists():
            self.assertEqual(right, json.loads(report.read_text())["poses"][2]["q"])

    def test_vla_ready_option(self):
        self.assertEqual(guide.parse_args(["--pose", "vla-ready"]).pose, "vla-ready")
        seq = guide.build_raise_sequence("vla-ready")
        self.assertEqual(seq, ["tuck_back", "lift_behind", "reach_high", "vla_ready"])
        # 放回走同一组过渡点的逆序，与离线检查的往返路径一致。
        self.assertEqual(guide.build_lower_sequence(), seq[-2::-1] + ["rest"])
        for side in ("left", "right"):
            q = guide.get_arm_pose(side, "vla_ready")
            self.assertEqual(q[5:], [0.0, 0.0])
            self.assert_lowers_from_above(side, q)
            self.assertFalse(guide.is_near_rest(q))

    def test_matches_offline_result(self):
        if not POSE_JSON.exists():
            self.skipTest("本地没有离线结果文件")
        report = json.loads(POSE_JSON.read_text())
        for side in ("left", "right"):
            self.assertEqual(guide.get_arm_pose(side, "vla_ready"), report[side]["candidate"]["rad"])
            self.assertEqual(guide.get_arm_pose(side, "pre_grasp"), report[side]["old"]["rad"])

    def test_within_deploy_limits(self):
        try:
            from pipeline.deploy.groot.lower_node import LowerCore, M
        except ImportError as exc:
            self.skipTest(f"缺少部署依赖：{exc}")
        prof = M.DeployProfile.load("pipeline/deploy/groot/profiles/foam-box-20261207.json")
        core = LowerCore(prof, 0.3, 0.25, 0.5, 1.5, 0.1)
        for side, sl in (("left", slice(0, 7)), ("right", slice(7, 14))):
            lo, hi = core.lo[sl], core.hi[sl]
            q = guide.get_arm_pose(side, "vla_ready")
            margin = min(min(v - a, b - v) for v, a, b in zip(q, lo, hi))
            self.assertGreaterEqual(margin, 0.10, side)
        # 原右臂准备位第 5 轴越过 V0 上限，这是新增选项的原因。
        self.assertGreater(guide.get_arm_pose("right", "pre_grasp")[4], core.hi[11])

