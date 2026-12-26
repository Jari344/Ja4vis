"""Central JARVIS orchestrator connecting memory, platform info, LLMs, offline engine, and tools."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from brain.offline_engine import detect_language, run_offline_engine
from brain.providers import generate_llm_reply
from brain.tool_protocol import ToolRegistry, extract_tool_calls, tool_registry as default_tools
from config.platform_info import PlatformInfo, detect_platform
from config.settings import SettingsManager, settings_manager as default_settings
from memory.manager import MemoryManager, memory_manager as default_memory
from security.audit import AuditLogger, audit_logger as default_audit
from security.guard import SecurityGuard, security_guard as default_guard


class JarvisAssistant:
    """High-level conversational and agentic brain for JARVIS."""

    def __init__(
        self,
        settings: SettingsManager = default_settings,
        memory: MemoryManager = default_memory,
        guard: SecurityGuard = default_guard,
        audit: AuditLogger = default_audit,
        tools: ToolRegistry = default_tools,
        platform_info: Optional[PlatformInfo] = None,
        event_callback: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ):
        self.settings = settings
        self.memory = memory
        self.guard = guard
        self.audit = audit
        self.tools = tools
        self.platform_info = platform_info or detect_platform()
        self.event_callback = event_callback

    def _build_system_prompt(self, lang: str) -> str:
        all_cfg = self.settings.get_all()
        persona = all_cfg["ai"].get("system_persona", "").strip()
        user_title = all_cfg.get("user_title", "Sir")
        now_str = datetime.now().astimezone().strftime("%A, %d %B %Y %H:%M %Z")
        p = self.platform_info
        env_line = (
            f"Runtime: {p.os_name} ({p.architecture}), Python {p.python_version}"
            + (f", Android {p.android_version} {p.device_model} (Termux)" if p.is_android else "")
        )
        lang_hint = (
            "The user appears to be speaking Hindi or Hinglish. Reply naturally in Hindi (Devanagari or clean Hinglish)."
            if lang == "hi"
            else f"Address the user respectfully as {user_title} when natural. Reply concisely and clearly."
        )
        mem_block = self.memory.get_prompt_memory_block()
        tools_block = self.tools.describe_for_prompt()
        parts = [persona, f"Current local time: {now_str}", env_line, lang_hint]
        if mem_block:
            parts.append(mem_block)
        parts.append(tools_block)
        parts.append(
            "Security rule: Never claim a destructive action succeeded unless a tool response confirms execution. "
            "If a tool returns approval_required=True, explain clearly that the user must approve it in the HUD."
        )
        return "\n\n".join(parts)

    async def chat(
        self,
        user_message: str,
        conversation_id: str = "default",
        source: str = "text",
        provider_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.guard.is_stopped:
            return {
                "reply": "EMERGENCY STOP is active. All actions are paused until you resume systems.",
                "provider": "security",
                "model": "emergency-stop",
                "language": "en",
                "actions": [],
                "used_fallback": False,
                "error": "emergency_stop",
                "conversation_id": conversation_id,
            }

        text = (user_message or "").strip()
        if not text:
            raise ValueError("Message cannot be empty.")

        preferred_lang = self.settings.get("voice", "language", "en-IN")
        lang = detect_language(text, preferred=preferred_lang)
        provider = (provider_override or self.settings.get("ai", "provider", "offline")).strip().lower()
        user_title = self.settings.get_all().get("user_title", "Sir")

        self.memory.add_message(
            conversation_id=conversation_id,
            role="user",
            content=text,
            provider=source,
            language=lang,
        )

        actions: List[Dict[str, Any]] = []
        used_fallback = False
        fallback_reason = ""
        model_used = "jarvis-local-v1"
        provider_used = "offline"
        final_reply = ""

        if provider != "offline":
            try:
                system_prompt = self._build_system_prompt(lang)
                convo = self.memory.get_context_messages(conversation_id)
                working_msgs = list(convo)
                for _ in range(3):
                    llm_res = await generate_llm_reply(
                        provider=provider,
                        system_prompt=system_prompt,
                        messages=working_msgs,
                        settings=self.settings,
                    )
                    provider_used = llm_res.provider
                    model_used = llm_res.model
                    calls, cleaned = extract_tool_calls(llm_res.text)
                    if not calls:
                        final_reply = llm_res.text
                        break

                    tool_outputs = []
                    for call in calls[:4]:
                        out = await self.tools.execute(call["tool"], call["args"])
                        actions.append({"tool": call["tool"], "args": call["args"], "result": out})
                        tool_outputs.append({"tool": call["tool"], "result": out})

                    working_msgs.append({"role": "assistant", "content": llm_res.text})
                    working_msgs.append({
                        "role": "user",
                        "content": (
                            "Tool execution results (JSON):\n"
                            + json.dumps(tool_outputs, ensure_ascii=False, default=str)[:4000]
                            + "\n\nRespond clearly to the user based on these actual results."
                        ),
                    })
                    final_reply = cleaned or "Tool execution completed."
            except Exception as exc:
                fallback_reason = str(exc)
                auto_fb = bool(self.settings.get("ai", "auto_fallback_offline", True))
                if not auto_fb:
                    self.audit.log(
                        category="brain",
                        action="llm_error",
                        status="failed",
                        risk="low",
                        details={"provider": provider, "error": fallback_reason},
                    )
                    raise
                used_fallback = True
                provider_used = "offline"
                model_used = "jarvis-local-v1"

        if not final_reply:
            offline_res = await run_offline_engine(
                user_text=text,
                tools=self.tools,
                user_title=user_title,
                lang=lang,
            )
            final_reply = offline_res["reply"]
            actions.extend(offline_res.get("actions", []))
            if used_fallback and fallback_reason:
                final_reply = (
                    f"> *Offline fallback active ({provider} unavailable: {fallback_reason[:140]})*\n\n"
                    + final_reply
                )

        saved = self.memory.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=final_reply,
            provider=provider_used,
            language=lang,
            metadata={"model": model_used, "actions": actions, "used_fallback": used_fallback},
        )
        self.audit.log(
            category="brain",
            action="chat",
            status="ok",
            risk="low",
            details={
                "conversation_id": conversation_id,
                "provider": provider_used,
                "model": model_used,
                "source": source,
                "tools_called": [a.get("tool") for a in actions],
                "used_fallback": used_fallback,
            },
        )
        return {
            "id": saved["id"],
            "reply": final_reply,
            "provider": provider_used,
            "model": model_used,
            "language": lang,
            "actions": actions,
            "used_fallback": used_fallback,
            "fallback_reason": fallback_reason,
            "conversation_id": conversation_id,
            "created_at": saved["created_at"],
        }
