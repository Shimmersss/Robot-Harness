"use strict";

(() => {
  const stateLabels = {connected: "已连到下位机", connecting: "正在连接…", offline: "下位机未连接", unconfigured: "未配置下位机连接"};
  const cameras = [...$("live-cameras").querySelectorAll("figure")];
  const images = new Map();
  const enabled = new Set();
  let running = false;
  let generation = 0;
  let settingsTouched = false;

  function settings(open) {
    $("live-settings").hidden = !open;
    $("live-toggle-settings").setAttribute("aria-expanded", String(open));
  }
  $("live-toggle-settings").onclick = () => {
    settingsTouched = true;
    settings($("live-settings").hidden);
  };
  function focusConnection() {
    settingsTouched = true;
    settings(true);
    $("robot-target").focus();
  }
  document.querySelectorAll("[data-show-connection]").forEach(button =>
    button.addEventListener("click", focusConnection));
  document.addEventListener("kuavo-show-connection", focusConnection);

  // 只切换显示名。这里的 key 始终是 live_ros 原始话题，不能再次用于录制回放。
  const wristLabels = $("live-wrist-labels");
  function labelWrists() {
    const mapped = wristLabels.value === "swapped_wrists";
    for (const [key, side, topic] of [["wrist_cam_r", "左腕", "ROS 右路"], ["wrist_cam_l", "右腕", "ROS 左路"]]) {
      const figure = cameras.find(el => el.dataset.camera === key);
      const button = document.querySelector('[data-camera-target="' + key + '"]');
      const label = mapped ? side + "相机" : topic;
      button.lastChild.textContent = " " + (mapped ? side : topic);
      button.title = mapped ? side + " · " + topic : topic;
      figure.querySelector("figcaption span").textContent = label;
      figure.querySelector("figcaption em").hidden = !mapped;
      figure.querySelector(".camera-toggle").setAttribute("aria-label", button.title + "预览");
      figure.querySelector(".camera-enlarge").setAttribute("aria-label", "放大" + label);
      const img = figure.querySelector("img");
      if (img) img.alt = label;
    }
    $("aspire-wrist-labels").textContent = mapped
      ? "本机左腕对应 ROS 右路，右腕对应 ROS 左路。设备或布线变更后请重新核对。"
      : "当前仅显示 ROS 话题。请在设备现场核对物理侧。此设置不改变采集和动作。";
    try { sessionStorage.setItem("workbench.wristLabels", wristLabels.value); } catch {}
    document.dispatchEvent(new Event("kuavo-wrist-labels"));
  }
  try {
    if (sessionStorage.getItem("workbench.wristLabels") === "raw") wristLabels.value = "raw";
  } catch {}
  labelWrists();
  wristLabels.onchange = labelWrists;
  document.addEventListener("kuavo-device-switched", () => {
    wristLabels.value = "raw";
    labelWrists();
  });

  // 颜色只辅助阅读文字，不参与控制器、VR 或录制按钮的启用条件。
  function signal(id, text, tone = "idle") {
    const field = $(id);
    if (field.textContent !== text) field.textContent = text;
    field.dataset.tone = tone;
  }

  function diagnostics(payload) {
    const ssh = payload.ssh || payload.state;
    const ros = ssh === "connected" && payload.ros?.age <= 5;
    const connectionTone = ssh === "connected" ? "ok" : ssh === "offline" ? "bad" : "idle";
    signal("live-status", stateLabels[payload.state] || "连接状态未知", connectionTone);
    if (ssh === "unconfigured" && !settingsTouched) settings(true);
    signal("diag-ssh", {
      connected: "已连通", connecting: "正在连接…", offline: "连接失败", unconfigured: "未配置",
    }[ssh] || "状态未知", connectionTone);
    signal("diag-ros", ssh !== "connected" ? "等待 SSH" : ros ? "在线" : "未收到心跳",
      ros ? "ok" : ssh === "connected" ? "warn" : "idle");
    const joints = payload.data.joints;
    const stream = (key, item, timeout) => {
      if (!ros) return ["等待 ROS"];
      if (payload.ros.topics?.[key] === false) return ["未发现话题", "warn"];
      if (!item) return ["等待数据"];
      return item.age < timeout ? [item.age.toFixed(2) + " 秒前", "ok"] : ["数据超时", "warn"];
    };
    const invalid = joints?.age < 2 &&
      (joints.value?.length !== 28 || !Array.from(joints.value).every(Number.isFinite));
    signal("diag-joints", ...(invalid ? ["需 28 个有效角度", "bad"] : stream("joints", joints, 2)));
    for (const figure of cameras) {
      const key = figure.dataset.camera;
      signal("diag-" + key, ...(enabled.has(key) ? stream(key, payload.cameras[key], 3) : ["预览关闭"]));
    }
  }

  function displayCamera(figure, item) {
    const key = figure.dataset.camera;
    const box = figure.querySelector(".live-camera");
    const time = figure.querySelector(".camera-timing");
    const enlarge = figure.querySelector(".camera-enlarge");
    if (!enabled.has(key) || !item || item.age > 3) {
      enlarge.hidden = true;
      box.querySelector("img")?.remove();
      images.delete(key);
      time.textContent = "";
      if (enabled.has(key)) box.querySelector("span").textContent = item ? "画面已超时" : "等待画面";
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
      enlarge.hidden = false;
      time.textContent = "接收于 " + item.age.toFixed(1) + " 秒前";
    };
    img.onerror = () => {
      if (images.get(key)?.img !== img) return;
      images.delete(key);
      enlarge.hidden = true;
      box.querySelector("img")?.remove();
      time.textContent = "";
      box.querySelector("span").textContent = "未能读取画面";
    };
    img.src = "/api/live/image?" + new URLSearchParams({camera: key, serial: item.serial});
  }

  // 放大镜复用已经显示的帧。超时或关闭时同步清空，不另开图像连接。
  const viewer = $("live-enlarged");
  const enlarged = $("live-enlarged-frame");
  const drawLarge = figure => {
    $("live-enlarged-title").textContent = figure.querySelector("figcaption span").textContent;
    const image = figure.querySelector(".live-camera img");
    const timing = figure.querySelector(".camera-timing").textContent;
    $("live-enlarged-time").textContent = timing;
    if (!image) {
      enlarged.replaceChildren(figure.querySelector(".live-camera span").textContent);
      return;
    }
    const c = enlarged.querySelector("canvas") || document.createElement("canvas");
    if (c.width !== image.naturalWidth) c.width = image.naturalWidth;
    if (c.height !== image.naturalHeight) c.height = image.naturalHeight;
    c.getContext("2d").drawImage(image, 0, 0);
    if (!c.isConnected) enlarged.replaceChildren(c);
  };
  const watchFrame = new MutationObserver(() => {
    if (viewer.open) drawLarge(cameras.find(f => f.dataset.camera === viewer.dataset.camera));
  });
  for (const figure of cameras) {
    figure.querySelector(".camera-enlarge").onclick = () => {
      viewer.dataset.camera = figure.dataset.camera;
      watchFrame.observe(figure, {childList:true, subtree:true});
      drawLarge(figure);
      viewer.showModal();
    };
  }
  viewer.onclose = () => { watchFrame.disconnect(); enlarged.replaceChildren(); };
  $("live-enlarged-close").onclick = () => viewer.close();
  document.addEventListener("kuavo-tab", () => { if ($("live").hidden && viewer.open) viewer.close(); });

  function update(payload) {
    diagnostics(payload);
    $("live-error").textContent = payload.error || "";
    $("live-error").hidden = !payload.error;
    if (!$("live").hidden || payload.state !== "connected") {
      cameras.forEach(figure => displayCamera(figure, payload.cameras[figure.dataset.camera]));
    }
    const value = key => payload.data[key]?.age <= 4 ? payload.data[key].value : null;
    document.dispatchEvent(new CustomEvent("kuavo-joints", {detail: payload.data.joints}));
    const quest = value("quest_frames");
    const headless = value("headless");
    if (headless && !headless[0]) signal("live-quest", "手柄已连通，等待 X+A 校准", "idle");
    else signal("live-quest", quest ? "收到骨骼帧" : "未收到近期骨骼帧", quest ? "ok" : "idle");
    const format = data => Array.isArray(data) && data.length
      ? data.map(v => Number.isFinite(v) ? Number(v.toFixed(3)) : "—").join(" · ") : "等待数据";
    const ready = value("hardware_ready");
    signal("live-ready", ready == null ? "等待数据" : Number(ready) === 1 ? "就绪" : "未就绪");
    const triggers = value("triggers");
    const percent = v => Number.isFinite(v) ? Math.round(v * 100) + "%" : "—";
    $("live-triggers").textContent = triggers?.length === 2
      ? "左 " + percent(triggers[0]) + " · 右 " + percent(triggers[1]) : "等待手柄数据";
    const mode = value("arm_mode");
    signal("live-mode", Number.isFinite(mode) ? String(mode) : format(mode));
    const motor = value("motor_errors");
    const faults = Array.isArray(motor) ? motor.flatMap((code, index) =>
      Number.isFinite(code) && code ? [(index + 1) + "号 " + code] : []) : [];
    if (faults.length) signal("live-faults", faults.join("、"), "bad");
    else if (!Array.isArray(motor) || !motor.length) signal("live-faults", "等待数据");
    else if (!motor.every(Number.isFinite)) signal("live-faults", "反馈不完整", "warn");
    else signal("live-faults", motor.length + " 项无故障码", "ok");
    for (const [key, id] of Object.entries({
      joints: "live-joints", hands: "live-hands", arm_command: "live-arm-command", hand_command: "live-hand-command",
    })) {
      const values = value(key);
      const output = $(id);
      if (!Array.isArray(values) || !values.length) {
        output.textContent = "等待数据";
        continue;
      }
      // 按原始通道号展示，不假设左右手在 ROS 里的顺序就是物理侧。
      if (output.children.length !== values.length) {
        output.replaceChildren(...values.map((_, i) => {
          const cell = document.createElement("span");
          cell.dataset.channel = String(i + 1).padStart(2, "0");
          return cell;
        }));
      }
      const scale = Math.max(...values.map(n => Number.isFinite(n) ? Math.abs(n) : 0));
      values.forEach((number, i) => {
        const cell = output.children[i];
        const text = Number.isFinite(number) ? number.toFixed(3) : "—";
        const bar = scale && Number.isFinite(number) ? 50 * number / scale : 0;
        cell.style.setProperty("--channel-offset", (50 + Math.min(0, bar)) + "%");
        cell.style.setProperty("--channel-width", Math.abs(bar) + "%");
        if (cell.textContent !== text) cell.textContent = text;
      });
    }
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
      const button = figure.querySelector(".camera-toggle");
      button.setAttribute("aria-pressed", String(open));
      button.textContent = open ? "关闭" : "打开";
      figure.dataset.preview = open ? "on" : "off";
      figure.querySelector(".live-camera span").textContent = open ? "等待画面" : "预览已关闭";
      if (!open) displayCamera(figure);
      signal("diag-" + key, open ? "等待数据" : "预览关闭");
    }
    $("camera-all-on").disabled = enabled.size === cameras.length;
    $("camera-all-off").disabled = enabled.size === 0;
    $("live-camera-count").textContent = enabled.size + " / " + cameras.length;
    generation += 1;
  }
  setPreviews(cameras, false);
  cameras.forEach(figure => {
    figure.querySelector(".camera-toggle").onclick = () => setPreviews([figure], !enabled.has(figure.dataset.camera));
  });
  $("camera-all-on").onclick = () => setPreviews(cameras, true);
  $("camera-all-off").onclick = () => setPreviews(cameras, false);
  document.addEventListener("kuavo-camera-open", event => {
    setPreviews(cameras.filter(figure => figure.dataset.camera === event.detail), true);
  });
  document.addEventListener("kuavo-connection-changed", () => {
    if (viewer.open) viewer.close();
    generation += 1;
    images.clear();
    cameras.forEach(figure => figure.querySelector("img")?.remove());
    update({state: "connecting", cameras: {}, data: {}});
  });
  document.addEventListener("kuavo-tab", show);
  document.addEventListener("visibilitychange", show);
  show();
})();
