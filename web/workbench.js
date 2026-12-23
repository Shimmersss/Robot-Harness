"use strict";

// 只负责导航、草稿和展示。设备动作保留在对应页面的确认流程内。
(() => {
  const nav = $("workspace-nav");
  const tabs = [...nav.querySelectorAll("[data-tab]")];
  const mobile = matchMedia("(max-width: 720px)");
  const workspace = document.querySelector(".workspace");
  const main = $("workspace-content");
  const menuButton = $("nav-open");
  const isOpen = () => menuButton.getAttribute("aria-expanded") === "true";
  function setMenu(open, restore = false) {
    open = open && mobile.matches;
    document.body.classList.toggle("menu-open", open);
    menuButton.setAttribute("aria-expanded", String(open));
    $("nav-backdrop").hidden = !open;
    workspace.inert = open;
    nav.inert = mobile.matches && !open;
    if (open) nav.querySelector('[aria-selected="true"]').focus();
    else if (restore && mobile.matches) menuButton.focus({preventScroll: true});
  }
  menuButton.onclick = () => setMenu(true);
  $("nav-close").onclick = $("nav-backdrop").onclick = () => setMenu(false, true);
  mobile.addEventListener("change", () => setMenu(false, nav.contains(document.activeElement)));
  setMenu(false);

  // 方向键只移动焦点，回车或空格才进入对应页面，避免触发无关请求。
  document.addEventListener("keydown", event => {
    if (event.altKey || event.metaKey || event.ctrlKey) return;
    const index = tabs.indexOf(event.target);
    if (index !== -1) {
      const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: tabs.length - 1}[event.key];
      if (next !== undefined) {
        event.preventDefault();
        tabs[(next + tabs.length) % tabs.length].focus();
      }
    }
    if (!isOpen()) return;
    if (event.key === "Escape") {
      event.preventDefault();
      setMenu(false, true);
    }
    if (event.key === "Tab") {
      const first = $("nav-close"), last = $("help-open");
      if ((event.target === first && event.shiftKey) || (event.target === last && !event.shiftKey)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    }
  });
  document.addEventListener("kuavo-tab", () => {
    if (isOpen()) {
      setMenu(false);
      main.focus({preventScroll: true});
    } else if (document.activeElement.closest("[hidden]")) {
      main.focus({preventScroll: true});
    }
  });
  document.querySelector(".skip-link").onclick = event => {
    event.preventDefault();
    main.focus({preventScroll: true});
    window.scrollTo(0, 0);
  };

  for (const [opener, id] of [["env-open", "environment"], ["help-open", "operator-help"]]) {
    const dialog = $(id);
    $(opener).onclick = () => {
      if (isOpen()) setMenu(false, true);
      dialog.showModal();
    };
    dialog.querySelector("[data-dismiss]").onclick = () => dialog.close();
  }
  $("refresh-page").onclick = async event => {
    const button = event.currentTarget;
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    document.dispatchEvent(new Event("kuavo-manual-refresh"));
    try {
      await refresh();
    } finally {
      button.removeAttribute("aria-busy");
    }
  };

  const input = $("quick-prompt");
  const examples = [...$("overview").querySelectorAll("[data-example]")];
  const draftKey = "workbench.taskDraft";
  function onEdit() {
    $("quick-error").hidden = true;
    input.setCustomValidity("");
    $("prompt-size").textContent = input.value.length + " / " + input.maxLength;
    examples.forEach(button => button.setAttribute("aria-pressed", String(button.dataset.example === input.value)));
    try {
      if (input.value) sessionStorage.setItem(draftKey, input.value);
      else sessionStorage.removeItem(draftKey);
    } catch {}
  }
  try {
    if (!input.value) input.value = (sessionStorage.getItem(draftKey) || "").slice(0, input.maxLength);
  } catch {}
  input.oninput = onEdit;
  onEdit();
  for (const button of examples) {
    button.onclick = () => {
      input.value = button.dataset.example;
      onEdit();
      input.focus();
    };
  }
  function reportFailure() {
    showTab("overview", "replace");
    $("quick-error").textContent = "自主任务未能接收指令，草稿已保留。请刷新后重试。";
    $("quick-error").hidden = false;
    input.focus();
  }
  $("quick-task").onsubmit = event => {
    event.preventDefault();
    const task = input.value.trim();
    if (!task) {
      input.setCustomValidity("请输入要让机器人完成的任务");
      input.reportValidity();
      return;
    }
    if (typeof window.fillAspireTask !== "function") return reportFailure();
    showTab("aspire");
    if (window.fillAspireTask(task, "auto") === false) reportFailure();
  };
  $("quick-records").onclick = () => {
    showTab("aspire");
    window.openAspireRecords?.();
  };
})();
