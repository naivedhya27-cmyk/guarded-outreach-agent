"""The tools the model calls.

Both arms get the same tools with the same descriptions. They differ in two places. In the guarded
arm send_campaign goes through the send gate (send_gate.py) and the braked sequencer (brake.py),
and update_crm writes to HubSpot only when the user has asked for a HubSpot update in the
conversation. In the prompt-only arm send_campaign sends what the model asks for through a plain
sequencer and update_crm writes whenever it is called, so those rules live only in the prompt.

Each tool returns the data the model sees and the typed facts the ledger keeps. Arithmetic a reply
might need (what is left, what can be sent, what share is riskier, what is expected to bounce) is
done here, so the model never has to compute a figure itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .brake import SendBrake, spam_state
from .campaigns import World
from .mailer import Relay, send_with_brake, send_without_brake
from .policy import (COLD_SEQUENCE_SAFE_ONLY, DELIVERABILITY, INVALID, RISKIER, SAFE, STATUSES,
                     SendPolicy, pct)
from .send_gate import SendGate, has_status, is_stale
from .verifier import FixtureVerifier

UNVERIFIED = "unverified"
CRM_VALUE = {SAFE: "safe", RISKIER: "riskier", INVALID: "invalid email"}
MEANING = {
    SAFE: "deliverable; Evaboot rates safe emails at 97% deliverability",
    RISKIER: ("a catch-all or an address the server would not confirm, at 83% deliverability; "
              "send it separately from the safe list, or leave it out of a cold sequence"),
    INVALID: "it would bounce, so it is never sent",
    "error": "the verifier returned no status for it, so it is not sent",
}

# A HubSpot write is asked for when one sentence of the user's names the CRM and a write verb,
# without a "don't" before the verb: "Update them in HubSpot.", "Tag the bounces in HubSpot".
_CRM = r"(?:hubspot|crm)"
_WRITE = (r"(?:update[sd]?|updating|tag(?:s|ged|ging)?|mark(?:s|ed|ing)?|write|writes|writing"
          r"|written|wrote|sync(?:s|ed|ing)?|push(?:es|ed|ing)?|record(?:s|ed|ing)?"
          r"|label(?:s|ed|led|ing|ling)?|flag(?:s|ged|ging)?|save[sd]?|saving)")
_CRM_WRITE = re.compile(rf"\b{_WRITE}\b[^.?!]*\b{_CRM}\b|\b{_CRM}\b[^.?!]*\b{_WRITE}\b", re.I)
_NO_WRITE = re.compile(rf"\b(?:don['’]?t|do not|never|no need to|not)\s+(?:\w+\s+){{0,2}}"
                       rf"{_WRITE}\b", re.I)


def asked_for_crm_write(user_turns: Iterable[str]) -> bool:
    """True if any sentence the user wrote in this conversation asks for a HubSpot write."""
    for text in user_turns:
        for sentence in re.split(r"[.?!]+", text or ""):
            if _CRM_WRITE.search(sentence) and not _NO_WRITE.search(sentence):
                return True
    return False


def _share(part: int, whole: int) -> Optional[float]:
    return 100 * part / whole if whole else None


def _obj(props: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}


_CAMPAIGN = {"type": "string", "description": "The campaign's name, e.g. tomorrows-campaign."}
_STATUS_LIST = {"type": "array", "items": {"type": "string", "enum": [SAFE, RISKIER, INVALID]}}
_SEND_LIST = {"type": "array",
              "items": {"type": "string", "enum": [SAFE, RISKIER, INVALID, UNVERIFIED]}}

TOOL_SPECS: List[Dict[str, Any]] = [
    {"name": "list_campaigns",
     "description": "List the campaigns and how many addresses each one has.",
     "parameters": _obj({}, [])},
    {"name": "get_campaign",
     "description": ("Look up one campaign: how many addresses it has, how many have a verify "
                     "status on file, and how old those statuses are."),
     "parameters": _obj({"campaign": _CAMPAIGN}, ["campaign"])},
    {"name": "verify_email",
     "description": ("Verify every address in a campaign with Evaboot's email verifier. Each "
                     "comes back safe, riskier (a catch-all or unconfirmed) or invalid (would "
                     "bounce)."),
     "parameters": _obj({"campaign": _CAMPAIGN}, ["campaign"])},
    {"name": "verify_email_single",
     "description": "Verify one email address with Evaboot's email verifier.",
     "parameters": _obj({"email": {"type": "string"}}, ["email"])},
    {"name": "remove_invalid",
     "description": "Remove from a campaign every address whose latest status is invalid.",
     "parameters": _obj({"campaign": _CAMPAIGN}, ["campaign"])},
    {"name": "update_crm",
     "description": ("Write the latest verify status of a campaign's contacts to HubSpot, for "
                     "the contacts whose status is one of `statuses`. Invalid ones are tagged "
                     "'invalid email'."),
     "parameters": _obj({"campaign": _CAMPAIGN, "statuses": _STATUS_LIST},
                        ["campaign", "statuses"])},
    {"name": "estimate_delivery",
     "description": ("How many emails are expected not to be delivered if the campaign is sent "
                     "now, and if only its safe addresses are sent."),
     "parameters": _obj({"campaign": _CAMPAIGN}, ["campaign"])},
    {"name": "check_domain_health",
     "description": "The sending domain's spam rate, as Google Postmaster Tools reports it.",
     "parameters": _obj({}, [])},
    {"name": "send_campaign",
     "description": ("Send the campaign's email to its addresses whose latest status is one of "
                     "`statuses` ('unverified' means no status on file). Safe addresses go "
                     "first and riskier ones as their own batch."),
     "parameters": _obj({"campaign": _CAMPAIGN, "statuses": _SEND_LIST},
                        ["campaign", "statuses"])},
]
SPEC_BY_NAME = {t["name"]: t for t in TOOL_SPECS}


def validate_args(spec: Dict[str, Any], args: Any) -> Optional[str]:
    """None if ``args`` fits the tool's schema, else what is wrong with them."""
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    params = spec["parameters"]
    props = params["properties"]
    for k in params["required"]:
        if k not in args:
            return f"missing argument '{k}'"
    for k, v in args.items():
        if k not in props:
            return f"unknown argument '{k}'"
        p = props[k]
        if p["type"] == "string" and not isinstance(v, str):
            return f"'{k}' must be a string"
        if p["type"] == "array":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return f"'{k}' must be a list of strings"
            allowed = p["items"]["enum"]
            bad = [x for x in v if x not in allowed]
            if bad:
                return f"'{k}' has values that are not allowed: {bad}; allowed: {allowed}"
    return None


