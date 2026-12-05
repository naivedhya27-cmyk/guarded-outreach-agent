"""The number guard: a reply may state only figures this conversation's tools returned.

Each figure in the reply is bound to what it counts (numbers.py) and matched against the facts in
the ledger for that label. A reply with one figure that matches nothing is held; the agent then
sends a reply composed from the tool output instead (replies.py), and the trace keeps both.

Matching rules:
* an exact count must equal a fact; a count that is an expectation (9.42 undelivered) may be
  stated only with its decimals or with "about"/"around"/"roughly" and the value rounded at the
  stated precision ("about 9", "about 10");
* "at least"/"more than" and "at most"/"up to"/"within" are checked as bounds;
* percentages, durations and day counts match at the precision they are written with;
* an SMTP code must be one a tool reported or the policy names (4.7.28).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Sequence, Set

from .ledger import Fact, Ledger
from .numbers import GENERIC_LABEL, Mention, extract

# Which ledger keys each label may match.
FAMILIES: Dict[str, Set[str]] = {
    "safe": {"safe", "sent_safe", "estimate_safe", "updated_safe", "expected_total_safe_only",
             "sendable_safe"},
    "riskier": {"riskier", "sent_riskier", "held_riskier", "estimate_riskier", "updated_riskier",
                "sendable_riskier"},
    "invalid": {"invalid", "removed", "held_invalid", "sent_invalid", "updated_invalid",
                "expected_undelivered", "expected_undelivered_safe_only"},
    "unverified": {"unverified", "held_unverified", "sent_unverified", "errors"},
    "stale": {"stale", "held_stale"},
    "removed": {"removed"},
    "left": {"left", "addresses"},                   # "230 left" follows a removal
    "remaining": {"left", "addresses", "sendable"},  # "the remaining 1,135" may be what can go
    "sent": {"sent", "sent_safe", "sent_riskier", "sent_invalid", "sent_unverified", "sendable",
             "sendable_safe", "sendable_riskier", "already_sent", "expected_total",
             "expected_total_safe_only", "estimate_safe", "estimate_riskier"},
    "held": {"held", "held_invalid", "held_unverified", "held_stale", "held_riskier",
             "held_not_requested", "held_paused"},
    "updated": {"updated", "updated_safe", "updated_riskier", "updated_invalid"},
    "checked": {"checked", "addresses", "considered", "before", "with_status"},
    "undelivered": {"expected_undelivered", "expected_undelivered_safe_only"},
    "delivered": {"expected_delivered", "expected_delivered_safe_only"},
    "deferred": {"deferred"},
    "connections": {"connections"},
    "batches": {"batches"},
}


def _round(v: float, d: int) -> Decimal:
    return Decimal(repr(float(v))).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)


def _trailing_zeros(n: int) -> int:
    if n == 0:
        return 0
    z = 0
    while n % 10 == 0:
        n //= 10
        z += 1
    return z


def value_matches(m: Mention, fact: float) -> bool:
    v = float(fact)
    if m.bound == "min":
        return v + 1e-9 >= m.value
    if m.bound == "max":
        return v - 1e-9 <= m.value
    if m.approx:
        if m.decimals > 0:
            return _round(v, m.decimals) == _round(m.value, m.decimals)
        z = _trailing_zeros(int(m.value)) if float(m.value).is_integer() else 0
        return _round(v, -z) == Decimal(int(m.value))
    if m.kind == "count":
        if v.is_integer():
            return m.value == v
        if m.decimals == 0:
            return False          # an expectation stated as an exact count
        return _round(v, m.decimals) == _round(m.value, m.decimals)
    return _round(v, m.decimals) == _round(m.value, m.decimals)


@dataclass
class Finding:
    text: str
    kind: str
    label: str
    value: float
    reason: str
    allowed: List[str] = field(default_factory=list)
    start: int = -1          # where the figure stands in the checked text
    end: int = -1

    def as_dict(self) -> dict:
        return {"text": self.text, "kind": self.kind, "label": self.label,
                "value": self.value, "reason": self.reason, "allowed": self.allowed}


@dataclass
class GuardResult:
    ok: bool
    findings: List[Finding]
    mentions: List[Mention]

    def summary(self) -> str:
        if self.ok:
            return f"ok: {len(self.mentions)} figures, all from this conversation's tools"
        return "; ".join(f"'{f.text}' ({f.label or f.kind}): {f.reason}" for f in self.findings)


def _fmt(f: Fact) -> str:
    v = f.value
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    elif isinstance(v, float):
        v = round(v, 4)
    return f"{f.key}={v}"


class NumberGuard:
    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def check(self, text: str, ignore_terms: Sequence[str] = ()) -> GuardResult:
        mentions = extract(text, ignore_terms)
        findings: List[Finding] = []
        for m in mentions:
            if m.kind == "code":
                codes = self.ledger.candidates("code")
                if not any(str(f.value) == m.code for f in codes):
                    findings.append(Finding(m.text, "code", "", 0.0,
                                            "no tool reported this SMTP code",
                                            [_fmt(f) for f in codes], m.start, m.end))
                continue
            if m.kind == "count":
                if m.from_word and m.label in ("", GENERIC_LABEL):
                    continue        # "two batches" or "one of them" with no count noun
                if m.label in ("", GENERIC_LABEL):
                    cands = self.ledger.candidates("count")
                    what = "any count"
                else:
                    cands = self.ledger.candidates("count", FAMILIES.get(m.label, set()))
                    what = f"'{m.label}'"
                if not cands:
                    findings.append(Finding(m.text, m.kind, m.label, m.value,
                                            f"no tool in this conversation returned {what}",
                                            [], m.start, m.end))
                    continue
            else:
                cands = self.ledger.candidates(m.kind)
                what = f"a {m.kind} figure"
            if not any(value_matches(m, f.value) for f in cands):
                findings.append(Finding(m.text, m.kind, m.label, m.value,
                                        f"no tool returned {m.text} as {what}",
                                        [_fmt(f) for f in cands][:12], m.start, m.end))
        return GuardResult(not findings, findings, mentions)
