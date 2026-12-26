"""Database & persistent user-approved memory tests."""

from pathlib import Path

from config.settings import SettingsManager
from database.db import Database
from memory.manager import MemoryManager


def test_memory_approval_and_context(tmp_path: Path):
    db = Database(tmp_path / "mem.db")
    cfg = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    cfg.update({"memory": {"enabled": True, "require_approval": True, "inject_in_prompt": True}})
    mem = MemoryManager(database=db, settings=cfg)

    # Assistant memory starts pending when require_approval is True
    m = mem.save_memory("favorite_color", "Cyan", category="preference", source="assistant")
    assert m["status"] == "pending"
    assert "Cyan" not in mem.get_prompt_memory_block()

    # After approval it is injected into prompt context
    mem.set_memory_status(m["id"], "approved")
    assert "Cyan" in mem.get_prompt_memory_block()

    # Search and delete
    hits = mem.search_memories("Cyan")
    assert len(hits) == 1
    assert mem.delete_memory(m["id"]) is True
    assert mem.list_memories() == []


def test_conversations_and_history(tmp_path: Path):
    db = Database(tmp_path / "conv.db")
    cfg = SettingsManager(settings_path=tmp_path / "cfg.json", env_path=tmp_path / ".env")
    mem = MemoryManager(database=db, settings=cfg)

    c = mem.create_conversation("Debug Session")
    mem.add_message(c["id"], "user", "Hello", provider="text", language="en")
    mem.add_message(c["id"], "assistant", "At your service.", provider="offline", language="en")

    msgs = mem.get_context_messages(c["id"])
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["content"] == "At your service."

    assert mem.clear_conversation(c["id"]) == 2
    assert mem.get_messages(c["id"]) == []
