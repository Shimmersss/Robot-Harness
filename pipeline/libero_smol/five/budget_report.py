"""从 E 组连续训练的留档与逐回合记录生成训练步数报告。"""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

if __package__:
    from . import audit, budget_coverage, summary
else:
    import audit
    import budget_coverage
    import summary


STEPS = dict(E=1200, F=5000, G=10000, H=20000)
INTRO = """<style>
td{white-space:nowrap}#case{scroll-margin-top:16px}a{color:#09654f}
@media(max-width:680px){
 .results,.results tbody{display:block}.results thead{position:absolute;clip-path:inset(100%);width:1px;height:1px;overflow:hidden}
 .results tr{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));padding:10px 0;border-bottom:1px solid #d8e5df}
 .results td,.results th{border:0;padding:3px 2px;font-size:12px;white-space:normal}
 .results th{grid-column:span 6;font-size:15px}.results td:nth-child(-n+3){grid-column:span 3;color:#47615d}
 .results td:nth-child(n+4){grid-column:span 2}.results td::before{font-size:12px;color:#526762}
 .results td:nth-child(n+4)::before{display:block}
 .results td:nth-child(2)::before{content:'不同起点 '}.results td:nth-child(3)::before{content:'平移误差 '}
 .results td:nth-child(4)::before{content:'原始摆位'}.results td:nth-child(5)::before{content:'新摆位'}
 .results td:nth-child(6)::before{content:'加阻力'}.results small{font-size:11px}
}
</style><h1>同样的 1,000 条示范，训练更久能提高入篮率吗？</h1>
<p>固定一条 SmolVLA 训练轨迹，在四个时刻让模型独立控制仿真夹爪。每个时刻都从相同的摆位出发。</p></header>
<section><h2>01　实际抓放与示范误差</h2>
<div class="scroll"><table class="results"><thead><tr><th>模型 · 累计步数</th><th>不同训练起点</th><th>平移误差</th>
<th>原始摆位</th><th>新摆位</th><th>加阻力</th></tr></thead><tbody id="scores"></tbody></table></div>"""
NOTES = """<p>训练包含 500 条普通示范与 500 条受扰恢复示范，共 206,900 个有效起点。每步随机抽取 12 个片段，学习从当前双视角画面、手臂状态和固定指令预测后续最多 32 个动作。故意制造的错误动作不参与监督。</p>
<p>模型从同一基座出发，固定种子 42，前 1,200 步沿用原学习率计划，之后保持 0.00001。未重置优化器。一次推理平均 4 组预测，最多执行 32 步后重新观察，每回合最多 240 步。评测没有 ASPIRE 帮忙纠错。</p>
<p>四个时刻来自同一条训练轨迹。全部摆位在上轮评测已用过，样本很少。结果只说明该训练设置下的表现，不能推出最优步数、语言泛化或真机表现。</p>"""


def trajectory(path, row):
    """第 k 个动作的测量对应视频帧 k，帧 0 是初始画面。最后一列只记开合方向。"""
    steps = audit.read(path/"trace.json")["steps"]
    assert [s["step"] for s in steps] == list(range(row["steps"]))
    obj = np.array([s["object"] for s in steps])
    basket = np.array([s["basket"] for s in steps])
    z0 = obj[:, 2].max() - row["max_lift_m"]
    width = np.array([s["state_after"][6]-s["state_after"][7] for s in steps])
    command = np.array([s["action"][6] for s in steps])
    measurements = np.column_stack([(obj[:, 2]-z0)*100, np.linalg.norm((obj-basket)[:, :2], axis=1)*100,
                                    width*100, command])
    assert np.isfinite(measurements).all()
    assert np.isclose(measurements[-1, 1], row["final_xy_error_m"]*100)
    series = measurements.round(3)
    # 极小的夹爪指令也要保留符号。
    series[:, 3] = np.sign(command)
    return series.tolist()


