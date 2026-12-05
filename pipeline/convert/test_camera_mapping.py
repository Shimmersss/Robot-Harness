"""Offline isolated tests for traceable camera mapping profiles across import, replay, and export."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipeline.convert import bag_episode, export_dataset
from pipeline.record.check_bag import CAMERAS, STATES
from web import episodes, replay_diagnostics


HEAD_JPEG = b"\xff\xd8\xff\xe0HEAD_CAMERA_PAYLOAD\xff\xd9"
LEFT_TOPIC_JPEG = b"\xff\xd8\xff\xe0LEFT_TOPIC_PAYLOAD\xff\xd9"
RIGHT_TOPIC_JPEG = b"\xff\xd8\xff\xe0RIGHT_TOPIC_PAYLOAD\xff\xd9"


class _FakeBytes:
    def __init__(self, data):
        self._data = data

    def tobytes(self):
        return self._data


class _FakeImageMsg:
    def __init__(self, payload):
        self.data = _FakeBytes(payload)


class _FakeJointData:
    def __init__(self, q):
        self.joint_q = q


class _FakeSensorsMsg:
    def __init__(self, q):
        self.joint_data = _FakeJointData(q)


class _FakeHandStateMsg:
    def __init__(self, pos):
        self.position = pos


class _FakeConnection:
    def __init__(self, topic, msgtype):
        self.topic = topic
        self.msgtype = msgtype


def _build_fake_rosbags_modules():
    """Return fake rosbags modules yielding a synthetic 3-second Kuavo bag."""
    payload_by_topic = {
        CAMERAS[0]: HEAD_JPEG,
        CAMERAS[1]: LEFT_TOPIC_JPEG,
        CAMERAS[2]: RIGHT_TOPIC_JPEG,
    }
    base_ns = 1_700_000_000_000_000_000
    step_ns = 66_666_667  # ~15 Hz
    frame_total = 46  # ~3.0 s

    conns = [
        _FakeConnection(CAMERAS[0], "sensor_msgs/msg/CompressedImage"),
        _FakeConnection(CAMERAS[1], "sensor_msgs/msg/CompressedImage"),
        _FakeConnection(CAMERAS[2], "sensor_msgs/msg/CompressedImage"),
        _FakeConnection(STATES[0], "kuavo_msgs/msg/sensorsData"),
        _FakeConnection(STATES[1], "sensor_msgs/msg/JointState"),
    ]

    class FakeAnyReader:
        def __init__(self, paths):
            self.paths = paths
            self.connections = conns
            self.start_time = base_ns
            self.end_time = base_ns + (frame_total - 1) * step_ns

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def messages(self, connections=None):
            selected = set(connections or self.connections)
            for idx in range(frame_total):
                stamp = base_ns + idx * step_ns
                for conn in conns:
                    if conn in selected:
                        yield conn, stamp, (conn.topic, idx)

        def deserialize(self, raw, msgtype):
            topic, idx = raw
            if topic in payload_by_topic:
                return _FakeImageMsg(payload_by_topic[topic] + str(idx).encode())
            if topic == STATES[0]:
                q = [0.0] * 12 + [0.01 * idx] * 14 + [0.0, 0.0]
                return _FakeSensorsMsg(q)
            if topic == STATES[1]:
                # Distinct left [0:6] (10..15) vs right [6:12] (70..75) so hand_profile swap is observable
                return _FakeHandStateMsg([10.0 + i for i in range(6)] + [70.0 + i for i in range(6)])
            raise AssertionError("Unexpected topic: " + topic)

    rosbags_pkg = types.ModuleType("rosbags")
    highlevel = types.ModuleType("rosbags.highlevel")
    highlevel.AnyReader = FakeAnyReader
    highlevel.AnyReaderError = RuntimeError
    rosbag1 = types.ModuleType("rosbags.rosbag1")
    rosbag1.ReaderError = RuntimeError
    rosbags_pkg.highlevel = highlevel
    rosbags_pkg.rosbag1 = rosbag1
    return {
        "rosbags": rosbags_pkg,
        "rosbags.highlevel": highlevel,
        "rosbags.rosbag1": rosbag1,
    }


class CameraMappingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.inbox = self.root / "bags"
        self.episodes_dir = self.root / "episodes"
        self.inbox.mkdir()
        self.episodes_dir.mkdir()
        self.bag_path = self.inbox / "sample.bag"
        self.bag_path.write_bytes(b"#ROSBAG V2.0\nsynthetic-test-bag-payload\n")
        self.raw_sha = hashlib.sha256(self.bag_path.read_bytes()).hexdigest()

    def test_standard_and_swapped_profiles_coexist_without_silent_reuse(self):
        fake_mods = _build_fake_rosbags_modules()
        with patch.dict(sys.modules, fake_mods):
            # 1) Default (historical) import preserves standard mapping & legacy episode_id == raw_sha
            ep_std, created_std = episodes.import_bag(
                self.episodes_dir, self.inbox, "sample.bag", "fold clothes"
            )
            self.assertTrue(created_std)
            self.assertEqual(ep_std["id"], self.raw_sha)
            self.assertEqual(ep_std["bag_sha256"], self.raw_sha)
            self.assertEqual(ep_std["camera_profile"], "standard")
            self.assertEqual(
                ep_std["camera_topics"]["wrist_cam_l"],
                "/left_wrist_camera/color/image_raw/compressed",
            )
            self.assertEqual(
                ep_std["camera_topics"]["wrist_cam_r"],
                "/right_wrist_camera/color/image_raw/compressed",
            )
            _, std_left = episodes.read_image(self.episodes_dir, ep_std["id"], 0, "wrist_cam_l")
            _, std_right = episodes.read_image(self.episodes_dir, ep_std["id"], 0, "wrist_cam_r")
            self.assertTrue(std_left.startswith(LEFT_TOPIC_JPEG))
            self.assertTrue(std_right.startswith(RIGHT_TOPIC_JPEG))

            # 2) Importing the same raw bag with swapped_wrists creates a distinct versioned index
            ep_swap, created_swap = episodes.import_bag(
                self.episodes_dir,
                self.inbox,
                "sample.bag",
                "fold clothes",
                camera_profile="swapped_wrists",
            )
            self.assertTrue(created_swap)
            self.assertNotEqual(ep_swap["id"], ep_std["id"])
            # Original raw bag checksum is unchanged and recorded in both indexes
            self.assertEqual(
                hashlib.sha256(self.bag_path.read_bytes()).hexdigest(), self.raw_sha
            )
            self.assertEqual(ep_swap["bag_sha256"], self.raw_sha)
            self.assertEqual(ep_swap["camera_profile"], "swapped_wrists")
            self.assertEqual(
                ep_swap["camera_topics"]["wrist_cam_l"],
                "/right_wrist_camera/color/image_raw/compressed",
            )
            self.assertEqual(
                ep_swap["camera_topics"]["wrist_cam_r"],
                "/left_wrist_camera/color/image_raw/compressed",
            )
            _, swap_left = episodes.read_image(self.episodes_dir, ep_swap["id"], 0, "wrist_cam_l")
            _, swap_right = episodes.read_image(self.episodes_dir, ep_swap["id"], 0, "wrist_cam_r")
            self.assertTrue(swap_left.startswith(RIGHT_TOPIC_JPEG))
            self.assertTrue(swap_right.startswith(LEFT_TOPIC_JPEG))

            # 3) Historical standard episode retains its original left/right images unchanged
            _, std_left_again = episodes.read_image(self.episodes_dir, ep_std["id"], 0, "wrist_cam_l")
            _, std_right_again = episodes.read_image(self.episodes_dir, ep_std["id"], 0, "wrist_cam_r")
            self.assertTrue(std_left_again.startswith(LEFT_TOPIC_JPEG))
            self.assertTrue(std_right_again.startswith(RIGHT_TOPIC_JPEG))

            # 4) Export provenance reads camera_profile, camera_topics, and raw bag_sha256 from sqlite
            swap_sqlite = episodes.episode_path(self.episodes_dir, ep_swap["id"])
            with closing(sqlite3.connect(f"{swap_sqlite.as_uri()}?mode=ro", uri=True)) as db:
                prov = export_dataset.read_episode_camera_provenance(db)
                self.assertEqual(prov["camera_profile"], "swapped_wrists")
                self.assertEqual(prov["bag_sha256"], self.raw_sha)
                self.assertEqual(
                    prov["camera_topics"]["wrist_cam_l"],
                    "/right_wrist_camera/color/image_raw/compressed",
                )
                row = db.execute(
                    "SELECT id, stamp_ns, head, left_wrist, right_wrist FROM frames ORDER BY id LIMIT 1"
                ).fetchone()
                (exp_left,) = db.execute(
                    "SELECT payload FROM images WHERE camera = ? AND id = ?",
                    ("wrist_cam_l", row[3]),
                ).fetchone()
                (exp_right,) = db.execute(
                    "SELECT payload FROM images WHERE camera = ? AND id = ?",
                    ("wrist_cam_r", row[4]),
                ).fetchone()
                self.assertTrue(exp_left.startswith(RIGHT_TOPIC_JPEG))
                self.assertTrue(exp_right.startswith(LEFT_TOPIC_JPEG))

            # 5) Replay diagnostics validates raw bag via bag_sha256 for versioned episode_id
            diag = replay_diagnostics.replay_index(self.episodes_dir, self.inbox, ep_swap["id"])
            self.assertEqual(len(diag["poses"]), ep_swap["frame_count"])

            # 6) Invalid profile is rejected cleanly
            with self.assertRaises(bag_episode.InvalidBag):
                episodes.import_bag(
                    self.episodes_dir, self.inbox, "sample.bag", "fold clothes", camera_profile="invalid"
                )

    def test_legacy_sqlite_without_camera_profile_defaults_to_standard(self):
        legacy_path = self.episodes_dir / f"{self.raw_sha}.sqlite3"
        legacy_meta = {
            "id": self.raw_sha,
            "file": "sample.bag",
            "bytes": 100,
            "task": "legacy task",
            "start_ns": "1700000000000000000",
            "duration_s": 3.0,
            "camera_overlap_s": 3.0,
            "fps": 15,
            "frame_count": 0,
            "dropped_frames": 0,
            "quality": "passed",
            "quality_errors": [],
            "action_sources": {},
            "topics": {},
            "cameras": list(bag_episode.CAMERA_KEYS),
            "joints": bag_episode.JOINT_NAMES,
        }
        with closing(sqlite3.connect(legacy_path)) as db, db:
            db.executescript(episodes.SCHEMA)
            db.execute("INSERT INTO episode (metadata) VALUES (?)", (json.dumps(legacy_meta),))

        loaded = episodes.get_episode(self.episodes_dir, self.raw_sha)
        self.assertEqual(loaded["camera_profile"], "standard")
        self.assertEqual(loaded["hand_profile"], "standard")
        self.assertEqual(loaded["bag_sha256"], self.raw_sha)
        self.assertEqual(
            loaded["camera_topics"]["wrist_cam_l"],
            "/left_wrist_camera/color/image_raw/compressed",
        )

    def test_swapped_hands_profile_reorders_state_and_action_traceably(self):
        fake_mods = _build_fake_rosbags_modules()
        with patch.dict(sys.modules, fake_mods):
            ep_std, _ = episodes.import_bag(
                self.episodes_dir, self.inbox, "sample.bag", "stack cubes",
                camera_profile="swapped_wrists", hand_profile="standard",
            )
            ep_swapped, created = episodes.import_bag(
                self.episodes_dir, self.inbox, "sample.bag", "stack cubes",
                camera_profile="swapped_wrists", hand_profile="swapped_hands",
            )
            self.assertTrue(created)
            self.assertNotEqual(ep_std["id"], ep_swapped["id"])
            self.assertEqual(ep_swapped["hand_profile"], "swapped_hands")
            self.assertEqual(ep_swapped["hand_mapping"], {"left_hand": "right", "right_hand": "left"})

            f_std = episodes.read_frames(self.episodes_dir, ep_std["id"], 0, 1)[0]
            f_swap = episodes.read_frames(self.episodes_dir, ep_swapped["id"], 0, 1)[0]
            # Standard: left_hand [7:13] == 0.10..0.15, right_hand [20:26] == 0.70..0.75
            self.assertAlmostEqual(f_std["state"][7], 0.10, places=4)
            self.assertAlmostEqual(f_std["state"][20], 0.70, places=4)
            # Swapped: left_hand [7:13] == 0.70..0.75, right_hand [20:26] == 0.10..0.15; arms unchanged
            self.assertEqual(f_std["state"][0:7], f_swap["state"][0:7])
            self.assertEqual(f_std["state"][13:20], f_swap["state"][13:20])
            self.assertAlmostEqual(f_swap["state"][7], 0.70, places=4)
            self.assertAlmostEqual(f_swap["state"][20], 0.10, places=4)
            self.assertAlmostEqual(f_swap["action"][7], 0.70, places=4)
            self.assertAlmostEqual(f_swap["action"][20], 0.10, places=4)

            with closing(sqlite3.connect(f"{episodes.episode_path(self.episodes_dir, ep_swapped['id']).as_uri()}?mode=ro", uri=True)) as db:
                prov = export_dataset.read_episode_camera_provenance(db)
                self.assertEqual(prov["hand_profile"], "swapped_hands")
                self.assertEqual(prov["camera_profile"], "swapped_wrists")

            with self.assertRaises(bag_episode.InvalidBag):
                episodes.import_bag(
                    self.episodes_dir, self.inbox, "sample.bag", "stack cubes", hand_profile="bogus"
                )


if __name__ == "__main__":
    unittest.main()
