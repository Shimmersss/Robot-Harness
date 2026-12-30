"""从核验过的仿真录像制作半速双策略教学片。仅拼接、缩放、加实测数值与讲解。"""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import tempfile

import av
from PIL import Image, ImageDraw, ImageFont

if __package__:
    from . import audit, watch
else:
    import audit
    import watch

W, H = 1920, 1080
HZ = 20
RATIO = 2
INK, MUTED, PAPER = "#163636", "#455f60", "#f6f5ed"
COLORS = ("#09634f", "#ab4d25")


@lru_cache
def font(size, bold):
    family = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
    return ImageFont.truetype(str(family), size=size, index=2 if bold else 0)


def label(draw, x, y, text, size, color=INK, bold=False, width=1780, right=False):
    face = font(size, bold)
    length = draw.textlength(text, font=face)
    if length > width:
        raise ValueError(f"字幕超过宽度 {length} / {width} {text}")
    draw.text((x - length if right else x, y), text, font=face, fill=color, anchor="lt")


def status(row, i):
    if i > row["end"]:
        return "定格"
    if i > row["steps"]:
        ok, basket, jaw = row["hold"][i - row["steps"] - 1]
        if jaw:
            return "还接触夹爪"
        if ok and basket:
            return "在篮中 · 脱爪"
        return "保持观察"
    if i == 0:
        return "初始位置"
    if i == row["steps"]:
        return "首次命中" if row["success"] else "未命中"
    return {-1: "打开指令", 0: "指令为零", 1: "合拢指令"}[row["grip"][i - 1]]


def section(root, spec):
    data, starts = [], []
    for key in spec["clips"]:
        if not key.startswith(("test_", "examples/")) or ".." in Path(key).parts:
            raise ValueError("无效片段名")
        row, sha, _ = watch.clip(root, key, True)
        data.append(row)
        starts.append(sha)
    if (
        len(data) != 2
        or len(spec["names"]) != 2
        or (spec["paired"] and starts[0] != starts[1])
    ):
        raise ValueError("对照初态不符")
    last = max(r["end"] for r in data)
    cues = [q[0] for q in spec["cues"]]
    if not cues or cues[0] != 0 or cues != sorted(set(cues)) or cues[-1] > last:
        raise ValueError("字幕时间有误")
    return dict(spec=spec, data=data, last=last, frames=(last + 1) * RATIO + 30)


def canvas(chapter, number, total):
    spec = chapter["spec"]
    sheet = Image.new("RGB", (W, H), PAPER)
    pen = ImageDraw.Draw(sheet)
    label(
        pen,
        56,
        27,
        f"LIBERO    /    SmolVLA      ·      仿真录像       {number:02d}   /   {total:02d}",
        26,
        COLORS[0],
        True,
    )
    label(pen, 1864, 29, spec["context"], 26, MUTED, False, 910, True)
    label(pen, 53, 76, spec["title"], 51, INK, True, 1440)
    label(pen, 1863, 85, "半速回放", 32, MUTED, True, 330, True)
    for j, (name, row) in enumerate(zip(spec["names"], chapter["data"], strict=True)):
        x = 56 + 924 * j
        tone = COLORS[j]
        pen.rounded_rectangle((x, 152, x + 47, 196), 8, fill=tone)
        label(pen, x + 11, 161, "AB"[j], 27, "white", True)
        label(pen, x + 63, 161, name, 29, INK, True, 680)
        label(pen, x + 884, 163, "全景   /   腕部", 22, MUTED, False, 200, True)
        pen.rectangle((x, 724, x + 884, 817), fill="#e6ece6")
        for t in range(32, chapter["last"], 32):
            xx = x + 884 * t / chapter["last"]
            pen.line((xx, 724, xx, 817), fill="#c0cfc8", width=2)
        pts = [
            (x + 884 * (t + 1) / chapter["last"], 811 - 79 * min(1, max(0, v / 270)))
            for t, v in enumerate(row["height"])
        ]
        pen.line(pts, fill=tone, width=4, joint="curve")
    pen.rounded_rectangle((56, 850, 1864, 1048), 18, fill=INK)
    label(pen, 90, 887, "看这里", 26, "#bfe5ce", True)
    return sheet


