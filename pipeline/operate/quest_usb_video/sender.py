"""Send three ROS cameras to one local Quest WebRTC client over ADB."""
import asyncio
import json
import logging
import os
import time

import av
import cv2
import rospy
import websockets
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.sdp import candidate_from_sdp
from sensor_msgs.msg import CompressedImage


from pathlib import Path
from composite import CAMERAS, compose, store_image
from preview_frame import PreviewFrame
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'h12'))

capture_enabled = (Path(__file__).resolve().parents[1] / 'h12_capture.json').is_file()
preview = PreviewFrame() if capture_enabled else None
status_line = ''
status_updated = 0.0


def overlay():
    global status_line, status_updated
    from common import RUN, read_json, recent
    now = time.monotonic()
    if now-status_updated >= .5:
        status_updated = now
        data = read_json(RUN/'state.json')
        if not recent(data,3):
            status_line = 'H12 STATUS UNKNOWN'
        else:
            labels = {'录制中':'REC', '录制中断':'INTERRUPTED','已保存':'SAVED',
                      '启动或保存中':'PENDING','已落盘待检查':'CHECKING','数据检查失败':'BAG CHECK FAILED','空闲':'IDLE'}
            result = data.get('result',{})
            status_line = 'VR %s  |  %s  |  %s GiB' % (
                'READY' if data.get('vr_ready') else 'WAIT',
                labels.get(data.get('record'),'UNKNOWN'),data.get('free_gib','?'))
            if data.get('estop'):
                phase = (data.get('estop_status') or {}).get('phase', 'requested')
                if phase == 'confirmed':
                    prefix = 'ESTOP CONFIRMED (HOLD D 1.1s)'
                elif phase == 'failed':
                    prefix = 'ESTOP UNCONFIRMED - CHECK ROBOT!'
                else:
                    prefix = 'ESTOP REQUESTED - CONFIRMING...'
                status_line = prefix + '  |  ' + status_line
            if result and time.time()-result.get('time',0)<15:
                status_line += '  |  %s %s' % (result.get('action',''), 'OK' if result.get('ok') else 'FAILED')
    return status_line

latest = {}


def image_received(message, camera):
    if capture_enabled:
        store_image(latest,message,camera)
    else:
        latest[camera] = (time.monotonic(), message.data, None)


class CameraTrack(VideoStreamTrack):
    async def recv(self):
        pts, base = await self.next_timestamp()
        canvas, fresh = compose(latest)
        if preview is not None:
            text = overlay()
            cv2.putText(canvas, text, (36, 35), cv2.FONT_HERSHEY_SIMPLEX, .7, (255,255,255), 2)
            preview.offer(canvas, fresh)
        # Quest MR App renders the incoming WebRTC surface rotated 180 deg;
        # pre-rotate the upright composite so head, wrists, and text all appear upright in VR.
        quest_canvas = cv2.rotate(canvas, cv2.ROTATE_180)
        frame = av.VideoFrame.from_ndarray(quest_canvas, format="bgr24")
        frame.pts, frame.time_base = pts, base
        return frame


async def report_stats(pc):
    while True:
        await asyncio.sleep(5)
        report = await pc.getStats()
        sent = sum(item.packetsSent for item in report.values() if item.type == "outbound-rtp")
        received = [item.packetsReceived for item in report.values() if item.type == "remote-inbound-rtp"]
        fresh = [camera for camera, (stamp, _, _) in latest.copy().items() if time.monotonic() - stamp < 1]
        rtt = [getattr(item,"roundTripTime",None) for item in report.values() if item.type == "remote-inbound-rtp"]
        print("media", pc.connectionState, "sent", sent, "remote received", received, "cameras", fresh, "rtt_s", rtt, flush=True)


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
    _subs = [rospy.Subscriber("/"+name+"_camera/color/image_raw/compressed", CompressedImage,
                             image_received, name, queue_size=1,buff_size=2000000) for name in CAMERAS]
    async with websockets.serve(session,"127.0.0.1",17988):
        print("Waiting for Quest",flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    active = False
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