CHARTS = """
const first=groups[0],last=groups.at(-1);
groups.forEach((g,n)=>keys.forEach((k,j)=>{
 const rows=get(g,k),stable=rows.filter(r=>r.stable).length;
 const count=document.createElement('small');
 count.textContent='保持后 '+stable+'/'+rows.length;
 if(stable!==wins(rows))count.className='bad';
 el('scores').rows[n].cells[j+3].append(count);
}));
const holdNote=document.createElement('p');
holdNote.className='muted';
holdNote.textContent='粗体显示首次入篮成绩。“保持后”指成功轨迹重放结束，再由脚本保持 1 秒，最后 10 步都在篮内的次数。两项都以全部测试回合为分母。';
el('scores').closest('.scroll').after(holdNote);
const maeDrop=100*(1-data[last].val.xyz_mae/data[first].val.xyz_mae);
const diffText=keys.map(k=>{
 const n=wins(get(last,k))-wins(get(first,k));
 return tests[k]+(n?(n>0?'多':'少')+Math.abs(n)+' 次成功':'持平')
});
el('focus').textContent=data[last].name+' 与 '+data[first].name+' 相比，示范平移误差'+
 (maeDrop>=0?'降低 ':'增加 ')+Math.abs(maeDrop).toFixed(1)+'%，实测'+diffText.join('，')+'。';
const timeline=document.createElement('div');
timeline.innerHTML='<p><b>逐步看动作</b>　<span style="color:#00735b">绿线是抬升高度</span>，'+
 '<span style="color:#a45024">橙线是物体与篮子中心的水平距离</span>。横轴按控制步对齐，图上浅色区域表示施加阻力的时段。</p>'+
 '<div class="row"><button id="back">退 1 步</button><input id="seek" style="flex:1;min-width:80px;accent-color:#12705f" type="range" min="0" max="240" value="0" aria-label="同时定位到控制步">'+
 '<button id="forward">进 1 步</button></div><div class="muted">拖动滑块可同步定位。先结束的回合停在末帧。夹指间距由两侧关节读数计算，开合指令表示模型意图。位置真值只用于复盘。</div>';
el('delta').after(timeline);
const changes=document.createElement('div');
changes.className='row';
el('delta').after(changes);
function showChanges(){
 changes.replaceChildren();
 const l=get(el('l').value),r=get(el('r').value);
 for(const positive of [true,false]){
  const ids=l.flatMap((row,j)=>row.success!==r[j].success&&r[j].success===positive?[j]:[]);
  if(!ids.length)continue;
  const span=document.createElement('span');
  span.className=positive?'ok':'bad';span.textContent=positive?'转成功':'转失败';changes.append(span);
  for(const j of ids){
   const button=document.createElement('button');
   button.textContent='#'+r[j].index;button.setAttribute('aria-pressed',String(i===j));
   button.onclick=()=>{i=j;update()};changes.append(button)
  }
 }
}
const sides=['l','r'], graphMax=10*Math.ceil(Math.max(...groups.flatMap(g=>keys.flatMap(k=>get(g,k).map(
 row=>Math.max(...row.series.flatMap(p=>[p[0],p[1]]))))))/10);
const X=k=>32+2*k,Y=cm=>114-100*cm/graphMax;
function chart(side){
 const row=get(el(side).value)[i];
 if(row.success&&!row.stable)el('a'+side).textContent+=' · 未通过一秒保持';
 const line=(j,c)=>'<polyline stroke="'+c+'" stroke-width="2.25" fill="none" points="'+
  row.series.map((p,k)=>X(k+1)+','+Y(p[j])).join(' ')+'"/>';
 const grid=[0,graphMax/2,graphMax].map(n=>'<path d="M32 '+Y(n)+'h480" stroke="#e0eae6"/>'+
  '<text x="1" y="'+(Y(n)+4)+'">'+n+'</text>').join('');
 const ticks=[0,60,120,180,240].map(k=>'<text x="'+X(k)+'" y="134" text-anchor="middle">'+k+'</text>').join('');
 el('graph'+side).innerHTML='<svg viewBox="0 0 528 140" style="display:block;width:100%;font:12px system-ui;fill:#50635d" role="img" aria-label="抬升高度与距篮子中心的水平距离，单位厘米">'+
  (mode==='lag'?'<rect x="'+X(103)+'" y="14" width="30" height="100" fill="#fff1cf"/>':'')+
  grid+ticks+line(0,'#00735b')+line(1,'#b65b2c')+
  '<path id="marker'+side+'" d="M32 8V119" stroke="#152f35" stroke-width="1.5"/></svg>';
}
function cursor(side){
 const v=el('v'+side),row=get(el(side).value)[i];
 const k=Math.min(row.steps,Math.floor(v.currentTime*20+1e-4));
 const marker=el('marker'+side);
 if(marker)marker.setAttribute('transform','translate('+(2*k)+' 0)');
 const [z,d,width,cmd]=row.series[k-1]||[];
 el('read'+side).textContent=k?'第 '+k+' 步 · 抬高 '+z.toFixed(1)+' cm · 距篮心 '+d.toFixed(1)+
  ' cm · 夹指间距 '+width.toFixed(1)+' cm · '+(cmd>0?'闭合':cmd<0?'张开':'保持'):'初始画面 · 尚未执行模型指令';
 if(!el('vl').paused||!el('vr').paused)el('seek').value=Math.min(240,Math.max(...sides.map(s=>{
  const v=el('v'+s);
  return Math.min(get(el(s).value)[i].steps,Math.floor(v.currentTime*20));
 })));
}
for(const side of sides){
 const v=el('v'+side);
 el('d'+side).insertAdjacentHTML('afterend','<div id="graph'+side+'"></div><div class="muted" style="min-height:3.4em" id="read'+side+'"></div>');
 v.addEventListener('emptied',()=>{
  el('graph'+side).replaceChildren();el('read'+side).textContent='正在载入画面';el('seek').value=0;
 });
 v.addEventListener('loadedmetadata',()=>{chart(side);cursor(side);el('seek').value=0;showChanges()});
 for(const evt of ['timeupdate','seeked','pause','ended'])v.addEventListener(evt,()=>cursor(side));
}
function jump(k){
 k=Math.max(0,Math.min(240,k));
 for(const s of sides){
  const v=el('v'+s);v.pause();v.currentTime=Math.min(k,get(el(s).value)[i].steps)/20;
 }
 el('seek').value=Math.min(k,Math.max(...sides.map(s=>get(el(s).value)[i].steps)));
}
el('seek').oninput=e=>jump(Number(e.target.value));
el('back').onclick=()=>jump(Number(el('seek').value)-1);
el('forward').onclick=()=>jump(Number(el('seek').value)+1);
el('sync').addEventListener('click',()=>{el('seek').value=0});
const lessons=document.createElement('div');
lessons.innerHTML='<p><b>对照练习</b>　选择一个案例，两边会停在第 133 步。先比较物体位置和夹指间距，再同步播放，观察两次抓放从哪一步开始出现差异。这些示例按结果挑选，仅用于复盘。</p>';
const linkRow=document.createElement('div');linkRow.className='row';
for(const [g,k,positive] of [[last,'original',true],[last,'original',false],[last,'shift',true],['F','original',true]]){
 if(!data[g])continue;
 const a=get(first,k),b=get(g,k);
 const list=a.map((v,j)=>j).filter(j=>b[j].success===positive&&a[j].success!==positive&&Math.min(a[j].steps,b[j].steps)>=133);
 if(!list.length)continue;
 const gap=j=>Math.abs(a[j].series[132][1]-b[j].series[132][1]);
 const idx=list.sort((j,m)=>gap(m)-gap(j))[0];
 const btn=document.createElement('button');
 btn.textContent=first+' → '+g+' · '+tests[k]+' #'+a[idx].index;
 btn.onclick=async()=>{
  el('seek').value=0;mode=k;i=idx;el('l').value=first;el('r').value=g;draw();
  const selected=sides.map(s=>el('v'+s).src);
  await Promise.all(sides.map(s=>new Promise(resolve=>el('v'+s).addEventListener('loadedmetadata',resolve,{once:true}))));
  if(sides.every((s,k)=>el('v'+s).src===selected[k])){
   jump(133);
   el('delta').scrollIntoView({block:'start'});
  }
 };
 linkRow.append(btn)
}
if(linkRow.childElementCount){lessons.append(linkRow);el('focus').after(lessons)}
if(el('case')){
 const clips=[el('case-shift'),el('case-lag')],step=Number(el('case').dataset.step);
 const quick=document.createElement('a');quick.href='#case';
 quick.textContent='看第 '+step+' 步的受阻对照 ↓';el('focus').append('　',quick);
 const at=(k,play=false)=>clips.forEach(v=>{
  v.pause();v.currentTime=k/20;
  if(play)v.play().catch(()=>{});
 });
 el('case-play').onclick=()=>at(100,true);
 el('case-seek').onclick=()=>at(step);
 el('case-pause').onclick=()=>clips.forEach(v=>v.pause());
 for(const v of clips){
  if(v.readyState>=1)v.currentTime=step/20;
  else v.addEventListener('loadedmetadata',()=>{v.currentTime=step/20},{once:true})
 }
}
"""


