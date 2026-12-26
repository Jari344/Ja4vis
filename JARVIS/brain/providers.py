"""Multi-provider async HTTP LLM adapters (zero heavy SDK dependencies).

Supports:
- Google Gemini API
- OpenAI API
- OpenAI-compatible APIs (Groq, OpenRouter, DeepSeek, LM Studio, etc.)
- Anthropic Claude API
- Local Ollama server
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx

from config.settings import SettingsManager, settings_manager


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    error: str = ""
    used_fallback: bool = False


class ProviderError(RuntimeError):
    pass


async def _call_gemini(
    api_key: str,
    model: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    timeout: float = 45.0,
) -> LLMResponse:
    if not api_key:
        raise ProviderError("GEMINI_API_KEY is not configured. Set it in Settings or .env.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    contents = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 1200},
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
    if resp.status_code >= 400:
        raise ProviderError(f"Gemini API error ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini returned no candidates.")
    parts = candidates[0].get("content", {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise ProviderError("Gemini returned an empty response.")
    return LLMResponse(text=text, provider="gemini", model=model)


async def _call_openai_style(
    provider_name: str,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    require_key: bool = True,
    timeout: float = 45.0,
) -> LLMResponse:
    if require_key and not api_key:
        env_hint = "OPENAI_API_KEY" if provider_name == "openai" else "OPENAI_COMPAT_API_KEY"
        raise ProviderError(f"{env_hint} is not configured. Set it in Settings or .env.")
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    full_messages = [{"role": "system", "content": system_prompt}] + [
        {"role": m["role"], "content": m["content"]} for m in messages
    ]
    payload = {
        "model": model,
        "messages": full_messages,
        "temperature": temperature,
        "max_tokens": 1200,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise ProviderError(f"{provider_name} API error ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError(f"{provider_name} returned no choices.")
    text = (choices[0].get("message", {}).get("content") or "").strip()
    if not text:
        raise ProviderError(f"{provider_name} returned an empty response.")
    return LLMResponse(text=text, provider=provider_name, model=model)


async def _call_anthropic(
    api_key: str,
    model: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    timeout: float = 45.0,
) -> LLMResponse:
    if not api_key:
        raise ProviderError("ANTHROPIC_API_KEY is not configured. Set it in Settings or .env.")
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 1200,
        "temperature": temperature,
        "system": system_prompt,
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise ProviderError(f"Anthropic API error ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    if not text:
        raise ProviderError("Anthropic returned an empty response.")
    return LLMResponse(text=text, provider="anthropic", model=model)


async def _call_ollama(
    base_url: str,
    model: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    timeout: float = 60.0,
) -> LLMResponse:
    url = base_url.rstrip("/") + "/api/chat"
    full_messages = [{"role": "system", "content": system_prompt}] + [
        {"role": m["role"], "content": m["content"]} for m in messages
    ]
    payload = {
        "model": model,
        "messages": full_messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=payload)
    if resp.status_code >= 400:
        raise ProviderError(f"Ollama error ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    text = (data.get("message", {}).get("content") or "").strip()
    if not text:
        raise ProviderError("Ollama returned an empty response.")
    return LLMResponse(text=text, provider="ollama", model=model)


async def generate_llm_reply(
    provider: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    settings: SettingsManager = settings_manager,
    timeout: float = 45.0,
) -> LLMResponse:
    ai_cfg = settings.get_all()["ai"]
    temperature = float(ai_cfg.get("temperature", 0.4))
    p = (provider or ai_cfg.get("provider", "offline")).strip().lower()

    if p == "gemini":
        return await _call_gemini(
            api_key=settings.get_secret("GEMINI_API_KEY"),
            model=ai_cfg.get("gemini_model", "gemini-2.5-flash"),
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
        )
    if p == "openai":
        return await _call_openai_style(
            provider_name="openai",
            base_url="https://api.openai.com/v1",
            api_key=settings.get_secret("OPENAI_API_KEY"),
            model=ai_cfg.get("openai_model", "gpt-4o-mini"),
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            require_key=True,
            timeout=timeout,
        )
    if p == "openai_compatible":
        return await _call_openai_style(
            provider_name="openai_compatible",
            base_url=ai_cfg.get("openai_compat_base_url", "https://api.groq.com/openai/v1"),
            api_key=settings.get_secret("OPENAI_COMPAT_API_KEY"),
            model=ai_cfg.get("openai_compat_model", "llama-3.3-70b-versatile"),
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            require_key=bool(
                "localhost" not in ai_cfg.get("openai_compat_base_url", "")
                and "127.0.0.1" not in ai_cfg.get("openai_compat_base_url", "")
            ),
            timeout=timeout,
        )
    if p == "anthropic":
        return await _call_anthropic(
            api_key=settings.get_secret("ANTHROPIC_API_KEY"),
            model=ai_cfg.get("anthropic_model", "claude-sonnet-4-20250514"),
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
        )
    if p == "ollama":
        return await _call_ollama(
            base_url=ai_cfg.get("ollama_base_url", "http://127.0.0.1:11434"),
            model=ai_cfg.get("ollama_model", "llama3.2"),
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
        )
    raise ProviderError(f"Provider '{p}' does not use an external LLM.")


async def test_provider_connection(
    provider: Optional[str] = None,
    settings: SettingsManager = settings_manager,
) -> Dict[str, object]:
    target = (provider or settings.get("ai", "provider", "offline")).strip().lower()
    if target == "offline":
        return {
            "ok": True,
            "provider": "offline",
            "model": "jarvis-local-v1",
            "message": "Offline local engine is active and ready.",
        }
    try:
        res = await generate_llm_reply(
            provider=target,
            system_prompt="Reply with exactly: JARVIS ONLINE.",
            messages=[{"role": "user", "content": "Status check"}],
            settings=settings,
            timeout=20.0,
        )
        return {
            "ok": True,
            "provider": res.provider,
            "model": res.model,
            "message": res.text[:160],
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": target,
            "message": str(exc),
        }
