(() => {
  const panel = $("aspire");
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
      summary.textContent = "暂无运行记录。";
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
        const format = (cases) => cases.filter(item => item.success).length + "/" + cases.length;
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
      if (evaluation?.metric === "isaac_preflight") {
        output.textContent = "CPU 场景预检 · " + evaluation.case_ids.length + " 个瓶位\n" +
          evaluation.joint_count + " 个活动关节 · " + evaluation.mesh_count + " 个网格\n" +
          "PhysX 抓取待验证";
        output.hidden = false;
      }
      if (evaluation?.metric === "isaac_replay") {
        output.textContent = evaluation.case_id + " · 按已知瓶位回放\n" +
          "保持阶段最低离桌 " + (evaluation.hold_clearance_m * 100).toFixed(1) + " cm\n" +
          (evaluation.clearance_met ? "夹持接触待验证" : "未达到抓取净空要求");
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
      idle: "选择一个本地任务运行。",
      running: "本地任务运行中…",
      finished: "本地任务已完成。",
      failed: "本地任务失败。请查看日志。",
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
    const status = $("aspire-skill-status");
    try {
      await api("/api/aspire/skills", {...selectedRun(), title: title.value, note: note.value});
      event.target.reset();
      status.textContent = "已保存待验证技能。";
      const data = await api("/api/aspire/workspace");
      renderSkills(data.skills);
    } catch (error) {
      status.textContent = error.message;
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
  document.addEventListener("kuavo-tab", ({detail}) => {
    if (detail === "aspire") {
      if (!loaded) load();
      loadWorkspace();
    }
  });
  if (!panel.hidden) { load(); loadWorkspace(); }
})();