def compose(bg, chapter, i, images):
    out = bg.copy()
    draw = ImageDraw.Draw(out)
    label(
        draw,
        1858,
        888,
        f"第 {i:03d} 步      {i / HZ:.2f} 秒",
        28,
        "#c8e4d9",
        True,
        370,
        True,
    )
    for j, (image, r) in enumerate(zip(images, chapter["data"], strict=True)):
        x = 56 + 924 * j
        out.paste(image, (x, 212))
        active = status(r, i)
        label(draw, x, 678, active, 26, COLORS[j], True, 267)
        if 1 <= i <= r["steps"]:
            detail = "抬升 %.1f cm    夹指间距 %d mm" % (
                r["height"][i - 1] / 10,
                r["gap"][i - 1],
            )
            if chapter["spec"].get("distance", False):
                detail += "    距篮心 %.1f cm" % (r["distance"][i - 1] / 10)
        elif not i:
            detail = "第 0 帧    动作尚未开始"
        elif i <= r["end"]:
            detail = "保持观察    %d / 20 步" % (i - r["steps"])
        else:
            result = (
                "稳定放手"
                if r["released"]
                else "命中，未稳定放手"
                if r["success"]
                else "未命中"
            )
            detail = "回合结束    " + result
        size = 24 if chapter["spec"].get("distance", False) else 26
        label(draw, x + 884, 678, detail, size, INK, False, 624, True)
        xx = x + 884 * i / chapter["last"]
        draw.line((xx, 724, xx, 818), fill=INK, width=3)
        label(draw, x + 9, 735, "抬升高度", 18, MUTED)
    _, title, subtitle = next(q for q in reversed(chapter["spec"]["cues"]) if q[0] <= i)
    label(draw, 243, 877, title, 40, "#ffffff", True, 1200)
    label(draw, 242, 962, subtitle, 31, "#d5e5df", False, 1550)
    return out


def produce(root, scenario, destination):
    specs = audit.read(root / scenario)
    chapters = [section(root, spec) for spec in specs]
    count = sum(c["frames"] for c in chapters)
    offset = 0
    info = ";FFMETADATA1\n"
    for c in chapters:
        end = offset + c["frames"]
        title = c["spec"]["title"]
        if any(s in title for s in ("=", "#", ";", "\n", "\\")):
            raise ValueError("章节标题包含保留字符")
        info += (
            f"[CHAPTER]\nTIMEBASE=1/{HZ}\nSTART={offset}\nEND={end}\ntitle={title}\n"
        )
        offset = end
    target = root / destination
    tmp = target.with_suffix(".partial.mp4")
    tmp.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=root / "staging") as folder:
        meta = Path(folder) / "chapters.txt"
        meta.write_text(info)
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-n",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{W}x{H}",
            "-framerate",
            str(HZ),
            "-i",
            "pipe:0",
            "-f",
            "ffmetadata",
            "-i",
            str(meta),
            "-map",
            "0:v:0",
            "-map_chapters",
            "1",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "veryfast",
            "-threads",
            "3",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "40",
            "-movflags",
            "+faststart",
            str(tmp),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            for num, chapter in enumerate(chapters, 1):
                sheet = canvas(chapter, num, len(chapters))
                media = [av.open(str(root / r["src"])) for r in chapter["data"]]
                try:
                    streams = [v.decode(video=0) for v in media]
                    frames = [None, None]
                    for i in range(chapter["last"] + 1):
                        for j, (r, stream) in enumerate(
                            zip(chapter["data"], streams, strict=True)
                        ):
                            if i <= r["end"]:
                                decoded = next(stream)
                                if abs(decoded.time - i / HZ) > 1e-6:
                                    raise ValueError("源视频时间轴异常")
                                frames[j] = decoded.reformat(
                                    width=884, height=442, format="rgb24"
                                ).to_image()
                        image = compose(sheet, chapter, i, frames).tobytes()
                        for _ in range(RATIO):
                            encoder.stdin.write(image)
                    if any(next(s, None) is not None for s in streams):
                        raise ValueError("原始录像有多余帧")
                    for _ in range(30):
                        encoder.stdin.write(image)
                finally:
                    for v in media:
                        v.close()
                print("已编入", num, chapter["spec"]["title"], flush=True)
        if encoder.returncode:
            raise RuntimeError("教学片编码失败")
    proof = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_chapters",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames",
                "-of",
                "json",
                str(tmp),
            ]
        )
    )
    v = proof["streams"][0]
    if (
        (
            v["codec_name"],
            v["width"],
            v["height"],
            int(v["nb_frames"]),
            v["avg_frame_rate"],
        )
        != ("h264", W, H, count, "20/1")
        or any(x["codec_type"] == "audio" for x in proof["streams"])
        or [x["tags"]["title"] for x in proof["chapters"]]
        != [s["title"] for s in specs]
    ):
        raise ValueError("教学片复核失败")
    tmp.replace(target)
    print(
        "教学片",
        count,
        "帧",
        count / HZ,
        "秒",
        target.stat().st_size,
        "字节",
        audit.sha(target),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--plan", default="lesson.json")
    parser.add_argument("--out", default="lesson.mp4")
    opts = parser.parse_args()
    produce(opts.root, opts.plan, opts.out)
