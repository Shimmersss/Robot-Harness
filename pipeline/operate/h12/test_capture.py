"""Isolated migration regressions; no ROS master, hardware, or controller commands."""

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import common
import dispatch
import storage


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "state"
        self.run.mkdir()
        self.config = self.root / "config"
        self.config.write_text(
            json.dumps(
                dict(
                    enable_actions=True,
                    record_minutes=1,
                    record_mib_per_second=1,
                    reserve_mib=1,
                )
            )
        )
        for module, attrs in [
            (common, dict(RUN=self.run)),
            (storage, dict(ROOT=self.root, CONFIG=self.config)),
            (dispatch, dict(RUN=self.run, CONFIG=self.config)),
        ]:
            item = patch.multiple(module, **attrs)
            item.start()
            self.addCleanup(item.stop)
        (self.root / "bags").mkdir()

    def test_stale_and_unapproved(self):
        for state in (
            dict(time=time.time() - 5, eligible=True),
            dict(time=time.time(), eligible=False),
        ):
            common.write_json(self.run / "state.json", state)
            with self.assertRaises(ValueError):
                dispatch.allowed("start-vr")

    def test_priority_exit(self):
        script = self.root / "fake.sh"
        script.write_text(
            '#!/bin/sh\necho "$1" >> "$TRACE"\ncase "$1" in start-vr) sleep 30;; esac\n'
        )
        script.chmod(0o700)
        trace = self.root / "trace"
        errors = []

        def start():
            try:
                dispatch.dispatch("start-vr", ["--usb"], False)
            except RuntimeError as exc:
                errors.append(str(exc))

        with patch.object(dispatch, "SCRIPT", str(script)), patch.dict(
            dispatch.ENV, TRACE=str(trace)
        ):
            thread = threading.Thread(target=start)
            thread.start()
            deadline = time.monotonic() + 3
            while not trace.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(trace.exists())
            dispatch.dispatch("stop-vr", [], False)
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertTrue(errors)
            self.assertEqual(
                trace.read_text().splitlines(),
                [
                    "start-vr",
                    "_interrupt-vr",
                    "stop-vr",
                    "record-stop",
                    "_record-status",
                ],
            )
            self.assertTrue((self.run / "inhibit").exists())

    def test_disk_admission_and_child_exit(self):
        self.assertEqual(storage.admit(), 1048576)
        self.assertEqual(storage.record([sys.executable, "-c", "pass"]), 0)
        self.config.write_text(
            json.dumps(
                dict(record_minutes=10**12, record_mib_per_second=1, reserve_mib=1)
            )
        )
        with self.assertRaises(RuntimeError):
            storage.admit()

    def test_readonly_http(self):
        import preview

        demo_dir = self.root / "bags" / "demonstration"
        demo_dir.mkdir(parents=True)
        good_bag = demo_dir / "ep1.bag"
        good_bag.write_bytes(b"bagdata")
        active_bag = demo_dir / "ep2.bag.active"
        active_bag.write_bytes(b"writing")

        with patch.object(preview, "RUN", self.run), patch.object(
            preview, "ROOT", self.root
        ), patch.object(preview, "config", {}, create=True), patch.object(
            preview, "frames", create=True
        ) as frames:
            frames.frame = (0, [], b"")
            server = preview.Server(("127.0.0.1", 0), preview.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:%d" % server.server_port
            try:
                self.assertTrue(
                    json.load(urllib.request.urlopen(base + "/status"))["unknown"]
                )
                self.assertEqual(
                    urllib.request.urlopen(base + "/frame.jpg").status, 204
                )
                bags_resp = json.load(urllib.request.urlopen(base + "/bags"))
                self.assertEqual([b["path"] for b in bags_resp["bags"]], ["demonstration/ep1.bag"])
                # Reject path traversal and .bag.active deletion
                for bad in ("../config", "demonstration/ep2.bag.active", ".trash/ep1.bag"):
                    req = urllib.request.Request(
                        base + "/bags/delete",
                        data=json.dumps({"path": bad}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError):
                        urllib.request.urlopen(req)
                # Soft-delete completed bag to .trash, then empty trash
                del_req = urllib.request.Request(
                    base + "/bags/delete",
                    data=json.dumps({"path": "demonstration/ep1.bag"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                self.assertTrue(json.load(urllib.request.urlopen(del_req))["ok"])
                self.assertFalse(good_bag.exists())
                self.assertTrue((self.root / "bags/.trash/demonstration/ep1.bag").exists())
                empty_req = urllib.request.Request(
                    base + "/bags/empty-trash",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                self.assertEqual(json.load(urllib.request.urlopen(empty_req))["removed"], 1)
                self.assertTrue(active_bag.exists())
                for method, path in [
                    ("GET", "/start-vr"),
                    ("POST", "/status"),
                    ("PUT", "/frame.jpg"),
                ]:
                    with self.assertRaises(urllib.error.HTTPError):
                        urllib.request.urlopen(
                            urllib.request.Request(base + path, method=method)
                        )
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_capture_link_loss_epoch(self):
        import sys

        sys.path.insert(0, str(common.OPERATE / "kuavo_quest_head"))
        import capture_link

        (self.root / "operate").mkdir()
        (self.root / "operate/h12_capture.json").touch()
        (self.run / "session-request").write_text("h12")
        with patch.multiple(capture_link, ROOT=self.root, RUN=self.run):
            link = capture_link.CaptureLink()
            for epoch, expected in ((4, False), (5, True), (5, False)):
                common.write_json(
                    self.run / "state.json",
                    dict(time=time.time(), h12=True, h12_epoch=epoch),
                )
                link.next_check = 0
                self.assertEqual(link.unavailable(), expected)
            (self.run / "inhibit").touch()
            link.next_check = 0
            self.assertTrue(link.unavailable())
            (self.run / "inhibit").unlink()
            (self.run / "estop").touch()
            link.next_check = 0
            self.assertTrue(link.unavailable())
            (self.run / "estop").unlink()
            link.next_check = 0
            self.assertFalse(link.unavailable())

    def test_d_long_press_estop_toggle(self):
        import listener

        det = listener.DLongPressToggle(threshold_ns=700_000_000)
        # Must see all-released first; startup held D does not trigger.
        self.assertFalse(det.feed(0, (282, 282, 282, 1722), 1))
        self.assertFalse(det.feed(1_000_000_000, (282, 282, 282, 1722), 1))
        # Release -> standalone D hold >= 0.7s fires exactly once until released.
        self.assertFalse(det.feed(1_100_000_000, (282, 282, 282, 282), 1))
        self.assertFalse(det.feed(1_200_000_000, (282, 282, 282, 1722), 1))
        self.assertFalse(det.feed(1_850_000_000, (282, 282, 282, 1722), 1))
        self.assertTrue(det.feed(1_900_000_000, (282, 282, 282, 1722), 1))
        self.assertFalse(det.feed(3_000_000_000, (282, 282, 282, 1722), 1))
        # Release and hold D again -> fires second time (clear estop).
        self.assertFalse(det.feed(3_100_000_000, (282, 282, 282, 282), 1))
        self.assertFalse(det.feed(3_200_000_000, (282, 282, 282, 1722), 1))
        self.assertTrue(det.feed(3_900_000_000, (282, 282, 282, 1722), 1))
        # Pressing C together with D (factory C+D stop) cancels standalone D hold.
        self.assertFalse(det.feed(4_000_000_000, (282, 282, 282, 282), 1))
        self.assertFalse(det.feed(4_100_000_000, (282, 282, 282, 1722), 1))
        self.assertFalse(det.feed(4_400_000_000, (282, 282, 1722, 1722), 1))
        self.assertFalse(det.feed(5_500_000_000, (282, 282, 282, 1722), 1))
        # Estop blocks start-vr / record-start in dispatch.allowed, but allows record-stop.
        common.write_json(
            self.run / "state.json",
            dict(time=time.time(), eligible=True, vr_present=False, vr_ready=True, record="录制中"),
        )
        (self.run / "estop").touch()
        with self.assertRaises(ValueError):
            dispatch.allowed("start-vr")
        with self.assertRaises(ValueError):
            dispatch.allowed("record-start")
        dispatch.allowed("record-stop")

    def test_nas_upload_queue_and_security(self):
        import nas_upload

        demo_dir = self.root / "bags" / "demonstration"
        demo_dir.mkdir(parents=True)
        b1 = demo_dir / "ep1.bag"
        b2 = demo_dir / "ep2.bag"
        b1.write_bytes(b"a" * 16)
        b2.write_bytes(b"b" * 32)
        (demo_dir / "ep3.bag.active").write_bytes(b"writing")

        def resolve_local(rel_path):
            parts = Path(rel_path).parts
            if (
                len(parts) != 2
                or any(p in ("", ".", "..") or p.startswith(".") for p in parts)
                or not parts[1].endswith(".bag")
            ):
                raise ValueError("仅允许操作已保存的 .bag 文件")
            target = (self.root / "bags" / parts[0] / parts[1]).resolve()
            if not target.is_file():
                raise FileNotFoundError("文件不存在")
            return "%s/%s" % (parts[0], parts[1]), target

        nas_cfg = self.root / "h12_nas.local.json"
        # Unconfigured NAS rejects enqueue
        up_unconf = nas_upload.NasUploader(resolve_local, config_path=nas_cfg)
        self.assertFalse(up_unconf.status()["configured"])
        with self.assertRaises(ValueError):
            up_unconf.enqueue(["demonstration/ep1.bag"])

        nas_cfg.write_text(
            json.dumps(
                {
                    "host": "nas.example.test",
                    "port": 6023,
                    "share": "NAS",
                    "remote_dir": "kuravo_bags",
                    "user": "tester",
                    "password": "TopSecretPassword123",
                }
            ),
            encoding="utf-8",
        )
        uploaded = []

        def fake_transport(local_path, rel_path, cfg, on_progress):
            on_progress(local_path.stat().st_size, local_path.stat().st_size)
            if rel_path.endswith("ep2.bag"):
                raise RuntimeError("auth failed for TopSecretPassword123")
            uploaded.append((rel_path, cfg["port"], cfg["share"], cfg["remote_dir"]))

        up = nas_upload.NasUploader(
            resolve_local, config_path=nas_cfg, transport=fake_transport
        )
        self.assertTrue(up.status()["configured"])
        self.assertEqual(up.status()["target"], "NAS/kuravo_bags")
        # Path traversal & .bag.active rejected
        for bad in ("../config", "demonstration/ep3.bag.active"):
            with self.assertRaises(ValueError):
                up.enqueue([bad])

        up.enqueue(["demonstration/ep1.bag", "demonstration/ep2.bag"])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            st = up.status()
            if not st["running"] and not st["queue"]:
                break
            time.sleep(0.02)
        st = up.status()
        self.assertEqual(uploaded, [("demonstration/ep1.bag", 6023, "NAS", "kuravo_bags")])
        self.assertIn("demonstration/ep1.bag", st["done"])
        self.assertIn("demonstration/ep2.bag", st["errors"])
        # Password must never appear in error messages or status output
        self.assertNotIn("TopSecretPassword123", json.dumps(st))

    def test_hold_requires_recent_actual_feedback(self):
        sys.path.insert(0, str(common.OPERATE / "kuavo_quest_head"))
        from arm_capture import ArmCapture

        arm = ArmCapture([(-90, 90)] * 14, clock=lambda: 10.0)
        arm.mode = "hold"
        arm.held = arm.feedback = arm.echo = (0.0,) * 14
        arm.mode_at = arm.feedback_at = arm.echo_at = 10.0
        arm.mpc_modes = (2, 2)
        self.assertTrue(arm.hold_feedback()[0])
        arm.echo = (3.0,) * 14
        self.assertFalse(arm.hold_feedback()[0])
        arm.feedback_at = 9.0
        self.assertFalse(arm.hold_feedback()[0])

    def test_stale_camera_and_latest_frame(self):
        sys.path.insert(0, str(common.OPERATE / "quest_usb_video"))
        import cv2
        import numpy as np
        import rospy
        from sensor_msgs.msg import CompressedImage
        from composite import compose, store_image

        latest = {}
        msg = CompressedImage()
        msg.header.seq = 9
        msg.header.stamp = rospy.Time.from_sec(time.time())
        ok, jpg = cv2.imencode(".jpg", np.zeros((8, 8, 3), dtype=np.uint8))
        self.assertTrue(ok)
        msg.data = jpg.tobytes()
        store_image(latest, msg, "head")
        stamp = latest["head"][0]
        store_image(latest, msg, "head")
        self.assertEqual(stamp, latest["head"][0])
        self.assertEqual(compose(latest, 0.5)[1], ["head"])
        msg.header.stamp = rospy.Time.from_sec(time.time() - 10)
        store_image(latest, msg, "left_wrist")
        self.assertNotIn("left_wrist", latest)

    def test_recover_copy(self):
        import hashlib
        import shutil
        import subprocess

        sys.path.insert(0, str(common.ROOT / "record"))
        import check_bag
        from rosbag import Bag

        record = self.root / "record"
        record.mkdir()
        shutil.copy(common.ROOT / "record/check_bag.py", record)
        original = self.root / "bags/interrupted.bag.active"
        # Flush real bag chunks and exit without closing or writing the final index.
        script = """import os,sys,rosbag,rospy
from std_msgs.msg import String
b=rosbag.Bag(sys.argv[1],'w')
for i in range(9):
 for topic in sys.argv[2:]:
  b.write(topic,String('sample'),rospy.Time.from_sec(100+i*.5))
b.flush()
b._file.flush()
os._exit(0)
"""
        subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(original),
                *check_bag.CAMERAS,
                *check_bag.STATES,
                *check_bag.COMMANDS,
            ],
            check=True,
        )
        before = hashlib.sha256(original.read_bytes()).digest()
        storage.recover(original)
        self.assertEqual(before, hashlib.sha256(original.read_bytes()).digest())
        copies = list((self.root / "bags").glob("recovery-*/interrupted.bag"))
        self.assertEqual(len(copies), 1)
        with Bag(str(copies[0])) as bag:
            self.assertGreater(bag.get_message_count(), 0)

    def test_first_frame_and_rearm(self):
        sys.path.insert(0, str(common.OPERATE))
        from h12_button_observer import ButtonObserver

        obs = ButtonObserver()

        def feed(t, b, sbus):
            return obs.feed(t * 1000000, (1002, 282), (282, b, 282, 282), sbus)

        for args in (
            (0, 282, 1),
            (1, 1722, 1),
            (2, 282, 0),
            (100, 1722, 1),
            (232, 282, 1),
            (500, 282, 1),
            (501, 1722, 1),
        ):
            self.assertIsNone(feed(*args))
        self.assertEqual(feed(633, 282, 1), ((1002, 282), "B", 132000000))


if __name__ == "__main__":
    unittest.main()
