const canCancel = job => ["running","queued","preparing"].includes(job.status);
let jobsRequest = 0, jobReadError = "", detailRequest = 0;
let focusJob = null, showLocalList = false;
document.addEventListener("kuavo-open-local-job", event => {
  const {id,filter} = event.detail || {};
  const specific = typeof id === "string" && id.length > 0;
  if (!specific && !["running","all"].includes(filter)) return;
  choseJobSource = true;
  showLocalList = !specific;
  $("job-source").value = "local";
  $("job-filter").value = specific ? "all" : filter;
  $("job-search").value = "";
  selected = focusJob = specific ? id : null;
  $("detail").hidden = $("job-read-error").hidden = true;
  refreshJobs();
});

async function refreshJobs() {
  const source = $("job-source").value, request = ++jobsRequest;
  if (source === "remote") {
    try {
      const result = await api("/api/training/jobs");
      if (request !== jobsRequest || $("job-source").value !== source) return;
      jobReadError = "";
      remoteJobs = result.jobs;
      $("remote-job-status").textContent = (result.gpus || []).map(fmtGpu).join(" · ");
    } catch (e) {
      if (request !== jobsRequest || $("job-source").value !== source) return;
      remoteJobs = [];
      jobReadError = e.message;
      $("remote-job-status").textContent = e.message;
    }
  } else {
    jobReadError = "";
    $("remote-job-status").textContent = "";
  }
  if (request !== jobsRequest || $("job-source").value !== source) return;
  $("remote-job-status").classList.toggle("err", Boolean(jobReadError));
  // 仅在位置确定后展开第一条本机任务，不覆盖手选任务或自动请求训练机日志。
  if (source === "local" && !showLocalList && !selected && (remote.defaulted || choseJobSource || remote.error)
      && $("job-filter").value === "all" && !$("job-search").value.trim()) {
    selected = data?.jobs?.[0]?.id || null;
  }
  renderJobs();
  if (selected && visibleJobs().some(j => j.id === selected)) loadDetail();
}

$("job-source").onchange = () => {
  choseJobSource = true;
  showLocalList = false;
  selected = null;
  focusJob = null;
  $("detail").hidden = true;
  $("job-distribution").hidden = true;
  $("joblist").dataset.html = "";
  $("joblist").textContent = "正在读取任务…";
  $("job-read-error").hidden = true;
  refreshJobs();
};
function visibleJobs() {
  const raw = $("job-source").value === "remote" ? remoteJobs : data?.jobs || [];
  const term = $("job-search").value.trim().toLowerCase(), filter = $("job-filter").value;
  return raw.filter(j => (filter === "all" || j.status === filter) &&
    [j.id, j.label, j.params?.dataset].some(value => String(value || "").toLowerCase().includes(term)));
}

function renderJobDistribution() {
  const panel = $("job-distribution");
  const jobs = $("job-source").value === "remote" ? remoteJobs : data?.jobs || [];
  panel.hidden = !jobs.length;
  if (!jobs.length) return;
  const counts = new Map([["all", jobs.length]]);
  for (const job of jobs) counts.set(job.status, (counts.get(job.status) || 0) + 1);
  updateDataTable(panel, [...$("job-filter").options].filter(option => counts.has(option.value)).map(option => {
    const key = option.value;
    return `<button type="button" data-status="${key}" data-focus-key="filter-${key}"
      aria-pressed="${$("job-filter").value === key}">${option.textContent} <b>${counts.get(key)}</b></button>`;
  }).join(""));
}
$("job-distribution").onclick = event => {
  const button = event.target.closest("button[data-status]");
  if (!button) return;
  const control = $("job-filter");
  control.value = control.value === button.dataset.status ? "all" : button.dataset.status;
  filterJobs();
};

