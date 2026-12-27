// 离线报告、同协议对照与双臂回放。切换页面时作废在途请求和播放计时器。
const comparison = (() => {
  const groups = {left_arm:"左臂", left_hand:"左手", right_arm:"右臂", right_hand:"右手"};
  const series = {record:"记录动作", pred:"模型预测", hold:"保持不动", state:"观测状态"};
  const scopes = {v0:"V0 回归", full:"全量训练", manifest:"清单评测", benchmark:"预测窗口", unknown:"划分未知"};
  const fmt = n => Number.isFinite(n) ? n.toFixed(5) : "—";
  const opts = (rows, chosen) => rows.map(([v,k]) =>
    `<option value="${esc(v)}" ${v === chosen ? "selected" : ""}>${esc(k)}</option>`).join("");
  const option = (id, title, rows, chosen) =>
    `<label>${title}<select id="xp-${id}">${opts(rows,chosen)}</select></label>`;
  let request = 0, playback = 0, active = "", clip = "", group = "left_arm", scope = "held";
  const finite = Number.isFinite;
  const count = n => n.toLocaleString("zh-CN");
  const icon = name => `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`;
  const unit = () => group.endsWith("arm") ? "rad" : "开合比例";
  const tone = d => !finite(d) || !d ? "" : d>0 ? "xp-negative" : "xp-positive";
  const channels = {};
  let aggregate = false, speed = 1, position = 0, ghostKey = "", cached;

  // 使用与模型相同的有效帧加权。任何参与加权的片段缺少基线时，汇总只显示模型误差。
  function weightedHold(rows) {
    let sum = 0, n = 0;
    for (const row of rows) {
      const weight = row.valid_frames ?? row.frames;
      if (!weight || !finite(row.mae?.[group])) continue;
      if (!finite(row.baseline?.[group])) return null;
      sum += row.baseline[group]*weight;
      n += weight;
    }
    return n ? sum / n : null;
  }
  function trend(points, baseline, byStep) {
    const values = points.map(p=>p.value).filter(finite);
    if (!values.length) return `<div class="xp-empty">当前范围缺少可比较的误差。</div>`;
    const fixed = finite(baseline);
    const max = Math.max(...values, fixed ? baseline : 0);
    if (!byStep) {
      const width = v => max && finite(v) ? v / max * 100 : 0;
      return `<div class="xp-bars">${points.map(({r,value})=>`
        <button data-checkpoint="${esc(r.id)}" aria-pressed="${active===r.id}">
          <span title="${esc(r.label)}">${esc(r.label)}</span>
          <span class="xp-bar"><i style="width:${width(value)}%"></i>
             ${fixed ? `<b style="left:${width(baseline)}%" title="保持不动 ${fmt(baseline)}"></b>` : ""}</span>
          <strong>${fmt(value)}</strong>
        </button>`).join("")}</div>`;
    }
    // 只在相邻检查点之间连线，不跨过缺失值。
    const min = Math.min(...values, fixed ? baseline : Infinity);
    const pad = (max - min || max || .01) * .24;
    const floor = Math.max(0, min - pad), ceiling = max + pad;
    const first = points[0].r.step, last = points.at(-1).r.step;
    const x = r => (r.step-first) / (last-first) * 100;
    const y = v => 100 * (ceiling-v) / (ceiling-floor);
    const ticks = [0,1,2,3,4].map(i=>`<div class="xp-guide" style="top:${25*i}%">
        <span>${(ceiling-(ceiling-floor)*i/4).toFixed(4)}</span></div>`).join("");
    const target = fixed ? `<div class="xp-target" style="top:${y(baseline)}%"></div>` : "";
    const sections = [];
    let segment = [];
    for (const p of points) {
      if (!finite(p.value)) { segment = []; continue; }
      if (!segment.length) sections.push(segment);
      segment.push([x(p.r),y(p.value)]);
    }
    const paths = sections.map(s=>{
      const path = `M${s.map(pair=>pair.join(" ")).join(" L")}`;
      return `<path d="${path} V100 H${s[0][0]} Z" fill="url(#xp-area)"/>
        <path d="${path}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
    }).join("");
    let lastLabel = -Infinity;
    const selectedX = x(points.find(p=>p.r.id===active).r);
    const markers = points.map(({r,value},i)=>{
      const selected = active===r.id, label = count(r.step);
      const show = selected || (Math.abs(x(r)-selectedX)>=16 && x(r)-lastLabel>=16 && (i===points.length-1 || x(r)<89));
      if (show) lastLabel=x(r);
      const title = `第 ${label} 步 · ${fmt(value)} ${unit()}`;
      return `<button class="xp-marker" aria-pressed="${selected}" data-checkpoint="${esc(r.id)}"
          aria-label="${title}" style="left:${x(r)}%;top:${finite(value)?y(value):100}%">
          <i class="${finite(value)?'':'xp-missing'}"></i>
          <span class="xp-tip">${fmt(value)}</span></button>
        ${show ? `<span class="xp-tick ${selected?"xp-main":""}" style="left:${x(r)}%">${label}</span>` : ""}`;
    }).join("");
    return `<div class="xp-trend" role="group" aria-label="按训练步数查看误差">
      ${ticks}${target}
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="xp-area" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stop-color="var(--accent)" stop-opacity=".19"/>
          <stop offset="100%" stop-color="var(--accent)" stop-opacity=".01"/>
        </linearGradient></defs>${paths}
      </svg>${markers}</div>`;
  }
  function overview(report, peers, entry, visible, maekey) {
    const score = r=>aggregate ? r[maekey]?.[group] : r.episodes.find(e=>e.id===entry.id)?.mae?.[group];
    const points = peers.map(r=>({r,value:score(r)}));
    // 不把不同训练运行的检查点连成一条趋势线。
    const runName = r=>String(r.label).replace(/\s*·\s*(?:第\s*)?[\d,]+(?:\s*步)?(?:\s*·\s*\d+\s*条)?$/,"");
    const byStep = points.length>1 && peers.every(r=>finite(r.step) && r.model===report.model && runName(r)===runName(report)) &&
      new Set(peers.map(r=>r.step)).size===points.length;
    if (byStep) points.sort((a,b)=>a.r.step-b.r.step);
    const value = score(report);
    const baseline = aggregate ? weightedHold(visible) : entry.baseline?.[group];
    const percent = finite(value) && finite(baseline) && baseline>0 ? (value-baseline) / baseline * 100 : null;
    const change = finite(percent) ? `${percent>0?"↑ ":percent<0?"↓ ":""}${Math.abs(percent).toFixed(1)}%` : "—";
    const reference = aggregate ? `${maekey==="holdout_mae"?"留出":"全部"} ${visible.length} 条` : entry.clip;
    return `<div class="card xp-summary">
      <div class="xp-heading"><h3>${byStep?"检查点趋势":"模型误差对比"}</h3>
        <div class="xp-pills" role="group" aria-label="图表统计口径">
          <button data-average="false" aria-pressed="${!aggregate}">当前片段</button>
          <button data-average="true" aria-pressed="${aggregate}">范围加权</button></div>
      </div>
      <div class="xp-numbers">
        <div><span><i class="xp-model-line"></i>模型 MAE</span><strong>${fmt(value)}</strong></div>
        <div><span><i class="xp-base-line"></i>保持不动</span><strong>${fmt(baseline)}</strong></div>
        <div><span>相对保持</span><strong class="${tone(percent)}">${change}</strong></div>
      </div>
      <div class="xp-caption"><span title="${esc(reference)}">${esc(reference)} · ${groups[group]} · ${unit()}</span>
        <span>${byStep?`${points.length} 个检查点 · 训练步数`:`${points.length} 份报告`}</span></div>
      ${trend(points,baseline,byStep)}
    </div>`;
  }
  function pause() {
    cancelAnimationFrame(playback);
    playback = 0;
    if ($("xp-play")) setPlay(false);
  }
  function reset() {
    ++request;
    cached = null;
    pause();
    $("xp-timeline").hidden = true;
    document.dispatchEvent(new CustomEvent("kuavo-twin-pose", {detail:null}));
  }
  function show({reports, warnings}) {
    const root = $("xp-content");
    const notes = warnings.map(x => `<p class="xp-warn">${esc(x)}</p>`).join("");
    if (!reports.length) {
      root.innerHTML = notes + `<div class="card xp-empty">${icon("file-chart-column")}<h3>尚未找到离线评测</h3>
        <p>将 GR00T 评测目录或 Kuavo-VLA 预测和样本文件放入当前训练输出目录，再点「重新读取」。</p></div>`;
      return;
    }
    const report = reports.find(r => r.id === active) || reports.find(r => r.scope === "v0") || reports[0];
    active = report.id;
    const peers = reports.filter(r => r.protocol === report.protocol);
    const held = report.episodes.filter(e => e.holdout === true);
    const useHeld = scope === "held" && held.length;
    const visible = useHeld ? held : report.episodes;
    const entry = visible.find(e => e.id === clip) || visible[0];
    if (clip !== entry.id) position=0;
    clip = entry.id;
    const maekey = useHeld ? "holdout_mae" : "overall_mae";
    const err = r => r[maekey]?.[group] ?? Infinity;
    const columns = Object.keys(groups);
    const byScore = peers.slice().sort((a,b) => err(a) - err(b));
    const rows = byScore.map(r => {
      const other = r.episodes.find(e => e.dataset === entry.dataset && e.episode === entry.episode &&
        e.frame === entry.frame && e.clip === entry.clip);
      const value = other?.mae?.[group], fixed = other?.baseline?.[group];
      const delta = Number.isFinite(value) && Number.isFinite(fixed) ? value - fixed : null;
      return `<tr class="${r === report ? "xp-on" : ""}"><td>
        <button data-report="${esc(r.id)}" class="xp-link">${esc(r.label)}</button></td>
        ${columns.map(k => `<td data-metric="${groups[k]}" class="${k===group ? "xp-main" : ""}">${fmt(r[maekey]?.[k])}</td>`).join("")}
        <td data-metric="片段 · ${groups[group]}">${fmt(value)}</td><td data-metric="相对保持" class="${tone(delta)}">
          ${delta > 0 ? "+" : ""}${fmt(delta)}</td><td data-metric="整报推理">${r.infer_ms_mean == null ? "—" : r.infer_ms_mean.toFixed(1)+" ms"}</td></tr>`;
    }).join("");
    const selection = [["all",`全部 · ${report.episodes.length}`]];
    if (held.length) selection.unshift(["held",`留出 · ${held.length}`]);
    const overlap = entry.source_overlap || [];
    root.innerHTML = `<div class="card xp-filter">
      <div class="xp-fields">
      ${option("report","评测报告", reports.map(r => [r.id,scopes[r.scope]+" / "+r.label]), active)}
      ${option("scope","统计范围",selection,useHeld ? "held" : "all")}
      ${option("clip","对照片段",visible.map(e => [e.id, e.clip+" · "+e.frames+" 帧"]),clip)}
      ${option("joint","关注部位",Object.entries(groups),group)}</div></div>
      ${overview(report,peers,entry,visible,maekey)}
      <div class="card xp-comparison">
      <div class="xp-heading"><h3>同协议对比 <small>${peers.length} 份</small></h3>
        <span class="xp-meta">${visible.reduce((n,r) => n+(r.valid_frames??r.frames),0)} / ${visible.reduce((n,r) => n+r.frames,0)} 有效帧 · 窗口 ${esc(report.horizon)} · 去噪步数 ${esc(report.denoising_steps ?? "未知")}</span></div>
      <div class="xp-scroll"><table><thead><tr><th>模型与检查点</th>
        ${columns.map(k=>`<th>${groups[k]}</th>`).join("")}
        <th>${esc(entry.clip)} · ${groups[group]}</th><th>相对保持</th><th>整份报告平均推理</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="xp-note">四个部位显示按有效帧加权的平均绝对误差，越小越好。「相对保持」为当前片段误差减去保持不动基线
        ${fmt(entry.baseline?.[group])}，负值表示改善。${entry.valid_windows == null ? "窗口计数未知。" :
          `当前片段有效窗口 ${entry.valid_windows}，无效 ${entry.invalid_windows}。`}</p>
      </div><div class="xp-notices">
      ${report.comparison_warning ? `<p class="xp-warn">${esc(report.comparison_warning)}</p>` : ""}
      ${report.scope === "v0" ? '<p class="xp-warn">V0 留出片段与训练片段来自相同原包，仅用于回归对照。</p>' : ""}
      ${overlap.length ? `<p class="xp-warn">${esc(entry.clip)} 与 ${esc(overlap.join("、"))} 同源。</p>` : ""}
      ${report.missing.length ? `<p class="xp-warn">缺少指定片段 ${esc(report.missing.join("、"))}</p>` : ""}
      ${notes}<p id="xp-track-note" role="status"></p></div>`;
    function redraw() {
      const focused = document.activeElement;
      const id = focused.id;
      const {checkpoint, report:chosen, average} = focused.dataset;
      pause();
      show({reports,warnings});
      if (id && $(id)) $(id).focus({preventScroll:true});
      else if (checkpoint || chosen || average) [...root.querySelectorAll("button")].find(b=>
        checkpoint ? b.dataset.checkpoint===checkpoint : chosen ? b.dataset.report===chosen :
          b.dataset.average===average)?.focus({preventScroll:true});
    }
    function pick(id) {
      const next = reports.find(r => r.id === id);
      if (next.protocol !== report.protocol) { clip = ""; scope = "held"; ghostKey=""; position=0; }
      active = id;
      redraw();
    }
    root.querySelectorAll("[data-report],[data-checkpoint]").forEach(b=>
      b.onclick=()=>pick(b.dataset.report||b.dataset.checkpoint));
    root.querySelectorAll("[data-average]").forEach(b=>b.onclick=()=>{
      const mode = b.dataset.average==="true";
      if (mode!==aggregate) { aggregate=mode; redraw(); }
    });
    $("xp-report").onchange = event => pick(event.target.value);
    $("xp-scope").onchange = event => { scope = event.target.value; redraw(); };
    $("xp-clip").onchange = event => { clip = event.target.value; position=0; redraw(); };
    $("xp-joint").onchange = event => { group = event.target.value; redraw(); };
    loadTrack(entry);
  }

  async function loadTrack(entry) {
    const serial = ++request;
    const note = $("xp-track-note");
    const key = `${active}:${clip}`;
    if (cached?.key!==key) {
      $("xp-timeline").hidden = true;
      document.dispatchEvent(new CustomEvent("kuavo-twin-pose", {detail:null}));
    }
    if (!entry.has_trace) {
      note.textContent = "缺少对应轨迹文件，仅展示报告汇总。";
      return;
    }
    note.textContent = "正在读取轨迹…";
    try {
      const t = cached?.key===key ? cached.t : await api("/api/experiments/trajectory?" + new URLSearchParams({report:active,episode:clip}));
      if (request !== serial) return;
      cached = {key,t};
      note.textContent = [
        t.pred ? "" : "未保存逐帧预测，仅回放记录、观测和保持基线。",
        t.valid?.includes(false) ? "阴影为无效窗口，已从预测、预测叠影和偏差峰值中排除。" : "",
      ].join("");
      t.unknownMask = entry.invalid_windows > 0 && !t.valid;
      $("xp-timeline").hidden = false;
      renderTrack(t);
    } catch (e) {
      if (serial === request) {
        $("xp-timeline").hidden=true;
        note.textContent=e.message;
      }
    }
  }

  function setPlay(playing) {
    const button = $("xp-play");
    button.innerHTML = icon(playing?"pause":"play");
    button.title = playing ? "暂停" : "播放";
    button.setAttribute("aria-label",button.title);
  }
  function renderTrack(t) {
    const [start,end] = t.groups[group], n = t.record.length;
    const names = Object.keys(series).filter(k => t[k]);
    const ghost = $("xp-ghost");
    const overlays = [...names.filter(k=>k!=="record").map(k=>[k,series[k]]),["none","关闭叠影"]];
    ghost.innerHTML = opts(overlays,overlays.some(([key])=>key===ghostKey)?ghostKey:t.pred?"pred":t.state?"state":"hold");
    const axes = Array.from({length:end-start}, (_,i)=>[String(start+i),`${groups[group]} · ${i+1}`]);
    const selected = axes[channels[group]??0] || axes[0];
    $("xp-transport").innerHTML = `<div class="xp-player">
        <button id="xp-back" aria-label="上一帧" title="上一帧">${icon("chevron-left")}</button>
        <button id="xp-play" class="act"></button>
        <button id="xp-forward" aria-label="下一帧" title="下一帧">${icon("chevron-right")}</button>
        <input id="xp-scrub" type="range" aria-label="帧号" min="0" max="${n-1}" value="0">
        <select id="xp-speed" aria-label="回放速度">${opts([.25,.5,1,2].map(x=>[x,x+"×"]),speed)}</select>
      </div>
      <div class="xp-caption"><output id="xp-clock" aria-live="off"></output>
        <span title="仅映射双臂 14 轴，头和腿保持参考姿态">双臂 14 轴 · ${esc(t.fps)} Hz</span></div>`;
    setPlay(false);
    $("xp-chart").innerHTML = `<div class="xp-heading"><h3>逐帧对照 <small>${unit()}</small></h3>
      <div class="xp-actions"><button id="xp-peak" class="xp-link"></button>
      ${option("channel","通道",axes,selected[0])}</div></div>
      <div id="xp-legend">${names.map(k=>`<button class="xp-${k}" data-series="${k}" aria-pressed="true">
        ${series[k]} <strong id="xp-val-${k}"></strong></button>`).join("")}</div>
      <div id="xp-plot" tabindex="0" role="slider" aria-label="逐帧对照游标"
        aria-valuemin="0" aria-valuemax="${n-1}" title="点选或拖动定位，方向键逐帧查看，空格键播放或暂停"></div>
      <div class="xp-phase-strip" aria-label="跳转至阶段起点">${t.phases.map(p=>`<button data-seek="${p.start}"
        title="${esc(p.name)} · 第 ${p.start} 帧" style="flex-grow:${p.end-p.start}">${esc(p.name)}</button>`).join("")}</div>`;
    const phases = t.phases.map(p => `<tr><td><button class="xp-link" data-seek="${p.start}">${esc(p.name)} ${icon("arrow-up-right")}</button></td>
      <td>${p.start} – ${p.end-1}</td><td>${p.valid_frames ?? "—"}</td><td>${fmt(p.mae?.[group])}</td><td>${fmt(p.baseline?.[group])}</td></tr>`);
    $("xp-phases").innerHTML = !phases.length ? "" : `<div class="card">
      <div class="xp-heading"><h3>${groups[group]} · 分阶段误差 <small>${unit()}</small></h3><span class="xp-meta">${({estimated:"自动估计，待复核",markers:"来自阶段标注"})[t.phase_source] || "阶段来源未知"}</span></div>
      <div class="xp-scroll"><table><thead><tr><th>阶段</th><th>帧号</th><th>有效帧</th><th>模型预测</th><th>保持不动</th></tr></thead>
      <tbody>${phases.join("")}</tbody></table></div></div>`;
    const scrub = $("xp-scrub"), plot = $("xp-plot");
    const phaseLinks = [...$("xp-timeline").querySelectorAll("[data-seek]")];
    const hidden = new Set();
    let frame = position, channel, y;
    const x = i=>i / Math.max(n-1,1)*1000;
    function pose(row) {
      if (!row) return null;
      const arms = [...row.slice(...t.groups.left_arm), ...row.slice(...t.groups.right_arm)];
      return arms.length===14 && arms.every(finite) ? [...Array(12).fill(0),...arms,0,0] : null;
    }
    function value(key,i) {
      return key==="pred" && t.valid?.[i]===false ? null : t[key][i][channel];
    }
    function seek(i) {
      frame = position = Math.max(0,Math.min(n-1,i));
      scrub.value = frame;
      plot.setAttribute("aria-valuenow",String(frame));
      plot.setAttribute("aria-valuetext",`第 ${frame} 帧，共 ${n} 帧`);
      $("xp-clock").textContent = `第 ${frame} / ${n-1} 帧 · ${(frame/t.fps).toFixed(2)} 秒`;
      $("xp-back").disabled = !frame;
      $("xp-forward").disabled = frame>=n-1;
      const phase = t.phases.find(p=>p.start<=frame && p.end>frame);
      $("xp-pose-phase").textContent = t.valid?.[frame]===false ? "无效窗口" :
        (t.phase_source==="estimated" ? "估计 · " : "") + (phase?.name||"");
      for (const b of phaseLinks) {
        const current = +b.dataset.seek===phase?.start;
        b.setAttribute("aria-current",String(current));
        b.closest("tr")?.classList.toggle("xp-on",current);
      }
      $("xp-cursor").style.left = x(frame)/10+"%";
      for (const key of names) {
        const v = value(key,frame);
        $("xp-val-"+key).textContent = fmt(v);
        const point = $("xp-dot-"+key);
        point.hidden = !finite(v) || hidden.has(key);
        if (finite(v)) point.style.top = y(v)/2+"%";
      }
      const detail = {joints:pose(t.record[frame]), ghost:ghost.value==="pred" && t.valid?.[frame]===false ? null : pose(t[ghost.value]?.[frame]), time:frame/t.fps};
      document.dispatchEvent(new CustomEvent("kuavo-twin-pose", {detail}));
    }
    function draw() {
      channel = +$("xp-channel").value;
      channels[group] = channel-start;
      let lo = Infinity, hi = -Infinity;
      for (const key of names) if (!hidden.has(key)) {
        for (let i=0;i<n;i++) {
          const v = value(key,i);
          if (finite(v)) {lo=Math.min(lo,v);hi=Math.max(hi,v);}
        }
      }
      if (!finite(lo)) {lo=0;hi=1;}
      const pad = (hi-lo)*.08 || .01;
      lo -= pad; hi += pad;
      y = v => 200*(hi-v)/(hi-lo);
      const grid = [0,.25,.5,.75,1].map(f=>
        `<div class="xp-guide" style="top:${f*100}%"><span>${(hi-f*(hi-lo)).toFixed(3)}</span></div>
         <span class="xp-tick" style="left:${f*100}%">${(f*(n-1)/t.fps).toFixed(1)} s</span>`);
      const bands = [];
      for (let i=0;i<n;i++) {
        if (t.valid?.[i]!==false) continue;
        const begin=i;
        while(t.valid?.[i+1]===false) i++;
        bands.push(`<rect x="${x(Math.max(0,begin-.5))}" width="${x(Math.min(n-1,i+.5))-x(Math.max(0,begin-.5))}" height="200" fill="var(--bad)" opacity=".13"/>`);
      }
      const lines = names.filter(k=>!hidden.has(k)).reverse().map(k=>{
        let move = true, path = "";
        for (let i=0;i<n;i++) {
          const v = value(k,i);
          if (!finite(v)) {move=true;continue;}
          path += (move?"M":"L")+x(i).toFixed(2)+" "+y(v).toFixed(2);
          move = false;
        }
        return `<path class="xp-${k}" d="${path}" fill="none" stroke="currentColor"
          vector-effect="non-scaling-stroke" stroke-width="${k==="record"?2.1:1.7}"/>`;
      });
      plot.innerHTML = `${grid.join("")}<svg viewBox="0 0 1000 200" preserveAspectRatio="none" role="img"
        aria-label="通道轨迹，点按或拖动定位帧">${bands.join("")}${lines.join("")}</svg>
        <div id="xp-cursor">${names.map(k=>`<i class="xp-${k}" id="xp-dot-${k}"></i>`).join("")}</div>`;
      const key = t.pred ? "pred" : "hold";
      let peak = -1, index = 0;
      t[key].forEach((row,i)=>{
        if (!finite(row[channel]) || t.valid?.[i]===false) return;
        const d = Math.abs(row[channel]-t.record[i][channel]);
        if (d>peak) {peak=d;index=i;}
      });
      $("xp-peak").hidden = peak<0 || t.unknownMask;
      $("xp-peak").innerHTML = `${icon("target")}${series[key]}偏差峰值 ${fmt(peak)}`;
      $("xp-peak").onclick = ()=>{pause(); seek(index);};
      seek(frame);
    }
    draw();
    function locate(event) {
      const box = plot.getBoundingClientRect();
      pause();
      seek(Math.round((event.clientX-box.left)/box.width*(n-1)));
    }
    plot.onkeydown = event=>{
      if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
      const next = {ArrowLeft:frame-1,ArrowDown:frame-1,ArrowRight:frame+1,ArrowUp:frame+1,Home:0,End:n-1};
      if (event.key===" ") { event.preventDefault(); if (!event.repeat) $("xp-play").click(); }
      else if (Object.hasOwn(next,event.key)) { event.preventDefault(); pause(); seek(next[event.key]); }
    };
    plot.onpointerdown = event=>{
      if (event.button!==0) return;
      plot.focus({preventScroll:true});
      plot.setPointerCapture(event.pointerId);
      locate(event);
    };
    plot.onpointermove = event=>{ if (plot.hasPointerCapture(event.pointerId)) locate(event); };
    ghost.onchange = ()=>{ghostKey=ghost.value;seek(frame);};
    $("xp-channel").onchange = draw;
    $("xp-speed").onchange = event=>{speed=+event.target.value;};
    $("xp-back").onclick = ()=>{pause();seek(frame-1);};
    $("xp-forward").onclick = ()=>{pause();seek(frame+1);};
    scrub.oninput = ()=>{pause();seek(+scrub.value);};
    for (const b of phaseLinks) b.onclick=()=>{
      pause(); seek(+b.dataset.seek);
      if (b.closest("#xp-phases")) $("xp-model").scrollIntoView({block:"start"});
    };
    $("xp-legend").querySelectorAll("[data-series]").forEach(b=>b.onclick=()=>{
      const key = b.dataset.series;
      if (hidden.has(key)) hidden.delete(key);
      else if (hidden.size<names.length-1) hidden.add(key);
      b.setAttribute("aria-pressed",String(!hidden.has(key)));
      draw();
    });
    $("xp-play").onclick = ()=>{
      if (playback) return pause();
      if (frame>=n-1) seek(0);
      let last = performance.now(), at = frame;
      setPlay(true);
      function tick(now) {
        at += (now-last)/1000*t.fps*speed;
        last = now;
        if (Math.floor(at)!==frame) seek(Math.floor(at));
        if (frame>=n-1 || document.hidden || $("experiments").hidden) return pause();
        playback = requestAnimationFrame(tick);
      }
      playback = requestAnimationFrame(tick);
    };
  }
  document.addEventListener("visibilitychange",()=>{if (document.hidden) pause();});
  return {show, reset};
})();
