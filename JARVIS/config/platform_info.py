"""OS, architecture, Android/Termux, and capability auto-detection."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from typing import Dict, List


def _run_quick(cmd: List[str], timeout: float = 2.0) -> str:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


@dataclass
class PlatformInfo:
    os_name: str
    os_release: str
    architecture: str
    python_version: str
    is_android: bool
    is_termux: bool
    is_linux: bool
    is_windows: bool
    is_macos: bool
    android_version: str
    device_model: str
    termux_api_installed: bool
    termux_api_note: str
    capabilities: Dict[str, Dict[str, object]]

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def _cap(available: bool, provider: str, note: str, alternative: str = "") -> Dict[str, object]:
    return {
        "available": available,
        "provider": provider,
        "note": note,
        "alternative": alternative,
    }


def detect_platform() -> PlatformInfo:
    system = platform.system().lower()
    machine = platform.machine().lower()
    prefix = os.environ.get("PREFIX", "")
    is_termux = (
        "com.termux" in prefix
        or "TERMUX_VERSION" in os.environ
        or os.path.isdir("/data/data/com.termux")
    )
    android_version = ""
    device_model = ""
    is_android = is_termux or "android" in platform.platform().lower() or "ANDROID_ROOT" in os.environ

    if is_android and shutil.which("getprop"):
        android_version = _run_quick(["getprop", "ro.build.version.release"])
        device_model = _run_quick(["getprop", "ro.product.model"])
        if android_version:
            is_android = True

    is_linux = system == "linux" and not is_android
    is_windows = system == "windows"
    is_macos = system == "darwin"

    has = lambda tool: shutil.which(tool) is not None  # noqa: E731

    has_termux_battery = has("termux-battery-status")
    has_termux_tts = has("termux-tts-speak")
    has_termux_stt = has("termux-speech-to-text")
    has_termux_notif = has("termux-notification")
    has_termux_clip_get = has("termux-clipboard-get")
    has_termux_clip_set = has("termux-clipboard-set")
    has_termux_volume = has("termux-volume")
    has_termux_wifi = has("termux-wifi-connectioninfo")
    has_termux_open = has("termux-open")
    has_termux_open_url = has("termux-open-url")
    has_edge_tts = False
    try:
        import importlib.util
        has_edge_tts = importlib.util.find_spec("edge_tts") is not None
    except Exception:
        has_edge_tts = False

    termux_api_installed = any([
        has_termux_battery,
        has_termux_tts,
        has_termux_notif,
        has_termux_clip_get,
        has_termux_volume,
        has_termux_wifi,
    ])
    termux_api_note = (
        "Termux:API commands detected."
        if termux_api_installed
        else (
            "Termux:API package is not installed. Install via 'pkg install termux-api' "
            "plus the Termux:API companion app (from F-Droid / GitHub) for native battery, "
            "Wi-Fi, notifications, volume, and clipboard controls."
            if is_termux
            else ""
        )
    )

    # Capability map with honest OS-aware alternatives
    caps: Dict[str, Dict[str, object]] = {}

    # Battery
    if has_termux_battery:
        caps["battery"] = _cap(True, "termux-api", "Native Android battery telemetry.")
    elif os.path.isdir("/sys/class/power_supply"):
        try:
            entries = os.listdir("/sys/class/power_supply")
            bat_ok = any(e.startswith("BAT") for e in entries)
        except OSError:
            bat_ok = False
        if bat_ok:
            caps["battery"] = _cap(True, "sysfs", "Linux power_supply telemetry.")
        else:
            caps["battery"] = _cap(
                False,
                "browser-fallback",
                "Battery sysfs unavailable or restricted on this device.",
                "Use the browser Battery Status API in the HUD or install termux-api.",
            )
    elif is_windows:
        caps["battery"] = _cap(True, "windows-wmi", "Windows battery info via PowerShell/CIM.")
    else:
        caps["battery"] = _cap(
            False,
            "browser-fallback",
            "Direct OS battery access is unavailable.",
            "HUD uses browser navigator.getBattery() when supported; install Termux:API for backend access.",
        )

    # TTS
    if has_edge_tts:
        caps["tts"] = _cap(
            True,
            "edge-tts",
            "Neural TTS (English & Hindi) available via edge-tts (requires internet).",
            "Falls back to browser SpeechSynthesis or Termux:API/espeak offline.",
        )
    elif has_termux_tts:
        caps["tts"] = _cap(True, "termux-api", "Android TTS via termux-tts-speak.")
    elif has("espeak-ng") or has("espeak"):
        caps["tts"] = _cap(True, "espeak", "Offline TTS via espeak.")
    else:
        caps["tts"] = _cap(
            True,
            "browser",
            "No backend TTS engine found; using browser SpeechSynthesis.",
            "Install edge-tts or espeak-ng for server-side audio.",
        )

    # STT
    if has_termux_stt:
        caps["stt"] = _cap(True, "termux-api", "Android speech recognition via termux-speech-to-text.")
    else:
        caps["stt"] = _cap(
            True,
            "browser",
            "Live voice listening uses browser Web Speech API (Chrome recommended on Android 16).",
            "Optionally install Termux:API or configure a Whisper API key for audio file transcription.",
        )

    # Notifications
    if has_termux_notif:
        caps["notifications"] = _cap(True, "termux-api", "Android system notifications via termux-notification.")
    elif is_linux and has("notify-send"):
        caps["notifications"] = _cap(True, "notify-send", "Desktop notifications via notify-send.")
    elif is_macos and has("osascript"):
        caps["notifications"] = _cap(True, "osascript", "macOS notifications via osascript.")
    else:
        caps["notifications"] = _cap(
            False,
            "browser-fallback",
            "OS notification tool not installed.",
            "HUD uses browser Web Notifications + live WebSocket alert banner; install termux-api for Android tray alerts.",
        )

    # Clipboard
    if has_termux_clip_get and has_termux_clip_set:
        caps["clipboard"] = _cap(True, "termux-api", "Android clipboard read/write (permission required).")
    elif is_linux and (has("xclip") or has("wl-paste")):
        caps["clipboard"] = _cap(True, "xclip/wayland", "Linux clipboard access (permission required).")
    elif is_macos and has("pbpaste"):
        caps["clipboard"] = _cap(True, "pbcopy/pbpaste", "macOS clipboard access (permission required).")
    elif is_windows:
        caps["clipboard"] = _cap(True, "powershell", "Windows clipboard access (permission required).")
    else:
        caps["clipboard"] = _cap(
            False,
            "browser-fallback",
            "Backend clipboard tool not installed.",
            "HUD uses browser Clipboard API (with user permission); install termux-api for backend clipboard.",
        )

    # Volume
    if has_termux_volume:
        caps["volume"] = _cap(True, "termux-api", "Android volume control via termux-volume.")
    elif is_linux and (has("pactl") or has("amixer")):
        caps["volume"] = _cap(True, "pactl/amixer", "Linux audio volume control.")
    elif is_macos and has("osascript"):
        caps["volume"] = _cap(True, "osascript", "macOS volume control.")
    else:
        caps["volume"] = _cap(
            False,
            "unavailable",
            "OS volume control is unavailable on this environment.",
            "Install termux-api (Android) or adjust JARVIS TTS playback volume directly in the HUD.",
        )

    # Wi-Fi / Network info
    if has_termux_wifi:
        caps["wifi"] = _cap(True, "termux-api", "Android Wi-Fi details via termux-wifi-connectioninfo.")
    elif is_linux and has("nmcli"):
        caps["wifi"] = _cap(True, "nmcli", "Linux Wi-Fi info via nmcli.")
    else:
        caps["wifi"] = _cap(
            False,
            "basic-network",
            "Detailed Wi-Fi SSID info requires termux-api / nmcli.",
            "Basic network connectivity and browser Network Info API are active.",
        )

    # Open URL / Apps
    if has_termux_open_url or has_termux_open:
        caps["open_url"] = _cap(True, "termux-open", "Opens URLs/files natively on Android via termux-open-url.")
    elif is_windows or is_macos or (is_linux and has("xdg-open")):
        caps["open_url"] = _cap(True, "os-opener", "Opens URLs/apps using system launcher.")
    else:
        caps["open_url"] = _cap(
            False,
            "browser-fallback",
            "System URL opener unavailable.",
            "HUD opens approved URLs directly in a new browser tab.",
        )

    # Screenshot (explicitly honest on Android!)
    if is_android:
        caps["screenshot"] = _cap(
            False,
            "restricted",
            "Android 16 restricts silent background screenshots by apps without MediaProjection/root.",
            "Use Android hardware screenshot (Power + Volume Down) or quick-settings tile, then attach/upload the image in Files.",
        )
    elif is_linux and (has("scrot") or has("gnome-screenshot") or has("grim")):
        caps["screenshot"] = _cap(True, "desktop-tool", "Linux screenshot capture (permission required).")
    elif is_macos and has("screencapture"):
        caps["screenshot"] = _cap(True, "screencapture", "macOS screenshot capture (permission required).")
    elif is_windows:
        caps["screenshot"] = _cap(True, "windows-gdi", "Windows screenshot capture (permission required).")
    else:
        caps["screenshot"] = _cap(
            False,
            "unavailable",
            "No screenshot utility found.",
            "Install scrot/grim on Linux or capture manually.",
        )

    caps["git"] = _cap(
        has("git"),
        "git" if has("git") else "unavailable",
        "Git CLI available for repository inspection and commits." if has("git") else "Git not installed.",
        "" if has("git") else "Install git via 'pkg install git' or system package manager.",
    )
    caps["ffmpeg"] = _cap(
        has("ffmpeg"),
        "ffmpeg" if has("ffmpeg") else "unavailable",
        "FFmpeg available for media/audio processing." if has("ffmpeg") else "FFmpeg not installed.",
    )

    return PlatformInfo(
        os_name=platform.system(),
        os_release=platform.release(),
        architecture=machine,
        python_version=platform.python_version(),
        is_android=is_android,
        is_termux=is_termux,
        is_linux=is_linux,
        is_windows=is_windows,
        is_macos=is_macos,
        android_version=android_version,
        device_model=device_model,
        termux_api_installed=termux_api_installed,
        termux_api_note=termux_api_note,
        capabilities=caps,
    )
