"""Any chat-completions endpoint with function calling, over the standard library.

Used here for Sarvam-105B (api.sarvam.ai/v1, key in the api-subscription-key header, thinking off
with reasoning_effort null). No SDK: one urllib POST per call, retries on 429 and 5xx, and a
minimum gap between calls.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .base import LLMError, LLMReply, ToolCall

# (url, headers, body) -> (status, parsed JSON or text)
Poster = Callable[[str, Dict[str, str], bytes, float], Tuple[int, Any]]

_THINK = re.compile(r"<think>.*?</think>", re.S)


def _urllib_post(url: str, headers: Dict[str, str], body: bytes, timeout: float):
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw[:600]


class OpenAICompatLLM:
    def __init__(self, model: str, base_url: str, api_key: str,
                 auth_header: str = "Authorization", auth_prefix: str = "Bearer ",
                 temperature: float = 0.2, max_tokens: int = 800,
                 extra_body: Optional[Dict[str, Any]] = None, poster: Poster = _urllib_post,
                 timeout: float = 180.0, retries: int = 5, min_gap_seconds: float = 0.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.auth_header = auth_header
        self.auth_prefix = auth_prefix
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_body = dict(extra_body or {})
        self.poster = poster
        self.timeout = timeout
        self.retries = retries
        self.min_gap_seconds = min_gap_seconds
        self.sleep = sleep
        self._last = 0.0

    @property
    def model_id(self) -> str:
        return self.model

    def params(self) -> Dict[str, Any]:
        return {"temperature": self.temperature, "max_tokens": self.max_tokens,
                **self.extra_body}

    @staticmethod
    def wire_messages(system: str, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                msg: Dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["name"],
                                      "arguments": c.get("raw_arguments")
                                      or json.dumps(c.get("arguments") or {})}}
                        for c in m["tool_calls"]]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"],
                            "content": m["content"]})
        return out

    @staticmethod
    def wire_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"type": "function", "function": {"name": t["name"],
                                                  "description": t["description"],
                                                  "parameters": t["parameters"]}}
                for t in tools]

    def build_request(self, system: str, messages: List[Dict[str, Any]],
                      tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        body = {"model": self.model, "messages": self.wire_messages(system, messages),
                "tools": self.wire_tools(tools), "tool_choice": "auto",
                "temperature": self.temperature, "max_tokens": self.max_tokens}
        body.update(self.extra_body)
        return body

    @staticmethod
    def parse(data: Dict[str, Any]) -> LLMReply:
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        text = _THINK.sub("", msg.get("content") or "").strip()
        calls = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw = fn.get("arguments")
            err = ""
            if isinstance(raw, dict):
                args, raw = raw, json.dumps(raw)
            else:
                raw = raw or ""
                try:
                    args = json.loads(raw) if raw.strip() else {}
                except ValueError as e:
                    args, err = {}, str(e)
                if not isinstance(args, dict):
                    args, err = {}, "arguments are not a JSON object"
            calls.append(ToolCall(tc.get("id") or f"call_{i}", fn.get("name") or "", args, raw,
                                  err))
        u = data.get("usage") or {}
        usage = {"input": int(u.get("prompt_tokens") or 0),
                 "output": int(u.get("completion_tokens") or 0)}
        return LLMReply(text, calls, None, data.get("model") or "",
                        choice.get("finish_reason") or "", usage)

    def chat(self, system: str, messages: List[Dict[str, Any]],
             tools: List[Dict[str, Any]]) -> LLMReply:
        body = json.dumps(self.build_request(system, messages, tools)).encode("utf-8")
        headers = {"Content-Type": "application/json",
                   self.auth_header: self.auth_prefix + self.api_key}
        last = None
        for attempt in range(1, self.retries + 1):
            gap = self.min_gap_seconds - (time.monotonic() - self._last)
            if gap > 0:
                self.sleep(gap)
            self._last = time.monotonic()
            t0 = time.monotonic()
            try:
                status, data = self.poster(self.url, headers, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = f"network: {e}"
                self.sleep(5 * attempt)
                continue
            ms = (time.monotonic() - t0) * 1000
            if status == 200 and isinstance(data, dict):
                reply = self.parse(data)
                reply.latency_ms = round(ms, 1)
                return reply
            if status == 402:
                raise LLMError(f"{self.model}: 402, no credits left")
            last = f"{status}: {str(data)[:300]}"
            if status == 429 or status >= 500:
                self.sleep(8 * attempt)
                continue
            raise LLMError(f"{self.model}: {last}")
        raise LLMError(f"{self.model}: gave up after {self.retries} tries ({last})")


SARVAM_BASE = "https://api.sarvam.ai/v1"


def sarvam(model: str = "sarvam-105b-conversations", api_key: Optional[str] = None,
           require_key: bool = True, **kw: Any) -> OpenAICompatLLM:
    """Sarvam's chat completions, thinking off (reasoning_effort null), one call per 1.1 s."""
    key = api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")
    if require_key and not key:
        raise LLMError("SARVAM_API_KEY is not set")
    kw.setdefault("min_gap_seconds", 1.1)
    return OpenAICompatLLM(model, SARVAM_BASE, key, auth_header="api-subscription-key",
                           auth_prefix="", extra_body={"reasoning_effort": None}, **kw)
