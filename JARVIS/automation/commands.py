"""Safe allowlisted command runner using shell=False and emergency-stop tracking."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from config.settings import DEFAULT_WORKSPACE
from security.audit import AuditLogger, audit_logger
from security.guard import ALLOWED_COMMANDS, SecurityGuard, security_guard


class CommandRunner:
    """Executes strictly validated, allowlisted commands inside allowed roots."""

    def __init__(
        self,
        guard: SecurityGuard = security_guard,
        audit: AuditLogger = audit_logger,
    ):
        self.guard = guard
        self.audit = audit
        self.guard.register_handler("run_command", self._exec_payload)

    def list_allowlist(self) -> Dict[str, str]:
        return dict(sorted(ALLOWED_COMMANDS.items()))

    def request_command(
        self,
        command: str,
        cwd: str = "",
        force_no_approval: bool = False,
        timeout: float = 20.0,
    ) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        check = self.guard.validate_command(command)
        if not check.allowed:
            self.audit.log(
                category="command",
                action="blocked",
                status="blocked",
                risk=check.risk,
                details={"command": command, "reason": check.reason},
            )
            return {"ok": False, "blocked": True, "error": check.reason, "risk": check.risk}

        work_dir = self.guard.resolve_safe_path(cwd) if cwd else DEFAULT_WORKSPACE
        if check.needs_approval and not force_no_approval:
            appr = self.guard.create_approval(
                category="command",
                action="run_command",
                description=f"Run allowlisted command: `{command}` in `{work_dir.name}`",
                payload={"command": command, "argv": check.argv, "cwd": str(work_dir), "timeout": timeout},
                risk=check.risk,
            )
            return {
                "approval_required": True,
                "approval_id": appr["id"],
                "risk": check.risk,
                "approval": appr,
            }
        return self._exec_payload({"command": command, "argv": check.argv, "cwd": str(work_dir), "timeout": timeout})

    def _exec_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        command = str(payload.get("command", ""))
        check = self.guard.validate_command(command)
        if not check.allowed:
            return {"ok": False, "blocked": True, "error": check.reason}

        cwd = Path(payload.get("cwd") or DEFAULT_WORKSPACE)
        work_dir = self.guard.resolve_safe_path(str(cwd))
        timeout = min(60.0, max(2.0, float(payload.get("timeout", 20.0))))

        try:
            proc = subprocess.Popen(
                check.argv,
                cwd=str(work_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
            )
            self.guard.register_process(proc)
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = proc.communicate()
                self.audit.log("command", "timeout", "failed", risk=check.risk, details={"command": command})
                return {"ok": False, "error": f"Command timed out after {timeout:.0f}s.", "output": stdout[:4000]}
            finally:
                self.guard.unregister_process(proc)

            output = (stdout or "") + (("\n" + stderr) if stderr else "")
            output = output.strip()[:12000]
            self.audit.log(
                category="command",
                action="execute",
                status="ok" if proc.returncode == 0 else "failed",
                risk=check.risk,
                details={"command": command, "returncode": proc.returncode},
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "output": output or "(no output)",
                "command": command,
                "cwd": str(work_dir),
            }
        except FileNotFoundError:
            return {"ok": False, "error": f"Executable '{check.argv[0]}' not found on this device."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


command_runner = CommandRunner()
