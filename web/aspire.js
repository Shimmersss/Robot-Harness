(() => {
  const panel = $("aspire");
  if (!panel) return;

  // --- 新版：通用真机 ASPIRE 进化工作台 ---
  const realRefresh = $("aspire-real-refresh");
  const openModelsBtn = $("aspire-open-models");
  const modelPanel = $("aspire-model-panel");
  const modelSummaryBadge = $("aspire-model-summary-badge");
  const modelListWrap = $("aspire-model-list");
  const modelNewBtn = $("aspire-model-new");
  const modelForm = $("aspire-model-form");
  const modelFormTitle = $("aspire-model-form-title");
  const modelIdInput = $("aspire-model-id");
  const modelNameInput = $("aspire-model-name");
  const modelBaseUrlInput = $("aspire-model-baseurl");
  const modelKeyInput = $("aspire-model-key");
  const modelDetectedSelect = $("aspire-model-detected");
  const modelDetectBtn = $("aspire-model-detect");
  const modelSelectNameInput = $("aspire-model-select-name");
  const modelEffortSelect = $("aspire-model-effort");
  const modelEffortHint = $("aspire-model-effort-hint");
  const modelResetFormBtn = $("aspire-model-reset-form");
  const modelFormMsg = $("aspire-model-form-msg");
  let detectedModelsCache = [];
  let detectedModelEfforts = {};

  const presetsWrap = $("aspire-presets");
  const promptInput = $("aspire-task-prompt");
  const engineSelect = $("aspire-real-engine");
  const armSelect = $("aspire-real-arm");
  const roundsSelect = $("aspire-real-rounds");
  const memCount = $("aspire-mem-count");
  const memForm = $("aspire-mem-form");
  const memInput = $("aspire-mem-input");
  const memMsg = $("aspire-mem-msg");
  const memList = $("aspire-mem-list");
  const btnDryRun = $("aspire-btn-dryrun");
  const btnLive = $("aspire-btn-live");
  const btnAbortThink = $("aspire-btn-abort-think");
  const btnStop = $("aspire-btn-stop");
  const guidanceForm = $("aspire-guidance-form");
  const guidanceInput = $("aspire-guidance-input");
  const guidanceSend = $("aspire-guidance-send");
  const guidanceBadge = $("aspire-guidance-badge");
  const guidancePending = $("aspire-guidance-pending");
  const btnSnapshot = $("aspire-btn-snapshot");
  const btnRaise = $("aspire-btn-raise");
  const btnReturnReady = $("aspire-btn-return-ready");
  const btnReturnLower = $("aspire-btn-return-lower");
  const btnLower = $("aspire-btn-lower");
  const btnGotoLive = $("aspire-btn-goto-live");
  const streamToggle = $("aspire-stream-toggle");
  const realStatus = $("aspire-real-status");
  const realEvents = $("aspire-real-events");
  const snapFrame = $("aspire-snap-frame");
  const snapWristLeft = $("aspire-snap-wrist-left");
  const snapWristRight = $("aspire-snap-wrist-right");
  const snapBadge = $("aspire-snap-badge");
  const snapTelemetry = $("aspire-snap-telemetry");
  // 实时预览会刷新 snapBadge 和 snapTelemetry。静态体检的时序证据单独保留。
  const snapTiming = document.createElement("div");
  snapTiming.id = "aspire-snap-timing";
  snapTiming.hidden = true;
  snapTelemetry.after(snapTiming);
  const calGrid = $("aspire-cal-grid");
  const calForm = $("aspire-cal-form");
  const calReset = $("aspire-cal-reset");
  const calMsg = $("aspire-cal-msg");
  const realRunsSelect = $("aspire-real-runs");
  const realRunMeta = $("aspire-real-run-meta");
  const realTimeline = $("aspire-real-timeline");

  const confirmDialog = $("aspire-confirm-dialog");
  const confirmTitle = $("aspire-confirm-title");
  const confirmDesc = $("aspire-confirm-desc");
  const confirmOk = $("aspire-confirm-ok");
  const confirmCancel = $("aspire-confirm-cancel");
  const confirmChecks = [...confirmDialog.querySelectorAll(".aspire-ck")];

  const lightbox = $("aspire-lightbox");
  const lightboxImg = $("aspire-lightbox-img");
  const lightboxCap = $("aspire-lightbox-cap");
  $("aspire-lightbox-close").onclick = () => lightbox.close();
  lightbox.addEventListener("click", ev => { if (ev.target === lightbox) lightbox.close(); });

  let realOverviewData = null;
  let realPollTimer = null;
  let realRunReq = 0;
  let activePresetId = null;
  let currentJob = null;
  let starting = false;
  let reading = false;
  let connectionState = "";
  let selectedDetail = null;
  const collectFoam = $("aspire-collect-foam");
  const launchNote = $("aspire-launch-note");
  const jobDock = $("aspire-job-dock");
  const stopGroup = $("aspire-stop-group");
  const idleStopSlot = stopGroup.parentNode;
  const collectionStages = {
    rechecking: ["复拍并重算关节", "run"],
    scene_unverified: ["场景未通过复核", "warn"],
    recording: ["启动录制", "run"],
    saving_bag: ["保存录制", "run"],
    checking_data: ["检查数据", "run"],
    verifying: ["模型终验入盒结果", "run"],
    exporting: ["导出训练数据", "run"],
    collected: ["采集完成", "ok"],
    quarantined: ["数据已隔离", "bad"],
    needs_review: ["待人工复核", "warn"],
    task_failed: ["任务未成功", "bad"],
    collection_error: ["采集异常", "bad"],
  };
  const singleAttempt = "采用参数化入盒策略，启录前复拍并重算关节。只执行一次，失败不重抓。模型用于终验，通过后导出 VLA 数据。";
  const isCollection = job => job?.collect_foam === true || Object.hasOwn(collectionStages, job?.stage);

  function canCollect() {
    return realOverviewData?.capabilities?.foam_collection === true && engineSelect.value === "l2";
  }

  function updateLaunch() {
    const busy = starting || reading || currentJob?.status === "running";
    const robot = Boolean(realOverviewData?.robot?.configured);
    const model = Boolean(realOverviewData?.model?.ready);
    const available = realOverviewData?.capabilities?.foam_collection === true;
    $("aspire-collect-box").hidden = !available;
    if (!canCollect()) collectFoam.checked = false;
    collectFoam.disabled = !canCollect() || busy;
    const activeCollection = currentJob?.status === "running" && isCollection(currentJob);
    const single = collectFoam.checked || activeCollection;
    roundsSelect.hidden = single;
    $("aspire-collect-once").hidden = !single;
    engineSelect.querySelector('[value="l2"]').textContent = single ? "L2 · 参数化入盒" : "L2 · 自主规划";
    $("aspire-collect-info").textContent = canCollect()
      ? "仅支持单块橙色泡棉入盒。" + (single ? singleAttempt : "单次执行，失败不重抓。") + "预演不录制。"
      : "L1 不支持自动录制入盒任务。请先选择 L2 自主规划。";
    $("aspire-char-count").textContent = promptInput.value.length + " / 1500";
    const missing = !promptInput.value.trim();
    const parameterized = canCollect() && collectFoam.checked;
    const blocked = busy || missing || !robot;
    btnDryRun.disabled = blocked || (!parameterized && !model);
    btnLive.disabled = blocked || !model;
    for (const button of [btnSnapshot, btnRaise, btnReturnReady, btnReturnLower, btnLower]) {
      if (button) button.disabled = busy || !robot;
    }
    launchNote.textContent = !realOverviewData ? "等待读取配置" : starting ? "正在提交任务…"
      : activeCollection ? "当前任务使用单次入盒策略。此处编辑下一份草稿，不影响正在进行的任务。"
      : reading ? "正在读取现场数据…" : busy ? "任务进行中。修改草稿不会影响当前轮。"
      : !robot ? "请先在设备现场配置下位机连接。"
      : parameterized ? (missing ? "输入指令或选择示例。" : "") + "预演无需模型，真机采集仍需终验模型。"
      : !model ? "请先在模型设置中选择可用的模型。"
      : missing ? "输入指令或选择示例。预演不发运动指令。"
      : "预演仅采图和规划。真机执行将重新查看现场，需人工确认。";
  }

  function editDraft(clearCollection = false) {
    activePresetId = null;
    if (clearCollection) collectFoam.checked = false;
    for (const button of presetsWrap.children) button.setAttribute("aria-pressed", "false");
    updateLaunch();
  }

  function showDraft() {
    setAspireView("bench");
    promptInput.focus({preventScroll: true});
    promptInput.scrollIntoView({block:"center"});
  }

  let undoDraft = null;
  const restoreDraft = document.createElement("button");
  restoreDraft.type = "button";
  restoreDraft.className = "text-link";
  restoreDraft.hidden = true;
  restoreDraft.textContent = "恢复原草稿";
  $("aspire-input-hint").after(restoreDraft);
  function keepDraft(next) {
    if (!promptInput.value.trim() || promptInput.value === next) return;
    undoDraft = {text:promptInput.value, arm:armSelect.value, engine:engineSelect.value, rounds:roundsSelect.value};
    restoreDraft.hidden = false;
  }
  restoreDraft.onclick = () => {
    if (!undoDraft) return;
    promptInput.value = undoDraft.text;
    armSelect.value = undoDraft.arm;
    engineSelect.value = undoDraft.engine;
    roundsSelect.value = undoDraft.rounds;
    undoDraft = null;
    restoreDraft.hidden = true;
    editDraft(true);
    promptInput.focus();
  };
  window.fillAspireTask = (prompt, arm = "auto") => {
    if (typeof prompt !== "string" || !prompt.trim() || prompt.length > promptInput.maxLength ||
        !["auto", "left", "right"].includes(arm)) return false;
    keepDraft(prompt);
    promptInput.value = prompt;
    armSelect.value = arm;
    editDraft(true);
    showDraft();
    return true;
  };
  window.openAspireRecords = (runId = null) => {
    setAspireView("bench");
    $("aspire-task-review").focus({preventScroll:true});
    $("aspire-task-review").scrollIntoView({block:"start"});
    if (runId) loadRealOverview(runId);
  };
  $("aspire-reuse-task").onclick = () => {
    const d = selectedDetail;
    if (!d?.task_prompt) return;
    applyHistoryItem({text:d.task_prompt, engine:d.engine, arm:d.arm || d.arm_preference, max_rounds:d.max_rounds});
    showDraft();
  };
  $("aspire-show-sensors").onclick = ev => {
    const box = $("aspire-sensors");
    box.hidden = !box.hidden;
    ev.currentTarget.setAttribute("aria-expanded", String(!box.hidden));
  };
  engineSelect.addEventListener("change", updateLaunch);
  collectFoam.addEventListener("change", updateLaunch);

  function renderConnection(state = connectionState) {
    connectionState = state;
    const r = realOverviewData?.robot || {};
    const live = state === "connected";
    const label = {connected:"现场流在线", connecting:"正在连接", offline:"现场流离线",
      unconfigured:"未配置", paused:"预览已暂停", error:"状态读取失败"};
    $("aspire-kpi-robot").textContent = label[state] || (r.configured ? "已配置，待连接" : "等待现场反馈");
    $("aspire-kpi-robot-meta").textContent = r.configured
      ? [r.target || "SSH 已配置", r.interface].filter(Boolean).join(" · ")
      : "未配置下位机 SSH";
    setDot("aspire-dot-robot", live ? "ok" : ["offline","error"].includes(state) ? "bad" : "warn");
  }

  function renderProgress(job) {
    const running = job.status === "running";
    const collecting = isCollection(job);
    if (running && stopGroup.parentNode !== jobDock) jobDock.append(stopGroup);
    if (!running && stopGroup.parentNode !== idleStopSlot) idleStopSlot.append(stopGroup);
    jobDock.hidden = !running;
    const track = $("aspire-job-track");
    track.hidden = !running || (!collecting && job.kind !== "aspire_loop");
    const stopNote = $("aspire-stop-note");
    stopNote.hidden = !running;
    stopNote.textContent = (collecting ? "本次按单条策略执行，不支持追加模型引导或自动重抓。" : "")
      + "软件停止需等待当前阶段收尾，现场急停仍由操作员负责。";
    guidanceForm.hidden = !running || collecting || job.kind !== "aspire_loop";
    if (!running) return;
    const name = job.dry_run ? "规划预演" : collecting ? "单次采集" : job.kind === "aspire_loop" ? "真机任务" : "现场操作";
    $("aspire-active-title").textContent = name + " · " + jobStageLabel(job);
    const stages = [["采图","capturing"],["规划","planning","thinking","continuing","compile_retry"]];
    if (collecting && !job.dry_run) {
      stages.push(["复拍","rechecking","scene_unverified"], ["录制","recording","executing"],
        ["验收","saving_bag","checking_data","verifying","needs_review","quarantined","task_failed","collection_error"],
        ["导出","exporting","collected"]);
    } else if (!job.dry_run) {
      stages.push(["执行","executing"],["验收","evaluating","collection"]);
    }
    const active = stages.findIndex(([, ...keys]) => keys.includes(job.stage));
    track.replaceChildren(...stages.map(([text],i)=>{
      const node = document.createElement("span");
      node.textContent = text;
      if (i === active) node.setAttribute("aria-current","step");
      return node;
    }));
  }
  let pendingConfirmAction = null;

  // ---------------------------------------------------------------------------
  // 丝滑流式思考面板：按字节偏移增量拉取完整思考 / 正文，逐帧匀速吐字，可回看全部历史
  // ---------------------------------------------------------------------------
  const THINKING_STAGES = new Set(["thinking", "continuing", "compile_retry"]);
  const streamPanels = new Map();
  let streamApiMissing = false;
  let streamTimer = null;
  let streamPollActive = false;
  let animFrame = 0;
  const numFmt = n => Number(n || 0).toLocaleString("zh-CN");

  function kickStreamAnim() {
    if (!animFrame) animFrame = requestAnimationFrame(streamAnimTick);
  }

  function streamAnimTick() {
    animFrame = 0;
    let more = false;
    for (const p of streamPanels.values()) more = p.step() || more;
    if (more) kickStreamAnim();
  }

  function createThinkStream(runId, round) {
    const el = document.createElement("div");
    el.className = "aspire-think";
    el.innerHTML = `
      <div class="aspire-think-head">
        <span class="aspire-think-pulse" aria-hidden="true"></span>
        <strong>思考过程</strong>
        <span class="aspire-think-stats"></span>
        <span class="aspire-think-spacer"></span>
        <button type="button" class="aspire-think-btn" data-act="follow" hidden>↓ 跟随最新</button>
        <button type="button" class="aspire-think-btn" data-act="expand">展开</button>
        <button type="button" class="aspire-think-btn" data-act="copy">复制全文</button>
      </div>
      <div class="aspire-think-pane" data-pane="r"><span class="aspire-think-text"></span><span class="aspire-think-caret" aria-hidden="true"></span></div>
      <div class="aspire-think-sub" hidden>正文输出（JSON 决策 + 策略代码）</div>
      <div class="aspire-think-pane aspire-think-code" data-pane="c" hidden><span class="aspire-think-text"></span><span class="aspire-think-caret" aria-hidden="true"></span></div>`;
    const mkPane = key => {
      const box = el.querySelector(`[data-pane="${key}"]`);
      const node = document.createTextNode("");
      box.querySelector(".aspire-think-text").append(node);
      const pane = {box, node, pending: "", follow: true, len: 0};
      box.addEventListener("scroll", () => {
        const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 48;
        pane.follow = atBottom;
        if (key === "r") followBtn.hidden = atBottom || !p.live;
      }, {passive: true});
      return pane;
    };
    const statsEl = el.querySelector(".aspire-think-stats");
    const followBtn = el.querySelector('[data-act="follow"]');
    const expandBtn = el.querySelector('[data-act="expand"]');
    const copyBtn = el.querySelector('[data-act="copy"]');
    const subEl = el.querySelector(".aspire-think-sub");
    const panes = {r: null, c: null};

    const p = {
      el, runId, round, live: false, stage: "", rOff: 0, cOff: 0, busy: false, loadedOnce: false,
      fallback: false, liveChars: null,
      setLive(r) {
        this.live = Boolean(r && r.in_progress);
        this.stage = r?.live_stage || "";
        el.dataset.live = this.live ? "true" : "false";
        el.dataset.stage = this.stage;
        if (r && r.in_progress) this.liveChars = [r.live_reasoning_chars, r.live_content_chars, r.live_segment, r.live_max_segments];
        if (!this.live) followBtn.hidden = true;
        // 旧服务或旧运行记录没有全文流时，退回到「最近 1200 字片段」
        if (this.live && (streamApiMissing || !r?.stream_available) && r?.live_reasoning_tail) {
          this.fallback = true;
          panes.r.pending = "";
          panes.r.node.data = r.live_reasoning_tail;
          panes.r.len = r.live_reasoning_tail.length;
          if (panes.r.follow) panes.r.box.scrollTop = panes.r.box.scrollHeight;
        }
        this.renderStats();
        if (this.live) ensureStreamPolling();
      },
      renderStats() {
        const parts = [];
        if (this.live) parts.push(liveStageLabel(this.stage));
        const lc = this.liveChars;
        const rc = this.live && lc && lc[0] != null ? lc[0] : panes.r.len;
        const cc = this.live && lc && lc[1] != null ? lc[1] : panes.c.len;
        parts.push(`思考 ${numFmt(rc)} 字`);
        if (cc) parts.push(`正文 ${numFmt(cc)} 字`);
        if (this.live && lc && lc[2]) parts.push(`第 ${lc[2]}/${lc[3] || 5} 段`);
        if (this.fallback) parts.push("仅显示最近片段");
        statsEl.textContent = parts.join(" · ");
        if (!panes.r.len && !panes.r.pending && this.live) {
          panes.r.box.dataset.empty = this.stage === "capturing" ? "正在采图，模型马上开始思考…" : "等待模型输出…";
        } else {
          delete panes.r.box.dataset.empty;
        }
      },
      feed(key, text, instant) {
        if (!text && !(instant && panes[key].pending)) return;
        const pane = panes[key];
        if (key === "c") { pane.box.hidden = false; subEl.hidden = false; }
        if (instant || document.hidden) {
          pane.node.appendData(pane.pending + text);
          pane.len += pane.pending.length + text.length;
          pane.pending = "";
          if (pane.follow) pane.box.scrollTop = pane.box.scrollHeight;
        } else {
          pane.pending += text;
          kickStreamAnim();
        }
      },
      flush() {
        for (const key of ["r", "c"]) {
          const pane = panes[key];
          if (pane.pending) this.feed(key, "", true);
        }
        this.renderStats();
      },
      step() {
        let more = false;
        for (const pane of [panes.r, panes.c]) {
          if (!pane.pending) continue;
          // 约 18 帧（≈0.3 s，与拉取间隔相当）匀速吐完积压文本，积压过多时直接追平
          let n = pane.pending.length > 6000 ? pane.pending.length : Math.max(1, Math.ceil(pane.pending.length / 18));
          const code = pane.pending.charCodeAt(n - 1);
          if (code >= 0xd800 && code <= 0xdbff) n += 1;
          pane.node.appendData(pane.pending.slice(0, n));
          pane.pending = pane.pending.slice(n);
          pane.len += n;
          if (pane.follow) pane.box.scrollTop = pane.box.scrollHeight;
          if (pane.pending) more = true;
        }
        this.renderStats();
        return more;
      },
      async pull(all = false) {
        if (this.busy || streamApiMissing) return;
        this.busy = true;
        try {
          for (let guard = 0; guard < 60; guard += 1) {
            const d = await api("/api/aspire/real/stream?" + new URLSearchParams({
              id: this.runId, round: String(this.round), r: String(this.rOff), c: String(this.cOff),
            }));
            if (d.available === false && !this.live) {
              panes.r.box.dataset.empty = "该轮没有保存完整思考过程（早于全文流功能的运行记录）。";
              break;
            }
            if (d.r_size < this.rOff || d.c_size < this.cOff) {
              // 文件被重写（极少见）：清空后从头重新拉取，避免新旧内容拼在一起
              for (const pane of [panes.r, panes.c]) { pane.node.data = ""; pane.pending = ""; pane.len = 0; }
              this.rOff = 0;
              this.cOff = 0;
              this.loadedOnce = false;
              continue;
            }
            const instant = !this.loadedOnce || !this.live || d.more;
            if (d.reasoning && this.fallback) {
              this.fallback = false;
              panes.r.node.data = "";
              panes.r.len = 0;
            }
            this.feed("r", d.reasoning, instant);
            this.feed("c", d.content, instant);
            this.rOff = d.r_off;
            this.cOff = d.c_off;
            this.loadedOnce = true;
            if (!d.more || (!all && guard > 3)) break;
          }
        } catch (err) {
          if (!this.loadedOnce) streamApiMissing = true;
        } finally {
          this.busy = false;
          this.renderStats();
        }
      },
      fullText() {
        const r = panes.r.node.data + panes.r.pending;
        const c = panes.c.node.data + panes.c.pending;
        return c ? `${r}\n\n===== 正文输出 =====\n${c}` : r;
      },
    };
    panes.r = mkPane("r");
    panes.c = mkPane("c");
    followBtn.onclick = () => {
      panes.r.follow = true;
      panes.r.box.scrollTop = panes.r.box.scrollHeight;
      followBtn.hidden = true;
    };
    expandBtn.onclick = () => {
      const on = el.classList.toggle("is-expanded");
      expandBtn.textContent = on ? "收起" : "展开";
      if (panes.r.follow) panes.r.box.scrollTop = panes.r.box.scrollHeight;
    };
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(p.fullText());
        copyBtn.textContent = "已复制";
      } catch (err) {
        copyBtn.textContent = "复制失败";
      }
      setTimeout(() => { copyBtn.textContent = "复制全文"; }, 1400);
    };
    return p;
  }

  // 页面在后台时浏览器会暂停动画帧：回到前台立即把积压文字一次追平，再继续匀速吐字
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    for (const p of streamPanels.values()) p.flush();
    if (streamPollActive) {
      clearTimeout(streamTimer);
      streamTimer = setTimeout(streamPollTick, 0);
    }
  });

  function getThinkStream(runId, round) {
    const key = `${runId}#${round}`;
    let p = streamPanels.get(key);
    if (!p) {
      p = createThinkStream(runId, round);
      streamPanels.set(key, p);
    }
    return p;
  }

  function ensureStreamPolling() {
    if (streamPollActive || streamApiMissing) return;
    streamPollActive = true;
    clearTimeout(streamTimer);
    streamTimer = setTimeout(streamPollTick, 0);
  }

  async function streamPollTick() {
    const live = [...streamPanels.values()].filter(p => p.live && !p.fallback && p.runId === realRunsSelect.value);
    if (!live.length || streamApiMissing) {
      streamPollActive = false;
      return;
    }
    await Promise.all(live.map(p => p.pull()));
    const fast = live.some(p => THINKING_STAGES.has(p.stage)) && !document.hidden;
    streamTimer = setTimeout(streamPollTick, fast ? 260 : 1200);
  }

  // 把某轮的思考面板挂到卡片上：进行中直接展开实时流；已结束折叠，展开时一次性加载全文
  function attachThinkPanel(card, anchor, runId, r) {
    const live = Boolean(r.in_progress);
    if (!live && !r.stream_available && !streamPanels.has(`${runId}#${r.round}`)) return;
    const p = getThinkStream(runId, r.round);
    const wasLive = p.live;
    p.setLive(r);
    if (live) {
      anchor.insertAdjacentElement("afterend", p.el);
      if (!p.loadedOnce) p.pull(true);
      return;
    }
    const det = document.createElement("details");
    det.className = "aspire-think-archive";
    const sum = document.createElement("summary");
    sum.textContent = "查看本轮完整思考过程与正文输出";
    det.append(sum, p.el);
    det.open = wasLive || Boolean(p.archiveOpen);
    det.addEventListener("toggle", () => {
      p.archiveOpen = det.open;
      if (det.open) p.pull(true);
    });
    anchor.insertAdjacentElement("afterend", det);
    if (det.open) p.pull(true);
  }

  function openLightbox(src, caption, rot180 = false) {
    lightboxImg.src = src;
    lightboxImg.classList.toggle("rot180", Boolean(rot180));
    lightboxCap.textContent = caption || "";
    lightbox.showModal();
  }

  function setDot(id, state) {
    const el = $(id);
    if (el) el.dataset.state = state;
  }

  function openConfirm(title, desc, onConfirm) {
    confirmTitle.textContent = title;
    confirmDesc.textContent = desc;
    confirmChecks.forEach(cb => { cb.checked = false; });
    confirmOk.disabled = true;
    pendingConfirmAction = onConfirm;
    confirmDialog.showModal();
  }

  confirmChecks.forEach(cb => {
    cb.onchange = () => {
      confirmOk.disabled = !confirmChecks.every(item => item.checked);
    };
  });
  confirmCancel.onclick = () => {
    pendingConfirmAction = null;
    confirmDialog.close();
  };
  confirmOk.onclick = async () => {
    const fn = pendingConfirmAction;
    pendingConfirmAction = null;
    confirmDialog.close();
    if (fn) await fn();
  };

  function renderPresets(presets) {
    const list = [...presets];
    if (!list.some(p => p.id === "block_in_box")) {
      list.unshift({id:"block_in_box",title:"泡棉入盒",prompt:"把桌上的一块橙色泡棉方块放进敞口纸盒，确认松手后方块留在盒内。"});
    }
    list.sort((a,b) => Number(b.id === "block_in_box") - Number(a.id === "block_in_box"));
    const titles = {block_in_box:"泡棉入盒",fold_clothes:"双臂叠衣",custom_pick_place:"整理物品"};
    presetsWrap.replaceChildren(...list.map(p => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "aspire-preset";
      btn.setAttribute("aria-pressed", String(p.id === activePresetId));

      btn.textContent = titles[p.id] || p.title;
      btn.title = "填入示例指令 · " + (p.summary || p.prompt);
      btn.onclick = () => {
        keepDraft(p.prompt);
        collectFoam.checked = false;
        activePresetId = p.id;
        promptInput.value = p.prompt;
        armSelect.value = p.default_arm || "auto";
        applyPresetRounds(p);
        [...presetsWrap.children].forEach(c => c.setAttribute("aria-pressed", "false"));
        btn.setAttribute("aria-pressed", "true");
        updateLaunch();
        promptInput.focus();
      };
      return btn;
    }));
  }

  function applyPresetRounds(def) {
    if ([...roundsSelect.options].some(o => Number(o.value) === Number(def.default_max_rounds))) {
      roundsSelect.value = String(def.default_max_rounds || 3);
    }
  }

  function arrivalStreams(timing) {
    const selected = timing?.partial || timing;
    return selected?.proxy_streams ?? Object.keys(selected?.streams || {})
      .filter(key => selected.streams[key]?.source === "time_of_arrival");
  }

  function renderSnapshotTiming(snap) {
    const timing = snap?.camera_timing;
    snapTiming.hidden = !timing;
    snapTiming.replaceChildren();
    if (!timing) return;
    const ms = n => Number.isFinite(n) ? `${n.toFixed(1)} ms` : "未知";
    const badge = document.createElement("span");
    badge.className = "aspire-badge";
    const selected = timing.partial || timing;
    const proxies = arrivalStreams(timing);
    const names = {head: "头部彩色", depth: "头部深度", left: "物理左腕", right: "物理右腕"};
    badge.dataset.tone = timing.ok && !proxies.length ? "ok" : "warn";
    badge.textContent = !timing.ok ? "体检帧未同步" : proxies.length ? "体检帧按到达时间配对" : "体检帧已同步";
    snapTiming.append(badge, " " + snap.captured_at);

    const notes = [];
    if (proxies.length) notes.push("仅预览/采集，动作复核仍需原始时间正常");
    const clock = selected.clock || timing.clock;
    if (clock?.source === "xmlrpc_date" && Number.isFinite(clock.offset_s) && Number.isFinite(clock.uncertainty_s)) {
      const offset = (clock.offset_s * 1000).toFixed(1);
      notes.push(`上位机钟差 ${clock.offset_s >= 0 ? "+" : ""}${offset} ± ${ms(clock.uncertainty_s * 1000)}，已换算`);
    } else if (clock?.source === "raw") {
      notes.push("未独立测得主机钟差，使用原时间");
    }
    if (Number.isFinite(selected.skew_ms)) {
      notes.push((timing.partial ? "已配对部分时差 " : "帧间时差 ") + ms(selected.skew_ms));
    }
    if (Number.isFinite(timing.joint_offset_ms)) {
      notes.push("关节相对头图 " + ms(timing.joint_offset_ms));
    } else if (snap.has_rgb && !snap.has_sensors) {
      notes.push("本次没有与头图配对的关节反馈");
    }
    if (!timing.ok && timing.reason) {
      notes.push(timing.reason.replace(/\b(head|depth|left|right)\b/g, key => names[key]));
    }
    if (!snap.has_rgb || !snap.has_depth) notes.push("本次未更新桌高");
    for (const [key, name] of Object.entries(names)) {
      const stream = selected.streams?.[key] || timing.streams?.[key];
      if (proxies.includes(key)) {
        notes.push(`${name}原帧龄 ${ms(stream?.raw_age_ms)}，按驱动到达时间计算为 ${ms(stream?.age_ms)}`);
      } else if (stream?.reason && Number.isFinite(stream.raw_age_ms)) {
        notes.push(`${name}原帧龄 ${ms(stream.raw_age_ms)}`);
      }
      if (!timing.ok && stream?.reason && !timing.reason?.includes(stream.reason)) {
        notes.push(`${name} ${stream.reason}`);
      }
    }
    if (notes.length) {
      const detail = document.createElement("p");
      detail.textContent = notes.join(" · ");
      snapTiming.append(detail);
    }
  }

  function renderSnapshot(snap) {
    renderSnapshotTiming(snap);
    if (!snap) {
      liveCamState.clear();
      for (const box of [snapFrame, snapWristLeft, snapWristRight]) box?.replaceChildren("暂无快照");
      snapBadge.textContent = "未采集";
      snapBadge.dataset.tone = "";
      snapTelemetry.textContent = "尚未收到现场数据。可通过只读采图检查关节与相机反馈。";
      return;
    }
    if (snap.has_rgb === false) snap = {...snap, image_url: null};
    // 清除尚未加载完成的实时图引用，避免旧请求在快照后恢复上次画面。
    liveCamState.clear();
    const faults = snap.motor_faults || [];
    const received = snap.has_sensors !== false && Array.isArray(snap.motor_faults);
    const ok = snap.ok && snap.image_url && received && faults.length === 0;
    snapBadge.textContent = "快照 · " + (snap.captured_at || "时间未知");
    snapBadge.dataset.tone = ok ? "ok" : received && faults.length ? "bad" : "warn";

    function fillCamBox(box, url, tagText, emptyText, titleText) {
      const tag = document.createElement("span");
      tag.className = "aspire-snap-tag";
      tag.textContent = tagText;
      if (url) {
        const img = document.createElement("img");
        img.src = url;
        img.alt = titleText;
        img.onclick = () => openLightbox(url, titleText + " · " + snap.captured_at);
        box.replaceChildren(img, tag);
      } else {
        const msg = document.createElement("span");
        msg.textContent = emptyText;
        box.replaceChildren(tag, msg);
      }
    }

    fillCamBox(snapFrame, snap.image_url, "头部主视角", "无头部画面", "最新头部转正主视角");
    if (snapWristLeft) {
      const [left] = wristNames();
      fillCamBox(snapWristLeft, snap.wrist_left_url, left, "未收到" + left + "画面", left + "快照");
    }
    if (snapWristRight) {
      const [, right] = wristNames();
      fillCamBox(snapWristRight, snap.wrist_right_url, right, "未收到" + right + "画面", right + "快照");
    }
    const fmt = arr => Array.isArray(arr) ? "[" + arr.map(v => Number(v).toFixed(2)).join(", ") + "]" : "—";
    snapTelemetry.textContent =
      `快照电机反馈 ${!received ? "缺失" : faults.length ? JSON.stringify(faults) : "未报故障"} · ` +
      `左臂(rad)：${fmt(snap.left_arm_q)} · 右臂(rad)：${fmt(snap.right_arm_q)}`;
  }

  // live_table_z_m 是后端缓存。仅本次只读请求的明确观测可标为本次实测。
  function renderTable(cam, snap, requested) {
    const obs = snap?.table_observation;
    const errors = Array.isArray(snap?.sensor_errors)
      ? snap.sensor_errors.filter(s => typeof s === "string" && s.trim()) : [];
    const measured = Number.isFinite(obs?.measured_table_z_m) ? obs.measured_table_z_m : obs?.table_z_m;
    const accepted = obs?.live_measured === true && !obs.drift_rejected && Number.isFinite(measured)
      && snap.has_depth !== false && snap.has_rgb !== false;
    const current = requested && accepted;
    const cached = Number.isFinite(cam.live_table_z_m);
    const source = current ? "本次实测" : cached ? "上次有效" :
      Number.isFinite(cam.table_z_base_m) ? "标定参考" : "暂无测量";
    const z = current ? measured : cached ? cam.live_table_z_m : cam.table_z_base_m;
    const when = current ? snap.captured_at : cached ? cam.live_table_measured_at : null;
    const mm = meters => (meters * 1000).toFixed(1) + " mm";
    const signed = n => (n > 0 ? "+" : "") + n.toFixed(1) + " mm";
    const value = Number.isFinite(z) ? mm(z) : "暂无测量";
    const meta = Number.isFinite(z) ? [source, "机身系"] : [];
    if (when) meta.push(String(when).slice(0, 19).replace("T", " "));
    if (!cam.ready) meta.push("缺少头部外参");
    $("aspire-kpi-cal").textContent = value;
    $("aspire-kpi-cal-meta").textContent = meta.join(" · ");
    setDot("aspire-dot-cal", "warn");

    const notes = [];
    const rejected = (requested || Boolean(obs)) && !accepted;
    if (rejected) {
      const text = [obs ? "本次桌高未采用" : "未收到本次桌高判定"];
      // 拒绝时 table_z_m 可能只是后端沿用值，不把它当作测量结果。
      if (Number.isFinite(obs?.measured_table_z_m)) text.push("测得 " + mm(obs.measured_table_z_m));
      if (Number.isFinite(obs?.delta_mm)) text.push("偏差 " + signed(obs.delta_mm));
      if (obs?.reason) text.push(obs.reason);
      notes.push(text.join(" · "));
    }
    notes.push(...errors);
    if (notes.length) {
      notes.push(obs?.drift_rejected ? "请核对桌面、机身与相机位置后重新采图。" : "请核对现场画面与传感器反馈后重试。");
      if (snapBadge.dataset.tone === "ok") snapBadge.dataset.tone = "warn";
    }
    const hint = $("aspire-table-note");
    hint.hidden = !notes.length;
    hint.textContent = [...new Set(notes)].join(" ");
    const details = [value];
    const std = current ? null : cached ? cam.live_table_std_mm : cam.table_std_mm;
    if (Number.isFinite(std)) details.push("标准差 " + std.toFixed(2) + " mm");
    const delta = current ? obs.delta_mm : cached ? cam.live_table_delta_mm : null;
    if (Number.isFinite(delta)) details.push("相对标定 " + signed(delta));
    return {source, value: details.join(" · "), rejected, sensorError: errors.length > 0};
  }

  // 标定文件就绪只说明存在参考值。只有当前体检有明确有效的测量证据才更新指示灯。
  function renderCalibrationKpi(cal) {
    setDot("aspire-dot-cal", cal.camera?.ready ? "ok" : "warn");
  }

  function renderCalibration(cal, snap = null, requested = false) {
    if (cal && realOverviewData) realOverviewData.calibration = cal;
    const cam = cal?.camera || {};
    const hand = cal?.hand || {};
    const table = renderTable(cam, snap, requested);
    if (!cal) {
      calGrid.replaceChildren();
      return table;
    }
    const items = [
      ["头部相机外参 & 深度尺度", cam.ready ? `depth_scale=${Number(cam.depth_scale || 1).toFixed(4)} · 俯仰 ${Number(cam.pitch_down_deg || 0).toFixed(1)}°` : "未标定"],
      ["桌面高度 · " + table.source, table.value],
      ["左右手三指捏合中心 (local)", `L=${JSON.stringify(hand.left_pinch_local)} · R=${JSON.stringify(hand.right_pinch_local)}`],
      ["抓取高度 & 视线面心补偿", `grasp_z=+${(Number(hand.grasp_z_above_table_m || 0.015) * 100).toFixed(1)} cm · ray=+${(Number(hand.surface_ray_offset_m || 0.026) * 100).toFixed(1)} cm`],
    ];
    calGrid.replaceChildren(...items.map(([k, v]) => {
      const box = document.createElement("div");
      box.className = "aspire-cal-box";
      const s = document.createElement("strong");
      s.textContent = k;
      const t = document.createElement("span");
      t.textContent = v;
      box.append(s, t);
      return box;
    }));
    return table;
  }

  function renderRealJob(job) {
    if (!job) return;
    currentJob = job;
    renderProgress(job);
    const running = job.status === "running";
    const collecting = isCollection(job);
    updateLaunch();
    btnStop.disabled = !running;
    btnStop.lastChild.textContent = running && collecting ? " 请求停止" : " 本轮后停止";
    const isMotionStage = job.stage === "executing" || job.stage === "calibrating";
    if (btnAbortThink) {
      const canAbortNow = running && job.kind === "aspire_loop" && !isMotionStage && !collecting;
      btnAbortThink.hidden = running && collecting;
      btnAbortThink.disabled = !canAbortNow;
      btnAbortThink.title = isMotionStage
        ? "机械臂正在运动，请用「本轮后停止」等待本轮收尾"
        : "仅在模型思考/采图等机械臂静止阶段可用，立即断流中止当前任务";
    }
    const canGuide = running && !collecting && job.kind === "aspire_loop";
    if (guidanceInput) guidanceInput.disabled = !canGuide;
    if (guidanceSend) guidanceSend.disabled = !canGuide;
    if (guidanceBadge) {
      const pendingList = Array.isArray(job.pending_guidance) ? job.pending_guidance : [];
      if (!canGuide) {
        guidanceBadge.textContent = "任务运行中可用";
        guidanceBadge.dataset.tone = "";
      } else if (pendingList.length) {
        guidanceBadge.textContent = `已排队 ${pendingList.length} 条（待下次思考注入）`;
        guidanceBadge.dataset.tone = "ok";
      } else {
        guidanceBadge.textContent = "可随时注入引导";
        guidanceBadge.dataset.tone = "warn";
      }
      if (guidancePending) {
        guidancePending.textContent = pendingList.length
          ? "待下次思考生效：" + pendingList.map(g => `[${g.time || ""}] ${g.text}`).join(" ； ")
          : (canGuide ? "提示：当前轮执行或思考期间提交的引导，会在模型下一次思考（下一轮或沙盒重试）时以最高优先级注入。" : "");
      }
    }

    const finalStage = collectionStages[job.status] || collectionStages[job.stage];
    const outcome = finalStage && finalStage[1] !== "run" ? finalStage : null;
    const mapLabel = {
      idle: ["待命", ""],
      running: [jobStageLabel(job) + (job.max_rounds && !collecting ? ` · 第 ${job.round || 1} / ${job.max_rounds} 轮` : ""), "run"],
      finished: outcome || ["最近任务已结束", collecting ? "warn" : "ok"],
      failed: outcome && outcome[1] !== "ok" ? outcome : ["最近任务异常中止", "bad"],
    }[job.status] || outcome || [job.status, "warn"];

    $("aspire-kpi-job").textContent = mapLabel[0];
    $("aspire-kpi-job-meta").textContent = job.run_id || (running ? "正在准备" : "暂无运行中的任务");
    setDot("aspire-dot-job", mapLabel[1]);
    realStatus.textContent = job.message || "";

    const evs = job.events || [];
    realEvents.hidden = evs.length === 0;
    const evSig = evs.length + "|" + (evs.length ? JSON.stringify(evs[evs.length - 1]) : "");
    if (evs.length && evSig !== lastEventsSig) {
      lastEventsSig = evSig;
      const stick = realEvents.scrollHeight - realEvents.scrollTop - realEvents.clientHeight < 40;
      realEvents.replaceChildren(...evs.map(e => {
        const line = document.createElement("div");
        const stageName = collectionStages[e.stage]?.[0] || String(e.stage || "info").toUpperCase();
        line.textContent = `[${e.time || "--:--:--"}] [${stageName}] ${e.message || ""}`;
        return line;
      }));
      if (stick) realEvents.scrollTop = realEvents.scrollHeight;
    }
  }

  let lastEventsSig = "";

  function statusTone(st) {
    if (st === "geometry_observation") return ["静态复核，未下发动作", ""];
    if (st === "done_verified_by_model" || st === "done") return ["模型视觉终验 DONE", "ok"];
    if (st === "dry_run_completed") return ["Dry-Run 预演完成", "ok"];
    if (st === "stopped_by_user") return ["用户安全中止", "warn"];
    if (st === "plan_rejected") return ["轨迹未通过检查", "bad"];
    if (st === "calibration_rejected") return ["重标定未过验收门禁（已保留旧外参）", "bad"];
    if (st === "head_pose_drift_blocked") return ["头部偏转拦截运动", "bad"];
    if (st === "interrupted") return ["服务重启 / 异常中断", "bad"];
    if (st === "failed") return ["执行失败", "bad"];
    if (st === "running") return ["运行中", "warn"];
    if (Object.hasOwn(collectionStages, st)) return collectionStages[st];
    return [st || "已结束", ""];
  }

  let lastRenderedRunKey = "";
  const seenRoundCards = new Set();
  let lastRenderedStructSig = "";
  let activeTrackingRunId = null;

  function jobStageLabel(job) {
    if (isCollection(job) && THINKING_STAGES.has(job.stage)) return "计算入盒参数";
    return liveStageLabel(job.stage);
  }

  function liveStageLabel(st) {
    if (Object.hasOwn(collectionStages, st)) return collectionStages[st][0];
    return {
      capturing: "采图中",
      planning: "规划中",
      thinking: "深度思考中",
      continuing: "自动续想中",
      compile_retry: "沙盒反思改代码中",
      executing: "真机执行中",
      calibrating: "双臂标定中",
    }[st] || "进行中";
  }

  function renderRoundEvidence(card, round) {
    const surface = round.work_surface;
    const recording = round.collection;
    if (!surface && !recording) return;
    const evidence = document.createElement("div");
    evidence.className = "task-evidence";
    function row(label, value, tone = "") {
      const item = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = label;
      const body = document.createElement("span");
      body.textContent = value;
      body.dataset.tone = tone;
      item.append(title, body);
      evidence.append(item);
    }
    if (surface) {
      const dims = values => Array.isArray(values) && values.length && values.every(Number.isFinite)
        ? values.map(v=>v.toFixed(1)).join(" × ") + " mm" : "未测得";
      const mm = value => Number.isFinite(value) ? value.toFixed(1) + " mm" : "未测得";
      const marks = [
        surface.available ? "有工作面" : "工作面不足",
        surface.local_pair ? "已局部配对" : "未局部配对",
        surface.base_hint ? "有机身坐标提示" : "无机身坐标提示",
      ];
      row("场景核对", marks.join(" · "), surface.available && surface.local_pair ? "" : "warn");
      row("实测尺寸", "块高 " + mm(surface.pick?.top_mm) + " · 盒口与高度 " + dims(surface.drop?.rim_lwh_mm)
        + " · 中心距 " + mm(surface.center_distance_mm));
      if (Array.isArray(surface.problems) && surface.problems.length) row("现场提示", surface.problems.join("，"), "warn");
    }
    if (recording) {
      // 只展示独立的数据集名，不把路径、命令或 URL 写进页面。
      const outputs = Array.isArray(recording.datasets)
        ? recording.datasets.filter(name => typeof name === "string" && /^[\p{L}\p{N}_][\p{L}\p{N}_.-]*$/u.test(name))
        : [];
      const checks = [["program_ok","执行"],["phase_verified","分阶段验证"],["data_valid","数据"],["task_success","入盒"]];
      const accepted = recording.status === "collected" && outputs.length && checks.every(([k])=>recording[k] === true);
      const negative = ["quarantined","task_failed","collection_error","failed"].includes(recording.status);
      const label = recording.status === "collected" && !accepted ? "需核对导出结果" :
        recording.status === "executing" ? "录制中" : recording.status ? statusTone(recording.status)[0] : "待核对";
      const message = typeof recording.message === "string" && !/[/\\]/.test(recording.message) ? recording.message : "";
      row("自动录制", [label, message].filter(Boolean).join(" · "), accepted ? "ok" : negative ? "bad" : "warn");
      row("验收项", checks.map(([k,name])=>name + (recording[k]===true ? "通过" : recording[k]===false && negative ? "未通过" : "未确认")).join(" · "));
      const audit = recording.collection_audit;
      const count = n => Number.isSafeInteger(n) && n >= 0;
      const proof = [];
      if (count(audit?.stage_images_matched)) proof.push("阶段图匹配 " + audit.stage_images_matched + " 张");
      if (count(audit?.final_frames_matched)) proof.push("末段头图匹配 " + audit.final_frames_matched + " 张");
      if ((audit?.time_alignment ?? recording.time_alignment) === "clock_corrected_header") proof.push("按校正后的帧时间戳对齐");
      if (proof.length) row("匹配证据", proof.join(" · "));
      const frames = count(recording.export_frames) ? " · " + recording.export_frames + " 帧" : "";
      row("训练数据", accepted ? outputs.join("、") + frames : "暂无已确认的导出结果", accepted ? "ok" : "");
    }
    card.append(evidence);
  }

  function roundStructSig(detail) {
    return JSON.stringify({
      id: detail.run_id,
      st: detail.status,
      rounds: (detail.rounds || []).map(r => ({
        round: r.round,
        in_progress: Boolean(r.in_progress),
        action: r.action,
        task_stage: r.task_stage,
        work_surface: r.work_surface,
        collection: r.collection,
        diagnosis: r.diagnosis,
        root_cause: r.root_cause,
        lesson_learned: r.lesson_learned,
        policy_code: r.policy_code,
        compile_retries: r.compile_retries,
        plan_rejected: r.plan_rejected,
        error: r.error,
        interrupted_stage: r.interrupted_stage,
        dry_run_note: r.dry_run_note,
        grid_image: r.grid_image,
        preview_image: r.preview_image,
        summary_grid_image: r.summary_grid_image,
        wrist_grasp_image: r.wrist_grasp_image,
        final_head_image: r.final_head_image,
        plan_summary: r.plan_summary,
        grasp_status: r.grasp_feedback_diagnosis?.grasp_status,
      })),
    });
  }

  async function loadRealRunDetail(runId, opts = {}) {
    const silent = Boolean(opts.silent);
    const req = ++realRunReq;
    const container = realTimeline;
    if (!silent) {
      selectedDetail = null;
      $("aspire-reuse-task").disabled = true;
    }
    if (!runId) {
      lastRenderedRunKey = "";
      lastRenderedStructSig = "";
      container.replaceChildren();
      realRunMeta.textContent = "还没有运行记录。完成预演后可查看规划落点，开启录制后可查看验收与导出结果。";
      return;
    }
    if (!silent) {
      lastRenderedRunKey = "";
      lastRenderedStructSig = "";
      container.replaceChildren();
      realRunMeta.textContent = "正在读取任务记录…";
      for (const key of [...streamPanels.keys()]) {
        if (!key.startsWith(runId + "#")) streamPanels.delete(key);
      }
    }
    try {
      const detail = await api("/api/aspire/real/run?" + new URLSearchParams({id: runId}));
      if (req !== realRunReq) return;
      // 历史记录不能覆盖现场当前的标定与最近测量。
      selectedDetail = detail;
      $("aspire-reuse-task").disabled = !detail.task_prompt;
      const [stText] = statusTone(detail.status);
      realRunMeta.textContent =
        `${detail.status === "geometry_observation" ? "[只读采图] " : detail.dry_run ? "[仅规划预演] " : "[真机运行] "}${detail.task_prompt} · 状态：${stText} · 共 ${detail.rounds_executed} 轮`;

      const structSig = roundStructSig(detail);
      const fullKey = structSig + "::" + JSON.stringify((detail.rounds || []).map(r => [
        r.live_stage, r.live_status_text, r.live_reasoning_chars, r.live_content_chars, r.live_reasoning_tail,
      ]));
      if (silent && fullKey === lastRenderedRunKey) return;

      // 若结构与图片都没变，仅原位刷新进行中卡片的流式思考文案与思维链预览，避免图片闪烁或折叠区被关闭
      if (silent && structSig === lastRenderedStructSig) {
        lastRenderedRunKey = fullKey;
        (detail.rounds || []).forEach(r => {
          const card = container.querySelector(`.aspire-round-card[data-round="${r.round}"]`);
          if (!card) return;
          const badge = card.querySelector("[data-live-badge]");
          if (badge && r.in_progress) badge.textContent = "LIVE · " + liveStageLabel(r.live_stage);
          const banner = card.querySelector(".aspire-live-banner");
          if (banner && r.live_status_text && banner.textContent !== r.live_status_text) banner.textContent = r.live_status_text;
          const panel = streamPanels.get(`${runId}#${r.round}`);
          if (panel && r.in_progress) panel.setLive(r);
        });
        return;
      }

      lastRenderedRunKey = fullKey;
      lastRenderedStructSig = structSig;

      const cards = (detail.rounds || []).map(r => {
        const card = document.createElement("div");
        card.className = "aspire-round-card";
        card.dataset.round = String(r.round);
        const seenKey = `${runId}#${r.round}`;
        if (silent && !seenRoundCards.has(seenKey)) card.classList.add("is-new");
        seenRoundCards.add(seenKey);
        if (r.in_progress) card.dataset.live = "true";

        const head = document.createElement("div");
        head.className = "aspire-round-head";
        const title = document.createElement("div");
        title.className = "aspire-round-title";
        const rdBadge = document.createElement("span");
        rdBadge.className = "aspire-badge";
        rdBadge.textContent = `Round ${r.round}`;
        const stageText = document.createElement("span");
        stageText.textContent = r.task_stage || (r.in_progress ? `第 ${r.round} 轮（${liveStageLabel(r.live_stage)}）` : `第 ${r.round} 轮`);
        title.append(rdBadge, stageText);

        const actBadge = document.createElement("span");
        actBadge.className = "aspire-badge";
        if (r.in_progress) {
          actBadge.dataset.liveBadge = "1";
          actBadge.dataset.tone = "warn";
          actBadge.textContent = "LIVE · " + liveStageLabel(r.live_stage);
        } else {
          actBadge.textContent = detail.status === "geometry_observation" ? "只读采图" : r.action || "未记录动作";
          if (r.action === "done") actBadge.dataset.tone = "ok";
          else if (r.plan_rejected) actBadge.dataset.tone = "bad";
          else actBadge.dataset.tone = "warn";
        }
        head.append(title, actBadge);
        card.append(head);
        renderRoundEvidence(card, r);

        if (r.in_progress) {
          const banner = document.createElement("div");
          banner.className = "aspire-live-banner";
          banner.textContent = r.live_status_text || `第 ${r.round} 轮进行中…`;
          card.append(banner);
        }
        const thinkAnchor = document.createElement("span");
        thinkAnchor.hidden = true;
        card.append(thinkAnchor);
        attachThinkPanel(card, thinkAnchor, runId, r);

        if (Array.isArray(r.human_guidance_received) && r.human_guidance_received.length) {
          const gbox = document.createElement("div");
          gbox.className = "aspire-live-banner";
          gbox.textContent = "本轮注入的现场人工引导：" + r.human_guidance_received.map(g => g.text || g).join(" ； ");
          card.append(gbox);
        }

        if (r.diagnosis || r.stop_reason) {
          const diag = document.createElement("div");
          diag.className = "aspire-diag";
          diag.textContent = (r.engine_mode === "l2_code_as_policies" ? "L2 自主反思：" : "多模态诊断：") + (r.diagnosis || r.stop_reason);
          card.append(diag);
        }

        if (r.root_cause || r.lesson_learned) {
          const lbox = document.createElement("div");
          lbox.className = "aspire-lesson-box";
          const parts = [];
          if (r.root_cause) parts.push("根因复盘：" + r.root_cause);
          if (r.lesson_learned) parts.push("沉淀经验：" + r.lesson_learned);
          lbox.textContent = parts.join(" ｜ ");
          card.append(lbox);
        }

        if (Array.isArray(r.memory_ops_applied) && r.memory_ops_applied.length) {
          const mops = document.createElement("div");
          mops.className = "aspire-lesson-box";
          mops.style.marginTop = "6px";
          const labels = r.memory_ops_applied.map(op => {
            const act = op.outcome || op.op;
            if (act === "promoted_verified") return `晋升已验证 ${op.id}`;
            if (act === "deleted") return `删除错误记忆 ${op.id}${op.reason ? `（${op.reason}）` : ""}`;
            if (act === "replaced" || act === "updated" || act === "refined") return `原地修订 ${op.id}${op.reason ? `（${op.reason}）` : ""}`;
            if (op.op === "add") return `新增候选记忆 ${op.id}`;
            if (act === "skipped_human_protected") return `跳过人工只读铁律 ${op.id}`;
            return `${op.op} ${op.id || ""}`;
          });
          mops.textContent = "本轮记忆库自主维护：" + labels.join(" ； ");
          card.append(mops);
        }

        if (r.policy_code) {
          const codeDet = document.createElement("details");
          codeDet.style.marginBottom = "10px";
          const codeSum = document.createElement("summary");
          codeSum.style.fontSize = "12.5px";
          codeSum.style.fontWeight = "600";
          codeSum.style.color = "var(--accent)";
          codeSum.textContent = `查看本轮大模型编写的 Python 策略代码${r.compile_retries ? `（沙盒自动反思修改 ${r.compile_retries} 次后通过）` : "（一次通过 MuJoCo 护栏）"}`;
          const codePre = document.createElement("pre");
          codePre.textContent = r.policy_code;
          codeDet.append(codeSum, codePre);
          card.append(codeDet);
        }

        if (r.plan_rejected) {
          const rej = document.createElement("p");
          rej.style.color = "var(--bad)";
          rej.textContent = "物理安全护栏拦截：" + r.plan_rejected;
          card.append(rej);
        }
        if (r.error) {
          const errEl = document.createElement("p");
          errEl.style.color = "var(--bad)";
          errEl.style.fontWeight = "600";
          errEl.textContent = (r.interrupted_stage ? "任务中断：" : "执行异常：") + r.error;
          card.append(errEl);
        }
        if (r.dry_run_note) {
          const note = document.createElement("p");
          note.style.color = "var(--ok)";
          note.textContent = r.dry_run_note;
          card.append(note);
        }

        // 指标徽章条
        const ps = r.plan_summary || {};
        const metrics = [];
        if (ps.arm) metrics.push(`手臂: ${ps.arm.toUpperCase()}`);
        if (ps.primitive) metrics.push(`原语: ${ps.primitive}`);
        if (ps.step_count != null) metrics.push(`总步数: ${ps.step_count}`);
        if (ps.max_ik_err_mm != null) metrics.push(`最大 IK 误差: ${ps.max_ik_err_mm} mm`);
        if (ps.grasp_err_mm != null) metrics.push(`起点 IK 误差: ${ps.grasp_err_mm} mm`);
        if (ps.drop_err_mm != null) metrics.push(`落点 IK 误差: ${ps.drop_err_mm} mm`);
        if (ps.wrist_above_table_m != null) metrics.push(`腕离桌余量: ${(ps.wrist_above_table_m * 100).toFixed(1)} cm`);
        if (ps.max_abs_y_m != null) metrics.push(`最大侧展 |y|: ${ps.max_abs_y_m} m`);
        const label = a => `${a.arm === "left" ? "左手" : a.arm === "right" ? "右手" : "未知臂"} 第${a.attempt}次`;
        const attempts = r.grasp_feedback_diagnosis?.attempts || [];
        for (const a of attempts) {
          const msg = {SLIPPED_OR_EMPTY:"疑似空抓", HOLDING_OBJECT:"有阻滞，需结合视觉", UNKNOWN:"反馈不足"};
          metrics.push(`${label(a)} · ${msg[a.grasp_status] || a.grasp_status}`);
        }
        if (!attempts.length && r.grasp_feedback_diagnosis?.grasp_status) metrics.push(`抓取检测: ${r.grasp_feedback_diagnosis.grasp_status}`);
        if (r.applied_calibration_patch) metrics.push("已本轮生效标定微调");
        if (r.new_camera_calibration) {
          metrics.push(`已自动重标定外参 (scale=${Number(r.new_camera_calibration.depth_scale || 1).toFixed(4)})`);
        }
        if (metrics.length) {
          const mWrap = document.createElement("div");
          mWrap.className = "aspire-metrics";
          metrics.forEach(text => {
            const b = document.createElement("span");
            b.className = "aspire-badge";
            b.textContent = text;
            mWrap.append(b);
          });
          card.append(mWrap);
        }

        // 视觉证据画廊（若本轮还在思考中未生成 3D 预览，则立即展示刚采到的 0-1000 网格输入头图）
        const imgs = [];
        const addImg = (rel, label) => {
          if (!rel) return;
          const url = "/api/aspire/real/image?" + new URLSearchParams({run: runId, path: rel});
          imgs.push({url, label});
        };
        if (r.preview_image) addImg(r.preview_image, "头部 3D 落点 / 路径预览");
        else if (r.grid_image) addImg(r.grid_image, "本轮输入 0–1000 网格头部实拍");
        addImg(r.summary_grid_image, "执行 6 格过程全景图");
        addImg(r.wrist_grasp_image, "腕部相机抓取瞬间特写");
        if (!r.summary_grid_image) addImg(r.final_head_image, "结束后头部实拍");

        if (imgs.length) {
          const gal = document.createElement("div");
          gal.className = "aspire-gallery";
          imgs.forEach(({url, label}) => {
            const fig = document.createElement("figure");
            const cap = document.createElement("figcaption");
            cap.textContent = label;
            const img = document.createElement("img");
            img.src = url;
            img.alt = label;
            img.loading = "lazy";
            img.onclick = () => openLightbox(url, `${runId} · Round ${r.round} · ${label}`);
            fig.append(cap, img);
            gal.append(fig);
          });
          card.append(gal);
        }

        // 可展开原始 JSON 决策与手指阻滞遥测
        if (r.decision || r.plan_summary || r.execution) {
          const det = document.createElement("details");
          const sum = document.createElement("summary");
          sum.style.fontSize = "12.5px";
          sum.style.color = "var(--muted)";
          sum.textContent = "查看本轮 DeepSeek JSON 决策、标定补丁与执行遥测";
          const pre = document.createElement("pre");
          pre.textContent = JSON.stringify(
            {
              decision: r.decision,
              resolved_3d: r.resolved_3d,
              applied_calibration_patch: r.applied_calibration_patch,
              new_camera_calibration: r.new_camera_calibration,
              plan_summary: r.plan_summary,
              hand_events: r.execution?.hand_events,
            },
            null,
            2,
          );
          det.append(sum, pre);
          card.append(det);
        }
        return card;
      });
      container.replaceChildren(...cards);
    } catch (err) {
      if (req === realRunReq && !silent) realRunMeta.textContent = err.message;
    }
  }

  async function loadRealOverview(preferredRunId = null) {
    try {
      const data = await api("/api/aspire/real/overview");
      realOverviewData = data;

      // KPI 1: 模型
      $("aspire-kpi-model").textContent = data.model?.ready ? (data.model.model || "模型 API 就绪") : "模型未就绪";
      $("aspire-kpi-model-meta").textContent = data.model?.message || "点击上方配置大模型 API";
      setDot("aspire-dot-model", data.model?.ready ? "ok" : "bad");

      // KPI 2: 机器人 SSH
      const r = data.robot || {};
      renderConnection();
      btnGotoLive.hidden = Boolean(r.configured);

      renderPresets(data.presets || []);
      seedHistoryFromRuns(data.runs || []);
      renderSnapshot(data.snapshot);
      renderCalibration(data.calibration, data.snapshot);
      renderRealJob(data.job || {status:"idle"});
      renderMemory(data.memory || [], data.memory_changelog || []);
      renderMeshesAndSam(data.meshes || [], data.sam || {});

      const prev = preferredRunId || realRunsSelect.value;
      const runList = data.runs || [];
      realRunsSelect.replaceChildren(...runList.map(item => {
        const [stText] = statusTone(item.status);
        const tag = item.status === "geometry_observation" ? "[只读]" : item.dry_run ? "[预演]" : "[真机]";
        return new Option(`${tag} ${item.run_id} · ${stText} (${item.rounds_executed}轮)`, item.run_id);
      }));
      realRunsSelect.disabled = !runList.length;
      if (!runList.length) realRunsSelect.add(new Option("暂无记录", ""));
      if (prev && [...realRunsSelect.options].some(o => o.value === prev)) {
        realRunsSelect.value = prev;
      }
      await loadRealRunDetail(realRunsSelect.value);

      if (data.job?.status === "running") pollRealJob();
    } catch (err) {
      realOverviewData = null;
      updateLaunch();
      realStatus.textContent = "读取工作台状态失败，" + err.message;
    }
  }

  function ensureRunOption(runId, label) {
    if (!runId) return;
    let opt = [...realRunsSelect.options].find(o => o.value === runId);
    if (!opt) {
      opt = new Option(label, runId);
      realRunsSelect.add(opt, realRunsSelect.options[0] || null);
    } else if (label) {
      opt.textContent = label;
    }
  }

  let pollErrorCount = 0;

  function pollRealJob(delayMs = 1200) {
    clearTimeout(realPollTimer);
    realPollTimer = setTimeout(async () => {
      try {
        const {job} = await api("/api/aspire/real/job");
        pollErrorCount = 0;
        renderRealJob(job);
        if (job.status === "running") {
          if (job.run_id && job.kind === "aspire_loop") {
            const tag = job.dry_run ? "[预演]" : "[真机]";
            ensureRunOption(job.run_id, `${tag} ${job.run_id} · 运行中 (第${job.round || 1}轮)`);
            if (activeTrackingRunId !== job.run_id) {
              activeTrackingRunId = job.run_id;
              realRunsSelect.value = job.run_id;
            }
            if (realRunsSelect.value === job.run_id) {
              loadRealRunDetail(job.run_id, {silent: true});
            }
          }
          pollRealJob(1200);
        } else {
          const finishedRunId = job.run_id || activeTrackingRunId || null;
          activeTrackingRunId = null;
          await loadRealOverview(finishedRunId);
        }
      } catch (err) {
        pollErrorCount += 1;
        if (pollErrorCount <= 30) {
          realStatus.textContent = `与本机工作台连接暂时中断（第 ${pollErrorCount} 次重连中）：${err.message}`;
          pollRealJob(2000);
        } else {
          activeTrackingRunId = null;
          realStatus.textContent = `无法连接本机工作台：${err.message}（请确认服务已启动后点击右上角「刷新全部状态」）`;
        }
      }
    }, delayMs);
  }

  realRunsSelect.onchange = () => {
    if (activeTrackingRunId && realRunsSelect.value !== activeTrackingRunId) {
      activeTrackingRunId = null;
    }
    loadRealRunDetail(realRunsSelect.value);
  };

  btnGotoLive.onclick = () => {
    const liveTab = document.querySelector('nav button[data-tab="live"]');
    if (liveTab) liveTab.click();
  };

  btnSnapshot.onclick = async () => {
    reading = true;
    updateLaunch();
    // 请求期间先撤下上次的“本次实测”，网络失败时仍保留旧图供查看。
    renderCalibration(realOverviewData?.calibration);
    realStatus.textContent = "正在读取关节反馈与现场图像，不发送动作指令。";
    try {
      const snap = await api("/api/aspire/real/snapshot", {});
      renderSnapshot(snap);
      const table = renderCalibration(snap?.calibration ?? realOverviewData?.calibration, snap, true);
      if (snap?.camera_timing) {
        $("aspire-sensors").hidden = false;
        $("aspire-show-sensors").setAttribute("aria-expanded", "true");
      }
      if (!snap?.image_url || snap.has_rgb === false) {
        realStatus.textContent = "本次未收到头部快照，请检查关节与传感器信息。";
        return;
      }
      if (snap.has_sensors === false || !Array.isArray(snap.motor_faults)) {
        realStatus.textContent = "本次反馈不完整，无法核实电机状态。";
        return;
      }
      if (!snap.camera_timing || snap.has_depth === false) {
        realStatus.textContent = "本次缺少完整的深度或时序证据，画面仅供查看。";
        return;
      }
      if (table.rejected || table.sensorError) {
        realStatus.textContent = table.rejected ? "本次桌高未确认，请查看现场监控提示。" : "传感器反馈异常，请查看现场监控提示。";
        return;
      }
      if (snap.calibration && snap.ok && snap.camera_timing.ok && !snap.motor_faults.length) {
        renderCalibrationKpi(snap.calibration);
      }
      if (!snap.ok || (snap.motor_faults || []).length) {
        realStatus.textContent = "只读体检完成，请注意右侧状态告警。";
      } else if (snap.camera_timing?.ok === false) {
        realStatus.textContent = "头部彩深已配对，双腕未全部同步。请查看右侧体检时序。";
      } else if (arrivalStreams(snap.camera_timing).length) {
        realStatus.textContent = "腕图使用到达时间。仅预览/采集，动作复核仍需原始时间正常。";
      } else {
        realStatus.textContent = "只读体检通过（0 故障），已刷新最新头部实拍。";
      }
    } catch (err) {
      realStatus.textContent = "只读体检失败：" + err.message;
    } finally {
      reading = false;
      updateLaunch();
    }
  };

  const memChangelogEl = $("aspire-mem-changelog");

  function renderMemory(items, changelog = null) {
    if (!memList || !memCount) return;
    const verifiedN = items.filter(it => it.status === "verified" || it.source === "human").length;
    const candN = items.length - verifiedN;
    memCount.textContent = `${items.length} 条经验（${verifiedN} 已验证 · ${candN} 候选）`;
    if (!items.length) {
      const p = document.createElement("p");
      p.textContent = "暂无已沉淀经验。运行一次 L2 真机反思进化后，ASPIRE 总结的教训会自动保存在这里。";
      memList.replaceChildren(p);
    } else {
      memList.replaceChildren(...items.map(it => {
        const row = document.createElement("div");
        row.className = "aspire-mem-item";
        const body = document.createElement("div");

        const topTags = document.createElement("div");
        topTags.className = "row";
        topTags.style.gap = "6px";
        topTags.style.marginBottom = "4px";

        const stBadge = document.createElement("span");
        stBadge.className = "aspire-badge";
        if (it.source === "human") {
          stBadge.textContent = "人工铁律 · 只读保护";
          stBadge.dataset.tone = "ok";
        } else if (it.status === "verified") {
          stBadge.textContent = `已实机验证 · 证据×${it.evidence_count || 1}`;
          stBadge.dataset.tone = "ok";
        } else {
          stBadge.textContent = "待验证假设 (candidate)";
          stBadge.dataset.tone = "warn";
        }
        topTags.append(stBadge);

        if (it.topic && it.topic !== "general") {
          const tBadge = document.createElement("span");
          tBadge.className = "aspire-badge";
          tBadge.textContent = it.topic;
          topTags.append(tBadge);
        }
        if ((it.revision || 1) > 1) {
          const revBadge = document.createElement("span");
          revBadge.className = "aspire-badge";
          revBadge.textContent = `v${it.revision} 已修订`;
          topTags.append(revBadge);
        }

        const main = document.createElement("div");
        main.style.fontWeight = "600";
        main.textContent = it.lesson;

        const meta = document.createElement("div");
        meta.style.fontSize = "12px";
        meta.style.color = "var(--muted)";
        meta.style.marginTop = "3px";
        const metaParts = [
          it.id,
          it.updated_at || it.created_at || "",
        ];
        if (it.trigger) metaParts.push("触发：" + it.trigger);
        if (it.last_reason) metaParts.push("修订：" + it.last_reason);
        else if (it.root_cause) metaParts.push("根因：" + it.root_cause);
        meta.textContent = metaParts.filter(Boolean).join(" · ");

        body.append(topTags, main, meta);

        if (it.code_snippet) {
          const det = document.createElement("details");
          det.style.marginTop = "5px";
          const sum = document.createElement("summary");
          sum.style.fontSize = "12px";
          sum.style.color = "var(--accent)";
          sum.textContent = "查看关联代码片段";
          const pre = document.createElement("pre");
          pre.textContent = it.code_snippet;
          det.append(sum, pre);
          body.append(det);
        }

        const btnCol = document.createElement("div");
        btnCol.className = "row";
        btnCol.style.gap = "6px";
        btnCol.style.flexShrink = "0";

        if (it.source !== "human") {
          const toggleBtn = document.createElement("button");
          toggleBtn.type = "button";
          toggleBtn.className = "ghost";
          toggleBtn.style.padding = "4px 8px";
          toggleBtn.style.fontSize = "12px";
          const nextStatus = it.status === "verified" ? "candidate" : "verified";
          toggleBtn.textContent = nextStatus === "verified" ? "标为已验证" : "退回候选";
          toggleBtn.onclick = async () => {
            try {
              const res = await api("/api/aspire/real/memory/update", {
                id: it.id,
                status: nextStatus,
                reason: nextStatus === "verified" ? "人工确认有效" : "人工退回待验证",
              });
              renderMemory(res.memory || [], res.memory_changelog || []);
            } catch (err) {
              if (memMsg) memMsg.textContent = err.message;
            }
          };
          btnCol.append(toggleBtn);
        }

        const del = document.createElement("button");
        del.type = "button";
        del.className = "ghost";
        del.style.padding = "4px 9px";
        del.style.fontSize = "12px";
        del.textContent = "删除";
        del.onclick = async () => {
          try {
            const res = await api("/api/aspire/real/memory/delete", {id: it.id});
            renderMemory(res.memory || [], res.memory_changelog || []);
          } catch (err) {
            if (memMsg) memMsg.textContent = err.message;
          }
        };
        btnCol.append(del);

        row.append(body, btnCol);
        return row;
      }));
    }

    if (memChangelogEl && Array.isArray(changelog)) {
      if (!changelog.length) {
        memChangelogEl.textContent = "暂无修订记录。";
      } else {
        memChangelogEl.replaceChildren(...changelog.slice(0, 15).map(ev => {
          const d = document.createElement("div");
          d.style.padding = "6px 8px";
          d.style.borderRadius = "6px";
          d.style.background = "var(--bg)";
          d.style.border = "1px solid var(--line)";
          const who = ev.actor === "human" ? "人工" : "ASPIRE 模型";
          d.textContent = `[${ev.timestamp || ""}] ${who} · ${ev.op} (${ev.id || ""})：${ev.reason || ""}` +
            (ev.old_lesson && ev.new_lesson && ev.old_lesson !== ev.new_lesson ? ` ｜ 旧：${ev.old_lesson} → 新：${ev.new_lesson}` : "") +
            (!ev.new_lesson && ev.old_lesson ? ` ｜ 已删：${ev.old_lesson}` : "");
          return d;
        }));
      }
    }
  }

  if (memForm) {
    memForm.onsubmit = async ev => {
      ev.preventDefault();
      const val = memInput.value.trim();
      if (!val) return;
      try {
        const res = await api("/api/aspire/real/memory/add", {lesson: val});
        renderMemory(res.memory || [], res.memory_changelog || []);
        memInput.value = "";
        memMsg.textContent = "已作为人工铁律保存（默认已验证且对大模型只读保护）。";
      } catch (err) {
        memMsg.textContent = err.message;
      }
    };
  }

  // --- 3D Mesh 资产库 & 本地/远端 SAM2 分割服务 ---
  const meshSummaryBadge = $("aspire-mesh-summary-badge");
  const meshListEl = $("aspire-mesh-list");
  const meshForm = $("aspire-mesh-form");
  const meshFileInput = $("aspire-mesh-file");
  const meshIdInput = $("aspire-mesh-id");
  const meshNameInput = $("aspire-mesh-name");
  const meshUnitSelect = $("aspire-mesh-unit");
  const meshGzInput = $("aspire-mesh-gz");
  const meshDescInput = $("aspire-mesh-desc");
  const meshMsg = $("aspire-mesh-msg");
  const samHealthBadge = $("aspire-sam-health-badge");
  const samUrlInput = $("aspire-sam-url");
  const samEnabledInput = $("aspire-sam-enabled");
  const samSaveBtn = $("aspire-sam-save");
  const samTestBtn = $("aspire-sam-test");
  const samMsg = $("aspire-sam-msg");

  function renderSamHealth(health) {
    if (!samHealthBadge) return;
    if (!health) {
      samHealthBadge.textContent = "SAM2 未检测";
      samHealthBadge.dataset.tone = "";
      return;
    }
    if (health.ok) {
      const vram = health.vram_mb != null ? ` · ${health.vram_mb} MiB` : "";
      const lat = health.latency_ms != null ? ` · ${health.latency_ms} ms` : "";
      samHealthBadge.textContent = `SAM2 在线${vram}${lat}`;
      samHealthBadge.dataset.tone = "ok";
    } else {
      samHealthBadge.textContent = "SAM2 离线";
      samHealthBadge.dataset.tone = "warn";
    }
  }

  function renderMeshesAndSam(meshes, samInfo) {
    if (meshSummaryBadge) {
      const samTag = samInfo?.health?.ok ? " · SAM2 在线" : "";
      meshSummaryBadge.textContent = `${meshes.length} 个 3D Mesh${samTag}`;
      meshSummaryBadge.dataset.tone = meshes.length ? "ok" : "";
    }
    if (samInfo?.config) {
      if (samUrlInput && !samUrlInput.value) samUrlInput.value = samInfo.config.base_url || "";
      if (samEnabledInput) samEnabledInput.checked = Boolean(samInfo.config.enabled);
    }
    if (samInfo?.health) renderSamHealth(samInfo.health);

    if (!meshListEl) return;
    if (!meshes.length) {
      const p = document.createElement("p");
      p.textContent = "暂无 3D Mesh，请在右侧导入 .obj / .stl / .ply 文件。";
      meshListEl.replaceChildren(p);
      return;
    }
    meshListEl.replaceChildren(...meshes.map(m => {
      const item = document.createElement("div");
      item.className = "aspire-model-item";
      const head = document.createElement("div");
      head.className = "aspire-model-item-head";
      const title = document.createElement("strong");
      title.textContent = `${m.display_name || m.id} (${m.id})`;
      const badge = document.createElement("span");
      badge.className = "aspire-badge";
      badge.textContent = m.graspable_width_ok ? "可抓取尺寸" : "偏宽需注意";
      badge.dataset.tone = m.graspable_width_ok ? "ok" : "warn";
      head.append(title, badge);

      const sz = (m.size_xyz_m || [0, 0, 0]).map(v => Math.round(Number(v) * 1000));
      const gz = Number((m.grasp_local_xyz || [0, 0, 0.02])[2] * 100).toFixed(1);
      const meta = document.createElement("div");
      meta.className = "aspire-model-item-meta";
      meta.textContent = `尺寸 ${sz[0]}×${sz[1]}×${sz[2]} mm · 抓取高 ${gz} cm · 顶点 ${m.vertex_count || 0}${m.description ? " · " + m.description : ""}`;

      const row = document.createElement("div");
      row.className = "row";
      const del = document.createElement("button");
      del.type = "button";
      del.className = "ghost";
      del.style.padding = "4px 9px";
      del.style.fontSize = "12px";
      del.textContent = "删除";
      del.onclick = async () => {
        try {
          const res = await api("/api/aspire/real/meshes/delete", {id: m.id});
          renderMeshesAndSam(res.meshes || [], null);
          if (meshMsg) meshMsg.textContent = `已删除 Mesh「${m.id}」。`;
        } catch (err) {
          if (meshMsg) meshMsg.textContent = err.message;
        }
      };
      row.append(del);
      item.append(head, meta, row);
      return item;
    }));
  }

  if (meshForm) {
    meshForm.onsubmit = async ev => {
      ev.preventDefault();
      const file = meshFileInput?.files?.[0];
      if (!file) {
        if (meshMsg) meshMsg.textContent = "请先选择 .obj / .stl / .ply 文件。";
        return;
      }
      if (meshMsg) meshMsg.textContent = `正在解析并导入 ${file.name}…`;
      try {
        const buf = await file.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i += 0x8000) {
          bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        }
        const res = await api("/api/aspire/real/meshes/upload", {
          filename: file.name,
          name: meshIdInput?.value.trim() || "",
          display_name: meshNameInput?.value.trim() || "",
          unit_scale: meshUnitSelect?.value || "auto",
          grasp_z_above_bottom_m: meshGzInput?.value || "",
          description: meshDescInput?.value.trim() || "",
          content_b64: btoa(bin),
        });
        renderMeshesAndSam(res.meshes || [], null);
        meshForm.reset();
        if (meshMsg) meshMsg.textContent = `导入成功！ID：${res.mesh?.id}（尺寸 ${(res.mesh?.size_xyz_m || []).map(v => Math.round(v * 1000)).join("×")} mm）。`;
      } catch (err) {
        if (meshMsg) meshMsg.textContent = "导入失败：" + err.message;
      }
    };
  }

  if (samSaveBtn) {
    samSaveBtn.onclick = async () => {
      if (samMsg) samMsg.textContent = "正在保存并测试 SAM2 连通性…";
      try {
        const res = await api("/api/aspire/real/sam/config", {
          base_url: samUrlInput?.value.trim() || "",
          enabled: Boolean(samEnabledInput?.checked),
        });
        renderSamHealth(res.health);
        if (samMsg) {
          samMsg.textContent = res.health?.ok
            ? `已保存并连通！模型 ${res.health.model} (${res.health.device}, VRAM ${res.health.vram_mb} MiB, ${res.health.latency_ms} ms)`
            : `已保存配置，当前探测未连通：${res.health?.error || "未知"}`;
        }
      } catch (err) {
        if (samMsg) samMsg.textContent = err.message;
      }
    };
  }

  if (samTestBtn) {
    samTestBtn.onclick = async () => {
      if (samMsg) samMsg.textContent = "正在测活 /healthz…";
      try {
        const res = await api("/api/aspire/real/sam/test", {base_url: samUrlInput?.value.trim() || ""});
        renderSamHealth(res.health);
        if (samMsg) {
          samMsg.textContent = res.health?.ok
            ? `SAM2 在线：${res.health.model} · VRAM ${res.health.vram_mb} MiB · 延迟 ${res.health.latency_ms} ms`
            : `SAM2 未连通：${res.health?.error || "无响应"}`;
        }
      } catch (err) {
        if (samMsg) samMsg.textContent = err.message;
      }
    };
  }

  async function launchRealLoop(dryRun, confirmed) {
    const taskPrompt = promptInput.value.trim();
    if (!taskPrompt) {
      realStatus.textContent = "请先填写自然语言任务指令。";
      promptInput.focus();
      return;
    }
    updateLaunch();
    if (dryRun ? btnDryRun.disabled : btnLive.disabled || !confirmed) return;
    const collecting = canCollect() && collectFoam.checked;
    const maxRounds = collecting ? 1 : Number(roundsSelect.value);
    starting = true;
    updateLaunch();
    try {
      const job = await api("/api/aspire/real/start", {
        task_prompt: taskPrompt,
        engine: engineSelect ? engineSelect.value : "l2",
        arm: armSelect.value,
        max_rounds: maxRounds,
        dry_run: dryRun,
        confirmed,
        ...(collecting ? {collect_foam: true} : {}),
      });
      recordHistory("task", taskPrompt, {
        engine: engineSelect ? engineSelect.value : "l2",
        arm: armSelect.value,
        max_rounds: maxRounds,
        dry_run: dryRun,
        from_run: null,
      });
      renderRealJob(job);
      if (!dryRun) collectFoam.checked = false;
      pollRealJob();
    } catch (err) {
      realStatus.textContent = "启动失败：" + err.message;
    } finally {
      starting = false;
      updateLaunch();
    }
  }


  // ---------------------------------------------------------------------------
  // 指令发射台：提示词发送历史（本机浏览器保存，并自动并入历史运行记录里的任务指令）
  // ---------------------------------------------------------------------------
  const HISTORY_KEY = "aspire.promptHistory.v1";
  const HISTORY_MAX = 200;
  const LEGACY_PLACEHOLDER_PROMPTS = new Set(["桌面抓取与放盒", "橙色泡棉方块入盒（多模态 DeepSeek-V4.1-Flash 真机实测）"]);
  const histToggle = $("aspire-hist-toggle");
  const histCount = $("aspire-hist-count");
  const histPanel = $("aspire-hist-panel");
  const histSearch = $("aspire-hist-search");
  const histList = $("aspire-hist-list");
  const guidanceDatalist = $("aspire-guidance-history");
  let histCursor = -1;

  function loadHistory() {
    try {
      const arr = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
      return Array.isArray(arr) ? arr.filter(h => h && typeof h.text === "string") : [];
    } catch (err) {
      return [];
    }
  }

  function saveHistory(list) {
    const pinned = list.filter(h => h.pinned);
    const rest = list.filter(h => !h.pinned);
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify([...pinned, ...rest].slice(0, HISTORY_MAX)));
    } catch (err) { /* 存储已满或被禁用时忽略 */ }
  }

  function recordHistory(kind, text, meta = {}) {
    const clean = String(text || "").trim();
    if (!clean) return;
    const list = loadHistory();
    const idx = list.findIndex(h => h.kind === kind && h.text === clean);
    const item = idx >= 0 ? list.splice(idx, 1)[0] : {kind, text: clean, count: 0, pinned: false, created: Date.now()};
    item.count = (item.count || 0) + 1;
    item.last = Date.now();
    Object.assign(item, meta);
    list.unshift(item);
    saveHistory(list);
    renderHistory();
  }

  function seedHistoryFromRuns(runs) {
    if (!Array.isArray(runs) || !runs.length) return;
    const list = loadHistory();
    let changed = false;
    for (const run of runs) {
      const text = String(run.task_prompt || "").trim();
      if (!text || LEGACY_PLACEHOLDER_PROMPTS.has(text)) continue;
      if (list.some(h => h.kind === "task" && h.text === text)) continue;
      const ts = Date.parse(run.timestamp || "") || Date.now();
      list.push({kind: "task", text, count: 1, pinned: false, created: ts, last: ts, dry_run: Boolean(run.dry_run), from_run: run.run_id});
      changed = true;
    }
    if (changed) {
      list.sort((a, b) => (b.pinned - a.pinned) || ((b.last || 0) - (a.last || 0)));
      saveHistory(list);
    }
    renderHistory();
  }

  function fmtHistTime(ms) {
    if (!ms) return "";
    const d = new Date(ms);
    const pad = n => String(n).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function applyHistoryItem(item) {
    keepDraft(item.text);
    promptInput.value = item.text;
    if (item.engine && engineSelect && [...engineSelect.options].some(o => o.value === item.engine)) engineSelect.value = item.engine;
    if (item.arm && [...armSelect.options].some(o => o.value === item.arm)) armSelect.value = item.arm;
    if (item.max_rounds && [...roundsSelect.options].some(o => Number(o.value) === Number(item.max_rounds))) {
      roundsSelect.value = String(item.max_rounds);
    }
    editDraft(true);
    promptInput.classList.remove("is-flash");
    void promptInput.offsetWidth;
    promptInput.classList.add("is-flash");
  }

  function renderHistory() {
    const all = loadHistory();
    const tasks = all.filter(h => h.kind === "task");
    if (histCount) histCount.textContent = tasks.length ? String(tasks.length) : "";
    if (guidanceDatalist) {
      guidanceDatalist.replaceChildren(...all.filter(h => h.kind === "guidance").slice(0, 30).map(h => new Option(h.text)));
    }
    if (!histList || !histPanel || histPanel.hidden) return;
    const q = (histSearch?.value || "").trim().toLowerCase();
    const shown = tasks.filter(h => !q || h.text.toLowerCase().includes(q));
    if (!shown.length) {
      const empty = document.createElement("p");
      empty.className = "aspire-hist-empty";
      empty.textContent = tasks.length ? "没有匹配的历史指令。" : "还没有发送过的指令。点「仅规划预演」或「启动真机执行」后会自动记录在这里。";
      histList.replaceChildren(empty);
      return;
    }
    histList.replaceChildren(...shown.map(item => {
      const row = document.createElement("div");
      row.className = "aspire-hist-item";
      if (item.pinned) row.dataset.pinned = "true";
      const main = document.createElement("button");
      main.type = "button";
      main.className = "aspire-hist-main";
      main.title = "填入任务指令框（会同时恢复当时的引擎、手臂与轮次设置）";
      const txt = document.createElement("span");
      txt.className = "aspire-hist-text";
      txt.textContent = item.text;
      const meta = document.createElement("span");
      meta.className = "aspire-hist-meta";
      const bits = [fmtHistTime(item.last)];
      if (item.count > 1) bits.push(`发送 ${item.count} 次`);
      if (item.engine) bits.push(item.engine.toUpperCase());
      if (item.max_rounds) bits.push(`${item.max_rounds} 轮`);
      bits.push(item.dry_run ? "预演" : "真机");
      if (item.from_run) bits.push("来自运行记录");
      meta.textContent = bits.filter(Boolean).join(" · ");
      main.append(txt, meta);
      main.onclick = () => {
        applyHistoryItem(item);
        histPanel.hidden = true;
        histToggle?.setAttribute("aria-expanded", "false");
        promptInput.focus();
      };
      const pin = document.createElement("button");
      pin.type = "button";
      pin.className = "aspire-hist-act";
      pin.textContent = item.pinned ? "★" : "☆";
      pin.title = item.pinned ? "取消置顶" : "置顶常用指令";
      pin.onclick = () => {
        const list = loadHistory();
        const hit = list.find(h => h.kind === "task" && h.text === item.text);
        if (hit) hit.pinned = !hit.pinned;
        saveHistory(list);
        renderHistory();
      };
      const del = document.createElement("button");
      del.type = "button";
      del.className = "aspire-hist-act";
      del.textContent = "✕";
      del.title = "从历史中删除";
      del.onclick = () => {
        saveHistory(loadHistory().filter(h => !(h.kind === "task" && h.text === item.text)));
        renderHistory();
      };
      row.append(main, pin, del);
      return row;
    }));
  }

  if (histToggle && histPanel) {
    histToggle.onclick = () => {
      histPanel.hidden = !histPanel.hidden;
      histToggle.setAttribute("aria-expanded", String(!histPanel.hidden));
      renderHistory();
      if (!histPanel.hidden) histSearch?.focus();
    };
    histSearch?.addEventListener("input", renderHistory);
    histSearch?.addEventListener("keydown", ev => {
      if (ev.key === "Escape") { histPanel.hidden = true; histToggle.setAttribute("aria-expanded", "false"); histToggle.focus(); }
      if (ev.key === "Enter") {
        ev.preventDefault();
        histList.querySelector(".aspire-hist-main")?.click();
      }
    });
    document.addEventListener("click", ev => {
      if (!histPanel.hidden && !histPanel.contains(ev.target) && !histToggle.contains(ev.target)) {
        histPanel.hidden = true;
        histToggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  // 指令框内 Alt+↑ / Alt+↓ 翻历史，Ctrl/⌘+Enter 直接预演
  promptInput.addEventListener("keydown", ev => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
      ev.preventDefault();
      if (!btnDryRun.disabled) launchRealLoop(true, false);
      return;
    }
    if (!ev.altKey || (ev.key !== "ArrowUp" && ev.key !== "ArrowDown")) return;
    const tasks = loadHistory().filter(h => h.kind === "task");
    if (!tasks.length) return;
    ev.preventDefault();
    histCursor = ev.key === "ArrowUp" ? Math.min(tasks.length - 1, histCursor + 1) : Math.max(0, histCursor - 1);
    applyHistoryItem(tasks[histCursor]);
  });
  promptInput.addEventListener("input", () => { histCursor = -1; editDraft(); });

  btnDryRun.onclick = () => launchRealLoop(true, false);
  btnLive.onclick = () => {
    const promptPreview = promptInput.value.trim();
    const collection = canCollect() && collectFoam.checked;
    const recording = collection ? singleAttempt : "本次未选择自动录制入盒。";
    const armLabel = armSelect.selectedOptions[0].textContent;
    const name = realOverviewData?.model?.model || "当前模型";
    openConfirm(
      "确认真机执行",
      `Kuavo 4 Pro · ${armLabel} · ${collection ? "单次采集" : "最多 " + roundsSelect.value + " 轮"} · ${name}\n${promptPreview}\n${recording}`,
      () => launchRealLoop(false, true),
    );
  };

  if (btnAbortThink) {
    btnAbortThink.onclick = async () => {
      if (btnAbortThink.disabled || isCollection(currentJob)) return;
      try {
        renderRealJob(await api("/api/aspire/real/stop", {abort_thinking: true}));
      } catch (err) {
        realStatus.textContent = err.message;
      }
    };
  }

  btnStop.onclick = async () => {
    try {
      renderRealJob(await api("/api/aspire/real/stop", {}));
    } catch (err) {
      realStatus.textContent = err.message;
    }
  };

  if (guidanceForm) {
    guidanceForm.onsubmit = async ev => {
      ev.preventDefault();
      if (guidanceInput?.disabled || isCollection(currentJob)) return;
      const text = (guidanceInput?.value || "").trim();
      if (!text) return;
      if (guidanceSend) guidanceSend.disabled = true;
      try {
        const job = await api("/api/aspire/real/guidance", {text});
        recordHistory("guidance", text);
        if (guidanceInput) guidanceInput.value = "";
        renderRealJob(job);
      } catch (err) {
        if (guidancePending) guidancePending.textContent = "发送引导失败：" + err.message;
      } finally {
        if (guidanceSend && !guidanceInput?.disabled) guidanceSend.disabled = false;
      }
    };
  }

  btnRaise.onclick = () => {
    openConfirm(
      "安全举臂至抓取准备态 · 人工确认",
      "将执行零侧展纯前后平面轨迹，把双臂从自然垂臂举起到桌面上方抓取准备态（arm_ctrl_mode=2 保持）。请确认双臂后方 30 cm 与桌面上方无障碍。",
      async () => {
        try {
          renderRealJob(await api("/api/aspire/real/posture", {action: "raise", arm: "both", pose: "pre-grasp", confirmed: true}));
          pollRealJob();
        } catch (err) {
          realStatus.textContent = err.message;
        }
      },
    );
  };

  if (btnReturnReady) {
    btnReturnReady.onclick = () => {
      openConfirm(
        "从任意位置安全回到举起准备态 · 人工确认",
        "将先就地安全拔高并回正直腕（避开桌面、纸盒与右侧墙），再平稳归位到标准抓取准备态（arm_ctrl_mode=2 保持）。请确认桌面上方净空。",
        async () => {
          try {
            renderRealJob(await api("/api/aspire/real/posture", {action: "return-ready", arm: "both", pose: "pre-grasp", confirmed: true}));
            pollRealJob();
          } catch (err) {
            realStatus.textContent = err.message;
          }
        },
      );
    };
  }

  if (btnReturnLower) {
    btnReturnLower.onclick = () => {
      openConfirm(
        "任意位置 → 举起准备态 → 双手自然下垂 · 人工确认",
        "将先从当前任意位置安全拔高回到标准抓取准备态，稳住后按逆序 reach_high → lift_behind → tuck_back → rest 平稳放回双手自然下垂，并自动恢复 arm_ctrl_mode = 1。",
        async () => {
          try {
            renderRealJob(await api("/api/aspire/real/posture", {action: "return-and-lower", arm: "both", pose: "pre-grasp", confirmed: true}));
            pollRealJob();
          } catch (err) {
            realStatus.textContent = err.message;
          }
        },
      );
    };
  }

  btnLower.onclick = () => {
    openConfirm(
      "安全放回自然垂臂 · 人工确认",
      "将按安全逆序把双臂平稳放回自然垂臂并自动恢复 arm_ctrl_mode = 1。",
      async () => {
        try {
          renderRealJob(await api("/api/aspire/real/posture", {action: "lower", arm: "both", confirmed: true}));
          pollRealJob();
        } catch (err) {
          realStatus.textContent = err.message;
        }
      },
    );
  };


  // ---------------------------------------------------------------------------
  // 独立视图：Harness 系统提示词编辑器
  // ---------------------------------------------------------------------------
  const viewTabs = [...panel.querySelectorAll("[data-aspire-view]")];
  const peList = $("aspire-pe-list");
  const peHistory = $("aspire-pe-history");
  const peTitle = $("aspire-pe-title");
  const peBadge = $("aspire-pe-badge");
  const peMeta = $("aspire-pe-meta");
  const peText = $("aspire-pe-text");
  const peNote = $("aspire-pe-note");
  const peCount = $("aspire-pe-count");
  const peMsg = $("aspire-pe-msg");
  const peSave = $("aspire-pe-save");
  const peRevert = $("aspire-pe-revert");
  const peReset = $("aspire-pe-reset");
  const peDiffBtn = $("aspire-pe-diff");
  const peDiffView = $("aspire-pe-diffview");
  let peData = null;
  let peKey = "l2";
  let peBaseline = "";
  let peLoaded = false;

  function peCurrent() {
    return (peData?.prompts || []).find(item => item.key === peKey) || null;
  }

  function peDirty() {
    return peText && peText.value !== peBaseline;
  }

  function setAspireView(view) {
    const v = view === "prompts" ? "prompts" : (view === "caltool" ? "caltool" : "bench");
    panel.dataset.view = v;
    viewTabs.forEach(b => {
      b.setAttribute("aria-selected", String(b.dataset.aspireView === v));
      b.tabIndex = b.dataset.aspireView === v ? 0 : -1;
    });
    $("aspire-bench-view").hidden = v !== "bench";
    const pv = $("aspire-prompts-view");
    if (pv) pv.hidden = v !== "prompts";
    const cv = $("aspire-caltool-view");
    if (cv) cv.hidden = v !== "caltool";
    try { localStorage.setItem("aspire.view", v); } catch (err) { /* 忽略 */ }
    if (v === "prompts" && (!peLoaded || !peDirty())) loadPrompts();
    if (v === "caltool") loadCalToolState();
  }
  viewTabs.forEach((b, i) => {
    b.onclick = () => setAspireView(b.dataset.aspireView);
    b.onkeydown = ev => {
      const n = viewTabs.length;
      const next = {ArrowRight:(i+1)%n, ArrowLeft:(i+n-1)%n, Home:0, End:n-1}[ev.key];
      if (next == null) return;
      ev.preventDefault();
      viewTabs[next].focus();
      viewTabs[next].click();
    };
  });
  const openCalToolBtn = $("aspire-open-caltool");
  if (openCalToolBtn) openCalToolBtn.onclick = () => setAspireView("caltool");

  // ---------------------------------------------------------------------------
  // 独立视图：相机外参 3+3 解耦标定（6 图点选 + 质量门禁 + 备份回滚）
  // ---------------------------------------------------------------------------
  const ctCaptureSel = $("aspire-ct-capture");
  const ctShoulderInput = $("aspire-ct-shoulder-cm");
  const ctTableZHint = $("aspire-ct-tablez-hint");
  const ctArmModeSel = $("aspire-ct-arm-mode");
  const ctScaleInput = $("aspire-ct-scale");
  const ctKpCount = $("aspire-ct-kp-count");
  const ctClearKps = $("aspire-ct-clear-kps");
  const ctGrid = $("aspire-ct-grid");
  const ctSolveBtn = $("aspire-ct-solve");
  const ctApplyBtn = $("aspire-ct-apply");
  const ctForceChk = $("aspire-ct-force");
  const ctMsg = $("aspire-ct-msg");
  const ctResultCard = $("aspire-ct-result-card");
  const ctPassBadge = $("aspire-ct-pass-badge");
  const ctSummary = $("aspire-ct-summary");
  const ctChecks = $("aspire-ct-checks");
  const ctWarnings = $("aspire-ct-warnings");
  const ctImages = $("aspire-ct-images");
  const ctBackupsSel = $("aspire-ct-backups");
  const ctRollbackBtn = $("aspire-ct-rollback");
  const ctRefreshBtn = $("aspire-ct-refresh");
  const ctCaptureLiveBtn = $("aspire-ct-capture-live");

  let ctShoulderZBase = 0.4245;
  let ctCurrentCapture = null;
  let ctKeypoints = []; // [{tag, joint, u_up, v_up}]
  const ctCanvasRenderers = new Map();

  const CT_JOINT_COLORS = {
    wrist: "#facc15",
    tcp: "#38bdf8",
    pinch: "#fb7185",
  };

  function ctActiveJoint() {
    const checked = panel.querySelector('input[name="aspire-ct-joint"]:checked');
    return checked ? checked.value : "wrist";
  }

  function ctUpdateTableZHint() {
    if (!ctShoulderInput || !ctTableZHint) return;
    const cm = Number(ctShoulderInput.value);
    if (!Number.isFinite(cm)) return;
    const tz = ctShoulderZBase - cm / 100.0;
    ctTableZHint.textContent = `对应机身桌高 table_z = ${tz.toFixed(4)} m（${ctShoulderZBase.toFixed(4)} − ${(cm / 100.0).toFixed(3)}）`;
  }
  if (ctShoulderInput) ctShoulderInput.oninput = ctUpdateTableZHint;

  function ctUpdateKpBadge() {
    if (!ctKpCount) return;
    const n = ctKeypoints.length;
    const posesN = new Set(ctKeypoints.map(k => k.tag)).size;
    ctKpCount.textContent = n >= 3
      ? `已点 ${n} 个点（覆盖 ${posesN} 帧，将走人工关键点 3+3 精解）`
      : `已点 ${n} 个点（少于 3 点时走自动轮廓+深度 3+3）`;
    ctKpCount.dataset.tone = n >= 3 ? "ok" : "";
  }

  function ctRedrawTile(tag) {
    const fn = ctCanvasRenderers.get(tag);
    if (fn) fn();
  }

  function ctRenderPoseGrid(capData) {
    ctCurrentCapture = capData;
    ctKeypoints = Array.isArray(capData?.keypoints) ? capData.keypoints.map(k => ({...k})) : [];
    ctCanvasRenderers.clear();
    ctUpdateKpBadge();
    if (!ctGrid) return;
    const poses = capData?.poses || [];
    if (!poses.length) {
      ctGrid.replaceChildren();
      return;
    }
    const W = Number(capData.width || 640);
    const H = Number(capData.height || 480);

    ctGrid.replaceChildren(...poses.map(pose => {
      const tile = document.createElement("div");
      tile.className = "aspire-cal-tile";

      const head = document.createElement("div");
      head.className = "aspire-cal-tile-head";
      const lbl = document.createElement("strong");
      lbl.textContent = `${pose.tag} (${pose.arm === "left" ? "左臂" : "右臂"})`;
      const clr = document.createElement("button");
      clr.type = "button";
      clr.className = "ghost";
      clr.style.padding = "2px 7px";
      clr.style.fontSize = "11px";
      clr.textContent = "清本图";
      clr.onclick = () => {
        ctKeypoints = ctKeypoints.filter(k => k.tag !== pose.tag);
        ctUpdateKpBadge();
        ctRedrawTile(pose.tag);
      };
      head.append(lbl, clr);

      const wrap = document.createElement("div");
      wrap.className = "aspire-cal-canvas-wrap";
      const canvas = document.createElement("canvas");
      canvas.width = W;
      canvas.height = H;
      const ctx = canvas.getContext("2d");
      const img = new Image();

      const draw = () => {
        ctx.clearRect(0, 0, W, H);
        if (img.complete && img.naturalWidth > 0) {
          ctx.drawImage(img, 0, 0, W, H);
        } else {
          ctx.fillStyle = "#111827";
          ctx.fillRect(0, 0, W, H);
        }
        const mine = ctKeypoints.filter(k => k.tag === pose.tag);
        mine.forEach(kp => {
          const col = CT_JOINT_COLORS[kp.joint] || "#facc15";
          ctx.save();
          ctx.strokeStyle = col;
          ctx.fillStyle = col;
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.moveTo(kp.u_up - 12, kp.v_up);
          ctx.lineTo(kp.u_up + 12, kp.v_up);
          ctx.moveTo(kp.u_up, kp.v_up - 12);
          ctx.lineTo(kp.u_up, kp.v_up + 12);
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(kp.u_up, kp.v_up, 5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.font = "bold 14px sans-serif";
          ctx.fillStyle = "#000";
          ctx.fillRect(kp.u_up + 8, kp.v_up - 16, 56, 18);
          ctx.fillStyle = col;
          ctx.fillText(kp.joint, kp.u_up + 12, kp.v_up - 3);
          ctx.restore();
        });
      };
      ctCanvasRenderers.set(pose.tag, draw);
      img.onload = draw;
      img.src = pose.image_url;

      canvas.onclick = ev => {
        const rect = canvas.getBoundingClientRect();
        const u_up = Math.round(((ev.clientX - rect.left) / rect.width) * W * 10) / 10;
        const v_up = Math.round(((ev.clientY - rect.top) / rect.height) * H * 10) / 10;
        const joint = ctActiveJoint();
        ctKeypoints = ctKeypoints.filter(k => !(k.tag === pose.tag && k.joint === joint));
        ctKeypoints.push({tag: pose.tag, joint, u_up, v_up});
        ctUpdateKpBadge();
        draw();
      };
      canvas.oncontextmenu = ev => {
        ev.preventDefault();
        const joint = ctActiveJoint();
        ctKeypoints = ctKeypoints.filter(k => !(k.tag === pose.tag && k.joint === joint));
        ctUpdateKpBadge();
        draw();
      };

      wrap.append(canvas);
      tile.append(head, wrap);
      return tile;
    }));
  }

  function ctRenderResult(state) {
    if (!ctResultCard) return;
    const cand = state?.candidate;
    const cur = state?.current;
    if (!cand) {
      ctResultCard.hidden = true;
      if (ctApplyBtn) ctApplyBtn.disabled = true;
      return;
    }
    ctResultCard.hidden = false;
    const qrep = cand.quality_report || {};
    const passed = qrep.passed !== false;
    if (ctPassBadge) {
      ctPassBadge.textContent = passed ? "全部质量门禁通过" : `未过门禁（${(qrep.failures || []).length} 项）`;
      ctPassBadge.dataset.tone = passed ? "ok" : "bad";
    }
    if (ctApplyBtn) ctApplyBtn.disabled = false;

    const fmtPos = p => Array.isArray(p) ? `[${p.map(x => Number(x).toFixed(3)).join(", ")}] m` : "—";
    const cards = [
      ["当前生效外参", cur ? `table_z=${Number(cur.table_z_base_m || 0).toFixed(4)} m · scale=${Number(cur.depth_scale || 1).toFixed(4)} · yaw=${Number(cur.yaw_deg || 0).toFixed(1)}° · pos=${fmtPos(cur.pos_in_base)}` : "无"],
      ["候选外参 (3+3)", `table_z=${Number(cand.table_z_base_m || 0).toFixed(4)} m · scale=${Number(cand.depth_scale || 1).toFixed(4)} · pitch=${Number(cand.pitch_down_deg || 0).toFixed(1)}° · yaw=${Number(cand.yaw_deg || 0).toFixed(1)}° · pos=${fmtPos(cand.pos_in_base)}`],
      ["解算模式与手臂", `${cand.method || "3+3"} · arm_mode=${cand.arm_mode || "both"}`],
      ["桌面残差 / 倾角", `std=${Number(cand.table_std_mm || 0).toFixed(2)} mm · 法向倾角=${Number(cand.table_normal_tilt_deg || 0).toFixed(2)}°`],
    ];
    ctSummary.replaceChildren(...cards.map(([k, v]) => {
      const box = document.createElement("div");
      box.className = "aspire-cal-box";
      const s = document.createElement("strong");
      s.textContent = k;
      const t = document.createElement("span");
      t.textContent = v;
      box.append(s, t);
      return box;
    }));

    const checks = Array.isArray(qrep.checks) ? qrep.checks : [];
    ctChecks.replaceChildren(...checks.map(ch => {
      const row = document.createElement("div");
      row.className = "aspire-cal-check-row";
      row.dataset.ok = String(Boolean(ch.ok));
      const left = document.createElement("span");
      left.textContent = `${ch.ok ? "✅" : "❌"} ${ch.label}`;
      const right = document.createElement("span");
      right.textContent = `${ch.value}（要求：${ch.threshold}）`;
      row.append(left, right);
      return row;
    }));

    const warnLines = [...(qrep.failures || []).map(f => "拦截：" + f), ...(qrep.warnings || []).map(w => "提示：" + w)];
    ctWarnings.textContent = warnLines.join(" ｜ ");

    const imgs = [];
    if (state.compare_image_url) imgs.push({url: state.compare_image_url, title: "三份外参 6 格叠加对比（绿=旧备份 / 紫=当前 / 青=候选 / 黄+=点选）"});
    if (state.proof_image_url) imgs.push({url: state.proof_image_url, title: "候选外参 6 格骨架验收图"});
    ctImages.replaceChildren(...imgs.map(({url, title}) => {
      const fig = document.createElement("figure");
      const cap = document.createElement("figcaption");
      cap.style.fontSize = "12px";
      cap.style.marginBottom = "6px";
      cap.textContent = title;
      const im = document.createElement("img");
      im.src = url;
      im.alt = title;
      im.onclick = () => openLightbox(url, title);
      fig.append(cap, im);
      return fig;
    }));
  }

  async function ctLoadSelectedCapture() {
    const cid = ctCaptureSel?.value;
    if (!cid) {
      ctRenderPoseGrid(null);
      return;
    }
    try {
      const cap = await api("/api/aspire/real/calibration/capture?" + new URLSearchParams({id: cid}));
      ctRenderPoseGrid(cap);
    } catch (err) {
      if (ctMsg) ctMsg.textContent = "加载 6 姿态图失败：" + err.message;
    }
  }

  async function loadCalToolState(keepSelection = false) {
    if (!ctCaptureSel) return;
    try {
      const state = await api("/api/aspire/real/calibration/tool");
      if (state.shoulder_z_in_base_m) ctShoulderZBase = Number(state.shoulder_z_in_base_m);
      if (!keepSelection && ctShoulderInput && state.default_shoulder_to_table_cm != null) {
        ctShoulderInput.value = String(state.default_shoulder_to_table_cm);
      }
      ctUpdateTableZHint();

      const prevCid = keepSelection ? ctCaptureSel.value : (state.candidate_capture_id || ctCaptureSel.value);
      const caps = state.captures || [];
      ctCaptureSel.replaceChildren(
        ...(caps.length
          ? caps.map(c => new Option(`${c.id} · ${c.captured_at} (${c.n_poses}帧${c.n_clicked_keypoints ? ` · 已点${c.n_clicked_keypoints}点` : ""})`, c.id))
          : [new Option("暂无 6 姿态标定数据（请先点击右上角现场采集）", "")])
      );
      if (prevCid && [...ctCaptureSel.options].some(o => o.value === prevCid)) {
        ctCaptureSel.value = prevCid;
      }

      const bks = state.backups || [];
      ctBackupsSel.replaceChildren(
        ...(bks.length
          ? bks.map(b => new Option(`${b.name} · ${b.mtime} (table_z=${b.table_z_base_m ?? "?"}, scale=${b.depth_scale ?? "?"})`, b.name))
          : [new Option("暂无历史外参备份", "")])
      );
      if (ctRollbackBtn) ctRollbackBtn.disabled = !bks.length;

      ctRenderResult(state);
      if (!keepSelection || !ctCurrentCapture || ctCurrentCapture.capture_id !== ctCaptureSel.value) {
        await ctLoadSelectedCapture();
      }
    } catch (err) {
      if (ctMsg) ctMsg.textContent = "读取外参标定工具失败：" + err.message;
    }
  }

  if (ctCaptureSel) ctCaptureSel.onchange = ctLoadSelectedCapture;
  if (ctRefreshBtn) ctRefreshBtn.onclick = () => loadCalToolState(false);
  if (ctClearKps) {
    ctClearKps.onclick = () => {
      ctKeypoints = [];
      ctUpdateKpBadge();
      ctCanvasRenderers.forEach(fn => fn());
    };
  }
  if (ctSolveBtn) {
    ctSolveBtn.onclick = async () => {
      const cid = ctCaptureSel?.value;
      if (!cid) {
        ctMsg.textContent = "请先选择一个 6 姿态采集数据集。";
        return;
      }
      ctSolveBtn.disabled = true;
      ctMsg.textContent = "正在离线执行 3+3 解耦外参求解、留一交叉验证与三份叠加对比图生成…";
      try {
        const state = await api("/api/aspire/real/calibration/solve", {
          capture_id: cid,
          shoulder_to_table_cm: Number(ctShoulderInput?.value || 29.0),
          arm_mode: ctArmModeSel?.value || "both",
          fixed_depth_scale: Number(ctScaleInput?.value || 1.0),
          keypoints: ctKeypoints,
        });
        ctRenderResult(state);
        const passed = state.candidate?.quality_report?.passed !== false;
        ctMsg.textContent = passed
          ? "候选外参已生成并通过全部质量门禁！请放大核对下方三份叠加对比图后，点击「确认启用候选外参」。"
          : "候选外参已生成，但存在未通过的质量门禁项（见下方红色条目），未修改当前生效外参。";
      } catch (err) {
        ctMsg.textContent = "解算失败：" + err.message;
      } finally {
        ctSolveBtn.disabled = false;
      }
    };
  }
  if (ctApplyBtn) {
    ctApplyBtn.onclick = async () => {
      ctApplyBtn.disabled = true;
      ctMsg.textContent = "正在备份旧外参并启用候选外参…";
      try {
        const state = await api("/api/aspire/real/calibration/apply", {force: Boolean(ctForceChk?.checked)});
        ctRenderResult(state);
        if (state.calibration) {
          renderCalibration(state.calibration);
        }
        await loadCalToolState(true);
        ctMsg.textContent = "已启用候选外参并自动备份旧外参！标定卡片与顶部 KPI 已同步刷新。";
      } catch (err) {
        ctMsg.textContent = "启用被拦截：" + err.message;
      } finally {
        ctApplyBtn.disabled = false;
      }
    };
  }
  if (ctRollbackBtn) {
    ctRollbackBtn.onclick = async () => {
      const name = ctBackupsSel?.value;
      if (!name) return;
      ctRollbackBtn.disabled = true;
      ctMsg.textContent = `正在回滚到备份 ${name}…`;
      try {
        const state = await api("/api/aspire/real/calibration/rollback", {backup_name: name});
        ctRenderResult(state);
        if (state.calibration) {
          renderCalibration(state.calibration);
        }
        await loadCalToolState(true);
        ctMsg.textContent = `已成功回滚到 ${name}（原生效文件已自动备份）。`;
      } catch (err) {
        ctMsg.textContent = "回滚失败：" + err.message;
      } finally {
        ctRollbackBtn.disabled = false;
      }
    };
  }
  if (ctCaptureLiveBtn) {
    ctCaptureLiveBtn.onclick = () => {
      openConfirm(
        "真机 6 姿态双臂标定采图 · 人工安全确认",
        "将依次控制左臂 3 点 + 右臂 3 点在桌面上方高空（z ≥ 0.33 m、零侧展）停稳采图并自动回垂恢复 mode=1。本次只采集数据落盘，不会自动覆盖当前外参。",
        async () => {
          try {
            const job = await api("/api/aspire/real/calibration/capture_live", {confirmed: true});
            renderRealJob(job);
            ctMsg.textContent = "已启动真机 6 姿态标定采图（约 2 分钟），请等待完成后点击「刷新标定数据」。";
            pollRealJob();
          } catch (err) {
            ctMsg.textContent = "启动采图失败：" + err.message;
          }
        },
      );
    };
  }

  function lineDiff(a, b) {
    const A = a.split("\n");
    const B = b.split("\n");
    const n = A.length;
    const m = B.length;
    const dp = Array.from({length: n + 1}, () => new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        dp[i][j] = A[i] === B[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const out = [];
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (A[i] === B[j]) { out.push([" ", A[i]]); i += 1; j += 1; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(["-", A[i]]); i += 1; }
      else { out.push(["+", B[j]]); j += 1; }
    }
    while (i < n) out.push(["-", A[i++]]);
    while (j < m) out.push(["+", B[j++]]);
    return out;
  }

  function renderPeDiff() {
    const cur = peCurrent();
    if (!cur || !peDiffView || peDiffView.hidden) return;
    const rows = lineDiff(cur.default_text, peText.value);
    const changed = rows.filter(r => r[0] !== " ").length;
    const head = document.createElement("div");
    head.className = "aspire-pe-diff-head";
    head.textContent = changed ? `与内置默认相比：${rows.filter(r => r[0] === "+").length} 行新增 / ${rows.filter(r => r[0] === "-").length} 行删除（红色为默认版本有、当前编辑器里没有）` : "与内置默认版本完全一致。";
    const body = document.createElement("div");
    body.className = "aspire-pe-diff-body";
    // 未改动的长段落折叠，只保留改动附近 2 行上下文
    const keep = rows.map(() => false);
    rows.forEach((r, idx) => {
      if (r[0] === " ") return;
      for (let k = Math.max(0, idx - 2); k <= Math.min(rows.length - 1, idx + 2); k += 1) keep[k] = true;
    });
    let skipped = 0;
    const flushSkip = () => {
      if (!skipped) return;
      const s = document.createElement("div");
      s.className = "aspire-pe-diff-skip";
      s.textContent = `… 省略 ${skipped} 行未改动 …`;
      body.append(s);
      skipped = 0;
    };
    rows.forEach((r, idx) => {
      if (changed && !keep[idx]) { skipped += 1; return; }
      flushSkip();
      const line = document.createElement("div");
      line.className = "aspire-pe-diff-line";
      line.dataset.op = r[0];
      line.textContent = `${r[0]} ${r[1]}`;
      body.append(line);
    });
    flushSkip();
    peDiffView.replaceChildren(head, body);
  }

  function renderPeMeta() {
    const cur = peCurrent();
    if (!cur) return;
    const dirty = peDirty();
    peCount.textContent = `${numFmt(peText.value.length)} 字${dirty ? " · 有未保存修改" : ""}`;
    peSave.disabled = !dirty;
    peRevert.disabled = !dirty;
    peReset.disabled = !cur.is_custom && peText.value === cur.default_text;
    peBadge.textContent = cur.is_custom ? "自定义版本生效中" : "内置默认";
    peBadge.dataset.tone = cur.is_custom ? "warn" : "ok";
    peTitle.textContent = cur.title;
    const metaBits = [`默认来源 ${cur.source_file} · ${cur.const}`];
    if (cur.is_custom) metaBits.push(`最近保存 ${cur.updated_at}${cur.note ? `（${cur.note}）` : ""}`);
    peMeta.textContent = metaBits.join(" ｜ ");
    peList?.querySelectorAll("[data-key]").forEach(b => {
      b.setAttribute("aria-current", String(b.dataset.key === peKey));
      const flag = b.querySelector(".aspire-pe-dirty");
      if (flag) flag.hidden = !(b.dataset.key === peKey && dirty);
    });
  }

  function renderPeHistory() {
    const cur = peCurrent();
    if (!peHistory) return;
    const hist = cur?.history || [];
    if (!hist.length) {
      const pEl = document.createElement("p");
      pEl.className = "aspire-hist-empty";
      pEl.textContent = "暂无历史版本。每次保存或恢复默认时，被替换掉的自定义版本会归档到这里。";
      peHistory.replaceChildren(pEl);
      return;
    }
    peHistory.replaceChildren(...hist.map(h => {
      const row = document.createElement("div");
      row.className = "aspire-pe-hist-item";
      const info = document.createElement("div");
      const strong = document.createElement("strong");
      strong.textContent = h.saved_at || h.archived_at || "未知时间";
      const small = document.createElement("span");
      small.textContent = `${numFmt((h.text || "").length)} 字${h.note ? " · " + h.note : ""}`;
      info.append(strong, small);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ghost";
      btn.textContent = "载入编辑器";
      btn.onclick = () => {
        peText.value = h.text || "";
        peNote.value = `还原 ${h.saved_at || "历史版本"}`;
        renderPeMeta();
        renderPeDiff();
        peMsg.textContent = "已载入历史版本到编辑器，确认无误后点「保存」才会生效。";
      };
      row.append(info, btn);
      return row;
    }));
  }

  function selectPrompt(key, {force = false} = {}) {
    if (!force && key !== peKey && peDirty() && !window.confirm("当前提示词有未保存的修改，切换后会丢失。确定切换吗？")) return;
    peKey = key;
    const cur = peCurrent();
    if (!cur) return;
    peBaseline = cur.text;
    peText.value = cur.text;
    peNote.value = "";
    renderPeMeta();
    renderPeHistory();
    renderPeDiff();
  }

  function renderPeList() {
    if (!peList) return;
    peList.replaceChildren(...(peData?.prompts || []).map(item => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "aspire-pe-item";
      b.dataset.key = item.key;
      const top = document.createElement("span");
      top.className = "aspire-pe-item-top";
      const name = document.createElement("strong");
      name.textContent = item.title;
      const badge = document.createElement("span");
      badge.className = "aspire-badge";
      badge.textContent = item.is_custom ? "自定义" : "默认";
      badge.dataset.tone = item.is_custom ? "warn" : "ok";
      top.append(name, badge);
      const sub = document.createElement("span");
      sub.className = "aspire-pe-item-sub";
      sub.textContent = `${numFmt(item.text.length)} 字${item.is_custom ? " · " + item.updated_at : ""}`;
      const dirty = document.createElement("span");
      dirty.className = "aspire-pe-dirty";
      dirty.textContent = "● 未保存";
      dirty.hidden = true;
      b.append(top, sub, dirty);
      b.onclick = () => selectPrompt(item.key);
      return b;
    }));
  }

  async function loadPrompts() {
    if (!peText) return;
    peMsg.textContent = "正在读取系统提示词…";
    try {
      peData = await api("/api/aspire/prompts");
      peLoaded = true;
      renderPeList();
      selectPrompt(peCurrent() ? peKey : (peData.prompts?.[0]?.key || "l2"), {force: true});
      peMsg.textContent = "修改保存后，正在运行的任务会在模型下一次思考时使用新版本；每轮记录里会标明用的是默认还是自定义版本。";
    } catch (err) {
      peMsg.textContent = `读取失败：${err.message}（若刚更新过代码，需要重启训练台服务后才有此功能）`;
    }
  }

  function applyPromptResponse(data, msg) {
    peData = data;
    renderPeList();
    selectPrompt(peKey, {force: true});
    peMsg.textContent = msg;
  }

  if (peText) {
    peText.addEventListener("input", () => {
      renderPeMeta();
      if (!peDiffView.hidden) {
        clearTimeout(peText._diffTimer);
        peText._diffTimer = setTimeout(renderPeDiff, 250);
      }
    });
    peText.addEventListener("keydown", ev => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        if (!peSave.disabled) peSave.click();
      }
    });
    peSave.onclick = async () => {
      peSave.disabled = true;
      try {
        const data = await api("/api/aspire/prompts/save", {key: peKey, text: peText.value, note: peNote.value});
        applyPromptResponse(data, `已保存（${new Date().toLocaleTimeString("zh-CN", {hour12: false})}）。模型下一次思考起生效。`);
      } catch (err) {
        peMsg.textContent = "保存失败：" + err.message;
        renderPeMeta();
      }
    };
    peRevert.onclick = () => {
      peText.value = peBaseline;
      renderPeMeta();
      renderPeDiff();
      peMsg.textContent = "已撤销未保存的修改。";
    };
    peReset.onclick = async () => {
      if (!window.confirm("恢复为代码里的内置默认提示词？当前自定义版本会归档到历史版本，可随时载入还原。")) return;
      try {
        const data = await api("/api/aspire/prompts/reset", {key: peKey});
        applyPromptResponse(data, "已恢复内置默认版本，原自定义版本已归档。");
      } catch (err) {
        peMsg.textContent = "恢复失败：" + err.message;
      }
    };
    peDiffBtn.onclick = () => {
      peDiffView.hidden = !peDiffView.hidden;
      peDiffBtn.textContent = peDiffView.hidden ? "对比内置默认" : "隐藏对比";
      renderPeDiff();
    };
    window.addEventListener("beforeunload", ev => {
      if (peDirty()) { ev.preventDefault(); ev.returnValue = ""; }
    });
  }

  try {
    setAspireView(localStorage.getItem("aspire.view") || "bench");
  } catch (err) {
    setAspireView("bench");
  }

  // --- 实时三路视频流（复用 /api/live 常驻单 SSH 订阅，约 6 FPS 无闪烁双缓冲） ---
  let liveStreamEnabled = true;
  let liveStreamRunning = false;
  let liveStreamTimer = null;
  const liveCamState = new Map();
  function wristNames() {
    return $("live-wrist-labels")?.value === "raw" ? ["ROS 右路", "ROS 左路"] : ["物理左腕", "物理右腕"];
  }
  document.addEventListener("kuavo-wrist-labels", () => {
    liveCamState.clear();
    for (const box of [snapWristLeft, snapWristRight]) box.replaceChildren("等待画面");
  });
  for (const box of [snapFrame,snapWristLeft,snapWristRight]) {
    box.setAttribute("role","button");
    box.tabIndex = 0;
    box.setAttribute("aria-description","按回车或空格放大画面");
    box.onkeydown = event => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      box.querySelector("img")?.click();
    };
  }
  function markPreviewStale(label) {
    liveCamState.clear();
    for (const box of [snapFrame,snapWristLeft,snapWristRight]) {
      const age = box.querySelector(".aspire-snap-age");
      if (age) {
        age.textContent = label;
        age.dataset.stale = "true";
      }
    }
  }

  function updateLiveCamBox(box, camKey, item, tagText, rot180) {
    if (!box) return;
    if (!item || !Number.isFinite(item.age) || item.age < 0 || item.age > 4) {
      liveCamState.delete(camKey);
      if (!box.querySelector("img") || box.querySelector(".aspire-snap-age")) {
        const tag = document.createElement("span");
        tag.className = "aspire-snap-tag";
        tag.textContent = tagText;
        const msg = document.createElement("span");
        msg.textContent = liveStreamEnabled ? "等待实时画面…" : "实时视频已暂停";
        box.replaceChildren(tag, msg);
      }
      return;
    }
    const prev = liveCamState.get(camKey);
    if (prev && prev.serial === item.serial && (prev.img.isConnected || !prev.img.complete)) {
      const ageEl = box.querySelector(".aspire-snap-age");
      if (ageEl) ageEl.textContent = `LIVE · ${item.age.toFixed(1)}s`;
      return;
    }
    const src = "/api/live/image?" + new URLSearchParams({camera: camKey, serial: item.serial});
    const img = new Image();
    liveCamState.set(camKey, {serial: item.serial, img});
    img.alt = tagText;
    if (rot180) img.className = "rot180";
    img.onload = () => {
      if (liveCamState.get(camKey)?.img !== img) return;
      img.onclick = () => openLightbox(src, tagText + " · 实时画面", rot180);
      const tag = document.createElement("span");
      tag.className = "aspire-snap-tag";
      tag.textContent = tagText;
      const age = document.createElement("span");
      age.className = "aspire-snap-age";
      age.textContent = `LIVE · ${item.age.toFixed(1)}s`;
      box.replaceChildren(img, tag, age);
    };
    img.onerror = () => {
      if (liveCamState.get(camKey)?.img !== img) return;
      liveCamState.delete(camKey);
      const msg = document.createElement("span");
      msg.textContent = tagText + "图像不可用";
      box.replaceChildren(msg);
    };
    img.src = src;
  }

  function stopLiveStream() {
    liveStreamRunning = false;
    clearTimeout(liveStreamTimer);
    liveStreamTimer = null;
  }

  async function pollLiveStream() {
    if (!liveStreamEnabled || panel.hidden || document.hidden) {
      stopLiveStream();
      return;
    }
    liveStreamRunning = true;
    try {
      const res = await api("/api/live?" + new URLSearchParams({cameras: "head_cam_h,wrist_cam_l,wrist_cam_r"}));
      if (!liveStreamEnabled || panel.hidden) return;
      const cams = res.state === "connected" ? (res.cameras || {}) : {};
      renderConnection(res.state || "offline");
      // Kuavo 4 Pro 实机 swapped_wrists: ROS wrist_cam_r = 物理左腕, wrist_cam_l = 物理右腕
      updateLiveCamBox(snapFrame, "head_cam_h", cams.head_cam_h, "头部主视角", true);
      const [leftLabel, rightLabel] = wristNames();
      updateLiveCamBox(snapWristLeft, "wrist_cam_r", cams.wrist_cam_r, leftLabel, false);
      updateLiveCamBox(snapWristRight, "wrist_cam_l", cams.wrist_cam_l, rightLabel, false);

      const motor = res.data?.motor_errors?.age <= 5 ? res.data.motor_errors.value : null;
      const faults = Array.isArray(motor) && motor.length && motor.every(Number.isFinite)
        ? motor.flatMap((c, i) => Math.abs(c) > 0.5 ? [`${i}号=${c}`] : []) : null;
      const joints = res.data?.joints?.age <= 5 ? res.data.joints.value : null;

      if (res.state === "connected") {
        snapBadge.textContent = !faults ? "电机反馈待确认" : faults.length ? `${faults.length} 项电机告警` : "电机未报故障";
        snapBadge.dataset.tone = !faults ? "warn" : faults.length ? "bad" : "ok";
      } else if (res.state === "connecting") {
        snapBadge.textContent = "正在连接实时流…";
        snapBadge.dataset.tone = "warn";
      } else if (res.state === "unconfigured") {
        snapBadge.textContent = "未配置 SSH";
        snapBadge.dataset.tone = "warn";
      } else {
        snapBadge.textContent = "视频流离线";
        snapBadge.dataset.tone = "bad";
      }

      if (Array.isArray(joints) && joints.length >= 26) {
        const fmt = arr => "[" + arr.map(v => Number(v || 0).toFixed(2)).join(", ") + "]";
        snapTelemetry.textContent =
          `实时遥测 · 电机故障：${!faults ? "等待中" : (faults.length ? faults.join("、") : "无（0 故障）")} · ` +
          `左臂(rad)：${fmt(joints.slice(12, 19))} · 右臂(rad)：${fmt(joints.slice(19, 26))}`;
      } else {
        snapTelemetry.textContent = res.error || "尚未收到完整的关节数据。";
      }
    } catch (err) {
      renderConnection("error");
      markPreviewStale("画面中断");
      snapBadge.textContent = "视频流异常";
      snapBadge.dataset.tone = "bad";
      snapTelemetry.textContent = "实时视频流异常：" + err.message;
    }
    if (liveStreamEnabled && !panel.hidden && !document.hidden) {
      liveStreamTimer = setTimeout(pollLiveStream, 220);
    } else {
      liveStreamRunning = false;
    }
  }

  function startLiveStreamIfActive() {
    if (liveStreamEnabled && !panel.hidden && !document.hidden && !liveStreamRunning) {
      pollLiveStream();
    }
  }

  if (streamToggle) {
    streamToggle.onclick = () => {
      liveStreamEnabled = !liveStreamEnabled;
      streamToggle.setAttribute("aria-pressed", String(liveStreamEnabled));
      streamToggle.textContent = liveStreamEnabled ? "暂停画面" : "恢复画面";
      if (liveStreamEnabled) {
        startLiveStreamIfActive();
      } else {
        stopLiveStream();
        renderConnection("paused");
        markPreviewStale("已暂停");
        snapBadge.textContent = "已暂停";
        snapBadge.dataset.tone = "";
      }
    };
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopLiveStream();
    else startLiveStreamIfActive();
  });
  document.addEventListener("kuavo-connection-changed", () => {
    liveCamState.clear();
    if (!panel.hidden) {
      loadRealOverview();
      startLiveStreamIfActive();
    }
  });

  calForm.onsubmit = async ev => {
    ev.preventDefault();
    calMsg.textContent = "正在应用硬限幅标定微调…";
    try {
      const cal = await api("/api/aspire/real/calibration", {
        arm: $("aspire-cal-arm").value,
        grasp_z_above_table_m: $("aspire-cal-z").value,
        surface_ray_offset_m: $("aspire-cal-ray").value,
        reason: $("aspire-cal-reason").value,
      });
      renderCalibration(cal);
      calMsg.textContent = "已应用并持久化手部标定。";
      calForm.reset();
    } catch (err) {
      calMsg.textContent = err.message;
    }
  };

  calReset.onclick = async () => {
    calMsg.textContent = "正在恢复实机验证默认标定…";
    try {
      const cal = await api("/api/aspire/real/calibration", {reset: true});
      renderCalibration(cal);
      calMsg.textContent = "已恢复实机验证默认手部标定参数。";
    } catch (err) {
      calMsg.textContent = err.message;
    }
  };

  // --- 大模型 API 多配置存储 / 选择 / 修改 / 自动检测 ---
  const EFFORT_LABELS = {
    auto_max: "自动最高挡",
    max: "max",
    xhigh: "xhigh",
    very_high: "very_high",
    high: "high",
    medium: "medium",
    low: "low",
    minimal: "minimal",
    none: "none（关闭）",
    default: "服务端默认",
  };
  const DEFAULT_EFFORT_HINT = "默认自动探测模型最高挡；如需提速可选 medium / low，不需要深度思考可选 none。";

  function effortLabel(val) {
    const k = String(val || "auto_max").trim().toLowerCase();
    return EFFORT_LABELS[k] || k;
  }

  function updateEffortHintForModel(modelId) {
    if (!modelEffortHint) return;
    const m = String(modelId || "").trim();
    const supported = m && Array.isArray(detectedModelEfforts[m]) ? detectedModelEfforts[m] : null;
    if (supported && supported.length) {
      modelEffortHint.textContent = `当前模型在 /models 中声明支持：${supported.join(" / ")}（未支持档位会自动回退）。`;
    } else {
      modelEffortHint.textContent = DEFAULT_EFFORT_HINT;
    }
  }

  function setDetectedOptions(models, selectedModel = "") {
    detectedModelsCache = Array.isArray(models) ? [...models] : [];
    const opts = [new Option(
      detectedModelsCache.length ? `已检测到 ${detectedModelsCache.length} 个模型，点击选择…` : "点击右侧「自动检测模型」拉取列表…",
      "",
    )];
    detectedModelsCache.forEach(m => opts.push(new Option(m, m)));
    modelDetectedSelect.replaceChildren(...opts);
    if (selectedModel && detectedModelsCache.includes(selectedModel)) {
      modelDetectedSelect.value = selectedModel;
    }
  }

  let copyKeyFromId = "";

  function resetModelForm() {
    modelForm.reset();
    modelIdInput.value = "";
    copyKeyFromId = "";
    detectedModelEfforts = {};
    if (modelEffortSelect) modelEffortSelect.value = "auto_max";
    updateEffortHintForModel("");
    modelFormTitle.textContent = "新增大模型 API 配置";
    modelKeyInput.placeholder = "输入 sk-...（公网必填，本机/局域网服务可留空）";
    setDetectedOptions([]);
    modelFormMsg.textContent = "";
  }

  function fillModelForm(prof, asCopy = false) {
    modelIdInput.value = asCopy ? "" : prof.id;
    copyKeyFromId = (asCopy && prof.has_key) ? prof.id : "";
    modelNameInput.value = asCopy ? `${prof.name} (副本)` : prof.name;
    modelBaseUrlInput.value = prof.base_url || "";
    modelKeyInput.value = "";
    modelKeyInput.placeholder = prof.has_key
      ? (asCopy
        ? `将自动沿用原配置密钥 (${prof.key_masked})，留空即复用，输入则替换`
        : `已保存密钥 (${prof.key_masked})，留空保留原密钥，输入则覆盖`)
      : "输入 API Key（留空仅限本地/局域网服务）";
    modelSelectNameInput.value = prof.model || "";
    if (modelEffortSelect) {
      const eff = String(prof.reasoning_effort || "auto_max").trim().toLowerCase();
      modelEffortSelect.value = [...modelEffortSelect.options].some(o => o.value === eff) ? eff : "auto_max";
    }
    updateEffortHintForModel(prof.model || "");
    setDetectedOptions(prof.models || [], prof.model || "");
    modelFormTitle.textContent = asCopy ? "基于此配置另存新配置" : `编辑配置：${prof.name}`;
    modelFormMsg.textContent = asCopy
      ? (prof.has_key ? "留空 API Key 将自动复用原配置密钥；修改模型或思考强度后点击保存即可。" : "请补填 API Key 或直接修改参数后保存。")
      : "修改后点击「保存并设为当前」即永久生效。";
    modelPanel.open = true;
    modelNameInput.focus();
  }

  function renderModelProfiles(data) {
    const profiles = data.profiles || [];
    const activeId = data.active_id;
    const st = data.status || {};
    modelSummaryBadge.textContent = st.ready
      ? [st.active_name, st.model || "模型已配置", effortLabel(st.reasoning_effort)].filter(Boolean).join(" · ")
      : "未配置模型";
    modelSummaryBadge.dataset.tone = st.ready ? "ok" : "warn";

    if (!profiles.length) {
      const empty = document.createElement("p");
      empty.textContent = "暂无已保存的大模型 API 配置，请在右侧填写 Base URL 与 API Key 新增。";
      modelListWrap.replaceChildren(empty);
      return;
    }

    modelListWrap.replaceChildren(...profiles.map(prof => {
      const active = prof.id === activeId;
      const item = document.createElement("div");
      item.className = "aspire-model-item";
      item.dataset.active = String(active);

      const head = document.createElement("div");
      head.className = "aspire-model-item-head";
      const name = document.createElement("strong");
      name.textContent = prof.name;
      const badge = document.createElement("span");
      badge.className = "aspire-badge";
      badge.textContent = active ? "当前生效" : (prof.builtin ? "系统密钥环" : "已保存");
      if (active) badge.dataset.tone = "ok";
      head.append(name, badge);

      const meta1 = document.createElement("div");
      meta1.className = "aspire-model-item-meta";
      meta1.textContent = `模型：${prof.model || "未选"} · 思考：${effortLabel(prof.reasoning_effort)} · 密钥：${prof.has_key ? prof.key_masked : "无密钥"}`;
      const meta2 = document.createElement("div");
      meta2.className = "aspire-model-item-meta";
      meta2.textContent = `Base URL：${prof.base_url || "—"}`;

      const actions = document.createElement("div");
      actions.className = "row";
      if (!active) {
        const useBtn = document.createElement("button");
        useBtn.type = "button";
        useBtn.className = "act";
        useBtn.textContent = "设为当前";
        useBtn.onclick = async () => {
          modelFormMsg.textContent = "正在切换生效大模型…";
          try {
            const res = await api("/api/aspire/models/select", {id: prof.id});
            renderModelProfiles(res);
            await loadRealOverview();
            await loadWorkspace();
            modelFormMsg.textContent = `已切换为「${prof.name}」。`;
          } catch (err) {
            modelFormMsg.textContent = err.message;
          }
        };
        actions.append(useBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "ghost";
      editBtn.textContent = prof.builtin ? "复制并修改" : "编辑";
      editBtn.onclick = () => fillModelForm(prof, Boolean(prof.builtin));
      actions.append(editBtn);

      if (!prof.builtin) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "ghost";
        delBtn.textContent = "删除";
        delBtn.onclick = async () => {
          modelFormMsg.textContent = "正在删除配置…";
          try {
            const res = await api("/api/aspire/models/delete", {id: prof.id});
            renderModelProfiles(res);
            if (modelIdInput.value === prof.id) resetModelForm();
            await loadRealOverview();
            await loadWorkspace();
            modelFormMsg.textContent = `已删除「${prof.name}」。`;
          } catch (err) {
            modelFormMsg.textContent = err.message;
          }
        };
        actions.append(delBtn);
      }

      item.append(head, meta1, meta2, actions);
      return item;
    }));
  }

  async function loadModelProfiles() {
    try {
      const data = await api("/api/aspire/models");
      renderModelProfiles(data);
    } catch (err) {
      modelSummaryBadge.textContent = "加载失败";
      modelFormMsg.textContent = err.message;
    }
  }

  openModelsBtn.onclick = () => {
    setAspireView("bench");
    modelPanel.open = true;
    modelPanel.querySelector("summary").focus({preventScroll:true});
    modelPanel.scrollIntoView({block:"start"});
  };
  modelNewBtn.onclick = () => { resetModelForm(); modelNameInput.focus(); };
  modelResetFormBtn.onclick = resetModelForm;
  modelDetectedSelect.onchange = () => {
    if (modelDetectedSelect.value) {
      modelSelectNameInput.value = modelDetectedSelect.value;
      updateEffortHintForModel(modelDetectedSelect.value);
    }
  };
  modelSelectNameInput.addEventListener("input", () => updateEffortHintForModel(modelSelectNameInput.value));

  modelDetectBtn.onclick = async () => {
    const baseUrl = modelBaseUrlInput.value.trim();
    if (!baseUrl) {
      modelFormMsg.textContent = "请先填写 Base URL 再点击自动检测模型。";
      modelBaseUrlInput.focus();
      return;
    }
    modelDetectBtn.disabled = true;
    modelFormMsg.textContent = "正在连接服务端拉取可用模型列表 (/models)…";
    try {
      const res = await api("/api/aspire/models/detect", {
        id: modelIdInput.value,
        copy_key_from: copyKeyFromId,
        base_url: baseUrl,
        api_key: modelKeyInput.value.trim(),
      });
      detectedModelEfforts = (res && typeof res.model_efforts === "object" && res.model_efforts) ? res.model_efforts : {};
      setDetectedOptions(res.models || [], modelSelectNameInput.value.trim() || (res.models || [])[0] || "");
      if (!modelSelectNameInput.value.trim() && res.models?.length) {
        modelSelectNameInput.value = res.models[0];
      }
      updateEffortHintForModel(modelSelectNameInput.value);
      modelFormMsg.textContent = `检测成功！共发现 ${res.count} 个模型（来源：${res.endpoint}），请从下拉框选择或直接修改后保存。`;
    } catch (err) {
      modelFormMsg.textContent = err.message;
    } finally {
      modelDetectBtn.disabled = false;
    }
  };

  modelForm.onsubmit = async ev => {
    ev.preventDefault();
    modelFormMsg.textContent = "正在永久保存配置并设为当前…";
    try {
      const res = await api("/api/aspire/models/save", {
        id: modelIdInput.value,
        copy_key_from: copyKeyFromId,
        name: modelNameInput.value.trim(),
        base_url: modelBaseUrlInput.value.trim(),
        api_key: modelKeyInput.value.trim(),
        model: modelSelectNameInput.value.trim(),
        reasoning_effort: modelEffortSelect ? modelEffortSelect.value : "auto_max",
        models: detectedModelsCache,
        set_active: true,
      });
      renderModelProfiles(res);
      await loadRealOverview();
      await loadWorkspace();
      modelKeyInput.value = "";
      copyKeyFromId = "";
      modelFormMsg.textContent = "已永久保存并设为当前生效的大模型 API！";
    } catch (err) {
      modelFormMsg.textContent = err.message;
    }
  };

  // --- 原有离线仿真、水瓶点云、Bag 复核与技能库（折叠区完整保留） ---
  const status = $("aspire-status");
  const result = $("aspire-result");
  const refresh = $("aspire-refresh");
  const canvas = $("aspire-cloud");
  const yaw = $("aspire-yaw");
  const pitch = $("aspire-pitch");
  let centered = [];
  let scale = 1;
  let loaded = false;
  let polling;
  let traceRequest = 0;
  const runs = $("aspire-runs");
  const guides = $("aspire-guides");
  const taskButtons = [...panel.querySelectorAll("[data-aspire-mode]")];
  const evolutionModel = $("aspire-evolution-model");
  let modelReady = false;

  function drawCloud() {
    const context = canvas.getContext("2d");
    const angle = Number(yaw.value) * Math.PI / 180;
    const elevation = Number(pitch.value) * Math.PI / 180;
    const cos = Math.cos(angle), sin = Math.sin(angle);
    const up = Math.cos(elevation), down = Math.sin(elevation);
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = "#6ee7d5";
    for (const [x, y, z] of centered) {
      const horizontal = x * cos - y * sin;
      const vertical = z * up - (x * sin + y * cos) * down;
      context.fillRect(canvas.width / 2 + horizontal * scale, canvas.height / 2 - vertical * scale, 2.3, 2.3);
    }
  }

  async function load() {
    if (refresh.disabled) return;
    refresh.disabled = true;
    status.textContent = "正在读取仿真记录…";
    try {
      const run = await api("/api/aspire");
      const media = view => "/api/aspire/media?" + new URLSearchParams({run: run.run, view});
      const {points, frame} = await api(media("cloud"));
      const center = [0, 0, 0];
      for (const point of points) {
        point.forEach((value, axis) => { center[axis] += value / points.length; });
      }
      centered = points.map(point => point.map((value, axis) => value - center[axis]));
      const radius = centered.reduce((max, point) => Math.max(max, Math.hypot(...point)), 0);
      scale = (canvas.height * 0.39) / (radius || 1);
      for (const view of ["rgb", "depth", "mask"]) {
        $("aspire-" + view).src = media(view);
      }
      $("aspire-cloud-title").textContent = "瓶子点云 · " + frame;
      drawCloud();
      status.textContent = `${run.width}×${run.height} · ${run.points.toLocaleString("zh-CN")} 个点 · 仿真表面误差 P95 ${run.error_mm.toFixed(2)} 毫米`;
      result.hidden = false;
      loaded = true;
    } catch (error) {
      status.textContent = error.message;
      result.hidden = true;
      loaded = false;
    } finally {
      refresh.disabled = false;
    }
  }

  function renderReview(review) {
    $("aspire-review").hidden = !review;
    $("aspire-review-status").textContent = review
      ? "左腕画面可见狗靠近机械手，抓取结果待复核。"
      : "暂无 Release Bag 回放索引。";
    if (!review) return;
    const samples = $("aspire-review-samples");
    const frame = $("aspire-review-frame");
    const camera = $("aspire-review-camera");
    const previousFrame = frame.value;
    samples.replaceChildren(new Option("选择抽查时间", ""), ...review.samples.map(
      sample => new Option(sample.time_s.toFixed(2) + " 秒", sample.frame),
    ));
    frame.max = review.frame_count - 1;
    frame.value = previousFrame;
    function updateImage() {
      const sample = review.samples.find(item => item.frame === Number(frame.value));
      samples.value = sample ? frame.value : "";
      $("aspire-review-position").textContent = "第 " + frame.value + " 帧" +
        (sample ? " · " + sample.time_s.toFixed(2) + " 秒" : "");
      $("aspire-review-image").dataset.camera = camera.value;
      $("aspire-review-image").src = "/api/aspire/review-image?" +
        new URLSearchParams({frame: frame.value, camera: camera.value});
    }
    samples.onchange = () => {
      if (samples.value !== "") frame.value = samples.value;
      updateImage();
    };
    frame.oninput = camera.onchange = updateImage;
    updateImage();
  }

  function selectedRun() {
    const [mode, run] = runs.value.split("/");
    return {mode, run};
  }

  async function loadTrace() {
    const request = ++traceRequest;
    const summary = $("aspire-trace-summary");
    const calls = $("aspire-trace-calls");
    const output = $("aspire-trace-result");
    const video = $("aspire-isaac-video");
    const cubeGrid = $("aspire-cube-grid");
    const videoStatus = $("aspire-isaac-video-status");
    output.hidden = true;
    video.hidden = true;
    if (cubeGrid) {
      cubeGrid.hidden = true;
      cubeGrid.removeAttribute("src");
    }
    videoStatus.hidden = true;
    if (video.hasAttribute("src")) {
      video.removeAttribute("src");
      video.load();
    }
    calls.replaceChildren();
    $("aspire-save-skill").disabled = !runs.value;
    if (!runs.value) {
      summary.textContent = "暂无离线仿真运行记录。";
      return;
    }
    summary.textContent = "正在读取追踪…";
    try {
      const selection = selectedRun();
      const {outcome, events, calls: entries, result: evaluation, has_video: hasVideo, has_summary_grid: hasSummaryGrid} = await api(
        "/api/aspire/trace?" + new URLSearchParams(selection),
      );
      if (request !== traceRequest) return;
      const success = {true: "成功", false: "失败"}[outcome.task_success] ?? "未评估";
      summary.textContent = (outcome.program_ok ? "程序完成" : "程序失败") +
        " · 任务结果" + success + " · " + events.length + " 条事件";
      if (evaluation?.metric === "mask_iou") {
        const names = {absolute_red: "绝对红色阈值", relative_red: "相对红色阈值"};
        const format = values => Object.entries(values).map(([name, value]) =>
          names[name] + " " + (value * 100).toFixed(1) + "%",
        ).join("  ");
        output.textContent = "分割掩膜 IoU\n开发场景  " + format(evaluation.mean.development) +
          "\n留出场景  " + format(evaluation.mean.held_out) +
          "\n按开发场景选出  " + names[evaluation.selected_on_development];
        output.hidden = false;
      }
      if (evaluation?.metric === "search_iou") {
        const percent = value => (value * 100).toFixed(1) + "%";
        output.textContent = "候选来源 " + (evaluation.source === "model" ? "模型" : "本地变异") +
          " · 评测 " + evaluation.candidates + " 个不同候选\n" +
          "开发场景 IoU " + percent(evaluation.development) + "\n" +
          "留出场景 IoU " + percent(evaluation.held_out) +
          "（初始规则 " + percent(evaluation.baseline_held_out) + "）\n" +
          "选中代码\n" + evaluation.selected;
        output.hidden = false;
      }
      if (evaluation?.metric === "bottle_grasp") {
        const format = cases => cases.filter(item => item.success).length + "/" + cases.length;
        const development = evaluation.cases.filter(item => item.split === "development");
        const heldOut = evaluation.cases.filter(item => item.split === "held_out");
        const rows = evaluation.cases.map(item => {
          const label = (item.split === "held_out" ? "留出" : "开发") + " " + item.case;
          if (!item.success) return label + " · 失败 · " + item.failure_reasons.join("、");
          return label + " · 最低离桌 " + (item.hold_clearance_m * 100).toFixed(1) + " cm";
        });
        output.textContent = [
          "开发瓶位 " + format(development) + " · 留出瓶位 " + format(heldOut),
          "夹持保持 " + evaluation.hold_s + " 秒",
          ...rows,
        ].join("\n");
        output.hidden = false;
      }
      if (evaluation?.metric === "cube_stack_loop") {
        const bDev = evaluation.baseline_development;
        const bHo = evaluation.baseline_held_out;
        const sDev = evaluation.selected_development;
        const sHo = evaluation.selected_held_out;
        const rows = [...(sDev?.cases || []), ...(sHo?.cases || [])].map(item => {
          const tag = (item.split === "held_out" ? "留出 " : "开发 ") + item.case_id;
          if (!item.success) return tag + " · 失败 · " + (item.failure_reasons || []).join("、");
          return tag + " · 通过 · 抬升 " + (item.max_yellow_lift_m * 100).toFixed(1) +
            " cm · 叠高 " + (item.final_dz_m * 100).toFixed(1) + " cm · 偏移 " + (item.final_dxy_m * 100).toFixed(1) + " cm";
        });
        output.textContent = [
          "模式 " + evaluation.mode + " · 轮次 " + evaluation.rounds_run + " · 评测候选 " + evaluation.candidates_evaluated + " 个",
          "基线程序：开发 " + bDev.passed + "/" + bDev.total + " · 留出 " + bHo.passed + "/" + bHo.total,
          "智能体选中（" + evaluation.selected_source + "）：开发 " + sDev.passed + "/" + sDev.total + " · 留出 " + sHo.passed + "/" + sHo.total,
          ...rows,
          "\n选中控制程序：\n" + (evaluation.selected_program || ""),
        ].join("\n");
        output.hidden = false;
      }
      if (evaluation?.metric === "foam_box_loop") {
        const bDev = evaluation.baseline_development;
        const bHo = evaluation.baseline_held_out;
        const sDev = evaluation.selected_development;
        const sHo = evaluation.selected_held_out;
        const rows = [...(sDev?.cases || []), ...(sHo?.cases || [])].map(item => {
          const tag = (item.split === "held_out" ? "留出 " : "开发 ") + item.case_id + " (" + item.expected_arm + ")";
          if (!item.success) return tag + " · 失败 · " + (item.diagnoses || []).join("；");
          return tag + " · 通过 · 抬升 " + (item.max_block_lift_m * 100).toFixed(1) +
            " cm · 盒倾角 " + item.box_tilt_deg.toFixed(1) + "° · 撞壁 " + item.box_wall_hit_steps + " 步";
        });
        const ref = evaluation.real_bag_reference;
        const refLine = ref
          ? ("真机参照：" + ref.total_clips + " 段（左 " + ref.physical_left_count + " / 右 " + ref.physical_right_count + "，复核通过 " + ref.reviewed_success_count + "）")
          : null;
        output.textContent = [
          "模式 " + evaluation.mode + " · 轮次 " + evaluation.rounds_run + " · 评测候选 " + evaluation.candidates_evaluated + " 个",
          ...(refLine ? [refLine] : []),
          "基线程序：开发 " + bDev.passed + "/" + bDev.total + " · 留出 " + bHo.passed + "/" + bHo.total,
          "智能体选中（" + evaluation.selected_source + "）：开发 " + sDev.passed + "/" + sDev.total + " · 留出 " + sHo.passed + "/" + sHo.total,
          ...rows,
          "\n选中控制程序：\n" + (evaluation.selected_program || ""),
        ].join("\n");
        output.hidden = false;
      }
      if (hasSummaryGrid && cubeGrid) {
        cubeGrid.src = "/api/aspire/cube-grid?" + new URLSearchParams({run: selection.run, mode: selection.mode});
        cubeGrid.hidden = false;
      }
      if (hasVideo) {
        video.src = "/api/aspire/isaac-video?" + new URLSearchParams({run: selection.run});
        video.hidden = false;
      } else if (evaluation?.metric === "isaac_replay") {
        videoStatus.textContent = "这次运行没有录制画面。";
        videoStatus.hidden = false;
      }
      calls.replaceChildren(...entries.map(entry => {
        const detail = document.createElement("details");
        const title = document.createElement("summary");
        const body = document.createElement("pre");
        title.textContent = entry.name;
        body.textContent = JSON.stringify({输入: entry.input, 输出: entry.output, 错误: entry.error}, null, 2);
        detail.append(title, body);
        return detail;
      }));
    } catch (error) {
      if (request === traceRequest) summary.textContent = error.message;
    }
  }

  function renderSkills(skills) {
    $("aspire-skills").replaceChildren(...skills.map(skill => {
      const item = document.createElement("li");
      const open = document.createElement("button");
      const value = skill.mode + "/" + skill.run;
      open.type = "button";
      open.className = "ghost";
      open.textContent = "查看对应追踪";
      open.disabled = ![...runs.options].some(option => option.value === value);
      open.onclick = () => {
        runs.value = value;
        loadTrace();
        runs.focus();
      };
      item.append(skill.title + " · 待验证 · " + skill.note + " ", open);
      return item;
    }));
  }

  function renderTask(task) {
    const running = task.status === "running";
    taskButtons.forEach(button => {
      button.disabled = running || ((button.dataset.aspireMode === "repair" || button.dataset.aspireMode === "cube_loop" || button.dataset.aspireMode === "box_loop") && !modelReady);
    });
    evolutionModel.disabled = running || !modelReady;
    $("aspire-task-status").textContent = {
      idle: "选择一个离线仿真任务运行。",
      running: "离线仿真任务运行中…",
      finished: "离线仿真任务已完成。",
      failed: "离线仿真任务失败。请查看日志。",
    }[task.status];
    const log = $("aspire-task-log");
    log.textContent = task.log ?? "";
    log.hidden = !task.log;
  }

  async function loadWorkspace() {
    try {
      const data = await api("/api/aspire/workspace");
      modelReady = data.model.ready;
      $("aspire-model-status").textContent = data.model.message;
      renderReview(data.review);
      const previous = runs.value;
      runs.replaceChildren(...data.runs.map(run => new Option(
        run.label + " · " + new Date(run.started_at).toLocaleString("zh-CN") +
          (run.ok ? "" : " · 失败"),
        run.mode + "/" + run.run,
      )));
      if ([...runs.options].some(option => option.value === previous)) runs.value = previous;
      if (!guides.options.length) {
        guides.replaceChildren(new Option("选择技能主题", ""), ...Object.entries(data.guides).map(
          ([key, label]) => new Option(label, key),
        ));
      }
      renderSkills(data.skills);
      renderTask(data.task);
      loadTrace();
      if (data.task.status === "running") pollTask();
    } catch (error) {
      $("aspire-task-status").textContent = error.message;
    }
  }

  function pollTask() {
    clearTimeout(polling);
    polling = setTimeout(async () => {
      try {
        const {task} = await api("/api/aspire/task");
        renderTask(task);
        if (task.status === "running") pollTask();
        else {
          if (task.status === "finished") runs.value = "";
          await loadWorkspace();
          if (task.status === "finished" && task.mode === "sim") load();
        }
      } catch (error) {
        await loadWorkspace();
        $("aspire-task-status").textContent = error.message;
      }
    }, 1200);
  }

  for (const button of taskButtons) {
    button.onclick = async () => {
      taskButtons.forEach(item => { item.disabled = true; });
      try {
        renderTask(await api("/api/aspire/start", {
          mode: button.dataset.aspireMode, use_model: evolutionModel.checked && modelReady,
        }));
        pollTask();
      } catch (error) {
        await loadWorkspace();
        $("aspire-task-status").textContent = error.message;
      }
    };
  }
  runs.onchange = loadTrace;
  guides.onchange = async () => {
    const view = $("aspire-guide");
    const key = guides.value;
    view.hidden = !key;
    if (!key) return;
    view.textContent = "正在读取上游资料…";
    try {
      const guide = await api("/api/aspire/guide?" + new URLSearchParams({key}));
      if (guides.value === key) view.textContent = guide.text;
    } catch (error) {
      if (guides.value === key) view.textContent = error.message;
    }
  };
  $("aspire-skill-form").onsubmit = async event => {
    event.preventDefault();
    const title = $("aspire-skill-title");
    const note = $("aspire-skill-note");
    const statusEl = $("aspire-skill-status");
    try {
      await api("/api/aspire/skills", {...selectedRun(), title: title.value, note: note.value});
      event.target.reset();
      statusEl.textContent = "已保存待验证技能。";
      const data = await api("/api/aspire/workspace");
      renderSkills(data.skills);
    } catch (error) {
      statusEl.textContent = error.message;
    }
  };

  yaw.addEventListener("input", drawCloud);
  pitch.addEventListener("input", drawCloud);
  $("aspire-reset").onclick = () => {
    yaw.value = 28;
    pitch.value = 22;
    drawCloud();
  };
  refresh.onclick = () => { load(); loadWorkspace(); };
  realRefresh.onclick = () => { loadModelProfiles(); loadRealOverview(); loadWorkspace(); };

  document.addEventListener("kuavo-tab", ({detail}) => {
    if (detail === "aspire") {
      loadModelProfiles();
      loadRealOverview();
      if (!loaded) load();
      loadWorkspace();
      startLiveStreamIfActive();
    } else {
      stopLiveStream();
    }
  });
  if (!panel.hidden) {
    loadModelProfiles();
    loadRealOverview();
    load();
    loadWorkspace();
    startLiveStreamIfActive();
  }
})();
