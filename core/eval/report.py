"""The evaluation report for one run, and the entry points that build it.

``evaluate`` reads a run directory and auto-detects what wrote it:
``agent_state.json`` means a director run, ``state.json`` means a project run.
Neither path calls a model; both report ``absent`` for a metric with nothing to
read.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from core.eval.metrics import Metric, agent_metrics, project_metrics

AGENT_STATE_NAME = "agent_state.json"
AGENT_TRACE_NAME = "agent_trace.jsonl"
PROJECT_STATE_NAME = "state.json"
RUNS_NAME = "runs.jsonl"
STRUCTURE_REPORT_NAME = "structure_report.json"

ReportKind = Literal["agent", "project"]
REPORT_SCHEMA = 1


class EvalError(Exception):
    """The run directory cannot be evaluated: missing, unreadable, or ambiguous."""


def _read_json_object(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvalError(f"cannot read {path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EvalError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise EvalError(f"{path} must contain a JSON object")
    return payload


def _read_jsonl(path: Path) -> tuple[list[dict], int]:
    """Return the readable records and the number of lines that were skipped."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvalError(f"cannot read {path}: {exc}") from exc
    records: list[dict] = []
    skipped = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(payload, dict):
            records.append(payload)
        else:
            skipped += 1
    return records, skipped


def _count_trace_lines(path: Path) -> int | None:
    """Non-blank lines in ``agent_trace.jsonl``, or ``None`` when the file is absent."""
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvalError(f"cannot read {path}: {exc}") from exc
    return sum(1 for line in text.splitlines() if line.strip())


@dataclass
class EvalReport:
    """One run's metrics, plus notes about what could and could not be read."""

    run_dir: str
    kind: ReportKind
    metrics: list[Metric]
    notes: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """True when any metric failed; ``--strict`` turns this into exit 1."""
        return any(metric.status == "fail" for metric in self.metrics)

    @property
    def counts(self) -> dict[str, int]:
        return {
            status: sum(1 for metric in self.metrics if metric.status == status)
            for status in ("pass", "warn", "fail", "absent")
        }

    def metric(self, name: str) -> Metric:
        for metric in self.metrics:
            if metric.name == name:
                return metric
        raise KeyError(f"no metric named {name!r}")

    def to_json(self) -> dict:
        return {
            "schema": REPORT_SCHEMA,
            "run_dir": self.run_dir,
            "kind": self.kind,
            "ok": not self.failed,
            "counts": self.counts,
            "metrics": [metric.to_dict() for metric in self.metrics],
            "notes": list(self.notes),
        }

    def to_markdown(self) -> str:
        counts = self.counts
        lines = [
            "# inkstone eval",
            "",
            f"- run: `{self.run_dir}`",
            f"- kind: `{self.kind}`",
            (
                f"- result: {counts['pass']} pass, {counts['warn']} warn, "
                f"{counts['fail']} fail, {counts['absent']} absent"
            ),
            "",
            "| metric | value | unit | status | target | detail |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for metric in self.metrics:
            cells = [
                metric.name,
                metric.display_value(),
                metric.unit,
                metric.status,
                metric.target,
                metric.detail.replace("|", "\\|").replace("\n", " "),
            ]
            lines.append("| " + " | ".join(cells) + " |")
        if self.notes:
            lines.extend(["", "## notes", ""])
            lines.extend(f"- {note}" for note in self.notes)
        return "\n".join(lines) + "\n"


def evaluate(run_dir: str | Path) -> EvalReport:
    """Evaluate one run directory, detecting an agent run or a project run.

    ``agent_state.json`` is a director run. Any project artifact — ``state.json``,
    ``runs.jsonl``, or a stored structure report — is a project run, because a
    run that only logged its calls still has honest metrics to report.
    """
    path = Path(run_dir)
    if not path.is_dir():
        raise EvalError(f"run directory not found: {path}")
    if (path / AGENT_STATE_NAME).is_file():
        return evaluate_agent_run(path)
    project_artifacts = (
        path / PROJECT_STATE_NAME,
        path / RUNS_NAME,
        path / "review" / STRUCTURE_REPORT_NAME,
        path / STRUCTURE_REPORT_NAME,
    )
    if any(artifact.is_file() for artifact in project_artifacts):
        return evaluate_project_run(path)
    raise EvalError(f"no {AGENT_STATE_NAME} or project artifact under {path}")


def evaluate_agent_run(run_dir: str | Path) -> EvalReport:
    """Evaluate a director run from ``agent_state.json`` and the optional trace."""
    path = Path(run_dir)
    if not path.is_dir():
        raise EvalError(f"run directory not found: {path}")
    state_path = path / AGENT_STATE_NAME
    if not state_path.is_file():
        raise EvalError(f"no {AGENT_STATE_NAME} under {path}")
    state = _read_json_object(state_path)
    notes: list[str] = []
    trace_lines = _count_trace_lines(path / AGENT_TRACE_NAME)
    trace_records: list[dict] | None = None
    if trace_lines is not None:
        trace_records, skipped_trace = _read_jsonl(path / AGENT_TRACE_NAME)
        if skipped_trace:
            notes.append(f"{AGENT_TRACE_NAME}: skipped {skipped_trace} unreadable line(s)")
    runs: list[dict] | None = None
    runs_path = path / RUNS_NAME
    if runs_path.is_file():
        runs, skipped_runs = _read_jsonl(runs_path)
        note = f"{RUNS_NAME}: {len(runs)} record(s)"
        if skipped_runs:
            note += f"; skipped {skipped_runs} unreadable line(s)"
        notes.append(note)
    else:
        notes.append(f"no {RUNS_NAME}; gate and intervention metrics are absent")
    status = state.get("status")
    if isinstance(status, str) and status:
        notes.append(f"status: {status}")
    if trace_lines is None:
        notes.append(f"no {AGENT_TRACE_NAME}; trace metrics are absent")
    else:
        notes.append(f"{AGENT_TRACE_NAME}: {trace_lines} line(s)")
    return EvalReport(
        run_dir=str(path),
        kind="agent",
        metrics=agent_metrics(
            state,
            trace_lines=trace_lines,
            trace_records=trace_records,
            runs=runs,
            run_dir=path,
        ),
        notes=notes,
    )


def evaluate_project_run(run_dir: str | Path) -> EvalReport:
    """Evaluate a project run from ``state.json``, ``runs.jsonl``, and the review packet."""
    path = Path(run_dir)
    if not path.is_dir():
        raise EvalError(f"run directory not found: {path}")
    state_path = path / PROJECT_STATE_NAME
    state = _read_json_object(state_path) if state_path.is_file() else None
    runs_path = path / RUNS_NAME
    notes: list[str] = []
    if runs_path.is_file():
        runs, skipped = _read_jsonl(runs_path)
        note = f"{RUNS_NAME}: {len(runs)} record(s)"
        if skipped:
            note += f"; skipped {skipped} unreadable line(s)"
        notes.append(note)
    else:
        runs = []
        notes.append(f"no {RUNS_NAME}; decision and failure metrics are absent")
    structure: dict | None = None
    for candidate in (path / "review" / STRUCTURE_REPORT_NAME, path / STRUCTURE_REPORT_NAME):
        if candidate.is_file():
            structure = _read_json_object(candidate)
            notes.append(f"structure report: {candidate}")
            break
    if structure is None:
        notes.append("no structure report; structure_ok is absent")
    if state is None:
        notes.append(f"no {PROJECT_STATE_NAME}; page and rate metrics are absent")
    return EvalReport(
        run_dir=str(path),
        kind="project",
        metrics=project_metrics(state, runs, structure),
        notes=notes,
    )
