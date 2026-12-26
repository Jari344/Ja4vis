"""Memory & conversation manager with explicit user approval support."""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from config.settings import SettingsManager, settings_manager
from database.db import Database, db as default_db, safe_json_loads, utc_now_iso


class MemoryManager:
    """Stores approved user facts/preferences and conversation history."""

    def __init__(
        self,
        database: Database = default_db,
        settings: SettingsManager = settings_manager,
    ):
        self.db = database
        self.settings = settings

    # --- Conversations ---

    def ensure_conversation(self, conversation_id: str, title: str = "New Channel") -> Dict[str, Any]:
        cid = (conversation_id or "default").strip()
        row = self.db.fetchone("SELECT * FROM conversations WHERE id = ?", (cid,))
        if row:
            return row
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (cid, title[:80], now, now),
        )
        return self.db.fetchone("SELECT * FROM conversations WHERE id = ?", (cid,)) or {
            "id": cid,
            "title": title,
            "created_at": now,
            "updated_at": now,
        }

    def create_conversation(self, title: str = "New Session") -> Dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        return self.ensure_conversation(cid, title=title or "New Session")

    def list_conversations(self) -> List[Dict[str, Any]]:
        return self.db.fetchall(
            """
            SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
            FROM conversations c
            ORDER BY c.updated_at DESC
            """
        )

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        provider: str = "",
        language: str = "en",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.ensure_conversation(conversation_id)
        now = utc_now_iso()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        cur = self.db.execute(
            """
            INSERT INTO messages (conversation_id, role, content, provider, language, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (conversation_id, role, content, provider, language, meta_json, now),
        )
        self.db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
        return {
            "id": cur.lastrowid,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "provider": provider,
            "language": language,
            "metadata": metadata or {},
            "created_at": now,
        }

    def get_messages(self, conversation_id: str = "default", limit: int = 100) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            """
            SELECT * FROM (
                SELECT * FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?
            ) sub ORDER BY id ASC
            """,
            (conversation_id, max(1, min(500, limit))),
        )
        for row in rows:
            row["metadata"] = safe_json_loads(row.pop("metadata_json", "{}"), {})
        return rows

    def get_context_messages(self, conversation_id: str = "default") -> List[Dict[str, str]]:
        limit = int(self.settings.get("ai", "max_context_messages", 14))
        rows = self.get_messages(conversation_id, limit=limit)
        return [
            {"role": r["role"], "content": r["content"]}
            for r in rows
            if r["role"] in ("user", "assistant")
        ]

    def clear_conversation(self, conversation_id: str = "default") -> int:
        cur = self.db.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        return cur.rowcount

    # --- Long-term Approved Memories ---

    def save_memory(
        self,
        key: str,
        content: str,
        category: str = "preference",
        source: str = "user",
        force_approve: bool = False,
    ) -> Dict[str, Any]:
        if not self.settings.get("memory", "enabled", True):
            return {"error": "Memory system is disabled in Settings."}
        cleaned_key = key.strip()[:100]
        cleaned_content = content.strip()[:1000]
        if not cleaned_key or not cleaned_content:
            raise ValueError("Memory key and content are required.")

        require_approval = bool(self.settings.get("memory", "require_approval", True))
        status = "approved" if (force_approve or (source == "user" and not require_approval)) else "pending"
        # Direct user save in Memory panel passes force_approve=True
        now = utc_now_iso()

        existing = self.db.fetchone(
            "SELECT * FROM memories WHERE lower(key) = lower(?) AND status != 'rejected'",
            (cleaned_key,),
        )
        if existing and status == "approved":
            self.db.execute(
                "UPDATE memories SET content = ?, category = ?, status = 'approved', source = ?, updated_at = ? WHERE id = ?",
                (cleaned_content, category, source, now, existing["id"]),
            )
            return self.db.fetchone("SELECT * FROM memories WHERE id = ?", (existing["id"],)) or {}

        cur = self.db.execute(
            """
            INSERT INTO memories (key, content, category, status, source, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (cleaned_key, cleaned_content, category, status, source, now, now),
        )
        return self.db.fetchone("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)) or {}

    def set_memory_status(self, memory_id: int, status: str) -> Optional[Dict[str, Any]]:
        if status not in ("approved", "pending", "rejected"):
            raise ValueError("Invalid memory status.")
        now = utc_now_iso()
        self.db.execute(
            "UPDATE memories SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, memory_id),
        )
        return self.db.fetchone("SELECT * FROM memories WHERE id = ?", (memory_id,))

    def list_memories(self, status: Optional[str] = None, category: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM memories WHERE 1=1"
        params: List[Any] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if category:
            sql += " AND category = ?"
            params.append(category)
        sql += " ORDER BY updated_at DESC, id DESC"
        return self.db.fetchall(sql, params)

    def search_memories(self, query: str) -> List[Dict[str, Any]]:
        q = f"%{query.strip()}%"
        return self.db.fetchall(
            """
            SELECT * FROM memories
            WHERE status = 'approved' AND (key LIKE ? OR content LIKE ? OR category LIKE ?)
            ORDER BY updated_at DESC LIMIT 25
            """,
            (q, q, q),
        )

    def delete_memory(self, memory_id: int) -> bool:
        cur = self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cur.rowcount > 0

    def get_prompt_memory_block(self) -> str:
        if not self.settings.get("memory", "enabled", True):
            return ""
        if not self.settings.get("memory", "inject_in_prompt", True):
            return ""
        limit = int(self.settings.get("memory", "max_injected_items", 15))
        rows = self.db.fetchall(
            "SELECT key, content, category FROM memories WHERE status = 'approved' ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(50, limit)),),
        )
        if not rows:
            return ""
        lines = [f"- [{r['category']}] {r['key']}: {r['content']}" for r in rows]
        return "User-approved memories & preferences:\n" + "\n".join(lines)


memory_manager = MemoryManager()
