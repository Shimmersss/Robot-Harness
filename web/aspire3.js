"use strict";

// 此页只调用离线实验 API。选择历史版本或重算观测都不会启动新一轮试验。
(() => {
  const $ = id => document.getElementById(id);
  const all = selector => document.querySelectorAll(selector);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[ch]);
  const url = (action, args) => "/api/aspire3/" + action + "?" + new URLSearchParams(args);
  const labels = {
    grasp_dx: "抓取前移", grasp_dy: "抓取外移", grasp_dz: "抓取上移",
    approach_back: "接近后移", approach_side: "接近外移", approach_up: "接近上移",
    lift_clearance: "抬升余量", release_clearance: "释放余量", release_dx: "释放前移", release_dy: "释放外移",
    none: "无扰动", offset: "首帧偏移", empty_grasp: "首次空抓", drop: "提前松手", all: "四种扰动条件",
    left: "左臂", right: "右臂", both: "双侧", baseline: "初始", feedback: "闭环", best: "优选",
    compare: "闭环对照", evolve: "策略进化", evolution: "策略进化", candidate: "候选", holdout: "留出", train: "训练",
    starting: "准备中", running: "运行中", completed: "已完成", cancelled: "已停止", interrupted: "已中断", failed: "出错",
    initial: "初始定位", approach: "接近", realign: "纠偏", grasp: "抓取", lift: "抬升", transfer: "转移",
    release: "释放", retreat: "撤离", retry: "重试", finish: "结束", randomized: "随机摆位", box: "方块入盒",
  };
  const label = key => Object.hasOwn(labels, key) ? labels[key] : key;
  const number = (x, digits = 4) => Number.isFinite(x) ? String(+x.toFixed(digits)) : "—";
  const mm = x => number(x * 1000, 3);
  const tally = s => s?.total ? (s.successes ?? s.success) + " / " + s.total : "—";
  const date = x => new Date(typeof x === "number" ? x * 1000 : x).toLocaleString("zh-CN",
    {month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false});
  const metrics = pairs => `<div class="metrics">${pairs.map(([key, value]) =>
    `<div><small>${esc(key)}</small><strong>${esc(value)}</strong></div>`).join("")}</div>`;
  function table(headers, rows) {
    const cells = (row, tag) => "<tr>" + row.map(x => `<${tag}>${esc(x)}</${tag}>`).join("") + "</tr>";
    return `<div class="scroll"><table><thead>${cells(headers, "th")}</thead>
      <tbody>${rows.map(row => cells(row, "td")).join("")}</tbody></table></div>`;
  }
  const paramsTable = (params, initial) => table(["参数", "初始值 (mm)", "当前值 (mm)"],
    Object.entries(params || {}).map(([k, v]) => [label(k), mm(initial?.[k] ?? v), mm(v)]));
  const skillName = s => [s.reusable ? label(s.kind) : "旧版记录", label(s.arm), label(s.scene), "v" + s.version].filter(Boolean).join(" · ");
  const ref = s => s.skill_id + "/" + s.version;
  const active = j => ["starting", "running"].includes(j.status);
  const title = j => label(j.config.mode) + " · " + (j.config.mode === "compare" ?
    label(j.config.disturbance) : j.config.generations + " 代 × " + j.config.population + " 候选");

  async function api(action, values, method = "GET") {
    const post = method === "POST";
    const response = await fetch(url(action, post ? {} : values), post ? {
      method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(values),
    } : {});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "请求失败");
    return data;
  }
  const post = (action, values) => api(action, values, "POST");
  function report(e) {
    $("error").hidden = false;
    $("error").textContent = e.message;
  }
  const act = fn => async ev => {
    $("error").hidden = true;
    $("notice").textContent = "";
    try { await fn(ev); } catch (e) { report(e); }
  };

  let catalog, mode = "compare", selected, job, episode, episodeId, timer, poll;
  let episodes = [], picked = false;
  let revision = 0, libraryRevision = 0, frameRequest = 0;
  const choices = new Map();
  function showParams() {
    const params = choices.get($("seed-skill").value)?.params || catalog.defaults;
    $("param-inputs").innerHTML = Object.entries(params).map(([k, v]) => {
      const [low, high] = catalog.bounds[k];
      return `<label>${esc(label(k))}<input type="number" required step="any" data-param="${esc(k)}"
        value="${mm(v)}" min="${mm(low)}" max="${mm(high)}"></label>`;
    }).join("");
  }
  function setChoices(skills, use) {
    const selectedRef = use ? ref(use) : $("seed-skill").value;
    const previous = use || choices.get(selectedRef);
    choices.clear();
    for (const skill of [...skills, previous]) if (skill?.reusable) choices.set(ref(skill), skill);
    $("seed-skill").replaceChildren(new Option("内置抓取参数", ""));
    for (const [key, skill] of choices) $("seed-skill").add(new Option(skillName(skill), key));
    $("seed-skill").value = selectedRef;
    if (use || !$("param-inputs").children.length) showParams();
  }
  function changeMode(value) {
    mode = value;
    const compare = mode === "compare";
    all("[data-mode-id]").forEach(el => el.setAttribute("aria-pressed", el.dataset.modeId === mode));
    for (const section of ["compare", "evolve"]) {
      $(section + "-fields").hidden = section !== mode;
      all("#" + section + "-fields :is(input,select)").forEach(el => el.disabled = section !== mode);
    }
    $("mode-info").textContent = compare ? "同一摆位，分别执行首帧定位和闭环策略。" : "只用训练场景选优，再和初始策略一起复测留出场景。";
    $("start").querySelector("span").textContent = compare ? "开始对照" : "开始进化";
    cost();
  }
  function cost() {
    const n = id => Number($(id).value);
    const count = mode === "compare" ? 2 * n("repeats") * ($("arm").value === "both" ? 2 : 1) *
      ($("disturbance").value === "all" ? 4 : 1) :
      (1 + n("generations") * n("population")) * n("train_cases") + 2 * n("holdout_cases");
    $("cost").textContent = "预计 " + count + " 个物理回合 · " + (mode === "compare" ? "保留 RGB-D" : "保留轨迹与评分");
  }
  function config() {
    const body = {mode, params: {}};
    all("#settings input[data-param]").forEach(el => {
      if (el.valueAsNumber !== Number(el.defaultValue)) body.params[el.dataset.param] = el.valueAsNumber / 1000;
    });
    all("#" + mode + "-fields :is(input,select)").forEach(el => {
      body[el.id.endsWith("-seed") ? "seed" : el.id] = el.type === "number" ? el.valueAsNumber : el.value;
    });
    const skill = choices.get($("seed-skill").value);
    if (skill) Object.assign(body, {skill_id: skill.skill_id, version: skill.version});
    return body;
  }
  function summarize(s) {
    if (!s?.episodes.length) return active(job) ? '<p>正在准备场景。每个回合结束后都会保存进度。</p>' : '<p>没有已完成的回合。</p>';
    if (s.feedback) {
      const stats = metrics([["首帧策略成功", tally(s.baseline)], ["闭环成功", tally(s.feedback)],
        ["重试后成功", s.feedback.recovered], ["改善 / 退步", s.improved + " / " + s.regressed]]);
      return stats + `<div class="score-bars">${Object.entries(s.per_disturbance).map(([name, group]) =>
        `<div><div class="head"><b>${esc(label(name))}</b><small>${group.baseline} → ${group.feedback} / ${group.pairs}</small></div>
        <progress aria-label="${esc(label(name))}闭环成功数" value="${group.feedback}" max="${group.pairs}"></progress></div>`
      ).join("")}</div><p class="quiet">只统计已配对场景。每组显示首帧 → 闭环成功数 / 场景数。</p>`;
    }
    const a = s.baseline, b = s.best;
    if (!a?.train || !b?.train) return "<p>正在评测初始策略。</p>";
    const stats = metrics([["初始 · 留出成功", tally(a.holdout)], ["优选 · 留出成功", tally(b.holdout)],
      ["初始 · 留出均分", number(a.holdout?.mean_score)], ["优选 · 留出均分", number(b.holdout?.mean_score)]]);
    const generations = s.generations.map(g => [g.generation, g.best_id, number(g.best_score),
      number(100 * g.success_rate, 1) + "%", g.candidates.length]);
    const trend = table(["代", "训练优选", "均分", "成功率", "候选数"], [
      ["初始", a.id, number(a.train.mean_score), number(a.train.success_rate * 100, 1) + "%", "—"], ...generations]);
    const holdout = s.comparison?.holdout;
    const paired = holdout ? `<p>留出 ${holdout.pairs} 组 · 改善 ${holdout.improved} 组 · 退步 ${holdout.regressed} 组</p>` : "";
    const winner = b.id === a.id ? "训练结果保留初始策略" : "按训练成绩选中 " + esc(b.id);
    return stats + paired + `<p>${winner}。留出成绩只用于最终比较。</p>${trend}
      <details><summary>参数变化 · 毫米</summary>${paramsTable(b.params, a.params)}</details>`;
  }
  function shortcuts() {
    const row = episodes.find(r => r.id === episodeId);
    const peer = row && episodes.find(r => row.pair ? r.pair === row.pair && r.id !== row.id :
      row.split === "holdout" && r.split === "holdout" && r.case_id === row.case_id && r.role !== row.role);
    $("counterpart").hidden = !peer;
    if (peer) {
      $("counterpart").textContent = row.pair ? (peer.role === "baseline" ? "看同组首帧策略" : "看同组闭环") :
        "看同组" + label(peer.role) + "策略";
      $("counterpart").dataset.target = peer.id;
    }
    const failures = episodes.filter(r => !r.success);
    $("failure").hidden = !failures.length;
    if (failures.length) {
      const index = episodes.indexOf(row);
      const next = episodes.slice(index + 1).find(r => !r.success) || failures[0];
      $("failure").textContent = "定位失败回合 · " + failures.length;
      $("failure").dataset.target = next.id;
    }
  }
  function optionName(row) {
    const context = row.pair ? ["组 " + row.pair, label(row.disturbance), row.role === "baseline" ? "首帧" : "闭环"] :
      [label(row.split), label(row.role), row.candidate_id, row.seed];
    return [...context, label(row.arm), row.recovered ? "重试后成功" : row.success ? "成功" : "失败"].join(" · ");
  }
  function chooseEpisode(id) {
    // 按页创建选项，长实验也能跳到指定回合或跨页定位失败。
    const size = 200;
    const page = Math.floor(episodes.findIndex(r => r.id === id) / size);
    const ranges = $("episode-pages");
    const pages = Math.ceil(episodes.length / size);
    ranges.hidden = pages <= 1;
    if (ranges.options.length !== pages || ranges.dataset.total !== String(episodes.length)) {
      ranges.replaceChildren();
      for (let i = 0; i < pages; i++) {
        ranges.add(new Option("回合 " + (i * size + 1) + " – " + Math.min((i + 1) * size, episodes.length), i * size));
      }
      ranges.dataset.total = episodes.length;
    }
    ranges.value = page * size;
    const rows = episodes.slice(page * size, (page + 1) * size);
    const list = $("episodes");
    if (!episodeId || list.options.length !== rows.length || list.options[0]?.value !== rows[0].id) {
      list.replaceChildren(...rows.map(row => new Option(optionName(row), row.id)));
    }
    list.value = id;
  }
  async function showJob(detail) {
    const {job: j, summary} = detail;
    const finished = active(job || {}) && j.status === "completed";
    job = j;
    $("job-title").textContent = title(j);
    $("job-state").textContent = j.stopping ? "本回合结束后停止" : label(j.status);
    $("job-state").dataset.state = j.status;
    $("job-info").textContent = [date(j.created), "种子 " + j.config.seed,
      j.config.mode === "compare" ? label(j.config.arm) + " · 最多 " + j.config.max_attempts + " 次尝试" :
        "训练 " + j.config.train_cases + " · 留出 " + j.config.holdout_cases,
      j.initial_source ? "技能 v" + j.initial_source.version :
        Object.keys(j.initial_params).some(k => j.initial_params[k] !== catalog.defaults[k]) ? "自定义参数" : "内置参数"].join(" · ");
    $("cancel").hidden = !active(j) || j.stopping;
    $("resume").hidden = active(j) || j.status === "completed";
    $("progress").max = j.total;
    $("progress").value = j.done;
    $("done").textContent = j.done + " / " + j.total + " 回合";
    $("download").href = url("experiment", {id: j.id});
    $("problem").hidden = !j.error && !j.memory_error;
    $("problem").textContent = j.error || j.memory_error || "";
    $("summary").innerHTML = summarize(summary);
    $("remember").hidden = j.status !== "completed";
    $("memory-note").textContent = j.skill ? "已记入技能库 · v" + j.skill.version : "尚未记入技能库";
    $("save").hidden = !!j.skill;
    $("open-skill").hidden = !j.skill;
    const rows = episodes = summary?.episodes || [];
    $("trace-card").hidden = !rows.length;
    if (!rows.length) return;
    const chosen = (!(finished && !picked) && rows.find(row => row.id === episodeId)) ||
      rows.find(row => row.role === "best") || rows.find(row => row.recovered) ||
      rows.find(row => row.role === "best" || row.role === "feedback") || rows[0];
    chooseEpisode(chosen.id);
    if (episodeId !== chosen.id || !episode) await showEpisode(chosen.id);
    else shortcuts();
  }

  async function refresh(id = selected) {
    clearTimeout(poll);
    const current = ++revision;
    let delay = 1350;
    try {
      await update(current, id);
    } catch (err) {
      if (current !== revision) return;
      delay = 3000;
      throw err;
    } finally {
      if (current === revision && (!catalog || catalog.jobs.some(active))) {
        poll = setTimeout(act(() => refresh()), delay);
      }
    }
  }
  async function update(current, id) {
    const data = await api("catalog");
    if (current !== revision) return;
    const archived = catalog?.jobs.some(old => active(old) && data.jobs.some(j => j.id === old.id && !active(j)));
    catalog = data;
    if (!$("param-inputs").children.length) showParams();
    // 技能库临时不可读时，实验和停止按钮仍然可用。
    api("skills").then(result => {
      if (current === revision) setChoices(result.skills);
    }).catch(e => { if (current === revision) report(e); });
    if (archived && !$("library").hidden) library().catch(report);
    $("start").disabled = !!data.preview || !!data.missing.length;
    $("warning").hidden = !$("start").disabled;
    $("warning").textContent = data.preview ? "预览模式。请用本机离线入口启动仿真实验。" :
      "缺少仿真依赖或模型 · " + data.missing.join("、");
    const next = data.jobs.find(j => j.id === id) || data.jobs[0];
    if (selected !== next?.id) {
      stop();
      selected = next?.id;
      episode = episodeId = job = null;
      picked = false;
      ++frameRequest;
      $("result").hidden = true;
    }
    $("empty").hidden = !!next;
    $("history").innerHTML = data.jobs.map(j =>
      `<button type="button" data-job="${esc(j.id)}" aria-pressed="${j.id === selected}">${esc(title(j))}
       <small>${date(j.created)} · 种子 ${j.config.seed} · ${esc(label(j.status))} · ${j.done}/${j.total}</small></button>`).join("") || "<p>暂无本机记录</p>";
    if (!next) return;
    if (job?.id === next.id && !active(next) && job.status === next.status && !job.memory_error && data.jobs.some(active)) return;
    const detail = await api("experiment", {id: selected});
    if (current !== revision) return;
    $("result").hidden = false;
    await showJob(detail);
  }


  // 图中位置来自相机估计与手部遥测，缺测时不补入模拟器真值。
  function projection(frames, index) {
    const frame = frames[index];
    const x = p => 202 - p[1] * 360;
    const y = p => 264 - p[0] * 360;
    const point = p => x(p) + "," + y(p);
    const hand = frames.map(f => f.tcp_xyz).slice(0, index + 1).filter(Boolean);
    const block = frame.block_xyz, box = frame.box_xyz;
    let axes = "";
    for (const val of [-.4, -.2, 0, .2, .4]) {
      const pos = x([0, val]);
      axes += `<path d="M${pos} 14V238" stroke="var(--line)"/><text x="${pos}" y="253" text-anchor="middle">${val}</text>`;
    }
    for (const val of [.1, .2, .3, .4, .5, .6]) {
      const pos = y([val, 0]);
      axes += `<path d="M34 ${pos}H371" stroke="var(--line)"/><text x="10" y="${pos + 3}">${val}</text>`;
    }
    const [w, h] = (frame.box_span_xy || [.17, .17]).map(v => v * 360);
    $("path").innerHTML = `<svg viewBox="0 0 384 266" role="img" aria-label="手部行进轨迹，横向为基座 Y 轴，纵向为 X 轴">
      ${axes}<text x="10" y="24">X</text><text x="365" y="253">Y</text>
      ${box ? `<rect x="${x(box)-h/2}" y="${y(box)-w/2}" width="${h}" height="${w}" rx="4" fill="var(--ok)" fill-opacity=".12" stroke="var(--ok)" stroke-width="2"/>` : ""}
      ${block ? `<rect x="${x(block)-8}" y="${y(block)-8}" width="16" height="16" rx="3" fill="#ef8d29"/>` : ""}
      <polyline points="${hand.map(point).join(" ")}" stroke="var(--accent)" stroke-width="2.5" fill="none" stroke-linejoin="round"/>
      ${hand.map((p, i) => `<circle cx="${x(p)}" cy="${y(p)}" r="${i === hand.length - 1 ? 6 : 3}" fill="var(--accent)" stroke="var(--panel)"/>`).join("")}
    </svg>`;
  }
  function stop() {
    clearInterval(timer);
    timer = null;
    $("play").setAttribute("aria-label", "播放");
    $("play").querySelector("use").setAttribute("href", "/icons.svg#play");
  }
  function frame(index) {
    if (!episode) return;
    const f = episode.trace[index];
    const last = episode.trace.length - 1;
    $("scrub").max = last;
    $("scrub").value = index;
    $("time").textContent = (index + 1) + "/" + (last + 1) + " · " + number(f.timestamp_s, 2) + " s";
    $("prev").disabled = !index;
    $("next").disabled = index === last;
    $("play").disabled = !last;
    if (index === last) stop();
    $("photo").hidden = $("verify").hidden = !f.image;
    if (f.image) $("rgb").src = url("frame", {id: selected, episode: episodeId, index});
    projection(episode.trace, index);
    const coords = p => p ? p.map(n => number(n, 3)).join(", ") : "未观测到";
    const delta = f.correction_xyz ? " · 修正 " + mm(Math.hypot(...f.correction_xyz)) + " mm" : "";
    $("phase").innerHTML = `<b>第 ${esc(f.attempt)} 次 · ${esc(label(f.stage))}</b>${esc(f.message)}
      <small>手部 [${coords(f.tcp_xyz)}] · 方块 [${coords(f.block_xyz)}] m${delta}</small>`;
  }
  async function showEpisode(id) {
    const request = ++frameRequest;
    stop();
    episodeId = id;
    episode = null;
    $("matched").textContent = "";
    $("trace-card").setAttribute("aria-busy", "true");
    $("trace-error").hidden = true;
    $("playback").hidden = true;
    let row;
    try {
      row = await api("episode", {id: selected, episode: id});
    } catch (e) {
      if (request === frameRequest) {
        $("trace-error").hidden = false;
        $("trace-error").textContent = e.message + "。可切换回合或点击页面顶部刷新。";
      }
      return;
    } finally {
      if (request === frameRequest) $("trace-card").removeAttribute("aria-busy");
    }
    if (request !== frameRequest) return;
    episode = row;
    shortcuts();
    $("playback").hidden = false;
    const ev = row.evaluation;
    $("outcome").innerHTML = `<span class="tag ${row.success ? "good" : "bad"}">${row.recovered ? "重试后成功" :
      row.success ? "通过验收" : "未通过"}</span><span>${esc(label(row.arm))} · ${row.attempts} 次尝试</span>
      <span>最高抬升 ${mm(ev.max_block_lift_m)} mm</span><span>得分 ${number(row.fitness_score)}</span>
      ${ev.box_wall_hit_steps ? `<span class="tag bad">接触盒壁 ${ev.box_wall_hit_steps} 步</span>` : ""}`;
    $("events").innerHTML = row.events.map(e =>
      `<button type="button" data-frame="${esc(e.frame_index)}">#${Number(e.frame_index) + 1}　${esc(e.message)}</button>`).join("");
    $("evidence").innerHTML = metrics([["方块入盒", ev.inside_box ? "是" : "否"], ["盒体直立", ev.box_upright ? "是" : "否"],
      ["盒体位移 mm", mm(ev.box_shift_m)], ["倾角 °", number(ev.box_tilt_deg, 2)]]) +
      `<p>桌面碰撞 ${ev.table_collision_steps} 步 · 自碰 ${ev.self_collision_count} 次 · 逆解失败 ${ev.ik_failures} 次</p>` +
      (ev.diagnoses.length ? "<ul>" + ev.diagnoses.map(d => "<li>" + esc(d) + "</li>").join("") + "</ul>" : "") +
      paramsTable(row.params, job.initial_params);
    frame(0);
  }
  function seek(value) {
    picked = true;
    stop();
    frame(Number(value));
  }
  $("play").onclick = () => {
    if (timer || !episode) return stop();
    if ($("scrub").value === $("scrub").max) frame(0);
    $("play").setAttribute("aria-label", "暂停");
    $("play").querySelector("use").setAttribute("href", "/icons.svg#pause");
    timer = setInterval(() => frame($("scrub").valueAsNumber + 1), 760);
  };
  $("prev").onclick = () => seek($("scrub").valueAsNumber - 1);
  $("next").onclick = () => seek($("scrub").valueAsNumber + 1);
  $("scrub").oninput = ev => seek(ev.target.value);
  $("events").onclick = ev => {
    const el = ev.target.closest("[data-frame]");
    if (el) seek(el.dataset.frame);
  };
  $("episode-pages").onchange = $("episodes").onchange = $("counterpart").onclick = $("failure").onclick = act(ev => {
    picked = true;
    const el = ev.currentTarget;
    const id = el.id === "episode-pages" ? episodes[el.value].id : el.dataset.target || el.value;
    chooseEpisode(id);
    return showEpisode(id);
  });
  $("replay").onclick = act(async () => {
    const key = frameRequest;
    $("replay").disabled = true;
    try {
      const r = await post("replay", {id: selected, episode: episodeId});
      if (key !== frameRequest) return;
      $("matched").classList.toggle("bad", !r.ok);
      $("matched").textContent = r.ok ? r.frame_count + " 帧感知重算一致" :
        "不一致帧 · " + r.mismatches.map(i => i + 1).join("、");
    } finally { $("replay").disabled = false; }
  });


  let skillId, skillVersion, search;
  function page(library) {
    stop();
    clearTimeout(search);
    if (!library) ++libraryRevision;
    $("lab").hidden = library;
    $("library").hidden = !library;
    $("heading").textContent = library ? "技能记忆" : "方块入盒";
    $("caption").textContent = library ? "本机版本库 · 仿真证据与旧版经验分开记录" : "Kuavo 4 Pro · MuJoCo 双臂仿真 · 不连接机器人";
    all("[data-page]").forEach(b => b.setAttribute("aria-pressed", (b.dataset.page === "library") === library));
  }
  async function diff(skill, from, key) {
    const d = await api("diff", {skill_id: skill.skill_id, a: from, b: skill.version});
    if (libraryRevision !== key || $("vs").value !== String(from)) return;
    const changed = Object.entries(d.changes).map(([name, v]) => [label(name), mm(v.before), mm(v.after), mm(v.delta)]);
    const lines = [];
    for (const split of ["train", "holdout"]) {
      const delta = d[split + "_delta"];
      if (delta == null) continue;
      lines.push(label(split) + (d[split + "_same_cases"] ? "成功率变化 " + number(100 * delta, 2) + " 个百分点" :
        "样本不一致或无法确认，不直接比较成功率"));
    }
    $("diff").innerHTML = "<p>" + lines.join(" · ") + "</p>" + (changed.length ?
      table(["参数 (mm)", "v" + from, "v" + skill.version, "变化"], changed) : "<p>参数相同</p>");
  }
  async function library(target = skillId, version = skillVersion) {
    const key = ++libraryRevision;
    page(true);
    const {skills} = await api("skills", {query: $("search").value, arm: $("filter-arm").value});
    if (key !== libraryRevision) return;
    const family = skills.find(s => s.skill_id === target) || skills[0];
    skillId = family?.skill_id;
    $("skills").innerHTML = skills.map(s => `<button type="button" data-skill="${esc(s.skill_id)}" aria-pressed="${s.skill_id === skillId}">
      ${esc(s.title || skillName(s))}<small>${esc(s.reusable ? (s.holdout.total ? "留出 " + tally(s.holdout) : "对照 " + tally(s.train)) :
        "旧版 · 仅查阅")} · ${date(s.created_at)}${s.pinned ? " · 已固定" : ""}</small></button>`).join("") || "<p>没有匹配的技能</p>";
    const card = $("version-detail");
    if (!family) {
      card.innerHTML = "<h2>尚无记录</h2><p>实验完成后自动存档。可在这里比较历史版本或选作下一次仿真的初始参数。</p>";
      return;
    }
    const {versions} = await api("history", {skill_id: skillId});
    if (key !== libraryRevision) return;
    const s = versions.find(v => v.version === version && target === family.skill_id) || family;
    skillVersion = s.version;
    const other = versions.filter(v => v.version !== s.version);
    const same = s.active && s.pinned;
    const failures = Object.entries(s.failures || {}).map(([k, n]) => label(k) + " × " + n).join("、");
    const runs = s.run_ids.filter(id => catalog.jobs.some(j => j.id === id));
    card.innerHTML = `<div class="head"><h2>${esc(s.title || skillName(s))}</h2>
      <span class="tag">${s.active ? (s.pinned ? "当前固定" : "当前版本") : "历史版本"}</span></div>
      <p>${esc(label(s.task))} · ${esc(s.source)} · ${date(s.created_at)}</p>
      <div id="versions">${versions.map(v =>
        `<button type="button" data-version="${v.version}" aria-pressed="${v.version === s.version}">v${v.version}${v.active ? " · 当前" : ""}</button>`).join("")}</div>
      ${s.reusable ? `<div class="head"><button type="button" id="use" class="act">用此版本做实验</button>
        <button type="button" class="ghost" id="pin">${same ? "取消固定，跟随最新" : s.version < family.version ? "回退并固定" : "固定此版本"}</button></div>
        ${metrics([[s.kind === "feedback" ? "闭环成功" : "训练成功", tally(s.train)], ["留出成功", tally(s.holdout)],
          ["重试后成功", s.recoveries], ["留出均分", number(s.holdout.mean_score)]])}
        <p>失败记录 · ${esc(failures || "无")}</p>
        ${s.initial_source ? `<p>继承自 ${esc(s.initial_source.skill_id)} · v${esc(s.initial_source.version)}</p>` : ""}
        ${other.length ? `<div class="head"><h3>版本比较</h3><select id="vs" aria-label="参照版本" class="compact">
          ${other.map(v => `<option value="${v.version}">对比 v${v.version}</option>`).join("")}</select></div><div id="diff"></div>` : ""}
        <details><summary>查看全部参数</summary>${paramsTable(s.params, catalog.defaults)}</details>` :
        `<p>${s.trust === "reviewed" ? "旧版已复核" : "旧版待验证"} · 仅用于查阅，无可复用仿真参数</p><p>${esc(s.note)}</p>`}
      ${runs.map((id, i) => `<button type="button" class="text-link" data-job="${esc(id)}">查看来源实验 ${i + 1} ↗</button>`).join("")}`;
    all("[data-version]").forEach(b => b.onclick = act(() => library(skillId, Number(b.dataset.version))));
    if (!s.reusable) return;
    $("use").onclick = act(async () => {
      setChoices([...choices.values()], s);
      page(false);
      $("notice").textContent = "已载入 " + skillName(s);
      $("seed-skill").focus();
    });
    $("pin").onclick = act(async () => {
      const change = !same && s.version < family.version ? "rollback" : "pin";
      const row = await post(change, {skill_id: s.skill_id, version: same ? null : s.version});
      await refresh();
      await library(row.skill_id, row.version);
    });
    if (other.length) {
      $("vs").onchange = act(() => diff(s, $("vs").value, key));
      await diff(s, $("vs").value, key);
    }
  }
  function openLibrary(id, version) {
    $("search").value = $("filter-arm").value = "";
    return library(id, version);
  }
  $("search").oninput = () => {
    clearTimeout(search);
    search = setTimeout(act(() => library()), 220);
  };
  $("filter-arm").onchange = act(() => library());
  $("skills").onclick = act(ev => {
    const el = ev.target.closest("[data-skill]");
    if (el) return library(el.dataset.skill, null);
  });
  $("version-detail").onclick = $("history").onclick = act(async ev => {
    const el = ev.target.closest("[data-job]");
    if (!el) return;
    page(false);
    await refresh(el.dataset.job);
    $("result").scrollIntoView({block: "nearest"});
  });
  $("open-skill").onclick = act(() => openLibrary(job.skill.skill_id, job.skill.version));
  all("[data-page]").forEach(el => el.onclick = act(() => {
    if (el.dataset.page === "library") return library();
    page(false);
    return refresh();
  }));
  all("[data-mode-id]").forEach(el => el.onclick = () => changeMode(el.dataset.modeId));
  $("seed-skill").onchange = $("param-reset").onclick = showParams;
  $("settings").oninput = cost;
  $("settings").addEventListener("invalid", ev => {
    if (ev.target.hasAttribute("data-param")) $("tuning").open = true;
  }, true);
  $("settings").onsubmit = act(async ev => {
    ev.preventDefault();
    $("start").disabled = true;
    try {
      const j = await post("start", config());
      await refresh(j.id);
      $("result").scrollIntoView({block: "nearest"});
    } finally { $("start").disabled = !!catalog.preview || !!catalog.missing.length; }
  });
  for (const action of ["resume", "cancel", "save"]) {
    $(action).onclick = act(async () => {
      $(action).disabled = true;
      try {
        const result = await post(action, {id: selected});
        await refresh();
        if (action === "save") await openLibrary(result.skill_id, result.version);
      } finally { $(action).disabled = false; }
    });
  }
  $("reload").onclick = act(async () => {
    await refresh();
    if (!$("library").hidden) await library();
  });
  changeMode("compare");
  act(() => refresh())();
})();
