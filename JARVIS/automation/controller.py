"""OS-aware device automation: URLs, apps, notifications, clipboard, volume, screenshots."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from typing import Any, Dict, List

from config.platform_info import PlatformInfo, detect_platform
from config.settings import CACHE_DIR, SettingsManager, settings_manager
from security.audit import AuditLogger, audit_logger
from security.guard import SecurityGuard, security_guard
from tools.web import validate_http_url

# Approved Android / Desktop quick app launch targets (never arbitrary shell execution)
APPROVED_APPS: Dict[str, Dict[str, str]] = {
    "youtube": {"label": "YouTube", "url": "https://www.youtube.com"},
    "github": {"label": "GitHub", "url": "https://github.com"},
    "google": {"label": "Google", "url": "https://www.google.com"},
    "gmail": {"label": "Gmail", "url": "https://mail.google.com"},
    "maps": {"label": "Google Maps", "url": "https://maps.google.com"},
    "calendar": {"label": "Google Calendar", "url": "https://calendar.google.com"},
    "stackoverflow": {"label": "Stack Overflow", "url": "https://stackoverflow.com"},
    "wikipedia": {"label": "Wikipedia", "url": "https://www.wikipedia.org"},
    "settings": {"label": "Android Settings", "android_intent": "android.settings.SETTINGS"},
    "camera": {"label": "Camera", "android_intent": "android.media.action.IMAGE_CAPTURE"},
    "calculator": {"label": "Calculator", "desktop_cmd": "calc"},
}


class DeviceController:
    """Safely bridges JARVIS to device features with honest OS fallbacks."""

    def __init__(
        self,
        guard: SecurityGuard = security_guard,
        settings: SettingsManager = settings_manager,
        audit: AuditLogger = audit_logger,
        platform_info: PlatformInfo | None = None,
    ):
        self.guard = guard
        self.settings = settings
        self.audit = audit
        self.platform_info = platform_info or detect_platform()
        self.guard.register_handler("clipboard_read", lambda _p: self._exec_clipboard_read())
        self.guard.register_handler("clipboard_write", self._exec_clipboard_write)
        self.guard.register_handler("screenshot", lambda _p: self._exec_screenshot())
        self.guard.register_handler("open_url", self._exec_open_url)

    def list_apps(self) -> List[Dict[str, str]]:
        return [{"id": k, "label": v["label"], "url": v.get("url", "")} for k, v in APPROVED_APPS.items()]

    def open_url(self, url: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        safe_url = validate_http_url(url)
        if self.settings.get("permissions", "require_approval_app_launch", False):
            appr = self.guard.create_approval(
                category="automation",
                action="open_url",
                description=f"Open URL: {safe_url}",
                payload={"url": safe_url},
                risk="low",
            )
            return {"approval_required": True, "approval_id": appr["id"], "url": safe_url, "approval": appr}
        return self._exec_open_url({"url": safe_url})

    def _exec_open_url(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        safe_url = validate_http_url(payload["url"])
        method = "browser-tab"
        launched_native = False
        if shutil.which("termux-open-url"):
            try:
                subprocess.Popen(
                    ["termux-open-url", safe_url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
                method = "termux-open-url"
                launched_native = True
            except OSError:
                pass
        elif self.platform_info.is_linux and shutil.which("xdg-open"):
            try:
                subprocess.Popen(["xdg-open", safe_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
                method = "xdg-open"
                launched_native = True
            except OSError:
                pass
        elif self.platform_info.is_macos and shutil.which("open"):
            try:
                subprocess.Popen(["open", safe_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
                method = "open"
                launched_native = True
            except OSError:
                pass
        self.audit.log("automation", "open_url", "ok", details={"url": safe_url, "method": method})
        return {"ok": True, "url": safe_url, "method": method, "launched_native": launched_native}

    def launch_app(self, app_id: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        key = (app_id or "").strip().lower()
        app = APPROVED_APPS.get(key)
        if not app:
            return {"error": f"App '{app_id}' is not in the approved launcher list."}
        if app.get("url"):
            res = self.open_url(app["url"])
            res["app"] = app["label"]
            return res
        if app.get("android_intent") and self.platform_info.is_termux and shutil.which("termux-am"):
            try:
                proc = subprocess.run(
                    ["termux-am", "start", "-a", app["android_intent"]],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    shell=False,
                )
                ok = proc.returncode == 0
                self.audit.log("automation", "launch_app", "ok" if ok else "failed", details={"app": key})
                return {
                    "ok": ok,
                    "app": app["label"],
                    "method": "termux-am",
                    "output": (proc.stdout or proc.stderr).strip(),
                }
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {
            "ok": False,
            "error": f"'{app['label']}' native launch is not supported on this device/environment.",
            "alternative": "Launch it directly from your device app drawer.",
        }

    def send_notification(self, title: str, content: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        t = (title or "JARVIS").strip()[:80]
        c = (content or "").strip()[:300]
        if shutil.which("termux-notification"):
            try:
                subprocess.run(
                    ["termux-notification", "--title", t, "--content", c, "--id", "jarvis-alert"],
                    capture_output=True,
                    timeout=5.0,
                    shell=False,
                )
                self.audit.log("automation", "notification", "ok", details={"title": t, "provider": "termux-api"})
                return {"ok": True, "provider": "termux-api", "title": t, "content": c}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        if self.platform_info.is_linux and shutil.which("notify-send"):
            try:
                subprocess.run(["notify-send", t, c], timeout=4.0, shell=False)
                return {"ok": True, "provider": "notify-send", "title": t, "content": c}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        if self.platform_info.is_macos and shutil.which("osascript"):
            safe_t = t.replace('"', "'")
            safe_c = c.replace('"', "'")
            try:
                subprocess.run(
                    ["osascript", "-e", f'display notification "{safe_c}" with title "{safe_t}"'],
                    timeout=4.0,
                    shell=False,
                )
                return {"ok": True, "provider": "osascript", "title": t, "content": c}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "provider": "browser-fallback",
            "title": t,
            "content": c,
            "note": "No OS notification tool installed; delivered to HUD browser notification/banner.",
        }

    def set_volume(self, stream: str = "music", level: int = 8) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        lvl = max(0, min(15, int(level)))
        if shutil.which("termux-volume"):
            valid_streams = {"music", "alarm", "call", "notification", "ring", "system"}
            st = stream if stream in valid_streams else "music"
            proc = subprocess.run(["termux-volume", st, str(lvl)], capture_output=True, text=True, timeout=5.0, shell=False)
            self.audit.log("automation", "volume", "ok" if proc.returncode == 0 else "failed", details={"stream": st, "level": lvl})
            return {"ok": proc.returncode == 0, "provider": "termux-api", "stream": st, "level": lvl}
        if self.platform_info.is_linux and shutil.which("pactl"):
            pct = int(round((lvl / 15) * 100))
            proc = subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], capture_output=True, timeout=4.0, shell=False)
            return {"ok": proc.returncode == 0, "provider": "pactl", "percent": pct}
        return {
            "ok": False,
            "unsupported": True,
            "error": "OS volume control is unavailable on this device.",
            "alternative": "Install 'pkg install termux-api' + Termux:API app on Android, or use hardware volume keys / HUD audio slider.",
        }

    def request_clipboard_read(self) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        if self.settings.get("permissions", "require_approval_clipboard", True):
            appr = self.guard.create_approval(
                category="automation",
                action="clipboard_read",
                description="Read current device clipboard contents",
                payload={},
                risk="medium",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_clipboard_read()

    def _exec_clipboard_read(self) -> Dict[str, Any]:
        if shutil.which("termux-clipboard-get"):
            proc = subprocess.run(["termux-clipboard-get"], capture_output=True, text=True, timeout=4.0, shell=False)
            return {"ok": proc.returncode == 0, "provider": "termux-api", "text": proc.stdout[:4000]}
        if shutil.which("wl-paste"):
            proc = subprocess.run(["wl-paste"], capture_output=True, text=True, timeout=4.0, shell=False)
            return {"ok": proc.returncode == 0, "provider": "wayland", "text": proc.stdout[:4000]}
        if shutil.which("xclip"):
            proc = subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True, timeout=4.0, shell=False)
            return {"ok": proc.returncode == 0, "provider": "xclip", "text": proc.stdout[:4000]}
        if shutil.which("pbpaste"):
            proc = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=4.0, shell=False)
            return {"ok": proc.returncode == 0, "provider": "pbpaste", "text": proc.stdout[:4000]}
        return {
            "ok": False,
            "provider": "browser-fallback",
            "error": "Backend clipboard tool unavailable. Use the HUD browser clipboard button or install termux-api.",
        }

    def request_clipboard_write(self, text: str) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        if self.settings.get("permissions", "require_approval_clipboard", True):
            appr = self.guard.create_approval(
                category="automation",
                action="clipboard_write",
                description=f"Write {len(text)} chars to device clipboard",
                payload={"text": text[:4000]},
                risk="medium",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_clipboard_write({"text": text[:4000]})

    def _exec_clipboard_write(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        text = str(payload.get("text", ""))
        for cmd in (
            ["termux-clipboard-set"],
            ["wl-copy"],
            ["xclip", "-selection", "clipboard"],
            ["pbcopy"],
        ):
            if shutil.which(cmd[0]):
                proc = subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=4.0, shell=False)
                return {"ok": proc.returncode == 0, "provider": cmd[0]}
        return {
            "ok": False,
            "provider": "browser-fallback",
            "error": "Backend clipboard write unavailable. Use browser Copy in HUD or install termux-api.",
        }

    def request_screenshot(self) -> Dict[str, Any]:
        self.guard.assert_not_stopped()
        if self.platform_info.is_android:
            return {
                "ok": False,
                "unsupported": True,
                "error": "Android 16 blocks silent background screenshots without explicit system MediaProjection or root.",
                "alternative": "Press Power + Volume Down to capture manually.",
            }
        if self.settings.get("permissions", "require_approval_screenshot", True):
            appr = self.guard.create_approval(
                category="automation",
                action="screenshot",
                description="Capture desktop screenshot to JARVIS/cache/",
                payload={},
                risk="high",
            )
            return {"approval_required": True, "approval_id": appr["id"], "approval": appr}
        return self._exec_screenshot()

    def _exec_screenshot(self) -> Dict[str, Any]:
        shots_dir = CACHE_DIR / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        out_path = shots_dir / f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        for tool, args in (
            ("scrot", ["scrot", str(out_path)]),
            ("grim", ["grim", str(out_path)]),
            ("gnome-screenshot", ["gnome-screenshot", "-f", str(out_path)]),
            ("screencapture", ["screencapture", "-x", str(out_path)]),
        ):
            if shutil.which(tool):
                proc = subprocess.run(args, capture_output=True, text=True, timeout=10.0, shell=False)
                self.audit.log("automation", "screenshot", "ok" if proc.returncode == 0 else "failed", risk="high", details={"path": str(out_path)})
                return {"ok": proc.returncode == 0, "path": str(out_path), "provider": tool}
        return {"ok": False, "unsupported": True, "error": "No supported screenshot tool installed."}


device_controller = DeviceController()
