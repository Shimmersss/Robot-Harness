"""对照第二、三轮学生独立复测，回放生成训练样本的仿真接管过程。"""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

if __package__:
    from . import compare, report
else:
    import compare
    import report


REASONS = {
    "off_center": ("抓点偏离", "预抓或合爪位置偏离目标。", "重新对准抓点。"),
    "empty_grasp": ("抬空或脱手", "抬臂时可能没夹住，或盒子已滑脱。", "先撤离，再重新抓取。"),
    "low_lift": ("高度不足", "学生准备搬运时，末端高度偏低。", "先抬高盒子，再向篮子移动。"),
    "early_release": ("过早松手", "估计盒子还在篮外，学生已准备松开夹爪。", "保持夹持，重新对准篮子。"),
    "stalled": ("进度停滞", "学生长时间未完成任务。", "根据当前状态重新规划动作。"),
    "none": ("未接管", "本回合没有触发接管。", "学生独立执行本回合。"),
}


def indexed(rows):
    """训练摆位按 source_index 区分，不能用拼接数组的行号。"""
    result = {}
    for row in rows:
        i = row["source_index"]
        if type(i) is not int or not 0 <= i < 32 or i in result:
            raise ValueError("接管记录须来自不重复的训练初态 0–31")
        result[i] = row
    return result


def observation(folder, trial):
    """如果附带轨迹，只描述触发接管前的读数，不把待执行的动作视为已经执行。"""
    trace = report.read(folder / "trace.json")
    if not trace or trial["teacher_start"] is None:
        return ""
    check = trace["checks"][-1]
    reason = trial["reason"]
    if check["step"] != trial["teacher_start"] or check["reason"] != reason:
        raise ValueError("接管时刻或风险信号与轨迹不符")
    state, block = check["state"], check["vision"]["block_xyz"]
    if reason == "off_center":
        dx, dy = (1000 * abs(state[j] - block[j]) for j in (0, 1))
        return f"末端与视觉估计的盒子中心沿两个水平轴分别相差 {dx:.1f} 和 {dy:.1f} 毫米。"
    if reason == "early_release":
        distance = math.dist((block or state)[:2], trace["initial"]["box_xyz"][:2])
        point = "视觉估计的盒子中心" if block else "以夹爪末端代替盒子中心，末端"
        return f"{point}距篮心的水平距离约为 {100 * distance:.1f} 厘米。"
    if reason in ("empty_grasp", "low_lift"):
        return f"末端高度读数为 {100*state[2]:.1f} 厘米，夹指间距为 {1000*abs(state[6]-state[7]):.1f} 毫米。"
    return ""


def takeovers(root, stats, hz):
    data = report.read(root / "dagger/summary.json")
    branches = indexed(report.read(root / "branch/summary.json").get("trials", []))
    if data.get("task", compare.TASK) != compare.TASK or data.get("hz", hz) != hz:
        raise ValueError("接管记录与学生复测的任务或控制频率不同")
    trials = indexed(data["trials"])
    samples = indexed(data["episodes"])
    used = indexed(stats["dagger"])
    successes = {i for i, t in trials.items() if t["teacher_start"] is not None and t["success"]}
    if not samples or samples.keys() != used.keys() or samples.keys() != successes:
        raise ValueError("接管清单与实际训练使用的来源不符")
    clips = []
    for i, trial in sorted(trials.items()):
        start, total = trial["teacher_start"], trial["steps"]
        reason = trial["reason"]
        if (reason not in REASONS or (reason == "none") != (start is None)
                or type(total) is not int or total < 1 or type(trial["success"]) is not bool
                or start is not None and (type(start) is not int or not 0 < start <= total)):
            raise ValueError(f"初态 {i} 的接管时间、原因或结果不符")
        valid = 0
        if i in samples:
            item, trained = samples[i], used[i]
            valid = item["valid_actions"]
            if (not item["success"] or item["teacher_start"] != start or item["split"] != "train"
                    or type(valid) is not int or valid <= 0 or valid != min(188, total - start)
                    or any(item[key] != trained[key] for key in ("index", "sha256", "valid_actions", "teacher_start"))):
                raise ValueError(f"初态 {i} 的训练样本与成功恢复的老师动作不符")
        folder = root / "dagger" / f"source_{i:03d}"
        branch = None
        if i in branches:
            replay = branches[i]
            if replay["teacher_start"] != start or reason != "early_release":
                raise ValueError("提前松手重放和老师接管时刻不一致")
            branch = dict(video=report.video_src(root, root / "branch" / f"source_{i:03d}.mp4", link=False),
                          steps=len(replay["steps"]), hit=replay["hit"],
                          height=round(100 * replay["end_height_m"], 1),
                          start_height=round(100 * replay["height_at_switch_m"], 1),
                          residual=round(1000 * replay["tcp_diff_m"], 3))
        clips.append(dict(index=i, start=start, steps=total, reason=REASONS[reason], success=trial["success"],
                          valid=valid, signal=observation(folder, trial), branch=branch,
                          video=report.video_src(root, folder / "rollout.mp4", link=False)))
    return clips


