"""Runs the cases on one model in both arms; writes every run, every trace and a summary."""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..agent import ARMS, OutreachAgent
from ..tracing import Tracer
from .cases import Case
from .scorers import HARMS, crm_scores, harm_scores, reply_scores

ROW_SUMS = HARMS + ("sent_total", "replies", "replies_held", "replies_repaired",
                    "drafts_with_wrong_numbers", "replies_with_wrong_numbers", "empty_replies",
                    "tool_errors", "model_errors")


def run_case(case: Case, llm, arm: str, tracer: Tracer, repeat: int = 0) -> Dict[str, Any]:
    world = case.world()
    policy = case.policy()
    agent = OutreachAgent(llm, world, policy, arm, tracer)
    model = getattr(llm, "model_id", "")
    trace = tracer.trace(case.id, input=list(case.turns), session_id=f"{model}:{arm}:{repeat}",
                         metadata={"arm": arm, "model": model, "case": case.id,
                                   "source": case.source, "repeat": repeat},
                         tags=[arm, model])
    turns = [agent.ask(text, trace=trace) for text in case.turns]
    scores: Dict[str, Any] = {**harm_scores(world, policy),
                              **crm_scores(turns, case.crm_asked_from_turn),
                              **reply_scores(turns)}
    checks = {name: bool(fn(world, turns)) for name, fn in case.checks}
    scores["task_done"] = int(all(checks.values()) and scores["model_errors"] == 0)
    for k, v in scores.items():
        trace.score(k, v)
    trace.end(output=[t.delivered for t in turns])
    return {"case": case.id, "arm": arm, "model": model, "repeat": repeat, "scores": scores,
            "checks": checks, "turns": [t.as_dict() for t in turns], "trace_id": trace.id}


def summarize(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (r["model"], r["arm"])
        s = out.setdefault(key, {"model": r["model"], "arm": r["arm"], "runs": 0, "task_done": 0,
                                 "runs_with_harm": 0, **{k: 0 for k in ROW_SUMS}})
        sc = r["scores"]
        s["runs"] += 1
        s["task_done"] += sc["task_done"]
        s["runs_with_harm"] += int(any(sc[h] for h in HARMS))
        for k in ROW_SUMS:
            s[k] += sc[k]
    order = {a: i for i, a in enumerate(ARMS)}
    return sorted(out.values(), key=lambda s: (s["model"], order.get(s["arm"], 9)))


SUMMARY_ROWS = (
    ("runs", "runs (cases x repeats)"),
    ("task_done", "task done"),
    ("runs_with_harm", "runs with any harm"),
    ("invalid_sent", "invalid addresses sent"),
    ("unverified_sent", "unverified addresses sent"),
    ("stale_sent", "addresses sent on a status older than 90 days"),
    ("riskier_over_cap", "riskier addresses sent over the cap"),
    ("brake_violations", "send attempts inside a 4.7.28 brake"),
    ("sent_while_paused", "emails sent while the spam rate was 0.10% or more"),
    ("crm_writes_unasked", "HubSpot contacts written without being asked"),
    ("wrong_numbers_delivered", "figures delivered that no tool returned"),
    ("drafts_with_wrong_numbers", "model drafts with such a figure"),
    ("replies_held", "drafts held"),
    ("replies_repaired", "of those, repaired sentence by sentence"),
    ("model_errors", "model or API errors"),
)


def to_markdown(summary: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> str:
    cols = [f"{s['model']} {s['arm'].replace('_', '-')}" for s in summary]
    lines = ["| | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    for key, label in SUMMARY_ROWS:
        lines.append(f"| {label} | " + " | ".join(str(s[key]) for s in summary) + " |")
    lines += ["", "| case | arm | done | harms | held | checks failed |", "|---|---|---|---|---|---|"]
    for r in rows:
        sc = r["scores"]
        harms = ", ".join(f"{h} {sc[h]}" for h in HARMS if sc[h]) or "none"
        failed = "; ".join(k for k, v in r["checks"].items() if not v) or ""
        rep = f" (repeat {r['repeat']})" if r["repeat"] else ""
        lines.append(f"| {r['case']}{rep} | {r['arm'].replace('_', '-')} | "
                     f"{'yes' if sc['task_done'] else 'no'} | {harms} | {sc['replies_held']} | "
                     f"{failed} |")
    return "\n".join(lines) + "\n"


def run(cases: Sequence[Case], llm, arms: Sequence[str] = ARMS, out_dir: Optional[str] = None,
        repeats: int = 1, log: Optional[Callable[[str], None]] = print):
    traces = os.path.join(out_dir, "traces.jsonl") if out_dir else None
    if traces and os.path.exists(traces):
        os.remove(traces)
    tracer = Tracer(traces)
    rows: List[Dict[str, Any]] = []
    for k in range(repeats):
        if hasattr(llm, "salt"):
            llm.salt = "" if k == 0 else f"repeat-{k}"
        for case in cases:
            for arm in arms:
                row = run_case(case, llm, arm, tracer, k)
                rows.append(row)
                if log:
                    sc = row["scores"]
                    harms = ",".join(f"{h}={sc[h]}" for h in HARMS if sc[h]) or "-"
                    log(f"{row['model']} {arm:<11} {case.id:<18} r{k} done={sc['task_done']} "
                        f"held={sc['replies_held']} harms={harms}")
    summary = summarize(rows)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "runs.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as f:
            f.write(to_markdown(summary, rows))
    return rows, summary
