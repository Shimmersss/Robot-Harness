"""手柄震动的离线测试：帧格式、接触判定、发送策略、TCP 客户端。不需要 ROS 和头显。

    python3 -m unittest pipeline/operate/quest_usb_video/test_haptic.py
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import haptic  # noqa: E402
from haptic import (BOTH, CONTINUOUS, LEFT, RIGHT, STOP, ContactDetector, HandHaptics,  # noqa: E402
                    HapticPolicy, QuestHapticClient, pack_command, unpack_command)


class FakeQuest:
    """模拟 Quest 侧 18000：一次接一个客户端，按 20 字节切帧。"""

    def __init__(self, port=0):
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", port))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]
        self.frames, self.connections = [], 0
        self.conn = None
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.closed.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.conn = conn
            self.connections += 1
            buf = b""
            while True:
                try:
                    data = conn.recv(4096)
                except OSError:
                    break
                if not data:
                    break
                buf += data
                while len(buf) >= 20:
                    self.frames.append(unpack_command(buf[:20]))
                    buf = buf[20:]
            conn.close()

    def kick(self):
        if self.conn is not None:
            try:
                self.conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self):
        self.closed.set()
        self.kick()
        try:
            self.server.shutdown(socket.SHUT_RDWR)  # 解除阻塞中的 accept，端口随即不可连
        except OSError:
            pass
        self.server.close()
        self.thread.join(1)

    def wait_frames(self, n, timeout=2.0):
        end = time.time() + timeout
        while len(self.frames) < n and time.time() < end:
            time.sleep(0.01)
        return self.frames


def state(pos, vel, eff):
    return list(pos), list(vel), list(eff)


class PacketTest(unittest.TestCase):
    def test_layout_matches_interface_doc(self):
        data = pack_command(LEFT, haptic.PULSE, 0.5, 0.6, 120, 7)
        self.assertEqual(len(data), 20)
        self.assertEqual(data[:4], b"KHPT")
        self.assertEqual(data[4:8], bytes([1, LEFT, haptic.PULSE, 0]))
        self.assertEqual(data[16:18], (120).to_bytes(2, "little"))
        self.assertEqual(data[18:20], (7).to_bytes(2, "little"))
        frame = unpack_command(data)
        self.assertAlmostEqual(frame["frequency"], 0.5)
        self.assertAlmostEqual(frame["amplitude"], 0.6, places=6)

    def test_clamps_and_rejects(self):
        frame = unpack_command(pack_command(BOTH, CONTINUOUS, 3.0, -1.0, 70000, 70000))
        self.assertEqual((frame["frequency"], frame["amplitude"]), (1.0, 0.0))
        self.assertEqual(frame["sequence"], 70000 & 0xFFFF)
        with self.assertRaises(ValueError):
            pack_command(4, CONTINUOUS)
        with self.assertRaises(ValueError):
            pack_command(LEFT, 3)


class DetectorTest(unittest.TestCase):
    """数值取自 2026-12-02 叠方块 Bag 的实测段。"""

    def run_series(self, det, samples, cmd, dt=0.005):
        t, seen = 0.0, []
        for pos, vel, eff in samples:
            seen.append(det.update(t, pos, vel, eff, cmd))
            t += dt
        return seen

    def test_blocked_fingers_are_contact(self):
        det = ContactDetector()
        held = ([83, 99, 58, 53, 99, 99], [0] * 6, [370, 0, 380, 370, 0, 0])
        seen = self.run_series(det, [held] * 20, [97, 100, 97, 97, 97, 97])
        self.assertFalse(seen[5])            # 30 ms 内不确认
        self.assertTrue(seen[-1])
        self.assertEqual(det.contact, [True, False, True, True, False, False])
        self.assertAlmostEqual(det.strength, (380 - 250) / 200.0)

    def test_free_closing_and_full_close_are_not_contact(self):
        det = ContactDetector()
        moving = ([56, 99, 39, 45, 40, 40], [40, 0, 36, 45, 40, 40], [118, 0, 159, 92, 180, 180])
        closed = ([99] * 6, [0] * 6, [2, 0, 0, 0, 2, 4])
        # 合到底但 effort 偶有偏高：指令与位置差距不足，也不算接触。
        stalled_at_end = ([97] * 6, [0] * 6, [300] * 6)
        for sample in (moving, closed, stalled_at_end):
            self.assertFalse(any(self.run_series(det, [sample] * 40, [98] * 6)))

    def test_without_command_uses_effort_and_velocity(self):
        det = ContactDetector()
        held = ([83] * 6, [0] * 6, [370] * 6)
        self.assertTrue(self.run_series(det, [held] * 20, None)[-1])

    def test_release_has_hysteresis(self):
        det = ContactDetector()
        cmd = [97] * 6
        self.run_series(det, [([60] * 6, [0] * 6, [370] * 6)] * 20, cmd)
        # effort 落到 200（仍高于松开阈值 150）保持接触
        self.assertTrue(self.run_series(det, [([60] * 6, [0] * 6, [200] * 6)] * 40, cmd)[-1])
        # 松开：40 ms 抖动不放，持续 60 ms 以上才放
        seen = self.run_series(det, [([20] * 6, [30] * 6, [50] * 6)] * 20, cmd)
        self.assertTrue(seen[7])
        self.assertFalse(seen[-1])


class PolicyTest(unittest.TestCase):
    def test_onset_burst_hold_release(self):
        p = HapticPolicy()
        self.assertEqual(p.tick(0.0, {}), [])
        out = p.tick(0.0, {RIGHT: (True, 0.5)})
        self.assertEqual(out, [(RIGHT, CONTINUOUS, 0.5, 0.8)])
        out = p.tick(0.2, {RIGHT: (True, 0.5)})
        self.assertEqual(out[0][:2], (RIGHT, CONTINUOUS))
        self.assertAlmostEqual(out[0][3], 0.25 + 0.35 * 0.5)
        # 左手加入、右手保持
        out = p.tick(0.25, {RIGHT: (True, 0.0), LEFT: (True, 1.0)})
        self.assertEqual({c for c, *_ in out}, {LEFT, RIGHT})
        # 只放左手：左手 amplitude 0，右手继续
        out = p.tick(0.3, {RIGHT: (True, 0.0), LEFT: (False, 0.0)})
        self.assertIn((LEFT, CONTINUOUS, 0.0, 0.0), out)
        self.assertTrue(any(c == RIGHT and a > 0 for c, _m, _f, a in out))
        # 全部松开：一次停止帧，之后静默
        self.assertEqual(p.tick(0.35, {RIGHT: (False, 0.0)}), [(BOTH, STOP, 0.0, 0.0)])
        self.assertEqual(p.tick(0.4, {}), [])

    def test_disabled_or_stale_stops(self):
        p = HapticPolicy()
        p.tick(0.0, {LEFT: (True, 1.0)})
        self.assertEqual(p.tick(0.03, None), [(BOTH, STOP, 0.0, 0.0)])
        # 重新接触时重新给开头的强震
        self.assertEqual(p.tick(0.06, {LEFT: (True, 1.0)})[0][3], 0.8)


class HandHapticsTest(unittest.TestCase):
    def feed(self, h, t0, n, left6, right6, cmd=(97,) * 6):
        for i in range(n):
            t = t0 + i * 0.005
            h.on_command(t, cmd, cmd)
            pos = list(left6[0]) + list(right6[0])
            vel = list(left6[1]) + list(right6[1])
            eff = list(left6[2]) + list(right6[2])
            h.on_state(t, pos, vel, eff)
        return t0 + n * 0.005

    def test_swapped_hands_routes_ros_left_to_right_controller(self):
        held = ([83] * 6, [0] * 6, [370] * 6)
        free = ([0] * 6, [0] * 6, [0] * 6)
        h = HandHaptics("swapped_hands")
        t = self.feed(h, 0.0, 20, held, free)
        self.assertEqual(h.contacts(t)[RIGHT][0], True)
        self.assertEqual(h.contacts(t)[LEFT][0], False)
        h = HandHaptics("standard")
        t = self.feed(h, 0.0, 20, held, free)
        self.assertEqual(h.contacts(t)[LEFT][0], True)

    def test_stale_state_stops_and_resets(self):
        held = ([83] * 6, [0] * 6, [370] * 6)
        h = HandHaptics()
        t = self.feed(h, 0.0, 20, held, held)
        self.assertTrue(h.tick(t))
        self.assertEqual(h.tick(t + 0.5), [(BOTH, STOP, 0.0, 0.0)])
        self.assertFalse(any(d.active for d in h.detectors))

    def test_disabled_mode_stops(self):
        held = ([83] * 6, [0] * 6, [370] * 6)
        h = HandHaptics()
        t = self.feed(h, 0.0, 20, held, held)
        h.tick(t)
        self.assertEqual(h.tick(t + 0.01, enabled=False), [(BOTH, STOP, 0.0, 0.0)])

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            HandHaptics("mirror")


class SessionPortTest(unittest.TestCase):
    def run_session(self, commands):
        # 载入实际会话函数，替换设备和后台进程操作。
        shell = """