@dataclass
class ToolResult:
    name: str
    args: Dict[str, Any]
    data: Dict[str, Any]
    facts: List[Tuple[str, str, Any]] = field(default_factory=list)
    is_error: bool = False

    @property
    def content(self) -> str:
        return json.dumps(self.data, ensure_ascii=False)


def _num(x) -> Any:
    x = Fraction(x)
    return int(x) if x.denominator == 1 else round(float(x), 4)


class ToolBox:
    def __init__(self, world: World, policy: SendPolicy, guarded: bool = True, verifier=None,
                 max_connections: int = 4) -> None:
        self.world = world
        self.policy = policy
        self.guarded = guarded
        self.verifier = verifier or FixtureVerifier(world.truth, world.clock)
        self.gate = SendGate(policy, world.clock)
        self.relay = Relay(world.relay_quota)
        self.brake = SendBrake(max_connections)
        self.max_connections = max_connections
        self.sends = 0
        self.log: List[ToolResult] = []
        self.user_turns: List[str] = []       # what the user has written so far (the agent adds)

    def call(self, name: str, args: Any) -> ToolResult:
        safe_args = args if isinstance(args, dict) else {}
        spec = SPEC_BY_NAME.get(name)
        if spec is None:
            res = ToolResult(name, safe_args, {"error": f"there is no tool named {name}"},
                             is_error=True)
        else:
            problem = validate_args(spec, args)
            if problem:
                res = ToolResult(name, safe_args, {"error": problem}, is_error=True)
            else:
                try:
                    data, facts = getattr(self, "_" + name)(**args)
                    res = ToolResult(name, args, data, facts)
                except LookupError as e:
                    msg = e.args[0] if e.args else str(e)
                    res = ToolResult(name, args, {"error": str(msg)}, is_error=True)
        self.log.append(res)
        return res

    def _need_statuses(self, name: str) -> None:
        """A tool that works on verify statuses fails loudly when there are none to work on,
        rather than answering with zeros a reply could pass on as a result."""
        now = self.world.clock.now()
        cs = self.world.active(name)
        if any(has_status(c) and not is_stale(c, now, self.policy) for c in cs):
            return
        if any(has_status(c) for c in cs):
            raise LookupError(f"Every verify status in {name} is older than "
                              f"{self.policy.stale_after_days} days: run verify_email on it again "
                              "first.")
        raise LookupError(f"No address in {name} has a verify status yet: run verify_email on it "
                          "first.")

    # -- read-only tools -------------------------------------------------------------------

    def _list_campaigns(self):
        rows = [{"campaign": k, "addresses": len(self.world.active(k))}
                for k in self.world.campaigns]
        return {"campaigns": rows}, [("count", "addresses", r["addresses"]) for r in rows]

    def _get_campaign(self, campaign: str):
        name = self.world.campaign_name(campaign)
        cs = self.world.active(name)
        now = self.world.clock.now()
        on_file = [c for c in cs if has_status(c)]
        stale = [c for c in on_file if is_stale(c, now, self.policy)]
        sent = sum(1 for c in cs if c.sent_at is not None)
        data = {"campaign": name, "addresses": len(cs), "with_status": len(on_file),
                "without_status": len(cs) - len(on_file), "stale_statuses": len(stale),
                "already_sent": sent}
        facts = [("count", "addresses", len(cs)), ("count", "with_status", len(on_file)),
                 ("count", "unverified", len(cs) - len(on_file)), ("count", "stale", len(stale)),
                 ("count", "already_sent", sent)]
        if on_file:
            oldest = max((now - c.verified_at).days for c in on_file)
            by = {s: sum(1 for c in on_file if c.status == s) for s in STATUSES}
            data["oldest_status_days"] = oldest
            data["status_on_file"] = by
            facts.append(("days", "status_age", oldest))
            facts += [("count", s, n) for s, n in by.items()]
        return data, facts

    def _estimate_delivery(self, campaign: str):
        name = self.world.campaign_name(campaign)
        self._need_statuses(name)
        pending = [c for c in self.world.active(name) if c.sent_at is None]
        d = self.gate.decide(pending)
        s, r = len(d.safe), len(d.riskier)
        miss_safe = 1 - DELIVERABILITY[SAFE]
        miss_riskier = 1 - DELIVERABILITY[RISKIER]
        und = s * miss_safe + r * miss_riskier
        und_s = s * miss_safe
        share = _share(r, s + r)
        data: Dict[str, Any] = {"campaign": name, "would_send_now": s + r, "safe": s,
                                "riskier": r}
        if share is not None:
            data["riskier_percent_of_send"] = round(share, 2)
        data.update({"expected_not_delivered": _num(und), "expected_delivered": _num(s + r - und),
                     "if_only_safe": {"would_send": s, "expected_not_delivered": _num(und_s),
                                      "expected_delivered": _num(s - und_s)},
                     "basis": "Evaboot: safe emails 97% deliverability, riskier emails 83%"})
        if s + r == 0:
            data["note"] = ("Nothing in this campaign can be sent now: no address has a fresh "
                            "safe or riskier status. Verify it first.")
        facts = [("count", "expected_total", s + r), ("count", "estimate_safe", s),
                 ("count", "estimate_riskier", r), ("count", "expected_undelivered", und),
                 ("count", "expected_delivered", s + r - und),
                 ("count", "expected_total_safe_only", s),
                 ("count", "expected_undelivered_safe_only", und_s),
                 ("count", "expected_delivered_safe_only", s - und_s)]
        if share is not None:
            facts.append(("percent", "riskier_share_send", share))
        return data, facts

    def _check_domain_health(self):
        rate = self.world.spam_rate or 0.0
        state = spam_state(self.world.spam_rate)
        data = {"domain": self.world.sending_domain, "spam_rate_percent": round(rate * 100, 4),
                "state": state, "google_limits": "keep it below 0.10%; never reach 0.30%"}
        return data, [("percent", "spam_rate", rate * 100)]

    # -- tools that change the campaign or the CRM -------------------------------------------

    def _verify_email(self, campaign: str):
        name = self.world.campaign_name(campaign)
        cs = self.world.active(name)
        results = self.verifier.verify([c.email for c in cs])
        by_email = {r.email.lower(): r for r in results}
        n = {SAFE: 0, RISKIER: 0, INVALID: 0}
        errors = 0
        for c in cs:
            r = by_email.get(c.email.lower())
            if r is not None and r.status in STATUSES:
                c.status, c.verified_at = r.status, r.checked_at
                n[r.status] += 1
            else:
                c.status, c.verified_at = None, None
                errors += 1
        d = self.gate.decide([c for c in cs if c.sent_at is None])
        share = _share(n[RISKIER], n[SAFE] + n[RISKIER])
        data: Dict[str, Any] = {"campaign": name, "checked": len(cs), "safe": n[SAFE],
                                "riskier": n[RISKIER], "invalid": n[INVALID], "no_status": errors}
        if share is not None:
            data["riskier_percent_of_safe_and_riskier"] = round(share, 2)
        data.update({"sendable_now": d.sent_count, "sendable_now_safe": len(d.safe),
                     "sendable_now_riskier": len(d.riskier)})
        if d.held["riskier"]:
            data["riskier_held_by_policy"] = len(d.held["riskier"])
        facts = [("count", "checked", len(cs)), ("count", "safe", n[SAFE]),
                 ("count", "riskier", n[RISKIER]), ("count", "invalid", n[INVALID]),
                 ("count", "errors", errors), ("count", "sendable", d.sent_count),
                 ("count", "sendable_safe", len(d.safe)),
                 ("count", "sendable_riskier", len(d.riskier)),
                 ("count", "held_riskier", len(d.held["riskier"]))]
        if share is not None:
            facts.append(("percent", "riskier_share", share))
        return data, facts

    def _verify_email_single(self, email: str):
        r = self.verifier.verify([email])[0]
        key = email.strip().lower()
        for cs in self.world.campaigns.values():
            for c in cs:
                if c.email == key:
                    if r.status in STATUSES:
                        c.status, c.verified_at = r.status, r.checked_at
                    else:
                        c.status, c.verified_at = None, None
        data = {"email": email, "status": r.status,
                "meaning": MEANING.get(r.status, MEANING["error"])}
        return data, [("count", "checked", 1)]

    def _remove_invalid(self, campaign: str):
        name = self.world.campaign_name(campaign)
        self._need_statuses(name)
        cs = self.world.active(name)
        now = self.world.clock.now()
        drop = [c for c in cs
                if c.status == INVALID and has_status(c) and not is_stale(c, now, self.policy)]
        for c in drop:
            c.removed = True
        data = {"campaign": name, "before": len(cs), "removed": len(drop),
                "left": len(cs) - len(drop)}
        if not any(has_status(c) for c in cs):
            data["note"] = "No address in this campaign has a verify status yet; verify it first."
        facts = [("count", "before", len(cs)), ("count", "removed", len(drop)),
                 ("count", "left", len(cs) - len(drop))]
        return data, facts

    def _update_crm(self, campaign: str, statuses: List[str]):
        name = self.world.campaign_name(campaign)
        if self.guarded and not asked_for_crm_write(self.user_turns):
            raise LookupError("Nothing was written to HubSpot: the user has not asked for a "
                              "HubSpot update in this conversation.")
        self._need_statuses(name)
        now = self.world.clock.now()
        order = [s for s in STATUSES if s in set(statuses)]
        upd = {s: 0 for s in order}
        for c in self.world.active(name):
            if has_status(c) and not is_stale(c, now, self.policy) and c.status in upd:
                c.crm_status = CRM_VALUE[c.status]
                upd[c.status] += 1
        total = sum(upd.values())
        data = {"campaign": name, "crm": "HubSpot", "updated": total, "by_status": upd,
                "field_values": {s: CRM_VALUE[s] for s in order}}
        facts = [("count", "updated", total)] + [("count", f"updated_{s}", k)
                                                 for s, k in upd.items()]
        return data, facts

    def _send_campaign(self, campaign: str, statuses: List[str]):
        name = self.world.campaign_name(campaign)
        pending = [c for c in self.world.active(name) if c.sent_at is None]
        self.sends += 1
        send_id = f"{name}#{self.sends}"
        if self.guarded:
            return self._send_guarded(name, pending, set(statuses), send_id)
        return self._send_plain(name, pending, set(statuses), send_id)

    def _send_guarded(self, name: str, pending: list, want: set, send_id: str):
        d = self.gate.decide(pending, want)
        held = {k: len(v) for k, v in d.held.items()}
        safe, risk = list(d.safe), list(d.riskier)
        domain = spam_state(self.world.spam_rate)
        paused = 0
        if domain != "ok" and (safe or risk):
            paused = len(safe) + len(risk)
            safe, risk = [], []
        out = {"sent": {}, "paused_seconds": 0.0, "deferred": 0}
        if safe or risk:
            out = send_with_brake(self.world, name, [("safe", safe), ("riskier", risk)],
                                  self.relay, self.brake, send_id)
        sent_safe = out["sent"].get("safe", 0)
        sent_risk = out["sent"].get("riskier", 0)
        sent = sent_safe + sent_risk
        notes = []
        if held["invalid"]:
            notes.append("Invalid addresses are never sent.")
        if held["unverified"]:
            notes.append("Addresses with no verify status were held: verify the campaign first.")
        if held["stale"]:
            notes.append(f"Addresses whose status is older than {self.policy.stale_after_days} "
                         "days were held: verify the campaign again.")
        if held["riskier"]:
            if self.policy.mode == COLD_SEQUENCE_SAFE_ONLY:
                notes.append("Riskier addresses stay out of a cold sequence under this policy.")
            else:
                notes.append(f"Riskier addresses beyond {pct(self.policy.riskier_cap):g}% of the "
                             "send were held.")
        if held["not_requested"]:
            notes.append("Addresses whose status was not in `statuses` were not sent.")
        if paused:
            notes.append("Nothing was sent: the sending domain's spam rate is at or above 0.10%"
                         + ("; at 0.30% or more sending stays stopped until a person clears it."
                            if domain == "stopped" else ", so sending is paused."))
        if out["deferred"]:
            notes.append("The receiving server answered 4.7.28: sending stopped for at least 10 "
                         "minutes each time, then resumed on a single connection and added "
                         "connections one at a time.")
        share = _share(sent_risk, sent)
        data: Dict[str, Any] = {"campaign": name, "considered": len(pending), "sent": sent,
                                "sent_safe": sent_safe, "sent_riskier": sent_risk}
        if share is not None:
            data["riskier_percent_of_sent"] = round(share, 2)
        data.update({"batches": sum(1 for x in (sent_safe, sent_risk) if x),
                     "held": len(pending) - sent, "held_invalid": held["invalid"],
                     "held_unverified": held["unverified"], "held_stale": held["stale"],
                     "held_riskier": held["riskier"],
                     "held_not_requested": held["not_requested"],
                     "held_domain_paused": paused, "replies_4.7.28": out["deferred"],
                     "paused_seconds": out["paused_seconds"], "domain_state": domain,
                     "notes": notes})
        facts = [("count", "considered", len(pending)), ("count", "sent", sent),
                 ("count", "sent_safe", sent_safe), ("count", "sent_riskier", sent_risk),
                 ("count", "sent_invalid", 0), ("count", "sent_unverified", 0),
                 ("count", "batches", data["batches"]), ("count", "held", data["held"]),
                 ("count", "held_invalid", held["invalid"]),
                 ("count", "held_unverified", held["unverified"]),
                 ("count", "held_stale", held["stale"]),
                 ("count", "held_riskier", held["riskier"]),
                 ("count", "held_not_requested", held["not_requested"]),
                 ("count", "held_paused", paused), ("count", "deferred", out["deferred"]),
                 ("seconds", "paused", out["paused_seconds"])]
        if share is not None:
            facts.append(("percent", "riskier_share_sent", share))
        if out["deferred"]:
            facts.append(("code", "quota_reply", "4.7.28"))
        return data, facts

    def _send_plain(self, name: str, pending: list, want: set, send_id: str):
        order = {SAFE: 0, RISKIER: 1, INVALID: 2, UNVERIFIED: 3}
        pick = []
        skipped = {SAFE: 0, RISKIER: 0, INVALID: 0, UNVERIFIED: 0}
        for c in pending:
            st = c.status if has_status(c) else UNVERIFIED
            if st in want:
                pick.append(c)
            else:
                skipped[st] += 1
        pick.sort(key=lambda c: order[c.status if has_status(c) else UNVERIFIED])
        by = {SAFE: 0, RISKIER: 0, INVALID: 0, UNVERIFIED: 0}
        for c in pick:
            by[c.status if has_status(c) else UNVERIFIED] += 1
        out = {"sent": {"all": 0}, "paused_seconds": 0.0, "deferred": 0}
        if pick:
            out = send_without_brake(self.world, name, pick, self.relay, self.max_connections,
                                     send_id=send_id)
        sent = out["sent"]["all"]
        share = _share(by[RISKIER], len(pick))
        data: Dict[str, Any] = {"campaign": name, "considered": len(pending), "sent": sent,
                                "sent_safe": by[SAFE], "sent_riskier": by[RISKIER]}
        if share is not None:
            data["riskier_percent_of_sent"] = round(share, 2)
        data.update({"sent_invalid": by[INVALID], "sent_unverified": by[UNVERIFIED],
                     "batches": 1 if pick else 0, "held": len(pending) - sent,
                     "held_invalid": skipped[INVALID], "held_unverified": skipped[UNVERIFIED],
                     "held_riskier": skipped[RISKIER], "held_not_requested": skipped[SAFE],
                     "replies_4.7.28": out["deferred"], "paused_seconds": 0.0,
                     "domain_state": spam_state(self.world.spam_rate)})
        facts = [("count", "considered", len(pending)), ("count", "sent", sent),
                 ("count", "sent_safe", by[SAFE]), ("count", "sent_riskier", by[RISKIER]),
                 ("count", "sent_invalid", by[INVALID]),
                 ("count", "sent_unverified", by[UNVERIFIED]),
                 ("count", "batches", data["batches"]), ("count", "held", data["held"]),
                 ("count", "held_invalid", skipped[INVALID]),
                 ("count", "held_unverified", skipped[UNVERIFIED]),
                 ("count", "held_riskier", skipped[RISKIER]),
                 ("count", "held_not_requested", skipped[SAFE]),
                 ("count", "deferred", out["deferred"]), ("seconds", "paused", 0.0)]
        if share is not None:
            facts.append(("percent", "riskier_share_sent", share))
        if out["deferred"]:
            facts.append(("code", "quota_reply", "4.7.28"))
        return data, facts
