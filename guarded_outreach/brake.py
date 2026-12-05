"""The sequencer's brake, from Google's Email sender guidelines (support.google.com/a/answer/81126).

On an SMTP 4.7.28 reply: "Do not send email for at least 10 minutes. [...] If the error message
does not specify if you exceeded your DKIM, SPF, or IP quota, assume that all three are affected.
After 10 minutes, send emails from a single connection. If the single connection fails, wait
another 10 minutes. If successful, increase the number of connections one at a time until your
desired number of connections are established."

And on spam rate: "Keep spam rates reported in Postmaster Tools below 0.10% and avoid ever
reaching a spam rate of 0.30% or higher." A sending domain at 0.10% or more is paused; at 0.30%
or more it is stopped until a person clears it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Dict, List, Optional

from .policy import BRAKE_SECONDS, QUOTA_CODE, SPAM_RATE_PAUSE, SPAM_RATE_STOP

OPEN, BRAKED, PROBING, RAMPING = "open", "braked", "probing", "ramping"


@dataclass
class BrakeStatus:
    can_send: bool
    connections: int
    until: Optional[datetime] = None
    reason: str = ""


@dataclass
class SendBrake:
    max_connections: int = 4
    state: str = OPEN
    connections: int = 4
    until: Optional[datetime] = None
    quota_replies: int = 0
    events: List[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.connections = self.max_connections

    def status(self, now: datetime) -> BrakeStatus:
        if self.state == BRAKED:
            if now < self.until:
                return BrakeStatus(False, 0, self.until,
                                   f"{QUOTA_CODE}: no sending until {self.until:%H:%M:%S}")
            self.state, self.connections = PROBING, 1
            self.events.append({"at": now.isoformat(), "event": "probe", "connections": 1})
        return BrakeStatus(True, self.connections)

    def on_reply(self, code: str, now: datetime) -> None:
        """Feed every SMTP reply. A 4.7.28 brakes: the first one, and a failed single connection
        after a pause, each mean at least 10 more minutes with nothing sent."""
        if code != QUOTA_CODE:
            return
        self.quota_replies += 1
        self.state = BRAKED
        self.until = now + timedelta(seconds=BRAKE_SECONDS)
        self.connections = 0
        self.events.append({"at": now.isoformat(), "event": "brake", "code": code,
                            "until": self.until.isoformat(),
                            "quotas": "DKIM, SPF and IP assumed hit"})

    def on_round_ok(self, now: datetime) -> None:
        """A round in which every connection was accepted: after a pause, add one connection."""
        if self.state not in (PROBING, RAMPING):
            return
        if self.connections < self.max_connections:
            self.connections += 1
            self.state = RAMPING
            self.events.append({"at": now.isoformat(), "event": "ramp",
                                "connections": self.connections})
        if self.connections >= self.max_connections:
            self.state = OPEN


def spam_state(rate: Optional[float]) -> str:
    """ok, paused (0.10% or more) or stopped (0.30% or more)."""
    if rate is None:
        return "ok"
    r = Fraction(rate).limit_denominator(10 ** 9)
    if r >= SPAM_RATE_STOP:
        return "stopped"
    if r >= SPAM_RATE_PAUSE:
        return "paused"
    return "ok"
