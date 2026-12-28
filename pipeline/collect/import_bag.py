"""把值守录到的 bag 建成录制索引，并按起停时刻写好第一版分段。由 watch.py 作为子进程运行。"""

from __future__ import annotations

import json
from pathlib import Path
import sys

from pipeline.collect import label, segments
from web import episodes

CAMERA_NAMES = {"head_cam_h": "头部相机", "wrist_cam_l": "左腕相机", "wrist_cam_r": "右腕相机"}
LEAD_LIMIT_MS = 50


def timing_warnings(episode):
    """RealSense 偶尔把图像时间戳估快，导入按收到时刻配对所以不受影响，但要让人知道。"""
    found = []
    for key, camera in ((episode.get("camera_timing") or {}).get("cameras") or {}).items():
        arrival = (camera.get("metadata") or {}).get("arrival_minus_header") or {}
        lead = -(arrival.get("median_ms") or 0)
        if lead > LEAD_LIMIT_MS:
            found.append(f"{CAMERA_NAMES[key]}的时间戳比实际收图快 {lead:.0f} 毫秒，已按收图时刻对齐")
    return found


def draft(root, episode, request):
    """值守时记下的每次尝试各成一段，起止贴到手臂实际动起来和停下来的时刻。"""
    recording = label.Recording(root, episode["id"])
    try:
        if not recording.times:
            return []
        low, items = recording.times[0], []
        for item in request["tries"]:
            begin, end = ((stamp - int(episode["start_ns"])) / 1e9 for stamp in item["marks"])
            high = recording.times[-1]
            begin, end = label.snap(recording, max(begin, low), min(end, high), low, high)
            if end - begin >= segments.MIN_SECONDS:
                items.append({"start_s": begin, "end_s": end, "task": request["task"], "outcome": item["outcome"],
                              "note": item["reason"],
                              "issues": ["中间缺画面或指令，导出时会跳过"] if recording.broken(begin, end) else []})
                low = end
        return items
    finally:
        recording.db.close()


def load(request):
    root, inbox = Path(request["root"]), Path(request["inbox"]).resolve()
    episode, _ = episodes.import_bag(
        root, inbox, request["file"], request["task"], request["camera_profile"], request["hand_profile"])
    if segments.load(root, episode["id"]) is None:
        segments.save(root, episode["id"], episode["duration_s"], draft(root, episode, request), status="draft",
                      labeled_by={"model": request["model"], "step": "录制时判断"})
    problems = [*episode["quality_errors"], *timing_warnings(episode)]
    return {"episode_id": episode["id"], "quality": episode["quality"], "problems": problems}


def main():
    try:
        print(json.dumps(load(json.load(sys.stdin)), ensure_ascii=False))
    except Exception as exc:  # 交给值守进程显示，bag 已经在本机
        print(json.dumps({"error": str(exc) or type(exc).__name__}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
