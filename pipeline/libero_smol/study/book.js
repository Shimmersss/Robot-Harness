"use strict";
const $=id=>document.getElementById(id);
const data=JSON.parse($("evidence").textContent), all=data.trials;
const sum=(xs,fn)=>xs.reduce((s,x)=>s+Number(fn(x)),0);
const n=(xs,k="hit")=>sum(xs,r=>r[k]);
const rate=(a,b)=>(100*a/b).toFixed(1)+"%";
const pad=i=>String(i).padStart(2,"0");
const pct=xs=>rate(n(xs),xs.length);
const frac=xs=>n(xs)+" / "+xs.length;
const byKey=(family,m,where="original")=>all.filter(x=>x.family===family&&x.model===m&&x.layout===where);
const old=m=>byKey("rounds",m);
const series=(m,where)=>byKey("series",m,where);
const near=(m,mode,samples=4)=>all.filter(x=>x.family==="cadence"&&x.model===m&&x.mode===mode&&x.samples===samples&&x.layout!=="original");
const spread=xs=>[...new Set(xs)];
const scenarios=["original","shift","lag"];
const columns=["R2","R4"].flatMap(m=>["h32","h4"].map(mode=>near(m,mode))).concat([near("R4","h4",12)]);
const [r232,r24,r432,r44,r412]=columns;
const links=data.sources;
const roundNames=["普通示范","混合纠偏","接管重训","接管续训"];
const labels={h32:"32 步",h16:"16 步",h8:"8 步",h4:"4 步",once:"看一次"};
const source=(i,anchor="")=>"../"+links[i][1]+anchor;
$("block-link").href=source(6,"#forecast");
$("touch-link").href=source(6,"#last-half");
$("quizlink").href=source(6,"#practice");
$("sources").innerHTML=links.map(([title],i)=>{
 const name=pad(i+1)+"　"+title;
 return '<a class="screen" href="'+source(i)+'">'+name+' ↗</a><span class="printed">'+name+'</span>'
}).join("");
function table(id,titles,rows){
 const head="<thead><tr>"+titles.map(x=>"<th>"+x+"</th>").join("")+"</tr></thead>";
 const body=rows.map(cells=>'<tr'+(cells[0]==="合计"?' class="total"':"")+'>'+cells.map((x,i)=>i?"<td>"+x+"</td>":"<th>"+x+"</th>").join("")+"</tr>").join("");
 $(id).innerHTML="<table>"+head+"<tbody>"+body+"</tbody></table>"
}
function bars(id,entries){
 $(id).innerHTML=entries.map(([label,xs,k="hit"])=>{
  const ratio=rate(n(xs,k),xs.length);
  return '<div class="bar"><span>'+label+'</span><i><em style="width:'+ratio+'"></em></i><b>'+n(xs,k)+" / "+xs.length+"　"+ratio+"</b></div>"
 }).join("")
}
function composition(id,entries){
 const total=sum(entries,x=>x[1]);
 $(id).innerHTML='<div class="swatch">'+entries.map(([k,count,color])=>'<div style="width:'+rate(count,total)+';background:'+color+'"></div>').join("")+'</div><div class="key">'+
  entries.map(([name,count,color])=>'<span><i style="background:'+color+'"></i>'+name+"　"+count.toLocaleString("zh-CN")+'</span>').join("")+"</div>"
}
function pairing(a,b){
 const key=r=>[r.layout,r.index,r.seed].join("_");
 const left=new Map(a.map(x=>[key(x),x]));
 const pairs=b.map(x=>[left.get(key(x)),x]);
 if(a.length!==b.length||left.size!==a.length||pairs.some(x=>!x[0]))throw Error("无法按起点配对");
 return pairs
}
function contrast(title,a,b){
 const pairs=pairing(a,b),diff=n(b)-n(a);
 return [title,n(a)+" → "+n(b),sum(pairs,([l,r])=>!l.hit&&r.hit),sum(pairs,([l,r])=>l.hit&&!r.hit),(diff>0?"+":"")+diff+" 次"]
}
function graph(id,sets,lo,hi,format){
 const yy=v=>125-94*(v-lo)/(hi-lo);
 const xx=i=>28+i*88;
 let svg='<svg viewBox="0 0 320 174" role="img" aria-label="'+(id==="mae-plot"?"验证平移误差逐次下降":"变化摆位成功数为 3、4、3、4，受阻为 3、3、3、2")+'">';
 svg+=[31,78,125].map(y=>'<path d="M14 '+y+' H311" stroke="#d1dfda" stroke-width="1"/>').join("");
 for(const [j,[name,values,color]] of sets.entries()){
  svg+='<polyline fill="none" stroke="'+color+'" stroke-width="2.4" points="'+values.map((v,i)=>xx(i)+","+yy(v)).join(" ")+'"/>';
  values.forEach((v,i)=>{
   svg+='<circle cx="'+xx(i)+'" cy="'+yy(v)+'" r="3.8" fill="'+color+'"/><text x="'+xx(i)+'" y="'+(yy(v)+(j?16:-9))+'" text-anchor="middle">'+format(v)+'</text>'
  });
  svg+='<rect x="'+(16+j*123)+'" y="159" width="8" height="8" rx="1" fill="'+color+'"/><text x="'+(30+j*123)+'" y="167">'+name+'</text>'
 }
 ["1,200","5,000","10,000","20,000"].forEach((v,i)=>svg+='<text x="'+xx(i)+'" y="145" text-anchor="middle">'+v+'</text>');
 $(id).innerHTML=svg+"</svg>"
}
function content(){
 bars("front-bars",[["32 步观察 · 平均 4 组",r432],["4 步观察 · 平均 4 组",r44],["4 步观察 · 平均 12 组",r412]]);
 table("round-table",["模型","训练示范","优化步数","平移误差 ↓","首次入篮","成功率"],data.training.map((x,i)=>{
  const m="R"+(i+1),xs=old(m);
  return [m+"　"+roundNames[i],x.n+" 条",i===3?"1,200 + 400":"1,200",data.val[m].xyz_mae.toFixed(4),frac(xs),pct(xs)]
 }));
 const order=old("R1").map(x=>x.index);
 let matrix='<table class="matrix"><thead><tr><th>初态</th>'+order.map(i=>"<th>"+i+"</th>").join("")+"</tr></thead><tbody>";
 for(const m of ["R1","R2","R3","R4"]){
  matrix+="<tr><th>"+m+"</th>"+old(m).map(r=>'<td><button data-round="'+m+'" data-index="'+r.index+'" class="'+(r.hit?"win":"miss")+'" aria-label="'+m+" "+r.index+(r.hit?" 入篮":" 未入篮")+'">'+(r.hit?"●":"·")+"</button></td>").join("")+"</tr>"
 }
 $("round-matrix").innerHTML=matrix+"</tbody></table>";
 const s=data.training[3].sampling;
 composition("windows",[["普通示范",s.original,"#1b6c65"],["受扰纠偏",s.extra,"#6bad94"],["接管",s.dagger,"#bd5c35"]]);
 composition("blend",[["普通",500,"#17685f"],["抓偏复位",150,"#6bb394"],["空抓重试",100,"#dba05f"],["搬运受阻",150,"#4d799f"],["滑落重抓",100,"#a84f30"]]);
 $("blend").insertAdjacentHTML("afterbegin","<h4 style='margin-top:13px'>E 组的 1,000 条示范</h4>");
 table("five-table",["数据组","平移误差 ↓","原始摆位","变化摆位","同位置受阻"],[..."ABCDE"].map((m,i)=>[m+"　"+data.groups[i],data.val[m].xyz_mae.toFixed(4),...scenarios.map(k=>frac(series(m,k)))]));
 const sequence=[..."EFGH"];
 table("budget-table",["累计步数","平移误差 ↓","起点覆盖","原始","变化","受阻"],sequence.map(m=>{
  const coverage=data.coverage[m];
  return [m+"　"+series(m)[0].training.toLocaleString("zh-CN"),data.val[m].xyz_mae.toFixed(4),rate(coverage.observations,coverage.valid),...scenarios.map(k=>frac(series(m,k)))]
 }));
 graph("mae-plot",[["平移误差",sequence.map(m=>data.val[m].xyz_mae),"#116e5d"]],0.036,0.054,x=>x.toFixed(4));
 graph("test-plot",[["无阻力",sequence.map(m=>n(series(m,"shift"))),"#116e5d"],["有阻力",sequence.map(m=>n(series(m,"lag"))),"#ad4c24"]],1.3,4.7,x=>x+"/8");
 $("clockchart").innerHTML=[32,4].map(num=>{
  const times=Array.from({length:64/num},(_,i)=>96+i*num);
  return '<div class="timer"><b>'+num+' 步</b><div style="grid-template-columns:repeat('+times.length+',1fr)">'+times.map(t=>'<span class="'+(t<=132&&t+num>132?"active":"")+'">'+t+'</span>').join("")+'</div></div>'
 }).join("");
 const modes=["h32","once","h16","h8","h4"];
 table("explore-table",["清零后",...modes.map(m=>labels[m])],["R2","R4"].map(m=>[m,...modes.map(k=>frac(byKey("cadence",m).filter(r=>r.mode===k)))]));
 table("seed-table",["推理种子","R2 · 32 步","R2 · 4 步","R4 · 32 步","R4 · 4 步","R4 · 4 步 × 12 组"],[42,31415,27182,null].map(s=>[s||"合计",...columns.map(xs=>frac(xs.filter(x=>!s||x.seed===s)))]));
 table("pairs-table",["固定条件与变化","入篮次数","新增","失去","净变化"],[
  contrast("R2　32 步 → 4 步",r232,r24),contrast("R4　32 步 → 4 步",r432,r44),
  contrast("4 步、4 组　R2 → R4",r24,r44),contrast("R4、4 步　4 组 → 12 组",r44,r412)]);
 $("triples").innerHTML=[[4,r44],[12,r412]].map(([amount,items])=>{
  let cells="";
  for(const layout of ["new1","new2"])for(let i=36;i<=49;i++){
   const a=n(items.filter(r=>r.index===i&&r.layout===layout));
   cells+='<span class="n'+a+'" title="'+data.layouts[layout]+" "+i+'">'+a+"</span>"
  }
  return '<div class="trip"><b>平均 '+amount+' 组</b><div class="tiles">'+cells+"</div></div>"
 }).join("");
 bars("criterion-bars",[["首次入篮",r412],["保持后持续入篮",r412,"stable"],["立即保持后放开并接触篮子",r412,"hold"],["先用完余下动作再保持并放开",r412,"carry"]]);
 table("strict-table",["模型与采样","首次入篮","持续入篮","立即保持放开","用完余量放开"],[r24,r44,r412].map(xs=>[xs[0].model+" · "+xs[0].samples+" 组",...["hit","stable","hold","carry"].map(k=>n(xs,k)+" / 84")]));
 table("inventory",["分组","构成","评测回合"],[
  ["历史四轮","4 个模型 × 14 个初态","56"],["示范组 A 至 E","5 份权重 × (14 + 8 + 8)","150"],
  ["训练组新增 F 至 H","3 个检查点 × 30 个回合","90"],["观察周期","原始 140 + 邻近 168","308"],
  ["推理补测","换种子 224 + 12 组采样 84","308"],["合计","独立记录，不合并评分",all.length]]);
}
content();
const chapters=[...document.querySelectorAll("section[data-name]")];
chapters.forEach((section,i)=>{
 const p=pad(i+1);
 $("chapters").insertAdjacentHTML("beforeend",'<a href="#'+section.id+'"><i>'+p+"</i>"+section.dataset.name+"</a>");
 section.insertAdjacentHTML("beforeend",'<div class="foot"><span>LIBERO　×　SmolVLA　　 奶油奶酪盒入篮　 /　单臂仿真</span><b>'+p+"　/　09</b></div>")
});
function mark(){
 const active=chapters.filter(section=>section.getBoundingClientRect().top<=118).at(-1)||chapters[0];
 for(const a of $("chapters").children)a.classList.toggle("current",a.hash==="#"+active.id)
}
addEventListener("scroll",mark,{passive:true});mark();


