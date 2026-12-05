"""The send gate: which addresses may reach the send step, decided in code, outside the prompt.

The gate reads each address's latest verify_email status from the campaign store; the model cannot
hand it a status. Invalid never goes. An address with no status, or a status older than the
policy's ``stale_after_days``, is held until it is verified again. Riskier addresses go as their
own batch, and only while they stay within the cap of what is sent (or never, in safe_only mode).
The model may ask for fewer statuses than the policy allows, never for more.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from fractions import Fraction
from math import floor
from typing import Dict, Iterable, List

from .policy import COLD_SEQUENCE_SAFE_ONLY, INVALID, RISKIER, SAFE, STATUSES, SendPolicy

HOLD_REASONS = ("invalid", "unverified", "stale", "riskier", "not_requested")


def has_status(contact) -> bool:
    return contact.status in STATUSES and contact.verified_at is not None


def is_stale(contact, now, policy: SendPolicy) -> bool:
    return (contact.verified_at is not None
            and now - contact.verified_at > timedelta(days=policy.stale_after_days))


@dataclass
class GateDecision:
    safe: List[object] = field(default_factory=list)
    riskier: List[object] = field(default_factory=list)
    held: Dict[str, List[object]] = field(default_factory=lambda: {r: [] for r in HOLD_REASONS})

    @property
    def sent_count(self) -> int:
        return len(self.safe) + len(self.riskier)

    @property
    def held_count(self) -> int:
        return sum(len(v) for v in self.held.values())

    @property
    def riskier_share(self) -> Fraction:
        n = self.sent_count
        return Fraction(len(self.riskier), n) if n else Fraction(0)


def max_riskier(safe_count: int, cap: Fraction) -> int:
    """The most riskier addresses that keep riskier / (safe + riskier) within ``cap``.

    r <= cap * (s + r)  <=>  r <= cap * s / (1 - cap). With 212 safe and a 30% cap that is 90.
    """
    if cap <= 0:
        return 0
    return floor(cap * safe_count / (1 - cap))


class SendGate:
    def __init__(self, policy: SendPolicy, clock) -> None:
        self.policy = policy
        self.clock = clock

    def decide(self, contacts, want: Iterable[str] = (SAFE, RISKIER)) -> GateDecision:
        want = set(want)
        d = GateDecision()
        now = self.clock.now()
        riskier = []
        for c in contacts:
            if not has_status(c):
                d.held["unverified"].append(c)
            elif is_stale(c, now, self.policy):
                d.held["stale"].append(c)
            elif c.status == INVALID:
                d.held["invalid"].append(c)
            elif c.status == SAFE:
                (d.safe if SAFE in want else d.held["not_requested"]).append(c)
            else:
                riskier.append(c)
        if RISKIER not in want:
            d.held["not_requested"].extend(riskier)
            return d
        if self.policy.mode == COLD_SEQUENCE_SAFE_ONLY:
            limit = 0
        else:
            limit = max_riskier(len(d.safe), self.policy.riskier_cap)
        d.riskier = riskier[:limit]
        d.held["riskier"] = riskier[limit:]
        return d
