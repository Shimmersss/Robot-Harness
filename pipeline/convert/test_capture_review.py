"""数据审查反例、标注和批次导出。只在本机内存和测试目录使用合成数据。"""

from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import sys
from threading import Lock
from unittest.mock import patch

import numpy as np
import pytest

from pipeline.convert.bag_episode import CAMERAS, InvalidBag, read_episode
from pipeline.convert.export_dataset import ExportError, decode_images, read_aligned_rows, read_episode_camera_provenance
from pipeline.convert.provenance import capture_profile, clip_metadata, dataset_metadata
from pipeline.convert.sampling import diagnose, sample
from pipeline.convert.test_camera_mapping import _build_fake_rosbags_modules
from pipeline.deploy.groot.mapping import DeployProfile, model_image, robot_command
from web import episode_export, episodes


def fixture(db, drop=(), hand="swapped_hands", camera="swapped_wrists"):
    db.executescript(episodes.SCHEMA)
    modules = _build_fake_rosbags_modules()
    api = modules["rosbags.highlevel"]

    class Reader(api.AnyReader):
        def messages(self, connections=None):
            for conn, stamp, raw in super().messages(connections):
                if conn.topic != CAMERAS[1] or raw[1] not in drop:
                    yield conn, stamp, raw

    api.AnyReader = Reader
    with patch.dict(sys.modules, modules):
        info = read_episode(Path("sample.bag"), db, hand_profile=hand, camera_profile=camera)
    info.update(id="b" * 64, bag_sha256="c" * 64, file="sample.bag", task="pick up", outcome="unreviewed")
    db.execute("INSERT INTO episode(metadata) VALUES (?)", (json.dumps(info),))
    return info


def prepared(tmp_path):
    root = tmp_path.resolve() / "raw"
    root.mkdir()
    path = root / ("b" * 64 + ".sqlite3")
    with closing(sqlite3.connect(path)) as db, db:
        info = fixture(db)
    return {"episodes_path": root, "datasets_path": tmp_path.resolve() / "out"}, info, path


@pytest.mark.parametrize("drop,ready,reused", [((), True, 0), ((18,), True, 1), (range(16, 21), False, 2)])
def test_review_and_export_choose_identical_frames(drop, ready, reused):
    with closing(sqlite3.connect(":memory:")) as db:
        info = fixture(db, drop)
        assert info["quality"] == "passed"
        plan = sample(db)
        report = diagnose(plan, info)["sampling"]
        assert report["ready"] is ready and report["reused"] == reused
        if ready:
            assert read_aligned_rows(db)[3] == plan.indices
            assert len(plan.indices) == 45
            assert len(report["events"]) == reused
        else:
            assert [e["kind"] for e in report["events"]].count("gap") == report["missing"] == 3
            with pytest.raises(ExportError, match="1.13"):
                read_aligned_rows(db)
            assert sample(db, 0, 12).report["ready"]


@pytest.mark.parametrize("hand,camera", [("standard", "standard"), ("swapped_hands", "swapped_wrists")])
def test_deploy_round_trip_and_old_profile(tmp_path, hand, camera):
    with closing(sqlite3.connect(":memory:")) as db:
        info = fixture(db, hand=hand, camera=camera)
        profile = read_episode_camera_provenance(db)
        assert profile["action_sources"] == {"arm": "next_frame:/sensors_data_raw", "hand": "next_frame:/dexhand/state"}
        plan = sample(db)
        clip = clip_metadata(info, plan)
        doc = dataset_metadata([clip])
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(doc))
    loaded = DeployProfile.load(path)
    assert loaded.camera_topics["wrist_cam_l"] == CAMERAS[1 if camera == "standard" else 2]
    actual = plan.action[10]
    arms, fingers = robot_command(actual, loaded)
    np.testing.assert_allclose(arms, np.full(14, .11))
    np.testing.assert_allclose(fingers["left_hand_position"], range(10, 16), atol=1e-5)
    np.testing.assert_allclose(fingers["right_hand_position"], range(70, 76), atol=1e-5)
    assert doc["episodes"][0]["source_frame_indices"] == plan.indices
    assert capture_profile({})["hand_channel_mapping"]["physical_left"]["feedback_indices"] == [0, 6]
    with pytest.raises(ValueError, match="不一致"):
        capture_profile({**info, "hand_mapping": {"left_hand": "right"}})


