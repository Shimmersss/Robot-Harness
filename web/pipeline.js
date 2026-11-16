"use strict";

// 概览页的流程导航。每一步的状态都来自 /api/pipeline 的真实数据。
(() => {
  const list = $("flow");
  const status = $("flow-status");
  const labels = {done: "完成", active: "进行中", error: "有问题", todo: "未开始"};
  let timer = null;
  let request = 0;

  async function load() {
    const current = ++request;
    try {
      const result = await api("/api/pipeline");
      if (current !== request) return;
      render(result.steps);
      const next = result.steps.find(item => item.state !== "done");
      status.textContent = next ? "下一步：" + next.title + " · 更新于 " + new Date().toLocaleTimeString("zh-CN", {hour12: false})
        : "全部环节已完成。";
      status.classList.remove("err");
    } catch (error) {
      if (current !== request) return;
      status.textContent = "无法读取流程状态：" + error.message;
      status.classList.add("err");
    }
  }

  function render(steps) {
    list.replaceChildren(...steps.map(item => {
      const li = document.createElement("li");
      li.dataset.state = item.state;
      li.dataset.step = item.key;
      const title = document.createElement("h3");
      const name = document.createElement("span");
      name.textContent = item.title;
      const badge = document.createElement("span");
      badge.className = "st " + item.state;
      badge.textContent = labels[item.state] || item.state;
      title.append(name, badge);
      const detail = document.createElement("p");
      detail.textContent = item.detail;
      li.append(title, detail);
      if (item.tab) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = item.state === "active" || item.state === "error" ? "act" : "ghost";
        button.textContent = item.action || "打开";
        button.onclick = () => showTab(item.tab);
        li.append(button);
      }
      return li;
    }));
  }

  function schedule(tab) {
    clearInterval(timer);
    timer = null;
    if (tab !== "overview") return;
    load();
    timer = setInterval(() => { if (!document.hidden) load(); }, 8000);
  }

  document.addEventListener("kuavo-tab", event => schedule(event.detail));
  schedule([...document.querySelectorAll("main section")].find(section => !section.hidden)?.id);
})();
