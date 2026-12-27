"""离线进化搜索边界、训练反馈与真实 MuJoCo 断点试验。"""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from pipeline.aspire import evolution_v3 as evo
from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS, validate_params


ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = ROOT / ".venv/aspire-upstream/src"
if str(UPSTREAM) not in sys.path:
    sys.path.insert(0, str(UPSTREAM))
if sys.platform.startswith("linux") and "MUJOCO_GL" not in os.environ:
    os.environ["MUJOCO_GL"] = "egl"
    os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
    os.environ.setdefault("__EGL_VENDOR_LIBRARY_FILENAMES", "/usr/share/glvnd/egl_vendor.d/50_mesa.json")

SMALL = dict(seed=103, generations=2, population=1, train_cases=1, holdout_cases=1)


class EvolutionTest(unittest.TestCase):
    def test_reject_invalid_inputs_before_creating_run(self):
        with TemporaryDirectory() as d:
            out = Path(d) / "new"
            for override in (
                {"seed": -1}, {"seed": True}, {"population": 33}, {"holdout_cases": 0},
                {"train_cases": 0}, {"generations": 0}, {"initial_params": {"grasp_dx": 0.2}},
                {"initial_params": {"release_dx": float("nan")}}, {"initial_params": {"other": 1}},
                {"initial_source": {"skill_id": "unknown", "version": 1}},
            ):
                with self.subTest(override=override), self.assertRaises(ValueError):
                    evo.run_search(out, **{**SMALL, **override})
            self.assertFalse(out.exists())

    def test_split_has_separate_random_streams_and_balanced_arms(self):
        c = dict(SMALL, train_cases=5, holdout_cases=6)
        cases = evo._cases(c)
        self.assertEqual(cases, evo._cases(c))
        self.assertEqual(cases["train"], evo._cases(dict(c, holdout_cases=1))["train"])
        self.assertEqual(cases["holdout"], evo._cases(dict(c, train_cases=1))["holdout"])
        self.assertEqual(len({m["seed"] for group in cases.values() for m in group}), 11)
        self.assertEqual({m["case"]["expected_arm"] for m in cases["train"]}, {"right", "left"})
        self.assertTrue(all(m["seed"] % 2 == 0 for m in cases["train"]))
        self.assertTrue(all(m["seed"] % 2 == 1 for m in cases["holdout"]))

    def test_diagnostics_mirror_right_arm_and_reject_holdout(self):
        left = {
            "arm": "left", "split": "train", "failure_reason": "miss_box", "success": False,
            "evaluation": {"box_wall_hit_steps": 0, "table_collision_steps": 0,
                           "block_in_box_xyz_m": [0.01, 0.08, 0.05], "box_upright": True},
        }
        right = dict(left, arm="right")
        a = evo._guidance(DEFAULT_PARAMS, [left])["offsets"]
        b = evo._guidance(DEFAULT_PARAMS, [right])["offsets"]
        self.assertEqual(a["release_dx"], b["release_dx"])
        self.assertLess(a["release_dy"], 0)
        self.assertEqual(a["release_dy"], -b["release_dy"])
        self.assertGreater(evo._guidance(DEFAULT_PARAMS, [
            dict(left, failure_reason="low_lift")
        ])["offsets"]["lift_clearance"], 0)
        with self.assertRaisesRegex(ValueError, "留出"):
            evo._guidance(DEFAULT_PARAMS, [dict(left, split="holdout")])

    def test_bounded_mutations_deduplicate_and_preserve_the_parent(self):
        params = validate_params({"grasp_dz": 0.02})
        parent = {"id": "baseline", "params": params}
        guidance = {"offsets": {"grasp_dz": 0.01}}

        def population():
            seen = {evo._digest(params)}
            return [evo._child(parent, guidance, 42, 1, i, seen) for i in range(1, 33)]

        children = population()
        self.assertEqual(children, population())
        self.assertEqual(len({evo._digest(c["params"]) for c in children}), len(children))
        for child in children:
            self.assertEqual(child["params"], validate_params(child["params"]))
            self.assertNotEqual(child["params"], params)
        self.assertEqual(params, validate_params({"grasp_dz": 0.02}))

    def test_failed_resume_does_not_replace_previous_run(self):
        with TemporaryDirectory() as d:
            out = Path(d)
            empty = evo.run_search(out, **SMALL, cancelled=lambda: True)
            self.assertEqual((empty["status"], empty["done"]), ("cancelled", 0))
            with self.assertRaisesRegex(ValueError, "输出已存在"):
                evo.run_search(out, **SMALL)
            with self.assertRaisesRegex(ValueError, "已改变"):
                evo.run_search(out, **dict(SMALL, seed=7), resume=True)
            (out / "candidate.json").symlink_to(out / "summary.json")
            with self.assertRaisesRegex(ValueError, "符号链接"):
                evo.run_search(out, **SMALL, resume=True)
            self.assertEqual(evo.read_json(out / "summary.json"), empty)

    def test_real_mujoco_cancel_resume_freeze_and_verify_evidence(self):
        # 从人为偏离抓取中心的基线开始，检验真实控制和物理验收调用。数值受渲染平台影响。
        params = {"grasp_dx": -0.02, "grasp_dy": 0.02, "grasp_dz": 0.02}
        source = {"skill_id": "test", "version": 1}
        config = dict(SMALL, initial_params=params, initial_source=source)
        with TemporaryDirectory() as d:
            out = Path(d)
            reports = []
            candidate = out / "candidate.json"

            def update(status):
                reports.append(status)
                if status["phase"] == "holdout":
                    self.assertTrue(candidate.is_file())
                    self.assertNotIn("holdout", evo.read_json(candidate))

            partial = evo.run_search(out, **config, progress=update, cancelled=lambda: reports[-1]["done"] == 1)
            self.assertEqual((partial["status"], partial["done"]), ("cancelled", 1))
            self.assertFalse(candidate.exists())
            first = out / partial["episodes"][0]["path"]
            timestamp = first.stat().st_mtime_ns
            result = evo.run_search(out, **config, resume=True, progress=update)
            self.assertEqual(first.stat().st_mtime_ns, timestamp)
            self.assertEqual((result["status"], result["done"], result["total"]), ("completed", 5, 5))
            self.assertEqual({p["done"] for p in reports}, set(range(6)))
            self.assertEqual(result, evo.read_json(out / "summary.json"))
            self.assertEqual(result, evo.run_search(out, **config, resume=True))
            self.assertEqual(result["baseline"]["params"], validate_params(params))
            self.assertGreaterEqual(evo._rank(result["best"]), evo._rank(result["baseline"]))
            self.assertEqual(result["comparison"]["holdout"]["pairs"], 1)
            frozen = evo.read_json(candidate)
            self.assertEqual(frozen["id"], result["best"]["id"])
            self.assertEqual(frozen["provenance"]["initial_source"], source)
            self.assertEqual(frozen["provenance"]["selected_on"], "train")
            train, holdout = result["episodes"][:3], result["episodes"][3:]
            self.assertEqual({r["case_id"] for r in train}, set(frozen["provenance"]["train_case_ids"]))
            self.assertEqual(holdout[0]["case_id"], holdout[1]["case_id"])
            self.assertNotEqual(train[0]["case_id"], holdout[0]["case_id"])
            for row in result["episodes"]:
                trial = evo.read_json(out / row["path"])
                self.assertEqual(row["success"], trial["evaluation"]["success"])
                self.assertEqual(row["fitness_score"], trial["evaluation"]["fitness_score"])
                self.assertTrue(trial["trace"])
                self.assertIn("events", trial)
            # 独立重跑并改变留出数量，在首次留出前取消。逐代选择、训练分数和参数均应相同。
            repeat = out / "different_holdout"
            checkpoints = []
            other = evo.run_search(
                repeat, **dict(config, holdout_cases=2), progress=checkpoints.append,
                cancelled=lambda: checkpoints[-1]["phase"] == "holdout",
            )
            self.assertEqual(other["status"], "cancelled")
            self.assertTrue(all(row["split"] == "train" for row in other["episodes"]))
            self.assertEqual(other["generations"], result["generations"])
            self.assertEqual(evo.read_json(repeat / "candidate.json")["version"], frozen["version"])
            self.assertIsNone(other["best"]["holdout"])
            self.assertEqual(evo.read_trial(first)["id"], first.stem)
            # 续跑时即便每一回合都有缓存，也应能在校验途中响应停止。
            cached = evo.run_search(out, **config, resume=True, cancelled=lambda: True)
            self.assertEqual(cached["status"], "cancelled")
            self.assertEqual(cached["done"], 0)
            # 修改一条回合但保留其旧校验和，继续搜索必须拒绝。
            first.write_text(json.dumps(dict(evo.read_json(first), fitness_score=999)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "损坏"):
                evo.read_trial(first)
            with self.assertRaisesRegex(ValueError, "损坏"):
                evo.run_search(out, **config, resume=True)


if __name__ == "__main__":
    unittest.main()
