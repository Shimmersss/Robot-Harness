"""从逐回合日志生成五组实验的本地对照页。视频用相对路径读取。"""
import argparse
import json
from pathlib import Path

NAMES = dict(A="普通脚本 · 32", B="全纠错 · 32", C="普通扩增 · 200", D="混合扩增 · 200", E="混合扩增 · 1,000")
TESTS = dict(original="原始摆位", shift="新摆位", lag="新摆位加搬运阻力")


def records(root, groups):
    payload = {}
    for g in groups:
        stats = json.loads((root/g/"stats.json").read_text())
        logs = [json.loads(line) for line in (root/g/"metrics.jsonl").read_text().splitlines()]
        val, = [r["validation"] for r in logs if r["step"] == 1200 and "validation" in r]
        by_test = scored_rows(root, g)
        payload[g] = dict(name=NAMES[g], val=val, actions=stats.get("valid", 6016), tests=by_test)
    return payload


def scored_rows(root, g):
    by_test = {}
    checks = json.loads((root/"score"/g/"recheck.json").read_text())
    lookup = {(row["test"], row["index"]): row for row in checks}
    assert len(checks) == len(lookup)
    for k in TESTS:
        folder = root/"score"/g/k
        s = json.loads((folder/"summary.json").read_text())
        rows = s["episodes"]
        assert len(rows) == (14 if k == "original" else 8)
        assert [r["index"] for r in rows] == s["indices"]
        for row in rows:
            if row["success"]:
                verify = lookup.pop((k, row["index"]))
                assert verify["initial_match"] and verify["success_flags_match"] and verify["replay_success"]
                row.update(stable=verify["extra"]["stable_last_10"],
                           open_at_hit=verify["last_gripper_direction"] == "open")
        by_test[k] = rows
    assert not lookup
    return by_test