source "$0" status >/dev/null
ADB=fake_adb
fake_adb() {
    if [[ $2 == get-state ]]; then
        echo "${DEVICE_STATE:-device}"
        return
    fi
    printf '%s\n' "$*"
    [[ ${FORWARD_FAIL:-0} == 0 ]]
}
background() { printf 'node %s\n' "$KUAVO_HAPTIC_PORT"; }
stop_process() { [[ ${STOP_FAIL:-0} == 0 ]]; }
"""
        with TemporaryDirectory() as home:
            (Path(home) / "kuavo_vla/quest_video").mkdir(parents=True)
            result = subprocess.run(
                ["/bin/bash", "-c", shell + commands, str(Path(__file__).with_name("session.sh").resolve())],
                env={"HOME": home, "PATH": os.defpath}, capture_output=True, text=True, check=True, timeout=5,
            )
        return result.stdout.splitlines(), result.stderr

    def test_custom_port_is_used_and_removed_even_when_environment_changes(self):
        lines, _ = self.run_session("""
KUAVO_HAPTIC_PORT=18042 start_haptic
[[ $(cat haptic.port) == 18042 ]]
KUAVO_HAPTIC_PORT=18043 start_haptic
STOP_FAIL=1 stop_haptic
[[ -f haptic.port ]]
DEVICE_STATE=offline stop_haptic
[[ -f haptic.port ]]
stop_haptic
[[ ! -e haptic.port ]]
""")
        self.assertEqual(lines, [
            "-d forward tcp:18042 tcp:18000", "node 18042",
            "-d forward tcp:18042 tcp:18000", "node 18042",
            "-d forward --remove tcp:18042",
        ])

    def test_disabled_invalid_and_failed_forward_keep_haptics_optional(self):
        lines, errors = self.run_session("""
