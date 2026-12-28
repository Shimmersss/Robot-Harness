"""模型端点配置、多 API 配置持久化管理、自动模型检测与 Chat Completions 兼容请求。"""

from __future__ import annotations

from datetime import datetime
from functools import wraps
import threading
from uuid import uuid4
import ipaddress
import json
import os
from pathlib import Path
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
MODEL_PROFILES_PATH = ROOT / "runs" / ".platform" / "aspire_models.local.json"
KEYRING_PROFILE_ID = "keyring_default"

CONFIG_NAMES = ("KUAVO_ASPIRE_API_BASE_URL", "KUAVO_ASPIRE_MODEL", "KUAVO_ASPIRE_API_KEY")
REASONING_EFFORT_ENV = "KUAVO_ASPIRE_REASONING_EFFORT"
REASONING_EFFORT_CHOICES = (
    "auto_max",
    "max",
    "xhigh",
    "very_high",
    "high",
    "medium",
    "low",
    "minimal",
    "none",
    "default",
)
REASONING_EFFORT_LABELS = {
    "auto_max": "自动最高挡",
    "max": "max",
    "xhigh": "xhigh",
    "very_high": "very_high",
    "high": "high",
    "medium": "medium",
    "low": "low",
    "minimal": "minimal",
    "none": "none（关闭思考）",
    "default": "服务端默认",
}


def normalize_reasoning_effort(raw: Any, *, default: str = "auto_max") -> str:
    """规范化并校验用户选择的 thinking / reasoning effort 档位。"""
    if raw is None:
        return default
    s = str(raw).strip().lower()
    if not s:
        return default
    if s not in REASONING_EFFORT_CHOICES:
        raise ValueError(
            "Thinking Effort 档位无效，可选：" + ", ".join(REASONING_EFFORT_CHOICES)
        )
    return s


KEYRING_ATTRIBUTES = {"application": "robot-harness", "purpose": "aspire-model-api"}
JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)
PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_local_or_private_host(hostname: str) -> bool:
    if hostname in ("127.0.0.1", "::1", "localhost") or hostname.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(hostname)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


_SECRET_REDACT_RE = re.compile(r"(?:Bearer\s+[A-Za-z0-9._\-+/=]{8,}|sk-[A-Za-z0-9._\-]{8,})", re.IGNORECASE)


def build_api_opener(url: str, *, active_conns: list[Any] | None = None):
    """构建 HTTP opener：本机/内网地址强制绕过系统代理；可选登记底层连接以支持思考中立即断流中止。"""
    hostname = urlsplit(url).hostname or ""
    handlers: list[Any] = [NoRedirect()]
    if _is_local_or_private_host(hostname):
        handlers.append(ProxyHandler({}))
    if active_conns is not None:
        class _TrackHTTP(HTTPHandler):
            def do_open(self, http_class, req, **http_conn_args):
                def _factory(*a, **kw):
                    conn = http_class(*a, **kw)
                    active_conns.append(conn)
                    return conn
                return super().do_open(_factory, req, **http_conn_args)

        class _TrackHTTPS(HTTPSHandler):
            def do_open(self, http_class, req, **http_conn_args):
                def _factory(*a, **kw):
                    conn = http_class(*a, **kw)
                    active_conns.append(conn)
                    return conn
                return super().do_open(_factory, req, **http_conn_args)

        handlers.extend([_TrackHTTP(), _TrackHTTPS()])
    return build_opener(*handlers)


def extract_http_error_detail(exc: HTTPError, *, max_chars: int = 280) -> str:
    """安全提取 HTTP 错误体里的可读报错（优先解析 JSON error.message，自动脱敏密钥并关闭连接）。"""
    raw = ""
    try:
        raw = exc.read(4096).decode("utf-8", errors="replace").strip()
    except Exception:
        raw = ""
    finally:
        try:
            exc.close()
        except Exception:
            pass
    if not raw:
        return ""
    detail = raw
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict) and err_obj.get("message"):
                detail = str(err_obj["message"])
            elif isinstance(err_obj, str) and err_obj.strip():
                detail = err_obj
            elif parsed.get("message"):
                detail = str(parsed["message"])
            elif parsed.get("detail"):
                detail = str(parsed["detail"])
    except (ValueError, TypeError):
        pass
    detail = " ".join(detail.split())
    detail = _SECRET_REDACT_RE.sub("[REDACTED]", detail)
    if len(detail) > max_chars:
        detail = detail[: max_chars - 1] + "…"
    return detail