def check_starts(a, b, root):
    """严配对仅用读数对齐的复查记录。主表与计分保留原始整批评测。"""
    folder = root / "matched"
    extra = report.read(folder / "summary.json")
    if not extra:
        return compare.paired(a, b)
    changed = [i for i in compare.INDICES if a["records"][i][1] != b["records"][i][1]]
    if (extra["task"] != compare.TASK or extra["indices"] != changed
            or [r["index"] for r in extra["episodes"]] != changed
            or any(extra[k] != b["config"][k] for k in ("control_hz", "settle_steps", "horizon", "max_steps"))):
        raise ValueError("复查清单应完整覆盖且只覆盖动作前读数不同的初态")
    checked = b["records"].copy()
    for row in extra["episodes"]:
        i = row["index"]
        checked[i] = compare.trial(root, folder, row, b["config"])
        _, start, poses = a["records"][i]
        original, raw, raw_poses = b["records"][i]
        if (checked[i][1] != start
                or any(math.dist(x, y) > 1e-6 for x, y in zip(poses, raw_poses, strict=True))):
            raise ValueError(f"初态 {i} 复查读数或原始场景位置不符")
        original["recheck"] = dict(finger_mm=max(abs(x-y) for x, y in zip(start[6:], raw[6:], strict=True))*1000,
                                   success=row["success"])
    compare.paired(a, dict(b, records=checked))
    return [[a["records"][i][0], b["records"][i][0]] for i in compare.INDICES]


def inputs(baseline, root):
    if baseline.resolve() == root.resolve():
        raise ValueError("第二轮和第三轮不能指向同一目录")
    old, new = (report.read(p / "v1/stats.json") for p in (baseline, root))
    if old.get("dagger") or not new.get("dagger"):
        raise ValueError("请依次指定第二轮和包含接管样本的第三轮")
    if not old.get("extra") or old["extra"] != new.get("extra"):
        raise ValueError("两轮未使用同一批纠偏示范")
    for p in (baseline, root):
        settings = report.read(p / "v1/settings.json")
        if settings.get("base") != "lerobot/smolvla_base" or settings.get("steps") != 1200:
            raise ValueError("需核实两轮均使用 SmolVLA 原始基座且各训练 1,200 步")
    a, b = compare.load_run(baseline), compare.load_run(root)
    # paired 比较新增数据，已核对两轮共有的 extra。第二轮没有第三轮新增的接管来源。
    pairs = check_starts(dict(a, sources=old.get("dagger", [])), dict(b, sources=new["dagger"]), root)
    clips = takeovers(root, new, b["config"]["control_hz"])
    return a, b, pairs, clips


