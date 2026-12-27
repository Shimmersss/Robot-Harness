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

  let pendingJump = null;
  let diagnostics = null;
  let captureRequest = 0;
  const phaseNames = {reach: "伸手", close: "闭手", arrive: "到盒口", release: "松手"};
  const details = document.createElement("div");
  details.id = "capture-review";
  details.innerHTML = `
    <div class="row"><strong id="capture-ready"></strong><span id="capture-origins"></span></div>
    <div class="capture-track" id="capture-track"></div>
    <div class="row" id="capture-events"></div>
    <details id="capture-rgb" hidden>
      <summary id="capture-rgb-summary"></summary>
      <p>点击阶段回看三路画面。亮度从 0 到 255，变化量为同路前后两张关键帧缩略图的平均 RGB 绝对差。只检查画面质量，抓取结果需人工复核。</p>
      <div id="capture-rgb-rows"></div>
    </details>
    <details id="capture-labels">
      <summary>阶段标记与补采信息</summary>
      <p>按关节与手指变化估算第一轮抓放。到盒口取松手前臂角接近释放姿态的时刻，请看画面复核。只保存你填入的帧。</p>
      <div id="capture-phases" class="capture-grid"></div>
      <p id="capture-pose"></p>
      <div id="capture-fields" class="capture-grid"></div>
      <p>填好后点「保存复核」。旋转只影响新导出的头图，回放保留原图。</p>
    </details>
    <details id="capture-cut">
      <summary>截取片段加入导出清单</summary>
      <p>拖动回放，分别选定起止帧。包含首尾，手选片段不再自动裁剪。加入前请保存已修改的复核信息。</p>
      <div class="row">
        <button type="button" class="ghost" id="capture-in">设为起点</button>
        <button type="button" class="ghost" id="capture-out">设为终点</button>
        <output id="capture-interval"></output>
        <button type="button" class="ghost" id="capture-add">加入清单</button>
        <button type="button" class="ghost" id="capture-view">查看清单</button>
      </div>
      <p id="capture-saved" role="status"></p>
    </details>`;
  $("recording-review").before(details);

  const fields = {
    session_id: ["采集场次"], calibration_id: ["标定版本"],
    split: ["用途", ["trial", "H-train", "H-eval", "A-set"]],
    position: ["摆位", Array.from({length: 13}, (_, i) => i < 9 ? "P" + (i + 1) : "E" + (i - 8))],
    angle: ["角度", {"0": "0°", "15": "15°", "30": "30°"}],
    arm: ["操作手", {left: "左手", right: "右手", both: "双手"}],
    full_reach: ["完整伸臂", {true: "是", false: "否"}],
    head_export_rotation_degrees: ["头图导出方向", {0: "原图", 180: "旋转 180°"}],
    failure_reason: ["失败原因"],
  };
  for (const [key, [title, choices]] of Object.entries(fields)) {
    const label = document.createElement("label");
    const input = document.createElement(choices ? "select" : "input");
    input.id = "capture-" + key;
    if (choices) {
      if (key !== "head_export_rotation_degrees") input.add(new Option("待确认", ""));
      const options = Array.isArray(choices) ? choices.map(k => [k, k]) : Object.entries(choices);
      for (const [v, name] of options) input.add(new Option(name, v));
    } else input.maxLength = 160;
    label.append(title, input);
    $("capture-fields").append(label);
  }

  function jump(frame) {
    if (!Number.isInteger(frame) || !frames.length) return;
    stopPlayback();
    showFrame(Math.max(0, Math.min(frame, frames.length - 1)));
  }

  function frameButton(label, callback) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost";
    button.textContent = label;
    button.onclick = callback;
    return button;
  }

  function readMarks() {
    const markers = {};
    for (const key of Object.keys(phaseNames)) {
      const input = $("capture-marker-" + key);
      if (input?.value) markers[key] = Number(input.value) - 1;
    }
    return markers;
  }

  function annotations() {
    const values = {markers: readMarks()};
    for (const key of Object.keys(fields)) {
      const value = $("capture-" + key).value;
      if (value === "") continue;
      values[key] = key === "full_reach" ? value === "true"
        : ["angle", "head_export_rotation_degrees"].includes(key) ? Number(value) : value;
    }
    return values;
  }

  function drawCaptureEvents() {
    const events = $("capture-events"), track = $("capture-track");
    events.replaceChildren();
    track.replaceChildren();
    const marks = readMarks();
    const add = (label, frame, kind) => {
      if (!frames[frame]) return;
      const node = frameButton(label + " · " + (frame + 1), () => jump(frame));
      node.dataset.kind = kind;
      node.title = "定位到录制第 " + frames[frame].time_s.toFixed(2) + " 秒";
      events.append(node);
      const pin = document.createElement("span");
      pin.style.left = 99.5 * frame / (frames.length - 1 || 1) + "%";
      pin.dataset.kind = kind;
      track.append(pin);
    };
    for (const [key, title] of Object.entries(phaseNames)) {
      const candidate = diagnostics?.candidates[key];
      const frame = marks[key] ?? candidate;
      add(title + (key in marks ? "" : "候选"), frame, key in marks ? "marked" : "candidate");
    }
    for (const item of diagnostics?.sampling.events || []) {
      const label = item.kind === "gap" ? "缺口 " + item.time_s.toFixed(2) + " 秒附近" : "复用";
      add(label, item.frame, item.kind);
    }
    if (Object.values(episode?.action_sources || {}).some(source => source?.startsWith("next_frame:"))) {
      add("反馈替代起点", diagnostics?.sampling.start ?? 0, "fallback");
    }
    track.hidden = !track.children.length;
  }

  let bounds = [];
  function showBounds() {
    $("capture-interval").textContent = bounds.map(v => v == null ? "未选" : "第 " + (v + 1) + " 帧").join(" – ");
    $("capture-add").disabled = !bounds.every(Number.isInteger) || bounds[0] >= bounds[1];
    $("capture-saved").textContent = "";
  }
  $("capture-in").onclick = () => { if (committed) { bounds[0] = current; showBounds(); } };
  $("capture-out").onclick = () => { if (committed) { bounds[1] = current; showBounds(); } };
  $("capture-view").onclick = () => showTab("exports");
  $("capture-add").onclick = () => {
    const detail = {id: episode.id, start: bounds[0], end: bounds[1], accepted: false};
    document.dispatchEvent(new CustomEvent("kuavo-batch-append", {detail}));
    $("capture-saved").textContent = detail.accepted ? "已加入导出清单，可继续选下一段。" : "尚未加入，请检查清单是否包含同一片段或正在导出。";
  };

  function resetCapture(item) {
    diagnostics = null;
    bounds = [null, null];
    showBounds();
    $("capture-cut").hidden = !item.frame_count || item.quality !== "passed";
    $("capture-ready").dataset.tone = "";
    $("capture-ready").textContent = item.frame_count ? "正在检查 15 Hz 取样…" : "没有可取样的对齐帧";
    $("capture-origins").textContent = ["arm", "hand"].map(key => {
      const value = item.action_sources?.[key];
      return (key === "arm" ? "手臂" : "手指") + " · " + (!value ? "来源未知"
        : value.startsWith("next_frame:") ? "下一帧反馈替代" : value === "verified_l2_target" ? "核对目标" : "录制指令");
    }).join("　");
    $("capture-phases").replaceChildren();
    $("capture-pose").textContent = "";
    $("capture-rgb").hidden = true;
    const saved = item.annotations || {};
    for (const key of Object.keys(fields)) {
      $("capture-" + key).value = saved[key] ?? (key === "head_export_rotation_degrees" ? "0" : "");
    }
    for (const [key, title] of Object.entries(phaseNames)) {
      const label = document.createElement("label"), input = document.createElement("input");
      input.type = "number";
      input.min = 1;
      input.max = item.frame_count;
      input.step = 1;
      input.placeholder = "待标记";
      input.id = "capture-marker-" + key;
      input.setAttribute("form", "recording-review");
      input.oninput = drawCaptureEvents;
      if (saved.markers?.[key] != null) input.value = saved.markers[key] + 1;
      label.append(title + "帧", input);
      const mark = frameButton("用当前帧", () => {
        if (committed) {
          input.value = current + 1;
          drawCaptureEvents();
        }
      });
      mark.setAttribute("aria-label", title + "设为当前帧");
      const box = document.createElement("div");
      box.append(label, mark);
      $("capture-phases").append(box);
    }
    drawCaptureEvents();
  }

  function drawKeyframes(rows) {
    $("capture-rgb").hidden = !rows.length;
    const list = $("capture-rgb-rows");
    list.replaceChildren();
    let flagged = 0;
    for (const row of rows) {
      const line = document.createElement("div");
      const label = phaseNames[row.stage] + (row.manual ? "" : "候选") + " · " + (row.frame + 1);
      line.append(frameButton(label, () => jump(row.frame)));
      for (const [key, channel] of Object.entries(row.cameras)) {
        const cell = document.createElement("span");
        cell.textContent = cameraNames[key]
          + (channel.mean_luma == null ? "" : " · 亮度 " + channel.mean_luma)
          + (channel.rgb_change == null ? "" : " · 变化 " + channel.rgb_change);
        if (channel.issues.length) {
          cell.dataset.tone = "warn";
          cell.textContent += " · " + channel.issues.join("、");
          flagged++;
        }
        line.append(cell);
      }
      list.append(line);
    }
    $("capture-rgb-summary").textContent = "关键帧画面检查 · " + rows.length + " 帧"
      + (flagged ? " · " + flagged + " 处提示" : " · 三路可读");
  }

  async function loadCapture(item, request) {
    const attempt = ++captureRequest;
    if (document.documentElement.dataset.preview === "true") {
      $("capture-ready").textContent = "预览模式不读取实际录制索引";
      return;
    }
    try {
      const result = await api("/api/episode/analysis?" + episodeQuery(item));
      if (request !== selection || attempt !== captureRequest) return;
      diagnostics = result;
      const s = result.sampling;
      item.sampling = s;
      renderList();
      $("capture-ready").textContent = s.ready ? "15 Hz 可取样 · " + s.frames + " 帧 · 复用 " + s.reused + " 帧"
        : "15 Hz 预检 · " + s.reason;
      $("capture-ready").dataset.tone = s.ready ? "good" : "bad";
      $("capture-pose").textContent = "首帧双臂最大偏差　H02 " + result.start_pose.h02.max_abs_deg.toFixed(1)
        + "°　VLA-ready " + result.start_pose.vla_ready.max_abs_deg.toFixed(1) + "°";
      if (result.signal_arm) {
        $("capture-pose").textContent += "　五指变化较大的通道 · " + (result.signal_arm === "left" ? "左" : "右");
      }
      for (const key of Object.keys(phaseNames)) {
        const frame = result.candidates[key];
        $("capture-marker-" + key).placeholder = frame == null ? "待标记" : "候选 " + (frame + 1);
      }
      drawKeyframes(result.rgb || []);
      drawCaptureEvents();
    } catch (e) {
      if (request === selection && attempt === captureRequest) $("capture-ready").textContent = "预检失败 · " + e.message;
    }
  }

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
    if (key === "issue") return item.quality !== "passed" || Boolean(item.quality_errors?.length)
      || item.sampling?.ready === false;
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
    $("recording-blank").hidden = Boolean(items.length);
    $("recording-blank-action").textContent = recordings.length ? "清除筛选" : "导入 Bag 文件";
    $("recording-blank-action").onclick = () => {
      if (recordings.length) setFilter("all", true);
      else {
        tools.open = true;
        $("bag-file").focus();
        tools.scrollIntoView({block:"start"});
      }
    };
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
      detail.textContent = started.toLocaleTimeString("zh-CN", {hour12: false}) + " · " + item.duration_s.toFixed(1)
        + " 秒 · " + item.frame_count + " 帧";
      if (matches(item, "issue")) {
        const flag = document.createElement("span");
        flag.className = "queue-issue";
        flag.textContent = item.quality === "passed" && item.sampling?.ready === false ? "取样异常" : "数据异常";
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
      if (pendingJump?.id === episode?.id && pendingJump && frames.length) {
        jump(pendingJump.frame);
        pendingJump = null;
      }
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
      Object.values(item.action_sources || {}).map(source => "<code>" + esc(source) + "</code>").join("、") + "</p>" +
      "<table><thead><tr><th>话题</th><th>消息数</th><th>频率</th><th>最大间隔</th></tr></thead><tbody>" +
      Object.entries(item.topics).map(([topic, stat]) => "<tr><td><code>" + esc(topic) + "</code></td><td>" +
        stat.count + "</td><td>" + (stat.hz == null ? "—" : stat.hz.toFixed(2) + " Hz") + "</td><td>" +
        (stat.count < 2 ? "—" : stat.max_gap_s.toFixed(3) + " 秒") + "</td></tr>").join("") + "</tbody></table>";
  }

  function summarize(item) {
    $("recording-title").textContent = clipName(item);
    $("recording-title").title = item.file;
    $("recording-source").textContent = [item.task, item.duration_s.toFixed(1) + " 秒", item.frame_count + " 帧"].join(" · ");
    const issue = item.quality !== "passed" || Boolean(item.quality_errors?.length);
    $("recording-quality").textContent = issue ? "录制异常" : "录制检查通过";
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
    resetCapture(item);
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
      $("recording-current").textContent = "";
      $("motion-cursor").hidden = true;
      drawMotion();
      status.hidden = true;
      loadCapture(item, request);
      if (pendingJump?.id === item.id) {
        jump(pendingJump.frame);
        pendingJump = null;
      } else showFrame(0);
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
        $("recording-current").textContent = "第 " + (index + 1) + " / " + frames.length + " 帧";
        $("motion-cursor").hidden = false;
        $("motion-cursor").style.left = (100 * index / Math.max(1, frames.length - 1)) + "%";
        $("recording-back-frame").disabled = index === 0;
        $("recording-ahead-frame").disabled = index === frames.length - 1;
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
  $("recording-back-frame").onclick = () => jump((requestedFrame ?? current) - 1);
  $("recording-ahead-frame").onclick = () => jump((requestedFrame ?? current) + 1);

  // 与滑块共享帧坐标。每列保留最大关节变化，长片段降采样时不抹掉短暂动作。
  function drawMotion() {
    const plot = $("motion-plot"), w = plot.clientWidth, h = plot.clientHeight;
    if (!frames.length || !w || !h) return;
    const dpr = window.devicePixelRatio || 1;
    plot.width = Math.round(w * dpr);
    plot.height = Math.round(h * dpr);
    const ctx = plot.getContext("2d");
    ctx.scale(dpr, dpr);
    const count = Math.min(frames.length, Math.max(1, Math.floor(w / 3)));
    const lanes = [new Float32Array(count), new Float32Array(count)];
    for (let i = 1; i < frames.length; ++i) {
      const slot = Math.round(i / (frames.length - 1) * (count - 1));
      frames[i].state.forEach((value, joint) => {
        const lane = lanes[joint % 13 >= 7 ? 1 : 0];
        lane[slot] = Math.max(lane[slot], Math.abs(value - frames[i-1].state[joint]));
      });
    }
    const style = getComputedStyle(plot);
    for (const [i, values] of lanes.entries()) {
      const peak = Math.max(...values) || 1;
      ctx.fillStyle = style.getPropertyValue(i ? "--motion-hand" : "--accent").trim();
      values.forEach((value, n) => {
        const height = value / peak * (h/2 - 5);
        ctx.globalAlpha = height ? .85 : .28;
        ctx.fillRect(n * w/count, (i+1) * h/2 - 2, Math.max(1, w/count - 1), -height-1);
      });
    }
  }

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
    ctx.font = "11px ui-monospace, monospace";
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
      ctx.lineWidth = 1.9;
      frames.forEach((frame, i) => {
        ctx[i ? "lineTo" : "moveTo"](x(frame.time_s), y(frame[field][joint]));
      });
      ctx.stroke();
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.arc(x(frames[current].time_s), y(frames[current][field][joint]), 3.4, 0, Math.PI * 2);
      ctx.fill();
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
  new ResizeObserver(drawMotion).observe($("motion-plot"));
  new MutationObserver(() => { drawMotion(); drawChart(); })
    .observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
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
      const saved = await api("/api/episodes/review", {id: item.id, outcome: selectedOutcome, annotations: annotations()});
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
          if (frames.length) loadCapture(saved, version);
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

  document.addEventListener("kuavo-open-episode", event => {
    pendingEpisodeId = event.detail.id;
    pendingJump = {id: pendingEpisodeId, frame: Number.isInteger(event.detail.frame) ? event.detail.frame : 0};
    refreshRecordings();
  });
  document.addEventListener("kuavo-review-episode", event => {
    pendingEpisodeId = event.detail;
    pendingJump = null;
    if (event.detail === null) {
      filter = "all";
      $("recording-search").value = "";
    }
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
