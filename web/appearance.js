"use strict";

// 样式表加载前应用外观，禁用站点存储时仍可在本页切换。
(() => {
  const system = matchMedia("(prefers-color-scheme: dark)");
  const rail = matchMedia("(max-width: 1159px)");
  const root = document.documentElement;
  const read = key => { try { return localStorage.getItem(key); } catch { return null; } };
  const save = (key, value) => { try { localStorage.setItem(key, value); } catch {} };
  const modes = {system: "跟随系统", light: "浅色模式", dark: "深色模式"};
  let mode = read("workbench.theme");
  if (!Object.hasOwn(modes, mode)) mode = "system";
  let collapsed = read("workbench.collapsed") === "true";
  function apply() {
    root.dataset.theme = mode === "system" ? (system.matches ? "dark" : "light") : mode;
    root.dataset.rail = String(collapsed || rail.matches);
    const button = document.getElementById("nav-collapse");
    if (button) {
      button.setAttribute("aria-expanded", String(!collapsed));
      button.title = collapsed ? "展开导航" : "折叠导航";
      button.setAttribute("aria-label", button.title);
    }
    const control = document.getElementById("appearance-toggle");
    if (!control) return;
    control.title = "外观 · " + modes[mode];
    control.setAttribute("aria-label", control.title);
    document.querySelectorAll("[data-mode]").forEach(item =>
      item.setAttribute("aria-pressed", String(item.dataset.mode === mode)));
  }
  apply();
  system.addEventListener("change", apply);
  rail.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    const collapse = document.getElementById("nav-collapse");
    if (collapse) collapse.onclick = () => {
      collapsed = !collapsed;
      save("workbench.collapsed", String(collapsed));
      apply();
    };
    for (const item of document.querySelectorAll("[data-mode]")) {
      item.onclick = () => {
        mode = item.dataset.mode;
        save("workbench.theme", mode);
        apply();
        document.getElementById("appearance").hidePopover();
      };
    }
  });
})();
