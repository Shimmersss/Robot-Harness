"""检查续训报告的采样口径、配对设置和主成绩与复查成绩的区分。"""

from pathlib import Path
import unittest

from pipeline.libero_smol import compare, continue_report


class ContinueReportTest(unittest.TestCase):
    def test_sampling(self):
        cfg = dict(steps=400, batch=12)
        counts = dict(original=2296, extra=2024, dagger=480, total=4800)
        continue_report.validate_counts(counts, cfg)
        for diff in (dict(original=2297, dagger=479), dict(total=4799), dict(extra=-1)):
            with self.assertRaises(ValueError):
                continue_report.validate_counts(dict(counts, **diff), cfg)

    @staticmethod
    def run_data(checkpoint):
        protocol = dict(control_hz=20, settle_steps=10, horizon=32, samples=4, zero_noise=False, max_steps=240,
                        checkpoint=checkpoint)
        records = {i: (dict(index=i, success=i < 43), [0.]*8, [[0.]*3]*2) for i in compare.INDICES}
        return dict(base="lerobot/smolvla_base", config=protocol, records=records, seed=None, stability=None)

    def test_independent_checkpoint_and_constant_protocol(self):
        parent, new = self.run_data(1200), self.run_data(400)
        pairs = continue_report.paired(parent, new, Path("__no_rechecks__"), dict(dagger=[]))
        self.assertEqual(len(pairs), 14)
        self.assertEqual(new["config"]["checkpoint"], 400)
        self.assertEqual(parent["config"]["checkpoint"], 1200)
        new["config"]["samples"] = 1
        with self.assertRaises(ValueError):
            continue_report.paired(parent, new, Path("__no_rechecks__"), dict(dagger=[]))

    def test_changed_start_needs_recheck(self):
        parent, new = self.run_data(1200), self.run_data(400)
        new["records"][38][1][6] = 1e-7
        with self.assertRaises(ValueError):
            continue_report.paired(parent, new, Path("__no_rechecks__"), dict(dagger=[]))

    def test_aligned_replaces_both_wins_and_losses(self):
        pairs = [(None, dict(success=i < 7)) for i in range(14)]
        pairs[0][1]["recheck"] = dict(success=False)
        pairs[7][1]["recheck"] = dict(success=True)
        pairs[8][1]["recheck"] = dict(success=True)
        self.assertEqual(continue_report.wins(pairs), 7)
        self.assertEqual(continue_report.wins(pairs, aligned=True), 8)
        self.assertNotIn("超过", continue_report.outcome(7, 14))
        self.assertIn("超过", continue_report.outcome(8, 14))


if __name__ == "__main__":
    unittest.main()
