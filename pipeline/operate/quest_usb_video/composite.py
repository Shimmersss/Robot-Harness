"""Shared layout for Quest and the H12 preview."""

import time

import cv2
import numpy as np

CAMERAS = ("head", "left_wrist", "right_wrist")
# (topic_key, display_label, (x, y, w, h), rotate_180)
# Head camera is physically mounted inverted 180 deg; on this robot the wrist USB cameras
# are swapped left/right relative to the operator view, so swap display placement/labels
# without altering ROS topics or recorded bags.
CAMERA_SPECS = (
    ("head", "head", (32, 48, 896, 672), True),
    ("right_wrist", "left_wrist", (40, 477, 312, 234), False),
    ("left_wrist", "right_wrist", (608, 477, 312, 234), False),
)


def store_image(latest, message, camera):
    # A republished old camera frame must not extend its own preview lifetime.
    source = message.header.stamp.to_sec()
    if source and not -0.25 <= time.time() - source < 1:
        return
    stamp = message.header.stamp.to_nsec(), message.header.seq
    previous = latest.get(camera)
    if previous and stamp != (0, 0) and stamp == previous[2]:
        return
    latest[camera] = time.monotonic(), message.data, stamp


def compose(latest, scale=1):
    canvas = np.zeros((int(720 * scale), int(960 * scale), 3), dtype=np.uint8)
    fresh = []
    for camera, display_name, rect, rotate_180 in CAMERA_SPECS:
        x, y, w, h = [int(n * scale) for n in rect]
        if camera != "head":
            cv2.rectangle(
                canvas, (x - 2, y - 2), (x + w + 1, y + h + 1), (28, 28, 28), -1
            )
        stamp, data, _ = latest.get(camera, (0, None, None))
        if time.monotonic() - stamp < 1 and data:
            try:
                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            except cv2.error:
                image = None
            if image is not None:
                if rotate_180:
                    image = cv2.rotate(image, cv2.ROTATE_180)
                canvas[y : y + h, x : x + w] = cv2.resize(image, (w, h))
                fresh.append(camera)
        label = display_name if camera in fresh else display_name + " OFFLINE"
        cv2.putText(
            canvas,
            label,
            (x + 4, y + max(12, int(24 * scale))),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65 * scale,
            (255, 255, 255),
            max(1, int(2 * scale)),
        )
    return canvas, fresh