def normalize_base_url(raw_url: str) -> tuple[str, bool]:
    """规范化并校验模型 API Base URL，返回 (normalized_base_url, is_local_or_private)。"""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("请填写模型 API 的 Base URL")
    base = raw_url.strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    url = urlsplit(base)
    if not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Base URL 格式无效（不支持携带账号密码、查询参数或片段）")
    local_ok = _is_local_or_private_host(url.hostname)
    if url.scheme != "https" and not (url.scheme == "http" and local_ok):
        raise ValueError("公网模型 API 需要 HTTPS；仅本机或局域网私有地址允许 HTTP")
    return base, local_ok


def mask_api_key(key: str) -> str:
    s = (key or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}…{s[-4:]}"


def keyring_configuration() -> dict[str, str]:
    try:
        import secretstorage
    except ImportError:
        return {}
    try:
        with secretstorage.dbus_init() as connection:
            collection = secretstorage.get_default_collection(connection)
            if collection.is_locked():
                raise ValueError("请解锁本机登录密钥环后再使用已保存的模型配置")
            item = next(collection.search_items(KEYRING_ATTRIBUTES), None)
            if item is None:
                return {}
            config = json.loads(item.get_secret())
    except secretstorage.SecretServiceNotAvailableException:
        return {}
    except (secretstorage.SecretStorageException, json.JSONDecodeError, UnicodeError, OSError):
        raise ValueError("无法读取本机密钥环中的模型配置") from None
    if not isinstance(config, dict) or any(not isinstance(config.get(name), str) for name in CONFIG_NAMES):
        raise ValueError("本机密钥环中的模型配置格式无效")
    return config


def _read_store(store_path: Path | None = None, *, strict: bool = False) -> dict[str, Any]:
    path = store_path or MODEL_PROFILES_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("profiles"), list):
            return {
                "active_id": str(data.get("active_id") or KEYRING_PROFILE_ID),
                "profiles": [p for p in data["profiles"] if isinstance(p, dict) and p.get("id")],
            }
        if strict:
            raise ValueError("配置文件格式无效")
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        if strict:
            raise ValueError("无法读取已有模型配置，原文件保持不变") from None
    return {"active_id": KEYRING_PROFILE_ID, "profiles": []}


_PROFILE_LOCK = threading.Lock()


def _profile_writer(fn):
    """同一份配置的读、改、原子发布必须处于一次事务内。"""
    @wraps(fn)
    def write(*args, **kwargs):
        path = (args[1] if len(args) > 1 else kwargs.get("store_path")) or MODEL_PROFILES_PATH
        with _PROFILE_LOCK:
            if os.name != "posix":
                return fn(*args, **kwargs)
            import fcntl

            path.parent.mkdir(parents=True, exist_ok=True)
            # 锁独立文件，避免 replace 换掉被锁的 inode。关闭文件时自动释放。
            with path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                return fn(*args, **kwargs)
    return write


def _write_store(data: dict[str, Any], store_path: Path | None = None) -> None:
    path = store_path or MODEL_PROFILES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    os.chmod(pending, 0o600)
    pending.replace(path)


def _find_saved_profile(store: dict[str, Any], profile_id: str) -> dict[str, Any] | None:
    return next((p for p in store.get("profiles", []) if p.get("id") == profile_id), None)


def _public_profile_view(p: dict[str, Any], *, builtin: bool = False) -> dict[str, Any]:
    key = str(p.get("api_key") or "")
    try:
        effort = normalize_reasoning_effort(p.get("reasoning_effort"))
    except ValueError:
        effort = "auto_max"
    return {
        "id": str(p["id"]),
        "name": str(p.get("name") or p["id"]),
        "base_url": str(p.get("base_url") or ""),
        "model": str(p.get("model") or ""),
        "models": list(p.get("models") or ([p["model"]] if p.get("model") else [])),
        "reasoning_effort": effort,
        "has_key": bool(key),
        "key_masked": mask_api_key(key),
        "builtin": builtin,
        "updated_at": str(p.get("updated_at") or ""),
    }


