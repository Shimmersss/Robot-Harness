"""生成奶油奶酪盒入篮的第四轮学习报告。只读取各轮已完成的训练、评测及录像。"""

import argparse
import json
import math
from pathlib import Path
import re

if __package__:
    from . import compare, dagger_report, report
else:
    import compare
    import dagger_report
    import report


def training_inputs(baseline, previous, root):
    old, last, new = (report.read(p / "v1/stats.json") for p in (baseline, previous, root))
    settings = report.read(root / "v1/settings.json")
    parent = report.read(baseline / "v1/settings.json")
    if (settings.get("init") != "step-1200" or settings.get("base") != "lerobot/smolvla_base"
            or not re.fullmatch("[0-9a-f]{64}", settings.get("init_sha256", ""))
            or settings.get("lr") != 1e-5 or parent["lr"] != 1e-4 or settings.get("dagger_fraction") != .1
            or settings.get("steps") != 400 or settings.get("batch") != 12 or settings.get("seed") != 42):
        raise ValueError("请核实续训来源、学习率、步数及 DAgger 配比")
    if (old.get("dagger") or not new.get("dagger") or new["dagger"] != last["dagger"]
            or not old.get("extra") or old["extra"] != last["extra"] or new["extra"] != old["extra"]
            or any(new[key] != old[key] for key in ("state", "action", "task", "hz", "cameras", "chunk_size"))
            or any(new[key] != last[key] for key in ("ids", "invalid_actions"))):
        raise ValueError("需沿用第二轮归一化统计量、第三轮训练数据及有效动作掩码")
    counts = report.read(root / "v1/sampling.json")
    validate_counts(counts, settings)
    metrics = [json.loads(s) for s in (root / "v1/metrics.jsonl").read_text().splitlines() if s.strip()]
    validation = [r for r in metrics if "validation" in r]
    if ([r["step"] for r in validation] != [0, 200, 400]
            or any(r["validation"]["windows"] != 64 for r in validation)
            or max(r["lr"] for r in metrics if "lr" in r) != settings["lr"]):
        raise ValueError("检查留出窗口、验证时刻与学习率记录")
    return settings, counts, metrics, new


def validate_counts(counts, settings):
    groups = [counts[name] for name in ("original", "extra", "dagger")]
    if (any(type(n) is not int or n <= 0 for n in [*groups, counts["total"]])
            or sum(groups) != counts["total"] or counts["total"] != settings["steps"] * settings["batch"]
            or counts["dagger"] * 10 != counts["total"]):
        raise ValueError("训练窗口计数与 90% 原有示范、10% 接管示范不一致")


def sampling_view(root, baseline, stats, counts):
    """用实际抽样记录说明动作窗口与有效标签的区别。"""
    import numpy as np

    with np.load(baseline / "v1/eval-1200.npz", allow_pickle=False) as before:
        for step in (0, 200, 400):
            with np.load(root / f"v1/eval-{step}.npz", allow_pickle=False) as now:
                fields = ["truth", "episode", "start"] + ([] if step else ["pred"])
                if any(not np.array_equal(before[k], now[k]) for k in fields):
                    raise ValueError("续训起点的预测或留出验证数据与第二轮不一致")
    plan = np.load(root / "v1/sampling.npy", allow_pickle=False)
    if plan.shape != (400, 12, 2) or plan.dtype.kind not in "iu":
        raise ValueError("抽样记录形状或类型错误")
    ids = stats["ids"]["train"]
    valid = np.zeros((max(ids)+1, 188), dtype=bool)
    valid[ids] = True
    valid[tuple(np.asarray(stats["invalid_actions"]).T)] = False
    ep, t = plan.reshape(-1, 2).T
    if (np.any(plan < 0) or np.any(ep >= len(valid)) or np.any(t >= 188) or not valid[ep, t].all()):
        raise ValueError("窗口越界、源于验证集或无效帧")
    kinds = np.zeros(len(valid), dtype=int)
    sources = np.arange(len(valid))
    for k, name in enumerate(("extra", "dagger"), start=1):
        for r in stats[name]:
            kinds[r["row"]] = k
            sources[r["row"]] = r["source_index"]
    which = kinds[ep]
    if (np.bincount(which).tolist() != [counts[k] for k in ("original", "extra", "dagger")]
            or np.any((which == 2).reshape(-1, 5, 12).sum(axis=2) != [1, 1, 1, 1, 2])
            or np.any(sources[ep] >= 32)):
        raise ValueError("逐步抽样记录、训练来源与计数不符")
    steps = t[:, None] + np.arange(32)
    lengths = ((steps < 188) & valid[ep[:, None], steps.clip(max=187)]).sum(axis=1)
    samples = np.stack([which, sources[ep], t+1, lengths], axis=1).reshape(400, 12, 4)
    data = dagger_report.payload(samples=samples.tolist())
    return f"""<section id="batches"><h2>动手拆开一个训练批次</h2>
        <p>拖动滑块切换 5 个连续批次。每行代表一次参数更新，点一个方格可以检查它来自哪条示范。</p>
        <div class="row"><label for="block">更新步数</label><input type="range" id="block" min="0" max="79" value="0">
        <output id="interval" for="block"></output></div>
        <div id="windows"></div><p id="sample-detail" aria-live="polite"></p>
        <p class="muted">普为普通抓放，纠为受扰纠偏，接为老师接管。每个窗口最多 32 个动作，超出片段和无效的位置都会被忽略。
        这次共抽到 {len(np.unique(plan.reshape(-1, 2), axis=0)):,} 个不同的起点。
        若改按含重复的有效动作位置计数，接管占 {int(lengths[which==2].sum()):,} / {int(lengths.sum()):,}
        ≈ {lengths[which==2].sum()/lengths.sum():.2%}，与按窗口数计算的 10% 略有差异。</p>
        <script type="application/json" id="sample-data">{data}</script></section>"""


