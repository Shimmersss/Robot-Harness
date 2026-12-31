"""从本地示范清单、训练指标和 LIBERO 闭环录像生成离线学习报告。"""

import argparse
import base64
from html import escape
import json
import math
from pathlib import Path
import re
from urllib.parse import quote


def read(file):
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}


def video_src(root, path, link):
    if not path.is_file() or not path.stat().st_size:
        return ""
    if link:
        return quote(path.relative_to(root).as_posix())
    return "data:video/mp4;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def episode(root, folder, row, link):
    """第 0 帧为初始观测，执行第 i 个动作后的画面位于帧 i+1。"""
    index = int(row["index"])
    path = folder / f"ep_{index:03d}"
    trace = read(path / "trace.json")
    steps = trace.get("steps", [])
    if steps and (len(steps) != row["steps"] or steps[-1]["success"] != row["success"]):
        raise ValueError(f"{path.name} 的逐步记录与回合摘要不符")
    markers, closed, release_cm = [], [], None
    if steps:
        for i, step in enumerate(steps):
            if step["action"][6] > 0:
                if closed and closed[-1][1] == i:
                    closed[-1][1] += 1
                else:
                    closed.append([i, i + 1])
        if closed:
            start, end = max(closed, key=lambda span: span[1] - span[0])
            markers.append(("最长合拢指令开始", start + 1))
            release = next((i for i in range(end, len(steps)) if steps[i]["action"][6] < 0), None)
            if release is not None:
                markers.append(("随后松开指令", release + 1))
                s = steps[release]
                release_cm = round(100 * math.dist(s["object"][:2], s["basket"][:2]), 2)
        peak = max(range(len(steps)), key=lambda i: steps[i]["object"][2])
        markers.append(("物体最高点", peak + 1))
        success = next((i for i, s in enumerate(steps) if s["success"]), None)
        markers.append(("首次判定成功", success + 1) if success is not None else ("回合末帧", len(steps)))
    return dict(index=index, success=row["success"], steps=row["steps"], requests=row["requests"],
                closed=closed if steps else None, elapsed=row.get("elapsed_s"), lifted=row["max_lift_m"] > .1,
                release_cm=release_cm,
                lift=round(row["max_lift_m"] * 100, 2), error=round(row["final_xy_error_m"] * 100, 2),
                markers=sorted(markers, key=lambda m: m[1]), video=video_src(root, path / "rollout.mp4", link))


def evaluations(root, link):
    def order(path):
        return [int(s) if s.isdecimal() else s for s in re.split(r"(\d+)", path.parent.name)]

    batches = []
    for path in sorted(root.glob("eval-*/summary.json"), key=order):
        group = read(path)
        method = read(path.with_name("method.json"))
        rows = [episode(root, path.parent, row, link) for row in group["episodes"]]
        count = len(rows)
        wins = sum(r["success"] for r in rows)
        if (group["completed"], group["successes"]) != (count, wins):
            raise ValueError(f"{path.parent.name} 的完成数或成功数与回合清单不符")
        info = []
        if method.get("checkpoint") is not None:
            info.append(f'第 {method["checkpoint"]} 步')
        if method.get("samples"):
            info.append(f'每次预测对 {method["samples"]} 组动作取平均' if method["samples"] > 1 else "单次采样")
        if "zero_noise" in method:
            info.append("全零初始噪声" if method["zero_noise"] else "随机初始噪声")
        info.append(f'每次最多执行 {group["horizon"]} 步（{group["horizon"]/group["control_hz"]:g} 秒）')
        info.append(f'每回合上限 {group["max_steps"]} 步')
        if group.get("aborted"):
            info.append(f'初态 {group["aborted"]["index"]} 中断，未计入')
        batches.append(dict(name=path.parent.name, subset=method.get("subset") or "未标记分组",
                            description=" · ".join(info), hz=group["control_hz"],
                            episodes=rows, wins=wins, planned=len(group["indices"])))
    return batches


