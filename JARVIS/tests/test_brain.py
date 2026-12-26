"""Brain tests: offline EN/HI intents, safe calculator, tool-call parsing, and fallback."""

import asyncio
from pathlib import Path

from brain.assistant import JarvisAssistant
from brain.offline_engine import detect_language, safe_calculate
from brain.tool_protocol import ToolRegistry, extract_tool_calls
from config.settings import SettingsManager
from database.db import Database
from memory.manager import MemoryManager
from security.audit import AuditLogger
from security.guard import SecurityGuard


def test_safe_calculate_and_language_detection():
    assert safe_calculate("(40 + 2) * 3") == "126"
    assert safe_calculate("2^10") == "1024"
    assert safe_calculate("__import__('os').system('id')") is None

    assert detect_language("नमस्ते जार्विस, मौसम कैसा है?") == "hi"
    assert detect_language("mujhe aaj ka mausam batao") == "hi"
    assert detect_language("Show my reminders") == "en"


def test_extract_tool_calls():
    sample = (
        'Let me check that.\n'
        '```jarvis_tool\n{"tool": "get_weather", "args": {"city": "Delhi"}}\n```\n'
        'One moment.'
    )
    calls, cleaned = extract_tool_calls(sample)
    assert len(calls) == 1
    assert calls[0]["tool"] == "get_weather"
    assert calls[0]["args"]["city"] == "Delhi"
    assert "jarvis_tool" not in cleaned


def test_assistant_offline_tools_and_llm_fallback(tmp_path: Path):
    db = Database(tmp_path / "brain.db")
    settings = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    audit = AuditLogger(db)
    guard = SecurityGuard(db, settings, audit)
    memory = MemoryManager(db, settings)
    tools = ToolRegistry()
    tools.register("create_todo", "add task", {"title": "str"}, lambda a: {"id": 1, "title": a["title"]})

    bot = JarvisAssistant(settings=settings, memory=memory, guard=guard, audit=audit, tools=tools)

    # Offline tool dispatch
    r1 = asyncio.run(bot.chat("add todo Build Arc Reactor"))
    assert r1["provider"] == "offline"
    assert "Build Arc Reactor" in r1["reply"]
    assert r1["actions"][0]["tool"] == "create_todo"

    # Hindi greeting
    r2 = asyncio.run(bot.chat("नमस्ते"))
    assert r2["language"] == "hi"
    assert "JARVIS" in r2["reply"]

    # Unconfigured Gemini gracefully falls back to offline
    settings.update({"ai": {"provider": "gemini", "auto_fallback_offline": True}})
    r3 = asyncio.run(bot.chat("calculate 12 * 12"))
    assert r3["used_fallback"] is True
    assert "144" in r3["reply"]
