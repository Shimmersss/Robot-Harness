"""部署映射、上位机逻辑和下位机安全闸门的离线单元测试。不需要 ROS、推理服务或机器人。

    python -m unittest pipeline.deploy.groot.test_deploy
"""

from concurrent.futures import Future
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipeline.deploy.groot import mapping as M  # noqa: E402
from pipeline.deploy.groot.lower_node import H12Lock, LowerCore  # noqa: E402
from pipeline.deploy.groot import lower_node  # noqa: E402
from pipeline.deploy.groot.client import PolicyError  # noqa: E402
from pipeline.deploy.groot.upper_node import AsyncPlanner, UpperCore  # noqa: E402

PROFILE_PATH = Path(__file__).resolve().parent / "profiles" / "foam-box-20261207.json"


def profile():
    return M.DeployProfile.load(PROFILE_PATH)


class MappingTest(unittest.TestCase):
    def test_profile_matches_training_export(self):
        p = profile()
        self.assertEqual(p.task, "put the foam block in the box")
        self.assertEqual(p.topic_for("wrist_cam_l"), "/right_wrist_camera/color/image_raw/compressed")
        self.assertEqual(p.topic_for("wrist_cam_r"), "/left_wrist_camera/color/image_raw/compressed")
        self.assertEqual(p.head_rotation, 180)
        self.assertEqual(p.hand_feedback["physical_left"], (6, 12))
        self.assertEqual(p.hand_command_field["physical_left"], "right_hand_position")

    def test_profile_rejects_duplicate_hand_mapping(self):
        with self.assertRaises(M.MappingError):
            M.DeployProfile("t", profile().camera_topics, 180,
                            {"physical_left": (0, 6), "physical_right": (0, 6)},
                            {"physical_left": "left_hand_position", "physical_right": "right_hand_position"})

    def test_state_vector_uses_physical_hands(self):
        q = np.arange(28, dtype=float) / 100
        hand = np.array([10] * 6 + [90] * 6, dtype=float)
        s = M.state_vector(q, hand, profile())
        np.testing.assert_allclose(s[0:7], q[12:19], rtol=1e-6)
        np.testing.assert_allclose(s[7:13], 0.9)    # 物理左手 = 反馈第 6–12 路
        np.testing.assert_allclose(s[13:20], q[19:26], rtol=1e-6)
        np.testing.assert_allclose(s[20:26], 0.1)
        np.testing.assert_allclose(M.state_vector_from_arm14(q[12:26], hand, profile()), s)

    def test_state_vector_rejects_bad_hand_range(self):
        with self.assertRaises(M.MappingError):
            M.state_vector(np.zeros(28), [150] * 12, profile())

    def test_robot_command_keeps_absolute_arm_and_swaps_hand_fields(self):
        a = np.zeros(26, dtype=np.float32)
        a[0:7] = 0.3
        a[13:20] = -0.4
        a[7:13] = 1.0   # 物理左手闭合
        arm, fields = M.robot_command(a, profile())
        np.testing.assert_allclose(arm[:7], 0.3, rtol=1e-6)   # 不加当前角
        np.testing.assert_allclose(arm[7:], -0.4, rtol=1e-6)
        self.assertEqual(fields["right_hand_position"], [100.0] * 6)
        self.assertEqual(fields["left_hand_position"], [0.0] * 6)
        self.assertEqual(M.hand_command_12(fields), [0.0] * 6 + [100.0] * 6)

    def test_commands_round_trip(self):
        rng = np.random.default_rng(0)
        a = np.concatenate([rng.uniform(-1, 1, 7), rng.integers(0, 101, 6) / 100,
                            rng.uniform(-1, 1, 7), rng.integers(0, 101, 6) / 100]).astype(np.float32)
        arm, fields = M.robot_command(a, profile())
        left, right = M.hand_fields_u8(M.hand_command_12(fields))
        back = M.action_vector_from_commands(np.degrees(arm), left, right, profile())
        np.testing.assert_allclose(back, a, atol=1e-6)

    def test_head_rotation_matches_pil(self):
        from PIL import Image

        img = np.random.default_rng(1).integers(0, 256, (480, 640, 3), dtype=np.uint8)
        ref = np.asarray(Image.fromarray(img).rotate(180))
        np.testing.assert_array_equal(M.model_image("head_cam_h", img, profile()), ref)
        np.testing.assert_array_equal(M.model_image("wrist_cam_l", img, profile()), img)

    def test_action_chunk_accepts_both_key_styles(self):
        raw = {g: np.zeros((1, 16, M.DIMS[g]), np.float32) for g in M.GROUPS}
        self.assertEqual(M.action_chunk(raw).shape, (16, 26))
        self.assertEqual(M.action_chunk({"action." + k: v for k, v in raw.items()}).shape, (16, 26))
        raw["left_arm"][0, 3, 2] = np.nan
        with self.assertRaises(M.MappingError):
            M.action_chunk(raw)

    def test_hand_u8_clips(self):
        left, right = M.hand_fields_u8([-5, 0.4, 50.5, 100, 120, 99.6] + [0] * 6)
        self.assertEqual(left, [0, 0, 50, 100, 100, 100])


