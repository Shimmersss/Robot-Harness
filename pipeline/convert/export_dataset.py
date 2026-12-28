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
# 手压成 1 维后的 16 维布局：左臂 7、左手开合 1、右臂 7、右手开合 1。分组名不变，GR00T 配置可直接复用。
GRIP_PARTS = {"left_arm": (0, 7), "left_hand": (7, 8), "right_arm": (8, 15), "right_hand": (15, 16)}
LAYOUTS = {26: PARTS, 16: GRIP_PARTS}
GRIP_NAMES = [
    name
    for side in ("left", "right")
    for name in (*(f"{side}_arm_{joint}" for joint in range(1, 8)), f"{side}_hand_grip")
]
# 每只手 6 维的顺序是拇指、拇指辅助、食指、中指、无名指、小指。手柄遥操时五指随扳机同步开合，
# 拇指辅助（拇指旋转）由 X/A 感应面单独控制，所以开合量取其余五指的平均，拇指辅助另行记录。
FLEX_FINGERS = (0, 2, 3, 4, 5)
THUMB_AUX = 1
VECTOR_COLUMNS = ("observation.state", "action")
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
    return rows, state, action, resample(stamps, begin, end), (begin, len(rows) - 1 - end)


def resample(stamps, begin, end):
    """每个输出时间点取最接近的头部对齐帧，统一成 LeRobot 的固定 15 Hz。"""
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
    return indices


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
    if isinstance(info.get("camera_timing"), dict):
        # 这是原包及导入配对的统计，不能冒充裁去首尾、重采样后的逐帧指标。
        out["bag_camera_timing"] = info["camera_timing"]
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


def parts_for(dim):
    if dim not in LAYOUTS:
        raise ExportError(f"不支持 {dim} 维的状态和动作，只支持 26 维或手压成 1 维后的 16 维")
    return LAYOUTS[dim]


def vector_dim(info):
    shapes = {tuple(info["features"][column]["shape"]) for column in VECTOR_COLUMNS}
    if len(shapes) != 1 or len(next(iter(shapes))) != 1:
        raise ExportError("状态和动作的维度不一致")
    return next(iter(shapes))[0]


def reduce_hands(vectors):
    """26 维 → 16 维：手臂原样保留，每只手取五指（不含拇指辅助）的平均开合量。"""
    import numpy as np

    vectors = np.asarray(vectors, dtype=np.float32)
    left, right = vectors[:, 7:13], vectors[:, 20:26]
    return np.concatenate((
        vectors[:, :7], left[:, FLEX_FINGERS].mean(axis=1, keepdims=True),
        vectors[:, 13:20], right[:, FLEX_FINGERS].mean(axis=1, keepdims=True),
    ), axis=1).astype(np.float32)


def thumb_aux_summary(action):
    """部署时把 1 维开合量还原成 6 维要用到的拇指辅助取值。"""
    import numpy as np

    summary = {}
    for hand, (start, _) in (("left_hand", PARTS["left_hand"]), ("right_hand", PARTS["right_hand"])):
        values = action[:, start + THUMB_AUX]
        median = float(np.median(values))
        summary[hand] = {
            "action_median": round(median, 4),
            "action_min": round(float(values.min()), 4),
            "action_max": round(float(values.max()), 4),
            "frames_off_median": int(np.count_nonzero(np.abs(values - median) > 0.01)),
        }
    return summary


