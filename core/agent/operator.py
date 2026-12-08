"""Operator-safe local actions over an existing checkpoint.

These are the production steps an MCP host or a shell operator may run without
starting another model turn: export, letter, structure, and read-only gate and
role snapshots. They load the same ``agent_state.json`` and call the same tool
functions as the director loop. Export and lettering require an explicit
``confirm`` from the caller; export still refuses on an unresolved human gate.

No model call, no provider credential, no second pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core.agent.artifacts import AgentArtifacts
from core.agent.gates import refresh_gates
from core.agent.roles import ROLE_SPECS
from core.agent.state import AgentState
from core.agent.tools import export_checkpoint, letter_checkpoint, structure_checkpoint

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
    if message.startswith("exported "):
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
    "run_export",
    "run_letter",
    "run_structure",
]