def list_model_profiles(store_path: Path | None = None) -> dict[str, Any]:
    """返回全部大模型 API 配置（脱敏）与当前激活配置。"""
    store = _read_store(store_path)
    items: list[dict[str, Any]] = []
    try:
        kr = keyring_configuration()
    except ValueError:
        kr = {}
    if kr.get("KUAVO_ASPIRE_API_BASE_URL") or kr.get("KUAVO_ASPIRE_MODEL"):
        items.append(
            _public_profile_view(
                {
                    "id": KEYRING_PROFILE_ID,
                    "name": "本机密钥环默认配置",
                    "base_url": kr.get("KUAVO_ASPIRE_API_BASE_URL", ""),
                    "model": kr.get("KUAVO_ASPIRE_MODEL", ""),
                    "api_key": kr.get("KUAVO_ASPIRE_API_KEY", ""),
                    "models": [kr.get("KUAVO_ASPIRE_MODEL", "")] if kr.get("KUAVO_ASPIRE_MODEL") else [],
                    "updated_at": "系统密钥环",
                },
                builtin=True,
            )
        )
    for prof in store["profiles"]:
        items.append(_public_profile_view(prof, builtin=False))

    active_id = store["active_id"]
    if not any(item["id"] == active_id for item in items):
        active_id = items[0]["id"] if items else KEYRING_PROFILE_ID

    return {
        "active_id": active_id,
        "env_override": any(os.environ.get(name, "").strip() for name in CONFIG_NAMES),
        "profiles": items,
        "status": model_status(store_path=store_path),
    }


