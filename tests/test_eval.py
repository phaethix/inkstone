"""Comic-native eval: metric names, thresholds, absent rules, and the CLI.

Every number is read from files a run already wrote: temporary agent and
project runs cover the formulas, and the committed fixture proves the CI
command exits 0. No network, no model.
"""

import argparse
import json
from pathlib import Path

import pytest

from core.eval import EvalError, evaluate, evaluate_agent_run, evaluate_project_run
from core.eval import cli as eval_cli
from core.eval.metrics import Metric, agent_metrics

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_GATE_BLOCKED = Path(__file__).parent / "fixtures" / "agent_gate_blocked"
FIXTURE_RUN = REPO_ROOT / "tests" / "fixtures" / "agent_run"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    eval_cli.add_parser(sub)
    return parser


def _cli(run, *flags):
    args = _parser().parse_args(["eval", "--run", str(run), *flags])
    return eval_cli.run(args)


def _panel(panel_id, page_id, *, consistent=True, redraws=0, path=None):
    return {
        "panel_id": panel_id,
        "page_id": page_id,
        "path": f"agent_panels/{panel_id}.png" if path is None else path,
        "consistent": consistent,
        "redraws": redraws,
        "issues": [],
    }


def _agent_state(**overrides):
    state = {
        "schema": 2,
        "status": "completed",
        "image_budget": 8,
        "image_calls": 4,
        "chat_budget": 16,
        "chat_calls": 8,
        "max_turns": 12,
        "turns": 6,
        "gates": {"require_review": True, "min_review_coverage": 1.0},
        "pages": {
            "pages": [
                {"page_id": "page1", "panels": [{"panel_id": "p1"}, {"panel_id": "p2"}]},
                {"page_id": "page2", "panels": [{"panel_id": "p3"}, {"panel_id": "p4"}]},
            ]
        },
        "panels": [
            _panel("p1", "page1"),
            _panel("p2", "page1"),
            _panel("p3", "page2"),
            _panel("p4", "page2"),
        ],
        "lettering": [
            {"page_id": "page1", "boxes": 3, "valid_spans": 3, "invalid_spans": 0},
            {"page_id": "page2", "boxes": 3, "valid_spans": 3, "invalid_spans": 0},
        ],
        "structure": {"ok": True},
    }
    state.update(overrides)
    return state


