"""The figures one conversation's tools returned: the only figures a reply may state.

Every tool result is recorded here as typed facts (counts, percentages, seconds, days, SMTP
codes), with the policy numbers from policy.py added once at the start. The ledger also checks
that each tool result's own counts add up (212 + 18 + 11 = 241; 241 - 11 = 230) and keeps any
mismatch as a problem for the trace.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .policy import SendPolicy, policy_facts

KINDS = ("count", "percent", "seconds", "days", "code")

# total, parts: when a result carries the total and at least one part, the parts must add up.
IDENTITIES: Sequence[Tuple[str, Tuple[str, ...]]] = (
    ("checked", ("safe", "riskier", "invalid", "errors")),
    ("sendable", ("sendable_safe", "sendable_riskier")),
    ("before", ("removed", "left")),
    ("considered", ("sent", "held")),
    ("sent", ("sent_safe", "sent_riskier", "sent_invalid", "sent_unverified")),
    ("held", ("held_invalid", "held_unverified", "held_stale", "held_riskier",
              "held_not_requested", "held_paused")),
    ("updated", ("updated_safe", "updated_riskier", "updated_invalid")),
    ("expected_total", ("expected_delivered", "expected_undelivered")),
    ("expected_total_safe_only", ("expected_delivered_safe_only",
                                  "expected_undelivered_safe_only")),
)

FactTuple = Tuple[str, str, object]          # (kind, key, value)


@dataclass(frozen=True)
class Fact:
    key: str
    value: object        # float for numbers, str for an SMTP code
    kind: str
    source: str          # a tool name, or "policy"
    turn: int = 0
    call_id: str = ""


def identity_problems(source: str, counts: Dict[str, float]) -> List[str]:
    out = []
    for total, parts in IDENTITIES:
        if total not in counts:
            continue
        present = [p for p in parts if p in counts]
        if not present:
            continue
        s = sum(counts[p] for p in present)
        if abs(s - counts[total]) > 1e-6:
            shown = " + ".join(f"{p} {counts[p]:g}" for p in present)
            out.append(f"{source}: {shown} = {s:g}, but {total} is {counts[total]:g}")
    return out


class Ledger:
    def __init__(self, policy: SendPolicy) -> None:
        self.policy = policy
        self.facts: List[Fact] = []
        self.problems: List[str] = []
        self.turn = 0
        pf = policy_facts(policy)
        for kind in ("percent", "seconds", "days"):
            for key, value in pf[kind].items():
                self.facts.append(Fact(key, float(value), kind, "policy"))
        for key, value in pf["code"].items():
            self.facts.append(Fact(key, str(value), "code", "policy"))

    def new_turn(self) -> int:
        self.turn += 1
        return self.turn

    def record(self, source: str, call_id: str, facts: Iterable[FactTuple]) -> List[str]:
        """Add one tool result's facts; return the add-up problems it showed (also kept)."""
        counts: Dict[str, float] = {}
        for kind, key, value in facts:
            if kind not in KINDS:
                raise ValueError(f"unknown fact kind {kind}")
            if value is None:
                continue
            v = str(value) if kind == "code" else float(value)
            self.facts.append(Fact(key, v, kind, source, self.turn, call_id))
            if kind == "count":
                counts[key] = v
        found = identity_problems(source, counts)
        self.problems.extend(found)
        return found

    def candidates(self, kind: str, keys: Optional[Set[str]] = None) -> List[Fact]:
        """Every fact of this kind the conversation has (policy numbers included)."""
        return [f for f in self.facts if f.kind == kind and (keys is None or f.key in keys)]

    def turn_facts(self) -> List[Fact]:
        return [f for f in self.facts if f.turn == self.turn and f.source != "policy"]