@_profile_writer
def save_model_profile(body: dict[str, Any], store_path: Path | None = None) -> dict[str, Any]:
    """新增或更新大模型 API 配置（永久保存到本机 0600 忽略文件，不进 git）。"""
    if not isinstance(body, dict):
        raise ValueError("请求体必须为 JSON 对象")
    name = str(body.get("name") or "").strip()
    if not 1 <= len(name) <= 80:
        raise ValueError("配置名称须为 1–80 个字符")
    base_url, local_ok = normalize_base_url(str(body.get("base_url") or ""))
    model = str(body.get("model") or "").strip()
    if not 1 <= len(model) <= 160:
        raise ValueError("模型名称须为 1–160 个字符（可先点击「自动检测模型」再选择）")

    store = _read_store(store_path, strict=True)
    req_id = str(body.get("id") or "").strip()
    if req_id == KEYRING_PROFILE_ID:
        raise ValueError("内置密钥环配置为只读；请新建一套配置保存修改")
    if req_id and not PROFILE_ID_RE.fullmatch(req_id):
        raise ValueError("配置 ID 格式无效")

    existing = _find_saved_profile(store, req_id) if req_id else None
    copy_from = str(body.get("copy_key_from") or "").strip()
    raw_key = body.get("api_key")
    if raw_key is not None and (not isinstance(raw_key, str) or len(raw_key) > 512 or "\n" in raw_key or "\r" in raw_key):
        raise ValueError("API Key 格式无效")
    clear_key = body.get("clear_key") is True
    if clear_key:
        api_key = ""
    elif isinstance(raw_key, str) and raw_key.strip():
        api_key = raw_key.strip()
    elif existing is not None:
        api_key = str(existing.get("api_key") or "")
    elif copy_from == KEYRING_PROFILE_ID:
        try:
            api_key = str(keyring_configuration().get("KUAVO_ASPIRE_API_KEY") or "").strip()
        except ValueError:
            api_key = ""
    elif copy_from:
        src_prof = _find_saved_profile(store, copy_from)
        api_key = str(src_prof.get("api_key") or "") if src_prof is not None else ""
    else:
        api_key = ""

    if not api_key and not local_ok:
        raise ValueError("公网模型 API 必须填写 API Key")

    raw_models = body.get("models")
    models: list[str] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            s = str(item).strip()
            if s and s not in models and len(s) <= 160:
                models.append(s)
    if model not in models:
        models.insert(0, model)

    if "reasoning_effort" in body and body.get("reasoning_effort") is not None:
        reasoning_effort = normalize_reasoning_effort(body.get("reasoning_effort"))
    elif existing is not None:
        try:
            reasoning_effort = normalize_reasoning_effort(existing.get("reasoning_effort"))
        except ValueError:
            reasoning_effort = "auto_max"
    else:
        reasoning_effort = "auto_max"

    prof_id = req_id or f"prof_{uuid4().hex}"
    record = {
        "id": prof_id,
        "name": name,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "models": models[:200],
        "reasoning_effort": reasoning_effort,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    updated = False
    for idx, item in enumerate(store["profiles"]):
        if item.get("id") == prof_id:
            store["profiles"][idx] = record
            updated = True
            break
    if not updated:
        store["profiles"].append(record)

    if body.get("set_active", True) is True:
        store["active_id"] = prof_id
    _write_store(store, store_path)
    return list_model_profiles(store_path)


@_profile_writer
def select_model_profile(profile_id: str, store_path: Path | None = None) -> dict[str, Any]:
    pid = str(profile_id or "").strip()
    store = _read_store(store_path, strict=True)
    if pid != KEYRING_PROFILE_ID and _find_saved_profile(store, pid) is None:
        raise ValueError("指定的大模型配置不存在")
    store["active_id"] = pid
    _write_store(store, store_path)
    return list_model_profiles(store_path)


@_profile_writer
def delete_model_profile(profile_id: str, store_path: Path | None = None) -> dict[str, Any]:
    pid = str(profile_id or "").strip()
    if pid == KEYRING_PROFILE_ID:
        raise ValueError("不能删除内置的系统密钥环配置")
    store = _read_store(store_path, strict=True)
    before = len(store["profiles"])
    store["profiles"] = [p for p in store["profiles"] if p.get("id") != pid]
    if len(store["profiles"]) == before:
        raise ValueError("指定的大模型配置不存在")
    if store["active_id"] == pid:
        store["active_id"] = store["profiles"][0]["id"] if store["profiles"] else KEYRING_PROFILE_ID
    _write_store(store, store_path)
    return list_model_profiles(store_path)


_REASONING_EFFORT_ORDER = ("max", "xhigh", "very_high", "high", "medium", "low", "minimal", "none")
_MODEL_EFFORT_CACHE: dict[tuple[str, str], tuple[float, str | None]] = {}


def pick_highest_reasoning_effort(model_meta: dict[str, Any]) -> str | None:
    """从 /models 单条元数据中选出模型支持的最高 reasoning_effort 档位。"""
    if not isinstance(model_meta, dict):
        return "high"
    if model_meta.get("reasoning") is False:
        return None
    raw_levels: list[str] = []
    for item in model_meta.get("reasoning_levels") or []:
        if isinstance(item, str) and item.strip():
            raw_levels.append(item.strip().lower())
    for item in model_meta.get("supported_reasoning_levels") or []:
        if isinstance(item, dict) and isinstance(item.get("effort"), str) and item["effort"].strip():
            raw_levels.append(item["effort"].strip().lower())
        elif isinstance(item, str) and item.strip():
            raw_levels.append(item.strip().lower())
    if not raw_levels:
        return "high"
    for tier in _REASONING_EFFORT_ORDER:
        if tier in raw_levels:
            return None if tier == "none" else tier
    return raw_levels[-1]


def resolve_highest_reasoning_effort(
    endpoint: str,
    model: str,
    api_key: str = "",
    *,
    timeout_s: int = 4,
    cache_ttl_s: float = 300.0,
) -> str | None:
    """探测模型在服务端 /models 声明的最高 thinking/reasoning effort 档位（失败时回退为 'high'）。"""
    base = endpoint.rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    cache_key = (base, model)
    now = time.monotonic()
    cached = _MODEL_EFFORT_CACHE.get(cache_key)
    if cached is not None and (now - cached[0]) < cache_ttl_s:
        return cached[1]

    candidates = [base + "/models"]
    if not base.endswith("/v1"):
        candidates.append(base + "/v1/models")

    opener = build_api_opener(base)
    effort: str | None = "high"
    for models_url in candidates:
        req = Request(models_url, headers={"Accept": "application/json", "User-Agent": "kuavo-aspire/1.0"})
        if api_key:
            req.add_header("Authorization", "Bearer " + api_key)
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            entries = parsed.get("data") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
            if isinstance(entries, list):
                matched = next(
                    (e for e in entries if isinstance(e, dict) and str(e.get("id") or e.get("name") or "").strip() == model),
                    None,
                )
                if matched is not None:
                    effort = pick_highest_reasoning_effort(matched)
                    break
        except (HTTPError, URLError, OSError, ValueError):
            continue

    _MODEL_EFFORT_CACHE[cache_key] = (now, effort)
    return effort


def _extract_model_ids(payload: Any) -> list[str]:
    found: list[str] = []

    def _add(val: Any) -> None:
        if isinstance(val, str):
            s = val.strip()
            if s and s not in found:
                found.append(s)

    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, dict):
                    _add(entry.get("id") or entry.get("name"))
                else:
                    _add(entry)
        models = payload.get("models")
        if isinstance(models, list):
            for entry in models:
                if isinstance(entry, dict):
                    _add(entry.get("id") or entry.get("name") or entry.get("model"))
                else:
                    _add(entry)
    elif isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, dict):
                _add(entry.get("id") or entry.get("name"))
            else:
                _add(entry)
    return sorted(found)


