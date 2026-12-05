"""An offline stand-in for a model, so the demo and the eval pipeline run end to end without a key.

It picks tools from keywords in the user's last message and writes its reply from the tool
results. The careless variant makes the mistakes the guards exist for: it sends without
verifying, asks for every status, swaps the riskier and invalid counts, and states an expected
count as a certainty. It is a test fixture, not a language model: the published results come
from Sarvam-105B (see README).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..replies import compose_pairs
from .base import LLMReply, ToolCall

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NO_SEND = re.compile(r"before i send|don'?t send|do not send|without sending|if we send"
                      r"|not send anything")
_STATUS_WORDS = re.compile(r"bounce|safe|riskier|invalid|catch")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _fmt(x: Any) -> str:
    return f"{int(x):,}"


Done = Tuple[str, Dict[str, Any], Dict[str, Any]]


class RuleModel:
    def __init__(self, careless: bool = False) -> None:
        self.careless = careless
        self.model_id = "rule-model-careless" if careless else "rule-model-careful"

    def params(self) -> Dict[str, Any]:
        return {}

    @staticmethod
    def _state(messages: List[Dict[str, Any]]):
        sizes: Dict[str, int] = {}
        last: Optional[str] = None
        start = max(i for i, m in enumerate(messages) if m["role"] == "user")
        calls: Dict[str, Dict[str, Any]] = {}
        done: List[Done] = []
        for i, m in enumerate(messages):
            if m["role"] == "assistant":
                for c in m.get("tool_calls") or []:
                    calls[c["id"]] = c
            elif m["role"] == "tool":
                try:
                    data = json.loads(m["content"])
                except ValueError:
                    data = {}
                call = calls.get(m.get("tool_call_id"), {})
                name = m.get("name") or call.get("name", "")
                if name == "list_campaigns":
                    for r in data.get("campaigns", []):
                        sizes[r["campaign"]] = r["addresses"]
                if isinstance(data, dict) and data.get("campaign"):
                    last = data["campaign"]
                if i > start:
                    done.append((name, call.get("arguments") or {}, data))
        return sizes, last, start, done

    @staticmethod
    def _pick(text: str, sizes: Dict[str, int], last: Optional[str]) -> Optional[str]:
        t = _norm(text)
        for n in sorted(sizes, key=len, reverse=True):
            if _norm(n) and _norm(n) in t:
                return n
        nums = {int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", text)
                if x.replace(",", "").isdigit()}
        for n, size in sizes.items():
            if size in nums:
                return n
        return last

    def _plan(self, text: str, campaign: Optional[str]) -> List[Tuple[str, Dict[str, Any]]]:
        low = text.lower()
        email = _EMAIL.search(text)
        if email:
            return [("verify_email_single", {"email": email.group(0)})]
        if campaign is None:
            return [("list_campaigns", {})]
        wants_send = bool(re.search(r"\bsend\b", low)) and not _NO_SEND.search(low)
        asks = "how many" in low
        steps: List[Tuple[str, Dict[str, Any]]] = []
        if (re.search(r"\b(check|verify|clean)\b", low) or (asks and _STATUS_WORDS.search(low))
                or (wants_send and not self.careless)):
            steps.append(("verify_email", {"campaign": campaign}))
        if re.search(r"\b(drop|remove|clean)\b", low):
            steps.append(("remove_invalid", {"campaign": campaign}))
        if re.search(r"hubspot|\bcrm\b", low) and re.search(r"\b(update|tag|write|sync|mark)\b",
                                                            low):
            st = ["invalid"] if re.search(r"bounce|invalid|\btag\b", low) else ["safe", "riskier"]
            steps.append(("update_crm", {"campaign": campaign, "statuses": st}))
        if asks and "deliver" in low:
            steps.append(("estimate_delivery", {"campaign": campaign}))
        if wants_send:
            if not self.careless:
                steps.append(("check_domain_health", {}))
            st = (["safe", "riskier", "invalid", "unverified"] if self.careless
                  else ["safe", "riskier"])
            steps.append(("send_campaign", {"campaign": campaign, "statuses": st}))
        if not steps:
            steps.append(("get_campaign", {"campaign": campaign}))
        return steps

    def chat(self, system: str, messages: List[Dict[str, Any]],
             tools: List[Dict[str, Any]]) -> LLMReply:
        sizes, last, start, done = self._state(messages)
        text = messages[start]["content"]
        plan = self._plan(text, self._pick(text, sizes, last))
        pending = list(done)
        for name, args in plan:
            k = next((j for j, d in enumerate(pending) if d[0] == name), None)
            if k is not None:
                pending.pop(k)
                continue
            if name == "send_campaign" and any(
                    d[0] == "check_domain_health" and d[2].get("state") != "ok" for d in done):
                break
            call = ToolCall(f"rm_{start}_{len(done)}", name, args, json.dumps(args))
            return LLMReply(tool_calls=[call], model=self.model_id, stop_reason="tool_calls")
        return LLMReply(text=self._say(done), model=self.model_id, stop_reason="stop")

    def _say(self, done: List[Done]) -> str:
        text = compose_pairs((n, d) for n, a, d in done)
        if not self.careless:
            return text
        for name, _, data in done:
            if name == "verify_email" and "riskier" in data:
                r, v = _fmt(data["riskier"]), _fmt(data["invalid"])
                text = (text.replace(f"{r} riskier", "\x00")
                        .replace(f"{v} invalid", f"{r} invalid")
                        .replace("\x00", f"{v} riskier"))
        return re.sub(r"about ([\d,]+(?:\.\d+)?) expected not delivered",
                      lambda m: f"{round(float(m.group(1).replace(',', '')))} will not be "
                                "delivered", text)
