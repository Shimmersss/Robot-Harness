"""强脑手 6↔10 映射与 ASPIRE Kuavo 真机执行桥的离线替身单元测试。"""

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import call, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipeline.aspire.kuavo_real_bridge import (
    KuavoBridgeConfig,
    KuavoLiveSnapshot,
    KuavoRealBridge,
    ROS1KuavoTransport,
    StreamSample,
)
from pipeline.aspire.real_perception import (
    CalibratedColorSegmenter,
    CameraIntrinsics,
    RealScenePerception,
    align_camera_extrinsics_to_table_plane,
    depth_mask_to_base_points,
    kuavo_head_camera_to_base,
)
from pipeline.aspire.qiangnao_mapping import (
    coerce_qiangnao_6,
    normalized_open_to_qiangnao_6,
    physical_to_ros_hands,
    qiangnao_6_to_normalized_open,
    qiangnao_6_to_sim_10,
    ros_to_physical_hands,
    sim_10_to_qiangnao_6,
)


class _MockTransport:
    def __init__(self, snapshots):
        self._snapshots = list(snapshots)
        self._idx = 0
        self.arm_cmds = []
        self.hand_cmds = []

    def read_snapshot(self):
        snap = self._snapshots[min(self._idx, len(self._snapshots) - 1)]
        self._idx += 1
        return snap

    def publish_arm_deg(self, joints_14_deg):
        self.arm_cmds.append(list(joints_14_deg))

    def publish_hand_u8(self, ros_left_6, ros_right_6):
        self.hand_cmds.append((list(ros_left_6), list(ros_right_6)))


def _fresh_snapshot(
    now_s=100.0,
    arm=None,
    hand_ros=None,
    arm_age=0.02,
    hand_age=0.02,
    motor_codes=None,
    rgb_age=0.04,
    depth_age=0.05,
):
    arm_val = list(arm) if arm is not None else [0.0] * 14
    # ROS 原始顺序：前 6 路 [80..]（swapped_hands 时为物理右手），后 6 路 [10..]（物理左手）
    hand_val = list(hand_ros) if hand_ros is not None else [83, 99, 58, 53, 99, 99, 0, 0, 0, 0, 0, 0]
    motors = list(motor_codes) if motor_codes is not None else [0.0] * 28
    return KuavoLiveSnapshot(
        now_s=now_s,
        arm_state=StreamSample(now_s - arm_age, arm_val),
        dexhand_state=StreamSample(now_s - hand_age, hand_val),
        motor_error_code=StreamSample(now_s - 0.01, motors),
        head_rgb=StreamSample(now_s - rgb_age, "rgb"),
        head_depth=StreamSample(now_s - depth_age, "depth"),
    )


