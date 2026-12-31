"""按初始摆位配对两轮 LIBERO 复测，生成包含双路回放的离线中文报告。"""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

if __package__:
    from .report import HEAD, episode, read, video_src
else:
    from report import HEAD, episode, read, video_src


INDICES = list(range(36, 50))
TASK = "pick up the cream cheese and place it in the basket"


def trial(root, folder, row, config):
    i = row["index"]
    path = folder / f"ep_{i:03d}"
    trace = read(path / "trace.json")
    steps, requests = trace.get("steps", []), trace.get("requests", [])
    if read(path / "result.json") != row or type(row["success"]) is not bool:
        raise ValueError(f"初态 {i} 的回合结果与摘要不符")
    if (not 0 < len(steps) <= config["max_steps"] or [s["step"] for s in steps] != list(range(len(steps)))
            or any(s["success"] for s in steps[:-1]) or type(steps[-1]["success"]) is not bool):
        raise ValueError(f"初态 {i} 的轨迹步数或首次成功位置异常")
    if (len(requests) != row["requests"]
            or [r["step"] for r in requests] != list(range(0, len(steps), config["horizon"]))
            or any(r["predicted"] != config["horizon"] for r in requests)):
        raise ValueError(f"初态 {i} 的推理记录与执行长度不符")
    state = requests[0]["state"]
    if len(state) != 8 or not all(map(math.isfinite, state)):
        raise ValueError(f"初态 {i} 缺少有效的起始手臂状态")
    result = episode(root, folder, row, link=False)
    if not result["video"]:
        raise ValueError(f"初态 {i} 缺少录像")
    # 与单轮报告保持同一口径。略过接近阶段偶尔出现的短暂合拢。
    result["release"] = None
    if result["closed"]:
        _, end = max(result["closed"], key=lambda span: span[1] - span[0])
        result["release"] = next((s["step"] + 1 for s in steps[end:] if s["action"][6] < 0), None)
    if (result["release"] is None) != (result["release_cm"] is None):
        raise ValueError(f"初态 {i} 的松开指令与水平距离不匹配")
    # 未记录第 0 步之前的物体真值。仅比较执行第一个动作后的首条位置记录。
    coords = [steps[0][key] for key in ("object", "basket")]
    if any(len(v) != 3 or not all(map(math.isfinite, v)) for v in coords):
        raise ValueError("缺少物体或篮子首步位置")
    return result, state, coords


def load_run(root, *, checkpoint=1200):
    folder = root / "eval-test32"
    summary = read(folder / "summary.json")
    method = read(folder / "method.json")
    if summary.get("task") != TASK or summary.get("aborted"):
        raise ValueError("需要完整的奶油奶酪盒入篮评测")
    rows = summary["episodes"]
    for indices in (summary["indices"], [row["index"] for row in rows]):
        if any(type(i) is not int for i in indices) or sorted(indices) != INDICES:
            raise ValueError("评测清单与回合均须各含一次初态 36–49")
    n = len(INDICES)
    wins = sum(row["success"] for row in rows)
    if (summary["completed"] != n or summary["successes"] != wins
            or not math.isclose(summary["success_rate"], wins / n)):
        raise ValueError("成功数或完成数与逐回合结果不符")
    config = {key: summary[key] for key in ("control_hz", "settle_steps", "horizon", "max_steps")}
    config.update({key: method[key] for key in ("checkpoint", "samples", "zero_noise")})
    if (config["horizon"] != 32 or config["checkpoint"] != checkpoint or type(config["zero_noise"]) is not bool
            or any(type(config[k]) is not int or config[k] <= 0 for k in ("samples", "control_hz", "max_steps"))):
        raise ValueError(f"应使用 {checkpoint} 步检查点、32 步执行长度和有效的采样设置")
    metrics = [json.loads(line) for line in (root / "v1/metrics.jsonl").read_text(encoding="utf-8").splitlines()
               if line.strip()]
    validation = [r["validation"] for r in metrics if r["step"] == config["checkpoint"] and "validation" in r]
    if len(validation) != 1 or max(r["step"] for r in metrics) != config["checkpoint"]:
        raise ValueError(f"训练日志中缺少唯一的 {checkpoint} 步末次验证")
    settings = read(root / "v1/settings.json")
    if settings and settings["steps"] != config["checkpoint"]:
        raise ValueError("训练设置与检查点步数不符")
    stats = read(root / "v1/stats.json")
    sources = [row["source_index"] for row in stats.get("extra", [])]
    if any(type(i) is not int or not 0 <= i < 32 for i in sources):
        raise ValueError("纠偏示范包含训练范围 0–31 以外的初态")
    if stats and (stats["task"] != TASK or sorted(stats["ids"]["val"]) != list(range(32, 36))):
        raise ValueError("训练任务或留出示范编号与既定划分不符")
    records = {row["index"]: trial(root, folder, row, config) for row in rows}
    verified = read(root / "verify.json")
    stability = None
    if verified:
        checks = [r for r in verified["episodes"] if r["source"] == folder.name]
        if sorted(r["index"] for r in checks) != sorted(r["index"] for r in rows if r["success"]):
            raise ValueError("成功复验集合与原始成功回合不同")
        stability = sum(r["replay_success"] and r["extra"]["stable_last_10"] for r in checks)
    return dict(config=config, base=settings.get("base"), seed=method.get("seed"),
                validation=validation[0], records=records, sources=sources, stability=stability)