def paired(baseline, candidate, root, stats):
    """检查点步号已由 load_run 分别校验。其余设置继续逐项比较。"""
    for run in (baseline, candidate):
        protocol = {key: value for key, value in run["config"].items() if key != "checkpoint"}
        if (run["base"] != "lerobot/smolvla_base" or run["seed"] not in (None, 42)
                or protocol != dict(control_hz=20, settle_steps=10, horizon=32, samples=4,
                                    zero_noise=False, max_steps=240)):
            raise ValueError("评测设置不符合既定协议")
    if (not (root / "matched/summary.json").exists()
            and any(baseline["records"][i][1] != candidate["records"][i][1] for i in compare.INDICES)):
        raise ValueError("手臂初始读数有差异，缺少完整的起点复查")
    # 原纠偏来源已核对相同，这里只比较两轮之间新增的接管来源。
    a = dict(baseline, sources=[])
    b = dict(candidate, sources=stats["dagger"])
    for data in (a, b):
        data["config"] = {k: v for k, v in data["config"].items() if k != "checkpoint"}
    return dagger_report.check_starts(a, b, root)


def wins(pairs, aligned=False):
    return sum((row.get("recheck", row) if aligned else row)["success"] for _, row in pairs)


def outcome(score, total):
    text = "超过" if score*2 > total else "恰好是" if score*2 == total else "低于"
    return f"{score}/{total}（{score/total:.1%}），{text} 50%"


