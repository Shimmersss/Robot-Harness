"use strict";

(() => {
  const stateLabels = {connected: "已连到下位机", connecting: "正在连接…", offline: "下位机未连接", unconfigured: "未配置下位机连接"};
  const cameras = [...$("live-cameras").querySelectorAll("figure")];
  const images = new Map();
  let running = false;

  function displayCamera(figure, item) {
    const key = figure.dataset.camera;
    const box = figure.querySelector(".live-camera");
    if (!item || item.age > 3) {
      box.querySelector("img")?.remove();
      images.delete(key);
      return;
    }
    if (images.get(key) === item.serial) return;
    images.set(key, item.serial);
    const img = new Image();
    img.alt = figure.querySelector("figcaption").textContent;
    img.onload = () => {
      if (images.get(key) !== item.serial) return;
      box.querySelector("img")?.remove();
      box.append(img);
    };
    img.onerror = () => {
      if (images.get(key) === item.serial) images.delete(key);
    };
    img.src = "/api/live/image?" + new URLSearchParams({camera: key, serial: item.serial});
  }

  function update(payload) {
    $("live-status").textContent = stateLabels[payload.state] || "连接状态未知";
    $("live-error").textContent = payload.error || "";
    $("live-error").hidden = !payload.error;
    cameras.forEach(figure => displayCamera(figure, payload.cameras[figure.dataset.camera]));
    const value = key => payload.data[key]?.age <= 4 ? payload.data[key].value : null;
    const format = data => Array.isArray(data) ? data.map(v => v == null ? "—" : Number(v.toFixed(3))).join(" · ") : "等待数据";
    const ready = value("hardware_ready");
    $("live-ready").textContent = ready == null ? "等待数据" : Number(ready) === 1 ? "就绪" : "未就绪";
    $("live-mode").textContent = format(value("arm_mode"));
    const motor = value("motor_errors");
    const faults = Array.isArray(motor) ? motor.flatMap((code, index) => code ? [(index + 1) + "号 " + code] : []) : null;
    $("live-faults").textContent = !faults ? "等待数据" : faults.length ? faults.join("、") : "已收到 " + motor.length + " 项，无故障码";
    for (const [key, id] of Object.entries({
      joints: "live-joints", hands: "live-hands", arm_command: "live-arm-command", hand_command: "live-hand-command",
    })) $("" + id).textContent = format(value(key));
  }

  async function poll() {
    if ($("live").hidden || document.hidden) {
      running = false;
      return;
    }
    running = true;
    try {
      update(await api("/api/live"));
    } catch (e) {
      update({state: "offline", error: e.message, cameras: {}, data: {}});
    }
    setTimeout(poll, 350);
  }

  const show = () => { if (!running && !$("live").hidden && !document.hidden) poll(); };
  document.addEventListener("kuavo-tab", show);
  document.addEventListener("visibilitychange", show);
  show();
})();