def paired(a, b):
    for key, label in (("config", "推理或仿真"), ("base", "模型基座"), ("seed", "推理随机种子")):
        if a[key] != b[key] and None not in (a[key], b[key]):
            raise ValueError(f"两轮的{label}设置不同，不能按相同条件配对")
    if a["sources"]:
        raise ValueError("前轮目录包含纠偏示范，请检查 --baseline 和 --root 顺序")
    pairs = []
    for i in INDICES:
        old, start_a, poses_a = a["records"][i]
        new, start_b, poses_b = b["records"][i]
        # 同一官方初态经过 10 步稳定动作后可能有微小残差，分开检查米和弧度。
        pos = math.dist(start_a[:3], start_b[:3])
        rot = math.dist(start_a[3:6], start_b[3:6])
        finger = max(abs(x-y) for x, y in zip(start_a[6:], start_b[6:], strict=True))
        if max(pos, finger) > 1e-5 or rot > 1e-5:
            raise ValueError(f"初态 {i} 的动作前手臂状态不一致，请核对摆位和轨迹")
        if any(math.dist(x, y) > 1e-6 for x, y in zip(poses_a, poses_b, strict=True)):
            raise ValueError(f"初态 {i} 的首步物体或篮子位置不符")
        new["residual"] = dict(position=pos, rotation=rot, finger=finger)
        pairs.append([old, new])
    return pairs


def verdict(row):
    if row["success"]:
        return '<span class="distance hit">入篮</span>'
    return '<span class="distance miss">未入篮</span>'


def values(a, b, key):
    def display(x):
        if x is None:
            return "—"
        return str(x) if key == "release" else f"{x:.2f}"

    return f"{display(a[key])} → {display(b[key])}"


def pair_table(pairs):
    body = []
    for a, b in pairs:
        index = a["index"]
        body.append(f"""<tr><th scope="row"><button data-index="{index}" aria-label="回放初态 {index}">{index}</button></th>
            <td>{verdict(a)} → {verdict(b)}</td><td>{values(a,b,"lift")}</td>
            <td>{values(a,b,"release")}</td><td>{values(a,b,"release_cm")}</td></tr>""")
    return f"""<section><h2>全部初态逐一对照</h2>
        <p>每一格从前轮指向本轮。点击初态编号，可回看对应的两条录像。</p>
        <div class="scroll"><table><thead><tr><th>初态</th><th>任务结果</th><th>最高抬升（厘米）</th>
        <th>首次松开（步）</th><th>松开时水平距离（厘米）</th></tr></thead><tbody>{''.join(body)}</tbody></table></div>
        <p class="muted">抬升取盒子相对起点的最大高度变化。首次松开取最长一段连续合拢指令后的首条负夹爪指令，步数从 1 开始。
        距离取该步执行后盒子和篮子中心的水平距离。指令的发出时间与真实脱离时刻可能不同。横线表示未记录到相应指令。</p></section>"""


