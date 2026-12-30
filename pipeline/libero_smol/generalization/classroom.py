"""把已验收的原始录像按同一时刻并排呈现。字幕、曲线和停顿均来自真实的回合编号。"""

from __future__ import annotations
import argparse
from functools import lru_cache
from pathlib import Path
import subprocess
import tempfile
import json

import av
import numpy as np
from PIL import Image, ImageDraw, ImageFont

if __package__:
    from . import protocol as p
else:
    import protocol as p

W, H, HZ = 1920, 1080, 20
INK, MUTED, BG = "#102f38", "#47636b", "#f7f5ec"
GREEN, RUST = "#056757", "#a94329"
ACCENTS = (GREEN, RUST)
FONT_MAC = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")


@lru_cache
def font(size, bold):
    if FONT_MAC.exists():
        return ImageFont.truetype(str(FONT_MAC), size, index=2 if bold else 0)
    style = "Bold" if bold else "Regular"
    file = (
        Path("temp-cache/fonts/usr/share/fonts/opentype/noto")
        / f"NotoSansCJK-{style}.ttc"
    )
    return ImageFont.truetype(str(file), size, index=2)


def label(d, x, y, s, size, color=INK, weight=False, limit=1750, right=False):
    f = font(size, weight)
    width = d.textlength(s, font=f)
    p.require(width <= limit, f"文字超出区域 {s} {width}/{limit}")
    d.text((x - width if right else x, y), s, font=f, fill=color, anchor="lt")


def basket():
    return dict(
        title="抬得一样高，为什么只有一次放稳？",
        context="场景 02    /    A 动作头    /    种子 8963",
        names=["常规摆位", "只移篮子    ·    平移 82.9 mm"],
        keys=[p.key("recap_head", 2, v, 8963) for v in p.CONDITIONS],
        begin=0,
        stop=224,
        focus=169,
        cues=[
            [
                0,
                "先找桌面上的篮子",
                "同一只手、同一块奶酪、同一组采样噪声。右边把篮子移了约 8.3 厘米。",
            ],
            [
                55,
                "看腕部画面里的夹指",
                "两边都在第 60 步开始持续闭爪。夹住了，接下来还要看它把奶酪运到哪里。",
            ],
            [
                104,
                "两次都把奶酪抬高了约 20 厘米",
                "下方实线是抬升高度。接下来看开爪那一刻，奶酪离篮子中心有多远。",
            ],
            [
                152,
                "开爪时的水平距离差了 6.6 厘米",
                "左侧第 165 步约 5.1 厘米，右侧第 169 步约 11.6 厘米。先暂停，找出右侧的篮沿。",
            ],
            [
                181,
                "左边放稳了，右边仍碰到桌面",
                "右侧奶酪最后同时接触篮子和桌面，全程未命中。抬升高度只能告诉我们抓起来没有。",
            ],
        ],
    )


def build_static(spec, rows, chapter, count):
    canvas = Image.new("RGB", (W, H), BG)
    pen = ImageDraw.Draw(canvas)
    pen.rectangle([0, 0, W, 9], fill=GREEN)
    label(
        pen,
        52,
        36,
        f"RECAP      /      LIBERO      ·      配对回放       {chapter:02d}    /    {count:02d}",
        25,
        GREEN,
        True,
        950,
    )
    label(pen, 1868, 36, spec["context"], 26, MUTED, False, 905, True)
    label(pen, 50, 81, spec["title"], 49, INK, True, 1540)
    label(pen, 1868, 90, "0.5 ×  半速", 28, MUTED, True, 275, True)
    last = max(x["end"] for x in rows)
    for j, (name, row) in enumerate(zip(spec["names"], rows, strict=True)):
        x = 52 + 924 * j
        color = ACCENTS[j]
        pen.rounded_rectangle([x, 154, x + 51, 196], radius=8, fill=color)
        label(pen, x + 10, 163, f"0{j + 1}", 24, "white", True, 40)
        label(pen, x + 67, 162, name, 29, INK, True, 625)
        label(pen, x + 890, 166, "外部视角   /   腕部", 21, MUTED, False, 235, True)
        pen.rectangle([x, 711, x + 890, 807], fill="#e4ebe7")
        for t in range(32, last, 32):
            xx = x + 890 * t / last
            pen.line([xx, 711, xx, 807], fill="#c2d0cb", width=2)
        pen.line(
            [
                (x + 890 * t / last, 802 - 78 * min(1, max(0, mm / 270)))
                for t, mm in enumerate(row["height"])
            ],
            fill=color,
            width=4,
        )
        for title, idx in row["events"]:
            if title in ("开爪", "闭爪"):
                xx = x + 890 * idx / last
                pen.line([xx, 711, xx, 807], fill="#8ca49f", width=2)
                label(pen, xx + 5, 716, title, 18, MUTED, False, 57)
        label(pen, x + 10, 718, "抬升", 19, MUTED, False, 88)
    pen.rounded_rectangle([52, 830, 1868, 1045], radius=23, fill=INK)
    label(pen, 88, 864, "观察提示", 26, "#a9ddc3", True)
    return canvas


def stage(row, i):
    if i >= row["end"]:
        return (
            "放稳" if row["released"] else "命中未放稳" if row["success"] else "未命中"
        )
    if i > row["steps"]:
        return f"保持 {i - row['steps']:02d}/20"
    if i == 0:
        return "起始状态"
    if row["success"] and i == row["steps"]:
        return "首次命中"
    return {-1: "开爪指令", 0: "指令为零", 1: "闭爪指令"}[row["grip"][i - 1]]


