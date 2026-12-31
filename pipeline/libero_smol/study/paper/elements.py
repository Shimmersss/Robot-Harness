"""正文结构、参考文献与按论文口径生成的结果表。"""
from collections import Counter
from pathlib import Path

from .analyze import CELLS, check

SRC = Path(__file__).parent
# 只保留书目信息和原文链接。
REFS = [
    ("Liu B, Zhu Y, Gao C, et al.", "LIBERO: Benchmarking Knowledge Transfer for Lifelong Robot Learning.",
     "2023. arXiv:2306.03310", "https://arxiv.org/abs/2306.03310"),
    ("Shukor M, Aubakirova D, Capuano F, et al.",
     "SmolVLA: A Vision-Language-Action Model for Affordable and Efficient Robotics.",
     "2025. arXiv:2506.01844", "https://arxiv.org/abs/2506.01844"),
    ("Ross S, Gordon G, Bagnell D.", "A Reduction of Imitation Learning and Structured Prediction to No-Regret Online Learning.",
     "AISTATS, PMLR 15, 2011, 627–635", "https://proceedings.mlr.press/v15/ross11a.html"),
    ("Kelly M, Sidrane C, Driggs-Campbell K, Kochenderfer M J.",
     "HG-DAgger: Interactive Imitation Learning with Human Experts.",
     "2018. arXiv:1810.02890", "https://arxiv.org/abs/1810.02890"),
    ("Mandlekar A, Nasiriany S, Wen B, et al.",
     "MimicGen: A Data Generation System for Scalable Robot Learning using Human Demonstrations.",
     "2023. arXiv:2310.17596", "https://arxiv.org/abs/2310.17596"),
    ("Zhao T Z, Kumar V, Levine S, Finn C.", "Learning Fine-Grained Bimanual Manipulation with Low-Cost Hardware.",
     "2023. arXiv:2304.13705", "https://arxiv.org/abs/2304.13705"),
    ("Chi C, Xu Z, Feng S, et al.", "Diffusion Policy: Visuomotor Policy Learning via Action Diffusion.",
     "2023. arXiv:2303.04137", "https://arxiv.org/abs/2303.04137"),
    ("Lipman Y, Chen R T Q, Ben-Hamu H, et al.", "Flow Matching for Generative Modeling.",
     "2022. arXiv:2210.02747", "https://arxiv.org/abs/2210.02747"),
    ("Field C A, Welsh A H.", "Bootstrapping Clustered Data.",
     "J. R. Stat. Soc. B, 2007, 69(3), 369–390. DOI 10.1111/j.1467-9868.2007.00593.x",
     "https://doi.org/10.1111/j.1467-9868.2007.00593.x"),
]


def pages():
    out, ids = [], Counter()
    for line in (SRC/"manuscript.md").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("## "):
            tag, title = line[3:].split(" | ")
            out.append(dict(tag=tag, title=title, number=len(out)+1, blocks=[]))
            continue
        key = ""
        if line.startswith("### "):
            kind, txt = "sub", line[4:]
        elif line.startswith("@"):
            kind, _, txt = line[1:].partition(" ")
        else:
            kind, txt = "p", line
        if kind in ("fig", "tab"):
            ids[kind] += 1
            key, caption = txt.split("|", 1)
            txt = f"{'图' if kind=='fig' else '表'} {ids[kind]}　{caption}"
        out[-1]["blocks"].append((kind, key, txt))
    check(len(out) == 18 and ids == {"fig": 13, "tab": 14}, "章节、表或图数量变化")
    return out


