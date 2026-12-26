"""Sanitized audit logging stored in SQLite."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from database.db import Database, db as default_db, safe_json_loads, utc_now_iso

_SENSITIVE_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|authorization|credential)", re.I)
_SECRET_VALUE_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"xox[baprs]-[0-9A-Za-z\-]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{12,}", re.I),
]


def redact_text(text: str) -> str:
    cleaned = str(text)
    for pat in _SECRET_VALUE_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def sanitize_data(data: Any) -> Any:
    if isinstance(data, dict):
        out: Dict[str, Any] = {}
        for k, v in data.items():
            if _SENSITIVE_KEY_RE.search(str(k)):
                out[k] = "[REDACTED]" if v else ""
            else:
                out[k] = sanitize_data(v)
        return out
    if isinstance(data, list):
        return [sanitize_data(item) for item in data[:50]]
    if isinstance(data, str):
        return redact_text(data)[:2000]
    return data


class AuditLogger:
    """Records all security-relevant actions in SQLite without leaking secrets."""

    def __init__(self, database: Database = default_db):
        self.db = database

    def log(
        self,
        category: str,
        action: str,
        status: str,
        actor: str = "jarvis",
        risk: str = "low",
        details: Optional[Dict[str, Any]] = None,
    ) -> int:
        safe_details = sanitize_data(details or {})
        cur = self.db.execute(
            """
            INSERT INTO audit_logs (timestamp, actor, category, action, status, risk, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now_iso(),
                actor,
                category,
                action,
                status,
                risk,
                json.dumps(safe_details, ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid or 0)

    def list_logs(
        self,
        limit: int = 100,
        category: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM audit_logs WHERE 1=1"
        params: List[Any] = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(500, limit)))
        rows = self.db.fetchall(sql, params)
        for row in rows:
            row["details"] = safe_json_loads(row.pop("details_json", "{}"), {})
        return rows


audit_logger = AuditLogger()
