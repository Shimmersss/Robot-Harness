// 新建训练的模板和数据集来自所选运行位置的训练台。
function trainSource() {
  return $("train-target").value === "remote" ? remote.overview : data;
}
const trainDrafts = new Map();
const chosenTemplate = Object.create(null);
const draftStore = "workbench.trainingDrafts";
let activeDraft = "", previewKey = "", previewRequest = 0, trainingBusy = false;
// 仅在当前标签页记住模型参数，不保存 SSH 设置、命令、日志或启动状态。
try {
  const saved = JSON.parse(sessionStorage.getItem(draftStore) || "{}");
  for (const target of ["local","remote"]) {
    if (typeof saved.chosen?.[target] === "string") chosenTemplate[target] = saved.chosen[target];
  }
  for (const [key, draft] of saved.drafts || []) {
    if (typeof key === "string" && typeof draft?.steps === "string" && typeof draft?.batch === "string") {
      trainDrafts.set(key, draft);
    }
  }
  if (["local","remote"].includes(saved.target)) {
    $("train-target").value = saved.target;
    choseTrainingTarget = true;
  }
} catch {}
function storeTrainingDrafts() {
  try {
    sessionStorage.setItem(draftStore, JSON.stringify({
      chosen: chosenTemplate, drafts: [...trainDrafts],
      target: choseTrainingTarget ? $("train-target").value : null,
    }));
  } catch {}
}
function trainContext() {
  return JSON.stringify([$("train-target").value,
    $("train-target").value === "remote" ? [remote.settings?.ssh, remote.settings?.dir] : "local", formBody()]);
}
function rememberDraft() {
  if (!activeDraft) return;
  trainDrafts.set(activeDraft, formBody());
  storeTrainingDrafts();
}
function clearPreview(message = "点击「预览命令」查看当前参数生成的命令，预览不会启动训练。") {
  ++previewRequest;
  previewKey = "";
  $("cmd").hidden = $("train-copy").hidden = true;
  $("cmd").textContent = "";
  $("train-preview-note").textContent = message;
}
function configureTraining(name) {
  const dataset = data?.datasets.find(d => d.name === name);
  if (!dataset) return;
  const source = verified(name) && remote.overview?.datasets.some(d => d.name === name && d.version === dataset.version)
    ? "remote" : "local";
  const host = source === "remote" ? remote.overview : data;
  const template = Object.entries(host.templates).find(([, t]) => t.needs_dataset && t.dataset_version === dataset.version);
  if (!template || trainingBusy) {
    showTab("train");
    formError(trainingBusy ? "正在提交任务，请稍候。" : "当前运行位置没有兼容模板。");
    return;
  }
  rememberDraft();
  choseTrainingTarget = true;
  $("train-target").value = source;
  chosenTemplate[source] = template[0];
  activeDraft = "";
  clearPreview();
  formError();
  renderForm();
  $("ds").value = name;
  rememberDraft();
  trainingSummary();
  showTab("train");
}

