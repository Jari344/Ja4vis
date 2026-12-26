"""Security guardrails: command allowlist, path sandbox, permissions, emergency stop."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from config.settings import SettingsManager, settings_manager
from database.db import Database, db as default_db, safe_json_loads, utc_now_iso
from security.audit import AuditLogger, audit_logger as default_audit, sanitize_data

# Strictly blocked shell metacharacters so untrusted input can never chain commands
SHELL_META_TOKENS = (";", "&&", "||", "|", "`", "$(", "${", ">", "<", "\n", "\r")

# Explicitly allowed base commands (executed with shell=False)
ALLOWED_COMMANDS: Dict[str, str] = {
    "ls": "List directory contents",
    "pwd": "Print working directory",
    "whoami": "Print current user",
    "date": "Show current date/time",
    "uname": "Show system kernel info",
    "df": "Show disk usage",
    "free": "Show memory usage",
    "cat": "Read file contents",
    "head": "Show first lines of file",
    "tail": "Show last lines of file",
    "wc": "Count lines/words/bytes",
    "grep": "Search text in files",
    "find": "Search files (read-only flags)",
    "echo": "Print safe text",
    "mkdir": "Create directories",
    "git": "Git version control (safe subcommands)",
    "python3": "Python interpreter (version / pytest / unittest / py_compile / workspace scripts)",
    "python": "Python interpreter (version / pytest / unittest / py_compile / workspace scripts)",
    "pytest": "Run pytest test suites",
    "pip": "Inspect installed Python packages (list/show)",
    "getprop": "Read Android system properties (read-only)",
}

# Destructive or unsafe commands/fragments that are always denied
FORBIDDEN_COMMANDS = {
    "rm", "rmdir", "shred", "dd", "mkfs", "fdisk", "parted", "shutdown",
    "reboot", "poweroff", "halt", "su", "sudo", "chmod", "chown", "kill",
    "killall", "pkill", "curl", "wget", "nc", "netcat", "ssh", "scp", "eval",
    "exec", "bash", "sh", "zsh", "fish", "crontab", "format", "del", "reg",
}

FORBIDDEN_GIT_SUBCOMMANDS = {"push", "reset", "clean", "rebase", "filter-branch"}
FORBIDDEN_GIT_FLAGS = {"--force", "-f", "--hard", "-D"}
FORBIDDEN_FIND_FLAGS = {"-delete", "-exec", "-execdir", "-ok", "-okdir"}
FORBIDDEN_PIP_SUBCOMMANDS = {"uninstall", "install"}  # Keep package mutation manual/explicit

# Files that file/developer tools must never read or modify to protect secrets
PROTECTED_FILENAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}


@dataclass
class CommandCheck:
    allowed: bool
    argv: List[str]
    risk: str
    reason: str
    needs_approval: bool


class SecurityGuard:
    """Central enforcement engine for JARVIS permissions and safety."""

    def __init__(
        self,
        database: Database = default_db,
        settings: SettingsManager = settings_manager,
        audit: AuditLogger = default_audit,
    ):
        self.db = database
        self.settings = settings
        self.audit = audit
        self._lock = threading.RLock()
        self._emergency_stop = False
        self._stop_reason = ""
        self._active_procs: Dict[int, subprocess.Popen] = {}
        self._approval_handlers: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}

    # --- Emergency Stop ---

    @property
    def is_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stop

    def stop_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "stopped": self._emergency_stop,
                "reason": self._stop_reason,
                "active_processes": len(self._active_procs),
            }

    def register_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._active_procs[proc.pid] = proc

    def unregister_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._active_procs.pop(proc.pid, None)

    def trigger_emergency_stop(self, reason: str = "User triggered emergency stop") -> Dict[str, Any]:
        killed = 0
        with self._lock:
            self._emergency_stop = True
            self._stop_reason = reason
            procs = list(self._active_procs.values())
            self._active_procs.clear()

        for proc in procs:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                killed += 1
            except OSError:
                try:
                    os.kill(proc.pid, signal.SIGKILL)
                    killed += 1
                except OSError:
                    pass

        # Cancel all pending approvals
        now = utc_now_iso()
        cur = self.db.execute(
            "UPDATE pending_approvals SET status = 'cancelled', resolved_at = ? WHERE status = 'pending'",
            (now,),
        )
        cancelled = cur.rowcount

        self.audit.log(
            category="security",
            action="emergency_stop",
            status="triggered",
            actor="user",
            risk="high",
            details={"reason": reason, "killed_processes": killed, "cancelled_approvals": cancelled},
        )
        return {
            "stopped": True,
            "reason": reason,
            "killed_processes": killed,
            "cancelled_approvals": cancelled,
        }

    def resume_from_stop(self) -> Dict[str, Any]:
        with self._lock:
            self._emergency_stop = False
            self._stop_reason = ""
        self.audit.log(
            category="security",
            action="emergency_resume",
            status="ok",
            actor="user",
            risk="medium",
            details={"message": "Systems resumed by user."},
        )
        return {"stopped": False, "reason": ""}

    def assert_not_stopped(self) -> None:
        if self.is_stopped:
            raise PermissionError("EMERGENCY STOP is active. Resume systems before executing actions.")

    # --- Path Sandbox ---

    def resolve_safe_path(self, raw_path: str, allow_protected: bool = False) -> Path:
        if not raw_path or not str(raw_path).strip():
            raise ValueError("Path cannot be empty.")
        allowed_roots = self.settings.get_allowed_roots()
        candidate = Path(str(raw_path).strip()).expanduser()
        if not candidate.is_absolute():
            # Relative paths resolve inside JARVIS workspace
            candidate = allowed_roots[0] / candidate
        resolved = candidate.resolve()

        in_root = False
        for root in allowed_roots:
            try:
                resolved.relative_to(root)
                in_root = True
                break
            except ValueError:
                continue

        if not in_root:
            self.audit.log(
                category="security",
                action="path_blocked",
                status="blocked",
                risk="high",
                details={"requested": raw_path, "resolved": str(resolved)},
            )
            raise PermissionError(
                f"Access denied outside allowed directories: {raw_path}. "
                "Add directories via JARVIS_ALLOWED_ROOTS in .env if needed."
            )

        if not allow_protected and resolved.name.lower() in PROTECTED_FILENAMES:
            self.audit.log(
                category="security",
                action="secret_file_blocked",
                status="blocked",
                risk="high",
                details={"file": resolved.name},
            )
            raise PermissionError(f"Access to sensitive file '{resolved.name}' is blocked for security.")

        return resolved

    # --- Command Allowlist ---

    def validate_command(self, command_str: str) -> CommandCheck:
        raw = (command_str or "").strip()
        if not raw:
            return CommandCheck(False, [], "low", "Empty command.", False)

        for token in SHELL_META_TOKENS:
            if token in raw:
                return CommandCheck(
                    False,
                    [],
                    "high",
                    f"Blocked unsafe shell operator '{token}'. Run single allowlisted commands only.",
                    False,
                )

        try:
            argv = shlex.split(raw)
        except ValueError as exc:
            return CommandCheck(False, [], "medium", f"Invalid command syntax: {exc}", False)

        if not argv:
            return CommandCheck(False, [], "low", "Empty command.", False)

        base = Path(argv[0]).name.lower()
        if base in FORBIDDEN_COMMANDS:
            return CommandCheck(
                False,
                argv,
                "high",
                f"Command '{base}' is blocked by security policy (destructive or unrestricted).",
                False,
            )

        if base not in ALLOWED_COMMANDS:
            return CommandCheck(
                False,
                argv,
                "high",
                f"Command '{base}' is not on the JARVIS allowlist.",
                False,
            )

        args = argv[1:]
        risk = "low"

        # Per-command safety rules
        if base == "git":
            if not args:
                return CommandCheck(False, argv, "low", "Specify a git subcommand.", False)
            sub = args[0].lower()
            if sub in FORBIDDEN_GIT_SUBCOMMANDS:
                return CommandCheck(
                    False,
                    argv,
                    "high",
                    f"Git subcommand '{sub}' is restricted for safety.",
                    False,
                )
            if any(flag in FORBIDDEN_GIT_FLAGS for flag in args[1:]):
                return CommandCheck(
                    False,
                    argv,
                    "high",
                    "Force/destructive git flags are blocked.",
                    False,
                )
            if sub in {"add", "commit", "checkout", "branch", "init", "stash", "tag"}:
                risk = "medium"

        elif base == "find":
            for a in args:
                if a in FORBIDDEN_FIND_FLAGS:
                    return CommandCheck(
                        False,
                        argv,
                        "high",
                        f"Unsafe find flag '{a}' is blocked.",
                        False,
                    )

        elif base == "pip":
            if not args or args[0].lower() not in {"list", "show", "--version", "-V"}:
                return CommandCheck(
                    False,
                    argv,
                    "high",
                    "Only read-only pip subcommands (list, show, --version) are allowed via terminal.",
                    False,
                )

        elif base in {"python3", "python"}:
            if not args:
                return CommandCheck(
                    False,
                    argv,
                    "medium",
                    "Interactive python REPL is not supported; pass --version, -m pytest/unittest/py_compile, or a workspace script.",
                    False,
                )
            first = args[0]
            if first in {"-c", "-"}:
                return CommandCheck(
                    False,
                    argv,
                    "high",
                    "Inline arbitrary code execution (python -c) is blocked. Save code to a workspace file first.",
                    False,
                )
            if first == "-m":
                if len(args) < 2 or args[1] not in {"pytest", "unittest", "py_compile", "json.tool", "pip"}:
                    return CommandCheck(
                        False,
                        argv,
                        "high",
                        "Only safe python -m modules (pytest, unittest, py_compile, json.tool) are allowed.",
                        False,
                    )
                risk = "medium"
            elif first not in {"--version", "-V"}:
                # Script path must stay inside allowed roots
                try:
                    self.resolve_safe_path(first)
                except (PermissionError, ValueError) as exc:
                    return CommandCheck(False, argv, "high", str(exc), False)
                risk = "medium"

        elif base == "mkdir":
            risk = "medium"

        elif base in {"cat", "head", "tail"}:
            for a in args:
                if not a.startswith("-"):
                    if Path(a).name.lower() in PROTECTED_FILENAMES:
                        return CommandCheck(False, argv, "high", "Reading protected secret files is blocked.", False)

        elif base == "getprop":
            risk = "low"

        needs_approval = bool(self.settings.get("permissions", "require_approval_commands", True))
        return CommandCheck(True, argv, risk, ALLOWED_COMMANDS[base], needs_approval)

    # --- Approval Queue ---

    def register_handler(self, action_type: str, handler: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        self._approval_handlers[action_type] = handler

    def create_approval(
        self,
        category: str,
        action: str,
        description: str,
        payload: Dict[str, Any],
        risk: str = "medium",
    ) -> Dict[str, Any]:
        self.assert_not_stopped()
        approval_id = uuid.uuid4().hex[:10]
        now = utc_now_iso()
        self.db.execute(
            """
            INSERT INTO pending_approvals
            (id, category, action, description, risk, payload_json, status, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', '{}', ?)
            """,
            (
                approval_id,
                category,
                action,
                description,
                risk,
                json.dumps(payload, ensure_ascii=False),
                now,
            ),
        )
        self.audit.log(
            category="approval",
            action=action,
            status="pending",
            risk=risk,
            details={"approval_id": approval_id, "description": description, "payload": sanitize_data(payload)},
        )
        return self.get_approval(approval_id) or {}

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone("SELECT * FROM pending_approvals WHERE id = ?", (approval_id,))
        if not row:
            return None
        row["payload"] = safe_json_loads(row.pop("payload_json", "{}"), {})
        row["result"] = safe_json_loads(row.pop("result_json", "{}"), {})
        return row

    def list_approvals(self, status: Optional[str] = "pending", limit: int = 50) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM pending_approvals WHERE 1=1"
        params: List[Any] = []
        if status and status != "all":
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(200, limit)))
        rows = self.db.fetchall(sql, params)
        for row in rows:
            row["payload"] = safe_json_loads(row.pop("payload_json", "{}"), {})
            row["result"] = safe_json_loads(row.pop("result_json", "{}"), {})
        return rows

    def resolve_approval(self, approval_id: str, approved: bool) -> Dict[str, Any]:
        record = self.get_approval(approval_id)
        if not record:
            raise KeyError(f"Approval request '{approval_id}' not found.")
        if record["status"] != "pending":
            raise ValueError(f"Approval '{approval_id}' is already {record['status']}.")

        now = utc_now_iso()
        if not approved:
            self.db.execute(
                "UPDATE pending_approvals SET status = 'denied', resolved_at = ? WHERE id = ?",
                (now, approval_id),
            )
            self.audit.log(
                category="approval",
                action=record["action"],
                status="denied",
                actor="user",
                risk=record["risk"],
                details={"approval_id": approval_id, "description": record["description"]},
            )
            return self.get_approval(approval_id) or {}

        self.assert_not_stopped()
        handler = self._approval_handlers.get(record["action"])
        if not handler:
            self.db.execute(
                "UPDATE pending_approvals SET status = 'failed', result_json = ?, resolved_at = ? WHERE id = ?",
                (json.dumps({"error": f"No handler registered for '{record['action']}'."}), now, approval_id),
            )
            return self.get_approval(approval_id) or {}

        try:
            result = handler(record["payload"])
            status = "executed" if not result.get("error") else "failed"
        except Exception as exc:
            result = {"error": str(exc)}
            status = "failed"

        self.db.execute(
            "UPDATE pending_approvals SET status = ?, result_json = ?, resolved_at = ? WHERE id = ?",
            (status, json.dumps(result, ensure_ascii=False, default=str), now, approval_id),
        )
        self.audit.log(
            category="approval",
            action=record["action"],
            status=status,
            actor="user",
            risk=record["risk"],
            details={"approval_id": approval_id, "result": sanitize_data(result)},
        )
        return self.get_approval(approval_id) or {}


security_guard = SecurityGuard()
