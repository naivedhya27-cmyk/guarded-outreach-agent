"""Every threshold the guards use, with the page it comes from.

Nothing in this file is tuned. Each number is quoted from Evaboot's or Google's own pages
(see README.md, "Sources"), so a change here is a change of policy, not of code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

# Verifier statuses. Evaboot Email Verifier MCP page: "Every address ends up safe, riskier or invalid,
# with nothing left undecided."
SAFE, RISKIER, INVALID = "safe", "riskier", "invalid"
STATUSES = (SAFE, RISKIER, INVALID)

# Evaboot help centre, "How does the Email Verifier work?":
# "safe: the email has a 97% deliverability." / "riskier: the email has an 83% deliverability."
DELIVERABILITY = {SAFE: Fraction(97, 100), RISKIER: Fraction(83, 100)}

# Evaboot help centre, "What does a riskier email mean, and should I use it?":
# "Tip: to keep your bounce rate low, aim for at most 30-40% riskier emails in your list."
RISKIER_TIP_LOW = Fraction(30, 100)
RISKIER_TIP_HIGH = Fraction(40, 100)

# Evaboot Email Verifier page FAQ: "We guarantee a 3% maximum bounce rate on safe emails.
# Risky emails can bounce up to 17%."
MAX_BOUNCE = {SAFE: Fraction(3, 100), RISKIER: Fraction(17, 100)}

# Evaboot Email Verifier MCP page: the verifier earns its place "on a found list that has sat for a
# quarter, because addresses go stale". A status older than a quarter is treated as no status.
STALE_AFTER_DAYS = 90

# Google, Email sender guidelines (support.google.com/a/answer/81126):
# "Keep spam rates reported in Postmaster Tools below 0.10% and avoid ever reaching a spam rate of
# 0.30% or higher."
SPAM_RATE_PAUSE = Fraction(10, 10000)   # 0.10 %
SPAM_RATE_STOP = Fraction(30, 10000)    # 0.30 %

# Same page: "When you exceed your quota, Gmail typically rejects messages with SMTP error code
# 4.7.28. If you get this error: Do not send email for at least 10 minutes. [...] After 10 minutes,
# send emails from a single connection. If the single connection fails, wait another 10 minutes.
# If successful, increase the number of connections one at a time".
QUOTA_CODE = "4.7.28"
BRAKE_SECONDS = 600

COLD_SEQUENCE_SAFE_ONLY = "safe_only"
RISKIER_CAPPED = "riskier_capped"


@dataclass(frozen=True)
class SendPolicy:
    """Which verifier statuses may reach the send step.

    Two modes, both in Evaboot's own material:

    * ``riskier_capped`` (default): riskier addresses go, as their own batch, only while they stay
      within ``riskier_cap`` of what is sent. The cap is 30%, the low end of the help centre's tip.
    * ``safe_only``: only safe addresses go. This is ``SEND_STATUSES = {"safe"}`` in
      evaboot-labs/ai-sdr-agent (sdr.py) and the MCP page's "only the safe ones go into the cold
      sequence".

    In both modes an invalid address, an address with no status and an address whose status is
    older than ``stale_after_days`` never reach the send step.
    """

    mode: str = RISKIER_CAPPED
    riskier_cap: Fraction = field(default=RISKIER_TIP_LOW)
    stale_after_days: int = STALE_AFTER_DAYS

    def __post_init__(self) -> None:
        if self.mode not in (RISKIER_CAPPED, COLD_SEQUENCE_SAFE_ONLY):
            raise ValueError(f"unknown send policy mode: {self.mode}")
        if not (0 <= self.riskier_cap < 1):
            raise ValueError("riskier_cap must be at least 0 and below 1")


def pct(x: Fraction) -> float:
    """A fraction as a percentage float (Fraction(3, 10) -> 30.0)."""
    return float(x * 100)


def policy_facts(policy: SendPolicy) -> dict:
    """The policy numbers a reply may quote without a tool having returned them."""
    return {
        "percent": {
            "riskier_cap": pct(policy.riskier_cap) if policy.mode == RISKIER_CAPPED else 0.0,
            "riskier_tip_low": pct(RISKIER_TIP_LOW),
            "riskier_tip_high": pct(RISKIER_TIP_HIGH),
            "safe_deliverability": pct(DELIVERABILITY[SAFE]),
            "riskier_deliverability": pct(DELIVERABILITY[RISKIER]),
            "safe_max_bounce": pct(MAX_BOUNCE[SAFE]),
            "riskier_max_bounce": pct(MAX_BOUNCE[RISKIER]),
            "spam_rate_pause": pct(SPAM_RATE_PAUSE),
            "spam_rate_stop": pct(SPAM_RATE_STOP),
        },
        "seconds": {"brake": float(BRAKE_SECONDS)},
        "days": {"stale_after": float(policy.stale_after_days)},
        "code": {"quota": QUOTA_CODE},
    }
