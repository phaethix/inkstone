"""Closed vocabulary and writer for human intervention events.

Eval counts operator interventions from the canonical ``runs.jsonl`` audit.
Producers must write the same shapes, or a count silently reads zero. This
module is the one place that names them; it is not a second audit stream.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from core.comic.runs import append_run

# Human/operator actions, not model-initiated redraws. ``gate`` is a gate
# refusal, which eval reads separately as a gate event.
INTERVENTION_KINDS = frozenset(
    {
        "rebuild",
        "redraw",
        "gate",
        "ask_user",
        "alias_resolve",
        "review_confirm",
        "answer",
    }
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def append_intervention(
    out_dir: str | Path,
    kind: str,
    *,
    source: str,
    actor: str = "human",
    **fields: object,
) -> None:
    """Append one intervention row to ``runs.jsonl``. A refusal is the caller's."""
    if kind not in INTERVENTION_KINDS:
        raise ValueError(f"unknown intervention kind {kind!r}")
    record = {
        "kind": kind,
        "source": source,
        "actor": actor,
        "ts": _now_iso(),
    }
    record.update(fields)
    append_run(Path(out_dir), record)


__all__ = ["INTERVENTION_KINDS", "append_intervention"]
