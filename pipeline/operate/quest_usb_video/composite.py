"""Shared layout for Quest and the H12 preview."""

import os
import time

try:
    import cv2
    import numpy as np
except ImportError:  # Allow announce.py to read layout dimensions without OpenCV.
    cv2 = None
    np = None

CAMERAS = ("head", "left_wrist", "right_wrist")

# (topic_key, display_label, (x, y, w, h), rotate_180)
# Head camera is physically mounted inverted 180 deg; on this robot the wrist USB cameras
# are swapped left/right relative to the operator view, and the physical right wrist camera
# (ROS left_wrist) is also inverted 180 deg (both horizontal & vertical flip), so correct
# placement, labels, and orientation in the display layer without altering ROS topics or bags.
#
# Quest MR App (QuadHeightResizer) keeps the VR panel width fixed and resizes panel height
# to width / (camera_info.width / camera_info.height) anchored at the bottom edge.
# Tiling left/right wrists on a second row directly below a slightly smaller centered head
# view avoids any overlap, enlarges both wrists (~2.29x area), and keeps all three views
# within a compact central cone instead of shrinking the whole strip into a thin ribbon.
LAYOUTS = {
    # Default: 960x800 (both multiples of 16), ~96px lower top edge in VR than 960x896
    # because Quest QuadHeightResizer anchors the bottom edge.
    # Head 616x462 (+1/6 vs 528x396) + centered wrists 384x288 each (1.51x area vs legacy PiP, zero overlap).
    "tiled": (
        960,
        800,
        (
            ("head", "head", (172, 42, 616, 462), True),
            ("right_wrist", "left_wrist", (92, 510, 384, 288), False),
            ("left_wrist", "right_wrist", (484, 510, 384, 288), True),
        ),
    ),
    # Taller option (960x896) with 1:1 native 640x480 head and full-size wrists 472x354.
    "tiled_tall": (
        960,
        896,
        (
            ("head", "head", (160, 44, 640, 480), True),
            ("right_wrist", "left_wrist", (4, 534, 472, 354), False),
            ("left_wrist", "right_wrist", (484, 534, 472, 354), True),
        ),
    ),
    # Larger head (736x552) with full half-width wrists (472x354) below.
    "tiled_large_head": (
        960,
        960,
        (
            ("head", "head", (112, 44, 736, 552), True),
            ("right_wrist", "left_wrist", (4, 602, 472, 354), False),
            ("left_wrist", "right_wrist", (484, 602, 472, 354), True),
        ),
    ),
    # Horizontal 3-column [left_wrist | head | right_wrist] (1552x528), wrists vertically centered.
    "side_by_side": (
        1552,
        528,
        (
            ("head", "head", (456, 44, 640, 480), True),
            ("right_wrist", "left_wrist", (4, 116, 448, 336), False),
            ("left_wrist", "right_wrist", (1100, 116, 448, 336), True),
        ),
    ),
    # Legacy picture-in-picture overlay layout (960x720) for quick rollback/comparison.
    "pip": (
        960,
        720,
        (
            ("head", "head", (32, 48, 896, 672), True),
            ("right_wrist", "left_wrist", (40, 477, 312, 234), False),
            ("left_wrist", "right_wrist", (608, 477, 312, 234), True),
        ),
    ),
}

DEFAULT_LAYOUT = "tiled"


def get_layout(name=None):
    key = (name or os.environ.get("KUAVO_VR_LAYOUT") or DEFAULT_LAYOUT).strip()
    if key not in LAYOUTS:
        key = DEFAULT_LAYOUT
    return LAYOUTS[key]


CANVAS_WIDTH, CANVAS_HEIGHT, CAMERA_SPECS = get_layout()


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


def compose(latest, scale=1, layout=None):
    width, height, specs = get_layout(layout)
    canvas_w = int(width * scale)
    canvas_h = int(height * scale)
    canvas = np.zeros((canvas_h, canvas_w, 3), dtype=np.uint8)
    fresh = []
    pad = max(1, int(round(2 * scale)))
    for camera, display_name, rect, rotate_180 in specs:
        x, y, w, h = [int(n * scale) for n in rect]
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(canvas_w - 1, x + w + pad - 1), min(canvas_h - 1, y + h + pad - 1)
        border_color = (56, 56, 56) if camera != "head" else (40, 40, 40)
        cv2.rectangle(canvas, (x0, y0), (x1, y1), border_color, -1)
        stamp, data, _ = latest.get(camera, (0, None, None))
        if time.monotonic() - stamp < 1 and data:
            try:
                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            except cv2.error:
                image = None
            if image is not None:
                if rotate_180:
                    image = cv2.rotate(image, cv2.ROTATE_180)
                interp = (
                    cv2.INTER_AREA
                    if image.shape[1] > w or image.shape[0] > h
                    else cv2.INTER_LINEAR
                )
                canvas[y : y + h, x : x + w] = cv2.resize(
                    image, (w, h), interpolation=interp
                )
                fresh.append(camera)
        label = display_name if camera in fresh else display_name + " OFFLINE"
        origin = (x + max(4, int(6 * scale)), y + max(12, int(24 * scale)))
        font_scale = 0.65 * scale
        thickness = max(1, int(2 * scale))
        cv2.putText(
            canvas,
            label,
            origin,
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (0, 0, 0),
            thickness + 2,
            cv2.LINE_AA,
        )
        cv2.putText(
            canvas,
            label,
            origin,
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (255, 255, 255),
            thickness,
            cv2.LINE_AA,
        )
    return canvas, fresh