def loss_chart(rows):
    """按实际优化步数绘制线性坐标，不对相邻损失作额外平滑。"""
    if not rows:
        return "<p>还没有训练损失记录。</p>"
    peak = max(max(row["loss"] for row in rows), 1e-7) * 1.08
    width, height = 485, 153
    last = max(rows[-1]["step"], 1)
    svg = ['<svg viewBox="0 0 560 212" role="img" aria-label="训练损失随优化步数的变化">']
    for i in range(5):
        y = 12 + height * i / 4
        x = 52 + width * i / 4
        svg.append(f'<path d="M52 {y}h485" stroke="#d8dfdd"/>'
                   f'<text x="42" y="{y+4}" text-anchor="end">{peak*(4-i)/4:.2f}</text>'
                   f'<text x="{x}" y="190" text-anchor="middle">{round(last*i/4)}</text>')
    pts = [(52 + width * r["step"] / last, 12 + height * (1-r["loss"]/peak)) for r in rows]
    points = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
    svg.append(f'<polygon points="{pts[0][0]},165 {points} {pts[-1][0]},165" fill="#e5f6ed"/>'
               f'<polyline points="{points}" stroke="#06765e" fill="none" stroke-width="2.5"/>')
    for (x, y), row in zip(pts, rows):
        svg.append(f'<circle cx="{x}" cy="{y}" r="3" fill="#06765e">'
                   f'<title>第 {row["step"]} 步附近，{row["mean_over"]} 步均值 {row["loss"]:.5f}</title></circle>')
    return "".join(svg) + "</svg>"


def training(metrics, settings):
    rows = [r for r in metrics if "loss" in r]
    if not rows:
        return "<p>还没有训练损失记录。</p>"
    last = rows[-1]
    details = [f'记录至第 {last["step"]:,} 步']
    if "elapsed_s" in metrics[-1]:
        details.append(f'日志累计 {metrics[-1]["elapsed_s"]:.0f} 秒')
    if all("peak_mib" in r for r in metrics):
        details.append(f'显存预留峰值 {max(r["peak_mib"] for r in metrics):,} MiB')
    if settings.get("batch"):
        details.append(f'每批 {settings["batch"]} 个样本')
    return f"""<strong class="value">{last['loss']:.4f}</strong>
        <span>最近 {last['mean_over']} 步平均损失</span>
        {loss_chart(rows)}
        <p class="muted">{" · ".join(details)}</p>
        <p>横轴是参数更新步数，纵轴是训练损失。模型学习怎样把含噪的动作序列还原成示范动作。损失越低，说明模型在训练样本上的预测越准。是否真的夹得起来，要看闭环回放。</p>"""


def validation(metrics):
    rows = [(r["step"], r["validation"]) for r in metrics if "validation" in r]
    if not rows:
        return "<p>还没有留出验证记录。</p>"
    start, last = rows[0][1], rows[-1][1]
    diff = ""
    if len(rows) > 1 and start["xyz_mae"] > 0 and rows[0][0] == 0:
        change = last["xyz_mae"] / start["xyz_mae"] - 1
        diff = f'较微调前{"下降" if change < 0 else "上升"} {abs(change):.1%}'
    body = []
    for step, result in rows:
        body.append(f"""<tr><th scope="row">{f'{step:,}' if step else "基座"}</th>
            <td>{result["xyz_mae"]:.4f}</td><td>{result["angle_mae"]:.4f}</td>
            <td>{result["grip_sign"]:.1%}</td></tr>""")
    return f"""<strong class="value">{last['xyz_mae']:.4f}</strong><span>末次平移误差 {diff}</span>
        <table><thead><tr><th>训练步</th><th>平移误差</th><th>旋转误差</th><th>开合一致</th></tr></thead>
        <tbody>{''.join(body)}</tbody></table>
        <p>把留出示范的画面和状态给模型，比较它预测的动作与脚本动作。每次都从记录的状态开始，误差不会带到下一段。</p>
        <p class="muted">末次验证用了 {last['windows']} 个可重叠窗口。前两列误差是控制指令的平均绝对差，不能换算成实际位移或角度。始终预测零平移时，误差为 {last['zero_xyz_mae']:.4f}。最后一列比较夹爪指令的正负号。</p>"""


