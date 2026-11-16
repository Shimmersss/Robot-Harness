"""提供已完成的 ASPIRE 仿真观测及其预览文件。"""

import json
import re

RUN_FOLDER = "kuavo/mujoco/00-rgbd-observation/0000"
RUN_ID = re.compile(r"run-\d{8}T\d{6}\.\d{6}Z-[0-9a-f]{8}")
MEDIA = {
    "rgb": ("head-rgb.png", "image/png"),
    "depth": ("head-depth.png", "image/png"),
    "mask": ("bottle-mask.png", "image/png"),
    "cloud": ("bottle-cloud.json", "application/json; charset=utf-8"),
}


class PreviewNotFound(ValueError):
    pass


def artifact(run, relative):
    path = (run / relative).resolve()
    if not path.is_relative_to(run) or not path.is_file():
        raise PreviewNotFound("预览文件不存在")
    return path


def latest(root):
    for candidate in sorted((root / RUN_FOLDER).glob("run-*"), reverse=True):
        run_id = candidate.name
        if not RUN_ID.fullmatch(run_id) or candidate.resolve() != candidate:
            continue
        try:
            run = json.loads(artifact(candidate, "run.json").read_text(encoding="utf-8"))
            if run.get("status") != "finalized":
                continue
            outcome = json.loads(artifact(candidate, "outcome.json").read_text(encoding="utf-8"))
            if not outcome["program_ok"]:
                continue
            for name, _ in MEDIA.values():
                artifact(candidate, f"media/keyframes/{name}")
            result = json.loads(artifact(candidate, "source/program-result.json").read_text(encoding="utf-8"))
            return {
                "run": run_id,
                "points": result["points"],
                "frame": result["frame"],
                "error_mm": result["surface_error_p95_m"] * 1000,
                "width": run["capture"]["camera_width"],
                "height": run["capture"]["camera_height"],
            }
        except (OSError, ValueError, KeyError, TypeError):
            continue
    raise PreviewNotFound("暂无可展示的 ASPIRE 仿真记录")


def read_media(root, run_id, view):
    if not RUN_ID.fullmatch(run_id) or view not in MEDIA:
        raise PreviewNotFound("预览文件不存在")
    run = root / RUN_FOLDER / run_id
    if run.resolve() != run:
        raise PreviewNotFound("预览文件不存在")
    name, mime = MEDIA[view]
    return artifact(run, f"media/keyframes/{name}").read_bytes(), mime