def write_grip(source, destination):
    """由 26 维的 LeRobot v3 数据集派生手压成 1 维的 16 维版本。视频和任务表原样复制。"""
    import datasets
    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    from lerobot.datasets.compute_stats import aggregate_stats, get_feature_stats
    from lerobot.datasets.utils import get_hf_features_from_features, write_stats

    info = json.loads((source / "meta" / "info.json").read_text(encoding="utf-8"))
    if info.get("codebase_version") != "v3.0":
        raise ExportError("请选择 LeRobot v3 数据集")
    if vector_dim(info) != 26:
        raise ExportError("只能从 26 维的数据集压缩手部维度")
    shutil.copytree(source, destination)

    features = info["features"]
    for column in VECTOR_COLUMNS:
        features[column]["shape"] = [16]
        features[column]["names"] = list(GRIP_NAMES)
    hf_features = get_hf_features_from_features({
        key: {**value, "shape": tuple(value["shape"])} for key, value in features.items()
    })

    reduced = {column: {} for column in VECTOR_COLUMNS}
    raw_actions = []
    for path in sorted((destination / "data").rglob("*.parquet")):
        frame = pq.read_table(path).to_pandas()
        for column in VECTOR_COLUMNS:
            original = np.stack(frame[column].to_numpy())
            if original.shape[1] != 26:
                raise ExportError(f"{path.name} 的 {column} 不是 26 维")
            if column == "action":
                raw_actions.append(original)
            values = reduce_hands(original)
            frame[column] = list(values)
            reduced[column].update(zip(frame["index"].tolist(), values))
        table = datasets.Dataset.from_pandas(frame, features=hf_features, preserve_index=False)
        pq.write_table(table.with_format("arrow")[:], path, compression="snappy")

    # 每条演示和整个数据集的状态、动作统计量按新维度重算，其余特征的统计量不变。
    episode_stats = []
    for path in sorted((destination / "meta" / "episodes").rglob("*.parquet")):
        table = pq.read_table(path)
        rows = table.to_pylist()
        updated = {}
        for row in rows:
            stats = {}
            for column in VECTOR_COLUMNS:
                values = np.stack([reduced[column][i] for i in range(row["dataset_from_index"], row["dataset_to_index"])])
                stats[column] = get_feature_stats(values, axis=0, keepdims=False)
                for key, value in stats[column].items():
                    updated.setdefault(f"stats/{column}/{key}", []).append(value.tolist())
            episode_stats.append(stats)
        for name, values in updated.items():
            field = table.schema.field(name)
            table = table.set_column(table.schema.get_field_index(name), field, pa.array(values, type=field.type))
        pq.write_table(table, path, compression="snappy")

    stats = json.loads((destination / "meta" / "stats.json").read_text(encoding="utf-8"))
    stats.update(aggregate_stats(episode_stats))
    write_stats(stats, destination)
    write_json(destination / "meta" / "info.json", info)

    provenance_file = destination / "meta" / "kuavo_source.json"
    provenance = json.loads(provenance_file.read_text(encoding="utf-8")) if provenance_file.is_file() else {}
    provenance["hand_reduction"] = {
        "source_dataset": source.name,
        "layout": {name: list(span) for name, span in GRIP_PARTS.items()},
        "grip": "每只手取拇指、食指、中指、无名指、小指五个通道的平均值，0 张开、1 握紧",
        "dropped": "拇指辅助（每只手第 2 个通道）",
        "thumb_aux": thumb_aux_summary(np.concatenate(raw_actions)),
        "deploy_expand": "部署时五指都取开合量，拇指辅助取 thumb_aux 的 action_median",
    }
    write_json(provenance_file, provenance)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_groot(source, destination, converter):
    if not converter.is_file() or sha256(converter.read_bytes()).hexdigest() != NVIDIA_CONVERTER_SHA:
        raise ExportError("缺少已核验的 NVIDIA 转换器，请按训练台手册安装")
    if not shutil.which("ffmpeg"):
        raise ExportError("GR00T 导出需要可用的 ffmpeg")
    parts = parts_for(vector_dim(json.loads((source / "meta" / "info.json").read_text(encoding="utf-8"))))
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
            "state": {name: {"start": start, "end": end} for name, (start, end) in parts.items()},
            "action": {name: {"start": start, "end": end} for name, (start, end) in parts.items()},
            "video": {camera: {"original_key": image_key(camera)} for camera in CAMERA_KEYS},
            "annotation": {LANGUAGE_KEY: {"original_key": "task_index"}},
        }
        write_json(copy / "meta" / "modality.json", modality)
        provenance = source / "meta" / "kuavo_source.json"
        if provenance.is_file():
            shutil.copy2(provenance, copy / "meta" / provenance.name)
        copy.rename(destination)
