const libraryFormats = [["v3.0", "LeRobot v3"], ["v2.1", "GR00T v2.1"], ["other", "其他格式"]];
const libraryKind = d => ["v3.0", "v2.1"].includes(d.version) ? d.version : "other";
const libraryNumber = n => n.toLocaleString("zh-CN");

function renderLibraryVolume(items, format) {
  const total = (rows, key) => {
    const values = rows.map(d => d[key]).filter(Number.isFinite);
    return rows.length && !values.length ? null : values.reduce((n,v) => n + v, 0);
  };
  const known = key => items.every(d => Number.isFinite(d[key]));
  const frames = total(items, "frames");
  const totals = [
    ["数据集", items.length],
    [known("episodes") ? "演示段数" : "已知段数", total(items, "episodes")],
    [known("frames") ? "总帧数" : "已知帧数", frames],
  ];
  const sections = libraryFormats.map(([key, label]) => {
    const rows = items.filter(d => libraryKind(d) === key);
    return {key, label, number: rows.length, frames: total(rows, "frames")};
  }).filter(s => s.number);
  const signature = JSON.stringify([totals, sections, format]);
  if ($("ds-volume").dataset.signature !== signature) {
    $("ds-volume").dataset.signature = signature;
    $("ds-totals").innerHTML = totals.map(([k,v]) => `<div><dt>${k}</dt><dd>${v == null ? "—" : libraryNumber(v)}</dd></div>`).join("");
    $("ds-distribution").innerHTML = sections.filter(s => s.frames > 0).map(s =>
      `<span data-series="${s.key}" style="flex:${s.frames}"></span>`).join("");
    $("ds-legend").hidden = !sections.length;
    updateDataTable($("ds-legend"), sections.map(s => `<button type="button" data-series="${s.key}"
      data-focus-key="format-${s.key}" aria-pressed="${s.key === format}" title="按格式筛选，再次点击恢复全部">
      ${s.label} <b>${s.frames == null ? "帧数未知" : libraryNumber(s.frames) + " 帧"}</b></button>`).join(""));
  }
  const count = items.filter(d => verified(d.name)).length;
  $("ds-verified").hidden = !remote.overview;
  $("ds-verified").textContent = `已核对 ${count} / ${items.length}`;
}

$("ds-legend").onclick = event => {
  const button = event.target.closest("button[data-series]");
  if (!button) return;
  $("ds-format").value = button.dataset.series === $("ds-format").value ? "all" : button.dataset.series;
  renderDatasets();
};