function renderJobs() {
  const jobs = visibleJobs();
  renderJobDistribution();
  const filtered = $("job-filter").value !== "all" || $("job-search").value.trim();
  $("job-count-view").textContent = "共 " + jobs.length + " 项";
  if (!jobs.some(j => j.id === selected)) {
    $("detail").hidden = true;
    $("stop").hidden = true;
    $("job-read-error").hidden = true;
  }
  if (!jobs.length) {
    const heading = jobReadError ? "无法读取训练机任务" : filtered ? "没有符合筛选条件的任务" : "还没有训练任务";
    const text = jobReadError ? "请核对训练机的连接设置。" : filtered ? "试试其他状态或搜索关键词。" : "可先运行管线自检，检查任务和日志流程。";
    const action = jobReadError ? "重试" : filtered ? "清除筛选" : "新建训练";
    updateDataTable($("joblist"), `<div class="card data-empty">
      <div class="data-mark"><svg class="icon" aria-hidden="true"><use href="/icons.svg#${jobReadError ? "triangle-alert" : "activity"}"/></svg></div><h3>${heading}</h3>
      <p>${text}</p><button class="ghost" type="button" id="job-empty-action">${action}</button></div>`);
    $("job-empty-action").onclick = () => {
      if (jobReadError) refreshJobs();
      else if (filtered) { $("job-search").value = ""; $("job-filter").value = "all"; filterJobs(); }
      else showTab("train");
    };
    return;
  }
  const html = `<div class="card data-table-card"><div class="table-scroll">
    <table class="data-table" aria-label="训练任务"><thead><tr>
    <th>任务</th><th>模型</th><th>数据集</th><th>步数</th><th>开始时间</th><th>状态</th></tr></thead><tbody>` +
    jobs.map(j => `<tr class="pick ${j.id === selected ? "on" : ""}" data-id="${esc(j.id)}">
      <td data-label="任务"><button type="button" class="text-link" data-focus-key="job:${esc(j.id)}" aria-pressed="${j.id === selected}">${esc(j.id)}</button></td>
      <td data-label="模型">${esc(j.label)}</td><td data-label="数据集">${esc(j.params?.dataset || "无")}</td>
      <td data-label="步数">${esc(j.params?.steps ?? "—")}</td><td data-label="开始时间">${esc(fmtTime(j.started) || "—")}</td>
      <td data-label="状态"><span class="st ${esc(j.status)}">${esc(STATUS[j.status] || j.status)}</span></td></tr>`).join("") + "</tbody></table></div></div>";
  updateDataTable($("joblist"), html);
}
function filterJobs() {
  renderJobs();
  if (selected && visibleJobs().some(j => j.id === selected)) loadDetail();
}
$("job-search").oninput = filterJobs;
$("job-filter").onchange = filterJobs;
$("joblist").onclick = event => {
  const tr = event.target.closest("tr[data-id]");
  if (!tr) return;
  selected = tr.dataset.id;
  showLocalList = false;
  focusJob = selected;
  $("detail").hidden = true;
  $("stop").hidden = true;
  renderJobs();
  loadDetail(true);
};

