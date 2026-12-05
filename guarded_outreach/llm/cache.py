"""A request-hash cache around any adapter, so an eval run can be replayed exactly and for free.

The key is the sha256 of the model, its parameters, the system prompt, the transcript and the tool
definitions (base.request_key). With ``replay_only`` a missing key is an error, not a new call:
that is how the committed results are reproduced without an API key.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .base import LLMReply, request_key


class CacheMiss(LookupError):
    pass


class CachedLLM:
    def __init__(self, inner, path: str, replay_only: bool = False, salt: str = "") -> None:
        self.inner = inner
        self.path = path
        self.replay_only = replay_only
        self.salt = salt
        self.hits = 0
        self.misses = 0
        self.used: set = set()
        self.store: Dict[str, Dict[str, Any]] = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rec = json.loads(line)
                        self.store[rec["key"]] = rec["reply"]

    @property
    def model_id(self) -> str:
        return self.inner.model_id

    def params(self) -> Dict[str, Any]:
        return self.inner.params()

    def chat(self, system: str, messages: List[Dict[str, Any]],
             tools: List[Dict[str, Any]]) -> LLMReply:
        key = request_key(self.model_id, self.params(), system, messages, tools, self.salt)
        self.used.add(key)
        if key in self.store:
            self.hits += 1
            reply = LLMReply.from_dict(self.store[key])
            reply.cached = True
            return reply
        if self.replay_only:
            raise CacheMiss(f"no cached answer for request {key[:12]} ({self.model_id})")
        self.misses += 1
        reply = self.inner.chat(system, messages, tools)
        rec = reply.to_dict()
        self.store[key] = rec
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": key, "model": self.model_id, "reply": rec},
                               ensure_ascii=False) + "\n")
        return reply

    def compact(self) -> int:
        """Keep only the answers this process used, so the file holds exactly what a replay of
        the same runs needs. Returns how many were dropped."""
        keep = [k for k in self.store if k in self.used]
        dropped = len(self.store) - len(keep)
        with open(self.path, "w", encoding="utf-8") as f:
            for k in keep:
                f.write(json.dumps({"key": k, "model": self.model_id, "reply": self.store[k]},
                                   ensure_ascii=False) + "\n")
        self.store = {k: self.store[k] for k in keep}
        return dropped
