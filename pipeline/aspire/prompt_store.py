"""ASPIRE 真机 Harness 系统提示词的本机自定义覆盖。

- 内置默认提示词仍写在各闭环模块的常量里（`real_code_policy.py` / `real_agent_loop.py`），
  这里用 AST 只读解析出默认文本，网页服务无需导入 MuJoCo 等重依赖；
- 用户在网页里保存的自定义版本落在 `runs/aspire/system_prompts.json`（不进 git），
  闭环每次调用模型前重新读取，因此改完后下一次思考即生效；
- 每次保存或恢复默认都把旧的自定义版本归档进历史，可在网页里回看和还原。
"""

from __future__ import annotations

import ast
from datetime import datetime
import hashlib
import json
from pathlib import Path
from threading import Lock
from typing import Any

DEFAULT_PROMPT_STORE_PATH = Path("runs/aspire/system_prompts.json")
MAX_PROMPT_CHARS = 60000
MAX_HISTORY = 30

_REPO_ROOT = Path(__file__).resolve().parents[2]

PROMPT_SPECS: dict[str, dict[str, str]] = {
    "l2": {
        "title": "L2 · Code-as-Policies 自主写代码 + 反思",
        "module": "pipeline/aspire/real_code_policy.py",
        "const": "CODE_AS_POLICIES_SYSTEM_PROMPT",
    },
    "l1": {
        "title": "L1 · 结构化原语通用多模态",
        "module": "pipeline/aspire/real_agent_loop.py",
        "const": "GENERAL_MULTIMODAL_SYSTEM_PROMPT",
    },
}

_LOCK = Lock()
_DEFAULT_CACHE: dict[str, tuple[float, str]] = {}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _check_key(key: str) -> str:
    key = str(key or "").strip().lower()
    if key not in PROMPT_SPECS:
        raise ValueError(f"未知的系统提示词：{key or '(空)'}")
    return key


def default_prompt(key: str) -> str:
    """从模块源码中只读解析内置默认提示词常量（按文件修改时间缓存）。"""
    key = _check_key(key)
    spec = PROMPT_SPECS[key]
    src = _REPO_ROOT / spec["module"]
    mtime = src.stat().st_mtime
    cached = _DEFAULT_CACHE.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    tree = ast.parse(src.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == spec["const"] for t in node.targets):
            value = ast.literal_eval(node.value)
            if isinstance(value, str):
                _DEFAULT_CACHE[key] = (mtime, value)
                return value
    raise RuntimeError(f"未在 {spec['module']} 中找到 {spec['const']}")


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def resolve_system_prompt(key: str, default_text: str, path: Path = DEFAULT_PROMPT_STORE_PATH) -> tuple[str, dict[str, Any]]:
    """返回本次实际要用的系统提示词与来源信息；无自定义或读取失败时回退内置默认。"""
    entry = _load(path).get(key) or {}
    text = entry.get("text") if isinstance(entry, dict) else None
    if isinstance(text, str) and text.strip():
        return text, {"key": key, "source": "custom", "sha": _sha(text), "updated_at": entry.get("updated_at", "")}
    return default_text, {"key": key, "source": "default", "sha": _sha(default_text)}


def list_prompts(path: Path = DEFAULT_PROMPT_STORE_PATH) -> dict[str, Any]:
    store = _load(path)
    items = []
    for key, spec in PROMPT_SPECS.items():
        default_text = default_prompt(key)
        entry = store.get(key) if isinstance(store.get(key), dict) else {}
        custom = entry.get("text") if isinstance(entry.get("text"), str) and entry.get("text").strip() else None
        items.append({
            "key": key,
            "title": spec["title"],
            "source_file": spec["module"],
            "const": spec["const"],
            "default_text": default_text,
            "default_sha": _sha(default_text),
            "text": custom if custom is not None else default_text,
            "sha": _sha(custom if custom is not None else default_text),
            "is_custom": custom is not None,
            "updated_at": entry.get("updated_at", "") if custom is not None else "",
            "note": entry.get("note", "") if custom is not None else "",
            "history": list(entry.get("history") or [])[:MAX_HISTORY],
        })
    return {"prompts": items, "path": str(path)}


def _archive(entry: dict[str, Any]) -> list[dict[str, Any]]:
    hist = list(entry.get("history") or [])
    old = entry.get("text")
    if isinstance(old, str) and old.strip():
        hist.insert(0, {
            "text": old,
            "sha": _sha(old),
            "saved_at": entry.get("updated_at", ""),
            "archived_at": _now(),
            "note": entry.get("note", ""),
        })
    return hist[:MAX_HISTORY]


def save_prompt(key: str, text: str, note: str = "", path: Path = DEFAULT_PROMPT_STORE_PATH) -> dict[str, Any]:
    key = _check_key(key)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("系统提示词不能为空；如需恢复内置版本请点「恢复默认」")
    if len(text) > MAX_PROMPT_CHARS:
        raise ValueError(f"系统提示词过长（{len(text)} 字，上限 {MAX_PROMPT_CHARS}）")
    note = str(note or "").strip()[:200]
    with _LOCK:
        store = _load(path)
        entry = store.get(key) if isinstance(store.get(key), dict) else {}
        if entry.get("text") == text:
            return list_prompts(path)
        hist = _archive(entry)
        if text == default_prompt(key):
            store[key] = {"history": hist}
        else:
            store[key] = {"text": text, "updated_at": _now(), "note": note, "history": hist}
        _save(path, store)
    return list_prompts(path)


def reset_prompt(key: str, path: Path = DEFAULT_PROMPT_STORE_PATH) -> dict[str, Any]:
    key = _check_key(key)
    with _LOCK:
        store = _load(path)
        entry = store.get(key) if isinstance(store.get(key), dict) else {}
        if entry.get("text"):
            store[key] = {"history": _archive(entry)}
            _save(path, store)
    return list_prompts(path)