class FakeClient:
    def __init__(self, chunk):
        self.chunk = chunk
        self.last = None

    def call(self, endpoint, data=None):
        self.last = data
        out = {}
        o = 0
        for g in M.GROUPS:
            out[g] = self.chunk[None, :, o:o + M.DIMS[g]]
            o += M.DIMS[g]
        out["_server"] = {"infer_ms": 1.0}
        return out


class UpperCoreTest(unittest.TestCase):
    def test_request_sends_profile_topics_and_returns_horizon_steps(self):
        p = profile()
        chunk = np.zeros((16, 26), np.float32)
        chunk[:, 0] = np.linspace(0, 0.15, 16)
        client = FakeClient(chunk)
        core = UpperCore(p, client, execution_horizon=4)
        jpeg = {p.topic_for(k): b"jpeg-" + k.encode() for k in M.CAMERA_KEYS}
        jpeg["/unrelated"] = b"x"
        out = core.request(jpeg, np.zeros(14), np.zeros(12))
        self.assertEqual(set(client.last["video_jpeg"]), {p.topic_for(k) for k in M.CAMERA_KEYS})
        self.assertEqual(client.last["task"], p.task)
        self.assertEqual(len(out["steps"]), 4)
        self.assertAlmostEqual(out["steps"][3][0][0], 0.03, places=6)
        self.assertEqual(len(out["steps"][0][1]), 12)

    def test_arm_bias_is_subtracted_from_arm_only(self):
        p = profile()
        chunk = np.full((16, 26), 0.5, np.float32)
        bias = np.linspace(-0.05, 0.05, 14)
        raw = UpperCore(p, FakeClient(chunk), 4).request(
            {p.topic_for(k): b"j" for k in M.CAMERA_KEYS}, np.zeros(14), np.zeros(12))
        out = UpperCore(p, FakeClient(chunk), 4, arm_bias=bias).request(
            {p.topic_for(k): b"j" for k in M.CAMERA_KEYS}, np.zeros(14), np.zeros(12))
        for (ra, rh), (oa, oh) in zip(raw["all_steps"], out["all_steps"]):
            np.testing.assert_allclose(np.asarray(oa), np.asarray(ra) - bias, atol=1e-6)
            self.assertEqual(rh, oh)   # 手不受影响
        np.testing.assert_array_equal(out["chunk"], raw["chunk"])   # 原始输出照旧记录

    def test_arm_bias_validation(self):
        for bad in ([0.0] * 13, [0.3] + [0.0] * 13, [float("nan")] + [0.0] * 13):
            with self.assertRaises(ValueError):
                UpperCore(profile(), None, 4, arm_bias=bad)

    def test_shipped_bias_file(self):
        path = Path(__file__).resolve().parent / "profiles/foam-box-20261207-arm-bias.json"
        bias = json.loads(path.read_text(encoding="utf-8"))["arm_bias_rad"]
        UpperCore(profile(), None, 4, arm_bias=bias)
        self.assertLess(bias[0], -0.03)   # 左肩 L1 的固定偏差

    def test_freshness(self):
        core = UpperCore(profile(), None, 4, max_obs_age_s=0.5)
        self.assertEqual(core.check_fresh({"a": 0.1}), [])
        self.assertEqual(len(core.check_fresh({"a": 0.6, "b": None})), 2)


class OracleClient:
    """观测里写着当前是第几步（左臂第 1 关节 = 步号 × 0.001），返回从这一步起的 16 步。"""

    def __init__(self):
        self.error = None

    def call(self, endpoint, data=None):
        if self.error:
            raise PolicyError(self.error)
        now = round(float(data["state26"][0]) * 1000)
        chunk = np.zeros((16, 26), np.float32)
        chunk[:, 0] = (now + np.arange(16)) / 1000
        return FakeClient(chunk).call(endpoint)