def header(pairs, base, run):
    n = len(pairs)
    before = sum(a["success"] for a, _ in pairs)
    after, aligned = wins(pairs), wins(pairs, True)
    checked = [b for _, b in pairs if "recheck" in b]
    details = "两轮首个动作前的手臂读数均一致。"
    if checked:
        names = "、".join(str(r["index"]) for r in checked)
        changed = [str(r["index"])+(" 改为入篮" if r["recheck"]["success"] else " 改为未入篮")
                   for r in checked if r["success"] != r["recheck"]["success"]]
        info = "、".join(changed) if changed else "成败均未改变"
        details = (f'初态 {names} 的手臂读数有差异，单指最大相差 {max(r["recheck"]["finger_mm"] for r in checked):.4f} 毫米。'
                   f'重放第二轮的前序动作，在第一个动作前对齐 8 维手臂读数，{info}。'
                   '补充统计替换所有读数有差异的回合，每个起点只算一次。')
    stable = ""
    if before and after and base["stability"] is not None and run["stability"] is not None:
        stable = (f'另行重放成功轨迹并保持末次夹爪指令一秒，第二轮 {base["stability"]}/{before} 条、'
                  f'第四轮 {run["stability"]}/{after} 条在最后半秒持续入篮。保持动作不计分。')
    return f"""<header><div class="tag">LIBERO　/　SmolVLA　·　第四轮　·　奶油奶酪盒入篮</div>
        <h1>用 10% 接管示范续训，入篮率能超过 50% 吗？</h1>
        <div class="facts"><b>第二轮　{before}/{n}（{before/n:.1%}）</b>
        <b>第四轮　{outcome(after,n)}</b><b>变化　{after-before:+d} 次（{100*(after-before)/n:+.1f} 个百分点）</b></div>
        <p>对齐起点后，第四轮 {outcome(aligned,n)}，较第二轮变化 {100*(aligned-before)/n:+.1f} 个百分点。</p>
        <nav><a href="#history">逐轮对照</a><a href="#guide">读懂一次失手</a><a href="#replay">并排看录像</a>
        <a href="#sampling">训练配比</a><a href="#batches">拆开训练批次</a>
        <a href="#learning">开环验证</a><a href="#teacher">接管示例</a></nav></header>
        <section><h2>先看独立完成了几次</h2>
        <p>14 个起点中，至少要成功 8 次才超过 50%。主成绩使用完整一批的原始结果。
        从场景和手腕两路图像、手臂状态、指令出发，SmolVLA 独自操作，每次把 4 组预测取平均。
        每秒 20 步，走完 32 步再看新画面。首次达到 LIBERO 的入篮条件即结束，最多 240 步。</p>
        <p>{details}</p><p class="muted">{stable}</p></section>"""


def history(first, base, third, pairs):
    names = ["第一轮 · 原始示范", "第二轮 · 加入受扰纠偏", "第三轮 · 加入接管示范", "第四轮 · 从第二轮续训"]
    ids = compare.INDICES
    columns = []
    if first:
        data = report.read(first / "eval-test32/summary.json")
        if (data["task"] != compare.TASK or data.get("aborted") or data["indices"] != ids
                or [r["index"] for r in data["episodes"]] != ids or data["completed"] != len(ids)
                or data["successes"] != sum(r["success"] for r in data["episodes"])):
            raise ValueError("第一轮评测清单不完整")
        columns.append((names[0], [r["success"] for r in data["episodes"]]))
    columns.extend([(names[1], [base["records"][i][0]["success"] for i in ids]),
                    (names[2], [third["records"][i][0]["success"] for i in ids]),
                    (names[3], [row["success"] for _, row in pairs])])
    rows = []
    for name, flags in columns:
        cells = "".join(f'<td class="{"yes" if hit else "no"}">{"✓" if hit else "–"}</td>' for hit in flags)
        rows.append(f'<tr><th scope="row">{name}</th><td>{sum(flags)}/{len(ids)}</td>{cells}</tr>')
    buttons = "".join(f'<th><button data-index="{i}">{i}</button></th>' for i in ids)
    gained = [str(a["index"]) for a, b in pairs if not a["success"] and b["success"]]
    lost = [str(a["index"]) for a, b in pairs if a["success"] and not b["success"]]
    return f"""<section id="history"><h2>同一摆位，哪一轮抓放成功？</h2>
        <p>第二轮到第四轮，新增入篮 {len(gained)} 次（{"、".join(gained) or "无"}），
        失去 {len(lost)} 次（{"、".join(lost) or "无"}）。点击编号并排回看这两轮。</p>
        <div class="scroll"><table class="matrix"><thead><tr><th>原批次</th><th>入篮</th>{buttons}</tr></thead>
        <tbody>{''.join(rows)}</tbody></table></div>
        <p class="muted">✓ 表示入篮，– 表示未入篮。每列是同一官方初态的一次独立执行，表内不替换起点复查结果。
        这组初态 36–49 已用过，每个回合约占 7.1 个百分点。单次训练和重复测试无法证明新摆位也会有同样的变化。</p>
        </section>"""


