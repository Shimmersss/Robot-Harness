"""录制起停判断和录后标注共用的看图问答。只依赖标准库，不改变当前生效的模型配置。"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import random
import re
import socket
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

from pipeline.aspire import agent_api

# 服务端不认当前思考档位时依次改用的档位，None 表示不带这个参数。
LOWER_EFFORT = {
    "max": "xhigh", "xhigh": "high", "very_high": "high", "high": None,
    "medium": None, "low": None, "minimal": "low", "none": "minimal",
}
BUSY = (429, 500, 502, 503, 504, 529)
THINKING = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL | re.IGNORECASE)


class ModelError(RuntimeError):
    pass


class ModelStopped(ModelError):
    pass


@dataclass(frozen=True)
class Choice:
    endpoint: str
    model: str
    key: str = field(default="", repr=False)
    effort: str = "low"


def choose(profile_id, model="", effort="low"):
    """按网页选择的配置、模型名和思考档位组成请求参数。"""
    endpoint, name, key = agent_api.profile_settings(profile_id, model)
    return Choice(endpoint, name, key, agent_api.normalize_reasoning_effort(effort, default="low"))


def parse_object(text):
    """从模型正文里取出 JSON 对象，允许带代码块或前后说明。"""
    text = THINKING.sub("", text or "")
    fenced = agent_api.JSON_FENCE.search(text)
    for candidate in ([fenced[1]] if fenced else []) + [text[text.find("{"):text.rfind("}") + 1]]:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("模型没有返回 JSON 对象")


def _read(response, streaming):
    """读完流式或普通回复，返回 (正文, 结束原因)。"""
    kind = str(response.headers.get("Content-Type") or "").lower()
    if not streaming or "json" in kind:
        choice = json.loads(response.read(8 * 1024 * 1024))
        if choice.get("error"):
            raise ModelError("模型接口报错：" + str(choice["error"])[:200])
        choice = choice["choices"][0]
        return str((choice.get("message") or {}).get("content") or ""), str(choice.get("finish_reason") or "")
    parts, finish = [], ""
    for raw in response:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        line = line[5:].strip()
        if line == "[DONE]":
            break
        try:
            chunk = json.loads(line)
        except ValueError:
            continue
        if chunk.get("error"):
            raise ModelError("模型接口报错：" + str(chunk["error"])[:200])
        for choice in (chunk.get("choices") or [])[:1]:
            finish = str(choice.get("finish_reason") or finish)
            text = (choice.get("delta") or choice.get("message") or {}).get("content")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts), finish


def _send(choice, body, timeout_s, stop):
    connections = []
    opener = agent_api.build_api_opener(choice.endpoint, active_conns=connections)
    request = Request(choice.endpoint, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
    if choice.key:
        request.add_header("Authorization", "Bearer " + choice.key)
    finished = threading.Event()
    cut = []

    def watch():
        limit = time.monotonic() + timeout_s
        while not finished.wait(0.2):
            stopped = stop is not None and stop()
            if not stopped and time.monotonic() < limit:
                continue
            cut.append(ModelStopped("已取消模型请求") if stopped else ModelError(f"模型 {timeout_s:.0f} 秒内没有答完"))
            for connection in list(connections):
                try:
                    if connection.sock is not None:
                        connection.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            return

    threading.Thread(target=watch, daemon=True).start()
    try:
        with opener.open(request, timeout=timeout_s) as response:
            result = _read(response, body["stream"])
    except HTTPError:
        raise
    except Exception:
        if cut:
            raise cut[0] from None
        raise
    finally:
        finished.set()
    # 主动断开时读取可能正常结束，正文不完整。
    if cut:
        raise cut[0]
    return result


def _adjust(body, detail):
    """按报错去掉服务端不支持的参数，改过返回 True。"""
    detail = detail.lower()
    if "temperature" in detail and "temperature" in body:
        del body["temperature"]
    elif "max_tokens" in detail and "max_completion_tokens" in detail and "max_tokens" in body:
        body["max_completion_tokens"] = body.pop("max_tokens")
    elif "stream" in detail and body["stream"]:
        body["stream"] = False
    elif body.get("reasoning_effort") and any(
        word in detail for word in ("effort", "reasoning", "unsupported", "unrecognized", "unknown", "invalid", "extra")
    ):
        lower = LOWER_EFFORT.get(body.pop("reasoning_effort"))
        if lower:
            body["reasoning_effort"] = lower
    elif "max_tokens" in detail and body.get("max_tokens", 0) > 4096:
        body["max_tokens"] //= 2
    else:
        return False
    return True


def ask(choice, system, payload, images, *, timeout_s=120, max_tokens=8192, stop=None):
    """发一次看图请求，返回 (JSON 对象, 耗时秒数)。images 是 [(说明, JPEG 字节)]。"""
    content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]
    for label, data in images:
        url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        content += [{"type": "text", "text": f"[{label}]"}, {"type": "image_url", "image_url": {"url": url}}]
    body = {
        "model": choice.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "stream": True,
    }
    effort = choice.effort
    if effort == "auto_max":
        effort = agent_api.resolve_highest_reasoning_effort(choice.endpoint, choice.model, choice.key)
    if effort and effort != "default":
        body["reasoning_effort"] = effort

    started = time.monotonic()
    retries, corrected = 0, False
    while True:
        remaining = started + timeout_s - time.monotonic()
        if remaining <= 0:
            raise ModelError(f"模型 {timeout_s:.0f} 秒内没有答完")
        try:
            text, finish = _send(choice, body, remaining, stop)
        except HTTPError as exc:
            detail = agent_api.extract_http_error_detail(exc)
            if exc.code in (400, 422) and _adjust(body, detail):
                continue
            if exc.code not in BUSY or retries >= 2:
                raise ModelError(f"模型接口返回 {exc.code}" + (f"：{detail}" if detail else "")) from None
        except (URLError, OSError, ValueError, KeyError, IndexError) as exc:
            if retries >= 2:
                raise ModelError(f"连不上模型接口：{exc}") from None
        else:
            try:
                return parse_object(text), time.monotonic() - started
            except ValueError:
                limit = "max_tokens" if "max_tokens" in body else "max_completion_tokens"
                if finish == "length" and body[limit] < 32768:
                    body[limit] *= 2
                    continue
                if corrected:
                    raise ModelError("模型没有按要求返回 JSON") from None
                corrected = True
                body["messages"] += [
                    {"role": "assistant", "content": text[-4000:] or "（没有正文）"},
                    {"role": "user", "content": "只返回要求的 JSON 对象，不要附加说明。"},
                ]
                continue
        retries += 1
        wait = threading.Event()
        until = time.monotonic() + 1.5 * retries
        while time.monotonic() < until:
            if stop is not None and stop():
                raise ModelStopped("已取消模型请求")
            wait.wait(0.1)


def probe(choice, timeout_s=60, stop=None):
    """用一张写着随机数字的图确认模型真的能看图，并量一次耗时。"""
    from pipeline.collect.frames import number_card

    digits = "".join(random.choices("23456789", k=4))
    reply, seconds = ask(
        choice, "看图回答问题，只返回 JSON 对象。",
        {"问题": "图里写的四位数字是什么", "返回格式": {"digits": "四位数字"}},
        [("测试图", number_card(digits))], timeout_s=timeout_s, max_tokens=2048, stop=stop,
    )
    seen = re.sub(r"\D", "", str(reply.get("digits") or ""))
    return {"sees_images": seen == digits, "seconds": round(seconds, 1)}
