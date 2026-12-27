"""工作流定义与运行 Trace 的本地持久化仓库。"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pipeline.workflow.schema import SAFE_ID_RE, SCHEMA_VERSION, WorkflowValidationError, validate_workflow
from pipeline.workflow.templates import get_builtin_template


def new_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:16]}"


class WorkflowStore:
    """管理 `runs/aspire/workflows/` 与 `runs/aspire/workflow_runs/`。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.workflows_dir = self.root / "runs" / "aspire" / "workflows"
        self.runs_dir = self.root / "runs" / "aspire" / "workflow_runs"

    def list_workflows(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if self.workflows_dir.is_dir():
            for path in sorted(self.workflows_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                items.append({
                    "id": str(data.get("id") or path.stem),
                    "name": str(data.get("name") or path.stem),
                    "description": str(data.get("description") or ""),
                    "builtin": False,
                    "node_count": len(data.get("nodes") or []),
                    "edge_count": len(data.get("edges") or []),
                    "updated_at": str(data.get("updated_at") or ""),
                })
        return items

    def get_workflow(self, wf_id: str) -> dict[str, Any]:
        wid = str(wf_id or "").strip()
        if not wid or not SAFE_ID_RE.fullmatch(wid):
            raise FileNotFoundError(f"无效的工作流 ID：{wf_id!r}")
        tpl = get_builtin_template(wid)
        if tpl is not None:
            return tpl
        path = self.workflows_dir / f"{wid}.json"
        if not path.is_file():
            raise FileNotFoundError(f"未找到工作流：{wid}")
        return json.loads(path.read_text(encoding="utf-8"))

    def save_workflow(self, workflow: dict[str, Any], *, known_node_types: set[str] | None = None) -> dict[str, Any]:
        if not isinstance(workflow, dict):
            raise WorkflowValidationError("工作流必须是 JSON 对象")
        data = dict(workflow)
        data["schema_version"] = SCHEMA_VERSION
        wid = str(data.get("id") or "").strip()
        if not wid or wid.startswith("tpl_"):
            wid = new_id("wf")
        if not SAFE_ID_RE.fullmatch(wid):
            raise WorkflowValidationError(f"工作流 ID 格式无效：{wid!r}")
        data["id"] = wid
        data["builtin"] = False
        data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        check = validate_workflow(data, known_node_types=known_node_types)
        if not check["valid"]:
            raise WorkflowValidationError("；".join(check["errors"]))

        self.workflows_dir.mkdir(parents=True, exist_ok=True)
        target = self.workflows_dir / f"{wid}.json"
        tmp = target.with_suffix(f".{uuid4().hex}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
        return data

    def delete_workflow(self, wf_id: str) -> bool:
        wid = str(wf_id or "").strip()
        if not wid or not SAFE_ID_RE.fullmatch(wid):
            raise WorkflowValidationError("无效的工作流 ID")
        if get_builtin_template(wid) is not None:
            raise WorkflowValidationError("内置模板为只读，无法删除（可复制后另存为自定义工作流）")
        path = self.workflows_dir / f"{wid}.json"
        if not path.is_file():
            return False
        path.unlink()
        return True

    def list_runs(self, *, limit: int = 30) -> list[dict[str, Any]]:
        if not self.runs_dir.is_dir():
            return []
        dirs = sorted(
            (d for d in self.runs_dir.iterdir() if d.is_dir() and (d / "trace.json").is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        out: list[dict[str, Any]] = []
        for d in dirs[:limit]:
            try:
                tr = json.loads((d / "trace.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({
                "run_id": tr.get("run_id") or d.name,
                "workflow_id": tr.get("workflow_id") or "",
                "workflow_name": tr.get("workflow_name") or "",
                "status": tr.get("status") or "unknown",
                "mode": tr.get("mode", "workflow"),
                "outcome": tr.get("outcome", ""),
                "started_at": tr.get("started_at") or "",
                "finished_at": tr.get("finished_at"),
                "step_count": len(tr.get("steps") or []),
                "dry_run": bool((tr.get("sys_vars") or {}).get("dry_run", True)),
            })
        return out

    def load_run_trace(self, run_id: str) -> dict[str, Any]:
        rid = str(run_id or "").strip()
        if not rid or not SAFE_ID_RE.fullmatch(rid):
            raise FileNotFoundError(f"无效的运行 ID：{run_id!r}")
        p = self.runs_dir / rid / "trace.json"
        if not p.is_file():
            raise FileNotFoundError(f"未找到运行记录：{rid}")
        return json.loads(p.read_text(encoding="utf-8"))

    def read_run_image(self, run_id: str, raw_path: str) -> tuple[bytes, str]:
        """安全读取指定工作流运行目录内的图像文件（防路径穿越）。"""
        rid = str(run_id or "").strip()
        if not rid or not SAFE_ID_RE.fullmatch(rid):
            raise FileNotFoundError("无效的 run_id")
        base = (self.runs_dir / rid).resolve()
        p = Path(str(raw_path or "").strip())
        if not p.is_absolute():
            p = (base / p).resolve()
        else:
            p = p.resolve()
        # 允许读取本次 run_dir 内的图，或 runs/aspire/ 下的只读历史回放图
        aspire_root = (self.root / "runs" / "aspire").resolve()
        if not (p.is_relative_to(base) or p.is_relative_to(aspire_root)):
            raise FileNotFoundError("拒绝访问运行目录之外的文件")
        if not p.is_file() or p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            raise FileNotFoundError(f"图片不存在：{p.name}")
        mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
        return p.read_bytes(), mime