def takeaway(batches, verification):
    tests = [b for b in batches if b["subset"] == "独立测试" and b["episodes"]]
    if len(tests) != 1:
        return ""
    batch = tests[0]
    rows = batch["episodes"]
    wins, total = batch["wins"], len(rows)
    lifted = sum(r["lifted"] for r in rows)
    misses = sum(r["lifted"] and not r["success"] for r in rows)
    text = (f'<p><strong>独立测试入篮 {wins}/{total}（{wins/total:.1%}）</strong>　'
            f'盒子在 {lifted} 个回合里抬高超过 10 厘米，其中 {misses} 次未能入篮。'
            '抬升高度用于定位问题，任务得分只看 LIBERO 判定。</p>')
    high = [r for r in rows if r["lifted"]]
    if 0 < misses < lifted and all(r["release_cm"] is not None for r in high):
        text += '<p><strong>松开时，盒子离篮子中心还有多远？</strong></p>'
        for hit in (True, False):
            group = sorted((r for r in high if r["success"] == hit), key=lambda r: r["release_cm"])
            text += '<div class="row"><b>' + ('入篮' if hit else '未入篮') + '</b>'
            for r in group:
                text += (f'<span class="distance {"hit" if hit else "miss"}">'
                         f'#{r["index"]}　{r["release_cm"]:.1f} cm</span>')
            text += '</div>'
        text += ('<p class="muted">只比较抬高超过 10 厘米的回合。取最长连续合拢指令后第一次要求松开的那一步，'
                 '从仿真记录读取盒子和篮子中心的水平距离。这里只能看到相关性，不能从这几次试验确定通用的松手距离。</p>')
    checked = [e for e in verification.get("episodes", []) if e["source"] == batch["name"]]
    if checked:
        if sorted(e["index"] for e in checked) != sorted(r["index"] for r in rows if r["success"]):
            raise ValueError("稳定性复验记录与成功回合不符")
        replayed = sum(e["replay_success"] for e in checked)
        stable = sum(e["extra"]["stable_last_10"] for e in checked if e["extra"])
        text += (f'<p class="muted">成功轨迹中有 {replayed}/{wins} 条重放时再次入篮。'
                 '随后另加 1 秒，位姿增量设为零并保持末步夹爪指令。'
                 f'有 {stable} 条在最后 0.5 秒持续满足入篮条件。这段额外动作由复验脚本执行，单独记录。</p>')
    return '<section><h2>先看结果</h2>' + text + '</section>'


