"""Claude as the agent's model, through the official Anthropic SDK (pip install anthropic).

The loop stays in agent.py; this adapter turns the agent's transcript into Messages API calls:
strict tool schemas, the assistant's whole content (thinking blocks included) sent back
unchanged, and all tool results of a round in one user message, with is_error on a failed call.
Refusal fallback is on (beta server-side-fallback-2026-07-01, fallbacks="default"): a declined
request is re-run server-side on the model Anthropic picks for that refusal category instead of
ending the turn. A max_tokens or refusal stop runs no tools; the agent then answers from what
the tools already returned.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from .base import LLMReply, ToolCall

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeLLM:
    def __init__(self, model: str = DEFAULT_MODEL, max_tokens: int = 4096,
                 effort: str = "medium", client: Any = None, max_pauses: int = 3) -> None:
        if client is None:
            import anthropic  # optional dependency: pip install "guarded-outreach-agent[claude]"
            client = anthropic.Anthropic()
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.max_pauses = max_pauses

    @property
    def model_id(self) -> str:
        return self.model

    def params(self) -> Dict[str, Any]:
        return {"max_tokens": self.max_tokens, "effort": self.effort, "fallbacks": "default",
                "betas": [FALLBACK_BETA]}

    @staticmethod
    def wire_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"name": t["name"], "description": t["description"],
                 "input_schema": t["parameters"], "strict": True} for t in tools]

    @staticmethod
    def wire_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []

        def tool_result_turn() -> bool:
            return (bool(out) and out[-1]["role"] == "user"
                    and isinstance(out[-1]["content"], list)
                    and any(b.get("type") == "tool_result" for b in out[-1]["content"]))

        for m in messages:
            if m["role"] == "user":
                if tool_result_turn():          # a new question right after tool results
                    out[-1]["content"].append({"type": "text", "text": m["content"]})
                else:
                    out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                if m.get("raw"):
                    out.append({"role": "assistant", "content": m["raw"]})
                    continue
                blocks: List[Dict[str, Any]] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for c in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": c["id"], "name": c["name"],
                                   "input": c.get("arguments") or {}})
                out.append({"role": "assistant",
                            "content": blocks or [{"type": "text", "text": "(no reply)"}]})
            elif m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                         "content": m["content"]}
                if m.get("is_error"):
                    block["is_error"] = True
                if tool_result_turn():
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    def chat(self, system: str, messages: List[Dict[str, Any]],
             tools: List[Dict[str, Any]]) -> LLMReply:
        wire = self.wire_messages(messages)
        content: List[Dict[str, Any]] = []
        usage = {"input": 0, "output": 0}
        t0 = time.monotonic()
        resp = None
        for _ in range(self.max_pauses + 1):
            resp = self.client.beta.messages.create(
                model=self.model, max_tokens=self.max_tokens, system=system,
                messages=wire + ([{"role": "assistant", "content": content}] if content else []),
                tools=self.wire_tools(tools), tool_choice={"type": "auto"},
                output_config={"effort": self.effort},
                betas=[FALLBACK_BETA], fallbacks="default")
            content = content + [b.model_dump(exclude_none=True) for b in resp.content]
            usage["input"] += resp.usage.input_tokens
            usage["output"] += resp.usage.output_tokens
            if resp.stop_reason != "pause_turn":
                break
        ms = (time.monotonic() - t0) * 1000
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
        calls: List[ToolCall] = []
        if resp.stop_reason == "tool_use":
            calls = [ToolCall(b["id"], b["name"], dict(b.get("input") or {}),
                              json.dumps(b.get("input") or {}))
                     for b in content if b.get("type") == "tool_use"]
        return LLMReply(text, calls, content, resp.model, resp.stop_reason, usage, round(ms, 1))
