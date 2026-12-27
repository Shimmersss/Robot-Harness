"""录制导入和回放索引。原始 bag 由导入目录保管。"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from pipeline.convert.bag_episode import (
    CAMERA_KEYS,
    CAMERA_PROFILES,
    DEFAULT_CAMERA_PROFILE,
    DEFAULT_HAND_PROFILE,
    HAND_PROFILES,
    JOINT_NAMES,
    InvalidBag,
    read_episode,
    resolve_camera_profile,
    resolve_hand_profile,
)
from pipeline.convert.provenance import original_digest
from pipeline.convert.sampling import STAGES, SamplingError, diagnose, keyframe_rgb, sample

SCHEMA = """
CREATE TABLE episode (metadata TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'unreviewed');
CREATE TABLE frames (
    id INTEGER PRIMARY KEY, stamp_ns INTEGER NOT NULL,
    head INTEGER NOT NULL, left_wrist INTEGER NOT NULL, right_wrist INTEGER NOT NULL,
    state TEXT NOT NULL, action TEXT NOT NULL
);
CREATE TABLE images (
    camera TEXT NOT NULL, id INTEGER NOT NULL, mime TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY (camera, id)
) WITHOUT ROWID;
"""
OUTCOMES = ("unreviewed", "success", "failure")


class EpisodeNotFound(ValueError):
    pass


def source_bag(inbox, name):
    inbox = Path(inbox).resolve()
    if not isinstance(name, str) or not name.endswith(".bag"):
        raise InvalidBag("请选择已保存的 .bag")
    relative = Path(name)
    path = (inbox / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(inbox) or path.suffix != ".bag" or not path.is_file():
        raise InvalidBag("请选择导入目录内存在的 .bag")
    return path


def snapshot(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def bag_digest(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def episode_path(root, episode_id):
    if not isinstance(episode_id, str) or not re.fullmatch(r"[a-f0-9]{64}", episode_id):
        raise EpisodeNotFound("演示编号无效")
    path = Path(root).resolve() / f"{episode_id}.sqlite3"
    if not path.is_file():
        raise EpisodeNotFound("演示不存在")
    return path


def connect(path, mode="ro"):
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)


def episode_key(raw_sha256, camera_profile=DEFAULT_CAMERA_PROFILE, hand_profile=DEFAULT_HAND_PROFILE):
    profile, _ = resolve_camera_profile(camera_profile)
    h_profile, _ = resolve_hand_profile(hand_profile)
    if profile == DEFAULT_CAMERA_PROFILE and h_profile == DEFAULT_HAND_PROFILE:
        return raw_sha256
    parts = [raw_sha256]
    if profile != DEFAULT_CAMERA_PROFILE:
        parts.append(f"camera_profile={profile}")
    if h_profile != DEFAULT_HAND_PROFILE:
        parts.append(f"hand_profile={h_profile}")
    return hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()


def metadata(db):
    raw, outcome = db.execute("SELECT metadata, outcome FROM episode").fetchone()
    data = json.loads(raw)
    profile = data.get("camera_profile") or DEFAULT_CAMERA_PROFILE
    topics = data.get("camera_topics") or dict(
        CAMERA_PROFILES.get(profile, CAMERA_PROFILES[DEFAULT_CAMERA_PROFILE])
    )
    h_profile = data.get("hand_profile") or DEFAULT_HAND_PROFILE
    hand_mapping = data.get("hand_mapping") or dict(
        HAND_PROFILES.get(h_profile, HAND_PROFILES[DEFAULT_HAND_PROFILE])
    )
    bag_sha = original_digest(data)
    return {
        **data,
        "bag_sha256": bag_sha,
        "camera_profile": profile,
        "camera_topics": topics,
        "hand_profile": h_profile,
        "hand_mapping": hand_mapping,
        "outcome": outcome,
        "annotations": data.get("annotations", {}),
        "mapping_defaults": [key for key in ("camera_profile", "hand_profile") if not data.get(key)],
    }


def get_episode(root, episode_id):
    with closing(connect(episode_path(root, episode_id))) as db:
        return metadata(db)


def list_episodes(root):
    root = Path(root).resolve()
    episodes = [get_episode(root, path.stem) for path in root.glob("*.sqlite3")]
    return sorted(episodes, key=lambda item: int(item["start_ns"]), reverse=True)


def list_bags(inbox):
    inbox = Path(inbox).resolve()
    bags = []
    for path in sorted(inbox.rglob("*.bag")):
        name = str(path.relative_to(inbox))
        try:
            source = source_bag(inbox, name)
            bags.append({"file": name, "bytes": source.stat().st_size})
        except (InvalidBag, FileNotFoundError):
            continue
    return bags


def upload_bag(inbox, name, length, stream):
    inbox = Path(inbox).resolve()
    if (not name or len(name.encode("utf-8")) > 255 or any(ord(c) < 32 for c in name)
            or Path(name).name != name or "\\" in name or not name.endswith(".bag")):
        raise InvalidBag("请选择 .bag 文件")
    header = b"#ROSBAG V2.0\n"
    if length <= len(header):
        raise InvalidBag("上传文件为空或不是 ROS1 bag")
    inbox.mkdir(parents=True, exist_ok=True)
    if length > shutil.disk_usage(inbox).free:
        raise InvalidBag("导入目录所在磁盘没有足够空间")
    with tempfile.TemporaryDirectory(dir=inbox, prefix=".upload-") as stage:
        pending = Path(stage) / "upload.part"
        digest = hashlib.sha256()
        with pending.open("wb") as out:
            first = stream.read(len(header))
            if first != header:
                raise InvalidBag("文件不是 ROS1 bag")
            out.write(first)
            digest.update(first)
            remaining = length - len(first)
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise InvalidBag("上传中断，请重试")
                out.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
        target = inbox / "uploads" / digest.hexdigest() / name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(pending, target)
        except FileExistsError:
            pass
    return str(target.relative_to(inbox))


def import_bag(
    root,
    inbox,
    name,
    task,
    camera_profile=DEFAULT_CAMERA_PROFILE,
    hand_profile=DEFAULT_HAND_PROFILE,
):
    inbox = Path(inbox).resolve()
    root = Path(root).resolve()
    path = source_bag(inbox, name)
    if not isinstance(task, str) or not task.strip() or len(task) > 500:
        raise InvalidBag("请输入任务描述（1 到 500 字符）")
    task = task.strip()
    profile, camera_topics = resolve_camera_profile(camera_profile)
    h_profile, hand_mapping = resolve_hand_profile(hand_profile)
    initial = snapshot(path)
    with path.open("rb") as source:
        raw_sha256 = bag_digest(source)
    if snapshot(path) != initial:
        raise InvalidBag("bag 在读取时发生变化，请等保存完成后重试")
    episode_id = episode_key(raw_sha256, profile, h_profile)
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{episode_id}.sqlite3"
    created = False
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root, prefix=".import-") as staging:
            pending = Path(staging) / "episode.sqlite3"
            with closing(sqlite3.connect(pending)) as db, db:
                db.executescript(SCHEMA)
                entry = read_episode(path, db, camera_profile=profile, hand_profile=h_profile)
                if snapshot(path) != initial:
                    raise InvalidBag("bag 在导入时发生变化，请重试")
                entry["sampling"] = sampling_summary(db)
                entry.update(
                    id=episode_id,
                    bag_sha256=raw_sha256,
                    camera_profile=profile,
                    camera_topics=camera_topics,
                    hand_profile=h_profile,
                    hand_mapping=hand_mapping,
                    file=str(path.relative_to(inbox)),
                    bytes=initial[2],
                    task=task,
                    cameras=list(CAMERA_KEYS),
                    joints=JOINT_NAMES,
                )
                db.execute("INSERT INTO episode (metadata) VALUES (?)", (json.dumps(entry),))
            try:
                os.link(pending, target)
                created = True
            except FileExistsError:
                pass  # 同一 bag + 映射配置已由另一个请求导入
    result = get_episode(root, episode_id)
    if result["camera_profile"] != profile or result["camera_topics"] != camera_topics:
        raise InvalidBag(
            f"已有索引的相机映射为 {result['camera_profile']}，与请求的 {profile} 不一致"
        )
    if result["hand_profile"] != h_profile or result["hand_mapping"] != hand_mapping:
        raise InvalidBag(
            f"已有索引的灵巧手映射为 {result['hand_profile']}，与请求的 {h_profile} 不一致"
        )
    if result["task"] != task:
        raise InvalidBag("该 bag 已导入，任务描述为：" + result["task"])
    return result, created


def sampling_summary(db):
    try:
        return {key: value for key, value in sample(db).report.items() if key != "events"}
    except SamplingError as exc:
        return {"ready": False, "reason": str(exc)}


def analyze_episode(root, episode_id):
    """旧版只读索引也能重新预检。回放和预检均无需重新打开原包。"""
    with closing(connect(episode_path(root, episode_id))) as db:
        info = metadata(db)
        try:
            plan = sample(db)
            report = diagnose(plan, info)
            report["rgb"] = keyframe_rgb(db, plan, info, report["candidates"])
            return report
        except SamplingError as exc:
            raise InvalidBag(str(exc)) from exc


def _annotations(value, frame_count):
    allowed = {
        "split": ("H-train", "H-eval", "A-set", "trial"),
        "position": tuple(f"P{i}" for i in range(1, 10)) + tuple(f"E{i}" for i in range(1, 5)),
        "arm": ("left", "right", "both"),
        "angle": (0, 15, 30),
        "full_reach": (True, False),
        "head_export_rotation_degrees": (0, 180),
    }
    texts = ("session_id", "calibration_id", "failure_reason")
    if not isinstance(value, dict) or value.keys() - {*allowed, *texts, "markers"}:
        raise InvalidBag("无法识别的标注字段")
    checked = {}
    for key, item in value.items():
        if item is None or item == "":
            continue
        if key in allowed:
            if type(item) is not type(allowed[key][0]) or item not in allowed[key]:
                raise InvalidBag(f"标注 {key} 取值无效")
            checked[key] = item
        elif key in texts:
            if not isinstance(item, str) or len(item) > 160 or any(ord(c) < 32 for c in item):
                raise InvalidBag(f"标注 {key} 需为 160 字以内的单行文本")
            if item.strip():
                checked[key] = item.strip()
        elif key == "markers":
            if not isinstance(item, dict) or item.keys() - set(STAGES):
                raise InvalidBag("无法识别的阶段标记")
            ordered = [item[k] for k in STAGES if k in item]
            if any(type(i) is not int or not 0 <= i < frame_count for i in ordered):
                raise InvalidBag("阶段帧号超出当前录制")
            if ordered != sorted(set(ordered)):
                raise InvalidBag("阶段帧号须依伸手、闭手、到盒口、松手的顺序严格递增")
            checked[key] = item
    return checked


def review_episode(root, episode_id, outcome, annotations=None):
    if outcome not in OUTCOMES:
        raise InvalidBag("outcome 必须是 unreviewed、success 或 failure")
    with closing(connect(episode_path(root, episode_id), "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        info = json.loads(db.execute("SELECT metadata FROM episode").fetchone()[0])
        if annotations is not None:
            info["annotations"] = _annotations(annotations, info["frame_count"])
        if "sampling" not in info:
            info["sampling"] = sampling_summary(db)
        db.execute("UPDATE episode SET outcome = ?, metadata = ?", (outcome, json.dumps(info)))
        return metadata(db)


def read_frames(root, episode_id, offset, limit):
    with closing(connect(episode_path(root, episode_id))) as db:
        rows = db.execute(
            "SELECT id, stamp_ns, state, action FROM frames WHERE id >= ? ORDER BY id LIMIT ?",
            (offset, limit),
        )
        return [
            {"index": frame, "time_s": stamp / 1e9, "state": json.loads(state), "action": json.loads(action)}
            for frame, stamp, state, action in rows
        ]


def read_image(root, episode_id, frame, camera):
    columns = dict(zip(CAMERA_KEYS, ("head", "left_wrist", "right_wrist")))
    if camera not in columns:
        raise InvalidBag("未知的相机")
    with closing(connect(episode_path(root, episode_id))) as db:
        result = db.execute(
            f"SELECT mime, payload FROM images WHERE camera = ? AND id = (SELECT {columns[camera]} FROM frames WHERE id = ?)",
            (camera, frame),
        ).fetchone()
    if result is None:
        raise EpisodeNotFound("图像帧不存在")
    return result