def lag_example(data):
    """从 20,000 步中选一对张开时刻相同、入篮结果不同的回合。"""
    tests = data["H"]["tests"]
    for normal, lag in zip(tests["shift"], tests["lag"], strict=True):
        assert normal["initial_hash"] == lag["initial_hash"]
        if not normal["success"] or lag["success"]:
            continue

        def first_open(row):
            return next((j for j, p in enumerate(row["series"], 1) if p[0] > 10 and p[3] < 0), None)

        step = first_open(normal)
        if step is None or step != first_open(lag) or step <= 118:
            continue
        index = normal["index"]
        cards = []
        for row, mode, title in ((normal, "shift", "正常执行 · 成功"), (lag, "lag", "加阻力 · 未入篮")):
            h, d, width, _ = row["series"][step-1]
            cards.append(f'<div class="card"><strong>{title}</strong>'
                         f'<video controls muted playsinline preload="metadata" id="case-{mode}" '
                         f'src="score/H/{mode}/ep_{index:03d}/rollout.mp4"></video>'
                         f'距篮心 {d:.1f} cm　抬高 {h:.1f} cm　夹指间距 {width:.1f} cm</div>')
        return f"""<section id="case" data-step="{step}"><h2>同一模型，同一摆位，加阻力后发生了什么？</h2>
        <p>看 20,000 步模型的变化摆位 #{index}。两次的前 103 步动作相同。右侧在第 104–118 步只执行了 Y 轴指令的 55%。两次都在第 {step} 步给出张开指令，但此时物体到篮心的水平距离不同。</p>
        <div class="row"><button id="case-play">从第 100 步一起播放</button>
        <button id="case-seek">停在第 {step} 步</button><button id="case-pause">同时暂停</button></div>
        <div class="grid">{''.join(cards)}</div>
        <p class="muted">数字取自第 {step} 步。这里把物体升高超过 10 cm 后首次出现负开合指令作为观察点。指令方向不代表夹指已经张开。这对录像按结果挑选，展示一种失败过程，不能解释所有失败。</p></section>"""
    return ""