class AsyncPlannerTest(unittest.TestCase):
    """按周期推进的模拟：机器人严格跟随指令，推理耗时 latency 个周期。"""

    def setUp(self):
        self.p = profile()
        self.client = OracleClient()
        self.pending = None      # (到期周期, Future, 函数, 参数)
        self.t = 0
        self.sent = []           # 已发出的步号
        self.age = 0.0
        self.requests = 0

    def planner(self, latency, horizon=4, healthy_s=1e9):
        self.latency = latency
        return AsyncPlanner(UpperCore(self.p, self.client, horizon), self.submit, healthy_s)

    def submit(self, fn, *args):
        self.assertIsNone(self.pending, "同一时间只能有一个请求")
        self.requests += 1
        self.pending = (self.t + self.latency, Future(), fn, args)
        return self.pending[1]

    def snapshot(self):
        arm = np.zeros(14)
        arm[0] = len(self.sent) / 1000
        jpeg = {self.p.topic_for(k): (0.0, b"x") for k in M.CAMERA_KEYS}
        return jpeg, (0.0, arm), (0.0, np.zeros(12)), {"cam": self.age}

    def run_ticks(self, planner, n, dt=0.1):
        out = []
        for _ in range(n):
            if self.pending and self.t >= self.pending[0]:
                _, future, fn, args = self.pending
                self.pending = None
                try:
                    future.set_result(fn(*args))
                except Exception as e:  # noqa: BLE001
                    future.set_exception(e)
            r = planner.tick(1.0 + self.t * dt, self.snapshot)
            if r["step"] is not None:
                self.sent.append(round(r["step"][0][0] * 1000))
            out.append(r)
            self.t += 1
        return out

    def test_steps_never_repeat_or_jump(self):
        for latency in range(1, 25):
            for horizon in (1, 4, 8, 16):
                with self.subTest(latency=latency, horizon=horizon):
                    self.setUp()
                    self.run_ticks(self.planner(latency, horizon), 300)
                    self.assertGreater(len(self.sent), 60)
                    self.assertEqual(self.sent, list(range(len(self.sent))))

    def test_no_stall_up_to_half_chunk(self):
        for latency in range(1, 13):
            with self.subTest(latency=latency):
                self.setUp()
                rows = self.run_ticks(self.planner(latency), 300)[latency:]   # 第一次推理只能等
                starved = any(r["starved"] for r in rows)
                self.assertEqual(starved, latency > 8)

    def test_first_chunk_starts_at_step_zero(self):
        rows = self.run_ticks(self.planner(6), 7)
        self.assertTrue(all(r["step"] is None for r in rows[:6]))
        self.assertEqual(rows[6]["out"]["skip"], 0)
        self.assertIsNone(rows[6]["out"]["seam_rad"])

    def test_skip_and_seam_are_reported(self):
        outs = [r["out"] for r in self.run_ticks(self.planner(3), 40) if r["out"]]
        self.assertEqual({o["skip"] for o in outs[1:]}, {3})
        for o in outs[1:]:
            self.assertAlmostEqual(o["seam_rad"], 0.001, places=6)

    def test_error_stops_then_recovers(self):
        planner = self.planner(3)
        self.run_ticks(planner, 20)
        self.client.error = "断了"
        rows = self.run_ticks(planner, 10)
        k = next(i for i, r in enumerate(rows) if r["error"])
        self.assertIsNone(rows[k]["step"])
        self.assertEqual(planner.healthy_until, 0.0)
        self.assertTrue(all(r["step"] is None for r in rows[k:]))
        self.client.error = None
        self.run_ticks(planner, 30)
        self.assertGreater(planner.healthy_until, 0.0)
        self.assertEqual(self.sent, list(range(len(self.sent))))

    def test_stale_observation_stops_without_request(self):
        planner = self.planner(3)
        self.run_ticks(planner, 20)
        self.age = 0.6
        self.run_ticks(planner, 10)
        n, requests = len(self.sent), self.requests
        rows = self.run_ticks(planner, 10)
        self.assertEqual((len(self.sent), self.requests), (n, requests))
        self.assertTrue(all(r["stale"] for r in rows))
        self.assertEqual(planner.healthy_until, 0.0)

    def test_hung_inference_stops_at_healthy_limit(self):
        planner = self.planner(3, healthy_s=0.55)
        self.run_ticks(planner, 4)
        self.latency = 1000
        rows = self.run_ticks(planner, 30)
        last = max(i for i, r in enumerate(rows) if r["step"] is not None)
        self.assertLess(last, 12)    # 动作块还没用完，但心跳期限已过

    def test_unexpected_exception_is_not_swallowed(self):
        planner = self.planner(1)
        planner.core.request = mock.Mock(side_effect=ValueError("bug"))
        with self.assertRaises(ValueError):
            self.run_ticks(planner, 5)


