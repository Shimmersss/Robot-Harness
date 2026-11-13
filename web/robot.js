"use strict";

(() => {
  const stages = [...document.querySelectorAll(".pose-stage")];
  const canvases = stages.map(stage => stage.querySelector("canvas"));
  let current, target, expires, animation, lastFrame;

  // ROS X forward, Y left, Z up maps to canvas-model Z, X, Y.
  // Joint axes and offsets follow the public biped_s45 URDF. Shells are schematic.
  function rotate(vector, axis, angle) {
    const result = [...vector];
    const a = (axis + 1) % 3;
    const b = (axis + 2) % 3;
    const c = Math.cos(angle), s = Math.sin(angle);
    result[a] = c * vector[a] - s * vector[b];
    result[b] = s * vector[a] + c * vector[b];
    return result;
  }

  function draw(canvas, angles) {
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const scale = Math.min(width / 1.6, height / 2.05);
    function project(point) {
      const [x, y, z] = rotate(rotate(point, 1, -0.34), 0, -0.15);
      return {x: width / 2 + x * scale, y: height * 0.49 - y * scale, z};
    }

    const parts = [];
    function segment(start, end, radius, color) {
      const a = project(start), b = project(end);
      parts.push({a, b, radius, color, depth: (a.z + b.z) / 2});
    }

    function chain(origin, offset, steps) {
      const turns = [];
      let point = origin;
      let index = offset;
      for (const [axes, vector, radius, color] of steps) {
        for (const axis of axes) turns.push([axis, angles[index++]]);
        const delta = turns.reduceRight((v, [axis, angle]) => rotate(v, axis, angle), vector);
        const end = point.map((v, i) => v + delta[i]);
        if (radius) segment(point, end, radius, color);
        point = end;
      }
    }

    const metal = "#9caec2", dark = "#354b63", shell = "#d4e0e9", camera = "#8df1db";
    segment([0, 0.08, 0], [0, 0.41, 0], 0.275, shell);
    segment([-0.125, 0.03, 0], [0.125, 0.03, 0], 0.126, dark);
    segment([0, 0.49, 0], [0, 0.58, 0], 0.09, dark);
    chain([0, 0.601, -0.0185], 26, [
      [[1, 0], [0, 0.145, 0], 0.155, metal],
      [[], [0, 0, 0.074], 0.052, camera],
    ]);
    for (const [side, leg, arm] of [[1, 0, 12], [-1, 6, 19]]) {
      chain([side * 0.087, -0.066, -0.0025], leg, [
        [[2, 1], [0, -0.1287, 0], 0.122, dark],
        [[0], [0, -0.284, 0], 0.115, metal],
        [[0], [0, -0.346, 0], 0.099, shell],
        [[0, 2], [0, -0.055, 0.145], 0.095, dark],
      ]);
      segment([side * 0.105, 0.425, 0], [side * 0.293, 0.425, -0.0175], 0.127, dark);
      chain([side * 0.293, 0.4245, -0.0175], arm, [
        [[0, 2, 1], [0, -0.2837, 0.020], 0.095, shell],
        [[0], [0, -0.127, -0.020], 0.074, metal],
        [[1], [0, -0.1065, 0], 0.070, metal],
        [[2], [0, -0.021, 0], 0.061, dark],
        [[0], [0, -0.09, 0], 0.066, dark],
        [[], [0, 0.065, 0.04], 0.035, camera],
      ]);
    }
    ctx.lineCap = "round";
    for (const {a, b, radius, color} of parts.sort((p, q) => p.depth - q.depth)) {
      const size = radius * scale;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.strokeStyle = "#14243b";
      ctx.lineWidth = size + 3;
      ctx.stroke();
      ctx.strokeStyle = color;
      ctx.lineWidth = size;
      ctx.stroke();
    }
  }

  function showPose(active) {
    stages.forEach((stage, index) => {
      stage.toggleAttribute("data-active", active);
      canvases[index].hidden = !active;
      stage.querySelector(".pose-status").textContent = active ? "实时关节姿态示意" : "等待实时关节数据";
    });
  }

  function animate(now) {
    if (!target || now >= expires || document.hidden) {
      showPose(false);
      current = target = animation = lastFrame = undefined;
      return;
    }
    const fraction = matchMedia("(prefers-reduced-motion: reduce)").matches ? 1
      : 1 - Math.exp(-Math.max(0, now - (lastFrame ?? now)) / 80);
    current = current ? current.map((value, i) => value + (target[i] - value) * fraction) : [...target];
    canvases.forEach(canvas => draw(canvas, current));
    lastFrame = now;
    animation = requestAnimationFrame(animate);
  }

  document.addEventListener("kuavo-joints", ({detail}) => {
    if (detail?.age < 2 && Array.isArray(detail.value) && detail.value.length === 28 && detail.value.every(Number.isFinite)) {
      target = detail.value;
      expires = performance.now() + (2 - Math.max(0, detail.age)) * 1000;
      if (!animation) {
        showPose(true);
        animation = requestAnimationFrame(animate);
      }
    } else {
      target = undefined;
    }
  });

  const form = $("robot-connection");
  const list = $("robot-bag");
  const listButton = $("robot-bag-list");
  const downloadButton = $("robot-bag-download");
  const latestButton = $("robot-bag-latest");
  const command = $("robot-command");
  const commandDetails = $("robot-command-details");
  const statusOutput = $("robot-status-output");
  const copy = $("robot-copy");
  let defaultProfile, activeProfile, revision, busy = false;
  let commandRequest = 0;

  function resetCommand() {
    commandDetails.open = false;
    commandDetails.hidden = statusOutput.hidden = copy.hidden = true;
    message("robot-command-status", "");
  }

  function message(id, text, error = false) {
    const item = $(id);
    item.textContent = text;
    item.hidden = !text;
    item.classList.toggle("err", error);
  }

  function refreshBagButtons() {
    latestButton.disabled = listButton.disabled = busy || !activeProfile;
    list.disabled = busy || !list.options.length;
    downloadButton.disabled = busy || !list.value;
  }

  function showConnection(profile, version, reset = false) {
    revision = version;
    activeProfile = profile?.target ? profile : defaultProfile;
    $("robot-target").value = activeProfile?.target || "";
    $("robot-port").value = activeProfile?.port || 22;
    $("robot-interface").value = activeProfile?.interface || "";
    const address = activeProfile ? activeProfile.target + ":" + activeProfile.port : "";
    $("robot-bag-source").textContent = address ? "当前下位机 " + address : "请先在「实时机器人」选择下位机 SSH。";
    message("robot-connection-status", address
      ? "当前配置 " + address + "。使用本机 SSH 密钥及已登记的主机密钥。"
      : "请填写下位机连接。使用本机 SSH 密钥及已登记的主机密钥。");
    list.replaceChildren();
    refreshBagButtons();
    $("robot-actions").querySelectorAll("button").forEach(button => { button.disabled = !activeProfile; });
    resetCommand();
    if (reset) {
      message("robot-bag-status", "");
      document.dispatchEvent(new Event("kuavo-connection-changed"));
    }
  }

  async function selectConnection(body) {
    const controls = [...form.querySelectorAll("input, button")];
    controls.forEach(control => { control.disabled = true; });
    try {
      const result = await api("/api/robot/connection", body);
      showConnection(result.selected, result.revision, true);
    } catch (error) {
      message("robot-connection-status", error.message, true);
    } finally {
      controls.forEach(control => { control.disabled = false; });
    }
  }

  form.onsubmit = event => {
    event.preventDefault();
    selectConnection({
      target: $("robot-target").value.trim(),
      port: Number($("robot-port").value),
      interface: $("robot-interface").value.trim(),
    });
  };
  $("robot-default").onclick = () => selectConnection({default: true});

  $("robot-actions").onclick = async event => {
    const action = event.target.closest("[data-robot-action]")?.dataset.robotAction;
    if (!action) return;
    const version = revision;
    const request = ++commandRequest;
    resetCommand();
    try {
      if (action === "status") {
        message("robot-command-status", "正在检查控制器、站立和 Quest 状态…");
        const result = await api("/api/robot/status", {revision: version});
        if (version !== revision || request !== commandRequest) return;
        message("robot-command-status", "");
        statusOutput.textContent = result.status || "未返回现场状态";
        statusOutput.hidden = false;
        return;
      }
      const result = await api("/api/robot/command", {action, revision: version, quest_ip: $("robot-quest").value.trim()});
      if (version !== revision || request !== commandRequest) return;
      command.textContent = result.command;
      commandDetails.hidden = copy.hidden = false;
    } catch (error) {
      if (version === revision && request === commandRequest) message("robot-command-status", error.message, true);
    }
  };
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(command.textContent);
      message("robot-command-status", "已复制，可在本机终端粘贴。");
    } catch {
      commandDetails.open = true;
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(command);
      selection.removeAllRanges();
      selection.addRange(range);
      message("robot-command-status", "命令已选中，请手动复制。");
    }
  };

  list.onchange = refreshBagButtons;
  listButton.onclick = async () => {
    const version = revision;
    busy = true;
    list.replaceChildren();
    refreshBagButtons();
    message("robot-bag-status", "正在读取下位机录制…");
    try {
      const {bags} = await api("/api/robot/bags", {revision: version});
      if (version !== revision) return;
      list.replaceChildren(...bags.map(bag => new Option(
        bag.file + " · " + (bag.bytes / 1024 ** 2).toFixed(1) + " MB", bag.file,
      )));
      message("robot-bag-status", bags.length ? "已找到 " + bags.length + " 段已保存录制。" : "未找到已保存的 .bag。");
    } catch (error) {
      if (version === revision) message("robot-bag-status", error.message, true);
    } finally {
      busy = false;
      refreshBagButtons();
    }
  };

  async function download(file) {
    const version = revision;
    busy = true;
    refreshBagButtons();
    message("robot-bag-status", file ? "正在下载 " + file + "…" : "正在下载最新已保存的 Bag…");
    try {
      const result = await api("/api/robot/download", {file, revision: version});
      message("robot-bag-status", "已保存到 " + result.path);
      document.dispatchEvent(new CustomEvent("kuavo-bag-downloaded", {detail: result.file}));
    } catch (error) {
      message("robot-bag-status", error.message, true);
    } finally {
      busy = false;
      refreshBagButtons();
    }
  }
  downloadButton.onclick = () => download(list.value);
  latestButton.onclick = () => download(null);

  api("/api/robot/connection").then(result => {
    defaultProfile = result.default;
    if (revision === undefined) showConnection(result.selected, result.revision);
  }).catch(error => message("robot-connection-status", error.message, true));
})();
