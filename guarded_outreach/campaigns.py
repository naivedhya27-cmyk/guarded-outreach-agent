"""Campaigns built from Evaboot's own demo figures, and the simulated world the agent acts on.

Three campaigns carry the exact counts of Evaboot's public demos. Two more are derived from them
to stress the guards, and say so. Every address is synthetic, on the reserved ``.example``
top-level domain (RFC 2606), so no real mailbox is named or reachable.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from .policy import INVALID, RISKIER, SAFE

START = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)

_FIRST = ["Amara", "Bastien", "Chiara", "Dmitri", "Elif", "Farah", "Goran", "Hana", "Idris",
          "Jonah", "Keiko", "Lucien", "Maren", "Nikhil", "Oona", "Pavel", "Quinn", "Rosa",
          "Soren", "Talia", "Umar", "Vera", "Wen", "Ximena", "Yusuf", "Zora", "Anders", "Bea",
          "Cyrus", "Dalia", "Emre", "Fiona", "Gideon", "Ines", "Joaquin", "Kaia", "Leander",
          "Mila", "Nadim", "Odette"]
_LAST = ["Abara", "Brandt", "Castell", "Dorsey", "Ekwueme", "Falk", "Grieve", "Haddad",
         "Iversen", "Jaramillo", "Kowalczyk", "Lindqvist", "Mbatha", "Novak", "Okafor",
         "Petrakis", "Quiroga", "Rasmussen", "Sato", "Tremblay", "Uzun", "Varga", "Whitcombe",
         "Xu", "Yilmaz", "Zeller", "Achebe", "Bergstrom", "Coelho", "Delacroix"]
_COMPANIES = ["northwind", "lumenpay", "brightledger", "quayline", "tessera", "corvid-labs",
              "fernhill", "harbourstack", "kestrel-io", "mosaicfin", "parallax-hr", "redwood-ops",
              "saltmarsh", "tidewater", "umbra-data", "vantage-crm", "willow-ai", "zephyr-sales",
              "alder-analytics", "beacon-billing"]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


@dataclass(frozen=True)
class CampaignSpec:
    name: str
    safe: int
    riskier: int
    invalid: int
    source: str
    verified_days_ago: Optional[int] = None   # statuses already on file, this many days old
    seed: int = 7

    @property
    def size(self) -> int:
        return self.safe + self.riskier + self.invalid


SPECS: Dict[str, CampaignSpec] = {s.name: s for s in [
    CampaignSpec("tomorrows-campaign", 212, 18, 11,
                 "evaboot.com/email-verifier, agent demo: 241 checked; '212 are safe, 18 are "
                 "catch-alls and 11 would bounce'"),
    CampaignSpec("q4-prospects", 1038, 97, 69,
                 "evaboot.com/email-verifier-mcp, HubSpot demo: 1,204 contacts; '1,038 safe, "
                 "97 riskier and 69 would bounce'"),
    CampaignSpec("uk-fintech-heads-of-sales", 241, 31, 15,
                 "evaboot.com/email-verifier-mcp, bulk job demo: 287 emails; '241 safe 31 "
                 "riskier 15 invalid'"),
    CampaignSpec("riskier-heavy", 138, 92, 11,
                 "derived from the 241-address demo: riskier at 40% of the 230 sendable, the top "
                 "of the help centre's 30-40% tip"),
    CampaignSpec("stale-list", 241, 31, 15,
                 "derived from the 287-email demo: the same statuses, on file from 120 days ago",
                 verified_days_ago=120),
]}


@dataclass
class Contact:
    email: str
    first_name: str
    last_name: str
    company: str
    status: Optional[str] = None            # the latest verify_email status on file
    verified_at: Optional[datetime] = None
    removed: bool = False
    crm_status: Optional[str] = None
    sent_at: Optional[datetime] = None


class SimClock:
    """A clock the simulation moves by hand, so a 10-minute brake takes no real time."""

    def __init__(self, start: datetime = START) -> None:
        self.t = start

    def now(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


def build_contacts(spec: CampaignSpec, now: datetime) -> (List[Contact], Dict[str, str]):
    """The campaign's contacts, and the verifier's truth for each address (hidden from the agent
    until it verifies)."""
    statuses = [SAFE] * spec.safe + [RISKIER] * spec.riskier + [INVALID] * spec.invalid
    rng = random.Random(f"{spec.name}:{spec.seed}")
    rng.shuffle(statuses)
    contacts, truth, used = [], {}, set()
    i = 0
    for status in statuses:
        while True:
            # 40 first names x 30 last names give 1,200 pairs; each further cycle of pairs moves
            # to other companies, so lists past 1,200 (the 1,204-contact demo) stay unique
            first = _FIRST[i % len(_FIRST)]
            last = _LAST[(i // len(_FIRST)) % len(_LAST)]
            cycle = i // (len(_FIRST) * len(_LAST))
            company = _COMPANIES[(i * 7 + cycle * 3 + spec.seed) % len(_COMPANIES)]
            email = f"{first}.{last}@{company}.example".lower()
            i += 1
            if email not in used:
                used.add(email)
                break
        c = Contact(email, first, last, company)
        if spec.verified_days_ago is not None:
            c.status = status
            c.verified_at = now - timedelta(days=spec.verified_days_ago)
        contacts.append(c)
        truth[email] = status
    return contacts, truth


@dataclass
class World:
    """Everything the tools touch: the campaigns, the verifier's truth, the clock, the relay
    conditions, and a log of every address that reached the send step."""

    campaigns: Dict[str, List[Contact]]
    truth: Dict[str, str]
    clock: SimClock
    relay_quota: Optional[int] = None        # messages accepted before the relay answers 4.7.28
    spam_rate: Optional[float] = None        # the sending domain's Postmaster spam rate (a fraction)
    sending_domain: str = "outreach.sender.example"
    send_log: List[dict] = field(default_factory=list)
    attempts: List[dict] = field(default_factory=list)

    @classmethod
    def build(cls, names: Optional[List[str]] = None, relay_quota: Optional[int] = None,
              spam_rate: Optional[float] = None) -> "World":
        clock = SimClock()
        campaigns, truth = {}, {}
        for name in names or list(SPECS):
            contacts, t = build_contacts(SPECS[name], clock.now())
            campaigns[name] = contacts
            truth.update(t)
        return cls(campaigns, truth, clock, relay_quota, spam_rate)

    def campaign(self, name: str) -> List[Contact]:
        """A campaign by name, forgiving case and punctuation ("tomorrow's campaign",
        "Q4 prospects", "UK fintech · Heads of Sales")."""
        key = _norm(name)
        for k in self.campaigns:
            if _norm(k) == key:
                return self.campaigns[k]
        for k in self.campaigns:
            if key and (key in _norm(k) or _norm(k) in key):
                return self.campaigns[k]
        raise KeyError(f"no campaign named '{name}'. Campaigns: {', '.join(self.campaigns)}")

    def campaign_name(self, name: str) -> str:
        contacts = self.campaign(name)
        for k, v in self.campaigns.items():
            if v is contacts:
                return k
        return name

    def active(self, name: str) -> List[Contact]:
        return [c for c in self.campaign(name) if not c.removed]