def overview(pairs, config, sources, stability):
    n = len(pairs)
    counts = Counter((a["success"], b["success"]) for a, b in pairs)
    old, new = (sum(pair[k]["success"] for pair in pairs) for k in (0, 1))
    lift_a, lift_b = (sum(pair[k]["lifted"] for pair in pairs) for k in (0, 1))
    noise = "全零" if config["zero_noise"] else "随机"
    details = "主评测在首次命中时结束。"
    drift = [(old["index"], new["residual"]) for old, new in pairs if any(new["residual"].values())]
    note = ""
    if drift:
        names = "、".join(str(index) for index, _ in drift)
        pos = max(d["position"] for _, d in drift) * 1e6
        finger = max(d["finger"] for _, d in drift) * 1e6
        note = (f"两轮按官方初态编号对齐。稳定动作后，初态 {names} 的手臂读数有微小差异，"
                f"末端位置最多相差 {pos:.2f} 微米，单个夹指最多相差 {finger:.2f} 微米。"
                "所有首步记录的盒子与篮子位置均在 1 微米误差内。")
    if None not in stability:
        details += (f"另外重放成功轨迹，追加 1 秒零位姿增量并保持末步夹爪指令，"
                    f"前轮有 {stability[0]} 条、本轮有 {stability[1]} 条在最后半秒持续满足入篮条件。"
                    "额外动作不计入原分数。")
    change = (f"本轮在训练初态 0–31 中的 {len(set(sources))} 个摆位上增加了 {len(sources)} 条 ASPIRE 纠偏示范。"
              if sources else "本轮目录没有纠偏示范的来源记录，无法核实新增示范数量。")
    return f"""<header><div class="tag">LIBERO &nbsp; / &nbsp; SmolVLA　·　同一批初态复测</div>
        <h1>增加 ASPIRE 纠偏示范后，哪些摆位入篮了？</h1>
        <div class="facts"><b>前轮入篮　{old}/{n}（{old/n:.1%}）</b><b>本轮入篮　{new}/{n}（{new/n:.1%}）</b>
        <b>净变化　{new-old:+d} 个回合（{100*(new-old)/n:+.1f} 个百分点）</b></div></header>
        <section><h2>按初态配对看变化</h2>
        <div class="row">
        <span class="distance hit">本轮才入篮　{counts[False, True]}</span>
        <span class="distance miss">仅前轮入篮　{counts[True, False]}</span>
        <span class="distance">两轮都入篮　{counts[True, True]}</span>
        <span class="distance">两轮均未入篮　{counts[False, False]}</span></div>
        <p>前轮有 {lift_a} 个回合把盒子抬高超过 10 厘米，本轮有 {lift_b} 个。任务成绩只看 LIBERO 的入篮判定。
        {details}</p>
        <p>两轮各从同一基座训练 {config["checkpoint"]:,} 步。{change}
        初态 36–49 已在前轮使用，这次是同一批 14 个摆位的复测，不能当作新盲测。
        增加示范也会改变训练样本的数量和分布，无法把成绩差异单独归因于纠偏。</p>
        <p class="muted">{note}</p>
        <p class="muted">两轮均以 {config["control_hz"]} Hz 执行动作，每次对 {config["samples"]} 组预测取平均，
        使用{noise}初始噪声。每次最多执行 {config["horizon"]} 步，每回合上限 {config["max_steps"]} 步。</p></section>"""


def teacher_section(root):
    active, off = (read(root / key / "summary.json") for key in ("extra", "no-feedback"))
    if not active or not off:
        return ""
    trials = active["trials"]
    before = {r["source_index"]: r for r in off["trials"]}
    if (len(trials) != len(before) or set(before) != {r["source_index"] for r in trials}
            or len(off["trials"]) != len(trials)):
        raise ValueError("老师对照组的初态不匹配")
    pre, post, retries, clips = [], [], [], []
    for row in trials:
        i = row["source_index"]
        if (not row["feedback"] or before[i]["feedback"] or any(
                row[k] != before[i][k] for k in ("empty_grasp", "lag", "bias_m"))):
            raise ValueError("同一初态的教师扰动设置不一致")
        path = root / "extra" / f"source_{i:03d}"
        steps = read(path / "trace.json")["observations"]
        if row["empty_grasp"] and "retry" in row["event_types"]:
            retries.append(i)
        elif not row["empty_grasp"] and "correction" in row["event_types"]:
            approach = next(s for s in steps if s["stage"] == "approach")
            realign = next(s for s in steps if s["stage"] == "realign")
            for seq, state in ((pre, approach), (post, realign)):
                seq.append(1000 * math.dist(state["tcp_xyz"][:2], approach["target_xyz"][:2]))
        if i in (0, 3):
            name = "首次空抓后重试" if row["empty_grasp"] else "腕部复测抓点"
            video = video_src(root, path / "rollout.mp4", link=False)
            clips.append(f'<div><h3>训练初态 {i}　{name}</h3>'
                         f'<video controls muted playsinline preload="metadata" src="{video}"></video></div>')
    errors = (f"相对复测抓点，末端水平距离的中位数从 {median(pre):.1f} 毫米降至 {median(post):.1f} 毫米。"
              if pre else "")
    n = len(trials)
    return f"""<section><h2>老师怎样示范纠错？</h2>
        <p>给训练初态加入相同扰动，关闭视觉纠偏和重试时入篮 {sum(r["success"] for r in before.values())}/{n}，
        打开后入篮 {sum(r["success"] for r in trials)}/{n}。这是老师在受扰条件下的对照，单独计分。</p>
        <p>{len(pre)} 次用腕部相机复测并重新对准，{len(retries)} 次在首次空抓后重试。{errors}
        老师能看仿真分割和深度。学生只看两路彩色图、手臂状态和语言指令，测试时没有老师接管。</p>
        <div class="grid">{''.join(clips)}</div>
        <p class="muted">录像保留全过程。训练只取每条成功纠偏示范末尾连续 188 步，剔除故意引入的错误标签。
        搬运中短暂降低一个方向的执行速度，训练标签仍是老师发出的指令。</p></section>"""


