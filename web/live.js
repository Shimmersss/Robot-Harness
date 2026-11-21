"use strict";

(() => {
  const stateLabels = {connected: "已连到下位机", connecting: "正在连接…", offline: "下位机未连接", unconfigured: "未配置下位机连接"};
  const cameras = [...$("live-cameras").querySelectorAll("figure")];
  const images = new Map();
  const enabled = new Set();
  let running = false;
  let generation = 0;

  function diagnostics(payload) {
    const ssh = payload.ssh || payload.state;
    const ros = payload.ros?.age <= 5;
    $("diag-ssh").textContent = {
      connected: "已连通", connecting: "正在连接…", offline: "连接失败", unconfigured: "未配置",
    }[ssh] || "状态未知";
    $("diag-ros").textContent = ssh !== "connected" ? "等待 SSH" : ros ? "ROS 主节点在线" : "未收到 ROS 心跳";
    const joints = payload.data.joints;
    const stream = (key, item, timeout) => {
      if (!ros) return "等待 ROS";
      if (payload.ros.topics[key] === false) return "未发现话题";
      if (!item) return "等待数据";
      return item.age < timeout ? "收到数据 · " + item.age.toFixed(2) + " 秒前" : "数据超时";
    };
    $("diag-joints").textContent = joints?.age < 2 &&
      (joints.value?.length !== 28 || !Array.from(joints.value).every(Number.isFinite))
      ? "关节反馈无效，需 28 个有效角度" : stream("joints", joints, 2);
    for (const figure of cameras) {
      const key = figure.dataset.camera;
      $("diag-" + key).textContent = enabled.has(key) ? stream(key, payload.cameras[key], 3) : "预览关闭";
    }
  }

  function displayCamera(figure, item) {
    const key = figure.dataset.camera;
    const box = figure.querySelector(".live-camera");
    const time = figure.querySelector(".camera-timing");
    if (!enabled.has(key) || !item || item.age > 3) {
      box.querySelector("img")?.remove();
      images.delete(key);
      time.textContent = "";
      return;
    }
    if (images.get(key)?.serial === item.serial) {
      if (images.get(key).img.isConnected) time.textContent = "接收于 " + item.age.toFixed(1) + " 秒前";
      return;
    }
    if (box.querySelector("img")) time.textContent = "正在更新画面";
    const img = new Image();
    images.set(key, {serial: item.serial, img});
    img.alt = figure.querySelector("figcaption span").textContent;
    img.onload = () => {
      if (images.get(key)?.img !== img) return;
      box.querySelector("img")?.remove();
      box.append(img);
      time.textContent = "接收于 " + item.age.toFixed(1) + " 秒前";
    };
    img.onerror = () => {
      if (images.get(key)?.img === img) images.delete(key);
    };
    img.src = "/api/live/image?" + new URLSearchParams({camera: key, serial: item.serial});
  }

  function update(payload) {
    diagnostics(payload);
    $("live-status").textContent = stateLabels[payload.state] || "连接状态未知";
    $("live-error").textContent = payload.error || "";
    $("live-error").hidden = !payload.error;
    if (!$("live").hidden || payload.state !== "connected") {
      cameras.forEach(figure => displayCamera(figure, payload.cameras[figure.dataset.camera]));
    }
    const value = key => payload.data[key]?.age <= 4 ? payload.data[key].value : null;
    document.dispatchEvent(new CustomEvent("kuavo-joints", {detail: payload.data.joints}));
    $("live-quest").textContent = value("quest_frames") ? "收到骨骼帧" : "未收到近期骨骼帧";
    const format = data => Array.isArray(data) ? data.map(v => v == null ? "—" : Number(v.toFixed(3))).join(" · ") : "等待数据";
    const ready = value("hardware_ready");
    $("live-ready").textContent = ready == null ? "等待数据" : Number(ready) === 1 ? "就绪" : "未就绪";
    const triggers = value("triggers");
    const percent = v => Number.isFinite(v) ? Math.round(v * 100) + "%" : "—";
    $("live-triggers").textContent = triggers?.length === 2
      ? "左 " + percent(triggers[0]) + " · 右 " + percent(triggers[1]) : "等待手柄数据";
    $("live-mode").textContent = format(value("arm_mode"));
    const motor = value("motor_errors");
    const faults = Array.isArray(motor) ? motor.flatMap((code, index) => code ? [(index + 1) + "号 " + code] : []) : null;
    $("live-faults").textContent = !faults ? "等待数据" : faults.length ? faults.join("、") : "已收到 " + motor.length + " 项，无故障码";
    for (const [key, id] of Object.entries({
      joints: "live-joints", hands: "live-hands", arm_command: "live-arm-command", hand_command: "live-hand-command",
    })) $("" + id).textContent = format(value(key));
  }

  async function poll() {
    if (($("live").hidden && $("overview").hidden) || document.hidden) {
      running = false;
      return;
    }
    running = true;
    const request = generation;
    try {
      const requested = $("live").hidden ? [] : [...enabled];
      const result = await api("/api/live?" + new URLSearchParams({cameras: requested.join(",")}));
      if (request === generation) update(result);
      if (result.revision !== undefined) {
        document.dispatchEvent(new CustomEvent("kuavo-connection-revision", {detail: result.revision}));
      }
    } catch (e) {
      if (request === generation) update({state: "offline", error: e.message, cameras: {}, data: {}});
    }
    setTimeout(poll, 350);
  }

  const show = () => { if (!running && (!$("live").hidden || !$("overview").hidden) && !document.hidden) poll(); };
  function setPreviews(figures, open) {
    for (const figure of figures) {
      const key = figure.dataset.camera;
      if (open) enabled.add(key);
      else enabled.delete(key);
      const button = figure.querySelector("button");
      button.setAttribute("aria-pressed", String(open));
      button.textContent = open ? "关闭" : "打开";
      figure.querySelector(".live-camera span").textContent = open ? "等待画面" : "预览已关闭";
      if (!open) displayCamera(figure);
      $("diag-" + key).textContent = open ? "等待数据" : "预览关闭";
    }
    $("camera-all-on").disabled = enabled.size === cameras.length;
    $("camera-all-off").disabled = enabled.size === 0;
    generation += 1;
  }
  setPreviews(cameras, false);
  cameras.forEach(figure => {
    figure.querySelector("button").onclick = () => setPreviews([figure], !enabled.has(figure.dataset.camera));
  });
  $("camera-all-on").onclick = () => setPreviews(cameras, true);
  $("camera-all-off").onclick = () => setPreviews(cameras, false);
  document.addEventListener("kuavo-camera-open", event => {
    setPreviews(cameras.filter(figure => figure.dataset.camera === event.detail), true);
  });
  document.addEventListener("kuavo-connection-changed", () => {
    generation += 1;
    images.clear();
    cameras.forEach(figure => figure.querySelector("img")?.remove());
    update({state: "connecting", cameras: {}, data: {}});
  });
  document.addEventListener("kuavo-tab", show);
  document.addEventListener("visibilitychange", show);
  show();
})();
