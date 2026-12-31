"""仅用公开工具运行真实 MuJoCo，对照同一扰动下的反馈与一次性动作。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS, PARAM_BOUNDS, validate_params
from pipeline.aspire.feedback_v3 import analyze_rgbd, replay_episode, run_episode


ROOT = Path(__file__).resolve().parents[2]
ROBOT_XML = ROOT / ".venv/kuavo-assets/xml/biped_s45.xml"
HAND_XML = ROOT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"


class TestFrames(unittest.TestCase):
    def test_metric_depth_and_translation(self):
        rgb = np.zeros((64, 80, 3), dtype=np.uint8)
        rgb[27:38, 30:41] = (220, 100, 40)
        depth = np.ones(rgb.shape[:2])
        depth[27, 30:33] = [0, np.inf, np.nan]
        k = np.array([[200, 0, 35], [0, 200, 32], [0, 0, 1]])
        t = np.eye(4)
        t[:3, 3] = [0.45, 0.3, -0.96]
        frame = analyze_rgbd(rgb, depth, k, t)
        self.assertEqual(frame["block_pixels"], 118)
        np.testing.assert_allclose(frame["block_xyz"], [0.45, 0.3, 0.015], atol=0.003)
        self.assertIsNone(frame["box_xyz"])
        missing = analyze_rgbd(rgb, np.full(depth.shape, np.nan), k, t)
        self.assertIsNone(missing["block_xyz"])
        self.assertEqual(missing["block_pixels"], 0)
        with self.assertRaises(ValueError):
            analyze_rgbd(rgb[:-1], depth, k, t)
        with self.assertRaises(ValueError):
            analyze_rgbd(rgb, depth, np.zeros((3, 3)), t)
        with self.assertRaises(ValueError):
            analyze_rgbd(rgb, depth, k, np.zeros((4, 4)))

    def test_params_are_finite_and_no_unknown_fields_are_ignored(self):
        self.assertEqual(set(DEFAULT_PARAMS), set(PARAM_BOUNDS))
        changed = validate_params({"release_dx": 0.01})
        self.assertEqual(changed["release_dx"], 0.01)
        self.assertEqual(DEFAULT_PARAMS["release_dx"], 0.0)
        for params in ([], {"wrong": 0.0}, {"grasp_dx": -0.5}, {"grasp_dx": float("nan")},
                       {"grasp_dx": False}, {"grasp_dx": "0.0"}, {"grasp_dx": float("inf")}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                validate_params(params)

    def test_reject_invalid_run_options_before_observation(self):
        for options in ({"disturbance": "unknown"}, {"feedback": "false"},
                        {"max_attempts": 0}, {"max_attempts": True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_episode(None, **options)


class _PublicTools:
    """测试代理拒绝读取场景、物理状态，并检查验收后没有控制或观测。"""
    def __init__(self, env):
        self._env = env
        self.finished = False

    def __getattr__(self, name):
        if self.finished or name not in {
            "get_task_context", "get_observation", "move_to_pose", "open_gripper",
            "close_gripper", "go_home", "evaluate_episode",
        }:
            raise AssertionError(f"非法访问 {name}")
        if name == "evaluate_episode":
            self.finished = True
        return getattr(self._env, name)


@unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "需要 v45 和 v49 模型资产")
class TestFeedbackPhysics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        upstream = str(ROOT / ".venv/aspire-upstream/src")
        if upstream not in sys.path:
            sys.path.insert(0, upstream)
        if sys.platform.startswith("linux"):
            os.environ.setdefault("MUJOCO_GL", "egl")
            os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
        from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, SCENES

        cls.factory = KuavoBoxEnv
        cls.scenes = SCENES["development"]

    def env_for(self, index):
        env = self.factory(ROBOT_XML, HAND_XML, self.scenes[index])
        self.addCleanup(env.close)
        return env

    def episode(self, env, **kwargs):
        env.reset()
        exposed = _PublicTools(env)
        result = run_episode(exposed, **kwargs)
        self.assertTrue(exposed.finished)
        self.assertEqual(result["success"], result["evaluation"]["success"])
        self.assertEqual(result["fitness_score"], result["evaluation"]["fitness_score"])
        self.assertEqual(result["success"], result["failure_reason"] == "")
        json.dumps(result, allow_nan=False)
        return result

    def test_offset_correction_and_independent_record_replay(self):
        env = self.env_for(0)
        base = self.episode(env, feedback=False, disturbance="offset")
        self.assertFalse(base["success"])
        with tempfile.TemporaryDirectory() as tmp:
            run = self.episode(env, feedback=True, disturbance="offset", record_dir=tmp)
            self.assertTrue(run["success"], run["evaluation"]["diagnoses"])
            self.assertEqual(run["arm"], "right")
            self.assertTrue(run["evaluation"]["inside_box"])
            self.assertEqual(base["trace"][0]["block_xyz"], run["trace"][0]["block_xyz"])
            correction = next(e for e in run["events"] if e["type"] == "correction")
            self.assertGreater(correction["correction_xyz"][0], 0.06)
            self.assertIn("realign", [f["stage"] for f in run["trace"]])
            replay = replay_episode(tmp)
            self.assertTrue(replay["ok"])
            self.assertEqual(replay["frame_count"], len(run["trace"]))
            record = Path(tmp) / "episode.json"
            raw = json.loads(record.read_text(encoding="utf-8"))
            raw["trace"][0]["block_xyz"][0] += 0.04
            record.write_text(json.dumps(raw), encoding="utf-8")
            replay = replay_episode(tmp)
            self.assertFalse(replay["ok"])
            self.assertEqual(replay["mismatches"], [0])
            self.assertEqual(replay["trace"][0]["block_xyz"], run["trace"][0]["block_xyz"])
            # 直接修改后一帧图像。回放必须重读 RGB，并明确报告目标丢失。
            image = Path(tmp) / raw["trace"][1]["image"]
            with Image.open(image) as frame:
                size = frame.size
            Image.new("RGB", size).save(image)
            replay = replay_episode(tmp)
            self.assertEqual(replay["mismatches"], [0, 1])
            self.assertIsNone(replay["trace"][1]["block_xyz"])
            raw["trace"][0]["depth"] = "../other.npz"
            record.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(ValueError):
                replay_episode(tmp)

    def test_empty_grasp_and_drop_relocate_before_retry(self):
        env = self.env_for(1)
        for disturbance, action in (("empty_grasp", "hold_open"), ("drop", "early_release")):
            with self.subTest(disturbance=disturbance):
                base = self.episode(env, disturbance=disturbance, feedback=False)
                run = self.episode(env, disturbance=disturbance, feedback=True)
                self.assertFalse(base["success"])
                self.assertEqual(base["failure_reason"], disturbance)
                self.assertTrue(run["success"], run["evaluation"]["diagnoses"])
                self.assertEqual(run["arm"], "left")
                self.assertEqual(run["attempts"], 2)
                self.assertTrue(run["recovered"])
                self.assertEqual(sum(a["action"] == action for a in run["actions"]), 1)
                self.assertEqual(sum(a["action"] == action for a in base["actions"]), 1)
                event = next(e for e in run["events"] if e["type"] == disturbance)
                retry = next(e for e in run["events"] if e["type"] == "retry")
                seen = run["trace"][event["frame_index"]]
                reacquired = run["trace"][retry["frame_index"]]
                self.assertLess(seen["block_xyz"][2], seen["rim_z"])
                self.assertGreater(reacquired["timestamp_s"], seen["timestamp_s"])
                self.assertEqual(reacquired["attempt"], 2)
                self.assertGreater(reacquired["block_pixels"], 100)
                self.assertTrue(run["evaluation"]["correct_arm_used"])

    def test_one_attempt_reports_unrecovered_failure(self):
        result = self.episode(self.env_for(0), disturbance="drop", max_attempts=1)
        self.assertFalse(result["success"])
        self.assertEqual(result["failure_reason"], "drop")
        self.assertFalse(result["recovered"])
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["trace"][-1]["stage"], "retreat")
        self.assertFalse(any(e["type"] == "retry" for e in result["events"]))

    def test_level_table_preserves_targets_and_detects_a_drop_before_transfer(self):
        from pipeline.aspire.kuavo_box_env import BASE_HEIGHT, TABLE_HEIGHT
        from pipeline.aspire.table_frame import TableFrame

        env = self.env_for(1)
        pose = np.eye(4)
        pose[2, 3] = BASE_HEIGHT
        frame = TableFrame(pose, TABLE_HEIGHT)
        standard = self.episode(env, max_attempts=1)
        with tempfile.TemporaryDirectory() as tmp:
            level = self.episode(env, table_frame=frame, record_dir=tmp, max_attempts=1)
            self.assertTrue(replay_episode(tmp)["ok"])
        self.assertEqual(level["planning_frame"]["name"], "table_level")
        self.assertEqual(level["success"], standard["success"])
        for key in ("target_xyz", "block_xyz", "tcp_xyz"):
            original = standard["trace"][0][key]
            converted = level["trace"][0][key]
            np.testing.assert_allclose(frame.to_base(converted), original, atol=1e-6)
        failed = self.episode(env, table_frame=frame, disturbance="drop", max_attempts=1)
        self.assertEqual(failed["failure_reason"], "drop")
        self.assertEqual([s["stage"] for s in failed["trace"]][-2:], ["pre_transfer", "retreat"])
        self.assertNotIn("transfer", [s["stage"] for s in failed["trace"]])
        retry = self.episode(env, table_frame=frame, params={"grasp_dz": 0.014},
                             disturbance="empty_grasp")
        self.assertEqual(retry["attempts"], 2)
        retry_event = next(e for e in retry["events"] if e["type"] == "retry")
        self.assertEqual(retry_event["grasp_dz"], 0.014)
