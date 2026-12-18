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
  let busy = false;
  let loadVersion = 0;

  function showError(message = "") {
    error.textContent = message;
    error.hidden = !message;
  }

  async function loadSources(preferred = source.value) {
    const request = ++loadVersion;
    const fromBag = format.value === "lerobot-v3";
    $("export-source-label").textContent = fromBag ? "录制" : "LeRobot v3 数据集";
    source.disabled = true;
    submit.disabled = true;
    hint.hidden = true;
    try {
      const options = fromBag
        ? (await api("/api/episodes")).episodes.filter(item => item.quality === "passed" && item.frame_count)
          .map(item => ({
            value: item.id,
            label: item.task + " · " + item.duration_s.toFixed(1) + " 秒 · " + item.file,
            outcome: item.outcome,
          }))
        : (await api("/api/overview")).datasets
          .filter(item => item.version === "v3.0" && (format.value !== "lerobot-v3-grip" || item.state_dim?.[0] === 26))
          .map(item => ({value: item.name, label: item.name + " · " + (item.state_dim?.[0] ?? "?") + " 维"}));
      if (request !== loadVersion) return;
      source.replaceChildren(...options.map(item => {
        const option = new Option(item.label, item.value);
        if (item.outcome) option.dataset.outcome = item.outcome;
        return option;
      }));
      if (options.some(item => item.value === preferred)) source.value = preferred;
      if (options.length) suggestName();
      if (!options.length) {
        hint.textContent = fromBag ? "先导入并检查一段录制。"
          : format.value === "lerobot-v3-grip" ? "先导出一份 26 维的 LeRobot v3 数据集。" : "先导出一份 LeRobot v3 数据集。";
        hint.hidden = false;
      } else {
        updateHint();
      }
      source.disabled = busy || !options.length;
      submit.disabled = busy || !options.length;
    } catch (e) {
      if (request === loadVersion) showError(e.message);
    }
  }

  // 名称留空或仍是上次自动生成的名称时，按来源给出建议名，避免和已有数据集重名。
  let suggested = "";
  async function suggestName() {
    if (name.value && name.value !== suggested) return;
    const option = source.selectedOptions[0];
    if (!option) return;
    let base;
    if (format.value === "lerobot-v3") {
      const stamp = option.textContent.match(/(\d{8})-(\d{6})/);
      base = "kuavo-" + (stamp ? stamp[1].slice(4) + "-" + stamp[2] : option.value.slice(0, 8)) + "-v3";
    } else if (format.value === "lerobot-v3-grip") {
      base = option.value.slice(0, 57) + "-grip1";
    } else {
      base = option.value.slice(0, 53) + "-groot-v21";
    }
    let taken = [];
    try { taken = (await api("/api/overview")).datasets.map(item => item.name); } catch (e) {}
    let candidate = base, index = 2;
    while (taken.includes(candidate)) candidate = base + "-" + index++;
    if (name.value && name.value !== suggested) return;
    name.value = suggested = candidate;
  }

  function updateHint() {
    if (format.value === "lerobot-v3-grip") {
      hint.textContent = "每只手的 6 个手指通道压成 1 个开合量（拇指、食指、中指、无名指、小指取平均），拇指辅助另存进元数据。视频不重新编码。";
      hint.hidden = false;
      return;
    }
    if (format.value !== "lerobot-v3") {
      hint.hidden = true;
      return;
    }
    const outcome = source.selectedOptions[0]?.dataset.outcome;
    hint.hidden = !outcome || outcome === "success";
    hint.textContent = outcome === "failure"
      ? "这段录制的抓取复核为失败。导出的结果保留该标记。"
      : "这段录制仍待人工复核，导出的结果保留该标记。";
  }

  format.onchange = () => { showError(); loadSources(""); };
  source.onchange = () => { updateHint(); suggestName(); };
  showDatasets.onclick = () => showTab("datasets");
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy || !source.value) return;
    const payload = {format: format.value, source: source.value, name: name.value.trim()};
    busy = true;
    format.disabled = source.disabled = name.disabled = submit.disabled = true;
    status.textContent = "正在导出图像、动作和元数据…";
    showDatasets.hidden = true;
    showError();
    let preferred = payload.source;
    try {
      const result = await api("/api/datasets/export", payload);
      status.textContent = result.name + " 已保存 · " + result.frames + " 帧 · " + result.path;
      showDatasets.hidden = false;
      if (payload.format !== "groot-v2.1") {
        format.value = "groot-v2.1";
        preferred = result.name;
        name.value = suggested = result.name.slice(0, 53) + "-groot-v21";
      }
    } catch (e) {
      status.textContent = "";
      showError(e.message);
    } finally {
      busy = false;
      format.disabled = name.disabled = false;
      await loadSources(preferred);
    }
  };
  document.addEventListener("kuavo-tab", event => {
    if (event.detail === "exports") loadSources();
  });
  document.addEventListener("kuavo-export-episode", event => {
    if (busy) return;
    format.value = "lerobot-v3";
    showError();
    loadSources(event.detail);
  });
  if (!$("exports").hidden) loadSources();
})();