def _write_agent_run(tmp_path, state, *, trace_lines=None, name="run"):
    run = tmp_path / name
    run.mkdir()
    (run / "agent_state.json").write_text(json.dumps(state), encoding="utf-8")
    if trace_lines is not None:
        rows = [json.dumps({"turn": index + 1}) for index in range(trace_lines)]
        (run / "agent_trace.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return run


def _state_with_counts(planned, rendered, *, reviewed=None, redraws=0):
    """A state whose plan has ``planned`` panels and whose art has ``rendered``."""
    ids = [f"p{index}" for index in range(planned)]
    pages = {"pages": [{"page_id": "page1", "panels": [{"panel_id": key} for key in ids]}]}
    panels = []
    for index, panel_id in enumerate(ids[:rendered]):
        consistent = True if reviewed is None or index < reviewed else None
        panels.append(_panel(panel_id, "page1", consistent=consistent, redraws=redraws))
    return _agent_state(pages=pages, panels=panels)


def _write_project_run(tmp_path, *, state=None, runs=None, structure=None):
    run = tmp_path / "project"
    run.mkdir(parents=True, exist_ok=True)
    if state is not None:
        (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    if runs is not None:
        payload = "".join(
            line if isinstance(line, str) else json.dumps(line) + "\n" for line in runs
        )
        (run / "runs.jsonl").write_text(payload, encoding="utf-8")
    if structure is not None:
        path = run / "review" / "structure_report.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(structure), encoding="utf-8")
    return run


# Agent metrics
def test_a_completed_run_passes_every_metric_with_exact_values(tmp_path):
    run = _write_agent_run(tmp_path, _agent_state(), trace_lines=6)
    report = evaluate(run)
    assert report.kind == "agent"
    # The synthetic run predates the CAS/review packet and exports nothing, so
    # the artifact and gate metrics are absent — never a fabricated pass.
    assert report.counts == {"pass": 13, "warn": 0, "fail": 0, "absent": 6}
    assert report.failed is False

    assert report.metric("panel_completion").value == 1.0
    assert report.metric("panel_completion").status == "pass"
    assert report.metric("review_coverage").value == 1.0
    assert report.metric("redraw_rate").value == 0.0
    assert report.metric("redraw_rate").target == "<=0.25"
    assert report.metric("lettering_span_fidelity").value == 1.0
    assert report.metric("completion_under_budget").value == 1.0
    assert report.metric("structure_ok").value is True
    assert report.metric("budget_headroom").value == 4
    assert report.metric("turns_used").value == 6
    assert report.metric("chat_headroom").value == 8
    assert report.metric("trace_completeness").value == 1.0


def test_a_paused_over_budget_run_is_not_complete_and_has_no_headroom(tmp_path):
    state = _agent_state(status="paused", image_budget=4, image_calls=4)
    report = evaluate(_write_agent_run(tmp_path, state))
    completion = report.metric("completion_under_budget")
    assert completion.value == 0.0
    assert completion.status == "fail"
    assert report.metric("budget_headroom").value == 0
    assert report.metric("budget_headroom").status == "warn"


def test_a_run_that_breaks_its_turn_budget_does_not_count_as_complete(tmp_path):
    state = _agent_state(turns=13, max_turns=12)
    report = evaluate(_write_agent_run(tmp_path, state, trace_lines=13))
    assert report.metric("completion_under_budget").value == 0.0
    assert report.metric("completion_under_budget").status == "fail"
    assert report.metric("turns_used").value == 13
    assert report.metric("turns_used").status == "warn"


def test_a_run_that_spends_past_its_image_budget_fails_headroom(tmp_path):
    state = _agent_state(image_budget=4, image_calls=5)
    report = evaluate(_write_agent_run(tmp_path, state))
    assert report.metric("budget_headroom").value == -1
    assert report.metric("budget_headroom").status == "fail"


def test_no_pages_is_absent_not_pass(tmp_path):
    state = _agent_state(pages=None, panels=[], lettering=[])
    del state["structure"]
    report = evaluate(_write_agent_run(tmp_path, state))
    for name in (
        "panel_completion",
        "review_coverage",
        "redraw_rate",
        "lettering_span_fidelity",
        "structure_ok",
        "trace_completeness",
    ):
        metric = report.metric(name)
        assert metric.status == "absent", name
        assert metric.value == "absent", name


def test_panel_completion_warns_between_eighty_percent_and_full_and_fails_below(tmp_path):
    warned = evaluate(_write_agent_run(tmp_path, _state_with_counts(5, 4), name="warn"))
    assert warned.metric("panel_completion").value == pytest.approx(0.8)
    assert warned.metric("panel_completion").status == "warn"

    failed = evaluate(_write_agent_run(tmp_path, _state_with_counts(4, 3), name="fail"))
    assert failed.metric("panel_completion").value == pytest.approx(0.75)
    assert failed.metric("panel_completion").status == "fail"


def test_an_unreviewed_panel_warns_review_coverage(tmp_path):
    report = evaluate(_write_agent_run(tmp_path, _state_with_counts(4, 4, reviewed=3)))
    coverage = report.metric("review_coverage")
    assert coverage.value == pytest.approx(0.75)
    assert coverage.status == "warn"


def test_a_redraw_rate_above_a_quarter_warns(tmp_path):
    at_target = _state_with_counts(4, 4)
    at_target["panels"][0]["redraws"] = 1
    report = evaluate(_write_agent_run(tmp_path, at_target, name="at-target"))
    assert report.metric("redraw_rate").value == pytest.approx(0.25)
    assert report.metric("redraw_rate").status == "pass"

    above = _state_with_counts(4, 4)
    above["panels"][0]["redraws"] = 1
    above["panels"][1]["redraws"] = 1
    report = evaluate(_write_agent_run(tmp_path, above, name="above"))
    assert report.metric("redraw_rate").value == pytest.approx(0.5)
    assert report.metric("redraw_rate").status == "warn"


def test_lettering_with_invalid_spans_fails_and_no_lettering_is_absent(tmp_path):
    invalid = _agent_state(
        lettering=[{"page_id": "page1", "boxes": 4, "valid_spans": 3, "invalid_spans": 1}]
    )
    report = evaluate(_write_agent_run(tmp_path, invalid, name="invalid"))
    fidelity = report.metric("lettering_span_fidelity")
    assert fidelity.value == pytest.approx(0.75)
    assert fidelity.status == "fail"

    no_stage = _agent_state(lettering=[])
    report = evaluate(_write_agent_run(tmp_path, no_stage, name="absent"))
    assert report.metric("lettering_span_fidelity").status == "absent"


def test_structure_ok_must_be_true_when_the_tool_ran(tmp_path):
    report = evaluate(_write_agent_run(tmp_path, _agent_state(structure={"ok": False})))
    assert report.metric("structure_ok").value is False
    assert report.metric("structure_ok").status == "fail"


def test_trace_completeness_needs_a_trace_and_turns(tmp_path):
    no_trace = evaluate(_write_agent_run(tmp_path, _agent_state(), name="no-trace"))
    assert no_trace.metric("trace_completeness").status == "absent"
    assert no_trace.metric("trace_completeness").value == "absent"

    short = evaluate(_write_agent_run(tmp_path, _agent_state(), trace_lines=3, name="short"))
    completeness = short.metric("trace_completeness")
    assert completeness.value == pytest.approx(0.5)
    assert completeness.status == "warn"

    no_turns = evaluate(
        _write_agent_run(tmp_path, _agent_state(turns=0), trace_lines=2, name="no-turns")
    )
    assert no_turns.metric("trace_completeness").status == "absent"


def test_missing_budget_fields_are_absent_not_zero(tmp_path):
    state = _agent_state()
    del state["image_budget"]
    del state["image_calls"]
    report = evaluate(_write_agent_run(tmp_path, state))
    assert report.metric("budget_headroom").status == "absent"
    assert report.metric("completion_under_budget").status == "absent"


def test_an_unlimited_chat_budget_reports_no_headroom(tmp_path):
    report = evaluate(_write_agent_run(tmp_path, _agent_state(chat_budget=0)))
    chat = report.metric("chat_headroom")
    assert chat.status == "absent"
    assert "unlimited" in chat.detail


# Report
def test_json_and_markdown_are_deterministic(tmp_path):
    report = evaluate(_write_agent_run(tmp_path, _agent_state(), trace_lines=6))
    assert report.to_json() == report.to_json()
    assert report.to_markdown() == report.to_markdown()

    payload = report.to_json()
    assert payload["schema"] == 1
    assert payload["kind"] == "agent"
    assert payload["ok"] is True
    assert [metric["name"] for metric in payload["metrics"]][0] == "panel_completion"
    assert payload["notes"]

    markdown = report.to_markdown()
    assert markdown.startswith("# inkstone eval")
    assert "| metric | value | unit | status | target | detail |" in markdown
    assert "| panel_completion | 1.000 | ratio | pass | 1.0 |" in markdown


def test_metric_display_value_and_dict():
    metric = Metric(
        name="x",
        value=0.5,
        unit="ratio",
        status="warn",
        target="1.0",
        detail="half",
    )
    assert metric.display_value() == "0.500"
    assert metric.to_dict() == {
        "name": "x",
        "value": 0.5,
        "unit": "ratio",
        "status": "warn",
        "target": "1.0",
        "detail": "half",
    }
    assert Metric("b", True, "bool", "pass", "True", "ok").display_value() == "true"


# CLI
def test_cli_json_format(tmp_path, capsys):
    run = _write_agent_run(tmp_path, _agent_state(), trace_lines=6)
    assert _cli(run, "--format", "json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["kind"] == "agent"
    assert payload["ok"] is True
    names = [metric["name"] for metric in payload["metrics"]]
    assert "panel_completion" in names
    assert "trace_completeness" in names


def test_cli_markdown_format(tmp_path, capsys):
    run = _write_agent_run(tmp_path, _agent_state())
    assert _cli(run, "--format", "markdown") == 0
    assert capsys.readouterr().out.startswith("# inkstone eval")


def test_cli_strict_exit_code_follows_failed_metrics(tmp_path, capsys):
    good = _write_agent_run(tmp_path, _agent_state(), trace_lines=6)
    assert _cli(good, "--strict") == 0

    bad = _write_agent_run(tmp_path, _state_with_counts(4, 1), name="bad")
    assert _cli(bad) == 0
    capsys.readouterr()
    assert _cli(bad, "--strict") == 1


def test_cli_write_puts_eval_json_and_markdown_in_the_run_dir(tmp_path, capsys):
    run = _write_agent_run(tmp_path, _agent_state(), trace_lines=6)
    assert _cli(run, "--write", "--format", "text") == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("run: ")
    assert (run / "eval.json").is_file()
    assert (run / "eval.md").is_file()
    payload = json.loads((run / "eval.json").read_text(encoding="utf-8"))
    assert payload["kind"] == "agent"
    assert (run / "eval.md").read_text(encoding="utf-8").startswith("# inkstone eval")
    assert "wrote" in captured.err


def test_cli_missing_run_dir_is_a_clean_error(tmp_path, capsys):
    missing = tmp_path / "nope"
    assert _cli(missing) == 2
    captured = capsys.readouterr()
    assert "run directory not found" in captured.err
    assert "Traceback" not in captured.err
    with pytest.raises(EvalError):
        evaluate(missing)


def test_an_empty_run_dir_is_a_clean_error(tmp_path, capsys):
    run = tmp_path / "empty"
    run.mkdir()
    assert _cli(run) == 2
    assert "no agent_state.json or project artifact" in capsys.readouterr().err


def test_a_malformed_agent_state_is_a_clean_error(tmp_path, capsys):
    run = tmp_path / "broken"
    run.mkdir()
    (run / "agent_state.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(EvalError):
        evaluate(run)
    assert _cli(run) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_the_committed_fixture_passes_strict_and_has_no_absent_metric(capsys):
    report = evaluate(FIXTURE_RUN)
    assert report.kind == "agent"
    assert report.counts == {"pass": 19, "warn": 0, "fail": 0, "absent": 0}
    assert _cli(FIXTURE_RUN, "--strict", "--format", "text") == 0
    assert "11 trace line(s)" in capsys.readouterr().out


def test_a_run_that_exported_under_a_human_gate_fails(capsys):
    """Release contract: an unresolved human gate must make `--strict` fail."""
    report = evaluate(FIXTURE_GATE_BLOCKED)
    assert report.kind == "agent"
    gate_metric = report.metric("export_gate_clear")
    assert gate_metric.status == "fail"
    assert "alias" in gate_metric.detail
    assert report.failed is True
    assert _cli(FIXTURE_GATE_BLOCKED, "--strict", "--format", "text") == 1
    assert "export_gate_clear" in capsys.readouterr().out


def test_absent_artifact_evidence_is_not_a_pass():
    """No CAS key at all is `absent`; silently calling it a pass hides the gap."""
    state = _agent_state(panels=[_panel("p1", "page1", path="p1.png")])
    metrics = {metric.name: metric for metric in agent_metrics(state, run_dir="/tmp/nope")}
    assert metrics["artifact_cas_coverage"].status == "absent"
    assert metrics["review_packet"].status == "absent"
    assert metrics["knowledge_provenance"].status == "absent"


# Project metrics
def _stop(stage="render", reason="budget"):
    return {"kind": "stop", "stage": stage, "reason": reason, "ts": "2026-01-05T09:00:00+00:00"}


def _gate(tiers):
    return {
        "kind": "gate",
        "acceptance_rate": 0.8,
        "reason_tiers": tiers,
        "sample_size": 4,
        "ts": "2026-01-05T09:00:00+00:00",
    }


def test_a_project_run_with_only_runs_jsonl_is_absent_but_does_not_crash(tmp_path):
    runs = [
        _gate({"bible": 1}),
        _stop(),
        {"kind": "failure", "stage": "render", "error": "Timeout"},
    ]
    run = _write_project_run(tmp_path, runs=runs)
    report = evaluate(run)
    assert report.kind == "project"
    assert report.metric("pages_stored").status == "absent"
    assert report.metric("completion").status == "absent"
    assert report.metric("structure_ok").status == "absent"
    assert report.metric("human_redraw_rate").status == "absent"
    assert report.metric("stop_count").value == 1
    assert report.metric("stop_count").status == "warn"
    assert report.metric("failure_count").value == 1
    assert report.metric("failure_count").status == "warn"


def test_a_project_run_reads_pages_the_review_packet_and_human_redraws(tmp_path):
    pages = ["c0000-p0000", "c0000-p0001", "c0000-p0002", "c0000-p0003"]
    state = {"project_id": "p", "pages_done": pages}
    runs = [_gate({"bible": 1}), {"kind": "intent", "stage": "render", "key": pages[0]}]
    structure = {"ok": True, "checks": [{"name": "source", "status": "pass"}]}
    run = _write_project_run(tmp_path, state=state, runs=runs, structure=structure)
    report = evaluate(run)
    assert report.metric("pages_stored").value == 4
    assert report.metric("pages_stored").status == "pass"
    assert report.metric("structure_ok").value is True
    assert report.metric("structure_ok").status == "pass"
    assert report.metric("human_redraw_rate").value == pytest.approx(0.25)
    assert report.metric("human_redraw_rate").status == "pass"
    assert report.metric("stop_count").status == "absent"
    # This build records a stage, not a status, so completion stays absent.
    assert report.metric("completion").status == "absent"


def test_project_completion_is_read_only_when_a_status_exists(tmp_path):
    pages = ["c0000-p0000"]
    done = _write_project_run(
        tmp_path,
        state={"project_id": "p", "status": "complete", "pages_done": pages},
        runs=[],
    )
    report = evaluate(done)
    assert report.metric("completion").value is True
    assert report.metric("completion").status == "pass"

    paused = _write_project_run(
        tmp_path / "paused",
        state={"project_id": "p", "status": "paused", "pages_done": pages},
        runs=[],
    )
    report = evaluate(paused)
    assert report.metric("completion").value is False
    assert report.metric("completion").status == "fail"


def test_a_human_redraw_rate_above_a_quarter_warns(tmp_path):
    state = {"project_id": "p", "pages_done": ["a", "b", "c", "d"]}
    run = _write_project_run(tmp_path, state=state, runs=[_gate({"bible": 2})])
    report = evaluate(run)
    assert report.metric("human_redraw_rate").value == pytest.approx(0.5)
    assert report.metric("human_redraw_rate").status == "warn"


def test_a_failing_review_packet_fails_structure_ok(tmp_path):
    structure = {"ok": False, "checks": [{"name": "beats", "status": "fail"}]}
    run = _write_project_run(tmp_path, state={"project_id": "p"}, structure=structure)
    report = evaluate(run)
    assert report.metric("structure_ok").value is False
    assert report.metric("structure_ok").status == "fail"
    assert "beats" in report.metric("structure_ok").detail


def test_a_structure_report_next_to_state_json_is_read_as_a_fallback(tmp_path):
    run = _write_project_run(tmp_path, state={"project_id": "p"})
    (run / "structure_report.json").write_text(
        json.dumps({"ok": True, "checks": [{"name": "source", "status": "pass"}]}),
        encoding="utf-8",
    )
    report = evaluate(run)
    assert report.metric("structure_ok").status == "pass"
    assert any("structure_report.json" in note for note in report.notes)


def test_zero_stored_pages_fails_a_project_run(tmp_path):
    run = _write_project_run(tmp_path, state={"project_id": "p", "pages_done": []})
    report = evaluate(run)
    assert report.metric("pages_stored").value == 0
    assert report.metric("pages_stored").status == "fail"


def test_unreadable_runs_jsonl_lines_are_skipped_with_a_note(tmp_path):
    run = _write_project_run(tmp_path, runs=["{not json\n", _gate({})])
    report = evaluate(run)
    assert any("skipped 1 unreadable line" in note for note in report.notes)
    assert report.metric("human_redraw_rate").status == "absent"


def test_evaluate_project_run_works_directly_on_a_runs_only_directory(tmp_path):
    run = _write_project_run(tmp_path, runs=[_gate({"bible": 1})])
    report = evaluate_project_run(run)
    assert report.kind == "project"
    assert report.metric("human_redraw_rate").status == "absent"


def test_evaluate_agent_run_requires_agent_state_json(tmp_path):
    run = _write_project_run(tmp_path, runs=[_gate({"bible": 1})])
    with pytest.raises(EvalError):
        evaluate_agent_run(run)


def test_export_gate_clear_recomputes_completeness_and_review():
    """The metric must not trust a stale `export_blocked` flag."""
    state = _agent_state(
        export_path="comic_out/demo/comic.pdf",
        panels=[_panel("p1", "page1"), _panel("p2", "page1", path=None)],
        gates={"require_review": True, "min_review_coverage": 1.0, "export_blocked": False},
    )
    metrics = {metric.name: metric for metric in agent_metrics(state)}
    assert metrics["export_gate_clear"].status == "fail"
    assert "not drawn" in metrics["export_gate_clear"].detail

    unreviewed = _agent_state(
        export_path="comic_out/demo/comic.pdf",
        panels=[_panel("p1", "page1", consistent=None)],
        gates={"require_review": True, "min_review_coverage": 1.0, "export_blocked": False},
    )
    metric = {m.name: m for m in agent_metrics(unreviewed)}["export_gate_clear"]
    assert metric.status == "fail"
    assert "review coverage" in metric.detail


def test_handoff_metric_distinguishes_single_director_team_and_malformed():
    single = {m.name: m for m in agent_metrics(_agent_state())}
    assert single["handoff_completeness"].status == "pass"
    assert "single-director" in single["handoff_completeness"].detail

    team_without_work = {m.name: m for m in agent_metrics(_agent_state(team_enabled=True))}
    assert team_without_work["handoff_completeness"].status == "absent"

    team = _agent_state(
        team_enabled=True,
        handoffs=[
            {
                "handoff_id": "hf-001-painter",
                "role": "painter",
                "task": "draw the panel",
                "status": "completed",
                "actions": ["render_panel"],
            }
        ],
    )
    metric = {m.name: m for m in agent_metrics(team)}["handoff_completeness"]
    assert metric.status == "pass"
    assert metric.value == 1.0

    malformed = _agent_state(
        team_enabled=True,
        handoffs=[{"handoff_id": "hf-002", "role": "painter", "status": "completed"}],
    )
    metric = {m.name: m for m in agent_metrics(malformed)}["handoff_completeness"]
    assert metric.status == "fail"
    assert "task" in metric.detail


def test_gate_refusal_and_intervention_metrics_use_the_audit_logs():
    runs = [
        {"kind": "gate", "gate": "export", "reason": "alias"},
        {"kind": "export", "pages": 1},
        {"kind": "export", "pages": 1},
    ]
    trace = [{"kind": "answer", "answer": "keep separate"}, {"kind": "turn"}]
    metrics = {m.name: m for m in agent_metrics(_agent_state(), trace_records=trace, runs=runs)}
    assert metrics["gate_refusal_rate"].status == "pass"
    assert metrics["gate_refusal_rate"].value == pytest.approx(1 / 3)
    assert metrics["human_intervention_count"].status == "warn"
    assert metrics["human_intervention_count"].value == 1
    assert metrics["export_clearance"].status == "pass"
    assert metrics["export_clearance"].value == pytest.approx(2 / 3)
    # One human answer over two planned pages.
    assert metrics["intervention_density"].status == "pass"
    assert metrics["intervention_density"].value == pytest.approx(0.5)

    no_events = {m.name: m for m in agent_metrics(_agent_state(), trace_records=[], runs=[])}
    assert no_events["gate_refusal_rate"].status == "absent"
    assert no_events["human_intervention_count"].status == "absent"


def test_human_interventions_count_rebuilds_and_human_redraws_not_gates():
    runs = [
        {"kind": "rebuild", "source": "cli", "keys": ["c0000-p0000"]},
        {"kind": "redraw", "source": "web", "keys": ["c0000-p0001"]},
        {"kind": "alias_resolve", "source": "web", "actor": "human"},
        {"kind": "gate", "gate": "export", "reason": "alias"},
        {"kind": "gate", "gate": "export", "reason": "review"},
        {"kind": "export", "pages": 1},
    ]
    metrics = {m.name: m for m in agent_metrics(_agent_state(), trace_records=[], runs=runs)}
    assert metrics["human_intervention_count"].value == 3
    assert metrics["human_intervention_count"].status == "warn"
    assert "rebuild" in metrics["human_intervention_count"].detail
    assert "redraw" in metrics["human_intervention_count"].detail
    assert "alias_resolve" in metrics["human_intervention_count"].detail
    assert "gate refusal" not in metrics["human_intervention_count"].detail
    assert metrics["gate_refusal_rate"].status == "warn"
    assert metrics["export_clearance"].status == "warn"


def test_director_alias_resolution_is_not_a_human_intervention(tmp_path):
    from core.agent.state import AgentState, AliasCandidate
    from core.agent.tools import Decision, _resolve_alias

    state = AgentState(
        out_dir=str(tmp_path),
        alias_candidates=[AliasCandidate(alias="祥子", canonical="骆驼祥子", reason="contained")],
    )
    message = _resolve_alias(
        state,
        Decision(
            action="resolve_alias",
            alias="祥子",
            canonical="骆驼祥子",
            alias_decision="keep",
        ),
    )
    assert message.startswith("kept ")
    rows = [
        json.loads(line)
        for line in (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    alias_row = [row for row in rows if row["kind"] == "alias_resolve"][-1]
    assert alias_row["actor"] == "director"

    metrics = {
        m.name: m for m in agent_metrics(state.model_dump(mode="json"), trace_records=[], runs=rows)
    }
    assert metrics["human_intervention_count"].value == 0
