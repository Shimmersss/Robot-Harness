"""开环报告、推理检查和展示口径，不读取本机私有训练产物。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from pipeline.eval.groot_open_loop import episode_metrics
from pipeline.eval.metrics import GROUPS, frame_mask, hold_still, summary_windows, window_counts
from pipeline.eval.reports import FULL, ORIGINAL, V0, history, trajectory
from pipeline.eval.smolvla_infer_check import probe_windows
from web.training_view import evaluation


class EvaluationTest(unittest.TestCase):
    def test_episode_boundaries(self):
        segments = [{"dataset_from_index": a, "dataset_to_index": b} for a, b in [(0, 4), (4, 24), (24, 26)]]
        self.assertEqual(probe_windows(segments, 26, 10), [(0, 4), (13, 23), (24, 26)])
        self.assertEqual(probe_windows(segments[:1], 4, 30), [(0, 4)])
        with self.assertRaises(ValueError):
            probe_windows(segments[1:], 26, 10)

    def test_missing_error_and_zero(self):
        line = "帧 0：输出形状 (50, 26)，有限值 {}，平均绝对误差 {}\n"
        missing = line.format("False", "left_arm nan，left_hand nan，right_arm inf，right_hand nan")
        result = evaluation(missing)
        self.assertEqual(result["invalid_windows"], 1)
        self.assertEqual(result["mean"], dict.fromkeys(GROUPS))
        result = evaluation("帧数 51，动作块长度 50，设备 cpu，布局 26\n" + missing
                            + line.format("True", "left_arm 0.4，left_hand 0，right_arm 0.5，right_hand 1e-3")
                            + line.format("True", "left_hand 0，right_arm 0.3，right_hand 3e-3"))
        self.assertEqual(result["mean"], dict(zip(GROUPS, [0.4, 0, 0.4, 0.002])))
        self.assertEqual(result["counts"]["left_arm"], 1)
        self.assertEqual((result["frames"], result["layout"], result["valid_windows"]), (51, 26, 1))

    def test_phase_and_window_errors(self):
        record = np.arange(17, dtype=float)[:, None].repeat(26, axis=1)
        hold = hold_still(record, 8)
        np.testing.assert_array_equal(hold[:, 0], [0] * 8 + [8] * 8 + [16])
        pred = record + 1
        pred[10, 0] = np.inf
        result = episode_metrics(record, record, pred, 8, {"reach": 0, "close": 8, "release": 16})
        self.assertEqual(result["mae"]["left_arm"], 1.0)
        self.assertEqual(result["invalid_windows"], 1)
        self.assertEqual(result["invalid_window_indices"], [1])
        self.assertEqual(result["valid_frames"], 9)
        self.assertEqual(result["phase_source"], "markers")
        self.assertEqual([p["valid_frames"] for p in result["phases"]], [8, 0, 1])
        json.dumps(result, allow_nan=False)

    def test_archived_window_mask(self):
        for frames in (16, 17):
            record = np.zeros((frames, 26))
            for subset in range(1 << len(record[::8])):
                prediction = record.copy()
                for i in range(0, frames, 8):
                    if subset & (1 << (i // 8)):
                        prediction[i, 7] = np.nan
                valid, counts = window_counts(record, record, prediction, 8)
                saved = summary_windows({"frames": frames, **counts}, 8)
                self.assertEqual(saved, counts)
                np.testing.assert_array_equal(frame_mask(frames, 8, saved["invalid_window_indices"]), valid)
        for fields in ({"valid_frames": -1}, {"valid_frames": 18}, {"valid_frames": 4},
                       {"invalid_windows": 1, "valid_frames": 17}, {"invalid_window_indices": [False]},
                       {"invalid_window_indices": [3]}, {"invalid_window_indices": [0, 0]},
                       {"valid_frames": 16, "invalid_window_indices": [0]}):
            with self.assertRaises(ValueError):
                summary_windows({"frames": 17, **fields}, 8)

    def test_gr00t_comparison_uses_positions_not_counts(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            record = np.zeros((17, 26))
            row = dict(dataset="ds", episode=1, dataset_index=0, frames=17,
                       mae=dict.fromkeys(GROUPS, 0.1), trace_file="trace.npz", holdout=True)
            for step, bad in enumerate((0, 8, 9), 1):
                folder = root / str(step)
                folder.mkdir()
                data = dict(model_path=f"test/checkpoint-{step}", experiment="abc",
                            episodes=[row], execution_horizon=8)
                (folder / "summary.json").write_text(json.dumps(data))
                pred = record + step
                pred[bad, 25] = np.inf
                np.savez(folder / "trace.npz", state=record, record=record, pred=pred)
            third, second, first = history(root, root)["reports"]
            self.assertEqual(third["protocol"], second["protocol"])
            self.assertNotEqual(second["protocol"], first["protocol"])
            self.assertEqual(second["episodes"][0]["valid_frames"], first["episodes"][0]["valid_frames"])
            self.assertIn("无效窗口", second["comparison_warning"])
            trace = trajectory(root, root, second["id"], "0:1")
            self.assertEqual(trace["valid"], [True] * 8 + [False] * 8 + [True])
            self.assertIsNone(trace["pred"][8][25])
            self.assertEqual(trace["pred"][9][0], 2)
            self.assertEqual(trace["phases"][0]["valid_frames"], 9)
            json.dumps(trace, allow_nan=False)

    def test_missing_predictions_and_unlocated_invalid_windows(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        with TemporaryDirectory() as work:
            root = Path(work)
            ds = root / "ds"
            (ds / "meta").mkdir(parents=True)
            (ds / "meta/info.json").write_text(json.dumps(dict(data_path="trace.parquet", fps=15, chunks_size=100)))
            record = np.zeros((17, 26))
            state = record.copy()
            state[8, :] = 3
            pq.write_table(pa.table({"observation.state": state.tolist(), "action": record.tolist()}),
                           ds / "trace.parquet")
            partial = dict(valid_frames=9, invalid_windows=1, valid_windows=2)
            for step, fields in enumerate(({}, {}, partial, partial, {**partial, "invalid_window_indices": [1]})):
                folder = root / str(step)
                folder.mkdir()
                row = dict(dataset="ds", episode=1, dataset_index=0, frames=17,
                           mae=dict.fromkeys(GROUPS, 0.1), **fields)
                data = dict(model_path=f"test/checkpoint-{step}", episodes=[row], execution_horizon=8)
                (folder / "summary.json").write_text(json.dumps(data))
            archived, unknown, other, old, original = history(root, root)["reports"]
            self.assertEqual(old["protocol"], original["protocol"])
            self.assertIsNone(trajectory(root, root, old["id"], "0:1")["valid"])
            self.assertNotEqual(unknown["protocol"], other["protocol"])
            self.assertIn("单独展示", unknown["comparison_warning"])
            self.assertIsNone(unknown["episodes"][0]["baseline"])
            self.assertIsNone(trajectory(root, root, unknown["id"], "0:1")["phases"][0]["baseline"])
            self.assertEqual(archived["episodes"][0]["baseline"]["left_arm"], 0)
            restored = trajectory(root, root, archived["id"], "0:1")
            self.assertEqual(restored["valid"], [True] * 8 + [False] * 8 + [True])
            self.assertIsNone(restored["pred"])
            self.assertEqual(restored["phases"][0]["baseline"]["left_arm"], 0)

    def test_benchmark_comparison_uses_valid_sample_ids(self):
        with TemporaryDirectory() as work:
            root = Path(work) / "kuavo-vla-local"
            root.mkdir()
            gt = np.zeros((2, 50, 16))
            sample = dict(episode=[0, 0], frame=[10, 15])
            np.savez(root / "samples-left.npz", dataset="ds", gt_action=gt, state=gt[:, 0], **sample)
            for n, bad in enumerate((0, 1, 1)):
                folder = root / f"bench-{n}"
                folder.mkdir()
                pred = gt + n
                pred[bad, 10, 4] = np.nan
                np.savez(folder / "pred-samples-left.npz", gt=gt, pred=pred, **sample)
            third, second, first = history(root.parent, root.parent)["reports"]
            self.assertEqual(third["protocol"], second["protocol"])
            self.assertNotEqual(first["protocol"], second["protocol"])
            self.assertIsNone(first["episodes"][0]["baseline"])
            self.assertEqual(first["overall_mae"]["left_arm"], 0)
            self.assertEqual(trajectory(root.parent, root.parent, first["id"], "0")["valid"], [False] * 50)

    def test_legacy_report_subset(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            for model in (FULL, V0):
                folder = root / "evals" / model
                folder.mkdir(parents=True)
                rows = [{"dataset": name, "clip": clip, "dataset_index": di, "episode": 4,
                         "frames": 10, "mae": dict.fromkeys(GROUPS, 0.12)}
                        for di, (name, clip) in enumerate(ORIGINAL.items())]
                rows.append({**rows[0], "clip": "A1", "episode": 0, "mae": dict.fromkeys(GROUPS, 0.6)})
                data = {"model_path": f"{model}/checkpoint-8000", "episodes": rows,
                        "execution_horizon": 16, "denoising_steps": 4, "label": "holdout"}
                (folder / "summary.json").write_text(json.dumps(data))
            v0, full = history(root, root)["reports"]
            self.assertAlmostEqual(v0["holdout_mae"]["left_arm"], 0.12)
            self.assertAlmostEqual(v0["overall_mae"]["left_arm"], 0.28)
            self.assertIsNone(full["holdout_mae"])
            self.assertFalse(full["episodes"][0]["has_prediction"])

    def test_real_npz_and_explicit_markers(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            folder = root / "experiment"
            folder.mkdir()
            row = {"dataset": "test", "episode": 7, "dataset_index": 0, "frames": 17,
                   "trace_file": "ep.npz", "mae": dict.fromkeys(GROUPS, 0.3),
                   "holdout": True, "markers": {"reach": 0, "close": 5, "release": 12}}
            data = {"experiment": "abc", "model_path": "test/checkpoint-2000", "episodes": [row],
                    "execution_horizon": 16, "denoising_steps": 4}
            (folder / "summary.json").write_text(json.dumps(data))
            record = np.zeros((17, 26))
            np.savez(folder / "ep.npz", state=record + 0.1, record=record, pred=record + 0.3)
            summary = history(root, root)
            report = summary["reports"][0]
            self.assertFalse(summary["warnings"])
            self.assertTrue(report["episodes"][0]["has_prediction"])
            trace = trajectory(root, root, report["id"], "0:7")
            self.assertEqual(trace["phase_source"], "markers")
            self.assertEqual(trace["hold"][0][2], 0.1)
            self.assertAlmostEqual(trace["phases"][1]["mae"]["right_arm"], 0.3)
            for rid, ep in ((report["id"], "0:6"), ("../", "0:7")):
                with self.assertRaises(ValueError):
                    trajectory(root, root, rid, ep)
