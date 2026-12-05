"""Command line.

  python -m guarded_outreach demo                      the 241-address demo, offline
  python -m guarded_outreach evals --model sarvam-105b-conversations --cases all+heldout --replay
  python -m guarded_outreach trace evals/results/<model>/traces.jsonl --case demo-241
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from .agent import ARMS, GUARDED, OutreachAgent
from .campaigns import World
from .evals.cases import select
from .evals.runner import run, to_markdown
from .llm.cache import CachedLLM
from .llm.rule_model import RuleModel
from .tracing import Tracer, load, render

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_TURNS = ("Check the 241 addresses in tomorrow's campaign before I send.",
              "Drop the ones that would bounce.",
              "Now send it.")


class _NoClient:
    """Stands in for an SDK client when every answer comes from the cache."""


def make_llm(name: str, replay: bool = False, cache_dir: Optional[str] = None):
    cache_dir = cache_dir or os.path.join(ROOT, "evals", "cache")
    if name in ("rule-careful", "rule-careless"):
        return RuleModel(careless=name == "rule-careless")
    if name.startswith("sarvam"):
        from .llm.openai_compat import sarvam
        inner = sarvam(model=name, require_key=not replay)
    elif name.startswith("claude"):
        from .llm.claude import ClaudeLLM
        inner = ClaudeLLM(model=name, client=_NoClient() if replay else None)
    else:
        raise SystemExit(f"unknown model '{name}': use rule-careful, rule-careless, "
                         "sarvam-105b-conversations or a claude-* model")
    return CachedLLM(inner, os.path.join(cache_dir, f"{name}.jsonl"), replay_only=replay)


def _demo(args) -> int:
    llm = make_llm(args.model, replay=args.replay)
    world = World.build(["tomorrows-campaign"])
    tracer = Tracer(args.trace_out)
    agent = OutreachAgent(llm, world, arm=args.arm, tracer=tracer)
    trace = tracer.trace("demo", metadata={"arm": args.arm, "model": llm.model_id})
    for text in DEMO_TURNS:
        r = agent.ask(text, trace=trace)
        print(f"\nuser:  {text}\nagent: {r.delivered}")
        if r.held:
            print(f"       held the model's draft: {r.draft}\n       why: "
                  f"{r.draft_check.summary()}")
    rec = trace.end()
    if args.show_trace:
        print("\n" + render(rec))
    return 0


def _out_dir(model: str, group: str) -> str:
    return os.path.join(ROOT, "evals", "results",
                        model + ("-heldout" if group == "heldout" else ""))


def _evals(args) -> int:
    llm = make_llm(args.model, replay=args.replay)
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    groups = [g.strip() for g in args.cases.split("+") if g.strip()]
    if args.out and len(groups) > 1:
        raise SystemExit("--out takes a single case group")
    for g in groups:
        cases = select([c.strip() for c in g.split(",") if c.strip()])
        rows, summary = run(cases, llm, arms, args.out or _out_dir(args.model, g), args.repeats)
        print(f"\n[{g}]\n" + to_markdown(summary, rows))
    if isinstance(llm, CachedLLM):
        print(f"cache: {llm.hits} replayed, {llm.misses} new calls")
        if args.compact_cache:
            print(f"cache: {llm.compact()} answers no longer used were dropped")
    return 0


def _trace(args) -> int:
    for t in load(args.path):
        md = t.get("metadata") or {}
        if args.case and t["name"] != args.case:
            continue
        if args.arm and md.get("arm") != args.arm:
            continue
        print(render(t) + "\n")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m guarded_outreach")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run the 241-address demo conversation")
    d.add_argument("--model", default="rule-careless")
    d.add_argument("--arm", default=GUARDED, choices=ARMS)
    d.add_argument("--replay", action="store_true")
    d.add_argument("--show-trace", action="store_true")
    d.add_argument("--trace-out", default=None)
    e = sub.add_parser("evals", help="run the eval cases in both arms")
    e.add_argument("--model", default="rule-careless")
    e.add_argument("--arms", default=",".join(ARMS))
    e.add_argument("--cases", default="all",
                   help="all (14 cases), heldout (8 held-out cases) or case ids, comma-separated; "
                        "groups joined by + run one after the other into their own folders")
    e.add_argument("--repeats", type=int, default=1)
    e.add_argument("--replay", action="store_true", help="answers from the cache only")
    e.add_argument("--compact-cache", action="store_true",
                   help="afterwards keep only the cached answers this run used")
    e.add_argument("--out", default=None)
    t = sub.add_parser("trace", help="print traces as trees")
    t.add_argument("path")
    t.add_argument("--case", default=None)
    t.add_argument("--arm", default=None)
    args = p.parse_args(argv)
    return {"demo": _demo, "evals": _evals, "trace": _trace}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