async function loadDetail(focus = false) {
  let d;
  const id = selected, source = $("job-source").value, request = ++detailRequest;
  const current = () => request === detailRequest && id === selected
    && source === $("job-source").value && visibleJobs().some(job => job.id === id);
  const route = source === "remote" ? "/api/training/job" : "/api/job";
  try {
    d = await api(route + "?id=" + encodeURIComponent(id));
    if (d.job?.id !== id) throw new Error("任务编号与请求不一致");
  } catch (e) {
    if (current()) {
      $("detail").hidden = true;
      $("job-read-error").textContent = "读取任务详情失败，" + e.message;
      $("job-read-error").hidden = false;
    }
    return;
  }
  if (!current()) return;
  const j = d.job;
  focus ||= focusJob === id;
  if (focus) focusJob = null;
  $("detail").hidden = false;
  $("job-read-error").hidden = true;
  $("detail").dataset.jobId = id;
  $("detail").dataset.source = source;
  if (focus) $("dtitle").focus({preventScroll:true});
  $("dtitle").textContent = j.label + " · " + j.id;
  $("dstatus").className = "st " + j.status;
  $("dstatus").textContent = (STATUS[j.status] || j.status) + (j.returncode != null ? `（退出码 ${j.returncode}）` : "");
  $("stop").hidden = !canCancel(j);
  $("dcmd").textContent = "cd " + quote(j.cwd) + "\n" + j.argv.map(quote).join(" ");
  const log = $("dlog"), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  log.textContent = d.log || "（暂无输出）";
  if (atEnd) log.scrollTop = log.scrollHeight;
  plotLoss(d.points || [], source + ":" + id);
  const result = d.summary || {};
  const progress = $("job-progress");
  progress.hidden = !(Number.isFinite(result.steps) && Number(result.total_steps) > 0);
  if (!progress.hidden) {
    progress.max = result.total_steps;
    progress.value = result.steps;
  }
  const stats = [
    ["训练进度", result.steps == null ? "未报告步数" : result.steps + " / " + result.total_steps],
    ["最新 loss", result.latest_loss == null ? "未记录" : result.latest_loss],
    ["学习率", result.learning_rate ?? "未记录"],
    ["总耗时", result.seconds == null ? "—" : result.seconds.toFixed(1) + " 秒"],
  ];
  if (d.colab) {
    const c = d.colab;
    if (c.web_fallback) stats.push(["网页备用入口", "本机未获分配。若打开的是 Colab 首页，先上传访达选中的笔记本，再点击运行。"]);
    const speed = c.steps_s ?? c.recent_steps_s;
    stats.push(
      [c.steps_s == null ? "最近区间" : "训练均速", speed == null ? "—" : speed.toFixed(2) + " 步/秒"],
      ["预留显存峰值", j.params?.gpu === "CPU" ? "无卡" : c.peak_mib == null ? "—" : (c.peak_mib / 1024).toFixed(2) + " GiB"],
      ["账户运行费率", c.cu_h == null ? "—" : c.cu_h.toFixed(2) + " CU/小时"],
      ["账户余额减少", c.account_delta_cu == null ? "待结算" : c.account_delta_cu.toFixed(2) + " CU"],
    );
    if (c.dataset_source || c.env_source || c.model_source || c.setup_s != null) {
      const sources = {local: "当前实例", drive: "Google Drive", mac: "Mac 上传", network: "在线安装", hf: "Hugging Face"};
      const seconds = value => value == null ? "—" : value.toFixed(1) + " 秒";
      const origin = (key, time) => (sources[key] ?? "—") + (time == null ? "" : " · " + seconds(time));
      stats.push(
        ["数据集查找", origin(c.dataset_source, c.dataset_s)],
        ["Python 环境", origin(c.env_source, c.env_s)],
        ["基座模型", origin(c.model_source, c.model_s)],
        ["环境与模型准备", seconds(c.setup_s) + (c.parallel_setup ? " · 并行" : "")],
      );
      if (c.drive_model_s != null) stats.push(["Drive 模型参考耗时", seconds(c.drive_model_s)]);
      if (c.hf_model_s != null) stats.push(["HF 模型参考耗时", seconds(c.hf_model_s)]);
    } else if (j.params?.drive) {
      const cache = value => value === "hit" ? "命中" : value === "miss" ? "未命中" : "—";
      stats.push(
        ["数据集缓存", cache(c.dataset_cache)],
        ["模型缓存", cache(c.model_cache)],
      );
    }
    if (j.params?.drive) {
      stats.push(
        ["训练起点", !j.params.resume ? "基座模型" : c.resumed_step == null ? "—" : "第 " + c.resumed_step + " 步"],
        ["Drive 最新断点", c.saved_step == null ? "—" : "第 " + c.saved_step + " 步"],
      );
    }
  }
  $("job-result").innerHTML = stats.map(([key, value]) => "<div><dt>" + esc(key) + "</dt><dd>" + esc(value) + "</dd></div>").join("");
  if (focus) $("detail").scrollIntoView({block:"start"});
  $("job-identity").hidden = !j.supervisor;
  $("job-identity").textContent = "提交于 " + fmtTime(j.submitted) +
    (j.dataset_sha256 ? " · 数据集 " + j.dataset_files + " 个文件 · SHA-256 " + j.dataset_sha256 : "");
  $("job-failure").hidden = !(result.error || j.error);
  $("job-failure").textContent = result.error || j.error || "";
  const where = source === "remote" ? "训练机 " : "";
  const missing = !d.checkpoint && d.expects_checkpoint && j.status === "finished";
  $("dcheckpoint").hidden = !d.checkpoint && !missing;
  $("dcheckpoint").textContent = d.checkpoint ? "检查点（" + where + "第 " + (d.checkpoint_step ?? "?") + " 步）" + d.checkpoint
    : "任务已完成，但没有找到检查点。";
  $("dcheckpoint").classList.toggle("err", missing);
  const evaluation = d.evaluation;
  $("job-eval").hidden = !evaluation;
  if (evaluation) {
    $("job-eval-counts").textContent = evaluation.valid_windows == null ? "" :
      `有效窗口 ${evaluation.valid_windows} · 无效 ${evaluation.invalid_windows} · 缺值不计入均值`;
    const groups = [["left_arm", "左臂"], ["left_hand", "左手"], ["right_arm", "右臂"], ["right_hand", "右手"]];
    const cell = value => value == null ? "—" : value.toFixed(4);
    $("job-eval-table").innerHTML = "<tr><th>帧</th><th>输出形状</th><th>有限值</th>" +
      groups.map(([, label]) => "<th>" + label + "</th>").join("") + "</tr>" +
      evaluation.rows.map(row => "<tr><td>" + esc(row.frame) + "</td><td>(" + esc(row.shape) + ")</td><td>" + (row.finite ? "是" : "否") + "</td>" +
        groups.map(([key]) => "<td>" + cell(row.errors[key]) + "</td>").join("") + "</tr>").join("") +
      "<tr><th colspan=\"3\">平均绝对误差</th>" + groups.map(([key]) => "<th>" + cell(evaluation.mean[key]) + "</th>").join("") + "</tr>";
  }
}
$("job-last-log").onclick = () => {
  $("dlog").focus({preventScroll:true});
  $("dlog").scrollTop = $("dlog").scrollHeight;
  $("dlog").scrollIntoView({block:"nearest"});
};
$("stop").onclick = async () => {
  const source = $("job-source").value;
  const id = selected;
  if (!id || $("detail").dataset.jobId !== id || $("detail").dataset.source !== source
      || $("detail").hidden || $("stop").hidden || $("stop").disabled) return;
  const running = visibleJobs().find(job => job.id === id && canCancel(job));
  if (!running) { refreshJobs(); return; }
  const where = source === "remote" ? "训练机 " + (remote.settings?.ssh || "") : "本机";
  if (!confirm("确认停止这个训练任务？\n" + where + " · " + id + "\n" + running.label
    + "\n未保存的训练进度可能丢失。")) return;
  const route = source === "remote" ? "/api/training/stop" : "/api/stop";
  $("stop").disabled = true;
  try {
    await api(route, {id});
    await refresh();
  } catch (e) {
    if (selected === id && $("job-source").value === source) {
      $("job-read-error").textContent = "停止任务失败，" + e.message;
      $("job-read-error").hidden = false;
    }
  } finally { $("stop").disabled = false; }
};

