"""JARVIS AI — Main application entry point (FastAPI backend, WebSocket hub, CLI mode)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

# Ensure JARVIS root is importable regardless of cwd
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from automation.commands import command_runner
from automation.controller import device_controller
from automation.scheduler import JarvisScheduler
from automation.workflows import SUPPORTED_STEP_TYPES, workflow_engine
from brain.assistant import JarvisAssistant
from brain.providers import test_provider_connection
from brain.tool_protocol import tool_registry
from config.platform_info import detect_platform
from config.settings import SECRET_ENV_KEYS, TTS_CACHE_DIR, settings_manager
from memory.manager import memory_manager
from security.audit import audit_logger
from security.guard import security_guard
from tools.developer import developer_tools
from tools.files import file_tools
from tools.personal import personal_tools
from tools.sysinfo import get_system_info
from tools.web import get_weather, web_search
from voice.stt import detect_wake_word, stt_manager
from voice.tts import tts_manager

INTERFACE_DIR = ROOT_DIR / "interface"


# --- Pydantic v1 & v2 compatible request models ---

class ChatRequest(BaseModel):
    message: str
    conversation_id: str = "default"
    source: str = "text"
    provider: Optional[str] = None
    speak: bool = False


class SpeakRequest(BaseModel):
    text: str
    lang: str = ""
    voice: str = ""
    speed: Optional[float] = None


class ApprovalDecision(BaseModel):
    approved: bool


class EmergencyStopRequest(BaseModel):
    reason: str = "User triggered emergency stop"


class MemoryCreate(BaseModel):
    key: str
    content: str
    category: str = "preference"


class ReminderCreate(BaseModel):
    title: str
    due_at: str = ""
    notes: str = ""
    recurrence: str = "none"


class StatusUpdate(BaseModel):
    status: str


class TodoCreate(BaseModel):
    title: str
    priority: str = "normal"
    tags: str = ""
    due_date: str = ""


class TodoToggle(BaseModel):
    completed: bool


class NoteCreate(BaseModel):
    title: str
    content: str
    tags: str = ""
    pinned: bool = False


class NoteUpdate(BaseModel):
    title: str
    content: str
    pinned: Optional[bool] = None


class EventCreate(BaseModel):
    title: str
    start_at: str
    end_at: str = ""
    location: str = ""
    description: str = ""


class IcsImport(BaseModel):
    ics_text: str


class FileWriteRequest(BaseModel):
    path: str
    content: str
    confirm_overwrite: bool = False


class FilePathRequest(BaseModel):
    path: str = ""


class FileMoveRequest(BaseModel):
    src: str
    dst: str


class CommandRequest(BaseModel):
    command: str
    cwd: str = ""


class UrlRequest(BaseModel):
    url: str


class AppLaunchRequest(BaseModel):
    app_id: str


class NotificationRequest(BaseModel):
    title: str = "JARVIS"
    content: str


class VolumeRequest(BaseModel):
    stream: str = "music"
    level: int = 8


class ClipboardWriteRequest(BaseModel):
    text: str


class WorkflowCreate(BaseModel):
    name: str
    description: str = ""
    steps: List[Dict[str, Any]]
    schedule_type: str = "manual"
    schedule_value: str = ""


class ScaffoldRequest(BaseModel):
    name: str
    template: str = "python-cli"


class SyntaxCheckRequest(BaseModel):
    code: str
    filename: str = "snippet.py"


class CodeEditRequest(BaseModel):
    path: str
    content: str


class GitCommitRequest(BaseModel):
    message: str
    cwd: str = ""


class SecretUpdateRequest(BaseModel):
    env_key: str
    value: Optional[str] = ""


class TestProviderRequest(BaseModel):
    provider: Optional[str] = None


class WakeCheckRequest(BaseModel):
    transcript: str


# --- Tool & Workflow Registration ---

def register_all_tools() -> None:
    tool_registry.register(
        "system_info",
        "Get live device OS, CPU, RAM, storage, battery, and network status.",
        {},
        lambda _a: get_system_info(),
    )
    tool_registry.register(
        "daily_briefing",
        "Generate daily briefing with weather, device status, reminders, todos, and events.",
        {},
        lambda _a: personal_tools.build_daily_briefing(),
    )
    tool_registry.register(
        "get_weather",
        "Fetch current weather for a city (uses Open-Meteo or OpenWeatherMap).",
        {"city": "optional city name"},
        lambda a: get_weather(city=str(a.get("city", ""))),
    )
    tool_registry.register(
        "web_search",
        "Search the web using DuckDuckGo and return titles, URLs, and snippets.",
        {"query": "search query"},
        lambda a: web_search(query=str(a.get("query", ""))),
    )
    tool_registry.register(
        "open_url",
        "Open an approved http/https website URL.",
        {"url": "full https:// URL"},
        lambda a: device_controller.open_url(str(a.get("url", ""))),
    )
    tool_registry.register(
        "launch_app",
        "Launch an approved app shortcut (youtube, github, settings, etc.).",
        {"app_id": "app identifier"},
        lambda a: device_controller.launch_app(str(a.get("app_id", ""))),
    )
    tool_registry.register(
        "send_notification",
        "Send a notification alert to the user.",
        {"title": "title", "content": "message body"},
        lambda a: device_controller.send_notification(str(a.get("title", "JARVIS")), str(a.get("content", ""))),
    )
    tool_registry.register(
        "create_reminder",
        "Create a reminder.",
        {"title": "reminder text", "due_at": "ISO timestamp", "recurrence": "none|daily|weekly"},
        lambda a: personal_tools.create_reminder(
            str(a.get("title", "")),
            str(a.get("due_at", "")),
            str(a.get("notes", "")),
            str(a.get("recurrence", "none")),
        ),
    )
    tool_registry.register(
        "list_reminders",
        "List pending reminders.",
        {},
        lambda _a: {"reminders": personal_tools.list_reminders()},
    )
    tool_registry.register(
        "create_todo",
        "Add a task to the to-do list.",
        {"title": "task text", "priority": "low|normal|high|urgent"},
        lambda a: personal_tools.create_todo(str(a.get("title", "")), str(a.get("priority", "normal"))),
    )
    tool_registry.register(
        "list_todos",
        "List to-do tasks.",
        {},
        lambda _a: {"todos": personal_tools.list_todos()},
    )
    tool_registry.register(
        "create_note",
        "Save a personal note.",
        {"title": "note title", "content": "note body"},
        lambda a: personal_tools.create_note(str(a.get("title", "Note")), str(a.get("content", ""))),
    )
    tool_registry.register(
        "list_notes",
        "List saved notes.",
        {},
        lambda _a: {"notes": personal_tools.list_notes()},
    )
    tool_registry.register(
        "save_memory",
        "Propose a persistent memory/preference (respects user approval setting).",
        {"key": "short label", "content": "fact to remember", "category": "preference|fact|project"},
        lambda a: memory_manager.save_memory(
            str(a.get("key", "")),
            str(a.get("content", "")),
            str(a.get("category", "preference")),
            source="assistant",
            force_approve=False,
        ),
    )
    tool_registry.register(
        "list_files",
        "List files in an allowed directory (defaults to JARVIS workspace).",
        {"path": "optional path"},
        lambda a: file_tools.list_dir(str(a.get("path", ""))),
    )
    tool_registry.register(
        "summarize_file",
        "Read and summarize a text, code, or PDF document in an allowed directory.",
        {"path": "file path"},
        lambda a: file_tools.summarize_file(str(a.get("path", ""))),
    )
    tool_registry.register(
        "create_file",
        "Create a file in workspace (requests approval before overwriting existing files).",
        {"path": "relative or allowed path", "content": "file text"},
        lambda a: file_tools.create_or_write_file(str(a.get("path", "")), str(a.get("content", ""))),
    )
    tool_registry.register(
        "delete_file",
        "Request approval to delete a file or folder.",
        {"path": "file path"},
        lambda a: file_tools.request_delete(str(a.get("path", ""))),
    )
    tool_registry.register(
        "organize_files",
        "Preview and request approval to organize files into category subfolders.",
        {"path": "directory path"},
        lambda a: file_tools.organize_directory(str(a.get("path", "")), preview_only=True),
    )
    tool_registry.register(
        "run_command",
        "Run an allowlisted non-destructive command (approval gated).",
        {"command": "allowlisted command string"},
        lambda a: command_runner.request_command(str(a.get("command", ""))),
    )
    tool_registry.register(
        "git_status",
        "Show git status of the JARVIS repository or workspace directory.",
        {"cwd": "optional path"},
        lambda a: developer_tools.git_status(str(a.get("cwd", ""))),
    )
    tool_registry.register(
        "run_tests",
        "Request approval to run pytest in the workspace.",
        {},
        lambda _a: command_runner.request_command("python3 -m pytest"),
    )
    tool_registry.register(
        "scaffold_project",
        "Generate a starter project (python-cli, fastapi-api, web-app, android-kivy-app).",
        {"name": "folder name", "template": "template id"},
        lambda a: developer_tools.scaffold_project(str(a.get("name", "")), str(a.get("template", "python-cli"))),
    )

    # Wire workflow step handlers
    workflow_engine.register_step_handler(
        "notify",
        lambda p: device_controller.send_notification(str(p.get("title", "JARVIS")), str(p.get("content", "Workflow step"))),
    )
    workflow_engine.register_step_handler(
        "open_url",
        lambda p: device_controller.open_url(str(p.get("url", "https://github.com"))),
    )
    workflow_engine.register_step_handler(
        "command",
        lambda p: command_runner.request_command(str(p.get("command", "date")), force_no_approval=False),
    )
    workflow_engine.register_step_handler(
        "create_todo",
        lambda p: personal_tools.create_todo(str(p.get("title", "Workflow Task")), str(p.get("priority", "normal"))),
    )
    workflow_engine.register_step_handler(
        "create_note",
        lambda p: personal_tools.create_note(str(p.get("title", "Workflow Note")), str(p.get("content", ""))),
    )
    workflow_engine.register_step_handler(
        "create_reminder",
        lambda p: personal_tools.create_reminder(str(p.get("title", "Workflow Reminder")), str(p.get("due_at", ""))),
    )
    workflow_engine.register_step_handler(
        "organize_files",
        lambda p: file_tools.organize_directory(str(p.get("path", "")), preview_only=True),
    )


# --- WebSocket Connection Hub ---

class ConnectionHub:
    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        stale: List[WebSocket] = []
        raw = json.dumps(message, ensure_ascii=False, default=str)
        for ws in list(self._clients):
            try:
                await ws.send_text(raw)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._clients.discard(ws)


ws_hub = ConnectionHub()
platform_info = detect_platform()
register_all_tools()
workflow_engine.seed_defaults()

assistant = JarvisAssistant(platform_info=platform_info)
scheduler = JarvisScheduler(broadcast=ws_hub.broadcast)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    audit_logger.log("system", "startup", "ok", details={"os": platform_info.os_name, "android": platform_info.is_android})
    scheduler.start()
    yield
    await scheduler.stop()
    tts_manager.stop()
    audit_logger.log("system", "shutdown", "ok")


app = FastAPI(title="JARVIS AI — Personal Assistant", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8765",
        "http://localhost:8765",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def optional_token_auth(request: Request, call_next):
    token = settings_manager.get_secret("JARVIS_API_TOKEN")
    if token and request.url.path.startswith("/api/") and request.url.path not in ("/api/health",):
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {token}":
            return JSONResponse(status_code=401, content={"error": "Invalid or missing bearer token."})
    return await call_next(request)


# --- UI Static Hosting ---

@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_file = INTERFACE_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>JARVIS UI not found.</h1>", status_code=404)
    return FileResponse(str(index_file))


@app.get("/manifest.json")
async def serve_manifest():
    return FileResponse(str(INTERFACE_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js")
async def serve_sw():
    return FileResponse(str(INTERFACE_DIR / "sw.js"), media_type="application/javascript")


if INTERFACE_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(INTERFACE_DIR)), name="static")


# --- WebSocket Live Feed ---

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws_hub.connect(ws)
    try:
        await ws.send_text(json.dumps({
            "type": "connected",
            "stop_state": security_guard.stop_state(),
            "provider": settings_manager.get("ai", "provider", "offline"),
        }))
        while True:
            raw = await ws.receive_text()
            if raw == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        ws_hub.disconnect(ws)
    except Exception:
        ws_hub.disconnect(ws)


# --- Health & System ---

@app.get("/api/health")
async def api_health():
    return {
        "status": "stopped" if security_guard.is_stopped else "online",
        "name": settings_manager.get_all().get("assistant_name", "JARVIS"),
        "provider": settings_manager.get("ai", "provider", "offline"),
        "stop_state": security_guard.stop_state(),
        "tools_count": len(tool_registry.list_tools()),
        "android": platform_info.is_android,
        "android_version": platform_info.android_version,
    }


@app.get("/api/system")
async def api_system():
    return get_system_info(platform_info)


@app.get("/api/platform")
async def api_platform():
    return platform_info.to_dict()


@app.get("/api/tools")
async def api_tools():
    return {"tools": tool_registry.list_tools()}


# --- Brain / Chat ---

@app.post("/api/chat")
async def api_chat(req: ChatRequest):
    try:
        res = await assistant.chat(
            user_message=req.message,
            conversation_id=req.conversation_id,
            source=req.source,
            provider_override=req.provider,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    # Optionally synthesize speech immediately
    if req.speak and settings_manager.get("voice", "auto_speak_replies", True):
        res["tts"] = await tts_manager.synthesize(res["reply"], lang=res.get("language", ""))

    # Notify HUD clients if new pending approvals exist
    await ws_hub.broadcast({
        "type": "chat_update",
        "conversation_id": req.conversation_id,
        "pending_approvals": len(security_guard.list_approvals("pending")),
    })
    return res


@app.get("/api/conversations")
async def api_conversations():
    return {"conversations": memory_manager.list_conversations()}


@app.post("/api/conversations")
async def api_create_conversation(request: Request):
    body = await request.json() if (await request.body()) else {}
    return memory_manager.create_conversation(str(body.get("title", "New Session")))


@app.get("/api/conversations/{conversation_id}/messages")
async def api_get_messages(conversation_id: str, limit: int = 100):
    return {"messages": memory_manager.get_messages(conversation_id, limit=limit)}


@app.delete("/api/conversations/{conversation_id}/messages")
async def api_clear_messages(conversation_id: str):
    count = memory_manager.clear_conversation(conversation_id)
    return {"ok": True, "deleted": count}


# --- Voice ---

@app.get("/api/voice/voices")
async def api_voices():
    return {"voices": tts_manager.list_voices(), "settings": settings_manager.get_all()["voice"]}


@app.post("/api/voice/speak")
async def api_voice_speak(req: SpeakRequest):
    return await tts_manager.synthesize(req.text, lang=req.lang, voice_override=req.voice, speed_override=req.speed)


@app.post("/api/voice/stop")
async def api_voice_stop():
    res = tts_manager.stop()
    await ws_hub.broadcast({"type": "tts_stop"})
    return res


@app.get("/api/voice/audio/{filename}")
async def api_voice_audio(filename: str):
    safe_name = Path(filename).name
    if not safe_name.endswith(".mp3"):
        raise HTTPException(status_code=400, detail="Invalid audio filename.")
    target = (TTS_CACHE_DIR / safe_name).resolve()
    if not target.exists() or target.parent != TTS_CACHE_DIR.resolve():
        raise HTTPException(status_code=404, detail="Audio clip not found.")
    return FileResponse(str(target), media_type="audio/mpeg")


@app.post("/api/voice/wake-check")
async def api_wake_check(req: WakeCheckRequest):
    wake = settings_manager.get("voice", "wake_word", "hey jarvis")
    triggered, cmd = detect_wake_word(req.transcript, wake_word=wake)
    return {"triggered": triggered, "command": cmd, "wake_word": wake}


@app.post("/api/voice/listen-termux")
async def api_listen_termux():
    return stt_manager.listen_termux()


@app.post("/api/voice/transcribe")
async def api_transcribe(file: UploadFile = File(...), language: str = ""):
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file too large (max 15 MB).")
    return await stt_manager.transcribe_audio_bytes(data, filename=file.filename or "audio.webm", language=language)


# --- Memory ---

@app.get("/api/memories")
async def api_list_memories(status: Optional[str] = None, category: Optional[str] = None):
    return {"memories": memory_manager.list_memories(status=status, category=category)}


@app.post("/api/memories")
async def api_save_memory(req: MemoryCreate):
    try:
        mem = memory_manager.save_memory(req.key, req.content, req.category, source="user", force_approve=True)
        audit_logger.log("memory", "save", "ok", actor="user", details={"key": req.key})
        return mem
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/memories/{memory_id}/status")
async def api_memory_status(memory_id: int, req: StatusUpdate):
    try:
        row = memory_manager.set_memory_status(memory_id, req.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not row:
        raise HTTPException(status_code=404, detail="Memory not found.")
    audit_logger.log("memory", f"status_{req.status}", "ok", actor="user", details={"memory_id": memory_id})
    return row


@app.delete("/api/memories/{memory_id}")
async def api_delete_memory(memory_id: int):
    ok = memory_manager.delete_memory(memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Memory not found.")
    audit_logger.log("memory", "delete", "ok", actor="user", details={"memory_id": memory_id})
    return {"ok": True}


# --- Security, Approvals & Audit ---

@app.get("/api/approvals")
async def api_list_approvals(status: str = "pending"):
    return {"approvals": security_guard.list_approvals(status=status)}


@app.post("/api/approvals/{approval_id}/decision")
async def api_resolve_approval(approval_id: str, req: ApprovalDecision):
    try:
        res = security_guard.resolve_approval(approval_id, approved=req.approved)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_hub.broadcast({"type": "approval_resolved", "approval": res})
    return res


@app.post("/api/emergency-stop")
async def api_emergency_stop(req: EmergencyStopRequest):
    tts_manager.stop()
    res = security_guard.trigger_emergency_stop(req.reason)
    await ws_hub.broadcast({"type": "emergency_stop", "state": res})
    return res


@app.post("/api/emergency-resume")
async def api_emergency_resume():
    res = security_guard.resume_from_stop()
    await ws_hub.broadcast({"type": "emergency_resume", "state": res})
    return res


@app.get("/api/audit-logs")
async def api_audit_logs(limit: int = 100, category: Optional[str] = None, status: Optional[str] = None):
    return {"logs": audit_logger.list_logs(limit=limit, category=category, status=status)}


# --- Personal Assistant ---

@app.get("/api/personal/briefing")
async def api_briefing():
    return await personal_tools.build_daily_briefing()


@app.get("/api/personal/weather")
async def api_weather(city: str = ""):
    return await get_weather(city=city)


@app.get("/api/personal/search")
async def api_search(q: str):
    return await web_search(query=q)


@app.get("/api/personal/reminders")
async def api_reminders(status: str = "all"):
    return {"reminders": personal_tools.list_reminders(status=status)}


@app.post("/api/personal/reminders")
async def api_create_reminder(req: ReminderCreate):
    try:
        return personal_tools.create_reminder(req.title, req.due_at, req.notes, req.recurrence)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/personal/reminders/{reminder_id}/status")
async def api_reminder_status(reminder_id: int, req: StatusUpdate):
    row = personal_tools.mark_reminder(reminder_id, req.status)
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    return row


@app.delete("/api/personal/reminders/{reminder_id}")
async def api_delete_reminder(reminder_id: int):
    if not personal_tools.delete_reminder(reminder_id):
        raise HTTPException(status_code=404, detail="Reminder not found.")
    return {"ok": True}


@app.get("/api/personal/todos")
async def api_todos():
    return {"todos": personal_tools.list_todos()}


@app.post("/api/personal/todos")
async def api_create_todo(req: TodoCreate):
    try:
        return personal_tools.create_todo(req.title, req.priority, req.tags, req.due_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/personal/todos/{todo_id}/toggle")
async def api_toggle_todo(todo_id: int, req: TodoToggle):
    row = personal_tools.toggle_todo(todo_id, req.completed)
    if not row:
        raise HTTPException(status_code=404, detail="To-do not found.")
    return row


@app.delete("/api/personal/todos/{todo_id}")
async def api_delete_todo(todo_id: int):
    if not personal_tools.delete_todo(todo_id):
        raise HTTPException(status_code=404, detail="To-do not found.")
    return {"ok": True}


@app.get("/api/personal/notes")
async def api_notes(q: str = ""):
    return {"notes": personal_tools.list_notes(query=q)}


@app.post("/api/personal/notes")
async def api_create_note(req: NoteCreate):
    try:
        return personal_tools.create_note(req.title, req.content, req.tags, req.pinned)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/personal/notes/{note_id}")
async def api_update_note(note_id: int, req: NoteUpdate):
    row = personal_tools.update_note(note_id, req.title, req.content, req.pinned)
    if not row:
        raise HTTPException(status_code=404, detail="Note not found.")
    return row


@app.delete("/api/personal/notes/{note_id}")
async def api_delete_note(note_id: int):
    if not personal_tools.delete_note(note_id):
        raise HTTPException(status_code=404, detail="Note not found.")
    return {"ok": True}


@app.get("/api/personal/events")
async def api_events():
    return {"events": personal_tools.list_events()}


@app.post("/api/personal/events")
async def api_create_event(req: EventCreate):
    try:
        return personal_tools.create_event(req.title, req.start_at, req.end_at, req.location, req.description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/personal/events/{event_id}")
async def api_delete_event(event_id: int):
    if not personal_tools.delete_event(event_id):
        raise HTTPException(status_code=404, detail="Event not found.")
    return {"ok": True}


@app.get("/api/personal/calendar/export.ics", response_class=PlainTextResponse)
async def api_export_ics():
    return PlainTextResponse(
        content=personal_tools.export_ics(),
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="jarvis_calendar.ics"'},
    )


@app.post("/api/personal/calendar/import")
async def api_import_ics(req: IcsImport):
    return personal_tools.import_ics(req.ics_text)


# --- Files ---

@app.get("/api/files/list")
async def api_files_list(path: str = ""):
    try:
        return file_tools.list_dir(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/files/read")
async def api_files_read(path: str):
    try:
        return file_tools.read_text_file(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/summarize")
async def api_files_summarize(req: FilePathRequest):
    try:
        return file_tools.summarize_file(req.path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/write")
async def api_files_write(req: FileWriteRequest):
    try:
        res = file_tools.create_or_write_file(req.path, req.content, confirm_overwrite=req.confirm_overwrite)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/mkdir")
async def api_files_mkdir(req: FilePathRequest):
    try:
        return file_tools.make_dir(req.path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/move")
async def api_files_move(req: FileMoveRequest):
    try:
        return file_tools.rename_or_move(req.src, req.dst)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/delete")
async def api_files_delete(req: FilePathRequest):
    try:
        res = file_tools.request_delete(req.path)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/organize")
async def api_files_organize(req: FilePathRequest):
    try:
        res = file_tools.organize_directory(req.path, preview_only=True)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


# --- Automation & Device Control ---

@app.get("/api/automation/apps")
async def api_apps():
    return {"apps": device_controller.list_apps()}


@app.post("/api/automation/open-url")
async def api_open_url(req: UrlRequest):
    try:
        res = device_controller.open_url(req.url)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/automation/launch-app")
async def api_launch_app(req: AppLaunchRequest):
    try:
        return device_controller.launch_app(req.app_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/automation/notify")
async def api_notify(req: NotificationRequest):
    res = device_controller.send_notification(req.title, req.content)
    await ws_hub.broadcast({"type": "notification", "title": req.title, "content": req.content})
    return res


@app.post("/api/automation/volume")
async def api_volume(req: VolumeRequest):
    try:
        return device_controller.set_volume(req.stream, req.level)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/automation/clipboard/read")
async def api_clipboard_read():
    try:
        res = device_controller.request_clipboard_read()
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/automation/clipboard/write")
async def api_clipboard_write(req: ClipboardWriteRequest):
    try:
        res = device_controller.request_clipboard_write(req.text)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/automation/screenshot")
async def api_screenshot():
    try:
        res = device_controller.request_screenshot()
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/automation/allowlist")
async def api_allowlist():
    return {"allowlist": command_runner.list_allowlist()}


@app.post("/api/automation/command")
async def api_command(req: CommandRequest):
    try:
        res = command_runner.request_command(req.command, cwd=req.cwd)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/workflows")
async def api_workflows():
    return {"workflows": workflow_engine.list_workflows(), "step_types": sorted(SUPPORTED_STEP_TYPES)}


@app.post("/api/workflows")
async def api_create_workflow(req: WorkflowCreate):
    try:
        return workflow_engine.create_workflow(
            name=req.name,
            steps=req.steps,
            description=req.description,
            schedule_type=req.schedule_type,
            schedule_value=req.schedule_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/workflows/{workflow_id}/run")
async def api_run_workflow(workflow_id: int):
    try:
        res = workflow_engine.run_workflow(workflow_id)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.delete("/api/workflows/{workflow_id}")
async def api_delete_workflow(workflow_id: int):
    if not workflow_engine.delete_workflow(workflow_id):
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return {"ok": True}


# --- Developer Mode ---

@app.get("/api/dev/templates")
async def api_dev_templates():
    return {"templates": developer_tools.list_templates()}


@app.post("/api/dev/scaffold")
async def api_dev_scaffold(req: ScaffoldRequest):
    try:
        return developer_tools.scaffold_project(req.name, req.template)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/dev/syntax-check")
async def api_dev_syntax(req: SyntaxCheckRequest):
    return developer_tools.check_python_syntax(req.code, req.filename)


@app.post("/api/dev/propose-edit")
async def api_dev_propose_edit(req: CodeEditRequest):
    try:
        res = developer_tools.propose_code_edit(req.path, req.content)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/dev/git/status")
async def api_git_status(cwd: str = ""):
    return developer_tools.git_status(cwd=cwd)


@app.get("/api/dev/git/log")
async def api_git_log(cwd: str = "", count: int = 10):
    return developer_tools.git_log(cwd=cwd, count=count)


@app.get("/api/dev/git/diff")
async def api_git_diff(cwd: str = ""):
    return developer_tools.git_diff(cwd=cwd)


@app.post("/api/dev/git/commit")
async def api_git_commit(req: GitCommitRequest):
    try:
        res = developer_tools.request_git_commit(req.message, req.cwd)
        if res.get("approval_required"):
            await ws_hub.broadcast({"type": "approval_needed", "approval": res["approval"]})
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


# --- Settings & Secrets ---

@app.get("/api/settings")
async def api_get_settings():
    return settings_manager.public_snapshot()


@app.put("/api/settings")
async def api_update_settings(request: Request):
    patch = await request.json()
    updated = settings_manager.update(patch)
    audit_logger.log("settings", "update", "ok", actor="user", details={"sections": list(patch.keys())})
    await ws_hub.broadcast({"type": "settings_updated", "theme": updated["appearance"]["theme"]})
    return settings_manager.public_snapshot()


@app.post("/api/settings/secret")
async def api_update_secret(req: SecretUpdateRequest):
    if req.env_key not in SECRET_ENV_KEYS:
        raise HTTPException(status_code=400, detail="Unsupported secret key.")
    result = settings_manager.set_secret(req.env_key, req.value)
    audit_logger.log(
        "settings",
        "secret_updated" if result["configured"] else "secret_cleared",
        "ok",
        actor="user",
        risk="medium",
        details={"env_key": req.env_key, "configured": result["configured"]},
    )
    return result


@app.post("/api/settings/test-provider")
async def api_test_provider(req: TestProviderRequest):
    return await test_provider_connection(provider=req.provider, settings=settings_manager)


# --- CLI Modes ---

async def _run_cli_loop() -> None:
    print("==============================================")
    print("  JARVIS AI — Terminal Command Mode")
    print("  Type 'exit' to quit, 'stop' for Emergency Stop")
    print("==============================================")
    while True:
        try:
            user_input = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nShutting down JARVIS.")
            break
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            break
        if user_input.lower() == "stop":
            print(security_guard.trigger_emergency_stop("CLI stop"))
            continue
        if user_input.lower() == "resume":
            print(security_guard.resume_from_stop())
            continue
        res = await assistant.chat(user_input, conversation_id="cli", source="cli")
        print(f"\nJARVIS [{res['provider']}] > {res['reply']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="JARVIS Personal AI Assistant")
    parser.add_argument("--mode", choices=["server", "cli", "check"], default="server")
    parser.add_argument("--host", default=os.environ.get("JARVIS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("JARVIS_PORT", "8765")))
    args = parser.parse_args()

    if args.mode == "check":
        info = get_system_info(platform_info)
        print(json.dumps({
            "status": "ok",
            "device": info["device_label"],
            "python": info["python_version"],
            "tools": len(tool_registry.list_tools()),
            "termux_api": info["termux_api_installed"],
            "capabilities": info["capabilities"],
        }, indent=2))
        return

    if args.mode == "cli":
        asyncio.run(_run_cli_loop())
        return

    import uvicorn

    print(f"\n  [JARVIS] Launching HUD on http://{args.host}:{args.port}")
    if args.host not in ("127.0.0.1", "localhost") and not settings_manager.get_secret("JARVIS_API_TOKEN"):
        print("  [SECURITY WARNING] Binding beyond localhost without JARVIS_API_TOKEN in .env!")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