class LowerCoreTest(unittest.TestCase):
    def setUp(self):
        self.p = profile()
        lo = np.asarray(self.p.arm_envelope["min"])
        hi = np.asarray(self.p.arm_envelope["max"])
        self.mid = (lo + hi) / 2
        self.hand = [0.0] * 12

    def core(self, **kw):
        cfg = dict(max_speed=0.5, max_gap=0.25, heartbeat_timeout=0.5, cmd_timeout=1.5, state_timeout=0.1)
        cfg.update(kw)
        return LowerCore(self.p, **cfg)

    def step(self, core, t, cur, cmd, **kw):
        args = dict(state_age=0.0, cmd_age=0.0, hb_age=0.0, estop=False)
        args.update(kw)
        return core.step(t, cur, args["state_age"], cmd, self.hand, args["cmd_age"], args["hb_age"], args["estop"])

    def drift(self, core, cycles=400, bias=-0.05):
        """复现 D01：每周期指令 = 当前实测 + 固定偏差，机器人完全跟上目标。"""
        cur = self.mid.copy()
        for i in range(cycles):
            cmd = cur.copy()
            cmd[0] += bias
            d = self.step(core, 10.0 + 0.02 * i, cur, cmd)
            if d["decision"] != "forward":
                return i, d, cur
            cur = np.asarray(d["arm_rad"])
        return cycles, d, cur

    def test_travel_guard_stops_slow_drift(self):
        i, d, cur = self.drift(self.core(max_speed=0.3, max_travel=0.3))
        self.assertEqual(d["decision"], "fault")
        self.assertIn("累计上限", d["reason"])
        self.assertLessEqual(abs(cur[0] - self.mid[0]), 0.3 + 1e-9)
        # 故障锁定，之后回到原位的指令也不放行
        self.assertEqual(self.step(self.core(), 0, self.mid, self.mid)["decision"], "forward")
        c = self.core(max_travel=0.3)
        self.drift(c)
        self.assertEqual(self.step(c, 99.0, self.mid, self.mid)["decision"], "fault")

    def test_without_travel_guard_drift_continues(self):
        # 单步检查全都通过，这正是 D01 的情形：要漂到训练范围边缘才被拦住
        i, d, cur = self.drift(self.core(max_speed=0.3), cycles=400)
        self.assertGreater(abs(cur[0] - self.mid[0]), 0.3)
        if i < 400:
            self.assertIn("超出允许范围", d["reason"])

    def test_travel_anchor_survives_pause(self):
        c = self.core(max_travel=0.3)
        self.assertEqual(self.step(c, 10.0, self.mid, self.mid)["decision"], "forward")
        moved = self.mid.copy()
        moved[0] -= 0.2
        self.assertEqual(self.step(c, 10.1, moved, moved, hb_age=9.0)["decision"], "hold")
        cmd = moved.copy()
        cmd[0] -= 0.15   # 相对暂停后位置只差 0.15，相对本次起点已 0.35
        self.assertEqual(self.step(c, 10.2, moved, cmd)["decision"], "fault")

    def test_travel_guard_validation(self):
        with self.assertRaises(ValueError):
            self.core(max_travel=-0.1)
        self.assertIsNone(self.core(max_travel=0).max_travel)

    def test_rate_limit_starts_from_current(self):
        c = self.core()
        cmd = self.mid + 0.2
        d0 = self.step(c, 10.0, self.mid, cmd)
        self.assertEqual(d0["decision"], "forward")
        np.testing.assert_allclose(d0["arm_rad"], self.mid)   # 第一周期不动
        d1 = self.step(c, 10.02, self.mid, cmd)
        np.testing.assert_allclose(d1["arm_rad"], self.mid + 0.01, atol=1e-9)   # 0.5 rad/s × 0.02 s
        np.testing.assert_allclose(d1["arm_deg"], np.degrees(self.mid + 0.01), atol=1e-7)

    def test_timeouts_hold_and_restart_from_current(self):
        c = self.core()
        self.step(c, 1.0, self.mid, self.mid + 0.1)
        self.assertEqual(self.step(c, 1.02, self.mid, self.mid + 0.1, hb_age=0.6)["decision"], "hold")
        self.assertEqual(self.step(c, 1.04, self.mid, self.mid + 0.1, cmd_age=2.0)["decision"], "hold")
        self.assertEqual(self.step(c, 1.06, None, self.mid + 0.1, state_age=None)["decision"], "hold")
        d = self.step(c, 1.08, self.mid + 0.05, self.mid + 0.1)
        np.testing.assert_allclose(d["arm_rad"], self.mid + 0.05)

    def test_estop_latches(self):
        c = self.core()
        self.assertEqual(self.step(c, 1.0, self.mid, self.mid, estop=True)["decision"], "fault")
        self.assertEqual(self.step(c, 1.02, self.mid, self.mid, estop=False)["decision"], "fault")

    def test_h12_lock_latches_until_restart(self):
        c = self.core()
        args = (self.mid, 0.0, self.mid, self.hand, 0.0, 0.0, False)
        self.assertEqual(c.step(1.0, *args)["decision"], "forward")
        d = c.step(1.02, *args, lock_fault="H12 急停锁定")
        self.assertEqual((d["decision"], d["reason"]), ("fault", "H12 急停锁定"))
        self.assertEqual(c.step(1.04, *args)["decision"], "fault")   # 解锁后仍停，要重启节点
        self.assertEqual(self.core().step(2.0, *args)["decision"], "forward")

    def test_h12_listener_lost_holds_then_recovers(self):
        c = self.core()
        args = (self.mid, 0.0, self.mid, self.hand, 0.0, 0.0, False)
        self.assertEqual(c.step(1.0, *args, lock_wait="H12 按键监听未运行")["decision"], "hold")
        self.assertEqual(c.step(1.02, *args)["decision"], "forward")

    def test_envelope_and_gap_faults(self):
        c = self.core()
        cmd = self.mid.copy()
        cmd[3] = self.p.arm_envelope["max"][3] + 0.3
        cur = cmd.copy()
        self.assertIn("超出允许范围", self.step(c, 1.0, cur, cmd)["reason"])
        c = self.core()
        self.assertIn("与实测差", self.step(c, 1.0, self.mid, self.mid + 0.3)["reason"])
        c = self.core()
        bad = list(self.mid)
        bad[0] = float("nan")
        self.assertEqual(self.step(c, 1.0, self.mid, bad)["decision"], "fault")

    def test_envelope_inside_hard_limits(self):
        c = self.core()
        self.assertTrue((c.lo <= c.hi).all())


