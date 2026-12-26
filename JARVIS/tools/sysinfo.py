"""OS-aware system information, memory, disk, battery, and network telemetry."""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any, Dict

from config.platform_info import PlatformInfo, detect_platform
from config.settings import BASE_DIR


def _read_proc_meminfo() -> Dict[str, Any]:
    mem_path = Path("/proc/meminfo")
    if not mem_path.exists():
        return {"available": False, "note": "Memory telemetry unavailable without psutil on this OS."}
    data: Dict[str, int] = {}
    try:
        for line in mem_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val_parts = parts[1].strip().split()
                if val_parts and val_parts[0].isdigit():
                    data[parts[0].strip()] = int(val_parts[0])  # kB
        total_kb = data.get("MemTotal", 0)
        avail_kb = data.get("MemAvailable", data.get("MemFree", 0))
        used_kb = max(0, total_kb - avail_kb)
        pct = round((used_kb / total_kb) * 100, 1) if total_kb else 0.0
        return {
            "available": True,
            "total_gb": round(total_kb / (1024 * 1024), 2),
            "used_gb": round(used_kb / (1024 * 1024), 2),
            "free_gb": round(avail_kb / (1024 * 1024), 2),
            "percent": pct,
        }
    except OSError as exc:
        return {"available": False, "note": str(exc)}


def _read_uptime() -> str:
    up_path = Path("/proc/uptime")
    if not up_path.exists():
        return "N/A"
    try:
        secs = int(float(up_path.read_text(encoding="utf-8").split()[0]))
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins, _ = divmod(rem, 60)
        if days:
            return f"{days}d {hours}h {mins}m"
        return f"{hours}h {mins}m"
    except Exception:
        return "N/A"


def _read_battery(info: PlatformInfo) -> Dict[str, Any]:
    if shutil.which("termux-battery-status"):
        try:
            proc = subprocess.run(
                ["termux-battery-status"],
                capture_output=True,
                text=True,
                timeout=4.0,
                shell=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                b = json.loads(proc.stdout)
                return {
                    "available": True,
                    "source": "termux-api",
                    "percentage": b.get("percentage"),
                    "status": b.get("status", "UNKNOWN"),
                    "plugged": b.get("plugged", ""),
                    "temperature_c": b.get("temperature"),
                }
        except Exception as exc:
            return {"available": False, "source": "termux-api", "note": f"termux-battery-status failed: {exc}"}

    # Linux sysfs fallback
    ps_dir = Path("/sys/class/power_supply")
    try:
        if ps_dir.is_dir():
            for entry in sorted(ps_dir.iterdir()):
                if entry.name.upper().startswith("BAT"):
                    cap_f = entry / "capacity"
                    stat_f = entry / "status"
                    if cap_f.exists():
                        return {
                            "available": True,
                            "source": "sysfs",
                            "percentage": int(cap_f.read_text(encoding="utf-8").strip()),
                            "status": stat_f.read_text(encoding="utf-8").strip() if stat_f.exists() else "UNKNOWN",
                        }
    except OSError:
        pass

    return {
        "available": False,
        "source": "browser-fallback",
        "percentage": None,
        "status": "unknown",
        "note": (
            "Android restricts /sys/class/power_supply. Browser Battery API is used in HUD; "
            "install 'pkg install termux-api' + Termux:API app for backend readings."
            if info.is_android
            else "Battery sensor unavailable on this system."
        ),
    }


def _read_network() -> Dict[str, Any]:
    online = False
    local_ip = "127.0.0.1"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(1.2)
        sock.connect(("8.8.8.8", 53))
        local_ip = sock.getsockname()[0]
        sock.close()
        online = True
    except OSError:
        online = False

    wifi: Dict[str, Any] = {"available": False, "note": "Install termux-api or nmcli for SSID/signal details."}
    if shutil.which("termux-wifi-connectioninfo"):
        try:
            proc = subprocess.run(
                ["termux-wifi-connectioninfo"],
                capture_output=True,
                text=True,
                timeout=4.0,
                shell=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                w = json.loads(proc.stdout)
                wifi = {
                    "available": True,
                    "source": "termux-api",
                    "ssid": w.get("ssid", ""),
                    "rssi": w.get("rssi"),
                    "link_speed_mbps": w.get("link_speed_mbps"),
                    "ip": w.get("ip", local_ip),
                }
        except Exception as exc:
            wifi = {"available": False, "note": str(exc)}
    elif shutil.which("nmcli"):
        try:
            proc = subprocess.run(
                ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi"],
                capture_output=True,
                text=True,
                timeout=3.0,
                shell=False,
            )
            for line in proc.stdout.splitlines():
                if line.startswith("yes:"):
                    parts = line.split(":")
                    wifi = {
                        "available": True,
                        "source": "nmcli",
                        "ssid": parts[1] if len(parts) > 1 else "",
                        "signal": parts[2] if len(parts) > 2 else "",
                    }
                    break
        except Exception:
            pass

    return {
        "status": "online" if online else "offline",
        "online": online,
        "local_ip": local_ip,
        "wifi": wifi,
        "wifi_note": wifi.get("ssid") or wifi.get("note", ""),
    }


def get_system_info(info: PlatformInfo | None = None) -> Dict[str, Any]:
    p = info or detect_platform()
    usage = shutil.disk_usage(str(BASE_DIR))
    disk = {
        "total_gb": round(usage.total / (1024 ** 3), 2),
        "used_gb": round(usage.used / (1024 ** 3), 2),
        "free_gb": round(usage.free / (1024 ** 3), 2),
        "percent": round((usage.used / usage.total) * 100, 1) if usage.total else 0.0,
    }
    cpu_load = None
    try:
        cpu_load = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        pass

    device_label = (
        f"Android {p.android_version} · {p.device_model}".strip(" ·")
        if p.is_android
        else f"{platform.system()} {platform.release()}"
    )
    return {
        "os": p.os_name,
        "release": p.os_release,
        "architecture": p.architecture,
        "python_version": p.python_version,
        "device_label": device_label,
        "is_android": p.is_android,
        "is_termux": p.is_termux,
        "cpu_count": os.cpu_count() or 1,
        "load_avg": cpu_load,
        "uptime": _read_uptime(),
        "memory": _read_proc_meminfo(),
        "disk": disk,
        "battery": _read_battery(p),
        "network": _read_network(),
        "capabilities": p.capabilities,
        "termux_api_installed": p.termux_api_installed,
        "termux_api_note": p.termux_api_note,
    }
