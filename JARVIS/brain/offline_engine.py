"""Real offline intent router, math evaluator, programming helper, and EN/HI assistant.

Executes real JARVIS tools even without an external LLM API key.
"""

from __future__ import annotations

import ast
import operator
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from brain.tool_protocol import ToolRegistry

# Safe math operators (never uses eval())
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
HINGLISH_MARKERS = {
    "namaste", "kya", "kaise", "hai", "hain", "mera", "meri", "yaad", "dila",
    "mausam", "samay", "tarikh", "batao", "kholo", "banao", "dikhao", "shukriya",
    "dhanyavad", "aaj", "kal", "kaam", "hindi", "rakho",
}

PROGRAMMING_GUIDE: Dict[str, str] = {
    "recursion": (
        "**Recursion** is a function calling itself on a smaller sub-problem until it reaches a **base case**.\n"
        "```python\ndef factorial(n: int) -> int:\n    if n <= 1:\n        return 1\n    return n * factorial(n - 1)\n```\n"
        "Always verify the base case terminates, and watch Python's recursion limit (~1000)."
    ),
    "async": (
        "**async/await** lets Python handle I/O-bound work concurrently on one thread using an event loop.\n"
        "```python\nimport asyncio\n\nasync def fetch_all():\n    return await asyncio.gather(task_a(), task_b())\n```\n"
        "Use `async def` with `httpx.AsyncClient` or `aiohttp` — avoid blocking calls like `time.sleep` inside coroutines."
    ),
    "oop": (
        "**Object-Oriented Programming (OOP)** groups data and behavior into classes.\n"
        "Four pillars: **Encapsulation**, **Abstraction**, **Inheritance**, and **Polymorphism**."
    ),
    "rest api": (
        "**REST API** uses HTTP verbs over resource URLs:\n"
        "- `GET` read, `POST` create, `PUT/PATCH` update, `DELETE` remove.\n"
        "FastAPI automatically validates inputs and serves interactive OpenAPI docs at `/docs`."
    ),
    "decorator": (
        "A **decorator** wraps a function to extend its behavior without modifying its body.\n"
        "```python\ndef log_call(fn):\n    def wrapper(*args, **kwargs):\n        print('Calling', fn.__name__)\n        return fn(*args, **kwargs)\n    return wrapper\n```"
    ),
    "git": (
        "Essential **Git** workflow:\n"
        "- `git status` inspect changes\n"
        "- `git add <file>` stage\n"
        "- `git commit -m 'msg'` snapshot\n"
        "- `git diff` review edits\n"
        "- `git log --oneline -n 10` history"
    ),
    "sql": (
        "**SQL** manages relational data: `SELECT`, `INSERT`, `UPDATE`, `DELETE`.\n"
        "Always use **parameterized queries** (`WHERE id = ?`) to prevent SQL injection."
    ),
    "fastapi": (
        "**FastAPI** is a fast Python web framework built on Starlette + Pydantic.\n"
        "```python\nfrom fastapi import FastAPI\napp = FastAPI()\n\n@app.get('/ping')\nasync def ping():\n    return {'ok': True}\n```"
    ),
}

QUICK_SITES: Dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
    "wikipedia": "https://www.wikipedia.org",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "reddit": "https://www.reddit.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
}


def detect_language(text: str, preferred: str = "en-IN") -> str:
    if DEVANAGARI_RE.search(text or ""):
        return "hi"
    words = set(re.findall(r"[a-zA-Z]+", (text or "").lower()))
    if len(words & HINGLISH_MARKERS) >= 2:
        return "hi"
    if preferred.lower().startswith("hi") and len(words) < 3:
        return "hi"
    return "en"


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large.")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_eval_node(node.operand)))
    raise ValueError("Unsupported expression.")