class H12LockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.lock = H12Lock(self.dir)

    def state(self, **kw):
        (self.dir / "state.json").write_text(json.dumps(dict({"time": 100.0, "enabled": True}, **kw)))

    def test_clear(self):
        self.state()
        (self.dir / "inhibit").touch()   # 解锁后残留的 inhibit 不算上锁
        self.assertEqual(self.lock.check(100.3), (None, None))

    def test_locked_even_if_listener_is_dead(self):
        (self.dir / "estop").touch()
        self.assertEqual(self.lock.check(100.3), ("H12 急停锁定", None))

    def test_unknown_state_waits(self):
        for prepare in (lambda: None, lambda: self.state(time=90.0), lambda: self.state(time=200.0),
                        lambda: self.state(enabled=False), lambda: (self.dir / "state.json").write_text("{"),
                        lambda: (self.dir / "state.json").write_text("[]")):
            prepare()
            fault, wait = self.lock.check(100.3)
            self.assertIsNone(fault)
            self.assertTrue(wait)

    def test_missing_directory_waits(self):
        fault, wait = H12Lock(self.dir / "none").check(100.3)
        self.assertIsNone(fault)
        self.assertTrue(wait)

    def test_execute_cannot_ignore_lock(self):
        argv = ["lower_node.py", "--profile", "x", "--execute", "--ignore-h12-lock"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(lower_node, "LowerNode") as node, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                lower_node.main()
        node.assert_not_called()


class LowerArmOnlyTest(unittest.TestCase):
    def _node(self, arm_only):
        node = lower_node.LowerNode.__new__(lower_node.LowerNode)
        node.rospy = mock.Mock()
        node.JointState = node.robotHandPosition = mock.Mock
        node.pub_arm = mock.Mock()
        node.pub_hand = None if arm_only else mock.Mock()
        return node

    def test_forward_skips_hand_when_arm_only(self):
        d = {"arm_deg": [0.0] * 14, "left_hand_position": [9] * 6, "right_hand_position": [9] * 6}
        node = self._node(True)
        node._forward(d)
        node.pub_arm.publish.assert_called_once()
        full = self._node(False)
        full._forward(d)
        full.pub_hand.publish.assert_called_once()

    def test_arm_only_flag_reaches_node(self):
        argv = ["lower_node.py", "--profile", "x", "--execute", "--arm-only"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(lower_node, "LowerNode") as node:
            lower_node.main()
        self.assertTrue(node.call_args[0][0].arm_only)
        self.assertTrue(node.call_args[0][0].execute)


if __name__ == "__main__":
    unittest.main()
