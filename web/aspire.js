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
  const modelResetFormBtn = $("aspire-model-reset-form");
  const modelFormMsg = $("aspire-model-form-msg");
  let detectedModelsCache = [];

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
  const btnStop = $("aspire-btn-stop");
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
  let activePresetId = "fold_clothes";
  let pendingConfirmAction = null;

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
    if (!presets || !presets.length) return;
    presetsWrap.replaceChildren(...presets.map(p => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "aspire-preset";
      btn.setAttribute("aria-pressed", String(p.id === activePresetId));

      const head = document.createElement("div");
      head.className = "aspire-preset-head";
      const title = document.createElement("span");
      title.textContent = p.title;
      const badge = document.createElement("span");
      badge.className = "aspire-badge";
      badge.textContent = p.badge || "通用";
      if (p.id === "block_in_box") badge.dataset.tone = "ok";
      head.append(title, badge);

      const desc = document.createElement("p");
      desc.textContent = p.summary;

      btn.append(head, desc);
      btn.onclick = () => {
        activePresetId = p.id;
        promptInput.value = p.prompt;
        armSelect.value = p.default_arm || "auto";
        if ([...roundsSelect.options].some(o => Number(o.value) === Number(p.default_max_rounds))) {
          roundsSelect.value = String(p.default_max_rounds);
        }
        [...presetsWrap.children].forEach(c => c.setAttribute("aria-pressed", "false"));
        btn.setAttribute("aria-pressed", "true");
      };
      return btn;
    }));
    if (!promptInput.value.trim()) {
      const def = presets.find(p => p.id === activePresetId) || presets[0];
      promptInput.value = def.prompt;
      roundsSelect.value = String(def.default_max_rounds || 3);
    }
  }

  function renderSnapshot(snap) {
    if (!snap) {
      snapBadge.textContent = "未采集";
      snapBadge.dataset.tone = "";
      snapTelemetry.textContent = "尚未采集现场画面。点击左侧「只读体检 & 拍场景」可在零运动下查看 28 轴电机状态与头部实拍。";
      return;
    }
    const faults = snap.motor_faults || [];
    const ok = snap.ok && faults.length === 0;
    snapBadge.textContent = ok ? "0 故障 · " + snap.captured_at : "存在告警 · " + snap.captured_at;
    snapBadge.dataset.tone = ok ? "ok" : "bad";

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

    if (snap.image_url) {
      fillCamBox(snapFrame, snap.image_url, "头部主视角", "无头部画面", "最新头部转正主视角");
    }
    if (snapWristLeft) {
      fillCamBox(snapWristLeft, snap.wrist_left_url, "物理左腕", "未收到左腕画面", "最新物理左腕相机实拍");
    }
    if (snapWristRight) {
      fillCamBox(snapWristRight, snap.wrist_right_url, "物理右腕", "未收到右腕画面", "最新物理右腕相机实拍");
    }
    const fmt = arr => Array.isArray(arr) ? "[" + arr.map(v => Number(v).toFixed(2)).join(", ") + "]" : "—";
    snapTelemetry.textContent =
      `电机故障：${faults.length ? JSON.stringify(faults) : "无（0 故障）"} · ` +
      `左臂(rad)：${fmt(snap.left_arm_q)} · 右臂(rad)：${fmt(snap.right_arm_q)}`;
  }

  function renderCalibration(cal) {
    if (!cal) return;
    const cam = cal.camera || {};
    const hand = cal.hand || {};
    const items = [
      ["头部相机外参 & 深度尺度", cam.ready ? `depth_scale=${Number(cam.depth_scale || 1).toFixed(4)} · 俯仰 ${Number(cam.pitch_down_deg || 0).toFixed(1)}°` : "未标定"],
      ["标定桌面高度 / 平整度", cam.ready && cam.table_z_base_m != null ? `table_z=${Number(cam.table_z_base_m).toFixed(4)} m · std=${Number(cam.table_std_mm || 0).toFixed(2)} mm` : "—"],
      ["左右手三指捏合中心 (local)", `L=${JSON.stringify(hand.left_pinch_local)} · R=${JSON.stringify(hand.right_pinch_local)}`],
      ["抓取高度 & 视线面心补偿", `grasp_z=+${(Number(hand.grasp_z_above_table_m || 0.02) * 100).toFixed(1)} cm · ray=+${(Number(hand.surface_ray_offset_m || 0.026) * 100).toFixed(1)} cm`],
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
  }

  function renderRealJob(job) {
    if (!job) return;
    const running = job.status === "running";
    const robotOk = Boolean(realOverviewData?.robot?.configured);
    const modelOk = Boolean(realOverviewData?.model?.ready);

    btnDryRun.disabled = running || !robotOk || !modelOk;
    btnLive.disabled = running || !robotOk || !modelOk;
    btnStop.disabled = !running;
    btnSnapshot.disabled = running || !robotOk;
    btnRaise.disabled = running || !robotOk;
    if (btnReturnReady) btnReturnReady.disabled = running || !robotOk;
    if (btnReturnLower) btnReturnLower.disabled = running || !robotOk;
    btnLower.disabled = running || !robotOk;

    const mapLabel = {
      idle: ["待命", "ok"],
      running: [job.dry_run ? "规划预演中…" : `真机执行中 (第 ${job.round}/${job.max_rounds} 轮)`, "run"],
      finished: ["最近任务已完成", "ok"],
      failed: ["最近任务异常中止", "bad"],
    }[job.status] || [job.status, "warn"];

    $("aspire-kpi-job").textContent = mapLabel[0];
    $("aspire-kpi-job-meta").textContent = job.run_id ? `运行号 ${job.run_id}` : "先预演、确认后再执行";
    setDot("aspire-dot-job", mapLabel[1]);
    realStatus.textContent = job.message || "";

    const evs = job.events || [];
    realEvents.hidden = evs.length === 0;
    if (evs.length) {
      realEvents.replaceChildren(...evs.map(e => {
        const line = document.createElement("div");
        line.textContent = `[${e.time || "--:--:--"}] [${String(e.stage || "info").toUpperCase()}] ${e.message || ""}`;
        return line;
      }));
      realEvents.scrollTop = realEvents.scrollHeight;
    }
  }

  function statusTone(st) {
    if (st === "done_verified_by_model" || st === "done") return ["模型视觉终验 DONE", "ok"];
    if (st === "dry_run_completed") return ["Dry-Run 预演完成", "ok"];
    if (st === "stopped_by_user") return ["用户安全中止", "warn"];
    if (st === "running") return ["运行中", "warn"];
    return [st || "已结束", ""];
  }

  async function loadRealRunDetail(runId) {
    const req = ++realRunReq;
    const container = realTimeline;
    container.replaceChildren();
    if (!runId) {
      realRunMeta.textContent = "暂无真机多轮进化记录。运行一次预演或真机任务后会显示在这里。";
      return;
    }
    realRunMeta.textContent = "正在读取真机进化记录…";
    try {
      const detail = await api("/api/aspire/real/run?" + new URLSearchParams({id: runId}));
      if (req !== realRunReq) return;
      const [stText] = statusTone(detail.status);
      realRunMeta.textContent =
        `${detail.dry_run ? "[仅规划预演] " : "[真机运行] "}${detail.task_prompt} · 状态：${stText} · 共 ${detail.rounds_executed} 轮`;

      const cards = (detail.rounds || []).map(r => {
        const card = document.createElement("div");
        card.className = "aspire-round-card";

        const head = document.createElement("div");
        head.className = "aspire-round-head";
        const title = document.createElement("div");
        title.className = "aspire-round-title";
        const rdBadge = document.createElement("span");
        rdBadge.className = "aspire-badge";
        rdBadge.textContent = `Round ${r.round}`;
        const stageText = document.createElement("span");
        stageText.textContent = r.task_stage || `第 ${r.round} 轮`;
        title.append(rdBadge, stageText);

        const actBadge = document.createElement("span");
        actBadge.className = "aspire-badge";
        actBadge.textContent = r.action || "unknown";
        if (r.action === "done") actBadge.dataset.tone = "ok";
        else if (r.plan_rejected) actBadge.dataset.tone = "bad";
        else actBadge.dataset.tone = "warn";
        head.append(title, actBadge);
        card.append(head);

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
        if (r.grasp_feedback_diagnosis?.grasp_status) metrics.push(`抓取检测: ${r.grasp_feedback_diagnosis.grasp_status}`);
        if (r.applied_calibration_patch) metrics.push("已应用标定微调");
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

        // 视觉证据画廊
        const imgs = [];
        const addImg = (rel, label) => {
          if (!rel) return;
          const url = "/api/aspire/real/image?" + new URLSearchParams({run: runId, path: rel});
          imgs.push({url, label});
        };
        addImg(r.preview_image, "头部 3D 落点 / 路径预览");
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
            plan_summary: r.plan_summary,
            hand_events: r.execution?.hand_events,
          },
          null,
          2,
        );
        det.append(sum, pre);
        card.append(det);
        return card;
      });
      container.replaceChildren(...cards);
    } catch (err) {
      if (req === realRunReq) realRunMeta.textContent = err.message;
    }
  }

  async function loadRealOverview(preferredRunId = null) {
    try {
      const data = await api("/api/aspire/real/overview");
      realOverviewData = data;

      // KPI 1: 模型
      $("aspire-kpi-model").textContent = data.model.ready ? (data.model.model || "模型 API 就绪") : "模型未就绪";
      $("aspire-kpi-model-meta").textContent = data.model.message || "点击上方配置大模型 API";
      setDot("aspire-dot-model", data.model.ready ? "ok" : "bad");

      // KPI 2: 机器人 SSH
      const r = data.robot || {};
      $("aspire-kpi-robot").textContent = r.configured ? r.target : "未配置下位机 SSH";
      $("aspire-kpi-robot-meta").textContent = r.configured
        ? `端口 ${r.port}${r.interface ? " · 网卡 " + r.interface : ""}`
        : "请先在「实时机器人」保存 SSH 连接";
      setDot("aspire-dot-robot", r.configured ? "ok" : "warn");
      btnGotoLive.hidden = Boolean(r.configured);

      // KPI 3: 标定
      const cam = data.calibration?.camera || {};
      $("aspire-kpi-cal").textContent = cam.ready ? `depth_scale ${Number(cam.depth_scale || 1).toFixed(4)}` : "缺少头部外参标定";
      $("aspire-kpi-cal-meta").textContent = cam.ready && cam.table_z_base_m != null
        ? `桌面 z=${Number(cam.table_z_base_m).toFixed(3)} m · 精度 ${Number(cam.table_std_mm || 0).toFixed(2)} mm`
        : "请先完成手眼标定";
      setDot("aspire-dot-cal", cam.ready ? "ok" : "warn");

      renderPresets(data.presets || []);
      renderSnapshot(data.snapshot);
      renderCalibration(data.calibration);
      renderRealJob(data.job);
      renderMemory(data.memory || []);

      const prev = preferredRunId || realRunsSelect.value;
      const runList = data.runs || [];
      realRunsSelect.replaceChildren(...runList.map(item => {
        const [stText] = statusTone(item.status);
        const tag = item.dry_run ? "[预演]" : "[真机]";
        return new Option(`${tag} ${item.run_id} · ${stText} (${item.rounds_executed}轮)`, item.run_id);
      }));
      if (prev && [...realRunsSelect.options].some(o => o.value === prev)) {
        realRunsSelect.value = prev;
      }
      await loadRealRunDetail(realRunsSelect.value);

      if (data.job?.status === "running") pollRealJob();
    } catch (err) {
      realStatus.textContent = "读取真机工作台状态失败：" + err.message;
    }
  }

  function pollRealJob() {
    clearTimeout(realPollTimer);
    realPollTimer = setTimeout(async () => {
      try {
        const {job} = await api("/api/aspire/real/job");
        renderRealJob(job);
        if (job.status === "running") {
          pollRealJob();
        } else {
          await loadRealOverview(job.run_id || null);
        }
      } catch (err) {
        realStatus.textContent = err.message;
      }
    }, 1200);
  }

  realRunsSelect.onchange = () => loadRealRunDetail(realRunsSelect.value);

  btnGotoLive.onclick = () => {
    const liveTab = document.querySelector('nav button[data-tab="live"]');
    if (liveTab) liveTab.click();
  };

  btnSnapshot.onclick = async () => {
    btnSnapshot.disabled = true;
    realStatus.textContent = "正在通过免密 SSH 做只读体检并抓拍头部画面（零运动）…";
    try {
      const snap = await api("/api/aspire/real/snapshot", {});
      renderSnapshot(snap);
      realStatus.textContent = snap.ok && !(snap.motor_faults || []).length
        ? "只读体检通过（0 故障），已刷新最新头部实拍。"
        : "只读体检完成，请注意右侧状态告警。";
    } catch (err) {
      realStatus.textContent = "只读体检失败：" + err.message;
    } finally {
      btnSnapshot.disabled = false;
    }
  };

  function renderMemory(items) {
    if (!memList || !memCount) return;
    memCount.textContent = `${items.length} 条经验`;
    if (!items.length) {
      const p = document.createElement("p");
      p.textContent = "暂无已沉淀经验。运行一次 L2 真机反思进化后，ASPIRE 总结的教训会自动保存在这里。";
      memList.replaceChildren(p);
      return;
    }
    memList.replaceChildren(...items.map(it => {
      const row = document.createElement("div");
      row.className = "aspire-mem-item";
      const body = document.createElement("div");
      const main = document.createElement("div");
      main.style.fontWeight = "600";
      main.textContent = it.lesson;
      const meta = document.createElement("div");
      meta.style.fontSize = "12px";
      meta.style.color = "var(--muted)";
      meta.style.marginTop = "3px";
      meta.textContent = `${it.source === "human" ? "人工补充" : "ASPIRE 自反思"} · ${it.created_at || ""}${it.root_cause ? " · 根因：" + it.root_cause : ""}`;
      body.append(main, meta);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "ghost";
      del.style.padding = "4px 9px";
      del.style.fontSize = "12px";
      del.textContent = "删除";
      del.onclick = async () => {
        try {
          const res = await api("/api/aspire/real/memory/delete", {id: it.id});
          renderMemory(res.memory || []);
        } catch (err) {
          if (memMsg) memMsg.textContent = err.message;
        }
      };
      row.append(body, del);
      return row;
    }));
  }

  if (memForm) {
    memForm.onsubmit = async ev => {
      ev.preventDefault();
      const val = memInput.value.trim();
      if (!val) return;
      try {
        const res = await api("/api/aspire/real/memory/add", {lesson: val});
        renderMemory(res.memory || []);
        memInput.value = "";
        memMsg.textContent = "已保存到本机反思记忆库。";
      } catch (err) {
        memMsg.textContent = err.message;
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
    try {
      const job = await api("/api/aspire/real/start", {
        task_prompt: taskPrompt,
        engine: engineSelect ? engineSelect.value : "l2",
        arm: armSelect.value,
        max_rounds: Number(roundsSelect.value),
        dry_run: dryRun,
        confirmed,
      });
      renderRealJob(job);
      pollRealJob();
    } catch (err) {
      realStatus.textContent = "启动失败：" + err.message;
    }
  }

  btnDryRun.onclick = () => launchRealLoop(true, false);
  btnLive.onclick = () => {
    const promptPreview = promptInput.value.trim().slice(0, 80);
    openConfirm(
      "真机 ASPIRE 自主执行 · 人工安全确认",
      `即将由 DeepSeek-V4.1-Flash 在真实 Kuavo 4 Pro 上执行最多 ${roundsSelect.value} 轮闭环（手臂策略：${armSelect.value}）。任务：「${promptPreview}」`,
      () => launchRealLoop(false, true),
    );
  };

  btnStop.onclick = async () => {
    try {
      renderRealJob(await api("/api/aspire/real/stop", {}));
    } catch (err) {
      realStatus.textContent = err.message;
    }
  };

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

  // --- 实时三路视频流（复用 /api/live 常驻单 SSH 订阅，约 6 FPS 无闪烁双缓冲） ---
  let liveStreamEnabled = true;
  let liveStreamRunning = false;
  let liveStreamTimer = null;
  const liveCamState = new Map();

  function updateLiveCamBox(box, camKey, item, tagText, rot180) {
    if (!box) return;
    if (!item || item.age > 4) {
      if (!box.querySelector("img")) {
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
    if (prev && prev.serial === item.serial) {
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
      const cams = res.cameras || {};
      // Kuavo 4 Pro 实机 swapped_wrists: ROS wrist_cam_r = 物理左腕, wrist_cam_l = 物理右腕
      updateLiveCamBox(snapFrame, "head_cam_h", cams.head_cam_h, "头部主视角", true);
      updateLiveCamBox(snapWristLeft, "wrist_cam_r", cams.wrist_cam_r, "物理左腕", false);
      updateLiveCamBox(snapWristRight, "wrist_cam_l", cams.wrist_cam_l, "物理右腕", false);

      const motor = res.data?.motor_errors?.age <= 5 ? res.data.motor_errors.value : null;
      const faults = Array.isArray(motor) ? motor.flatMap((c, i) => Math.abs(Number(c || 0)) > 0.5 ? [`${i}号=${c}`] : []) : null;
      const joints = res.data?.joints?.age <= 5 ? res.data.joints.value : null;

      if (res.state === "connected") {
        const ok = !faults || faults.length === 0;
        snapBadge.textContent = ok ? "LIVE 实时 · 0 故障" : `LIVE 告警 · ${faults.length} 项故障`;
        snapBadge.dataset.tone = ok ? "ok" : "bad";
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
      } else if (res.error) {
        snapTelemetry.textContent = "实时视频流提示：" + res.error;
      }
    } catch (err) {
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
      streamToggle.textContent = liveStreamEnabled ? "实时视频：开" : "实时视频：暂停";
      if (liveStreamEnabled) {
        startLiveStreamIfActive();
      } else {
        stopLiveStream();
        snapBadge.textContent = "实时视频已暂停";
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

  function resetModelForm() {
    modelForm.reset();
    modelIdInput.value = "";
    modelFormTitle.textContent = "新增大模型 API 配置";
    modelKeyInput.placeholder = "输入 sk-...（公网必填，本机/局域网服务可留空）";
    setDetectedOptions([]);
    modelFormMsg.textContent = "";
  }

  function fillModelForm(prof, asCopy = false) {
    modelIdInput.value = asCopy ? "" : prof.id;
    modelNameInput.value = asCopy ? `${prof.name} (副本)` : prof.name;
    modelBaseUrlInput.value = prof.base_url || "";
    modelKeyInput.value = "";
    modelKeyInput.placeholder = (!asCopy && prof.has_key)
      ? `已保存密钥 (${prof.key_masked})，留空保留原密钥，输入则覆盖`
      : "输入 API Key（留空仅限本地/局域网服务）";
    modelSelectNameInput.value = prof.model || "";
    setDetectedOptions(prof.models || [], prof.model || "");
    modelFormTitle.textContent = asCopy ? "基于此配置另存新配置" : `编辑配置：${prof.name}`;
    modelFormMsg.textContent = asCopy ? "请补填 API Key 或直接修改参数后保存。" : "修改后点击「保存并设为当前」即永久生效。";
    modelPanel.open = true;
    modelNameInput.focus();
  }

  function renderModelProfiles(data) {
    const profiles = data.profiles || [];
    const activeId = data.active_id;
    const st = data.status || {};
    modelSummaryBadge.textContent = st.ready ? (st.active_name + " · " + st.model) : "未配置模型";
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
      meta1.textContent = `模型：${prof.model || "未选"} · 密钥：${prof.has_key ? prof.key_masked : "无密钥"}`;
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
    modelPanel.open = true;
    modelPanel.scrollIntoView({behavior: "smooth", block: "nearest"});
  };
  modelNewBtn.onclick = () => { resetModelForm(); modelNameInput.focus(); };
  modelResetFormBtn.onclick = resetModelForm;
  modelDetectedSelect.onchange = () => {
    if (modelDetectedSelect.value) modelSelectNameInput.value = modelDetectedSelect.value;
  };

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
        base_url: baseUrl,
        api_key: modelKeyInput.value.trim(),
      });
      setDetectedOptions(res.models || [], modelSelectNameInput.value.trim() || (res.models || [])[0] || "");
      if (!modelSelectNameInput.value.trim() && res.models?.length) {
        modelSelectNameInput.value = res.models[0];
      }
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
        name: modelNameInput.value.trim(),
        base_url: modelBaseUrlInput.value.trim(),
        api_key: modelKeyInput.value.trim(),
        model: modelSelectNameInput.value.trim(),
        models: detectedModelsCache,
        set_active: true,
      });
      renderModelProfiles(res);
      await loadRealOverview();
      await loadWorkspace();
      modelKeyInput.value = "";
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