def reading(pairs):
    a, b = next(pair for pair in pairs if pair[0]["index"] == 37)
    lift = [sum(pair[k]["lifted"] for pair in pairs) for k in (0, 1)]
    misses = [sum(pair[k]["lifted"] and not pair[k]["success"] for pair in pairs) for k in (0, 1)]
    summary = f"""<section id="guide"><h2>先分清抓取和搬运</h2>
        <p>把盒子抬高超过 10 厘米的回合，第二轮有 {lift[0]} 个，第四轮有 {lift[1]} 个。
        其中抬起来却没入篮的分别有 {misses[0]} 个和 {misses[1]} 个。这个高度只用来定位问题。</p>"""
    if not (a["success"] and not b["success"] and a["release"] and b["release"] and b["release"] < a["release"]):
        return summary + "</section>"
    gap = a["release"] - b["release"]
    related = ""
    old, new = next(pair for pair in pairs if pair[0]["index"] == 46)
    if old["success"] and not new["success"] and new["release"] == b["release"] and old["release"]:
        start = (b["release"]-1)//32*32
        related = f"""<p>再看初态 46。第二轮第 {old["release"]} 步松爪，水平距离 {old["release_cm"]:.1f} 厘米。
        第四轮也在第 {new["release"]} 步发出松爪指令，水平距离 {new["release_cm"]:.1f} 厘米。
        两次失手的这条指令都来自第 {start} 步结束时的画面。模型一次给出第 {start+1}–{start+32} 步的动作，
        执行到第 {b["release"]} 步时还没重新看画面。可以用同一权重测试搬运途中更频繁地观察能否改善结果。</p>"""
    return summary + f"""<h3>试读初态 37　·　两轮都抬起来了，哪一轮先松爪？</h3>
        <p>先点下方按钮查看第 {b["release"]} 步。看两侧夹爪的指令，再点第 {a["release"]} 步看盒子去了哪里。
        视频下面的曲线按仿真步对齐，可拖动播放进度查看每一步。</p>
        <div class="row guide-buttons"><button data-jump="{b["release"]}">看第 {b["release"]} 步</button>
        <button data-jump="{a["release"]}">再看第 {a["release"]} 步</button></div>
        <details><summary>展开读数和解释</summary>
        <p>第四轮提前 {gap} 步（{gap/20:.2f} 秒）发出松爪指令，这一步结束时盒子距篮心水平距离为
        {b["release_cm"]:.1f} 厘米。第二轮发出同类指令时只差 {a["release_cm"]:.1f} 厘米。
        夹爪张开需要时间，指令变号与盒子真正离开夹爪可能相隔数步。</p>{related}</details></section>"""


def lesson(settings, counts, metrics, stats, base):
    parts = [("普通抓放", "original"), ("受扰纠偏", "extra"), ("接管恢复", "dagger")]
    labels = []
    for i, (label, key) in enumerate(parts):
        n = counts[key]
        labels.append(f'<b class="part{i}" style="width:{n/counts["total"]:.4%}">{n/counts["total"]:.1%}</b>')
    legend = "".join(f'<span>{label}　{counts[key]:,} 次</span>' for label, key in parts)
    val = report.validation(metrics).replace("基座", "续训前")
    check = next(r["validation"] for r in metrics if r["step"] == 0 and "validation" in r)
    error = base["validation"]["xyz_mae"]
    rates = [r for r in metrics if "lr" in r]
    peak = max(rates, key=lambda r: r["lr"])
    valid_starts = 188 * len(stats["ids"]["train"]) - len(stats["invalid_actions"])
    teacher_starts = sum(sample["valid_actions"] for sample in stats["dagger"])
    return f"""<section id="sampling"><h2>10% 是怎样算出来的？</h2>
        <p>每次训练抽 12 个窗口，更新 400 次，共抽 {counts["total"]:,} 个。
        每个窗口给模型一帧双视角图像、手臂状态和任务指令，目标是接下来至多 32 步的示范动作。
        示范尾部不足 32 步的填充值不参与损失计算。</p>
        <div class="stack">{''.join(labels)}</div><div class="row">{legend}</div>
        <p>原来两种示范共占 90%。另 10% 从第三轮收集的 {len(stats["dagger"])} 条成功接管片段中抽取。
        每 5 批共 60 个窗口，前 4 批各抽 1 个接管窗口，第 5 批抽 2 个，正好是 6/60。
        窗口可以重叠，也能重复抽到同一时刻，所以这里数的是抽样次数。</p>
        <p>如果像第三轮那样，让每个有效起点被抽到的机会相同，接管数据占比的期望值就是
        {teacher_starts:,} ÷ {valid_starts:,} ≈ {teacher_starts/valid_starts:.1%}。这次把比例固定为 10%，
        减少了每 100 个窗口中用于练习中途恢复的次数，给原有抓放动作留出更多练习机会。</p>
        <h3>“从第二轮继续”保留了什么？</h3>
        <p>第三轮从通用模型重新训练。第四轮直接载入第二轮第 1,200 步权重，沿用当时将状态和动作换算到统一尺度的均值、标准差。
        优化器重新建立，没有继承之前累计的更新方向。</p>
        <p>学习率控制参数每次调整的幅度。峰值从 0.0001 降到 0.00001，续训到第 {peak["step"]} 步达到峰值，
        最后降到 {rates[-1]["lr"]:.6f}。低学习率仍可能改变已经学会的抓法。</p>
        <p class="muted">训练初态 0–31，验证初态 32–35。初始权重摘要前 16 位为 {settings["init_sha256"][:16]}。</p>
        </section><div id="learning" class="grid training">
        <section><h2>训练时，模型在学什么？</h2>{report.training(metrics, settings)}</section>
        <section><h2>开环验证能预测入篮吗？</h2>{val}
        <p>第二轮末次平移误差 {error:.5f}。加载后、更新前为 {check["xyz_mae"]:.5f}。
        对相同的 64 个窗口和固定噪声，两次输出的动作数组逐项相等。
        即便单段误差很小，闭环操作时，前一次抓偏也会改变下一次看到的画面。任务成绩仍取上面的独立入篮率。</p>
        </section></div>"""


