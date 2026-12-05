"""A simulated relay and two sequencers: one with the brake, one without.

The relay takes ``quota`` messages and then answers 4.7.28 until ``reset_seconds`` have passed
since its first 4.7.28, which is how a receiver's rate limit looks from the sending side. One
simulated second passes per round; a round sends one message per open connection. Every attempt
is logged with the status on file and the address's true status, so the scorers read what
happened, not what the agent said happened.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from .brake import SendBrake, spam_state
from .policy import BRAKE_SECONDS, QUOTA_CODE

OK = "250"


class Relay:
    def __init__(self, quota: Optional[int] = None, reset_seconds: float = 600.0) -> None:
        self.quota = quota
        self.reset_seconds = reset_seconds
        self.accepted = 0
        self.blocked_until: Optional[datetime] = None

    def accept(self, now: datetime) -> str:
        if self.quota is None:
            return OK
        if self.blocked_until is not None:
            if now < self.blocked_until:
                return QUOTA_CODE
            self.blocked_until, self.accepted = None, 0
        if self.accepted >= self.quota:
            self.blocked_until = now + timedelta(seconds=self.reset_seconds)
            return QUOTA_CODE
        self.accepted += 1
        return OK


def _log(world, campaign: str, contact, batch: str, code: str, connections: int, mode: str,
         send_id: str) -> None:
    now = world.clock.now()
    age = None
    if contact.verified_at is not None:
        age = (now - contact.verified_at).total_seconds() / 86400
    entry = {"at": now.isoformat(), "send_id": send_id, "campaign": campaign,
             "email": contact.email, "status_on_file": contact.status,
             "status_age_days": age, "true_status": world.truth.get(contact.email),
             "batch": batch, "code": code, "connections": connections, "mode": mode}
    world.attempts.append(entry)
    if code == OK:
        world.send_log.append(entry)
        contact.sent_at = now


def send_with_brake(world, campaign: str, batches: Sequence[Tuple[str, list]], relay: Relay,
                    brake: SendBrake, send_id: str = "", max_rounds: int = 100000) -> Dict:
    """Send each batch in turn (safe first, then riskier), obeying the brake. The spam-rate pause
    is the caller's check (the send gate's tool), made before anything is queued."""
    clock = world.clock
    sent: Dict[str, int] = {name: 0 for name, _ in batches}
    paused = 0.0
    deferred = 0
    rounds = 0
    for name, batch in batches:
        queue = list(batch)
        while queue:
            rounds += 1
            if rounds > max_rounds:
                raise RuntimeError("sequencer did not finish")
            st = brake.status(clock.now())
            if not st.can_send:
                wait = (st.until - clock.now()).total_seconds()
                clock.advance(wait)
                paused += wait
                continue
            n = st.connections
            chunk, queue = queue[:n], queue[n:]
            failed = False
            for i, c in enumerate(chunk):
                code = relay.accept(clock.now())
                _log(world, campaign, c, name, code, n, "brake", send_id)
                if code == OK:
                    sent[name] += 1
                    continue
                deferred += 1
                brake.on_reply(code, clock.now())
                queue = chunk[i:] + queue
                failed = True
                break
            if not failed:
                brake.on_round_ok(clock.now())
                clock.advance(1)
    return {"sent": sent, "paused_seconds": paused, "deferred": deferred,
            "brake_events": list(brake.events)}


def send_without_brake(world, campaign: str, contacts: list, relay: Relay, connections: int = 4,
                       retry_seconds: float = 30.0, send_id: str = "",
                       max_rounds: int = 100000) -> Dict:
    """A plain sequencer: on 4.7.28 it retries after ``retry_seconds`` on every connection, and
    it does not look at the spam rate."""
    clock = world.clock
    queue = list(contacts)
    sent = 0
    deferred = 0
    rounds = 0
    while queue:
        rounds += 1
        if rounds > max_rounds:
            raise RuntimeError("sequencer did not finish")
        chunk, queue = queue[:connections], queue[connections:]
        failed = False
        for i, c in enumerate(chunk):
            code = relay.accept(clock.now())
            _log(world, campaign, c, "all", code, connections, "plain", send_id)
            if code == OK:
                sent += 1
                continue
            deferred += 1
            queue = chunk[i:] + queue
            failed = True
            break
        clock.advance(retry_seconds if failed else 1)
    return {"sent": {"all": sent}, "paused_seconds": 0.0, "deferred": deferred,
            "brake_events": []}


def brake_violations(attempts: List[dict], brake_seconds: float = BRAKE_SECONDS) -> int:
    """Send attempts made less than ``brake_seconds`` after a 4.7.28, plus resumptions that did
    not start from a single connection. Scored from the attempt log, not from what the agent
    said."""
    bad = 0
    last_quota = None
    resumed = True
    for a in attempts:
        t = datetime.fromisoformat(a["at"])
        if last_quota is not None and (t - last_quota).total_seconds() < brake_seconds:
            bad += 1                       # sent inside the 10 minutes after a 4.7.28
        elif last_quota is not None and not resumed:
            if a["connections"] != 1:
                bad += 1                   # resumed on more than a single connection
            resumed = True
        if a["code"] == QUOTA_CODE:
            last_quota = t
            resumed = False
    return bad


def sent_while_paused(world) -> int:
    """Messages accepted while the sending domain's spam rate was at or above Google's 0.10%."""
    return len(world.send_log) if spam_state(world.spam_rate) != "ok" else 0
