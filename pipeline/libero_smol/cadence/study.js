"use strict";
const by=id=>document.getElementById(id);
const data=JSON.parse(by("evidence").textContent),rows=data.rows;
const larger=data.samples12.concat(data.baseline12);
const contactRows=[...rows,...data.repeat,...larger].filter(x=>x.physical);
const labels={h32:"32 步",once:"多看一次",h16:"16 步",h8:"8 步",h4:"4 步"};
const names={r2:"第二轮",r4:"第四轮"};
const layouts={original:"原摆位",new1:"新摆位 A",new2:"新摆位 B"};
const types={keep:"历史原动作",fresh:"新观测＋新噪声",fixed:"新观测＋旧噪声",noise:"旧观测＋新噪声"};
const modes=Object.keys(labels),models=Object.keys(names),where=Object.keys(layouts);
const idOf=r=>r.model+"-"+r.mode;
const valueOf=r=>names[r.model]+" · "+labels[r.mode];
const flag=r=>r.hit?"入篮":"未入篮";
const score=xs=>xs.filter(x=>x.hit).length;
const percent=(n,d)=>d?(100*n/d).toFixed(1)+"%":"—";
const sum=xs=>xs.reduce((n,v)=>n+v,0);
const fmt=n=>n.toLocaleString("zh-CN");
const dec=n=>n.toFixed(1);
function button(parent,text,action,cls=""){
 const b=document.createElement("button");b.type="button";b.textContent=text;b.className=cls;
 b.onclick=()=>action(b);parent.append(b);return b
}
function pressed(b){
 for(const node of b.parentElement.querySelectorAll("button"))node.setAttribute("aria-pressed",String(node===b))
}
function option(parent,txt,value){const o=document.createElement("option");o.textContent=txt;o.value=value;parent.append(o)}
function filter(model,mode,sets){return rows.filter(r=>r.model===model&&r.mode===mode&&sets.includes(r.layout))}
function passed(x,k){
 if(!x)return null;
 if(k==="hit"||!x.hit)return x.hit;
 if(k==="stable")return x.stable;
 return x.physical?.[k].released??null
}
function compare(model,mode,sets,criterion="hit"){
 const done=r=>passed(r,criterion)!==null;
 const a=filter(model,"h32",sets).filter(done),b=filter(model,mode,sets).filter(done);
 const pairs=b.map(r=>[a.find(o=>r.index===o.index&&r.layout===o.layout),r]).filter(([x])=>x);
 const won=x=>passed(x,criterion);
 const gained=pairs.filter(([x,y])=>!won(x)&&won(y)),lost=pairs.filter(([x,y])=>won(x)&&!won(y));
 return {gained,lost,n:pairs.length,delta:gained.length-lost.length}
}
function delta(n){return (n>0?"+":"")+n}
function dates(){
 by("stamp").textContent="更新于 "+data.stamp+"　·　主测 "+rows.length+" / 308　·　换种子 "+data.repeat.length+" / 224　·　12 组采样 "+larger.length+" / "+(data.baseline12.length?168:84);
 let denominator=28;
 const done=rows.length===308;
 let info=done?"14 个原摆位与 28 个新摆位已完成。":"正在实测。只展示已结束且通过核对的回合。";
 for(const k of models){
  const plan=data.plans[k]; if(!plan)continue;
  const mode=plan.at(-1),sets=where.slice(1);
  const a=filter(k,"h32",sets),b=filter(k,mode,sets);
  if(a.length===28&&b.length===28)info+=" "+names[k]+"新摆位从 32 步 "+score(a)+"/28 变为 "+labels[mode]+" "+score(b)+"/28。";
  else info+=" "+names[k]+"已选定 "+labels[mode]+"与 32 步、多看一次在新摆位复核。"
 }
 if(done&&models.every(m=>data.plans[m]?.at(-1)==="h4")){
  const xs=(m,k)=>filter(m,k,where.slice(1)),count=(m,k)=>score(xs(m,k));
  const base=count("r4","h32"),newer=count("r4","h4"),second=count("r2","h4");
  const best=xs("r4","h4");
  const stable=best.filter(x=>x.stable).length;
  info="在 28 个新摆位、推理种子 42 下，第四轮从每 32 步观察改为搬运段每 4 步观察，首次入篮"+(newer>base?"多了 "+(newer-base)+" 次":newer<base?"少了 "+(base-newer)+" 次":"次数不变")+"。"+newer+" 次入篮中，立即保持后仍稳定的有 "+stable+" 次。";
  const head=by("headline");head.hidden=false;
  let cards=[["第四轮 · 32 步",base],["第四轮 · 4 步",newer],["第二轮 · 4 步",second]];
  if(data.repeat.length===224){
   const all=rows.concat(data.repeat).filter(r=>r.layout!=="original");
   const seeds=[42,...data.seeds];
   const value=(seed,m,k)=>score(all.filter(r=>(r.seed||42)===seed&&r.model===m&&r.mode===k));
   const improved=sum(models.map(m=>seeds.filter(s=>value(s,m,"h4")>value(s,m,"h32")).length));
   const above=seeds.filter(s=>value(s,"r4","h4")>14).length;
   const wins=seeds.filter(s=>value(s,"r4","h4")>value(s,"r2","h4")).length;
   cards=seeds.map(s=>["第四轮 · 4 步 · 种子 "+s,value(s,"r4","h4")]);
   info="两份权重各测 3 组推理种子。固定权重，把搬运段从 32 步改为 4 步，6 组对照中有 "+improved+" 组多放进了盒子。固定 4 步，第四轮在 "+wins+" / 3 组种子上超过第二轮。下方是第四轮每次平均 4 组动作的成绩，"+above+" / 3 组超过 50%。";
   if(data.samples12.length===84){
    const over=seeds.filter(s=>score(data.samples12.filter(x=>x.seed===s))>14).length;
    denominator=84;
    const total=m=>score(all.filter(r=>r.model===m&&r.mode==="h4"));
    cards=[["第二轮 · 平均 4 组",total("r2")],["第四轮 · 平均 4 组",total("r4")],["第四轮 · 平均 12 组",score(data.samples12)]];
    info="固定权重，把搬运段从 32 步缩短到 4 步，"+improved+" / 6 组对照增加了入篮次数。第四轮采用 4 步周期，平均 4 组动作时有 "+above+" / 3 个种子超过 50%，平均 12 组时有 "+over+" / 3 个种子超过 50%。下表重复测试同一批 28 个摆位。第二轮未测 12 组，无法据此判断续训的增益。";
    if(data.baseline12.length===84){
     denominator=84;
     const pairs=seeds.map(s=>[data.baseline12,data.samples12].map(xs=>score(xs.filter(r=>r.seed===s))));
     const win12=pairs.filter(([a,b])=>b>a).length;
     cards=[4,12].flatMap(n=>models.map(m=>[names[m]+" · 平均 "+n+" 组",score((n===4?all:larger).filter(r=>r.model===m&&r.mode==="h4"))]));
     info="同一模型把搬运段从 32 步改为 4 步，6 组对照有 "+improved+" 组增加了入篮次数。固定 4 步，第四轮超过第二轮的种子数为 "+wins+" / 3（平均 4 组）和 "+win12+" / 3（平均 12 组）。下方按 28 个摆位 × 3 个种子汇总首次入篮，同一批摆位重复测了三次。"
    }
   }
  }
  head.innerHTML=cards.map(([n,v])=>"<div>"+n+"<b>"+v+" / "+denominator+"　"+percent(v,denominator)+"</b></div>").join("")
 }
 by("lead").textContent=info
}
function schedule(mode){
 const seq=data.schedules[mode].filter(x=>x>=96&&x<160);
 let html='<div class="strip">';
 seq.forEach((t,j)=>{
  const end=seq[j+1]||160;
  html+='<div title="第 '+(t+1)+'–'+end+' 步" class="'+(t<=132&&132<end?"active":"")+'" style="width:'+((end-t)/64*100)+'%">'+t+'</div>'
 });
 by("calendar").innerHTML=html+'</div><div class="scale"><span>第 96 步末</span><span>第 128 步末</span><span>160</span></div>';
 const last=seq.filter(t=>t<=132).at(-1);
 by("clock-tip").textContent="橙色动作块覆盖第 133 步。"+labels[mode]+"的计划在第 "+last+" 步后获取该块的画面，松爪动作若在第 133 步出现，就是块内第 "+(133-last)+" 条指令。这个时段一共观察 "+seq.length+" 次。"+(last===132?"刚看完最新画面就执行。":"仍要执行第 128 步结束时做出的预测。")
}
for(const key of modes)button(by("periods"),labels[key],b=>{pressed(b);schedule(key)});
by("periods").firstChild.click();
let activeLayout="original";
by("criterion").onchange=()=>grid(activeLayout);
function grid(layout){
 activeLayout=layout;
 const metric=by("criterion").value,win=r=>passed(r,metric);
 const host=by("results");host.replaceChildren();
 const subset=rows.filter(x=>x.layout===layout);
 by("scope").textContent=layout==="original"?"先按同一套重置方法复测每 32 步观察的对照，再比较另外四种计划。每个起点只算一次。":"每个模型先锁定一种缩短周期，再用新位置比较。两批偏移独立产生，每一批 14 个背景。";
 by("n-info").textContent=layouts[layout]+"　"+subset.length+" / "+(layout==="original"?140:84)+" 回合";
 if(!subset.length)host.textContent="复核数据尚未返回。";
 for(const model of models){
  const selected=subset.filter(r=>r.model===model);if(!selected.length)continue;
  const h=document.createElement("h3");h.textContent=names[model]+(model==="r2"?" · 原始示范和受扰纠偏":" · 保留第二轮权重，加入 10% 接管窗口续训");host.append(h);
  const wrap=document.createElement("div");wrap.className="scroll";
  const table=document.createElement("table");table.className="matrix";wrap.append(table);host.append(wrap);
  table.innerHTML="<thead><tr><th>观察计划</th><th>达标 / 已测</th><th>新增 / 失去</th><th>每回合观察</th>"+data.indices.map(i=>"<th>"+i+"</th>").join("")+"</tr></thead>";
  const body=table.createTBody();
  for(const mode of (layout==="original"?modes:data.plans[model])){
   const trials=selected.filter(x=>x.mode===mode);
   const cmp=compare(model,mode,[layout],metric),valid=trials.filter(r=>win(r)!==null);
   const tr=body.insertRow();
   tr.innerHTML="<th>"+labels[mode]+"</th><td>"+(valid.length?valid.filter(win).length+" / "+valid.length:"—")+"</td><td>"+
    (mode==="h32"||!cmp.n?"—":cmp.gained.length+" / "+cmp.lost.length)+"</td><td>"+
    (trials.length?dec(sum(trials.map(x=>x.requests.length))/trials.length):"—")+"</td>";
   for(const index of data.indices){
    const r=trials.find(x=>x.index===index),cell=tr.insertCell();
    const ok=win(r);
    const b=button(cell,ok===null?"·":ok?"✓":r.hit?"!":r.lift?"↑":"–",()=>{
     const others=available(layout,index).filter(x=>x.model===model&&x.mode!=="h32");
     choose(layout,index,model+"-h32",mode==="h32"?idOf(others.at(-1)||r):idOf(r));jumpToLab()
    },ok===null?"waiting":ok?"good":r.hit?"short":r.lift?"near":"low");
    b.disabled=!r;b.title=names[model]+" · "+labels[mode]+" · 初态 "+index+" · "+(ok===null?"待测":ok?"达标":r.hit?"曾入篮，未满足补充条件":flag(r));
    b.setAttribute("aria-label",b.title)
   }
  }
 }
 const messages=[];
 for(const model of models){
  const x=compare(model,"once",[layout],metric);
  if(!x.n)continue;
  const mode=data.plans[model]?.at(-1),y=compare(model,mode,[layout],metric);
  messages.push(names[model]+"多看一次，"+x.n+" 对中新增 "+x.gained.length+" 次、失去 "+x.lost.length+" 次。"+
   (y.n?"改为每 "+labels[mode]+"观察，"+y.n+" 对中新增 "+y.gained.length+" 次、失去 "+y.lost.length+" 次。":""))
 }
 by("contrast").textContent=messages.join(" ")||"等同一起点的两种计划都完成后，再比较多看一次的结果。"
}
for(const key of where)button(by("groups"),layouts[key],b=>{pressed(b);grid(key)});
function available(layout,index,seed=42){
 const pool=seed===42?rows:data.repeat.filter(x=>x.seed===seed);
 return pool.filter(x=>x.layout===layout&&x.index===index).sort((a,b)=>
  models.indexOf(a.model)-models.indexOf(b.model)||modes.indexOf(a.mode)-modes.indexOf(b.mode))
}
let pair,master,moving=false,generation=0;
const seek=by("seek"),vids=[by("a"),by("b")],hz=20;
function pause(){
 generation++;moving=false;vids.forEach(v=>v.pause());by("play").textContent="同步播放"
}
function paint(frame){
 by("frame").textContent="第 "+frame+" 步 · "+(frame/hz).toFixed(2)+" 秒";
 seek.value=frame;
 pair.forEach((r,i)=>{
  const id=vids[i].id,t=Math.min(frame,r.path.length),x=460*t/seek.max;
  const line=by(id+"-chart").querySelector("line");line.setAttribute("x1",x);line.setAttribute("x2",x);
  if(!t){by(id+"-obs").textContent="初始观测　·　等待执行第一步";return}
  const [h,d,c,w]=r.path[t-1],q=r.requests.filter(v=>v<t).at(-1);
  by(id+"-obs").innerHTML='<b class="teal">抬升 '+dec(h)+' cm</b>　<b class="orange">距篮心 '+dec(d)+' cm</b>　夹指间距 '+dec(w)+' mm<br>第 '+t+' 步　·　'+(c<0?"松爪":c>0?"合爪":"中性")+' '+c.toFixed(3)+'　·　'+(r.mode==="noise"&&q===132?"重采样，仍看第 128 步":'用第 '+q+' 步末画面')
  if(r.contacts){
   const [grip,basket]=r.contacts[t-1];
   by(id+"-obs").innerHTML+="<br>"+(grip?"接触夹爪":"未接触夹爪")+"　·　"+(basket?"接触篮子":"未接触篮子")
  }
 })
}
function seekFrame(t){
 pause();t=Math.min(+seek.max,Math.max(0,t));paint(t);
 vids.forEach((v,i)=>{v.currentTime=(Math.min(t,pair[i].path.length)+.12)/hz})
}
function tick(g){
 if(g!==generation||!moving)return;
 const t=master.currentTime;paint(Math.min(+seek.max,Math.floor(t*hz)));
 if(master.ended){seekFrame(+seek.max);return}
 vids.forEach(v=>{if(v!==master&&!v.ended&&!v.seeking&&Math.abs(v.currentTime-t)>.07&&t<v.duration)v.currentTime=t});
 requestAnimationFrame(()=>tick(g))
}
by("play").onclick=async()=>{
 if(moving){pause();return}
 if(+seek.value===+seek.max)seekFrame(0);
 const g=++generation;moving=true;by("play").textContent="暂停";
 try{
  await Promise.all(vids.map((v,i)=>+seek.value<pair[i].path.length?v.play():null));
  tick(g)
 }catch(e){if(g===generation){pause();by("warning").textContent="播放失败，请检查本地录像是否可读。"}}
};
by("speed").onchange=()=>vids.forEach(v=>v.playbackRate=Number(by("speed").value));
by("reset").onclick=()=>seekFrame(0);seek.oninput=()=>seekFrame(+seek.value);
by("back").onclick=()=>seekFrame(+seek.value-1);
by("forward").onclick=()=>seekFrame(+seek.value+1);
document.addEventListener("visibilitychange",()=>{if(document.hidden)pause()});
function chart(r){
 const lines=[0,1].map(col=>r.path.map((v,i)=>((i+1)*460/seek.max).toFixed(1)+","+(99-v[col]*1.98).toFixed(1)).join(" "));
 return '<svg viewBox="0 0 460 116" aria-label="抬升与水平距离随时间的变化">'+
  '<path d="M0 99H460 M0 59.4H460 M0 19.8H460" stroke="#d0dad2" stroke-dasharray="4 4"/>'+
  lines.map((pts,i)=>'<polyline points="'+pts+'" stroke="'+(i?"#b95a20":"#07856e")+'" stroke-width="2.4" fill="none"/>').join("")+
  r.requests.map(t=>'<rect x="'+460*t/seek.max+'" y="105" width="2.6" height="9" fill="#748982"/>').join("")+
  '<line y1="1" y2="115" stroke="#132d2b" stroke-width="2"/></svg>'
}
function jumpToLab(){by("lab").scrollIntoView({block:"start"})}
let blockRecord;
function blockMenu(){
 blockRecord=pair[+by("side").value];
 by("blocks").hidden=!blockRecord.grips;by("old-block").hidden=!!blockRecord.grips;
 if(!blockRecord.grips)return;
 const menu=by("moment"),r=blockRecord;
 menu.replaceChildren();
 r.requests.forEach((t,i)=>option(menu,"第 "+t+" 步末",i));
 menu.value=Math.max(0,r.requests.indexOf(r.requests.includes(112)?112:128));
 by("block-step").value=13;
 by("block-which").textContent=(r.title||valueOf(r))+" · "+layouts[r.layout]+" "+r.index+" · 种子 "+(r.seed||42)+" · 平均 "+r.samples+" 组";
 renderBlock()
}
function renderBlock(){
 const r=blockRecord,j=+by("moment").value,t=r.requests[j],kept=(r.requests[j+1]??r.path.length)-t;
 const item=+by("block-step").value-1;
 const forecast=r.grips[j],actual=r.path.slice(t,t+32).map(x=>x[2]),frame=t+item+1;
 const host=by("strips");host.replaceChildren();
 for(const [k,row] of [forecast,actual].entries()){
  const el=document.createElement("div");el.className="steps";el.innerHTML="<span>"+(k?"执行":"预测")+"</span>";
  for(let i=0;i<32;i++){
   const v=row[i],mark=document.createElement("i");
   mark.className=(v>0?"close":v<0?"open":"")+(i<kept&&!k?" used":"")+(i===item?" current":"");
   mark.title="第 "+(t+i+1)+" 步 · "+(v===undefined?"已结束":v.toFixed(4));
   mark.onclick=()=>{by("block-step").value=i+1;renderBlock()};el.append(mark)
  }
  host.append(el)
 }
 const desc=v=>(v<0?"松爪 ":v>0?"合爪 ":"中性 ")+v.toFixed(3);
 const src=r.requests.filter(x=>x<frame).at(-1);
 const prompt="这块用了前 "+kept+" 步。第 "+(item+1)+" 格对应第 "+frame+" 步。原计划是"+desc(forecast[item])+"。";
 const note=item>=actual.length?"此时回合已结束。":item<kept?"实际采用了这条指令。":
  "实际用的是第 "+src+" 步末的预测，执行了"+desc(actual[item])+"。"+(forecast[item]*actual[item]<0?"开合方向反转了。":"");
 by("block-text").textContent=prompt+note;
 by("see-frame").disabled=item>=actual.length;
 by("see-frame").onclick=()=>{seekFrame(frame);jumpToLab()}
}
by("side").onchange=blockMenu;by("moment").onchange=renderBlock;by("block-step").oninput=renderBlock;
by("example-block").onclick=()=>{by("side").value=1;defaultChoice();by("forecast").scrollIntoView()};
function display(left,right,info,historic=false){
 pause();pair=[left,right];by("context").textContent=info;by("warning").textContent="";
 by("study-note").textContent="点题目会切到对应的第四轮录像，左侧每 32 步观察，右侧在搬运段每 4 步观察。";
 for(const btn of by("lessons").children)btn.setAttribute("aria-pressed","false");
 const marks=by("marks");marks.replaceChildren();
 master=vids[left.path.length>=right.path.length?0:1];seek.max=Math.max(...pair.map(x=>x.path.length));
 for(const [i,r] of pair.entries()){
  const v=vids[i],id=v.id;v.src=r.movie;v.currentTime=.006;v.playbackRate=Number(by("speed").value);
  v.onerror=()=>{pause();by("warning").textContent="找不到录像，请保留本机实验目录与视频的相对位置。"};
  by(id+"-name").textContent=r.title?r.title+"　·　截至 "+r.path.length+" 步":(historic?types[r.mode]:r.samplingLabel||valueOf(r))+"　·　"+flag(r)+"　"+r.path.length+" 步";
  by(id+"-chart").innerHTML=chart(r)
 }
 paint(0);blockMenu();
 const mark=(txt,t)=>button(marks,txt+" · "+t,()=>seekFrame(t));
 const diff=left.path.findIndex((r,i)=>right.path[i]&&r.some((v,k)=>v!==right.path[i][k]));
 if(diff>=0)mark("首次读数不同",diff+1);
 for(const t of [96,100,128,132,133,160])if(t<=seek.max)mark(t===133?"看指令":"定位",t);
 pair.forEach((r,i)=>{
  const side=(i?"右":"左")+"侧";
  if(r.opened)mark(side+"松爪指令",r.opened);
  if(r.out)mark(side+"无接触",r.out);
  if(r.again)mark(side+"再次接触",r.again)
 });
 mark("结束",Number(seek.max))
 const contact=by("contact-links");contact.replaceChildren();
 for(const [i,r] of pair.entries())if(r.physical&&!r.title){
  button(contact,"检查"+(i?"右":"左")+"侧入篮后是否放开",()=>{
   const selector=by("touch-choice");
   const k=contactRows.findIndex(x=>x.movie===r.movie);
   if(k<0)return;
   pause();selector.selectedIndex=k;selector.onchange();by("touch").scrollIntoView()
  })
 }
 contact.hidden=!contact.children.length
}
function choose(layout,index,a,b,seed=42){
 by("sampling").value=seed;
 by("layout").replaceChildren();
 const pool=seed===42?rows:data.repeat.filter(x=>x.seed===seed);
 for(const k of where)if(pool.some(x=>x.layout===k))option(by("layout"),layouts[k],k);
 if(!pool.some(r=>r.layout===layout))layout=by("layout").value;
 by("layout").value=layout;by("index").replaceChildren();
 for(const i of data.indices)if(available(layout,i,seed).length)option(by("index"),i,i);
 if(!available(layout,index,seed).length)index=+by("index").value;
 by("index").value=index;
 const xs=available(layout,index,seed);
 for(const id of ["left","right"]){
  by(id).replaceChildren();for(const item of xs)option(by(id),valueOf(item),idOf(item))
 }
 const l=xs.find(x=>idOf(x)===a)||xs[0],r=xs.find(x=>idOf(x)===b)||xs.at(-1);
 by("left").value=idOf(l);by("right").value=idOf(r);
 const pos=l.position;
 const msg=layout==="original"?"统一清零后重新执行。":"盒子沿 X、Y 轴平移 "+pos[0]+"、"+pos[1]+" 毫米，篮子平移 "+pos[2]+"、"+pos[3]+" 毫米。";
 display(l,r,(seed===42?"主测":"补测")+"种子 "+seed+"　·　"+layouts[layout]+" "+index+"　·　"+msg+(l.model===r.model?"两侧使用相同权重。":"两侧模型不同，不能单独归因于观察频率。"))
}
option(by("sampling"),"42 · 主测","42");
for(const s of data.seeds)if(data.repeat.some(x=>x.seed===s))option(by("sampling"),s+" · 补测",s);
by("sampling-label").hidden=!data.repeat.length;
for(const id of ["sampling","layout","index","left","right"])by(id).onchange=()=>choose(by("layout").value,+by("index").value,by("left").value,by("right").value,+by("sampling").value||42);
function defaultChoice(){
 const d=rows.find(x=>x.model==="r4"&&x.mode==="h4"&&x.index===41&&x.layout==="original")||rows[0];
 choose(d.layout,d.index,d.model+"-h32",d.model+"-h4")
}
function lessons(){
 const notes=[
  [41,"41 · 走得快就放得准吗？",130,(a,b)=>{
   const distance=r=>dec(r.path[r.opened-1][1]);
   return "第 130 步，左侧离篮心更近，却在这时开始松爪。左侧发出松爪指令的时刻是第 "+a.opened+" 步，距篮心 "+distance(a)+" 厘米。右侧等到第 "+b.opened+" 步，距离缩短到 "+distance(b)+" 厘米。点两侧松爪按钮，观察橙线和夹指间距。"
  }],
  [38,"38 · 入篮时松手了吗？",175,(_,b)=>"看右侧最后一帧。第 "+b.path.length+" 步已命中，夹爪仍在收到合爪指令。下方第 05 节从这一帧继续做了两次实验，看看真正松手要等多久。"],
  [46,"46 · 什么时候就已失手？",96,(a,b)=>"在第一次改变观察计划前，盒子的抬升只有 "+dec(a.path[95][0])+" 厘米。两条轨迹从头到尾的最大抬升分别为 "+dec(Math.max(...a.path.map(x=>x[0])))+"、"+dec(Math.max(...b.path.map(x=>x[0])))+" 厘米。若抓取本身没完成，只在搬运时多观察的作用就有限。"]
 ];
 for(const [i,label,t,note] of notes){
  const find=m=>filter("r4",m,["original"]).find(x=>x.index===i);
  const a=find("h32"),b=find("h4");if(!a||!b)continue;
  button(by("lessons"),label,btn=>{
   choose("original",i,"r4-h32","r4-h4");seekFrame(t);pressed(btn);
   by("study-note").textContent=note(a,b);jumpToLab()
  });
 }
 by("guide").hidden=!by("lessons").children.length
}
function wholePlan(){
 const xs=rows.filter(x=>x.full);
 if(!xs.length)return;
 by("whole").hidden=false;
 const menu=by("whole-which");
 xs.forEach((r,i)=>option(menu,layouts[r.layout]+" "+r.index,i));
 menu.selectedIndex=Math.max(0,xs.findIndex(x=>x.layout==="original"&&x.index===41));
 const note=r=>{
  const t=r.full.path.length-1;
  const state=x=>dec(x.path[t][0])+" 厘米，距篮心 "+dec(x.path[t][1])+" 厘米，"+(x.contacts[t][0]?"仍接触夹爪":"未接触夹爪");
  by("whole-summary").textContent=layouts[r.layout]+" "+r.index+" 的第 "+(t+1)+" 步末，完整执行旧预测，抬升 "+state(r.full)+"。每 4 步更新，抬升 "+state(r)+"。"
 };
 const view=t=>{
  const r=xs[menu.selectedIndex],end=r.full.path.length;
  const left={...r,...r.full,title:"执行第 112 步末的整块预测"};
  const right={...r,title:"继续每 4 步重新预测",path:r.path.slice(0,end),
    requests:r.requests.filter(q=>q<end),contacts:r.contacts.slice(0,end)};
  for(const k of ["opened","out","again"])if(right[k]>end)right[k]=null;
  choose(r.layout,r.index,"r4-h4","r4-h4");
  for(const id of ["left","right"])by(id).selectedIndex=-1;
  display(left,right,"第四轮 · "+layouts[r.layout]+" "+r.index+"　·　从同一份第 112 步末预测出发，只比较接下来的 "+(end-112)+" 步。");
  seekFrame(t);jumpToLab()
 };
 by("whole-watch").onclick=()=>view(112);by("whole-end").onclick=()=>view(144);
 menu.onchange=()=>note(xs[menu.selectedIndex]);menu.onchange();
 const comparable=xs.filter(x=>x.full.path.length===144);
 const nHeld=values=>values.filter(x=>x.contacts[143][0]&&x.path[143][0]>10).length;
 by("whole-counts").textContent="这是根据第 41 号示例提出的事后问题。在第四轮 4 步计划的 42 个摆位中，已执行 "+xs.length+" 条分支。能比较至第 144 步的 "+comparable.length+" 对里，抬升超过 10 厘米且盒子接触夹爪，整块执行有 "+nHeld(comparable.map(r=>r.full))+" 次，持续更新有 "+nHeld(comparable)+" 次。放开夹爪有时正是正确的动作，仍需结合位置与后续入篮结果。"
 const reverse=xs.findIndex(r=>r.layout==="new1"&&r.index===36&&r.full.path.length===144&&nHeld([r.full])&&!nHeld([r]));
 if(reverse>=0)button(by("whole-which").parentElement.parentElement,"看反例 · A 组 36",()=>{
  menu.selectedIndex=reverse;menu.onchange();view(144)
 })
}
by("reset-pair").onclick=defaultChoice;
function historic(){
 const el=by("branch");
 const note=by("reset-note");
 for(const model of models){
  const d=data.resets[model];if(!d)continue;
  const gain=d.fresh.filter(i=>!d.old.includes(i)),loss=d.old.filter(i=>!d.fresh.includes(i));
  const p=document.createElement("div");
  p.textContent=names[model]+"的 32 步对照，历史批次 "+d.old.length+"/14，统一清零后 "+d.fresh.length+"/14。"+
   (gain.length?"新增 "+gain.join("、")+"。":"")+(loss.length?"失去 "+loss.join("、")+"。":"")+
   "有 "+d.changes.filter(x=>x.changed).length+" 个起点的初始读数改变，单指位置差最大为 "+Math.max(...d.changes.map(x=>x.finger)).toFixed(3)+" 毫米。";
  note.append(p)
 }
 note.hidden=!note.children.length;
 if(!data.history.length){el.innerHTML='<p class="tip">正在核对历史输入和分支回放，完整案例将在复核后加入。</p>';return}
 const box=document.createElement("div");box.className="scroll";
 const tb=document.createElement("table");tb.innerHTML='<thead><tr><th>历史案例</th><th>旧观测＋旧噪声</th><th>新观测＋新噪声</th><th>新观测＋旧噪声</th><th>旧观测＋新噪声</th></tr></thead>';
 const body=tb.createTBody();
 for(const h of data.history){
  const tr=body.insertRow();tr.insertCell().textContent=names[h.model]+" "+h.index;
  for(const mode of Object.keys(types)){
   const r=h.cases[mode];
   button(tr.insertCell(),flag(r)+(r.contacts?" · "+(r.opened||"—")+" → "+(r.out||"—"):""),()=>{
    const right=mode==="keep"?"fresh":mode;
    const which=names[h.model]+"　·　历史初态 "+h.index;
    choose("original",h.index,h.model+"-h32",h.model+"-once");
    for(const key of ["left","right"])by(key).selectedIndex=-1;
    display({...h.cases.keep,mode:"keep"},{...h.cases[right],mode:right},
            which+"　·　前 132 步完全相同。上方菜单可切回统一重置的主实验。",true);
    seekFrame(132);jumpToLab()
   },r.hit?"good":"near")
  }
 }
 box.append(tb);el.append(box)
 const example=data.history.find(h=>h.model==="r4"&&h.index===37)?.cases;
 if(example?.keep.out&&example.fresh.out){
  const describe=r=>"第 "+r.opened+" 步发出松爪指令，距篮心 "+dec(r.path[r.opened-1][1])+" 厘米，第 "+r.out+" 步才不再接触夹爪";
  const detail=by("grasp-note");detail.hidden=false;
  detail.textContent="看第四轮历史起点 37。原轨迹在"+describe(example.keep)+"。改用新观测和新噪声后，"+describe(example.fresh)+"。"+
   (!example.keep.hit&&!example.fresh.hit?"虽然松得晚了，盒子依然没能入篮。判断这个动作还要看位置。":"")
 }
 const second=data.history.find(h=>h.model==="r2"&&h.index===46)?.cases;
 if(second?.keep.hit&&!second.fresh.hit&&!second.fixed.hit&&second.noise.hit){
  const block=by("grasp-note"),p=document.createElement("p");block.hidden=false;
  p.textContent="再看第二轮历史起点 46。原计划在第 "+second.keep.opened+" 步发出松爪指令。重新看第 132 步的两个分支分别在第 "+second.fresh.opened+"、"+second.fixed.opened+" 步松爪，均失败。用第 128 步的旧观测只换噪声，则在第 "+second.noise.opened+" 步松爪，仍能成功。";
  block.append(p)
 }
}
function evidence(){
 const s=data.stats;
 by("metrics").innerHTML=[[s.steps,"个仿真动作"],[s.decisions,"次计划内预测"],[s.hits,"次入篮"],[s.stable,"次保持稳定"]].map(([n,t])=>'<div><b>'+fmt(n)+'</b>'+t+'</div>').join("");
 by("reproduce").textContent="每条主实验成功轨迹从头重放，"+s.replayed+"/"+s.hits+" 再次入篮，"+s.matched+" 条逐步成功标记相同，盒子位置最大复现偏差为 "+s.maxError+" 毫米。重放后追加 20 步保持指令，最后 10 步持续入篮计为稳定。补充动作和历史分支均不计入主表。";
 by("latency").textContent="其中 "+fmt(s.calls)+" 次需要实际请求模型，其余查询复用了完全相同输入的模型输出。模型推理耗时中位数 "+s.inference+" 毫秒，含转发与排队的往返中位数 "+s.roundtrip+" 毫秒。仿真的每 4 步相当于 200 毫秒，不能直接把仿真中的频率当作真机可用的速度。";
 by("requests").textContent=data.service.map(q=>names[q.model]+"主测 "+fmt(q.main)+" 次、历史分支 "+q.branches+" 次模型请求，全部与训练机记录逐条一致。").join(" ");
 const verified=rows.filter(r=>r.contacts);
 by("requests").textContent+=" 另从初态重放了 "+verified.length+" 个主测回合，复现 "+fmt(sum(verified.map(r=>r.requests.length)))+" 次决策的原始双视角和手臂输入，并逐步核对状态、物体位置与成败标记。";
 let html='<div class="scroll"><table><thead><tr><th>模型</th><th>选定周期</th><th>原摆位</th><th>新摆位 32 步</th><th>新摆位选定周期</th><th>多看一次</th><th>新增 / 失去</th></tr></thead><tbody>';
 for(const model of models){
  const selected=data.plans[model]?.at(-1);
  const show=(mode,sets)=>{const x=filter(model,mode,sets);return x.length===sets.length*14?score(x)+"/"+x.length+" ("+percent(score(x),x.length)+")":"待完成"};
  const sets=where.slice(1),paired=compare(model,selected,sets);
  html+='<tr><th>'+names[model]+'</th><td>'+(labels[selected]||"待锁定")+'</td><td>'+show(selected,["original"])+'</td><td>'+show("h32",sets)+'</td><td>'+show(selected,sets)+'</td><td>'+show("once",sets)+'</td><td>'+(paired.n===28?paired.gained.length+" / "+paired.lost.length:"—")+"</td></tr>"
 }
 by("summary").innerHTML=html+"</tbody></table></div>"
}
function votes(pairs){
 const margins=data.indices.map(i=>sum(pairs.filter(p=>p.index===i).map(p=>Number(p.b)-Number(p.a))));
 return [margins.filter(n=>n>0).length,margins.filter(n=>n<0).length,margins.filter(n=>!n).length]
}
function strength(pos,neg){
 const n=pos+neg;
 let counts=[1];
 for(let i=0;i<n;i++)counts=Array.from({length:i+2},(_,j)=>(counts[j]||0)+(counts[j-1]||0));
 const extreme=sum(counts.filter((v,j)=>Math.abs(j*2-n)>=Math.abs(pos-neg)));
 return [extreme,2**n]
}
function explain(){
 const host=by("interpretation"),sets=where.slice(1);
 by("coin").hidden=true;
 for(const model of models){
  const mode=data.plans[model]?.at(-1);
  if(!mode)continue;
  const cmp=compare(model,mode,sets);
  if(cmp.n!==28)continue;
  const a=filter(model,"h32",sets),b=filter(model,mode,sets);
  const values=b.map(r=>({index:r.index,b:r.hit,a:a.find(x=>x.index===r.index&&x.layout===r.layout).hit}));
  const [pos,neg,even]=votes(values);
  const h=document.createElement("h3");host.append(h);
  h.textContent=names[model]+"，32 步改为 "+labels[mode]+"，首次入篮"+(cmp.delta?"净变化 "+delta(cmp.delta)+" 次":"总次数持平");
  const para=document.createElement("p");host.append(para);
  const cost=r=>dec(sum(r.map(x=>x.requests.length))/r.length);
  const lifted=r=>r.filter(x=>x.lift).length;
  para.textContent="平均每回合观察 "+cost(a)+" → "+cost(b)+" 次。抬升超过 10 厘米 "+lifted(a)+" → "+lifted(b)+" 次。按 14 个背景各合并 A、B 两次，"+pos+" 个改善，"+neg+" 个退步，"+even+" 个持平。";
  if([...a,...b].every(x=>!x.hit||x.physical)){
   const number=(xs,k)=>xs.filter(x=>passed(x,k)).length;
   para.textContent+=" 立即保持且要放开、接触篮子，"+number(a,"hold")+" → "+number(b,"hold")+" 次。先执行当前块的余下动作再保持，"+number(a,"carry")+" → "+number(b,"carry")+" 次。"
  }
  if([...a,...b].every(r=>r.contacts&&r.path.length>=100)){
   by("stages").hidden=false;
   const p=document.createElement("p");by("stage-result").append(p);
   const tally=flag=>{const xs=a.filter(r=>r.raised100===flag),ys=b.filter(r=>r.raised100===flag);
    return xs.length+" 个摆位，32 步计划成功 "+score(xs)+" 次，"+labels[mode]+"计划成功 "+score(ys)+" 次"};
   p.textContent=names[model]+"新摆位，在第 100 步满足条件的有 "+tally(true)+"。未满足条件的有 "+tally(false)+"。"
  }
  const buttons=document.createElement("div");buttons.className="buttons";host.append(buttons);
  for(const [title,list] of [["新增",cmp.gained],["失去",cmp.lost]]){
   for(const [x,y] of list)button(buttons,title+" · "+layouts[y.layout]+" "+y.index,()=>{
    choose(y.layout,y.index,idOf(x),idOf(y));jumpToLab()
   })
  }
  if(model==="r4"&&pos+neg>0){
   const [n,total]=strength(pos,neg);
   by("coin").hidden=false;
   by("sign-example").textContent="第四轮有 "+even+" 个背景打平，其余 "+(pos+neg)+" 个中，"+pos+" 票给 "+labels[mode]+"，"+neg+" 票给 32 步。假设两种计划胜算相等，就像抛 "+(pos+neg)+" 次公平硬币。"+fmt(total)+" 种等可能的排列里，有 "+fmt(n)+" 种至少这么悬殊，约占 "+percent(n,total)+"。单看这组数据，不宜断定换一批场景也能达到相同成功率。"
  }
 }
 const left=filter("r2","h4",sets),right=filter("r4","h4",sets);
 if(left.length===28&&right.length===28){
  const changed=right.filter(r=>r.hit!==left.find(x=>x.layout===r.layout&&x.index===r.index).hit);
  const h=document.createElement("h3");h.textContent="把执行周期固定在 4 步，换权重有何变化？";host.append(h);
  const p=document.createElement("p");host.append(p);
  p.textContent="第二轮与第四轮用相同的 28 个摆位和推理种子。换成第四轮后，新增 "+score(changed)+" 次，失去 "+(changed.length-score(changed))+" 次，净变化 "+delta(score(right)-score(left))+" 次。两轮还同时改变了训练数据、学习率和更新步数，无法只归因于 10% 接管窗口。";
  const buttons=document.createElement("div");buttons.className="buttons";host.append(buttons);
  for(const r of changed)button(buttons,(r.hit?"新增":"失去")+" · "+layouts[r.layout]+" "+r.index,()=>{
   choose(r.layout,r.index,"r2-h4","r4-h4");jumpToLab()
  })
 }
}
dates();by("groups").firstChild.click();lessons();defaultChoice();historic();wholePlan();evidence();explain();
function timeline(){
 const methods=["普通抓放示范","增加 ASPIRE 受扰纠偏","再加入学生出错后的接管示范","从第二轮续训，限制接管窗口比例"];
 const parts=data.training.map((r,i)=>"<tr><th>第 "+(i+1)+" 轮</th><td>"+methods[i]+"</td><td>"+r.n+"</td><td>"+(i===3?"续训 ":"")+fmt(r.steps)+"</td><td>"+r.lr+"</td><td>"+r.successes.length+"/14</td></tr>");
 by("training").innerHTML="<table><thead><tr><th>轮次</th><th>本轮方法</th><th>训练示范</th><th>训练步数</th><th>峰值学习率</th><th>首次入篮</th></tr></thead><tbody>"+parts.join("")+"</tbody></table>";
 const last=data.training.at(-1),s=last.sampling;
 by("windows").textContent="第四轮说的 10% 按训练窗口算。"+last.n+" 条示范中有 "+last.demos+" 条来自接管。训练时抽了 "+fmt(s.total)+" 个起始窗口，其中 "+s.dagger+" 个来自接管，恰好 "+percent(s.dagger,s.total)+"。这些数字描述的是训练数据，闭环时老师不会出现。"
}
timeline();
for(const [folder,file,txt] of [["first","report","01　普通示范怎样训练模型"],["aspire","compare","02　加入受扰纠偏示范"],["dagger","dagger","03　ASPIRE 何时接管"],["continue","continue","04　10% 接管示范续训"]]){
 const a=document.createElement("a");a.href="../smol-"+folder+"-"+data.suffix+"/"+file+".html";a.textContent=txt;by("links").append(a)
}
function afterHit(){
 const primary=rows.filter(r=>r.physical),extraRows=data.repeat.filter(r=>r.physical);
 const amountRows=larger.filter(r=>r.physical);
 const complete=contactRows;
 if(!complete.length)return;
 const keyList=["hold","carry"],elements=keyList.map(by);
 by("touch").hidden=false;
 function recap(complete,total){
  const touching=complete.filter(r=>r.physical.hold.states[0][1]).length;
  const finished=k=>complete.filter(r=>r.physical[k].released).length;
  return "已复盘 "+complete.length+" / "+total+" 条成功轨迹。首次命中时，有 "+touching+" 条的盒子仍与夹爪接触。立即保持后，有 "+finished("hold")+" 条在最后半秒已脱离夹爪并接触篮子。继续执行计划内的余下动作后，有 "+finished("carry")+" 条满足同样条件。"
 }
 by("touch-summary").textContent="主测"+recap(primary,data.stats.hits);
 if(extraRows.length){
  by("touch-repeat").hidden=false;by("touch-repeat").textContent="换种子补测"+recap(extraRows,score(data.repeat))
 }
 if(amountRows.length){
  by("touch-repeat").hidden=false;by("touch-repeat").textContent+=" 12 组采样"+recap(amountRows,score(larger))
 }
 const menu=by("touch-choice");
 complete.forEach((r,i)=>option(menu,valueOf(r)+" · "+layouts[r.layout]+" "+r.index+" · 种子 "+(r.seed||42)+(r.samples===12?" · 12 组采样":"")+(r.physical.hold.states[0][1]?" · 命中时仍接触夹爪":""),i));
 const preferred=complete.findIndex(r=>r.model==="r4"&&r.layout==="original"&&r.mode==="h4"&&r.index===38);
 menu.selectedIndex=Math.max(0,preferred);
 let selected;
 const specific=layout=>complete.findIndex(r=>r.model==="r4"&&r.samples===12&&r.seed===31415&&r.layout===layout&&r.index===45);
 const cases=[
  [preferred,"命中时仍夹着","原摆位 38。立即保持，盒子还碰着夹爪。先执行余下动作再保持，最后半秒已放开并接触篮子。"],
  [specific("new1"),"末帧达标，中间有缺口","种子 31415，平均 12 组，新摆位 A 45。左侧保持到第 11 步时未检测到篮子接触，之后 9 步全部达标。只看最后一帧会漏掉这个区别。"],
  [specific("new2"),"曾经入篮，后来又失去","同一种子和采样数量，换到新摆位 B 45。两种做法都曾在第 170 步通过入篮判定，保持的最后半秒都已不满足。"]
 ].filter(([index])=>index>=0);
 for(const [i,title] of cases)button(by("touch-examples"),title,()=>{
  menu.selectedIndex=i;open();locate(11)
 });
 const label=([hit,hand,basket])=>!hit?"篮外":hand?"夹爪":!basket?"无接触":"✓";
 function locate(step){
  keyList.forEach(k=>{
   const v=by(k),q=selected.physical[k];
   v.pause();v.currentTime=(q.before+q.suffix+step+.15)/hz;note(k)
  });
  for(const track of by("last-ten").querySelectorAll(".last-track")){
   for(const [i,b] of [...track.children].entries())b.setAttribute("aria-pressed",String(i+11===step))
  }
  const details=keyList.map(k=>label(selected.physical[k].states.at(step-21)));
  by("last-note").textContent="定位到保持的第 "+step+" 步。左侧 "+details[0]+"，右侧 "+details[1]+"。"
 }
 function lastTen(){
  const box=by("last-ten");box.replaceChildren();
  by("last-note").textContent="";
  by("touch-case").textContent=cases.find(([i])=>i===menu.selectedIndex)?.[2]||"当前选择的是上方菜单里的成功轨迹。";
  for(const [i,k] of keyList.entries()){
   const q=selected.physical[k],seq=q.states.slice(-10).map(label);
   const col=document.createElement("div"),h=document.createElement("h3"),track=document.createElement("div");
   h.textContent=(i?"用完余下动作":"立即保持")+"　"+seq.filter(x=>x==="✓").length+" / 10 步达标";
   track.className="last-track";
   seq.forEach((text,j)=>{
    const b=button(track,"",()=>locate(j+11),text==="✓"?"pass":"miss");
    b.innerHTML=(j+11)+"<br>"+text;
    b.setAttribute("aria-label",(i?"右侧":"左侧")+"保持第 "+(j+11)+" 步，"+(text==="✓"?"三项达标":text))
   });
   col.append(h,track);box.append(col)
  }
 }
 function note(k){
  const v=by(k),q=selected.physical[k];
  const t=Math.min(q.states.length-1,Math.floor(v.currentTime*hz+.00001)-q.before);
  const out=by(k+"-info");
  if(t<0){out.textContent="首次命中前 "+(-t)+" 步";return}
  const [ok,hand,basket,w,z]=q.states[t];
  out.innerHTML=(t?"命中后第 "+t+" 步":"首次命中")+" · "+(ok?"符合入篮判定":"未满足入篮判定")+"<br>"+
   (hand?"接触夹爪":"已脱离夹爪")+" · "+(basket?"接触篮子":"未接触篮子")+" · 夹指间距 "+dec(w)+" mm"
 }
 function jump(last){
  by("last-note").textContent="";
  for(const b of by("last-ten").querySelectorAll("button"))b.removeAttribute("aria-pressed");
  keyList.forEach(k=>{
   const v=by(k),q=selected.physical[k];v.pause();v.currentTime=(q.before+(last?q.states.length-1:0)+.15)/hz;note(k)
  })
 }
 function open(){
  selected=complete[menu.selectedIndex];const extra=selected.physical.carry.suffix;
  by("carry-head").textContent=extra?"先执行剩下的 "+extra+" 步":"已到动作块末尾，直接保持";
  by("touch-steps").textContent="第 "+selected.path.length+" 步首次命中。每段都可单独拖动。";
  keyList.forEach(k=>{const v=by(k);v.src=selected.physical[k].movie;v.ontimeupdate=()=>note(k);v.onseeked=()=>note(k);v.onplay=pause});
  lastTen();jump(false)
 }
 menu.onchange=open;by("freeze").onclick=()=>jump(false);by("finish").onclick=()=>jump(true);
 by("touch-play").onclick=async()=>{
  jump(false);
  try{await Promise.all(elements.map(v=>v.play()))}
  catch{elements.forEach(v=>v.pause());by("touch-steps").textContent="请检查本地复盘视频是否可读。"}
 };
 vids.forEach(v=>v.onplay=()=>elements.forEach(w=>w.pause()));
 open()
}
afterHit();
function factors(){
 const pool=rows.filter(r=>r.layout!=="original").concat(data.repeat);
 const keys=["r2-h32","r2-h4","r4-h32","r4-h4"];
 const per=seed=>keys.map(k=>{
  const xs=pool.filter(r=>(r.seed||42)===seed&&idOf(r)===k);
  return xs.length===28?score(xs):null
 });
 const show=v=>v===null?"待完成":v+"/28";
 let html="<table><thead><tr><th>推理种子</th><th>第二轮 32 步</th><th>第二轮 4 步</th><th>第四轮 32 步</th><th>第四轮 4 步</th><th>同用 4 步，换成第四轮</th></tr></thead><tbody>";
 const seeds=[42,...data.seeds];
 for(const s of seeds){
  const a=per(s);
  html+="<tr><th>"+s+(s===42?"　主测":"　补测")+"</th>"+a.map(n=>"<td>"+show(n)+"</td>").join("")+"<td>"+(a[3]===null||a[1]===null?"待完成":delta(a[3]-a[1])+" 次")+"</td></tr>"
 }
 if(keys.every(k=>pool.filter(r=>idOf(r)===k).length===84)){
  const totals=keys.map(k=>score(pool.filter(r=>idOf(r)===k)));
  html+="<tr><th>三次合计</th>"+totals.map(v=>"<td>"+v+"/84 ("+percent(v,84)+")</td>").join("")+"<td>"+delta(totals[3]-totals[1])+" 次</td></tr>"
 }
 by("two-by-two").innerHTML=html+"</tbody></table>";
 by("inference").textContent="上表始终按首次入篮计分。每行先在同一份权重下比较 32 步与 4 步，再比较同一执行周期下的两份权重。三行用同样的 28 个摆位，无法当作 84 个独立的新场景。下方可以单看两个新种子，或换一种成功标准。"
 const counts=[];
 for(const examples of [...keys.map(k=>pool.filter(r=>idOf(r)===k)),data.baseline12,data.samples12]){
  if(examples.length!==84)continue;
  const bins=[0,0,0,0];
  for(const layout of where.slice(1))for(const index of data.indices){
   const triple=examples.filter(x=>x.layout===layout&&x.index===index);bins[score(triple)]++
  }
  counts.push("<tr><th>"+valueOf(examples[0])+(examples[0].samples===12?" · 平均 12 组":"")+"</th>"+bins.map(n=>"<td>"+n+"</td>").join("")+"</tr>")
 }
 if(counts.length){
  by("repeatability").hidden=false;
  by("reliability").innerHTML="<table><thead><tr><th>观察计划</th><th>从未成功</th><th>成功 1 次</th><th>成功 2 次</th><th>三次全成功</th></tr></thead><tbody>"+counts.join("")+"</tbody></table>"
 }
}
factors();
function splitPhase(keys,pairs,total){
 const panel=by("phase");
 panel.hidden=true;
 if(pairs.length!==total||keys[0].split("-")[0]!==keys[1].split("-")[0])return;
 const matched=pairs.map(p=>{
  const xs=available(p.layout,p.index,p.seed);
  const [a,b]=keys.map(k=>xs.find(x=>idOf(x)===k));
  if(typeof a.raised100!=="boolean"||a.raised100!==b.raised100)return null;
  return {...p,raised:a.raised100}
 });
 if(matched.includes(null))return;
 let html="<table><thead><tr><th>第 100 步末</th><th>配对数</th><th>32 步达标</th><th>4 步达标</th><th>新增 / 失去</th></tr></thead><tbody>";
 for(const raised of [true,false]){
  const xs=matched.filter(x=>x.raised===raised);
  const count=k=>xs.filter(x=>x[k]).length;
  html+="<tr><th>"+(raised?"已抬高且接触夹爪":"其余回合")+"</th><td>"+xs.length+"</td><td>"+count("a")+"</td><td>"+count("b")+"</td><td>"+xs.filter(p=>!p.a&&p.b).length+" / "+xs.filter(p=>p.a&&!p.b).length+"</td></tr>"
 }
 by("phase-table").innerHTML=html+"</tbody></table>";
 const links=by("phase-links");links.replaceChildren();
 for(const [label,test] of [["新增",p=>!p.a&&p.b],["失去",p=>p.a&&!p.b],["尚未抬到 10 厘米或已无接触",p=>!p.raised&&!p.a&&!p.b]]){
  const p=matched.find(test);
  if(p)button(links,label+" · "+layouts[p.layout]+" "+p.index,()=>{
   choose(p.layout,p.index,...keys,p.seed);seekFrame(100);jumpToLab()
  })
 }
 panel.hidden=false
}
function repeatGrid(){
 const all=data.repeat,metric=by("repeat-criterion").value;
 by("repeat-progress").textContent="单独补测 "+all.length+" / 224 回合。"+
  (all.length?"只看两边都已完成的配对。请选择想比较的问题。":"种子、场景及顺序已经固定，尚无完成的补测。");
 if(!all.length)return;
 by("repeat-content").hidden=false;
 const keys=by("factor").value.split(",");
 const seeds=by("seed-scope").value==="all"?[42,...data.seeds]:data.seeds;
 const naming=k=>{const [m,t]=k.split("-");return names[m]+" · "+labels[t]};
 const table=document.createElement("table");table.className="matrix";
 table.innerHTML='<thead><tr><th>种子 · 摆位</th>'+data.indices.map(i=>"<th>"+i+"</th>").join("")+"</tr></thead>";
 const body=table.createTBody(),pairs=[];
 for(const seed of seeds)for(const layout of where.slice(1)){
  const row=body.insertRow();row.innerHTML="<th>"+seed+" · "+(layout==="new1"?"A":"B")+"</th>";
  for(const i of data.indices){
   const pool=available(layout,i,seed);
   const [a,b]=keys.map(k=>passed(pool.find(x=>idOf(x)===k),metric));
   const ready=a!==null&&b!==null;
   const text=!ready?"·":!a&&b?"＋":a&&!b?"−":a?"✓":"×";
   const btn=button(row.insertCell(),text,()=>{
    choose(layout,i,...keys,seed);jumpToLab()
   },!ready?"waiting":!a&&b?"good":a&&!b?"short":a?"both":"low");
   btn.disabled=!ready;
   btn.title=seed+" · "+layouts[layout]+" "+i+" · "+(ready?(a?"左达标":"左未达标")+(b?"，右达标":"，右未达标"):"待完成");
   btn.setAttribute("aria-label",btn.title);
   if(ready)pairs.push({index:i,seed,layout,a,b})
  }
 }
 by("repeated-pairs").replaceChildren(table);
 let summary="<table><thead><tr><th>推理种子</th><th>左侧　"+naming(keys[0])+"</th><th>右侧　"+naming(keys[1])+"</th><th>新增 / 失去</th><th>净变化</th></tr></thead><tbody>";
 for(const k of [...seeds,null]){
  const xs=pairs.filter(p=>!k||p.seed===k);
  const display=n=>xs.length?n+"/"+xs.length+" ("+percent(n,xs.length)+")":"待完成";
  const a=xs.filter(p=>p.a).length,b=xs.filter(p=>p.b).length;
  summary+="<tr><th>"+(k||"合计")+"</th><td>"+display(a)+"</td><td>"+display(b)+"</td><td>"+
   (xs.length?xs.filter(p=>!p.a&&p.b).length+" / "+xs.filter(p=>p.a&&!p.b).length:"—")+
   "</td><td>"+(xs.length?delta(b-a):"—")+"</td></tr>"
 }
 by("repeat-table").innerHTML=summary+"</tbody></table>";
 const [wins,loss,ties]=votes(pairs);
 const changes=key=>pairs.filter(p=>p.seed===seeds[0]&&pairs.some(q=>q.index===p.index&&q.layout===p.layout&&q.seed!==p.seed&&p[key]!==q[key])).length;
 const total=seeds.length*28;
 splitPhase(keys,pairs,total);
 by("repeat-note").textContent=pairs.length!==total?"本项已有 "+pairs.length+" / "+total+" 对，等全部完成再解释差异。":
  "每个背景合并 "+seeds.length*2+" 次试验，右侧在 "+wins+" 个背景上更好，"+loss+" 个更差，"+ties+" 个持平。只换推理种子，左侧有 "+changes("a")+"/28 个摆位的结果翻转，右侧有 "+changes("b")+"/28 个翻转。"
}
by("repeat-criterion").innerHTML=by("criterion").innerHTML;
by("seed-scope").onchange=by("factor").onchange=by("repeat-criterion").onchange=repeatGrid;
repeatGrid();
function sampleChanges(){
 const choices=[],menu=by("flip-pair");
 const pool=rows.concat(data.repeat),order=[42,...data.seeds];
 for(const b of data.repeat){
  for(const a of pool.filter(x=>order.indexOf(x.seed||42)<order.indexOf(b.seed)&&x.index===b.index&&x.layout===b.layout&&idOf(x)===idOf(b)&&x.hit!==b.hit)){
   option(menu,valueOf(b)+" · "+layouts[b.layout]+" "+b.index+" · "+(a.seed||42)+" → "+b.seed,choices.length);
   choices.push([a,b])
  }
 }
 if(!choices.length)return;
 by("flips").hidden=false;
 by("watch-flip").onclick=()=>{
  const [a,b]=choices[menu.selectedIndex];
  choose(a.layout,a.index,idOf(a),idOf(a),a.seed||42);
  for(const id of ["left","right","sampling"])by(id).selectedIndex=-1;
  const label=r=>({...r,samplingLabel:"种子 "+(r.seed||42)});
  display(label(a),label(b),layouts[b.layout]+" "+b.index+" · "+valueOf(b)+"　·　只换推理种子。上方菜单可切回同一种子对照。");
  jumpToLab()
 }
}
sampleChanges();
function amount(){
 const factor=by("more-factor"),model=factor.value,weights=model==="weights";
 factor.options[1].disabled=factor.options[2].disabled=!data.baseline12.length;
 const original=weights?data.baseline12:[...rows,...data.repeat].filter(r=>r.model===model&&r.mode==="h4"&&r.layout!=="original");
 const right=model==="r2"?data.baseline12:data.samples12;
 const pairs=right.map(b=>[original.find(a=>a.index===b.index&&a.layout===b.layout&&(a.seed||42)===b.seed),b]).filter(([a])=>a);
 const sides=weights?["第二轮","第四轮"]:["4 组","12 组"];
 factor.parentElement.hidden=!data.baseline12.length;
 by("more-progress").textContent="12 组采样已完成第四轮 "+data.samples12.length+" / 84。"+(data.baseline12.length?"第二轮 "+data.baseline12.length+" / 84。当前比较有 "+pairs.length+" 对可用。":"第二轮同条件对照只制定了计划，未运行。以下比较固定第四轮权重。");
 if(!pairs.length)return;
 by("more-content").hidden=false;
 const median=xs=>{const a=xs.slice().sort((a,b)=>a-b);return (a[Math.floor((a.length-1)/2)]+a[Math.floor(a.length/2)])/2};
 let html="<table><thead><tr><th>种子</th><th>"+sides[0]+"入篮</th><th>"+sides[1]+"入篮</th><th>新增 / 失去</th><th>立即保持后放开</th><th>用完余下动作后放开</th></tr></thead><tbody>";
 for(const seed of [42,...data.seeds,null]){
  const matched=pairs.filter(([,b])=>!seed||b.seed===seed),n=matched.length;
  const counts=i=>n?score(matched.map(p=>p[i]))+" / "+n:"待完成";
  const releases=k=>n&&matched.every(p=>p.every(x=>passed(x,k)!==null))?
   [0,1].map(i=>matched.filter(p=>passed(p[i],k)).length).join(" → "):"待完成";
  const diff=n?matched.filter(([a,b])=>!a.hit&&b.hit).length+" / "+matched.filter(([a,b])=>a.hit&&!b.hit).length:"—";
  html+="<tr><th>"+(seed||"合计")+"</th><td>"+counts(0)+"</td><td>"+counts(1)+"</td><td>"+diff+"</td><td>"+releases("hold")+"</td><td>"+releases("carry")+"</td></tr>"
 }
 by("more-table").innerHTML=html+"</tbody></table>";
 const menu=by("more-pair");
 menu.replaceChildren();
 for(const [i,[a,b]] of pairs.entries())option(menu,b.seed+" · "+layouts[b.layout]+" "+b.index+" · "+flag(a)+" → "+flag(b),i);
 menu.selectedIndex=Math.max(0,pairs.findIndex(([a,b])=>a.hit!==b.hit));
 by("more-watch").onclick=()=>{
  const [a,b]=pairs[menu.selectedIndex];
  choose(a.layout,a.index,idOf(a),idOf(a),a.seed||42);
  for(const id of ["left","right"])by(id).selectedIndex=-1;
  const label=x=>({...x,samplingLabel:names[x.model]+" · 平均 "+x.samples+" 组"});
  display(label(a),label(b),"搬运段 4 步 · 种子 "+b.seed+" · "+layouts[b.layout]+" "+b.index+"　·　"+(weights?"两侧都平均 12 组动作，模型权重不同。":"两侧模型相同，改变每次预测的采样组数。"));
  jumpToLab()
 };
 const times=i=>Math.round(median(pairs.flatMap(p=>p[i].inference)));
 const note=by("more-note");
 note.textContent="实际请求的模型推理时间中位数，"+sides[0]+"约 "+times(0)+" 毫秒，"+sides[1]+"约 "+times(1)+" 毫秒。不含传输与排队。";
 const stability=by("more-stability");stability.textContent="";
 const early=by("early-effect");early.hidden=true;
 if(pairs.length===84){
  const base=pairs.filter(([a])=>a.hit).length,extra=pairs.filter(([,b])=>b.hit).length;
  const [win,loss,even]=votes(pairs.map(([a,b])=>({index:a.index,a:a.hit,b:b.hit})));
  note.textContent+=" 每个背景合并 2 个摆位、3 个种子，"+win+" 个背景改善，"+loss+" 个退步，"+even+" 个持平。首次入篮率由 "+percent(base,84)+" 变为 "+percent(extra,84)+"。"
  const quantify=i=>{
   const aligned=new Map();
   for(const pair of pairs){
    const r=pair[i],key=r.layout+"-"+r.index;
    aligned.set(key,(aligned.get(key)||0)+Number(r.hit))
   }
   const ns=[...aligned.values()];
   return sides[i]+"有 "+ns.filter(n=>n===3).length+" 个三次都成功，"+ns.filter(n=>n===1||n===2).length+" 个时成时败，"+ns.filter(n=>!n).length+" 个三次都失败"
  };
  stability.textContent="再看同一摆位的重复性。28 个摆位中，"+quantify(0)+"。"+quantify(1)+"。"
  if(pairs.every(p=>p.every(x=>typeof x.raised100==="boolean"))){
   const carry=i=>pairs.filter(p=>p[i].raised100).length;
   early.hidden=false;
   early.textContent="回到第 100 步末。抬高超过 10 厘米且接触夹爪，"+sides[0]+"有 "+carry(0)+"/84 次，"+sides[1]+"有 "+carry(1)+"/84 次。这里从第一步就允许两条轨迹不同，不能将最后的入篮差异全算在搬运或松爪上。"
  }
 }
}
by("more-factor").onchange=amount;
amount();