function renderDatasets() {
  if (!data) return;
  $("dsroot").textContent = data.datasets_path;
  $("sync-summary").textContent = syncSummary();
  const term = $("ds-search").value.trim().toLowerCase(), format = $("ds-format").value;
  renderLibraryVolume(data.datasets, format);
  const rows = data.datasets.filter(d => {
    const kind = libraryKind(d);
    return (format === "all" || format === kind)
      && [d.name, d.robot_type].some(v => String(v || "").toLowerCase().includes(term));
  });
  const sort = $("ds-sort").value;
  if (sort === "name") rows.sort((a, b) => a.name.localeCompare(b.name, "zh-CN", {numeric:true}));
  if (sort === "episodes" || sort === "frames") rows.sort((a,b) => (b[sort] ?? -1) - (a[sort] ?? -1));
  $("ds-count").textContent = "共 " + rows.length + " 个数据集";
  if (!rows.length) {
    const none = !data.datasets.length;
    updateDataTable($("dslist"), `<div class="card data-empty">
      <div class="data-mark"><svg class="icon" aria-hidden="true"><use href="/icons.svg#${none ? "database" : "search"}"/></svg></div>
      <h3>${none ? "本机暂无数据集" : "没有符合筛选条件的数据集"}</h3>
      <p>${none ? "从已通过数据检查的录制导出 LeRobot v3，或核对本机数据集目录。" : "试试其他名称或格式。"}</p>
      <button type="button" id="ds-empty-action" class="ghost">${none ? "选择录制导出" : "清除筛选"}</button></div>`);
    $("ds-empty-action").onclick = () => {
      if (none) showTab("exports");
      else { $("ds-search").value = ""; $("ds-format").value = "all"; renderDatasets(); }
    };
    return;
  }
  function options(d) {
    const v3 = d.version === "v3.0";
    const name = esc(d.name);
    const canTrain = [remote.overview, data].some(source =>
      Object.values(source?.templates || {}).some(t => t.needs_dataset && t.dataset_version === d.version));
    const action = (mode, label) => `<button type="button" data-dataset="${name}" data-action="${mode}"
      data-focus-key="${mode}:${name}" class="text-link" aria-label="${label} · ${name}">${label}</button>`;
    const links = [
      canTrain && action("train", "配置训练"),
      v3 && action("groot-v2.1", "转 GR00T"),
      v3 && d.state_dim?.[0] === 26 && action("lerobot-v3-grip", "转 16 维"),
    ];
    return links.filter(Boolean).join("") || "—";
  }
  const groups = libraryFormats.map(([key,label]) => [key, label, rows.filter(d => libraryKind(d) === key)]);
  const html = groups.filter(([,,items]) => items.length).map(([key, label, items]) =>
    `<div class="card data-table-card">
      <h3 data-series="${key}">${label} <small>${items.length}</small></h3>
      <div class="table-scroll"><table class="data-table" aria-label="${label} 数据集">
        <thead><tr><th>数据集 / 机器人</th><th>演示 / 帧数</th><th>相机 / 帧率</th>
        <th>状态 / 动作</th><th>训练机</th><th>操作</th></tr></thead><tbody>` +
    items.map(d => `<tr>
        <td data-label="数据集"><strong>${esc(d.name)}</strong><small>${esc(d.robot_type || "未知机器人")} · ${esc(d.version || "未知格式")}</small></td>
        <td data-label="演示 / 帧数">${esc(d.episodes ?? "—")} 段<small>${esc(d.frames?.toLocaleString("zh-CN") ?? "—")} 帧</small></td>
        <td data-label="相机 / 帧率">${esc(d.cameras?.length ?? "—")} 路<small>${esc(d.fps ?? "—")} Hz</small></td>
        <td data-label="状态 / 动作">${esc(d.state_dim?.join(" × ") || "—")} / ${esc(d.action_dim?.join(" × ") || "—")} 维</td>
        <td data-label="训练机">${syncCell(d.name)}</td>
        <td data-label="操作"><div class="dataset-actions">${options(d)}</div></td>
      </tr>`).join("") + "</tbody></table></div></div>").join("");
  updateDataTable($("dslist"), html);
}

$("ds-search").oninput = renderDatasets;
$("ds-format").onchange = renderDatasets;
$("ds-sort").onchange = renderDatasets;
document.addEventListener("kuavo-open-dataset", event => {
  const name = event.detail?.name;
  if (typeof name !== "string") return;
  $("ds-format").value = "all";
  $("ds-search").value = name;
  renderDatasets();
});
$("dslist").onclick = event => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.verify) { startSync(button.dataset.verify, true); return; }
  if (button.dataset.sync) { startSync(button.dataset.sync); return; }
  const {dataset:name, action} = button.dataset;
  if (!name) return;
  if (action === "train") { configureTraining(name); return; }
  showTab("exports");
  document.dispatchEvent(new CustomEvent("kuavo-export-dataset", {detail:{name, format:action}}));
};

// 训练机：设置、远端训练台概况和数据集同步状态。
const remote = {settings: null, overview: null, error: "", at: 0, sync: Object.create(null)};
let remoteRequest = 0, choseTrainingTarget = false, choseJobSource = false;
const fmtGpu = line => {
  const [name, total, used] = String(line).split(",").map(part => part.trim());
  const gb = text => (parseFloat(text) / 1024).toFixed(1);
  return total && used ? `${name} · 已用 ${gb(used)} / ${gb(total)} GB` : String(line);
};
const fmtBytes = n => n >= 1e9 ? (n / 1e9).toFixed(2) + " GB" : (n / 1e6).toFixed(1) + " MB";