def _extract_model_reasoning_levels(payload: Any) -> dict[str, list[str]]:
    """从 /models 响应中提取各模型声明支持的 reasoning_effort 档位。"""
    entries: list[Any] = []
    if isinstance(payload, dict):
        for key in ("data", "models"):
            if isinstance(payload.get(key), list):
                entries.extend(payload[key])
    elif isinstance(payload, list):
        entries.extend(payload)

    out: dict[str, list[str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("id") or entry.get("name") or entry.get("model") or "").strip()
        if not mid:
            continue
        levels: list[str] = []
        for item in entry.get("reasoning_levels") or []:
            if isinstance(item, str) and item.strip():
                lvl = item.strip().lower()
                if lvl not in levels:
                    levels.append(lvl)
        for item in entry.get("supported_reasoning_levels") or []:
            if isinstance(item, dict) and isinstance(item.get("effort"), str) and item["effort"].strip():
                lvl = item["effort"].strip().lower()
                if lvl not in levels:
                    levels.append(lvl)
            elif isinstance(item, str) and item.strip():
                lvl = item.strip().lower()
                if lvl not in levels:
                    levels.append(lvl)
        if levels:
            out[mid] = levels
        elif entry.get("reasoning") is False:
            out[mid] = ["none"]
    return out


def detect_remote_models(base_url: str, api_key: str = "", *, timeout_s: int = 15) -> dict[str, Any]:
    """向 OpenAI 兼容服务端拉取 /models（自动兼容是否带 /v1），返回可用模型列表。"""
    base, local_ok = normalize_base_url(base_url)
    key = (api_key or "").strip()
    if not key and not local_ok:
        raise ValueError("检测公网模型 API 需要填写 API Key")

    candidates = [base + "/models"]
    if not base.endswith("/v1"):
        candidates.append(base + "/v1/models")

    opener = build_api_opener(base)
    last_err = "模型列表接口无响应"
    for endpoint in candidates:
        req = Request(endpoint, headers={"Accept": "application/json", "User-Agent": "kuavo-aspire/1.0"})
        if key:
            req.add_header("Authorization", "Bearer " + key)
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            models = _extract_model_ids(parsed)
            if models:
                return {
                    "base_url": base,
                    "endpoint": endpoint,
                    "models": models,
                    "model_efforts": _extract_model_reasoning_levels(parsed),
                    "count": len(models),
                }
            last_err = f"{endpoint} 返回成功但未解析到模型列表"
        except HTTPError as exc:
            code = exc.code
            detail = extract_http_error_detail(exc)
            if code in (401, 403):
                raise RuntimeError(f"认证失败（HTTP {code}），请检查 API Key 是否有效" + (f"：{detail}" if detail else "")) from None
            last_err = f"{endpoint} 返回 HTTP {code}" + (f"（{detail}）" if detail else "")
        except (URLError, OSError, ValueError) as exc:
            last_err = f"{endpoint} 请求失败：{exc}"
    raise RuntimeError(f"自动检测模型失败：{last_err}（也可直接手动输入模型名保存）")


def detect_models_for_profile(body: dict[str, Any], store_path: Path | None = None) -> dict[str, Any]:
    """检测表单输入（或复用已保存配置密钥）的可用模型列表，并可选同步更新缓存。"""
    if not isinstance(body, dict):
        raise ValueError("请求体无效")
    req_id = str(body.get("id") or "").strip()
    copy_from = str(body.get("copy_key_from") or "").strip()
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "").strip()

    store = _read_store(store_path)
    source_id = req_id or copy_from
    if source_id == KEYRING_PROFILE_ID:
        kr = keyring_configuration()
        base_url = base_url or kr.get("KUAVO_ASPIRE_API_BASE_URL", "")
        api_key = api_key or kr.get("KUAVO_ASPIRE_API_KEY", "")
    elif source_id:
        existing = _find_saved_profile(store, source_id)
        if existing:
            base_url = base_url or str(existing.get("base_url") or "")
            api_key = api_key or str(existing.get("api_key") or "")

    return detect_remote_models(base_url, api_key)


