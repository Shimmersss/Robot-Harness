"""独立的 ASPIRE 3.0 离线页面。只处理本机仿真实验，不加载现场服务或 SSH 配置。"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse
import webbrowser

from pipeline.aspire.lab_v3 import DEFAULT_ROOT, Lab
from web.web_assets import STATIC_TYPES

WEB = Path(__file__).resolve().parent
PREFIX = "/api/aspire3/"
ASSETS = {path: STATIC_TYPES[path] for path in (
    "/aspire3.html", "/aspire3.js", "/aspire3.css", "/workbench.css", "/appearance.js", "/icons.svg",
)}


def _brief(record):
    return {key: value for key, value in record.items() if key not in ("episodes", "raw")}


def get(lab: Lab, action, q):
    job = q.get("id")
    if action == "catalog":
        return lab.catalog()
    if action == "experiment":
        return lab.detail(job)
    if action == "episode":
        return lab.episode(job, q.get("episode"))
    if action == "frame":
        return lab.frame(job, q.get("episode"), int(q.get("index", "-1")))
    if action == "skills":
        rows = lab.memory().search(arm=q.get("arm", ""), query=q.get("query", "")[:200],
                                   task=q.get("task", ""), scene=q.get("scene", ""))
        return {"skills": [_brief(s) for s in rows]}
    if action == "history":
        return {"versions": [_brief(s) for s in lab.memory().history(q.get("skill_id"))]}
    if action == "diff":
        diff = lab.memory().compare(q.get("skill_id"), int(q.get("a", "0")), int(q.get("b", "0")))
        return {**diff, "before": _brief(diff["before"]), "after": _brief(diff["after"])}
    raise ValueError("未找到该查询")


def post(lab: Lab, action, body):
    job = body.get("id")
    if action == "start":
        return lab.start(body)
    if action == "resume":
        return lab.resume(job)
    if action == "cancel":
        return lab.cancel(job)
    if action == "replay":
        return lab.replay(job, body.get("episode"))
    if action == "save":
        return _brief(lab.save(job))
    if action in ("pin", "rollback"):
        store = lab.memory()
        fn = store.pin if action == "pin" else store.rollback
        return _brief(fn(body.get("skill_id"), body.get("version")))
    raise ValueError("未找到该操作")


def dispatch(handler, lab: Lab, url, body=None):
    action = url.path[len(PREFIX):]
    try:
        if body is not None:
            if not isinstance(body, dict):
                raise ValueError("请求应为 JSON 对象")
            data = post(lab, action, body)
        else:
            data = get(lab, action, {key: values[0] for key, values in parse_qs(url.query).items()})
        if isinstance(data, Path):
            return handler.send_data(data.read_bytes(), "image/png")
        return handler.send_json(data)
    except (ValueError, KeyError, TypeError, OverflowError, OSError, ImportError) as exc:
        return handler.send_json({"error": str(exc)}, 422)


class OfflineHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_data(self, data, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; form-action 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200):
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_data(encoded, "application/json; charset=utf-8", status)

    def _local(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        return (re.fullmatch(r"(localhost|127[.]0[.]0[.]1)(:[0-9]+)?", host)
                and (not origin or origin == "http://" + host))

    def do_GET(self):
        if not self._local():
            return self.send_json({"error": "请在本机打开实验台"}, 403)
        url = urlparse(self.path)
        path = url.path if url.path != "/" else "/aspire3.html"
        if path in ASSETS:
            return self.send_data((WEB / path[1:]).read_bytes(), ASSETS[path])
        if path.startswith(PREFIX):
            return dispatch(self, self.server.lab, url)
        if path == "/favicon.ico":
            return self.send_data(b"", "image/x-icon", 204)
        return self.send_json({"error": "未找到"}, 404)

    def do_POST(self):
        url = urlparse(self.path)
        if not self._local() or not url.path.startswith(PREFIX):
            return self.send_json({"error": "仅支持本机离线实验"}, 403)
        if self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "只接受 JSON 请求"}, 415)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 16384:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send_json({"error": "实验参数无效"}, 400)
        return dispatch(self, self.server.lab, url, body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), OfflineHandler) as server:
        server.lab = Lab(args.root)
        url = f"http://127.0.0.1:{server.server_port}/"
        print("ASPIRE 3.0 本机离线实验台", url, flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