async function refreshRemote(force = false) {
  if (!force && Date.now() - remote.at < 10000) return;
  remote.at = Date.now();
  const request = ++remoteRequest;
  try {
    const settings = await api("/api/training/settings");
    if (request !== remoteRequest) return;
    if (remote.settings && ["ssh","ssh_port","dir","remote_port"].some(k => remote.settings[k] !== settings[k])) {
      remote.sync = Object.create(null);
    }
    remote.settings = settings;
    if (!remote.settings.configured && !remote.settings.tunnel) {
      remote.overview = null;
      remote.error = "还没有填写训练机连接。";
    } else {
      const overview = await api("/api/training/overview");
      if (request !== remoteRequest) return;
      remote.overview = overview;
      remote.error = "";
    }
  } catch (e) {
    if (request !== remoteRequest) return;
    remote.overview = null;
    remote.error = e.message;
  }
  if (!remote.defaulted && remote.settings) {
    // 首次读取时按是否配置了训练机选默认的运行位置和任务来源，之后尊重手动选择。
    remote.defaulted = true;
    const configured = remote.settings.configured || remote.settings.tunnel;
    if (!choseTrainingTarget) $("train-target").value = configured ? "remote" : "local";
    if (configured && !selected && !choseJobSource) $("job-source").value = "remote";
    if (!$("jobs").hidden) refreshJobs();
  }
  renderTrainingSettings();
  if (data) { renderDatasets(); renderForm(); }
}

function syncSummary() {
  if (remote.overview) return "训练机数据集目录 " + remote.overview.datasets_path + "。同步只新增，不覆盖训练机上已有的数据。";
  return remote.error ? "训练机：" + remote.error : "正在读取训练机…";
}

function verified(name) {
  const state = remote.sync[name];
  return state?.state === "done" && remote.overview?.datasets_path === state.root ? state.sha256 : null;
}

function syncCell(name) {
  const state = remote.sync[name];
  const there = remote.overview?.datasets.some(item => item.name === name);
  if (state?.state === "running") {
    const pct = state.total ? Math.min(100, state.sent / state.total * 100) : 0;
    return `<div class="sync-cell"><progress aria-label="数据集同步进度" max="100" value="${pct.toFixed(1)}"></progress>` +
      `<small>${esc(state.phase)} · ${esc(fmtBytes(state.sent))} / ${esc(fmtBytes(state.total))}</small></div>`;
  }
  const check = '<button class="ghost" type="button" data-verify="' + esc(name) + '">核对内容</button>';
  if (state?.state === "failed") {
    return `<div class="sync-cell"><small class="err">${esc(state.error)}</small>` +
      (state.verify_only ? check : `<button class="ghost" type="button" data-sync="${esc(name)}">重试同步</button>`) + '</div>';
  }
  if (state?.state === "conflict" && state.root === remote.overview?.datasets_path) {
    const diff = Object.entries(state.diff).map(([key, d]) =>
      `<p>${({missing:"远端缺少",changed:"内容不同",extra:"远端多出"})[key]} ${d.count}</p><small>${d.paths.map(esc).join("<br>")}</small>`).join("");
    return `<div class="sync-cell"><details><summary class="err">同名数据有差异</summary>${diff}</details>${check}</div>`;
  }
  if (there && state?.state !== "missing") {
    const digest = verified(name);
    return `<div class="sync-cell">${digest ? '<small title="'+esc(digest)+'">内容一致 · '+esc(digest.slice(0,10))+'</small>' : '同名待核对'}${check}</div>`;
  }
  if (!remote.overview) return `<div class="sync-cell"><small>${esc(remote.error || "读取中…")}</small></div>`;
  return `<div class="sync-cell"><button class="ghost" type="button" data-sync="${esc(name)}">同步到训练机</button></div>`;
}

