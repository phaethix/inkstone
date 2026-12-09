"""Comic-native metrics over one run's own artifacts.

Nothing here reads a public benchmark and nothing calls a model: each metric
reads a file the run already wrote. A metric with nothing to read is
``absent`` — never a pass, never a substituted zero.

Thresholds live next to the code that applies them:

* ``panel_completion`` — 1.0 passes; 0.8 up to 1.0 warns (most of the plan is
  drawn); below 0.8 fails.
* ``review_coverage`` — 1.0 passes; anything lower warns, because a rendered
  panel nobody reviewed is unreviewed whether or not the gate required it.
* ``redraw_rate`` — at most 0.25 passes, above warns. These are redraws the
  model asked for, never a human redraw rate.
* ``lettering_span_fidelity`` — below 1.0 fails: a box the lettering engine
  could not fill is broken output, not a style choice.
* ``completion_under_budget`` — 1.0 only for a completed run inside both
  budgets; anything else is 0.0 and fails.
* ``structure_ok`` — the agent's own ``check_structure`` result must be true.
* ``budget_headroom`` — zero image calls left warns, negative fails.
* ``turns_used`` — at most ``max_turns`` passes, above warns.
* ``trace_completeness`` — at least one trace line per turn passes, fewer warn.
* ``export_gate_clear`` — a run that exported while a human gate was unresolved
  fails. No export attempt is ``absent``, not a pass.
* ``artifact_cas_coverage`` — every rendered panel must have a CAS manifest in
  the run's ``index/``. A run that records no key at all is ``absent``.
* ``review_packet`` — ``review/manifest.json`` must exist for a run that claims
  artifacts. Missing is ``absent``, not a pass.
* ``knowledge_provenance`` — retrieved documents must carry a digest and the
  review manifest must record the same digest. No retrieval is ``absent``.
* ``handoff_completeness`` — every recorded specialist handoff has a role, task,
  status and action list. A single-director run passes because team mode is off;
  team mode with no handoff is ``absent``.
* ``gate_refusal_rate`` — gate refusals over gate refusals + successful exports
  from ``runs.jsonl``; above half warns. No event is ``absent``.
* ``human_intervention_count`` — explicit answers, rebuilds, human redraws,
  alias resolutions and review confirmations recorded in the trace/audit; zero
  passes, any intervention warns. Gate refusals are counted separately. No log
  is ``absent``.
* ``export_clearance`` — exports over exports + gate refusals; below half warns.
* ``intervention_density`` — human events over planned/stored pages; above half
  warns. No page denominator is ``absent``.
* ``pages_stored`` — zero stored pages fails.
* ``human_redraw_rate`` — at most 0.25 passes, above warns.
* ``stop_count`` / ``failure_count`` — a log that recorded one warns; a log
  with no such row is absent rather than a fabricated zero.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Status = Literal["pass", "warn", "fail", "absent"]

ABSENT = "absent"

# A page plan that is at least 80% drawn is worth reviewing rather than
# discarding; below that the run left the plan mostly unbuilt.
PANEL_COMPLETION_WARN = 0.8

# A quarter of the panels needing a model-initiated redraw is normal. More
# than that means the panel prompt or the cast anchor is not landing.
REDRAW_RATE_TARGET = 0.25

# A quarter of the pages needing a human redraw is normal. More than that
# means the page plan or the sample gate is not landing.
HUMAN_REDRAW_RATE_TARGET = 0.25


@dataclass(frozen=True)
class Metric:
    """One comic-native measurement and the rule that produced its status.

    ``value`` is ``"absent"`` when nothing could be read; the caller must not
    read that as a zero. ``target`` is the human-readable rule, kept as text so
    a count and a ratio can share the field.
    """

    name: str
    value: float | int | str
    unit: str
    status: Status
    target: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "status": self.status,
            "target": self.target,
            "detail": self.detail,
        }

    def display_value(self) -> str:
        """Stable text for tables: booleans as true/false, ratios to 3 places."""
        if isinstance(self.value, bool):
            return "true" if self.value else "false"
        if isinstance(self.value, float):
            return f"{self.value:.3f}"
        return str(self.value)


def absent(name: str, unit: str, target: str, detail: str) -> Metric:
    """A metric with nothing to read. Never a pass, never a made-up zero."""
    return Metric(name=name, value=ABSENT, unit=unit, status="absent", target=target, detail=detail)


def _int_field(record: dict, key: str) -> int | None:
    """A JSON integer field, or ``None`` when it is absent or not a number.

    ``bool`` is excluded: ``true`` is not a count.
    """
    value = record.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _planned_panels(state: dict) -> int:
    """Panels the run planned: sum of ``len(page["panels"])`` over ``state.pages``."""
    pages = state.get("pages")
    if not isinstance(pages, dict):
        return 0
    entries = pages.get("pages")
    if not isinstance(entries, list):
        return 0
    planned = 0
    for page in entries:
        if not isinstance(page, dict):
            continue
        panels = page.get("panels")
        if isinstance(panels, list):
            planned += len(panels)
    return planned


def _panel_records(state: dict) -> list[dict]:
    panels = state.get("panels")
    if not isinstance(panels, list):
        return []
    return [panel for panel in panels if isinstance(panel, dict)]


def _rendered_panels(panels: list[dict]) -> list[dict]:
    return [panel for panel in panels if str(panel.get("path") or "").strip()]


def _panel_completion(state: dict) -> Metric:
    name, unit, target = "panel_completion", "ratio", "1.0"
    planned = _planned_panels(state)
    if planned <= 0:
        return absent(name, unit, target, "no planned panel (state.pages is null or empty)")
    rendered = len(_rendered_panels(_panel_records(state)))
    value = rendered / planned
    if value >= 1.0:
        status: Status = "pass"
    elif value >= PANEL_COMPLETION_WARN:
        status = "warn"
    else:
        status = "fail"
    detail = f"{rendered}/{planned} planned panel(s) have a rendered image"
    if rendered > planned:
        detail += " (more rendered panels than planned)"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _review_coverage(state: dict, panels: list[dict]) -> Metric:
    name, unit, target = "review_coverage", "ratio", "1.0"
    rendered = _rendered_panels(panels)
    if not rendered:
        return absent(name, unit, target, "no rendered panel to review")
    reviewed = [panel for panel in rendered if panel.get("consistent") is not None]
    value = len(reviewed) / len(rendered)
    detail = f"{len(reviewed)}/{len(rendered)} rendered panel(s) carry a review verdict"
    gates = state.get("gates")
    if isinstance(gates, dict):
        if gates.get("require_review") is True:
            detail += "; the review gate was required"
        minimum = gates.get("min_review_coverage")
        if isinstance(minimum, (int, float)) and not isinstance(minimum, bool):
            detail += f"; gate minimum {minimum}"
    status: Status = "pass" if value >= 1.0 else "warn"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _redraw_rate(panels: list[dict]) -> Metric:
    """Model-initiated redraws per rendered panel — not a human redraw rate."""
    name, unit, target = "redraw_rate", "ratio", "<=0.25"
    rendered = _rendered_panels(panels)
    if not rendered:
        return absent(name, unit, target, "no rendered panel, so there is no redraw rate")
    redraws = 0
    for panel in panels:
        redraws += max(_int_field(panel, "redraws") or 0, 0)
    value = redraws / len(rendered)
    status: Status = "pass" if value <= REDRAW_RATE_TARGET else "warn"
    detail = f"{redraws} model-requested redraw(s) over {len(rendered)} rendered panel(s)"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _lettering_span_fidelity(state: dict) -> Metric:
    name, unit, target = "lettering_span_fidelity", "ratio", "1.0"
    raw = state.get("lettering")
    entries = [entry for entry in raw if isinstance(entry, dict)] if isinstance(raw, list) else []
    if not entries:
        return absent(name, unit, target, "the lettering stage recorded no boxes")
    boxes = 0
    valid = 0
    counted = 0
    for entry in entries:
        entry_boxes = _int_field(entry, "boxes")
        entry_valid = _int_field(entry, "valid_spans")
        if entry_boxes is None or entry_valid is None:
            continue
        boxes += max(entry_boxes, 0)
        valid += max(entry_valid, 0)
        counted += 1
    if counted == 0:
        return absent(name, unit, target, "lettering entries record no boxes/valid_spans counts")
    if boxes <= 0:
        return absent(name, unit, target, "the lettering stage recorded zero boxes")
    value = valid / boxes
    status: Status = "pass" if value >= 1.0 else "fail"
    detail = f"{valid}/{boxes} lettering box(es) carry a valid span"
    if counted != len(entries):
        detail += f"; ignored {len(entries) - counted} entry(ies) without span counts"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _completion_under_budget(state: dict) -> Metric:
    name, unit, target = "completion_under_budget", "ratio", "1.0"
    missing = [
        key
        for key in ("image_calls", "image_budget", "turns", "max_turns")
        if _int_field(state, key) is None
    ]
    status_text = state.get("status")
    if not isinstance(status_text, str) or not status_text:
        missing.insert(0, "status")
    if missing:
        return absent(name, unit, target, "agent_state.json is missing " + ", ".join(missing))
    image_calls = _int_field(state, "image_calls") or 0
    image_budget = _int_field(state, "image_budget") or 0
    turns = _int_field(state, "turns") or 0
    max_turns = _int_field(state, "max_turns") or 0
    done = status_text == "completed" and image_calls <= image_budget and turns <= max_turns
    value = 1.0 if done else 0.0
    detail = (
        f"status={status_text}, image_calls={image_calls}/{image_budget}, turns={turns}/{max_turns}"
    )
    if not done:
        detail += " (the run did not finish inside both budgets)"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status="pass" if done else "fail",
        target=target,
        detail=detail,
    )


def _agent_structure_ok(state: dict) -> Metric:
    name, unit, target = "structure_ok", "bool", "True"
    structure = state.get("structure")
    if not isinstance(structure, dict) or "ok" not in structure:
        return absent(
            name, unit, target, "the check_structure tool did not run (no state.structure)"
        )
    ok = structure.get("ok")
    if not isinstance(ok, bool):
        return absent(name, unit, target, "state.structure.ok is not a boolean")
    detail = "check_structure reported ok" if ok else "check_structure reported a problem"
    return Metric(
        name=name,
        value=ok,
        unit=unit,
        status="pass" if ok else "fail",
        target=target,
        detail=detail,
    )


def _headroom(name: str, spent: int, budget: int, unit: str) -> Metric:
    value = budget - spent
    if value < 0:
        status: Status = "fail"
    elif value == 0:
        status = "warn"
    else:
        status = "pass"
    detail = f"{spent} {unit} spent of {budget} budgeted; {value} left"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status=status,
        target=">=0",
        detail=detail,
    )


def _budget_headroom(state: dict) -> Metric:
    calls = _int_field(state, "image_calls")
    budget = _int_field(state, "image_budget")
    if calls is None or budget is None:
        return absent(
            "budget_headroom",
            "images",
            ">=0",
            "agent_state.json has no image_budget/image_calls",
        )
    return _headroom("budget_headroom", calls, budget, "images")


def _turns_used(state: dict) -> Metric:
    name, unit = "turns_used", "turns"
    turns = _int_field(state, "turns")
    max_turns = _int_field(state, "max_turns")
    if turns is None or max_turns is None:
        return absent(name, unit, "<= max_turns", "agent_state.json has no turns/max_turns")
    status: Status = "pass" if turns <= max_turns else "warn"
    return Metric(
        name=name,
        value=turns,
        unit=unit,
        status=status,
        target=f"<={max_turns}",
        detail=f"{turns} of {max_turns} turn(s) used",
    )


def _chat_headroom(state: dict) -> Metric:
    name = "chat_headroom"
    calls = _int_field(state, "chat_calls")
    budget = _int_field(state, "chat_budget")
    if calls is None or budget is None:
        return absent(name, "calls", ">=0", "this run recorded no chat_calls/chat_budget")
    if budget <= 0:
        # The director treats chat_budget=0 as unlimited, so there is no cap to
        # report headroom against. A fabricated zero here would claim a limit.
        return absent(
            name,
            "calls",
            ">=0",
            f"chat_budget is {budget}, which this build treats as unlimited ({calls} used)",
        )
    return _headroom(name, calls, budget, "calls")


def _trace_completeness(state: dict, trace_lines: int | None) -> Metric:
    name, unit, target = "trace_completeness", "ratio", ">=1.0"
    if trace_lines is None:
        return absent(name, unit, target, "no agent_trace.jsonl in the run directory")
    turns = _int_field(state, "turns")
    if turns is None or turns <= 0:
        return absent(name, unit, target, "agent_state.json records no turn to compare against")
    value = trace_lines / turns
    status: Status = "pass" if value >= 1.0 else "warn"
    detail = f"{trace_lines} trace line(s) for {turns} turn(s)"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _pending_alias_count(state: dict) -> int:
    candidates = state.get("alias_candidates")
    if not isinstance(candidates, list):
        return 0
    return sum(
        1
        for item in candidates
        if isinstance(item, dict) and not str(item.get("decision") or "").strip()
    )


def _reviewed_count(state: dict) -> int:
    return sum(
        1
        for panel in _rendered_panels(_panel_records(state))
        if panel.get("consistent") is not None
    )


def _export_gate_clear(state: dict) -> Metric:
    """A run that exported under an unresolved human gate is a release failure."""
    name, unit, target = "export_gate_clear", "bool", "True"
    export_path = str(state.get("export_path") or "").strip()
    if not export_path:
        return absent(name, unit, target, "the run did not export (no export_path)")
    gates = state.get("gates")
    gates = gates if isinstance(gates, dict) else {}
    blocked = gates.get("export_blocked")
    reason = str(gates.get("blocked_reason") or "").strip()
    pending = _pending_alias_count(state)
    planned = _planned_panels(state)
    rendered = len(_rendered_panels(_panel_records(state)))
    review_gate = gates.get("require_review") is True
    minimum = gates.get("min_review_coverage")
    minimum = (
        minimum if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) else 1.0
    )
    coverage = 0.0 if rendered == 0 else min(1.0, _reviewed_count(state) / rendered)

    problems: list[str] = []
    if blocked is True or reason:
        problems.append(reason or "the checkpoint says export was blocked")
    if pending:
        problems.append(f"{pending} alias pair(s) still undecided")
    if planned and rendered < planned:
        problems.append(f"{planned - rendered} planned panel(s) not drawn")
    if review_gate and coverage < minimum:
        problems.append(f"review coverage {coverage:.0%} below the {minimum:.0%} gate")
    if problems:
        return Metric(
            name=name,
            value=False,
            unit=unit,
            status="fail",
            target=target,
            detail=f"exported {export_path} while a gate was unresolved: " + "; ".join(problems),
        )
    return Metric(
        name=name,
        value=True,
        unit=unit,
        status="pass",
        target=target,
        detail=f"exported {export_path} with no unresolved gate",
    )


def _artifact_cas_coverage(state: dict, run_dir: Path | None) -> Metric:
    name, unit, target = "artifact_cas_coverage", "ratio", "1.0"
    rendered = _rendered_panels(_panel_records(state))
    if not rendered:
        return absent(name, unit, target, "no rendered panel to look up in the store")
    keyed = [panel for panel in rendered if str(panel.get("cas_key") or "").strip()]
    if not keyed:
        return absent(
            name,
            unit,
            target,
            "no rendered panel records a CAS key (run predates artifact recording)",
        )
    if run_dir is None:
        return absent(name, unit, target, "no run directory to verify index/ manifests")
    missing = []
    for panel in keyed:
        key = str(panel["cas_key"])
        digest = key.removeprefix("sha256:")
        if not (Path(run_dir) / "index" / f"{digest}.json").is_file():
            missing.append(key)
    value = (len(keyed) - len(missing)) / len(rendered)
    status: Status = "pass" if value >= 1.0 and len(keyed) == len(rendered) else "fail"
    detail = f"{len(keyed) - len(missing)}/{len(rendered)} rendered panel(s) have a CAS manifest"
    if len(keyed) != len(rendered):
        detail += f"; {len(rendered) - len(keyed)} panel(s) record no key"
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _review_packet(state: dict, run_dir: Path | None) -> Metric:
    name, unit, target = "review_packet", "bool", "True"
    if run_dir is None:
        return absent(name, unit, target, "no run directory")
    manifest = Path(run_dir) / "review" / "manifest.json"
    if not manifest.is_file():
        return absent(name, unit, target, "no review/manifest.json (packet disabled or absent)")
    return Metric(
        name=name,
        value=True,
        unit=unit,
        status="pass",
        target=target,
        detail="review/manifest.json is present",
    )


def _knowledge_provenance(state: dict, run_dir: Path | None) -> Metric:
    name, unit, target = "knowledge_provenance", "bool", "True"
    raw = state.get("knowledge_refs")
    refs = [ref for ref in raw if isinstance(ref, dict)] if isinstance(raw, list) else []
    if not refs:
        return absent(name, unit, target, "the run retrieved no scene knowledge")
    missing = [str(ref.get("doc_id") or "?") for ref in refs if not ref.get("digest")]
    if missing:
        return Metric(
            name=name,
            value=False,
            unit=unit,
            status="fail",
            target=target,
            detail=f"retrieved document(s) without a digest: {', '.join(missing)}",
        )
    digest = hashlib.sha256()
    for ref in refs:
        digest.update(f"{ref.get('doc_id')}:{ref.get('digest')}".encode())
    expected = "sha256:" + digest.hexdigest()
    if run_dir is None:
        return absent(name, unit, target, "no run directory to read the review manifest")
    manifest = Path(run_dir) / "review" / "manifest.json"
    if not manifest.is_file():
        return Metric(
            name=name,
            value=False,
            unit=unit,
            status="fail",
            target=target,
            detail="retrieved knowledge has no review manifest to record its provenance",
        )
    try:
        import json

        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Metric(
            name=name,
            value=False,
            unit=unit,
            status="fail",
            target=target,
            detail="review/manifest.json is unreadable",
        )
    recorded = (
        payload.get("agent", {}).get("knowledge", {}).get("digest")
        if isinstance(payload.get("agent"), dict)
        else ""
    )
    if recorded != expected:
        return Metric(
            name=name,
            value=False,
            unit=unit,
            status="fail",
            target=target,
            detail=f"manifest digest {recorded or '(none)'} does not match {expected}",
        )
    return Metric(
        name=name,
        value=True,
        unit=unit,
        status="pass",
        target=target,
        detail=f"{len(refs)} document(s) provenance recorded",
    )


def _handoff_completeness(state: dict) -> Metric:
    name, unit, target = "handoff_completeness", "ratio", "1.0"
    raw = state.get("handoffs")
    handoffs = [row for row in raw if isinstance(row, dict)] if isinstance(raw, list) else []
    if not handoffs:
        if state.get("team_enabled") is True:
            return absent(name, unit, target, "team mode is on but no delegation was recorded")
        return Metric(
            name=name,
            value=1.0,
            unit=unit,
            status="pass",
            target=target,
            detail="single-director run (team mode off)",
        )
    required = ("handoff_id", "role", "task", "status")
    incomplete = []
    for row in handoffs:
        missing = [key for key in required if not str(row.get(key) or "").strip()]
        if not isinstance(row.get("actions"), list):
            missing.append("actions")
        if missing:
            incomplete.append(f"{row.get('handoff_id') or '?'}: {', '.join(missing)}")
    value = (len(handoffs) - len(incomplete)) / len(handoffs)
    if incomplete:
        return Metric(
            name=name,
            value=value,
            unit=unit,
            status="fail",
            target=target,
            detail="; ".join(incomplete),
        )
    stopped = sum(1 for row in handoffs if row.get("status") == "stopped")
    detail = f"{len(handoffs)} handoff(s) record role, task, status and actions"
    if stopped:
        detail += f"; {stopped} stopped by a cap"
    return Metric(name=name, value=1.0, unit=unit, status="pass", target=target, detail=detail)


def _gate_refusal_rate(runs: list[dict] | None) -> Metric:
    name, unit, target = "gate_refusal_rate", "ratio", "<=0.5"
    if not runs:
        return absent(name, unit, target, "no runs.jsonl records to count gate/export events")
    gate = sum(1 for row in runs if row.get("kind") == "gate")
    export = sum(1 for row in runs if row.get("kind") == "export")
    total = gate + export
    if total == 0:
        return absent(name, unit, target, "runs.jsonl records no gate refusal or export")
    value = gate / total
    status: Status = "pass" if value <= 0.5 else "warn"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status=status,
        target=target,
        detail=f"{gate} gate refusal(s) and {export} export(s) recorded",
    )


_HUMAN_RUN_KINDS = frozenset({"rebuild", "redraw", "alias_resolve", "review_confirm"})


def _human_events(trace_records: list[dict] | None, runs: list[dict] | None) -> list[str]:
    """Explicit human actions, not gate refusals or model-initiated redraws.

    Producers write these through ``core.comic.interventions``. A model redraw
    has no event; a web/manual redraw does. ``gate`` is measured separately.
    """
    events: list[str] = []
    for row in trace_records or []:
        if row.get("kind") == "answer":
            events.append("answer")
    for row in runs or []:
        kind = row.get("kind")
        if kind not in _HUMAN_RUN_KINDS:
            continue
        # The director may write alias_resolve when it executes a human's
        # decision; only a non-director actor is a human intervention.
        if str(row.get("actor") or "human") == "director":
            continue
        events.append(str(kind))
    return events


def _human_intervention_count(
    trace_records: list[dict] | None,
    runs: list[dict] | None,
) -> Metric:
    name, unit, target = "human_intervention_count", "events", "0"
    if not trace_records and not runs:
        return absent(name, unit, target, "no trace or runs.jsonl records")
    events = _human_events(trace_records, runs)
    value = len(events)
    counts: dict[str, int] = {}
    for event in events:
        counts[event] = counts.get(event, 0) + 1
    detail = ", ".join(f"{count} {kind}" for kind, count in sorted(counts.items())) or "none"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status="pass" if value == 0 else "warn",
        target=target,
        detail=detail,
    )


def _export_clearance(runs: list[dict] | None) -> Metric:
    name, unit, target = "export_clearance", "ratio", ">=0.5"
    if not runs:
        return absent(name, unit, target, "no runs.jsonl records to count exports/gates")
    gate = sum(1 for row in runs if row.get("kind") == "gate")
    export = sum(1 for row in runs if row.get("kind") == "export")
    total = gate + export
    if total == 0:
        return absent(name, unit, target, "runs.jsonl records no export or gate refusal")
    value = export / total
    status: Status = "pass" if value >= 0.5 else "warn"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status=status,
        target=target,
        detail=f"{export} export(s), {gate} gate refusal(s) in runs.jsonl",
    )


def _planned_page_count(state: dict) -> int:
    pages = state.get("pages")
    if isinstance(pages, dict):
        entries = pages.get("pages")
        if isinstance(entries, list):
            return sum(1 for page in entries if isinstance(page, dict))
    pages_done = state.get("pages_done")
    if isinstance(pages_done, list):
        return sum(1 for page in pages_done if isinstance(page, str))
    return 0


def _intervention_density(
    state: dict,
    trace_records: list[dict] | None,
    runs: list[dict] | None,
) -> Metric:
    name, unit, target = "intervention_density", "ratio", "<=0.5"
    if not trace_records and not runs:
        return absent(name, unit, target, "no trace or runs.jsonl records")
    events = len(_human_events(trace_records, runs))
    pages = _planned_page_count(state)
    if pages <= 0:
        return absent(name, unit, target, "no planned or stored page to use as denominator")
    value = events / pages
    status: Status = "pass" if value <= 0.5 else "warn"
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status=status,
        target=target,
        detail=f"{events} human event(s) over {pages} page(s)",
    )


def agent_metrics(
    state: dict,
    *,
    trace_lines: int | None = None,
    trace_records: list[dict] | None = None,
    runs: list[dict] | None = None,
    run_dir: str | Path | None = None,
) -> list[Metric]:
    """Every agent metric, in report order. ``state`` is the parsed JSON object.

    ``trace_lines`` is the number of non-blank lines in ``agent_trace.jsonl``,
    or ``None`` when the file is absent.
    """
    panels = _panel_records(state)
    return [
        _panel_completion(state),
        _review_coverage(state, panels),
        _redraw_rate(panels),
        _lettering_span_fidelity(state),
        _completion_under_budget(state),
        _agent_structure_ok(state),
        _budget_headroom(state),
        _turns_used(state),
        _chat_headroom(state),
        _trace_completeness(state, trace_lines),
        _export_gate_clear(state),
        _artifact_cas_coverage(state, Path(run_dir) if run_dir is not None else None),
        _review_packet(state, Path(run_dir) if run_dir is not None else None),
        _knowledge_provenance(state, Path(run_dir) if run_dir is not None else None),
        _handoff_completeness(state),
        _gate_refusal_rate(runs),
        _human_intervention_count(trace_records, runs),
        _export_clearance(runs),
        _intervention_density(state, trace_records, runs),
    ]


def _pages_stored(state: dict | None) -> Metric:
    name, unit, target = "pages_stored", "pages", ">=1"
    if state is None:
        return absent(name, unit, target, "no state.json in the run directory")
    pages_done = state.get("pages_done")
    if not isinstance(pages_done, list):
        return absent(name, unit, target, "state.json has no pages_done list")
    value = len(pages_done)
    return Metric(
        name=name,
        value=value,
        unit=unit,
        status="pass" if value > 0 else "fail",
        target=target,
        detail=f"{value} page(s) recorded in state.pages_done",
    )


def _project_completion(state: dict | None) -> Metric:
    """A completion flag only when the state actually stores one.

    This build's ``ProjectState`` records a ``stage``, not a ``status``, so the
    metric stays absent rather than pretending ``pages_done`` alone is a
    finished book. The state is read as data, so a run that does record a
    status is evaluated instead of ignored.
    """
    name, unit, target = "completion", "bool", "True"
    if state is None:
        return absent(name, unit, target, "no state.json in the run directory")
    status = state.get("status")
    if not isinstance(status, str) or not status:
        return absent(name, unit, target, "state.json records no status field in this build")
    pages_done = state.get("pages_done")
    if not isinstance(pages_done, list):
        return absent(name, unit, target, "state.json has no pages_done list")
    done = status in {"complete", "completed"} and len(pages_done) > 0
    detail = f"status={status}, {len(pages_done)} page(s) recorded in state.pages_done"
    return Metric(
        name=name,
        value=done,
        unit=unit,
        status="pass" if done else "fail",
        target=target,
        detail=detail,
    )


def _project_structure_ok(structure: dict | None) -> Metric:
    name, unit, target = "structure_ok", "bool", "True"
    if structure is None:
        return absent(name, unit, target, "no review/structure_report.json in the run directory")
    ok = structure.get("ok")
    if not isinstance(ok, bool):
        return absent(name, unit, target, "structure_report.json has no boolean ok")
    detail = "the stored structure report is ok" if ok else "the stored structure report is not ok"
    checks = structure.get("checks")
    if isinstance(checks, list):
        failing = [
            str(check.get("name") or "unnamed")
            for check in checks
            if isinstance(check, dict) and check.get("status") not in (None, "pass")
        ]
        if failing:
            detail += "; failing checks: " + ", ".join(failing)
    return Metric(
        name=name,
        value=ok,
        unit=unit,
        status="pass" if ok else "fail",
        target=target,
        detail=detail,
    )


def _redraw_events(records: list[dict]) -> int | None:
    """Human redraw decisions in ``runs.jsonl``; ``None`` when the log has none.

    Three shapes can carry one: a ``gate`` summary row with ``reason_tiers``
    (one count per redraw tier), a ``rebuild`` row (a human releasing a
    tombstone so the stage redoes, or a count the row carries), and any row
    whose ``decision``/``choice`` is ``redraw``. A ``gate`` row for ``--yes``
    carries none of these and is not a redraw decision.
    """
    found = False
    total = 0
    for record in records:
        kind = record.get("kind")
        tiers = record.get("reason_tiers")
        if kind == "gate" and isinstance(tiers, dict):
            found = True
            for count in tiers.values():
                if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                    total += count
            continue
        if kind == "rebuild":
            found = True
            count = _int_field(record, "redraws")
            total += 1 if count is None else max(count, 0)
            continue
        if record.get("decision") == "redraw" or record.get("choice") == "redraw":
            found = True
            total += 1
            continue
        count = _int_field(record, "redraws")
        if kind == "gate" and count is not None:
            found = True
            total += max(count, 0)
    return total if found else None


def _human_redraw_rate(state: dict | None, runs: list[dict]) -> Metric:
    """Human redraw decisions over pages attempted, not a model redraw rate."""
    name, unit, target = "human_redraw_rate", "ratio", "<=0.25"
    redraws = _redraw_events(runs)
    if redraws is None:
        return absent(name, unit, target, "no human redraw decision in runs.jsonl")
    pages_done = state.get("pages_done") if isinstance(state, dict) else None
    if not isinstance(pages_done, list):
        return absent(
            name,
            unit,
            target,
            f"{redraws} redraw decision(s) recorded but state.pages_done is missing, "
            "so there is no denominator",
        )
    attempted = len(pages_done)
    if attempted <= 0:
        return absent(
            name,
            unit,
            target,
            f"{redraws} redraw decision(s) recorded but state.pages_done is empty, "
            "so there is no denominator",
        )
    value = redraws / attempted
    status: Status = "pass" if value <= HUMAN_REDRAW_RATE_TARGET else "warn"
    detail = (
        f"{redraws} human redraw decision(s) over {attempted} page(s) recorded in state.pages_done"
    )
    return Metric(name=name, value=value, unit=unit, status=status, target=target, detail=detail)


def _record_count(name: str, records: list[dict], kind: str) -> Metric:
    """Count one authoritative ``runs.jsonl`` kind. Absence is not a zero."""
    matching = [record for record in records if record.get("kind") == kind]
    if not matching:
        return absent(name, "records", "0", f"no {kind} record in runs.jsonl")
    if kind == "stop":
        reasons = sorted({str(record.get("reason") or "unknown") for record in matching})
        detail = f"{len(matching)} stop record(s); reasons: " + ", ".join(reasons)
    else:
        stages = sorted({str(record.get("stage") or "unknown") for record in matching})
        detail = f"{len(matching)} failure record(s); stages: " + ", ".join(stages)
    return Metric(
        name=name,
        value=len(matching),
        unit="records",
        status="warn",
        target="0",
        detail=detail,
    )


def project_metrics(
    state: dict | None,
    runs: list[dict],
    structure: dict | None,
) -> list[Metric]:
    """Every project metric, in report order.

    ``state`` is the parsed ``state.json`` (``None`` when absent), ``runs``
    the readable ``runs.jsonl`` records, and ``structure`` the parsed review
    packet report (``None`` when absent).
    """
    return [
        _pages_stored(state),
        _project_completion(state),
        _project_structure_ok(structure),
        _human_redraw_rate(state, runs),
        _record_count("stop_count", runs, "stop"),
        _record_count("failure_count", runs, "failure"),
    ]
