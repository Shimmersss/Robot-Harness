import io
import json
import tempfile
import unittest
from pathlib import Path


from pipeline.aspire import sim_batch, sim_exam
from pipeline.aspire.paired_v3 import ROBOT_XML


class RulesTest(unittest.TestCase):
    def test_seeds_do_not_overlap_training_or_pilot(self):
        starts = sorted([*sim_batch.SEEDS.values(), *sim_exam.FIRST.values(), sim_batch.PILOT])
        self.assertEqual(len(set(starts)), len(starts))
        for first in sim_exam.FIRST.values():
            self.assertTrue(max(sim_batch.SEEDS.values()) + 1_000_000 <= first < sim_batch.PILOT)
        self.assertEqual(sum(sim_exam.COUNTS.values()), 120)

    def test_scores_split_by_what_the_teacher_can_do(self):
        rows = [dict(group="normal", success=s, lifted=up, teacher_ok=t)
                for s, up, t in ((True, True, True), (False, True, True), (False, False, False))]
        self.assertEqual(sim_exam.score(rows)["all"], dict(success=1, total=3, success_teacher_ok=1, teacher_ok=2,
                                                          lifted_not_placed=1, never_lifted=1))

    def test_merge_needs_every_question_from_one_model(self):
        with tempfile.TemporaryDirectory() as name:
            exam, out = Path(name) / "exam", Path(name) / "out"
            exam.mkdir()
            digest = sim_exam.sha256(sim_exam.PARAMS_PATH.read_bytes()).hexdigest()
            scenes = [{"group": "normal", "seed": s} for s in range(3)]
            (exam / "exam.json").write_text(json.dumps({"dynamics_sha256": digest, "scenes": scenes}))

            def part(i, seeds, model="a"):
                (out / f"part-{i}").mkdir(parents=True, exist_ok=True)
                rows = [dict(group="normal", seed=s, success=True, lifted=True, teacher_ok=True) for s in seeds]
                (out / f"part-{i}" / "summary.json").write_text(json.dumps({"model": {"identity": model}, "results": rows}))

            part(0, [0, 2])
            with self.assertRaises(SystemExit):
                sim_exam.merge(exam, out)
            part(1, [1], model="b")
            with self.assertRaises(SystemExit):
                sim_exam.merge(exam, out)
            part(1, [1])
            self.assertEqual([r["seed"] for r in sim_exam.merge(exam, out)["results"]], [0, 1, 2])


@unittest.skipUnless(Path(ROBOT_XML).is_file(), "缺少本机 Kuavo 模型")
class ClosedLoopTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_teacher_takes_over_after_an_empty_grasp(self):
        sim_exam.freeze(self.root / "exam", {"miss": 1}, jobs=1)
        scene = sim_exam.load(self.root / "exam")["scenes"][0]
        self.assertTrue(scene["teacher_ok"])
        self.assertGreater(scene["start_s"], 3)
        self.assertTrue(sim_exam.answer(self.root / "exam", scene)["success"])

    def test_refuses_a_model_trained_on_the_exam(self):
        sim_exam.freeze(self.root / "exam", {"normal": 1}, jobs=1)
        seed = sim_exam.load(self.root / "exam")["scenes"][0]["seed"]
        hello = json.dumps({"task": sim_exam.TASK_TEXT, "chunk_size": 30, "train_seeds": [seed]}) + "\n"
        with self.assertRaises(SystemExit):
            sim_exam.serve(self.root / "exam", self.root / "out", io.StringIO(hello), io.StringIO())
        self.assertFalse((self.root / "out").exists())

    def test_changed_dynamics_are_refused(self):
        sim_exam.freeze(self.root / "exam", {"normal": 1}, jobs=1)
        path = self.root / "exam" / "exam.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"dynamics_sha256": "0"}))
        with self.assertRaises(SystemExit):
            sim_exam.load(self.root / "exam")


if __name__ == "__main__":
    unittest.main()
