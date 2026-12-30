"""对观察计划、数据来源、复验与失配拒绝做本地测试，不连接任何设备。"""
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from pipeline.libero_smol.continue_report import followup
from . import audit, compare_csv, contact, protocol, repeat, report, run


class ProtocolTest(unittest.TestCase):
    def test_exact_schedule(self):
        reference = list(range(0, 240, 32))
        expected = {"h32": [], "once": [132], "h16": [112, 144],
                    "h8": [104, 112, 120, 136, 144, 152],
                    "h4": [100, 104, 108, 112, 116, 120, 124, 132, 136, 140, 144, 148, 152, 156]}
        for key, times in expected.items():
            seq = protocol.schedule(key)
            self.assertEqual(seq, sorted(reference + times))
            self.assertTrue(all(0 < b-a <= 32 for a, b in zip(seq, seq[1:]+[240], strict=True)))
        with self.assertRaises(ValueError):
            protocol.schedule("h0")

    def test_holdout_has_fixed_new_offsets(self):
        shifts = []
        for i in protocol.INDICES:
            self.assertFalse(protocol.offsets("original", i).any())
            for group in ("new1", "new2"):
                a = protocol.offsets(group, i)
                np.testing.assert_array_equal(a, protocol.offsets(group, i))
                self.assertTrue((abs(a) <= [[.015, .008], [.03, .016]]).all())
                shifts.append(a.tobytes())
        self.assertEqual(len(set(shifts)), 28)
        with self.assertRaises(ValueError):
            protocol.offsets("new1", 35)

    def test_tie_break(self):
        self.assertEqual(protocol.select_period(dict(h16=2, h8=3, h4=3)), "h8")
        self.assertEqual(protocol.select_period(dict(h16=3, h8=3, h4=3, once=9)), "h16")
        with self.assertRaises(ValueError):
            protocol.select_period(dict(h16=3, h8=2))

    def test_locked_choice(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            rows = [(dict(model="r4", mode=m, layout="original", index=i, requests=1,
                          steps=1, success=False, max_lift_m=.05, queries=1), {})
                    for m in protocol.MODES for i in protocol.INDICES]
            with self.assertRaises(ValueError):
                audit.lock(root, rows[:-1], "r4")
            plan = audit.lock(root, rows, "r4")
            self.assertEqual(plan["modes"], ["h32", "once", "h16"])
            (root/"plan-r4.json").write_text(json.dumps(dict(plan, seed=999)))
            with self.assertRaises(ValueError):
                audit.lock(root, rows, "r4")

    def test_reuse_requires_same_step_camera_state(self):
        images = (np.zeros((16, 16, 3), dtype=np.uint8), np.zeros((16, 16, 3), dtype=np.uint8))
        state = np.zeros(8, dtype=np.float32)
        with patch.object(run, "Policy") as policy:
            p = policy.return_value.predict
            p.return_value = np.ones((32, 7), np.float32), {"request_bytes": 123}
            query = run.Queries(None, 37)

            def q():
                return query.predict(images, state, 128)[1]

            self.assertFalse(q()["memoized"])
            self.assertTrue(q()["memoized"])
            self.assertFalse(query.predict(images, state, 132)[1]["memoized"])
            state[-1] += 1e-8
            self.assertFalse(q()["memoized"])
            for image in images:
                image[0, 0, 0] += 1
                self.assertFalse(q()["memoized"])
            self.assertEqual(p.call_count, 5)


class VerificationTest(unittest.TestCase):
    @staticmethod
    def fixture():
        pose = [0.]*8
        start = [[0., 0., .01], [0., .3, 0.]]
        steps = [dict(step=i, action=[0.]*7, state_after=pose, success=(i == 32),
                      object=[0., 0., .13], basket=[0., .3, 0.], done=False) for i in range(33)]
        requests = [dict(step=i, input_hash="0"*64, prediction=[[0.]*7 for _ in range(32)],
                         memoized=False, state=pose) for i in (0, 32)]
        row = dict(success=True, steps=33, schedule=protocol.schedule("h32"), requests=2, queries=2,
                   initial_hash="0"*64, start=start, max_lift_m=.12, index=36, model="r2", layout="original")
        return row, dict(requests=requests, steps=steps)

    def test_trace_audit(self):
        row, tr = self.fixture()
        audit.check_trace(row, tr)
        for key, field, value in (("steps", "success", True), ("steps", "action", [.1]*7),
                                  ("requests", "step", 3), ("requests", "memoized", True)):
            invalid = deepcopy(tr)
            invalid[key][0][field] = value
            with self.assertRaises(ValueError):
                audit.check_trace(row, invalid)

    def test_pair_before_divergence(self):
        a = self.fixture()
        b = deepcopy(a)
        b[0]["schedule"] = protocol.schedule("h4")
        audit.paired_check([a, b])
        b[1]["steps"][1]["object"][0] = .001
        with self.assertRaises(ValueError):
            audit.paired_check([a, b])
        b = deepcopy(a)
        b[0]["initial_hash"] = "b"*64
        b[0]["model"] = "r4"
        with self.assertRaises(ValueError):
            audit.paired_check([a, b])

    def test_suffix_cannot_cross_next_observation(self):
        for mode, t, stop, final, n in (("h4", 128, 130, 132, 2), ("once", 132, 136, 160, 24),
                                        ("h32", 160, 175, 192, 17), ("h8", 224, 240, 240, 0)):
            row = dict(steps=stop, schedule=protocol.schedule(mode))
            tr = dict(requests=[dict(step=t, prediction=[[i/32.]*7 for i in range(32)])])
            values = contact.tail(row, tr)
            self.assertEqual(len(values), n)
            np.testing.assert_array_equal(values[:, -1], np.arange(stop-t, final-t)/32.)

    def test_contact_filters_non_target_and_inactive(self):
        model = SimpleNamespace(body_name2id=lambda name: 1, geom_bodyid=[0, 1, 2, 3],
                                body_id2name=lambda i: ["desk", "target", "basket", "finger"][i])
        hits = [SimpleNamespace(geom1=a, geom2=b, efc_address=k)
                for a, b, k in [(2, 1, 0), (1, 2, 1), (1, 3, -1), (2, 3, 2)]]
        sim = SimpleNamespace(model=model, data=SimpleNamespace(ncon=len(hits), contact=hits))
        self.assertEqual(contact.contacts(SimpleNamespace(sim=sim)), ["basket"])

    def test_release_counts_after_longest_close(self):
        actions = [1, -1, .5, .5, .5, 0, -1, 1, -1]
        steps = [dict(action=[x]) for x in actions]
        self.assertEqual(audit.release(steps), 7)
        self.assertIsNone(audit.release(steps[2:6]))

    def test_recontact_after_release(self):
        case = dict(path=[None]*6, opened=2)
        hand = "gripper0_finger_joint1_tip"
        values = [dict(hand=h, basket=False, bodies=[hand] if h else [])
                  for h in [True, True, False, False, True, False]]
        report.contact_timeline(values, case)
        self.assertEqual((case["out"], case["again"]), (3, 5))
        values[1]["bodies"] = []
        with self.assertRaises(ValueError):
            report.contact_timeline(values, case)

    def test_server_log_matches_every_prediction(self):
        row, trace = self.fixture()
        timing = dict(inference_s=.2, server_s=.21, request_bytes=31234)
        trace["requests"][0].update(timing)
        trace["requests"][1]["memoized"] = True
        ready = dict(event="ready", device="cuda", seed=protocol.SEED, samples=4, zero_noise=False)
        event = dict(event="predict", index=row["index"], step=0, **timing)
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/"service").mkdir()
            path = root/"service"/"r2.jsonl"
            path.write_text(json.dumps(ready)+"\n"+json.dumps(event))
            result = audit.audit_service(root, "r2", [(row, trace)])
            self.assertEqual(result["total"], 1)
            with self.assertRaises(ValueError):
                audit.audit_service(root, "r2", [(row, trace)], seed=999)
            path.write_text(path.read_text()+"\n"+json.dumps(event))
            with self.assertRaises(ValueError):
                audit.audit_service(root, "r2", [(row, trace)])

    def test_replication_is_a_separate_design(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            path = repeat.prepare(root)
            self.assertEqual(repeat.prepare(root), path)
            path.write_text("{}")
            with self.assertRaises(ValueError):
                repeat.prepare(root)
        row, tr = self.fixture()
        row.update(layout="new1", mode="h32")
        base = [(row, tr)]
        other = deepcopy(base)
        other[0][0]["mode"] = "h4"
        other[0][1]["steps"][0]["action"][0] = .2
        repeat.align(base, other, False)
        with self.assertRaises(ValueError):
            repeat.align(base, other, True)
        other[0][0]["initial_hash"] = "1"*64
        with self.assertRaises(ValueError):
            repeat.align(base, other, False)

    def test_sample_count_and_model_are_distinct(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            regular = repeat.prepare(root)
            enlarged = repeat.prepare(root, model12="r4")
            self.assertNotEqual(regular.parent, enlarged.parent)
            self.assertEqual(audit.read(enlarged)["samples"], 12)
            self.assertEqual(audit.read(enlarged)["seeds"], [42, 31415, 27182])
        row, tr = self.fixture()
        row.update(layout="new2", mode="h32")
        copied = dict(row, mode="h4")
        with self.assertRaises(ValueError):
            repeat.align([(row, tr)], [(copied, tr)], False, model12="r4")
        copied.update(model="r4")
        repeat.align([(row, tr)], [(copied, tr)], False, model12="r4")
        copied.update(mode="h32")
        with self.assertRaises(ValueError):
            repeat.align([(row, tr)], [(copied, tr)], False, model12="r4")

    def test_twelve_sample_control_keeps_the_original_plan(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            first = repeat.prepare(root, "r4")
            original = first.read_bytes()
            control = repeat.prepare(root, "r2")
            self.assertNotEqual(first.parent, control.parent)
            self.assertEqual(original, first.read_bytes())
            expected = dict(audit.read(first), model="r2", checkpoint=protocol.CHECKPOINTS["r2"])
            self.assertEqual(expected, audit.read(control))
            control.write_bytes(original)
            with self.assertRaises(ValueError):
                repeat.prepare(root, "r2")
        row, tr = self.fixture()
        row.update(layout="new1", mode="h32")
        pair = [(dict(row, mode="h4"), tr)]
        repeat.align([(row, tr)], pair, False, "r2")
        with self.assertRaises(ValueError):
            repeat.align([(row, tr)], pair, False, "r4")

    def test_replay_inputs_are_checked_at_all_observations(self):
        row, tr = self.fixture()
        row.update(mode="h32", hashes={"trace.json.gz": "x"})
        tr["requests"][1]["input_hash"] = "1"*64
        with TemporaryDirectory() as name:
            root = Path(name)
            self.assertIsNone(audit.replay_check(root, row, tr))
            file = root / "replay/r2/original/h32/ep_036.json"
            file.parent.mkdir(parents=True)
            values = dict(trace="x", active=[["floor"]]*33, inputs=["0"*64, "1"*64])
            file.write_text(json.dumps(values))
            self.assertEqual(len(audit.replay_check(root, row, tr)), 33)
            for invalid in (dict(trace="y"), dict(inputs=["0"*64]*2), dict(active=[[]])):
                file.write_text(json.dumps({**values, **invalid}))
                with self.assertRaises(ValueError):
                    audit.replay_check(root, row, tr)

    def test_csv_requires_complete_matching_pairs(self):
        header = "轮次,计划,每次采样组数,推理种子,摆位,初态,首次入篮,立即保持后放开且接触篮子\n"
        record = "r2,h4,12,42,new2,40,1,0\n"
        key = ("r2", "h4", 12)
        group = compare_csv.read_trials(StringIO(header+record), "hold")
        self.assertEqual(group[key], {(42, "new2", 40): 0})
        with self.assertRaises(ValueError):
            compare_csv.read_trials(StringIO(header+record*2), "hit")
        with self.assertRaises(ValueError):
            compare_csv.paired(group[key], group[key], [42])
        left = {(42, layout, i): int(i == 40) for layout in ("new1", "new2") for i in range(36, 50)}
        right = dict(left)
        right[42, "new1", 40] = 0
        right[42, "new2", 41] = 1
        self.assertEqual(compare_csv.paired(left, right, [42]), (28, 2, 2, 1, 1))

    def test_followup_link_only_when_available(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            old = root / "smol-continue-20261229"
            self.assertEqual(followup(old), "")
            page = root / "smol-cadence-20261229/index.html"
            page.parent.mkdir()
            page.touch()
            self.assertIn("../smol-cadence-20261229/index.html", followup(old))
            self.assertEqual(followup(root / "smol-continue-20261230"), "")
            self.assertEqual(followup(root / "smol-continue-unknown"), "")


if __name__ == "__main__":
    unittest.main()
