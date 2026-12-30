"""从总表、七份原报告与逐回合记录复算这份已定稿的学习报告。不访问设备。"""
import argparse
import base64
from collections import Counter
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re


def check(ok, message):
    if not ok:
        raise ValueError(message)


def audit(out):
    page = (out/"index.html").read_text(encoding="utf-8")
    data = json.loads(page.split('id="evidence">', 1)[1].split("</script>", 1)[0])
    with (out/"episodes.csv").open(encoding="utf-8-sig", newline="") as f:
        table = list(csv.DictReader(f))
    manifest = json.loads((out/"evidence.json").read_text())
    check(len(data["trials"]) == len(table) == manifest["trials"] == 912, "总数有差异")
    check(len(manifest["sources"]) == 7, "原报告数量有差异")
    for path, digest in manifest["sources"].items():
        check(sha256((out.parent/path).read_bytes()).hexdigest() == digest, f"{path} 后来更新过，请重新核对")
    frames = re.findall(r'<img src="data:image/png;base64,([^"]+)"', page)
    hashes = Counter(sha256(base64.b64decode(x)).hexdigest() for x in frames)
    check(len(frames) == 13 and hashes == Counter(f["png_sha256"] for f in manifest["frames"].values()),
          "内嵌帧与取帧记录不符")
    seen = set()
    counts, actions = Counter(), Counter()
    for line, entry in zip(table, data["trials"], strict=True):
        movie = out/line["录像"]
        check(line["录像"] == "../"+entry["movie"] and movie.is_file() and movie not in seen, "录像重计或缺失")
        seen.add(movie)
        p = movie.parent
        raw = json.loads((p/"result.json").read_text())
        if (p/"trace.json").is_file():
            trace = json.loads((p/"trace.json").read_text())
        else:
            with gzip.open(p/"trace.json.gz", "rt") as f:
                trace = json.load(f)
        steps = trace["steps"]
        check(raw["steps"] == int(line["动作数"]) == len(steps) == len(entry["path"]), "动作数有差异")
        check(raw["requests"] == int(line["观察数"]) == len(entry["requests"]), "观察数有差异")
        check(raw["index"] == int(line["编号"]) == entry["index"] and entry["model"] == line["模型"], "配对标识有误")
        check(entry["requests"] == [x["step"] for x in trace["requests"]], "观察时刻有误")
        check(all(round(round(s["action"][-1], 5), 2) == v[2] for s, v in zip(steps, entry["path"], strict=True)),
              "页面的开合指令与实际动作不符")
        check(steps[-1]["success"] == entry["hit"] == raw["success"] == bool(int(line["首次入篮"]))
              and not any(s["success"] for s in steps[:-1]), "首次入篮计分有差异")
        counts[entry["family"]] += 1
        actions[entry["family"]] += len(steps)
    check(counts == {"rounds": 56, "series": 240, "cadence": 616}, "实验归属有误")

    def hits(rows):
        return sum(int(r["首次入篮"]) for r in rows)
    hist = [r for r in table if r["实验"] == "历史四轮"]
    check([hits([r for r in hist if r["模型"] == m]) for m in ("R1", "R2", "R3", "R4")] == [4, 7, 4, 6],
          "四轮汇总发生变化")
    matrix = [[hits([r for r in table if r["模型"] == m and r["摆位集"] == p])
               for p in ("原始", "变化", "受阻")] for m in "ABCDEFGH"]
    check(matrix == [[4, 1, 0], [6, 3, 2], [4, 0, 0], [4, 0, 1], [5, 3, 3], [5, 4, 3], [6, 3, 3], [7, 4, 2]],
          "A 至 H 汇总发生变化")
    def trial(m, mode, samples):
        subset = [r for r in table if (r["模型"], r["计划"], int(r["采样组数"])) == (m, mode, samples)
                  and r["摆位集"].startswith("邻近")]
        ordered = sorted(subset, key=lambda r: (r["推理种子"], r["摆位集"], int(r["编号"])))
        check(len({(r["推理种子"], r["摆位集"], r["编号"]) for r in ordered}) == len(ordered) == 84, "配对不完整")
        return ordered
    groups = [trial(m, mode, 4) for m in ("R2", "R4") for mode in ("h32", "h4")] + [trial("R4", "h4", 12)]
    check([hits(g) for g in groups] == [33, 44, 28, 41, 62], "执行条件汇总发生变化")
    for a, b, gain, loss in [(0, 1, 12, 1), (2, 3, 14, 1), (1, 3, 10, 13), (3, 4, 27, 6)]:
        diffs = Counter(int(right["首次入篮"])-int(left["首次入篮"])
                        for left, right in zip(groups[a], groups[b], strict=True))
        check((diffs[1], diffs[-1]) == (gain, loss), "新增与失去有差异")
    check([sum(int(x[k]) for x in groups[-1]) for k in ("首次入篮", "保持后持续入篮", "立即保持后放开并接触篮子",
                                                    "继续后放开并接触篮子")] == [62, 60, 54, 61], "放置标准不符")
    print("七份报告、13 张图与 912 条完整轨迹逐一吻合", dict(counts), "动作数", dict(actions))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    audit(parser.parse_args().out)