def takeaway(payload):
    """训练量结论只用于本次实际观测到的变化方向。"""
    a, b = (payload[g]["tests"] for g in "EH")
    diffs = {k: sum(y["success"]-x["success"] for x, y in zip(a[k], b[k], strict=True))
             for k in summary.TESTS}
    matched = [(x, y) for x, y in zip(a["original"], b["original"], strict=True)
               if min(x["max_lift_m"], y["max_lift_m"]) > .1]
    if not (diffs["original"] > 0 and diffs["shift"] > 0 and diffs["lag"] < 0 and matched):
        return ""
    before = sum(x["success"] for x, _ in matched)
    after = sum(y["success"] for _, y in matched)
    return f"""<p><strong>1,200 步够了吗？</strong></p>
    <p>在这批摆位上，继续训练改善了无额外阻力时的入篮率，但受阻时成绩下降。只增加步数还没解决纠偏问题。</p>
    <p>原始摆位中有 {len(matched)} 个起点，1,200 步和 20,000 步模型都把物体抬高超过 10 cm。
    只看这部分，入篮从 {before} 次变成 {after} 次。这个分组是事后挑出的，适合找回放线索。要确认收益能否重复，需要新摆位和多个独立训练种子。</p>
    <p>这一轮每次执行 32 步才重看画面，按每秒 20 步算，间隔是 1.6 秒。阻力在第 118 步结束，模型在第 128 步结束后看到了新画面。即使有机会重新规划，也未必能及时纠偏。要分清回看频率和训练量的影响，需要在同一份权重上单独改变执行周期。</p>"""