def render(root, link=False):
    manifest = read(root / "data/summary.json") or read(root / "packed/summary.json")
    train_path = root / "v1"
    settings = read(train_path / "settings.json")
    stats = read(train_path / "stats.json")
    metrics_path = train_path / "metrics.jsonl"
    metrics = [json.loads(line) for line in metrics_path.read_text().splitlines()
               if line.strip()] if metrics_path.is_file() else []
    batches = evaluations(root, link)
    if not (manifest or metrics or batches):
        raise ValueError("指定目录没有示范清单、训练日志或闭环记录")
    recipe = ""
    if manifest:
        n = sum(e["split"] == "train" for e in manifest["episodes"])
        v = sum(e["split"] == "val" for e in manifest["episodes"])
        recipe = (f'<div class="facts"><b>{n} 条训练示范</b><b>{v} 条留出示范</b>'
                  f'<b>每条 {manifest["frames"]} 步</b><b>{manifest["hz"]} Hz</b></div>')
    chunk = f'随后预测 {stats["chunk_size"]} 步动作' if "chunk_size" in stats else "随后预测一段动作"
    if "chunk_size" in stats and stats.get("hz"):
        chunk += f'，覆盖未来 {stats["chunk_size"]/stats["hz"]:g} 秒'
    title = escape(manifest.get("task", stats.get("task", "")))
    intro = f"""<header><div class="tag">LIBERO &nbsp; / &nbsp; SmolVLA &nbsp; · &nbsp; 单任务仿真</div>
        <h1>夹爪能把奶油奶酪盒放进篮子吗？</h1>
        <div class="prompt" lang="en">{title}</div>{recipe}</header>
        {takeaway(batches, read(root / 'verify.json'))}
        <section><h2>01　示范怎样变成训练样本</h2>
        <p>Mac mini 用仿真器中的物体坐标控制 Panda 机械臂做示范。模型训练时只看动作前的场景图、腕部图、8 维机械臂状态和上面的指令，{chunk}。状态记录末端的位置、朝向和两根夹指的位置。每一步有 7 个控制量，分别调节平移、旋转和夹爪开合。</p>
        <p>训练机冻结视觉和语言部分，微调状态映射和动作预测部分。按初始摆位划分训练集和验证集，归一化只使用训练集统计量。单条固定指令无法检验模型能否听懂不同指令。</p></section>
        <div class="grid"><section><h2>02　训练时，损失怎样变化？</h2>{training(metrics, settings)}</section>
        <section><h2>03　开环时，动作预测准吗？</h2>{validation(metrics)}</section></div>"""
    data = json.dumps(batches, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    return HEAD + intro + PLAYER + data + SCRIPT


HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>奶油奶酪盒入篮 · SmolVLA 仿真报告</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5ef;color:#163b35;
font:15px/1.72 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1120px,96%);margin:30px auto 56px}header,section{border-radius:20px;padding:clamp(16px,3vw,32px)}
header{background:#143e37;color:white;padding-block:38px}
.tag{letter-spacing:1.5px;color:#a5f7ca;font-size:13px;font-weight:600}
h1{font-size:clamp(25px,4vw,40px);line-height:1.35;letter-spacing:-.04em;margin:14px 0 4px}
.prompt{font-family:ui-monospace,monospace;color:#cbe5dd;font-size:14px}
.facts,.row{display:flex;gap:8px 16px;align-items:center;flex-wrap:wrap}
.distance{font-size:14px;padding:3px 9px;border-radius:6px;margin:3px 0}
.hit{background:#e3f6ec;color:#075941}.miss{background:#fff0e2;color:#873919}
.facts{margin-top:24px;font-size:14px}header b{border-left:2px solid #71dcb4;padding-left:10px}
section{background:white;border:1px solid #dfe7e1;margin-top:16px;min-width:0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:0 16px}
h2{font-size:21px;line-height:1.45;margin:0 0 14px;letter-spacing:-.02em}
p{margin:8px 0 0}.muted,section span,footer{font-size:13px;color:#536a64}
.value{font-size:30px;font-weight:650;color:#037456;margin-right:10px;white-space:nowrap}
svg{display:block;width:100%;font-size:13px;fill:#536a64;margin-top:10px}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:14px}
td,th{text-align:right;padding:7px 4px;border-bottom:1px solid #e7ece8}
th:first-child{text-align:left}thead{color:#536a64}tbody tr:last-child{background:#eaf7ef;font-weight:650}
button{font:inherit;font-size:14px;background:white;color:#19403a;border:1px solid #c9d8d2;
border-radius:9px;max-width:100%;padding:6px 10px;cursor:pointer;overflow-wrap:anywhere}
button:hover,button[aria-pressed=true]{background:#19493c;color:white}
button:focus-visible{outline:3px solid #d8913a}
#methods{margin:18px 0 0}#methods .row{gap:6px;margin:10px 0}#methods b{margin-right:8px}
#episodes{gap:6px;margin:16px 0}#markers button{font-size:13px}
#review{display:grid;grid-template-columns:1.55fr 1fr;gap:14px 26px}
#review>div{min-width:0}
video{display:block;width:100%;aspect-ratio:2/1;background:#15332f;border-radius:10px}
video[hidden],#review[hidden]{display:none}
#track{position:relative;height:12px;background:#e2ebe5;margin-top:16px}
#track i{position:absolute;height:100%;background:#06765e}
#track i.cursor{background:#d47334;top:-4px;height:20px;width:2px}
dl{display:grid;grid-template-columns:1fr 1fr;margin:12px 0 0;gap:10px}
dt{font-size:13px;color:#52675e}dd{font-size:21px;font-weight:600;margin:0}
#verdict{font-size:18px;font-weight:600}#markers{gap:6px;margin:10px 0}footer{padding:18px}
@media(max-width:790px){main{margin:10px auto}.grid,#review{grid-template-columns:1fr}body{font-size:14px}
h2{font-size:18px}td,th,header b{font-size:12px}.facts{gap:6px 9px}.value{font-size:25px}}
</style><main>"""


PLAYER = """<section><h2>04　闭环时，让模型自己操作</h2>
<p>仿真器执行模型给出的前几步动作，再把新图像和状态传给模型。抓偏以后，下一次预测也要面对这个偏差。
入篮以 LIBERO 首次判定成功为准。主评测在首次命中时结束，长期稳定性需另行检查。各批次独立统计，只计算完整回合，中断不计为失败。</p>
<p class="muted">验证时可以反复试设置。独立测试用于观察选定设置在新摆位上的表现。重复测试同一摆位不会增加独立样本量。每个批次优先展示首个成功回合，也可点选失败回合。</p>
<div id="methods"></div><p id="description" aria-live="polite"></p>
<div class="row" id="episodes"></div>
<div id="review" hidden><div><video id="movie" controls muted playsinline preload="metadata"></video>
<p class="muted" id="caption"></p><div id="markers" class="row"></div></div>
<div><div id="verdict" aria-live="polite"></div><dl id="facts"></dl>
<div id="track" hidden aria-hidden="true"></div><p id="grip" class="muted"></p>
<p class="muted">最高抬升按盒子相对起点的高度变化计算。末帧水平偏差取盒子与篮子的中心距离，两项都只用于复盘。夹爪发出闭合指令时，盒子可能仍在桌面上。</p></div></div>
</section><footer>这些结果仅覆盖本次 LIBERO 仿真任务，无法据此推断真机或双臂操作的成功率。</footer>
</main><script type="application/json" id="records">"""


SCRIPT = """</script><script>
const el=id=>document.getElementById(id);
const batches=JSON.parse(el("records").textContent);
const player=el("movie");
function button(parent,text,handler){
 const b=document.createElement("button");b.textContent=text;b.onclick=handler;el(parent).append(b);return b
}
function activate(parent,current){
 for(const b of el(parent).getElementsByTagName("button"))b.setAttribute("aria-pressed",String(b===current))
}
function review(group,r){
 el("verdict").textContent="初态 "+r.index+" · "+(r.success?"入篮成功":"未达成");
 el("verdict").style.color=r.success?"#06765e":"#9d492a";
 el("facts").replaceChildren();
 for(const [name,num] of [["执行动作",r.steps+" 步"],["请求预测",r.requests+" 次"],
   ["最高抬升",r.lift+" cm"],["末帧水平偏差",r.error+" cm"],
   ["松开指令时水平偏差",r.release_cm===null?"无记录":r.release_cm+" cm"]]){
  const box=document.createElement("div"),dt=document.createElement("dt"),dd=document.createElement("dd");
  dt.textContent=name;dd.textContent=num;box.append(dt,dd);el("facts").append(box)
 }
 player.pause();player.ontimeupdate=null;player.hidden=!r.video;el("markers").replaceChildren();
 const track=el("track");track.replaceChildren();track.hidden=!r.closed;el("grip").textContent="";
 if(r.closed){
  let longest=0;
  for(const [start,end] of r.closed){
   const bar=document.createElement("i");
   bar.style.left=100*start/r.steps+"%";bar.style.width=100*(end-start)/r.steps+"%";
   track.append(bar);longest=Math.max(longest,end-start)
  }
  if(r.video){
   const cursor=document.createElement("i");cursor.className="cursor";cursor.style.left="0";track.append(cursor);
   player.ontimeupdate=()=>{cursor.style.left=Math.min(100,100*player.currentTime*group.hz/r.steps)+"%"}
  }
  el("grip").textContent="绿色时段内模型要求夹爪合拢。最长连续 "+longest+" 步（"+(longest/group.hz).toFixed(2)+" 秒）。"
 }
 el("caption").textContent=r.video?"左侧是场景相机，右侧是腕部相机。按仿真时间播放。"+
 (r.elapsed?"含等待推理在内，实际运行 "+r.elapsed.toFixed(1)+" 秒。":""):"该回合未附录像。";
 if(!r.video){player.removeAttribute("src");return}
 player.src=r.video;
 for(const [name,frame] of r.markers){
  button("markers",name+" · "+(frame/group.hz).toFixed(2)+" s",()=>{
   player.pause();player.currentTime=(frame+.25)/group.hz
  })
 }
}
function choose(group,current){
 const rows=group.episodes;
 activate("methods",current);
 player.pause();el("review").hidden=!rows.length;
 el("description").textContent=group.description+" · 计划 "+group.planned+" 回合";
 el("episodes").replaceChildren();
 const first=rows.find(row=>row.success)||rows[0];
 let initial;
 for(const row of rows){
  const label="初态 "+row.index+" · "+(row.success?"成功":"未达成")+(row===first?"（默认回放）":"");
  const b=button("episodes",label,()=>{
   activate("episodes",b);
   review(group,row)
  });
  if(row===first)initial=b
 }
 if(initial)initial.click()
}
if(batches.length){
 const rows=new Map();
 const first=batches.find(group=>group.subset==="独立测试"&&group.episodes.length)||batches.find(group=>group.episodes.length)||batches[0];
 let initial;
 for(const group of batches){
  if(!rows.has(group.subset)){
   const row=document.createElement("div"),label=document.createElement("b");
   label.textContent=group.subset;row.className="row";row.append(label);
   rows.set(group.subset,row);el("methods").append(row)
  }
  const n=group.episodes.length;
  const score=n?"入篮 "+group.wins+"/"+n+"（"+(100*group.wins/n).toFixed(1)+"%）":"暂无完整回合";
  const b=document.createElement("button");b.textContent=group.name+" · "+score;
  b.onclick=()=>choose(group,b);rows.get(group.subset).append(b);
  if(group===first)initial=b
 }
 initial.click()
}else el("description").textContent="尚无闭环评测记录。";
</script></html>"""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", required=True, type=Path, help="包含 v1 和 eval-* 的本地实验目录")
    cli.add_argument("--link-videos", action="store_true", help="改用相对路径引用视频，默认直接嵌入")
    args = cli.parse_args()
    out = args.root / "report.html"
    out.write_text(render(args.root, args.link_videos), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