def tables(data):
    t = {}
    def add(key, widths, header, rows):
        lines = [header.split("|")] + [list(map(str, row)) for row in rows]
        check(all(len(row) == len(widths) for row in lines) and sum(widths) == 100, "表格列数有误 "+key)
        t[key] = (widths, lines)

    reason = [("抓点偏离", "off_center", "撤离后复测抓点"),
              ("空抓或脱手", "empty_grasp", "重新定位并抓取"),
              ("疑似提前松爪", "early_release", "维持夹持并对准篮心"),
              ("抬升不足", "low_lift", "抬高后继续搬运")]
    add("causes", [25, 14, 14, 14, 33], "触发条件|接管|成功|失败|恢复方式",
        [[label, a, b, a-b, method] for label, k, method in reason for a, b in [data["causes"][k]]])
    add("training", [12, 19, 26, 20, 23], "轮次|起点|示范数|更新步数|峰值学习率",
        [(k, "R2 末步" if k == "R4" else "预训练基座", counts, "400" if k == "R4" else "1,200",
          "0.00001" if k == "R4" else "0.0001")
         for k, counts in zip(data["history"], ("32 / 0 / 0", "32 / 32 / 0", "32 / 32 / 23", "32 / 32 / 23"), strict=True)])
    add("census", [25, 60, 15], "评测批次|构成|回合",
        [("历史四轮", "4 轮 × 14 个原始摆位", 56),
         ("示范 A 至 E", "5 组 ×（原始 14 + 变化 8 + 受阻 8）", 150),
         ("新增 F 至 H", "3 个检查点 × 30 回合，E 沿用上行", 90),
         ("周期主测", "原始 2 × 5 × 14，邻近 2 × 3 × 28", 308),
         ("推理种子复测", "2 份权重 × 2 个周期 × 2 个新种子 × 28", 224),
         ("增加采样", "R4 × 4 步周期 × 3 个种子 × 28", 84),
         ("合计", "排除教师、重放、短分支与开发集", 912)])
    val = data["val"]
    add("history", [12, 18, 20, 16, 17, 17], "模型|平移误差|开合一致率|曾抬高|首次入篮|成功率",
        [[k, f"{val[k]['error']:.5f}", f"{1-val[k]['errors']/2048:.2%}", row["raised"],
          f"{sum(row['hit'])}/14", f"{sum(row['hit'])/14:.1%}"] for k, row in data["history"].items()])
    add("switch", [12, 22, 23, 19, 24], "模型|错误总数|切换区错误|局部错误率|其余位置错误",
        [[k, f"{v['errors']}/2,048", f"{inside}/96", f"{inside/96:.1%}", f"{v['errors']-inside}/1,952"]
         for k in data["history"] for v in [val[k]] for inside in [v["windows"][1][1]]])
    series = data["series"]
    def scores(k):
        return [f"{sum(d['hit'])}/{len(d['hit'])}" for d in series[k]]
    add("demos", [9, 35, 17, 13, 13, 13], "组别|训练示范|平移误差|原始|变化|受阻",
        [[k, label, f"{val['R1' if k=='A' else k]['error']:.4f}", *scores(k)] for k, label in
         zip("ABCDE", ("普通 32 条", "受扰恢复 32 条", "普通扩增 200 条", "两类各 100 条", "两类各 500 条"), strict=True)])
    add("budget", [8, 14, 15, 15, 15, 11, 11, 11], "组别|更新步数|起点覆盖|动作覆盖|平移误差|原始|变化|受阻",
        [[k, f"{n:,}", f"{c['observations']/c['valid']:.1%}", f"{c['targets']/c['valid']:.1%}",
          f"{val[k]['error']:.4f}", *scores(k)] for k, n in zip("EFGH", [1200, 5000, 10000, 20000], strict=True)
         for c in [data["coverage"][k]]])
    add("cadence", [12, 15, 28, 15, 15, 15], "模型|32 步|只追加第 132 步|16 步|8 步|4 步",
        [[k.upper(), *[f"{p[m]}/14" for m in ["h32", "once", "h16", "h8", "h4"]]] for k, p in data["plans"].items()])
    cells = data["cells"]
    add("seeds", [12, 8, 8, 13, 13, 13, 15, 18], "权重|h|K|42|31415|27182|合计|入篮率",
        [[*k.split("/"), *a["seed"], f"{a['total']}/84", f"{a['total']/84:.1%}"]
         for k in CELLS for a in [cells[k]["hit"]]])
    add("stages", [20, 22, 22, 21, 15], "模型 / h / K|未抬高且失败|抬高后失败|命中未放稳|严格达标",
        [[k.replace("/", " / "), *cells[k]["stages"]] for k in CELLS])
    add("outcomes", [20, 17, 18, 21, 24], "模型 / h / K|首次入篮|持续入篮|立即保持放稳|用完计划放稳",
        [[k.replace("/", " / "), *[f"{cells[k][a]['total']}/84" for a in ["hit", "stable", "hold", "carry"]]]
         for k in CELLS])
    add("cost", [19, 16, 14, 15, 18, 18], "模型 / h / K|观察/回合|请求数|推理 P50|往返 P50|往返 P95",
        [[k.replace("/", " / "), f"{tim['decisions']/84:.1f}", f"{u['n']:,}", f"{u['inference'][0]:.0f}",
          *[f"{x:,.0f}" for x in u["roundtrip"]]] for k in CELLS for tim in [cells[k]["time"]] for u in [tim["transfer"]]])
    add("settings", [22, 78], "项目|记录值",
        [("仿真", "HF-LIBERO 0.1.6，MuJoCo 3.3.0，robosuite 1.4.0"),
         ("学习框架", "LeRobot 0.5.2，PyTorch 2.8.0，Transformers 5.3.0"),
         ("基座与精度", "lerobot/smolvla_base，CUDA 上使用 BF16 自动混合精度"),
         ("优化器", "AdamW，β₁ = 0.9，β₂ = 0.95，权重衰减 10⁻¹⁰，梯度范数上限 10"),
         ("批量与验证", "每批 12 个窗口，验证噪声种子 713，验证窗口 4 × 16"),
         ("输入与控制", "双 RGB、8 维状态、英文指令，每块 32 × 7，控制频率 20 Hz"),
         ("训练记录", "R4 累计 62.46 秒，E 至 H 长程日志 1,626.98 秒，含验证"),
         ("显存", "两次日志中 PyTorch 预留峰值均为 2,308 MiB")])
    add("branches", [13, 11, 19, 19, 19, 19], "权重|编号|旧观测旧噪声|旧观测新噪声|新观测旧噪声|新观测新噪声",
        data["branches"])
    return t