let jobPoints = [], chartWidth = 0, chartId = "", lossCursor = null, chartX = [];
const lossChart = $("chart");

function plotLoss(points, id) {
  const next = points.filter(p => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]));
  if (id === chartId && next.length === jobPoints.length &&
      next.every((p, i) => p[0] === jobPoints[i][0] && p[1] === jobPoints[i][1])) return;
  if (chartId !== id) lossCursor = null;
  chartId = id;
  jobPoints = next;
  redrawLoss();
}
function redrawLoss() {
  const hasPoints = Boolean(jobPoints.length);
  lossChart.innerHTML = chart(jobPoints);
  if (hasPoints) {
    lossChart.tabIndex = 0;
    lossChart.setAttribute("role", "slider");
    lossChart.setAttribute("aria-label", "训练损失，按左右方向键查看各步");
    lossChart.setAttribute("aria-valuemin", 0);
    lossChart.setAttribute("aria-valuemax", jobPoints.length - 1);
    inspectLoss(lossCursor);
  } else {
    for (const key of ["tabindex", "role", "aria-label", "aria-valuemin", "aria-valuemax", "aria-valuenow", "aria-valuetext"]) {
      lossChart.removeAttribute(key);
    }
    $("loss-readout").textContent = "";
  }
}
function inspectLoss(index) {
  if (!jobPoints.length) return;
  lossCursor = index == null ? null : Math.max(0, Math.min(index, jobPoints.length-1));
  const i = lossCursor ?? jobPoints.length - 1, [step, value] = jobPoints[i];
  const text = "第 " + step.toLocaleString("zh-CN") + " 步 · " + value.toPrecision(5);
  $("loss-readout").textContent = text;
  lossChart.setAttribute("aria-valuenow", i);
  lossChart.setAttribute("aria-valuetext", text);
  $("loss-cursor").setAttribute("transform", "translate(" + chartX[i][0] + " 0)");
  $("loss-dot").setAttribute("cy", chartX[i][1]);
}
function inspectPointer(event) {
  const svg = lossChart.querySelector("svg");
  if (!svg || !chartX.length) return;
  const screen = svg.getScreenCTM();
  if (!screen) return;
  const pixel = new DOMPoint(event.clientX, event.clientY).matrixTransform(screen.inverse()).x;
  let i = 0;
  for (let j = 1; j < chartX.length; j++) {
    if (Math.abs(pixel - chartX[j][0]) < Math.abs(pixel - chartX[i][0])) i = j;
  }
  inspectLoss(i);
}
lossChart.onpointerdown = lossChart.onpointermove = inspectPointer;
lossChart.onpointerleave = event => { if (event.pointerType === "mouse") inspectLoss(null); };
lossChart.onkeydown = event => {
  if (!jobPoints.length) return;
  const i = lossCursor ?? jobPoints.length - 1;
  const next = {ArrowLeft:i-1, ArrowDown:i-1, ArrowRight:i+1, ArrowUp:i+1, Home:0, End:jobPoints.length-1};
  if (!Object.hasOwn(next, event.key)) return;
  event.preventDefault();
  inspectLoss(next[event.key]);
};
new ResizeObserver(() => {
  const width = $("chart").clientWidth;
  if (width && width !== chartWidth) {
    chartWidth = width;
    redrawLoss();
  }
}).observe($("chart"));

