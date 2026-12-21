"use strict";

// Dify 风格具身机器人可视化工作流编排器（零构建原生 JS + SVG 无限画布）
(() => {
  const section = $("workflow");
  if (!section) return;

  const CAT_COLORS = {
    entry: "#0d9488",
    perception: "#0284c7",
    reasoning: "#7c3aed",
    safety: "#d97706",
    execution: "#dc2626",
    memory: "#2563eb",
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
  let pollTimer = null;
  let loadedOnce = false;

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

  function getOutputPortPos(node, handle) {
    const spec = specByType[node.type] || {outputs: ["out"]};
    const outs = spec.outputs?.length ? spec.outputs : ["out"];
    const idx = Math.max(0, outs.indexOf(handle || "out"));
    const x = (node.pos?.x || 0) + 232;
    const y = (node.pos?.y || 0) + 42 + idx * 24;
    return {x, y};
  }

  function getInputPortPos(node) {
    return {x: (node.pos?.x || 0), y: (node.pos?.y || 0) + 48};
  }

  function bezierPath(x1, y1, x2, y2) {
    const dx = Math.max(54, Math.abs(x2 - x1) * 0.45);
    const ox = 4000;
    const oy = 4000;
    // 回边走下方柔和弧线，避免遮挡节点卡片
    if (x2 < x1 - 40) {
      const bendY = Math.max(y1, y2) + 120;
      return `M ${x1 + ox} ${y1 + oy} C ${x1 + 90 + ox} ${bendY + oy}, ${x2 - 90 + ox} ${bendY + oy}, ${x2 + ox} ${y2 + oy}`;
    }
    return `M ${x1 + ox} ${y1 + oy} C ${x1 + dx + ox} ${y1 + oy}, ${x2 - dx + ox} ${y2 + oy}, ${x2 + ox} ${y2 + oy}`;
  }

  function nodeSummaryLine(node) {
    const c = node.config || {};
    if (node.type === "start") return `${c.source_mode === "replay_dir" ? "离线回放" : "真机相机"} · ${c.dry_run ? "预演" : "实机"}`;
    if (node.type === "mesh_icp") return `Mesh: ${c.mesh_id || "未选"} · (${c.u_1000}, ${c.v_1000})`;
    if (node.type === "sam2_segment") return `提示点 (${c.u_1000}, ${c.v_1000})`;
    if (node.type === "vlm_plan" || node.type === "vlm_judge") {
      return `模型: ${c.model_override || c.profile_id || "当前默认"} · effort=${c.reasoning_effort || "auto"}`;
    }
    if (node.type === "if_else") return `${c.left_expr || "?"} ${c.operator || "=="} ${c.right_value ?? ""}`;
    if (node.type === "loop_control") return `最多 ${c.max_iterations || 3} 次${c.stop_expr ? " · 条件提前终止" : ""}`;
    if (node.type === "human_gate") return c.prompt_title || "等待人工放行";
    if (node.type === "robot_execute") return `动作程序 · dry_run=${c.dry_run}`;
    return specByType[node.type]?.description?.slice(0, 32) || node.type;
  }

  function renderPalette() {
    if (!paletteEl || !catalogData) return;
    const grouped = new Map();
    for (const spec of catalogData.node_catalog || []) {
      const key = spec.category_label || spec.category;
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
        const dot = document.createElement("span");
        dot.className = "wf-pal-dot";
        dot.style.background = CAT_COLORS[spec.category] || "#64748b";
        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("class", "icon");
        icon.setAttribute("aria-hidden", "true");
        icon.innerHTML = `<use href="/icons.svg#${spec.icon || "box"}"/>`;
        const txt = document.createElement("span");
        txt.textContent = spec.label;
        btn.append(dot, icon, txt);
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
    if (!runsSelect || !catalogData) return;
    const runs = catalogData.runs || [];
    const opts = [new Option(runs.length ? "选择历史运行回放 / 复用上下文…" : "暂无运行记录", "")];
    for (const r of runs) {
      const tag = r.dry_run ? "[预演]" : "[真机]";
      opts.push(new Option(`${tag} ${r.run_id} · ${r.status} (${r.step_count}步)`, r.run_id));
    }
    runsSelect.replaceChildren(...opts);
    if (activeRunId && [...runsSelect.options].some(o => o.value === activeRunId)) {
      runsSelect.value = activeRunId;
    }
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
      const d = bezierPath(p1.x, p1.y, p2.x, p2.y);
      const eid = edge.id || `${edge.source}->${edge.target}`;
      const isAct = activeSet.has(eid);
      const isSel = selectedEdgeId === eid;
      const cls = `wf-edge-group${isSel ? " selected" : ""}${isAct ? " active" : ""}`;
      const mx = (p1.x + p2.x) / 2 + 4000;
      const my = (p2.x < p1.x - 40 ? Math.max(p1.y, p2.y) + 92 : (p1.y + p2.y) / 2 - 8) + 4000;
      const lbl = edge.label || PORT_LABELS[edge.sourceHandle || "out"] || "";
      const lblSvg = lbl
        ? `<rect class="wf-edge-label-bg" x="${mx - 22}" y="${my - 9}" width="44" height="18"/><text class="wf-edge-label-text" x="${mx}" y="${my}">${lbl}</text>`
        : "";
      parts.push(
        `<g class="${cls}" data-edge-id="${eid}">` +
        `<path class="wf-edge-hit" d="${d}"/>` +
        `<path class="wf-edge-path" d="${d}" marker-end="url(#${isAct ? "wf-arrow-active" : "wf-arrow"})"/>` +
        lblSvg +
        `</g>`
      );
    }
    if (linking) {
      const d = bezierPath(linking.x1, linking.y1, linking.x2, linking.y2);
      parts.push(`<path class="wf-edge-draft" d="${d}"/>`);
    }
    edgesSvg.innerHTML = parts.join("");
    edgesSvg.querySelectorAll(".wf-edge-group").forEach(g => {
      g.addEventListener("mousedown", ev => {
        ev.stopPropagation();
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
    const els = (currentWf.nodes || []).map(node => {
      const spec = specByType[node.type] || {category: "control", icon: "box", outputs: ["out"], inputs: ["in"]};
      const st = states[node.id] || {status: "pending", duration_ms: 0};
      const el = document.createElement("div");
      el.className = "wf-node" + (selectedNodeId === node.id ? " selected" : "") + (node.disabled ? " is-disabled" : "");
      el.dataset.nodeId = node.id;
      el.dataset.state = st.status || "pending";
      el.style.left = `${node.pos?.x || 0}px`;
      el.style.top = `${node.pos?.y || 0}px`;

      const stripe = document.createElement("div");
      stripe.className = "wf-node-stripe";
      stripe.style.background = CAT_COLORS[spec.category] || "#64748b";

      const head = document.createElement("div");
      head.className = "wf-node-head";
      head.innerHTML = `<svg class="icon" style="color:${CAT_COLORS[spec.category] || "#64748b"}" aria-hidden="true"><use href="/icons.svg#${spec.icon || "box"}"/></svg>`;
      const title = document.createElement("span");
      title.className = "wf-node-title";
      title.textContent = node.title || spec.label || node.id;
      const idSpan = document.createElement("span");
      idSpan.className = "wf-node-id";
      idSpan.textContent = node.id;
      head.append(title, idSpan);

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
      foot.append(pill, dur);

      el.append(stripe, head, body, foot);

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
      outs.forEach((h, idx) => {
        const pout = document.createElement("div");
        pout.className = "wf-port wf-port-out";
        pout.style.top = `${36 + idx * 24}px`;
        pout.title = `输出出口：${PORT_LABELS[h] || h}（按住拖向目标节点）`;
        pout.dataset.nodeId = node.id;
        pout.dataset.handle = h;
        pout.dataset.portKind = "out";
        pout.addEventListener("mousedown", ev => {
          ev.stopPropagation();
          const p1 = getOutputPortPos(node, h);
          linking = {sourceId: node.id, sourceHandle: h, x1: p1.x, y1: p1.y, x2: p1.x, y2: p1.y};
          renderEdges();
        });
        el.append(pout);
        if (PORT_LABELS[h]) {
          const plbl = document.createElement("span");
          plbl.className = "wf-port-label";
          plbl.style.top = `${36 + idx * 24}px`;
          plbl.textContent = PORT_LABELS[h];
          el.append(plbl);
        }
      });

      // 拖动节点卡片
      el.addEventListener("mousedown", ev => {
        if (ev.target.closest(".wf-port")) return;
        ev.stopPropagation();
        selectedNodeId = node.id;
        selectedEdgeId = null;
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
    const gate = currentTrace?.pending_gate;
    if (!gate || currentTrace?.status !== "waiting_human") {
      gateBanner.hidden = true;
      return;
    }
    gateBanner.hidden = false;
    gateTitle.textContent = `人工确认闸门 [${gate.node_id}]：${gate.title || "请确认后放行"}`;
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
      box.innerHTML = `<p style="margin:0;font-size:13px">已选中连线：<code>${edge.source} (${edge.sourceHandle || "out"}) → ${edge.target}</code></p>`;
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
    if (testNodeBtn) testNodeBtn.disabled = !node;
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
    headInfo.innerHTML = `<strong style="font-size:14px">${spec.label}</strong> <code style="font-size:11.5px">${node.id}</code><p style="margin:4px 0 0;font-size:12px;color:var(--muted)">${spec.description || ""}</p>`;
    frags.push(headInfo);

    // 变量快速插入条
    const varBar = document.createElement("div");
    varBar.className = "wf-var-bar";
    const varSel = document.createElement("select");
    varSel.append(new Option("插入上游变量 {{…}}", ""));
    for (const v of collectVariableSuggestions()) {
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
      if (!imgInfo?.path || !activeRunId) continue;
      const fig = document.createElement("figure");
      fig.style.margin = "0";
      const cap = document.createElement("figcaption");
      cap.style.fontSize = "11.5px";
      cap.style.color = "var(--muted)";
      cap.style.marginBottom = "4px";
      cap.textContent = imgInfo.label || "节点图像预览";
      const img = document.createElement("img");
      img.className = "wf-preview-img";
      img.src = `/api/workflow/image?run_id=${encodeURIComponent(activeRunId)}&path=${encodeURIComponent(imgInfo.path)}`;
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
    activeInspTab = "config";
    renderCanvas();
    renderInspector();
    setStatus(`已添加节点「${spec.label}」(${node.id})`);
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
    const cols = new Map();
    for (const n of nodes) {
      const col = depth.get(n.id) ?? (cols.size + 1);
      if (!cols.has(col)) cols.set(col, []);
      cols.get(col).push(n);
    }
    for (const [col, list] of cols.entries()) {
      list.forEach((n, rowIdx) => {
        n.pos = {x: 60 + col * 276, y: 120 + rowIdx * 170};
      });
    }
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
    const maxX = Math.max(...xs) + 250;
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys) + 150;
    const rect = canvasShell.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const zx = (rect.width - 60) / Math.max(300, maxX - minX);
    const zy = (rect.height - 80) / Math.max(240, maxY - minY);
    zoom = Math.max(0.45, Math.min(1.05, Math.min(zx, zy)));
    panX = Math.round(30 - minX * zoom);
    panY = Math.round(40 - minY * zoom);
    applyTransform();
  }

  async function loadWorkflowById(wfId) {
    try {
      const res = await wfApi("/api/workflow/get?id=" + encodeURIComponent(wfId));
      currentWf = res.workflow;
      wfNameInput.value = currentWf.name || "";
      wfDeleteBtn.disabled = Boolean(currentWf.builtin);
      selectedNodeId = currentWf.nodes?.[0]?.id || null;
      selectedEdgeId = null;
      currentTrace = null;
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

  function updateRunBadge(trace) {
    if (!wfRunBadge) return;
    if (!trace) {
      wfRunBadge.textContent = "空闲";
      wfRunBadge.dataset.tone = "";
      return;
    }
    const map = {
      running: ["运行中", "ok"],
      waiting_human: ["等待人工审批", "warn"],
      completed: ["运行完成", "ok"],
      failed: ["运行失败", "bad"],
      stopped: ["已中止", "warn"],
    };
    const [txt, tone] = map[trace.status] || [trace.status || "未知", ""];
    wfRunBadge.textContent = `${txt} · ${trace.steps?.length || 0} 步`;
    wfRunBadge.dataset.tone = tone;
    wfStopBtn.disabled = !["running", "waiting_human"].includes(trace.status);
  }

  function pollRunStatus(runId) {
    clearTimeout(pollTimer);
    if (!runId) return;
    pollTimer = setTimeout(async () => {
      try {
        const res = await wfApi("/api/workflow/run_status?run_id=" + encodeURIComponent(runId));
        currentTrace = res.trace;
        updateRunBadge(currentTrace);
        renderCanvas();
        if (activeInspTab === "output") renderInspector();
        if (["running", "waiting_human"].includes(currentTrace?.status)) {
          pollRunStatus(runId);
        } else {
          const ok = currentTrace?.status === "completed";
          setStatus(
            ok
              ? `工作流运行完成（${currentTrace.steps?.length || 0} 步）`
              : `工作流结束（${currentTrace?.status}）：${currentTrace?.error || ""}`,
            ok ? "ok" : "bad"
          );
          loadCatalog();
        }
      } catch (err) {
        setStatus("轮询运行状态失败：" + err.message, "bad");
      }
    }, 800);
  }

  async function startRun(dryRun) {
    if (!currentWf) return;
    if (!dryRun) {
      const ok = window.confirm("确认启动真机运行？该工作流中若包含真机执行/标定节点将实际驱动 Kuavo 4 Pro，请确保现场安全且急停在手。");
      if (!ok) return;
    }
    try {
      currentWf.name = wfNameInput.value.trim() || currentWf.name;
      setStatus(dryRun ? "正在启动预演运行（不驱动真机）…" : "正在启动真机工作流…");
      const res = await wfApi("/api/workflow/run", {
        workflow: currentWf,
        dry_run: dryRun,
      });
      activeRunId = res.run_id;
      wfStopBtn.disabled = false;
      activeInspTab = "output";
      pollRunStatus(activeRunId);
    } catch (err) {
      setStatus("启动失败：" + err.message, "bad");
    }
  }

  // 画布鼠标交互（平移 / 拖节点 / 拖连线）
  canvasShell.addEventListener("mousedown", ev => {
    if (ev.button !== 0 && ev.button !== 1) return;
    if (ev.target.closest(".wf-node") || ev.target.closest(".wf-canvas-hud") || ev.target.closest(".wf-gate-banner")) return;
    selectedNodeId = null;
    selectedEdgeId = null;
    panning = {startX: ev.clientX, startY: ev.clientY, origPanX: panX, origPanY: panY};
    canvasShell.classList.add("is-panning");
    renderCanvas();
    renderInspector();
  });

  window.addEventListener("mousemove", ev => {
    if (panning) {
      panX = panning.origPanX + (ev.clientX - panning.startX);
      panY = panning.origPanY + (ev.clientY - panning.startY);
      applyTransform();
    } else if (draggingNode) {
      const pt = screenToCanvas(ev.clientX, ev.clientY);
      draggingNode.node.pos = {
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

  window.addEventListener("mouseup", ev => {
    if (panning) {
      panning = null;
      canvasShell.classList.remove("is-panning");
    }
    if (draggingNode) {
      draggingNode = null;
    }
    if (linking) {
      const targetPort = ev.target.closest?.(".wf-port-in");
      const targetNodeEl = targetPort || ev.target.closest?.(".wf-node");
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

  canvasShell.addEventListener("wheel", ev => {
    ev.preventDefault();
    const factor = ev.deltaY < 0 ? 1.08 : 0.92;
    const nextZoom = Math.max(0.38, Math.min(1.6, zoom * factor));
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
    try {
      await wfApi("/api/workflow/stop", {run_id: activeRunId});
      setStatus("已发送停止信号，等待当前节点安全收尾…", "warn");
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

  runsSelect.onchange = async () => {
    const rid = runsSelect.value;
    if (!rid) return;
    activeRunId = rid;
    try {
      const res = await wfApi("/api/workflow/run_status?run_id=" + encodeURIComponent(rid));
      currentTrace = res.trace;
      updateRunBadge(currentTrace);
      renderCanvas();
      activeInspTab = "output";
      renderInspector();
      setStatus(`已载入历史运行 ${rid}（状态：${currentTrace.status}，共 ${currentTrace.steps?.length || 0} 步）`);
    } catch (err) {
      setStatus("读取运行记录失败：" + err.message, "bad");
    }
  };

  zoomInBtn.onclick = () => { zoom = Math.min(1.6, zoom * 1.15); applyTransform(); };
  zoomOutBtn.onclick = () => { zoom = Math.max(0.38, zoom / 1.15); applyTransform(); };
  zoomFitBtn.onclick = fitView;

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
    if (!selectedNodeId || !currentWf) return;
    testNodeBtn.disabled = true;
    setStatus(`正在单独试跑节点 ${selectedNodeId}…`);
    try {
      const res = await wfApi("/api/workflow/test_node", {
        workflow: currentWf,
        node_id: selectedNodeId,
        seed_run_id: activeRunId || runsSelect.value || "",
      });
      activeRunId = res.run_id || activeRunId;
      currentTrace = currentTrace || {node_states: {}, node_outputs: {}, steps: []};
      currentTrace.node_states[selectedNodeId] = {
        status: res.ok ? "ok" : "error",
        duration_ms: res.duration_ms || 0,
        branch: res.branch || "out",
        error: res.error || "",
        preview_images: res.preview_images || [],
      };
      if (res.ok) currentTrace.node_outputs[selectedNodeId] = res.outputs || {};
      currentTrace.steps = [
        ...(currentTrace.steps || []).filter(s => s.node_id !== selectedNodeId),
        {
          node_id: selectedNodeId,
          status: res.ok ? "ok" : "error",
          duration_ms: res.duration_ms || 0,
          branch: res.branch || "out",
          logs: res.logs || [],
          outputs: res.outputs || {},
          error: res.error || "",
          preview_images: res.preview_images || [],
        },
      ];
      activeInspTab = "output";
      renderCanvas();
      renderInspector();
      setStatus(
        res.ok
          ? `单节点 ${selectedNodeId} 试跑通过（${Math.round(res.duration_ms || 0)} ms）`
          : `单节点 ${selectedNodeId} 试跑失败：${res.error}`,
        res.ok ? "ok" : "bad"
      );
    } catch (err) {
      setStatus("单节点试跑失败：" + err.message, "bad");
    } finally {
      testNodeBtn.disabled = false;
    }
  };

  async function submitGate(decision) {
    if (!activeRunId) return;
    try {
      await wfApi("/api/workflow/resume_gate", {
        run_id: activeRunId,
        decision,
        guidance: gateGuidance.value.trim(),
      });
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
