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

  function error(message = "") {
    $("recording-error").textContent = message;
    $("recording-error").hidden = !message;
  }

  function episodeQuery(item, params = {}) {
    return new URLSearchParams({id: item.id, ...params});
  }

  function renderList() {
    $("recording-empty").hidden = Boolean(recordings.length);
    $("recording-list").replaceChildren(...recordings.map(item => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      const detail = document.createElement("small");
      const recorded = new Date(Number(item.start_ns) / 1e6).toLocaleString("zh-CN", {hour12:false});
      button.type = "button";
      button.className = "ghost";
      button.textContent = item.task;
      detail.textContent = [
        recorded, item.duration_s.toFixed(1) + " 秒",
        item.quality === "passed" ? "数据检查通过" : "数据检查异常", outcomes[item.outcome],
      ].join(" · ");
      button.append(detail);
      button.setAttribute("aria-pressed", item.id === episode?.id);
      button.onclick = () => openEpisode(item);
      row.append(button);
      return row;
    }));
  }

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
      if (episode && !recordings.some(item => item.id === episode.id)) {
        stopPlayback();
        selection += 1;
        episode = null;
        $("recording-player").hidden = true;
      }
      renderList();
      if (!episode && recordings.length && !$("recordings").hidden) openEpisode(recordings[0]);
    } catch (e) {
      if (request === listRequest) error("读取录制失败：" + e.message);
    }
  }

  function renderTopics(item) {
    const quality = item.quality === "passed" ? "数据检查通过" : "数据检查异常";
    $("recording-summary").textContent = [
      item.duration_s.toFixed(1) + " 秒", item.frame_count + " 对齐帧", quality,
    ].join(" · ");
    $("recording-topics").innerHTML =
      (item.quality_errors.length ? "<ul>" + item.quality_errors.map(issue => "<li>" + esc(issue) + "</li>").join("") + "</ul>" : "") +
      "<p>对齐时跳过 " + item.dropped_frames + " 帧。手臂与手部动作来源：" +
      Object.values(item.action_sources).map(source => "<code>" + esc(source) + "</code>").join("、") + "</p>" +
      "<table><thead><tr><th>话题</th><th>消息数</th><th>频率</th><th>最大间隔</th></tr></thead><tbody>" +
      Object.entries(item.topics).map(([topic, stat]) => "<tr><td><code>" + esc(topic) + "</code></td><td>" +
        stat.count + "</td><td>" + (stat.hz == null ? "—" : stat.hz.toFixed(2) + " Hz") + "</td><td>" +
        (stat.count < 2 ? "—" : stat.max_gap_s.toFixed(3) + " 秒") + "</td></tr>").join("") + "</tbody></table>";
  }

  async function openEpisode(item) {
    if (episode?.id === item.id && frames.length) return;
    stopPlayback();
    const request = ++selection;
    episode = item;
    frames = [];
    requestedFrame = null;
    current = 0;
    error();
    renderList();
    $("recording-player").hidden = false;
    $("recording-media").hidden = true;
    $("recording-title").textContent = item.task;
    $("recording-source").textContent = item.file;
    $("export-recording").hidden = item.quality !== "passed" || !item.frame_count;
    $("recording-outcome").value = item.outcome;
    $("review-status").textContent = "";
    renderTopics(item);
    const status = $("frame-status");
    status.hidden = false;
    status.textContent = item.frame_count ? "正在读取回放…" : "这段录制没有可对齐的帧。";
    if (!item.frame_count) return;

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
        imageBox.className = "camera-image";
        caption.textContent = cameraNames[camera] || camera;
        figure.append(imageBox, caption);
        return {camera, figure, imageBox};
      });
      $("recording-cameras").replaceChildren(...cameraSlots.map(slot => slot.figure));
      position.max = frames.length - 1;
      position.value = 0;
      $("recording-media").hidden = false;
      status.hidden = true;
      showFrame(0);
      drawChart();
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
        status.hidden = true;
        position.value = index;
        $("recording-time").textContent = frames[index].time_s.toFixed(2) + " / " + frames.at(-1).time_s.toFixed(2) + " 秒";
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
    $("play-recording").textContent = "播放";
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
    const elapsed = playback.time + (now - playback.start) / 1000;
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
    playback = {start: performance.now(), time: frames[start].time_s, request: requestAnimationFrame(tick)};
    $("play-recording").textContent = "暂停";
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
    const upload = $("bag-upload").files[0];
    const task = $("bag-task").value.trim();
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
      const imported = await api("/api/episodes/import", {file, task});
      $("bag-upload").value = "";
      status.textContent = "导入完成。";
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
    button.disabled = true;
    status.textContent = "正在保存…";
    try {
      const saved = await api("/api/episodes/review", {id: item.id, outcome: $("recording-outcome").value});
      recordings = recordings.map(entry => entry.id === saved.id ? saved : entry);
      if (episode.id === saved.id) {
        episode = saved;
        status.textContent = "已保存。";
      }
      renderList();
    } catch (e) {
      if (episode.id === item.id) status.textContent = "保存失败：" + e.message;
    } finally {
      button.disabled = false;
    }
  };

  document.addEventListener("kuavo-tab", event => {
    if (event.detail === "recordings") refreshRecordings();
    else stopPlayback();
  });
  if (!$("recordings").hidden) refreshRecordings();
})();