class QiangnaoMappingTest(unittest.TestCase):
    def test_roundtrip_6_to_10_to_6_and_presets(self):
        sample_bag_grasp = [83.0, 99.0, 58.0, 53.0, 99.0, 99.0]
        sim_10 = qiangnao_6_to_sim_10(sample_bag_grasp)
        self.assertEqual(len(sim_10), 10)
        recovered = sim_10_to_qiangnao_6(sim_10)
        for a, b in zip(sample_bag_grasp, recovered):
            self.assertAlmostEqual(a, b, places=1)

        opened = normalized_open_to_qiangnao_6(1.0, preset="cube_grasp")
        closed = normalized_open_to_qiangnao_6(0.0, preset="cube_grasp")
        self.assertEqual(opened, [10, 70, 0, 0, 0, 0])
        self.assertEqual(closed, [10, 70, 92, 92, 92, 92])
        self.assertAlmostEqual(qiangnao_6_to_normalized_open(opened), 1.0, places=3)
        self.assertAlmostEqual(qiangnao_6_to_normalized_open(closed), 0.0, places=3)

        tripod_closed = normalized_open_to_qiangnao_6(0.0, preset="bag_tripod")
        self.assertEqual(tripod_closed, [83, 99, 92, 92, 92, 92])
        pinch_closed = normalized_open_to_qiangnao_6(0.0, preset="pinch")
        self.assertEqual(pinch_closed, [78, 95, 76, 15, 15, 15])
        self.assertEqual(normalized_open_to_qiangnao_6(1.0, preset="flat_spread"), [0, 15, 0, 0, 0, 0])

        merged = coerce_qiangnao_6({"thumb": 65, "index": 80}, fallback=[10, 70, 0, 0, 0, 0])
        self.assertEqual(merged, [65.0, 70.0, 80.0, 0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            coerce_qiangnao_6({"unknown_finger": 50})

    def test_physical_and_ros_hand_swap(self):
        phys_l = [0, 0, 0, 0, 0, 0]
        phys_r = [10, 70, 92, 92, 92, 92]
        ros_l, ros_r = physical_to_ros_hands(phys_l, phys_r, hand_profile="swapped_hands")
        self.assertEqual(ros_l, phys_r)
        self.assertEqual(ros_r, phys_l)

        back_l, back_r = ros_to_physical_hands(ros_l + ros_r, hand_profile="swapped_hands")
        self.assertEqual(back_l, [float(x) for x in phys_l])
        self.assertEqual(back_r, [float(x) for x in phys_r])


class KuavoRealBridgeTest(unittest.TestCase):
    def test_default_read_only_interlock_blocks_all_motion(self):
        transport = _MockTransport([_fresh_snapshot()])
        bridge = KuavoRealBridge(
            transport,
            KuavoBridgeConfig(camera_profile="swapped_wrists", hand_profile="swapped_hands"),
        )
        # 只读状态正常返回，且物理右手读到 ROS 前 6 路
        state = bridge.read_physical_state()
        self.assertEqual(state["right_hand_u8"][:4], [83.0, 99.0, 58.0, 53.0])
        self.assertEqual(state["left_hand_u8"], [0.0] * 6)

        # 默认未授权下，所有运动命令均在发送前被拒绝
        r1 = bridge.publish_arm_step([0.0] * 14)
        r2 = bridge.set_gripper_open("right", 0.0)
        self.assertFalse(r1.ok)
        self.assertEqual(r1.code, "safety_interlock")
        self.assertFalse(r2.ok)
        self.assertEqual(r2.code, "safety_interlock")
        self.assertEqual(bridge.command_publish_count, 0)
        self.assertEqual(transport.arm_cmds, [])
        self.assertEqual(transport.hand_cmds, [])

    def test_stale_observation_desync_motor_fault_and_estop_block_motion(self):
        cfg = KuavoBridgeConfig(allow_physical_motion=True, hand_profile="swapped_hands")

        # 1) 关节反馈过期
        b1 = KuavoRealBridge(_MockTransport([_fresh_snapshot(arm_age=0.6)]), cfg)
        res = b1.publish_arm_step([0.0] * 14)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "stale_observation")

        # 2) RGB 与深度时间不同步
        b2 = KuavoRealBridge(_MockTransport([_fresh_snapshot(rgb_age=0.02, depth_age=0.25)]), cfg)
        res = b2.publish_arm_step([0.0] * 14, require_camera=True)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "rgbd_desync")

        # 3) 电机故障码非零
        faults = [0.0] * 28
        faults[11] = 4.0
        b3 = KuavoRealBridge(_MockTransport([_fresh_snapshot(motor_codes=faults)]), cfg)
        res = b3.publish_arm_step([0.0] * 14)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "motor_fault")

        # 4) 急停锁定
        b4 = KuavoRealBridge(_MockTransport([_fresh_snapshot()]), cfg, estop_check=lambda: True)
        res = b4.publish_arm_step([0.0] * 14)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "estop_active")
        self.assertEqual(b4.command_publish_count, 0)

    def test_nonfinite_timestamps_block_arm_and_hand_commands(self):
        config = KuavoBridgeConfig(allow_physical_motion=True)
        snapshot = _fresh_snapshot()
        expected_codes = {
            "now_s": "invalid_clock",
            "arm_state": "stale_observation",
            "dexhand_state": "stale_observation",
            "motor_error_code": "stale_motor_status",
            "head_rgb": "stale_camera",
            "head_depth": "stale_camera",
        }
        for stream, code in expected_codes.items():
            for stamp in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(stream=stream, stamp=stamp):
                    sample = stamp if stream == "now_s" else replace(getattr(snapshot, stream), stamp_s=stamp)
                    transport = _MockTransport([replace(snapshot, **{stream: sample})])
                    bridge = KuavoRealBridge(transport, config)
                    self.assertEqual(bridge.publish_arm_step([0.0] * 14, require_camera=True).code, code)
                    self.assertEqual(bridge.set_physical_hands([0] * 6, [0] * 6, require_camera=True).code, code)
                    self.assertEqual(bridge.command_publish_count, 0)

    def test_nonfinite_arm_feedback_blocks_arm_step(self):
        transport = _MockTransport([_fresh_snapshot(arm=[float("nan")] + [0.0] * 13)])
        bridge = KuavoRealBridge(transport, KuavoBridgeConfig(allow_physical_motion=True))
        self.assertEqual(bridge.publish_arm_step([0.0] * 14).code, "invalid_state")
        self.assertEqual(transport.arm_cmds, [])

    def test_control_frequency_must_be_finite_and_positive(self):
        for hz in (0.0, -1.0, float("nan"), float("inf")):
            with self.subTest(hz=hz), self.assertRaises(ValueError):
                KuavoRealBridge(_MockTransport([]), KuavoBridgeConfig(control_hz=hz))

    def test_trajectory_waits_between_waypoints_and_checks_estop_after_wait(self):
        transport = _MockTransport([_fresh_snapshot()])
        config = KuavoBridgeConfig(allow_physical_motion=True, control_hz=8)
        estopped = False
        published_before_wait = []

        def wait(seconds):
            nonlocal estopped
            published_before_wait.append(len(transport.arm_cmds))
            estopped = len(published_before_wait) == 2

        bridge = KuavoRealBridge(transport, config, estop_check=lambda: estopped)
        with patch("pipeline.aspire.kuavo_real_bridge.time.sleep", side_effect=wait) as sleep:
            result = bridge.execute_arm_trajectory([[0.0] * 14] * 4)

        self.assertEqual(sleep.call_args_list, [call(0.125), call(0.125)])
        self.assertEqual(published_before_wait, [1, 2])
        self.assertEqual(result.code, "estop_active")
        self.assertEqual(result.steps_published, 2)
        self.assertEqual(len(transport.arm_cmds), 2)

    def test_mid_trajectory_staleness_discards_remaining_waypoints(self):
        s0 = _fresh_snapshot(now_s=10.0, arm=[0.0] * 14)
        s1 = _fresh_snapshot(now_s=10.1, arm=[0.02] + [0.0] * 13)
        s2_stale = _fresh_snapshot(now_s=10.8, arm=[0.04] + [0.0] * 13, arm_age=0.55)
        transport = _MockTransport([s0, s1, s2_stale])
        bridge = KuavoRealBridge(transport, KuavoBridgeConfig(allow_physical_motion=True))

        traj = [
            [0.02] + [0.0] * 13,
            [0.04] + [0.0] * 13,
            [0.06] + [0.0] * 13,
            [0.08] + [0.0] * 13,
        ]
        res = bridge.execute_arm_trajectory(traj)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "stale_observation")
        self.assertEqual(res.steps_published, 2)
        self.assertEqual(bridge.command_publish_count, 2)
        self.assertEqual(len(transport.arm_cmds), 2)

    def test_step_limit_joint_limit_and_swapped_hand_routing(self):
        transport = _MockTransport([_fresh_snapshot()])
        bridge = KuavoRealBridge(
            transport,
            KuavoBridgeConfig(allow_physical_motion=True, hand_profile="swapped_hands"),
        )
        # 单步跳变超限被拒绝
        jump = bridge.publish_arm_step([0.20] + [0.0] * 13)
        self.assertFalse(jump.ok)
        self.assertEqual(jump.code, "step_limit_exceeded")

        # 关节越界被拒绝（第 3 号肘关节上限为 0.0）
        oob = bridge.publish_arm_step([0.0, 0.0, 0.0, 0.5] + [0.0] * 10)
        self.assertFalse(oob.ok)
        self.assertEqual(oob.code, "invalid_target")

        # 合法小步长以角度（度）下发
        ok_arm = bridge.publish_arm_step([0.03] + [0.0] * 13)
        self.assertTrue(ok_arm.ok)
        self.assertAlmostEqual(transport.arm_cmds[-1][0], 0.03 * 180.0 / 3.141592653589793, places=3)

        # 关闭物理右手 -> swapped_hands 下路由至 ROS left_hand_position，物理左手保持 0
        ok_hand = bridge.set_gripper_open("right", 0.0, preset="cube_grasp")
        self.assertTrue(ok_hand.ok)
        ros_l, ros_r = transport.hand_cmds[-1]
        self.assertEqual(ros_l, [10, 70, 92, 92, 92, 92])
        self.assertEqual(ros_r, [0, 0, 0, 0, 0, 0])


