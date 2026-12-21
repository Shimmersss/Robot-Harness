"""ASPIRE 真机持久化反思记忆库（借鉴 NVlabs/ASPIRE 技能评级、验证晋升、原地修订与 Changelog 归档）。

核心规则：
1. 每条记忆区分状态：`candidate`（模型刚提出的待验证假设）与 `verified`（经实拍/执行验证或人工确认的可靠规则）；
2. 原地修订、不堆砌冲突补丁（Merge, don't append）：模型可通过 `memory_ops` 对自己沉淀的旧记忆评级
   （`useful` / `misleading` / `wrong`）、原地覆盖（`update`）或删除（`delete`），旧版本自动归档至
   `reflection_memory_changelog.json`，保证主记忆库始终只保留「当下为真」的结论；
3. 人工保护护栏：`source == "human"` 的人工铁律默认为 `verified` 且对大模型只读，模型无法擅自篡改或删除。
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import time
from typing import Any

DEFAULT_MEMORY_PATH = Path("runs/aspire/reflection_memory.json")
MAX_MEMORY_ITEMS = 30
MAX_CHANGELOG_ITEMS = 120
VALID_TOPICS = ("localize", "grasp", "transport", "manipulation", "general")


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_topic(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_TOPICS else "general"


def _normalize_item(raw: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    source = str(raw.get("source") or "model_reflection").strip()
    is_human = source == "human"
    status = str(raw.get("status") or "").strip().lower()
    if status not in ("verified", "candidate"):
        status = "verified" if is_human else "candidate"
    if is_human:
        status = "verified"

    ev_count = raw.get("evidence_count")
    try:
        ev_int = max(0, int(ev_count)) if ev_count is not None else (1 if status == "verified" else 0)
    except (TypeError, ValueError):
        ev_int = 1 if status == "verified" else 0

    rev = raw.get("revision")
    try:
        rev_int = max(1, int(rev)) if rev is not None else 1
    except (TypeError, ValueError):
        rev_int = 1

    created = str(raw.get("created_at") or _now_str())
    return {
        "id": str(raw.get("id") or f"mem_{int(time.time() * 1000)}_{idx}"),
        "topic": _normalize_topic(raw.get("topic")),
        "status": status,
        "trigger": str(raw.get("trigger") or "").strip()[:160],
        "lesson": str(raw.get("lesson") or "").strip()[:320],
        "code_snippet": str(raw.get("code_snippet") or "").strip()[:600],
        "root_cause": str(raw.get("root_cause") or "").strip()[:240],
        "task_tag": str(raw.get("task_tag") or "").strip()[:60],
        "evidence_count": ev_int,
        "revision": rev_int,
        "source": source,
        "created_at": created,
        "updated_at": str(raw.get("updated_at") or created),
        "last_reason": str(raw.get("last_reason") or "").strip()[:200],
    }


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + ".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)


class ReflectionMemoryStore:
    """持久化本机反思记忆库 + Changelog 归档（零重型依赖，Web 与 L2 引擎共享）。"""

    def __init__(self, path: Path = DEFAULT_MEMORY_PATH) -> None:
        self.path = Path(path)
        self.changelog_path = self.path.with_name(self.path.stem + "_changelog.json")

    def load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [
                    _normalize_item(x, idx)
                    for idx, x in enumerate(data)
                    if isinstance(x, dict) and str(x.get("lesson") or "").strip()
                ]
        except (OSError, ValueError):
            pass
        return []

    def save(self, items: list[dict[str, Any]]) -> None:
        normalized = [_normalize_item(x, idx) for idx, x in enumerate(items[:MAX_MEMORY_ITEMS])]
        _atomic_write_json(self.path, normalized)

    def load_changelog(self, limit: int = 30) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.changelog_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)][:limit]
        except (OSError, ValueError):
            pass
        return []

    def _append_changelog(self, entry: dict[str, Any]) -> None:
        log = self.load_changelog(limit=MAX_CHANGELOG_ITEMS)
        log.insert(0, {"timestamp": _now_str(), **entry})
        _atomic_write_json(self.changelog_path, log[:MAX_CHANGELOG_ITEMS])

    def add_lesson(
        self,
        lesson: str,
        *,
        root_cause: str = "",
        task_tag: str = "",
        source: str = "model_reflection",
        topic: str = "general",
        trigger: str = "",
        code_snippet: str = "",
        status: str | None = None,
    ) -> dict[str, Any] | None:
        text = str(lesson or "").strip()
        if len(text) < 4:
            return None
        text = text[:320]
        items = self.load()
        if any(str(it.get("lesson", "")).strip() == text for it in items):
            return None
        is_human = source == "human"
        st = "verified" if is_human else (status if status in ("verified", "candidate") else "candidate")
        now = _now_str()
        entry = _normalize_item(
            {
                "id": f"mem_{int(time.time() * 1000)}_{len(items)}",
                "topic": _normalize_topic(topic),
                "status": st,
                "trigger": str(trigger or "").strip()[:160],
                "lesson": text,
                "code_snippet": str(code_snippet or "").strip()[:600],
                "root_cause": str(root_cause or "").strip()[:240],
                "task_tag": str(task_tag or "").strip()[:60],
                "evidence_count": 1 if st == "verified" else 0,
                "revision": 1,
                "source": source,
                "created_at": now,
                "updated_at": now,
            },
            len(items),
        )
        items.insert(0, entry)
        self.save(items)
        self._append_changelog(
            {
                "op": "add",
                "id": entry["id"],
                "actor": source,
                "status": entry["status"],
                "new_lesson": entry["lesson"],
                "reason": root_cause or "新增经验",
            }
        )
        return entry

    def delete_lesson(self, lesson_id: str, *, actor: str = "human", reason: str = "") -> list[dict[str, Any]]:
        items = self.load()
        target = next((it for it in items if it.get("id") == lesson_id), None)
        if target is None:
            return items
        if actor != "human" and target.get("source") == "human":
            raise PermissionError("人工铁律受只读保护，模型不可删除")
        kept = [it for it in items if it.get("id") != lesson_id]
        self.save(kept)
        self._append_changelog(
            {
                "op": "delete",
                "id": lesson_id,
                "actor": actor,
                "old_lesson": target.get("lesson", ""),
                "old_status": target.get("status", ""),
                "reason": reason or ("人工删除" if actor == "human" else "被实拍证伪删除"),
            }
        )
        return kept

    def update_lesson(
        self,
        lesson_id: str,
        *,
        lesson: str | None = None,
        trigger: str | None = None,
        code_snippet: str | None = None,
        topic: str | None = None,
        status: str | None = None,
        reason: str = "",
        actor: str = "human",
        increment_evidence: bool = False,
    ) -> dict[str, Any] | None:
        items = self.load()
        idx = next((i for i, it in enumerate(items) if it.get("id") == lesson_id), None)
        if idx is None:
            return None
        cur = dict(items[idx])
        if actor != "human" and cur.get("source") == "human":
            raise PermissionError("人工铁律受只读保护，模型不可修改")

        old_lesson = cur.get("lesson", "")
        old_status = cur.get("status", "candidate")
        changed = False

        if lesson is not None and str(lesson).strip() and len(str(lesson).strip()) >= 4:
            new_text = str(lesson).strip()[:320]
            if new_text != cur["lesson"]:
                cur["lesson"] = new_text
                changed = True
        if trigger is not None:
            new_tr = str(trigger).strip()[:160]
            if new_tr != cur.get("trigger", ""):
                cur["trigger"] = new_tr
                changed = True
        if code_snippet is not None:
            new_code = str(code_snippet).strip()[:600]
            if new_code != cur.get("code_snippet", ""):
                cur["code_snippet"] = new_code
                changed = True
        if topic is not None:
            nt = _normalize_topic(topic)
            if nt != cur.get("topic"):
                cur["topic"] = nt
                changed = True
        if status in ("verified", "candidate") and cur.get("source") != "human":
            if status != cur.get("status"):
                cur["status"] = status
                changed = True
        if increment_evidence:
            cur["evidence_count"] = int(cur.get("evidence_count") or 0) + 1
            changed = True

        if not changed:
            return cur

        cur["revision"] = int(cur.get("revision") or 1) + 1
        cur["updated_at"] = _now_str()
        if reason:
            cur["last_reason"] = str(reason).strip()[:200]
        items[idx] = cur
        self.save(items)
        self._append_changelog(
            {
                "op": "promote" if (old_status != "verified" and cur["status"] == "verified" and cur["lesson"] == old_lesson) else "update",
                "id": lesson_id,
                "actor": actor,
                "old_status": old_status,
                "new_status": cur["status"],
                "old_lesson": old_lesson,
                "new_lesson": cur["lesson"],
                "reason": str(reason or "修订经验")[:200],
            }
        )
        return cur

    def apply_model_ops(
        self,
        ops: Any,
        *,
        task_tag: str = "",
        allow_promote: bool = True,
        max_ops: int = 6,
    ) -> list[dict[str, Any]]:
        """执行大模型输出的 `memory_ops`（评级/晋升/原地修订/删除/新增），返回可审计执行记录。"""
        if not isinstance(ops, list):
            return []
        applied: list[dict[str, Any]] = []
        for raw_op in ops[:max_ops]:
            if not isinstance(raw_op, dict):
                continue
            op = str(raw_op.get("op") or "").strip().lower()
            mem_id = str(raw_op.get("id") or "").strip()
            reason = str(raw_op.get("reason") or raw_op.get("root_cause") or "").strip()[:200]

            if op == "add":
                added = self.add_lesson(
                    str(raw_op.get("lesson") or ""),
                    root_cause=reason,
                    task_tag=task_tag,
                    source="model_reflection",
                    topic=str(raw_op.get("topic") or "general"),
                    trigger=str(raw_op.get("trigger") or ""),
                    code_snippet=str(raw_op.get("code_snippet") or ""),
                    status="candidate",
                )
                if added:
                    applied.append({"op": "add", "id": added["id"], "status": added["status"], "lesson": added["lesson"], "reason": reason})
                continue

            if op == "delete" and mem_id:
                try:
                    before = {it["id"]: it for it in self.load()}
                    if mem_id not in before:
                        applied.append({"op": "delete", "id": mem_id, "outcome": "not_found"})
                        continue
                    self.delete_lesson(mem_id, actor="model_reflection", reason=reason or "模型复盘证伪删除")
                    applied.append({
                        "op": "delete",
                        "id": mem_id,
                        "outcome": "deleted",
                        "old_lesson": before[mem_id]["lesson"],
                        "reason": reason,
                    })
                except PermissionError:
                    applied.append({"op": "delete", "id": mem_id, "outcome": "skipped_human_protected"})
                continue

            if op == "update" and mem_id:
                try:
                    before = {it["id"]: it for it in self.load()}
                    if mem_id not in before:
                        applied.append({"op": "update", "id": mem_id, "outcome": "not_found"})
                        continue
                    updated = self.update_lesson(
                        mem_id,
                        lesson=raw_op.get("lesson") or raw_op.get("updated_lesson"),
                        trigger=raw_op.get("trigger") if "trigger" in raw_op else raw_op.get("updated_trigger"),
                        code_snippet=raw_op.get("code_snippet") if "code_snippet" in raw_op else raw_op.get("updated_code"),
                        topic=raw_op.get("topic"),
                        status="candidate",  # 改写后的经验需重新实测验证
                        reason=reason or "模型原地修订旧经验",
                        actor="model_reflection",
                    )
                    if updated:
                        applied.append({
                            "op": "update",
                            "id": mem_id,
                            "outcome": "updated",
                            "old_lesson": before[mem_id]["lesson"],
                            "new_lesson": updated["lesson"],
                            "status": updated["status"],
                            "reason": reason,
                        })
                except PermissionError:
                    applied.append({"op": "update", "id": mem_id, "outcome": "skipped_human_protected"})
                continue

            if op == "grade" and mem_id:
                verdict = str(raw_op.get("verdict") or "").strip().lower()
                before = {it["id"]: it for it in self.load()}
                if mem_id not in before:
                    applied.append({"op": "grade", "id": mem_id, "verdict": verdict, "outcome": "not_found"})
                    continue
                target = before[mem_id]

                if verdict == "useful":
                    if target.get("source") == "human":
                        applied.append({"op": "grade", "id": mem_id, "verdict": "useful", "outcome": "confirmed_human"})
                        continue
                    new_st = "verified" if allow_promote else target.get("status", "candidate")
                    updated = self.update_lesson(
                        mem_id,
                        status=new_st,
                        reason=reason or "实机执行验证有效",
                        actor="model_reflection",
                        increment_evidence=True,
                    )
                    if updated:
                        applied.append({
                            "op": "grade",
                            "id": mem_id,
                            "verdict": "useful",
                            "outcome": "promoted_verified" if (target["status"] != "verified" and updated["status"] == "verified") else "confirmed",
                            "lesson": updated["lesson"],
                            "evidence_count": updated["evidence_count"],
                            "reason": reason,
                        })
                elif verdict == "wrong":
                    if target.get("source") == "human":
                        applied.append({"op": "grade", "id": mem_id, "verdict": "wrong", "outcome": "skipped_human_protected"})
                        continue
                    replacement = str(raw_op.get("updated_lesson") or raw_op.get("lesson") or "").strip()
                    if len(replacement) >= 4:
                        updated = self.update_lesson(
                            mem_id,
                            lesson=replacement,
                            trigger=raw_op.get("updated_trigger") if "updated_trigger" in raw_op else raw_op.get("trigger"),
                            code_snippet=raw_op.get("updated_code") if "updated_code" in raw_op else raw_op.get("code_snippet"),
                            status="candidate",
                            reason=reason or "评级 wrong：原地替换为修正版",
                            actor="model_reflection",
                        )
                        if updated:
                            applied.append({
                                "op": "grade",
                                "id": mem_id,
                                "verdict": "wrong",
                                "outcome": "replaced",
                                "old_lesson": target["lesson"],
                                "new_lesson": updated["lesson"],
                                "reason": reason,
                            })
                    else:
                        self.delete_lesson(mem_id, actor="model_reflection", reason=reason or "评级 wrong：直接删除证伪经验")
                        applied.append({
                            "op": "grade",
                            "id": mem_id,
                            "verdict": "wrong",
                            "outcome": "deleted",
                            "old_lesson": target["lesson"],
                            "reason": reason,
                        })
                elif verdict == "misleading":
                    if target.get("source") == "human":
                        applied.append({"op": "grade", "id": mem_id, "verdict": "misleading", "outcome": "skipped_human_protected"})
                        continue
                    updated = self.update_lesson(
                        mem_id,
                        lesson=raw_op.get("updated_lesson") or raw_op.get("lesson"),
                        trigger=raw_op.get("updated_trigger") if "updated_trigger" in raw_op else raw_op.get("trigger"),
                        code_snippet=raw_op.get("updated_code") if "updated_code" in raw_op else raw_op.get("code_snippet"),
                        status="candidate",
                        reason=reason or "评级 misleading：收窄触发条件并修正",
                        actor="model_reflection",
                    )
                    if updated:
                        applied.append({
                            "op": "grade",
                            "id": mem_id,
                            "verdict": "misleading",
                            "outcome": "refined",
                            "old_lesson": target["lesson"],
                            "new_lesson": updated["lesson"],
                            "trigger": updated["trigger"],
                            "reason": reason,
                        })
        return applied

    def recent_for_prompt(self, limit: int = 15) -> list[dict[str, Any]]:
        """返回供大模型读取与自主评级修订的精简记忆列表（verified 优先，携带 id 与只读标记）。"""
        items = self.load()
        items.sort(key=lambda x: (0 if x.get("source") == "human" else (1 if x.get("status") == "verified" else 2)))
        out: list[dict[str, Any]] = []
        for it in items[:limit]:
            entry: dict[str, Any] = {
                "id": it["id"],
                "topic": it["topic"],
                "status": it["status"],
                "readonly_for_model": it["source"] == "human",
                "evidence_count": it["evidence_count"],
                "lesson": it["lesson"],
            }
            if it.get("trigger"):
                entry["trigger"] = it["trigger"]
            if it.get("code_snippet"):
                entry["code_snippet"] = it["code_snippet"]
            if it.get("root_cause"):
                entry["root_cause"] = it["root_cause"]
            out.append(entry)
        return out
