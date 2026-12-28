"""把确认过的分段写成一个多条演示的 LeRobot v3 数据集，可同时转 GR00T v2.1。

每段一条演示，各带自己的任务句。26 维状态和动作、15 Hz 重采样、视频编码都沿用 export_dataset。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import signal
import sqlite3
import sys
from tempfile import TemporaryDirectory

from pipeline.collect import segments
from pipeline.collect.frames import HEAD_ROTATION
from pipeline.collect.runtime import Job
from pipeline.convert.bag_episode import CAMERA_KEYS, FPS, JOINT_NAMES
from pipeline.convert.export_dataset import (
    PARTS, ExportError, decode_images, image_key, read_episode_camera_provenance, resample, write_groot, write_json,
)
from web import episodes

SAME = ("camera_profile", "camera_topics", "hand_profile", "hand_mapping")
# 物理左右手各对应 /dexhand/state 的哪 6 路、指令写哪个字段。部署端直接读这一项。
CHANNELS = {
    "left": {"feedback_indices": [0, 6], "command_field": "left_hand_position"},
    "right": {"feedback_indices": [6, 12], "command_field": "right_hand_position"},
}
ENVELOPE_MARGIN = 0.2  # 与现役方块入盒映射一致


def chosen(root, selection, outcomes, confirmed_only):
    """列出要导出的分段。没确认的草稿默认不导出。"""
    items = []
    for episode_id in selection:
        record = segments.load(root, episode_id)
        if not record or confirmed_only and record["status"] != "confirmed":
            continue
        items += [(episode_id, number, segment, record) for number, segment in enumerate(record["segments"])
                  if segment["outcome"] in outcomes]
    return items


def segment_rows(db, segment):
    """取出这一段的对齐帧，按 15 Hz 重采样。中间缺帧会抛 ExportError。"""
    rows = db.execute(
        "SELECT id, stamp_ns, head, left_wrist, right_wrist, state, action FROM frames ORDER BY id").fetchall()
    stamps = [row[1] for row in rows]
    begin = bisect_left(stamps, round(segment["start_s"] * 1e9))
    end = bisect_right(stamps, round(segment["end_s"] * 1e9)) - 1
    if end - begin < FPS:
        raise ExportError("可用画面不足 1 秒")
    return rows, resample(stamps, begin, end)


def write_dataset(root, items, destination, name, head_rotation=HEAD_ROTATION, progress=lambda done, text: None):
    """写 LeRobot v3，返回 (写入的分段说明, 跳过的分段说明)。"""
    import numpy as np
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = source = shapes = None
    written, skipped, low, high = [], [], [], []
    try:
        for position, (episode_id, number, segment, record) in enumerate(items):
            info = episodes.get_episode(root, episode_id)
            place = {"source_episode_id": episode_id, "segment": number, **{k: segment[k] for k in ("start_s", "end_s")}}
            with closing(sqlite3.connect(f"{episodes.episode_path(root, episode_id).resolve().as_uri()}?mode=ro", uri=True)) as db:
                mapping = {key: read_episode_camera_provenance(db)[key] for key in SAME}
                if source is not None and mapping != source:
                    raise ExportError("选中的录制用了不同的相机或灵巧手映射，请分开导出")
                source = mapping
                try:
                    rows, indices = segment_rows(db, segment)
                except ExportError as exc:
                    skipped.append({**place, "reason": str(exc)})
                    continue
                actions = []
                for index in indices:
                    row = rows[index]
                    images = decode_images(db, row)
                    if head_rotation:
                        key = image_key(CAMERA_KEYS[0])
                        images[key] = np.ascontiguousarray(np.rot90(images[key], head_rotation // 90))
                    if dataset is None:
                        shapes = {key: value.shape for key, value in images.items()}
                        vector = {"dtype": "float32", "shape": (len(JOINT_NAMES),), "names": JOINT_NAMES}
                        dataset = LeRobotDataset.create(
                            repo_id=f"local/{name}", root=destination, fps=FPS, robot_type="kuavo_4_pro",
                            features={"observation.state": vector, "action": dict(vector), **{
                                key: {"dtype": "video", "shape": shape, "names": ["height", "width", "channels"]}
                                for key, shape in shapes.items()}},
                            vcodec="h264", streaming_encoding=True, encoder_threads=2,
                        )
                    elif {key: value.shape for key, value in images.items()} != shapes:
                        raise ExportError("选中的录制画面尺寸不一致，请分开导出")
                    state, action = (np.array(json.loads(row[i]), dtype=np.float32) for i in (5, 6))
                    actions.append(action)
                    dataset.add_frame({"task": segment["task"], "observation.state": state, "action": action, **images})
                dataset.save_episode()
            arms = np.array(actions)[:, [*range(*PARTS["left_arm"]), *range(*PARTS["right_arm"])]]
            low.append(arms.min(axis=0))
            high.append(arms.max(axis=0))
            written.append({
                "episode_index": len(written), "task": segment["task"], "outcome": segment["outcome"],
                "hand": segment["hand"], "frames": len(indices), **place,
                "bag_sha256": info["bag_sha256"], "bag_file": info["file"], "confirmed": record["status"] == "confirmed",
                "labeled_by": (record.get("labeled_by") or {}).get("model"), "issues": segment.get("issues", []),
            })
            progress(position + 1, f"已写入 {len(written)} 条演示")
    finally:
        if dataset is not None:
            dataset.finalize()
    if not written:
        raise ExportError("没有可导出的分段：" + (skipped[0]["reason"] if skipped else "没有符合条件的分段"))
    hands = source["hand_mapping"]
    write_json(destination / "meta" / "kuavo_source.json", {
        # 部署端只取一句任务，多任务数据集以演示数最多的为准，推理时按需要替换。
        "task": Counter(item["task"] for item in written).most_common(1)[0][0],
        "tasks": sorted({item["task"] for item in written}),
        **source, "head_export_rotation_degrees": head_rotation,
        "hand_channel_mapping": {f"physical_{side}": CHANNELS[hands[f"{side}_hand"]] for side in ("left", "right")},
        "arm_envelope_rad": {
            "min": np.min(low, axis=0).round(4).tolist(), "max": np.max(high, axis=0).round(4).tolist(),
            "margin_rad": ENVELOPE_MARGIN, "source": "本数据集手臂动作的范围",
        },
        "episodes": written, "skipped": skipped,
    })
    return written, skipped


def run(folder, config):
    from pipeline.convert.inspect_dataset import inspect

    root, datasets, name = Path(config["episodes_root"]), Path(config["datasets"]), config["name"]
    items = chosen(root, config["episodes"], config["outcomes"], config["confirmed_only"])
    job = Job(folder, **config["public"], total=len(items), done=0, message="正在写 LeRobot v3")
    datasets.mkdir(parents=True, exist_ok=True)
    names = [name] + ([f"{name}-groot"] if config["groot"] else [])
    with TemporaryDirectory(dir=datasets, prefix=".export-") as staging:
        pending = [Path(staging) / item for item in names]
        written, skipped = write_dataset(root, items, pending[0], name, config["head_rotation"],
                                         lambda done, text: job.update(done=done, message=text))
        if config["groot"]:
            job.update(message="正在转换 GR00T v2.1")
            write_groot(pending[0], pending[1], Path(config["converter"]))
        job.update(message="正在检查导出的数据")
        report = io.StringIO()
        with redirect_stdout(report):
            for path in pending:
                inspect(path)
        print(report.getvalue(), flush=True)
        for path in pending:
            if (datasets / path.name).exists():
                raise ExportError(f"数据集 {path.name} 已存在，请换一个名称")
        for path in pending:
            path.rename(datasets / path.name)
    frames = sum(item["frames"] for item in written)
    job.update(status="finished", datasets=names, written=len(written), skipped=skipped, frames=frames,
               message=f"{len(written)} 条演示，共 {frames / FPS:.0f} 秒" + (f"，跳过 {len(skipped)} 段" if skipped else ""))


def main():
    folder, config = Path(sys.argv[1]).resolve(), json.load(sys.stdin)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # 停止时也清掉写了一半的临时目录
    try:
        run(folder, config)
    except Exception as exc:
        Job(folder, **config["public"], status="failed", message=str(exc) or type(exc).__name__)
        raise


if __name__ == "__main__":
    main()