def compose(bg, spec, rows, i, images):
    out = bg.copy()
    d = ImageDraw.Draw(out)
    last = max(x["end"] for x in rows)
    for j, (row, im) in enumerate(zip(rows, images, strict=True)):
        x = 52 + 924 * j
        t = min(i, row["end"])
        out.paste(im, (x, 208))
        label(d, x, 666, stage(row, i), 25, ACCENTS[j], True, 222)
        detail = f"抬升 {row['height'][t] / 10:.1f} cm    指距 {row['gap'][t]} mm    距篮心 {row['distance'][t] / 10:.1f} cm"
        if i > row["end"]:
            detail = "定格    " + detail
        label(d, x + 890, 667, detail, 24, INK, False, 684, True)
        xx = x + 890 * t / last
        d.line([xx, 711, xx, 807], fill=INK, width=3)
        yy = 802 - 78 * min(1, max(0, row["height"][t] / 270))
        d.ellipse(
            (xx - 7, yy - 7, xx + 7, yy + 7), fill=ACCENTS[j], outline=BG, width=2
        )
    cue = next(v for v in reversed(spec["cues"]) if v[0] <= i)
    label(
        d,
        1828,
        874,
        f"第 {i:03d} 步    ·    {i / 20:05.2f} 秒",
        27,
        "#b4d3cc",
        True,
        394,
        True,
    )
    label(d, 236, 854, cue[1], 40, "white", True, 1210)
    label(d, 87, 951, cue[2], 31, "#e2f1eb", False, 1720)
    return out


def images(root, row):
    with av.open(str(root / row["src"])) as media:
        stream = media.streams.video[0]
        stream.codec_context.thread_count = 1
        for i, f in enumerate(media.decode(stream)):
            p.require(i == f.pts * f.time_base * HZ and not f.is_corrupt, "源帧损坏")
            yield f.reformat(width=890, height=445, format="rgb24").to_image()


def measure(spec, rows):
    a = spec["begin"]
    b = min(spec["stop"], max(r["end"] for r in rows))
    p.require(a <= spec["focus"] <= b and spec["cues"][0][0] <= a, "请核对关键帧")
    # 每个控制步显示两帧，重点停 2 秒，结尾再留 1.5 秒。
    indices = np.repeat(np.arange(a, b + 1), 2).tolist()
    mid = indices.index(spec["focus"])
    return indices[:mid] + [spec["focus"]] * 40 + indices[mid:] + [b] * 30


def produce(root, tracks, specs, name):
    index = {r["key"]: r for r in tracks}
    sheets = []
    count = 0
    text = ";FFMETADATA1\n"
    chapters = []
    for number, spec in enumerate(specs, 1):
        rows = [index[k] for k in spec["keys"]]
        for row in rows:
            proof = p.read((root / row["src"]).with_suffix(".json"))
            p.require(
                p.digest(root / row["src"]) == proof["video_sha256"]
                and row["end"] + 1 == proof["frames"],
                "课堂源文件不同",
            )
        times = measure(spec, rows)
        sheets.append((spec, rows, times, build_static(spec, rows, number, len(specs))))
        title = spec["title"]
        p.require(not any(x in title for x in "=#;\n\\"), "标题包含保留符号")
        text += f"[CHAPTER]\nTIMEBASE=1/20\nSTART={count}\nEND={count + len(times)}\ntitle={title}\n"
        chapters.append(dict(start_s=count / HZ, end_s=(count + len(times)) / HZ, **spec))
        count += len(times)
    path = root / (name + ".mp4")
    partial = path.with_suffix(".tmp.mp4")
    partial.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as td:
        file = Path(td) / "chapters"
        file.write_text(text)
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-s",
            "1920x1080",
            "-framerate",
            "20",
            "-i",
            "pipe:0",
            "-f",
            "ffmetadata",
            "-i",
            str(file),
            "-map",
            "0:v:0",
            "-map_chapters",
            "1",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "3",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "20",
            "-movflags",
            "+faststart",
            str(partial),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as enc:
            for spec, rows, times, bg in sheets:
                sources = [images(root, row) for row in rows]
                shown = [None, None]
                last = -1
                for i in times:
                    if i != last:
                        for k, src in enumerate(sources):
                            for _ in range(last + 1, min(i, rows[k]["end"]) + 1):
                                shown[k] = next(src)
                        picture = compose(bg, spec, rows, i, shown).tobytes()
                        last = i
                    enc.stdin.write(picture)
                for src in sources:
                    src.close()
        p.require(enc.returncode == 0, "讲解片生成失败")
    with av.open(str(partial)) as f:
        v = f.streams.video[0]
        v.codec_context.thread_count = 1
        p.require(
            v.frames == count and v.average_rate == HZ and not f.streams.audio,
            "时长或轨道有误",
        )
        n = 0
        for frame in f.decode(v):
            p.require(
                frame.pts * frame.time_base * HZ == n
                and not frame.is_corrupt
                and (frame.width, frame.height) == (W, H),
                "录像解码或时序异常",
            )
            n += 1
        p.require(n == count, "解码缺帧")
    index = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(partial)]
        )
    )
    p.require(
        [v["tags"]["title"] for v in index["chapters"]] == [q["title"] for q in specs],
        "内嵌章节不匹配",
    )
    partial.replace(path)
    obj = dict(
        frames=count, seconds=count / HZ, sha256=p.digest(path), chapters=chapters
    )
    p.write(root / (name + ".json"), obj)
    print(path.name, count, count / HZ, path.stat().st_size, flush=True)
    return obj


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("tracks", type=Path)
    args = ap.parse_args()
    produce(args.root, p.read(args.tracks), [basket()], "basket")
