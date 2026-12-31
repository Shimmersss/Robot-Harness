"""已封存批次的配对分析。仅在 36 包完整时公布排名，单独保存回合和接触证据。"""

from pathlib import Path
import sys

import compare
import evidence
import protocol as p
import support


def rate(x):
    return f"{x['k']}/{x['n']}（{100 * x['rate']:.1f}%）"


def interval(x):
    a, b = x
    return f"{100 * a:.1f} 至 {100 * b:.1f}"


def report(root, limit, stats):
    out = root / "study"
    out.mkdir(exist_ok=True)
    info = p.read(root / "support.json")
    rows, tracks, signals, audit = evidence.audit(
        root, stats, limit=limit, cache=root / "staging" / "metrics"
    )
    audit["pose_mm"] = support.compare_starts(rows, info)
    evidence.save_csv(out / "episodes.csv", rows)
    p.write(out / "audit.json", audit)
    outputs = ["episodes.csv", "audit.json", "report.html"]
    text = [
        "<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>换个摆位，谁更稳？</title><style>body{max-width:1060px;margin:auto;padding:4vw;color:#173c41;background:#faf9f3;font:17px/1.8 system-ui}table{border-collapse:collapse;width:100%;font-size:15px}td,th{border-bottom:1px solid #ccd8d5;padding:10px 5px;text-align:left}h1,h2{line-height:1.35}h2{margin-top:2em}a,b{color:#006b56}article{overflow:auto}video{width:100%;max-width:900px}p{max-width:840px}small{letter-spacing:.1em}section{padding:1em 1.4em;background:#e8f2ed;border-radius:12px}</style><small>LIBERO　/　SMOLVLA　/　RECAP　　泛化复测</small><h1>换个摆位，谁能把奶酪放稳？</h1>"
    ]

    def table(header, body):
        text.append(
            "<article><table><thead><tr>"
            + "".join("<th>" + x + "</th>" for x in header.split("/"))
            + "</tr></thead><tbody>"
        )
        for cells in body:
            text.append(
                "<tr>" + "".join("<td>" + str(x) + "</td>" for x in cells) + "</tr>"
            )
        text.append("</tbody></table></article>")

    if limit == 36:
        a = compare.analyze(rows)
        p.write(out / "analysis.json", a)
        outputs.append("analysis.json")
        ranks = a["order"]
        labs = p.TITLES
        title = "、".join(labs[m] for m in a["leaders"])
        conclusion = (
            "三次比较经 Holm 校正后，领先者对另外两组的差异均有统计支持。"
            if a["decisive"]
            else "配对检验没有确立一个显著领先另外两组的赢家。"
        )
        text.append(
            f"<section><b>按稳定放手率，{title} 居首。</b> {conclusion} 这个结论只涉及三个固定检查点在这一种任务中的表现。</section>"
        )
        text.append("<h2>01　主要结果</h2>")
        d = a["arms"]
        table(
            "检查点/常规新摆位/远移摆位/合计/95% 区间（%）/剔除末段触桌后",
            [
                [
                    labs[m],
                    rate(d[m]["native"]),
                    rate(d[m]["far"]),
                    rate(d[m]),
                    interval(d[m]["ci"]),
                    rate(d[m]["clean"]["all"]),
                ]
                for m in ranks
            ],
        )
        table(
            "前者减后者/差值（百分点）/95% 区间/仅前者成功/仅后者成功/Holm p",
            [
                [
                    labs[z["a"]] + " − " + labs[z["b"]],
                    f"{100 * z['delta']:+.1f}",
                    interval(z["ci"]),
                    z["first_only"],
                    z["other_only"],
                    f"{z['holm']:.4g}",
                ]
                for z in a["pairs"]
            ],
        )
        text.append(
            "<h2>02　移动什么最影响表现？</h2><p>每格各有 16 个场景、80 次推理。常规与远移成对展示，箭头右侧只改变指定物体的位置。</p>"
        )
        table(
            "检查点/仅移奶酪/仅移篮子/同时移动",
            [
                [labs[m]]
                + [
                    str(d[m]["by_move"][v]["native"]["k"])
                    + " → "
                    + str(d[m]["by_move"][v]["far"]["k"])
                    for v in p.MOVES
                ]
                for m in ranks
            ],
        )
        text.append(
            "<h2>03　随机种子和失败阶段</h2><p>每个种子覆盖同样的 96 个摆位。最后两列统计五次都能放稳、五次都未放稳的摆位数量。</p>"
        )
        table(
            "检查点/" + "/".join(map(str, p.SEEDS)) + "/全成/全败",
            [
                [labs[m], *d[m]["seed"], d[m]["all_seed"], d[m]["no_seed"]]
                for m in ranks
            ],
        )
        table(
            "检查点/未抬高 2 cm/抬高 2 至不足 10 cm/抬高至少 10 cm/命中未放稳/放稳",
            [
                [labs[m]]
                + [
                    d[m]["stages"][v]
                    for v in ["low", "partial", "transport", "unreleased", "placed"]
                ]
                for m in ranks
            ],
        )
        text.append(
            "<p>前三列仅统计未命中的回合，按抬升峰值分组。峰值有助于定位失败阶段，单凭峰值无法判断具体原因。</p>"
        )
    else:
        text.append(
            f"<section>已核对 {len(rows)} / 1,440 个回合。各组尚未配齐，暂不排名。</section>"
        )
    text.append(
        "<h2>实验设计与读数方法</h2><p>使用 48 个新场景，每个场景都保留常规和远移两个版本。每种摆位用相同的 5 个流采样种子测试三个模型。随机种子只改变推理噪声。七轴初始关节角按标准差 0.02 弧度扰动。每次观察后平均四个候选动作块，以 20 Hz 执行 32 步，最长 240 步。首次命中后保持 20 步，最后 10 步均须满足任务、接触篮子且脱离夹爪。另复算最后 10 帧有无桌面接触。</p>"
    )
    text.append(
        "<p>主指标对常规和远移等权。三个移动类别各含 16 个场景，类内整组有放回重抽 50,000 次获得 95% 百分位区间。配对差按场景整体交换符号，使用双侧精确概率和三项 Holm 校正。独立抽样单位为 48 个场景。全部模型只用一组训练种子，测试未覆盖新任务、真机或重新训练后的波动。</p>"
    )
    text.append(
        "<p>A 动作头更新动作专家和投影层，原自主片段中 327/467 标正，条件省略率 10%。B LoRA 和 B 全量有 187/467 标正，条件省略率 30%。A 与 B 的差距同时受标签方案和更新范围影响。B 两组也使用了不同的学习率。</p>"
    )
    text.append(
        f"<p>静置后，新摆位与 1,000 条示范的奶酪、篮子四维水平坐标最近相距 {info['min_train']:.2f} mm。48 个远移摆位全部至少一个坐标超出示范范围。额外的几何老师使用深度与分割信息，直腕在远移中放稳 32/48。探索性调整至 −0.40 弧度、抓点向近侧再移 10 mm 后放稳 48/48。这项可行性检查没有改变模型或筛掉任何样本。</p>"
    )
    text.append(
        "<h2>视频课　高抬不一定能放稳</h2><video controls playsinline preload='metadata' src='basket.mp4'></video><p>场景 02，A 动作头，种子 8963。只移篮子 82.9 mm。观察第 17 秒的开爪瞬间，左右距篮心约 5.1 与 11.6 cm。</p>"
    )
    text.append(
        f'<p>已复核 {len(rows)} 段录像、{audit["frames"]:,} 帧。<a href="episodes.csv">逐回合数据</a>　<a href="audit.json">核验记录</a></p><details><summary>展开全部双视角录像，按场景和种子对照</summary>'
    )
    for x in sorted(rows, key=lambda a: (a["scene"], a["test"], a["seed"], a["model"])):
        title = f"{x['scene']:02d} · {'常规' if x['test'] == 'native' else '远移'} · {x['seed']} · {p.TITLES[x['model']]} · {'放稳' if x['released'] else '未放稳'}"
        text.append(f'<a href="{x["movie"]}">{title}</a><br>')
    text.append("</details></html>")
    (out / "report.html").write_text("".join(text))
    return [out / f for f in outputs]


if __name__ == "__main__":
    from finish_cloud import stage

    for file in report(
        Path("."), int(sys.argv[1]), p.read("results/data/stats.json")["action"]
    ):
        stage(file)
