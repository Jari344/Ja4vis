"""Security guardrails, allowlist, path sandbox, secret masking, and emergency stop tests."""

from pathlib import Path

import pytest

from config.settings import SettingsManager, mask_secret
from database.db import Database
from security.audit import AuditLogger, sanitize_data
from security.guard import SecurityGuard


def _make_guard(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    audit = AuditLogger(db)
    guard = SecurityGuard(database=db, settings=settings, audit=audit)
    return guard, audit, settings, db


def test_command_allowlist_and_blocking(tmp_path: Path):
    guard, *_ = _make_guard(tmp_path)

    ok = guard.validate_command("ls -la")
    assert ok.allowed is True
    assert ok.argv == ["ls", "-la"]

    git_ok = guard.validate_command("git status -sb")
    assert git_ok.allowed is True

    # Destructive & chaining attempts must be blocked
    for bad in [
        "rm -rf /",
        "ls; whoami",
        "echo hi && id",
        "cat file | grep x",
        "echo $(whoami)",
        "git push --force origin main",
        "git reset --hard HEAD~1",
        "python3 -c 'print(1)'",
        "find . -delete",
        "curl http://evil.example",
        "pip install malware",
    ]:
        chk = guard.validate_command(bad)
        assert chk.allowed is False, f"Should have blocked: {bad}"


def test_path_sandbox_and_secret_files(tmp_path: Path):
    guard, *_ = _make_guard(tmp_path)

    with pytest.raises(PermissionError):
        guard.resolve_safe_path("/etc/passwd")

    with pytest.raises(PermissionError):
        guard.resolve_safe_path("../../etc/shadow")

    with pytest.raises(PermissionError):
        guard.resolve_safe_path(".env")


def test_secret_masking_and_audit_redaction(tmp_path: Path):
    assert mask_secret("sk-1234567890abcdef") != "sk-1234567890abcdef"
    assert mask_secret("sk-1234567890abcdef").endswith("cdef")

    cleaned = sanitize_data({
        "api_key": "super-secret-value",
        "msg": "Used Bearer abcdef1234567890xyz and AIzaSyDummyKey123456789012345",
    })
    assert cleaned["api_key"] == "[REDACTED]"
    assert "abcdef1234567890xyz" not in cleaned["msg"]
    assert "AIzaSyDummyKey" not in cleaned["msg"]


def test_approval_lifecycle_and_emergency_stop(tmp_path: Path):
    guard, audit, *_ = _make_guard(tmp_path)
    executed = []
    guard.register_handler("demo_action", lambda p: (executed.append(p["val"]), {"ok": True, "val": p["val"]})[1])

    appr = guard.create_approval("test", "demo_action", "Run demo", {"val": 42}, risk="medium")
    assert appr["status"] == "pending"
    assert not executed

    res = guard.resolve_approval(appr["id"], approved=True)
    assert res["status"] == "executed"
    assert executed == [42]

    # Denial flow
    appr2 = guard.create_approval("test", "demo_action", "Denied demo", {"val": 99}, risk="high")
    res2 = guard.resolve_approval(appr2["id"], approved=False)
    assert res2["status"] == "denied"
    assert executed == [42]

    # Emergency stop cancels pending approvals & blocks actions
    appr3 = guard.create_approval("test", "demo_action", "Pending stop test", {"val": 7}, risk="medium")
    stop_res = guard.trigger_emergency_stop("Unit test stop")
    assert stop_res["stopped"] is True
    assert stop_res["cancelled_approvals"] == 1
    assert guard.get_approval(appr3["id"])["status"] == "cancelled"

    with pytest.raises(PermissionError):
        guard.assert_not_stopped()

    guard.resume_from_stop()
    guard.assert_not_stopped()
    assert len(audit.list_logs(limit=10)) >= 3
