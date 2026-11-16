"""在 Kuavo 仿真场景上验证两种 RGB 瓶子分割规则。"""

import argparse
from pathlib import Path

import numpy as np

from cap_harness.artifacts import RunRecorder
from pipeline.aspire.sim_observe import build_scene, capture

SCENES = {
    "development": (
        ((0.65, 0.02, 0.86), (0.8, 0.08, 0.06, 1)),
        ((0.72, 0.09, 0.86), (0.48, 0.04, 0.03, 1)),
    ),
    "held_out": (
        ((0.60, -0.10, 0.86), (0.63, 0.11, 0.09, 1)),
        ((0.78, -0.16, 0.86), (0.42, 0.07, 0.05, 1)),
    ),
}


def compare(scene, output):
    recorder = RunRecorder(
        output_root=output, benchmark="kuavo", suite="mujoco", task_id=0,
        task_name="bottle-perception", seed=0, max_steps=0,
        capture_videos=False, init_mode="fixed_scene_split",
    )
    try:
        scores = {}
        for split, cases in SCENES.items():
            scores[split] = []
            for index, (position, color) in enumerate(cases):
                with recorder.span("segment_bottle", category="evaluation", inputs={
                    "split": split, "case": index, "position_m": position,
                }) as span:
                    observation, truth = capture(*build_scene(scene, position, color))
                    if not truth.any():
                        raise RuntimeError("评测场景中的瓶子不可见")
                    red, green, blue = observation.rgb.astype(np.float32).transpose(2, 0, 1)
                    candidates = {
                        "absolute_red": (red > 150) & (green < 100) & (blue < 100),
                        "relative_red": (red > 45) & (red > 1.6 * np.maximum(green, blue)),
                    }
                    iou = {
                        name: float(np.count_nonzero(mask & truth) / np.count_nonzero(mask | truth))
                        for name, mask in candidates.items()
                    }
                    scores[split].append(iou)
                    span.output(iou)
        mean = {
            split: {name: float(np.mean([case[name] for case in cases])) for name in cases[0]}
            for split, cases in scores.items()
        }
        selected = max(mean["development"], key=mean["development"].get)
        recorder.finalize(
            program_ok=True, task_success=None, termination_reason="program_completed",
            program_result={"metric": "mask_iou", "selected_on_development": selected, "mean": mean},
        )
    except BaseException as exc:
        recorder.close_incomplete(exc)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/compare"))
    args = parser.parse_args()
    print(compare(args.scene.resolve(), args.output))


if __name__ == "__main__":
    main()
