# J.A.R.V.I.S. — Advanced Personal AI Assistant

A modular, security-first personal AI assistant inspired by Iron Man's JARVIS, engineered primarily in Python with a FastAPI backend and a futuristic responsive web HUD (PWA-ready). Built and verified on **Android 16 ARM64 (Termux)** with graceful compatibility for Linux, macOS, and Windows.

---

## Features

- **Voice Assistant (English & Hindi)**
  - Wake word detection: `"Hey Jarvis"` / `"हे जार्विस"` (customizable)
  - Continuous listening toggle with user-controlled microphone kill-switch
  - Live browser Speech-to-Text (`Web Speech API`) + backend `termux-speech-to-text` & optional Whisper API upload
  - Natural neural Text-to-Speech via `edge-tts` (English UK/US/IN & Hindi voices) with automatic fallback to `termux-tts-speak`, `espeak-ng`, and browser `SpeechSynthesis`
  - **Barge-in interruption**: stops speaking immediately when you start talking or tap Mute/Cut
  - Live readout of what JARVIS hears and says
- **Multi-Provider AI Brain + Offline Engine**
  - Switch providers in **Settings** or `.env`: `offline`, `gemini`, `openai`, `openai_compatible` (Groq / OpenRouter / DeepSeek / LM Studio), `anthropic`, `ollama`
  - Provider-agnostic tool-calling protocol so connected LLMs can safely trigger JARVIS tools
  - Real built-in **Offline Engine** handles greetings, EN/HI intent detection, safe math (`ast`), daily briefing, weather, web search, reminders, to-dos, notes, files, system diagnostics, Git, test runs, and core programming explanations
- **Security & Guardrails**
  - Permission & approval queue for sensitive actions (file delete/overwrite, code edits, terminal commands, clipboard, workflows, screenshots, Git commits)
  - Command allowlist executed strictly with `shell=False` (shell metacharacters and destructive commands blocked)
  - Directory sandbox preventing path traversal and blocking access to `.env` / SSH keys
  - Secrets stored strictly in `.env` / environment variables (masked in UI, never returned in plaintext)
  - Persistent SQLite audit log with automatic secret redaction
  - Global **Emergency Stop** halting processes, TTS, voice listening, scheduler ticks, and pending approvals
- **Personal Assistant**
  - Reminders (with `none`/`daily`/`weekly` recurrence & background scheduler alerts)
  - To-Do lists with priorities
  - Searchable Notes
  - Calendar events with `.ics` import/export and Google Calendar quick-add links
  - Daily Briefing aggregator
  - Live Weather (**keyless Open-Meteo** out of the box, or optional `OPENWEATHER_API_KEY`)
  - Live Web Search (DuckDuckGo HTML + Instant Answer API)
