"""Saved multi-step workflow automation engine with safety approval & emergency stop."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from config.settings import SettingsManager, settings_manager
from database.db import Database, db as default_db, safe_json_loads, utc_now_iso
from security.audit import AuditLogger, audit_logger
from security.guard import SecurityGuard, security_guard

SUPPORTED_STEP_TYPES = {
    "notify",
    "open_url",
    "command",
    "create_todo",
    "create_note",
    "create_reminder",
    "organize_files",
    "daily_briefing",
}


class WorkflowEngine:
    """Persists and executes repeatable multi-step automation workflows."""

    def __init__(
        self,
        database: Database = default_db,
        guard: SecurityGuard = security_guard,
        settings: SettingsManager = settings_manager,
        audit: AuditLogger = audit_logger,
    ):
        self.db = database
        self.guard = guard
        self.settings = settings
        self.audit = audit
        self._step_handlers: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        self.guard.register_handler("run_workflow", lambda p: self._exec_workflow_sync(int(p["workflow_id"])))

    def register_step_handler(self, step_type: str, handler: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        self._step_handlers[step_type] = handler

    def _compute_next_run(self, schedule_type: str, schedule_value: str) -> str:
        now = datetime.now().astimezone()
        if schedule_type == "interval":
            try:
                mins = max(1, int(schedule_value))
                return (now + timedelta(minutes=mins)).isoformat(timespec="seconds")
            except ValueError:
                return ""
        if schedule_type == "daily" and ":" in schedule_value:
            try:
                hh, mm = [int(x) for x in schedule_value.split(":")[:2]]
                nxt = now.replace(hour=min(23, hh), minute=min(59, mm), second=0, microsecond=0)
                if nxt <= now:
                    nxt += timedelta(days=1)
                return nxt.isoformat(timespec="seconds")
            except ValueError:
                return ""
        return ""

    def create_workflow(
        self,
        name: str,
        steps: List[Dict[str, Any]],
        description: str = "",
        schedule_type: str = "manual",
        schedule_value: str = "",
    ) -> Dict[str, Any]:
        cleaned_name = (name or "").strip()[:100]
        if not cleaned_name:
            raise ValueError("Workflow name is required.")
        if not steps:
            raise ValueError("Workflow must contain at least one step.")
        for s in steps:
            if s.get("type") not in SUPPORTED_STEP_TYPES:
                raise ValueError(f"Unsupported step type: {s.get('type')}")
        if schedule_type not in ("manual", "interval", "daily"):
            schedule_type = "manual"
        next_run = self._compute_next_run(schedule_type, schedule_value)
        cur = self.db.execute(
            """
            INSERT INTO workflows (name, description, steps_json, schedule_type, schedule_value, next_run_at, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                cleaned_name,
                description[:300],
                json.dumps(steps, ensure_ascii=False),
                schedule_type,
                schedule_value[:40],
                next_run,
                utc_now_iso(),
            ),
        )
        return self.get_workflow(int(cur.lastrowid or 0)) or {}

    def _hydrate(self, row: Dict[str, Any]) -> Dict[str, Any]:
        row["steps"] = safe_json_loads(row.pop("steps_json", "[]"), [])
        return row

    def get_workflow(self, workflow_id: int) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone("SELECT * FROM workflows WHERE id = ?", (workflow_id,))
        return self._hydrate(row) if row else None

    def list_workflows(self) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM workflows ORDER BY id DESC")
        return [self._hydrate(r) for r in rows]

    def delete_workflow(self, workflow_id: int) -> bool:
        return self.db.execute("DELETE FROM workflows WHERE id = ?", (workflow_id,)).rowcount > 0

    def seed_defaults(self) -> None:
        if self.list_workflows():
            return
        self.create_workflow(
            name="Morning Launch Checklist",
            description="Creates a daily check-in note and sends a JARVIS startup alert.",
            steps=[
                {"type": "notify", "params": {"title": "JARVIS", "content": "Morning protocols initiated."}},
                {"type": "create_todo", "params": {"title": "Review today's reminders & top priorities", "priority": "normal"}},
            ],
            schedule_type="manual",
        )
        self.create_workflow(
            name="Workspace Tidy (Preview)",
            description="Scans workspace files and queues an approval request to organize them by type.",
            steps=[
                {"type": "organize_files", "params": {"path": ""}},
            ],
            schedule_type="manual",
        )

    def run_workflow(self, workflow_id: int, force_no_approval: bool = False) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        wf = self.get_workflow(workflow_id)
        if not wf:
            return {"error": f"Workflow #{workflow_id} not found."}
        if self.settings.get("permissions", "require_approval_workflows", True) and not force_no_approval:
            appr = self.guard.create_approval(
                category="workflow",
                action="run_workflow",
                description=f"Run workflow '{wf['name']}' ({len(wf['steps'])} steps)",
                payload={"workflow_id": workflow_id},
                risk="medium",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_workflow_sync(workflow_id)

    def _exec_workflow_sync(self, workflow_id: int) -> Dict[str, Any]:
        wf = self.get_workflow(workflow_id)
        if not wf:
            return {"error": "Workflow not found."}
        results: List[Dict[str, Any]] = []
        for idx, step in enumerate(wf["steps"], 1):
            if self.guard.is_stopped:
                results.append({"step": idx, "type": step.get("type"), "aborted": True, "reason": "Emergency stop active."})
                break
            stype = step.get("type", "")
            params = step.get("params") or {}
            handler = self._step_handlers.get(stype)
            if not handler:
                results.append({"step": idx, "type": stype, "error": f"No handler for '{stype}'."})
                continue
            try:
                out = handler(params)
                results.append({"step": idx, "type": stype, "result": out})
            except Exception as exc:
                results.append({"step": idx, "type": stype, "error": str(exc)})

        now_iso = utc_now_iso()
        next_run = self._compute_next_run(wf["schedule_type"], wf["schedule_value"])
        self.db.execute(
            "UPDATE workflows SET last_run_at = ?, next_run_at = ? WHERE id = ?",
            (now_iso, next_run, workflow_id),
        )
        self.audit.log("workflow", "run", "ok", details={"workflow": wf["name"], "steps_executed": len(results)})
        return {"ok": True, "workflow": wf["name"], "results": results, "last_run_at": now_iso}

    def pop_due_workflows(self) -> List[Dict[str, Any]]:
        now = datetime.now().astimezone()
        due: List[Dict[str, Any]] = []
        for wf in self.list_workflows():
            if not wf.get("enabled") or wf["schedule_type"] == "manual" or not wf.get("next_run_at"):
                continue
            try:
                nxt = datetime.fromisoformat(wf["next_run_at"].replace("Z", "+00:00"))
                if nxt.tzinfo is None:
                    nxt = nxt.astimezone()
            except ValueError:
                continue
            if nxt <= now:
                due.append(wf)
        return due


workflow_engine = WorkflowEngine()
