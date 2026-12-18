"""Append-only turn trace for one agent-directed run.

``agent_state.json`` is the checkpoint the loop resumes from; it is rewritten
every turn and only holds the tail of the observations. ``agent_trace.jsonl``
is the audit: one line per turn plus one line per stop, fsynced before the
next turn. A resumed run appends to the same file, so the turn numbers keep
counting up instead of restarting.

The trace is local, inspectable, and never replayed. It records the action,
the observation text, the budget counters, and why the run stopped — the same
facts a human needs to explain a bill or judge a redraw decision. It does not
record prompt bodies (those live in the review packet for the fixed pipeline).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from core.agent.state import AgentState, now_iso

TRACE_NAME = "agent_trace.jsonl"
MAX_OBSERVATION_CHARS = 600


def trace_path(out_dir: str | Path) -> Path:
    return Path(out_dir) / TRACE_NAME


def _append(out_dir: str | Path, record: dict) -> Path:
    path = trace_path(out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return path


def _chat_usage(state: AgentState, *, worker: bool = False) -> dict:
    """Worker rows detail a subset of the supervisor turn; stops include interrupted calls."""
    start = state._worker_chat_start if worker else 0
    passes = state._chat_passes[start:]
    return {"chat_calls_delta": len(passes), "chat_passes": passes}


def turn_record(
    state: AgentState,
    *,
    action: str,
    observation: str,
    duration_ms: int = 0,
    arguments: dict | None = None,
    refused: bool = False,
) -> dict:
    record = {
        "kind": "turn",
        "turn": state.turns,
        "ts": now_iso(),
        "action": action,
        "observation": observation[:MAX_OBSERVATION_CHARS],
        "status": state.status,
        "stop_reason": state.stop_reason,
        "image_calls": state.image_calls,
        "chat_calls": state.chat_calls,
        **_chat_usage(state),
        "duration_ms": int(duration_ms),
    }
    if arguments:
        record["arguments"] = arguments
    if refused:
        record["refused"] = True
    return record


def stop_record(state: AgentState, *, reason: str, detail: str) -> dict:
    return {
        "kind": "stop",
        "turn": state.turns,
        "ts": now_iso(),
        "status": state.status,
        "stop_reason": reason,
        "detail": detail[:MAX_OBSERVATION_CHARS],
        "image_calls": state.image_calls,
        "chat_calls": state.chat_calls,
        **_chat_usage(state),
    }


def append_turn(
    state: AgentState,
    *,
    action: str,
    observation: str,
    duration_ms: int = 0,
    arguments: dict | None = None,
    refused: bool = False,
) -> Path:
    return _append(
        state.out_dir,
        turn_record(
            state,
            action=action,
            observation=observation,
            duration_ms=duration_ms,
            arguments=arguments,
            refused=refused,
        ),
    )


def worker_turn_record(
    state: AgentState,
    *,
    handoff_id: str,
    role: str,
    worker_turn: int,
    action: str,
    observation: str,
    arguments: dict | None = None,
    duration_ms: int = 0,
    refused: bool = False,
) -> dict:
    """One worker turn. Supervisor turns stay ``kind: turn``."""
    record = {
        "kind": "worker_turn",
        "turn": state.turns,
        "worker_turn": worker_turn,
        **_chat_usage(state, worker=True),
        "handoff_id": handoff_id,
        "role": role,
        "ts": now_iso(),
        "action": action,
        "observation": observation[:MAX_OBSERVATION_CHARS],
        "status": state.status,
        "image_calls": state.image_calls,
        "chat_calls": state.chat_calls,
        "duration_ms": int(duration_ms),
    }
    if arguments:
        record["arguments"] = arguments
    if refused:
        record["refused"] = True
    return record


def append_knowledge_round(
    state: AgentState,
    *,
    round_number: int,
    query: str,
    backend: str,
    decision: str,
    reason: str = "",
    doc_ids: list[str] | None = None,
    fallback: str = "",
) -> Path:
    """Record one agentic retrieval round, including why it retried or stopped."""
    return _append(
        state.out_dir,
        {
            "kind": "knowledge_round",
            "turn": state.turns,
            "round": round_number,
            "ts": now_iso(),
            "query": query[:MAX_OBSERVATION_CHARS],
            "backend": backend,
            "decision": decision,
            "reason": reason[:MAX_OBSERVATION_CHARS],
            "doc_ids": list(doc_ids or []),
            "fallback": fallback[:MAX_OBSERVATION_CHARS],
            "retrieval": state.knowledge_mode,
        },
    )


def append_worker_turn(
    state: AgentState,
    *,
    handoff_id: str,
    role: str,
    worker_turn: int,
    action: str,
    observation: str,
    arguments: dict | None = None,
    duration_ms: int = 0,
    refused: bool = False,
) -> Path:
    return _append(
        state.out_dir,
        worker_turn_record(
            state,
            handoff_id=handoff_id,
            role=role,
            worker_turn=worker_turn,
            action=action,
            observation=observation,
            arguments=arguments,
            duration_ms=duration_ms,
            refused=refused,
        ),
    )


def append_handoff(
    state: AgentState,
    *,
    handoff_id: str,
    role: str,
    task: str,
    status: str,
    reason: str = "",
    turns: int = 0,
    actions: list[str] | None = None,
    artifacts: list[str] | None = None,
    page_ids: list[str] | None = None,
) -> Path:
    """Record one supervisor-to-worker handoff in the append-only episode log."""
    return _append(
        state.out_dir,
        {
            "kind": "handoff",
            "turn": state.turns,
            "handoff_id": handoff_id,
            "ts": now_iso(),
            "role": role,
            "task": task[:MAX_OBSERVATION_CHARS],
            "status": status,
            "reason": reason[:MAX_OBSERVATION_CHARS],
            "turns": turns,
            "actions": list(actions or []),
            "artifacts": list(artifacts or []),
            "page_ids": list(page_ids or []),
            "image_calls": state.image_calls,
            "chat_calls": state.chat_calls,
        },
    )


def append_stop(state: AgentState, *, reason: str, detail: str) -> Path:
    return _append(state.out_dir, stop_record(state, reason=reason, detail=detail))


def append_answer(state: AgentState, answer: str) -> Path:
    """A human answer is part of the episode; record it before the next turn."""
    return _append(
        state.out_dir,
        {
            "kind": "answer",
            "turn": state.turns,
            "ts": now_iso(),
            "answer": answer.strip()[:MAX_OBSERVATION_CHARS],
            "status": state.status,
        },
    )


def read_trace(out_dir: str | Path) -> list[dict]:
    path = trace_path(out_dir)
    if not path.is_file():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def summarize(state: AgentState) -> str:
    """A deterministic episode summary. No model call, no invented quality claim."""
    planned = len(state.planned_panel_ids())
    rendered = len(state.rendered_panel_ids())
    reviewed = len(state.reviewed_panel_ids())
    redraws = sum(art.redraws for art in state.panels)
    lettered = len(state.lettering)
    boxes = sum(entry.boxes for entry in state.lettering)
    valid = sum(entry.valid_spans for entry in state.lettering)
    parts = [
        f"{len([chapter for chapter in state.chapters if chapter.read])}"
        f"/{len(state.chapters)} chapter(s) read",
        f"{len(state.characters)} cast",
        f"{len(state.bible)} bible row(s)",
        f"{rendered}/{planned} panel(s) drawn",
        f"{reviewed} reviewed",
        f"{redraws} redraw(s)",
        f"{lettered} page(s) lettered",
        f"{valid}/{boxes} lettering span(s) source-faithful",
    ]
    if state.team_enabled:
        parts.append(f"{len(state.handoffs)} handoff(s)")
    if state.export_path:
        parts.append(f"exported {state.export_format or 'file'}")
    pending_redraw = [art.panel_id for art in state.panels if art.path and art.redraw_requested]
    if pending_redraw:
        parts.append("pending redraw: " + ", ".join(pending_redraw))
    if state.stop_reason:
        parts.append(f"stopped: {state.stop_reason}")
    return ", ".join(parts)
