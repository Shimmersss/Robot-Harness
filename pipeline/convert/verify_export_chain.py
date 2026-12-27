"""本机完整验收。临时写 4 个合成 ROS1 录包，真实编码视频，校验部署输入和实验划分。"""

import argparse
import io
import json
import math
import os
import struct
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import av
import numpy as np
import pyarrow.parquet as pq
from PIL import Image
from rosbags.rosbag1 import Writer
from rosbags.typesys import Stores, get_types_from_msg, get_typestore

from pipeline.convert.export_dataset import NVIDIA_CONVERTER_SHA
from pipeline.deploy.groot.mapping import (
    DeployProfile,
    action_vector_from_commands,
    robot_command,
    state_vector,
)
from pipeline.eval.metrics import phase_boundaries
from pipeline.gr00t.experiment import build_manifest, load_manifest
from pipeline.record.check_bag import CAMERAS, COMMANDS, STATES
from web import episodes, experiments, server


def vec(i, seed):
    return [math.radians(0.5 * j + seed + i * 0.9) for j in range(14)]


def fingers(i):
    return [96 if 12 <= i < 30 else 8] * 6 + [3] * 6


def record(path, seed):
    store = get_typestore(Stores.ROS1_NOETIC)
    for name, definition in {
        "kuavo_msgs/msg/sensorsData": "kuavo_msgs/Angles joint_data",
        "kuavo_msgs/msg/Angles": "float64[28] joint_q",
        "example/msg/Hand": "float64[12] position",
        "example/msg/ArmCmd": "float64[14] position",
        "kuavo_msgs/msg/robotHandPosition": "uint8[6] left_hand_position\nuint8[6] right_hand_position",
    }.items():
        store.register(get_types_from_msg(definition + "\n", name))

    def word(b):
        return struct.pack("<I", len(b)) + b

    with Writer(path) as writer:
        cameras = [
            writer.add_connection(t, "sensor_msgs/msg/CompressedImage", typestore=store) for t in CAMERAS
        ]
        arm = writer.add_connection(STATES[0], "kuavo_msgs/msg/sensorsData", typestore=store)
        hand = writer.add_connection(STATES[1], "example/msg/Hand", typestore=store)
        a_cmd = writer.add_connection(COMMANDS[0], "example/msg/ArmCmd", typestore=store)
        h_cmd = writer.add_connection(COMMANDS[1], "kuavo_msgs/msg/robotHandPosition", typestore=store)
        for i in range(46):
            t = 1700000000000000000 + seed * 10000000000 + i * 66666667
            hdr = struct.pack("<III", i, *divmod(t, 10**9)) + word(b"optical")
            for j, cam in enumerate(cameras):
                b = io.BytesIO()
                Image.new("RGB", (64, 48), (j * 100, i * 4, seed * 12)).save(b, "JPEG")
                writer.write(cam, t, hdr + word(b"jpeg") + word(b.getvalue()))
            writer.write(arm, t, struct.pack("<28d", *([0] * 12 + vec(i, seed) + [0, 0])))
            writer.write(hand, t, struct.pack("<12d", *fingers(i)))
            writer.write(a_cmd, t, struct.pack("<14d", *map(math.degrees, vec(i, seed))))
            writer.write(h_cmd, t, bytes(fingers(i)))


