"""概览页的流程导航：汇总从连接机器人到训练结果每一步的真实状态。

只读。下位机录制列表和训练机信息较慢，分别缓存，失败时把原因显示在对应步骤上。
"""

from pathlib import Path
import time

from web import episodes, live, robot_ssh, training_remote, training_view

STATUS = {"queued": "排队中", "preparing": "准备中", "stopping": "停止中", "running": "运行中", "finished": "已完成", "failed": "失败", "stopped": "已停止", "lost": "中断"}
ROBOT_BAGS = {"at": 0, "key": None, "value": None, "error": None}
REMOTE_JOB = {}


def robot_state():
    feed = live.feed
    selected, _ = feed.connection()
    config = selected or robot_ssh.default_profile()
    with feed.lock:
        received, error, ssh_ready = feed.received, feed.error, feed.ssh_ready
    fresh = received is not None and time.monotonic() - received < 5
    return config, fresh, error, ssh_ready


def robot_bags(config):
    key = (config["target"], config.get("port"), config.get("interface"))
    now = time.monotonic()
    if ROBOT_BAGS["key"] != key or now - ROBOT_BAGS["at"] > 60:
        ROBOT_BAGS.update(at=now, key=key, value=None, error=None)
        try:
            selected, _ = live.feed.connection()
            ROBOT_BAGS["value"] = robot_ssh.list_bags(selected)
        except Exception as exc:  # 只影响这一步的提示
            ROBOT_BAGS["error"] = str(exc) or type(exc).__name__
    return ROBOT_BAGS["value"], ROBOT_BAGS["error"]


def latest_remote_detail(job):
    key = (job["id"], job["status"])
    hit = REMOTE_JOB.get("value")
    if REMOTE_JOB.get("key") == key and (job["status"] != "running" or time.monotonic() - REMOTE_JOB["at"] < 10):
        return hit
    detail = training_view.add_summary(training_remote.api("job", {"id": job["id"]}, timeout=8))
    REMOTE_JOB.update(key=key, value=detail, at=time.monotonic())
    return detail


def format_gpu(line):
    parts = [part.strip() for part in line.split(",")]
    try:
        return f"已用 {float(parts[2].split()[0]) / 1024:.1f} / {float(parts[1].split()[0]) / 1024:.1f} GB"
    except (IndexError, ValueError):
        return line


def step(key, title, state, detail, tab=None, action=None):
    return {"key": key, "title": title, "state": state, "detail": detail, "tab": tab, "action": action}