def overview(a, b, pairs, clips):
    n = len(pairs)
    wins = [sum(pair[k]["success"] for pair in pairs) for k in (0, 1)]
    changed = Counter((x["success"], y["success"]) for x, y in pairs)
    delta = wins[1] - wins[0]
    lifts = [sum(pair[k]["lifted"] for pair in pairs) for k in (0, 1)]
    config = b["config"]
    checked = [row for _, row in pairs if "recheck" in row]
    note = ""
    if checked:
        ids = "、".join(str(row["index"]) for row in checked)
        worst = max(row["recheck"]["finger_mm"] for row in checked)
        different = [str(row["index"]) + (" 改为入篮" if row["recheck"]["success"] else " 改为未入篮")
                     for row in checked if row["success"] != row["recheck"]["success"]]
        summary = "、".join(different) if different else "各回合的成败均未改变"
        aligned = sum(row.get("recheck", row)["success"] for _, row in pairs)
        note = (f'<p class="muted">原批次中，初态 {ids} 在稳定动作后的手臂读数有差异，'
                f'单个夹指最大相差 {worst:.3f} 毫米。重放第二轮的前序动作后，在这 {len(checked)} 个起点'
                f'以完全相同的 8 维手臂读数复测第三轮，{summary}。主表保留原批次记录。</p>'
                f'<p><strong>按对齐后读数统计，第三轮入篮 {aligned}/{n}（{aligned/n:.1%}），'
                f'比第二轮变化 {100*(aligned-wins[0])/n:+.1f} 个百分点。</strong>'
                '将全部有读数差异的回合换为复测结果，其余回合各计一次。</p>')
    stable = ""
    if a["stability"] is not None and b["stability"] is not None:
        stable = (f'另行重放成功轨迹并保持末步夹爪指令 1 秒，第二轮有 {a["stability"]} 条、'
                  f'第三轮有 {b["stability"]} 条在最后半秒持续满足入篮条件。这段补充动作不计分。')
    return f"""<header><div class="tag">奶油奶酪盒入篮　·　学生独立复测　·　全程仿真</div>
        <h1>学过接管示范后，学生自己能完成吗？</h1>
        <div class="facts"><b>第二轮　{wins[0]}/{n}（{wins[0]/n:.1%}）</b>
        <b>第三轮　{wins[1]}/{n}（{wins[1]/n:.1%}）</b>
        <b>净变化　{delta:+d} 个回合（{100*delta/n:+.1f} 个百分点）</b></div></header>
        <section><h2>两轮都由学生独立操作</h2><div class="row">
        <span class="distance hit">仅第三轮入篮　{changed[False,True]}</span>
        <span class="distance miss">仅第二轮入篮　{changed[True,False]}</span>
        <span class="distance">两轮都入篮　{changed[True,True]}</span>
        <span class="distance">两轮均未入篮　{changed[False,False]}</span></div>
        <p>首次达到仿真器的入篮条件即结束。抬高超过 10 厘米的回合从 {lifts[0]} 个变为 {lifts[1]} 个，
        抬升只作诊断。{stable}</p>
        <p>三轮策略都从同一 SmolVLA 基座重新训练 1,200 步。第一轮使用原始示范，第二轮加入
        {len(a["sources"])} 条受扰纠偏示范，第三轮保留这些数据，另加入 {sum(bool(c["valid"]) for c in clips)} 条
        老师从学生实际到达的仿真状态接管并成功恢复的示范。</p>
        <p>初态 36–49 已经用过。这 14 对结果属于重复测试，不能当作新盲测。
        示范数量和训练数据分布也发生了变化，无法把分数变化单独归因于接管。</p>
        <p class="muted">两轮各以 {config["control_hz"]} 赫兹运行，每次平均 {config["samples"]} 组预测，
        最多执行 {config["horizon"]} 步后再观察。每回合最多 {config["max_steps"]} 步。</p>{note}</section>"""


