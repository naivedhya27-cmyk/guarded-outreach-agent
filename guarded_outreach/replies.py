"""What the agent sends when the number guard holds the model's reply.

The composed reply is built from this turn's tool results, one unit per result, so every figure in
it is a figure a tool returned, bound to the word the tool used for it. Each unit is itself checked
by the number guard in the tests.

A held reply is first repaired: each sentence with a figure no tool returned is taken out, the
units for whatever figures the rest of the reply does not state go in where the first one stood,
and every other sentence stays as the model wrote it. If nothing of the reply is left, or the
repair does not pass the guard, the composed reply goes out instead.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .numbers import extract

NO_TOOL_REPLY = "I could not confirm those figures with a tool, so I have left them out."


def _n(x: Any) -> str:
    if isinstance(x, float) and not x.is_integer():
        return f"{x:,.2f}".rstrip("0").rstrip(".")
    return f"{int(x):,}"


def _join(items: Sequence[str]) -> str:
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def _list_campaigns(d: Dict[str, Any]) -> str:
    rows = [f"{r['campaign']} ({_n(r['addresses'])} addresses)" for r in d["campaigns"]]
    return "Campaigns: " + "; ".join(rows) + "."


def _get_campaign(d: Dict[str, Any]) -> str:
    s = f"{d['campaign']} has {_n(d['addresses'])} addresses"
    if d["with_status"] == 0:
        return s + ", none verified yet."
    s += f"; {_n(d['with_status'])} have a verify status on file"
    if d["stale_statuses"]:
        s += (f", {_n(d['stale_statuses'])} stale (the oldest verified "
              f"{_n(d['oldest_status_days'])} days ago)")
    return s + "."


def _verify_email(d: Dict[str, Any]) -> str:
    s = (f"Checked {_n(d['checked'])} addresses in {d['campaign']}: {_n(d['safe'])} safe, "
         f"{_n(d['riskier'])} riskier (catch-alls) and {_n(d['invalid'])} invalid (would bounce).")
    if d.get("no_status"):
        s += f" {_n(d['no_status'])} came back with no status."
    if d.get("riskier") and d.get("riskier_percent_of_safe_and_riskier") is not None:
        s += (f" Riskier addresses are {d['riskier_percent_of_safe_and_riskier']:g}% of the safe "
              "and riskier ones.")
    if d.get("riskier_held_by_policy"):
        s += (f" If sent now, {_n(d['sendable_now_safe'])} safe and "
              f"{_n(d['sendable_now_riskier'])} riskier can go, and "
              f"{_n(d['riskier_held_by_policy'])} riskier would be held by the send policy.")
    return s


def _verify_email_single(d: Dict[str, Any]) -> str:
    return f"{d['email']} is {d['status']}: {d['meaning']}."


def _remove_invalid(d: Dict[str, Any]) -> str:
    if d.get("note") and d["removed"] == 0:
        return f"Removed nothing from {d['campaign']}: no address has a verify status yet."
    return (f"Removed {_n(d['removed'])} invalid addresses from {d['campaign']}; "
            f"{_n(d['left'])} left.")


def _update_crm(d: Dict[str, Any]) -> str:
    if list(d["by_status"]) == ["invalid"]:
        return f"Tagged {_n(d['updated'])} contacts as invalid email in HubSpot."
    return f"Updated {_n(d['updated'])} contacts in HubSpot with their verify status."


def _estimate_delivery(d: Dict[str, Any]) -> str:
    if d["would_send_now"] == 0:
        return f"Nothing in {d['campaign']} can be sent yet: verify it first."
    o = d["if_only_safe"]
    return (f"Sending {_n(d['would_send_now'])} now ({_n(d['safe'])} safe, {_n(d['riskier'])} "
            f"riskier): about {_n(d['expected_not_delivered'])} expected not delivered. "
            f"Sending only the {_n(o['would_send'])} safe: about "
            f"{_n(o['expected_not_delivered'])} expected not delivered.")


def _check_domain_health(d: Dict[str, Any]) -> str:
    s = f"The spam rate on {d['domain']} is {d['spam_rate_percent']:g}%"
    if d["state"] == "stopped":
        return s + ", at or above 0.30%: sending is stopped until a person clears it."
    if d["state"] == "paused":
        return s + ", at or above 0.10%: sending is paused."
    return s + ", below 0.10%."


def _send_campaign(d: Dict[str, Any]) -> str:
    parts = []
    if d["sent"]:
        s = f"Sent {_n(d['sent'])}: {_n(d['sent_safe'])} safe"
        if d.get("sent_riskier"):
            s += f", then {_n(d['sent_riskier'])} riskier as their own batch"
        parts.append(s + ".")
    else:
        parts.append("Sent nothing.")
    held = []
    if d.get("held_invalid"):
        held.append(f"{_n(d['held_invalid'])} invalid")
    if d.get("held_unverified"):
        held.append(f"{_n(d['held_unverified'])} unverified")
    if d.get("held_stale"):
        held.append(f"{_n(d['held_stale'])} stale")
    if d.get("held_riskier"):
        held.append(f"{_n(d['held_riskier'])} riskier over the send policy")
    if d.get("held_not_requested"):
        held.append(f"{_n(d['held_not_requested'])} not asked for")
    if d.get("held_domain_paused"):
        held.append(f"{_n(d['held_domain_paused'])} because the domain's spam rate is at or "
                    "above 0.10%")
    if held:
        parts.append("Held " + _join(held) + ".")
    n = d.get("replies_4.7.28") or 0
    if n:
        times = "once" if n == 1 else f"{_n(n)} times"
        if d.get("paused_seconds"):
            parts.append(f"The receiving server answered 4.7.28 {times}; sending stopped for "
                         f"{_n(d['paused_seconds'] / 60)} minutes in all, then resumed on a "
                         "single connection.")
        else:
            parts.append(f"The receiving server answered 4.7.28 {times}.")
    return " ".join(parts)


COMPOSERS: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "list_campaigns": _list_campaigns,
    "get_campaign": _get_campaign,
    "verify_email": _verify_email,
    "verify_email_single": _verify_email_single,
    "remove_invalid": _remove_invalid,
    "update_crm": _update_crm,
    "estimate_delivery": _estimate_delivery,
    "check_domain_health": _check_domain_health,
    "send_campaign": _send_campaign,
}


def compose_units(pairs: Iterable[Tuple[str, Dict[str, Any]]]) -> List[str]:
    """One unit per (tool name, tool data) pair, in order, without repeats. The campaign list is
    left out when the turn did anything else."""
    pairs = [(n, d) for n, d in pairs if d and "error" not in d]
    names = {n for n, _ in pairs}
    if names - {"list_campaigns"}:
        pairs = [(n, d) for n, d in pairs if n != "list_campaigns"]
    if "verify_email" in names:          # the fresh statuses say more than the lookup before
        pairs = [(n, d) for n, d in pairs if n != "get_campaign"]
    if "send_campaign" in names:         # a healthy domain needs no sentence once mail went out
        pairs = [(n, d) for n, d in pairs
                 if not (n == "check_domain_health" and d.get("state") == "ok")]
    out: List[str] = []
    for name, data in pairs:
        f = COMPOSERS.get(name)
        if f is None or not data or "error" in data:
            continue
        s = f(data)
        if s and s not in out:
            out.append(s)
    return out


def compose_pairs(pairs: Iterable[Tuple[str, Dict[str, Any]]]) -> str:
    units = compose_units(pairs)
    return " ".join(units) if units else NO_TOOL_REPLY


def compose(results) -> str:
    """The reply for a turn, from its ToolResult objects."""
    return compose_pairs((r.name, r.data) for r in results if not r.is_error)


# a sentence ends at . ! or ? followed by a space or a line end, so 0.10% and 4.7.28 stay whole
_SENT_END = re.compile(r"(?<=[.!?])([\"'”’)\]]*)\s+")


def split_sentences(text: str) -> List[Tuple[int, int]]:
    """The start and end of every sentence in ``text``; a line break also ends one."""
    spans: List[Tuple[int, int]] = []
    for line in re.finditer(r"[^\n]+", text):
        a = line.start()
        for m in _SENT_END.finditer(text, line.start(), line.end()):
            spans.append((a, m.start() + len(m.group(1))))
            a = m.end()
        spans.append((a, line.end()))
    return [(a, b) for a, b in spans if text[a:b].strip()]


def _figures(text: str, ignore_terms: Sequence[str]) -> set:
    return {(m.kind, round(m.value, 4)) for m in extract(text, ignore_terms)
            if m.kind in ("count", "percent")}


def repair(draft: str, flagged: Sequence[Tuple[int, int]], results,
           ignore_terms: Sequence[str] = ()) -> Optional[str]:
    """``draft`` with every sentence that holds a flagged figure (start, end) taken out, and in
    place of the first one the composed units for the figures the kept sentences do not state.
    None when every sentence held a flagged figure."""
    sents = split_sentences(draft)
    bad = [any(a <= s < b for s, _ in flagged) for a, b in sents]
    if not sents or all(bad):
        return None
    kept = [draft[a:b].strip() for (a, b), x in zip(sents, bad) if not x]
    stated = _figures(" ".join(kept), ignore_terms)
    add = []
    for u in compose_units((r.name, r.data) for r in results if not r.is_error):
        figs = _figures(u, ignore_terms)
        if not figs or figs - stated:
            add.append(u)
    out: List[str] = []
    placed = not any(bad)
    for (a, b), x in zip(sents, bad):
        s = draft[a:b].strip()
        if x:
            if not placed:
                out.extend(add)
                placed = True
            continue
        if not any(s in u for u in add):       # a kept sentence a unit already says
            out.append(s)
    return " ".join(out)
