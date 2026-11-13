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
