"""``inkstone agent`` — run the director against a local novel file.

The command is a thin operator shell around the loop: it loads or creates the
checkpoint, applies the CLI's budget/gate flags, and prints what the director
did. ``--status`` reads the checkpoint without a model call, so a human can
inspect a paused run before paying for another turn.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

from core.agent.chapters import (
    ChapterError,
    chapter_slice,
    chapter_state_path,
    read_chapter_index,
    write_chapter_entry,
)
from core.agent.loop import fresh_state, run_comic_agent, status_text
from core.agent.state import SCHEMA_VERSION, AgentState
from core.agent.tools import persist_shared_bible, seed_shared_bible
from core.api import get_chat_provider, get_image_provider
from core.cli_generate import _default_scene, _missing_credentials_message, _providers_configured


def _state_path(out_dir: Path, chapter: int | None = None) -> Path:
    if chapter is not None:
        return chapter_state_path(out_dir, chapter)
    return out_dir / "agent_state.json"


def _fresh_reset(out_dir: Path, chapter: int | None, path: Path) -> None:
    """Drop stale run artifacts for a --fresh start.

    A chapter run clears only that chapter directory. The parent book-level
    Visual Bible and sibling chapter directories stay in place.
    """
    if chapter is not None:
        chapter_dir = path.parent
        if chapter_dir.is_dir():
            for child in chapter_dir.iterdir():
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        return
    if path.is_file():
        path.unlink()


def _apply_output_target(state: AgentState, args) -> None:
    """Scale the plan and chapter window when the operator asks for more pages."""
    pages = getattr(args, "pages", None)
    panels = getattr(args, "panels", None)
    full_chapter = bool(getattr(args, "full_chapter", False))
    if pages is None and panels is None and not full_chapter:
        return
    if panels is not None:
        state.panel_budget = panels
        state.target_pages = max(1, (panels + 3) // 4)
    elif pages is not None:
        state.target_pages = pages
        state.panel_budget = pages * 4
    if full_chapter:
        state.full_chapter = True
    if pages is not None or panels is not None or full_chapter:
        state.excerpt_chars = 0
        state.full_chapter = True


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
    _apply_output_target(state, args)
    if getattr(args, "team", False):
        state.team_enabled = True
    if getattr(args, "no_team", False):
        state.team_enabled = False
    if getattr(args, "max_delegations", None) is not None:
        state.max_delegations = args.max_delegations
    if getattr(args, "max_worker_turns", None) is not None:
        state.max_worker_turns = args.max_worker_turns
    if getattr(args, "knowledge_rounds", None) is not None:
        state.knowledge_max_rounds = args.knowledge_rounds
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
    if args.knowledge_rounds is not None and not 1 <= args.knowledge_rounds <= 4:
        return "knowledge rounds must be between 1 and 4"
    if getattr(args, "team", False) and getattr(args, "no_team", False):
        return "pass either --team or --no-team, not both"
    if args.fresh and args.answer:
        return "pass either --fresh or --answer, not both"
    if args.fresh and args.status:
        return "pass either --fresh or --status, not both"
    if getattr(args, "chapter", None) is not None and args.chapter < 0:
        return "chapter index must be >= 0"
    pages = getattr(args, "pages", None)
    if pages is not None and pages < 1:
        return "pages must be >= 1"
    panels = getattr(args, "panels", None)
    if panels is not None and panels < 1:
        return "panels must be >= 1"
    return ""


def _write_chapter_index(out_dir: Path, chapter: int | None, path: Path, state: AgentState) -> None:
    """Record one chapter run's status in the parent index; no-op for root runs."""
    if chapter is None:
        return
    try:
        relative = path.relative_to(out_dir)
    except ValueError:
        relative = path
    try:
        write_chapter_entry(
            out_dir,
            chapter,
            {
                "index": chapter,
                "heading": state.chapter_heading,
                "status": state.status,
                "state_path": str(relative),
                "export_path": state.export_path,
                "turns": state.turns,
                "image_calls": state.image_calls,
                "chat_calls": state.chat_calls,
                "stop_reason": state.stop_reason,
            },
        )
    except OSError:
        pass