def collect(cfg, datasets, local_jobs):
    steps = []
    config, fresh, error, ssh_ready = robot_state()
    if not config:
        steps.append(step("robot", "连接机器人", "todo", "还没有选择下位机 SSH。", "live", "设置连接"))
    elif fresh:
        steps.append(step("robot", "连接机器人", "done", f"{config['target']} 在线，ROS 数据实时更新。", "live", "实时机器人"))
    elif error:
        steps.append(step("robot", "连接机器人", "error", f"{config['target']}：{error}", "live", "查看诊断"))
    else:
        steps.append(step("robot", "连接机器人", "todo",
                          f"{config['target']} 已选择，打开实时页后开始连接。" if not ssh_ready else "等待 ROS 数据。",
                          "live", "实时机器人"))

    local_bags = episodes.list_bags(cfg["bags_path"])
    local_names = {Path(item["file"]).name for item in local_bags}
    if config:
        bags, bag_error = robot_bags(config)
    else:
        bags, bag_error = None, None
    # recording_preflight 是录制脚本的静止试录，不算演示。
    demos = [item for item in bags or [] if not item["file"].startswith("recording_preflight/")]
    if bags is not None and not bag_error:
        bags = demos
    if bags:
        pending = [item for item in bags if Path(item["file"]).name not in local_names]
        latest = Path(bags[0]["file"]).name
        steps.append(step("record", "录制演示", "done",
                          f"下位机已保存 {len(bags)} 段演示，最新 {latest}。新演示需要现场遥操。", "live", "现场流程"))
        steps.append(step("download", "下载到 Mac", "active" if pending else "done",
                          f"还有 {len(pending)} 段未下载。" if pending else f"下位机的 {len(bags)} 段都已在本机。",
                          "recordings", "下载 Bag"))
    else:
        steps.append(step("record", "录制演示", "error" if bag_error else "todo",
                          f"读取下位机录制失败：{bag_error}" if bag_error else "连接下位机后显示已保存的录制。",
                          "live", "现场流程"))
        steps.append(step("download", "下载到 Mac", "done" if local_bags else "todo",
                          f"本机导入目录有 {len(local_bags)} 个 Bag。", "recordings", "下载 Bag"))

    items = episodes.list_episodes(cfg["episodes_path"])
    imported_files = {Path(item["file"]).name for item in items}
    not_imported = sorted(local_names - imported_files)
    reviewed = [item for item in items if item["outcome"] != "unreviewed"]
    success = [item for item in items if item["outcome"] == "success"]
    steps.append(step("import", "导入与检查", "active" if not_imported else "done" if items else "todo",
                      (f"已导入 {len(items)} 段，{sum(i['quality'] == 'passed' for i in items)} 段通过数据检查。"
                       + (f"还有 {len(not_imported)} 个 Bag 未导入。" if not_imported else "")),
                      "recordings", "导入录制"))
    steps.append(step("review", "人工复核", "done" if items and len(reviewed) == len(items) else "active" if items else "todo",
                      f"已复核 {len(reviewed)} / {len(items)} 段，其中成功 {len(success)} 段。",
                      "recordings", "回放复核"))

    v3 = [d for d in datasets if d["version"] == "v3.0"]
    v21 = [d for d in datasets if d["version"] == "v2.1"]
    steps.append(step("export", "导出数据集", "done" if v3 else "todo",
                      f"LeRobot v3 {len(v3)} 个，GR00T v2.1 {len(v21)} 个。", "exports", "导出"))

    remote_settings = training_remote.settings()
    remote, remote_error = None, None
    if remote_settings["configured"] or remote_settings["fixed_port"]:
        try:
            remote = training_remote.overview(max_age=20)
        except Exception as exc:
            remote_error = str(exc) or type(exc).__name__
    if remote:
        remote_names = {d["name"] for d in remote["datasets"]}
        local_names = {d["name"] for d in v3 + v21}
        verified = set()
        for name in remote_names & local_names:
            sync = training_remote.sync_status(name) or {}
            if sync.get("state") == "done" and sync.get("root") == remote.get("datasets_path"):
                verified.add(name)
        steps.append(step("sync", "同步到训练机", "active" if local_names - verified else "done" if local_names else "todo",
                          f"本轮已核对 {len(verified)} 个，同名待核对 {len(local_names & remote_names - verified)} 个，"
                          f"待同步 {len(local_names - remote_names)} 个。",
                          "datasets", "核对数据集"))
        jobs = remote["jobs"]
        gpus = "；".join(format_gpu(line) for line in remote["env"]["gpus"])
    else:
        message = remote_error or "还没有填写训练机连接。"
        steps.append(step("sync", "同步到训练机", "error" if remote_error else "todo", message, "train", "训练机连接"))
        jobs = local_jobs
        gpus = ""
    trained = [job for job in jobs if job["template"] != "selftest"]
    running = [job for job in trained if job["status"] in ("running", "queued", "preparing", "stopping")]
    if running:
        steps.append(step("train", "训练", "active", f"{running[0]['label']} {STATUS[running[0]['status']]}（{running[0]['id']}）。", "jobs", "查看任务"))
    elif trained:
        last = trained[0]
        state = {"finished": "done", "failed": "error", "lost": "error"}.get(last["status"], "todo")
        steps.append(step("train", "训练", state, f"最近一次 {last['label']} · {STATUS.get(last['status'], last['status'])}（{last['id']}）。"
                          + (f" 显卡 {gpus}" if gpus else ""), "jobs", "查看任务"))
    else:
        steps.append(step("train", "训练", "todo", "还没有训练任务。" + (f" 显卡 {gpus}" if gpus else ""), "train", "新建训练"))

    finished = [job for job in trained if job["status"] == "finished"]
    result = None
    if finished and remote:
        try:
            detail = latest_remote_detail(finished[0])
        except Exception as exc:
            steps.append(step("result", "结果", "error", f"读取训练结果失败：{exc}", "jobs", "查看任务"))
        else:
            summary, evaluation = detail["summary"], detail.get("evaluation")
            text = f"{finished[0]['label']} 第 {summary['steps']} 步"
            if summary["latest_loss"] is not None:
                text += f"，loss {summary['latest_loss']:.3f}"
            if evaluation:
                valid = evaluation["valid_windows"]
                text += f"，离线推理有效窗口 {valid}/{len(evaluation['rows'])}"
                if valid:
                    text += "，平均误差 " + "、".join(
                        f"{k} {v:.3f}" for k, v in evaluation["mean"].items() if v is not None)
                else:
                    text += "，无有效结果"
            text += "。" if detail.get("checkpoint") else "，没有找到检查点。"
            steps.append(step("result", "结果", "done" if detail.get("checkpoint") else "error", text, "jobs", "查看结果"))
            result = {"job": finished[0]["id"], "checkpoint": detail.get("checkpoint")}
    else:
        steps.append(step("result", "结果", "todo", "训练完成后显示检查点和离线推理误差。", "jobs", "任务"))
    return {"steps": steps, "result": result}