def inputs(root, old):
    audit.verify_inputs(old, "E")
    folder = root/"long"
    settings = audit.read(folder/"settings.json")
    assert settings["group"] == "E" and settings["batch"] == 12 and settings["seed"] == 42
    assert settings["steps"] == 20000 and settings["saves"] == list(STEPS.values())[1:]
    assert settings["prefix"] == 1200 and abs(settings["tail_lr"]-1e-5) < 1e-12
    for name in ("stats.json", "manifest.json"):
        assert audit.read(folder/name) == audit.read(old/"E"/name)
    valid = audit.read(folder/"stats.json")["valid"]
    assert valid == 206900
    with np.load(folder/"sampling.npz") as data, np.load(old/"E"/"sampling.npz") as base:
        plan = data["plan"]
        assert plan.shape == (20000, 12, 2)
        np.testing.assert_array_equal(plan[:1200], base["plan"])
        np.testing.assert_array_equal(np.unique(plan.reshape(-1, 2), axis=0), data["keys"])
    logs = [json.loads(line) for line in (folder/"metrics.jsonl").read_text().splitlines()]
    vals = {r["step"]: r["validation"] for r in logs if "validation" in r}
    assert set(vals) == {0, 400, 800, 1200, *range(2000, 20001, 1000)}
    training = [r for r in logs if "loss" in r]
    assert [r["step"] for r in training] == [1, *range(20, 20001, 20)]
    assert sum(r["mean_over"] for r in training) == 20000
    assert all(r["lr"] == settings["tail_lr"] for r in training if r["step"] >= 1200)
    same = audit.read(folder/"replay.json")["identical"]
    with np.load(old/"E"/"eval-1200.npz") as ref:
        for step, val in vals.items():
            with np.load(folder/f"eval-{step}.npz") as v:
                for key in ("truth", "episode", "start"):
                    np.testing.assert_array_equal(v[key], ref[key])
                if same and step == 1200:
                    np.testing.assert_array_equal(v["pred"], ref["pred"])
                x, y = v["pred"], v["truth"]
                assert x.shape == (64, 32, 7) and np.isfinite(x).all()
                assert np.isclose(np.abs(x[:, :, :3]-y[:, :, :3]).mean(), val["xyz_mae"])
                assert ((x[:, :, 6] > 0) == (y[:, :, 6] > 0)).mean() == val["grip_sign"]
    with np.load(folder/"valid.npz") as d:
        mask = d["mask"]
    records = audit.read(folder/"manifest.json")
    assert mask.dtype == bool and mask.shape == (1000, max(row["steps"] for row in records))
    assert mask.sum(axis=1).tolist() == [row["valid"] for row in records]
    observed = budget_coverage.coverage(mask, plan, STEPS.values())
    return plan, valid, vals, training, same, observed


