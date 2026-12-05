"""What every model adapter returns, and the request key the cache uses.

The agent keeps one provider-neutral transcript:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall.as_dict()], "raw": provider blocks}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str, "is_error": bool}
Each adapter turns it into its own wire format.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]
    raw_arguments: str = ""
    parse_error: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments,
                "raw_arguments": self.raw_arguments, "parse_error": self.parse_error}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ToolCall":
        return cls(d["id"], d["name"], d.get("arguments") or {}, d.get("raw_arguments", ""),
                   d.get("parse_error", ""))


@dataclass
class LLMReply:
    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    raw: Any = None
    model: str = ""
    stop_reason: str = ""
    usage: Dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    cached: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {"text": self.text, "tool_calls": [c.as_dict() for c in self.tool_calls],
                "raw": self.raw, "model": self.model, "stop_reason": self.stop_reason,
                "usage": self.usage, "latency_ms": self.latency_ms}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LLMReply":
        return cls(d.get("text") or "", [ToolCall.from_dict(c) for c in d.get("tool_calls") or []],
                   d.get("raw"), d.get("model", ""), d.get("stop_reason", ""),
                   d.get("usage") or {}, d.get("latency_ms", 0.0))


class LLMError(RuntimeError):
    pass


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def request_key(model_id: str, params: Dict[str, Any], system: str,
                messages: List[Dict[str, Any]], tools: List[Dict[str, Any]],
                salt: Optional[str] = "") -> str:
    """sha256 of everything that decides a model's answer, so a replay is exact."""
    body = {"model": model_id, "params": params, "system": system, "messages": messages,
            "tools": tools, "salt": salt or ""}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()