- **Files, Automation & Device Control**
  - Sandboxed file browser, reader/summarizer (TXT/MD/code/**PDF** via `pypdf`), creator, move/rename, delete (approval), folder organizer (preview + approval)
  - Approved app/URL launcher, notifications, clipboard, volume, screenshot (with honest OS capability checks & alternatives)
  - Repeatable multi-step Workflow engine with interval/daily scheduling
- **Developer Mode**
  - Project scaffolder (`python-cli`, `fastapi-api`, `web-app`, `android-kivy-app`)
  - Code workbench with Python AST syntax diagnostics & unified-diff edit approval
  - Git integration (`status`, `log`, `diff`, approval-gated `commit`) & `pytest` runner
- **Futuristic Command Center UI**
  - Animated canvas Arc Reactor core + live radial audio waveform
  - 4 themes: `Arc Cyan`, `Stark Gold`, `Shield Emerald`, `Stealth Blue`
  - Installable PWA (`manifest.json` + `sw.js`) with zero external CDN dependencies

---

## Project Structure

```
JARVIS/
├── main.py              # FastAPI server, WebSocket hub, CLI & check modes
├── start.sh             # Launcher script for Termux / Linux / macOS
├── requirements.txt     # Python dependencies (Python 3.10–3.14, ARM64 friendly)
├── .env.example         # Secret & environment template
├── config/              # Settings store & OS/Termux capability detection
├── database/            # SQLite schema & FUSE-safe thread-safe wrapper
├── memory/              # Persistent user-approved memories & conversations
├── security/            # Command allowlist, path sandbox, approvals, audit log
├── brain/               # Multi-provider LLM adapters, offline engine, tool protocol
├── voice/               # Neural EN/HI TTS & STT / wake-word helpers
├── tools/               # Sysinfo, files/PDF, web/weather, personal, developer
├── automation/          # Allowlisted command runner, device controls, workflows, scheduler
├── interface/           # Responsive futuristic HUD (HTML/CSS/JS/PWA)
└── tests/               # Automated pytest suite
```

---

## Quick Start (Android 16 + Termux)

1. Navigate to the `JARVIS` folder:
   ```bash
   cd /data/data/com.termux/files/home/storage/shared/ja4vis/JARVIS
   ```
2. Check environment and dependencies:
   ```bash
   python3 -m pip install -r requirements.txt
   python3 main.py --mode check
   ```
3. Launch the HUD server (no execute bit needed on Android shared storage):
   ```bash
   bash start.sh
   ```
   Or skip auto-opening the browser:
   ```bash
   JARVIS_NO_OPEN=1 bash start.sh
   ```
   Then open **http://127.0.0.1:8765** in Chrome (recommended for Web Speech API voice input and PWA install).

### Other Modes
- Terminal CLI mode: `bash start.sh cli` (or `python3 main.py --mode cli`)
- Capability check JSON: `python3 main.py --mode check`

---

## Optional External APIs & Termux:API

JARVIS works immediately in **Offline Engine** mode with keyless **Open-Meteo** weather, **DuckDuckGo** search, **edge-tts** voices, and **browser Web Speech API**.

To unlock additional capabilities:
1. **LLM Providers** — Configure inside **Settings → API Keys** (saved only to `.env` with `0600` permissions) or edit `.env`:
   - `GEMINI_API_KEY` (Google AI Studio)
   - `OPENAI_API_KEY` (OpenAI Platform)
   - `OPENAI_COMPAT_API_KEY` + `OPENAI_COMPAT_BASE_URL` (Groq, OpenRouter, DeepSeek, etc.)
   - `ANTHROPIC_API_KEY` (Anthropic Console)
   - Local `OLLAMA_BASE_URL` (no key needed)
2. **Optional Weather Key** — `OPENWEATHER_API_KEY` (otherwise Open-Meteo is used automatically).
3. **Optional Whisper STT** — `WHISPER_API_KEY` (otherwise live browser Web Speech API works with zero key).
4. **Native Android Telemetry (Termux:API)** — On Android 16, `/sys/class/power_supply` is restricted by Android security. For backend battery, Wi-Fi SSID, volume, clipboard, notifications, and native `termux-speech-to-text`:
   - Run `pkg install termux-api`
   - Install the matching **Termux:API** companion app (from F-Droid / GitHub) and grant its permissions.
   - *Note:* Silent background screenshots remain blocked by Android 16 security without MediaProjection/root; use hardware **Power + Volume Down**.

---

## Running Automated Tests

```bash
python3 -m pytest -v
```

---

## Security Notes

- Default bind address is `127.0.0.1:8765` (localhost only). If you expose JARVIS on a LAN (`JARVIS_HOST=0.0.0.0`), set `JARVIS_API_TOKEN` in `.env` so all `/api/*` endpoints require `Authorization: Bearer <token>`.
- Never commit `.env` or `database/jarvis.db`.
- Destructive commands (`rm`, `dd`, `sudo`, `git push --force`, shell pipes/chaining) are strictly blocked.