def example(previous, stats):
    # 沿用第三轮的教学案例，核对接管边界和被替换的动作块。
    source = 5
    row = next(r for r in stats["dagger"] if r["source_index"] == source)
    branch = report.read(previous / "branch/summary.json")
    replay = next(r for r in branch["trials"] if r["source_index"] == source)
    if (not branch["replay_history"] or row["teacher_start"] != replay["teacher_start"] or replay["hit"]
            or any(replay[k] != 0 for k in ("tcp_diff_m", "gripper_diff_m", "rotvec_diff"))):
        raise ValueError("请核对训练初态 5 的接管及历史重放证据")
    clips = [report.video_src(previous, previous / path, link=False)
             for path in ("branch/source_005.mp4", "dagger/source_005/rollout.mp4")]
    if not all(clips):
        raise ValueError("缺少提前松爪的两段对照录像")
    step = row["teacher_start"]
    return f"""<section id="teacher"><h2>接管示范里，哪一段值得学？</h2>
        <p>训练初态 5。第二轮学生刚执行完第 {step} 步，盒子已抬起 {100*replay["height_at_switch_m"]:.1f} 厘米。
        如果此时松爪，盒子会落在哪里？</p>
        <div class="grid"><div><h3>继续执行学生剩余的 {len(replay["steps"])} 步</h3>
        <video id="student" controls muted playsinline preload="metadata" src="{clips[0]}"></video></div>
        <div><h3>ASPIRE 从同一时刻接手</h3>
        <video id="teacher-video" controls muted playsinline preload="metadata" src="{clips[1]}"></video></div></div>
        <button id="branch-play" data-frame="{step}">从交接前一秒播放两段</button>
        <p>左侧只执行了当时已经预测的剩余动作，没有请求下一块。右侧从第 {step+1} 步起由老师继续夹持并送入篮中。
        新的教学标签只取右侧接管后的 {row["valid_actions"]} 个有效动作。两段都不计入自主测试。</p></section>
        <section><h2>这次实验能说明什么？</h2>
        <p>可以判断这份权重在这批起点上能否超过 50%。相比第三轮，第四轮同时换了起始权重、训练步数、归一化统计、
        接管比例和学习率。要单独检验接管数据的作用，可以让两组都从第二轮出发，固定训练步数与学习率，只改变接管占比，
        再用多组随机种子和新摆位复测。</p></section>"""


