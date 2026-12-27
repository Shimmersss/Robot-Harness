"""ASPIRE 与工作流共用的模型回复解析器，纯标准库，可独立回放。"""

from __future__ import annotations

import json
import re
from typing import Any

_JSON_BLOCK_RE = re.compile(r"```json[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)
_PY_BLOCK_RE = re.compile(r"```(?:python|py)[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)


def parse_l2_model_reply(reply: str) -> dict[str, Any]:
    """解析 L2 双代码块回复（```json``` + ```python```），同时兼容单 JSON 中内嵌 policy_code。"""
    text = (reply or "").strip()
    py_match = _PY_BLOCK_RE.search(text)
    py_code = py_match.group(1).strip() if py_match else ""

    jm = _JSON_BLOCK_RE.search(text)
    json_str = jm.group(1).strip() if jm else text
    if not jm:
        # 去掉 python 代码块后再截取最外层 JSON
        cleaned = _PY_BLOCK_RE.sub("", text).strip()
        s_idx, e_idx = cleaned.find("{"), cleaned.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            json_str = cleaned[s_idx : e_idx + 1]
    obj = json.loads(json_str)
    if not isinstance(obj, dict):
        raise ValueError("模型未返回 JSON 决策对象")
    if py_code and not obj.get("policy_code"):
        obj["policy_code"] = py_code
    return obj
