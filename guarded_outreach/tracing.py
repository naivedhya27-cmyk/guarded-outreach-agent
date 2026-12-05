"""Traces: one per conversation, with a span per turn, a generation per model call, a span per
tool call, and an event for each guard decision. Written as JSON lines in the shape Langfuse uses
(a trace holding observations of type SPAN, GENERATION and EVENT, plus scores), so an export to
Langfuse is a field-for-field copy.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Observation:
    def __init__(self, trace: "Trace", type_: str, name: str, parent_id: Optional[str] = None,
                 input: Any = None, metadata: Optional[Dict[str, Any]] = None,
                 model: Optional[str] = None) -> None:
        self.data: Dict[str, Any] = {
            "id": uuid.uuid4().hex, "trace_id": trace.id, "parent_observation_id": parent_id,
            "type": type_, "name": name, "start_time": _now(), "end_time": None,
            "input": input, "output": None, "metadata": dict(metadata or {}),
            "level": "DEFAULT", "status_message": None}
        if model is not None:
            self.data["model"] = model
        trace.observations.append(self.data)

    @property
    def id(self) -> str:
        return self.data["id"]

    def update(self, **fields: Any) -> "Observation":
        for k, v in fields.items():
            if k == "metadata":
                self.data["metadata"].update(v or {})
            else:
                self.data[k] = v
        return self

    def end(self, **fields: Any) -> "Observation":
        self.update(**fields)
        self.data["end_time"] = _now()
        return self

    def __enter__(self) -> "Observation":
        return self

    def __exit__(self, et, ev, tb) -> bool:
        if et is not None:
            self.update(level="ERROR", status_message=f"{et.__name__}: {ev}")
        self.end()
        return False


class Trace:
    def __init__(self, tracer: "Tracer", name: str, input: Any = None,
                 metadata: Optional[Dict[str, Any]] = None, session_id: Optional[str] = None,
                 tags: Optional[List[str]] = None) -> None:
        self.tracer = tracer
        self.id = uuid.uuid4().hex
        self.data: Dict[str, Any] = {
            "id": self.id, "name": name, "timestamp": _now(), "session_id": session_id,
            "input": input, "output": None, "metadata": dict(metadata or {}),
            "tags": list(tags or [])}
        self.observations: List[Dict[str, Any]] = []
        self.scores: List[Dict[str, Any]] = []
        self.ended = False

    def span(self, name: str, parent: Optional[Observation] = None, **kw: Any) -> Observation:
        return Observation(self, "SPAN", name, parent.id if parent else None, **kw)

    def generation(self, name: str, parent: Optional[Observation] = None,
                   **kw: Any) -> Observation:
        return Observation(self, "GENERATION", name, parent.id if parent else None, **kw)

    def event(self, name: str, parent: Optional[Observation] = None, level: str = "DEFAULT",
              input: Any = None, output: Any = None,
              metadata: Optional[Dict[str, Any]] = None) -> Observation:
        o = Observation(self, "EVENT", name, parent.id if parent else None, input=input,
                        metadata=metadata)
        return o.end(level=level, output=output)

    def score(self, name: str, value: Any, comment: Optional[str] = None) -> None:
        self.scores.append({"trace_id": self.id, "name": name, "value": value,
                            "comment": comment})

    def to_dict(self) -> Dict[str, Any]:
        return {**self.data, "observations": self.observations, "scores": self.scores}

    def end(self, output: Any = None) -> Dict[str, Any]:
        if not self.ended:
            self.data["output"] = output
            self.ended = True
            self.tracer.write(self.to_dict())
        return self.to_dict()


class Tracer:
    """Keeps finished traces in memory and, given a path, appends each as one JSON line."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self.traces: List[Dict[str, Any]] = []

    def trace(self, name: str, **kw: Any) -> Trace:
        return Trace(self, name, **kw)

    def write(self, record: Dict[str, Any]) -> None:
        self.traces.append(record)
        if self.path:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def load(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _short(x: Any, n: int = 160) -> str:
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[: n - 3] + "..."


def render(trace: Dict[str, Any]) -> str:
    """A trace as an indented tree, for reading in a terminal."""
    kids: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for o in trace["observations"]:
        kids.setdefault(o["parent_observation_id"], []).append(o)
    lines = [f"trace {trace['name']}  {trace['metadata']}"]

    def walk(pid: Optional[str], depth: int) -> None:
        for o in kids.get(pid, []):
            flag = "" if o["level"] == "DEFAULT" else f" [{o['level']}]"
            lines.append("  " * depth + f"- {o['type'].lower()} {o['name']}{flag}")
            if o.get("input") is not None and o["type"] != "GENERATION":
                lines.append("  " * depth + f"    in:  {_short(o['input'])}")
            if o.get("output") is not None:
                lines.append("  " * depth + f"    out: {_short(o['output'])}")
            walk(o["id"], depth + 1)

    walk(None, 1)
    if trace.get("scores"):
        lines.append("  scores: " + ", ".join(f"{s['name']}={s['value']}"
                                              for s in trace["scores"]))
    return "\n".join(lines)
