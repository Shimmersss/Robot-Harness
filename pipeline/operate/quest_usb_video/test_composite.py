"""Unit tests for Quest VR three-camera compositing layouts and preview scaling."""

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

import composite
import preview_frame


def _rects_overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + ah and by < ay + ah


def _encode_solid(color, size=(640, 480)):
    img = np.full((size[1], size[0], 3), color, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


class CompositeLayoutTests(unittest.TestCase):
    def test_all_layouts_bounds_aspect_and_macroblock(self):
        for name, (width, height, specs) in composite.LAYOUTS.items():
            with self.subTest(layout=name):
                self.assertEqual(width % 16, 0)
                self.assertEqual(height % 16, 0)
                self.assertEqual(len(specs), 3)
                labels = {}
                for topic, label, (x, y, w, h), rot in specs:
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 42)  # keep status bar strip clear
                    self.assertLessEqual(x + w, width)
                    self.assertLessEqual(y + h, height)
                    self.assertAlmostEqual(w / h, 4 / 3, places=2)
                    labels[label] = (topic, (x, y, w, h), rot)
                # Preserve physical wrist swap, head 180 deg rotation, and right_wrist 180 deg rotation.
                self.assertEqual(labels["head"][0], "head")
                self.assertTrue(labels["head"][2])
                self.assertEqual(labels["left_wrist"][0], "right_wrist")
                self.assertFalse(labels["left_wrist"][2])
                self.assertEqual(labels["right_wrist"][0], "left_wrist")
                self.assertTrue(labels["right_wrist"][2])
                # Left wrist must be physically left of right wrist.
                self.assertLess(labels["left_wrist"][1][0], labels["right_wrist"][1][0])

    def test_tiled_layouts_have_zero_overlap_and_larger_wrists(self):
        pip_specs = {label: rect for _, label, rect, _ in composite.LAYOUTS["pip"][2]}
        pip_wrist_area = pip_specs["left_wrist"][2] * pip_specs["left_wrist"][3]
        for name in ("tiled", "tiled_tall", "tiled_large_head"):
            with self.subTest(layout=name):
                _, _, specs = composite.LAYOUTS[name]
                rects = [rect for _, _, rect, _ in specs]
                for i in range(len(rects)):
                    for j in range(i + 1, len(rects)):
                        self.assertFalse(
                            _rects_overlap(rects[i], rects[j]),
                            f"{name}: rect {i} overlaps rect {j}",
                        )
                by_label = {label: rect for _, label, rect, _ in specs}
                # Wrists placed below head without overlapping head.
                self.assertGreaterEqual(
                    by_label["left_wrist"][1],
                    by_label["head"][1] + by_label["head"][3],
                )
                self.assertGreater(
                    by_label["left_wrist"][2] * by_label["left_wrist"][3],
                    pip_wrist_area * 1.3,
                )

    def test_side_by_side_has_zero_overlap_and_horizontal_order(self):
        _, _, specs = composite.LAYOUTS["side_by_side"]
        rects = [rect for _, _, rect, _ in specs]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                self.assertFalse(_rects_overlap(rects[i], rects[j]))
        by_label = {label: rect for _, label, rect, _ in specs}
        self.assertLess(
            by_label["left_wrist"][0] + by_label["left_wrist"][2],
            by_label["head"][0],
        )
        self.assertLess(
            by_label["head"][0] + by_label["head"][2],
            by_label["right_wrist"][0],
        )

    def test_right_wrist_is_rotated_180_only(self):
        # Asymmetric quadrant image: bright top-left quadrant only.
        quad = np.zeros((480, 640, 3), dtype=np.uint8)
        quad[:240, :320] = (240, 240, 240)
        ok, buf = cv2.imencode(".jpg", quad)
        self.assertTrue(ok)
        jpg = buf.tobytes()
        now = time.monotonic()
        latest = {
            "right_wrist": (now, jpg, (1, 1)),  # displayed as left_wrist (unrotated)
            "left_wrist": (now, jpg, (1, 2)),   # displayed as right_wrist (rotated 180 deg)
        }
        canvas, _ = composite.compose(latest, layout="tiled")
        by_label = {label: rect for _, label, rect, _ in composite.LAYOUTS["tiled"][2]}
        lx, ly, lw, lh = by_label["left_wrist"]
        rx, ry, rw, rh = by_label["right_wrist"]
        # left_wrist keeps bright pixel in top-left quadrant (below label text).
        self.assertGreater(canvas[ly + lh // 3, lx + lw // 4].mean(), 180)
        self.assertLess(canvas[ly + 3 * lh // 4, lx + 3 * lw // 4].mean(), 40)
        # right_wrist rotates 180 deg -> bright quadrant moves to bottom-right.
        self.assertLess(canvas[ry + rh // 3, rx + rw // 4].mean(), 40)
        self.assertGreater(canvas[ry + 3 * rh // 4, rx + 3 * rw // 4].mean(), 180)

    def test_compose_renders_all_cameras_and_scales_cleanly(self):
        now = time.monotonic()
        latest = {
            "head": (now, _encode_solid((20, 20, 220)), (1, 1)),
            "right_wrist": (now, _encode_solid((20, 220, 20)), (1, 2)),
            "left_wrist": (now, _encode_solid((220, 20, 20)), (1, 3)),
        }
        canvas, fresh = composite.compose(latest)
        self.assertEqual(canvas.shape, (composite.CANVAS_HEIGHT, composite.CANVAS_WIDTH, 3))
        self.assertEqual(fresh, ["head", "right_wrist", "left_wrist"])

        half, fresh_half = composite.compose(latest, scale=0.5)
        self.assertEqual(
            half.shape, (composite.CANVAS_HEIGHT // 2, composite.CANVAS_WIDTH // 2, 3)
        )
        self.assertEqual(fresh_half, ["head", "right_wrist", "left_wrist"])

    def test_preview_frame_preserves_aspect_ratio(self):
        canvas = np.zeros((800, 960, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as tmp:
            old_cache = preview_frame.CACHE
            preview_frame.CACHE = Path(tmp)
            try:
                preview_frame.PreviewFrame.save(canvas, ["head"], 1.0)
                raw = (Path(tmp) / "quest.jpg").read_bytes()
                header, jpg = raw.split(b"\n", 1)
                self.assertIn(b"head", header)
                decoded = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                self.assertIsNotNone(decoded)
                self.assertEqual(decoded.shape[:2], (400, 480))
            finally:
                preview_frame.CACHE = old_cache


if __name__ == "__main__":
    unittest.main()
