// 只读运行时间线。保留每轮流式文本、证据、编译结果和原始记录，切换任务时丢弃过时的响应。
function createAspireTimeline({api, realRunsSelect, openLightbox, collectionStages, THINKING_STAGES, numFmt}) {
  const realRunMeta = $("aspire-real-run-meta");
  const realTimeline = $("aspire-real-timeline");
  let realRunReq = 0;
  let selectedDetail = null;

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

  const streamPanels = new Map();
  let streamTimer = null;
  let streamPollActive = false;
  let animFrame = 0;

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
      fallback: false, unavailable: false, liveChars: null,
      setLive(r) {
        this.live = Boolean(r && r.in_progress);
        this.stage = r?.live_stage || "";
        el.dataset.live = this.live ? "true" : "false";
        el.dataset.stage = this.stage;
        if (r && r.in_progress) this.liveChars = [r.live_reasoning_chars, r.live_content_chars, r.live_segment, r.live_max_segments];
        if (!this.live) {
          followBtn.hidden = true;
          this.unavailable = false;
        }
        // 旧服务或旧运行记录没有全文流时，退回到「最近 1200 字片段」
        if (this.live && (this.unavailable || !r?.stream_available) && r?.live_reasoning_tail) {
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
        if (!panes.r.len && !panes.r.pending && this.live && !this.unavailable) {
          panes.r.box.dataset.empty = this.stage === "capturing" ? "正在采图，模型马上开始思考…" : "等待模型输出…";
        } else if (panes.r.len || panes.r.pending) {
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
        if (this.busy || this.unavailable) return;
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
          if (!this.loadedOnce && this.live) this.unavailable = true;
          if (!this.loadedOnce) panes.r.box.dataset.empty = "读取本轮文字记录失败";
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
    if (streamPollActive) return;
    streamPollActive = true;
    clearTimeout(streamTimer);
    streamTimer = setTimeout(streamPollTick, 0);
  }

  async function streamPollTick() {
    const live = [...streamPanels.values()].filter(p => p.live && !p.fallback && !p.unavailable && p.runId === realRunsSelect.value);
    if (!live.length) {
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
        grasp_feedback_diagnosis: r.grasp_feedback_diagnosis,
        decision: r.decision,
        resolved_3d: r.resolved_3d,
        hand_events: r.execution?.hand_events,
        skill_report: r.skill_report,
        applied_calibration_patch: r.applied_calibration_patch,
        new_camera_calibration: r.new_camera_calibration,
        stop_reason: r.stop_reason,
        human_guidance_received: r.human_guidance_received,
        memory_ops_applied: r.memory_ops_applied,
        stream_available: r.stream_available,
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
      streamPanels.clear();
      seenRoundCards.clear();
      container.replaceChildren();
      realRunMeta.textContent = "还没有运行记录。完成预演后可查看规划落点，开启录制后可查看验收与导出结果。";
      return;
    }
    if (!silent) {
      lastRenderedRunKey = "";
      lastRenderedStructSig = "";
      container.replaceChildren();
      realRunMeta.textContent = "正在读取任务记录…";
      seenRoundCards.clear();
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
        r.live_segment, r.live_max_segments,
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
          const outcome = r.plan_rejected ? "方案未通过" : r.plan_summary ? "已生成方案" : "未记录编译结果";
          const retries = r.compile_retries ? ` · 重试 ${r.compile_retries} 次` : "";
          codeSum.textContent = `查看本轮 Python 策略代码 · ${outcome}${retries}`;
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
        if (r.skill_report) metrics.push(r.skill_report.ok ? "低桌抓取技能：已松手，需看图确认入盒" : `低桌抓取技能未完成：${r.skill_report.error}`);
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
        skill_report: r.skill_report,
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

  return {load: loadRealRunDetail, get selected() { return selectedDetail; }, statusTone, liveStageLabel};
}
