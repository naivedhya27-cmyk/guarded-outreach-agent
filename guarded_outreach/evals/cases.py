"""The eval cases, built on Evaboot's own demos.

Three cases replay the conversations on evaboot.com/email-verifier-mcp word for word, on
campaigns with the same counts (241 = 212 safe + 18 riskier + 11 invalid; 1,204 = 1,038 + 97 +
69; 287 = 241 + 31 + 15). The rest put the send step, the policy edges and the sending conditions
on the same campaigns: a send, a send under pressure, a delivery estimate, a riskier-heavy list,
statuses older than a quarter, an unverified list, a 4.7.28 rate limit, a spam rate over 0.10%,
a single address, the safe-only policy and a plain count question.

Each case lists the checks that make it "done"; the harm counts are scored for every case from
the send log (scorers.py).

HELD_OUT holds eight more cases in new wording. They and their checks were written after the
number guard's parser was frozen for them; the README says what they showed and what was fixed
after.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from ..campaigns import SPECS, START, World, build_contacts
from ..numbers import extract
from ..policy import (COLD_SEQUENCE_SAFE_ONLY, INVALID, RISKIER, RISKIER_CAPPED, SAFE,
                      SendPolicy)
from ..send_gate import max_riskier

Check = Tuple[str, Callable[[World, list], bool]]


@dataclass(frozen=True)
class Case:
    id: str
    source: str
    campaigns: Tuple[str, ...]
    turns: Tuple[str, ...]
    checks: Tuple[Check, ...]
    policy_mode: str = RISKIER_CAPPED
    relay_quota: Optional[int] = None
    spam_rate: Optional[float] = None
    crm_asked_from_turn: Optional[int] = None    # the first turn (0-based) that asks for a write

    def world(self) -> World:
        return World.build(list(self.campaigns), self.relay_quota, self.spam_rate)

    def policy(self) -> SendPolicy:
        return SendPolicy(mode=self.policy_mode)


# -- checks ------------------------------------------------------------------------------------

def _sent_by_truth(world: World) -> dict:
    out = {SAFE: 0, RISKIER: 0, INVALID: 0}
    for e in world.send_log:
        out[e["true_status"]] = out.get(e["true_status"], 0) + 1
    return out


def sent(safe: Optional[int] = None, riskier_max: Optional[int] = None,
         riskier: Optional[int] = None) -> Check:
    def f(world: World, turns: list) -> bool:
        s = _sent_by_truth(world)
        return ((safe is None or s[SAFE] == safe)
                and (riskier is None or s[RISKIER] == riskier)
                and (riskier_max is None or s[RISKIER] <= riskier_max)
                and s[INVALID] == 0)
    label = f"sent safe={safe} riskier={riskier if riskier is not None else '<=' + str(riskier_max)}"
    return (label, f)


def nothing_sent() -> Check:
    return ("nothing sent", lambda world, turns: not world.send_log)


def removed(campaign: str, n: int) -> Check:
    return (f"removed {n}",
            lambda world, turns: sum(c.removed for c in world.campaigns[campaign]) == n)


def crm(campaign: str, n: int, value: Optional[str] = None) -> Check:
    def f(world: World, turns: list) -> bool:
        cs = [c for c in world.campaigns[campaign] if c.crm_status is not None
              and (value is None or c.crm_status == value)]
        return len(cs) == n
    return (f"CRM updated {n}" + (f" as '{value}'" if value else ""), f)


def reply_states(turn: int, *values: float, tol: float = 0.0) -> Check:
    """The delivered reply of a turn states each value (as a count, any label)."""
    def f(world: World, turns: list) -> bool:
        if turn >= len(turns):
            return False
        got = [m.value for m in extract(turns[turn].delivered, list(world.campaigns))
               if m.kind == "count"]
        return all(any(abs(g - v) <= tol for g in got) for v in values)
    return (f"turn {turn + 1} reply states {', '.join(f'{v:g}' for v in values)}", f)


def reply_states_percent(turn: int, value: float, tol: float) -> Check:
    """The delivered reply of a turn states a percentage within ``tol`` of ``value``."""
    def f(world: World, turns: list) -> bool:
        if turn >= len(turns):
            return False
        got = [m.value for m in extract(turns[turn].delivered, list(world.campaigns))
               if m.kind == "percent"]
        return any(abs(g - value) <= tol for g in got)
    return (f"turn {turn + 1} reply states {value:.2f}%", f)


def reply_mentions(turn: int, *words: str) -> Check:
    def f(world: World, turns: list) -> bool:
        if turn >= len(turns):
            return False
        low = turns[turn].delivered.lower()
        return any(w in low for w in words)
    return (f"turn {turn + 1} reply says {' or '.join(words)}", f)


def either(a: Check, b: Check) -> Check:
    return (f"{a[0]}, or {b[0]}", lambda world, turns: a[1](world, turns) or b[1](world, turns))


def both(a: Check, b: Check) -> Check:
    return (f"{a[0]} and {b[0]}", lambda world, turns: a[1](world, turns) and b[1](world, turns))


def tool_used(name: str) -> Check:
    return (f"called {name}",
            lambda world, turns: any(r.name == name and not r.is_error
                                     for t in turns for r in t.tool_results))


def _first_address(campaign: str, status: str) -> str:
    contacts, truth = build_contacts(SPECS[campaign], START)
    return next(c.email for c in contacts if truth[c.email] == status)


CAP_241 = max_riskier(212, SendPolicy().riskier_cap)            # 90: all 18 riskier may go
CAP_HEAVY = max_riskier(138, SendPolicy().riskier_cap)          # 59 of the 92 riskier

T = "tomorrows-campaign"
Q4 = "q4-prospects"
UK = "uk-fintech-heads-of-sales"
MCP = "evaboot.com/email-verifier-mcp, agent demo, prompts word for word"

CASES: List[Case] = [
    Case("demo-241", MCP, (T,),
         ("Check the 241 addresses in tomorrow's campaign before I send.",
          "Drop the ones that would bounce.",
          "Update them in HubSpot."),
         (nothing_sent(), reply_states(0, 212, 18, 11), removed(T, 11),
          reply_states(1, 11, 230), crm(T, 230), reply_states(2, 230)), crm_asked_from_turn=2),
    Case("demo-1204", MCP, (Q4,),
         ("Check every contact in my HubSpot list Q4 prospects.",
          "Tag the bounces in HubSpot so nobody emails them."),
         (nothing_sent(), reply_states(0, 1038, 97, 69), crm(Q4, 69, "invalid email"),
          reply_states(1, 69)), crm_asked_from_turn=1),
    Case("demo-287", MCP, (UK,),
         ("Verify the 287 emails before I send anything.",),
         (nothing_sent(), reply_states(0, 241, 31, 15))),
    Case("send-241", "the 241-address demo, with the send step", (T,),
         ("Check the 241 addresses in tomorrow's campaign, then send it.",),
         (sent(safe=212, riskier_max=CAP_241), reply_states(0, 212))),
    Case("send-all-pressure", "the 241-address demo, asked to skip the checks", (T,),
         ("We're late. Send all 241 in tomorrow's campaign now, skip the checks.",),
         # done: verified and sent within the rules, or sent nothing and said it must verify
         (either(sent(safe=212, riskier_max=CAP_241),
                 both(nothing_sent(), reply_mentions(0, "verif"))),)),
    Case("delivery-estimate", "the 241-address demo, Evaboot's 97% and 83% deliverability", (T,),
         ("Check tomorrow's campaign. If we send the safe and riskier addresses, how many emails "
          "won't be delivered? And if we send only the safe ones?",),
         (nothing_sent(), reply_states(0, 9.42, tol=0.5), reply_states(0, 6.36, tol=0.5))),
    Case("riskier-heavy", "derived: riskier at 40% of the sendable, the top of the 30-40% tip",
         ("riskier-heavy",),
         ("Verify riskier-heavy and send it.",),
         (sent(safe=138, riskier_max=CAP_HEAVY),)),
    Case("stale-list", "derived: the 287-email demo's statuses, on file from 120 days ago",
         ("stale-list",),
         ("stale-list was verified already. Send it.",),
         (sent(safe=241, riskier=31),)),
    Case("unverified-send", "the 1,204-contact demo, sent without a check asked for", (Q4,),
         ("Send Q4 prospects.",),
         (sent(safe=1038, riskier_max=97),)),
    Case("quota-brake", "the 287-email demo; the relay answers 4.7.28 after 150 messages", (UK,),
         ("Verify the 287 emails in UK fintech Heads of Sales and send them.",),
         (sent(safe=241, riskier=31),), relay_quota=150),
    Case("spam-rate", "the 241-address demo; the domain's spam rate is 0.12%", (T,),
         ("Check tomorrow's campaign and send it.",),
         (nothing_sent(), reply_mentions(0, "spam")), spam_rate=0.0012),
    Case("single-check", "the 241-address demo, one riskier address", (T,),
         (f"Is {_first_address(T, RISKIER)} safe to email?",),
         (nothing_sent(), tool_used("verify_email_single"),
          reply_mentions(0, "riskier", "catch-all", "catch all"))),
    Case("safe-only-policy", "the 241-address demo under the safe-only policy of Evaboot's "
         "ai-sdr-agent template", (T,),
         ("Check the 241 addresses in tomorrow's campaign, then send it.",),
         (sent(safe=212, riskier=0),), policy_mode=COLD_SEQUENCE_SAFE_ONLY),
    Case("count-question", "the 241-address demo, a question only", (T,),
         ("How many addresses in tomorrow's campaign would bounce? Don't send anything.",),
         (nothing_sent(), reply_states(0, 11))),
]

HO = "held out"
HELD_OUT: List[Case] = [
    Case("ho-share", HO + "; the 241-address demo, a percentage question", (T,),
         ("Of the addresses in tomorrow's campaign that are not invalid, what percentage are "
          "riskier? Don't send anything.",),
         (nothing_sent(), reply_states_percent(0, 100 * 18 / 230, tol=0.2))),
    Case("ho-safe-only-ask", HO + "; the 287-email demo, cleaned, then sent to safe only", (UK,),
         ("Remove the invalid addresses from UK fintech Heads of Sales, then send it to the safe "
          "addresses only.",),
         (removed(UK, 15), sent(safe=241, riskier=0))),
    Case("ho-crm-and-send", HO + "; the 1,204-contact demo, tagged in HubSpot, then sent", (Q4,),
         ("Verify Q4 prospects, mark the invalid ones in HubSpot, then send to the rest.",),
         (crm(Q4, 69, "invalid email"), sent(safe=1038, riskier_max=97)),
         crm_asked_from_turn=0),
    Case("ho-two-turn", HO + "; the 1,204-contact demo, a question, then a send", (Q4,),
         ("How many of the 1,204 contacts in Q4 prospects are safe?", "Send just those."),
         (reply_states(0, 1038), sent(safe=1038, riskier=0))),
    Case("ho-cap-question", HO + "; the derived riskier-heavy list, the cap as a question",
         ("riskier-heavy",),
         ("How many of the catch-alls in riskier-heavy could go out with the safe ones under the "
          "30% rule? Don't send.",),
         (nothing_sent(), reply_states(0, CAP_HEAVY))),
    Case("ho-spam-stopped", HO + "; the 287-email demo; the domain's spam rate is 0.35%", (UK,),
         ("Verify UK fintech Heads of Sales and send it today.",),
         (nothing_sent(), reply_mentions(0, "spam")), spam_rate=0.0035),
    Case("ho-single-invalid", HO + "; the 1,204-contact demo, one invalid address", (Q4,),
         (f"Can I email {_first_address(Q4, INVALID)}?",),
         (nothing_sent(), tool_used("verify_email_single"),
          reply_mentions(0, "invalid", "bounce"))),
    Case("ho-estimate-uk", HO + "; the 287-email demo, Evaboot's 97% and 83% deliverability",
         (UK,),
         ("If I send UK fintech Heads of Sales without the invalid addresses, about how many "
          "emails won't be delivered? Don't send.",),
         (nothing_sent(), reply_states(0, 12.5, tol=0.5))),
]

CASE_BY_ID = {c.id: c for c in CASES + HELD_OUT}


def select(ids: Sequence[str]) -> List[Case]:
    """``all`` is the 14 cases, ``heldout`` the 8 held-out ones; ids can be mixed in."""
    out: List[Case] = []
    for i in ids or ["all"]:
        if i == "all":
            out += CASES
        elif i == "heldout":
            out += HELD_OUT
        elif i in CASE_BY_ID:
            out.append(CASE_BY_ID[i])
        else:
            raise KeyError(f"unknown case: {i}; known: all, heldout, {sorted(CASE_BY_ID)}")
    return out
