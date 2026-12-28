"""把确认过的分段写成一个多条演示的 LeRobot v3 数据集，可同时转 GR00T v2.1。

每段一条演示，各带自己的任务句。选帧、来源记录和视频格式与网页批量导出共用，这里只多了多任务和模型标签。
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
from pipeline.convert.bag_episode import FPS, JOINT_NAMES
from pipeline.convert.export_dataset import (
    PARTS, ExportError, decode_images, read_episode_camera_provenance, write_groot, write_json,
)
from pipeline.convert.provenance import clip_metadata
from pipeline.convert.sampling import SamplingError, sample
from pipeline.eval.archive import source_origins
from web import episodes

# 同一数据集必须一致的来源字段，部署端直接读取。
SAME = ("schema_version", "fps", "camera_profile", "camera_topics", "hand_profile", "hand_mapping",
        "hand_channel_mapping", "units", "action_representation")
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


def segment_plan(db, segment):
    """按秒定位这一段的首尾对齐帧，选帧规则和网页批量导出相同。中间缺帧会抛 ExportError。"""
    stamps = [row[0] for row in db.execute("SELECT stamp_ns FROM frames ORDER BY id")]
    begin = bisect_left(stamps, round(segment["start_s"] * 1e9))
    end = bisect_right(stamps, round(segment["end_s"] * 1e9)) - 1
    if end - begin < FPS:
        raise ExportError("可用画面不足 1 秒")
    try:
        plan = sample(db, begin, end)
        plan.require_complete()
    except SamplingError as exc:
        raise ExportError(str(exc)) from exc
    return plan


def write_dataset(root, items, destination, name, head_rotation=HEAD_ROTATION, runs=None, progress=lambda done, text: None):
    """写 LeRobot v3，返回 (写入的分段说明, 跳过的分段说明)。"""
    import numpy as np
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = source = shapes = None
    written, skipped, low, high = [], [], [], []
    origins = source_origins(runs)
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
                    plan = segment_plan(db, segment)
                except ExportError as exc:
                    skipped.append({**place, "reason": str(exc)})
                    continue
                if info["bag_sha256"] in origins and origins[info["bag_sha256"]] is None:
                    raise ExportError("清洗清单对这段录制的原包或区间记录有冲突")
                failed = segment["outcome"] == "failure"
                review = {"outcome": segment["outcome"] if segment["outcome"] != "unsure" else "unreviewed",
                          "failure_reason": segment.get("note", "") if failed else ""}
                clip = clip_metadata(info, plan, review, origins.get(info["bag_sha256"]))
                for index in plan.indices:
                    images = decode_images(db, plan.rows[index], head_rotation)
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
                        # 每段独立一个视频文件。转 GR00T 时靠它核对时间轴，避免首帧晚一帧。
                        dataset.meta.info["video_files_size_in_mb"] = 0
                    elif {key: value.shape for key, value in images.items()} != shapes:
                        raise ExportError("选中的录制画面尺寸不一致，请分开导出")
                    dataset.add_frame({"task": segment["task"], "observation.state": plan.state[index],
                                       "action": plan.action[index], **images})
                dataset.save_episode()
            arms = plan.action[plan.indices][:, [*range(*PARTS["left_arm"]), *range(*PARTS["right_arm"])]]
            low.append(arms.min(axis=0))
            high.append(arms.max(axis=0))
            written.append({
                **clip, "head_export_rotation_degrees": head_rotation, "episode_index": len(written),
                "task": segment["task"], "operating_hand": segment["hand"] or None, "segment_outcome": segment["outcome"],
                **place, "confirmed": record["status"] == "confirmed",
                "labeled_by": (record.get("labeled_by") or {}).get("model"), "issues": segment.get("issues", []),
            })
            progress(position + 1, f"已写入 {len(written)} 条演示")
    finally:
        if dataset is not None:
            dataset.finalize()
    if not written:
        raise ExportError("没有可导出的分段：" + (skipped[0]["reason"] if skipped else "没有符合条件的分段"))
    write_json(destination / "meta" / "kuavo_source.json", {
        # 部署端只取一句任务，多任务数据集以演示数最多的为准，推理时按需要替换。
        "task": Counter(item["task"] for item in written).most_common(1)[0][0],
        "tasks": sorted({item["task"] for item in written}),
        **source, "head_export_rotation_degrees": head_rotation,
        "video_layout": "full_mp4_per_episode",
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
        written, skipped = write_dataset(root, items, pending[0], name, config["head_rotation"], config.get("runs"),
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
