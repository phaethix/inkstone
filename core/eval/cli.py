"""``inkstone eval`` — comic-native metrics over one run's own artifacts.

No model call and no public benchmark: each metric reads a file the run already
wrote (``agent_state.json``, ``agent_trace.jsonl``, ``state.json``,
``runs.jsonl``, or the review packet). A metric with nothing to read is
``absent``, never a pass.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.eval.report import EvalError, EvalReport, evaluate

EVAL_JSON_NAME = "eval.json"
EVAL_MARKDOWN_NAME = "eval.md"


def add_parser(sub) -> argparse.ArgumentParser:
    """Register ``inkstone eval`` on a subparsers action."""
    parser = sub.add_parser(
        "eval",
        help="Comic-native metrics over one local run; reads artifacts, calls no model",
    )
    parser.add_argument(
        "--run",
        required=True,
        metavar="DIR",
        help="Run directory (agent_state.json for a director run, state.json for a project run)",
    )
    parser.add_argument(
        "--format",
        choices=["text", "json", "markdown"],
        default="text",
        help="Report format printed to stdout (default: text)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Also write eval.json and eval.md into the run directory",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 when any metric status is fail (an absent metric does not fail)",
    )
    return parser


def _format_text(report: EvalReport) -> str:
    width = max([len("metric")] + [len(metric.name) for metric in report.metrics])
    lines = [f"run: {report.run_dir}", f"kind: {report.kind}", ""]
    for metric in report.metrics:
        lines.append(
            f"{metric.name:<{width}}  {metric.display_value():>7}  {metric.status:<6}  "
            f"target {metric.target:<8}  {metric.detail}"
        )
    counts = report.counts
    lines.append("")
    lines.append(
        f"{counts['pass']} pass, {counts['warn']} warn, "
        f"{counts['fail']} fail, {counts['absent']} absent"
    )
    if report.notes:
        lines.append("")
        lines.extend(f"note: {note}" for note in report.notes)
    return "\n".join(lines) + "\n"


def _write_report(report: EvalReport, run_dir: Path) -> None:
    payload = json.dumps(report.to_json(), ensure_ascii=False, indent=2) + "\n"
    (run_dir / EVAL_JSON_NAME).write_text(payload, encoding="utf-8")
    (run_dir / EVAL_MARKDOWN_NAME).write_text(report.to_markdown(), encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    """Evaluate ``args.run`` and print it. Returns the process exit code."""
    try:
        report = evaluate(args.run)
    except EvalError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.write:
        try:
            _write_report(report, Path(args.run))
        except OSError as exc:
            print(f"cannot write eval output: {exc}", file=sys.stderr)
            return 2
        for name in (EVAL_JSON_NAME, EVAL_MARKDOWN_NAME):
            print(f"wrote {Path(args.run) / name}", file=sys.stderr)
    if args.format == "json":
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    elif args.format == "markdown":
        print(report.to_markdown(), end="")
    else:
        print(_format_text(report), end="")
    return 1 if args.strict and report.failed else 0