def model_configuration(store_path: Path | None = None) -> dict[str, str]:
    """读取当前生效的模型配置（优先级：环境变量 > 已保存选中配置 > 本机系统密钥环）。"""
    if any(os.environ.get(name, "").strip() for name in CONFIG_NAMES):
        return {name: os.environ.get(name, "").strip() for name in CONFIG_NAMES}

    store = _read_store(store_path)
    active_id = store.get("active_id", KEYRING_PROFILE_ID)
    if active_id != KEYRING_PROFILE_ID:
        saved = _find_saved_profile(store, active_id)
        if saved is not None:
            return {
                "KUAVO_ASPIRE_API_BASE_URL": str(saved.get("base_url") or "").strip(),
                "KUAVO_ASPIRE_MODEL": str(saved.get("model") or "").strip(),
                "KUAVO_ASPIRE_API_KEY": str(saved.get("api_key") or "").strip(),
            }

    kr = keyring_configuration()
    if kr:
        return {name: kr.get(name, "").strip() for name in CONFIG_NAMES}

    # 若密钥环为空但存在自定义配置，自动回退到第一套已保存配置
    if store["profiles"]:
        first = store["profiles"][0]
        return {
            "KUAVO_ASPIRE_API_BASE_URL": str(first.get("base_url") or "").strip(),
            "KUAVO_ASPIRE_MODEL": str(first.get("model") or "").strip(),
            "KUAVO_ASPIRE_API_KEY": str(first.get("api_key") or "").strip(),
        }
    return {name: "" for name in CONFIG_NAMES}


def model_settings(config: dict[str, str] | None = None, *, store_path: Path | None = None) -> tuple[str, str, str]:
    if config is None:
        config = model_configuration(store_path=store_path)
    base_raw, model, key = (config[name] for name in CONFIG_NAMES)
    if not base_raw or not model:
        raise ValueError("请在 ASPIRE 工作台配置大模型 API 的 Base URL 和模型名称")
    base, local_ok = normalize_base_url(base_raw)
    if not key and not local_ok:
        raise ValueError("请配置大模型 API Key")
    return base.rstrip("/") + "/chat/completions", model, key


def profile_settings(
    profile_id: str, model: str = "", *, store_path: Path | None = None
) -> tuple[str, str, str]:
    """按配置编号取请求参数，可临时换模型名。不改变当前生效的配置，避免影响正在运行的自主任务。"""
    if profile_id == KEYRING_PROFILE_ID:
        saved = keyring_configuration()
        config = {name: str(saved.get(name) or "").strip() for name in CONFIG_NAMES}
    else:
        saved = _find_saved_profile(_read_store(store_path), profile_id)
        if saved is None:
            raise ValueError("没有找到这套模型配置，请刷新后重选")
        config = dict(zip(CONFIG_NAMES, (str(saved.get(k) or "").strip() for k in ("base_url", "model", "api_key"))))
    if model:
        if not isinstance(model, str) or len(model) > 160:
            raise ValueError("模型名称须为 1–160 个字符")
        config["KUAVO_ASPIRE_MODEL"] = model.strip()
    return model_settings(config)