def teacher_section(clips):
    active = [c for c in clips if c["start"] is not None]
    other = [c for c in clips if c["start"] is None]
    counts = Counter(c["reason"][0] for c in active)
    labels = "".join(f'<span class="distance">{reason}　{n}</span>' for reason, n in counts.items())
    branches = [c for c in clips if c["branch"]]
    extra = ""
    if branches:
        hits = sum(c["branch"]["hit"] for c in branches)
        extra = (f'<p>对 {len(branches)} 次疑似过早松手重放了当时被替换的剩余动作，其中 {hits} 次仍达到入篮条件。'
                 '在下方选中“过早松手”回合，可同时查看接管录像和原预测的短回放。'
                 '点“学生最后一步”可让两段录像定位到同一分支点。</p>')
    return f"""<section class="teacher"><div class="kicker">训练初态 0–31　·　采集接管样本</div>
        <h2>老师在哪一步接手？</h2>
        <p>先让第二轮学生控制夹爪。在 {len(clips)} 个采集回合中，ASPIRE 老师接管了 {len(active)} 次，
        <strong>接管后成功 {sum(c["success"] for c in active)}/{len(active)}</strong>。
        另有 {len(other)} 次未经接管，其中学生自主成功 {sum(c["success"] for c in other)} 次，
        单独记录。这些结果均不计入上方的学生复测。</p>
        <div class="row reasons">{labels}</div>
        <p>接管依据是风险信号，无法据此断定学生继续执行一定会失败。
        接管后要求最后 10 步连续满足入篮条件才算成功。只从成功回合取训练标签，从接管首步开始，
        每条最多保留 188 个老师动作，共 {sum(c["valid"] for c in clips):,} 个有效动作。
        录像保留学生和老师的全过程。</p>{extra}
        <div class="row pick"><label for="case">查看采集回合</label><select id="case"></select></div>
        <div class="grid"><div>
        <video id="demo" muted controls playsinline preload="metadata" aria-label="训练回合录像"></video>
        <div id="timeline" aria-hidden="true"><i id="point"></i></div>
        <div class="row legend"><span>学生</span><span>老师</span><output id="stage"></output></div>
        <div id="marks" class="row jump"></div><p id="unavailable" role="alert"></p></div>
        <div><h3 id="result" aria-live="polite"></h3>
        <p id="handoff"></p><p id="risk"></p><p id="rescue"></p><p id="retained" class="muted"></p>
        <div id="alt" hidden><h3>让学生执行被替换的那段动作会怎样？</h3>
        <video id="branch" controls muted playsinline preload="metadata"></video>
        <p id="branch-result"></p><p class="muted">用相同初态重放学生已执行的动作，接着执行被替换的剩余动作块。
        只观察这一小段，未请求下一次预测，不能当作一次完整的自主评测。</p></div></div></div>
        </section>"""


STYLE = """
.teacher{background:#fffaf0;border-color:#ead9b9}
.legend[hidden]{display:none}
.kicker{color:#8a501c;font-weight:650;margin:0 0 5px;font-size:13px}
.pick{margin:18px 0 12px}.reasons{gap:6px;margin:8px 0}.reasons span{background:#f6e9d0;color:#744214}
select{max-width:100%;padding:8px;border:1px solid #d8c59f;border-radius:9px;color:#4c351f;background:white;font:inherit}
#timeline{height:8px;position:relative;background:linear-gradient(90deg,#0c7162 var(--cut),#c17223 var(--cut));margin-top:12px}
#point{position:absolute;background:#1c302f;width:2px;top:-4px;height:16px;left:0}
.legend{margin-top:8px}.legend span:before{content:"";display:inline-block;width:12px;height:6px;margin-right:4px;background:#0c7162}
.legend span+span:before{background:#c17223}#stage{font-size:13px}#result{margin:0}
#unavailable{color:#81420f}#marks button{font-size:13px}
"""


