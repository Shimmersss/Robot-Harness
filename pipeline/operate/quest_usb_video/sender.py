"""Send three ROS cameras to one local Quest WebRTC client over ADB."""
import asyncio
import json
import logging
import os
import time

import av
import cv2
import numpy as np
import rospy
import websockets
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.sdp import candidate_from_sdp
from sensor_msgs.msg import CompressedImage


CAMERAS = ("head", "left_wrist", "right_wrist")
# Bottom-align the complete 4:3 view on the fixed 960 x 720 Quest surface.
CAMERA_LAYOUT = ((32, 48, 896, 672), (40, 477, 312, 234), (608, 477, 312, 234))
latest = {}


def image_received(message, camera):
    latest[camera] = (time.monotonic(), message.data)


class CameraTrack(VideoStreamTrack):
    async def recv(self):
        pts, base = await self.next_timestamp()
        canvas = np.zeros((720, 960, 3), dtype=np.uint8)
        for camera, (x, y, w, h) in zip(CAMERAS, CAMERA_LAYOUT):
            if camera != "head":
                cv2.rectangle(canvas, (x-2, y-2), (x+w+1, y+h+1), (28, 28, 28), -1)
            stamp, data = latest.get(camera, (0, None))
            fresh = time.monotonic() - stamp < 1
            if fresh:
                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if image is not None:
                    canvas[y:y+h, x:x+w] = cv2.resize(image, (w, h))
            cv2.putText(canvas, camera if fresh else camera+" OFFLINE", (x+8,y+24),
                        cv2.FONT_HERSHEY_SIMPLEX, .65, (255,255,255), 2)
        frame = av.VideoFrame.from_ndarray(canvas, format="bgr24")
        frame.pts, frame.time_base = pts, base
        return frame


async def report_stats(pc):
    while True:
        await asyncio.sleep(5)
        report = await pc.getStats()
        sent = sum(item.packetsSent for item in report.values() if item.type == "outbound-rtp")
        received = [item.packetsReceived for item in report.values() if item.type == "remote-inbound-rtp"]
        fresh = [camera for camera, (stamp, _) in latest.items() if time.monotonic() - stamp < 1]
        print("media", pc.connectionState, "sent", sent, "remote received", received, "cameras", fresh, flush=True)


async def session(ws, path):
    global active
    if active:
        await ws.close()
        return
    active = True
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    monitor = None
    try:
        print("App websocket connected", await asyncio.wait_for(ws.recv(), 8), flush=True)
        pc.on("connectionstatechange", lambda: print("WebRTC", pc.connectionState, flush=True))
        pc.addTrack(CameraTrack())
        await pc.setLocalDescription(await pc.createOffer())
        lines = pc.localDescription.sdp.splitlines()
        endpoint = os.environ.get("QUEST_VIDEO_IP", "192.168.26.1")
        candidates = [line for line in lines if line.startswith("a=candidate:")
                      and line.split()[4] == endpoint and " udp " in line.lower()]
        if not candidates:
            raise RuntimeError("No ICE candidate on configured video address " + endpoint)
        offer = [line for line in lines if not line.startswith("a=candidate:") or line in candidates]
        offer = ["c=IN IP4 " + endpoint if line.startswith("c=IN IP4 ") else line for line in offer]
        await ws.send(json.dumps({"type": "offer", "sdp": "\r\n".join(offer) + "\r\n"}))
        monitor = asyncio.create_task(report_stats(pc))
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("sdp"):
                print("App SDP answer received", flush=True)
                await pc.setRemoteDescription(RTCSessionDescription(sdp=msg["sdp"],type="answer"))
            elif msg.get("candidate") and pc.remoteDescription:
                c = candidate_from_sdp(msg["candidate"].split(":",1)[-1])
                if c.protocol.lower() == "udp" and c.component == 1:
                    if c.ip != os.environ.get("QUEST_TUN_IP", "10.0.0.2"):
                        continue
                    c.sdpMid, c.sdpMLineIndex = msg.get("sdpMid"), msg.get("sdpMLineIndex",0)
                    await pc.addIceCandidate(c)
    finally:
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        await pc.close()
        active = False


async def main():
    rospy.init_node("quest_usb_video_sender",anonymous=True,disable_signals=True)
    subs = [rospy.Subscriber("/"+name+"_camera/color/image_raw/compressed", CompressedImage,
                             image_received, name, queue_size=1,buff_size=2000000) for name in CAMERAS]
    async with websockets.serve(session,"127.0.0.1",17988):
        print("Waiting for Quest",flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    active = False
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
