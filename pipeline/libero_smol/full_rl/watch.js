(() => {
  'use strict'
  const $ = id => document.getElementById(id)
  const {data, labels, groups, examples} = JSON.parse($("archive").textContent)
  const names = Object.keys(data)
  const cards = [$("cardA"), $("cardB")]
  const movies = cards.map(c=>c.querySelector('video'))
  const args = new URLSearchParams(location.search)
  const hz = 20
  const clamp = (x, min, max)=>Math.min(max, Math.max(min, x))
  const sec = i=>(i/hz).toFixed(2)
  const atTable = r=>r.released && r.contacts ? [...r.contacts.slice(-10)].filter(c=>parseInt(c,16)&4).length : 0
  const state = r=>atTable(r) ? '判为稳定放手，仍碰桌面' : r.released ? '稳定放手' : r.success ? '命中，未稳定放手' : '未命中'
  const digits = n=>n.toFixed(1)
  let mode, id, items=[], frame=0, last=0, playing=false, request=0, sync=0, isBusy=false
  let secondExample = args.get("ex")==="008" ? "008" : "000"
  const show = (el,visible)=>{if(el) el.hidden=!visible}
  const button = (label,callback) => {
    const btn=document.createElement('button')
    btn.textContent=label
    btn.onclick=callback
    return btn
  }
  const tell = s=>{
    const p=document.createElement("p")
    p.textContent=s
    $("lesson").appendChild(p)
  }
  function guidance(){
    $("lesson").replaceChildren()
    if (mode==='learn'){
      $("tip").textContent='同一监督模型的两次自主采样。摆位不同，先观察抓取过程。'
      tell('把速度调到 ½ 倍，点 A 的「闭爪」，再向后看 1 秒。奶酪被夹起后，腕部视野里包装的位置相对稳定，全景里奶酪逐渐离开桌面。B 也收到了闭爪指令，可以沿曲线检查它抓住了什么。')
      tell('A 在第 '+items[0].steps+' 步首次命中。后面 20 步没有新策略动作。注意最后半秒的奶酪、篮子与夹爪接触情况。这两条都是训练初态，每次决策只采一个动作块，不参与正式评测。')
      const alt=button(secondExample==='000'?'把 B 换成另一次抓取':'把 B 换回第一次抓空',()=>{
        secondExample=secondExample==='000'?'008':'000'
        learn()
      })
      $("lesson").appendChild(alt)
      return
    }
    const [a,b]=items
    if (mode==='push'){
      $("tip").textContent='初态 '+id+' · 第 104 至 118 步，B 的 Y 轴指令保留 55%。此前两侧实际动作相同。'
      tell('先看第 103 步。接下来 15 步，右侧执行的 Y 轴动作减弱。两边其实已算好到第 128 步的相同指令，到这时才重新看图。这项测试没有给物体加真实的力。')
      const d=b.intervention
      if(d){
        tell('第 128 步，两侧机械臂末端相差 '+digits(d.effector_128_mm)+' 毫米，奶酪位置相差 '+digits(d.object_128_mm)+' 毫米。' +
          (d.object_160_mm==null?'':'下一批动作执行完，第 160 步的奶酪位置相差 '+digits(d.object_160_mm)+' 毫米。') +
          '这里用三维位置差。曲线画的是每侧奶酪到自己篮心的水平距离。')
      }
      $("lesson").append(button('干预前一帧 · 5.15 s',()=>seek(103)),button('重新观察 · 6.40 s',()=>seek(128)))
      if(d?.object_160_mm!=null) $("lesson").append(button('观察后 32 步 · 8.00 s',()=>seek(160)))
    }else{
      const group=$("group").value
      $("tip").textContent=groups[group]+' · 初态 '+id+'　'+ (b?'两侧初始观测、推理种子一致，每次决策平均四次采样。':'每次决策平均四次采样。')
      if(group==='lag') tell('这两条轨迹都受过相同的干预。第 104 至 118 步，Y 轴动作保留 55%。想单看干预的影响，请选「减弱同一策略的动作」。')
      if (group!=='original') tell('相对原始摆位，奶酪与篮子在桌面上的平移量分别约为 ('+a.offset[0].join(', ')+') 与 ('+a.offset[1].join(', ')+') 毫米，依次为 X、Y 轴。')
      if(b){
        const close = r=>r.events.find(p=>p[0]==='闭爪')?.[1]
        if(close(a)&&close(b)) tell('首次连续闭爪从 A 的第 '+close(a)+' 步、B 的第 '+close(b)+' 步开始。先看两侧夹指靠近物体的位置，再看开始搬运时物体是否跟上。')
        if(a.success===b.success && a.released===b.released) tell('两边的命中与稳定放手判定相同。可以比较抬起高度、闭爪时刻和到达篮子的用时。')
        else if(a.success===b.success) tell('两边都曾命中，但只有一边稳定放手。跳到「命中」，再看最后一秒，观察包装是否仍和夹爪接触。')
        else tell('这对起点的命中结果不同。最高抬升和腕部画面可以帮助区分抓空、搬运时掉落和放置偏移。单个回合无法说明哪个模型整体更好。')
      }
    }
    for(const [j,d] of items.entries()){
      const note=d.success ? '第 '+d.steps+' 步命中。最后 10 步中，'+
          ['满足任务判定','接触篮子','接触夹爪'].map((k,i)=>k+' '+d.hold.slice(-10).reduce((sum,q)=>sum+q[i],0)+' 步').join('，')+'。'
          : '第 '+d.steps+' 步结束，未命中。'
      tell((j?'B':'A')+' 的最高抬升为 '+digits(d.peak)+' cm。'+note)
      if(atTable(d)){
        tell('复算接触时发现，'+(j?'B':'A')+' 的最后 10 步有 '+atTable(d)+' 步仍碰桌面。请看全景中移动的是篮子还是奶酪。原分数保留，误判分析见报告第 07 节。')
        $("lesson").append(button('命中前 9 步',()=>seek(d.steps-9)),button('核对最后一帧',()=>seek(d.end)))
      }
    }
  }
  function learn(){
    load([examples['009'],examples[secondExample]],['自主采样 · 初态 8','自主采样 · 初态 '+examples[secondExample].index])
  }
  function classroom(){
    if(!$("classroom")) return
    show($("classroom"),mode==='learn')
    if(mode!=='learn') return
    let current
    function select(j,row,btn,jump=true){
      current=row
      for(const b of document.querySelectorAll('.blocks button')) b.setAttribute('aria-pressed',b===btn)
      $("which").textContent=(j?'B':'A')+' · 第 '+(row.start+1)+'–'+row.end+' 步'
      $("decision").textContent='优势 '+(row.adv>0?'+':'')+row.adv.toFixed(4)
      const num=n=>n<0?'('+n.toFixed(4)+')':n.toFixed(4)
      $("math").textContent=num(row.reward)+' + '+num(row.next)+' − '+num(row.value)+' ≈ '+row.adv.toFixed(4)
      const total=row.shown+row.dropped
      const result=(name,pos,shown)=>name+' 标'+(pos?'正':'负')+(total?'，保留 '+shown+' 次':'')
      const choice=total?'每组抽到 '+total+' 次。':'本轮抽样计划没有抽到这个片段。'
      $("chosen").textContent=choice+result('RECAP A',row.positive,row.shown)+'。'+
        (row.positiveB===undefined?'':result('RECAP B',row.positiveB,row.shownB)+'。')
      if(jump) seek(row.start)
    }
    items.forEach((item,j)=>{
      const box=$("block"+j)
      const title=document.createElement('h3')
      title.textContent=(j?'B':'A')+'　'+state(item)
      box.replaceChildren(title)
      item.lessons.forEach(row=>{
        const btn=button((row.start+1)+'–'+row.end+' 步',()=>select(j,row,btn))
        const label=document.createElement('span')
        label.textContent=row.positive?'正':'负'
        btn.classList.add(row.positive?'positive':'negative')
        btn.appendChild(label)
        box.appendChild(btn)
        if(!j && row.start===64) select(j,row,btn,false)
        else btn.setAttribute('aria-pressed','false')
      })
    })
    $("revisit").onclick=()=>{
      seek(current.start)
      $("pair").scrollIntoView({block:'start',behavior:'instant'})
      play()
    }
  }
  function choose(newId, preferDiff=false){
    if(mode==='learn') return learn()
    const first=$("left").value, second=mode==='push'?first:$("right").value
    const g=mode==='push'?'shift':$("group").value
    const a=data[first][g], b=mode==='push'?data[first].lag:(second&&second!==first?data[second][g]:null)
    const ids=Object.keys(a), key=$("criterion").value
    const diff=i=>b?Number(b[i][key])-Number(a[i][key]):0
    const gain=ids.filter(i=>diff(i)>0),loss=ids.filter(i=>diff(i)<0)
    const divergent=ids.filter(i=>b && a[i].success!==b[i].success)
    id=(!preferDiff && ids.includes(String(newId)))?String(newId):gain[0]||loss[0]||divergent[0]||ids[0]
    $("all").replaceChildren()
    for(const i of ids){
      const btn=button((diff(i)>0?'+':diff(i)<0?'−':'')+i,()=>choose(i))
      btn.className=diff(i)>0?'gain':diff(i)<0?'loss':''
      btn.setAttribute('aria-pressed',i===id)
      btn.title=state(a[i])+(b?' → '+state(b[i]):'')
      $("all").appendChild(btn)
    }
    const count=m=>ids.filter(i=>m[i][key]).length+' / '+ids.length
    $("summary").textContent=(key==='released'?'稳定放手':'首次命中')+'　A '+count(a)+(b?'　B '+count(b)+'　　＋ 新增 '+gain.length+'　− 丢失 '+loss.length:'')
    const captions=mode==='push'?[labels[first]+' · 平移',labels[first]+' · 平移受阻']:[labels[first],labels[second]]
    load(b?[a[id],b[id]]:[a[id]],captions)
  }
  function selectMode(newMode, target, preferDiff=false){
    mode=newMode
    document.querySelectorAll('[data-mode]').forEach(btn=>btn.setAttribute('aria-pressed',btn.dataset.mode===mode))
    for(const k of ['settings','catalog']) show($(k),mode!=='learn')
    show($("chooseB"),mode==='same'&&names.length>1)
    show($("chooseG"),mode==='same')
    if($("chooseA")) $("chooseA").querySelector("span").textContent=mode==='same'&&names.length>1?'A 策略':'策略'
    choose(target,preferDiff)
  }
  function load(rows,captions){
    pause()
    const generation=++sync
    items=rows
    last=Math.max(...rows.map(r=>r.end))
    frame=0
    $("seek").max=last
    $("duration").textContent=sec(last)+' 秒'
    $("pair").classList.toggle('one',rows.length===1)
    $("link").textContent='记住这一帧'
    show($("error"),false)
    cards.forEach((card,j)=>{
      const v=movies[j], r=items[j]
      const link=$(j?'fileB':'fileA')
      show(card,!!r)
      show(link,!!r)
      if(!r) return
      const q=sel=>card.querySelector(sel)
      q('.title strong').textContent=captions[j]
      q('.outcome').textContent=state(r)
      q('.outcome').classList.toggle('ok',r.released)
      q('.marks').replaceChildren(...r.events.map(([k,t])=>button(k+' '+sec(t)+'s',()=>seek(t))))
      link.href=r.src
      link.target='_blank'
      v.onerror=()=>{
        if(generation!==sync) return
        show($("error"),true)
        $("error").textContent='浏览器未能读取本地视频。请在本机用 Chrome 或 Safari 打开 watch.html，并保留旁边的 movie 文件夹。也可以用下方链接直接看原始录像。'
      }
      v.onloadedmetadata=()=>{ if(generation===sync && !playing) v.currentTime=seconds(frame,j) }
      v.muted=true
      v.playbackRate=Number($("speed").value)
      v.src=r.src
      v.load()
    })
    guidance()
    classroom()
    for(const k of ['height','gap','distance']) graph(k)
    paint()
  }
  function graph(k){
    const target=$(k)
    const w=1050, h=66, lim=k==='gap'?85:Math.max(k==='distance'?400:220,...items.map(r=>Math.max(...r[k])))
    if(k==='height') $('hScale').textContent='0–'+(lim/10).toFixed(1)+' cm'
    if(k==='distance') $('dScale').textContent='0–'+(lim/10).toFixed(1)+' cm'
    const x=t=>t*w/last
    const y=v=>h-5-clamp(v/lim,0,1)*(h-11)
    let svg='<svg viewBox="0 0 '+w+' '+h+'" preserveAspectRatio="none" aria-hidden="true">'
    for(let t=32;t<last;t+=32) svg+='<path d="M'+x(t)+' 0V66" stroke="#b6c8c0" stroke-dasharray="3,3"/>'
    if(mode==='push'||mode==='same'&&$("group").value==='lag'){
      svg+='<rect x="'+x(103)+'" y="0" width="'+x(15)+'" height="66" fill="#dec061" opacity=".24"/>'
    }
    items.forEach((r,j)=>{
      const pts=r[k].map((v,i)=>x(i+1).toFixed(2)+','+y(v).toFixed(2)).join(' ')
      svg+='<polyline points="'+pts+'" fill="none" stroke="'+(j?'#b45527':'#096652')+'" stroke-width="2.2" vector-effect="non-scaling-stroke" '+(j?'stroke-dasharray="6 3"':'')+'/>'
    })
    svg+='<path class="cursor" d="M0 0V66" stroke="#183638" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>'
    target.innerHTML=svg
    target.onclick=e=>{
      const box=target.getBoundingClientRect()
      seek(Math.round(last*(e.clientX-box.left)/box.width))
    }
  }
  function paint(){
    $("seek").value=frame
    $("clock").textContent=sec(frame)+' s · '+frame+' / '+last+' 步'
    document.querySelectorAll('.cursor').forEach(p=>p.setAttribute('transform','translate('+1050*frame/last+',0)'))
    items.forEach((r,j)=>{
      const q=s=>cards[j].querySelector(s)
      const i=frame-1, end=frame>r.end
      show(q('.notice'),end||frame>r.steps)
      q('.notice').textContent=end?'回合已结束 · 定格':'保持观察 · '+(frame-r.steps)+' / 20'
      let phase, values
      if(frame===0){
        phase='初始画面'
        values='等待第一次动作'
      }else if(frame<=r.steps){
        const grip=r.grip[i]
        const step=frame===r.steps?(r.success?'首次命中':'回合结束'):'第 '+(1+Math.floor(i/32))+' 个动作块'
        phase=step+' · '+(grip>0?'合拢':grip<0?'打开':'零指令')
        values='抬升 '+digits(r.height[i]/10)+' cm　间距 '+r.gap[i]+' mm　距篮心 '+digits(r.distance[i]/10)+' cm'
      }else if(!end){
        const [goal,bin,hand]=r.hold[i-r.steps]
        phase=goal?'仍满足任务判定':'不再满足任务判定'
        values=(bin?'接触篮子':'未碰篮子')+' · '+(hand?'接触夹爪':'脱离夹爪')
      }else{
        phase=state(r)
        values='最高抬升 '+digits(r.peak)+' cm'
      }
      q('.phase').textContent=phase
      q('.values').textContent=values
      const snapshot=q('.snapshot')
      show(snapshot,Boolean(r.contacts))
      if(r.contacts){
        const m=parseInt(r.contacts[Math.min(frame,r.end)],16)
        const names=['夹爪','篮子','桌面','其他物体'].filter((_,i)=>m&(1<<i))
        snapshot.textContent='帧末接触　'+(names.join(' ＋ ')||'未检出')+(end?'　·　定格':frame>r.steps?'　·　上行按原记录判定':'')
      }
    })
  }
  const seconds=(f,j)=>(Math.min(f,items[j].end)+0.03)/hz
  function pause(){
    ++request
    playing=false
    isBusy=false
    movies.forEach(v=>v.pause())
    $("play").textContent='▶ 播放'
  }
  function seek(position){
    pause()
    frame=clamp(Math.round(position),0,last)
    items.forEach((_,j)=>{if(movies[j].readyState>=1) movies[j].currentTime=seconds(frame,j)})
    paint()
  }
  async function play(){
    if(playing||isBusy){seek(frame);return}
    if(frame===last) seek(0)
    const rid=++request, leader=items.findIndex(r=>r.end===last)
    isBusy=true
    $("play").textContent='Ⅱ 暂停'
    try{
      const jobs=[]
      for(const [j,r] of items.entries()){
        const v=movies[j]
        if(frame>=r.end) continue
        v.playbackRate=Number($("speed").value)
        jobs.push(v.play())
      }
      await Promise.all(jobs)
    }catch(e){
      if(request===rid){
        pause()
        if(e.name!=='AbortError'){
          show($("error"),true)
          $("error").textContent='此浏览器未能开始播放，请用下方链接打开单条录像。'
        }
      }
      return
    }
    if(request!==rid) return
    isBusy=false
    playing=true
    function tick(){
      if(!playing||request!==rid) return
      const lead=movies[leader], time=lead.currentTime
      const now=Math.min(Math.floor(time*hz+0.0001),last)
      if(now!==frame){frame=now;paint()}
      for(const [j,r] of items.entries()){
        if(j===leader) continue
        const v=movies[j]
        if(now>=r.end){
          if(!v.paused){v.pause();v.currentTime=seconds(r.end,j)}
        }else if(!v.seeking && Math.abs(v.currentTime-time)>0.043){
          v.currentTime=time
        }
      }
      if(lead.ended||now>=last){seek(last);return}
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }
  $("play").onclick=play
  $("back").onclick=()=>seek(frame-1)
  $("next").onclick=()=>seek(frame+1)
  $("seek").oninput=e=>seek(Number(e.target.value))
  $("speed").onchange=e=>movies.forEach(v=>v.playbackRate=Number(e.target.value))
  $("camera").onchange=()=>{
    for(const k of ["wide","wrist"]) $("pair").classList.toggle(k,$("camera").value===k)
  }
  if(["wide","wrist"].includes(args.get("cam"))){
    $("camera").value=args.get("cam")
    $("camera").onchange()
  }
  $("link").onclick=()=>{
    const u=new URL(location.href)
    u.search=''
    const p=u.searchParams
    p.set('mode',mode)
    if(mode==='learn') p.set('ex',secondExample)
    else for(const [k,v] of Object.entries({a:$("left").value,b:$("right").value,g:$("group").value,i:id,key:$("criterion").value}))p.set(k,v)
    p.set('t',frame)
    p.set('cam',$("camera").value)
    try{
      history.replaceState(null,'',u.href)
      $("link").textContent='位置已写入地址栏'
    }catch{
      location.href=u.href
    }
  }
  document.addEventListener('keydown',e=>{
    if(e.ctrlKey||e.altKey||e.metaKey||e.target.closest('select,input,textarea,a,summary')) return
    if(e.code==='Space'&&!e.target.matches('button')){e.preventDefault();play()}
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
      e.preventDefault()
      seek(frame+(e.key==='ArrowLeft'?-1:1))
    }
  })
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&(playing||isBusy))seek(frame)})
  document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>selectMode(b.dataset.mode,id))
  if(names.length){
    for(const side of ['left','right']){
      for(const name of names) $(side).add(new Option(labels[name],name))
    }
    const method=['ppo','recap'].find(m=>data[m+'_head']&&data[m+'_full'])
    $("left").value=names.includes(args.get("a"))?args.get("a"):method?method+'_head':'full'
    const other=names.find(k=>k!==$("left").value)
    $("right").value=names.includes(args.get("b"))?args.get("b"):method?method+'_full':other||'full'
    if(other&&$("left").value===$("right").value) $("right").value=other
    if(Object.hasOwn(groups,args.get("g"))) $("group").value=args.get("g")
    if(args.get('key')==='success') $("criterion").value='success'
    for(const key of ['left','right','group','criterion']) $(key).onchange=()=>{
      if(names.length>1&&$("left").value===$("right").value){
        $(key==='right'?'left':'right').value=names.find(n=>n!==$('left').value)
      }
      choose(id,key==='criterion')
    }
  }
  const requested=args.get("mode")||(args.has("a")?'same':'learn')
  selectMode(names.length&&['same','push'].includes(requested)?requested:'learn',args.get("i"))
  if(args.has("t")&&/^\d+$/.test(args.get("t"))) seek(Number(args.get('t')))
})()
