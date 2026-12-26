"""Personal assistant suite: reminders, to-dos, notes, calendar (+ ICS), and daily briefing."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from config.settings import SettingsManager, settings_manager
from database.db import Database, db as default_db, utc_now_iso
from tools.sysinfo import get_system_info
from tools.web import get_weather


class PersonalTools:
    """SQLite-backed personal productivity suite."""

    def __init__(self, database: Database = default_db, settings: SettingsManager = settings_manager):
        self.db = database
        self.settings = settings

    # --- Reminders ---

    def create_reminder(
        self, title: str, due_at: str, notes: str = "", recurrence: str = "none"
    ) -> Dict[str, Any]:
        cleaned_title = (title or "").strip()[:200]
        if not cleaned_title:
            raise ValueError("Reminder title is required.")
        if recurrence not in ("none", "daily", "weekly"):
            recurrence = "none"
        due = (due_at or "").strip()
        if not due:
            due = (datetime.now().astimezone() + timedelta(hours=1)).isoformat(timespec="seconds")
        cur = self.db.execute(
            """
            INSERT INTO reminders (title, notes, due_at, recurrence, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (cleaned_title, (notes or "")[:500], due, recurrence, utc_now_iso()),
        )
        return self.db.fetchone("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)) or {}

    def list_reminders(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if status and status != "all":
            return self.db.fetchall("SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC", (status,))
        return self.db.fetchall("SELECT * FROM reminders ORDER BY status ASC, due_at ASC")

    def mark_reminder(self, reminder_id: int, status: str = "done") -> Optional[Dict[str, Any]]:
        if status not in ("pending", "triggered", "done"):
            raise ValueError("Invalid reminder status.")
        self.db.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id))
        return self.db.fetchone("SELECT * FROM reminders WHERE id = ?", (reminder_id,))

    def delete_reminder(self, reminder_id: int) -> bool:
        return self.db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,)).rowcount > 0

    def pop_due_reminders(self) -> List[Dict[str, Any]]:
        """Find pending reminders whose due_at <= now and mark triggered (or reschedule recurring)."""
        now = datetime.now().astimezone()
        due_items: List[Dict[str, Any]] = []
        pending = self.list_reminders(status="pending")
        for r in pending:
            try:
                due_dt = datetime.fromisoformat(r["due_at"].replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.astimezone()
            except ValueError:
                continue
            if due_dt <= now:
                due_items.append(r)
                rec = r.get("recurrence", "none")
                if rec == "daily":
                    next_due = (due_dt + timedelta(days=1)).isoformat(timespec="seconds")
                    self.db.execute("UPDATE reminders SET due_at = ? WHERE id = ?", (next_due, r["id"]))
                elif rec == "weekly":
                    next_due = (due_dt + timedelta(weeks=1)).isoformat(timespec="seconds")
                    self.db.execute("UPDATE reminders SET due_at = ? WHERE id = ?", (next_due, r["id"]))
                else:
                    self.db.execute("UPDATE reminders SET status = 'triggered' WHERE id = ?", (r["id"],))
        return due_items

    # --- To-Dos ---

    def create_todo(self, title: str, priority: str = "normal", tags: str = "", due_date: str = "") -> Dict[str, Any]:
        cleaned = (title or "").strip()[:240]
        if not cleaned:
            raise ValueError("To-do title is required.")
        if priority not in ("low", "normal", "high", "urgent"):
            priority = "normal"
        cur = self.db.execute(
            """
            INSERT INTO todos (title, priority, tags, due_date, completed, created_at)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            (cleaned, priority, tags[:120], due_date[:40], utc_now_iso()),
        )
        return self.db.fetchone("SELECT * FROM todos WHERE id = ?", (cur.lastrowid,)) or {}

    def list_todos(self, include_completed: bool = True) -> List[Dict[str, Any]]:
        if include_completed:
            return self.db.fetchall("SELECT * FROM todos ORDER BY completed ASC, id DESC")
        return self.db.fetchall("SELECT * FROM todos WHERE completed = 0 ORDER BY id DESC")

    def toggle_todo(self, todo_id: int, completed: bool) -> Optional[Dict[str, Any]]:
        done_at = utc_now_iso() if completed else ""
        self.db.execute(
            "UPDATE todos SET completed = ?, completed_at = ? WHERE id = ?",
            (1 if completed else 0, done_at, todo_id),
        )
        return self.db.fetchone("SELECT * FROM todos WHERE id = ?", (todo_id,))

    def delete_todo(self, todo_id: int) -> bool:
        return self.db.execute("DELETE FROM todos WHERE id = ?", (todo_id,)).rowcount > 0

    # --- Notes ---

    def create_note(self, title: str, content: str, tags: str = "", pinned: bool = False) -> Dict[str, Any]:
        ct = (title or "Untitled Note").strip()[:160]
        cc = (content or "").strip()
        if not cc:
            raise ValueError("Note content is required.")
        now = utc_now_iso()
        cur = self.db.execute(
            """
            INSERT INTO notes (title, content, tags, pinned, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ct, cc, tags[:120], 1 if pinned else 0, now, now),
        )
        return self.db.fetchone("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)) or {}

    def list_notes(self, query: str = "") -> List[Dict[str, Any]]:
        if query.strip():
            q = f"%{query.strip()}%"
            return self.db.fetchall(
                "SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? ORDER BY pinned DESC, updated_at DESC",
                (q, q, q),
            )
        return self.db.fetchall("SELECT * FROM notes ORDER BY pinned DESC, updated_at DESC")

    def update_note(self, note_id: int, title: str, content: str, pinned: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone("SELECT * FROM notes WHERE id = ?", (note_id,))
        if not row:
            return None
        pin_val = row["pinned"] if pinned is None else (1 if pinned else 0)
        self.db.execute(
            "UPDATE notes SET title = ?, content = ?, pinned = ?, updated_at = ? WHERE id = ?",
            (title.strip()[:160] or row["title"], content.strip() or row["content"], pin_val, utc_now_iso(), note_id),
        )
        return self.db.fetchone("SELECT * FROM notes WHERE id = ?", (note_id,))

    def delete_note(self, note_id: int) -> bool:
        return self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount > 0

    # --- Calendar (+ ICS export/import) ---

    def create_event(self, title: str, start_at: str, end_at: str = "", location: str = "", description: str = "") -> Dict[str, Any]:
        ct = (title or "").strip()[:180]
        if not ct or not (start_at or "").strip():
            raise ValueError("Event title and start_at are required.")
        cur = self.db.execute(
            """
            INSERT INTO calendar_events (title, description, location, start_at, end_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ct, description[:600], location[:200], start_at.strip(), end_at.strip(), utc_now_iso()),
        )
        ev = self.db.fetchone("SELECT * FROM calendar_events WHERE id = ?", (cur.lastrowid,)) or {}
        ev["google_calendar_url"] = self._gcal_link(ev)
        return ev

    def _gcal_link(self, ev: Dict[str, Any]) -> str:
        return (
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote_plus(ev.get('title', ''))}"
            f"&details={quote_plus(ev.get('description', ''))}"
            f"&location={quote_plus(ev.get('location', ''))}"
        )

    def list_events(self) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM calendar_events ORDER BY start_at ASC")
        for r in rows:
            r["google_calendar_url"] = self._gcal_link(r)
        return rows

    def delete_event(self, event_id: int) -> bool:
        return self.db.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,)).rowcount > 0

    def export_ics(self) -> str:
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//JARVIS Personal Assistant//EN",
        ]
        for ev in self.list_events():
            start_clean = re.sub(r"[^0-9T]", "", ev.get("start_at", ""))[:15]
            if not start_clean:
                continue
            lines.extend([
                "BEGIN:VEVENT",
                f"UID:jarvis-{ev['id']}@local",
                f"SUMMARY:{ev['title']}",
                f"DTSTART:{start_clean}",
                f"DESCRIPTION:{ev.get('description', '')}",
                f"LOCATION:{ev.get('location', '')}",
                "END:VEVENT",
            ])
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    def import_ics(self, ics_text: str) -> Dict[str, Any]:
        blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", ics_text or "", re.S)
        imported = 0
        for blk in blocks[:100]:
            summary_m = re.search(r"SUMMARY[^:]*:(.+)", blk)
            start_m = re.search(r"DTSTART[^:]*:([0-9T]+)", blk)
            desc_m = re.search(r"DESCRIPTION[^:]*:(.+)", blk)
            loc_m = re.search(r"LOCATION[^:]*:(.+)", blk)
            if summary_m and start_m:
                raw_dt = start_m.group(1).strip()
                iso_dt = raw_dt
                if len(raw_dt) >= 8:
                    iso_dt = f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                    if len(raw_dt) >= 13 and "T" in raw_dt:
                        iso_dt += f"T{raw_dt[9:11]}:{raw_dt[11:13]}:00"
                self.create_event(
                    title=summary_m.group(1).strip(),
                    start_at=iso_dt,
                    description=desc_m.group(1).strip() if desc_m else "",
                    location=loc_m.group(1).strip() if loc_m else "",
                )
                imported += 1
        return {"ok": True, "imported": imported}

    # --- Daily Briefing ---

    async def build_daily_briefing(self) -> Dict[str, Any]:
        now = datetime.now().astimezone()
        hour = now.hour
        greeting = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
        user_title = self.settings.get_all().get("user_title", "Sir")
        sys_info = get_system_info()
        weather = await get_weather(settings=self.settings)
        reminders = self.list_reminders(status="pending")[:5]
        todos = self.list_todos(include_completed=False)[:6]
        today_str = now.strftime("%Y-%m-%d")
        events = [e for e in self.list_events() if e.get("start_at", "").startswith(today_str)]
        notes = self.list_notes()[:3]

        w_line = (
            f"{weather['location']}: **{weather['temperature_c']}°C**, {weather['condition']}"
            if not weather.get("error")
            else f"Unavailable ({weather['error']})"
        )
        summary_lines = [
            f"**{greeting}, {user_title}.** Here is your briefing for **{now.strftime('%A, %d %B %Y')}**.",
            f"- **Weather:** {w_line}",
            f"- **Device:** {sys_info['device_label']} · RAM {sys_info['memory'].get('percent', '?')}% · Storage {sys_info['disk']['free_gb']} GB free",
            f"- **Pending Reminders:** {len(reminders)}",
            f"- **Open To-Dos:** {len(todos)}",
            f"- **Calendar Events Today:** {len(events)}",
        ]
        if reminders:
            summary_lines.append("\n**Upcoming Reminders:**")
            for r in reminders[:3]:
                summary_lines.append(f"  - {r['title']} (`{r['due_at']}`)")
        if todos:
            summary_lines.append("\n**Top Tasks:**")
            for t in todos[:3]:
                summary_lines.append(f"  - [{t['priority']}] {t['title']}")

        return {
            "greeting": f"{greeting}, {user_title}",
            "date": now.strftime("%Y-%m-%d"),
            "weather": weather,
            "system": sys_info,
            "reminders": reminders,
            "todos": todos,
            "events_today": events,
            "recent_notes": notes,
            "summary_text": "\n".join(summary_lines),
        }


personal_tools = PersonalTools()