async function startSync(name, verify_only = false) {
  if (remote.sync[name]?.state === "running") return;
  if (!verify_only && !confirm("确认将数据集同步到训练机？\n" + name + "\n目标目录 " + (remote.overview?.datasets_path || "训练机数据目录")
    + "\n仅新增文件，不覆盖已有数据。")) return;
  const sync = remote.sync;
  sync[name] = {state:"running", total:0, sent:0, phase:verify_only ? "正在核对" : "准备同步"};
  renderDatasets();
  try {
    sync[name] = (await api(verify_only ? "/api/training/verify" : "/api/training/sync", {name, datasets_path:remote.overview?.datasets_path})).sync;
  } catch (e) {
    sync[name] = {state: "failed", verify_only, error: e.message};
  }
  renderDatasets();
  pollSync(name, sync);
}

async function pollSync(name, sync) {
  while (sync === remote.sync && sync[name]?.state === "running") {
    await new Promise(resolve => setTimeout(resolve, 800));
    try { sync[name] = (await api("/api/training/sync?name=" + encodeURIComponent(name))).sync; }
    catch (e) { sync[name] = {state: "failed", error: e.message}; }
    if (!$("datasets").hidden) renderDatasets();
  }
  if (sync === remote.sync && sync[name]?.state === "done") await refreshRemote(true);
}

function renderTrainingSettings() {
  const s = remote.settings, status = $("training-status");
  const state = $("training-host-state");
  state.textContent = remote.overview ? "在线" : !s && !remote.error ? "读取中"
    : s && !s.configured && !s.tunnel ? "未配置" : "未连接";
  state.dataset.tone = remote.overview ? "good" : remote.error ? "warn" : "";
  const memory = $("training-memory");
  const meters = (remote.overview?.gpus || []).flatMap(line => {
    const [model, size, allocated] = String(line).split(",").map(x => x.trim());
    const total = parseFloat(size), used = parseFloat(allocated);
    if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(used) || used < 0 || used > total) return [];
    const pct = Math.round(100 * used / total);
    return [`<div><span>已用显存 · ${esc(model)}</span><strong>${pct}%</strong>
      <progress max="${total}" value="${used}" title="${esc(fmtGpu(line))}" aria-label="${esc(model)} 已用显存"></progress></div>`];
  });
  memory.hidden = !meters.length;
  memory.innerHTML = meters.join("");
  if (!s) {
    status.textContent = remote.error || "正在读取训练机设置…";
    return;
  }
  status.classList.toggle("ok", !!remote.overview);
  status.classList.toggle("err", !!remote.error && s.configured);
  status.textContent = !s.configured && !s.tunnel ? "还没有填写训练机连接。填写后可同步数据集并在训练机上启动训练。"
    : remote.overview ? [s.ssh || "转发端口", s.dir, meters.length ? "" : "显卡 " + ((remote.overview.gpus || []).map(fmtGpu).join("、") || "未检测到")].filter(Boolean).join(" · ")
    : s.ssh + " · " + remote.error;
  if ($("training-form").hidden) {
    $("training-ssh").value = s.ssh; $("training-ssh-port").value = s.ssh_port;
    $("training-dir").value = s.dir; $("training-remote-port").value = s.remote_port;
  }
}

function showTrainingForm(open) {
  $("training-form").hidden = !open;
  $("training-edit").setAttribute("aria-expanded", String(open));
  $("training-edit").disabled = open;
  if (open) $("training-ssh").focus();
}
$("training-edit").onclick = () => showTrainingForm(true);
$("training-cancel").onclick = () => { showTrainingForm(false); renderTrainingSettings(); };
$("training-form").onsubmit = async event => {
  event.preventDefault();
  const controls = [...$("training-form").querySelectorAll("input, button")];
  controls.forEach(control => { control.disabled = true; });
  $("training-status").textContent = "正在保存并连接训练机…";
  try {
    await api("/api/training/settings", {
      ssh: $("training-ssh").value.trim(), ssh_port: Number($("training-ssh-port").value),
      dir: $("training-dir").value.trim(), remote_port: Number($("training-remote-port").value),
    });
    remote.sync = Object.create(null);
    showTrainingForm(false);
    await refreshRemote(true);
  } catch (e) {
    $("training-status").classList.add("err");
    $("training-status").textContent = e.message;
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
};