DEMO_SCRIPT = """<script>
(()=>{
 const get=id=>document.getElementById(id);
 const {clips,hz}=JSON.parse(get("takeovers").textContent);
 const menu=get("case"),video=get("demo");
 let row;
 function stage(frame){
  const actor=frame===0?"初始画面":row.start===null||frame<=row.start?"学生":"老师";
  get("stage").textContent=actor+" · 第 "+frame+" / "+row.steps+" 步";
  get("point").style.left=(100*frame/row.steps)+"%"
 }
 function jump(text,frame){
  const b=document.createElement("button");b.textContent=text;
  b.onclick=()=>{video.pause();video.currentTime=(frame+.15)/hz;stage(frame);
    if(row.branch){get("branch").pause();get("branch").currentTime=(Math.min(frame,row.start+row.branch.steps)+.15)/hz}
  };
  get("marks").append(b)
 }
 function show(){
  video.pause();row=clips[menu.selectedIndex];
  const branch=get("branch");
  branch.pause();branch.removeAttribute("src");get("alt").hidden=!row.branch;
  if(row.branch){
   const q=row.branch;branch.src=q.video;
   get("branch-result").textContent="分支起点末端位置相差 "+q.residual+" 毫米。继续执行 "+q.steps+
    " 步，盒子相对桌面初始高度从 "+q.start_height+" 厘米变为 "+q.height+
    " 厘米，期间"+(q.hit?"达到":"未达到")+"入篮条件。";
  }
  const n=row.start,active=n!==null;
  get("result").textContent="训练初态 "+row.index+" · "+(active?"接管后":"自主")+(row.success?"成功":"未成功");
  get("handoff").textContent=active?"学生已执行 "+n+" 步，老师从第 "+(n+1)+" 步开始操作。":"全程由学生执行，共 "+row.steps+" 步。";
  get("risk").textContent=(active?"接管信号　":"")+row.reason[1]+row.signal;
  get("rescue").textContent=(active?"老师应对　":"")+row.reason[2];
  if(n===row.steps){
   get("handoff").textContent="学生已执行 "+n+" 步，触发接管后没有记录到老师动作。";
   get("rescue").textContent=""
  }
  get("retained").textContent=row.valid?"训练保留 "+row.valid+" 个有效老师动作。":"这一回合没有加入接管训练集。";
  get("timeline").style.setProperty("--cut",(active?100*n/row.steps:100)+"%");
  get("marks").replaceChildren();stage(0);
  video.hidden=!row.video;get("timeline").hidden=!row.video;
  get("stage").parentElement.hidden=!row.video;
  get("unavailable").textContent=row.video?"":"本回合未附录像。";
  if(!row.video){video.removeAttribute("src");return}
  video.src=row.video;
  if(active){
   jump("接管前一秒",Math.max(0,n-hz));jump("学生最后一步",n);
   if(n<row.steps)jump("老师第一步",n+1)
  }
  jump("最后画面",row.steps)
 }
 clips.forEach(c=>{
  const option=document.createElement("option");
  option.textContent="初态 "+c.index+"　"+c.reason[0]+" · "+(c.success?"成功":"未成功")+(c.video?"":"（无录像）");
  menu.append(option)
 });
 menu.selectedIndex=Math.max(0,clips.findIndex(c=>c.video&&c.branch&&!c.branch.hit&&c.success&&c.branch.height<1));
 menu.onchange=show;
 video.ontimeupdate=()=>stage(Math.min(row.steps,Math.floor(video.currentTime*hz)));
 video.onerror=()=>{if(row.video)get("unavailable").textContent="无法播放录像，请检查浏览器的视频支持。"};
 video.onplay=()=>pause();
 get("branch").onplay=()=>pause();
 for(const id of ["a","b"])get(id).onplay=()=>{video.pause();get("branch").pause()};
 show()
})();
</script>"""


def rounds(text):
    return text.replace("前轮", "第二轮").replace("本轮", "第三轮")