def render(root, old):
    plan, valid, vals, training, same, observed = inputs(root, old)
    # 训练清单和采样计划只存一份，四次闭环共用同样的起始条件。
    def verify(folder, g):
        if g == "E" and same:
            for test in summary.TESTS:
                name = Path("score")/"E"/test/"summary.json"
                assert audit.read(folder/name) == audit.read(old/name)
        else:
            assert audit.read(folder/"long"/f"step-{STEPS[g]}"/"validation.json") == vals[STEPS[g]]

    audit.audit(root, STEPS, verify=verify)
    payload = {}
    curve = []
    stages = []
    samples = []
    for group, step in STEPS.items():
        keys = np.unique(plan[:step].reshape(-1, 2), axis=0)
        assert len(np.unique(keys[:, 0])) == 1000
        sample = observed[step]
        assert sample["observations"] == len(keys) and sample["valid"] == valid
        samples.append(f'<tr><th>{step:,}</th><td>{sample["draws"]:,}</td>'
                       f'<td>{sample["observations"]:,} · {sample["observations"]/valid:.1%}</td>'
                       f'<td>{sample["targets"]:,} · {sample["targets"]/valid:.1%}</td>'
                       f'<td>{sample["exposures"]/valid:.2f} 次</td></tr>')
        by_test = summary.scored_rows(root, group)
        for check in audit.read(root/"score"/group/"recheck.json"):
            extra = check["extra"]
            assert check["first_success_step"] == check["steps"] - 1
            assert extra["steps"] == len(extra["success"]) == 20
            assert extra["stable_last_10"] == all(extra["success"][-10:])
            assert extra["action"] == [0.]*6 + [check["last_gripper_command"]]
        payload[group] = dict(name=f"{step:,} 步", val=vals[step], actions=len(keys), tests=by_test, coverage=sample)
        print(group, "不同起点", len(keys), f"{len(keys)/valid:.1%}")
        cells = []
        for k, rows in by_test.items():
            for row in rows:
                path = root/"score"/group/k/f"ep_{row['index']:03d}"
                row["series"] = trajectory(path, row)
            lifted = [r for r in rows if r["max_lift_m"] > .1]
            wins = sum(r["success"] for r in lifted)
            cells.append(f"<td>{len(lifted)}/{len(rows)} 抬起　{wins} 次入篮</td>")
            pairs = list(zip(payload["E"]["tests"][k], rows, strict=True))
            better = [a["index"] for a, b in pairs if not a["success"] and b["success"]]
            worse = [a["index"] for a, b in pairs if a["success"] and not b["success"]]
            print(k, "转成功", better, "转失败", worse, "保持后", sum(r.get("stable", False) for r in rows))
        stages.append(f'<tr><th>{step:,}</th>{"".join(cells)}</tr>')
    for step in sorted(vals):
        v = vals[step]
        loss = [r["loss"] for r in training if step-200 < r["step"] <= step and r["step"] > 1]
        label = f"{np.mean(loss):.4f}" if loss else "—"
        cls = ' style="background:#e4f6ed;font-weight:600"' if step in STEPS.values() else ""
        curve.append(f'<tr{cls}><td>{step:,}</td><td>{label}</td><td>{v["xyz_mae"]:.4f}</td>'
                     f'<td>{v["grip_sign"]:.1%}</td><td><div class="bar"><div style="width:'
                     f'{100*v["xyz_mae"]/max(r["xyz_mae"] for r in vals.values()):.2f}%"></div></div></td></tr>')
    replay = ("前 1,200 步重放后，权重和留出预测均与原 E 组相同，沿用其回合。"
              if same else "重放结果与原 E 组有差异，使用本轮第 1,200 步的闭环复测。")
    details = lag_example(payload) + f"""<section><h2>03　抬起来以后，能送进篮子吗？</h2>
    <p class="muted">以物体相对初始位置抬高超过 10 厘米为观察指标。下表只统计抬起的回合中有几次入篮。物体升高本身不能证明已经夹稳。</p>
    <div class="scroll"><table><thead><tr><th>累计步数</th><th>原始摆位</th><th>新摆位</th><th>加阻力</th></tr></thead>
    <tbody>{''.join(stages)}</tbody></table></div></section>
    <section><h2>数据看过几遍？</h2>
    <p>一次训练更新会抽取 12 个起点。比如从第 50 帧开始，模型只看第 50 帧的画面与状态，却要预测第 50 至 81 步的动作。遇到人为错误或示范结束，监督就提前停止。</p>
    <div class="scroll"><table><thead><tr><th>累计步数</th><th>起点抽样次数</th><th>不同观测起点</th>
    <th>不同动作标签</th><th>每个动作平均参与</th></tr></thead><tbody>{''.join(samples)}</tbody></table></div>
    <p class="muted">覆盖率以 206,900 个有效位置为分母。同一时间步反复出现只计一次覆盖，最后一列保留重复计数。5,000 步后，绝大多数动作都参与过监督。继续训练还能让更多画面成为输入，并让模型重复练习同一动作。</p>
    </section><section><h2>训练过程</h2><p>{replay}绿色标出四个闭环测试点。</p>
    <p class="muted">训练损失取最近 200 步平均。验证时给模型看老师采集的画面，比较 64 个重叠片段的预测与示范。模型自己操作时会看到不同画面，所以误差变小不保证能入篮。</p>
    <div class="scroll"><table><thead><tr><th>累计步数</th><th>训练损失</th><th>平移误差</th>
    <th>夹爪方向一致率</th><th style="width:27%">平移误差（短为佳）</th></tr></thead>
    <tbody>{''.join(curve)}</tbody></table></div></section>"""
    links = '<p><a download href="episodes.csv">逐回合记录（CSV）</a>　<a href="comparison.json">实验数据（JSON）</a></p>'
    intro = INTRO
    date = root.name.removeprefix("budget-")
    if len(date) == 8 and date.isdigit() and (root.parent/f"study-{date}"/"index.html").is_file():
        nav = f'<p><a href="../study-{date}/index.html">查看完整学习报告 · 从示范、续训到闭环回放 ↗</a></p>'
        intro = intro.replace("<h1>", nav+"<h1>", 1)
    summary.write_report(root, payload, "SmolVLA 训练步数对照", intro, takeaway(payload)+NOTES+links, details, CHARTS)
    with (root/"episodes.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["模型", "训练步数", "条件", "摆位编号", "首次入篮", "保持后稳定", "命中时指令张开",
                         "动作数", "观察数", "抬升峰值厘米", "末帧距篮心厘米", "录像相对路径"])
        for group, entry in payload.items():
            for test, rows in entry["tests"].items():
                for row in rows:
                    row.pop("series")
                    writer.writerow([group, STEPS[group], summary.TESTS[test], row["index"], row["success"],
                                     row.get("stable"), row.get("open_at_hit"), row["steps"], row["requests"],
                                     round(row["max_lift_m"]*100, 3), round(row["final_xy_error_m"]*100, 3),
                                     f'score/{group}/{test}/ep_{row["index"]:03d}/rollout.mp4'])
    (root/"comparison.json").write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2)+"\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--previous", type=Path, required=True)
    args = cli.parse_args()
    render(args.root, args.previous)
