"""Safe file manager, document reader/summarizer (TXT/MD/code/PDF), and organizer."""

from __future__ import annotations

import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import DEFAULT_WORKSPACE, SettingsManager, settings_manager
from security.audit import AuditLogger, audit_logger
from security.guard import SecurityGuard, security_guard

ORGANIZE_MAP = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"},
    "Documents": {".pdf", ".txt", ".md", ".doc", ".docx", ".rtf", ".csv", ".xlsx", ".pptx"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".sh", ".kt", ".java", ".c", ".cpp", ".go", ".rs"},
    "Audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"},
    "Video": {".mp4", ".mkv", ".mov", ".webm", ".avi"},
    "Archives": {".zip", ".tar", ".gz", ".bz2", ".7z", ".rar"},
}

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have",
    "has", "had", "not", "but", "you", "your", "can", "will", "about", "into", "their",
    "they", "them", "what", "when", "where", "which", "would", "could", "should", "there",
    "been", "being", "also", "more", "some", "such", "only", "other", "than", "then",
}


class FileTools:
    """Sandboxed file operations with confirmation/approval for destructive actions."""

    def __init__(
        self,
        guard: SecurityGuard = security_guard,
        settings: SettingsManager = settings_manager,
        audit: AuditLogger = audit_logger,
    ):
        self.guard = guard
        self.settings = settings
        self.audit = audit
        # Register approval execution handlers
        self.guard.register_handler("file_delete", self._exec_delete)
        self.guard.register_handler("file_overwrite", self._exec_write)
        self.guard.register_handler("file_organize", self._exec_organize)

    def _resolve(self, raw_path: str = "") -> Path:
        if not raw_path or not str(raw_path).strip():
            return DEFAULT_WORKSPACE.resolve()
        return self.guard.resolve_safe_path(raw_path)

    def list_dir(self, raw_path: str = "") -> Dict[str, Any]:
        target = self._resolve(raw_path)
        if not target.exists():
            return {"error": f"Path not found: {raw_path}"}
        if not target.is_dir():
            return {"error": f"Not a directory: {raw_path}"}
        entries: List[Dict[str, Any]] = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                stat = item.stat()
                entries.append({
                    "name": item.name,
                    "path": str(item),
                    "is_dir": item.is_dir(),
                    "size": stat.st_size if item.is_file() else 0,
                    "suffix": item.suffix.lower() if item.is_file() else "",
                    "modified": int(stat.st_mtime),
                })
            except OSError:
                continue
        return {
            "path": str(target),
            "parent": str(target.parent) if self._is_parent_allowed(target.parent) else "",
            "entries": entries[:200],
            "count": len(entries),
        }

    def _is_parent_allowed(self, parent: Path) -> bool:
        try:
            self.guard.resolve_safe_path(str(parent), allow_protected=True)
            return True
        except Exception:
            return False

    def read_text_file(self, raw_path: str, max_chars: int = 30000) -> Dict[str, Any]:
        target = self.guard.resolve_safe_path(raw_path)
        if not target.exists() or not target.is_file():
            return {"error": f"File not found: {raw_path}"}
        if target.suffix.lower() == ".pdf":
            return self._extract_pdf(target, max_chars=max_chars)
        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {"error": str(exc)}
        truncated = len(content) > max_chars
        return {
            "name": target.name,
            "path": str(target),
            "size": target.stat().st_size,
            "suffix": target.suffix.lower(),
            "content": content[:max_chars],
            "truncated": truncated,
        }

    def _extract_pdf(self, target: Path, max_chars: int = 30000) -> Dict[str, Any]:
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(target))
            pages = []
            for idx, page in enumerate(reader.pages[:30], 1):
                txt = page.extract_text() or ""
                if txt.strip():
                    pages.append(f"[Page {idx}]\n{txt.strip()}")
            joined = "\n\n".join(pages)
            return {
                "name": target.name,
                "path": str(target),
                "size": target.stat().st_size,
                "suffix": ".pdf",
                "page_count": len(reader.pages),
                "content": joined[:max_chars],
                "truncated": len(joined) > max_chars,
            }
        except Exception as exc:
            return {"error": f"PDF read failed: {exc}"}

    def summarize_file(self, raw_path: str) -> Dict[str, Any]:
        data = self.read_text_file(raw_path, max_chars=50000)
        if data.get("error"):
            return data
        text = data.get("content", "")
        lines = text.splitlines()
        words = re.findall(r"[A-Za-z0-9_]+", text)
        meaningful = [w.lower() for w in words if len(w) > 3 and w.lower() not in STOPWORDS]
        top_terms = [w for w, _ in Counter(meaningful).most_common(8)]
        # Extractive summary: pick first meaningful sentences / headings
        sentences = re.split(r"(?<=[.!?])\s+|\n{2,}", text.strip())
        preview_sentences = [s.strip().replace("\n", " ") for s in sentences if len(s.strip()) > 20][:4]
        summary_body = " ".join(preview_sentences)
        if len(summary_body) > 600:
            summary_body = summary_body[:600] + "..."
        summary = (
            f"Lines: **{len(lines)}** · Words: **{len(words)}** · Size: **{data['size']} B**\n"
            + (f"Key terms: {', '.join(f'`{t}`' for t in top_terms)}\n\n" if top_terms else "\n")
            + (summary_body or "(Empty or binary file)")
        )
        return {
            "name": data["name"],
            "path": data["path"],
            "line_count": len(lines),
            "word_count": len(words),
            "top_terms": top_terms,
            "summary": summary,
        }

    def create_or_write_file(self, raw_path: str, content: str, confirm_overwrite: bool = False) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        target = self.guard.resolve_safe_path(raw_path)
        exists = target.exists()
        need_approval = exists and bool(self.settings.get("permissions", "require_approval_file_overwrite", True))
        if need_approval and not confirm_overwrite:
            appr = self.guard.create_approval(
                category="files",
                action="file_overwrite",
                description=f"Overwrite existing file '{target.name}' ({len(content)} chars)",
                payload={"path": str(target), "content": content},
                risk="medium",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_write({"path": str(target), "content": content})

    def _exec_write(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target = self.guard.resolve_safe_path(payload["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        content = str(payload.get("content", ""))
        target.write_text(content, encoding="utf-8")
        self.audit.log("files", "write_file", "ok", risk="low", details={"path": str(target), "bytes": len(content)})
        return {"ok": True, "name": target.name, "path": str(target), "size": target.stat().st_size}

    def make_dir(self, raw_path: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        target = self.guard.resolve_safe_path(raw_path)
        target.mkdir(parents=True, exist_ok=True)
        self.audit.log("files", "mkdir", "ok", details={"path": str(target)})
        return {"ok": True, "path": str(target)}

    def rename_or_move(self, src_path: str, dst_path: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        src = self.guard.resolve_safe_path(src_path)
        dst = self.guard.resolve_safe_path(dst_path)
        if not src.exists():
            return {"error": f"Source not found: {src_path}"}
        if dst.exists() and bool(self.settings.get("permissions", "require_approval_file_overwrite", True)):
            return {"error": f"Destination already exists: {dst.name}. Delete or rename destination first."}
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        self.audit.log("files", "move", "ok", risk="medium", details={"src": str(src), "dst": str(dst)})
        return {"ok": True, "from": str(src), "to": str(dst)}

    def request_delete(self, raw_path: str, force: bool = False) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        target = self.guard.resolve_safe_path(raw_path)
        if not target.exists():
            return {"error": f"Target not found: {raw_path}"}
        need_approval = bool(self.settings.get("permissions", "require_approval_file_delete", True))
        if need_approval and not force:
            appr = self.guard.create_approval(
                category="files",
                action="file_delete",
                description=f"Delete {'folder' if target.is_dir() else 'file'} '{target.name}' at {target.parent}",
                payload={"path": str(target)},
                risk="high",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_delete({"path": str(target)})

    def _exec_delete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target = self.guard.resolve_safe_path(payload["path"])
        if not target.exists():
            return {"error": "Target no longer exists."}
        if target.resolve() == DEFAULT_WORKSPACE.resolve():
            return {"error": "Cannot delete root workspace directory."}
        if target.is_dir():
            shutil.rmtree(str(target))
        else:
            target.unlink()
        self.audit.log("files", "delete", "ok", risk="high", details={"path": str(target)})
        return {"ok": True, "deleted": str(target)}

    def organize_directory(self, raw_path: str = "", preview_only: bool = True) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        target = self._resolve(raw_path)
        if not target.is_dir():
            return {"error": f"Directory not found: {raw_path}"}
        moves: List[Dict[str, str]] = []
        for item in target.iterdir():
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lower()
            category = "Other"
            for cat, exts in ORGANIZE_MAP.items():
                if ext in exts:
                    category = cat
                    break
            dest = target / category / item.name
            if not dest.exists():
                moves.append({"src": str(item), "dst": str(dest), "category": category, "name": item.name})
        if not moves:
            return {"ok": True, "moves": [], "message": "Directory is already tidy."}
        if preview_only:
            appr = self.guard.create_approval(
                category="files",
                action="file_organize",
                description=f"Organize {len(moves)} files in '{target.name}' into category folders",
                payload={"moves": moves},
                risk="medium",
            )
            return {"approval_required": True, "approval_id": appr["id"], "moves": moves, "approval": appr}
        return self._exec_organize({"moves": moves})

    def _exec_organize(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        moved = 0
        for m in payload.get("moves", []):
            src = self.guard.resolve_safe_path(m["src"])
            dst = self.guard.resolve_safe_path(m["dst"])
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
                moved += 1
        self.audit.log("files", "organize", "ok", risk="medium", details={"moved": moved})
        return {"ok": True, "moved": moved}


file_tools = FileTools()
