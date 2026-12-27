"""清洗包、再裁剪与归档复核。仅用临时索引和本地构造的清单。"""

from contextlib import closing
import json
import sqlite3

from pipeline.convert.test_capture_review import fixture
from pipeline.eval.archive import review_archive, source_origins
from web.episode_export import _plan


def _index(raw, key, digest, outcome, drop=()):
    path = raw / (key + ".sqlite3")
    with closing(sqlite3.connect(path)) as db, db:
        info = fixture(db, drop=drop, hand="standard")
        info.update(id=key, bag_sha256=digest, file="/private-path/a.bag")
        info.pop("hand_profile")
        for i in range(45):
            vector = [0] * 26
            if 10 <= i < 30:
                vector[20:26] = [1] * 6
            db.execute("UPDATE frames SET action=? WHERE id=?", (json.dumps(vector), i))
        db.execute("UPDATE episode SET metadata=?, outcome=?", (json.dumps(info), outcome))
    return info


def _item(digest, start=10):
    return dict(id="D1", clip_sha256=digest, source_sha256="d" * 64, start_s=start, end_s=start+3.01,
                payload_hash_match=True, close_s=start+1., hand="physical_left", source="/private-path/main.bag")


def _paths(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    runs = tmp_path / "runs"
    manifest = runs / "private-path" / "清洗清单.json"
    manifest.parent.mkdir(parents=True)
    return raw, runs, manifest


def test_archive_by_clean_digest_only_and_no_path_disclosure(tmp_path):
    raw, runs, manifest = _paths(tmp_path)
    a, b, c = ("a" * 64, "b" * 64, "c" * 64)
    _index(raw, a, b, "failure", range(16, 21))
    _index(raw, b, "f"*64, "unreviewed")
    manifest.write_text(json.dumps([_item(b), dict(_item(c), id="/private-path"),
                                    dict(_item("f"*64), id="E4", outcome="success")]))
    report = review_archive(runs, raw)
    assert "private-path" not in json.dumps(report)
    failure, missing, unknown = report["groups"][0]["rows"]
    assert failure["episode_id"] == a and failure["outcome"] == "failure" and failure["ready"] is False
    assert failure["frame"] == 15 and failure["frame_source"] == "manifest"
    assert failure["arm"] == "left" and failure["signal_arm"] == "right" and failure["mapping_warning"]
    assert missing["episode_id"] is None and missing["ready"] is None
    assert unknown["ready"] is True and unknown["outcome"] == "unreviewed"
    _index(raw, c, b, "success")
    ambiguous = review_archive(runs, raw)["groups"][0]["rows"][0]
    assert ambiguous["episode_id"] is None and ambiguous["outcome"] == "unreviewed"


def test_recut_tracks_both_clocks_and_detects_overlap(tmp_path):
    raw, runs, manifest = _paths(tmp_path)
    a, b = "a"*64, "b"*64
    info = _index(raw, a, "1"*64, "success")
    _index(raw, b, "2"*64, "success")
    source = [_item("1"*64), _item("2"*64, 14)]
    manifest.write_text(json.dumps(source))
    specs = [dict(id=k, start=3, end=20) for k in (a, b)]
    result, clips = _plan(raw, specs, runs)
    assert result["ready"] and result["bags"] == 1 and result["items"][1]["same_bag"] == [0]
    first = clips[0]
    assert first["original_bag_sha256"] == "d" * 64 and first["bag_sha256"] == "1" * 64
    local = first["bag_time_range_s"]
    assert 0.19 < local[0] < 0.21 and local[1] == first["source_time_ns"][-1] / 1e9
    low, high = first["original_bag_time_range_s"]
    assert low == 10 + local[0] and abs(high - (13.01 - info["duration_s"] + local[1])) < 1e-7
    manifest.write_text(json.dumps([source[0], _item("2"*64, 10.5)]))
    assert "重叠" in _plan(raw, specs, runs)[0]["errors"][0]
    manifest.write_text(json.dumps([*source, _item("2"*64, 10.5)]))
    assert "冲突" in _plan(raw, specs, runs)[0]["errors"][0]
    manifest.write_text(json.dumps([dict(source[0], payload_hash_match=False), {"sha256_clip": "f"*64}]))
    assert source_origins(runs) == {}
    assert _plan(raw, specs, runs)[0]["bags"] == 2
