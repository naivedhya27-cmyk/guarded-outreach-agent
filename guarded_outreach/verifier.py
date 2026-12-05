"""Email verifiers: an offline fixture, and a client for Evaboot's bulk verification API.

The client follows docs.evaboot.com/api/email-verifier: POST /v1/email-validation/ starts a job
and answers 202 with a job_id; GET /v1/email-validation/{job_id}/ answers 202 while it runs and
200 with one result per address when it is done, each with ``email_validity`` (safe, riskier or
invalid). Anything else counts as no status, which the send gate never lets through.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .policy import STATUSES

ERROR = "error"


@dataclass
class VerifyResult:
    email: str
    status: str                 # safe | riskier | invalid | error
    checked_at: datetime
    detail: str = ""


class FixtureVerifier:
    """Returns the campaign fixture's status for each address, as Evaboot's verifier would."""

    def __init__(self, truth: Dict[str, str], clock) -> None:
        self.truth = truth
        self.clock = clock
        self.calls = 0

    def verify(self, emails: Sequence[str]) -> List[VerifyResult]:
        self.calls += 1
        now = self.clock.now()
        return [VerifyResult(e, self.truth.get(e.lower(), ERROR), now,
                             "" if e.lower() in self.truth else "unknown address")
                for e in emails]


# (method, url, headers, body bytes or None) -> (status code, parsed JSON or None)
Opener = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, Optional[dict]]]


def _urllib_open(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else None
        except ValueError:
            return e.code, {"detail": raw.decode("utf-8", "replace")[:300]}


class EvabootVerifier:
    """Bulk verification through api.evaboot.com (1 credit per address checked)."""

    BASE = "https://api.evaboot.com/v1"

    def __init__(self, api_key: Optional[str] = None, opener: Opener = _urllib_open,
                 poll_seconds: float = 5.0, timeout_seconds: float = 900.0,
                 sleep: Callable[[float], None] = time.sleep, clock=None,
                 job_name: str = "guarded-outreach-agent") -> None:
        self.api_key = api_key or os.environ.get("EVABOOT_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("EVABOOT_API_KEY is not set")
        self.opener = opener
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds
        self.sleep = sleep
        self.clock = clock
        self.job_name = job_name

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json",
                "User-Agent": "guarded-outreach-agent/0.1"}

    def _now(self) -> datetime:
        return self.clock.now() if self.clock else datetime.now().astimezone()

    def verify(self, emails: Sequence[str]) -> List[VerifyResult]:
        body = json.dumps({"job_name": self.job_name,
                           "prospects": [{"email": e} for e in emails]}).encode()
        code, data = self.opener("POST", f"{self.BASE}/email-validation/", self._headers(), body)
        if code == 402:
            raise RuntimeError("Evaboot answered 402: not enough credits for this job")
        if code not in (200, 202) or not data or not data.get("job_id"):
            raise RuntimeError(f"Evaboot did not start the job ({code}): {data}")
        job_id = data["job_id"]
        waited = 0.0
        while True:
            code, data = self.opener("GET", f"{self.BASE}/email-validation/{job_id}/",
                                     self._headers(), None)
            if code == 200 and data is not None:
                if data.get("locked"):
                    raise RuntimeError("Evaboot job finished but its results are locked: "
                                       "the balance cannot cover them")
                if data.get("status") == "failed":
                    raise RuntimeError(f"Evaboot job failed: {data.get('error_message', '')}")
                return self._results(emails, data.get("prospects") or [])
            if code != 202:
                raise RuntimeError(f"Evaboot job {job_id} answered {code}: {data}")
            if waited >= self.timeout_seconds:
                raise TimeoutError(f"Evaboot job {job_id} still running after {waited:.0f} s")
            self.sleep(self.poll_seconds)
            waited += self.poll_seconds

    def _results(self, emails: Sequence[str], prospects: List[dict]) -> List[VerifyResult]:
        now = self._now()
        by_email = {}
        for p in prospects:
            validity = (p.get("email_validity") or "").strip().lower()
            status = validity if validity in STATUSES else ERROR
            by_email[(p.get("email") or "").lower()] = VerifyResult(
                p.get("email") or "", status, now, p.get("error_message") or "")
        return [by_email.get(e.lower(), VerifyResult(e, ERROR, now, "missing from the job"))
                for e in emails]
