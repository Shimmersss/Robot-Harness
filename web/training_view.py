"""本机任务与 SSH 转发的训练机任务共用的结果摘要。"""

import re

from web import training_remote

PROGRESS = re.compile(r"\b(\d+)/(\d+)\s*\[")
# GR00T（transformers）写 learning_rate，LeRobot 写 lr:7.8e-05。
LEARNING_RATE = re.compile(r"""\b(?:learning_rate|lr)['"]?\s*[:=]\s*([\d.]+(?:[eE][-+]?\d+)?)""")
# pipeline/eval/smolvla_infer_check.py 的输出行。
EVALUATION = re.compile(r"帧 (\d+)：输出形状 \(([\d, ]+)\)，有限值 (True|False)，平均绝对误差 (.+)")
EVAL_GROUP = re.compile(r"(left_arm|left_hand|right_arm|right_hand) ([\d.]+)")
EXCEPTION_LINE = re.compile(r"^[\w.]+(?:Error|Exception):")
ERROR_LINE = re.compile(r"^(?:错误|失败)[：:]")


def remote_api(route, params=None):
    try:
        return training_remote.api(route, params)
    except training_remote.RemoteError as exc:
        raise ValueError(str(exc)) from exc


def evaluation(log):
    rows = []
    for frame, shape, finite, groups in EVALUATION.findall(log):
        rows.append({"frame": int(frame), "shape": shape, "finite": finite == "True",
                     "errors": {name: float(value) for name, value in EVAL_GROUP.findall(groups)}})
    if not rows:
        return None
    names = ("left_arm", "left_hand", "right_arm", "right_hand")
    mean = {name: sum(row["errors"].get(name, 0) for row in rows) / len(rows) for name in names}
    return {"rows": rows, "mean": mean}


def add_summary(detail):
    job = detail["job"]
    log = detail["log"]
    points = detail.get("points") or []
    progress = [int(step) for step, total in PROGRESS.findall(log) if int(total) == job["params"]["steps"]]
    steps = max(progress, default=None)
    if points:
        steps = max(steps or 0, int(points[-1][0]))
    if job["status"] == "finished" and detail.get("checkpoint_step") is not None:
        steps = detail["checkpoint_step"]
    elif job["status"] == "finished" and detail.get("checkpoint"):
        # 旧版训练台只返回路径。
        match = re.search(r"checkpoint-(\d+)$", detail["checkpoint"])
        if match:
            steps = int(match[1])
    if steps is not None:
        steps = min(steps, job["params"]["steps"])
    error = None
    if job["status"] in ("failed", "lost"):
        lines = [line.strip() for line in reversed(log.splitlines())]
        error = next((line for line in lines if EXCEPTION_LINE.match(line)), None)
        error = error or next((line for line in lines if ERROR_LINE.match(line)), None)
        if not error and "CUDA out of memory" in log:
            error = "显存不足（CUDA out of memory）"
        error = error or job.get("error") or (
            f"进程退出码 {job['returncode']}，日志里没有找到明确的错误行" if job.get("returncode") is not None
            else "训练台重启期间任务结束，退出码未知")
    rates = LEARNING_RATE.findall(log)
    detail["summary"] = {
        "steps": steps, "total_steps": job["params"]["steps"],
        "latest_loss": points[-1][1] if points else None,
        "learning_rate": rates[-1] if rates else None,
        "seconds": max(0, job["ended"] - job["started"]) if job.get("ended") else None,
        "error": error,
    }
    detail["evaluation"] = evaluation(log)
    return detail
