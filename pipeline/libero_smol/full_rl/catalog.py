"""校对讲解片分章、字幕和原始回合的定位关系。"""

import json
import subprocess
from urllib.parse import urlencode

if __package__:
    from . import audit
else:
    import audit

LESSONS = {
    "intro": "入门　合爪和抓住物体",
    "paired": "监督学习到 RECAP　一次进步与一次退步",
    "motion": "动作头与 LoRA　平分背后的得失与动作干预",
    "lesson": "强化学习　只训动作头还是全量更新？",
    "finish": "验收　命中和稳定放手的区别",
}


def link(clips):
    if clips == ["examples/009", "examples/000"]:
        return "watch.html?mode=learn"
    (a, g, i), (b, h, j) = [c.split("/") for c in clips]
    condition = dict(a=a.removeprefix("test_"), i=int(i))
    audit.require(
        i == j and a.startswith("test_") and b.startswith("test_"), "初态不符"
    )
    if a == b:
        audit.require((g, h) == ("shift", "lag"), "干预配对不符")
        condition.update(mode="push")
    else:
        audit.require(g == h, "回放场景不符")
        condition.update(mode="same", b=b.removeprefix("test_"), g=g)
    return "watch.html?" + urlencode(condition)


def read(root, proofs, final):
    films = []
    for slug, name in LESSONS.items():
        f = root / (slug + ".mp4")
        if not f.is_file():
            continue
        plan = audit.read(root / (slug + ".json"))
        sections = []
        pos = 0
        for part in plan:
            keys = part["clips"]
            count = max(proofs[k]["frames"] for k in keys)
            url = link(keys)
            head = dict(title=part["title"], start=pos / 20, cues=[])
            for t, title, subtitle in part["cues"]:
                audit.require(0 <= t < count, "字幕指向回合结束以后")
                head["cues"].append(
                    dict(t=t, title=title, text=subtitle, url=url + f"&t={t}")
                )
            pos += count * 2 + 30
            head["end"] = pos / 20
            sections.append(head)
        if final:
            check(f, sections)
        films.append(dict(src=f.name, title=name, seconds=pos / 20, parts=sections))
    return films


def check(path, parts):
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-of",
                "json",
                "-show_entries",
                "chapter=start_time,end_time:chapter_tags=title:stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames",
                str(path),
            ]
        )
    )
    movies = [q for q in info["streams"] if q["codec_type"] == "video"]
    audit.require(
        len(movies) == 1 and all(s["codec_type"] != "audio" for s in info["streams"]),
        "声画轨道不符",
    )
    v = movies[0]
    audit.require(
        (v["codec_name"], v["width"], v["height"], v["avg_frame_rate"])
        == ("h264", 1920, 1080, "20/1")
        and int(v["nb_frames"]) == round(parts[-1]["end"] * 20),
        "教学片格式或时长不符",
    )
    for a, b in zip(parts, info["chapters"], strict=True):
        audit.require(
            a["title"] == b["tags"]["title"]
            and all(a[k] == float(b[k + "_time"]) for k in ("start", "end")),
            "章节与回放时间不匹配",
        )
