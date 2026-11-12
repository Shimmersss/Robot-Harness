"""本机任务与 SSH 转发的训练机任务共用的结果摘要。"""

import json
import os
import re
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

PROGRESS = re.compile(r"\b(\d+)/(\d+)\s*\[")
LEARNING_RATE = re.compile(r"""\blearning_rate['"]?\s*[:=]\s*([\d.eE+-]+)""")


def remote_api(route, params=None):
    port = os.environ.get("KUAVO_TRAINING_PORT")
    if not port:
        raise ValueError("未配置训练机 SSH 转发")
    port = int(port)
    if not 1 <= port <= 65535:
        raise ValueError("训练机转发端口无效")
    url = f"http://127.0.0.1:{port}/api/{route}"
    if params:
        url += "?" + urlencode(params)
    with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
        return json.load(response)


def add_summary(detail):
    job = detail["job"]
    log = detail["log"]
    points = detail.get("points") or []
    progress = [int(step) for step, total in PROGRESS.findall(log) if int(total) == job["params"]["steps"]]
    steps = max(progress, default=None)
    if job["status"] == "finished" and detail.get("checkpoint"):
        match = re.search(r"checkpoint-(\d+)$", detail["checkpoint"])
        if match:
            steps = int(match[1])
    error = None
    if job["status"] in ("failed", "lost"):
        error = next((line.strip() for line in reversed(log.splitlines())
                      if re.match(r"^[\w.]+(?:Error|Exception):", line.strip())), None)
        error = error or job.get("error")
    rates = LEARNING_RATE.findall(log)
    detail["summary"] = {
        "steps": steps, "total_steps": job["params"]["steps"],
        "latest_loss": points[-1][1] if points else None,
        "learning_rate": rates[-1] if rates else None,
        "seconds": max(0, job["ended"] - job["started"]) if job.get("ended") else None,
        "error": error,
    }
    return detail
