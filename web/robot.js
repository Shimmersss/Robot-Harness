"use strict";

(() => {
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
  let executing = false;
  let stoppable = false;
  let pendingAction;
  let pollingExecution = false;
  const actionNames = {
    "record-start": "开始录制动作", "record-stop": "结束录制并保存",
    "start-controller": "启动控制器", stand: "站立", "start-vr": "进入 VR", "stop-vr": "关闭 VR",
  };
  const dialog = $("robot-confirm-dialog");

  function executionButtons() {
    $("robot-actions").querySelectorAll("button").forEach(button => {
      button.disabled = !activeProfile || (executing && !(stoppable && button.dataset.robotAction === "stop-vr"));
    });
    form.querySelectorAll("input, button").forEach(control => { control.disabled = executing; });
  }

  function showExecution(job) {
    executing = job?.state === "running";
    stoppable = ["start-vr", "record-start", "record-stop"].includes(job?.action);
    executionButtons();
    if (!job) return;
    $("robot-execution-status").dataset.state = job.state;
    const suffix = {
      running: "执行中…", succeeded: "已完成", failed: "执行失败，请查看日志并检查现场状态",
      unknown: "执行结果待确认，请检查现场状态和下位机日志",
    }[job.state];
    message("robot-execution-status", actionNames[job.action] + " · " + suffix
      + (job.target ? " · " + job.target : ""), ["failed", "unknown"].includes(job.state));
    const log = $("robot-execution-log");
    log.hidden = !job.output;
    if (log.textContent !== job.output) {
      log.textContent = job.output;
      log.scrollTop = log.scrollHeight;
    }
  }

  async function followExecution() {
    if (pollingExecution) return;
    pollingExecution = true;
    try {
      const result = await api("/api/robot/execution");
      showExecution(result.job);
    } catch (error) {
      message("robot-execution-status", "读取执行状态失败：" + error.message, true);
    } finally {
      pollingExecution = false;
      if (executing) setTimeout(followExecution, 600);
    }
  }

  $("robot-confirm-cancel").onclick = () => dialog.close();
  $("robot-confirm-form").onsubmit = async event => {
    event.preventDefault();
    await submitAction();
  };

  async function submitAction() {
    if (!pendingAction || (executing && !(stoppable && pendingAction.action === "stop-vr"))) return;
    const body = {...pendingAction, confirmed: true, request_id: crypto.randomUUID()};
    if (dialog.open) dialog.close();
    executing = true;
    executionButtons();
    message("robot-execution-status", "正在提交现场操作…");
    $("robot-execution-log").hidden = true;
    try {
      const {job} = await api("/api/robot/execute", body);
      showExecution(job);
      followExecution();
    } catch (error) {
      executing = false;
      executionButtons();
      message("robot-execution-status", "提交结果待确认：" + error.message + "。请检查执行状态和现场反馈。", true);
      followExecution();
    }
  }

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
    const previous = activeProfile;
    revision = version;
    activeProfile = profile?.target ? profile : defaultProfile;
    if (reset && (previous?.target !== activeProfile?.target || previous?.port !== activeProfile?.port)) {
      document.dispatchEvent(new Event("kuavo-device-switched"));
    }
    $("robot-target").value = activeProfile?.target || "";
    $("robot-port").value = activeProfile?.port || 22;
    $("robot-interface").value = activeProfile?.interface || "";
    const pwInput = $("robot-password");
    const clearPwBtn = $("robot-clear-password");
    if (pwInput) {
      pwInput.value = "";
      pwInput.placeholder = activeProfile?.has_password ? "已永久保存密码（留空保持，输入覆盖）" : "留空走免密密钥";
    }
    if (clearPwBtn) clearPwBtn.hidden = !activeProfile?.has_password;
    const address = activeProfile ? activeProfile.target + ":" + activeProfile.port : "";
    $("live-profile").textContent = address ? "下位机 " + address : "请先在连接设置中选择下位机";
    $("robot-bag-source").textContent = address ? "当前下位机 " + address : "请先在「设备现场」选择下位机 SSH。";
    const authHint = activeProfile?.has_password
      ? "认证：密钥优先 + 已永久保存 SSH 密码（本机 0600 忽略文件，重启自动生效）。"
      : "认证：本机 SSH 免密密钥（也可填写并永久保存密码，首次连新 IP 自动登记主机公钥）。";
    message("robot-connection-status", address
      ? "当前配置 " + address + "。" + authHint
      : "请填写下位机连接。" + authHint);
    list.replaceChildren();
    refreshBagButtons();
    executionButtons();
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
    const payload = {
      target: $("robot-target").value.trim(),
      port: Number($("robot-port").value),
      interface: $("robot-interface").value.trim(),
    };
    const pw = $("robot-password")?.value || "";
    if (pw) payload.password = pw;
    selectConnection(payload);
  };
  const clearPwBtn = $("robot-clear-password");
  if (clearPwBtn) {
    clearPwBtn.onclick = () => selectConnection({
      target: $("robot-target").value.trim(),
      port: Number($("robot-port").value),
      interface: $("robot-interface").value.trim(),
      clear_password: true,
    });
  }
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
      const payload = {action, revision: version, quest_ip: $("robot-quest").value.trim(), task: $("robot-record-task").value.trim(),
        headless: action === "start-vr" && $("robot-headless").value === "1"};
      const result = await api("/api/robot/command", payload);
      if (version !== revision || request !== commandRequest) return;
      command.textContent = result.command;
      commandDetails.hidden = copy.hidden = false;
      pendingAction = payload;
      if (action === "record-start" || action === "record-stop") {
        await submitAction();
        return;
      }
      $("robot-confirm-title").textContent = "确认" + actionNames[action];
      $("robot-confirm-target").textContent = "下位机 " + activeProfile.target + ":" + activeProfile.port;
      $("robot-confirm-note").textContent = action === "stop-vr"
        ? "确认退出项目遥操。已启用 H12 采集调度时，退出后会自动结束并保存当前录制。" : payload.headless
          ? "确认机器人已站稳、手臂周围净空。头显通过 USB 接到下位机并固定好，两只手柄都在它的视野内。进入后双臂不会动，按住 X+A 校准后才开始跟随。" : action === "start-vr"
          ? ($("robot-quest").value.trim() ? "确认机器人已站稳，周围有足够的手臂活动空间。" : "确认机器人已站稳、手臂周围净空。请将 Quest 通过 USB 接到下位机，戴好头显并确认授权。") : "操作会让机器人进入运动控制状态。";
      $("robot-onsite").checked = false;
      dialog.showModal();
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
      let local = new Set();
      try { local = new Set((await api("/api/bags")).bags.map(item => item.file.split("/").pop())); } catch (e) {}
      list.replaceChildren(...bags.map(bag => new Option(
        bag.file.split("/").pop() + " · " + (bag.bytes / 1024 ** 2).toFixed(1) + " MB"
          + (local.has(bag.file.split("/").pop()) ? " · 已在本机" : ""), bag.file,
      )));
      const fresh = [...list.options].find(option => !option.text.endsWith("已在本机"));
      if (fresh) list.value = fresh.value;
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
    const label = file ? file.split("/").pop() + "（" + (list.selectedOptions[0]?.text.split(" · ")[1] || "") + "）" : "最新已保存的 Bag";
    const started = Date.now();
    const tick = () => message("robot-bag-status", "正在从下位机下载 " + label + " · 已用时 "
      + Math.round((Date.now() - started) / 1000) + " 秒。下载完成后自动核对大小和格式。");
    tick();
    const ticker = setInterval(tick, 1000);
    try {
      const result = await api("/api/robot/download", {file, revision: version});
      clearInterval(ticker);
      message("robot-bag-status", "已保存到 " + result.path + "，用时 " + Math.round((Date.now() - started) / 1000)
        + " 秒。已在右侧「导入录制」选中，填好任务描述后点「导入」。");
      document.dispatchEvent(new CustomEvent("kuavo-bag-downloaded", {detail: result.file}));
    } catch (error) {
      message("robot-bag-status", "下载失败：" + error.message, true);
    } finally {
      clearInterval(ticker);
      busy = false;
      refreshBagButtons();
    }
  }
  downloadButton.onclick = () => download(list.value);
  latestButton.onclick = () => download(null);

  // 连接在其他页面切换过或训练台重启后恢复了上次的连接时，同步显示，避免操作时才提示刷新。
  document.addEventListener("kuavo-connection-revision", event => {
    if (revision === undefined || event.detail === revision || busy) return;
    api("/api/robot/connection").then(result => {
      if (result.revision !== revision) showConnection(result.selected, result.revision, true);
    }).catch(() => {});
  });

  api("/api/robot/connection").then(result => {
    defaultProfile = result.default;
    if (revision === undefined) showConnection(result.selected, result.revision);
  }).catch(error => {
    $("live-profile").textContent = "读取下位机配置失败，请检查连接设置";
    message("robot-connection-status", error.message, true);
  });
  followExecution();
})();
