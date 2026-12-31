(() => {
  const $ = id => document.getElementById(id)
  if(location.pathname.includes('/libero/colab-full-rl-20261230/')){
    $('prior-study').href='../study-20261229/index.html'
    $('prior-study').hidden=false
  }
  const buttons=document.querySelectorAll('#unit button')
  function display(mode){
    buttons.forEach(btn=>btn.setAttribute('aria-pressed',String(btn.value===mode)))
    $('uhelp').textContent={n:'各列分母见表头',rate:'百分比保留一位小数',diff:'数字单位为百分点，下方横条仍表示成功率'}[mode]
    document.querySelectorAll('.cell[data-n]').forEach(cell=>{
      const before=cell.dataset.base.split(',').map(Number)
      const values=cell.dataset.n.split(',').map(Number).map((n,j)=>{
        if(mode==='n') return String(n)
        if(mode==='rate') return (100*n/Number(cell.dataset.total)).toFixed(1)+'%'
        const d=n-before[j]
        return (d>0?'+':'')+(100*d/Number(cell.dataset.total)).toFixed(1)
      })
      cell.querySelector('strong').textContent=values[0]
      cell.querySelector('span').textContent=' / '+values[1]
    })
  }
  buttons.forEach(btn=>btn.onclick=()=>display(btn.value))
  let prior='n'
  const localLinks=new Map()
  window.addEventListener('beforeprint',()=>{
    prior=document.querySelector('#unit [aria-pressed="true"]').value
    display('n')
    for(const a of document.querySelectorAll('a[href]')){
      if(a.getAttribute('href').startsWith('https://')) continue
      localLinks.set(a,a.getAttribute('href'))
      a.removeAttribute('href')
    }
  })
  window.addEventListener('afterprint',()=>{
    display(prior)
    for(const [a,url] of localLinks) a.setAttribute('href',url)
    localLinks.clear()
  })
  if (!$("explorer")) return
  const {data,labels}=JSON.parse($("evidence").textContent)
  const available=Object.keys(data)
  const reference=$('reference')
  if(reference){
    for(const k of available) if(data[k].original[36].video) reference.add(new Option(labels[k],k))
    if (data.full?.original[36].video) reference.value='full'
    const refresh=()=>{
      const a=reference.value
      for(const row of document.querySelectorAll('.casemap tr[data-name]')){
        const b=row.dataset.name
        row.classList.toggle('ref',a===b)
        for(const cell of row.querySelectorAll('a')){
          const {g,i}=cell.dataset
          if(a && b!==a && data[b][g][i].video && data[a][g][i].video){
            cell.href='watch.html?'+new URLSearchParams({mode:'same',a,b,g,i,key:'released'})
            cell.setAttribute('aria-label',labels[a]+' 对比 '+cell.title)
          }else{
            cell.removeAttribute('href')
            cell.removeAttribute('aria-label')
          }
        }
      }
    }
    reference.addEventListener('change',refresh)
    refresh()
  }
  for (const sel of ["left","right"]){
    for(const key of available) $(sel).add(new Option(labels[key],key))
  }
  $("left").value=data.ppo_head && data.ppo_full ? 'ppo_head' : 'full'
  $("right").value=data.ppo_head && data.ppo_full ? 'ppo_full' : available.find(k=>k!==$("left").value)
  let selection
  function compare() {
    if ($("left").value===$("right").value) $("right").value=available.find(k=>k!==$("left").value)
    const a=data[$("left").value][$("cond").value], b=data[$("right").value][$("cond").value]
    const key=$("metric").value, slots=Object.keys(a)
    const delta=i=>Number(b[i][key])-Number(a[i][key])
    const sum=d=>slots.filter(i=>d[i][key]).length
    const gains=slots.filter(i=>delta(i)>0), losses=slots.filter(i=>delta(i)<0)
    $("pairtext").textContent=sum(a)+' / '+slots.length+' → '+sum(b)+' / '+slots.length+'　新增 '+gains.length+' 个，丢失 '+losses.length+' 个'
    $("ids").replaceChildren()
    for (const id of slots){
      const button=document.createElement("button")
      button.className=delta(id)>0?"added":delta(id)<0?"lost":"same"
      button.textContent=(delta(id)>0?"+":delta(id)<0?"−":"")+id
      button.dataset.id=id
      button.onclick=()=>show(id,a[id],b[id])
      $("ids").appendChild(button)
    }
    const id=gains[0]||losses[0]||slots[0]
    show(id,a[id],b[id])
  }
  function show(id,x,y){
    selection=[x,y]
    if($("watchpair")){
      const a=$("left").value, b=$("right").value
      $("watchpair").hidden=!(x.video && y.video)
      $("watchpair").href="watch.html?"+new URLSearchParams({mode:"same",a,b,g:$("cond").value,i:id,key:$("metric").value})
    }
    document.querySelectorAll("#ids button").forEach(el=>{
      el.classList.toggle('active',el.dataset.id===id)
      el.setAttribute('aria-pressed',String(el.dataset.id===id))
    })
    const state=r=>r.table_tail?"判为稳定放手，仍碰桌面":r.released?"稳定放手":r.success?"命中，未稳定放手":"未命中"
    $("inspect").textContent="初态 "+id+"　"+state(x)+" → "+state(y)+"　最高抬升 "+(100*x.peak).toFixed(1)+" / "+(100*y.peak).toFixed(1)+" 厘米"
    $("movie").hidden=!(x.img && y.img)
    if($("movie").hidden) return
    $("duo").replaceChildren()
    $("moment").max=Math.max(x.steps,y.steps)
    $("moment").value=Math.min(100,Number($("moment").max))
    for(const [j,row] of selection.entries()){
      const card=document.createElement('div')
      const label=labels[$(j?"right":"left").value]
      const title=document.createElement('h3')
      title.textContent=label+' · '+row.steps+' 步'
      const holder=document.createElement("div")
      holder.className="pair"
      const img=new Image()
      img.alt=label+"的双相机输入"
      img.src=row.img
      holder.appendChild(img)
      const output=document.createElement("span")
      output.className="reading"
      card.append(title,holder,output)
      $("duo").appendChild(card)
    }
    render()
  }
  function render(){
    if(!selection || $("movie").hidden) return
    const t=Number($("moment").value)
    $("pos").textContent=t+" / "+$("moment").max
    selection.forEach((d,j)=>{
      const card=$("duo").children[j]
      const pos=Math.min(t,d.steps)-1
      const f=Math.floor(pos/32)
      card.querySelector("img").style.top=`-${f*100}%`
      card.querySelector(".reading").textContent=(t>d.steps?"已结束 · ":"")+"抬升 "+d.height[pos].toFixed(1)+" cm　夹爪间距 "+d.width[pos].toFixed(0)+" mm"
    })
  }
  $("moment").oninput=render
  for(const s of document.querySelectorAll('select')) s.onchange=()=>{
    if(s.id==='right'&&s.value===$("left").value) $("left").value=available.find(k=>k!==s.value)
    compare()
  }
  compare()
})()
