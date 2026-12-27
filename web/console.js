const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const STATUS = {queued:"排队中", preparing:"准备中", stopping:"停止中", running:"运行中", finished:"已完成", failed:"失败", stopped:"已停止", lost:"状态未知"};
let data = null, selected = null, timer = null, remoteJobs = [];

async function api(path, body) {
  if (body && document.documentElement.dataset.preview === "true") {
    throw new Error("隔离预览仅使用示例数据，写入和执行操作均已关闭。");
  }
  const res = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {});
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || "请求失败");
  return json;
}
const fmtTime = t => t ? new Date(t * 1000).toLocaleString("zh-CN", {hour12:false}) : "";
const quote = a => /^[\w@%+=:,./-]+$/.test(a) ? a : "'" + a.replace(/'/g, "'\\''") + "'";

function showTab(name, historyMode = "push") {
  if (!tabExists(name)) return;
  const change = $(name).hidden;
  document.querySelectorAll("main > section").forEach(s => {
    s.hidden = s.id !== name;
    s.setAttribute("role", "tabpanel");
    s.setAttribute("aria-labelledby", "tab-" + s.id);
  });
  document.querySelectorAll("#workspace-nav [data-tab]").forEach(b => {
    const active = b.dataset.tab === name;
    b.setAttribute("aria-selected", active);
    b.tabIndex = active ? 0 : -1;
    if (active) {
      const title = b.textContent.trim();
      $("page-location").textContent = title;
      document.title = title + " · Robot Harness";
    }
  });
  if (change) window.scrollTo(0, 0);
  if (location.hash !== "#" + name) {
    history[historyMode === "push" ? "pushState" : "replaceState"](null, "", "#" + name);
  }
  try { localStorage.setItem("tab", name); } catch (e) {}
  document.dispatchEvent(new CustomEvent("kuavo-tab", {detail: name}));
  refresh();
}
document.querySelectorAll("#workspace-nav [data-tab]").forEach(b => b.onclick = () => showTab(b.dataset.tab));
document.querySelectorAll("[data-open-tab]").forEach(b => b.onclick = () => showTab(b.dataset.openTab));
document.querySelectorAll("[data-camera-target]").forEach(button => {
  button.onclick = () => {
    showTab("live");
    const camera = $("live-cameras").querySelector(`[data-camera="${button.dataset.cameraTarget}"]`);
    document.dispatchEvent(new CustomEvent("kuavo-camera-open", {detail: button.dataset.cameraTarget}));
    camera.tabIndex = -1;
    camera.focus({preventScroll: true});
    camera.scrollIntoView({block: "nearest"});
  };
});

let overviewRequest = 0;
async function refresh() {
  const request = ++overviewRequest;
  try {
    const result = await api("/api/overview");
    if (request !== overviewRequest) return;
    if (data && data.datasets_path !== result.datasets_path) remote.sync = Object.create(null);
    data = result;
    $("fatal").hidden = true;
    $("service-state").dataset.state = "online";
    $("service-state").textContent = "本地服务在线";
  } catch (e) {
    if (request !== overviewRequest) return;
    $("service-state").dataset.state = "offline";
    $("service-state").textContent = "本地服务不可用";
    $("fatal").textContent = "无法读取服务状态：" + e.message; $("fatal").hidden = false; return;
  }
  renderOverview(); renderDatasets(); renderForm();
  document.dispatchEvent(new CustomEvent("kuavo-overview", {detail: data}));
  if (["train", "datasets", "jobs"].some(id => !$(id).hidden)) refreshRemote();
  if (!$("jobs").hidden) await refreshJobs();
}

function showStorageForm(open) {
  $("storage-form").hidden = !open;
  $("storage-edit").setAttribute("aria-expanded", String(open));
  $("storage-edit").disabled = open;
  if (open) {
    $("storage-datasets").value = data.datasets_path;
    $("storage-runs").value = data.runs_path;
    $("storage-status").hidden = true;
    $("storage-datasets").focus();
  } else {
    $("storage-edit").focus();
  }
}

async function saveStorage(body) {
  const status = $("storage-status");
  const controls = [...$("storage-form").querySelectorAll("input, button")];
  controls.forEach(control => { control.disabled = true; });
  status.hidden = false;
  status.classList.remove("err");
  status.textContent = "正在保存…";
  try {
    const paths = await api("/api/storage", body);
    remote.sync = Object.create(null);
    Object.assign(data, paths);
    selected = null;
    showStorageForm(false);
    status.textContent = body.reset ? "已恢复默认目录。" : "已保存，新目录已生效。";
    await refresh();
  } catch (error) {
    status.classList.add("err");
    status.textContent = error.message;
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
}

$("storage-edit").onclick = () => showStorageForm(true);
$("storage-cancel").onclick = () => {
  showStorageForm(false);
  $("storage-status").hidden = true;
};
$("storage-reset").onclick = () => saveStorage({reset: true});
$("storage-form").onsubmit = event => {
  event.preventDefault();
  saveStorage({datasets_root: $("storage-datasets").value, runs_root: $("storage-runs").value});
};

function renderOverview() {
  const e = data.env;
  $("env").innerHTML =
    `<dt>Python</dt><dd>${esc(e.python)}（${esc(e.platform)}）</dd>` +
    `<dt>显卡</dt><dd>${e.gpus.length ? e.gpus.map(esc).join("<br>") : "本机没有 NVIDIA 显卡，模型训练在训练机上进行"}</dd>` +
    `<dt>训练命令</dt><dd>${e.lerobot_train ? esc(e.lerobot_train) : "本机未安装（SmolVLA 用训练机的 lerobot 环境）"}</dd>`;
  const running = data.jobs.filter(j => j.status === "running").length;
  $("dataset-count").textContent = data.datasets.length;
  $("job-count").textContent = data.jobs.length;
  $("running-count").textContent = running;
  $("running-count").dataset.empty = String(!running);
  $("counts").innerHTML =
    `<dt>数据集</dt><dd><code>${esc(data.datasets_path)}</code></dd>` +
    `<dt>训练输出</dt><dd><code>${esc(data.runs_path)}</code></dd>`;
  $("storage-edit").disabled = !$("storage-form").hidden;
}

function updateDataTable(root, html) {
  if (root.dataset.html === html) return;
  const focus = root.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
  const scroll = [...root.querySelectorAll(".table-scroll")].map(el => el.scrollLeft);
  root.dataset.html = html;
  root.innerHTML = html;
  root.querySelectorAll(".table-scroll").forEach((el, index) => { el.scrollLeft = scroll[index] || 0; });
  if (focus) [...root.querySelectorAll("[data-focus-key]")].find(b => b.dataset.focusKey === focus)?.focus({preventScroll:true});
}
