"""``inkstone agent`` — run the director against a local novel file."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState
from core.api import get_chat_provider, get_image_provider
from core.cli_generate import _default_scene, _missing_credentials_message, _providers_configured


def _state_path(out_dir: Path) -> Path:
    return out_dir / "agent_state.json"


def run_agent_command(args) -> int:
    """Load or create a run, then let the director call tools until it stops."""
    if args.fresh and args.answer:
        print("pass either --fresh or --answer, not both", file=sys.stderr)
        return 2
    if args.image_budget < 0 or args.max_turns < 1:
        print("image budget must be >= 0 and max turns must be >= 1", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    path = _state_path(out_dir)
    if args.fresh and path.is_file():
        path.unlink()

    if path.is_file() and not args.fresh:
        state = AgentState.load(path)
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
            image_budget=args.image_budget,
            max_turns=args.max_turns,
        )
        state.save(path)

    if args.answer and state.status != "awaiting_user":
        print("an answer only resumes a run that is waiting for the user", file=sys.stderr)
        return 2
    if state.status == "paused":
        state.status = "running"
    if state.status == "completed" and not args.answer:
        print(f"already completed: {state.export_path or path}")
        return 0
    if state.status == "awaiting_user" and not args.answer:
        print(state.pending_question)
        print(f"resume: inkstone agent --out {out_dir} --answer \"...\"")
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
        )
    )
    if state.status == "error":
        print(state.error, file=sys.stderr)
        return 1
    if state.status == "awaiting_user":
        print(state.pending_question)
        return 0
    if state.export_path:
        print(f"wrote {state.export_path}")
    print(f"status: {state.status}")
    return 0
