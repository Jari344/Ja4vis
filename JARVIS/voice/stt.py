"""Speech-to-Text helpers, wake-word detection (EN/HI), and optional Whisper API transcription."""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import Any, Dict, Tuple

import httpx

from config.settings import SettingsManager, settings_manager

HINDI_WAKE_ALIASES = ("हे जार्विस", "जार्विस", "हाय जार्विस", "hey jarvis", "jarvis")


def detect_wake_word(transcript: str, wake_word: str = "hey jarvis") -> Tuple[bool, str]:
    """Check if transcript contains the wake word and strip it cleanly.

    Returns (triggered, remainder_command).
    """
    text = (transcript or "").strip()
    if not text:
        return False, ""

    candidates = [wake_word.strip().lower()]
    if "jarvis" in candidates[0]:
        candidates.extend([a for a in HINDI_WAKE_ALIASES if a != candidates[0]])
    # Longest first so "hey jarvis" matches before "jarvis"
    candidates = sorted({c for c in candidates if c}, key=len, reverse=True)

    low = text.lower()
    for phrase in candidates:
        idx = low.find(phrase)
        if idx != -1:
            after = text[idx + len(phrase) :].lstrip(" ,.:;!?-")
            return True, after
    return False, text


class STTManager:
    """Backend STT bridge (Termux:API or configured Whisper-compatible API)."""

    def __init__(self, settings: SettingsManager = settings_manager):
        self.settings = settings

    def is_mic_allowed(self) -> bool:
        return bool(self.settings.get("voice", "mic_allowed", True))

    def listen_termux(self) -> Dict[str, Any]:
        if not self.is_mic_allowed():
            return {"ok": False, "error": "Microphone access is disabled in Settings."}
        if not shutil.which("termux-speech-to-text"):
            return {
                "ok": False,
                "unsupported": True,
                "error": "termux-speech-to-text is not installed.",
                "alternative": "Use the live HUD microphone (Web Speech API) or install Termux:API.",
            }
        try:
            proc = subprocess.run(
                ["termux-speech-to-text"],
                capture_output=True,
                text=True,
                timeout=20.0,
                shell=False,
            )
            if proc.returncode != 0:
                return {"ok": False, "error": (proc.stderr or "Speech recognition cancelled.").strip()}
            transcript = proc.stdout.strip()
            return {"ok": bool(transcript), "text": transcript, "provider": "termux-api"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def transcribe_audio_bytes(
        self, audio_bytes: bytes, filename: str = "audio.webm", language: str = ""
    ) -> Dict[str, Any]:
        if not self.is_mic_allowed():
            return {"ok": False, "error": "Microphone access is disabled in Settings."}

        api_key = (
            self.settings.get_secret("WHISPER_API_KEY")
            or self.settings.get_secret("OPENAI_API_KEY")
            or ""
        )
        base_url = self.settings.get_secret("WHISPER_BASE_URL") or "https://api.openai.com/v1"
        model = "whisper-1"
        if not api_key and "groq.com" in self.settings.get("ai", "openai_compat_base_url", ""):
            api_key = self.settings.get_secret("OPENAI_COMPAT_API_KEY")
            base_url = self.settings.get("ai", "openai_compat_base_url", "https://api.groq.com/openai/v1")
            model = "whisper-large-v3"

        if not api_key:
            return {
                "ok": False,
                "error": "No Whisper API key configured (set WHISPER_API_KEY or OPENAI_API_KEY in .env). Browser Web Speech API works with zero API key!",
            }

        url = base_url.rstrip("/") + "/audio/transcriptions"
        headers = {"Authorization": f"Bearer {api_key}"}
        data: Dict[str, str] = {"model": model}
        if language and language != "auto":
            data["language"] = language.split("-")[0]

        files = {"file": (filename, audio_bytes, "audio/webm")}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=headers, data=data, files=files)
            if resp.status_code >= 400:
                return {"ok": False, "error": f"Whisper API error ({resp.status_code}): {resp.text[:250]}"}
            text = (resp.json().get("text") or "").strip()
            return {"ok": True, "text": text, "provider": "whisper-api", "model": model}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


stt_manager = STTManager()