def validation_table(a, b):
    rows = []
    for label, record in (("前轮", a), ("本轮", b)):
        v = record["validation"]
        rows.append(f"""<tr><th scope="row">{label}</th><td>{int(v['windows'])}</td>
            <td>{v['xyz_mae']:.4f}</td><td>{v['angle_mae']:.4f}</td><td>{v['grip_sign']:.1%}</td></tr>""")
    return f"""<section><h2>开环验证怎样变化？</h2>
        <table><thead><tr><th>训练轮次</th><th>窗口数</th><th>平移误差</th><th>旋转误差</th><th>开合一致</th></tr></thead>
        <tbody>{''.join(rows)}</tbody></table>
        <p class="muted">两轮均取第 1,200 步的留出示范验证。平移和旋转误差是同一动作维度上的平均绝对差，开合一致率比较指令正负号。
        每个窗口都从示范状态出发，无法反映模型实际操作时偏差的累积。</p></section>"""


STYLE = """
.scroll{overflow:auto}table{white-space:nowrap}tbody tr:last-child{font-weight:inherit;background:transparent}
tr:has(button[aria-pressed=true]){background:#eaf7ef}th button{min-width:50px}
td .distance{padding:3px 5px;font-size:inherit}
#choices{gap:5px}#choices button{padding:5px 12px}
#replay{scroll-margin:12px}.grid>div{min-width:0}
h3{font-size:17px;margin:14px 0 5px}.controls{gap:8px;margin:15px 0}
#seek{flex:1;min-width:92px;accent-color:#06765e}.jump{gap:5px;margin-top:6px}
.jump button{font-size:12px;padding:4px 7px}output{font-variant-numeric:tabular-nums}
#warning{color:#873919}button:disabled{opacity:.5;cursor:default}
@media(max-width:790px){.grid{grid-template-columns:1fr 1fr;gap:9px}}
@media(max-width:610px){.grid{grid-template-columns:1fr;gap:0}.controls output{width:100%}}
"""


PLAYER = """<section id="replay"><h2 id="where" aria-live="polite">并排回放</h2>
<div class="row" id="choices"></div>
<div class="grid">
<div><h3 id="a-label"></h3><video id="a" muted playsinline preload="auto" aria-label="前轮录像"></video>
<p id="a-info"></p><div class="row jump" id="a-events"></div></div>
<div><h3 id="b-label"></h3><video id="b" muted playsinline preload="auto" aria-label="本轮录像"></video>
<p id="b-info"></p><div class="row jump" id="b-events"></div></div>
</div>
<div class="row controls"><button id="play">同步播放</button><button id="reset">回到起点</button>
<input type="range" value="0" min="0" step="1" id="seek" aria-label="两轮共同的仿真步">
<output id="clock" for="seek"></output></div>
<p id="warning" role="alert"></p>
<p class="muted">每段录像左边为场景相机，右边为腕部相机。点击事件可让两轮同时跳到对应的仿真步。
较短的回合先结束后，画面会停在最后一帧。</p></section>"""


