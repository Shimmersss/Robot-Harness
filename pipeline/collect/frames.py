"""给大模型看的拼图。头部相机倒装，拼图前转正；每格左上角写相机和时间。"""

from __future__ import annotations

import io

from pipeline.convert.bag_episode import CAMERA_KEYS

HEAD_ROTATION = 180
TILE = (384, 288)
SHORT_NAMES = dict(zip(CAMERA_KEYS, ("HEAD", "LEFT WRIST", "RIGHT WRIST")))


def _font(size):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow 10.1 之前不能指定字号
        return ImageFont.load_default()


def _jpeg(image, quality=82):
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def decode(payload, camera, head_rotation=HEAD_ROTATION):
    from PIL import Image

    with Image.open(io.BytesIO(payload)) as source:
        image = source.convert("RGB")
    return image.rotate(head_rotation) if head_rotation and camera == CAMERA_KEYS[0] else image


def tile(payload, camera, time_s, *, size=TILE, head_rotation=HEAD_ROTATION, mark=""):
    """缩放一帧并写上时间。没有画面时留灰底，保持格子位置不变。"""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, "#3a4146")
    if payload is not None:
        frame = decode(payload, camera, head_rotation)
        frame.thumbnail(size)
        image.paste(frame, ((size[0] - frame.width) // 2, (size[1] - frame.height) // 2))
    draw = ImageDraw.Draw(image)
    text = f"{time_s:.1f}s {SHORT_NAMES[camera]}" + (f" {mark}" if mark else "") + ("" if payload else " (no image)")
    font = _font(18)
    box = draw.textbbox((6, 3), text, font=font)
    draw.rectangle((0, 0, box[2] + 7, box[3] + 5), fill="#10181c")
    draw.text((6, 3), text, font=font, fill="#ffffff")
    return image


def sheet(tiles, columns):
    from PIL import Image

    width, height = tiles[0].size
    rows = (len(tiles) + columns - 1) // columns
    page = Image.new("RGB", (columns * width + (columns - 1) * 4, rows * height + (rows - 1) * 4), "#ffffff")
    for index, image in enumerate(tiles):
        page.paste(image, ((index % columns) * (width + 4), (index // columns) * (height + 4)))
    return _jpeg(page)


def number_card(digits):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (320, 160), "#ffffff")
    ImageDraw.Draw(image).text((40, 30), " ".join(digits), font=_font(72), fill="#d9480f")
    return _jpeg(image)
