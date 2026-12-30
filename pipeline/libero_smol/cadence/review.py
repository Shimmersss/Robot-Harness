"""把已核验的本地实验讲义排成两页，直接使用仿真录像的对应帧。"""
import argparse
from base64 import b64encode
import json
from pathlib import Path
import subprocess

from .audit import check


def frame(root, path, index):
    raw = subprocess.check_output(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(root/path),
                                   "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", "-f", "image2pipe",
                                   "-vcodec", "png", "-"])
    check(raw.startswith(b"\x89PNG\r\n"), "没有提取到指定的录像帧")
    return "data:image/png;base64," + b64encode(raw).decode("ascii")


def score(rows, n):
    return f'{sum(x["hit"] for x in rows)} / {n}' if len(rows) == n else "待完成"


def handout(root):
    source = (root/"index.html").read_text()
    data = json.loads(source.split('id="evidence">', 1)[1].split("</script>", 1)[0])
    primary = data["rows"]
    all_rows = primary + data["repeat"]
    more = [data["baseline12"], data["samples12"]]
    values = {"stamp": data["stamp"], "total": str(len(all_rows)+sum(map(len, more)))}

    def select(model, mode, seed=42, old=False):
        return sorted((x for x in all_rows if x["model"] == model and x["mode"] == mode
                       and (x["layout"] == "original") == old and x.get("seed", 42) == seed),
                      key=lambda x: (x["layout"], x["index"]))

    for model in ("r2", "r4"):
        values[model+"old"] = str(len(data["resets"][model]["old"]))
        for mode in ("h32", "h4"):
            values[model+mode] = score(select(model, mode, old=True), 14)
    lines = []
    seeds = [42, *data["seeds"]]
    columns = [(m, k) for k in ("h32", "h4") for m in ("r2", "r4")]
    for seed in seeds:
        cells = [score(select(m, k, seed), 28) for m, k in columns]
        cells.extend(score([r for r in xs if r["seed"] == seed], 28) for xs in more)
        if not more[0]:
            cells[-2] = "未测"
        lines.append("<tr><th>"+str(seed)+"</th>"+"".join("<td>"+v+"</td>" for v in cells)+"</tr>")
    totals = [[r for seed in seeds for r in select(m, k, seed)] for m, k in columns] + more
    if all(len(xs) == 84 for xs in totals[:4]):
        cells = [score(xs, 84) for xs in totals]
        if not more[0]:
            cells[-2] = "未测"
        lines.append('<tr class="total"><th>合计</th>'+"".join("<td>"+v+"</td>" for v in cells)+"</tr>")
    values["comparison"] = "".join(lines)
    base, short = (select("r4", k) for k in ("h32", "h4"))
    check(len(base) == len(short) == 28 and all(x["physical"] for x in short if x["hit"]),
          "第四轮新摆位或补充复盘尚未完成")
    for key, rows in (("base", base), ("short", short)):
        values[key+"cost"] = f"{sum(len(x['requests']) for x in rows)/28:.1f}"
        values[key+"count"] = str(sum(r["hit"] for r in rows))
    who = [(x, y) for x, y in zip(base, short, strict=True) if x["hit"] != y["hit"]]
    values["gain"] = str(sum(y["hit"] for x, y in who))
    values["loss"] = str(sum(x["hit"] for x, y in who))
    bars = []
    for label, success in [
        ("首次入篮", lambda r: r["hit"]),
        ("保持后仍在篮内", lambda r: r["stable"]),
        ("保持后放开并接触篮子", lambda r: r["physical"]["hold"]["released"]),
        ("执行余下动作再保持并放开", lambda r: r["physical"]["carry"]["released"]),
    ]:
        hits = sum(int(bool(r["hit"] and success(r))) for r in short)
        bars.append(f'<div class="bar"><span>{label}</span><i><em style="width:{100*hits/28:.3f}%"></em></i>'
                    f'<b>{hits} / 28　{hits/28:.1%}</b></div>')
    values["bars"] = "".join(bars)
    values["repeat"] = "12 组采样还在复核。"
    if all(len(xs) == 84 for xs in totals):
        rates = [sum(r["hit"] for r in xs)/84 for xs in totals]
        values["repeat"] = (f"合并三行，4 步方案从平均 4 组改为 12 组，第二轮 {rates[2]:.1%} → {rates[4]:.1%}，"
                            f"第四轮 {rates[3]:.1%} → {rates[5]:.1%}。")
    elif len(more[1]) == 84:
        rate = sum(r["hit"] for r in more[1])/84
        values["repeat"] = (f"合并三行，第四轮 4 步平均 12 组成功率为 {rate:.1%}。"
                            "第二轮未测 12 组，无法把增益归给续训。")
    original = select("r4", "h4", old=True)
    example = next(r for r in original if r["index"] == 41)
    full = example["full"]
    check(full and full["path"][:116] == example["path"][:116], "第 41 号分支缺失或前缀不符")
    predicted = example["grips"][example["requests"].index(112)]
    actual = [v[2] for v in example["path"][112:144]]
    check(predicted[:4] == actual[:4] and predicted[12] < 0 < actual[12], "示例与读数不一致")
    for name, row in (("plan", predicted), ("acted", actual)):
        values[name] = "".join('<i class="'+("green" if x > 0 else "orange" if x < 0 else "grey")+'"></i>'
                               for x in row)
        values[name+"value"] = f"{row[12]:+.3f}"
    for name, row in (("left", full), ("right", example)):
        values[name] = frame(root, row["movie"], 144)
        h, d = row["path"][143][:2]
        values[name+"note"] = f"抬升 {h:.1f} cm　·　距篮心 {d:.1f} cm"
    second = next(r for r in original if r["index"] == 38)
    check(second["physical"]["hold"]["states"][-1][1] and second["physical"]["carry"]["released"],
          "夹爪接触示例与文字描述不一致")
    for side in ("hold", "carry"):
        item = second["physical"][side]
        values[side] = frame(root, item["movie"], item["before"]+len(item["states"])-1)
    values["suffix"] = str(second["physical"]["carry"]["suffix"])
    values["hitstep"] = str(len(second["path"]))
    template = Path(__file__).with_name("review.html").read_text()
    for name, value in values.items():
        template = template.replace("{{"+name+"}}", value)
    check("{{" not in template, "讲义字段不完整")
    temp = root / "review.html.new"
    temp.write_text(template, encoding="utf-8")
    temp.replace(root / "review.html")
    print(root / "review.html", values["total"], "回合")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    handout(parser.parse_args().root)
