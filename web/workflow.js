"use strict";

// 具身工作流编排器。节点位置和画布缩放独立于调度规则。
(() => {
  const section = $("workflow");
  if (!section) return;

  const CAT_COLORS = {
    entry: "#0d9488",
    perception: "#087fa7",
    reasoning: "#315cf5",
    safety: "#b76a09",
    execution: "#c44b45",
    memory: "#526b91",
    control: "#475569",
  };

  const PORT_LABELS = {
    out: "",
    true: "是",
    false: "否",
    approve: "放行",
    reject: "驳回",
    continue: "继续",
    done: "结束",
  };

  const STATE_LABELS = {
    pending: "待运行",
    running: "运行中…",
    waiting_human: "等待审批",
    ok: "已通过",
    error: "失败",
    skipped: "已跳过",
  };

  // DOM 句柄
  const wfSelect = $("wf-select");
  const wfNameInput = $("wf-name-input");
  const wfSaveBtn = $("wf-btn-save");
  const wfCloneBtn = $("wf-btn-clone");
  const wfDeleteBtn = $("wf-btn-delete");
  const wfLayoutBtn = $("wf-btn-layout");
  const wfValidateBtn = $("wf-btn-validate");
  const wfDryRunBtn = $("wf-btn-dry-run");
  const wfLiveRunBtn = $("wf-btn-live-run");
  const wfStopBtn = $("wf-btn-stop");
  const wfExportBtn = $("wf-btn-export");
  const wfImportInput = $("wf-import-file");
  const wfStatusMsg = $("wf-status-msg");
  const wfRunBadge = $("wf-run-badge");

  const paletteEl = $("wf-palette-list");
  const runsSelect = $("wf-runs-select");
  const canvasShell = $("wf-canvas-shell");
  const viewportEl = $("wf-viewport");
  const edgesSvg = $("wf-edges-svg");
  const nodesLayer = $("wf-nodes-layer");
  const zoomLabel = $("wf-zoom-label");
  const zoomInBtn = $("wf-zoom-in");
  const zoomOutBtn = $("wf-zoom-out");
  const zoomFitBtn = $("wf-zoom-fit");

  const gateBanner = $("wf-gate-banner");
  const gateTitle = $("wf-gate-title");
  const gateSummary = $("wf-gate-summary");
  const gateImg = $("wf-gate-img");
  const gateGuidance = $("wf-gate-guidance");
  const gateApproveBtn = $("wf-gate-approve");
  const gateRejectBtn = $("wf-gate-reject");

  const inspTabConfig = $("wf-tab-config");
  const inspTabOutput = $("wf-tab-output");
  const inspBody = $("wf-insp-body");
  const testNodeBtn = $("wf-btn-test-node");
  const delNodeBtn = $("wf-btn-del-node");

  // 状态
  let catalogData = null;
  let specByType = {};
  let currentWf = null;
  let selectedNodeId = null;
  let selectedEdgeId = null;
  let activeInspTab = "config";
  let lastFocusedField = null;
  let activeRunId = "";
  let currentTrace = null;
  let activeTrace = null;
  let testRunId = "";
  let historyRunId = "";
  let viewRequest = 0, replayRequest = 0;
  let testing = false;
  let pollTimer = null;
  let loadedOnce = false;
  const paletteToggle = $("wf-palette-toggle");
  const inspectorToggle = $("wf-inspector-toggle");
  const locateSelect = $("wf-locate");
  const narrow = matchMedia("(max-width: 1020px)");
  const compact = matchMedia("(max-width: 1320px)");
  const files = section.querySelector(".wf-files");

  $("wf-btn-import").onclick = () => wfImportInput.click();
  document.addEventListener("click", ev => {
    if (files.open && !ev.target.closest(".wf-files summary")) files.open = false;
  });
  files.onkeydown = ev => {
    if (ev.key === "Escape") {
      files.open = false;
      files.querySelector("summary").focus();
    }
  };

  function setPanels(showLibrary, showInspector) {
    $("wf-palette").hidden = !showLibrary;
    $("wf-inspector").hidden = !showInspector;
    paletteToggle.setAttribute("aria-expanded", String(showLibrary));
    inspectorToggle.setAttribute("aria-expanded", String(showInspector));
  }
  function resetPanels() {
    setPanels(!compact.matches, !narrow.matches);
    if (currentWf) fitView();
  }
  resetPanels();
  narrow.addEventListener("change", resetPanels);
  compact.addEventListener("change", resetPanels);
  paletteToggle.onclick = () => {
    setPanels($("wf-palette").hidden, !$("wf-inspector").hidden);
    if (narrow.matches && !$("wf-palette").hidden) $("wf-palette").scrollIntoView({block:"center"});
    fitView();
  };
  inspectorToggle.onclick = () => {
    setPanels(!$("wf-palette").hidden, $("wf-inspector").hidden);
    if (narrow.matches && !$("wf-inspector").hidden) $("wf-inspector").scrollIntoView({block:"center"});
    fitView();
  };
  $("wf-search").oninput = renderPalette;

  // 画布平移缩放与拖拽状态
  let panX = 24;
  let panY = 24;
  let zoom = 0.92;
  let draggingNode = null;
  let panning = null;
  let linking = null;

  function setStatus(text, tone = "") {
    if (!wfStatusMsg) return;
    wfStatusMsg.textContent = text;
    wfStatusMsg.dataset.tone = tone;
  }

  async function wfApi(path, body = undefined) {
    const opts = body === undefined
      ? {method: "GET"}
      : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function applyTransform() {
    viewportEl.dataset.detail = zoom < .5 ? "small" : zoom < .78 ? "medium" : "full";
    viewportEl.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
    if (zoomLabel) zoomLabel.textContent = `${Math.round(zoom * 100)}%`;
  }

  function screenToCanvas(clientX, clientY) {
    const rect = canvasShell.getBoundingClientRect();
    return {
      x: (clientX - rect.left - panX) / zoom,
      y: (clientY - rect.top - panY) / zoom,
    };
  }

  function nextNodeId(type) {
    const prefix = {
      start: "start",
      capture_rgbd: "cap",
      sam2_segment: "sam",
      mesh_icp: "mesh",
      vlm_plan: "plan",
      vlm_judge: "judge",
      code_compile: "compile",
      human_gate: "gate",
      robot_execute: "exec",
      recalibrate: "cal",
      memory_reflect: "mem",
      if_else: "if",
      loop_control: "loop",
    }[type] || type;
    const used = new Set((currentWf?.nodes || []).map(n => n.id));
    for (let i = 1; i < 999; i++) {
      const cand = `${prefix}_${i}`;
      if (!used.has(cand)) return cand;
    }
    return `${prefix}_${Date.now()}`;
  }

  // 折行排版将相邻行的端口对调，让链路沿相反方向流过第二行。
  const reverse = node => node.pos?.flow === "rtl";
  function getOutputPortPos(node, handle) {
    const outs = specByType[node.type]?.outputs || ["out"];
    const idx = Math.max(0, outs.indexOf(handle || "out"));
    return {x:(node.pos?.x || 0) + (reverse(node) ? 0 : 232), y:(node.pos?.y || 0) + 48 + idx * 24,
      dir:reverse(node) ? -1 : 1};
  }
  function getInputPortPos(node) {
    return {x:(node.pos?.x || 0) + (reverse(node) ? 232 : 0), y:(node.pos?.y || 0) + 48,
      dir:reverse(node) ? 1 : -1};
  }

  function linkPath(from, to) {
    const a = from.x + 4000, b = from.y + 4000;
    const x = to.x + 4000, y = to.y + 4000;
    const enter = to.dir || -1, exit = from.dir || 1;
    const halfX = (a + x) / 2;
    if (Math.abs(x - a) < 12 && enter === exit) {
      const elbow = 54 * exit;
      return [`M ${a} ${b} C ${a+elbow} ${b}, ${x+elbow} ${y}, ${x} ${y}`, halfX + elbow * .75, (b+y)/2];
    }
    if ((x - a) * exit > 0 && enter !== exit && Math.abs(y - b) < 140) {
      return [`M ${a} ${b} C ${halfX} ${b}, ${halfX} ${y}, ${x} ${y}`, halfX, (b+y)/2];
    }
    const src = a + exit * 28, dest = x + enter * 28;
    const mid = y - b > 140 ? y - 82 : Math.min(y, b) + 105;
    const dy1 = Math.sign(mid - b) * 10, dy2 = Math.sign(y - mid) * 10;
    const dx = Math.sign(dest - src) * Math.min(10, Math.abs(dest-src)/2);
    return [`M ${a} ${b} H ${src - exit*10} Q ${src} ${b}, ${src} ${b + dy1}
      V ${mid - dy1} Q ${src} ${mid}, ${src + dx} ${mid}
      H ${dest - dx} Q ${dest} ${mid}, ${dest} ${mid + dy2}
      V ${y - dy2} Q ${dest} ${y}, ${dest - enter*10} ${y} H ${x}`, (src + dest) / 2, mid];
  }

  function nodeSummaryLine(node) {
    const c = node.config || {};
    if (node.type === "start") return `${c.source_mode === "replay_dir" ? "离线回放" : "真机相机"} · ${c.dry_run ? "预演" : "实机"}`;
    if (node.type === "capture_rgbd") return `RGB-D · ${c.estimate_table_z ? "拟合桌高" : "标定桌高"}`;
    if (node.type === "memory_reflect") return c.mode === "write" ? "写入候选经验" : `最近 ${c.limit || 12} 条反思经验`;
    if (node.type === "code_compile") return "策略代码 · 逆解与航点";
    if (node.type === "mesh_icp") return `Mesh ${c.mesh_id || "未选"} · (${c.u_1000}, ${c.v_1000})`;
    if (node.type === "sam2_segment") return `提示点 (${c.u_1000}, ${c.v_1000})`;
    if (node.type === "vlm_plan" || node.type === "vlm_judge") {
      return `${c.model_override || c.profile_id || "默认模型"} · ${c.reasoning_effort || "auto"}`;
    }
    if (node.type === "if_else") return `${c.left_expr || "?"} ${c.operator || "=="} ${c.right_value ?? ""}`;
    if (node.type === "loop_control") return `最多 ${c.max_iterations || 3} 次${c.stop_expr ? " · 条件提前终止" : ""}`;
    if (node.type === "human_gate") return c.prompt_title || "等待人工放行";
    if (node.type === "robot_execute") return "动作程序 · 真机接口未接通";
    return specByType[node.type]?.description?.slice(0, 32) || node.type;
  }

  function renderPalette() {
    if (!paletteEl || !catalogData) return;
    const grouped = new Map();
    const search = $("wf-search").value.trim().toLowerCase();
    for (const spec of catalogData.node_catalog || []) {
      const key = spec.category_label || spec.category;
      if (search && ![key, spec.type, spec.label].join(" ").toLowerCase().includes(search)) continue;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(spec);
    }
    const frags = [];
    for (const [catLabel, specs] of grouped.entries()) {
      const wrap = document.createElement("div");
      const h = document.createElement("div");
      h.className = "wf-cat-title";
      h.textContent = catLabel;
      const list = document.createElement("div");
      list.className = "wf-cat-list";
      for (const spec of specs) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "wf-pal-btn";
        btn.draggable = true;
        btn.title = spec.description || spec.label;
        btn.style.setProperty("--category", CAT_COLORS[spec.category] || "#64748b");
        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("class", "icon");
        icon.setAttribute("aria-hidden", "true");
        icon.innerHTML = `<use href="/icons.svg#${spec.icon || "box"}"/>`;
        const txt = document.createElement("span");
        txt.textContent = spec.label;
        btn.append(icon, txt);
        btn.onclick = () => addNodeToCanvas(spec.type);
        btn.ondragstart = ev => {
          ev.dataTransfer.setData("text/wf-node-type", spec.type);
        };
        list.append(btn);
      }
      wrap.append(h, list);
      frags.push(wrap);
    }
    paletteEl.replaceChildren(...frags);
    $("wf-no-match").hidden = !!frags.length;
  }

  function renderWorkflowSelector() {
    if (!wfSelect || !catalogData) return;
    const opts = [];
    const gTpl = document.createElement("optgroup");
    gTpl.label = "内置推荐模板（只读，保存时自动复制）";
    for (const t of catalogData.templates || []) {
      gTpl.append(new Option(`[模板] ${t.name}`, t.id));
    }
    opts.push(gTpl);
    const custom = catalogData.workflows || [];
    if (custom.length) {
      const gCust = document.createElement("optgroup");
      gCust.label = "我的自定义工作流";
      for (const w of custom) {
        gCust.append(new Option(w.name, w.id));
      }
      opts.push(gCust);
    }
    wfSelect.replaceChildren(...opts);
    if (currentWf?.id) wfSelect.value = currentWf.id;
  }

  function renderRunsSelector() {
    const runs = catalogData?.runs || [];
    const opts = [new Option(runs.length ? "选择历史运行…" : "暂无运行记录", "")];
    for (const r of runs) {
      const tag = r.mode === "test" ? "试跑" : r.mode === "replay" ? "回放" : r.dry_run ? "预演" : "真机";
      opts.push(new Option(`[${tag}] ${r.workflow_name || r.run_id} · ${statusLabel(r)} · ${r.started_at || r.run_id}`, r.run_id));
    }
    runsSelect.replaceChildren(...opts);
    runsSelect.value = currentTrace?.run_id || "";
    const choices = [new Option("选择正在跟踪的运行…", "")];
    for (const run of catalogData?.active_runs || []) {
      choices.push(new Option(`${run.workflow_id || "工作流"} · ${run.run_id}`, run.run_id));
    }
    liveSelect.replaceChildren(...choices);
    liveSelect.value = activeRunId;
    liveSelect.hidden = choices.length === 1;
  }


  function renderEdges() {
    if (!edgesSvg || !currentWf) return;
    const nodeMap = new Map((currentWf.nodes || []).map(n => [n.id, n]));
    const activeSet = new Set(currentTrace?.active_edges || []);
    const parts = [
      `<defs><marker id="wf-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#879ba2"/></marker>` +
      `<marker id="wf-arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#0d9488"/></marker></defs>`,
    ];
    for (const edge of currentWf.edges || []) {
      const src = nodeMap.get(edge.source);
      const dst = nodeMap.get(edge.target);
      if (!src || !dst) continue;
      const p1 = getOutputPortPos(src, edge.sourceHandle || "out");
      const p2 = getInputPortPos(dst);
      const [d, mx, my] = linkPath(p1, p2);
      const eid = edge.id || `${edge.source}->${edge.target}`;
      const isAct = activeSet.has(eid);
      const isSel = selectedEdgeId === eid;
      const cls = `wf-edge-group${isSel ? " selected" : ""}${isAct ? " active" : ""}`;
      const lbl = edge.label || PORT_LABELS[edge.sourceHandle || "out"] || "";
      const lblSvg = lbl && lbl !== PORT_LABELS[edge.sourceHandle]
        ? `<rect class="wf-edge-label-bg" x="${mx - 22}" y="${my - 9}" width="44" height="18"/><text class="wf-edge-label-text" x="${mx}" y="${my}">${esc(lbl)}</text>`
        : "";
      parts.push(
        `<g class="${cls}" data-edge-id="${esc(eid)}">` +
        `<path class="wf-edge-hit" d="${d}"/>` +
        `<path class="wf-edge-path" d="${d}" marker-end="url(#${isAct ? "wf-arrow-active" : "wf-arrow"})"/>` +
        lblSvg +
        `</g>`
      );
    }
    if (linking) {
      const [d] = linkPath({x:linking.x1,y:linking.y1,dir:linking.dir}, {x:linking.x2,y:linking.y2,dir:-linking.dir});
      parts.push(`<path class="wf-edge-draft" d="${d}"/>`);
    }
    edgesSvg.innerHTML = parts.join("");
    edgesSvg.querySelectorAll(".wf-edge-group").forEach(g => {
      g.addEventListener("pointerdown", ev => {
        ev.stopPropagation();
        if (narrow.matches) setPanels(!$("wf-palette").hidden, true);
        selectedEdgeId = g.dataset.edgeId;
        selectedNodeId = null;
        renderCanvas();
        renderInspector();
      });
    });
  }

  function renderNodes() {
    if (!nodesLayer || !currentWf) return;
    const states = currentTrace?.node_states || {};
    const entries = currentWf.nodes || [];
    locateSelect.replaceChildren(new Option("定位节点", ""),
      ...entries.map((n, i) => new Option(`${i+1} · ${n.title || n.id}`, n.id)));
    const els = (currentWf.nodes || []).map(node => {
      const spec = specByType[node.type] || {category: "control", icon: "box", outputs: ["out"], inputs: ["in"]};
      const st = states[node.id] || {status: "pending", duration_ms: 0};
      const el = document.createElement("div");
      el.className = "wf-node" + (selectedNodeId === node.id ? " selected" : "") + (node.disabled ? " is-disabled" : "");
      el.dataset.nodeId = node.id;
      el.dataset.state = st.status || "pending";
      el.style.left = `${node.pos?.x || 0}px`;
      el.style.top = `${node.pos?.y || 0}px`;

      el.dataset.reverse = String(reverse(node));
      el.title = node.title || spec.label || node.id;
      el.style.setProperty("--category", CAT_COLORS[spec.category] || "#64748b");
      el.setAttribute("role", "button");
      el.setAttribute("aria-pressed", String(selectedNodeId === node.id));
      el.setAttribute("aria-label", node.title || spec.label || node.id);
      el.tabIndex = 0;
      el.onkeydown = ev => {
        if (ev.key !== "Enter" && ev.key !== " ") return;
        ev.preventDefault();
        selectNode(node.id, false);
        [...nodesLayer.children].find(n => n.dataset.nodeId === node.id)?.focus({preventScroll:true});
      };

      const head = document.createElement("div");
      head.className = "wf-node-head";
      head.innerHTML = `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${spec.icon || "box"}"/></svg>`;
      const title = document.createElement("span");
      title.className = "wf-node-title";
      title.textContent = node.title || spec.label || node.id;
      const idSpan = document.createElement("span");
      idSpan.className = "wf-node-id";
      idSpan.textContent = node.id;
      head.append(title);

      const body = document.createElement("div");
      body.className = "wf-node-body";
      const meta = document.createElement("div");
      meta.className = "wf-node-meta";
      meta.textContent = nodeSummaryLine(node);
      body.append(meta);

      const foot = document.createElement("div");
      foot.className = "wf-node-foot";
      const pill = document.createElement("span");
      pill.className = "wf-state-pill";
      pill.dataset.state = st.status || "pending";
      pill.textContent = STATE_LABELS[st.status] || "待运行";
      const dur = document.createElement("span");
      dur.style.fontFamily = "var(--mono)";
      dur.style.color = "var(--muted)";
      dur.textContent = st.duration_ms ? `${Math.round(st.duration_ms)} ms` : "";
      foot.append(idSpan, dur, pill);

      el.append(head, body, foot);

      // 输入端口
      if ((spec.inputs || []).length > 0) {
        const pin = document.createElement("div");
        pin.className = "wf-port wf-port-in";
        pin.title = "输入端口（拖拽连线到此处）";
        pin.dataset.nodeId = node.id;
        pin.dataset.portKind = "in";
        el.append(pin);
      }

      // 输出端口（支持多出口，如 true/false、approve/reject、continue/done）
      const outs = spec.outputs?.length ? spec.outputs : [];
      el.classList.toggle("has-branches", outs.length > 1);
      outs.forEach((h, idx) => {
        const pout = document.createElement("div");
        pout.className = "wf-port wf-port-out";
        pout.style.top = `${42 + idx * 24}px`;
        pout.title = `输出出口：${PORT_LABELS[h] || h}（按住拖向目标节点）`;
        pout.dataset.nodeId = node.id;
        pout.dataset.handle = h;
        pout.dataset.portKind = "out";
        pout.addEventListener("pointerdown", ev => {
          if (!ev.isPrimary) return;
          ev.stopPropagation();
          const p1 = getOutputPortPos(node, h);
          linking = {sourceId: node.id, sourceHandle: h, dir:p1.dir, x1: p1.x, y1: p1.y, x2: p1.x, y2: p1.y};
          renderEdges();
        });
        el.append(pout);
        if (PORT_LABELS[h]) {
          const plbl = document.createElement("span");
          plbl.className = "wf-port-label";
          plbl.style.top = `${42 + idx * 24}px`;
          plbl.textContent = PORT_LABELS[h];
          el.append(plbl);
        }
      });

      // 拖动节点卡片
      el.addEventListener("pointerdown", ev => {
        if (!ev.isPrimary || ev.target.closest(".wf-port")) return;
        ev.stopPropagation();
        selectedNodeId = node.id;
        selectedEdgeId = null;
        if (narrow.matches) setPanels(!$("wf-palette").hidden, true);
        const pt = screenToCanvas(ev.clientX, ev.clientY);
        draggingNode = {node, offX: pt.x - (node.pos?.x || 0), offY: pt.y - (node.pos?.y || 0)};
        renderNodes();
        renderEdges();
        renderInspector();
      });

      return el;
    });
    nodesLayer.replaceChildren(...els);
  }

  function renderCanvas() {
    applyTransform();
    renderNodes();
    renderEdges();
    renderGateBanner();
  }

  function renderGateBanner() {
    if (!gateBanner) return;
    const gate = activeTrace?.pending_gate;
    if (!gate || activeTrace?.status !== "waiting_human" || activeTrace.stopping || activeTrace.run_id !== activeRunId) {
      gateBanner.hidden = true;
      return;
    }
    if (gateBanner.dataset.runId !== activeRunId) gateGuidance.value = "";
    gateBanner.dataset.runId = activeRunId;
    gateBanner.hidden = false;
    gateTitle.textContent = `人工确认 [${activeRunId} · ${gate.node_id}]：${gate.title || "请确认后放行"}`;
    gateSummary.textContent = gate.summary || "请核对当前工作流节点输出与现场安全后选择放行或驳回。";
    const firstImg = gate.preview_images?.[0]?.path;
    if (firstImg && activeRunId) {
      gateImg.src = `/api/workflow/image?run_id=${encodeURIComponent(activeRunId)}&path=${encodeURIComponent(firstImg)}`;
      gateImg.hidden = false;
    } else {
      gateImg.hidden = true;
    }
  }

  function collectVariableSuggestions() {
    const items = [
      {label: "系统 · 任务指令 {{sys.task_prompt}}", expr: "{{sys.task_prompt}}"},
      {label: "系统 · 实测桌高 {{sys.table_z}}", expr: "{{sys.table_z}}"},
      {label: "系统 · 手臂偏好 {{sys.arm_preference}}", expr: "{{sys.arm_preference}}"},
      {label: "系统 · 预演开关 {{sys.dry_run}}", expr: "{{sys.dry_run}}"},
    ];
    for (const n of currentWf?.nodes || []) {
      if (n.id === selectedNodeId) continue;
      const spec = specByType[n.type];
      for (const f of spec?.output_fields || []) {
        items.push({label: `${n.title || n.id} (${n.id}.${f})`, expr: `{{${n.id}.${f}}}`});
      }
    }
    return items;
  }

  function renderInspector() {
    if (!inspBody) return;
    lastFocusedField = null;
    inspTabConfig.setAttribute("aria-selected", String(activeInspTab === "config"));
    inspTabOutput.setAttribute("aria-selected", String(activeInspTab === "output"));

    if (selectedEdgeId && currentWf) {
      const edge = (currentWf.edges || []).find(e => (e.id || `${e.source}->${e.target}`) === selectedEdgeId);
      if (testNodeBtn) testNodeBtn.disabled = true;
      if (delNodeBtn) delNodeBtn.disabled = true;
      if (!edge) {
        inspBody.innerHTML = `<p style="color:var(--muted);font-size:13px">点击画布节点或连线查看配置。</p>`;
        return;
      }
      const box = document.createElement("div");
      box.style.display = "grid";
      box.style.gap = "10px";
      box.innerHTML = `<p style="margin:0;font-size:13px">已选中连线 <code>${esc(edge.source)} (${esc(edge.sourceHandle || "out")}) → ${esc(edge.target)}</code></p>`;
      const delEdgeBtn = document.createElement("button");
      delEdgeBtn.type = "button";
      delEdgeBtn.className = "ghost";
      delEdgeBtn.textContent = "删除此连线 (Delete)";
      delEdgeBtn.onclick = () => {
        currentWf.edges = (currentWf.edges || []).filter(e => (e.id || `${e.source}->${e.target}`) !== selectedEdgeId);
        selectedEdgeId = null;
        renderCanvas();
        renderInspector();
      };
      box.append(delEdgeBtn);
      inspBody.replaceChildren(box);
      return;
    }

    const node = (currentWf?.nodes || []).find(n => n.id === selectedNodeId);
    if (testNodeBtn) testNodeBtn.disabled = !node || testing;
    if (delNodeBtn) delNodeBtn.disabled = !node || node.type === "start";
    if (!node) {
      const info = document.createElement("div");
      info.style.display = "grid";
      info.style.gap = "8px";
      info.innerHTML =
        `<p style="margin:0;font-size:13px;color:var(--muted)">点击画布中任意节点编辑参数、插入 <code>{{变量}}</code> 引用或查看图文输出。</p>` +
        `<p style="margin:0;font-size:12px;color:var(--muted)">操作提示：空白处拖拽平移画布，滚轮缩放，按住节点右侧圆点拖到目标节点左侧圆点即可连线；选中节点或连线按 Delete 删除。</p>`;
      inspBody.replaceChildren(info);
      return;
    }

    const spec = specByType[node.type] || {label: node.type, description: "", config_fields: []};
    if (activeInspTab === "output") {
      renderInspectorOutput(node);
      return;
    }

    // 配置 Tab
    const frags = [];
    const headInfo = document.createElement("div");
    headInfo.className = "wf-selected-spec";
    addText(headInfo, "strong", spec.label);
    addText(headInfo, "code", node.id);
    addText(headInfo, "p", spec.description || "");
    frags.push(headInfo);

    // 变量快速插入条
    const varBar = document.createElement("div");
    varBar.className = "wf-var-bar";
    const varSel = document.createElement("select");
    varSel.setAttribute("aria-label", "选取上游变量");
    varSel.append(new Option("插入上游变量 {{…}}", ""));
    for (const v of collectVariableSuggestions()) {
      varSel.setAttribute("aria-label", "选取上游变量");
    varSel.append(new Option(v.label, v.expr));
    }
    const varBtn = document.createElement("button");
    varBtn.type = "button";
    varBtn.className = "ghost";
    varBtn.style.padding = "4px 8px";
    varBtn.style.fontSize = "12px";
    varBtn.textContent = "插入";
    varBtn.onclick = () => {
      const expr = varSel.value;
      if (!expr || !lastFocusedField) return;
      const el = lastFocusedField;
      const start = el.selectionStart ?? el.value.length;
      const end = el.selectionEnd ?? el.value.length;
      el.value = el.value.slice(0, start) + expr + el.value.slice(end);
      el.dispatchEvent(new Event("input"));
      el.focus();
    };
    varBar.append(varSel, varBtn);
    frags.push(varBar);

    // 标题与禁用开关
    const titleLbl = document.createElement("label");
    titleLbl.textContent = "节点标题";
    const titleInp = document.createElement("input");
    titleInp.type = "text";
    titleInp.value = node.title || spec.label || node.id;
    titleInp.oninput = () => {
      node.title = titleInp.value;
      renderNodes();
    };
    titleLbl.append(titleInp);
    frags.push(titleLbl);

    // 节点专属参数表单
    node.config = node.config || {};
    for (const field of spec.config_fields || []) {
      const lbl = document.createElement("label");
      const val = node.config[field.key] ?? field.default ?? "";
      if (field.kind === "checkbox") {
        lbl.style.display = "flex";
        lbl.style.alignItems = "center";
        lbl.style.gap = "8px";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = Boolean(val);
        cb.onchange = () => {
          node.config[field.key] = cb.checked;
          renderNodes();
        };
        const sp = document.createElement("span");
        sp.textContent = field.label;
        lbl.append(cb, sp);
        frags.push(lbl);
        continue;
      }

      lbl.textContent = field.label;
      let ctrl;
      if (field.kind === "select" || field.kind === "profile_select" || field.kind === "mesh_select") {
        ctrl = document.createElement("select");
        if (field.kind === "profile_select") {
          ctrl.append(new Option("使用当前默认模型配置", ""));
          for (const p of catalogData?.profiles || []) {
            ctrl.append(new Option(`${p.name} (${p.model})`, p.id));
          }
        } else if (field.kind === "mesh_select") {
          const meshes = catalogData?.meshes || [];
          if (!meshes.length) ctrl.append(new Option("暂无已导入 Mesh", ""));
          for (const m of meshes) {
            ctrl.append(new Option(`${m.display_name || m.id} (${m.id})`, m.id));
          }
          if (val && ![...ctrl.options].some(o => o.value === val)) {
            ctrl.append(new Option(val, val));
          }
        } else {
          for (const opt of field.options || []) {
            ctrl.append(new Option(opt, opt));
          }
        }
        ctrl.value = String(val);
        ctrl.onchange = () => {
          node.config[field.key] = ctrl.value;
          renderNodes();
        };
      } else if (field.kind === "textarea") {
        ctrl = document.createElement("textarea");
        ctrl.value = String(val);
        ctrl.placeholder = field.placeholder || "";
        ctrl.onfocus = () => { lastFocusedField = ctrl; };
        ctrl.oninput = () => {
          node.config[field.key] = ctrl.value;
          renderNodes();
        };
      } else {
        ctrl = document.createElement("input");
        ctrl.type = field.kind === "number" ? "number" : "text";
        if (field.kind === "number") ctrl.step = "any";
        ctrl.value = String(val);
        ctrl.placeholder = field.placeholder || "";
        if (field.key === "replay_dir") ctrl.setAttribute("list", "wf-replay-datalist");
        ctrl.onfocus = () => { lastFocusedField = ctrl; };
        ctrl.oninput = () => {
          node.config[field.key] = field.kind === "number" && ctrl.value !== "" ? Number(ctrl.value) : ctrl.value;
          renderNodes();
        };
      }
      lbl.append(ctrl);
      frags.push(lbl);
    }

    // 历史回放目录 datalist
    const dl = document.createElement("datalist");
    dl.id = "wf-replay-datalist";
    for (const r of catalogData?.replay_rounds || []) {
      dl.append(new Option(r, r));
    }
    frags.push(dl);

    inspBody.replaceChildren(...frags);
  }

  function renderInspectorOutput(node) {
    const st = currentTrace?.node_states?.[node.id];
    const out = currentTrace?.node_outputs?.[node.id];
    const steps = (currentTrace?.steps || []).filter(s => s.node_id === node.id);
    const lastStep = steps[steps.length - 1];
    const frags = [];

    if (!st && !out && !lastStep) {
      inspBody.innerHTML = `<p style="color:var(--muted);font-size:13px">该节点尚无运行记录。可点击顶部「预演运行」或下方「仅试跑此节点」。</p>`;
      return;
    }

    const head = document.createElement("div");
    head.style.display = "flex";
    head.style.justifyContent = "space-between";
    head.style.alignItems = "center";
    head.innerHTML = `<span class="wf-state-pill" data-state="${st?.status || "ok"}">${STATE_LABELS[st?.status] || "完成"}</span>` +
      `<span style="font:12px var(--mono);color:var(--muted)">耗时 ${Math.round(st?.duration_ms || lastStep?.duration_ms || 0)} ms · 分支 ${st?.branch || lastStep?.branch || "out"}</span>`;
    frags.push(head);

    if (st?.error || lastStep?.error) {
      const errP = document.createElement("p");
      errP.className = "err";
      errP.style.margin = "0";
      errP.textContent = st?.error || lastStep?.error;
      frags.push(errP);
    }

    const previews = lastStep?.preview_images || st?.preview_images || [];
    for (const imgInfo of previews) {
      if (!imgInfo?.path || !currentTrace?.run_id) continue;
      const fig = document.createElement("figure");
      fig.style.margin = "0";
      const cap = document.createElement("figcaption");
      cap.style.fontSize = "11.5px";
      cap.style.color = "var(--muted)";
      cap.style.marginBottom = "4px";
      cap.textContent = imgInfo.label || "节点图像预览";
      const img = document.createElement("img");
      img.className = "wf-preview-img";
      img.src = `/api/workflow/image?run_id=${encodeURIComponent(currentTrace.run_id)}&path=${encodeURIComponent(imgInfo.path)}`;
      img.alt = imgInfo.label || "预览";
      fig.append(cap, img);
      frags.push(fig);
    }

    const logs = lastStep?.logs || [];
    if (logs.length) {
      const logList = document.createElement("div");
      logList.className = "wf-log-list";
      for (const line of logs) {
        const d = document.createElement("div");
        d.className = "wf-log-item";
        d.textContent = line;
        logList.append(d);
      }
      frags.push(logList);
    }

    const pre = document.createElement("pre");
    pre.className = "wf-trace-pre";
    pre.textContent = JSON.stringify(out ?? lastStep?.outputs ?? {}, null, 2);
    frags.push(pre);

    inspBody.replaceChildren(...frags);
  }

  function addNodeToCanvas(type, pos = null) {
    if (!currentWf) return;
    const spec = specByType[type];
    if (!spec) return;
    const cfg = {};
    for (const f of spec.config_fields || []) cfg[f.key] = f.default ?? "";
    const existing = currentWf.nodes || [];
    const last = existing[existing.length - 1];
    const p = pos || {
      x: last ? (last.pos?.x || 80) + 270 : 80,
      y: last ? (last.pos?.y || 180) : 180,
    };
    const node = {
      id: nextNodeId(type),
      type,
      title: spec.label,
      pos: {x: Math.round(p.x), y: Math.round(p.y)},
      config: cfg,
    };
    currentWf.nodes.push(node);
    selectedNodeId = node.id;
    selectedEdgeId = null;
    if (narrow.matches) {
      setPanels(false, true);
      canvasShell.scrollIntoView({block:"center"});
    }
    activeInspTab = "config";
    renderCanvas();
    renderInspector();
    focusNode(node);
    setStatus(`已添加节点「${spec.label}」(${node.id})`);
  }

  function focusNode(node) {
    const box = canvasShell.getBoundingClientRect();
    zoom = Math.min(1, Math.max(.65, (box.width - 70) / 232));
    panX = Math.round(box.width/2 - ((node.pos?.x || 0) + 116) * zoom);
    panY = Math.round(box.height/2 - ((node.pos?.y || 0) + 60) * zoom);
    applyTransform();
  }

  function selectNode(id, center) {
    const node = currentWf?.nodes?.find(n => n.id === id);
    if (!node) return;
    selectedNodeId = node.id;
    selectedEdgeId = null;
    renderCanvas();
    renderInspector();
    if (narrow.matches) setPanels(false, true);
    if (center) focusNode(node);
  }
  locateSelect.onchange = () => selectNode(locateSelect.value, true);

  function compactLayout(nodes) {
    const columns = Math.min(3, nodes.length);
    nodes.forEach((node, i) => {
      const row = Math.floor(i / columns);
      const rtl = row % 2 === 1;
      const col = rtl ? columns - 1 - i % columns : i % columns;
      node.pos = {x:60 + col * 304, y:60 + row * 188};
      if (rtl) node.pos.flow = "rtl";
    });
  }

  function autoLayout() {
    if (!currentWf?.nodes?.length) return;
    const nodes = currentWf.nodes;
    const adj = new Map(nodes.map(n => [n.id, []]));
    for (const e of currentWf.edges || []) {
      if (adj.has(e.source) && adj.has(e.target)) adj.get(e.source).push(e.target);
    }
    const start = nodes.find(n => n.type === "start") || nodes[0];
    const depth = new Map([[start.id, 0]]);
    const q = [start.id];
    while (q.length) {
      const u = q.shift();
      const d = depth.get(u);
      for (const v of adj.get(u) || []) {
        if (!depth.has(v)) {
          depth.set(v, d + 1);
          q.push(v);
        }
      }
    }
    const ordered = [...nodes].sort((a,b) => (depth.get(a.id) ?? Infinity) - (depth.get(b.id) ?? Infinity));
    // 让重试分支与上一行的规划节点对齐，主链路仍沿蛇形顺序显示。
    const retry = ordered.find(n => n.id === "retry_guard");
    if (retry) ordered.push(...ordered.splice(ordered.indexOf(retry), 1));
    compactLayout(ordered);
    fitView();
    renderCanvas();
    setStatus("已完成拓扑自动排版", "ok");
  }

  function fitView() {
    if (!currentWf?.nodes?.length) {
      panX = 24; panY = 24; zoom = 0.92;
      applyTransform();
      return;
    }
    const xs = currentWf.nodes.map(n => n.pos?.x || 0);
    const ys = currentWf.nodes.map(n => n.pos?.y || 0);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs) + 232;
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys) + 130;
    const rect = canvasShell.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const zx = (rect.width - 20) / (maxX - minX + 104);
    const zy = (rect.height - 132) / (maxY - minY);
    zoom = Math.max(.1, Math.min(1.05, zx, zy));
    panX = Math.round((rect.width - (maxX + minX) * zoom) / 2);
    panY = Math.round((rect.height - (maxY + minY) * zoom) / 2);
    applyTransform();
  }

  async function loadWorkflowById(wfId) {
    try {
      const res = await wfApi("/api/workflow/get?id=" + encodeURIComponent(wfId));
      currentWf = res.workflow;
      if (currentWf.builtin) {
        const order = currentWf.nodes.filter(n => n.id !== "retry_guard");
        compactLayout(order.concat(currentWf.nodes.filter(n => n.id === "retry_guard")));
      }
      wfNameInput.value = currentWf.name || "";
      wfDeleteBtn.disabled = Boolean(currentWf.builtin);
      selectedNodeId = currentWf.nodes?.[0]?.id || null;
      selectedEdgeId = null;
      clearView();
      renderCanvas();
      fitView();
      renderInspector();
      setStatus(`已加载工作流「${currentWf.name}」（${currentWf.nodes.length} 节点，${currentWf.edges.length} 连线）`);
    } catch (err) {
      setStatus("加载工作流失败：" + err.message, "bad");
    }
  }

  async function loadCatalog(preferId = null) {
    try {
      catalogData = await wfApi("/api/workflow/catalog");
      specByType = Object.fromEntries((catalogData.node_catalog || []).map(s => [s.type, s]));
      renderPalette();
      renderWorkflowSelector();
      renderRunsSelector();
      const targetId = preferId || currentWf?.id || catalogData.templates?.[0]?.id;
      if (targetId && (!currentWf || preferId)) {
        await loadWorkflowById(targetId);
      } else {
        renderInspector();
      }
      loadedOnce = true;
    } catch (err) {
      setStatus("加载工作流目录失败：" + err.message, "bad");
    }
  }

  const scope = document.createElement("small");
  scope.className = "wf-scope";
  scope.textContent = "预演与试跑可能读取相机或调用模型。离线复盘只读历史输入。工作流真机执行和自动重标定尚未接通。";
  section.querySelector(".wf-topbar").append(scope);
  const liveSelect = document.createElement("select");
  liveSelect.setAttribute("aria-label", "跟踪运行并指定停止目标");
  liveSelect.hidden = true;
  const activeLabel = document.createElement("span");
  activeLabel.className = "wf-active-label";
  const followButton = document.createElement("button");
  followButton.type = "button";
  followButton.className = "ghost";
  followButton.textContent = "查看运行中任务";
  followButton.hidden = true;
  wfStatusMsg.after(activeLabel, liveSelect, followButton);
  const replayPanel = document.createElement("details");
  replayPanel.className = "card wf-replay";
  replayPanel.hidden = true;
  replayPanel.innerHTML = `
    <summary>离线复盘与策略对比 <span class="wf-replay-title"></span></summary>
    <div class="wf-replay-tools">
      <button class="ghost" type="button" data-step="-1" aria-label="上一步">←</button>
      <select aria-label="选择历史步骤"></select>
      <button class="ghost" type="button" data-step="1" aria-label="下一步">→</button>
      <small>只读取历史输入。重算会新建预演记录，不连接机器人或模型。</small>
    </div>
    <div class="wf-replay-body"></div>`;
  section.querySelector(".wf-studio").before(replayPanel);
  const stepSelect = replayPanel.querySelector("select");
  const replayBody = replayPanel.querySelector(".wf-replay-body");
  const formLabels = {
    prompt:"提示文本", raw_reply:"原始回复", task_prompt:"任务提示", criteria:"验收标准", policy_code:"策略代码",
    table_z:"桌面高度（米）", estimate_table_z:"从已保存的深度图拟合桌高",
    left_expr:"左值", right_value:"右值", operator:"运算符", arm_preference:"手臂偏好",
    max_iterations:"迭代上限", stop_expr:"结束变量", stop_operator:"结束条件", stop_value:"对比值",
    action:"决策", summary:"摘要", reply_error:"解析错误", compile_ok:"编译通过", step_count:"动作步数",
    max_ik_err_mm:"最大逆解误差（毫米）", arms_used:"使用手臂", min_wrist_above_table_cm:"最低腕部高度（厘米）",
    passed:"模型判定通过", confidence:"置信度", reason:"依据", next_suggestion:"下一步建议", matched:"分支成立",
    iteration:"当前轮次", should_continue:"继续循环", error:"错误",
  };

  function statusLabel(trace) {
    const labels = {
      running:"运行中", waiting_human:"等待人工审批", completed:"调度结束", processed:"调度结束",
      failed:"失败", stopped:"已停止", interrupted:"状态未确认", preview:"预演完成",
      compiled:"编译通过", executed:"执行结束，待复核", reported_done:"模型报告完成，待复核",
    };
    return labels[trace.status === "completed" ? trace.outcome || trace.status : trace.status] || "未知";
  }

  function addText(parent, tag, value, className = "") {
    const el = document.createElement(tag);
    el.textContent = value;
    el.className = className;
    parent.append(el);
    return el;
  }

  function activeControls() {
    wfStopBtn.disabled = !activeRunId || activeTrace?.run_id !== activeRunId || !!activeTrace.stopping;
    activeLabel.textContent = activeRunId ? "停止目标 " + activeRunId : "";
    followButton.hidden = !activeRunId || currentTrace?.run_id === activeRunId;
    renderGateBanner();
  }

  function clearView() {
    viewRequest++;
    replayRequest++;
    currentTrace = null;
    historyRunId = testRunId = runsSelect.value = "";
    replayPanel.open = false;
    replayPanel.hidden = true;
    replayBody.replaceChildren();
    wfRunBadge.textContent = "空闲";
    wfRunBadge.dataset.tone = "";
    activeControls();
  }

  function showTrace(trace) {
    currentTrace = trace;
    const count = trace.steps?.length || 0;
    wfRunBadge.textContent = `${statusLabel(trace)} · ${count} 步`;
    wfRunBadge.dataset.tone = trace.status === "failed" ? "bad" : trace.status === "completed" ? "ok" : "warn";
    activeControls();
    renderCanvas();
    if (activeInspTab === "output") renderInspector();
    replayPanel.hidden = !count;
    const fresh = replayPanel.dataset.runId !== trace.run_id;
    if (fresh) {
      replayRequest++;
      replayPanel.dataset.runId = trace.run_id;
      replayBody.replaceChildren();
      replayPanel.open = false;
    }
    const failed = trace.diagnostics?.filter(item => !item.recovered).length || 0;
    replayPanel.querySelector(".wf-replay-title").textContent =
      [trace.workflow_name, trace.run_id, statusLabel(trace), failed ? `${failed} 项待复核` : ""].filter(Boolean).join(" · ");
    if (fresh || stepSelect.options.length !== count) {
      const old = stepSelect.value;
      stepSelect.replaceChildren(...(trace.steps || []).map(s =>
        new Option(`${s.step}. ${s.title || s.node_id} · 第 ${s.visit} 次 · ${STATE_LABELS[s.status] || s.status}`, s.step)));
      if (!fresh && old) stepSelect.value = old;
      else stepSelect.value = String(trace.diagnostics?.find(d => !d.recovered)?.step || count);
    }
  }

  function renderComparison(host, info) {
    host.replaceChildren();
    if (info.run_id) {
      addText(host, "p", (info.ok ? "离线重算完成" : "离线重算失败") + " · " + info.run_id, info.ok ? "ok" : "err");
      if (info.edited.length) addText(host, "small", "修改项 " + info.edited.map(k => formLabels[k] || k).join("、"));
    }
    const grid = document.createElement("div");
    grid.className = "wf-replay-grid";
    host.append(grid);
    for (const [label, values, images, rid] of [
      ["原步骤", info.before, info.images, info.source.run_id],
      ["新预演", info.after, info.preview_images, info.run_id],
    ]) {
      if (!values) continue;
      const panel = document.createElement("div");
      grid.append(panel);
      addText(panel, "strong", label);
      for (const item of images || []) {
        const img = document.createElement("img");
        img.src = "/api/workflow/image?" + new URLSearchParams({run_id:rid, path:item.path});
        img.alt = item.label || label;
        img.onerror = () => img.replaceWith(document.createTextNode("历史图像缺失"));
        panel.append(img);
      }
      const table = document.createElement("dl");
      panel.append(table);
      const keys = new Set([...Object.keys(info.before), ...Object.keys(info.after || {})]);
      for (const key of keys) {
        const value = values[key];
        addText(table, "dt", formLabels[key] || key);
        addText(table, "dd", value == null ? "—" : typeof value === "boolean" ? value ? "是" : "否" : String(value),
          info.changes?.includes(key) ? "wf-changed" : "");
      }
    }
    if (info.changes?.length === 0) addText(host, "small", "两次摘要一致。完整输出请查看对应记录。");
    for (const [key, text] of Object.entries(info.text_diff || {})) {
      const diff = addText(host, "details", "");
      addText(diff, "summary", (formLabels[key] || key) + " · 查看修改");
      addText(diff, "pre", text || "文本换行或类型有变化。", "wf-trace-pre");
    }
    for (const item of info.diagnostics || []) {
      const text = "步骤 " + item.attempts.join("、") + (item.recovered ? " · 后续已恢复" : " · 待复核");
      const note = addText(host, "div", text, "wf-reflection");
      addText(note, "p", item.cause);
      addText(note, "small", item.advice);
    }
  }

  async function inspectStep() {
    const request = ++replayRequest;
    const run_id = currentTrace?.run_id, step = Number(stepSelect.value);
    if (!run_id || !step) return;
    replayBody.replaceChildren();
    const current = () => request === replayRequest && currentTrace?.run_id === run_id;
    const progress = addText(replayBody, "small", "正在读取历史输入…");
    progress.setAttribute("role", "status");
    replayPanel.querySelectorAll("[data-step]").forEach(btn => {
      btn.disabled = step + Number(btn.dataset.step) < 1 || step + Number(btn.dataset.step) > stepSelect.options.length;
    });
    try {
      const info = await wfApi("/api/workflow/replay", {run_id, step});
      if (!current()) return;
      progress.textContent = [...info.warnings, ...info.missing.map(v => "缺少" + v)].join(" · ");
      const form = document.createElement("div");
      form.className = "wf-replay-form";
      const fields = new Map();
      for (const [key, val] of Object.entries(info.fields)) {
        const label = addText(form, "label", formLabels[key] || key);
        const input = document.createElement(["raw_reply", "task_prompt", "criteria", "policy_code"].includes(key) ? "textarea" : "input");
        if (typeof val === "boolean") {
          input.type = "checkbox";
          input.checked = val;
        } else {
          input.value = val ?? "";
          input.spellcheck = false;
          if (input.tagName === "TEXTAREA") input.rows = ["raw_reply", "policy_code"].includes(key) ? 8 : 2;
        }
        fields.set(key, input);
        label.append(input);
      }
      if (fields.has("raw_reply")) addText(form, "small", "修改提示只保留对照文本。这里解析你提供的回复，不生成模型回答。");
      if (fields.has("policy_code")) addText(form, "small", "仅使用可信策略。重算使用原标定快照和本机机器人模型，不请求分割服务。");
      const compare = document.createElement("div");
      if (info.can_replay) {
        const run = addText(form, "button", "新建离线预演并对比", "act");
        run.type = "button";
        run.onclick = async () => {
          run.disabled = true;
          const edits = {};
          for (const [key, input] of fields) {
            const value = input.type === "checkbox" ? input.checked : input.value;
            if (String(value) !== String(info.fields[key] ?? "")) edits[key] = value;
          }
          progress.textContent = "正在离线重算…";
          try {
            const result = await wfApi("/api/workflow/replay", {run_id, step, preview:true, edits});
            if (!current()) return;
            progress.textContent = result.warnings.join(" · ");
            renderComparison(compare, result);
            const link = addText(compare, "button", "查看新记录", "ghost");
            link.type = "button";
            link.onclick = () => openHistory(result.run_id);
            await loadCatalog();
          } catch (e) {
            if (current()) progress.textContent = "重算失败 " + e.message;
          } finally {
            run.disabled = false;
          }
        };
      }
      replayBody.append(form, compare);
      renderComparison(compare, info);
      const raw = addText(replayBody, "details", "");
      addText(raw, "summary", "查看原步骤的输入和输出");
      addText(raw, "pre", JSON.stringify(currentTrace.steps[step - 1], null, 2), "wf-trace-pre");
    } catch (e) {
      if (current()) progress.textContent = "读取回放失败 " + e.message;
    }
  }
  replayPanel.ontoggle = () => { if (replayPanel.open && !replayBody.childElementCount) inspectStep(); };
  stepSelect.onchange = inspectStep;
  replayPanel.querySelectorAll("[data-step]").forEach(btn => {
    btn.onclick = () => {
      stepSelect.selectedIndex += Number(btn.dataset.step);
      inspectStep();
    };
  });

  function pollRunStatus(runId) {
    clearTimeout(pollTimer);
    if (!runId) return;
    pollTimer = setTimeout(async () => {
      try {
        const {trace} = await wfApi("/api/workflow/run_status?run_id=" + encodeURIComponent(runId));
        if (activeRunId !== runId || trace.run_id !== runId) return;
        const ongoing = ["running", "waiting_human"].includes(trace.status);
        activeTrace = {...trace, stopping:ongoing && (trace.stopping || activeTrace?.stopping)};
        if (!ongoing) activeRunId = "";
        if (currentTrace?.run_id === runId) {
          showTrace(trace);
          if (!ongoing) setStatus([statusLabel(trace), trace.error].filter(Boolean).join(" · "), trace.status === "completed" ? "ok" : "bad");
        } else activeControls();
        if (ongoing) pollRunStatus(runId);
        else loadCatalog();
      } catch (err) {
        if (runId !== activeRunId) return;
        setStatus("读取运行状态失败，正在重试 " + err.message, "bad");
        pollRunStatus(runId);
      }
    }, 800);
  }

  function trackRun(runId) {
    if (!runId) return;
    clearView();
    activeRunId = runId;
    activeTrace = {run_id:runId, status:"running", steps:[]};
    activeInspTab = "output";
    showTrace(activeTrace);
    pollRunStatus(runId);
  }
  liveSelect.onchange = () => trackRun(liveSelect.value);
  followButton.onclick = () => {
    if (!activeRunId) return;
    clearView();
    showTrace(activeTrace);
  };

  async function startRun(dryRun) {
    if (!currentWf) return;
    if (!dryRun) {
      const ok = window.confirm("确认以非预演模式启动工作流？当前工作流的真机动作和自动重标定接口尚未接通，其他节点仍可能读取现场相机或调用外部服务。请确保现场安全且急停在手。");
      if (!ok) return;
    }
    try {
      currentWf.name = wfNameInput.value.trim() || currentWf.name;
      setStatus(dryRun ? "正在启动预演运行（不驱动真机）…" : "正在以非预演模式启动工作流…");
      const res = await wfApi("/api/workflow/run", {
        workflow: currentWf,
        dry_run: dryRun,
      });
      trackRun(res.run_id);
      loadCatalog();
    } catch (err) {
      setStatus("启动失败：" + err.message, "bad");
    }
  }

  // 画布鼠标和触控交互（平移 / 拖节点 / 拖连线）
  canvasShell.addEventListener("pointerdown", ev => {
    if (!ev.isPrimary || (ev.button !== 0 && ev.button !== 1)) return;
    if (ev.target.closest(".wf-node, .wf-canvas-hud, .wf-canvas-tools, .wf-gate-banner")) return;
    selectedNodeId = null;
    selectedEdgeId = null;
    panning = {startX: ev.clientX, startY: ev.clientY, origPanX: panX, origPanY: panY};
    canvasShell.classList.add("is-panning");
    renderCanvas();
    renderInspector();
  });

  window.addEventListener("pointermove", ev => {
    if (!ev.isPrimary) return;
    if (panning) {
      panX = panning.origPanX + (ev.clientX - panning.startX);
      panY = panning.origPanY + (ev.clientY - panning.startY);
      applyTransform();
    } else if (draggingNode) {
      const pt = screenToCanvas(ev.clientX, ev.clientY);
      draggingNode.node.pos = {
        ...draggingNode.node.pos,
        x: Math.round(pt.x - draggingNode.offX),
        y: Math.round(pt.y - draggingNode.offY),
      };
      const dom = nodesLayer.querySelector(`.wf-node[data-node-id="${draggingNode.node.id}"]`);
      if (dom) {
        dom.style.left = `${draggingNode.node.pos.x}px`;
        dom.style.top = `${draggingNode.node.pos.y}px`;
      }
      renderEdges();
    } else if (linking) {
      const pt = screenToCanvas(ev.clientX, ev.clientY);
      linking.x2 = pt.x;
      linking.y2 = pt.y;
      renderEdges();
    }
  });

  window.addEventListener("pointerup", ev => {
    if (!ev.isPrimary) return;
    if (panning) {
      panning = null;
      canvasShell.classList.remove("is-panning");
    }
    if (draggingNode) {
      draggingNode = null;
    }
    if (linking) {
      const targetNodeEl = document.elementFromPoint(ev.clientX, ev.clientY)?.closest(".wf-port-in, .wf-node");
      const dstId = targetNodeEl?.dataset?.nodeId;
      if (dstId && dstId !== linking.sourceId) {
        const exists = (currentWf.edges || []).some(
          e => e.source === linking.sourceId && (e.sourceHandle || "out") === linking.sourceHandle && e.target === dstId
        );
        if (!exists) {
          currentWf.edges.push({
            id: `e_${Date.now().toString(36)}`,
            source: linking.sourceId,
            sourceHandle: linking.sourceHandle,
            target: dstId,
            targetHandle: "in",
            label: PORT_LABELS[linking.sourceHandle] || "",
          });
          setStatus(`已连接 ${linking.sourceId}(${linking.sourceHandle}) → ${dstId}`, "ok");
        }
      }
      linking = null;
      renderEdges();
    }
  });

  window.addEventListener("pointercancel", () => {
    if (!panning && !linking && !draggingNode) return;
    panning = linking = draggingNode = null;
    canvasShell.classList.remove("is-panning");
    renderEdges();
  });
  canvasShell.addEventListener("wheel", ev => {
    if (ev.target.closest(".wf-gate-banner, .wf-canvas-tools, .wf-canvas-hud")) return;
    ev.preventDefault();
    const factor = ev.deltaY < 0 ? 1.08 : 0.92;
    const nextZoom = Math.max(0.1, Math.min(1.6, zoom * factor));
    const rect = canvasShell.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    panX = mx - (mx - panX) * (nextZoom / zoom);
    panY = my - (my - panY) * (nextZoom / zoom);
    zoom = nextZoom;
    applyTransform();
  }, {passive: false});

  // 支持从左侧节点库拖放到画布任意坐标
  canvasShell.addEventListener("dragover", ev => ev.preventDefault());
  canvasShell.addEventListener("drop", ev => {
    ev.preventDefault();
    const ntype = ev.dataTransfer.getData("text/wf-node-type");
    if (!ntype) return;
    const pt = screenToCanvas(ev.clientX, ev.clientY);
    addNodeToCanvas(ntype, {x: pt.x - 110, y: pt.y - 40});
  });

  // 键盘 Delete 删除选中节点/连线，Ctrl+S 保存
  document.addEventListener("keydown", ev => {
    if (section.hidden) return;
    const inField = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
      ev.preventDefault();
      wfSaveBtn?.click();
      return;
    }
    if (inField) return;
    if (ev.key === "Delete" || ev.key === "Backspace") {
      if (selectedEdgeId && currentWf) {
        currentWf.edges = (currentWf.edges || []).filter(e => (e.id || `${e.source}->${e.target}`) !== selectedEdgeId);
        selectedEdgeId = null;
        renderCanvas();
        renderInspector();
      } else if (selectedNodeId && currentWf) {
        const node = currentWf.nodes.find(n => n.id === selectedNodeId);
        if (node && node.type !== "start") {
          currentWf.nodes = currentWf.nodes.filter(n => n.id !== selectedNodeId);
          currentWf.edges = currentWf.edges.filter(e => e.source !== selectedNodeId && e.target !== selectedNodeId);
          selectedNodeId = null;
          renderCanvas();
          renderInspector();
        }
      }
    }
  });

  // 顶部与右侧按钮绑定
  wfSelect.onchange = () => { if (wfSelect.value) loadWorkflowById(wfSelect.value); };
  wfSaveBtn.onclick = async () => {
    if (!currentWf) return;
    currentWf.name = wfNameInput.value.trim() || currentWf.name || "未命名工作流";
    try {
      const res = await wfApi("/api/workflow/save", {workflow: currentWf});
      currentWf = res.workflow;
      await loadCatalog(currentWf.id);
      setStatus(`已保存工作流「${currentWf.name}」(${currentWf.id})`, "ok");
    } catch (err) {
      setStatus("保存失败：" + err.message, "bad");
    }
  };
  wfCloneBtn.onclick = async () => {
    if (!currentWf) return;
    const copy = JSON.parse(JSON.stringify(currentWf));
    copy.id = "";
    copy.builtin = false;
    copy.name = (wfNameInput.value.trim() || copy.name) + " (副本)";
    try {
      const res = await wfApi("/api/workflow/save", {workflow: copy});
      currentWf = res.workflow;
      await loadCatalog(currentWf.id);
      setStatus(`已复制另存为「${currentWf.name}」`, "ok");
    } catch (err) {
      setStatus("复制失败：" + err.message, "bad");
    }
  };
  wfDeleteBtn.onclick = async () => {
    if (!currentWf || currentWf.builtin) return;
    if (!window.confirm(`确定删除自定义工作流「${currentWf.name}」？`)) return;
    try {
      await wfApi("/api/workflow/delete", {id: currentWf.id});
      currentWf = null;
      await loadCatalog(catalogData?.templates?.[0]?.id);
      setStatus("已删除工作流", "ok");
    } catch (err) {
      setStatus("删除失败：" + err.message, "bad");
    }
  };
  wfLayoutBtn.onclick = autoLayout;
  wfValidateBtn.onclick = async () => {
    if (!currentWf) return;
    try {
      const res = await wfApi("/api/workflow/validate", {workflow: currentWf});
      if (res.valid) {
        const w = res.warnings?.length ? `（提示：${res.warnings.join("；")}）` : "";
        setStatus(`校验通过：${res.stats.node_count} 节点、${res.stats.edge_count} 连线${w}`, "ok");
      } else {
        setStatus("校验未通过：" + (res.errors || []).join("；"), "bad");
      }
    } catch (err) {
      setStatus("校验失败：" + err.message, "bad");
    }
  };
  wfDryRunBtn.onclick = () => startRun(true);
  wfLiveRunBtn.onclick = () => startRun(false);
  wfStopBtn.onclick = async () => {
    const target = activeRunId;
    if (!target || target !== activeTrace?.run_id) return;
    try {
      await wfApi("/api/workflow/stop", {run_id: target});
      if (activeRunId !== target) return;
      activeTrace.stopping = true;
      activeControls();
      setStatus("已请求停止调度，等待当前节点结束…", "warn");
    } catch (err) {
      setStatus("停止失败：" + err.message, "bad");
    }
  };

  wfExportBtn.onclick = () => {
    if (!currentWf) return;
    const blob = new Blob([JSON.stringify(currentWf, null, 2)], {type: "application/json"});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${currentWf.id || "workflow"}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  wfImportInput.onchange = async () => {
    const f = wfImportInput.files?.[0];
    if (!f) return;
    try {
      const obj = JSON.parse(await f.text());
      clearView();
      currentWf = obj;
      wfNameInput.value = currentWf.name || f.name;
      renderCanvas();
      fitView();
      renderInspector();
      setStatus(`已导入工作流 JSON「${currentWf.name || f.name}」（点击保存即可持久化）`, "ok");
    } catch (err) {
      setStatus("导入 JSON 失败：" + err.message, "bad");
    } finally {
      wfImportInput.value = "";
    }
  };

  async function openHistory(rid) {
    if (!rid) {
      clearView();
      renderCanvas();
      renderInspector();
      return;
    }
    const request = ++viewRequest;
    try {
      const {trace} = await wfApi("/api/workflow/run_status?run_id=" + encodeURIComponent(rid));
      if (request !== viewRequest || trace.run_id !== rid) return;
      historyRunId = rid;
      testRunId = "";
      activeInspTab = "output";
      showTrace(trace);
      runsSelect.value = rid;
      if (trace.steps?.length && trace.run_id !== activeRunId) replayPanel.open = true;
      setStatus(`正在查看 ${rid} · ${statusLabel(trace)}`);
    } catch (err) {
      if (request === viewRequest) setStatus("读取运行记录失败 " + err.message, "bad");
    }
  }
  runsSelect.onchange = () => openHistory(runsSelect.value);

  function centeredZoom(factor) {
    const ratio = Math.min(1.6, Math.max(.1, zoom * factor)) / zoom;
    const x = canvasShell.clientWidth / 2, y = canvasShell.clientHeight / 2;
    panX = x - (x - panX) * ratio;
    panY = y - (y - panY) * ratio;
    zoom *= ratio;
    applyTransform();
  }
  zoomInBtn.onclick = () => centeredZoom(1.2);
  zoomOutBtn.onclick = () => centeredZoom(1/1.2);
  zoomFitBtn.onclick = fitView;
  let previousSize = "";
  new ResizeObserver(() => {
    if (section.hidden) return;
    const size = [canvasShell.clientWidth, canvasShell.clientHeight].join("x");
    if (previousSize !== size) fitView();
    previousSize = size;
  }).observe(canvasShell);

  inspTabConfig.onclick = () => { activeInspTab = "config"; renderInspector(); };
  inspTabOutput.onclick = () => { activeInspTab = "output"; renderInspector(); };

  delNodeBtn.onclick = () => {
    if (!selectedNodeId || !currentWf) return;
    const node = currentWf.nodes.find(n => n.id === selectedNodeId);
    if (!node || node.type === "start") return;
    currentWf.nodes = currentWf.nodes.filter(n => n.id !== selectedNodeId);
    currentWf.edges = currentWf.edges.filter(e => e.source !== selectedNodeId && e.target !== selectedNodeId);
    selectedNodeId = null;
    renderCanvas();
    renderInspector();
  };

  testNodeBtn.onclick = async () => {
    if (!selectedNodeId || !currentWf || testing) return;
    const id = selectedNodeId, request = ++viewRequest;
    testing = testNodeBtn.disabled = true;
    setStatus(`正在单独试跑节点 ${id}…`);
    try {
      const res = await wfApi("/api/workflow/test_node", {
        workflow: currentWf, node_id:id,
        seed_run_id: testRunId || historyRunId || currentTrace?.run_id || "",
      });
      if (request !== viewRequest) return;
      testRunId = res.run_id;
      activeInspTab = "output";
      showTrace(res.trace);
      setStatus(res.ok ? `节点 ${id} 试跑通过 · ${testRunId}` : `节点 ${id} 试跑失败 · ${res.error}`, res.ok ? "ok" : "bad");
      await loadCatalog();
    } catch (err) {
      if (request === viewRequest) setStatus("单节点试跑失败 " + err.message, "bad");
    } finally {
      testing = false;
      testNodeBtn.disabled = !selectedNodeId;
    }
  };

  async function submitGate(decision) {
    const target = activeRunId;
    if (!target || target !== gateBanner.dataset.runId || activeTrace?.status !== "waiting_human") return;
    try {
      await wfApi("/api/workflow/resume_gate", {
        run_id: target,
        decision,
        guidance: gateGuidance.value.trim(),
      });
      if (activeRunId !== target) return;
      gateGuidance.value = "";
      gateBanner.hidden = true;
      setStatus(decision === "approve" ? "已放行人工闸门，继续执行…" : "已驳回，流程按驳回分支继续…", "ok");
    } catch (err) {
      setStatus("提交审批失败：" + err.message, "bad");
    }
  }
  gateApproveBtn.onclick = () => submitGate("approve");
  gateRejectBtn.onclick = () => submitGate("reject");

  document.addEventListener("kuavo-tab", ({detail}) => {
    if (detail === "workflow") {
      if (!loadedOnce) loadCatalog();
      else setTimeout(fitView, 30);
    }
  });
  if (!section.hidden) loadCatalog();
})();