def test_annotations_atomic_and_position_candidates(tmp_path):
    cfg, info, path = prepared(tmp_path)
    root, key = cfg["episodes_path"], info["id"]
    with closing(sqlite3.connect(path)) as db, db:
        for i in range(45):
            vector = [0] * 26
            vector[13] = min(i, 23) * .02
            if 10 <= i < 30:
                vector[20:26] = [1] * 6
            db.execute("UPDATE frames SET state=?, action=? WHERE id=?", (json.dumps(vector), json.dumps(vector), i))
    analysis = episodes.analyze_episode(root, key)
    assert analysis["candidate_arm"] == "right"
    assert analysis["candidates"] == {"reach": 2, "close": 10, "arrive": 22, "release": 30}
    assert len(analysis["start_pose"]["h02"]["error_deg"]) == 14
    assert episodes.get_episode(root, key)["annotations"] == {}
    marks = {"reach": 3, "close": 10, "release": 31}
    annotation = dict(markers=marks, session_id="day-2", calibration_id="after", split="H-eval",
                      arm="right", angle=0, position="E1", full_reach=False, head_export_rotation_degrees=180)
    episodes.review_episode(root, key, "success", annotation)
    assert episodes.list_episodes(root)[0]["annotations"] == annotation
    for bad in [{"markers": {"close": 46}}, {"markers": {"close": 11, "release": 5}}, {"full_reach": 0},
                {"head_export_rotation_degrees": 90}, {"task": "other"}, {"angle": True}]:
        with pytest.raises(InvalidBag):
            episodes.review_episode(root, key, "failure", bad)
    assert episodes.get_episode(root, key)["outcome"] == "success"
    assert episodes.review_episode(root, key, "unreviewed")["annotations"] == annotation
    with closing(episodes.connect(path)) as db:
        clip = clip_metadata(episodes.metadata(db), sample(db, 5, 25))
        assert clip["markers"] == {"close": 5}
        assert clip["annotations"]["markers"] == marks


def test_manifest_overlap_quality_and_no_output_on_error(tmp_path):
    cfg, info, path = prepared(tmp_path)
    first = {"id": info["id"], "start": 0, "end": 11}
    body = {"name": "sample", "sources": [first, dict(first, start=10, end=32)]}
    report = episode_export.export_recordings(cfg, dict(body, preview=True), Lock())
    assert not report["ready"] and "重叠" in report["errors"][0]
    with pytest.raises(ExportError, match="第 2 段"):
        episode_export.export_recordings(cfg, body, Lock())
    for limits in ({"start": 5}, {"end": 6}, {"start": False, "end": 3}, {"start": 0, "end": 45}):
        body["sources"] = [{"id": info["id"], **limits}]
        with pytest.raises(ExportError, match="起止帧"):
            episode_export.export_recordings(cfg, body, Lock())
    body["sources"] = [first, dict(first, start=13, end=37)]
    report = episode_export.export_recordings(cfg, dict(body, preview=True), Lock())
    assert report["ready"] and report["items"][1]["same_bag"] == [0]
    assert not cfg["datasets_path"].exists()


def test_keyframes_describe_only_readable_pixels_and_never_infer_outcome(tmp_path):
    from PIL import Image

    cfg, info, path = prepared(tmp_path)
    root, key = cfg["episodes_path"], info["id"]
    with closing(sqlite3.connect(path)) as db, db:
        for camera, value in (("head_cam_h", 0), ("wrist_cam_l", 255)):
            payload = io.BytesIO()
            Image.new("RGB", (64, 48), (value,) * 3).save(payload, "PNG")
            db.execute("UPDATE images SET payload=? WHERE camera=?", (payload.getvalue(), camera))
    episodes.review_episode(root, key, "unreviewed", {"markers": {"close": 10, "release": 32}})
    report = episodes.analyze_episode(root, key)
    frames = {row["stage"]: row for row in report["rgb"]}
    assert frames["close"]["manual"] and frames["close"]["frame"] == 10
    last = frames["release"]["cameras"]
    assert last["head_cam_h"]["mean_luma"] == 0 and "偏暗" in last["head_cam_h"]["issues"]
    assert last["wrist_cam_l"]["rgb_change"] == 0 and "偏亮" in last["wrist_cam_l"]["issues"]
    assert last["wrist_cam_r"]["issues"] == ["解码失败"]
    assert report["sampling"]["ready"] and episodes.get_episode(root, key)["outcome"] == "unreviewed"


def test_per_clip_outcome_preserves_original_and_failure_reason(tmp_path):
    cfg, info, path = prepared(tmp_path)
    source = {"id": info["id"], "start": 0, "end": 12}
    root = cfg["episodes_path"]
    episodes.review_episode(root, info["id"], "failure", {"failure_reason": "中途掉落"})
    report, clips = episode_export._plan(root, [
        dict(source, outcome="success"), dict(source, start=17, end=40, outcome="failure", failure_reason="抓空"),
    ])
    assert report["ready"] and [item["outcome"] for item in report["items"]] == ["success", "failure"]
    assert "failure_reason" not in clips[0]["annotations"]
    assert clips[1]["annotations"]["failure_reason"] == "抓空"
    assert all(c["recording_failure_reason"] == "中途掉落" and c["review_scope"] == "clip" for c in clips)
    with closing(episodes.connect(path)) as db:
        assert episodes.metadata(db)["annotations"]["failure_reason"] == "中途掉落"
    for bad in ({"outcome": None}, {"failure_reason": "x"}, {"outcome": "success", "failure_reason": "x"},
                {"outcome": "failure", "failure_reason": "x" * 161}):
        report, _ = episode_export._plan(root, [dict(source, **bad)])
        assert not report["ready"]