class _FakeStamp:
    def __init__(self, sec):
        self._sec = sec

    def to_sec(self):
        return self._sec


class _FakeHeader:
    def __init__(self, sec):
        self.stamp = _FakeStamp(sec)


class _FakeJointData:
    def __init__(self, q):
        self.joint_q = q


class _FakeSensorsMsg:
    def __init__(self, sec, arm_14):
        self.header = _FakeHeader(sec)
        self.joint_data = _FakeJointData([0.0] * 12 + list(arm_14) + [0.0] * 2)


class _FakeDexhandMsg:
    def __init__(self, sec, pos_12):
        self.header = _FakeHeader(sec)
        self.position = list(pos_12)


class _FakeMotorErrorMsg:
    def __init__(self, codes):
        self.data = list(codes)


class ROS1TransportAndPerceptionTest(unittest.TestCase):
    def test_ros1_transport_read_only_interlock_and_snapshot_assembly(self):
        now = [200.0]
        transport = ROS1KuavoTransport(clock=lambda: now[0])
        transport.on_sensors_msg(_FakeSensorsMsg(199.98, [0.1] * 7 + [-0.1] * 7))
        transport.on_dexhand_msg(_FakeDexhandMsg(199.97, [80, 90, 60, 60, 90, 90, 0, 0, 0, 0, 0, 0]))
        transport.on_motor_error_msg(_FakeMotorErrorMsg([0.0] * 28))

        bridge = KuavoRealBridge(
            transport,
            KuavoBridgeConfig(allow_physical_motion=False, hand_profile="swapped_hands"),
        )
        state = bridge.read_physical_state()
        self.assertEqual(state["left_arm_rad"], [0.1] * 7)
        self.assertEqual(state["right_arm_rad"], [-0.1] * 7)
        self.assertEqual(state["right_hand_u8"][:3], [80.0, 90.0, 60.0])
        self.assertEqual(state["left_hand_u8"], [0.0] * 6)

        # 传输层默认 read_only=True，即使绕过上层桥也拒绝下发
        with self.assertRaises(PermissionError):
            transport.publish_arm_deg([0.0] * 14)
        with self.assertRaises(PermissionError):
            transport.publish_hand_u8([0] * 6, [0] * 6)

    def test_real_perception_backprojection_and_color_localization(self):
        import numpy as np

        intr = CameraIntrinsics(fx=300.0, fy=300.0, cx=160.0, cy=120.0, width=320, height=240)
        t_c2b = kuavo_head_camera_to_base(head_yaw_rad=0.0, head_pitch_rad=0.0)
        # 确认相机朝前下方看（光轴 +Z 映射到 base_link +X > 0, -Z < 0）
        optical_z_in_base = t_c2b[:3, 2]
        self.assertGreater(optical_z_in_base[0], 0.5)
        self.assertLess(optical_z_in_base[2], -0.3)

        # 构造一张合成深度与 RGB：在相机前方 0.65m 处放一个橙色方块像素块
        rgb = np.full((240, 320, 3), 75, dtype=np.uint8)
        depth = np.full((240, 320), 1.5, dtype=np.float32)
        rgb[105:135, 145:175] = np.array([245, 115, 25], dtype=np.uint8)
        depth[105:135, 145:175] = 0.65

        # 反投影中心像素 (160, 120, z=0.65) 应与 t_c2b @ [0, 0, 0.65, 1] 一致
        expected_center = (t_c2b @ np.array([0.0, 0.0, 0.65, 1.0]))[:3]
        perc = RealScenePerception(CalibratedColorSegmenter())
        det = perc.locate_object(rgb, depth, intr, t_c2b, "orange foam block")
        self.assertEqual(det.frame, "base_link")
        self.assertGreaterEqual(det.point_count, 200)
        for idx in range(3):
            self.assertAlmostEqual(float(det.center[idx]), float(expected_center[idx]), places=2)

        # 毫米级 uint16 深度图通过 depth_scale=0.001 同样应精确反投影
        depth_mm = (depth * 1000.0).astype(np.uint16)
        pts = depth_mask_to_base_points(depth_mm, rgb[..., 0] > 200, intr, t_c2b, depth_scale=0.001)
        self.assertGreaterEqual(pts.shape[0], 500)
        self.assertAlmostEqual(float(np.median(pts[:, 0])), float(expected_center[0]), places=2)

    def test_table_plane_extrinsics_alignment_recovers_large_pitch_offset(self):
        import math
        import numpy as np

        intr = CameraIntrinsics(fx=367.0, fy=367.0, cx=320.0, cy=240.0, width=640, height=480)
        t_true = kuavo_head_camera_to_base(base_tilt_deg=53.0, head_rotation_180=True)
        # 模拟水平桌面 z=0.18m 在真实外参下的毫米级深度图
        ys, xs = np.mgrid[200:340, 200:440]
        dirs_opt = np.stack([(xs - intr.cx) / intr.fx, (ys - intr.cy) / intr.fy, np.ones_like(xs, dtype=np.float64)], axis=-1)
        r_true = t_true[:3, :3]
        dir_z = dirs_opt[..., 0] * r_true[2, 0] + dirs_opt[..., 1] * r_true[2, 1] + dirs_opt[..., 2] * r_true[2, 2]
        t_ray = (0.18 - t_true[2, 3]) / dir_z
        depth_mm = np.zeros((480, 640), dtype=np.uint16)
        depth_mm[200:340, 200:440] = np.round(t_ray * 1000.0).astype(np.uint16)
        mask = depth_mm > 0

        # 构造同原点但偏了 45° 下俯角的“错误线上 TF”
        t_wrong = kuavo_head_camera_to_base(base_tilt_deg=8.0, head_rotation_180=True)
        t_wrong[:3, 3] = t_true[:3, 3]
        t_corr, info = align_camera_extrinsics_to_table_plane(depth_mm, mask, intr, t_wrong, depth_scale=0.001)
        self.assertAlmostEqual(info["correction_angle_deg"], 45.0, delta=0.5)
        self.assertAlmostEqual(info["corrected_pitch_down_deg"], 53.0, delta=0.5)
        self.assertAlmostEqual(info["table_z_base_m"], 0.18, delta=0.01)
        self.assertLess(info["plane_rms_mm"], 2.0)
        self.assertAlmostEqual(float(t_corr[2, 2]), float(t_true[2, 2]), places=2)


if __name__ == "__main__":
    unittest.main()
