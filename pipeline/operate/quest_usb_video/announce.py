"""Announce the USB WebSocket endpoint on the Quest loopback interface."""
import base64
import os
import subprocess
import time

from composite import get_layout
from kuavo_vr_events_pb2 import KuavoVrEvents


def camera_event(port, width, height):
    event = KuavoVrEvents(webrtc_signaling_url=":" + str(port))
    event.camera_info.width = width
    event.camera_info.height = height
    return event.SerializeToString()


if __name__ == "__main__":
    width, height, _ = get_layout()
    data = base64.b64encode(camera_event(17988, width, height)).decode()
    command = "for p in $(seq 10030 10040); do (echo "+data+" | base64 -d | timeout 2 toybox nc -u 127.0.0.1 $p >/dev/null) & done; wait"
    adb = os.environ.get("ADB", "adb")
    for _ in range(20):
        subprocess.run([adb, "-d", "shell", command], timeout=6, check=True)
        time.sleep(1)