def model_reasoning_effort(store_path: Path | None = None) -> str:
    """读取当前生效配置的 thinking / reasoning effort 档位（默认 auto_max）。"""
    env_val = os.environ.get(REASONING_EFFORT_ENV, "").strip()
    if env_val:
        try:
            return normalize_reasoning_effort(env_val)
        except ValueError:
            return "auto_max"
    if any(os.environ.get(name, "").strip() for name in CONFIG_NAMES):
        return "auto_max"

    store = _read_store(store_path)
    active_id = store.get("active_id", KEYRING_PROFILE_ID)
    if active_id != KEYRING_PROFILE_ID:
        saved = _find_saved_profile(store, active_id)
        if saved is not None:
            try:
                return normalize_reasoning_effort(saved.get("reasoning_effort"))
            except ValueError:
                return "auto_max"

    try:
        kr = keyring_configuration()
    except ValueError:
        kr = {}
    if kr:
        return "auto_max"

    if store["profiles"]:
        try:
            return normalize_reasoning_effort(store["profiles"][0].get("reasoning_effort"))
        except ValueError:
            return "auto_max"
    return "auto_max"


def model_status(store_path: Path | None = None) -> dict[str, Any]:
    try:
        endpoint, model, _ = model_settings(store_path=store_path)
    except ValueError as error:
        return {
            "ready": False,
            "message": str(error),
            "model": "",
            "base_url": "",
            "active_name": "",
            "reasoning_effort": "auto_max",
        }

    active_name = "环境变量配置"
    if not any(os.environ.get(name, "").strip() for name in CONFIG_NAMES):
        store = _read_store(store_path)
        active_id = store.get("active_id", KEYRING_PROFILE_ID)
        saved = _find_saved_profile(store, active_id) if active_id != KEYRING_PROFILE_ID else None
        if saved is not None:
            active_name = str(saved.get("name") or saved["id"])
        else:
            active_name = "本机密钥环默认配置"

    effort = model_reasoning_effort(store_path=store_path)
    effort_label = REASONING_EFFORT_LABELS.get(effort, effort)
    base_url = endpoint[: -len("/chat/completions")] if endpoint.endswith("/chat/completions") else endpoint
    return {
        "ready": True,
        "model": model,
        "base_url": base_url,
        "active_name": active_name,
        "reasoning_effort": effort,
        "message": f"当前生效：{active_name} · {model} · 思考={effort_label}",
    }


def decode_candidates(raw, count):
    if len(raw) > 128 * 1024:
        raise ValueError
    content = json.loads(raw)["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise ValueError
    content = content.strip()
    fenced = JSON_FENCE.fullmatch(content)
    candidates = json.loads(fenced[1] if fenced else content)
    if not isinstance(candidates, list) or len(candidates) != count:
        raise ValueError
    if any(not isinstance(code, str) or len(code) > 400 for code in candidates):
        raise ValueError
    return candidates


def propose(settings, parents, count):
    endpoint, model, key = settings
    prompt = (
        "Improve the pixel mask of a red bottle in rendered MuJoCo RGB images. "
        f"Return only a JSON array of exactly {count} distinct Python expression strings. "
        "Do not include explanations, Markdown or code fences. "
        "Each expression must be a pixel-wise Boolean mask using float channels r,g,b (0 to 255), "
        "numbers, + - * and comparisons > >= < <=, combined with & or |. "
        "Parenthesize every comparison. No calls, imports, indexing or assignments. "
        "Use development IoU, false positive and false negative feedback to revise the parent code."
    )
    opener = build_api_opener(endpoint)
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(parents, ensure_ascii=False)},
    ]
    for _ in range(2):
        request = Request(
            endpoint,
            json.dumps({"model": model, "messages": messages}).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        if key:
            request.add_header("Authorization", "Bearer " + key)
        try:
            with opener.open(request, timeout=25) as response:
                return decode_candidates(response.read(128 * 1024 + 1), count)
        except HTTPError as error:
            code = error.code
            detail = extract_http_error_detail(error)
            raise RuntimeError(f"模型 API 返回 HTTP {code}" + (f"：{detail}" if detail else "")) from None
        except (URLError, OSError):
            raise RuntimeError("模型 API 连接失败或超时") from None
        except (ValueError, TypeError, KeyError, IndexError):
            messages[0]["content"] = prompt + ' Begin with [" and end with "].'
    raise RuntimeError("模型 API 未返回约定的候选 JSON")
