"""Operator-safe local actions over an existing checkpoint.

These are the production steps an MCP host or a shell operator may run without
starting another model turn: export, letter, structure, and read-only gate and
role snapshots. They load the same ``agent_state.json`` and call the same tool
functions as the director loop. Export and lettering require an explicit
``confirm`` from the caller; export still refuses on an unresolved human gate.

No model call, no provider credential, no second pipeline.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from core.agent.artifacts import AgentArtifacts
from core.agent.budget import (
    ChatBudgetExceeded,
    CountingChat,
    is_rate_limit_error,
    rate_limit_stop,
    record_stop,
    stop_before_turn,
)
from core.agent.gates import refresh_gates
from core.agent.loop import run_comic_agent, status_text
from core.agent.roles import ROLE_SPECS
from core.agent.state import AgentState
from core.agent.tools import (
    Decision,
    execute,
    export_checkpoint,
    letter_checkpoint,
    structure_checkpoint,
)
from core.api import get_chat_provider, get_image_provider

STATE_NAME = "agent_state.json"


class OperatorError(ValueError):
    """The checkpoint is missing or unreadable."""


@dataclass(frozen=True)
class OperatorResult:
    ok: bool
    text: str


def load_state(run_dir: str | Path) -> AgentState:
    path = Path(run_dir).expanduser() / STATE_NAME
    if not path.is_file():
        raise OperatorError(f"no {STATE_NAME} under {Path(run_dir).expanduser()}")
    try:
        state = AgentState.load(path)
    except (OSError, ValueError) as exc:
        raise OperatorError(f"{STATE_NAME} is unreadable: {exc}") from exc
    # The caller's directory is authoritative for writes; a checkpoint moved
    # between machines may still carry the old absolute out_dir.
    state.out_dir = str(Path(run_dir).expanduser())
    return state


def gates_snapshot(run_dir: str | Path) -> dict:
    """Read-only gate and budget snapshot for a host agent."""
    state = load_state(run_dir)
    refresh_gates(state)
    return {
        "status": state.status,
        "pending_question": state.pending_question,
        "stop_reason": state.stop_reason,
        "spent": {
            "image_calls": state.image_calls,
            "image_budget": state.image_budget,
            "chat_calls": state.chat_calls,
            "chat_budget": state.chat_budget,
            "turns": state.turns,
            "max_turns": state.max_turns,
        },
        "gates": state.gates.model_dump(),
        "team": {
            "enabled": state.team_enabled,
            "delegations": state.delegations,
            "max_delegations": state.max_delegations,
        },
        "export_path": state.export_path,
    }


def roles_snapshot() -> dict:
    """The closed specialist catalog; read-only and framework-free."""
    return {
        "roles": [
            {
                "name": role.name,
                "description": role.description,
                "actions": list(role.actions),
            }
            for role in ROLE_SPECS.values()
        ]
    }


def _operator_stop(state: AgentState):
    stop_file = Path(state.stop_file).expanduser() if state.stop_file else None
    return stop_before_turn(state, stop_file=stop_file)


def _pause_rate_limit(state: AgentState) -> OperatorResult:
    stop = rate_limit_stop()
    record_stop(state, stop)
    state.save(Path(state.out_dir) / STATE_NAME)
    return OperatorResult(False, stop.detail)


def run_plan(
    run_dir: str | Path,
    *,
    confirm: bool = False,
    chat=None,
) -> OperatorResult:
    """Plan and ground shots for an existing checkpoint under the same budgets/gates."""
    if not confirm:
        return OperatorResult(False, "planning needs confirm=true; allow four to six chat calls")
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    if state.status == "completed":
        return OperatorResult(False, "run is completed; start a new run to replan")
    stop = _operator_stop(state)
    if stop is not None:
        return OperatorResult(False, f"plan refused: {stop.reason}: {stop.detail}")
    try:
        provider = chat or get_chat_provider()
    except Exception as exc:  # noqa: BLE001 — no credentials is a readable operator failure
        return OperatorResult(False, f"plan failed: {type(exc).__name__}: {exc}")
    counted = CountingChat(provider, state)
    try:
        message = asyncio.run(execute(state, Decision(action="plan_pages"), counted, None))
    except ChatBudgetExceeded as exc:
        state.save(Path(state.out_dir) / STATE_NAME)
        return OperatorResult(False, str(exc))
    except Exception as exc:  # noqa: BLE001 — the caller gets a readable failure
        if is_rate_limit_error(exc):
            return _pause_rate_limit(state)
        state.save(Path(state.out_dir) / STATE_NAME)
        return OperatorResult(False, f"plan failed: {type(exc).__name__}: {exc}")
    state.save(Path(state.out_dir) / STATE_NAME)
    AgentArtifacts(state).finish()
    return OperatorResult(message.startswith("planned panels"), message)


def run_draw(
    run_dir: str | Path,
    *,
    panel_id: str = "",
    confirm: bool = False,
    image=None,
) -> OperatorResult:
    """Draw one planned panel for an existing checkpoint; gates/budgets still apply."""
    if not confirm:
        return OperatorResult(False, "drawing needs confirm=true; it spends an image call")
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    if state.status == "completed":
        return OperatorResult(False, "run is completed; start a new run to draw")
    stop = _operator_stop(state)
    if stop is not None:
        return OperatorResult(False, f"draw refused: {stop.reason}: {stop.detail}")
    try:
        provider = image or get_image_provider()
    except Exception as exc:  # noqa: BLE001 — no credentials is a readable operator failure
        return OperatorResult(False, f"draw failed: {type(exc).__name__}: {exc}")
    try:
        message = asyncio.run(
            execute(
                state,
                Decision(action="render_panel", panel_id=panel_id),
                None,
                provider,
            )
        )
    except Exception as exc:  # noqa: BLE001 — the caller gets a readable failure
        if is_rate_limit_error(exc):
            return _pause_rate_limit(state)
        return OperatorResult(False, f"draw failed: {type(exc).__name__}: {exc}")
    state.save(Path(state.out_dir) / STATE_NAME)
    AgentArtifacts(state).finish()
    return OperatorResult(message.startswith("drew "), message)


def run_answer(
    run_dir: str | Path,
    answer: str,
    *,
    chat=None,
    image=None,
) -> OperatorResult:
    """Answer a waiting director and resume it through the real loop."""
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    if state.status != "awaiting_user":
        return OperatorResult(False, "the run is not waiting for an answer")
    if not (answer or "").strip():
        return OperatorResult(False, "answer must not be empty")
    try:
        chat_provider = chat or get_chat_provider()
        image_provider = image or get_image_provider()
    except Exception as exc:  # noqa: BLE001 — no credentials is a readable failure
        return OperatorResult(False, f"answer failed: {type(exc).__name__}: {exc}")
    try:
        state = asyncio.run(
            run_comic_agent(
                state,
                chat_provider,
                image_provider,
                state_path=Path(state.out_dir) / STATE_NAME,
                answer=answer,
            )
        )
    except Exception as exc:  # noqa: BLE001 — the checkpoint is already persisted
        return OperatorResult(False, f"answer failed: {type(exc).__name__}: {exc}")
    AgentArtifacts(state).finish()
    return OperatorResult(state.status != "error", status_text(state))


def run_export(run_dir: str | Path, *, fmt: str = "pdf", confirm: bool = False) -> OperatorResult:
    if not confirm:
        return OperatorResult(False, "export needs confirm=true; it writes a book file")
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    reason = refresh_gates(state)
    if reason:
        return OperatorResult(False, f"export refused: {reason}")
    message = export_checkpoint(state, fmt)
    if message.startswith("exported ") or (
        message.startswith("lettered ") and "; exported " in message
    ):
        state.save(Path(state.out_dir) / STATE_NAME)
        AgentArtifacts(state).finish()
        return OperatorResult(True, message)
    return OperatorResult(False, message)


def run_letter(run_dir: str | Path, *, confirm: bool = False) -> OperatorResult:
    if not confirm:
        return OperatorResult(False, "lettering needs confirm=true; it writes page files")
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    message = letter_checkpoint(state)
    state.save(Path(state.out_dir) / STATE_NAME)
    AgentArtifacts(state).finish()
    return OperatorResult(message.startswith("lettered "), message)


def run_structure(run_dir: str | Path) -> OperatorResult:
    try:
        state = load_state(run_dir)
    except OperatorError as exc:
        return OperatorResult(False, str(exc))
    message = structure_checkpoint(state)
    state.save(Path(state.out_dir) / STATE_NAME)
    AgentArtifacts(state).finish()
    return OperatorResult(message.startswith("structure: ok"), message)


__all__ = [
    "OperatorError",
    "OperatorResult",
    "STATE_NAME",
    "gates_snapshot",
    "load_state",
    "roles_snapshot",
    "run_answer",
    "run_draw",
    "run_export",
    "run_letter",
    "run_plan",
    "run_structure",
]