function renderForm() {
  if (trainingBusy) return;
  const source = trainSource(), tpl = $("tpl"), target = $("train-target").value;
  const remoteTarget = target === "remote";
  $("train-gpu").hidden = !remoteTarget;
  $("train-gpu").textContent = remote.overview
    ? "训练机显卡 · " + ((remote.overview.gpus || []).map(fmtGpu).join("；") || "未检测到")
    : "训练机 · " + (remote.error || "正在读取…");
  const options = Object.entries(source?.templates || {}).map(([k,t]) => `<option value="${esc(k)}">${esc(t.label)}</option>`).join("");
  if (!options) {
    $("form").querySelectorAll("button, select:not(#train-target), input").forEach(control => { control.disabled = true; });
    tpl.replaceChildren(new Option("暂无可用模板", ""));
    $("ds").replaceChildren();
    $("opts").replaceChildren();
    $("tplnote").hidden = $("train-dataset-note").hidden = $("dswrap").hidden = true;
    activeDraft = "";
    clearPreview();
    trainingSummary();
    return;
  }
  if (tpl.dataset.options !== options || !tpl.value) {
    tpl.innerHTML = options;
    tpl.dataset.options = options;
  }
  if (Object.hasOwn(source.templates, chosenTemplate[target])) tpl.value = chosenTemplate[target];
  chosenTemplate[target] = tpl.value;
  onTemplate();
}
function onTemplate() {
  const source = trainSource();
  const template = $("tpl").value;
  const t = source?.templates[template]; if (!t) return;
  const target = $("train-target").value;
  const key = JSON.stringify([target,template]);
  const saved = trainDrafts.get(key);
  const changed = activeDraft !== key;
  activeDraft = key;
  $("tplnote").textContent = t.note || ""; $("tplnote").hidden = !t.note;
  $("dswrap").hidden = !t.needs_dataset;
  const compatible = t.needs_dataset ? source.datasets.filter(item => !t.dataset_version || item.version === t.dataset_version) : [];
  const dataset = $("ds");
  const requested = changed ? saved?.dataset : dataset.value;
  const missing = requested && !compatible.some(d => d.name === requested);
  const html = incompatibleLabel() + compatible.map(d => `<option>${esc(d.name)}</option>`).join("");
  function incompatibleLabel() {
    if (!compatible.length) return '<option value="">暂无兼容的数据集</option>';
    if (missing || (!changed && !dataset.value)) return '<option value="">请选择数据集</option>';
    return "";
  }
  if (dataset.dataset.html !== html || !dataset.options.length) {
    dataset.innerHTML = html;
    dataset.dataset.html = html;
    if (requested && !missing) dataset.value = requested;
  } else if (changed) {
    if (requested && !missing) dataset.value = requested;
    else dataset.selectedIndex = 0;
  }
  if (changed) {
    $("steps").value = saved?.steps ?? t.default_steps;
    $("batch").value = saved?.batch ?? t.default_batch;
    $("opts").innerHTML = Object.entries(t.options || {}).map(([k, o]) =>
      `<label class="check"><input type="checkbox" data-opt="${esc(k)}" ${(saved?.options?.[k] ?? o.default) ? "checked" : ""}>${esc(o.label)}</label>`).join("");
  }
  $("form").querySelectorAll("button, select, input").forEach(control => { control.disabled = false; });
  dataset.disabled = !compatible.length;
  dataset.required = Boolean(t.needs_dataset);
  trainingSummary();
}

