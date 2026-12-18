"""ASPIRE 真机闭环的大模型思考 / 正文全文流式落盘与增量读取。

每轮把模型流式返回的思维链与正文原样追加到 `run_dir/live_stream/` 下两个纯文本文件，
网页按字节偏移增量拉取，因而能看到完整思考过程（不只是最后一段），且刷新页面后可从头回放。
"""

from __future__ import annotations

import codecs
from pathlib import Path
from threading import Lock
from typing import Any

STREAM_DIRNAME = "live_stream"
MAX_READ_BYTES = 512 * 1024


def stream_paths(run_dir: Path, rnd: int) -> tuple[Path, Path]:
    base = Path(run_dir) / STREAM_DIRNAME
    return base / f"round_{int(rnd):02d}_reasoning.txt", base / f"round_{int(rnd):02d}_content.txt"


class LiveStreamWriter:
    """线程安全地把每轮的思考 / 正文增量追加到磁盘。"""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = Path(run_dir)
        self._lock = Lock()
        # 正文的分隔标题延迟到第一段正文到来时才写，避免思考阶段就出现一个空的正文区
        self._pending_content_header: dict[int, str] = {}

    def _append(self, path: Path, text: str) -> None:
        if not text:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(text)

    def begin_call(self, rnd: int, label: str) -> None:
        """一次新的模型调用开始（首次思考 / 沙盒打回重写）：思考里立即写分隔标题，正文的标题等第一段正文到来再写。"""
        r_path, _ = stream_paths(self.run_dir, rnd)
        with self._lock:
            lead = "\n\n" if r_path.is_file() and r_path.stat().st_size > 0 else ""
            self._append(r_path, f"{lead}━━ {label} ━━\n")
            self._pending_content_header[int(rnd)] = label

    def marker(self, rnd: int, text: str, *, content: bool = False) -> None:
        r_path, c_path = stream_paths(self.run_dir, rnd)
        with self._lock:
            self._append(c_path if content else r_path, f"\n\n── {text} ──\n\n")

    def append(self, rnd: int, reasoning_delta: str = "", content_delta: str = "") -> None:
        if not reasoning_delta and not content_delta:
            return
        r_path, c_path = stream_paths(self.run_dir, rnd)
        with self._lock:
            self._append(r_path, reasoning_delta)
            if content_delta:
                label = self._pending_content_header.pop(int(rnd), None)
                if label:
                    lead = "\n\n" if c_path.is_file() and c_path.stat().st_size > 0 else ""
                    content_delta = f"{lead}━━ {label} ━━\n{content_delta}"
                self._append(c_path, content_delta)


def _read_from(path: Path, offset: int, max_bytes: int) -> tuple[str, int, int]:
    """从字节偏移读取到文件末尾（最多 max_bytes），只返回完整的 UTF-8 字符。"""
    if not path.is_file():
        return "", 0, 0
    size = path.stat().st_size
    offset = max(0, min(int(offset), size))
    with path.open("rb") as fh:
        fh.seek(offset)
        data = fh.read(max_bytes)
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    text = decoder.decode(data, final=False)
    pending = len(decoder.getstate()[0])
    return text, offset + len(data) - pending, size


def read_stream(run_dir: Path, rnd: int, r_off: int = 0, c_off: int = 0, max_bytes: int = MAX_READ_BYTES) -> dict[str, Any]:
    r_path, c_path = stream_paths(run_dir, rnd)
    r_text, r_next, r_size = _read_from(r_path, r_off, max_bytes)
    c_text, c_next, c_size = _read_from(c_path, c_off, max_bytes)
    return {
        "round": int(rnd),
        "available": r_path.is_file() or c_path.is_file(),
        "reasoning": r_text,
        "content": c_text,
        "r_off": r_next,
        "c_off": c_next,
        "r_size": r_size,
        "c_size": c_size,
        "more": r_next < r_size or c_next < c_size,
    }