INTRO = """<h1>加了纠错示范，夹爪能更稳地把奶酪放进篮子吗？</h1>
<p>Mac mini 运行物理仿真与示范扩增，训练机微调和推理。模型只收到两路 RGB 图像、手臂状态与固定英文指令。</p></header>
<section><h2>01　同样的训练预算</h2>
<div class="scroll"><table><thead><tr><th>模型 · 示范数</th><th>有效动作</th><th>平移误差</th>
<th>原始摆位</th><th>新摆位</th><th>加阻力</th></tr></thead><tbody id="scores"></tbody></table></div>"""
NOTES = """<p>A 沿用首轮 32 条普通示范训练的权重。B 专用 32 条 ASPIRE 纠错示范，含重新对准、空抓、抬升滑落与搬运受阻。两组动作时长与分布有别。</p>
<p>C 和 D 的 200 个初始场景逐一配对，100 条完全相同，另 100 条在 D 中加入受扰恢复。E 保留整个 D，再增加 800 条，纠错比例仍为一半。扩增用 20 条 ASPIRE 示范提取抓放相对位姿，所有新轨迹都在仿真器重新执行，教师可用仿真分割与深度。人为错误动作不参与训练。</p>
<p>各模型从同一基座微调 1,200 步，每批 12 段，固定随机种子 42。每次推理取 4 组预测的平均值，最多连续执行 32 步，每回合最多 240 步。只做了一轮训练，样本少，结果不代表双臂、语言泛化或真机表现。</p>"""


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>奶酪入篮 · REPORT_TITLE</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5ef;color:#163733;font:15px/1.65 system-ui;
font-variant-numeric:tabular-nums}main{margin:26px auto 60px;width:min(1140px,96%)}
section,header{background:#fff;padding:clamp(16px,3vw,30px);margin:14px 0;border-radius:16px}
header{background:#123b34;color:#fff}h1{font-size:clamp(23px,3vw,34px);margin:8px 0}
h2{font-size:21px;margin:0 0 12px}p{margin:10px 0}header p{color:#c6efdc}
small,.muted{color:#586b66}header small{letter-spacing:2px;color:#a2e9c7}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:11px 6px;border-bottom:1px solid #e8ece8;text-align:left}
td strong{display:block}th{white-space:nowrap}.bar{height:5px;background:#e5ede8;margin-top:6px}
.bar div{height:100%;background:#15836b}.scroll{overflow:auto}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}select,button{border:1px solid #c9d6ce;
border-radius:8px;font:inherit;color:#19443b;background:white;padding:6px 10px;cursor:pointer}
button[aria-pressed=true],button:hover{background:#164d40;color:white}
#map{display:grid;grid-template-columns:auto repeat(var(--n),minmax(28px,1fr));gap:4px;margin:16px 0;
min-width:calc(36px * var(--n) + 60px);align-items:center;font-size:14px;text-align:center}
#map button{border:0;padding:4px 0}#map .hit{background:#d9f1e4;color:#03583e}
#map .miss{background:#f6e5d8;color:#8a4623}#map .chosen{box-shadow:inset 0 0 0 2px #153d35}
#map button:hover{box-shadow:inset 0 0 0 2px #688177}.grid{display:grid;grid-template-columns:1fr 1fr;gap:15px}
video{display:block;width:100%;aspect-ratio:2;background:#163730;border-radius:10px;margin:10px 0}
.card{min-width:0}.ok{color:#00664e}.bad{color:#a64b23}
@media(max-width:700px){.grid{grid-template-columns:1fr}main{margin:8px auto}body{font-size:14px}}
</style><main><header><small>LIBERO-OBJECT　/　SMOLVLA</small>
REPORT_INTRO
<p class="muted">三列成功率单独统计。原始 14 个初态沿用首轮测试。后两列是同 8 个新摆位在两种条件下的复测，不能合并为独立样本。平移误差来自 4 条留出普通示范，单位是控制指令。</p>
<p id="focus"></p></section>
<section><h2>02　按起点对照回放</h2>
<div class="row" id="tabs"></div><div class="scroll"><div id="map"></div></div>
<div class="row">左侧<select id="l" aria-label="左侧模型"></select>右侧<select id="r" aria-label="右侧模型"></select>
<button id="sync">从头同步播放</button><button id="pause">同时暂停</button></div>
<p id="delta"></p><div class="grid">
<div class="card"><strong id="al"></strong><video controls muted playsinline id="vl" preload="metadata"></video><div id="dl"></div></div>
<div class="card"><strong id="ar"></strong><video controls muted playsinline id="vr" preload="metadata"></video><div id="dr"></div></div></div>
<p class="muted">点选格子切换初态。✓ 为 LIBERO 首次判定入篮，× 为未达成。每段视频左侧是场景相机，右侧是腕部相机，按仿真时间播放。新摆位加阻力时，第 104–118 步把 Y 轴实际控制指令乘以 0.55。</p>
</section>
EXAMPLES
<section><h2>04　成功回合的复验</h2>
<p id="hold"></p><p id="closed"></p>
<p class="muted">主分数按 LIBERO 首次成功判定。重放使用每一步实际执行的动作，额外一秒由脚本保持位姿指令和最后的夹爪指令，不纳入模型成绩。夹爪指令不代表实测接触或完全撤手。</p>
</section>
<section><h2>如何解释差异</h2>
REPORT_NOTES
</section></main><script>const data=DATA_JSON, tests=TEST_JSON;
const el=id=>document.getElementById(id),groups=Object.keys(data),keys=Object.keys(tests);
let mode=keys[0],i=0;
const get=(g,k=mode)=>data[g].tests[k],wins=rows=>rows.filter(x=>x.success).length;
const pct=(w,n)=>(w/n*100).toFixed(1)+'%';
function cell(rows){
 const w=wins(rows),pc=pct(w,rows.length);
 return '<td><strong>'+w+'/'+rows.length+' · '+pc+'</strong><div class="bar"><div style="width:'+pc+'"></div></div></td>'
}
for(const g of groups){
 const d=data[g];
 el('scores').insertAdjacentHTML('beforeend','<tr><th>'+g+'　'+d.name+'</th><td>'+d.actions.toLocaleString()+'</td><td>'+d.val.xyz_mae.toFixed(4)+'</td>'+keys.map(k=>cell(get(g,k))).join('')+'</tr>');
 for(const side of ['l','r'])el(side).add(new Option(g+' '+d.name,g))
}
const verified=[],closing=[];
for(const g of groups)for(const k of keys)for(const r of get(g,k))if(r.success){
 verified.push(r);
 if(!r.open_at_hit)closing.push(g+' '+tests[k]+' #'+r.index)
}
el('hold').textContent='共重放 '+verified.length+' 个成功回合，全部再次命中。追加 20 步后，有 '+verified.filter(r=>r.stable).length+' 个在最后 10 步持续入篮。';
el('closed').textContent='首次命中时仍给出张开指令的有 '+verified.filter(r=>r.open_at_hit).length+' 个。'+(closing.length?'其余回合为 '+closing.join('、')+'。':'');
if(data.C&&data.D){
 el('focus').textContent='同为 200 条，D 相比 C 在各项上分别'+keys.map(k=>{
 let n=wins(get('D',k))-wins(get('C',k));return tests[k]+(n? (n>0?'多':'少')+Math.abs(n)+' 次成功':'持平')
 }).join('，')+'。'
}
el('l').value=data.C?'C':groups[0];el('r').value=data.D?'D':groups.at(-1);
function update(){
 const x=el('l').value,y=el('r').value;
 let pos=0,neg=0;
 get(x).forEach((a,j)=>{let b=get(y)[j];pos+=!a.success&&b.success;neg+=a.success&&!b.success});
 el('delta').textContent=y+' 相比 '+x+'，有 '+pos+' 个起点由失败转成功，'+neg+' 个由成功转失败。';
 for(const side of ['l','r']){
  const g=el(side).value,row=get(g)[i],v=el('v'+side),sid=String(row.index).padStart(3,'0');
  el('a'+side).textContent=g+' · 初态 '+row.index+' · '+(row.success?'入篮成功':'未达成');
  el('a'+side).className=row.success?'ok':'bad';
  el('d'+side).textContent=row.steps+' 步　最高抬升 '+(row.max_lift_m*100).toFixed(1)+' cm　末帧水平偏差 '+(row.final_xy_error_m*100).toFixed(1)+' cm';
  v.pause();v.src='score/'+g+'/'+mode+'/ep_'+sid+'/rollout.mp4'
 }
 for(const b of el('map').querySelectorAll('button')) b.classList.toggle('chosen',Number(b.dataset.j)===i)
}
function draw(){
 const m=el('map');m.replaceChildren();m.style.setProperty('--n',get(groups[0]).length);
 function label(s){const span=document.createElement('b');span.textContent=s;m.append(span)}
 label('初态');for(const row of get(groups[0]))label(row.index);
 for(const g of groups){
 label(g);get(g).forEach((row,j)=>{
  const b=document.createElement('button');b.textContent=row.success?'✓':'×';b.dataset.j=j;
  b.title=g+' · '+row.index;b.className=row.success?'hit':'miss';b.onclick=()=>{i=j;update()};m.append(b)
 })}
 for(const b of el('tabs').children)b.setAttribute('aria-pressed',String(b.dataset.mode===mode));update()
}
for(const k of keys){
 const b=document.createElement('button');b.textContent=tests[k];b.dataset.mode=k;
 b.onclick=()=>{mode=k;i=0;draw()};el('tabs').append(b)
}
el('l').onchange=el('r').onchange=update;
el('sync').onclick=()=>{for(const v of [el('vl'),el('vr')]){v.currentTime=0;v.play().catch(()=>{})}};
el('pause').onclick=()=>document.querySelectorAll('video').forEach(v=>v.pause());
draw();EXTRA_SCRIPT</script></html>"""


def examples(root):
    if not (root/"set/E/0019/views.mp4").exists():
        return ""
    return """<section><h2>03　同一摆位，两条教师示范</h2>
<div class="grid"><div class="card"><b>C · 正常抓放</b>
<video controls muted playsinline preload="metadata" src="set/C/0019/views.mp4"></video></div>
<div class="card"><b>D 与 E · 滑落后重抓</b>
<video controls muted playsinline preload="metadata" src="set/E/0019/views.mp4"></video></div></div>
<p>右侧第 4 秒附近发生滑落。ASPIRE 在抬升后复查桌面，撤离、重新定位并再次抓取。训练时屏蔽导致滑落的错误动作，保留恢复过程。这两条演示来自训练集，不参与上面的模型计分。</p></section>"""


def write_report(root, data, title, intro, notes, details, extra_script=""):
    layout = PAGE.replace("REPORT_TITLE", title).replace("REPORT_INTRO", intro).replace("REPORT_NOTES", notes)
    layout = layout.replace("EXTRA_SCRIPT", extra_script)
    page = layout.replace("EXAMPLES", details).replace("DATA_JSON", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))
    (root/"report.html").write_text(page.replace("TEST_JSON", json.dumps(TESTS, ensure_ascii=False)))


def render(root, groups="ABCDE"):
    write_report(root, records(root, groups), "五组 SmolVLA 对照", INTRO, NOTES, examples(root))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--groups", default="ABCDE")
    args = cli.parse_args()
    render(args.root, args.groups)
