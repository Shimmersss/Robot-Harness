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

    def test_headless_choice_from_page(self):
        import preview

        def state(**extra):
            common.write_json(self.run / "state.json", dict(time=time.time(), **extra))

        flag = self.run / "headless"
        with patch.object(preview, "RUN", self.run), patch.object(
            preview, "config", {}, create=True
        ), patch.object(preview, "frames", create=True) as frames:
            frames.frame = (0, [], b"")
            server = preview.Server(("127.0.0.1", 0), preview.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:%d" % server.server_port

            def post(value, mime="application/json"):
                return json.load(
                    urllib.request.urlopen(
                        urllib.request.Request(
                            base + "/vr-mode",
                            data=json.dumps({"headless": value}).encode(),
                            headers={"Content-Type": mime},
                            method="POST",
                        )
                    )
                )

            def rejected(*args):
                before = flag.exists()
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    post(*args)
                self.assertEqual(caught.exception.code, 400)
                caught.exception.close()
                self.assertEqual(flag.exists(), before)

            def shown():
                return json.load(urllib.request.urlopen(base + "/status"))["headless"]

            try:
                rejected(True)  # 没有状态
                state(vr_present=False)
                self.assertFalse(shown())
                self.assertTrue(post(True)["headless"])
                self.assertTrue(flag.exists() and shown())
                for bad in ("true", 1, None):
                    rejected(bad)
                rejected(False, "text/plain")
                with dispatch.lock("starting.lock"):
                    rejected(False)
                state(vr_present=True)
                rejected(False)
                common.write_json(self.run / "state.json", dict(time=time.time() - 9))
                rejected(False)
                state(vr_present=False)
                self.assertFalse(post(False)["headless"])
                self.assertFalse(flag.exists() or shown())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_start_vr_uses_page_choice(self):
        import listener
        from types import SimpleNamespace

        key = next(k for k, action in listener.ACTIONS.items() if action == "start-vr")
        item = listener.Listener.__new__(listener.Listener)
        item.lock = threading.Lock()
        item.last_h12, item.sbus, item.link_epoch = time.monotonic(), True, 1
        item.raw_frame, item.factory_snapshot = None, (time.monotonic(), "stance", True)
        item.config = {"enable_actions": True}
        item.estop_detector = SimpleNamespace(feed=lambda *a, **k: False)
        item.observer = SimpleNamespace(feed=lambda *a: (key[0], key[1], 1))
        msg = SimpleNamespace(
            _connection_header={"callerid": "/h12pro_channel_publisher"},
            sbus_state=1,
            channels=[0] * 10,
        )
        for chosen, expected in ((False, "--usb"), (True, "--headless"), (False, "--usb")):
            if chosen:
                (self.run / "headless").touch()
            else:
                (self.run / "headless").unlink(missing_ok=True)
            item.jobs = {}
            with patch.object(listener, "RUN", self.run), patch.object(
                listener.subprocess, "Popen"
            ) as popen:
                item.channel(msg)
            self.assertEqual(popen.call_args[0][0][-3:], ["--h12", "start-vr", expected])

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

        det = listener.DLongPressToggle()
        sw_vr = (1002, 282)
        sw_rec = (282, 1002)
        rel = (282, 282, 282, 282)
        d_only = (282, 282, 282, 1722)
        c_only = (282, 282, 1722, 282)
        cd = (282, 282, 1722, 1722)

        def step(det_obj, t_ms, sw, lv, sbus=1, epoch=1, factory="stance", approved=True):
            return det_obj.feed(
                t_ms * 1_000_000, sw, lv, sbus,
                link_epoch=epoch, factory=factory, route_approved=approved,
            )

        # Must see all-released first; startup held D does not trigger.
        t = 0
        for _ in range(15):
            self.assertFalse(step(det, t, sw_vr, d_only))
            t += 100
        # Release -> standalone D hold: 700ms and 1000ms must NOT trigger (>1.0s vendor short-press boundary).
        self.assertFalse(step(det, t, sw_vr, rel))
        t += 100
        start = t
        for dt in range(0, 1050, 50):
            self.assertFalse(step(det, start + dt, sw_vr, d_only))
        # At >= 1050ms, fires exactly once until released.
        self.assertTrue(step(det, start + 1050, sw_vr, d_only))
        self.assertFalse(step(det, start + 1150, sw_vr, d_only))
        t = start + 1250
        # Release and hold D again on E左F中 -> fires second time (clear estop).
        self.assertFalse(step(det, t, sw_rec, rel))
        t += 100
        for dt in range(0, 1050, 50):
            self.assertFalse(step(det, t + dt, sw_rec, d_only))
        self.assertTrue(step(det, t + 1050, sw_rec, d_only))
        t += 1150

        # Switch change while holding D (持键换挡) cancels hold even if moved back.
        self.assertFalse(step(det, t, sw_vr, rel))
        t += 100
        for dt in range(0, 600, 100):
            self.assertFalse(step(det, t + dt, sw_vr, d_only))
        self.assertFalse(step(det, t + 650, (1002, 1002), d_only))
        for dt in range(700, 1500, 100):
            self.assertFalse(step(det, t + dt, sw_vr, d_only))
        t += 1600

        # Pressing C+D in both orders (D->C+D and C->C+D) cancels standalone D hold.
        self.assertFalse(step(det, t, sw_vr, rel))
        t += 100
        self.assertFalse(step(det, t, sw_vr, d_only))
        self.assertFalse(step(det, t + 100, sw_vr, cd))
        for dt in range(200, 1500, 100):
            self.assertFalse(step(det, t + dt, sw_vr, d_only))
        t += 1600
        self.assertFalse(step(det, t, sw_vr, rel))
        t += 100
        self.assertFalse(step(det, t, sw_vr, c_only))
        self.assertFalse(step(det, t + 100, sw_vr, cd))
        for dt in range(200, 1500, 100):
            self.assertFalse(step(det, t + dt, sw_vr, d_only))
        t += 1600

        # Disallowed switch positions & non-stance / unknown / unapproved states never trigger.
        for bad_sw in ((1722, 282), (1722, 1722), (282, 282), (1002, 1002), (282, 1722)):
            self.assertFalse(step(det, t, bad_sw, rel))
            t += 100
            for dt in range(0, 1300, 100):
                self.assertFalse(step(det, t + dt, bad_sw, d_only))
            t += 1400
        for bad_factory, approved in (
            ("unknown", True),
            ("initial", True),
            ("walk", True),
            ("trot", True),
            ("vr_remote_control", True),
            ("stance", False),
        ):
            self.assertFalse(step(det, t, sw_vr, rel, factory=bad_factory, approved=approved))
            t += 100
            for dt in range(0, 1300, 100):
                self.assertFalse(
                    step(det, t + dt, sw_vr, d_only, factory=bad_factory, approved=approved)
                )
            t += 1400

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

    def test_d_long_press_link_loss_and_recovery(self):
        import listener
        sys.path.insert(0, str(common.OPERATE))
        from h12_button_observer import ButtonObserver

        sw = (1002, 282)
        rel = (282, 282, 282, 282)
        d_only = (282, 282, 282, 1722)

        for initially_locked in (False, True):
            estop_file = self.run / "estop"
            if initially_locked:
                estop_file.touch()
            else:
                estop_file.unlink(missing_ok=True)
            det = listener.DLongPressToggle()
            obs = ButtonObserver()

            def feed_both(t_ms, lv, sbus=1, epoch=1):
                st = t_ms * 1_000_000
                fired = det.feed(st, sw, lv, sbus, link_epoch=epoch, factory="stance", route_approved=True)
                short_ev = obs.feed(st, sw, lv, sbus)
                return fired, short_ev

            # 1) Silent >250ms frame gap while D held; recovery first frame still has SBUS=1 and D held.
            self.assertEqual(feed_both(0, rel), (False, None))
            self.assertEqual(feed_both(50, d_only), (False, None))
            # Complete silence for 2000ms (> 250ms gap and > 1050ms hold!)
            self.assertEqual(feed_both(2050, d_only, sbus=1, epoch=2), (False, None))
            # Continuing to hold after recovery must NOT trigger
            for t in range(2150, 3500, 100):
                self.assertEqual(feed_both(t, d_only, sbus=1, epoch=2), (False, None))
            # First release after recovery must NOT trigger toggle OR short-press
            self.assertEqual(feed_both(3550, rel, sbus=1, epoch=2), (False, None))
            # Estop file state preserved across link loss!
            self.assertEqual(estop_file.exists(), initially_locked)

            # 2) SBUS=0 invalid frame mid-hold -> recovery with D held -> release does not trigger
            self.assertEqual(feed_both(3650, d_only, sbus=1, epoch=2), (False, None))
            self.assertEqual(feed_both(3750, d_only, sbus=0, epoch=3), (False, None))
            for t in range(3850, 5200, 100):
                self.assertEqual(feed_both(t, d_only, sbus=1, epoch=3), (False, None))
            self.assertEqual(feed_both(5250, rel, sbus=1, epoch=3), (False, None))
            self.assertEqual(estop_file.exists(), initially_locked)

            # 3) Fresh independent long-press after valid release triggers exactly once
            t0 = 5350
            for dt in range(0, 1050, 50):
                self.assertEqual(feed_both(t0 + dt, d_only, sbus=1, epoch=3), (False, None))
            self.assertEqual(feed_both(t0 + 1050, d_only, sbus=1, epoch=3), (True, None))
            self.assertEqual(feed_both(t0 + 1150, d_only, sbus=1, epoch=3), (False, None))

    def test_estop_confirmation_five_scenarios(self):
        import listener

        def run_case(
            mpc_fresh=True,
            cmd_errs=None,
            srv_errs=None,
            arm_seq=None,
            leg_seq=None,
        ):
            now = [100.0]
            updates = []
            arm_iter = iter(arm_seq or [(True, "已锁定，误差 0.20°")])
            leg_iter = iter(leg_seq or [(True, "步态 stance，速度 0.01 rad/s")])
            last_arm = [(True, "已锁定")]
            last_leg = [(True, "步态 stance")]

            def next_arm():
                try:
                    last_arm[0] = next(arm_iter)
                except StopIteration:
                    pass
                return last_arm[0]

            def next_leg():
                try:
                    last_leg[0] = next(leg_iter)
                except StopIteration:
                    pass
                return last_leg[0]

            def fake_sleep(dt):
                now[0] += dt

            final = listener.run_estop_confirmation(
                seq=1,
                requested_at=1000.0,
                is_active=lambda: True,
                get_mpc_fresh=lambda: mpc_fresh,
                send_stop_commands=lambda: list(cmd_errs or []),
                call_stop_services=lambda: list(srv_errs or []),
                check_arm_feedback=next_arm,
                check_leg_feedback=next_leg,
                on_update=lambda st, final=False: updates.append((st, final)),
                clock=lambda: now[0],
                wall_clock=lambda: 1000.0 + (now[0] - 100.0),
                sleep=fake_sleep,
                timeout_s=0.6,
                poll_interval_s=0.15,
            )
            return final, updates

        # 1) MPC expired -> failed, inhibit remains active
        st, _ = run_case(mpc_fresh=False)
        self.assertEqual(st["phase"], "failed")
        self.assertTrue(st["inhibit_active"])
        self.assertIn("MPC", st["summary"])

        # 2) Stop service failed -> failed even if arm/leg look still
        st, _ = run_case(srv_errs=["/interrupt_arm_traj 调用失败：timeout"])
        self.assertEqual(st["phase"], "failed")
        self.assertTrue(st["inhibit_active"])
        self.assertIn("interrupt_arm_traj", st["summary"])

        # 3) Arms not locked -> failed
        st, _ = run_case(arm_seq=[(False, "实测关节误差 4.50°")])
        self.assertEqual(st["phase"], "failed")
        self.assertFalse(st["arm"]["ok"])
        self.assertIn("双臂未确认锁定", st["summary"])

        # 4) Gait or leg velocity not converged -> failed
        st, _ = run_case(leg_seq=[(False, "当前步态为 walk（尚未回 stance）")])
        self.assertEqual(st["phase"], "failed")
        self.assertFalse(st["leg"]["ok"])
        self.assertIn("双腿未确认停稳", st["summary"])

        # 5) Normal feedback convergence: intermediate "requested" then final "confirmed"
        st, updates = run_case(
            arm_seq=[(False, "等待锁定"), (True, "已锁定，误差 0.12°")],
            leg_seq=[(False, "双腿仍在运动"), (True, "步态 stance，最大关节速度 0.010 rad/s")],
        )
        self.assertEqual(updates[0][0]["phase"], "requested")
        self.assertFalse(updates[0][1])
        self.assertEqual(st["phase"], "confirmed")
        self.assertTrue(st["arm"]["ok"])
        self.assertTrue(st["leg"]["ok"])
        self.assertGreaterEqual(st["updated_at"], st["requested_at"])

    def test_nas_non_destructive_python_and_cli(self):
        import io
        import subprocess
        import types
        import nas_upload

        cfg = {
            "host": "nas.example.test",
            "port": 1445,
            "share": "NAS",
            "remote_dir": "kuravo_bags",
            "user": "tester",
            "password": "TopSecretPassword123",
        }
        demo = self.root / "bags" / "demonstration"
        demo.mkdir(parents=True, exist_ok=True)
        local_v1 = demo / "ep1.bag"
        local_v1.write_bytes(b"ARCHIVE_V1_DATA")

        # --- Python smbprotocol path fault injection ---
        remote_fs = {}
        faults = {"write": None, "rename": None, "stat_after_rename": None}
        rename_failed_once = [False]

        class FakeStat:
            def __init__(self, size):
                self.st_size = size

        class FakeFile(io.BytesIO):
            def __init__(self, path):
                super().__init__()
                self._path = path

            def write(self, data):
                if faults["write"] is not None:
                    raise faults["write"]
                return super().write(data)

            def close(self):
                if not self.closed:
                    remote_fs[self._path] = self.getvalue()
                super().close()

        fake_smb = types.ModuleType("smbclient")
        fake_smb.register_session = lambda *a, **kw: None
        fake_smb.mkdir = lambda *a, **kw: None

        def fake_stat(path, **kw):
            if rename_failed_once[0] and faults["stat_after_rename"] is not None:
                raise faults["stat_after_rename"]
            if path not in remote_fs:
                raise FileNotFoundError(path)
            return FakeStat(len(remote_fs[path]))

        def fake_open(path, mode="rb", **kw):
            return FakeFile(path)

        def fake_remove(path, **kw):
            if path not in remote_fs:
                raise FileNotFoundError(path)
            del remote_fs[path]

        def fake_rename(src, dst, **kw):
            if faults["rename"] is not None:
                rename_failed_once[0] = True
                raise faults["rename"]
            if dst in remote_fs:
                raise OSError("STATUS_OBJECT_NAME_COLLISION")
            remote_fs[dst] = remote_fs.pop(src)

        fake_smb.stat = fake_stat
        fake_smb.open_file = fake_open
        fake_smb.remove = fake_remove
        fake_smb.rename = fake_rename

        remote_final_py = "\\\\nas.example.test\\NAS\\kuravo_bags\\demonstration\\ep1.bag"
        remote_part_py = remote_final_py + ".part"

        with patch.dict(sys.modules, {"smbclient": fake_smb}):
            # 1) Normal upload succeeds
            nas_upload._upload_with_smbprotocol(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            self.assertEqual(remote_fs[remote_final_py], b"ARCHIVE_V1_DATA")
            self.assertNotIn(remote_part_py, remote_fs)

            # 2) Same-name retry (same content) refused, old archive intact
            with self.assertRaises(RuntimeError):
                nas_upload._upload_with_smbprotocol(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            self.assertEqual(remote_fs[remote_final_py], b"ARCHIVE_V1_DATA")

            # 3) Different content with same name refused, old archive intact
            local_v1.write_bytes(b"NEW_DIFFERENT_CONTENT")
            with self.assertRaises(RuntimeError):
                nas_upload._upload_with_smbprotocol(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            self.assertEqual(remote_fs[remote_final_py], b"ARCHIVE_V1_DATA")

            # 4) Interrupted mid-upload on fresh target cleans .part, retry succeeds
            local_v2 = demo / "ep2.bag"
            local_v2.write_bytes(b"EP2_GOOD")
            faults["write"] = OSError("connection reset")
            with self.assertRaises(OSError):
                nas_upload._upload_with_smbprotocol(local_v2, "demonstration/ep2.bag", cfg, lambda s, t: None)
            faults["write"] = None
            self.assertEqual(remote_fs[remote_final_py], b"ARCHIVE_V1_DATA")
            nas_upload._upload_with_smbprotocol(local_v2, "demonstration/ep2.bag", cfg, lambda s, t: None)
            self.assertEqual(
                remote_fs["\\\\nas.example.test\\NAS\\kuravo_bags\\demonstration\\ep2.bag"],
                b"EP2_GOOD",
            )

            # 5) Commit failure / unknown commit result: never deletes existing archive
            local_v3 = demo / "ep3.bag"
            local_v3.write_bytes(b"EP3_DATA")
            faults["rename"] = OSError("network timeout during rename")
            faults["stat_after_rename"] = OSError("still unreachable")
            with self.assertRaises(RuntimeError) as ctx:
                nas_upload._upload_with_smbprotocol(local_v3, "demonstration/ep3.bag", cfg, lambda s, t: None)
            self.assertIn("提交结果未知", str(ctx.exception))
            self.assertEqual(remote_fs[remote_final_py], b"ARCHIVE_V1_DATA")
            faults["rename"] = None
            faults["stat_after_rename"] = None
            rename_failed_once[0] = False

        # --- CLI smbclient path fault injection ---
        cli_fs = {}
        cli_faults = {"rename_fail": False, "unknown_commit": False, "rename_attempted": False}

        def fake_subprocess_run(argv, stdout=None, stderr=None, timeout=None):
            cmd = argv[-1]
            if cmd.startswith("mkdir "):
                return subprocess.CompletedProcess(argv, 0, b"")
            if cmd.startswith("allinfo "):
                target = cmd.split('"')[1]
                if cli_faults["unknown_commit"] and cli_faults["rename_attempted"] and target.endswith("ep3.bag"):
                    return subprocess.CompletedProcess(argv, 1, b"NT_STATUS_IO_TIMEOUT")
                if target in cli_fs:
                    body = ("stream: [::$DATA], %d bytes\n" % len(cli_fs[target])).encode()
                    return subprocess.CompletedProcess(argv, 0, body)
                return subprocess.CompletedProcess(argv, 1, b"NT_STATUS_OBJECT_NAME_NOT_FOUND")
            if cmd.startswith("put "):
                parts = cmd.split('"')
                cli_fs[parts[3]] = Path(parts[1]).read_bytes()
                return subprocess.CompletedProcess(argv, 0, b"")
            if cmd.startswith("del "):
                target = cmd.split('"')[1]
                # Never allowed to delete final archive!
                self.assertTrue(target.endswith(".part"), "CLI path must never delete final archive: " + target)
                cli_fs.pop(target, None)
                return subprocess.CompletedProcess(argv, 0, b"")
            if cmd.startswith("rename "):
                parts = cmd.split('"')
                cli_faults["rename_attempted"] = True
                if cli_faults["rename_fail"]:
                    return subprocess.CompletedProcess(argv, 1, b"NT_STATUS_CONNECTION_DISCONNECTED")
                if parts[3] in cli_fs:
                    return subprocess.CompletedProcess(argv, 1, b"NT_STATUS_OBJECT_NAME_COLLISION")
                cli_fs[parts[3]] = cli_fs.pop(parts[1])
                return subprocess.CompletedProcess(argv, 0, b"")
            raise AssertionError("Unexpected smbclient command: " + cmd)

        local_v1.write_bytes(b"CLI_V1_DATA")
        with patch.object(nas_upload.shutil, "which", return_value="/usr/bin/smbclient"), patch.object(
            nas_upload.subprocess, "run", side_effect=fake_subprocess_run
        ):
            nas_upload._upload_with_smbclient_cli(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            self.assertEqual(cli_fs["kuravo_bags/demonstration/ep1.bag"], b"CLI_V1_DATA")
            # Same-name retry & different-content same-name both preserve old archive
            with self.assertRaises(RuntimeError):
                nas_upload._upload_with_smbclient_cli(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            local_v1.write_bytes(b"CLI_V2_OVERWRITE_ATTEMPT")
            with self.assertRaises(RuntimeError):
                nas_upload._upload_with_smbclient_cli(local_v1, "demonstration/ep1.bag", cfg, lambda s, t: None)
            self.assertEqual(cli_fs["kuravo_bags/demonstration/ep1.bag"], b"CLI_V1_DATA")
            # Commit failure with unknown state
            cli_faults["rename_attempted"] = False
            cli_faults["rename_fail"] = True
            cli_faults["unknown_commit"] = True
            with self.assertRaises(RuntimeError) as ctx:
                nas_upload._upload_with_smbclient_cli(local_v3, "demonstration/ep3.bag", cfg, lambda s, t: None)
            self.assertIn("提交结果未知", str(ctx.exception))
            self.assertEqual(cli_fs["kuravo_bags/demonstration/ep1.bag"], b"CLI_V1_DATA")

    def test_preview_html_auto_refresh_and_selection(self):
        import re
        import shutil
        import subprocess

        html = (common.OPERATE / "h12/preview.html").read_text(encoding="utf-8")
        m = re.search(r"<script>([\s\S]*?)</script>", html)
        self.assertIsNotNone(m)
        js = m.group(1)
        # Ensure ES5 compatibility (no optional catch, no const/let/=>)
        self.assertNotIn("catch {", js)
        self.assertNotIn("=>", js)
        node = shutil.which("node")
        if not node:
            return
        # Syntax check
        script_file = self.root / "preview_check.js"
        script_file.write_text(js, encoding="utf-8")
        subprocess.run([node, "--check", str(script_file)], check=True)
        # Behavioral check of shouldRefreshBags, selection preservation, and out-of-order guard
        harness = """
const fs = require("fs");
const assert = require("assert");
const src = fs.readFileSync(process.argv[1], "utf8");
const m = src.match(/var ACTIVE_RECORDS[\\s\\S]*?function shouldRefreshBags[\\s\\S]*?\\n      \\}/);
if (!m) throw new Error("shouldRefreshBags not found");
eval(m[0]);
// 1) Same bag path transitioning from active/pending -> saved/checking/failed/interrupted MUST refresh
assert.strictEqual(shouldRefreshBags("b/1.bag", "录制中", "b/1.bag", "启动或保存中"), false);
assert.strictEqual(shouldRefreshBags("b/1.bag", "启动或保存中", "b/1.bag", "已保存"), true);
assert.strictEqual(shouldRefreshBags("b/1.bag", "录制中", "b/1.bag", "已落盘待检查"), true);
assert.strictEqual(shouldRefreshBags("b/1.bag", "录制中", "b/1.bag", "数据检查失败"), true);
assert.strictEqual(shouldRefreshBags("b/1.bag", "录制中", "b/1.bag", "录制中断"), true);
assert.strictEqual(shouldRefreshBags("b/1.bag", "已保存", "b/1.bag", "已保存"), false);
assert.strictEqual(shouldRefreshBags("", "空闲", "b/2.bag", "录制中"), true);
// 2) pruneSelectedPaths keeps still-existing checked bags and drops active/removed ones
const pm = src.match(/function pruneSelectedPaths\\(\\)[\\s\\S]*?\\n      \\}/);
if (!pm) throw new Error("pruneSelectedPaths not found");
var selectedPaths = {"t/old.bag": true, "t/gone.bag": true, "t/act.bag": true};
var currentBags = [
  {path: "t/old.bag", active: false},
  {path: "t/new.bag", active: false},
  {path: "t/act.bag", active: true}
];
eval(pm[0]);
pruneSelectedPaths();
assert.deepStrictEqual(selectedPaths, {"t/old.bag": true});
// 3) Out-of-order guard & retry-error precedence exist in preview.html
assert.ok(src.indexOf("if (seq !== bagLoadSeq)") >= 0);
assert.ok(src.indexOf("currentNas.errors && currentNas.errors[item.path]") < src.indexOf("currentNas.done && currentNas.done[item.path]"));
console.log("JS_OK");
"""
        res = subprocess.run(
            [node, "-e", harness, str(script_file)],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("JS_OK", res.stdout)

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
                    "port": 1445,
                    "share": "NAS",
                    "remote_dir": "kuravo_bags",
                    "user": "tester",
                    "password": "TopSecretPassword123",
                }
            ),
            encoding="utf-8",
        )
        uploaded = []
        fail_ep1 = [False]

        def fake_transport(local_path, rel_path, cfg, on_progress):
            on_progress(local_path.stat().st_size, local_path.stat().st_size)
            if rel_path.endswith("ep2.bag"):
                raise RuntimeError("auth failed for TopSecretPassword123")
            if rel_path.endswith("ep1.bag") and fail_ep1[0]:
                raise RuntimeError("NAS 已存在同名归档")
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
        self.assertEqual(uploaded, [("demonstration/ep1.bag", 1445, "NAS", "kuravo_bags")])
        self.assertIn("demonstration/ep1.bag", st["done"])
        self.assertIn("demonstration/ep2.bag", st["errors"])
        # Password must never appear in error messages or status output
        self.assertNotIn("TopSecretPassword123", json.dumps(st))

        # Retrying a previously succeeded bag that now fails must clear done and report error
        fail_ep1[0] = True
        up.enqueue(["demonstration/ep1.bag"])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            st = up.status()
            if not st["running"] and not st["queue"]:
                break
            time.sleep(0.02)
        st = up.status()
        self.assertNotIn("demonstration/ep1.bag", st["done"])
        self.assertIn("demonstration/ep1.bag", st["errors"])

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
