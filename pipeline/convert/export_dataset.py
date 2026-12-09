"""将 Kuavo 对齐录制写成 LeRobot v3，再用 NVIDIA 转换器生成 GR00T v2.1。"""

from bisect import bisect_left
from contextlib import closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from pipeline.convert.bag_episode import (
    CAMERA_KEYS,
    CAMERA_PROFILES,
    DEFAULT_CAMERA_PROFILE,
    DEFAULT_HAND_PROFILE,
    FPS,
    HAND_PROFILES,
    JOINT_NAMES,
)

NVIDIA_REVISION = "3b49067943eb1ab2eb2203b93d461c4390c78da3"
NVIDIA_CONVERTER_SHA = "94bc600b613be43133aabcddde64ca3188048a09cd84e293afe4d5a79614e24c"
NVIDIA_CONVERTER_URL = (
    f"https://raw.githubusercontent.com/NVIDIA/Isaac-GR00T/{NVIDIA_REVISION}"
    "/scripts/lerobot_conversion/convert_v3_to_v2.py"
)
PARTS = {"left_arm": (0, 7), "left_hand": (7, 13), "right_arm": (13, 20), "right_hand": (20, 26)}
LANGUAGE_KEY = "human.action.task_description"


class ExportError(ValueError):
    pass


def image_key(camera):
    return f"observation.images.{camera}"


def read_aligned_rows(db):
    import numpy as np

    rows = db.execute("SELECT id, stamp_ns, head, left_wrist, right_wrist, state, action FROM frames ORDER BY id").fetchall()
    if not rows:
        raise ExportError("没有可导出的对齐帧")
    stamps = [row[1] for row in rows]
    state = np.array([json.loads(row[5]) for row in rows], dtype=np.float32)
    action = np.array([json.loads(row[6]) for row in rows], dtype=np.float32)

    # 用约四分之一秒内的实际关节变化定位首尾动作。手部阈值为满量程的 3%。
    window = round(FPS / 4)
    threshold = np.array([0.03] * len(JOINT_NAMES))
    if len(state) <= window:
        raise ExportError("有效录制太短")
    active = np.flatnonzero((np.abs(state[window:] - state[:-window]) >= threshold).any(axis=1))
    if active.size == 0:
        raise ExportError("未检测到足够的关节或手部动作")
    begin, end = int(active[0]), int(active[-1]) + window

    # 每个输出时间点取最接近的头部对齐帧，统一成 LeRobot 的固定 15 Hz。
    count = round((stamps[end] - stamps[begin]) / 1e9 * FPS) + 1
    indices = []
    for i in range(count):
        target = stamps[begin] + round(i * 1e9 / FPS)
        right = bisect_left(stamps, target, begin, end + 1)
        choices = range(max(begin, right - 1), min(end + 1, right + 1))
        selected = min(choices, key=lambda index: abs(stamps[index] - target))
        if abs(stamps[selected] - target) > 100_000_000:
            raise ExportError(f"第 {i / FPS:.2f} 秒附近缺少对齐帧")
        indices.append(selected)
    return rows, state, action, indices, (begin, len(rows) - 1 - end)


def decode_images(db, row):
    import numpy as np
    from PIL import Image

    images = {}
    for camera, index in zip(CAMERA_KEYS, row[2:5]):
        (payload,) = db.execute("SELECT payload FROM images WHERE camera = ? AND id = ?", (camera, index)).fetchone()
        with Image.open(io.BytesIO(payload)) as image:
            images[image_key(camera)] = np.asarray(image.convert("RGB"))
    return images