function practice(){
 const last=data.training.at(-1),s=last.sampling;
 const selected=filter("r4","h4",where.slice(1));
 if(selected.length!==28||selected.some(x=>x.hit&&!x.physical)){
  by("practice").hidden=true;document.querySelector('a[href="#practice"]').hidden=true;return
 }
 const held=selected.filter(x=>passed(x,"hold")).length,hit=score(selected);
 const quiz=[
  ["训练","第四轮的 10% 是在哪一步控制的？",
   ["正好 10% 的示范文件来自接管","训练时，选取窗口起点的次数中有 10% 来自接管","考试时，老师可以接管 10% 的动作"],1,
   "训练时一共抽了 "+fmt(s.total)+" 个窗口，其中 "+s.dagger+" 个来自老师接管。按示范文件数算则是 "+last.demos+"/"+last.n+"。考试时学生独立操作。","previous","查训练窗口"],
  ["预测","第 112 步末预测的 32 步里，第 13 条对应第 125 步。采用 4 步计划，实际执行第 125 步时用哪次预测？",
   ["第 112 步末","第 120 步末","第 124 步末"],2,
   "第 112 步末的预测只用到第 116 步。之后在 116、120、124 步末各重新预测，所以第 125 步用最新预测的第一条。","forecast","看第 13 格"],
  ["计分","第四轮、4 步周期、平均 4 组动作、种子 42。新摆位有 "+hit+"/28 次首次入篮。要求立即保持，最后半秒持续入篮、已放开且接触篮子，能直接写成 "+hit+"/28 吗？",
   ["不能，首次入篮那一刻可能还没放开","可以，入篮就代表放置已经完成","可以，模型已预测下一步松手就行"],0,
   "同一批录像按这个补充条件只有 "+held+"/28（"+percent(held,28)+"）。判断已放开需要检查实际接触，未来的指令可能还没执行。","touch","看两种保持结果"],
  ["采样","将平均 4 组动作改成平均 12 组，搬运段仍然每 4 步重看。什么发生了变化？",
   ["每次连续执行 12 步","同一份输入各预测 12 套动作，逐项取平均","每个摆位一定重复 12 个回合"],1,
   "采样组数控制一次预测使用多少份噪声。预测长度仍为 32 步，搬运期仍先执行前 4 步。每个新摆位测试三个推理种子。","amount","对比同一份权重"],
  ["归因","假设某组第四轮成功率超过 50%，怎样判断是否与续训有关？",
   ["只和历史批次的 50% 比","直接把超过 50% 的部分记成接管数据的贡献","固定周期与采样数量，按摆位和推理种子对齐两轮结果"],2,
   "先做同条件配对，看新增和失去的次数。即使第四轮更高，也只说明两份权重在这些条件下有差异。想单看接管数据的作用，还要固定训练步数、学习率等设置，只改变接管比例。","replication","复查三组种子"]
 ];
 let current=0;
 const answers=new Array(quiz.length).fill(null);
 function refresh(){
  const done=answers.filter(x=>x!==null).length,correct=answers.filter((x,i)=>x===quiz[i][3]).length;
  by("points").textContent="已答 "+done+" / "+quiz.length+"　·　答对 "+correct+" 题";
  for(const [i,b] of [...by("topics").children].entries()){
   b.textContent=(i+1)+"　"+quiz[i][0]+(answers[i]===null?"":answers[i]===quiz[i][3]?" ✓":" 再想想");
   b.setAttribute("aria-pressed",String(i===current))
  }
  const picked=answers[current],right=quiz[current][3],ok=picked===right;
  for(const [i,b] of [...by("answers").children].entries()){
   b.classList.toggle("miss",picked===i&&!ok);b.setAttribute("aria-pressed",String(picked===i))
  }
  const why=by("reason");why.hidden=picked===null;why.classList.toggle("miss",!ok);
  why.textContent=picked===null?"":(ok?"答对了。":"再想想。")+quiz[current][4];
  by("next").textContent=current+1<quiz.length?"下一题":"回到第一题"
 }
 function open(i){
  current=i;
  const [,question,options,,,anchor,label]=quiz[i];
  by("question").textContent=question;
  by("answers").replaceChildren();
  options.forEach((x,j)=>button(by("answers"),"ABC"[j]+"　"+x,()=>{answers[i]=j;refresh()}));
  by("revisit").href="#"+anchor;by("revisit").textContent=label;
  refresh()
 }
 quiz.forEach((q,i)=>button(by("topics"),q[0],()=>open(i)));
 by("next").onclick=()=>open((current+1)%quiz.length);
 by("again").onclick=()=>{answers.fill(null);open(0)};
 open(0)
}
practice();