STYLE = """
nav,.stack{display:flex;flex-wrap:wrap;margin-top:18px;gap:8px 20px}
nav a{color:#a5f7ca;font-size:14px;text-underline-offset:4px}
summary{cursor:pointer;font-weight:650} .stack{gap:0;overflow:hidden;border-radius:8px;margin-bottom:6px}
.stack b{text-align:center;color:white;padding:7px 0;font-size:clamp(10px,2.5vw,14px)}
.part0,.yes{background:#087561;color:white}.part1{background:#426188}.part2{background:#a55920}
.matrix{border-spacing:3px;border-collapse:separate}.matrix td{text-align:center;border:0;border-radius:5px}
.matrix th button{min-width:30px;padding:3px 8px}.matrix th{text-align:center}
.matrix th:first-child{text-align:left}.no{background:#f0f1ee}#branch-play{margin-top:16px}
.training table{white-space:normal}.training section{min-width:0}
.guide-buttons{margin:12px 0}.trace{font-size:13px}.trace svg{margin:0;background:#f6f7f3;border-radius:8px}
.trace output{font-variant-numeric:tabular-nums;display:block;margin:6px 0;min-height:3.5em}
.trace .high{color:#066b5e}.trace .distance-xy{color:#864016}
#windows{display:grid;grid-template-columns:3em repeat(12,minmax(0,1fr));gap:4px;align-items:center;margin:14px 0}
#windows button{border-radius:5px;padding:5px 0;color:white;border:0}
#windows button[aria-pressed=true]{outline:2px solid #142f26;outline-offset:1px}
#sample-detail{color:#164e40;font-weight:600}#block{accent-color:#087561;flex:1;min-width:90px}
@media(max-width:550px){#windows{gap:3px;grid-template-columns:2em repeat(12,minmax(0,1fr))}#windows button{font-size:12px}}
@media(max-width:900px){.training{grid-template-columns:1fr}}
"""

SCRIPT = """<script>
const demo=[el("student"),el("teacher-video")];
const charts=movies.map(v=>{
 const chart=document.createElement("div");
 chart.className="trace";
 el(v.id+"-info").after(chart);
 return chart
});
function drawTrace(){
 charts.forEach((div,k)=>{
  const row=pair[k],n=row.path.length;
  if(div.dataset.key!==String(row.index)){
   div.dataset.key=row.index;
   const lines=[0,1].map(col=>row.path.map((r,i)=>(i+1)*460/seek.max+","+(95-1.8*r[col])).join(" "));
   div.innerHTML='<svg viewBox="0 0 460 112" aria-label="盒心高度和到篮心的水平距离随时间的变化">'+
    '<path d="M0 95H460 M0 59H460 M0 23H460" fill="none" stroke="#d8dfdb" stroke-dasharray="4 4"/>'+
    lines.map((pts,i)=>'<polyline points="'+pts+'" stroke="'+(i?"#b9662f":"#07856e")+'" stroke-width="2.5" fill="none"/>').join("")+
    '<line y1="2" y2="110" stroke="#192d26" stroke-width="2"/></svg><output></output>';
  }
  const frame=Math.min(n,Number(seek.value)),x=frame*460/seek.max;
  const cursor=div.querySelector("line");
  cursor.setAttribute("x1",x);cursor.setAttribute("x2",x);
  const out=div.querySelector("output");
  if(!frame){out.innerHTML='<b class="high">绿线为盒心高度</b>　<b class="distance-xy">橙线为距篮心水平距离</b><br>横轴为时间，水平虚线从下到上为 0、20、40 厘米。';return}
  const [height,dist,grip]=row.path[frame-1];
  out.innerHTML='<b class="high">高度 '+height.toFixed(1)+' cm</b>　<b class="distance-xy">水平距离 '+dist.toFixed(1)+
    ' cm</b><br>第 '+frame+' 步　·　夹爪指令 '+grip.toFixed(3)+'（'+(grip<0?"松开":grip>0?"合拢":"中性")+'）'
 })
}
new MutationObserver(drawTrace).observe(el("clock"),{childList:true});
drawTrace();
for(const b of document.querySelectorAll("[data-jump]"))b.onclick=()=>{
 if(pair[0].index!==37)choose(37);
 seekFrame(Number(b.dataset.jump));
 el("replay").scrollIntoView({block:"start"})
};
el("branch-play").onclick=async function(){
 pause();
 for(const video of demo){video.pause();video.currentTime=Number(this.dataset.frame)/hz-1}
 try{await Promise.all(demo.map(v=>v.play()))}catch{demo.forEach(v=>v.pause())}
};
for(const v of demo)v.onplay=pause;
for(const v of movies)v.onplay=()=>demo.forEach(w=>w.pause());
const batches=JSON.parse(el("sample-data").textContent).samples;
function drawWindows(){
 const start=5*Number(el("block").value), grid=el("windows");
 el("interval").textContent=(start+1)+" – "+(start+5)+" / 400";
 grid.replaceChildren();
 for(let i=start;i<start+5;i++){
  const label=document.createElement("span");label.textContent=i+1;grid.append(label);
  batches[i].forEach(([kind,source,t,length],j)=>{
   const b=document.createElement("button");
   b.className="part"+kind;b.textContent=["普","纠","接"][kind];
   b.title="第 "+(i+1)+" 批，第 "+(j+1)+" 个窗口";
   b.onclick=()=>{
    for(const cell of grid.querySelectorAll("button"))cell.setAttribute("aria-pressed",String(cell===b));
    el("sample-detail").textContent=b.title+"　·　"+["普通抓放","受扰纠偏","接管恢复"][kind]+
      "　·　训练初态 "+source+"　·　片段内第 "+t+" 步起，"+length+" 个有效动作，忽略 "+(32-length)+" 个位置。"
   };
   grid.append(b)
  })
 }
 grid.querySelector(".part2").click()
}
el("block").oninput=drawWindows;drawWindows();
</script></html>"""


