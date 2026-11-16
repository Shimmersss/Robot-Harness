"""模型端点配置和 Chat Completions 兼容请求。"""

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


CONFIG_NAMES = ("KUAVO_ASPIRE_API_BASE_URL", "KUAVO_ASPIRE_MODEL", "KUAVO_ASPIRE_API_KEY")
KEYRING_ATTRIBUTES = {"application": "robot-harness", "purpose": "aspire-model-api"}
JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def keyring_configuration():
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


def model_configuration():
    # 将地址、模型和密钥作为一组读取，避免把密钥带到另一个服务端点。
    config = os.environ if any(os.environ.get(name, "").strip() for name in CONFIG_NAMES) else keyring_configuration()
    return {name: config.get(name, "").strip() for name in CONFIG_NAMES}


def model_settings(config=None):
    if config is None:
        config = model_configuration()
    base, model, key = (config[name] for name in CONFIG_NAMES)
    if not base or not model:
        raise ValueError("请配置 KUAVO_ASPIRE_API_BASE_URL 和 KUAVO_ASPIRE_MODEL")
    url = urlsplit(base)
    loopback = url.hostname in ("127.0.0.1", "::1", "localhost")
    if (url.scheme != "https" and not (url.scheme == "http" and loopback)) or (
        not url.hostname or url.username or url.password or url.query or url.fragment
    ):
        raise ValueError("模型 API 需要 HTTPS，或使用本机 HTTP 服务")
    if not key and not loopback:
        raise ValueError("请配置 KUAVO_ASPIRE_API_KEY")
    return base.rstrip("/") + "/chat/completions", model, key


def model_status():
    try:
        model_settings()
    except ValueError as error:
        return {"ready": False, "message": str(error)}
    return {"ready": True, "message": "模型 API 已配置，连通性将在运行时检查。"}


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
    opener = build_opener(NoRedirect())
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
            error.close()
            raise RuntimeError(f"模型 API 返回 HTTP {error.code}") from None
        except (URLError, OSError):
            raise RuntimeError("模型 API 连接失败或超时") from None
        except (ValueError, TypeError, KeyError, IndexError):
            messages[0]["content"] = prompt + ' Begin with [" and end with "].'
    raise RuntimeError("模型 API 未返回约定的候选 JSON")
