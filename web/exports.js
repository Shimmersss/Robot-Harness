"use strict";

(() => {
  const form = $("export-form");
  const format = $("export-format");
  const source = $("export-source");
  const name = $("export-name");
  const submit = $("export-submit");
  const status = $("export-status");
  const error = $("export-error");
  const hint = $("export-source-hint");
  const showDatasets = $("export-show-datasets");
  const review = $("export-review");
  const outcomes = {unreviewed: "待复核", success: "成功", failure: "失败"};
  const labels = {"lerobot-v3": "LeRobot v3", "lerobot-v3-grip": "LeRobot v3 · 16 维", "groot-v2.1": "GR00T v2.1"};
  let busy = false;
  let loadVersion = 0;
  let suggested = "";
  let options = new Map();
  let taken = null;

  const batch = document.createElement("section");
  batch.id = "capture-batch";
  batch.innerHTML = `
    <div class="row">
      <button type="button" class="ghost" id="batch-add"><svg class="icon" aria-hidden="true"><use href="/icons.svg#plus"/></svg>加入清单</button>
      <button type="button" class="ghost" id="batch-success">选中同任务成功录制</button>
      <button type="button" class="ghost" id="batch-import"><svg class="icon" aria-hidden="true"><use href="/icons.svg#folder-open"/></svg>读取清单</button>
      <input type="file" accept=".json" id="batch-file" hidden>
    </div>
    <div id="batch-content" hidden>
      <label class="batch-use">本次导出<select id="batch-mode">
        <option value="batch">清单中的录制和片段</option>
        <option value="single">仅上方所选录制，保留清单</option>
      </select></label>
      <p><strong id="batch-count"></strong> · 导出按以下顺序。留空自动裁剪，手选起止帧从 1 计并含首尾。单段复核只影响清单和导出。</p>
      <div id="batch-rows"></div>
      <div class="row">
        <button type="button" class="ghost" id="batch-save">下载清单</button>
        <button type="button" class="ghost" id="batch-clear">清空清单</button>
      </div>
    </div>
    <p role="status" id="batch-note"></p>`;
  source.closest("label").after(batch);
  const checks = document.createElement("div");
  checks.id = "batch-checks";
  checks.setAttribute("role", "status");
  $("export-preview").after(checks);
  const storageKey = "kuavo-export-batch-v2";
  let clips = [];
  let resumeId = null;
  let checkVersion = 0;
  let checkTimer;

  function remember() {
    try {
      if (clips.length || resumeId) localStorage.setItem(storageKey, JSON.stringify({clips, resumeId, name: name.value}));
      else localStorage.removeItem(storageKey);
    } catch (e) {
      $("batch-note").textContent = "浏览器无法保存进度，可下载清单。";
    }
  }

  function nextToken() {
    return [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, "0")).join("");
  }

  function batchActive() {
    return format.value === "lerobot-v3" && clips.length && $("batch-mode").value === "batch";
  }
  $("batch-mode").onchange = () => renderPreview();

  function querySources() {
    return batchActive() ? clips : source.value ? [{id: source.value}] : [];
  }

  function scheduleChecks() {
    const request = ++checkVersion;
    clearTimeout(checkTimer);
    checks.replaceChildren();
    if (busy || format.value !== "lerobot-v3" || !querySources().length ||
        document.documentElement.dataset.preview === "true") return;
    checks.textContent = "正在按 15 Hz 检查清单…";
    checkTimer = setTimeout(async () => {
      try {
        const result = await api("/api/datasets/export", {
          preview: true, format: "lerobot-v3", name: "preview", sources: querySources(),
        });
        if (request !== checkVersion) return;
        const heading = document.createElement("strong");
        heading.textContent = result.ready ? "取样可用 · " + result.bags + " 个原包 · " + result.frames + " 帧"
          : "有 " + result.errors.length + " 段需处理";
        heading.dataset.tone = result.ready ? "good" : "bad";
        checks.replaceChildren(heading);
        for (const warning of result.warnings) {
          const note = document.createElement("p");
          note.textContent = warning;
          checks.append(note);
        }
        for (const entry of result.items) {
          const line = document.createElement("button");
          line.className = "ghost";
          line.type = "button";
          line.dataset.tone = entry.error ? "bad" : "";
          const sampling = entry.sampling;
          const same = entry.same_bag?.length ? " · 与第 " + entry.same_bag.map(i => i + 1).join("、") + " 段同源" : "";
          const fallback = Object.values(entry.action_sources || {}).some(s => s?.startsWith("next_frame:"));
          line.textContent = "第 " + (entry.index + 1) + " 段　" + (entry.error ||
            (outcomes[entry.outcome] + " · " + sampling.frames + " 帧 · 复用 " + sampling.reused
              + (fallback ? " · 含反馈替代" : ""))) + same;
          line.title = "回到录制查看该段";
          line.onclick = () => {
            showTab("recordings");
            const point = sampling?.events.find(ev => ev.kind === "gap") ?? sampling?.events[0];
            document.dispatchEvent(new CustomEvent("kuavo-open-episode", {
              detail: {id: entry.id, frame: point?.frame ?? sampling?.start ?? 0},
            }));
          };
          checks.append(line);
        }
      } catch (e) {
        if (request === checkVersion) checks.textContent = "无法预检 · " + e.message;
      }
    }, 250);
  }

  function renderBatch() {
    const enabled = format.value === "lerobot-v3";
    batch.hidden = !enabled;
    source.required = !batchActive();
    for (const node of batch.querySelectorAll("input")) node.disabled = !enabled;
    $("batch-mode").disabled = !clips.length;
    submit.querySelector("span").textContent = batchActive() ? (resumeId ? "继续导出清单" : "导出清单") : "开始导出";
    if (!enabled) return;
    submit.disabled = busy || !querySources().length;
    $("batch-content").hidden = !clips.length && !resumeId;
    $("batch-count").textContent = "已选 " + clips.length + " 段";
    $("batch-rows").replaceChildren();
    $("batch-add").disabled = $("batch-success").disabled = !source.value || busy;
    for (const [i, spec] of clips.entries()) {
      const item = options.get(spec.id);
      const line = document.createElement("div");
      line.className = "clip-row";
      const title = document.createElement("span");
      title.textContent = (i + 1) + ". " + (item ? item.file.split("/").pop() + " · 原录制" + outcomes[item.outcome] : "来源不可用");
      title.title = item ? item.task + " · " + item.file : spec.id;
      line.append(title);
      for (const [key, label] of [["start", "起点"], ["end", "终点"]]) {
        const input = document.createElement("input");
        input.type = "number";
        input.disabled = !batchActive();
        input.min = 1;
        if (item) input.max = item.frame_count;
        input.step = 1;
        input.placeholder = label;
        input.setAttribute("aria-label", "第 " + (i + 1) + " 段" + label);
        input.value = spec[key] == null ? "" : spec[key] + 1;
        input.oninput = () => {
          if (input.value === "") delete spec[key];
          else spec[key] = Number(input.value) - 1;
          remember();
          scheduleChecks();
        };
        line.append(input);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "ghost";
      remove.textContent = "移除";
      remove.setAttribute("aria-label", "移除第 " + (i + 1) + " 段");
      remove.onclick = () => {
        clips.splice(i, 1);
        remember();
        renderPreview();
      };
      line.append(remove);
      const review = document.createElement("div");
      review.className = "clip-review";
      const choice = document.createElement("select");
      choice.setAttribute("aria-label", "第 " + (i + 1) + " 段结果");
      choice.add(new Option("沿用录制结果", ""));
      for (const [key, label] of Object.entries(outcomes)) choice.add(new Option("本段" + label, key));
      choice.value = spec.outcome || "";
      const reason = document.createElement("input");
      reason.placeholder = "失败原因（可选）";
      reason.maxLength = 160;
      reason.setAttribute("aria-label", "第 " + (i + 1) + " 段失败原因");
      reason.value = spec.failure_reason ?? "";
      reason.hidden = spec.outcome !== "failure";
      choice.disabled = reason.disabled = !batchActive();
      choice.onchange = () => {
        if (choice.value) spec.outcome = choice.value;
        else delete spec.outcome;
        reason.hidden = spec.outcome !== "failure";
        if (reason.hidden) {
          delete spec.failure_reason;
          reason.value = "";
        }
        remember();
        scheduleChecks();
      };
      reason.oninput = () => {
        spec.failure_reason = reason.value;
        remember();
      };
      review.append(choice, reason);
      line.append(review);
      $("batch-rows").append(line);
    }
    $("batch-note").textContent = resumeId ? "可继续导出。已完成且内容一致的片段将直接复用，清空清单会同时清除本次缓存。" : "";
    $("batch-save").disabled = !clips.length;
  }

  function appendClips(items) {
    if (busy) return 0;
    let added = 0;
    for (const item of items) {
      if (clips.some(c => c.id === item.id && c.start === item.start && c.end === item.end)) continue;
      clips.push(item);
      added++;
    }
    $("batch-mode").value = "batch";
    remember();
    renderPreview();
    return added;
  }

  $("batch-add").onclick = () => {
    if (!appendClips([{id: source.value}])) $("batch-note").textContent = "已在清单中，可调整起止帧后再添加。";
  };
  $("batch-success").onclick = () => {
    const current = options.get(source.value);
    const matched = [...options.values()].filter(item => item.outcome === "success" && item.task === current.task
      && item.annotations?.split === current.annotations?.split);
    const added = appendClips(matched.map(item => ({id: item.id})));
    $("batch-note").textContent = "新增同任务、同用途录制 " + added + " 段。请核对场次。";
  };
  $("batch-clear").onclick = async () => {
    if (busy) return;
    if (resumeId) {
      try {
        await api("/api/datasets/export", {format: "lerobot-v3", name: "clear", resume_id: resumeId, discard: true});
      } catch (e) { showError(e.message); return; }
    }
    clips = [];
    resumeId = null;
    remember();
    renderPreview();
    showError();
  };
  $("batch-save").onclick = () => {
    const data = {version: 1, name: name.value, format: "lerobot-v3", sources: clips};
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
    link.download = (name.value || "kuavo") + "-clips.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  $("batch-import").onclick = () => $("batch-file").click();
  $("batch-file").onchange = async event => {
    try {
      const file = event.target.files[0];
      if (!file || file.size > 1024 * 1024) throw new Error("请选择 1 MB 以内的 JSON 清单");
      const doc = JSON.parse(await file.text());
      if (doc.version !== 1 || doc.format !== "lerobot-v3" || !Array.isArray(doc.sources) || !doc.sources.length ||
        doc.sources.some(s => !s || !/^[a-f0-9]{64}$/.test(s.id) ||
          Object.keys(s).some(k => !["id", "start", "end", "outcome", "failure_reason"].includes(k)) ||
          "outcome" in s && (typeof s.outcome !== "string" || !Object.hasOwn(outcomes, s.outcome)) ||
          "failure_reason" in s && (s.outcome !== "failure" || typeof s.failure_reason !== "string"
            || s.failure_reason.length > 160 || /[\x00-\x1f]/.test(s.failure_reason)) ||
          ["start", "end"].some(k => k in s && !Number.isInteger(s[k])))) throw new Error("清单格式或片段无效");
      if (busy) return;
      if (doc.name) name.value = doc.name;
      appendClips(doc.sources);
      showError();
    } catch (e) { showError("读取失败 · " + e.message); }
    finally { event.target.value = ""; }
  };
  document.addEventListener("kuavo-batch-append", event => {
    const {id, start, end} = event.detail;
    if (busy) return;
    format.value = "lerobot-v3";
    event.detail.accepted = appendClips([{id, start, end}]) > 0;
  });
  document.addEventListener("kuavo-batch-select", event => {
    if (busy) return;
    const {ids, name: label} = event.detail;
    format.value = "lerobot-v3";
    if (clips.length === 0 && label) name.value = label;
    appendClips(ids.map(id => ({id})));
    loadSources(ids[0], true);
  });
  try {
    const draft = JSON.parse(localStorage.getItem(storageKey));
    if (draft && Array.isArray(draft.clips)) {
      clips = draft.clips;
      resumeId = draft.resumeId || null;
      name.value = draft.name || "";
    }
  } catch (e) {}

  function showError(message = "") {
    error.textContent = message;
    error.hidden = !message;
  }

  function renderFlow(item) {
    const recording = format.value === "lerobot-v3";
    const outputDim = format.value === "lerobot-v3-grip" ? 16 : recording ? 26 : item?.action_dim?.[0];
    $("export-origin-icon").setAttribute("href", "/icons.svg#" + (recording ? "clapperboard" : "database"));
    $("export-origin-title").textContent = batchActive() ? "导出清单" : recording ? "对齐录制" : "LeRobot v3";
    $("export-origin-meta").textContent = batchActive() ? clips.length + " 段"
      : !item ? "等待选择" : recording ? item.frame_count.toLocaleString("zh-CN") + " 帧"
      : (item.episodes ?? "—") + " 段 · " + (item.state_dim?.[0] ?? "—") + " 维";
    $("export-output-title").textContent = format.value === "groot-v2.1" ? "GR00T v2.1" : "LeRobot v3";
    $("export-output-meta").textContent = (recording ? "15" : item?.fps ?? "—") + " Hz · " + (outputDim ?? "—") + " 维";
    const open = $("export-open-source");
    open.hidden = Boolean(item || batchActive() || options.size);
    open.textContent = recording ? "去导入录制" : "先导出 LeRobot v3";
    open.onclick = () => {
      if (recording) showTab("recordings");
      else {
        format.value = "lerobot-v3";
        loadSources("");
      }
    };
  }

  function renderPreview() {
    const fromBag = format.value === "lerobot-v3";
    const grip = format.value === "lerobot-v3-grip";
    renderBatch();
    scheduleChecks();
    const preview = $("export-preview");
    const item = options.get(source.value);
    renderFlow(item);
    review.hidden = !item || !fromBag || Boolean(batchActive());
    review.disabled = busy;
    const note = $("export-preview-note");
    note.textContent = fromBag
      ? "起止静止段会自动裁剪。实际导出帧数以生成的数据集为准。"
      : grip ? "图像视频沿用原文件，压缩后每只手只保留一个开合量。"
      : "保留 v3 原件。导出时服务端会校验 NVIDIA 转换器和 ffmpeg。";
    hint.hidden = true;
    if (batchActive()) {
      preview.textContent = "合并为一个 LeRobot v3 数据集，按清单顺序编号，保留各段来源和复核结果。";
      note.textContent = "点击下方片段可回到录制查看缺口或起点。清单会保存在本浏览器，完成导出后自动清空。";
      return;
    }
    if (!item) {
      preview.textContent = "暂无可预检的来源";
      hint.hidden = false;
      hint.textContent = options.size ? "请重新选择要导出的来源。" : fromBag ? "先导入并检查一段录制。"
        : grip ? "先导出一份 26 维的 LeRobot v3 数据集。" : "先导出一份 LeRobot v3 数据集。";
      return;
    }
    const title = document.createElement("strong");
    title.textContent = fromBag ? item.file : item.name;
    const list = document.createElement("dl");
    const row = (label, value, tone) => {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = label;
      dd.textContent = value;
      if (tone) dd.dataset.tone = tone;
      list.append(dt, dd);
    };
    if (fromBag) {
      row("任务", item.task);
      row("录制检查", "通过 · " + item.frame_count + " 帧", "good");
      row("抓取复核", outcomes[item.outcome] || "未知", item.outcome === "success" ? "good" : "warn");
      row("物理映射", (item.camera_profile === "swapped_wrists" ? "腕图互换" : "腕图标准")
        + " · " + (item.hand_profile === "swapped_hands" ? "手指互换" : "手指标准"));
      row("头部图像", item.annotations?.head_export_rotation_degrees === 180 ? "旋转 180°" : "不旋转");
      if (item.outcome !== "success") {
        hint.textContent = (item.outcome === "failure" ? "该录制已标为失败。" : "该录制尚未标记成功。")
          + "手动导出会保留当前标记。";
        hint.hidden = false;
      }
    } else {
      row("源数据集", (item.episodes ?? "—") + " 段 · " + (item.frames ?? "—") + " 帧");
      if (grip) {
        hint.textContent = "每只手取拇指和四指的弯曲均值，对掌通道另存于元数据。";
        hint.hidden = false;
      }
    }
    row("视频与帧率", (item.cameras?.length ?? "—") + " 路 · " + (fromBag ? 15 : item.fps ?? "—") + " Hz");
    row("输出格式", labels[format.value]);
    const dims = fromBag ? [26, 26] : grip ? [16, 16] : [item.state_dim?.[0], item.action_dim?.[0]];
    row("状态 / 动作", (dims[0] ?? "—") + " / " + (dims[1] ?? "—") + " 维");
    if (!name.validity.valid) row("目标名称", name.value ? "格式不符" : "等待填写", "warn");
    else if (taken?.has(name.value)) row("目标名称", "已存在，请换名", "bad");
    else row("目标名称", taken ? "列表中未重名" : "由服务端核对", taken ? "good" : "");
    preview.replaceChildren(title, list);
  }

  function suggestName() {
    if (name.value && name.value !== suggested) return;
    const item = options.get(source.value);
    if (!item) return;
    let base;
    if (format.value === "lerobot-v3") {
      const stamp = item.file.match(/(\d{8})-(\d{6})/);
      base = "kuavo-" + (stamp ? stamp[1].slice(4) + "-" + stamp[2] : item.id.slice(0, 8)) + "-v3";
    } else {
      const label = item.name.replace(/[^A-Za-z0-9_-]+/g, "-").replace(/^[-_]+/, "") || "kuavo";
      base = format.value === "lerobot-v3-grip" ? label.slice(0, 57) + "-grip1" : label.slice(0, 53) + "-groot-v21";
    }
    let candidate = base, index = 2;
    while (taken?.has(candidate)) {
      const suffix = "-" + index++;
      candidate = base.slice(0, 64 - suffix.length) + suffix;
    }
    name.value = suggested = candidate;
  }

  async function loadSources(preferred = source.value, specific = false) {
    if (busy) return;
    batch.hidden = format.value !== "lerobot-v3";
    batch.inert = true;
    checks.replaceChildren();
    ++checkVersion;
    clearTimeout(checkTimer);
    const request = ++loadVersion;
    const fromBag = format.value === "lerobot-v3";
    $("export-source-label").textContent = fromBag ? "已通过数据检查的录制" : "LeRobot v3 数据集";
    source.disabled = submit.disabled = true;
    renderFlow(null);
    $("export-open-source").hidden = true;
    hint.hidden = review.hidden = true;
    $("export-preview").textContent = "正在核对来源…";
    showError();
    try {
      const [recorded, overview] = await Promise.all([
        fromBag ? api("/api/episodes") : null,
        api("/api/overview").catch(e => { if (!fromBag) throw e; return null; }),
      ]);
      if (request !== loadVersion) return;
      taken = overview ? new Set(overview.datasets.map(item => item.name)) : null;
      options = new Map(fromBag
        ? recorded.episodes.filter(item => item.quality === "passed" && item.frame_count).map(item => [item.id, item])
        : overview.datasets.filter(item => item.version === "v3.0"
          && (format.value !== "lerobot-v3-grip" || item.state_dim?.[0] === 26)).map(item => [item.name, item]));
      source.replaceChildren(...[...options].map(([value, item]) => {
        const option = new Option(fromBag
          ? item.file + " · " + (outcomes[item.outcome] || "未知") + " · " + item.duration_s.toFixed(1) + " 秒 · " + item.task
          : item.name + " · " + (item.state_dim?.[0] ?? "?") + " 维", value);
        if (item.outcome) option.dataset.outcome = item.outcome;
        return option;
      }));
      if (options.has(preferred)) source.value = preferred;
      else if (specific) {
        source.insertBefore(new Option("请选择来源", ""), source.firstChild);
        source.value = "";
        showError("指定的来源当前不可用，请核对录制或数据集。");
      }
      if (options.size) suggestName();
      else source.replaceChildren(new Option("暂无可用来源", ""));
      source.disabled = !options.size;
      submit.disabled = !source.value;
      batch.inert = false;
      renderPreview();
    } catch (e) {
      if (request !== loadVersion) return;
      source.replaceChildren();
      options.clear();
      $("export-preview").textContent = "无法读取来源";
      showError(e.message);
    }
  }

  format.onchange = () => loadSources("");
  source.onchange = () => {
    showError();
    submit.disabled = !source.value;
    suggestName();
    renderPreview();
  };
  name.oninput = () => {
    if (format.value === "lerobot-v3") remember();
    if (!batchActive()) renderPreview();
  };
  review.onclick = () => {
    if (!busy && source.value) document.dispatchEvent(new CustomEvent("kuavo-review-episode", {detail: source.value}));
  };
  showDatasets.onclick = () => showTab("datasets");
  form.onsubmit = async event => {
    event.preventDefault();
    const multi = Boolean(batchActive());
    if (busy || !multi && (!source.value || source.disabled)) return;
    if (multi) {
      resumeId ||= nextToken();
      remember();
    }
    const payload = {format: format.value, name: name.value.trim(),
      ...(multi ? {sources: clips, resume_id: resumeId} : {source: source.value})};
    batch.inert = true;
    busy = true;
    format.disabled = source.disabled = name.disabled = submit.disabled = review.disabled = true;
    status.textContent = "正在导出图像、动作和元数据…";
    showDatasets.hidden = true;
    showError();
    let preferred = payload.source;
    let problem = "";
    try {
      const result = await api("/api/datasets/export", payload);
      if (multi) {
        clips = [];
        resumeId = null;
        remember();
      }
      status.textContent = result.name + " 已保存 · " + result.episodes + " 段 · " + result.frames + " 帧"
        + (result.resumed ? " · 复用 " + result.resumed + " 段" : "") + " · " + result.path
        + (result.warnings?.length ? " · " + result.warnings.join(" ") : "");
      showDatasets.hidden = false;
      if (payload.format !== "groot-v2.1") {
        format.value = "groot-v2.1";
        preferred = result.name;
        name.value = suggested = "";
      }
    } catch (e) {
      status.textContent = "";
      problem = e.message + (multi ? "　处理后可继续导出。" : "");
    } finally {
      busy = false;
      format.disabled = name.disabled = false;
      await loadSources(preferred, true);
      if (problem) showError(problem);
    }
  };
  document.addEventListener("kuavo-manual-refresh", () => {
    if (!$("exports").hidden) loadSources();
  });
  document.addEventListener("kuavo-tab", event => {
    if (event.detail === "exports") loadSources();
  });
  document.addEventListener("kuavo-export-episode", event => {
    if (busy) return;
    format.value = "lerobot-v3";
    $("batch-mode").value = "single";
    loadSources(event.detail, true);
  });
  document.addEventListener("kuavo-export-dataset", event => {
    if (busy) return;
    format.value = event.detail.format;
    loadSources(event.detail.name, true);
  });
  if (!$("exports").hidden) loadSources();
})();
