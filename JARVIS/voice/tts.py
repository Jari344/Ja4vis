"""Natural Text-to-Speech supporting English and Hindi (edge-tts, Termux:API, espeak, browser fallback)."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import SettingsManager, TTS_CACHE_DIR, settings_manager

VOICE_CATALOG: List[Dict[str, str]] = [
    {"id": "en-GB-RyanNeural", "label": "Ryan (English UK — JARVIS Classic)", "lang": "en", "gender": "Male"},
    {"id": "en-GB-SoniaNeural", "label": "Sonia (English UK)", "lang": "en", "gender": "Female"},
    {"id": "en-IN-PrabhatNeural", "label": "Prabhat (English India)", "lang": "en", "gender": "Male"},
    {"id": "en-IN-NeerjaNeural", "label": "Neerja (English India)", "lang": "en", "gender": "Female"},
    {"id": "en-US-AndrewNeural", "label": "Andrew (English US)", "lang": "en", "gender": "Male"},
    {"id": "en-US-AriaNeural", "label": "Aria (English US)", "lang": "en", "gender": "Female"},
    {"id": "hi-IN-MadhurNeural", "label": "Madhur (Hindi India)", "lang": "hi", "gender": "Male"},
    {"id": "hi-IN-SwaraNeural", "label": "Swara (Hindi India)", "lang": "hi", "gender": "Female"},
]

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def clean_text_for_speech(text: str) -> str:
    """Strip markdown syntax and verbose code blocks before speaking."""
    s = re.sub(r"```.*?```", " Code snippet displayed on screen. ", text or "", flags=re.S)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"[`*_>#~]+", " ", s)
    s = re.sub(r"^\s*[-•]\s+", "", s, flags=re.M)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:1200]


def rate_to_edge_str(speed: float) -> str:
    pct = int(round((max(0.6, min(1.6, float(speed))) - 1.0) * 100))
    return f"{pct:+d}%"


class TTSManager:
    """Synthesizes speech with neural edge-tts and graceful offline fallbacks."""

    def __init__(self, settings: SettingsManager = settings_manager, cache_dir: Path = TTS_CACHE_DIR):
        self.settings = settings
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._active_proc: Optional[subprocess.Popen] = None

    def list_voices(self) -> List[Dict[str, str]]:
        return list(VOICE_CATALOG)

    def pick_voice(self, text: str, lang_hint: str = "") -> str:
        voice_cfg = self.settings.get_all()["voice"]
        if DEVANAGARI_RE.search(text or "") or (lang_hint or "").lower().startswith("hi"):
            return voice_cfg.get("voice_hi", "hi-IN-MadhurNeural")
        return voice_cfg.get("voice_en", "en-GB-RyanNeural")

    def stop(self) -> Dict[str, Any]:
        if self._active_proc and self._active_proc.poll() is None:
            try:
                self._active_proc.terminate()
                self._active_proc = None
                return {"ok": True, "stopped": True}
            except OSError:
                pass
        return {"ok": True, "stopped": False}

    def _prune_cache(self, max_files: int = 40) -> None:
        files = sorted(self.cache_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[max_files:]:
            try:
                old.unlink()
            except OSError:
                pass

    async def synthesize(
        self,
        text: str,
        lang: str = "",
        voice_override: str = "",
        speed_override: Optional[float] = None,
    ) -> Dict[str, Any]:
        voice_cfg = self.settings.get_all()["voice"]
        if not voice_cfg.get("enabled", True):
            return {"ok": False, "provider": "disabled", "use_browser_tts": False, "error": "Voice output is disabled."}

        spoken = clean_text_for_speech(text)
        if not spoken:
            return {"ok": False, "error": "Nothing to speak."}

        voice_id = (voice_override or self.pick_voice(spoken, lang_hint=lang)).strip()
        speed = float(speed_override if speed_override is not None else voice_cfg.get("speech_rate", 1.0))
        rate_str = rate_to_edge_str(speed)
        preferred = voice_cfg.get("tts_provider", "auto")

        # 1. Explicit browser mode
        if preferred == "browser":
            return {
                "ok": True,
                "provider": "browser",
                "use_browser_tts": True,
                "text": spoken,
                "lang": "hi-IN" if DEVANAGARI_RE.search(spoken) or lang.startswith("hi") else "en-GB",
                "rate": speed,
            }

        # 2. Edge neural TTS (natural EN + HI MP3)
        if preferred in ("auto", "edge-tts"):
            try:
                import edge_tts

                digest = hashlib.sha256(f"{voice_id}|{rate_str}|{spoken}".encode("utf-8")).hexdigest()[:20]
                out_file = self.cache_dir / f"{digest}.mp3"
                if not out_file.exists() or out_file.stat().st_size == 0:
                    comm = edge_tts.Communicate(spoken, voice=voice_id, rate=rate_str)
                    await comm.save(str(out_file))
                    self._prune_cache()
                return {
                    "ok": True,
                    "provider": "edge-tts",
                    "voice": voice_id,
                    "rate": rate_str,
                    "audio_url": f"/api/voice/audio/{out_file.name}",
                    "use_browser_tts": False,
                    "text": spoken,
                }
            except Exception as exc:
                edge_err = str(exc)
        else:
            edge_err = ""

        # 3. Termux:API TTS (native Android offline)
        if preferred in ("auto", "termux") and shutil.which("termux-tts-speak"):
            try:
                self.stop()
                tlang = "hi-IN" if DEVANAGARI_RE.search(spoken) or lang.startswith("hi") else "en-US"
                self._active_proc = subprocess.Popen(
                    ["termux-tts-speak", "-l", tlang, "-r", f"{speed:.2f}", spoken],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
                return {"ok": True, "provider": "termux-api", "use_browser_tts": False, "text": spoken}
            except OSError:
                pass

        # 4. espeak / espeak-ng fallback
        espeak_bin = shutil.which("espeak-ng") or shutil.which("espeak")
        if espeak_bin and preferred == "auto":
            try:
                self.stop()
                wpm = str(int(round(160 * speed)))
                self._active_proc = subprocess.Popen(
                    [espeak_bin, "-s", wpm, spoken],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
                return {"ok": True, "provider": "espeak", "use_browser_tts": False, "text": spoken}
            except OSError:
                pass

        # 5. Reliable browser SpeechSynthesis fallback
        return {
            "ok": True,
            "provider": "browser",
            "use_browser_tts": True,
            "text": spoken,
            "lang": "hi-IN" if DEVANAGARI_RE.search(spoken) or lang.startswith("hi") else "en-IN",
            "rate": speed,
            "fallback_note": edge_err[:140] if edge_err else "",
        }


tts_manager = TTSManager()
