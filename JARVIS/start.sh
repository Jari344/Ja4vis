#!/usr/bin/env bash
# JARVIS AI — Smart Launcher (Android Termux / Linux / macOS)
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

HOST="${JARVIS_HOST:-127.0.0.1}"
PORT="${JARVIS_PORT:-8765}"
MODE="${1:-server}"

echo "=========================================="
echo "  J.A.R.V.I.S. Personal AI Command Center"
echo "=========================================="

# Find python3
if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[ERROR] Python 3 not found. On Termux run: pkg install python"
  exit 1
fi

# Create .env from template if missing
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  chmod 600 .env 2>/dev/null || true
  echo "[INFO] Created .env from .env.example (edit or configure via Settings UI)."
fi

# Optional dependency check
if ! "$PY" -c "import fastapi, uvicorn, httpx, bs4, pypdf, dotenv" >/dev/null 2>&1; then
  echo "[INFO] Installing missing Python dependencies from requirements.txt..."
  "$PY" -m pip install -r requirements.txt
fi

# Optionally print Termux:API tip once
if [ -d "/data/data/com.termux" ] && ! command -v termux-battery-status >/dev/null 2>&1; then
  echo "[TIP] Termux:API not detected. Browser HUD handles voice/battery/clipboard."
  echo "      For native Android battery/Wi-Fi/volume/notifications run: pkg install termux-api"
fi

# Keep Termux awake if available (best-effort)
if command -v termux-wake-lock >/dev/null 2>&1 && [ "$MODE" = "server" ]; then
  termux-wake-lock 2>/dev/null || true
fi

if [ "$MODE" = "server" ]; then
  echo "[INFO] Launching HUD at http://${HOST}:${PORT}"
  if command -v termux-open-url >/dev/null 2>&1 && [ "${JARVIS_NO_OPEN:-0}" != "1" ]; then
    (sleep 2 && termux-open-url "http://${HOST}:${PORT}" >/dev/null 2>&1) &
  fi
fi

exec "$PY" main.py --mode "$MODE" --host "$HOST" --port "$PORT"
