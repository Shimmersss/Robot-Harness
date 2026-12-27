"use strict";

// 只读本机索引。页面跳转仍由已有的录制、训练和现场模块执行。
(() => {
  const dialog = $("switch-dialog"), input = $("switch-query"), list = $("switch-list");
  const date = new Intl.DateTimeFormat("zh-CN", {month: "long", day: "numeric", weekday: "long"});
  const stamp = new Intl.DateTimeFormat("zh-CN", {month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false});
  const outcome = {success: "成功", failure: "失败", unreviewed: "待复核"};
  const icon = name => `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`;
  const navigation = [...document.querySelectorAll("#workspace-nav [data-tab], #env-open, #help-open")].map(button => ({
    title: button.textContent.trim(), group: "页面", keywords: button.dataset.tab || button.id,
    icon: button.querySelector("use").getAttribute("href").split("#")[1],
    open: () => button.click(),
  }));
  let recordings = [], jobs = [], datasets = [], request = 0, lastRead = -Infinity, loading = false;
  let recent = "recordings", error = "", lastRender = "";
  let hits = [], index = -1, listSignature = "";
  function wrap(row, source) {
    const recording = source === "recordings";
    const status = recording ? row.outcome : row.status;
    const title = recording ? row.file : [row.label || row.template, row.id].filter(Boolean).join(" · ");
    const time = recording ? Number(row.start_ns) / 1e6 : Number(row.started) * 1000;
    const name = recording ? row.task : row.params?.dataset || row.id;
    const size = recording ? (Number.isFinite(row.duration_s) ? row.duration_s.toFixed(1) + " 秒" : "—")
      : row.params?.steps ? row.params.steps + " 步" : "—";
    return {
      title: title || row.id, name, size, time, status, group: recording ? "录制" : "本机训练",
      keywords: [name, row.id, row.template].join(" "), icon: recording ? "clapperboard" : "brain-circuit",
      state: (recording ? outcome : STATUS)[status] || "未知",
      open() {
        if (recording) {
          document.dispatchEvent(new CustomEvent("kuavo-review-episode", {detail: row.id}));
          return;
        }
        showTab(source);
        document.dispatchEvent(new CustomEvent("kuavo-open-local-job", {detail: {id: row.id}}));
      },
    };
  }

  function renderRecent() {
    const isRecording = recent === "recordings";
    const items = (isRecording ? recordings : jobs).slice(0, 4);
    const empty = isRecording ? error || (loading ? "正在读取录制…" : "暂无录制") : "暂无本机训练任务";
    const signature = JSON.stringify([recent, items, items.length ? "" : empty]);
    if (signature === lastRender) return;
    lastRender = signature;
    const box = $("recent-list");
    const active = [...box.children].indexOf(document.activeElement);
    if (!items.length) {
      box.textContent = empty;
      return;
    }
    box.replaceChildren(...items.map(item => {
      const button = document.createElement("button");
      button.type = "button";
      button.title = [item.title, item.name].filter(Boolean).join(" · ");
      button.innerHTML = icon(item.icon) + `<strong>${esc(item.title)}</strong>
        <span class="activity-name">${esc(item.name)}</span><span class="activity-size">${esc(item.size)}</span>
        <span class="st ${esc(item.status)}">${esc(item.state)}</span>
        <time>${item.time && Number.isFinite(item.time) ? stamp.format(item.time) : "—"}</time>` + icon("chevron-right");
      button.onclick = item.open;
      return button;
    }));
    if (active >= 0) box.children[active]?.focus({preventScroll: true});
  }
  for (const button of document.querySelectorAll("[data-recent]")) {
    button.onclick = () => {
      recent = button.dataset.recent;
      document.querySelectorAll("[data-recent]").forEach(b => b.setAttribute("aria-pressed", String(b === button)));
      renderRecent();
    };
  }
  function localJobs(filter) {
    showTab("jobs");
    document.dispatchEvent(new CustomEvent("kuavo-open-local-job", {detail: {filter}}));
  }
  for (const button of document.querySelectorAll("[data-local-jobs]")) {
    button.onclick = () => localJobs(button.dataset.localJobs);
  }
  $("recent-open").onclick = () => {
    if (recent === "jobs") return localJobs("all");
    document.dispatchEvent(new CustomEvent("kuavo-review-episode", {detail: null}));
  };
  $("overview-storage").onclick = () => $("env-open").click();

  function renderReview() {
    const n = recordings.length;
    const next = recordings.find(item => item.status === "unreviewed");
    const counts = Object.keys(outcome).map(key => recordings.filter(item => item.status === key).length);
    $("episode-count").textContent = error ? "—" : n;
    $("review-next").hidden = !next;
    $("review-next").textContent = "继续复核 →";
    $("review-next").onclick = next?.open || null;
    $("review-total").textContent = error || (n ? `录制复核　${counts[0] + counts[1]} / ${n}` : "暂无已导入的录制");
    [...$("review-bar").children].forEach((bar, i) => { bar.style.width = (n ? 100 * counts[i] / n : 0) + "%"; });
    $("review-key").replaceChildren(...(error ? [] : Object.values(outcome).map((label, i) => {
      const span = document.createElement("span");
      span.textContent = label + " " + counts[i];
      return span;
    })));
  }
  async function readEpisodes(force = false) {
    if (!force && (loading || performance.now() - lastRead < 30000)) return;
    const token = ++request;
    loading = true;
    try {
      const result = await api("/api/episodes");
      if (request !== token) return;
      recordings = result.episodes.map(row => wrap(row, "recordings")).sort((a, b) => b.time - a.time);
      error = "";
    } catch {
      if (request !== token) return;
      recordings = [];
      error = "录制读取失败，请刷新重试";
    } finally {
      if (request === token) {
        loading = false;
        lastRead = performance.now();
        renderReview();
        renderRecent();
        if (dialog.open) search();
      }
    }
  }
  function sync(detail) {
    $("desk-date").textContent = date.format(new Date());
    datasets = (detail?.datasets || []).map(({name, version, robot_type}) => ({
      title: name, group: "数据集", icon: "database", keywords: [version, robot_type].join(" "),
      open() {
        showTab("datasets");
        document.dispatchEvent(new CustomEvent("kuavo-open-dataset", {detail: {name}}));
      },
    }));
    jobs = (detail?.jobs || []).map(row => wrap(row, "jobs")).sort((a, b) => b.time - a.time);
    if (dialog.open) search();
    if ($("overview").hidden || document.hidden) return;
    readEpisodes();
    renderRecent();
  }
  document.addEventListener("kuavo-overview", event => sync(event.detail));
  document.addEventListener("kuavo-tab", () => {
    if (!$("overview").hidden) readEpisodes(true);
  });
  document.addEventListener("kuavo-manual-refresh", () => {
    if (!$("overview").hidden) readEpisodes(true);
  });
  sync(data);

  // 结果只提供导航。对话框内保留输入焦点，避免方向键影响回放或运动控制。
  function select(i) {
    list.children[index]?.setAttribute("aria-selected", "false");
    index = i;
    const item = list.children[i];
    if (!item) return input.removeAttribute("aria-activedescendant");
    item.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", item.id);
    item.scrollIntoView({block: "nearest"});
  }
  function search() {
    const words = input.value.trim().toLowerCase().split(/\s+/);
    const matches = [...navigation, ...datasets, ...jobs, ...recordings].filter(item => {
      const text = [item.title, item.group, item.keywords, item.state].join(" ").toLowerCase();
      return words.every(word => text.includes(word));
    });
    const previous = hits[index];
    hits = matches.slice(0, 60);
    $("switch-total").textContent = !hits.length ? "没有匹配的项目" :
      matches.length === hits.length ? hits.length + " 个结果" : "显示前 60 项，共 " + matches.length + " 项";
    const signature = JSON.stringify(hits);
    if (listSignature === signature && index >= 0) return;
    listSignature = signature;
    list.replaceChildren(...hits.map((item, i) => {
      const el = document.createElement("div");
      el.id = "switch-result-" + i;
      el.setAttribute("role", "option");
      el.setAttribute("aria-selected", "false");
      el.innerHTML = icon(item.icon) + `<span>${esc(item.title)}${item.name ? " · " + esc(item.name) : ""}</span><small>${item.group}</small>`;
      el.onclick = () => choose(item);
      return el;
    }));
    const previousIndex = previous ? hits.findIndex(item =>
      item.group === previous.group && item.keywords === previous.keywords && item.title === previous.title) : -1;
    select(hits.length ? Math.max(0, previousIndex) : -1);
  }
  function choose(item) {
    if (!item) return;
    dialog.close();
    item.open();
    if (!document.querySelector("dialog[open]")) $("workspace-content").focus({preventScroll: true});
  }
  function open() {
    if (document.querySelector("dialog[open]") || document.body.classList.contains("menu-open")) return;
    input.value = "";
    index = -1;
    dialog.showModal();
    search();
    input.focus();
    readEpisodes();
  }
  if (!/Mac|iPhone|iPad/.test(navigator.platform)) $("switch-key").textContent = "Ctrl K";
  $("switch-open").onclick = open;
  $("switch-close").onclick = () => dialog.close();
  input.oninput = () => { index = -1; search(); };
  dialog.addEventListener("keydown", event => {
    event.stopPropagation();
    if (event.isComposing || event.target !== input) return;
    if (event.key === "Enter") {
      event.preventDefault();
      choose(hits[index]);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (hits.length) select((index + (event.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length);
    } else if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
    }
  });
  document.addEventListener("keydown", event => {
    if (event.isComposing || event.altKey || event.shiftKey || !(event.metaKey || event.ctrlKey)) return;
    if (event.key.toLowerCase() === "k") {
      event.preventDefault();
      open();
    } else if (event.key === "Enter" && event.target === $("quick-prompt") && !event.repeat) {
      event.preventDefault();
      $("quick-task").requestSubmit();
    }
  });
})();