SCRIPT = """</script><script>
const el=id=>document.getElementById(id);
const {pairs,hz}=JSON.parse(el("records").textContent);
const movies=[el("a"),el("b")],seek=el("seek"),play=el("play");
let pair,master,playing=false,generation=0;
function mark(frame){
 seek.value=frame;
 el("clock").textContent="第 "+frame+" 步 · "+(frame/hz).toFixed(2)+" 秒"
}
function pause(){
 generation++;playing=false;
 movies.forEach(v=>v.pause());play.textContent="同步播放"
}
function seekFrame(frame){
 pause();mark(frame);
 movies.forEach((v,k)=>{v.currentTime=(Math.min(frame,pair[k].steps)+.1)/hz})
}
function tick(token){
 if(token!==generation)return;
 const t=master.currentTime;
 mark(Math.min(+seek.max,Math.floor(t*hz)));
 if(master.ended){seekFrame(+seek.max);return}
 for(const v of movies){
  if(v!==master&&!v.ended&&!v.seeking&&Math.abs(v.currentTime-t)>.08&&t<v.duration)v.currentTime=t
 }
 requestAnimationFrame(()=>tick(token))
}
play.onclick=async()=>{
 if(playing){pause();return}
 if(+seek.value===+seek.max)seekFrame(0);
 const token=++generation;
 playing=true;play.textContent="暂停";el("warning").textContent="";
 try{
  await Promise.all(movies.map((v,k)=>+seek.value<pair[k].steps?v.play():null));
  tick(token)
 }catch(e){
  if(token===generation){pause();el("warning").textContent="播放失败，请检查浏览器是否支持 H.264 视频。"}
 }
};
seek.oninput=()=>seekFrame(+seek.value);
el("reset").onclick=()=>seekFrame(0);
function choose(index){
 pause();pair=pairs.find(p=>p[0].index===index);
 el("where").textContent="初态 "+index+"　·　并排回放";el("warning").textContent="";
 for(const b of document.querySelectorAll("[data-index]"))b.setAttribute("aria-pressed",String(+b.dataset.index===index));
 master=movies[pair[0].steps>=pair[1].steps?0:1];
 seek.max=Math.max(...pair.map(r=>r.steps));mark(0);
 for(const [k,r] of pair.entries()){
  const v=movies[k],id=v.id;
  v.src=r.video;
  el(id+"-label").textContent=(k===0?"前轮":"本轮")+"　"+(r.success?"入篮":"未入篮")+" · "+r.steps+" 步";
  el(id+"-info").textContent="抬高 "+r.lift.toFixed(2)+" 厘米 · "+
    (r.release===null?"未记录松开指令":"松开时距篮心 "+r.release_cm.toFixed(2)+" 厘米");
  const events=el(id+"-events");events.replaceChildren();
  for(const [label,frame] of r.markers){
   const b=document.createElement("button");b.textContent=label+" · "+frame;
   b.onclick=()=>seekFrame(frame);events.append(b)
  }
 }
}
for(const [a] of pairs){
 const b=document.createElement("button");b.textContent=a.index;b.dataset.index=a.index;el("choices").append(b)
}
for(const b of document.querySelectorAll("[data-index]"))b.onclick=()=>{
 choose(+b.dataset.index);
 if(b.closest("table"))el("replay").scrollIntoView({block:"start"})
};
for(const v of movies)v.onerror=()=>{pause();el("warning").textContent="无法读取录像，请使用支持 H.264 的浏览器。"};
document.addEventListener("visibilitychange",()=>{if(document.hidden)pause()});
choose(pairs[0][0].index);
</script></html>"""


def render(baseline, root):
    if baseline.resolve() == root.resolve():
        raise ValueError("前轮和本轮应分别来自两个实验目录")
    a, b = load_run(baseline), load_run(root)
    pairs = paired(a, b)
    head = HEAD.replace("奶油奶酪盒入篮 · SmolVLA 仿真报告", "SmolVLA · 纠偏示范前后对照")
    head = head.replace("</style>", STYLE + "</style>")
    data = json.dumps(dict(pairs=pairs, hz=a["config"]["control_hz"]), ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    return (head + overview(pairs, a["config"], b["sources"], (a["stability"], b["stability"])) + PLAYER + pair_table(pairs)
            + teacher_section(root) + validation_table(a, b)
            + '</main><script type="application/json" id="records">' + data + SCRIPT)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", required=True, type=Path, help="前轮实验目录")
    cli.add_argument("--root", required=True, type=Path, help="增加纠偏示范后的实验目录")
    args = cli.parse_args()
    out = args.root / "compare.html"
    out.write_text(render(args.baseline, args.root), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
