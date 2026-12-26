"""Tests for voice wake-word, TTS text cleanup, and workflow engine."""

from pathlib import Path

from automation.workflows import WorkflowEngine
from config.settings import SettingsManager
from database.db import Database
from security.audit import AuditLogger
from security.guard import SecurityGuard
from voice.stt import detect_wake_word
from voice.tts import clean_text_for_speech, rate_to_edge_str


def test_wake_word_english_and_hindi():
    ok, cmd = detect_wake_word("Hey Jarvis, what time is it?", "hey jarvis")
    assert ok is True and cmd == "what time is it?"

    ok_hi, cmd_hi = detect_wake_word("हे जार्विस आज का मौसम बताओ", "hey jarvis")
    assert ok_hi is True and "मौसम" in cmd_hi

    ok_no, _ = detect_wake_word("hello world", "hey jarvis")
    assert ok_no is False


def test_tts_helpers():
    cleaned = clean_text_for_speech("**Hello** `Sir` ```python\nprint(1)\n```")
    assert "*" not in cleaned
    assert "Code snippet displayed on screen" in cleaned
    assert rate_to_edge_str(1.2) == "+20%"
    assert rate_to_edge_str(0.8) == "-20%"


def test_workflow_approval_and_execution(tmp_path: Path):
    db = Database(tmp_path / "wf.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    audit = AuditLogger(db)
    guard = SecurityGuard(db, settings, audit)
    engine = WorkflowEngine(database=db, guard=guard, settings=settings, audit=audit)
    seen = []
    engine.register_step_handler("notify", lambda p: (seen.append(p["content"]), {"ok": True})[1])

    wf = engine.create_workflow("Morning Ping", [{"type": "notify", "params": {"content": "Rise and shine"}}])
    req = engine.run_workflow(wf["id"])
    assert req["approval_required"] is True
    assert not seen

    res = guard.resolve_approval(req["approval_id"], approved=True)
    assert res["status"] == "executed"
    assert seen == ["Rise and shine"]
