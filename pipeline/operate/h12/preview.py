"""Read-only status and latest JPEG over Wi-Fi, with on-demand camera fallback."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import cv2
import rospy
from sensor_msgs.msg import CompressedImage

from common import CONFIG, OPERATE, ROOT, RUN, read_json, recent
from dispatch import lock
from nas_upload import NasUploader

sys.path.insert(0, str(OPERATE / "quest_usb_video"))
from composite import CAMERAS, compose, store_image
from preview_frame import CACHE


def _bags_root():
    return ROOT / "bags"


def _active_bag_path():
    try:
        bag_file = ROOT / ".console-record/record.bag"
        pid_file = ROOT / ".console-record/record.pid"
        if pid_file.is_file() and bag_file.is_file():
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)
            return Path(bag_file.read_text().strip()).resolve()
    except (OSError, ValueError):
        pass
    return None


def resolve_bag_path(rel_path):
    if not isinstance(rel_path, str):
        raise ValueError("无效的文件路径")
    parts = Path(rel_path).parts
    if (
        len(parts) != 2
        or any(p in ("", ".", "..") or p.startswith(".") or "/" in p or "\\" in p for p in parts)
        or not parts[1].endswith(".bag")
    ):
        raise ValueError("仅允许操作已保存的 .bag 文件")
    root = _bags_root().resolve()
    target = root / parts[0] / parts[1]
    if target.is_symlink() or not target.is_file():
        raise FileNotFoundError("文件不存在")
    resolved = target.resolve()
    if resolved.parent.parent != root:
        raise ValueError("路径超出录制目录")
    active_path = _active_bag_path()
    if active_path is not None and resolved == active_path:
        raise RuntimeError("该文件正在录制中，禁止操作")
    return "%s/%s" % (parts[0], parts[1]), resolved


uploader = NasUploader(resolve_bag_path)


def list_bags():
    root = _bags_root()
    items = []
    trash_count = 0
    if root.is_dir():
        trash_dir = root / ".trash"
        if trash_dir.is_dir():
            for task_dir in trash_dir.iterdir():
                if task_dir.is_dir() and not task_dir.is_symlink():
                    for f in task_dir.iterdir():
                        if f.is_file() and not f.is_symlink() and f.name.endswith(".bag"):
                            trash_count += 1
        active_path = _active_bag_path()
        for task_dir in root.iterdir():
            if not task_dir.is_dir() or task_dir.is_symlink() or task_dir.name.startswith("."):
                continue
            for f in task_dir.iterdir():
                if not f.is_file() or f.is_symlink() or not f.name.endswith(".bag"):
                    continue
                try:
                    st = f.stat()
                    resolved = f.resolve()
                except OSError:
                    continue
                items.append(
                    {
                        "path": "%s/%s" % (task_dir.name, f.name),
                        "task": task_dir.name,
                        "name": f.name,
                        "size_mib": round(st.st_size / (1024 * 1024), 1),
                        "mtime": st.st_mtime,
                        "active": active_path is not None and resolved == active_path,
                    }
                )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"bags": items[:50], "trash_count": trash_count, "nas": uploader.status()}


def delete_bag(rel_path):
    rel, resolved = resolve_bag_path(rel_path)
    task, name = Path(rel).parts
    root = _bags_root().resolve()
    trash_dir = root / ".trash" / task
    trash_dir.mkdir(parents=True, exist_ok=True)
    dest = trash_dir / name
    if dest.exists():
        dest = trash_dir / ("%s.%d" % (name, int(time.time())))
    os.replace(resolved, dest)
    return {"ok": True, "trashed": rel}


def empty_trash():
    trash_dir = _bags_root() / ".trash"
    removed = 0
    if trash_dir.is_dir() and not trash_dir.is_symlink():
        for task_dir in list(trash_dir.iterdir()):
            if task_dir.is_dir() and not task_dir.is_symlink():
                for f in list(task_dir.iterdir()):
                    if f.is_file() and not f.is_symlink() and f.name.endswith(".bag"):
                        f.unlink()
                        removed += 1
                try:
                    task_dir.rmdir()
                except OSError:
                    pass
    return {"ok": True, "removed": removed}


def set_headless(value):
    """只保存下次进入 VR 的佩戴方式。进入 VR 仍由 H12 按键触发，并经过原有检查。"""
    if not isinstance(value, bool):
        raise ValueError("佩戴方式无效")
    try:
        with lock("starting.lock"):
            state = read_json(RUN / "state.json")
            if not recent(state, 3):
                raise RuntimeError("采集状态未知，暂不能切换佩戴方式")
            if state.get("vr_present"):
                raise RuntimeError("VR 正在运行，请先退出 VR 再切换")
            if value:
                (RUN / "headless").touch()
            else:
                (RUN / "headless").unlink(missing_ok=True)
    except BlockingIOError:
        raise RuntimeError("正在进入 VR，暂不能切换")
    return {"ok": True, "headless": value}


class Frames:
    def __init__(self):
        self.latest = {}
        self.frame = (0, [], b"")
        self.requested = 0
        self.subs = []
        CACHE.mkdir(mode=0o700, exist_ok=True)

    def sample(self, msg, name):
        store_image(self.latest, msg, name)

    def unsubscribe(self):
        for sub in self.subs:
            sub.unregister()
        self.subs.clear()
        self.latest.clear()

    def upstream(self, now):
        # The source is site configuration. Client requests cannot choose hosts or paths.
        conn = HTTPConnection(
            config["preview_encoder_host"], int(config["preview_port"]), timeout=0.8
        )
        try:
            conn.request("GET", "/frame.jpg")
            response = conn.getresponse()
            names = [
                n
                for n in response.getheader("X-Fresh-Cameras", "").split(",")
                if n in CAMERAS
            ]
            age = float(response.getheader("X-Frame-Age", "1"))
            if response.status == 200 and names and 0 <= age < 1:
                jpeg = response.read(524289)
                if len(jpeg) <= 524288 and jpeg.startswith(b"\xff\xd8"):
                    self.frame = now - age, names, jpeg
                    return
            self.frame = now, [], b""
        finally:
            conn.close()

    def local(self, now):
        CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
        (CACHE / "requested").touch()
        try:
            header, jpeg = (CACHE / "quest.jpg").read_bytes().split(b"\n", 1)
            stamp, names = header.decode().split(" ", 1)
            shared = 0 <= now - float(stamp) < 0.9
        except (OSError, ValueError):
            shared = False
        if shared:
            self.unsubscribe()
            self.frame = (
                float(stamp),
                names.split(",") if names else [],
                jpeg,
            )
        else:
            if not self.subs:
                self.subs = [
                    rospy.Subscriber(
                        "/" + n + "_camera/color/image_raw/compressed",
                        CompressedImage,
                        self.sample,
                        n,
                        queue_size=1,
                        buff_size=2000000,
                    )
                    for n in CAMERAS
                ]
            canvas, names = compose(self.latest, 0.5)
            if names:
                ok, jpg = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 60])
                if ok:
                    self.frame = now, names, jpg.tobytes()
            else:
                self.frame = now, [], b""

    def run(self):
        while not rospy.is_shutdown():
            try:
                now = time.monotonic()
                if now - self.requested < 2:
                    if config.get("preview_encoder_host"):
                        self.upstream(now)
                    else:
                        self.local(now)
                elif self.subs:
                    self.unsubscribe()
            except Exception as exc:
                rospy.logwarn_throttle(5, "只读预览失败：%s", exc)
                self.frame = 0, [], b""
            time.sleep(0.33)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        code = 200
        if path == "/":
            mime, body = (
                "text/html; charset=utf-8",
                (OPERATE / "h12/preview.html").read_bytes(),
            )
        elif path == "/status":
            data = read_json(RUN / "state.json")
            if not recent(data, 3):
                data = {"time": data.get("time"), "unknown": True}
            stamp, names, _ = frames.frame
            data["cameras"] = names if time.monotonic() - stamp < 1 else []
            data["video_enabled"] = config.get("preview_video", True)
            data["headless"] = (RUN / "headless").exists()
            mime, body = (
                "application/json",
                json.dumps(data, ensure_ascii=False).encode(),
            )
        elif path == "/bags":
            mime, body = (
                "application/json",
                json.dumps(list_bags(), ensure_ascii=False).encode(),
            )
        elif path == "/bags/upload-status":
            mime, body = (
                "application/json",
                json.dumps(uploader.status(), ensure_ascii=False).encode(),
            )
        elif path == "/frame.jpg" and config.get("preview_video", True):
            frames.requested = time.monotonic()
            stamp, names, body = frames.frame
            mime = "image/jpeg"
            if not names or time.monotonic() - stamp >= 1:
                code, body = 204, b""
        else:
            self.send_error(404)
            return
        self.send_response(code)
        self.send_header("Content-Type", mime)
        if mime == "image/jpeg" and code == 200:
            self.send_header("X-Fresh-Cameras", ",".join(names))
            self.send_header("X-Frame-Age", "%.4f" % (time.monotonic() - stamp))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/bags/delete", "/bags/empty-trash", "/bags/upload", "/vr-mode"):
            self.send_error(405)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 16384:
                raise ValueError("请求体大小无效")
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            if path == "/vr-mode":
                # 要求 JSON 类型，浏览器里的其他网站就不能跨站改动。
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("请求类型无效")
                result = set_headless(payload.get("headless"))
            elif path == "/bags/delete":
                result = delete_bag(payload.get("path"))
            elif path == "/bags/upload":
                paths = payload.get("paths")
                if paths is None and payload.get("path"):
                    paths = [payload.get("path")]
                result = uploader.enqueue(paths)
                result["ok"] = True
            else:
                result = empty_trash()
            code = 200
        except FileNotFoundError as exc:
            code, result = 404, {"ok": False, "error": str(exc)}
        except (ValueError, RuntimeError, json.JSONDecodeError) as exc:
            code, result = 400, {"ok": False, "error": str(exc)}
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    workers = threading.BoundedSemaphore(12)

    def process_request(self, conn, address):
        if not self.workers.acquire(False):
            self.shutdown_request(conn)
            return
        conn.settimeout(2)
        super().process_request(conn, address)

    def process_request_thread(self, conn, address):
        try:
            super().process_request_thread(conn, address)
        finally:
            self.workers.release()


if __name__ == "__main__":
    config = read_json(CONFIG)
    rospy.init_node("kuavo_h12_preview", disable_signals=True, anonymous=True)
    frames = Frames()
    threading.Thread(target=frames.run, daemon=True).start()
    Server(
        (config["preview_address"], int(config["preview_port"])), Handler
    ).serve_forever()