def check(converter, temp):
    root = Path(temp).resolve()
    os.environ.update(HF_HOME=str(root / "hf"), HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    out = root / "out"
    bags = root / "bags"
    bags.mkdir()
    cfg = {
        "datasets_path": out,
        "episodes_path": out / "raw-episodes",
        "runs_path": root / "runs",
        "nvidia_converter": converter,
    }
    orig = {}
    cleaned = []
    parent_digest = sha256(b"test-original").hexdigest()
    cases = [
        ("H-train", "P1", "success"),
        ("H-train", "P2", "success"),
        ("H-eval", "E1", "success"),
        ("A-set", "P3", "failure"),
    ]
    for seed, (split, pos, outcome) in enumerate(cases):
        name = f"episode{seed}.bag"
        record(bags / name, seed)
        info, created = episodes.import_bag(
            cfg["episodes_path"], bags, name, "put the foam block in the box", "swapped_wrists", "swapped_hands"
        )
        assert created
        annotations = {
            "session_id": split,
            "calibration_id": "cal2",
            "split": split,
            "position": pos,
            "angle": 0,
            "arm": "right",
            "markers": {"reach": 4, "close": 12, "arrive": 24, "release": 30},
            "full_reach": True,
            "head_export_rotation_degrees": 180,
        }
        if outcome == "failure":
            annotations["failure_reason"] = "empty_grasp"
        episodes.review_episode(cfg["episodes_path"], info["id"], outcome, annotations)
        orig[info["id"]] = seed
        if split == "H-train":
            cleaned.append(dict(id=f"Q{seed}", clip_sha256=info["bag_sha256"], source_sha256=parent_digest,
                                payload_hash_match=True, start_s=100+seed*10, end_s=103.01+seed*10,
                                hand="physical_right"))
    archive = cfg["runs_path"] / "batch" / "清洗清单.json"
    archive.parent.mkdir(parents=True)
    archive.write_text(json.dumps(cleaned))
    archived = experiments.get(cfg, "archive", {})["groups"][0]["rows"]
    assert len(archived) == 2 and all(row["frame"] == 12 and row["ready"] for row in archived)
    groups = experiments.get(cfg, "coverage", {})["groups"]
    print("补采地图", [(g["split"], g["done"], len(g["ids"])) for g in groups])
    assert [g["done"] for g in groups] == [2, 1, 1]
    mixed = server.export_dataset(
        cfg,
        {
            "name": "batch",
            "format": "lerobot-v3",
            "preview": True,
            "sources": [{"id": g["ids"][0]} for g in groups],
        },
    )
    print("混批可用", mixed["ready"], mixed["errors"])
    assert not mixed["ready"]
    for group in groups:
        label = group["split"]
        result = server.export_dataset(
            cfg,
            {
                "name": label,
                "format": "lerobot-v3",
                "sources": [dict(id=e, start=3, end=37) for e in group["ids"]],
            },
        )
        groot = server.export_dataset(cfg, {"name": label + "21", "format": "groot-v2.1", "source": label})
        path = Path(groot["path"])
        assert result["frames"] == 35 * len(group["ids"]) and result["episodes"] == groot["episodes"]
        doc = json.loads((path / "meta/kuavo_source.json").read_text())
        profile = DeployProfile.load(path / "meta/kuavo_source.json")
        assert profile.head_rotation == 180 and profile.task == "put the foam block in the box"
        for clip in doc["episodes"]:
            idx = clip["episode_index"]
            table = pq.read_table(path / f"data/chunk-000/episode_{idx:06d}.parquet")
            assert clip["action_sources"] == {"arm": COMMANDS[0], "hand": COMMANDS[1]}
            assert clip["split"] == label and clip["markers"] == {
                "reach": 1,
                "close": 9,
                "arrive": 21,
                "release": 27,
            }
            assert len(clip["source_frame_indices"]) == len(table) == 35
            if label == "A-set":
                assert clip["outcome"] == "failure" and clip["annotations"]["failure_reason"] == "empty_grasp"
            assert phase_boundaries(np.asarray(table["action"].to_pylist()), clip["markers"])[1] == "markers"
            for n, i in enumerate(clip["source_frame_indices"]):
                seed = orig[clip["episode_id"]]
                a = action_vector_from_commands(
                    list(map(math.degrees, vec(i, seed))), fingers(i)[:6], fingers(i)[6:], profile
                )
                s = state_vector([0] * 12 + vec(i, seed) + [0, 0], fingers(i), profile)
                np.testing.assert_allclose(a, table["action"][n].as_py(), atol=1e-6)
                np.testing.assert_allclose(s, table["observation.state"][n].as_py(), atol=1e-6)
                arms, hands = robot_command(a, profile)
                np.testing.assert_allclose(arms, vec(i, seed), atol=1e-6)
                np.testing.assert_allclose(hands["left_hand_position"], fingers(i)[:6], atol=1e-5)
        videos = list(path.glob("videos/**/*.mp4"))
        assert len(videos) == 3 * len(group["ids"])
        for video in videos:
            with av.open(str(video)) as stream:
                pts = [float(frame.time) for frame in stream.decode(video=0)]
                assert len(pts) == 35 and max(abs(t - i / 15) for i, t in enumerate(pts)) < 1e-6
        print("映射与视频", label, result["episodes"], result["frames"], groot["frames"], "OK")
    mf = build_manifest(out, ["H-train21"], ["H-eval21"])
    assert not mf["errors"] and len(mf["train"]) == 2 and len(mf["evaluation"]) == 1
    for row in mf["train"]:
        start = 100 + orig[row["episode_id"]] * 10
        assert row["source"] == parent_digest and row["bag_sha256"] != parent_digest
        np.testing.assert_allclose(row["time_range_s"], [start + 3/15, start + 37/15 + .01], atol=1e-5)
    docpath = root / "manifest.json"
    docpath.write_text(json.dumps(mf))
    assert load_manifest(docpath, out) == mf
    print("实验清单", len(mf["train"]), mf["matched"], mf["errors"], mf["warnings"])
    print("离线联检通过")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--converter", type=Path, default=Path(".venv/kuavo-upstream/convert_v3_to_v2.py"))
    args = ap.parse_args()
    if not __debug__:
        ap.error("请移除 -O 后再运行，以执行全部断言")
    if not args.converter.is_file() or sha256(args.converter.read_bytes()).hexdigest() != NVIDIA_CONVERTER_SHA:
        ap.error("需要本项目已核验的 NVIDIA 转换器，安装方法见 web/README.md")
    with TemporaryDirectory(prefix="kuavo-review-") as directory:
        check(args.converter.resolve(), directory)
