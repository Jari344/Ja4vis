"""Tests for files, personal assistant, developer tools, and sysinfo."""

from datetime import datetime, timedelta
from pathlib import Path

from config.settings import SettingsManager
from database.db import Database
from security.audit import AuditLogger
from security.guard import SecurityGuard
from tools.developer import DeveloperTools
from tools.files import FileTools
from tools.personal import PersonalTools
from tools.sysinfo import get_system_info


def test_file_tools_sandbox_summarize_delete_approval(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOWED_ROOTS", str(tmp_path))
    db = Database(tmp_path / "files.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    audit = AuditLogger(db)
    guard = SecurityGuard(db, settings, audit)
    ft = FileTools(guard=guard, settings=settings, audit=audit)

    sample = tmp_path / "report.txt"
    res = ft.create_or_write_file(str(sample), "JARVIS architecture uses Python and FastAPI for modular automation.")
    assert res["ok"] is True
    assert sample.exists()

    # Overwrite asks approval
    ov = ft.create_or_write_file(str(sample), "Replaced content.")
    assert ov["approval_required"] is True
    assert "JARVIS" in sample.read_text(encoding="utf-8")

    # Summarize works
    s = ft.summarize_file(str(sample))
    assert s["word_count"] >= 8
    assert "jarvis" in s["top_terms"]

    # Delete asks approval and executes only once approved
    dl = ft.request_delete(str(sample))
    assert dl["approval_required"] is True
    assert sample.exists()
    guard.resolve_approval(dl["approval_id"], approved=True)
    assert not sample.exists()


def test_personal_tools_crud_and_ics(tmp_path: Path):
    db = Database(tmp_path / "pers.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    pt = PersonalTools(database=db, settings=settings)

    past_due = (datetime.now().astimezone() - timedelta(minutes=2)).isoformat(timespec="seconds")
    rem = pt.create_reminder("Drink water", past_due)
    due = pt.pop_due_reminders()
    assert any(r["id"] == rem["id"] for r in due)

    todo = pt.create_todo("Ship JARVIS", priority="high")
    toggled = pt.toggle_todo(todo["id"], True)
    assert toggled["completed"] == 1

    note = pt.create_note("Specs", "Modular FastAPI + HUD")
    assert len(pt.list_notes(query="FastAPI")) == 1
    assert pt.delete_note(note["id"]) is True

    ev = pt.create_event("Design Review", "2026-12-27T10:00:00", location="Lab")
    ics = pt.export_ics()
    assert "BEGIN:VCALENDAR" in ics and "Design Review" in ics
    pt.delete_event(ev["id"])
    imp = pt.import_ics(ics)
    assert imp["imported"] == 1


def test_developer_syntax_and_edit_approval(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOWED_ROOTS", str(tmp_path))
    db = Database(tmp_path / "dev.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    audit = AuditLogger(db)
    guard = SecurityGuard(db, settings, audit)
    dev = DeveloperTools(guard=guard, settings=settings, audit=audit)

    good = dev.check_python_syntax("def greet(name):\n    return f'Hi {name}'\n")
    assert good["valid"] is True and "greet" in good["functions"]

    bad = dev.check_python_syntax("def broken(:\n    pass\n")
    assert bad["valid"] is False and bad["line"] == 1

    target = tmp_path / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    edit = dev.propose_code_edit(str(target), "x = 2\n")
    assert edit["approval_required"] is True
    assert "-x = 1" in edit["diff"] and "+x = 2" in edit["diff"]
    guard.resolve_approval(edit["approval_id"], approved=True)
    assert target.read_text(encoding="utf-8") == "x = 2\n"


def test_sysinfo_returns_real_metrics():
    info = get_system_info()
    assert info["python_version"]
    assert info["disk"]["total_gb"] > 0
    assert "battery" in info and "network" in info and "capabilities" in info