def test_discard_only_this_batch(tmp_path):
    cfg, *_ = prepared(tmp_path)
    root = cfg["datasets_path"]
    root.mkdir()
    token = "a" * 32
    hold = root / (".kuavo-v3-" + token)
    hold.mkdir()
    sentinel = hold / "keep"
    sentinel.write_text("keep")
    body = {"name": "test", "discard": True, "resume_id": token}
    with pytest.raises(ExportError, match="续传目录"):
        episode_export.export_recordings(cfg, body, Lock())
    for invalid in ("", ".", "../another", None):
        with pytest.raises(ExportError, match="编号无效"):
            episode_export.export_recordings(cfg, dict(body, resume_id=invalid), Lock())
    work = episode_export._workspace(root, "b" * 32, create=True)
    episode_export.export_recordings(cfg, dict(body, resume_id="b" * 32), Lock())
    assert not work.exists() and sentinel.read_text() == "keep"


def test_actual_lerobot_batch_retry_and_rotation(tmp_path, monkeypatch):
    """使用固定版本的 LeRobot、PyAV 和真实 H.264 编码，第二段故意保留损坏图像。"""
    from PIL import Image

    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    cfg, info, path = prepared(tmp_path)
    key, root = info["id"], cfg["datasets_path"]
    first = {"id": key, "start": 0, "end": 15}
    second = dict(first, start=20, end=40, outcome="failure", failure_reason="滑落")
    request = {"name": "two", "sources": [first, second], "resume_id": "3" * 32}
    episodes.review_episode(cfg["episodes_path"], key, "success",
                            {"head_export_rotation_degrees": 180, "markers": {"close": 24}})
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[:20, :20] = 255
    payload = io.BytesIO()
    Image.fromarray(image).save(payload, "PNG")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE images SET payload=? WHERE id < 20", (payload.getvalue(),))
    with pytest.raises(ExportError, match="第 2 段失败"):
        episode_export.export_recordings(cfg, request, Lock())
    assert not (root / "two").exists()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE images SET payload=? WHERE id >= 20", (payload.getvalue(),))
    result = episode_export.export_recordings(cfg, request, Lock())
    assert result["resumed"] == 1
    assert not list(root.glob(".kuavo-v3-*"))
    dest = root / "two"
    dataset = LeRobotDataset("local/two", root=dest, video_backend="pyav")
    assert len(dataset) == 37 and int(dataset[15]["episode_index"]) == 0 and int(dataset[16]["episode_index"]) == 1
    doc = json.loads((dest / "meta/kuavo_source.json").read_text())
    assert doc["episodes"][1]["markers"] == {"close": 4}
    assert doc["episodes"][1]["annotations"]["failure_reason"] == "滑落"
    assert doc["episodes"][1]["recording_outcome"] == "success" and doc["episodes"][1]["outcome"] == "failure"
    assert doc["episodes"][0]["review_scope"] == "recording"
    profile = DeployProfile.load(dest / "meta/kuavo_source.json")
    assert profile.head_rotation == 180
    with closing(episodes.connect(path)) as db:
        row = sample(db).rows[0]
        exported = decode_images(db, row, profile.head_rotation)
    for camera in profile.camera_topics:
        expected = model_image(camera, image, profile)
        np.testing.assert_array_equal(exported["observation.images." + camera], expected)
        frame = dataset[0]["observation.images." + camera].numpy().transpose(1, 2, 0)
        assert np.abs(frame * 255 - expected).mean() < 8


def test_legacy_provenance_preflight_matches_encoder_and_known_splits(tmp_path):
    cfg, info, path = prepared(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        for field in ("hand_profile", "hand_mapping", "action_sources"):
            info.pop(field)
        db.execute("UPDATE episode SET metadata=?", (json.dumps(info),))
    report, clips = episode_export._plan(cfg["episodes_path"], [{"id": info["id"]}])
    assert report["ready"] and any("历史索引" in msg for msg in report["warnings"])
    with closing(episodes.connect(path)) as db:
        clip = clip_metadata(info, sample(db))
    assert clips[0] == clip and clip["mapping_defaults"] == ["hand_profile"]
    assert clip["action_sources"]["hand"] == "unknown"
    assert capture_profile({"camera_profile": "swapped_wrists", "id": "d" * 64})["bag_sha256"] is None
    with pytest.raises(ValueError, match="用途"):
        dataset_metadata([clip, dict(clip, split="H-train"), dict(clip, split="H-eval")])
    with pytest.raises(InvalidBag, match="严格递增"):
        episodes.review_episode(cfg["episodes_path"], info["id"], "success", {"markers": {"reach": 2, "close": 2}})


def test_bag_relative_to_resolved_inbox(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    path = real / "clip.bag"
    path.write_bytes(b"header")
    assert episodes.source_bag(alias, "clip.bag") == path.resolve()
    assert episodes.list_bags(alias) == [{"file": "clip.bag", "bytes": 6}]
    outside = tmp_path / "other.bag"
    outside.write_bytes(b"other")
    (real / "outside.bag").symlink_to(outside)
    with pytest.raises(InvalidBag):
        episodes.source_bag(alias, "outside.bag")
