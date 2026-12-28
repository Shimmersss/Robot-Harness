// 自动采集页：值守录制、切段打标签、生成数据集。
(() => {
  const ACTIVE = ["running", "finishing"];
  const OUTCOME = {success: ["成功", "good"], failure: ["失败", "bad"], unsure: ["不确定", "warn"]};
  const VERDICT = {waiting: ["还没开始", ""], running: ["进行中", "good"], finished: ["已结束", "warn"]};
  const PHASE = {
    connecting: ["连接中", ""], starting: ["准备中", ""], armed: ["等待开始", ""], recording: ["录制中", "good"],
    closing: ["正在收尾", "warn"], saving: ["正在保存", "warn"], stopped: ["已停止", ""],
  };
  const DECIDER = {model: "模型", local: "本地兜底", manual: "手动"};
  const EFFORTS = {minimal: "最低", low: "低", medium: "中", high: "高", xhigh: "很高", auto_max: "最高", default: "服务端默认"};
  const badge = ([text, tone]) => `<span class="data-badge" data-tone="${tone}">${esc(text)}</span>`;
  const seconds = value => Number.isFinite(value) ? value.toFixed(1) + " 秒" : "—";
  const pickers = {};
  let jobs = {}, list = [], loaded = false, timer = null, seen = {};

  function fail(id, error) {
    $(id).textContent = error ? error.message || error : "";
    $(id).hidden = !error;
  }

  // ---- 模型选择 ----

  function buildPicker(root, name, effort) {
    root.innerHTML = `<label>模型配置<select></select></label>
      <label>模型名<input type="text" maxlength="160" list="models-${name}"><datalist id="models-${name}"></datalist></label>
      <label>思考档位<select>${Object.entries(EFFORTS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>`;
    const [profile, level] = root.querySelectorAll("select"), model = root.querySelector("input"), options = root.querySelector("datalist");
    const saved = JSON.parse(localStorage.getItem("collect-model-" + name) || "{}");
    level.value = saved.effort || effort;
    let profiles = [];
    const change = keep => {
      const item = profiles.find(p => p.id === profile.value);
      options.innerHTML = (item?.models || []).map(m => `<option value="${esc(m)}">`).join("");
      model.value = keep || item?.model || "";
    };
    profile.onchange = () => change();
    pickers[name] = {
      fill(data) {
        profiles = data.profiles;
        profile.innerHTML = profiles.map(p => `<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.model)}</option>`).join("");
        const known = profiles.some(p => p.id === saved.profile);
        profile.value = known ? saved.profile : data.active_id;
        change(known ? saved.model : "");
      },
      value() {
        const value = {profile: profile.value, model: model.value.trim(), effort: level.value};
        try { localStorage.setItem("collect-model-" + name, JSON.stringify(value)); } catch (e) {}
        return value;
      },
    };
  }

  // ---- 1 自动录制 ----

  function renderWatch(job) {
    const running = ACTIVE.includes(job?.status);
    $("watch-form").hidden = running;
    $("watch-live").hidden = !running;
    if (!job) return;
    if (running) {
      const phase = job.status === "finishing" ? ["正在处理录制", "warn"] : PHASE[job.phase] || [job.phase, ""];
      $("watch-phase").textContent = phase[0];
      $("watch-phase").dataset.tone = phase[1];
      $("watch-clock").textContent = job.phase === "recording" && job.started_s !== null ? seconds(job.clock - job.started_s) : "";
      $("watch-message").textContent = (job.replay ? "试跑中。" : "")
        + (job.problem && job.problem !== job.message ? "下位机连接不上，正在重试：" + job.problem : job.message || "");
      $("watch-model").textContent = [
        `${job.model} · 思考${EFFORTS[job.effort] || job.effort}`,
        job.latency ? `上次判断用了 ${job.latency} 秒` : "", job.asking ? "正在判断" : "",
        job.latency > 12 ? "这个模型偏慢，结束会录得更晚，可换快一点的模型或调低思考档位" : "",
      ].filter(Boolean).join(" · ");
      $("watch-live").querySelector('[data-watch-command="begin"]').disabled = job.phase !== "armed";
      $("watch-live").querySelector('[data-watch-command="end"]').disabled = job.phase !== "recording";
      $("watch-live").querySelector('[data-watch-command="stop"]').disabled = job.stopping || job.status !== "running";
      fail("watch-error", job.model_error && "模型没有回应，正在按动作和静止兜底：" + job.model_error);
    } else {
      const text = (job.replay ? "试跑结束：" : "上次值守：") + (job.message || "");
      fail("watch-error", job.status === "failed" ? text : "");
      $("watch-note").textContent = job.status === "failed" ? "值守只读取画面和关节，不控制机器人。现场画面会发给所选模型。" : text;
    }
    const image = $("watch-sheet"), source = job.sheet && `/api/collect/sheet?job=${job.id}&name=${job.sheet}`;
    if (source && image.dataset.src !== source) {
      image.dataset.src = source;
      image.src = source;
    }
    image.hidden = !source;
    $("watch-sheet-empty").hidden = Boolean(source);
    $("watch-verdicts").innerHTML = [...job.verdicts || []].reverse().map(v =>
      `<li><time>${v.t.toFixed(1)} 秒</time>${badge(VERDICT[v.phase])}<span>${esc(v.reason)}</span><small>${v.seconds} 秒</small></li>`).join("");
    const rows = job.recordings || [];
    $("watch-recordings").hidden = !rows.length;
    $("watch-rows").innerHTML = [...rows].reverse().map(row => {
      if (row.kind === "skipped") {
        return `<tr><td>${row.n}</td><td>${seconds(row.end_s - row.start_s)}</td><td>${badge(["不是任务", ""])}</td>
          <td>${esc(row.reason)}</td><td>${job.replay ? "—" : "bag 留在下位机"}</td></tr>`;
      }
      const stage = job.replay ? "试跑，不保存" : {
        waiting: "等待下载", downloading: "正在下载", importing: "正在导入", ready: "已导入", saved: "已保存", failed: row.error,
      }[row.stage] || "";
      const open = row.episode_id ? ` <button type="button" class="text-link" data-open-segments="${row.episode_id}">核对切段</button>` : "";
      const notes = [row.missing_s > .3 ? `开头缺 ${row.missing_s} 秒` : "", ...(row.problems || [])]
        .filter(Boolean).map(n => `<span class="issue">${esc(n)}</span>`).join("");
      // 一个 bag 里可能有连着的几次尝试，各占一行。
      const span = ` rowspan="${row.tries.length}"`;
      return row.tries.map((t, i) => `<tr>${i ? "" : `<td${span}>${row.n}</td>`}
        <td>${seconds(t.end_s - t.start_s)}</td><td>${badge(OUTCOME[t.outcome])}</td>
        <td>开始：${DECIDER[t.start_by]}，${esc(t.start_reason)}<br>结束：${DECIDER[t.end_by]}，${esc(t.reason)}${i ? "" : notes}</td>
        ${i ? "" : `<td${span}${row.stage === "failed" ? ' class="err"' : ""}>${esc(stage)}${open}</td>`}</tr>`).join("");
    }).join("");
  }

  async function startWatch(replay) {
    fail("watch-error");
    try {
      const body = {...pickers.watch.value(), task: $("watch-task").value.trim(), max_seconds: Number($("watch-max").value),
        limit: Number($("watch-limit").value)};
      if (replay) Object.assign(body, {replay, limit: 0, task: list.find(e => e.id === replay)?.task || body.task});
      jobs.watch = await api("/api/collect/watch", body);
      renderWatch(jobs.watch);
      poll(true);
    } catch (e) { fail("watch-error", e); }
  }

  // ---- 2 截取和标签 ----

  const chosen = () => [...$("label-rows").querySelectorAll("input:checked")].map(box => box.value);

  function renderList() {
    const checked = new Set(chosen());
    $("label-empty").hidden = Boolean(list.length);
    $("label-rows").innerHTML = list.map(item => {
      const l = item.labels, day = new Date(Number(item.start_ns) / 1e6).toLocaleString("zh-CN", {hour12: false});
      const status = !l ? badge(["未切段", ""])
        : badge(l.status === "confirmed" ? ["已确认", "good"] : ["草稿", "warn"]) + ` ${l.total} 段` +
          ["success", "failure", "unsure"].filter(k => l[k]).map(k => `，${OUTCOME[k][0]} ${l[k]}`).join("");
      return `<tr><td><input type="checkbox" value="${item.id}" aria-label="选中 ${esc(item.file)}"${checked.has(item.id) ? " checked" : ""}></td>
        <td>${esc(item.file.split("/").pop())}<small>${day}</small></td><td>${esc(item.task)}</td><td>${seconds(item.duration_s)}</td>
        <td>${status}${item.quality === "passed" ? "" : "<small>数据检查异常</small>"}</td>
        <td><button type="button" class="text-link" data-open-segments="${item.id}">${l ? "核对" : "手动切段"}</button></td></tr>`;
    }).join("");
    const value = $("watch-replay").value;
    $("watch-replay").innerHTML = list.map(e => `<option value="${e.id}">${esc(e.file.split("/").pop())}（${seconds(e.duration_s)}）</option>`).join("");
    if (list.some(e => e.id === value)) $("watch-replay").value = value;
    renderChosen();
  }

  function renderChosen() {
    const ids = chosen(), running = ACTIVE.includes(jobs.label?.status);
    $("label-all").checked = Boolean(list.length) && ids.length === list.length;
    $("label-start").disabled = running || !ids.length;
    $("label-start").querySelector("span").textContent = ids.length ? `用模型切段（${ids.length} 段录制）` : "用模型切段";
    const scope = exportScope(), total = key => scope.reduce((n, e) => n + (e.labels.status === "confirmed" ? e.labels[key] : 0), 0);
    const drafts = scope.filter(e => e.labels.status !== "confirmed").length;
    $("segexport-count").textContent = (ids.length ? `选中的 ${ids.length} 段录制里，` : "没有选中录制时用全部。") +
      `已确认成功 ${total("success")} 段、失败 ${total("failure")} 段` + (drafts ? `，另有 ${drafts} 段录制还是草稿，不会导出。` : "。");
    $("segexport-start").disabled = ACTIVE.includes(jobs.export?.status) || !scope.some(e => e.labels.status === "confirmed");
  }

  function exportScope() {
    const ids = new Set(chosen());
    return list.filter(e => e.labels && (!ids.size || ids.has(e.id)));
  }

  function renderLabel(job) {
    const running = ACTIVE.includes(job?.status);
    $("label-stop").hidden = !running;
    if (job) {
      const items = job.items || [], done = items.filter(i => i.state === "done").length, now = items.find(i => i.state === "running");
      $("label-status").textContent = running
        ? `正在切段（${done}/${items.length}），${job.model}。${now?.message || "正在检查模型"}`
        : `${job.message || ""}（${job.model}）` + items.filter(i => i.state === "failed").map(i => `；${name(i.id)}：${i.message}`).join("");
      fail("label-error", job.status === "failed" ? job.message : "");
    }
    renderChosen();
  }
  const name = id => list.find(e => e.id === id)?.file.split("/").pop() || id.slice(0, 8);

  // ---- 切段编辑 ----

  let edit = null, frame = 0, playing = null, imageRequest = 0;

  function clean() {
    return !edit?.dirty || confirm("这段录制的修改还没保存，确定放弃？");
  }

  async function openEditor(id) {
    if (!clean()) return;
    stopPlay();
    try {
      const data = await api("/api/collect/segments?id=" + id);
      const segments = (data.record?.segments || []).map(s => ({...s}));
      edit = {...data, segments, dirty: false};
      $("segment-editor").hidden = false;
      $("segment-position").max = Math.max(0, data.times.length - 1);
      $("segment-title").textContent = "核对切段　" + data.file.split("/").pop();
      const by = data.record?.labeled_by;
      $("segment-summary").textContent = [data.record?.summary, by ? `${by.step || "模型标注"}：${by.model}` : ""].filter(Boolean).join("　");
      const tasks = [...new Set([data.task, ...$("label-tasks").value.split("\n").map(t => t.trim()).filter(Boolean), ...list.map(e => e.task)])];
      $("segment-tasks").innerHTML = tasks.map(t => `<option value="${esc(t)}">`).join("");
      status("");
      renderSegments();
      seek(segments[0]?.start_s ?? 0);
      $("segment-editor").scrollIntoView({block: "start"});
    } catch (e) { fail("label-error", e); }
  }

  function status(text, bad) {
    $("segment-status").textContent = text;
    $("segment-status").classList.toggle("err", Boolean(bad));
  }

  function seek(time) {
    let low = 0, high = edit.times.length - 1;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (edit.times[middle] < time) low = middle + 1; else high = middle;
    }
    show(low > 0 && time - edit.times[low - 1] < edit.times[low] - time ? low - 1 : low);
  }

  async function show(index) {
    frame = Math.max(0, Math.min(edit.times.length - 1, index));
    $("segment-position").value = frame;
    const time = edit.times[frame] ?? 0;
    $("segment-time").textContent = time.toFixed(1) + " 秒";
    drawTrack();
    $("segment-rows").querySelectorAll("tr").forEach((row, i) => {
      const s = edit.segments[i];
      row.setAttribute("aria-current", String(time >= s.start_s && time <= s.end_s));
    });
    const request = ++imageRequest, id = edit.id;
    await Promise.all([...$("segment-cameras").querySelectorAll("figure")].map(async figure => {
      const next = new Image();
      next.src = "/api/episode/image?" + new URLSearchParams({id, frame, camera: figure.dataset.camera});
      try { await next.decode(); } catch (e) { return; }
      if (request === imageRequest) figure.querySelector("img").src = next.src;
    }));
  }

  function drawTrack() {
    const end = Math.max(edit.duration_s, .1), x = t => (t / end * 1000).toFixed(1), width = (a, b) => Math.max(1, (b - a) / end * 1000).toFixed(1);
    const track = $("segment-track");
    track.setAttribute("viewBox", "0 0 1000 74");
    track.setAttribute("preserveAspectRatio", "none");
    track.innerHTML =
      edit.segments.map(s => `<rect class="${s.outcome}" x="${x(s.start_s)}" y="4" width="${width(s.start_s, s.end_s)}" height="26" rx="3"/>`).join("") +
      edit.runs.map(([a, b]) => `<rect class="motion" x="${x(a)}" y="38" width="${width(a, b)}" height="10"/>`).join("") +
      edit.gaps.map(([a, b]) => `<rect class="gap" x="${x(a)}" y="0" width="${width(a, b)}" height="74"/>`).join("") +
      edit.events.map(e => {
        const p = Number(x(e.t)), y = e.hand === "left" ? 52 : 63;
        return `<path class="hand" d="${e.event === "close" ? `M${p - 4} ${y}h8l-4 8z` : `M${p - 4} ${y + 8}h8l-4-8z`}"/>`;
      }).join("") +
      `<line class="now" x1="${x(edit.times[frame] ?? 0)}" x2="${x(edit.times[frame] ?? 0)}" y1="0" y2="74" vector-effect="non-scaling-stroke"/>`;
  }

  const options = (items, value) => items.map(([k, v]) => `<option value="${k}"${k === value ? " selected" : ""}>${v}</option>`).join("");

  function renderSegments() {
    edit.segments.sort((a, b) => a.start_s - b.start_s);
    const time = (i, key, label) => `<div class="collect-time"><input type="number" step="0.1" min="0" value="${edit.segments[i][key].toFixed(1)}" data-field="${key}" aria-label="第 ${i + 1} 段${label}">
      <button type="button" class="ghost" data-now="${key}" title="改成当前时刻">取当前</button></div>`;
    $("segment-rows").innerHTML = edit.segments.map((s, i) => `<tr data-index="${i}">
      <td><button type="button" class="text-link" data-seek="${i}" title="跳到这一段开头">${i + 1}</button></td>
      <td>${time(i, "start_s", "开始")}</td><td>${time(i, "end_s", "结束")}</td>
      <td><input type="text" maxlength="500" list="segment-tasks" value="${esc(s.task)}" data-field="task" aria-label="第 ${i + 1} 段任务句"></td>
      <td><select data-field="hand" aria-label="第 ${i + 1} 段用手">${options([["", "未填"], ["left", "左手"], ["right", "右手"], ["both", "双手"]], s.hand)}</select></td>
      <td><select data-field="outcome" aria-label="第 ${i + 1} 段结果">${options(Object.entries(OUTCOME).map(([k, v]) => [k, v[0]]), s.outcome)}</select></td>
      <td>${(s.issues || []).map(t => `<span class="issue">${esc(t)}</span>`).join("")}${esc(s.note)}</td>
      <td><button type="button" class="ghost" data-remove="${i}">删除</button></td></tr>`).join("") ||
      `<tr><td colspan="8">还没有切段。拖到动作开始的位置，点「在当前时刻加一段」。</td></tr>`;
  }

  function changed(index) {
    edit.dirty = true;
    if (index !== undefined) Object.assign(edit.segments[index], {source: "manual", issues: []});
    status("有修改没保存。");
    drawTrack();
  }

  async function saveSegments(kind) {
    stopPlay();
    try {
      const record = await api("/api/collect/segments", {id: edit.id, status: kind, updated: edit.record?.updated, segments: edit.segments});
      edit.record = record;
      edit.segments = record.segments.map(s => ({...s}));
      edit.dirty = false;
      renderSegments();
      show(frame);
      status(kind === "confirmed" ? "已确认，可以用来生成数据集。" : "草稿已保存。");
      await loadList();
    } catch (e) { status(e.message, true); }
  }

  function stopPlay() {
    clearTimeout(playing);
    playing = null;
    $("segment-play").querySelector("use").setAttribute("href", "/icons.svg#play");
  }

  async function play() {
    const from = edit.times[frame], began = performance.now(), id = edit.id;
    $("segment-play").querySelector("use").setAttribute("href", "/icons.svg#pause");
    const next = async () => {
      if (!playing || edit?.id !== id) return;
      const time = from + (performance.now() - began) / 1000;
      if (time >= edit.times.at(-1)) return stopPlay();
      let index = frame;
      while (index < edit.times.length - 1 && edit.times[index] < time) index++;
      await show(index);
      if (playing) playing = setTimeout(next, 60);
    };
    playing = setTimeout(next, 0);
  }

  // ---- 3 生成训练数据 ----

  function renderExport(job) {
    const running = ACTIVE.includes(job?.status);
    $("segexport-stop").hidden = !running;
    if (job) {
      const skipped = (job.skipped || []).map(s => `${name(s.source_episode_id)} 第 ${s.segment + 1} 段：${s.reason}`).join("；");
      $("segexport-status").textContent = running ? `正在生成 ${job.name}（${job.done || 0}/${job.total || "?"}）。${job.message || ""}`
        : `${job.name}：${job.message || ""}${skipped ? "（" + skipped + "）" : ""}`;
      fail("segexport-error", job.status === "failed" ? `${job.name} 没有生成：${job.message}` : "");
    }
    renderChosen();
  }

  // ---- 读取和刷新 ----

  let missing = "";
  async function loadList() {
    const data = await api("/api/collect/recordings");
    list = data.episodes;
    missing = [...new Set(Object.values(data.missing || {}))].join("　");
    renderList();
  }

  async function poll(force) {
    clearTimeout(timer);
    if ($("collect").hidden || document.hidden && !force) return;
    try {
      const state = await api("/api/collect/state");
      jobs = state.jobs;
      if (!loaded) {
        loaded = true;
        pickers.watch.fill(models);
        pickers.label.fill(models);
        $("collect-offline").hidden = true;
        $("collect-body").hidden = false;
        await loadList();
      }
      renderWatch(jobs.watch);
      renderLabel(jobs.label);
      renderExport(jobs.export);
      // 录制导入完、切段或导出有进展时刷新列表。
      const mark = {
        watch: (jobs.watch?.recordings || []).filter(r => r.stage === "ready").length + (jobs.watch?.id || ""),
        label: (jobs.label?.items || []).filter(i => i.state === "done").length + (jobs.label?.id || ""),
        export: (jobs.export?.status || "") + (jobs.export?.id || ""),
      };
      if (seen.watch !== undefined && (seen.watch !== mark.watch || seen.label !== mark.label)) {
        await loadList();
        const relabeled = seen.label !== mark.label && jobs.label?.items?.some(i => i.id === edit?.id && i.state === "done");
        if (relabeled && !edit.dirty) openEditor(edit.id);
      }
      if (seen.export !== undefined && seen.export !== mark.export && jobs.export?.status === "finished") refresh();
      seen = mark;
      fail("collect-missing", missing);
    } catch (e) {
      if (!loaded) $("collect-offline").textContent = e.message === "未找到" ? "当前运行的训练台还没有这个功能，重启训练台后可用。" : "读取失败：" + e.message;
      else fail("collect-missing", "进度刷新失败，正在重试：" + e.message);
    }
    const active = Object.values(jobs).some(job => ACTIVE.includes(job?.status));
    timer = setTimeout(poll, active ? 1000 : 5000);
  }

  let models = {profiles: [], active_id: ""};
  async function open() {
    if (!loaded) {
      try { models = await api("/api/aspire/models"); } catch (e) { /* 没有模型配置时仍可手动切段 */ }
    }
    poll();
  }

  // ---- 事件 ----

  document.querySelectorAll("[data-model-picker]").forEach(root =>
    buildPicker(root, root.dataset.modelPicker, root.dataset.modelPicker === "watch" ? "low" : "high"));
  $("watch-form").onsubmit = event => { event.preventDefault(); startWatch(); };
  $("watch-replay-start").onclick = () => startWatch($("watch-replay").value);
  $("watch-probe").onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    fail("watch-error");
    $("watch-note").textContent = "正在给模型看一张测试图…";
    try {
      const result = await api("/api/collect/probe", pickers.watch.value());
      $("watch-note").textContent = !result.sees_images ? "这个模型没有看懂测试图，请换一个能看图的模型。"
        : `能看图，用了 ${result.seconds} 秒。` + (result.seconds > 12 ? "偏慢，结束会录得更晚，建议换快一点的模型或调低思考档位。" : "可以用来判断起停。");
    } catch (e) {
      $("watch-note").textContent = "";
      fail("watch-error", e);
    } finally { button.disabled = false; }
  };
  $("watch-live").onclick = async event => {
    const action = event.target.closest("[data-watch-command]")?.dataset.watchCommand;
    if (!action) return;
    try { await api("/api/collect/command", {action}); poll(true); } catch (e) { fail("watch-error", e); }
  };
  $("collect").addEventListener("click", event => {
    const id = event.target.closest("[data-open-segments]")?.dataset.openSegments;
    if (id) openEditor(id);
  });
  $("label-refresh").onclick = () => loadList().catch(e => fail("label-error", e));
  $("label-all").onchange = event => {
    $("label-rows").querySelectorAll("input").forEach(box => { box.checked = event.target.checked; });
    renderChosen();
  };
  $("label-rows").onchange = renderChosen;
  $("label-form").onsubmit = async event => {
    event.preventDefault();
    fail("label-error");
    const ids = chosen(), confirmed = list.filter(e => ids.includes(e.id) && e.labels?.status === "confirmed").length;
    if (confirmed && !confirm(`其中 ${confirmed} 段录制已经确认过切段。重新切段会变回草稿，旧结果留在历史里。继续？`)) return;
    try {
      jobs.label = await api("/api/collect/label", {
        ...pickers.label.value(), episodes: ids, unit: $("label-unit").value, allow_new: $("label-new").checked,
        tasks: $("label-tasks").value.split("\n").map(t => t.trim()).filter(Boolean),
      });
      renderLabel(jobs.label);
      poll(true);
    } catch (e) { fail("label-error", e); }
  };
  for (const [kind, prefix] of [["label", "label"], ["export", "segexport"]]) {
    $(prefix + "-stop").onclick = async () => {
      try { await api("/api/collect/cancel", {kind}); poll(true); } catch (e) { fail(prefix + "-error", e); }
    };
  }
  $("segment-position").oninput = event => { stopPlay(); show(Number(event.target.value)); };
  $("segment-play").onclick = () => { if (playing) stopPlay(); else { playing = true; play(); } };
  $("segment-track").onpointerdown = event => {
    const move = e => {
      const box = $("segment-track").getBoundingClientRect();
      seek(Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * edit.duration_s);
    };
    stopPlay();
    $("segment-track").setPointerCapture(event.pointerId);
    move(event);
    $("segment-track").onpointermove = move;
    $("segment-track").onpointerup = $("segment-track").onpointercancel = () => { $("segment-track").onpointermove = null; };
  };
  $("segment-rows").onchange = event => {
    const field = event.target.dataset.field, index = Number(event.target.closest("tr").dataset.index);
    if (!field) return;
    const value = field.endsWith("_s") ? Number(event.target.value) : event.target.value;
    edit.segments[index][field] = value;
    changed(index);
    if (field.endsWith("_s")) seek(value);
  };
  $("segment-rows").onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const index = Number(button.closest("tr").dataset.index);
    if (button.dataset.seek !== undefined) return seek(edit.segments[index].start_s);
    if (button.dataset.now) edit.segments[index][button.dataset.now] = edit.times[frame];
    if (button.dataset.remove !== undefined) edit.segments.splice(index, 1);
    changed(button.dataset.now ? index : undefined);
    renderSegments();
    show(frame);
  };
  $("segment-add").onclick = () => {
    const start = edit.times[frame] ?? 0, next = edit.segments.find(s => s.start_s > start);
    const run = edit.runs.find(([a, b]) => b > start);
    const end = Math.min(next ? next.start_s : edit.duration_s, Math.max(start + 2, (run ? run[1] : start + 9) + 1));
    if (end - start < 1) return status("离下一段太近，放不下新的一段。", true);
    const task = edit.segments.at(-1)?.task || edit.task;
    edit.segments.push({start_s: start, end_s: end, task, hand: "", outcome: "success", note: "", source: "manual", issues: []});
    changed();
    renderSegments();
    show(frame);
  };
  $("segment-save").onclick = () => saveSegments("draft");
  $("segment-confirm").onclick = () => saveSegments("confirmed");
  $("segment-close").onclick = () => {
    if (!clean()) return;
    stopPlay();
    edit = null;
    $("segment-editor").hidden = true;
  };
  $("segexport-form").onsubmit = async event => {
    event.preventDefault();
    fail("segexport-error");
    const outcomes = [...document.querySelectorAll('[name="segexport-outcome"]:checked')].map(box => box.value);
    if (outcomes.length > 1 && !confirm("成功和失败的段会写进同一个数据集。直接拿去训练，模型也会学到失败的动作。继续？")) return;
    try {
      jobs.export = await api("/api/collect/export", {
        name: $("segexport-name").value.trim(), outcomes, groot: $("segexport-groot").checked,
        episodes: exportScope().filter(e => e.labels.status === "confirmed").map(e => e.id),
      });
      renderExport(jobs.export);
      poll(true);
    } catch (e) { fail("segexport-error", e); }
  };
  window.addEventListener("beforeunload", event => { if (edit?.dirty) event.preventDefault(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  document.addEventListener("kuavo-tab", event => { if (event.detail === "collect") open(); });
  document.addEventListener("kuavo-manual-refresh", () => { if (!$("collect").hidden) loadList().catch(() => {}); });
  if (!$("collect").hidden) open();
})();
