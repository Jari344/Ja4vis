"""Central settings and secret management for JARVIS.

Non-secret user preferences are persisted in config/jarvis_settings.json.
Secrets (API keys, bearer tokens) live ONLY in environment variables / .env
and are never exposed in plaintext through API responses.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv, set_key, unset_key

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
SETTINGS_FILE = BASE_DIR / "config" / "jarvis_settings.json"
DEFAULT_WORKSPACE = BASE_DIR / "workspace"
CACHE_DIR = BASE_DIR / "cache"
TTS_CACHE_DIR = CACHE_DIR / "tts"
DB_PATH = BASE_DIR / "database" / "jarvis.db"

# Secret environment variable names (never returned in plaintext)
SECRET_ENV_KEYS = {
    "GEMINI_API_KEY": "gemini",
    "OPENAI_API_KEY": "openai",
    "OPENAI_COMPAT_API_KEY": "openai_compatible",
    "ANTHROPIC_API_KEY": "anthropic",
    "OPENWEATHER_API_KEY": "openweather",
    "WHISPER_API_KEY": "whisper",
    "JARVIS_API_TOKEN": "api_token",
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "assistant_name": "JARVIS",
    "user_title": "Sir",
    "ai": {
        "provider": "offline",  # offline | gemini | openai | openai_compatible | anthropic | ollama
        "gemini_model": "gemini-2.5-flash",
        "openai_model": "gpt-4o-mini",
        "openai_compat_base_url": "https://api.groq.com/openai/v1",
        "openai_compat_model": "llama-3.3-70b-versatile",
        "anthropic_model": "claude-sonnet-4-20250514",
        "ollama_base_url": "http://127.0.0.1:11434",
        "ollama_model": "llama3.2",
        "temperature": 0.4,
        "max_context_messages": 14,
        "auto_fallback_offline": True,
        "system_persona": (
            "You are JARVIS, an advanced, calm, sharp, and loyal personal AI assistant "
            "inspired by Iron Man. You help with reasoning, coding, device automation, "
            "files, reminders, and research. Respond concisely in natural English or Hindi "
            "(matching the user's language). Never fabricate command results or claim an "
            "action succeeded without tool confirmation."
        ),
    },
    "voice": {
        "enabled": True,
        "mic_allowed": True,
        "tts_provider": "auto",  # auto | edge-tts | termux | browser
        "voice_en": "en-GB-RyanNeural",
        "voice_hi": "hi-IN-MadhurNeural",
        "speech_rate": 1.0,  # 0.6 to 1.6
        "language": "en-IN",  # en-IN | en-US | en-GB | hi-IN | auto
        "wake_word": "hey jarvis",
        "wake_word_enabled": True,
        "continuous_listening": False,
        "interrupt_on_speech": True,
        "auto_speak_replies": True,
    },
    "memory": {
        "enabled": True,
        "require_approval": True,
        "inject_in_prompt": True,
        "max_injected_items": 15,
    },
    "permissions": {
        "require_approval_file_delete": True,
        "require_approval_file_overwrite": True,
        "require_approval_code_edit": True,
        "require_approval_commands": True,
        "require_approval_clipboard": True,
        "require_approval_screenshot": True,
        "require_approval_app_launch": False,
        "require_approval_workflows": True,
        "allow_web_search": True,
    },
    "automation": {
        "enabled": True,
        "scheduler_enabled": True,
        "scheduler_interval_sec": 15,
        "default_city": "Mumbai",
        "default_latitude": 19.0760,
        "default_longitude": 72.8777,
    },
    "appearance": {
        "theme": "cyan",  # cyan | gold | emerald | stealth
        "reduced_motion": False,
        "compact_mode": False,
        "sound_effects": True,
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def mask_secret(value: str) -> str:
    if not value:
        return ""
    stripped = value.strip()
    if len(stripped) <= 6:
        return "*" * len(stripped)
    return f"{stripped[:2]}{'*' * min(12, len(stripped) - 6)}{stripped[-4:]}"


class SettingsManager:
    """Thread-safe configuration and secret store."""

    def __init__(self, settings_path: Path = SETTINGS_FILE, env_path: Path = ENV_FILE):
        self._lock = threading.RLock()
        self.settings_path = Path(settings_path)
        self.env_path = Path(env_path)
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)
        TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        if self.env_path.exists():
            load_dotenv(self.env_path, override=False)

        self._settings = self._load()

    def _load(self) -> Dict[str, Any]:
        loaded: Dict[str, Any] = {}
        if self.settings_path.exists():
            try:
                loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = {}
        merged = _deep_merge(DEFAULT_SETTINGS, loaded)

        # Allow environment defaults for initial provider/models when not overridden in file
        env_provider = os.environ.get("JARVIS_PROVIDER", "").strip().lower()
        if not loaded.get("ai", {}).get("provider") and env_provider:
            merged["ai"]["provider"] = env_provider
        for env_key, cfg_key in (
            ("GEMINI_MODEL", "gemini_model"),
            ("OPENAI_MODEL", "openai_model"),
            ("OPENAI_COMPAT_BASE_URL", "openai_compat_base_url"),
            ("OPENAI_COMPAT_MODEL", "openai_compat_model"),
            ("ANTHROPIC_MODEL", "anthropic_model"),
            ("OLLAMA_BASE_URL", "ollama_base_url"),
            ("OLLAMA_MODEL", "ollama_model"),
        ):
            val = os.environ.get(env_key, "").strip()
            if val and not loaded.get("ai", {}).get(cfg_key):
                merged["ai"][cfg_key] = val
        return merged

    def get_all(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._settings)

    def get(self, section: str, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._settings.get(section, {}).get(key, default)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Update non-secret settings with basic validation."""
        with self._lock:
            merged = _deep_merge(self._settings, patch)
            # Clamp numeric values safely
            rate = float(merged["voice"].get("speech_rate", 1.0))
            merged["voice"]["speech_rate"] = max(0.6, min(1.6, rate))
            temp = float(merged["ai"].get("temperature", 0.4))
            merged["ai"]["temperature"] = max(0.0, min(1.5, temp))
            ctx = int(merged["ai"].get("max_context_messages", 14))
            merged["ai"]["max_context_messages"] = max(2, min(50, ctx))
            interval = int(merged["automation"].get("scheduler_interval_sec", 15))
            merged["automation"]["scheduler_interval_sec"] = max(5, min(300, interval))
            wake = str(merged["voice"].get("wake_word", "hey jarvis")).strip().lower()
            merged["voice"]["wake_word"] = wake or "hey jarvis"
            valid_providers = {"offline", "gemini", "openai", "openai_compatible", "anthropic", "ollama"}
            if merged["ai"].get("provider") not in valid_providers:
                merged["ai"]["provider"] = "offline"
            valid_themes = {"cyan", "gold", "emerald", "stealth"}
            if merged["appearance"].get("theme") not in valid_themes:
                merged["appearance"]["theme"] = "cyan"

            self._settings = merged
            self.settings_path.write_text(
                json.dumps(self._settings, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return copy.deepcopy(self._settings)

    def get_secret(self, env_name: str) -> str:
        """Internal use only — never return directly over HTTP."""
        return os.environ.get(env_name, "").strip()

    def get_secret_status(self) -> Dict[str, Dict[str, Any]]:
        status: Dict[str, Dict[str, Any]] = {}
        for env_key, label in SECRET_ENV_KEYS.items():
            val = self.get_secret(env_key)
            status[env_key] = {
                "label": label,
                "configured": bool(val),
                "masked": mask_secret(val),
            }
        return status

    def set_secret(self, env_name: str, value: Optional[str]) -> Dict[str, Any]:
        """Store or clear an allowed secret in .env and current process env."""
        if env_name not in SECRET_ENV_KEYS:
            raise ValueError(f"Unsupported secret key: {env_name}")
        with self._lock:
            if not self.env_path.exists():
                self.env_path.write_text("# JARVIS secrets — keep private\n", encoding="utf-8")
                try:
                    os.chmod(self.env_path, 0o600)
                except OSError:
                    pass
            cleaned = (value or "").strip()
            if cleaned:
                set_key(str(self.env_path), env_name, cleaned, quote_mode="never")
                os.environ[env_name] = cleaned
            else:
                try:
                    unset_key(str(self.env_path), env_name)
                except Exception:
                    pass
                os.environ.pop(env_name, None)
            try:
                os.chmod(self.env_path, 0o600)
            except OSError:
                pass
            return {
                "env_key": env_name,
                "configured": bool(cleaned),
                "masked": mask_secret(cleaned),
            }

    def get_allowed_roots(self) -> List[Path]:
        """Directories that JARVIS file and developer tools are permitted to access."""
        roots: List[Path] = [DEFAULT_WORKSPACE.resolve(), BASE_DIR.resolve()]
        extra = os.environ.get("JARVIS_ALLOWED_ROOTS", "").strip()
        if extra:
            for item in extra.split(","):
                p = Path(item.strip()).expanduser()
                if p.exists():
                    roots.append(p.resolve())
        # Deduplicate while preserving order
        seen = set()
        unique: List[Path] = []
        for r in roots:
            rs = str(r)
            if rs not in seen:
                seen.add(rs)
                unique.append(r)
        return unique

    def public_snapshot(self) -> Dict[str, Any]:
        return {
            "settings": self.get_all(),
            "secrets": self.get_secret_status(),
            "workspace": str(DEFAULT_WORKSPACE),
            "allowed_roots": [str(r) for r in self.get_allowed_roots()],
        }


settings_manager = SettingsManager()
