"""用 NVIDIA ASPIRE 的 RunRecorder 记录 Kuavo ROS1 Bag 的离线观测。"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from pipeline.convert.bag_episode import CAMERA_KEYS, FPS, JOINT_NAMES, InvalidBag, read_episode
from web.episodes import SCHEMA, bag_digest, import_bag, snapshot
from web.replay_diagnostics import analyze


def record_replay(bag, output, language, requested_frames):
    from cap_harness.artifacts import RunRecorder
    from cap_harness.contracts import TaskContext

    initial = snapshot(bag)
    with bag.open("rb") as stream:
        digest = bag_digest(stream)

    # SQLite 的空文件名创建临时库，连接关闭时自动删除。
    with closing(sqlite3.connect("")) as db:
        db.executescript(SCHEMA)
        info = read_episode(bag, db)
        if info["quality"] != "passed":
            raise InvalidBag("录制连续性检查未通过：" + "；".join(info["quality_errors"]))
        count = info["frame_count"]
        frames = sorted(set(requested_frames or (0, count // 2, count - 1)))
        if frames[0] < 0 or frames[-1] >= count:
            raise ValueError(f"帧号必须在 0 到 {count - 1} 之间")

        timeline = db.execute("SELECT stamp_ns, head FROM frames ORDER BY id").fetchall()
        diagnostics = analyze(bag, timeline, int(info["start_ns"]))
        if snapshot(bag) != initial:
            raise InvalidBag("Bag 在读取时发生变化，请使用已保存的录制")

        task = TaskContext(
            suite="kuavo-bag", task_id=0, task_name="recorded-demonstration",
            language=language, family="offline-replay",
        )
        recorder = RunRecorder(
            output_root=output, benchmark="kuavo", suite=task.suite, task_id=task.task_id,
            task_name=task.task_name, seed=0, max_steps=0, control_frequency_hz=FPS,
            capture_videos=False, init_mode="recorded_bag",
        )
        try:
            recorder.serializer.dump(recorder.root / "episode/replay.json", {
                "task": task,
                "source": {"file": bag.name, "sha256": digest},
                "recording": info,
                "sampled_frames": frames,
                "state_action_order": JOINT_NAMES,
                "geometry": "unavailable_in_rgb_replay",
                "motor_samples": diagnostics["motor_samples"],
                "recording_events": diagnostics["events"],
            })
            for frame in frames:
                row = db.execute(
                    "SELECT stamp_ns, head, left_wrist, right_wrist, state, action FROM frames WHERE id = ?",
                    (frame,),
                ).fetchone()
                stamp, *camera_indices, state, action = row
                with recorder.span("read_bag_frame", category="observation", inputs={"frame": frame}) as span:
                    images = {}
                    for camera, image_id in zip(CAMERA_KEYS, camera_indices):
                        mime, payload = db.execute(
                            "SELECT mime, payload FROM images WHERE camera = ? AND id = ?",
                            (camera, image_id),
                        ).fetchone()
                        extension = {"image/jpeg": "jpg", "image/png": "png"}[mime]
                        path = Path("media/keyframes") / f"{frame:06d}-{camera}.{extension}"
                        (recorder.root / path).write_bytes(payload)
                        images[camera] = {"path": path.as_posix(), "source_index": image_id}
                    span.output({
                        "frame": frame,
                        "time_s": stamp / 1e9,
                        "images": images,
                        "joint_pose_rad": diagnostics["poses"][frame],
                        "observed_state": json.loads(state),
                        "recorded_action": json.loads(action),
                    })
            recorder.finalize(
                program_ok=True, task_success=None, termination_reason="program_completed",
                program_result={"mode": "offline_replay", "frames": len(frames)},
            )
        except BaseException as exc:
            recorder.close_incomplete(exc)
            raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bag", type=Path, help="已保存的 ROS1 Bag")
    parser.add_argument("--task", required=True, help="录制的任务描述")
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/replay"))
    parser.add_argument("--review-root", type=Path, help="同时建立网页回放索引")
    parser.add_argument("--frame", type=int, action="append", help="对齐帧号，可重复指定。默认首、中、尾")
    args = parser.parse_args()
    if args.bag.suffix != ".bag" or not args.bag.is_file():
        parser.error("请提供已保存的 .bag 文件")
    if not args.task.strip():
        parser.error("任务描述不能为空")
    try:
        bag = args.bag.resolve()
        result = record_replay(bag, args.output, args.task, args.frame)
        if args.review_root:
            import_bag(args.review_root.resolve(), bag.parent, bag.name, args.task)
        print(result)
    except (ImportError, OSError, ValueError) as exc:
        parser.exit(1, f"离线回放失败：{exc}\n")


if __name__ == "__main__":
    main()