def run_agent_command(args) -> int:
    """Load or create a run, then let the director call tools until it stops."""
    problem = _validate(args)
    if problem:
        print(problem, file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    chapter = getattr(args, "chapter", None)
    path = _state_path(out_dir, chapter)

    if getattr(args, "chapter_list", False):
        payload = read_chapter_index(out_dir)
        chapters = payload.get("chapters") or {}
        if not chapters:
            print(f"no chapter index under {out_dir}")
            return 1
        for key, row in chapters.items():
            print(
                f"chapter {key}: {row.get('status', '?')}  "
                f"export={row.get('export_path') or '-'}  turns={row.get('turns', 0)}"
            )
        return 0

    if args.status:
        if not path.is_file():
            print(f"no agent checkpoint at {path}", file=sys.stderr)
            return 1
        print(status_text(AgentState.load(path)))
        return 0

    if args.fresh:
        _fresh_reset(out_dir, chapter, path)

    if path.is_file() and not args.fresh:
        state = AgentState.load(path)
        state.schema_version = SCHEMA_VERSION
        # A copied or relocated run keeps the saved out_dir from the original
        # directory. Rebind every resume, including non-chapter copies, so
        # trace, runs and review evidence stay inside the active --out.
        state.rebind_out_dir(path.parent)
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
        source_text = book.read_text(encoding="utf-8")
        chapter_heading = ""
        selected_text = source_text
        if chapter is not None:
            try:
                selected = chapter_slice(source_text, chapter)
            except ChapterError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            selected_text = selected.text
            chapter_heading = selected.heading
        state = fresh_state(
            selected_text,
            source_path=str(book),
            out_dir=str(path.parent) if chapter is not None else str(out_dir),
            chapter_index=chapter,
            chapter_heading=chapter_heading,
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
            knowledge_max_rounds=(
                args.knowledge_rounds if args.knowledge_rounds is not None else 2
            ),
        )
        _apply_output_target(state, args)
        if chapter is not None:
            seed_shared_bible(state, out_dir)
        state.save(path)

    if args.answer and state.status != "awaiting_user":
        print("an answer only resumes a run that is waiting for the user", file=sys.stderr)
        return 2
    if state.status == "paused":
        state.status = "running"
        state.stop_reason = ""
        state.error = ""
    if state.status == "completed" and not args.answer:
        print(f"already completed: {state.export_path or path}")
        _write_chapter_index(out_dir, chapter, path, state)
        return 0
    if state.status == "awaiting_user" and not args.answer:
        print(state.pending_question)
        chapter_hint = f" --chapter {chapter}" if chapter is not None else ""
        print(f'resume: inkstone agent --out {out_dir}{chapter_hint} --answer "..."')
        _write_chapter_index(out_dir, chapter, path, state)
        return 0
    if state.status == "error" and not args.fresh:
        print(state.error or "previous run failed", file=sys.stderr)
        _write_chapter_index(out_dir, chapter, path, state)
        return 1

    if not _providers_configured():
        print(_missing_credentials_message(), file=sys.stderr)
        _write_chapter_index(out_dir, chapter, path, state)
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
        _write_chapter_index(out_dir, chapter, path, state)
        return 1
    if state.status == "awaiting_user":
        print(state.pending_question)
        _write_chapter_index(out_dir, chapter, path, state)
        return 0
    if chapter is not None and state.bible:
        persist_shared_bible(state, out_dir)
    if state.export_path:
        print(f"wrote {state.export_path} ({state.export_format})")
    if state.review_path:
        print(f"review: {state.review_path}")
    if state.stop_reason:
        print(f"stopped: {state.stop_reason}")
    print(f"status: {state.status}")
    if state.summary:
        print(f"summary: {state.summary}")
    _write_chapter_index(out_dir, chapter, path, state)
    return 0