function formBody() {
  const options = {};
  $("opts").querySelectorAll("input[data-opt]").forEach(i => options[i.dataset.opt] = i.checked);
  const expected_sha256 = $("train-target").value === "remote" ? verified($("ds").value) : undefined;
  return {expected_sha256, template: $("tpl").value, dataset: $("ds").value, steps: $("steps").value, batch: $("batch").value, options};
}
function formError(msg) { $("formerr").textContent = msg || ""; $("formerr").hidden = !msg; }
function trainingSummary() {
  const body = formBody(), source = trainSource(), t = source?.templates?.[body.template];
  const remoteTarget = $("train-target").value === "remote";
  const dataset = t?.needs_dataset ? source.datasets.find(row => row.name === body.dataset) : null;
  const missing = t?.needs_dataset && !dataset;
  const needsData = Boolean(t?.needs_dataset);
  const validSteps = $("steps").validity.valid && $("batch").validity.valid
    && Number(body.steps) > 0 && Number(body.batch) > 0;
  $("train-scale").hidden = !needsData || !validSteps;
  if (!$("train-scale").hidden) {
    $("scale-steps").textContent = Number(body.steps).toLocaleString("zh-CN");
    $("scale-batch").textContent = Number(body.batch).toLocaleString("zh-CN");
    $("scale-count").textContent = (Number(body.steps) * Number(body.batch)).toLocaleString("zh-CN");
    $("train-scale").title = "按步数与批量的乘积估算，可能重复取样。实际数量受多卡、梯度累积和训练模板影响。";
  }
  $("start-training").querySelector("span").textContent = t && !needsData ? "运行自检" : "开始训练";
  $("start-training").disabled = $("preview").disabled = !t || !!missing || trainingBusy;
  $("train-dataset-note").hidden = !missing;
  $("train-dataset-note").textContent = missing ? "请先选择兼容的 " + (t.dataset_version || "") + " 数据集。"
    + (remoteTarget ? "本机数据集需要先同步到训练机。" : "") : "";
  const summary = [
    ["运行位置", remoteTarget ? (remote.settings?.ssh || "训练机") : "本机"],
    ["模板", t?.label || "不可用"],
    ["数据集", dataset?.name || (needsData ? "待选择" : "—")],
    ...(dataset ? [["格式与规模", [dataset.version, (dataset.episodes ?? "—") + " 段", (dataset.frames ?? "—") + " 帧"].join(" · ")]] : []),
    ...($("train-scale").hidden ? [["步数 / 批量", (body.steps || "—") + " / " + (body.batch || "—")]] : []),
  ];
  const html = summary.map(([k,v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  if ($("training-summary").dataset.html !== html) {
    $("training-summary").dataset.html = html;
    $("training-summary").innerHTML = html;
  }
  $("train-guidance").textContent = !t ? (remote.error || "读取运行环境后即可配置任务。")
    : !needsData ? "管线自检只输出模拟日志，不训练模型。"
    : remoteTarget ? "训练会占用共享显卡。请先确认已获授权，显存充足且不会影响其他任务。"
    : "当前任务将在本机运行。请确认模型、训练环境和算力均已就绪。";
  if (previewKey && previewKey !== trainContext()) clearPreview("参数已变化，请重新预览当前命令。");
}

$("train-target").onchange = () => {
  choseTrainingTarget = true;
  rememberDraft(); formError(); clearPreview(); renderForm();
  storeTrainingDrafts();
};
$("tpl").onchange = () => {
  chosenTemplate[$("train-target").value] = $("tpl").value;
  onTemplate(); formError(); clearPreview();
  rememberDraft();
};
$("form").addEventListener("input", ev => {
  if (["tpl","train-target"].includes(ev.target.id) || trainingBusy) return;
  rememberDraft(); formError(); trainingSummary();
});
const trainRoute = name => ($("train-target").value === "remote" ? "/api/training/" : "/api/") + name;
$("preview").onclick = async () => {
  if (trainingBusy || !$("form").reportValidity()) return;
  formError();
  clearPreview("正在生成命令…");
  const key = trainContext(), request = previewRequest;
  previewKey = key;
  try {
    const r = await api(trainRoute("preview"), formBody());
    if (previewRequest !== request || key !== trainContext()) return;
    $("cmd").textContent = "cd " + quote(r.cwd) + "\n" + r.argv.map(quote).join(" ");
    $("cmd").hidden = $("train-copy").hidden = false;
    $("train-preview-note").textContent = "已生成预览，尚未提交任务。";
  } catch (e) {
    if (previewRequest !== request) return;
    formError(e.message); clearPreview("预览失败，请检查运行环境和参数。");
  }
};
$("train-copy").onclick = async () => {
  if ($("cmd").hidden) return;
  try {
    await navigator.clipboard.writeText($("cmd").textContent);
    $("train-preview-note").textContent = "已复制当前命令。";
  } catch {
    $("train-preview-note").textContent = "无法自动复制，请选中下方命令后手动复制。";
  }
};
$("form").onsubmit = async ev => {
  ev.preventDefault();
  if (trainingBusy || $("start-training").disabled) return;
  formError();
  const target = $("train-target").value, body = formBody();
  const t = trainSource()?.templates[body.template];
  if (!t) { formError("当前运行位置没有可用的模板。"); return; }
  if (t.needs_dataset) {
    const host = target === "remote" ? "训练机 " + (remote.settings?.ssh || "") : "本机";
    const warning = target === "remote" ? "将在训练机上启动训练并占用显卡。\n" + $("train-gpu").textContent
      : "将在本机启动训练并占用计算资源。";
    const version = target === "remote" ? (body.expected_sha256 ? "核对摘要 " + body.expected_sha256 : "使用训练机版本，未与本机核对内容。") : "提交后依次执行，开跑时记录文件摘要。";
    if (!confirm([warning, version, host + " · " + t.label, "数据集 " + body.dataset,
      "训练 " + body.steps + " 步，批量 " + body.batch, "确认启动？"].join("\n"))) return;
  }
  const route = trainRoute("start");
  rememberDraft();
  trainingBusy = true;
  $("form").querySelectorAll("button, input, select").forEach(node => { node.disabled = true; });
  $("start-training").querySelector("span").textContent = "正在启动…";
  try {
    const r = await api(route, body);
    choseJobSource = true;
    $("job-source").value = target;
    $("job-filter").value = "all";
    $("job-search").value = "";
    selected = r.job.id;
    $("detail").hidden = true;
    showTab("jobs");
  } catch (e) { formError(e.message); }
  finally {
    trainingBusy = false;
    $("train-target").disabled = false;
    renderForm();
  }
};
