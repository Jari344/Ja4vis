"""Provider-agnostic tool registry and structured JSON tool-call parser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

TOOL_BLOCK_RE = re.compile(r"```jarvis_tool\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: Dict[str, str]
    handler: Callable[[Dict[str, Any]], Any]


class ToolRegistry:
    """Holds all executable JARVIS tools exposed to the brain."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: Dict[str, str],
        handler: Callable[[Dict[str, Any]], Any],
    ) -> None:
        self._tools[name] = ToolSpec(
            name=name,
            description=description,
            parameters=parameters,
            handler=handler,
        )

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for spec in sorted(self._tools.values(), key=lambda t: t.name)
        ]

    def describe_for_prompt(self) -> str:
        if not self._tools:
            return "No external tools registered."
        lines = [
            "Available JARVIS tools. To call a tool, output ONLY a fenced block using this exact format:",
            "```jarvis_tool",
            '{"tool": "tool_name", "args": {"param": "value"}}',
            "```",
            "Tools:",
        ]
        for spec in sorted(self._tools.values(), key=lambda t: t.name):
            params_str = ", ".join(f"{k}: {v}" for k, v in spec.parameters.items()) or "none"
            lines.append(f"- {spec.name} ({params_str}) — {spec.description}")
        return "\n".join(lines)

    async def execute(self, name: str, args: Dict[str, Any]) -> Any:
        import inspect

        spec = self._tools.get(name)
        if not spec:
            return {"error": f"Unknown tool '{name}'."}
        try:
            result = spec.handler(args or {})
            if inspect.isawaitable(result):
                return await result
            return result
        except PermissionError as exc:
            return {"error": str(exc), "blocked": True}
        except Exception as exc:
            return {"error": str(exc)}


def extract_tool_calls(text: str) -> Tuple[List[Dict[str, Any]], str]:
    """Extract ```jarvis_tool {...}``` blocks and return (calls, cleaned_text)."""
    calls: List[Dict[str, Any]] = []
    for match in TOOL_BLOCK_RE.finditer(text or ""):
        raw_json = match.group(1).strip()
        try:
            obj = json.loads(raw_json)
            if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
                args = obj.get("args", {})
                calls.append({"tool": obj["tool"].strip(), "args": args if isinstance(args, dict) else {}})
        except json.JSONDecodeError:
            continue
    cleaned = TOOL_BLOCK_RE.sub("", text or "").strip()
    return calls, cleaned


tool_registry = ToolRegistry()
