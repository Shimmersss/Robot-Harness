// 实验室只读取本地材料，表单仅生成离线清单或写入人工复核记录。
(() => {
  const root = $("xp-content"), status = $("xp-status");
  const icon = name => `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`;
  const descriptions = {
    compare:"对比同一评测协议下的模型表现，回放双臂轨迹。",
    map:"按桌面摆位和角度核对方块入盒进度，生成下一轮补采清单。",
    manifest:"划分训练数据与评测数据，核对来源和留出片段。",
    trials:"复核已完成的真机试验，将结果关联到本地录制与日志。",
  };
  const empty = (glyph, title, text) => `<div class="xp-empty">${icon(glyph)}<h3>${title}</h3><p>${text}</p></div>`;
  const modes = {replay:"离线回放", partial:"局部试验", before_start:"开跑前检查", live:"完整真机尝试"};
  const tasks = {foam:"方块入盒", fold:"双臂叠衣"};
  const results = {pending:"待判定", success:"成功", failure:"失败", unreviewed:"待复核"};
  const arms = {"":"未知",left:"左手",right:"右手",both:"双手"};
  let page = "compare", generation = 0, split = "H-train", seed = 1, cellKey = "", angle = 0;
  const attrs = (v, x) => v === x ? "selected" : "";
  const options = (obj, current) => Object.entries(obj).map(([k,v]) =>
    `<option value="${esc(k)}" ${attrs(k,current)}>${esc(v)}</option>`).join("");
  const table = (head, rows) => `<div class="xp-scroll"><table><thead><tr>${head.map(k=>`<th>${k}</th>`).join("")}
    </tr></thead><tbody>${rows.map(row=>`<tr>${row.map(x=>`<td>${x}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  const episode = (id, label) => `<button type="button" class="xp-link" data-episode="${esc(id)}">${esc(label || id.slice(0,9))} ↗</button>`;
  const notes = rows => rows.map(x=>`<p class="xp-warn">${esc(x)}</p>`).join("");
  const dl = (name, obj) => {
    const blob = new Blob([JSON.stringify(obj,null,2)+"\n"], {type:"application/json"});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name+".json";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href), 1000);
  };

  function coverage(data) {
    if (!data.groups.length) { root.innerHTML = `<div class="card">${empty("crosshair","暂无补采记录","请先在录制与回放中标注摆位和用途。")}</div>`; return; }
    const group = data.groups.find(g=>g.split === split);
    const angles = [...new Set(group.cells.map(c=>c.angle))];
    if (!angles.includes(angle)) angle = angles[0];
    const cells = group.cells.filter(c=>c.angle === angle);
    const current = cells.find(c=>c.position===cellKey) || cells.find(c=>c.need) || cells[0];
    const names = {"H-train":"人工训练","H-eval":"独立评测","A-set":"自主尝试"};
    const labels = split === "H-eval" && angle !== 15 ? ["左远","右远","左近","右近"] :
      ["左远","中远","右远","左中","中心","右中","左近","中近","右近"];
    const review = rows => rows.map(r=>`<div class="xp-entry">
      <span>${episode(r.id)} · ${esc(r.session || "场次未知")} · ${esc(results[r.outcome])}</span>
      <p>${esc([r.task, ...r.issues, r.reason].filter(Boolean).join(" · "))}</p></div>`).join("");
    const title=c=>labels[Number(c.position.slice(1))-1];
    const shortcuts={"H-train":"hand","H-eval":"file-chart-column","A-set":"bot"};
    root.innerHTML = `<div class="xp-totals">${data.groups.map(g=>
      `<button class="card" data-split="${g.split}" aria-pressed="${split===g.split}">
        <span>${icon(shortcuts[g.split])}${names[g.split]} <small>${g.split}</small></span>
        <div><strong>${g.done}<small> / ${g.goal}</small></strong><span>缺 ${g.plan.length} 条</span></div>
        <progress value="${g.done}" max="${g.goal}"></progress>
      </button>`).join("")}</div>
      ${data.shared_sessions.length ? notes(["训练和评测共享场次 "+data.shared_sessions.join("、")+"，请复核独立性。"]) : ""}
      <div class="xp-grid"><div class="card">
      <div class="xp-heading"><h3>桌面摆位 <small>机器人视角</small></h3>
        <div class="xp-pills" role="group" aria-label="摆放角度">${angles.map(a=>
          `<button data-angle="${a}" aria-pressed="${a===angle}">${a}°</button>`).join("")}</div></div>
      <div class="xp-desk">
        <div class="xp-board" style="--columns:${Math.sqrt(cells.length)}">${cells.map(c=>
          `<button data-pos="${c.position}" aria-pressed="${current===c}" data-done="${!c.need}">
            <span>${c.position} <small>${title(c)}</small></span>
            <strong>${c.passed} <small>/ ${c.goal}</small></strong>
            <i>${Array.from({length:c.goal},(_,i)=>`<b class="${i<c.passed?"filled":""}"></b>`).join("")}</i>
          </button>`).join("")}</div>
        <div class="xp-orientation">${icon("bot")}机器人站位</div>
      </div>
      <p class="xp-note">${split==="A-set" ? "按独立原包计尝试，失败和待判定都保留。" :
        "按原包去重。计入已复核成功、完整伸手、右手、质检通过且无已知取样缺口的示范。"}</p></div>
      <div class="card xp-cell"><div class="xp-heading"><h3>${current.position} · ${title(current)} · ${angle}°</h3>
        <span class="xp-tag">${current.need?"还差 "+current.need+" 条":"已达标"}</span></div>
       <div class="xp-stats">${[["已录",current.total],["成功",current.success],["完整伸手",current.full],["失败",current.failed]].map(
        ([k,v])=>`<div>${k}<strong>${v}</strong></div>`).join("")}</div>
       <div class="xp-records">${review(current.records) || empty("clapperboard","这个摆位还没有录制","在录制与回放中补充场次、摆位、用途和操作手。")}</div>
       <button id="xp-review" class="ghost">${icon("clapperboard")}打开录制与回放</button></div></div>
      <div class="card"><div class="xp-heading"><h3>下一轮清单 · 缺 ${group.plan.length} 条</h3>
      <div class="xp-actions"><button class="ghost" id="xp-shuffle">${icon("refresh-cw")}重排摆位</button>
       <button class="ghost" id="xp-plan">${icon("download")}下载清单</button>
       <button class="act" id="xp-select" ${group.ids.length ? "" : "disabled"}>追加到导出 · ${group.ids.length}</button></div></div>
      ${[1,2,3].map(n=>{
        const turns=group.plan.filter(row=>row.round === n);
        return turns.length ? `<p>第 ${n} 轮</p><div class="xp-turns">${turns.map(row=>
          `<button data-index="${group.plan.indexOf(row)}" aria-pressed="${current.position===row.position && angle===row.angle}">${row.position} · ${row.angle}°</button>`).join("")}</div>` : "";
      }).join("") || "<p>当前没有缺口。</p>"}
      <p class="xp-note">仅统计任务文本为 put the foam block in the box 的录制。清单仅含摆位和轮次。各组分开导出，追加前请核对已有的片段清单。</p></div>
      <details class="card" id="xp-archive"><summary>历史清洗清单 · 核对原始片段</summary><div id="xp-archive-content"></div></details>
      <details class="card"><summary>待分配或其他任务 · ${data.unassigned.length} 条</summary>
      <div class="xp-records">${review(data.unassigned)}</div></details>`;
    root.querySelectorAll("[data-split]").forEach(b=>b.onclick=()=>{split=b.dataset.split; cellKey="";coverage(data);});
    root.querySelectorAll("[data-angle]").forEach(b=>b.onclick=()=>{angle=+b.dataset.angle;coverage(data);});
    root.querySelectorAll("[data-pos]").forEach(b=>b.onclick=()=>{cellKey=b.dataset.pos;coverage(data);});
    root.querySelectorAll("[data-index]").forEach(b=>b.onclick=()=>{
      const row=group.plan[+b.dataset.index];
      angle=row.angle; cellKey=row.position;
      coverage(data);
      root.querySelector('[data-pos][aria-pressed="true"]').scrollIntoView({block:"nearest"});
    });
    $("xp-archive").ontoggle=async event=>{
      const panel=$("xp-archive-content");
      if (!event.target.open || !panel || panel.textContent) return;
      panel.textContent="逐条核对摘要和取样…";
      try {
        const archive=await api("/api/experiments/archive");
        panel.innerHTML=notes(archive.warnings)+ (archive.groups.map(({name,rows})=>{
          const success=rows.filter(r=>r.outcome==="success");
          return `<h3>${esc(name)}</h3><p>共 ${rows.length} 段 · 人工成功 ${success.length} 段 · 成功且可取样 ${success.filter(r=>r.ready).length} 段</p>`+
            table(["清洗片段","清单物理侧","索引动态侧","人工结论","15 Hz 取样","诊断"],rows.map(r=>[
              r.episode_id ? `<button class="xp-link" data-frame="${Number(r.frame)||0}" data-episode="${esc(r.episode_id)}">${esc(r.clip)} ↗</button>` : esc(r.clip),
              esc(arms[r.arm]||r.arm||"未知"),esc(arms[r.signal_arm]||r.signal_arm||"未知"),
              esc(results[r.outcome]||"未知"),r.ready==null?"未知":r.ready?"通过":"缺口",
              esc([r.mapping_warning?"左右待核对":"",r.reason].filter(Boolean).join(" · ")||"—")]));
        }).join("") || "没有可识别的历史清洗清单。");
      } catch (e){panel.textContent=e.message;}
    };
    $("xp-review").onclick=()=>showTab("recordings");
    $("xp-plan").onclick=()=>dl("foam-"+split,{split,seed:data.seed,plan:group.plan});
    $("xp-shuffle").onclick=()=>{seed++;load();};
    $("xp-select").onclick=()=>{
      showTab("exports");
      document.dispatchEvent(new CustomEvent("kuavo-batch-select",{detail:{ids:group.ids,name:"foam-"+split}}));
    };
  }

  function manifests({datasets}, preset) {
    if (!datasets.length) {
      root.innerHTML = `<div class="card">${empty("database","暂无 GR00T 数据集","请先在导出数据页生成 v2.1 数据集。")}</div>`;
      return;
    }
    root.innerHTML = `<form class="card" id="xp-manifest">
      <div class="xp-heading"><h3>GR00T · 训练和评测划分 <small>${datasets.length} 个数据集</small></h3>
        <label class="xp-search">${icon("search")}<input id="xp-query" type="search" placeholder="筛选数据集" aria-label="筛选数据集"></label></div>
      <p>按表格顺序从 0 开始给选中的评测集编号。可选多份数据集，训练和评测共享同一套片段、窗口与来源清单。</p>
      ${table(["训练","评测","数据集","划分","示范","帧数","维度"],datasets.map(d=>[
        ...["train","evaluation"].map((name,i)=>`<input type="checkbox" aria-label="${i?"评测":"训练"} ${esc(d.name)}" name="${name}" value="${esc(d.name)}">`),
        `<span class="xp-dataset">${esc(d.name)}</span>`,esc(d.split||"未知"),esc(d.episodes),esc(d.frames),esc(d.dim)]))}
      <div class="xp-selection" id="xp-selection" role="status"></div>
      <div class="xp-fields"><label>评测片段，可选<input name="episodes" placeholder="例如 0:4, 1:6，默认全部"></label>
      <label>执行窗口<input name="horizon" required type="number" min="1" max="16" value="16"></label>
      <label>去噪步数<input name="denoising_steps" required type="number" min="1" value="4"></label></div>
      <div class="xp-heading"><label class="xp-check"><input type="checkbox" name="shared">复现旧对照，允许同源且时间不重叠的片段</label>
        <button type="submit" class="act">${icon("scan-search")}生成预览</button></div>
      </form><div id="xp-preview" role="status"></div>
      <details class="card" id="xp-split-form"><summary>从现有数据集生成留出后的训练子集</summary>
        <form id="xp-subset">
        <p>适用于复现旧实验。保留原数据集，写出只包含训练片段的新目录，并按保留帧重算统计。生成后自动填入上方预览。</p>
        <div class="xp-fields">
        <label>原数据集<select name="source">${options(Object.fromEntries(datasets.map(d=>[d.name,d.name+" · "+d.episodes+" 条"])))}</select></label>
        <label>需留出的编号，从 0 开始<input name="holdout" placeholder="例如 4 或 2, 4" required></label>
        <label>子集名称<input name="name" required maxlength="64" placeholder="例如 foam-left-train"></label></div>
        <button class="ghost" type="submit">创建训练子集</button>
        <p role="status" id="xp-subset-status"></p>
        </form></details>`;
    const form=$("xp-manifest"), result=$("xp-preview");
    const subset=$("xp-subset"), message=$("xp-subset-status");
    subset.onsubmit=async event=>{
      event.preventDefault();
      const f=new FormData(subset), text=f.get("holdout").trim();
      const holdout=text.split(/[,，\s]+/);
      if(holdout.some(x=>!/^\d+$/.test(x))) {message.textContent="请输入有效的示范编号。";return;}
      const source=f.get("source"), button=subset.querySelector("button");
      message.textContent="正在生成训练子集并重算统计…";
      button.disabled=true;
      try {
        const saved=await api("/api/experiments/subset",{source,name:f.get("name").trim(),holdout:holdout.map(Number)});
        const candidates=await api("/api/experiments/candidates");
        if(subset.isConnected) manifests(candidates,{...saved,source});
      } catch(e){message.textContent=e.message;}
      finally {button.disabled=false;}
    };
    if (preset) {
      for (const c of form.querySelectorAll("input[type=checkbox]")) {
        c.checked = c.name==="train" && c.value===preset.name || c.name==="evaluation" && c.value===preset.source;
      }
      form.elements.episodes.value=preset.holdout.map(i=>"0:"+i).join(", ");
      status.textContent=`已创建 ${preset.name} · ${preset.episodes} 条 · ${preset.frames} 帧。已填入原始留出编号，可生成预览。`;
      form.scrollIntoView({block:"nearest"});
    }
    let serial=0;
    const choices=[...form.querySelectorAll("tbody tr")];
    function updateSelection() {
      const f = new FormData(form);
      const roles = [["train","训练"],["evaluation","评测"]];
      $("xp-selection").innerHTML = roles.map(([key,role])=>{
        const selected = f.getAll(key);
        const frames = datasets.reduce((n,d)=>n+(selected.includes(d.name)?d.frames:0),0);
        return `<div><span>${role}集</span><strong>${selected.length} 个</strong><small>${frames.toLocaleString("zh-CN")} 帧</small></div>`;
      }).join("");
      const evaluation=f.getAll("evaluation");
      choices.forEach(row=>{
        const slot=evaluation.indexOf(row.querySelector("input[name=evaluation]").value);
        row.querySelector(".xp-dataset").dataset.slot=slot<0?"":`评测 ${slot}`;
      });
    }
    updateSelection();
    form.oninput = e => {
      if (e.target.id==="xp-query") {
        const q=e.target.value.trim().toLowerCase();
        choices.forEach((row,i)=>row.hidden=!datasets[i].name.toLowerCase().includes(q));
        return;
      }
      serial++; result.textContent="";
      updateSelection();
    };
    form.onsubmit = async event=>{
      event.preventDefault();
      const f = new FormData(form), current=++serial;
      const ids=f.get("episodes").trim();
      result.textContent="核对示范表和来源…";
      try {
        const m=await api("/api/experiments/manifest",{train:f.getAll("train"), evaluation:f.getAll("evaluation"),
          episodes:ids ? ids.split(/[,，\s]+/) : null, horizon:+f.get("horizon"), denoising_steps:+f.get("denoising_steps"),
          allow_shared_source:f.has("shared")});
        if (current !== serial || !form.isConnected) return;
        result.innerHTML=`<div class="card"><div class="xp-heading"><h3>${m.errors.length ? "划分不可用于训练" : "实验清单"} · ${esc(m.id.slice(0,12))}</h3>
          <button id="xp-download" class="ghost">下载${m.errors.length ? "诊断" : "清单"}</button></div>
          <p>训练 ${m.train.length} 条 · 评测 ${m.evaluation.length} 条 · 缺少 ${m.missing.length} 条</p>
          ${notes([...m.errors,...m.warnings])}
          ${table(["用途","数据集","示范","片段","场次","原包摘要","帧数","同源片段"],[...m.train,...m.evaluation].map((r,i)=>[
            i<m.train.length?"训练":"评测",esc(r.dataset),r.episode,esc(r.clip),esc(r.session_id||"—"),
            esc(r.source?.slice(0,12)||"未知"),r.frames,esc(r.source_overlap.join("、")||"—")]))}</div>`;
        result.scrollIntoView({block:"nearest"});
        $("xp-download").onclick=()=>dl(m.errors.length?"diagnosis":"experiment",m);
      } catch(e){ if(current===serial) result.textContent=e.message; }
    };
  }

  function trials(data) {
    const {counts, advice, rows, models, pairs, legacy, stages, clips, logs=[]} = data;
    const logLabels = {arm_only:"仅手臂",replay:"回放",other:"需复核",unknown:"未确定"};
    const logNames = Object.fromEntries([["","未关联"],...logs.map(log=>[log.id,log.label+" · "+logLabels[log.mode]])]);
    const available = new Set(clips.map(c=>c.id));
    const linkClip = id => available.has(id) ? episode(id) : esc(id.slice(0,9))+" · 缺失";
    const edit = id => `<button class="xp-link" data-edit="${esc(id)}">${esc(id.slice(-8))}</button>`;
    const stats = [["完整尝试",counts.total],["独立成功",counts.success],["失败",counts.failed],
      ["待判定",counts.pending],["人工干预",counts.intervention],["关联录制",counts.evidence]];
    const pct = p => (100*p).toFixed(1)+"%";
    const range = m => m.wilson ? m.wilson.map(pct).join(" – ") : "—";
    root.innerHTML = `<div class="card">
      <div class="xp-heading"><h3>真机复核汇总</h3><div class="xp-actions">
        <button class="ghost" id="xp-export-log">${icon("download")}下载记录</button><button class="act" id="xp-new">${icon("plus")}登记已有试验</button></div></div>
      <div class="xp-review-stats">
        <div class="xp-rate"><span>已确认成功率</span><strong>${counts.total?pct(counts.success/counts.total):"—"}</strong>
          <div class="xp-ratio" aria-hidden="true">${counts.total?["success","failed","pending"].map(key=>
            `<i class="xp-${key}" style="width:${100*counts[key]/counts.total}%"></i>`).join(""):""}</div></div>
        <div class="xp-stats">${stats.map(([k,v])=>`<div>${k}<strong>${v??0}</strong></div>`).join("")}</div>
      </div>
      <p>仅人工登记为完整真机尝试的记录计入分母。待判定保留在分母中，干预算失败。回放、局部试验、开跑前检查和旧总表单列。</p>
      ${models.length ? table(["任务","模型与检查点","成功 / 总数","已确认比例","95% Wilson 区间","待判定","干预","录制"],
        models.map(m=>[tasks[m.task],esc(m.model),m.success+" / "+m.total,m.total?pct(m.success/m.total):"—",range(m),m.pending,m.intervention,m.evidence])) : ""}
      ${pairs.length ? table(["同场景配对","模型 A","模型 B","A 胜","B 胜","平"],pairs.map(p=>[tasks[p.task],esc(p.a),esc(p.b),p.wins,p.losses,p.tie])) : ""}
      ${data.skipped ? `<p>另有 ${data.skipped} 组配对不完整、模型重复或待判定。</p>` : ""}</div>
      <div id="xp-editor"></div>
      ${advice.length ? `<div class="card"><div class="xp-heading"><h3>按首次失败安排复核</h3>
        <button class="ghost" id="xp-next">下载复核清单</button></div>
        <p>按场次、模型、任务和摆位归组，优先列出还没有独立纠正示范的高频问题。建议需结合原始证据判断。</p>
        ${advice.map(a=>`<div class="xp-entry"><strong>${esc(a.category)} / ${esc(a.stage)} · ${a.count} 次</strong> · ${esc(arms[a.arm])} · ${esc(a.model)}
          · ${esc(a.session||"场次未知")} · ${esc(a.position||"摆位未知")} ${a.angle==null?"":esc(a.angle)+"°"}
          <p>${esc(a.next)}</p><small>有效纠正示范 ${a.corrected} / ${a.count}</small> ${a.ids.map(edit).join(" ")}</div>`).join("")}</div>` : ""}
      <div class="card"><h3>本地试验记录 · ${rows.length}</h3>
      ${rows.length ? table(["编辑","类型","任务","模型","场次","摆位","复核","证据","纠正示范"],rows.map(r=>[
        edit(r.trial_id),modes[r.mode],tasks[r.task],esc(r.model),esc(r.session_id||"—"),esc(r.position||"—"),
        results[r.verdict],r.episode_id ? linkClip(r.episode_id) : esc(r.evidence||"—"),r.correction_id ? linkClip(r.correction_id) : "—"])) :
        empty("clipboard-list","尚未登记试验","可关联已导入的录制或填写本地证据编号。")}</div>
      ${notes(rows.flatMap(r=>(r.warnings || []).map(w=>r.trial_id.slice(-8)+" · "+w)))}
      ${logs.length ? `<details class="card"><summary>两端归档日志 · ${logs.length} 组</summary>
      <p>按目录和文件序号配对，时间轴未同步。下位机各决策列按日志行计数，不代表试验次数。仅手臂和回放单列。</p>
      ${table(["日志","范围","上位机请求","往返中位数","下位机记录","转发","保持","故障","坏行","时间回退"],logs.map(log=>[
        esc(log.label), logLabels[log.mode],log.upper?.rows??"缺失",log.upper?.median_ms==null?"—":log.upper.median_ms.toFixed(1)+" ms",
        log.lower?.rows??"缺失",...["forward","hold","fault"].map(k=>log.lower?(log.lower.decisions[k]||0):"—"),
        (log.upper?.invalid||0)+(log.lower?.invalid||0),(log.upper?.regressions||0)+(log.lower?.regressions||0)]))}</details>` : ""}
      ${legacy.length ? `<details class="card"><summary>旧总表 · ${legacy.length} 条，未核实试验边界</summary>
        ${table(Object.keys(legacy[0]).map(esc),legacy.map(row=>Object.values(row).map(esc)))}</details>` : ""}`;
    $("xp-export-log").onclick=()=>dl("trial-review",{...data, clips:undefined, legacy:undefined});
    if ($("xp-next")) $("xp-next").onclick=()=>dl("review-plan",{version:1,advice});
    $("xp-new").onclick=()=>editor({});
    root.querySelectorAll("[data-edit]").forEach(b=>b.onclick=()=>editor(rows.find(r=>r.trial_id===b.dataset.edit)));
    function editor(row) {
      const select=(label,k,items) => `<label>${label}<select name="${k}">${options(items,String(row[k]??""))}</select></label>`;
      const input=(label,k,hint="")=>`<label>${label}<input name="${k}" maxlength="500" value="${esc(row[k])}"
        placeholder="${esc(hint)}" ${k==="model"?"required":""}></label>`;
      const checkbox=(k,title)=>`<label class="xp-check"><input name="${k}" type="checkbox" ${row[k]?"checked":""}>${title}</label>`;
      const list=Object.fromEntries([["","未关联"],...clips.map(e=>[e.id,[e.id.slice(0,9),results[e.outcome],e.task].join(" · ")])]);
      for (const key of ["episode_id","correction_id"]) {
        const id=row[key];
        if (id && !available.has(id)) list[id]=id.slice(0,9)+" · 当前缺失，保留关联";
      }
      if (row.log_id && !logNames[row.log_id]) logNames[row.log_id]="原日志缺失，保留摘要";
      const choices=Object.fromEntries([["","无"],...Object.entries(stages).map(([k,v])=>[k,v[0]])]);
      $("xp-editor").innerHTML=`<form class="card" id="xp-trial-form"><h3>${esc(row.trial_id||"登记已有试验")} · 只保存到本地</h3>
        <fieldset><legend>试验与场景</legend><div class="xp-fields">
        ${select("试验边界","mode",modes)}${select("任务","task",tasks)}${input("模型与检查点","model")}
        ${input("场次","session_id")}${input("配对号","pair","同场景每组两个模型")}${input("摆位","position","P5 或场景编号")}
        ${select("角度","angle",{"":"未知",0:"0°",15:"15°",30:"30°"})}${select("实际操作手","arm",arms)}
        ${input("初态与环境","scene","含布料初态或盒子位置")}${input("标定版本","calibration_id")}
        </div></fieldset><fieldset><legend>结果与证据</legend><div class="xp-fields">
        ${select("观察结果","result",resultsForTrial())}${select("首次失败","first_failure",choices)}
        ${select("关联录制","episode_id",list)}${select("独立纠正示范","correction_id",list)}
        ${select("两端归档日志","log_id",logNames)}${input("其他证据编号","evidence")}${input("复核人","reviewer")}
        ${input("观察事实","observation")}${input("原因假设","hypothesis")}</div></fieldset>
        ${checkbox("intervention","有人工干预")}${checkbox("confirmed","已查看完整证据并确认任务完成标准")}
        <p>方块入盒需落稳至少 2 秒且手已离开。叠衣请在观察事实写明完成标准和最终状态。成功缺少证据或未确认时记为待判定，填写失败阶段计失败。</p>
        <p>同一任务、场次、初态、标定版本、摆位、角度和配对号的两条已判定记录参与模型配对。请分别记录各次尝试。</p>
        <p id="xp-save-error" class="err" role="alert"></p><div class="xp-actions"><button type="submit" class="act">保存复核</button>
        <button type="button" class="ghost" id="xp-cancel">取消</button></div></form>`;
      const form=$("xp-trial-form");
      form.scrollIntoView({block:"nearest"});
      $("xp-cancel").onclick=()=>form.remove();
      form.onsubmit=async event=>{
        event.preventDefault();
        const f = new FormData(form), obj = Object.fromEntries(f);
        obj.confirmed=f.has("confirmed"); obj.intervention=f.has("intervention");
        obj.angle=obj.angle===""?null:+obj.angle;
        const error=$("xp-save-error");
        const submit=form.querySelector('button[type="submit"]');
        submit.disabled=true;
        try {
          await api("/api/experiments/trial",{...obj,trial_id:row.trial_id,revision:row.revision});
          if (form.isConnected) load();
        } catch(e){error.textContent=e.message;submit.disabled=false;}
      };
    }
    function resultsForTrial() { const {unreviewed,...rest}=results; return rest; }
  }

  async function load() {
    const version=++generation;
    comparison.reset();
    root.replaceChildren();
    $("xp-description").textContent=descriptions[page];
    status.textContent="读取本地记录…";
    document.querySelectorAll("[data-xp]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.xp===page)));
    const [route,render] = {compare:["history",comparison.show],map:["coverage?seed="+seed,coverage],
      manifest:["candidates",manifests],trials:["trials",trials]}[page];
    try {
      const data=await api("/api/experiments/"+route);
      if (version!==generation) return;
      status.textContent="";
      render(data);
    } catch(e){ if (version===generation) status.textContent=e.message; }
  }
  root.addEventListener("click",event=>{
    const id=event.target.closest("[data-episode]")?.dataset.episode;
    if(id) {
      showTab("recordings");
      document.dispatchEvent(new CustomEvent("kuavo-open-episode",{detail:{id,frame:Number(event.target.closest("[data-episode]").dataset.frame)||0}}));
    }
  });
  document.querySelectorAll("[data-xp]").forEach(b=>b.onclick=()=>{page=b.dataset.xp;load();});
  $("xp-refresh").onclick=load;
  document.addEventListener("kuavo-manual-refresh",()=>{ if (!$("experiments").hidden) load(); });
  document.addEventListener("kuavo-tab",({detail})=>{
    if (detail==="experiments") load();
    else {generation++;comparison.reset();}
  });
  if (!$("experiments").hidden) load();
})();
