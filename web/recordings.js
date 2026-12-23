"use strict";

(() => {
  const cameraNames = {head_cam_h: "头部", wrist_cam_l: "左腕", wrist_cam_r: "右腕"};
  const outcomes = {unreviewed: "待复核", success: "成功", failure: "失败"};
  const jointGroups = [["左臂", 7], ["左手", 6], ["右臂", 7], ["右手", 6]];
  const jointLabels = jointGroups.flatMap(([group, count]) =>
    Array.from({length: count}, (_, index) => group + " " + (index + 1)));
  const position = $("recording-position");
  const canvas = $("recording-chart");
  let recordings = [];
  let episode = null;
  let frames = [];
  let current = 0;
  let requestedFrame = null;
  let imageLoading = false;
  let selection = 0;
  let listRequest = 0;
  let playback = null;
  let cameraSlots = [];
  let replay;
  let committed = false;
  let filter = "all";
  let primary = "head_cam_h";
  let pendingEpisodeId = null;
  const filters = [...document.querySelectorAll("[data-review-filter]")];
  const tools = $("recording-tools");

  function showQueueStatus(message = "") {
    $("queue-status").textContent = message;
    $("queue-status").hidden = !message;
  }

  function searched() {
    const word = $("recording-search").value.trim().toLowerCase();
    return recordings.filter(item => !word || [item.task, item.file, item.id]
      .some(value => String(value || "").toLowerCase().includes(word)));
  }

  function matches(item, key) {
    if (key === "issue") return item.quality !== "passed" || Boolean(item.quality_errors?.length);
    return key === "all" || key === item.outcome;
  }

  function queue() {
    return searched().filter(item => matches(item, filter));
  }

  function clearSelection() {
    stopPlayback();
    selection += 1;
    episode = replay = requestedFrame = null;
    committed = false;
    frames = [];
    current = 0;
    showPose();
    $("recording-player").hidden = true;
  }

  function reconcile(preferred) {
    const candidates = queue();
    const item = candidates.find(row => row.id === preferred)
      || candidates.find(row => row.id === episode?.id) || candidates[0];
    if (item && item.id !== episode?.id && !$("recordings").hidden) {
      openEpisode(item);
    } else {
      if (!item || item.id !== episode?.id) clearSelection();
      renderList();
    }
  }

  function nextPending(id) {
    const all = searched();
    const after = all.findIndex(item => item.id === id) + 1;
    return [...all.slice(after), ...all.slice(0, after)]
      .find(item => item.id !== id && item.outcome === "unreviewed");
  }

  function setFilter(key, clearSearch = false) {
    filter = key;
    if (clearSearch) $("recording-search").value = "";
    showQueueStatus();
    reconcile();
  }

  for (const button of filters) button.onclick = () => setFilter(button.dataset.reviewFilter);
  $("recording-search").oninput = () => setFilter(filter);
  $("review-reset").onclick = () => setFilter("all", true);
  $("recording-import").onclick = () => { tools.open = !tools.open; };
  tools.ontoggle = () => $("recording-import").setAttribute("aria-expanded", String(tools.open));
  $("review-remaining").onclick = () => {
    const next = nextPending(episode?.id);
    if (!next) return;
    showQueueStatus();
    filter = "unreviewed";
    reconcile(next.id);
    revealSelected();
  };

  function showPose() {
    const joints = committed ? replay?.poses[current] : null;
    document.dispatchEvent(new CustomEvent("kuavo-replay-pose", {
      detail: joints && frames[current] ? {joints, time: frames[current].time_s} : null,
    }));
  }

  async function loadReplay(item, request) {
    const markers = $("replay-markers");
    const events = $("replay-events");
    const status = $("replay-diagnostic-status");
    $("replay-count").textContent = "";
    markers.hidden = true;
    markers.replaceChildren();
    events.replaceChildren();
    status.textContent = "正在索引原始 Bag…";
    try {
      const result = await api("/api/episode/replay?" + episodeQuery(item));
      if (request !== selection) return;
      replay = result;
      $("replay-count").textContent = result.events.length ? result.events.length + " 项异常" : "";
      showPose();
      const labels = {camera_gap: "相机帧间隔过长", joint_gap: "关节反馈中断", alignment: "对齐跳帧", motor: "电机故障"};
      const mapped = item.camera_topics || {};
      const topics = {
        [mapped.head_cam_h || "/head_camera/color/image_raw/compressed"]: "头部相机",
        [mapped.wrist_cam_l || "/left_wrist_camera/color/image_raw/compressed"]: "左腕相机",
        [mapped.wrist_cam_r || "/right_wrist_camera/color/image_raw/compressed"]: "右腕相机",
      };
      status.textContent = (result.events.length ? "找到 " + result.events.length + " 项异常。" : "未发现异常。")
        + (result.motor_samples ? "" : " 这段 Bag 缺少有效电机故障码，无法判断电机状态。");
      const duration = item.duration_s || 1;
      const fragment = document.createDocumentFragment();
      const pins = document.createDocumentFragment();
      for (const entry of result.events) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ghost";
        const end = entry.end_s > entry.time_s ? "–" + entry.end_s.toFixed(2) : "";
        button.textContent = entry.time_s.toFixed(2) + end + " 秒 · " + labels[entry.kind]
          + (topics[entry.topic] ? " · " + topics[entry.topic] : "")
          + (entry.codes ? " · " + entry.codes.map(([id, code]) => id + "号 " + code).join("、") : "");
        button.disabled = !frames.length;
        button.onclick = () => {
          stopPlayback();
          const before = frameAtTime(entry.time_s);
          const after = Math.min(frames.length - 1, before + 1);
          showFrame(Math.abs(frames[before].time_s - entry.time_s) <= Math.abs(frames[after].time_s - entry.time_s) ? before : after);
        };
        const pin = document.createElement("span");
        pin.dataset.kind = entry.kind;
        pin.style.left = 100 * Math.min(0.995, Math.max(0, entry.time_s / duration)) + "%";
        pin.style.width = 100 * Math.max(0, (entry.end_s - entry.time_s) / duration) + "%";
        pins.append(pin);
        fragment.append(button);
      }
      markers.append(pins);
      markers.hidden = !result.events.length;
      events.append(fragment);
    } catch (e) {
      if (request === selection) status.textContent = e.message;
    }
  }

  function error(message = "") {
    $("recording-error").textContent = message;
    $("recording-error").hidden = !message;
  }

  function episodeQuery(item, params = {}) {
    return new URLSearchParams({id: item.id, ...params});
  }

  function clipName(item) {
    return item.file.split("/").pop().replace(/\.bag$/i, "").replace(/_/g, "_\u200b");
  }

  function renderList() {
    const list = $("recording-list");
    const scroll = list.scrollTop;
    const all = searched();
    const items = all.filter(item => matches(item, filter));
    for (const button of filters) {
      const key = button.dataset.reviewFilter;
      button.setAttribute("aria-pressed", String(key === filter));
      button.querySelector("span").textContent = all.filter(item => matches(item, key)).length;
    }
    const checked = items.filter(item => item.outcome !== "unreviewed").length;
    $("review-progress").max = Math.max(items.length, 1);
    $("review-progress").value = checked;
    $("review-progress-label").textContent = "已复核 " + checked + " / " + items.length;
    $("review-remaining").hidden = !nextPending(episode?.id);
    $("recording-empty").hidden = Boolean(items.length);
    $("recording-empty").textContent = recordings.length ? "没有符合条件的录制。" : "暂无录制，请先导入 Bag 文件。";
    $("review-reset").hidden = Boolean(items.length || !recordings.length);
    $("recording-count").textContent = items.length ? items.length : "";
    if (!recordings.length) tools.open = true;
    const rows = [];
    const left = list.scrollLeft;
    let day = null;
    for (const item of items) {
      const started = new Date(Number(item.start_ns) / 1e6);
      const itemDay = started.toLocaleDateString("zh-CN");
      if (itemDay !== day) {
        day = itemDay;
        const heading = document.createElement("li");
        heading.className = "folder";
        heading.textContent = itemDay;
        rows.push(heading);
      }
      const row = document.createElement("li");
      const button = document.createElement("button");
      const detail = document.createElement("small");
      const outcome = document.createElement("span");
      button.type = "button";
      button.className = "ghost";
      button.title = item.task + "\n" + item.file;
      button.setAttribute("aria-label", itemDay + " " + item.file + " " + outcomes[item.outcome] + (matches(item, "issue") ? " 数据异常" : ""));
      const filename = document.createElement("span");
      filename.className = "recording-filename";
      filename.textContent = clipName(item);
      button.append(filename);
      outcome.className = "outcome";
      outcome.dataset.outcome = item.outcome;
      outcome.textContent = outcomes[item.outcome];
      detail.textContent = started.toLocaleTimeString("zh-CN", {hour12: false}) + " · " + item.duration_s.toFixed(1) + " 秒";
      if (matches(item, "issue")) {
        const flag = document.createElement("span");
        flag.className = "queue-issue";
        flag.textContent = "数据异常";
        detail.append(flag);
      }
      button.append(outcome, detail);
      button.setAttribute("aria-pressed", item.id === episode?.id);
      button.onclick = () => openEpisode(item);
      row.append(button);
      rows.push(row);
    }
    list.replaceChildren(...rows);
    list.scrollTop = scroll;
    list.scrollLeft = left;
    renderNav();
  }

  function revealSelected() {
    const list = $("recording-list"), button = list.querySelector("[aria-pressed=true]");
    if (!button) return;
    const row = button.getBoundingClientRect(), box = list.getBoundingClientRect();
    if (row.top < box.top) list.scrollTop -= box.top - row.top + 4;
    if (row.bottom > box.bottom) list.scrollTop += row.bottom - box.bottom + 4;
    if (row.left < box.left) list.scrollLeft -= box.left - row.left + 4;
    if (row.right > box.right) list.scrollLeft += row.right - box.right + 4;
  }

  function renderNav() {
    const items = queue();
    const index = items.findIndex(item => item.id === episode?.id);
    $("recording-index").textContent = index < 0 ? "" : (index + 1) + " / " + items.length;
    $("recording-prev").disabled = index <= 0;
    $("recording-next").disabled = index < 0 || index >= items.length - 1;
  }

  function step(offset) {
    const items = queue();
    const index = items.findIndex(item => item.id === episode?.id);
    const next = index < 0 ? null : items[index + offset];
    if (!next) return;
    openEpisode(next);
    revealSelected();
  }
  $("recording-prev").onclick = () => step(-1);
  $("recording-next").onclick = () => step(1);

  async function refreshRecordings(preferred) {
    const request = ++listRequest;
    error();
    try {
      const [{bags}, {episodes}] = await Promise.all([api("/api/bags"), api("/api/episodes")]);
      if (request !== listRequest) return;
      const file = $("bag-file");
      const previous = typeof preferred === "string" ? preferred : file.value;
      file.replaceChildren(...bags.map(bag => new Option(bag.file, bag.file)));
      if (bags.some(bag => bag.file === previous)) file.value = previous;
      file.disabled = !bags.length;
      updateImportButton();
      $("bag-empty").hidden = Boolean(bags.length);
      recordings = episodes;
      const preferredId = pendingEpisodeId;
      pendingEpisodeId = null;
      if (preferredId) {
        filter = "all";
        $("recording-search").value = "";
      }
      const updated = recordings.find(row => row.id === episode?.id);
      if (updated) {
        if ($("recording-outcome").value === episode.outcome) $("recording-outcome").value = updated.outcome;
        episode = updated;
        summarize(updated);
        renderTopics(updated);
      }
      reconcile(preferredId);
      if (preferredId && !recordings.some(row => row.id === preferredId)) showQueueStatus("原录制已不在当前列表中。");
    } catch (e) {
      if (request === listRequest) error("读取录制失败：" + e.message);
    }
  }

  function cameraTimingTable(timing) {
    const cameras = timing?.cameras;
    if (!cameras) return "";
    const ms = value => Number.isFinite(value) ? value.toFixed(1) + " ms" : "—";
    const count = value => Number.isSafeInteger(value) && value >= 0 ? String(value) : "—";
    const rows = Object.entries(cameraNames).map(([key, label]) => {
      const stream = cameras[key];
      const pairs = stream?.exported_pairs;
      const driver = stream?.metadata?.arrival_minus_header;
      const cells = [
        label,
        ms(stream?.header_minus_bag?.median_ms),
        ms(driver?.median_ms),
        ms(pairs?.bag_minus_head?.p95_abs_ms),
        count(pairs?.relative_outside_tolerance),
        count(pairs?.reused_wrist),
      ];
      return "<tr>" + cells.map(cell => "<td>" + cell + "</td>").join("") + "</tr>";
    });
    return "<h4>相机时序</h4><table><thead><tr><th>相机</th><th>原始戳减录包</th>" +
      "<th>驱动到达减原始戳</th><th>配对差 P95</th><th>相对超差</th><th>腕帧复用</th>" +
      "</tr></thead><tbody>" + rows.join("") + "</tbody></table>" +
      "<p>前两列时间差为中位数。配对差按腕图与头图的录包时差绝对值统计。" +
      "相对超差统计腕、头两路时间偏差相差超过 " + ms(timing.tolerance_ms) +
      " 的次数。横线表示无数据或不适用。这些指标仅供复核，不改变导出结果。</p>";
  }

  function renderTopics(item) {
    const quality = item.quality === "passed" ? "数据检查通过" : "数据检查异常";
    const profileLabel = item.camera_profile === "swapped_wrists" ? "腕相机左右互换" : "相机标准映射";
    const handLabel = item.hand_profile === "swapped_hands" ? "灵巧手左右互换" : "灵巧手标准映射";
    $("recording-summary").textContent = [
      item.duration_s.toFixed(1) + " 秒", item.frame_count + " 对齐帧", quality, profileLabel, handLabel,
    ].join(" · ");
    const cameraMapHtml = item.camera_topics
      ? "<p>相机物理映射（<code>" + esc(item.camera_profile || "standard") + "</code>）："
        + Object.entries(item.camera_topics)
          .map(([key, topic]) => (cameraNames[key] || key) + " <code>" + esc(key) + "</code> ← <code>" + esc(topic) + "</code>")
          .join("；") + "</p>"
      : "";
    $("recording-topics").innerHTML =
      (item.quality_errors.length ? "<ul>" + item.quality_errors.map(issue => "<li>" + esc(issue) + "</li>").join("") + "</ul>" : "") +
      cameraMapHtml + cameraTimingTable(item.camera_timing) +
      "<p>对齐时跳过 " + item.dropped_frames + " 帧。手臂与手部动作来源：" +
      Object.values(item.action_sources).map(source => "<code>" + esc(source) + "</code>").join("、") + "</p>" +
      "<table><thead><tr><th>话题</th><th>消息数</th><th>频率</th><th>最大间隔</th></tr></thead><tbody>" +
      Object.entries(item.topics).map(([topic, stat]) => "<tr><td><code>" + esc(topic) + "</code></td><td>" +
        stat.count + "</td><td>" + (stat.hz == null ? "—" : stat.hz.toFixed(2) + " Hz") + "</td><td>" +
        (stat.count < 2 ? "—" : stat.max_gap_s.toFixed(3) + " 秒") + "</td></tr>").join("") + "</tbody></table>";
  }

  function summarize(item) {
    $("recording-title").textContent = clipName(item);
    $("recording-title").title = item.file;
    $("recording-source").textContent = [item.task, item.duration_s.toFixed(1) + " 秒", item.frame_count + " 帧"].join(" · ");
    const issue = matches(item, "issue");
    $("recording-quality").textContent = issue ? "数据异常" : "检查通过";
    $("recording-quality").dataset.tone = issue ? "bad" : "good";
    $("recording-issue-note").hidden = !issue;
    $("recording-issue-note").textContent = (item.quality_errors || []).join(" · ") || "请核对话题与映射检查结果。";
    $("export-recording").hidden = item.quality !== "passed" || !item.frame_count;
  }

  function changePrimary(camera) {
    primary = camera;
    for (const slot of cameraSlots) {
      const active = slot.camera === primary;
      slot.figure.classList.toggle("primary-view", active);
      slot.button.setAttribute("aria-pressed", String(active));
    }
  }

  async function openEpisode(item) {
    if (episode?.id === item.id && frames.length) return;
    stopPlayback();
    const request = ++selection;
    episode = item;
    frames = [];
    committed = false;
    replay = null;
    showPose();
    requestedFrame = null;
    current = 0;
    error();
    renderList();
    revealSelected();
    $("recording-player").hidden = false;
    $("recording-media").hidden = true;
    $("replay-diagnostics").hidden = true;
    $("recording-analysis").hidden = true;
    $("recording-time").textContent = "";
    summarize(item);
    $("recording-outcome").value = item.outcome;
    $("review-status").textContent = "";
    renderTopics(item);
    const status = $("frame-status");
    status.hidden = false;
    status.textContent = item.frame_count ? "正在读取回放…" : "这段录制没有可对齐的帧。";
    if (!item.frame_count) {
      $("replay-diagnostics").hidden = false;
      loadReplay(item, request);
      return;
    }

    try {
      const loaded = [];
      while (loaded.length < item.frame_count) {
        const page = await api("/api/episode/frames?" + episodeQuery(item, {offset: loaded.length, limit: 500}));
        if (request !== selection) return;
        if (!page.frames.length) throw new Error("回放数据不完整");
        loaded.push(...page.frames);
      }
      frames = loaded;
      const joint = $("recording-joint");
      joint.replaceChildren(...item.joints.map((name, index) => new Option(jointLabels[index] || name, index)));
      cameraSlots = item.cameras.map(camera => {
        const figure = document.createElement("figure");
        const imageBox = document.createElement("div");
        const caption = document.createElement("figcaption");
        figure.dataset.camera = camera;
        imageBox.className = "camera-image";
        const button = document.createElement("button");
        button.type = "button";
        const label = cameraNames[camera] || camera;
        button.title = "设为主画面 · " + label;
        button.setAttribute("aria-label", button.title);
        button.textContent = label;
        button.dataset.cameraLabel = label;
        button.onclick = () => changePrimary(camera);
        caption.append(button);
        figure.append(imageBox, caption);
        return {camera, figure, imageBox, button};
      });
      $("recording-cameras").replaceChildren(...cameraSlots.map(slot => slot.figure));
      changePrimary(item.cameras.includes(primary) ? primary : item.cameras[0]);
      position.max = frames.length - 1;
      position.value = 0;
      $("recording-media").hidden = false;
      $("recording-analysis").hidden = false;
      status.hidden = true;
      showFrame(0);
      drawChart();
      $("replay-diagnostics").hidden = false;
      loadReplay(item, request);
    } catch (e) {
      if (request === selection) status.textContent = "读取回放失败：" + e.message;
    }
  }

  function showFrame(index) {
    requestedFrame = index;
    if (!imageLoading) displayRequested();
  }

  async function displayRequested() {
    imageLoading = true;
    while (requestedFrame !== null) {
      const index = requestedFrame;
      requestedFrame = null;
      const version = selection;
      const slots = cameraSlots;
      const status = $("frame-status");
      try {
        const images = await Promise.all(slots.map(async ({camera}) => {
          const img = new Image();
          img.alt = cameraNames[camera] || camera;
          img.src = "/api/episode/image?" + episodeQuery(episode, {frame: index, camera});
          await img.decode();
          return img;
        }));
        if (version !== selection || requestedFrame !== null) continue;
        slots.forEach(({imageBox}, idx) => imageBox.replaceChildren(images[idx]));
        current = index;
        committed = true;
        showPose();
        status.hidden = true;
        position.value = index;
        const first = frames[0].time_s;
        $("recording-time").textContent = (frames[index].time_s - first).toFixed(2) + " / " + (frames.at(-1).time_s - first).toFixed(2) + " s";
        position.setAttribute("aria-valuetext", "第 " + (index + 1) + " 帧，共 " + frames.length + " 帧");
        position.title = position.getAttribute("aria-valuetext");
        drawChart();
      } catch (e) {
        if (version !== selection || requestedFrame !== null) continue;
        stopPlayback();
        status.textContent = "第 " + (index + 1) + " 帧的图像读取失败，拖动进度可重试。";
        status.hidden = false;
      }
    }
    imageLoading = false;
  }

  function stopPlayback() {
    if (playback) cancelAnimationFrame(playback.request);
    playback = null;
    $("play-recording").querySelector("span").textContent = "播放";
    $("play-recording").querySelector("use").setAttribute("href", "/icons.svg#play");
  }

  function frameAtTime(time) {
    let lo = 0, hi = frames.length;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >>> 1;
      if (frames[mid].time_s <= time) lo = mid;
      else hi = mid;
    }
    return lo;
  }

  function tick(now) {
    if (!playback) return;
    const elapsed = playback.time + (now - playback.start) * playback.speed / 1000;
    if (!imageLoading) {
      const target = frameAtTime(elapsed);
      if (target !== current) showFrame(target);
      else if (target === frames.length - 1) {
        stopPlayback();
        return;
      }
    }
    playback.request = requestAnimationFrame(tick);
  }

  $("play-recording").onclick = () => {
    if (playback) {
      stopPlayback();
      return;
    }
    if (!frames.length) return;
    const start = current === frames.length - 1 ? 0 : current;
    if (start !== current) showFrame(start);
    playback = {start: performance.now(), time: frames[start].time_s, speed: Number($("recording-speed").value), request: requestAnimationFrame(tick)};
    $("play-recording").querySelector("span").textContent = "暂停";
    $("play-recording").querySelector("use").setAttribute("href", "/icons.svg#pause");
  };
  $("recording-speed").onchange = () => {
    if (!playback) return;
    playback.time = frames[current].time_s;
    playback.speed = Number($("recording-speed").value);
    playback.start = performance.now();
  };

  position.oninput = () => {
    stopPlayback();
    showFrame(Number(position.value));
  };

  function drawChart() {
    if (!frames.length || !canvas.clientWidth) return;
    const joint = Number($("recording-joint").value);
    const hand = (joint >= 7 && joint < 13) || joint >= 20;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const left = 44, right = width - 18, top = 12, bottom = height - 29;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    const colors = getComputedStyle(canvas);
    let low = hand ? 0 : Infinity, high = hand ? 1 : -Infinity;
    if (!hand) {
      for (const frame of frames) {
        low = Math.min(low, frame.state[joint], frame.action[joint]);
        high = Math.max(high, frame.state[joint], frame.action[joint]);
      }
      const padding = (high - low) * 0.06 || 0.1;
      low -= padding;
      high += padding;
    }
    const first = frames[0].time_s, last = frames.at(-1).time_s;
    const x = time => left + (time - first) / (last - first || 1) * (right - left);
    const y = value => bottom - (value - low) / (high - low) * (bottom - top);
    ctx.font = "11px system-ui";
    ctx.fillStyle = colors.getPropertyValue("--muted");
    ctx.strokeStyle = colors.getPropertyValue("--line");
    for (let tick = 0; tick <= 4; tick++) {
      const value = low + (high - low) * tick / 4;
      const time = first + (last - first) * tick / 4;
      ctx.beginPath();
      ctx.moveTo(left, y(value));
      ctx.lineTo(right, y(value));
      ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(value.toFixed(2), left - 5, y(value) + 4);
      ctx.textAlign = "center";
      ctx.fillText(time.toFixed(1) + "s", x(time), height - 7);
    }
    for (const [field, color, dash] of [["state", "--accent", []], ["action", "--warn", [5, 3]]]) {
      ctx.beginPath();
      ctx.setLineDash(dash);
      ctx.strokeStyle = colors.getPropertyValue(color);
      ctx.lineWidth = 1.6;
      frames.forEach((frame, i) => {
        ctx[i ? "lineTo" : "moveTo"](x(frame.time_s), y(frame[field][joint]));
      });
      ctx.stroke();
    }
    const frame = frames[current];
    ctx.setLineDash([]);
    ctx.strokeStyle = colors.getPropertyValue("--ink");
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x(frame.time_s), top);
    ctx.lineTo(x(frame.time_s), bottom);
    ctx.stroke();
    $("recording-values").textContent = "当前帧 · 状态 " + frame.state[joint].toFixed(3) +
      " · 动作 " + frame.action[joint].toFixed(3) + (hand ? "（0–1）" : "（弧度）");
  }

  $("recording-joint").onchange = drawChart;
  new ResizeObserver(drawChart).observe(canvas);
  $("recording-refresh").onclick = refreshRecordings;
  document.addEventListener("kuavo-manual-refresh", () => {
    if (!$("recordings").hidden) refreshRecordings();
  });
  document.addEventListener("kuavo-bag-downloaded", event => refreshRecordings(event.detail));

  $("export-recording").onclick = () => {
    showTab("exports");
    document.dispatchEvent(new CustomEvent("kuavo-export-episode", {detail: episode.id}));
  };
  function updateImportButton() {
    $("bag-submit").disabled = (!$("bag-file").value && !$("bag-upload").files.length)
      || $("bag-import").dataset.busy === "true";
  }
  $("bag-file").onchange = updateImportButton;
  $("bag-upload").onchange = updateImportButton;

  function uploadBag(file, status) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/bags/upload?" + new URLSearchParams({file: file.name}));
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.responseType = "json";
      xhr.upload.onprogress = event => {
        if (event.lengthComputable) status.textContent = "正在上传 " + Math.round(event.loaded / event.total * 100) + "%";
      };
      xhr.onerror = () => reject(new Error("上传连接中断"));
      xhr.onload = () => {
        if (xhr.status === 201) resolve(xhr.response.file);
        else reject(new Error(xhr.response?.error || "上传失败"));
      };
      xhr.send(file);
    });
  }
  $("bag-import").onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = $("bag-submit");
    const status = $("bag-status");
    let file = $("bag-file").value;
    if (document.documentElement.dataset.preview === "true") {
      status.textContent = "隔离预览不上传或导入文件。";
      return;
    }
    const upload = $("bag-upload").files[0];
    const task = $("bag-task").value.trim();
    const cameraProfile = $("bag-camera-profile") ? $("bag-camera-profile").value : "standard";
    const handProfile = $("bag-hand-profile") ? $("bag-hand-profile").value : "standard";
    if ((!file && !upload) || !task) {
      status.textContent = "请选择文件并填写任务描述。";
      return;
    }
    form.dataset.busy = "true";
    button.disabled = true;
    status.textContent = "正在导入并检查录制…";
    try {
      if (upload) file = await uploadBag(upload, status);
      status.textContent = "正在导入并检查录制…";
      const imported = await api("/api/episodes/import", {
        file, task, camera_profile: cameraProfile, hand_profile: handProfile,
      });
      try { localStorage.setItem("bag-task", task); } catch (e) {}
      $("bag-upload").value = "";
      status.textContent = "导入完成。";
      tools.open = false;
      filter = "all";
      $("recording-search").value = "";
      showQueueStatus("已导入 " + imported.file);
      await openEpisode(imported);
      await refreshRecordings();
    } catch (e) {
      status.textContent = "导入失败：" + e.message;
    } finally {
      form.dataset.busy = "false";
      updateImportButton();
    }
  };

  $("recording-review").onsubmit = async event => {
    event.preventDefault();
    const item = episode;
    const status = $("review-status");
    const button = $("save-review");
    if (!item || button.disabled) return;
    const follow = $("review-follow").checked;
    const selectedOutcome = $("recording-outcome").value;
    const version = selection;
    button.disabled = true;
    $("recording-outcome").disabled = true;
    status.textContent = "正在保存…";
    try {
      const saved = await api("/api/episodes/review", {id: item.id, outcome: selectedOutcome});
      if (saved.id !== item.id) throw new Error("复核结果与所选录制不一致");
      recordings = recordings.map(entry => entry.id === saved.id ? saved : entry);
      if (version === selection && episode?.id === saved.id) {
        episode = saved;
        status.textContent = "已保存。";
        const next = follow && saved.outcome !== "unreviewed" ? nextPending(saved.id) : null;
        if (next && !matches(next, filter)) filter = "unreviewed";
        if (next || !matches(saved, filter)) {
          const finished = !next && !nextPending(saved.id) && saved.outcome !== "unreviewed";
          showQueueStatus(clipName(saved) + " 已标记为" + outcomes[saved.outcome] + (finished ? "。当前搜索范围已全部复核。" : "。"));
          reconcile(next?.id);
          revealSelected();
        } else {
          if (follow && !next && saved.outcome !== "unreviewed") status.textContent = "已保存，当前搜索范围已全部复核。";
          renderList();
        }
      } else reconcile();
    } catch (e) {
      if (episode?.id === item.id) status.textContent = "保存失败：" + e.message;
    } finally {
      button.disabled = false;
      $("recording-outcome").disabled = false;
    }
  };

  function typing(target) {
    return target instanceof Element && Boolean(target.closest("input:not([type=range]), select, textarea, [contenteditable]"));
  }

  document.addEventListener("keydown", event => {
    if ($("recordings").hidden || event.metaKey || event.ctrlKey || event.altKey || typing(event.target)) return;
    if (document.querySelector("dialog[open]") || document.body.classList.contains("menu-open")) return;
    if (event.target !== document.body && !event.target.closest("#recordings")) return;
    if (event.key === " " && event.target.closest("button, summary")) return;
    if (event.repeat && ["1", "2", " "].includes(event.key)) return;
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      step(event.key === "ArrowUp" ? -1 : 1);
    } else if (event.key === " ") {
      if (!frames.length) return;
      event.preventDefault();
      $("play-recording").click();
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      if (!frames.length || event.target === position) return;
      event.preventDefault();
      stopPlayback();
      const frameStep = (event.shiftKey ? 15 : 1) * (event.key === "ArrowLeft" ? -1 : 1);
      showFrame(Math.max(0, Math.min(frames.length - 1, (requestedFrame ?? current) + frameStep)));
    } else if ((event.key === "1" || event.key === "2") && episode && !$("save-review").disabled) {
      $("recording-outcome").value = event.key === "1" ? "success" : "failure";
      $("recording-review").requestSubmit();
    }
  });

  document.addEventListener("kuavo-review-episode", event => {
    pendingEpisodeId = event.detail;
    showTab("recordings");
  });
  document.addEventListener("kuavo-tab", event => {
    if (event.detail === "recordings") refreshRecordings();
    else stopPlayback();
  });
  try {
    const lastTask = localStorage.getItem("bag-task");
    if (lastTask) $("bag-task").value = lastTask;
  } catch (e) {}
  if (!$("recordings").hidden) refreshRecordings();
})();