def safe_calculate(expr: str) -> Optional[str]:
    cleaned = expr.strip().replace("×", "*").replace("÷", "/").replace("^", "**")
    if not re.fullmatch(r"[\d\s+\-*/().%]+", cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
        val = _eval_node(tree)
        if abs(val - round(val)) < 1e-12:
            return str(int(round(val)))
        return f"{val:.6g}"
    except Exception:
        return None


def _parse_relative_due(text: str) -> Tuple[str, str]:
    """Extract due ISO timestamp + clean title from English/Hindi reminder text."""
    now = datetime.now().astimezone()
    low = text.lower()
    # "in 15 minutes", "in 2 hours", "10 minute baad"
    m = re.search(r"(?:in\s+)?(\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs|second|seconds|sec|day|days)(?:\s+(?:baad|later))?", low)
    if m:
        amt = int(m.group(1))
        unit = m.group(2)
        if unit.startswith("sec"):
            due = now + timedelta(seconds=amt)
        elif unit.startswith("min"):
            due = now + timedelta(minutes=amt)
        elif unit.startswith(("hour", "hr")):
            due = now + timedelta(hours=amt)
        else:
            due = now + timedelta(days=amt)
        title = re.sub(m.re.pattern, "", text, count=1, flags=re.I)
        title = re.sub(r"\b(remind me to|remind me|reminder|set reminder|yaad dila|mujhe)\b", "", title, flags=re.I)
        title = re.sub(r"^\s*(to|for|about|ki)\s+", "", title, flags=re.I).strip(" :,-.")
        return due.isoformat(timespec="seconds"), (title or "Scheduled reminder")

    # "at 18:30" or "at 7 pm"
    mt = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
    if mt:
        hour = int(mt.group(1))
        minute = int(mt.group(2) or 0)
        ampm = mt.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        due = now.replace(hour=min(23, hour), minute=min(59, minute), second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        title = re.sub(mt.re.pattern, "", text, count=1, flags=re.I)
        title = re.sub(r"\b(remind me to|remind me|reminder|set reminder)\b", "", title, flags=re.I)
        title = title.strip(" :,-.")
        return due.isoformat(timespec="seconds"), (title or "Scheduled reminder")

    due = now + timedelta(hours=1)
    title = re.sub(r"\b(remind me to|remind me|reminder|set reminder|yaad dila|mujhe)\b", "", text, flags=re.I)
    title = re.sub(r"^\s*(to|for|about|ki)\s+", "", title, flags=re.I).strip(" :,-.")
    return due.isoformat(timespec="seconds"), (title or "Reminder")


async def run_offline_engine(
    user_text: str,
    tools: ToolRegistry,
    user_title: str = "Sir",
    lang: str = "en",
) -> Dict[str, Any]:
    """Process a message locally using real JARVIS tools and deterministic reasoning."""
    text = (user_text or "").strip()
    low = text.lower()
    actions: List[Dict[str, Any]] = []

    def _hi() -> bool:
        return lang == "hi"

    # 1. Greetings (English & Hindi/Devanagari)
    if (
        re.fullmatch(r"(hi|hello|hey|hey jarvis|jarvis|good morning|good afternoon|good evening|namaste|namaskar|salam)[!.? ]*", low)
        or re.fullmatch(r"(नमस्ते|नमस्कार|हैलो|हेलो|हाय|सलाम|हे जार्विस|जार्विस)[।!.? ]*", text)
    ):
        if _hi():
            return {
                "reply": f"नमस्ते {user_title}। JARVIS ऑनलाइन है और तैयार है। आप आवाज़ या टेक्स्ट से कोई भी कमांड दे सकते हैं — जैसे दैनिक ब्रीफिंग, मौसम, रिमाइंडर, टू-डू, फ़ाइलें या कोडिंग सहायता।",
                "actions": actions,
            }
        return {
            "reply": (
                f"At your service, {user_title}. All local JARVIS subsystems are online. "
                "I can manage reminders, to-dos, notes, files, weather, web search, system diagnostics, "
                "and developer workflows. What shall we tackle first?"
            ),
            "actions": actions,
        }

    # 2. Thanks / bye
    if re.search(r"\b(thank you|thanks|shukriya|dhanyavad)\b", low) or any(w in text for w in ("धन्यवाद", "शुक्रिया")):
        msg = f"आपका स्वागत है, {user_title}। हमेशा सेवा में।" if _hi() else f"Always a pleasure, {user_title}."
        return {"reply": msg, "actions": actions}

    # 3. Identity / help
    if re.search(r"\b(who are you|what can you do|help|capabilities|tum kaun ho|kya kar sakte ho)\b", low) or any(w in text for w in ("कौन हो", "क्या कर सकते")):
        if _hi():
            return {
                "reply": (
                    f"मैं JARVIS हूँ, आपका पर्सनल AI असिस्टेंट, {user_title}। मैं रिमाइंडर, टू-डू, नोट्स, "
                    "मौसम, वेब सर्च, फ़ाइल मैनेजमेंट, सिस्टम जानकारी, Git और कोडिंग में मदद कर सकता हूँ। "
                    "पूरी AI बातचीत के लिए Settings में Gemini, OpenAI, Anthropic या Ollama जोड़ें।"
                ),
                "actions": actions,
            }
        return {
            "reply": (
                "I am JARVIS — your personal AI command assistant. In **Offline Engine** mode I can execute:\n"
                "- **Personal**: daily briefing, reminders, to-dos, notes, calendar\n"
                "- **Info**: weather, web search, time/date, calculator, system & battery telemetry\n"
                "- **Files & Automation**: list/summarize/organize files, open websites/apps, run workflows\n"
                "- **Developer**: git status/log, run tests, scaffold projects, Python/JS/FastAPI guidance\n\n"
                "Connect **Gemini, OpenAI, Groq/OpenRouter, Anthropic, or Ollama** in **Settings** for full open-ended LLM reasoning."
            ),
            "actions": actions,
        }

    # 4. Time & Date
    if re.search(r"\b(what time|current time|time is it|samay|date today|today's date|what day|tarikh)\b", low) or any(w in text for w in ("समय", "तारीख", "आज का दिन")):
        now = datetime.now().astimezone()
        if _hi():
            return {"reply": f"अभी समय है **{now.strftime('%I:%M %p')}**, तारीख **{now.strftime('%d %B %Y')} ({now.strftime('%A')})**।", "actions": actions}
        return {"reply": f"It is currently **{now.strftime('%I:%M %p')}** on **{now.strftime('%A, %d %B %Y')}**, {user_title}.", "actions": actions}

    # 5. Calculator
    calc_match = re.match(r"^(?:calc(?:ulate)?|compute|what is|solve)\s+([\d\s+\-*/().%^×÷]+)\??$", low)
    if calc_match or re.fullmatch(r"[\d\s]+([+\-*/^×÷][\d\s().]+)+", low):
        expr = calc_match.group(1) if calc_match else low
        val = safe_calculate(expr)
        if val is not None:
            return {"reply": f"`{expr.strip()}` = **{val}**", "actions": actions}

    # 6. Daily Briefing
    if re.search(r"\b(daily briefing|morning briefing|briefing|aaj ka plan|brief me)\b", low) and tools.has("daily_briefing"):
        res = await tools.execute("daily_briefing", {})
        actions.append({"tool": "daily_briefing", "result": res})
        return {"reply": res.get("summary_text", str(res)), "actions": actions}

    # 7. System / Battery / Network
    if re.search(r"\b(system info|system status|device status|battery|ram|memory usage|storage|disk|cpu|wifi|network|diagnostics)\b", low) and tools.has("system_info"):
        res = await tools.execute("system_info", {})
        actions.append({"tool": "system_info", "result": res})
        mem = res.get("memory", {})
        disk = res.get("disk", {})
        bat = res.get("battery", {})
        net = res.get("network", {})
        bat_line = (
            f"{bat.get('percentage')}% ({bat.get('status', '')})"
            if bat.get("available") and bat.get("percentage") is not None
            else bat.get("note", "Unavailable on backend (check top HUD browser gauge)")
        )
        reply = (
            f"**System Diagnostics — {res.get('device_label', res.get('os'))}**\n"
            f"- OS / Arch: `{res.get('os')} {res.get('release')}` ({res.get('architecture')})\n"
            f"- RAM: **{mem.get('used_gb', '?')} / {mem.get('total_gb', '?')} GB** ({mem.get('percent', '?')}%)\n"
            f"- Storage: **{disk.get('free_gb', '?')} GB free** of {disk.get('total_gb', '?')} GB\n"
            f"- Battery: {bat_line}\n"
            f"- Network: {net.get('status', 'unknown')} ({net.get('wifi_note', '')})"
        )
        return {"reply": reply, "actions": actions}

    # 8. Weather
    if (re.search(r"\b(weather|forecast|temperature|mausam|barish|garmi)\b", low) or any(w in text for w in ("मौसम", "तापमान", "बारिश"))) and tools.has("get_weather"):
        city = ""
        cm = re.search(r"\b(?:in|at|for|of)\s+([A-Za-z\s]{2,40})", text, re.I)
        if cm:
            city = cm.group(1).strip(" ?.!")
        res = await tools.execute("get_weather", {"city": city})
        actions.append({"tool": "get_weather", "result": res})
        if res.get("error"):
            return {"reply": f"Weather lookup failed: {res['error']}", "actions": actions}
        return {
            "reply": (
                f"**Weather in {res.get('location')}** ({res.get('source')})\n"
                f"- Condition: **{res.get('condition')}**\n"
                f"- Temperature: **{res.get('temperature_c')}°C** (feels like {res.get('feels_like_c', res.get('temperature_c'))}°C)\n"
                f"- Humidity: {res.get('humidity')}% · Wind: {res.get('wind_kmh')} km/h"
            ),
            "actions": actions,
        }

    # 9. Web search
    search_m = re.match(r"^(?:search(?: the web)?(?: for)?|google|look up|find online|khojo)\s+(.+)$", text, re.I)
    if search_m and tools.has("web_search"):
        query = search_m.group(1).strip()
        res = await tools.execute("web_search", {"query": query})
        actions.append({"tool": "web_search", "result": res})
        if res.get("error"):
            return {"reply": f"Web search unavailable: {res['error']}", "actions": actions}
        results = res.get("results", [])[:5]
        if not results:
            return {"reply": f"No search results found for **{query}**.", "actions": actions}
        lines = [f"**Search results for:** `{query}`"]
        for i, item in enumerate(results, 1):
            lines.append(f"{i}. [{item['title']}]({item['url']})\n   {item.get('snippet', '')}")
        return {"reply": "\n".join(lines), "actions": actions}

    # 10. Open website / app
    open_m = re.match(r"^(?:open|launch|kholo)\s+(.+)$", text, re.I)
    if open_m and tools.has("open_url"):
        target = open_m.group(1).strip().rstrip(".!")
        tl = target.lower()
        url = ""
        if tl.startswith(("http://", "https://")):
            url = target
        elif tl in QUICK_SITES:
            url = QUICK_SITES[tl]
        elif re.fullmatch(r"[a-z0-9\-]+\.[a-z]{2,}(/\S*)?", tl):
            url = "https://" + target
        if url:
            res = await tools.execute("open_url", {"url": url})
            actions.append({"tool": "open_url", "result": res})
            return {"reply": f"Opening **{url}** ({res.get('method', 'launched')}).", "actions": actions}

    # 11. Remember / Memory save
    mem_m = re.match(r"^(?:remember(?: that)?|yaad rakho(?: ki)?)\s+(.+)$", text, re.I)
    if mem_m and tools.has("save_memory"):
        fact = mem_m.group(1).strip()
        key = fact[:40].strip()
        res = await tools.execute("save_memory", {"key": key, "content": fact, "category": "preference"})
        actions.append({"tool": "save_memory", "result": res})
        status = res.get("status", "pending")
        if status == "pending":
            return {
                "reply": f"I've queued that memory for your approval in the **Memory** tab: \"{fact}\"",
                "actions": actions,
            }
        return {"reply": f"Stored in memory: \"{fact}\"", "actions": actions}

    # 12. Reminders
    if re.search(r"\b(show|list|my|pending)\s+reminders?\b", low) and tools.has("list_reminders"):
        res = await tools.execute("list_reminders", {})
        actions.append({"tool": "list_reminders", "result": res})
        items = res.get("reminders", [])
        if not items:
            return {"reply": "You have no active reminders, " + user_title + ".", "actions": actions}
        lines = ["**Active Reminders:**"] + [
            f"- #{r['id']} **{r['title']}** — due `{r['due_at']}` ({r['status']})" for r in items[:10]
        ]
        return {"reply": "\n".join(lines), "actions": actions}

    if (re.search(r"\b(remind me|set (?:a )?reminder|yaad dila)\b", low) or "याद दिला" in text or "रिमाइंडर" in text) and tools.has("create_reminder"):
        due_at, title = _parse_relative_due(text)
        res = await tools.execute("create_reminder", {"title": title, "due_at": due_at})
        actions.append({"tool": "create_reminder", "result": res})
        return {"reply": f"Reminder set: **{res.get('title')}** — due `{res.get('due_at')}`.", "actions": actions}

    # 13. To-dos
    if re.search(r"\b(show|list|my)\s+(to-?dos?|tasks?)\b", low) and tools.has("list_todos"):
        res = await tools.execute("list_todos", {})
        actions.append({"tool": "list_todos", "result": res})
        items = res.get("todos", [])
        if not items:
            return {"reply": "Your to-do list is clear, " + user_title + ".", "actions": actions}
        lines = ["**To-Do List:**"] + [
            f"- [{'x' if t['completed'] else ' '}] #{t['id']} {t['title']} *({t['priority']})*"
            for t in items[:12]
        ]
        return {"reply": "\n".join(lines), "actions": actions}

    todo_m = re.match(r"^(?:add (?:a )?(?:to-?do|task)|create task|todo:?)\s+(.+)$", text, re.I)
    if todo_m and tools.has("create_todo"):
        title = todo_m.group(1).strip()
        priority = "high" if "urgent" in low or "important" in low else "normal"
        res = await tools.execute("create_todo", {"title": title, "priority": priority})
        actions.append({"tool": "create_todo", "result": res})
        return {"reply": f"Added to-do **#{res.get('id')}**: {res.get('title')} *({priority})*.", "actions": actions}

    # 14. Notes
    if re.search(r"\b(show|list|my)\s+notes?\b", low) and tools.has("list_notes"):
        res = await tools.execute("list_notes", {})
        actions.append({"tool": "list_notes", "result": res})
        items = res.get("notes", [])
        if not items:
            return {"reply": "No saved notes yet.", "actions": actions}
        lines = ["**Notes:**"] + [f"- #{n['id']} **{n['title']}**: {n['content'][:100]}" for n in items[:10]]
        return {"reply": "\n".join(lines), "actions": actions}

    note_m = re.match(r"^(?:take a note|add note|save note|note)\s*[:\-]?\s+(.+)$", text, re.I)
    if note_m and tools.has("create_note"):
        content = note_m.group(1).strip()
        title = content[:42] + ("..." if len(content) > 42 else "")
        res = await tools.execute("create_note", {"title": title, "content": content})
        actions.append({"tool": "create_note", "result": res})
        return {"reply": f"Saved note **#{res.get('id')}**: {res.get('title')}.", "actions": actions}

    # 15. Files
    if re.search(r"\b(list files|show files|browse workspace|files dikhao)\b", low) and tools.has("list_files"):
        res = await tools.execute("list_files", {"path": ""})
        actions.append({"tool": "list_files", "result": res})
        entries = res.get("entries", [])
        if not entries:
            return {"reply": f"Workspace `{res.get('path')}` is currently empty.", "actions": actions}
        lines = [f"**Workspace Files (`{res.get('path')}`):**"] + [
            f"- {'[DIR]' if e['is_dir'] else '[FILE]'} `{e['name']}` ({e['size']} B)"
            for e in entries[:25]
        ]
        return {"reply": "\n".join(lines), "actions": actions}

    sum_m = re.match(r"^(?:summarize|read)\s+(?:file\s+)?(\S+)$", text, re.I)
    if sum_m and tools.has("summarize_file"):
        res = await tools.execute("summarize_file", {"path": sum_m.group(1)})
        actions.append({"tool": "summarize_file", "result": res})
        if res.get("error"):
            return {"reply": f"Could not read file: {res['error']}", "actions": actions}
        return {"reply": f"**Summary of `{res.get('name')}`**\n{res.get('summary')}", "actions": actions}

    # 16. Developer commands
    if re.search(r"\bgit status\b", low) and tools.has("git_status"):
        res = await tools.execute("git_status", {})
        actions.append({"tool": "git_status", "result": res})
        return {"reply": f"```text\n{res.get('output') or res.get('error', 'No git repo')}\n```", "actions": actions}

    if re.search(r"\b(run tests|pytest)\b", low) and tools.has("run_tests"):
        res = await tools.execute("run_tests", {})
        actions.append({"tool": "run_tests", "result": res})
        if res.get("approval_required"):
            return {
                "reply": f"Test execution requires approval (`{res.get('approval_id')}`). Confirm it in the Approval banner or **Security & Logs** tab.",
                "actions": actions,
            }
        return {"reply": f"```text\n{res.get('output', '')[:1500]}\n```", "actions": actions}

    # 17. Built-in programming concept explainer
    for topic, explanation in PROGRAMMING_GUIDE.items():
        if topic in low and re.search(r"\b(explain|what is|how does|tell me about|sikhao|samjhao)\b", low):
            return {"reply": explanation, "actions": actions}

    # 18. Honest offline fallback
    if _hi():
        return {
            "reply": (
                f"मैं अभी **ऑफ़लाइन मोड** में हूँ, {user_title}। मैं रिमाइंडर, टू-डू, नोट्स, मौसम, सर्च, "
                "फ़ाइलें और सिस्टम जानकारी तुरंत चला सकता हूँ। विस्तारित बातचीत या जटिल कोडिंग के लिए "
                "**Settings** में Gemini, OpenAI, Anthropic या Ollama API जोड़ें।"
            ),
            "actions": actions,
        }
    return {
        "reply": (
            f"I'm currently running in **Offline Engine** mode, {user_title}, so I handle commands, tools, "
            "calculations, and core dev topics locally.\n"
            f"Try things like: *\"daily briefing\"*, *\"weather in Delhi\"*, *\"remind me in 15 minutes to stretch\"*, "
            "*\"add todo review pull request\"*, *\"system info\"*, *\"search FastAPI tutorials\"*, or *\"explain async\"*.\n\n"
            "For full natural-language AI reasoning and code generation, configure **Gemini / OpenAI / Groq / Anthropic / Ollama** in **Settings**."
        ),
        "actions": actions,
    }
