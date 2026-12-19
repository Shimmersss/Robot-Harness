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

  function showError(message = "") {
    error.textContent = message;
    error.hidden = !message;
  }

  function renderPreview() {
    const fromBag = format.value === "lerobot-v3";
    const grip = format.value === "lerobot-v3-grip";
    const preview = $("export-preview");
    const item = options.get(source.value);
    review.hidden = !item || !fromBag;
    review.disabled = busy;
    const note = $("export-preview-note");
    note.textContent = fromBag
      ? "起止静止段会自动裁剪。实际导出帧数以生成的数据集为准。"
      : grip ? "图像视频沿用原文件，压缩后每只手只保留一个开合量。"
      : "保留 v3 原件。导出时服务端会校验 NVIDIA 转换器和 ffmpeg。";
    hint.hidden = true;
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
    const request = ++loadVersion;
    const fromBag = format.value === "lerobot-v3";
    $("export-source-label").textContent = fromBag ? "已通过数据检查的录制" : "LeRobot v3 数据集";
    source.disabled = submit.disabled = true;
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
  name.oninput = renderPreview;
  review.onclick = () => {
    if (!busy && source.value) document.dispatchEvent(new CustomEvent("kuavo-review-episode", {detail: source.value}));
  };
  showDatasets.onclick = () => showTab("datasets");
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy || !source.value || source.disabled) return;
    const payload = {format: format.value, source: source.value, name: name.value.trim()};
    busy = true;
    format.disabled = source.disabled = name.disabled = submit.disabled = review.disabled = true;
    status.textContent = "正在导出图像、动作和元数据…";
    showDatasets.hidden = true;
    showError();
    let preferred = payload.source;
    let problem = "";
    try {
      const result = await api("/api/datasets/export", payload);
      status.textContent = result.name + " 已保存 · " + result.frames + " 帧 · " + result.path;
      showDatasets.hidden = false;
      if (payload.format !== "groot-v2.1") {
        format.value = "groot-v2.1";
        preferred = result.name;
        name.value = suggested = "";
      }
    } catch (e) {
      status.textContent = "";
      problem = e.message;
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
    loadSources(event.detail, true);
  });
  document.addEventListener("kuavo-export-dataset", event => {
    if (busy) return;
    format.value = event.detail.format;
    loadSources(event.detail.name, true);
  });
  if (!$("exports").hidden) loadSources();
})();
