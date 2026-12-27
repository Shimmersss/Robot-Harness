"""采集、转换和部署共用的来源说明。保留历史网页读者需要的简写字段。"""

from pipeline.convert.bag_episode import (
    DEFAULT_CAMERA_PROFILE, DEFAULT_HAND_PROFILE, FPS, resolve_camera_profile, resolve_hand_profile,
)


def original_digest(info):
    # 旧版标准索引使用原包摘要作文件名。其他配置的文件名包含映射选择，不能当作原包摘要。
    if info.get("bag_sha256"):
        return info["bag_sha256"]
    if ((info.get("camera_profile") or DEFAULT_CAMERA_PROFILE) == DEFAULT_CAMERA_PROFILE
            and (info.get("hand_profile") or DEFAULT_HAND_PROFILE) == DEFAULT_HAND_PROFILE):
        return info.get("id")
    return None


def capture_profile(info):
    profile, topics = resolve_camera_profile(info.get("camera_profile", DEFAULT_CAMERA_PROFILE))
    hand, mapping = resolve_hand_profile(info.get("hand_profile", DEFAULT_HAND_PROFILE))
    if (info.get("camera_topics") or topics) != topics or (info.get("hand_mapping") or mapping) != mapping:
        raise ValueError("录制索引的相机或灵巧手配置与实际通道不一致")
    rotation = info.get("annotations", {}).get("head_export_rotation_degrees", 0)
    if type(rotation) is not int or rotation not in (0, 180):
        raise ValueError("头部导出旋转只支持 0° 或 180°")
    out = {
        "schema_version": 2, "fps": FPS, "camera_profile": profile, "camera_topics": topics,
        "hand_profile": hand, "hand_mapping": mapping, "head_export_rotation_degrees": rotation,
        "hand_channel_mapping": {
            "physical_" + side: {
                "feedback_indices": [0, 6] if field == "left" else [6, 12],
                "command_field": field + "_hand_position",
            } for side in ("left", "right") for field in [mapping[side + "_hand"]]
        },
        "units": {"arm": "rad", "hand": "0..1", "time": "s"},
        "action_representation": {"arm": "absolute", "hand": "absolute"},
        "action_sources": info.get("action_sources") or {"arm": "unknown", "hand": "unknown"},
    }
    if isinstance(info.get("camera_timing"), dict):
        out["bag_camera_timing"] = info["camera_timing"]
    out["bag_sha256"] = original_digest(info)
    out["mapping_defaults"] = info.get(
        "mapping_defaults", [key for key in ("camera_profile", "hand_profile") if not info.get(key)]
    )
    return out


def clip_metadata(info, plan, review=None, origin=None):
    """逐帧索引和时戳相对导入包。清洗过的录制另记原包范围，供训练、评测排查同源。"""
    plan.require_complete()
    first, last = plan.indices[0], plan.indices[-1]
    annotations = dict(info.get("annotations", {}))
    recording_reason = annotations.get("failure_reason")
    if review:
        annotations.pop("failure_reason", None)
        if review.get("failure_reason"):
            annotations["failure_reason"] = review["failure_reason"]
    profile = capture_profile(info)
    local_range = [plan.rows[i][1] / 1e9 for i in (first, last)]
    original_range = local_range
    if origin is not None:
        if origin["clip_sha256"] != profile["bag_sha256"]:
            raise ValueError("原包清单与导入录制的摘要不一致")
        # 切点与第一条 ROS 消息存在偏差。切点到第一条消息的偏差最多为总余量，
        # 因而用首尾最宽可能区间，不把切点当精确的第一条消息时戳。
        start, end = origin["start_s"], origin["end_s"]
        slack = end - start - info["duration_s"]
        if slack < -1e-6 or info["duration_s"] < local_range[1]:
            raise ValueError("清洗清单的切片时长与索引不一致，请核对来源")
        original_range = [start + local_range[0], start + local_range[1] + max(0, slack)]
    sampled_markers = {}
    for key, marker in annotations.get("markers", {}).items():
        if first <= marker <= last:
            sampled_markers[key] = min(range(len(plan.indices)), key=lambda i: abs(
                plan.rows[plan.indices[i]][1] - plan.rows[marker][1]
            ))
    collision = len(set(sampled_markers.values())) != len(sampled_markers)
    return {
        **profile, "episode_id": info["id"], "task": info["task"],
        "outcome": review["outcome"] if review else info["outcome"],
        "review_scope": "clip" if review else "recording",
        "recording_outcome": info["outcome"], "recording_failure_reason": recording_reason,
        "original_bag_sha256": origin["source_sha256"] if origin else profile["bag_sha256"],
        "bag_file": info["file"], "cleaning_origin": origin,
        "clip_id": f"{info['id']}-{first}-{last}",
        "frames": len(plan.indices), "source_frame_range": [first, last],
        "source_frame_indices": plan.indices,
        "original_bag_time_range_s": original_range, "bag_time_range_s": local_range,
        "source_time_ns": [plan.rows[i][1] for i in plan.indices],
        "trimmed_head_frames": dict(zip(("start", "end"), plan.trimmed)),
        "sampling": plan.report,
        "annotations": annotations, "markers": {} if collision else sampled_markers,
        "marker_collision": collision,
        "operating_hand": annotations.get("arm"), "session_id": annotations.get("session_id"),
        "split": annotations.get("split"), "calibration_id": annotations.get("calibration_id"),
        "full_reach": annotations.get("full_reach"),
    }


def dataset_metadata(clips):
    """单条兼容旧结构。多段共用一个物理映射和部署任务，标签来源按片段单独保存。"""
    shared = ("schema_version", "fps", "task", "camera_profile", "camera_topics", "hand_profile",
              "hand_mapping", "hand_channel_mapping", "head_export_rotation_degrees",
              "units", "action_representation")
    base = {key: clips[0][key] for key in shared}
    if any(any(clip[key] != value for key, value in base.items()) for clip in clips):
        raise ValueError("同一数据集须共用任务文本、相机、手部映射和头部旋转设置")
    if len({c["split"] for c in clips if c["split"]}) > 1:
        raise ValueError("不同用途的示范需分开导出，请核实训练、评测、试录与自主采集的划分")
    if len(clips) == 1:
        base.update(clips[0])
    for key in ("action_sources", "operating_hand", "split", "calibration_id"):
        if all(clip[key] == clips[0][key] for clip in clips):
            base[key] = clips[0][key]
    base["video_layout"] = "full_mp4_per_episode"
    base["episodes"] = [dict(clip, episode_index=i) for i, clip in enumerate(clips)]
    return base