KUAVO_HAPTIC=0 start_haptic
KUAVO_HAPTIC_PORT=65536 start_haptic
FORWARD_FAIL=1 start_haptic
[[ ! -e haptic.port ]]
start_haptic
stop_haptic
""")
        self.assertEqual(lines, [
            "-d forward tcp:18000 tcp:18000", "-d forward tcp:18000 tcp:18000",
            "node 18000", "-d forward --remove tcp:18000",
        ])
        self.assertIn("端口须为 1 到 65535", errors)
        self.assertIn("adb forward 失败", errors)


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.quest = FakeQuest()
        self.logs = []

    def tearDown(self):
        self.quest.close()

    def client(self, **kw):
        return QuestHapticClient(port=self.quest.port, adb="", retry_s=0.05, log=self.logs.append, **kw)

    def test_rebuild_forward_uses_configured_local_port_and_fixed_quest_port(self):
        client = QuestHapticClient(port=18042, adb="fake-adb", log=self.logs.append)
        with patch.object(haptic.subprocess, "run") as run:
            client.ensure_forward()
        self.assertEqual(run.call_args.args[0], ["fake-adb", "-d", "forward", "tcp:18042", "tcp:18000"])

    def test_heartbeat_then_close_sends_stop(self):
        c = self.client()
        for _ in range(5):
            self.assertTrue(c.send(RIGHT, CONTINUOUS, 0.5, 0.4))
        c.close()
        frames = self.quest.wait_frames(6)
        self.assertEqual(len(frames), 6)
        self.assertEqual([f["sequence"] for f in frames], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(f["magic"] == b"KHPT" and f["version"] == 1 for f in frames))
        self.assertEqual((frames[-1]["controller"], frames[-1]["mode"]), (BOTH, STOP))
        self.assertFalse(c.connected)

    def test_reconnects_after_server_drops(self):
        c = self.client()
        self.assertTrue(c.send(LEFT, CONTINUOUS, 0.5, 0.5))
        self.quest.wait_frames(1)
        self.quest.kick()
        time.sleep(0.05)
        ok = False
        end = time.time() + 2
        while time.time() < end and not ok:
            # 第一次发送可能仍进入内核缓冲；连续发直到检测到断开并重连成功。
            c.send(LEFT, CONTINUOUS, 0.5, 0.5)
            ok = self.quest.connections >= 2 and len(self.quest.frames) >= 2
            time.sleep(0.06)
        self.assertTrue(ok, self.logs)
        c.close()

    def test_unreachable_does_not_raise_and_throttles(self):
        self.quest.close()
        c = self.client()
        self.assertFalse(c.send(LEFT, CONTINUOUS, 0.5, 0.5))
        self.assertFalse(c.send(LEFT, CONTINUOUS, 0.5, 0.5))  # 节流期内不重连
        self.assertEqual(c.failures, 1)
        c.close()


if __name__ == "__main__":
    unittest.main()