document.addEventListener("kuavo-manual-refresh", () => {
  if (["train", "datasets", "jobs"].some(id => !$(id).hidden)) refreshRemote(true);
});

function chart(pts) {
  chartX = [];
  if (!pts.length) return '<div class="empty">还没有记录 loss。</div>';
  const W = Math.max(250, lossChart.clientWidth), narrow = W < 480;
  const H = narrow ? 195 : 226, L = narrow ? 48 : 58, R = 30, T = 13, B = 27;
  let x0 = Infinity, x1 = -Infinity, y0 = 0, y1 = 0;
  for (const [x,y] of pts) {
    x0 = Math.min(x0, x); x1 = Math.max(x1, x);
    y0 = Math.min(y0, y); y1 = Math.max(y1, y);
  }
  if (y0 === y1) y1 = 1;
  else y1 += (y1 - y0) * .06;
  const sx = x => L + (x - x0) / (x1 - x0 || 1) * (W - L - R);
  const sy = y => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const label = value => {
    const v = Math.abs(value);
    return v >= 10000 || (v > 0 && v < .001) ? value.toExponential(1) : String(Number(value.toPrecision(3)));
  };
  let grid = "";
  const splits = narrow ? 3 : 4;
  for (let i = 0; i <= splits; i++) {
    const y = y0 + (y1 - y0) * i / splits;
    grid += `<line x1="${L}" x2="${W-R}" y1="${sy(y)}" y2="${sy(y)}" stroke="var(--line)" stroke-dasharray="4 4"/>
      <text x="${L-9}" y="${sy(y)+4}" text-anchor="end">${label(y)}</text>`;
  }
  const ticks = Math.min(splits, Math.floor(x1-x0));
  for (let i = 0; i <= ticks; i++) {
    const x = Math.round(x0 + (x1-x0) * i / (ticks || 1));
    grid += `<text x="${sx(x)}" y="${H-5}" text-anchor="middle">${x >= 100000 ? label(x) : x}</text>`;
  }
  chartX = pts.map(([x,y]) => [sx(x).toFixed(2),sy(y).toFixed(2)]);
  const path = chartX.map(([x, y],i) => (i ? "L" : "M") + x + " " + y).join(" ");
  return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="loss 曲线">
    <defs><linearGradient id="loss-fill" x2="0" y2="1">
      <stop stop-color="var(--accent)" stop-opacity=".22"/><stop offset="1" stop-color="var(--accent)" stop-opacity=".012"/>
    </linearGradient></defs>${grid}
    <path d="${path} L ${chartX.at(-1)[0]} ${H-B} L ${chartX[0][0]} ${H-B} Z" fill="url(#loss-fill)"/>
    <path d="${path}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linejoin="round"/>
    <g id="loss-cursor"><line y1="${T}" y2="${H-B}" stroke="var(--accent)" opacity=".55" stroke-dasharray="4 3"/>
      <circle id="loss-dot" r="5" fill="var(--accent)" stroke="var(--panel)" stroke-width="2.5"/></g>
    </svg>`;
}

timer = setInterval(() => { if (!document.hidden) refresh(); }, 2500);
function tabExists(name) { return [...document.querySelectorAll("#workspace-nav [data-tab]")].some(b => b.dataset.tab === name); }
let first = "overview";
try { first = localStorage.getItem("tab") || first; } catch (e) {}
if (tabExists(location.hash.slice(1))) first = location.hash.slice(1);
const localJob = new URLSearchParams(location.search).get("localJob");
if (first === "jobs" && /^\d{8}-\d{6}-colab_smol_[a-f0-9]{8}$/.test(localJob || "")) {
  document.dispatchEvent(new CustomEvent("kuavo-open-local-job", {detail: {id: localJob}}));
}
showTab(tabExists(first) ? first : "overview", "replace");
window.addEventListener("hashchange", () => {
  const name = location.hash.slice(1);
  if (name === "workspace-content") return;
  const page = tabExists(name) ? name : "overview";
  if ($(page).hidden) showTab(page, "replace");
});