def read_episode_camera_provenance(db):
    row = db.execute("SELECT metadata FROM episode LIMIT 1").fetchone()
    if not row:
        return {
            "camera_profile": DEFAULT_CAMERA_PROFILE,
            "camera_topics": dict(CAMERA_PROFILES[DEFAULT_CAMERA_PROFILE]),
            "hand_profile": DEFAULT_HAND_PROFILE,
            "hand_mapping": dict(HAND_PROFILES[DEFAULT_HAND_PROFILE]),
        }
    info = json.loads(row[0])
    profile = info.get("camera_profile") or DEFAULT_CAMERA_PROFILE
    topics = info.get("camera_topics") or dict(
        CAMERA_PROFILES.get(profile, CAMERA_PROFILES[DEFAULT_CAMERA_PROFILE])
    )
    h_profile = info.get("hand_profile") or DEFAULT_HAND_PROFILE
    hand_mapping = info.get("hand_mapping") or dict(
        HAND_PROFILES.get(h_profile, HAND_PROFILES[DEFAULT_HAND_PROFILE])
    )
    out = {
        "camera_profile": profile,
        "camera_topics": topics,
        "hand_profile": h_profile,
        "hand_mapping": hand_mapping,
    }
    if info.get("bag_sha256"):
        out["bag_sha256"] = info["bag_sha256"]
    return out


def write_lerobot(episode_file, destination, dataset_name, task, provenance):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    with closing(sqlite3.connect(f"{episode_file.as_uri()}?mode=ro", uri=True)) as db:
        camera_provenance = read_episode_camera_provenance(db)
        rows, state, action, indices, trimmed = read_aligned_rows(db)
        first_images = decode_images(db, rows[indices[0]])
        vector_feature = {"dtype": "float32", "shape": (26,), "names": JOINT_NAMES}
        features = {
            "observation.state": vector_feature,
            "action": dict(vector_feature),
            **{
                key: {"dtype": "video", "shape": value.shape, "names": ["height", "width", "channels"]}
                for key, value in first_images.items()
            },
        }
        dataset = LeRobotDataset.create(
            repo_id=f"local/{dataset_name}", root=destination, fps=FPS, robot_type="kuavo_4_pro",
            features=features, vcodec="h264", streaming_encoding=True, encoder_threads=2,
        )
        try:
            for frame, index in enumerate(indices):
                images = first_images if frame == 0 else decode_images(db, rows[index])
                dataset.add_frame({"task": task, "observation.state": state[index], "action": action[index], **images})
            dataset.save_episode()
        finally:
            dataset.finalize()
    merged_provenance = {**camera_provenance, **provenance}
    write_json(destination / "meta" / "kuavo_source.json", {
        **merged_provenance,
        "task": task,
        "trimmed_head_frames": {"start": trimmed[0], "end": trimmed[1]},
        "source_frame_range": [indices[0], indices[-1]],
    })


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_groot(source, destination, converter):
    if not converter.is_file() or sha256(converter.read_bytes()).hexdigest() != NVIDIA_CONVERTER_SHA:
        raise ExportError("缺少已核验的 NVIDIA 转换器，请按训练台手册安装")
    if not shutil.which("ffmpeg"):
        raise ExportError("GR00T 导出需要可用的 ffmpeg")
    # 官方转换器在原路径生成 v2.1。先复制到隔离目录，保留平台的 v3 原件。
    with TemporaryDirectory(dir=destination.parent, prefix=".groot-") as work:
        work = Path(work)
        copy = work / "dataset"
        shutil.copytree(source, copy)
        result = subprocess.run(
            [sys.executable, str(converter), "--repo-id", copy.name, "--root", str(work)],
            env={**os.environ, "HF_HUB_OFFLINE": "1"}, capture_output=True, text=True, timeout=1800,
        )
        if result.returncode:
            raise ExportError("NVIDIA 转换失败：" + result.stderr[-2500:].strip())
        modality = {
            "state": {name: {"start": start, "end": end} for name, (start, end) in PARTS.items()},
            "action": {name: {"start": start, "end": end} for name, (start, end) in PARTS.items()},
            "video": {camera: {"original_key": image_key(camera)} for camera in CAMERA_KEYS},
            "annotation": {LANGUAGE_KEY: {"original_key": "task_index"}},
        }
        write_json(copy / "meta" / "modality.json", modality)
        provenance = source / "meta" / "kuavo_source.json"
        if provenance.is_file():
            shutil.copy2(provenance, copy / "meta" / provenance.name)
        copy.rename(destination)
