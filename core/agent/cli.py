"""``inkstone agent`` — run the director against a local novel file.

The command is a thin operator shell around the loop: it loads or creates the
checkpoint, applies the CLI's budget/gate flags, and prints what the director
did. ``--status`` reads the checkpoint without a model call, so a human can
inspect a paused run before paying for another turn.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from core.agent.loop import fresh_state, run_comic_agent, status_text
from core.agent.state import SCHEMA_VERSION, AgentState
from core.api import get_chat_provider, get_image_provider
from core.cli_generate import _default_scene, _missing_credentials_message, _providers_configured


def _state_path(out_dir: Path) -> Path:
    return out_dir / "agent_state.json"


def _apply_cli_policy(state: AgentState, args) -> None:
    """Apply explicit operator flags to a resumed checkpoint.

    A flag that was not passed keeps the stored value; the parser's defaults
    are ``None`` for the caps so "resume" never silently lowers a budget an
    earlier run raised.
    """
    if getattr(args, "require_review", False):
        state.gates.require_review = True
    if getattr(args, "no_require_review", False):
        state.gates.require_review = False
    coverage = getattr(args, "min_review_coverage", None)
    if coverage is not None:
        state.gates.min_review_coverage = min(1.0, max(0.0, coverage))
    if getattr(args, "knowledge", True) is False:
        state.knowledge_enabled = False
    if args.chat_budget is not None:
        state.chat_budget = args.chat_budget
    if args.deadline_minutes is not None:
        state.deadline_minutes = args.deadline_minutes
    if args.image_budget is not None:
        state.image_budget = args.image_budget
    if args.max_turns is not None:
        state.max_turns = args.max_turns
    if getattr(args, "team", False):
        state.team_enabled = True
    if getattr(args, "no_team", False):
        state.team_enabled = False
    if getattr(args, "max_delegations", None) is not None:
        state.max_delegations = args.max_delegations
    if getattr(args, "max_worker_turns", None) is not None:
        state.max_worker_turns = args.max_worker_turns
    state.max_redraws = args.max_redraws


def _validate(args) -> str:
    if args.image_budget is not None and args.image_budget < 0:
        return "image budget must be >= 0"
    if args.max_turns is not None and args.max_turns < 1:
        return "max turns must be >= 1"
    if args.chat_budget is not None and args.chat_budget < 0:
        return "chat budget must be >= 0 (0 means unlimited)"
    if args.deadline_minutes is not None and args.deadline_minutes < 0:
        return "deadline must be >= 0 minutes (0 means no deadline)"
    coverage = args.min_review_coverage
    if coverage is not None and not 0.0 <= coverage <= 1.0:
        return "min review coverage must be between 0 and 1"
    if args.max_redraws < 0:
        return "max redraws must be >= 0"
    if args.max_delegations is not None and args.max_delegations < 1:
        return "max delegations must be >= 1"
    if args.max_worker_turns is not None and args.max_worker_turns < 1:
        return "max worker turns must be >= 1"
    if getattr(args, "team", False) and getattr(args, "no_team", False):
        return "pass either --team or --no-team, not both"
    if args.fresh and args.answer:
        return "pass either --fresh or --answer, not both"
    if args.fresh and args.status:
        return "pass either --fresh or --status, not both"
    return ""


def run_agent_command(args) -> int:
    """Load or create a run, then let the director call tools until it stops."""
    problem = _validate(args)
    if problem:
        print(problem, file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    path = _state_path(out_dir)

    if args.status:
        if not path.is_file():
            print(f"no agent checkpoint at {path}", file=sys.stderr)
            return 1
        print(status_text(AgentState.load(path)))
        return 0

    if args.fresh and path.is_file():
        path.unlink()

    if path.is_file() and not args.fresh:
        state = AgentState.load(path)
        state.schema_version = SCHEMA_VERSION
        _apply_cli_policy(state, args)
    else:
        source = args.book
        if source is None:
            scene = _default_scene()
            if scene is None:
                print("a book file is required", file=sys.stderr)
                return 1
            source = str(scene)
        book = Path(source)
        if not book.is_file():
            print(f"book file not found: {source}", file=sys.stderr)
            return 1
        state = fresh_state(
            book.read_text(encoding="utf-8"),
            source_path=str(book),
            out_dir=str(out_dir),
            image_budget=args.image_budget if args.image_budget is not None else 4,
            max_turns=args.max_turns if args.max_turns is not None else 16,
            chat_budget=args.chat_budget or 0,
            deadline_minutes=args.deadline_minutes or 0,
            stop_file=args.stop_file or "",
            knowledge_enabled=args.knowledge,
            require_review=args.require_review,
            min_review_coverage=(
                args.min_review_coverage if args.min_review_coverage is not None else 1.0
            ),
            max_redraws=args.max_redraws,
            team_enabled=args.team,
            max_delegations=(args.max_delegations if args.max_delegations is not None else 6),
            max_worker_turns=(args.max_worker_turns if args.max_worker_turns is not None else 4),
        )
        state.save(path)

    if args.answer and state.status != "awaiting_user":
        print("an answer only resumes a run that is waiting for the user", file=sys.stderr)
        return 2
    if state.status == "paused":
        state.status = "running"
        state.stop_reason = ""
    if state.status == "completed" and not args.answer:
        print(f"already completed: {state.export_path or path}")
        return 0
    if state.status == "awaiting_user" and not args.answer:
        print(state.pending_question)
        print(f'resume: inkstone agent --out {out_dir} --answer "..."')
        return 0
    if state.status == "error" and not args.fresh:
        print(state.error or "previous run failed", file=sys.stderr)
        return 1

    if not _providers_configured():
        print(_missing_credentials_message(), file=sys.stderr)
        return 1

    def _print(action: str, observation: str) -> None:
        print(f"{action}: {observation}")

    state = asyncio.run(
        run_comic_agent(
            state,
            get_chat_provider(),
            get_image_provider(),
            state_path=path,
            answer=args.answer,
            on_event=_print,
            stop_file=args.stop_file,
        )
    )
    if state.status == "error":
        print(state.error, file=sys.stderr)
        return 1
    if state.status == "awaiting_user":
        print(state.pending_question)
        return 0
    if state.export_path:
        print(f"wrote {state.export_path} ({state.export_format})")
    if state.review_path:
        print(f"review: {state.review_path}")
    if state.stop_reason:
        print(f"stopped: {state.stop_reason}")
    print(f"status: {state.status}")
    if state.summary:
        print(f"summary: {state.summary}")
    return 0
