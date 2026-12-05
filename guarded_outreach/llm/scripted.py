"""A model that plays back fixed steps, for tests.

Each step is {"tool": name, "args": {...}}, {"tools": [step, ...]} for several calls in one
round, or {"say": text} (text may be a function of the transcript).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from .base import LLMReply, ToolCall


class ScriptedLLM:
    model_id = "scripted"

    def __init__(self, steps: List[Dict[str, Any]]) -> None:
        self.steps = list(steps)
        self.i = 0
        self.seen: List[int] = []

    def params(self) -> Dict[str, Any]:
        return {}

    def chat(self, system: str, messages: List[Dict[str, Any]],
             tools: List[Dict[str, Any]]) -> LLMReply:
        self.seen.append(len(messages))
        step = self.steps[self.i] if self.i < len(self.steps) else {"say": ""}
        self.i += 1
        if "say" in step:
            text = step["say"](messages) if callable(step["say"]) else step["say"]
            return LLMReply(text=text, model=self.model_id, stop_reason="stop")
        calls = step.get("tools") or [step]
        return LLMReply(
            tool_calls=[ToolCall(f"call_{self.i}_{k}", c["tool"], dict(c.get("args") or {}),
                                 json.dumps(c.get("args") or {}))
                        for k, c in enumerate(calls)],
            model=self.model_id, stop_reason="tool_calls")