const presets={
 lag:["受阻 · 第 138 步","series","resistance",42,"H","H",40,138],
 round:["续训 · 原始 37","rounds","original",42,"R2","R4",37,133],
 demos:["换示范 · 原始 37","series","original",42,"C","D",37,100],
 budget:["训练量 · 原始 47","series","original",42,"E","H",47,122],
 cycle:["重观察 · 原始 41","cadence","original",42,"R4-h32-4","R4-h4-4",41,130],
 more:["多采样 · 邻近 A 36","cadence","new1",42,"R4-h4-4","R4-h4-12",36,100]
};
const keyOf=r=>r.family==="cadence"?[r.model,r.mode,r.samples].join("-"):r.model;
function describe(r){
 if(r.family==="rounds")return r.model+" · "+roundNames[Number(r.model[1])-1];
 if(r.family==="cadence")return r.model+" · "+labels[r.mode]+" · 平均 "+r.samples+" 组";
 return r.model+" · "+(r.model<="E"?data.groups["ABCDE".indexOf(r.model)]:r.training.toLocaleString("zh-CN")+" 步")
}
function options(id,items,pick){
 const sel=$(id);
 sel.replaceChildren();
 for(const [k,name] of items)sel.add(new Option(name,k));
 if(items.some(x=>String(x[0])===String(pick)))sel.value=String(pick);
 sel.disabled=items.length<2
}
function btn(parent,text,fn,style=""){
 const b=document.createElement("button");b.textContent=text;b.onclick=fn;b.className=style;
 parent.append(b);return b
}
const videos=[$("a"),$("b")];
let current=[],matched=[],active=40,running=false,generation=0;
function stop(){
 running=false;generation++;
 videos.forEach(v=>v.pause());$("play").textContent="同步播放"
}
function clock(t){
 const f=Math.min(+t,+$("seek").max);
 $("time").textContent="第 "+f+" 步 · "+(f/20).toFixed(2)+" 秒";
 $("seek").value=f;
 current.forEach((r,i)=>{
  const step=Math.min(f,r.path.length),o=$(i?"bo":"ao");
  if(!step){o.textContent="初始观测，尚未执行动作。";return}
  const [z,d,a]=r.path[step-1],obs=r.requests.filter(q=>q<step).at(-1);
  o.textContent="抬升 "+z.toFixed(1)+" cm　距篮心 "+d.toFixed(1)+" cm　"+(a>0?"合爪 ":a<0?"张开 ":"中性 ")+a.toFixed(2)+
   "　·　用第 "+obs+" 步末的画面"+(step===r.path.length?"　·　录像结束":"")
 })
}
function seek(t){
 stop();
 const step=Math.max(0,Math.min(+t,+$("seek").max));
 videos.forEach((v,i)=>{v.currentTime=(Math.min(step,current[i].path.length)+.12)/20});
 clock(step)
}
async function play(){
 if(running){stop();return}
 if(+$("seek").value>=+$("seek").max)seek(0);
 const turn=++generation,master=videos[current[0].path.length>=current[1].path.length?0:1];
 running=true;$("play").textContent="暂停";
 const tick=()=>{
  if(turn!==generation||!running)return;
  const t=master.currentTime;
  for(const v of videos)if(v!==master&&!v.ended&&!v.seeking&&t<v.duration&&Math.abs(v.currentTime-t)>.072)v.currentTime=t;
  clock(Math.floor(t*20+.0001));
  if(master.ended){seek(+$("seek").max);return}
  requestAnimationFrame(tick)
 };
 try{
  await Promise.all(videos.map((v,i)=>+$("seek").value<current[i].path.length?v.play():Promise.resolve()));
  tick()
 }catch(e){if(turn===generation){stop();$("warning").textContent="无法播放，请检查录像目录是否保留在原位。"}}
}
function pick(index,step){
 stop();active=index;
 current=matched.find(pair=>pair[0].index===index)||matched[0];active=current[0].index;
 $("warning").textContent="";
 $("seek").max=Math.max(...current.map(r=>r.path.length));
 for(const b of $("pickgrid").querySelectorAll("button")){
  b.classList.toggle("picked",+b.dataset.index===active);
  b.setAttribute("aria-pressed",String(+b.dataset.index===active))
 }
 current.forEach((r,i)=>{
  const m=i?"b":"a",v=videos[i];
  $(m+"n").textContent=describe(r)+"　·　"+data.layouts[r.layout]+" "+r.index+"　"+(r.hit?"入篮":"未入篮");
  v.onerror=()=>{$("warning").textContent="未找到本地录像，请保持各实验目录的相对位置。"};
  v.src="../"+r.movie;v.playbackRate=+$("speed").value
 });
 const host=$("jumpsteps");host.replaceChildren();
 for(const t of [0,65,100,125,133,138,160,175])if(t<=+$("seek").max)btn(host,t===0?"开头":"第 "+t+" 步",()=>seek(t));
 btn(host,"结尾",()=>seek(+$("seek").max));
 seek(step)
}
function select(family,layout,seed,left,right,index,t){
 $("family").value=family;
 const pool=all.filter(r=>r.family===family);
 const layouts=spread(pool.map(r=>r.layout)).map(k=>[k,data.layouts[k]+"摆位"]);
 if(family==="series")layouts.push(["resistance","左侧变化 / 右侧受阻"]);
 options("layout",layouts,layout);layout=$("layout").value;
 const change=layout==="resistance";
 const under=pool.filter(r=>r.layout===(change?"shift":layout));
 options("seed",spread(under.map(r=>r.seed)).map(x=>[x,x]),seed);seed=+$("seed").value;
 const rows=under.filter(r=>r.seed===seed);
 const appearances=spread(rows.map(keyOf)).map(key=>[key,describe(rows.find(r=>keyOf(r)===key))]);
 options("left",appearances,left);
 options("right",appearances,appearances.some(([x])=>x===right)?right:appearances.at(-1)[0]);
 const metric=$("metric");
 for(const o of metric.options)o.disabled=family!=="cadence"&&["hold","carry"].includes(o.value);
 if(metric.selectedOptions[0].disabled)metric.value="hit";
 const test=metric.value;
 const l=rows.filter(x=>keyOf(x)===$("left").value).sort((x,y)=>x.index-y.index);
 const r=pool.filter(x=>x.layout===(change?"lag":layout)&&x.seed===seed&&keyOf(x)===$("right").value);
 matched=l.map(x=>[x,r.find(y=>y.index===x.index)]);
 if(!l.length||matched.some(([x,y])=>!y||x[test]==null||y[test]==null))throw Error("缺少有效配对");
 const gain=sum(matched,([x,y])=>!x[test]&&y[test]),loss=sum(matched,([x,y])=>x[test]&&!y[test]);
 $("studio-note").textContent="左侧 "+n(l,test)+"/"+l.length+"，右侧 "+n(r,test)+"/"+r.length+"。新增 "+gain+"，失去 "+loss+"。"+
  (change&&$("left").value!==$("right").value?"两边同时改变了模型和阻力，无法单独归因。":
   family==="rounds"?"原始历史协议，跨回合夹爪累计量可能影响输入。":
   change?"前 103 步动作相同，右侧第 104–118 步的 Y 轴执行量是指令的 55%。":
   family==="cadence"&&l[0].model!==r[0].model?"两边使用不同权重，检查观察周期和采样组数是否也发生了改变。":"两边按相同摆位与种子对齐。");
 const table=document.createElement("table");table.className="matrix";
 const top=table.createTBody().insertRow(),bottom=table.tBodies[0].insertRow();
 for(const [x,y] of matched){
  const h=document.createElement("th");h.textContent=x.index;top.append(h);
  const mark=y[test]?(x[test]?"●":"＋"):(x[test]?"−":"·");
  const b=btn(bottom.insertCell(),mark,()=>pick(x.index,0),y[test]?"win":x[test]?"lost":"miss");
  b.dataset.index=x.index;b.setAttribute("aria-label","初态 "+x.index+"，左侧"+(x[test]?"达标":"未达标")+"，右侧"+(y[test]?"达标":"未达标"))
 }
 $("pickgrid").replaceChildren(table);
 pick(index,t)
}
function refresh(){
 select($("family").value,$("layout").value,+$("seed").value,$("left").value,$("right").value,active,+$("seek").value)
}
function preset(key){
 $("metric").value="hit";select(...presets[key].slice(1));$("studio").scrollIntoView({block:"start"})
}
for(const id of ["family","layout","seed","left","right","metric"])$(id).onchange=refresh;
for(const [k,v] of Object.entries(presets))btn($("examples"),v[0],()=>preset(k));
for(const b of document.querySelectorAll("[data-case]"))b.onclick=()=>preset(b.dataset.case);
for(const b of document.querySelectorAll("[data-round]"))b.onclick=()=>{
 const m=b.dataset.round;
 $("metric").value="hit";
 select("rounds","original",42,m==="R2"?"R1":"R2",m,+b.dataset.index,100);$("studio").scrollIntoView()
};
$("play").onclick=play;$("prev").onclick=()=>seek(+$("seek").value-1);$("next").onclick=()=>seek(+$("seek").value+1);
$("seek").oninput=()=>seek(+$("seek").value);
$("speed").onchange=()=>videos.forEach(v=>v.playbackRate=+$("speed").value);
select(...presets.lag.slice(1));
for(const link of document.querySelectorAll('nav a'))link.addEventListener("click",stop);
addEventListener("pagehide",stop);
document.body.dataset.ready="yes";