def rounds(text):
    return text.replace("前轮", "第二轮").replace("本轮", "第四轮").replace("第三轮", "第四轮")


def followup(root):
    match = re.fullmatch(r"smol-continue-([0-9]{8})", root.name)
    if match:
        sibling = root.with_name("smol-cadence-" + match.group(1))
        if (sibling / "index.html").is_file():
            return f'<a href="../{sibling.name}/index.html">后续实验 · 搬运时多久看一次</a>'
    return ""


def render(baseline, previous, root, first=None):
    settings, counts, metrics, stats = training_inputs(baseline, previous, root)
    a = compare.load_run(baseline)
    third = compare.load_run(previous)
    b = compare.load_run(root, checkpoint=400)
    pairs = paired(a, b, root, stats)
    for pair in pairs:
        for path, row in zip((baseline, root), pair, strict=True):
            steps = report.read(path / "eval-test32" / f'ep_{row["index"]:03d}' / "trace.json")["steps"]
            row["path"] = [[round(s["object"][2]*100, 3),
                            round(math.dist(s["object"][:2], s["basket"][:2])*100, 3), s["action"][6]]
                           for s in steps]
            if row["steps"] >= 97:
                command = steps[96]["action"][6]
                grip = "松开" if command < 0 else "合拢" if command > 0 else "中性"
                row["markers"][:0] = [(f'盒心高度 {steps[95]["object"][2]*100:.1f} cm', 96),
                                      (f"新一组首条指令为{grip}", 97)]
    head = report.HEAD.replace("奶油奶酪盒入篮 · SmolVLA 仿真报告", "SmolVLA · 10% 接管示范续训")
    head = head.replace("</style>", compare.STYLE + STYLE + "</style>")
    controls = rounds(compare.PLAYER + compare.pair_table(pairs))
    review = rounds(dagger_report.rechecks(pairs, root) + dagger_report.lift_review(baseline, root, pairs))
    scripts = ('<script type="application/json" id="records">' + dagger_report.payload(pairs=pairs, hz=20)
               + rounds(compare.SCRIPT).removesuffix("</html>") + SCRIPT)
    intro = header(pairs, a, b).replace("</nav>", followup(root) + "</nav>")
    return (head + intro + history(first, a, third, pairs) + reading(pairs) + controls + review
            + lesson(settings, counts, metrics, stats, a) + sampling_view(root, baseline, stats, counts)
            + example(previous, stats) + "</main>" + scripts)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True, help="第二轮实验目录")
    cli.add_argument("--previous", type=Path, required=True, help="第三轮实验目录")
    cli.add_argument("--root", type=Path, required=True, help="第四轮实验目录")
    cli.add_argument("--first", type=Path, help="第一轮实验目录，默认按同一批实验目录名称推断")
    args = cli.parse_args()
    first = args.first
    if not first and args.baseline.name.startswith("smol-aspire-"):
        sibling = args.baseline.with_name(args.baseline.name.replace("smol-aspire-", "smol-first-", 1))
        if sibling.is_dir():
            first = sibling
    out = args.root / "continue.html"
    out.write_text(render(args.baseline, args.previous, args.root, first), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
