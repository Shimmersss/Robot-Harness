"use strict";

// /api/pipeline 返回各环节独立状态。不可把后面某个历史任务的成功当作当前全流程通过。
(() => {
  const list = $("flow"), track = $("flow-track");
  const toggle = $("flow-toggle"), link = $("flow-continue"), status = $("flow-status");
  const labels = {done: "完成", active: "进行中", error: "需处理", todo: "未开始"};
  const phases = [
    ["连接", ["robot"]], ["采集", ["record", "download"]],
    ["复核", ["import", "review"]], ["数据", ["export", "sync"]], ["训练", ["train", "result"]],
  ];
  const icons = ["cable", "video", "list-checks", "database", "brain-circuit"];
  let timer, request = 0, snapshot = "", chosen = null;

  function setExpanded(open) {
    list.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.firstChild.textContent = open ? "收起步骤 " : "全部步骤 ";
  }
  toggle.onclick = () => setExpanded(list.hidden);

  function target(button, item) {
    button.hidden = !item || !tabExists(item.tab);
    if (!button.hidden) {
      button.textContent = item.action === "实时机器人" ? "设备现场" : item.action || "查看";
      button.onclick = () => {
        showTab(item.tab);
        if (item.tab === "live" && item.action === "设置连接") {
          document.dispatchEvent(new Event("kuavo-show-connection"));
        }
      };
    }
  }

  function render(steps) {
    const signature = JSON.stringify(steps);
    if (snapshot === signature) return;
    snapshot = signature;
    const next = steps.find(item => item.state !== "done");
    const groups = phases.map(([name, keys], index) => {
      const items = steps.filter(step => keys.includes(step.key));
      const item = items.find(s => s.state === "error") ||
        items.find(s => s.state !== "done") || items.at(-1);
      const state = item?.state === "done" && items.length !== keys.length ? "todo" : item?.state || "todo";
      let li = track.children[index];
      if (!li) {
        li = document.createElement("li");
        li.innerHTML = '<button type="button"><span class="flow-symbol" aria-hidden="true"></span><span></span></button>';
        track.append(li);
      }
      li.dataset.state = state;
      const button = li.firstChild;
      button.disabled = !item;
      button.lastChild.textContent = name;
      button.setAttribute("aria-label", name + "，" + labels[state]);
      const icon = state === "done" ? "check" : state === "error" ? "triangle-alert" : icons[index];
      button.firstChild.innerHTML = '<svg class="icon"><use href="/icons.svg#' + icon + '"/></svg>';
      if (keys.includes(next?.key)) li.setAttribute("aria-current", "step");
      else li.removeAttribute("aria-current");
      button.onclick = () => {
        chosen = chosen === index ? null : index;
        showDetail();
      };
      return {button, item, keys};
    });
    const completed = steps.filter(step => step.state === "done").length;
    $("flow-count").textContent = completed + " / " + steps.length + " 完成";
    function showDetail() {
      if (!groups[chosen]?.item) chosen = null;
      const selected = groups[chosen]?.item || next || steps.at(-1);
      groups.forEach(({button, keys}) => {
        button.setAttribute("aria-pressed", String(keys.includes(selected.key)));
      });
      const title = document.createElement("strong");
      const label = chosen === null && selected.state === "todo" ? "下一步" : labels[selected.state];
      title.textContent = !next && chosen === null ? "全部环节已完成" : label + " · " + selected.title;
      $("flow-current").dataset.state = selected.state;
      status.classList.remove("err");
      status.replaceChildren(title, document.createTextNode(selected.detail || ""));
      target(link, selected);
    }
    showDetail();

    // 步骤按钮保留在原 DOM 中，局部更新文字和事件，不让定时刷新抢走键盘焦点。
    steps.forEach((item, index) => {
      let row = list.children[index];
      if (!row) {
        row = document.createElement("li");
        row.innerHTML = '<h4><span></span><span class="st"></span></h4><p></p><button type="button" class="ghost"></button>';
        list.append(row);
      }
      row.dataset.step = item.key;
      row.dataset.state = item.state;
      row.querySelector("h4 span").textContent = item.title;
      const badge = row.querySelector(".st");
      badge.className = "st " + item.state;
      badge.textContent = labels[item.state];
      row.querySelector("p").textContent = item.detail || "";
      target(row.querySelector("button"), item);
    });
    while (list.children.length > steps.length) list.lastElementChild.remove();
    toggle.disabled = false;
  }

  async function load() {
    const current = ++request;
    clearTimeout(timer);
    try {
      const {steps} = await api("/api/pipeline");
      if (current !== request) return;
      if (!Array.isArray(steps) || !steps.length ||
        !steps.every(item => item?.key && item.title && Object.hasOwn(labels, item.state))) {
        throw new Error("缺少有效环节");
      }
      render(steps);
    } catch (error) {
      if (current !== request) return;
      snapshot = "";
      $("flow-current").dataset.state = "error";
      status.textContent = "无法读取流程状态，" + error.message;
      status.classList.add("err");
      link.hidden = false;
      link.textContent = "重新读取";
      link.onclick = load;
      $("flow-count").textContent = "";
      chosen = null;
      track.replaceChildren();
      if (list.contains(document.activeElement) || document.activeElement === toggle) link.focus({preventScroll: true});
      setExpanded(false);
      toggle.disabled = true;
    } finally {
      if (current === request) timer = setTimeout(schedule, 8000);
    }
  }
  function schedule() {
    clearTimeout(timer);
    request++;
    if (!$("overview").hidden && !document.hidden) load();
  }
  toggle.disabled = true;
  document.addEventListener("kuavo-tab", schedule);
  document.addEventListener("kuavo-manual-refresh", schedule);
  document.addEventListener("visibilitychange", schedule);
  schedule();
})();