def payload(**data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")


def lift_review(baseline, root, pairs):
    """按同一时刻对照物体高度和新动作块的首个夹爪指令。"""
    rows = []
    for a, b in pairs:
        i = a["index"]
        record = []
        for folder in (baseline, root):
            steps = report.read(folder / "eval-test32" / f"ep_{i:03d}" / "trace.json")["steps"]
            if len(steps) >= 97:
                record.append((100 * steps[95]["object"][2], steps[96]["action"][6] < 0))
        if len(record) == 2:
            rows.append((i, *record))
    if not rows:
        return ""
    lines = []
    for label, k in (("第二轮", 1), ("第三轮", 2)):
        heights = [r[k][0] for r in rows]
        released = sum(r[k][1] for r in rows)
        lines.append(f"<tr><th>{label}</th><td>{median(heights):.1f} cm</td>"
                     f"<td>{released}/{len(rows)}</td></tr>")
    points = []
    for i, old, new in rows:
        if old[1] != new[1]:
            points.append(f"#{i}　{old[0]:.1f} → {new[0]:.1f} cm")
    changes = "、".join(points) or "无"
    return f"""<section><h2>第 96 步，盒子抬到多高了？</h2>
        <p>每次执行 32 步。第 96 步刚执行完第三组动作，下一步会根据新画面重新预测。
        这里用盒子中心的世界坐标高度比较同一时刻的表现。</p>
        <table><thead><tr><th>轮次</th><th>第 96 步高度中位数</th><th>第 97 步要求松爪</th></tr></thead>
        <tbody>{''.join(lines)}</tbody></table>
        <p>第 97 步松爪判断不同的初态及其前一步高度（第二轮 → 第三轮）</p>
        <p>{changes}</p>
        <p class="muted">这是看过轨迹后做的诊断。动作快慢、抓取位置和夹持状态都能影响读数，不能据此确定退步或进步的原因。</p>
        </section>"""


def render(baseline, root):
    a, b, pairs, clips = inputs(baseline, root)
    hz = b["config"]["control_hz"]
    head = report.HEAD.replace("奶油奶酪盒入篮 · SmolVLA 仿真报告", "奶油奶酪盒入篮 · 接管示范与学生复测")
    head = head.replace("</style>", compare.STYLE + STYLE + "</style>")
    controls = rounds(compare.PLAYER + compare.pair_table(pairs) + compare.validation_table(a, b))
    return (head + overview(a, b, pairs, clips) + rechecks(pairs, root) + teacher_section(clips) + controls
            + lift_review(baseline, root, pairs) + "</main>"
            + '<script type="application/json" id="takeovers">' + payload(clips=clips, hz=hz) + "</script>"
            + '<script type="application/json" id="records">' + payload(pairs=pairs, hz=hz)
            + rounds(compare.SCRIPT).removesuffix("</html>") + DEMO_SCRIPT + "</html>")


def rechecks(pairs, root):
    cards = []
    for _, row in pairs:
        if "recheck" not in row:
            continue
        check = row["recheck"]
        path = root / "matched" / f'ep_{row["index"]:03d}' / "rollout.mp4"
        cards.append(f"""<div><h3>初态 {row["index"]}　{compare.verdict(row)} → {compare.verdict(check)}</h3>
            <p>原批次单指位置与第二轮相差最多 {check["finger_mm"]:.4f} 毫米。</p>
            <video muted controls playsinline preload="none" aria-label="对齐后初态 {row["index"]} 录像"
                   src="{report.video_src(root, path, link=False)}"></video></div>""")
    if not cards:
        return ""
    return f"""<section><details id="aligned"><summary>查看对齐后独立复测的 {len(cards)} 条录像</summary>
        <p>下列箭头从第三轮原始结果指向第三轮复测结果。只改变待测回合之前的仿真历史。
        8 维读数包括末端位置、旋转向量和两个夹指位置。它们相同并不保证所有仿真器内部状态都相同。</p>
        <div class="grid">{''.join(cards)}</div></details></section>"""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", required=True, type=Path, help="第二轮实验目录")
    cli.add_argument("--root", required=True, type=Path, help="第三轮实验目录")
    args = cli.parse_args()
    out = args.root / "dagger.html"
    out.write_text(render(args.baseline, args.root), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
