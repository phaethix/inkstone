"""Bounded specialist workers over the same comic production state.

The supervisor delegates one task to one fixed-role worker. The worker sees the
same ``AgentState`` and calls the same stage tools, but it is offered only the
tool schemas its role allows. It cannot ask the user, resolve an alias, export,
finish, or delegate again; those belong to the supervisor and the human.

A worker turn is not a director turn: it does not consume ``max_turns``. Every
worker chat call still goes through ``CountingChat`` and the shared chat budget,
and image calls still charge the shared image budget. A worker stop (stop file,
deadline, chat budget) is returned to the supervisor, which writes the one stop
record and checkpoint transition.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from core.agent.budget import (
    ChatBudgetExceeded,
    StopDecision,
    is_rate_limit_error,
    rate_limit_stop,
    stop_before_worker_turn,
)
from core.agent.roles import ROLE_NAMES, role_spec
from core.agent.state import AgentState, Handoff, bounded_arguments, now_iso
from core.agent.tools import DECIDE_CHOICE, DECIDE_TOOL, execute
from core.agent.toolset import (
    REPORT_DONE_TOOL_NAME,
    ToolCallError,
    ToolTurn,
    normalize_decision,
    normalize_report_done,
    normalize_tool_call,
    split_tool_call,
    supplied_arguments,
    worker_tool_schemas,
)
from core.agent.trace import append_handoff, append_worker_turn
from core.api.chat_provider import (
    ToolArgumentsError,
    ToolCallMissing,
    ToolNameUnavailable,
    supports_tool_selection,
)

WORKER_PROMPT = """\
You are a specialist worker in a comic production, working under a supervising
director. The director delegated this task:
{task}

Your role: {role}
{role_prompt}

Allowed production actions for this role (nothing else):
{allowed}

Rules:
{tool_rules}
- Never ask the user, export, finish, resolve an alias, or delegate. The
  supervisor owns those.
- Do not invent completion. Report what you did in the observation.
- If the state lacks something you need, finish the delegation and say so.

Current state:
"""

WORKER_RULES_DIRECT = """\
- Call exactly one of the allowed production tools per turn, using that tool's
  own arguments.
- Call report_done with a one-line summary when the task is finished or cannot
  proceed.
"""

WORKER_RULES_DECIDE = """\
- Call decide exactly once per turn. Do not call a tool directly.
- Set done=true and put a one-line result in summary when the task is finished
  or cannot proceed. The action you send with done=true is ignored.
"""


@dataclass
class WorkerOutcome:
    """What one delegation produced, including a possible run-level stop."""

    handoff: Handoff
    stop: StopDecision | None = None
    summary: str = ""


def _decision_messages(
    state: AgentState,
    role: str,
    task: str,
    remaining: int,
    tool_rules: str,
) -> list[dict]:
    spec = role_spec(role)
    assert spec is not None
    prompt = WORKER_PROMPT.format(
        task=task.strip() or "(the supervisor did not add a task note)",
        role=spec.name,
        role_prompt=spec.prompt,
        allowed=", ".join(spec.actions),
        tool_rules=tool_rules.strip(),
    )
    prompt += state.prompt_view()
    prompt += f"\n\nYou have at most {remaining} worker turn(s) left in this delegation."
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"Complete the delegated {spec.name} task."},
    ]


async def _worker_decide_with_recovery(
    chat, state: AgentState, spec, task: str, remaining: int
) -> ToolTurn:
    """Retry a missing/fragmentary worker call within the shared chat budget."""
    last: ToolCallMissing | None = None
    for attempt in range(2):
        try:
            return await _worker_decide(chat, state, spec, task, remaining)
        except ToolCallMissing as exc:
            last = exc
            state.observations.append(f"{spec.name}/tool_call_missing: {str(exc)[:400]}")
            if attempt == 0:
                continue
    assert last is not None
    raise last


async def _worker_decide(chat, state: AgentState, spec, task: str, remaining: int) -> ToolTurn:
    """Ask a worker for one bounded turn, normalizing either tool path.

    The direct path offers only the role's production tools plus the
    ``report_done`` control tool. The legacy path keeps the forced ``decide``
    call for providers that cannot report the selected function name.
    """
    if supports_tool_selection(chat):
        try:
            call = await chat.chat_tool_call(
                _decision_messages(state, spec.name, task, remaining, WORKER_RULES_DIRECT),
                worker_tool_schemas(spec.actions),
            )
        except ToolNameUnavailable:
            pass
        except ToolArgumentsError as exc:
            return ToolTurn(
                tool=exc.tool or "decide",
                refused=True,
                error=str(exc),
            )
        else:
            name, arguments = split_tool_call(call)
            return _worker_turn(name, arguments, allowed=spec.actions)

    messages = _decision_messages(state, spec.name, task, remaining, WORKER_RULES_DECIDE)
    try:
        raw = await chat.chat_function_call(messages, [DECIDE_TOOL], DECIDE_CHOICE)
    except ToolArgumentsError as exc:
        return ToolTurn(
            tool=exc.tool or "decide",
            refused=True,
            error=str(exc),
        )
    return _worker_legacy_turn(raw)


def _worker_turn(
    name: str,
    arguments: object,
    *,
    allowed: tuple[str, ...],
) -> ToolTurn:
    if name == REPORT_DONE_TOOL_NAME:
        try:
            done = normalize_report_done(arguments)
        except ToolCallError as exc:
            return ToolTurn(
                tool=REPORT_DONE_TOOL_NAME,
                arguments=supplied_arguments(arguments),
                refused=True,
                error=exc.reason,
            )
        return ToolTurn(
            tool=REPORT_DONE_TOOL_NAME,
            arguments=supplied_arguments(arguments),
            done=True,
            summary=done.summary.strip(),
        )
    # Compatibility with a scripted provider that returns an allowed production
    # tool plus the old ``done`` flag instead of calling report_done. A
    # disallowed tool falls through to the allowlist check and is an
    # observation, not a silent completion.
    if isinstance(arguments, dict) and arguments.get("done") is True and name in allowed:
        return ToolTurn(
            tool=(name or "").strip() or "done",
            arguments={
                key: value for key, value in arguments.items() if key not in {"done", "summary"}
            },
            done=True,
            summary=str(arguments.get("summary") or "").strip(),
        )
    try:
        decision = normalize_tool_call(name, arguments)
    except ToolCallError as exc:
        return ToolTurn(
            tool=exc.tool or (name or "").strip(),
            arguments=supplied_arguments(arguments),
            refused=True,
            error=exc.reason,
        )
    return ToolTurn(
        tool=decision.action,
        arguments=supplied_arguments(arguments),
        decision=decision,
    )


def _worker_legacy_turn(raw: object) -> ToolTurn:
    try:
        decision = normalize_decision(raw)
    except ToolCallError as exc:
        return ToolTurn(
            tool=exc.tool or "decide",
            arguments=supplied_arguments(raw),
            refused=True,
            error=exc.reason,
        )
    if decision.done:
        return ToolTurn(
            tool="done",
            arguments=supplied_arguments(raw),
            done=True,
            summary=decision.summary.strip(),
        )
    return ToolTurn(
        tool=decision.action,
        arguments=supplied_arguments(raw),
        decision=decision,
    )


def _new_handoff(state: AgentState, role: str, task: str) -> Handoff:
    return Handoff(
        handoff_id=f"hf-{state.delegations:03d}-{role}",
        role=role,
        task=task.strip(),
        started_at=now_iso(),
    )


async def run_worker(
    state: AgentState,
    *,
    role: str,
    task: str,
    chat,
    image,
    stop_file: Path | None = None,
    on_event=None,
) -> WorkerOutcome:
    """Run one bounded specialist delegation and record its handoff.

    A bad role is returned as an ``error`` handoff instead of raising: the
    supervisor caused it and must see a readable observation.
    """
    spec = role_spec(role)
    if spec is None:
        handoff = _new_handoff(state, (role or "unknown").strip().lower(), task)
        handoff.status = "error"
        handoff.reason = f"unknown worker role {role!r}; choose from {', '.join(ROLE_NAMES)}"
        handoff.finished_at = now_iso()
        state.handoffs.append(handoff)
        append_handoff(
            state,
            handoff_id=handoff.handoff_id,
            role=handoff.role,
            task=handoff.task,
            status=handoff.status,
            reason=handoff.reason,
        )
        return WorkerOutcome(handoff=handoff, summary=f"{handoff.role} failed: {handoff.reason}")

    handoff = _new_handoff(state, spec.name, task)
    before_cas = {art.cas_key for art in state.panels if art.cas_key}
    actions: list[str] = []
    observations: list[str] = []
    stop: StopDecision | None = None
    result_summary = ""
    completed_early = False

    for worker_turn in range(1, max(1, state.max_worker_turns) + 1):
        stop = stop_before_worker_turn(state, stop_file=stop_file)
        if stop is not None:
            handoff.status = "stopped"
            handoff.reason = stop.detail
            handoff.stop_reason = stop.reason
            break
        remaining = max(1, state.max_worker_turns - worker_turn + 1)
        started = time.monotonic()
        try:
            turn = await _worker_decide_with_recovery(chat, state, spec, task, remaining)
        except ChatBudgetExceeded as exc:
            stop = StopDecision("chat_budget", str(exc))
            handoff.status = "stopped"
            handoff.reason = str(exc)
            handoff.stop_reason = "chat_budget"
            break
        except ToolCallMissing as exc:
            stop = StopDecision("tool_call_missing", str(exc))
            handoff.status = "stopped"
            handoff.reason = str(exc)
            handoff.stop_reason = "tool_call_missing"
            break
        except Exception as exc:  # noqa: BLE001 — a worker failure is an observation
            if is_rate_limit_error(exc):
                stop = rate_limit_stop()
                handoff.status = "stopped"
                handoff.reason, handoff.stop_reason = stop.detail, stop.reason
                break
            handoff.status = "error"
            handoff.reason = f"{type(exc).__name__}: {exc}"
            break

        duration_ms = int((time.monotonic() - started) * 1000)
        if turn.done:
            handoff.status = "completed"
            completed_early = True
            result_summary = turn.summary or f"{spec.name} reported done"
            handoff.turns = worker_turn - 1
            state.record_turn(
                tool=turn.tool or REPORT_DONE_TOOL_NAME,
                arguments=bounded_arguments(turn.arguments),
                observation=result_summary,
                actor=spec.name,
            )
            append_worker_turn(
                state,
                handoff_id=handoff.handoff_id,
                role=spec.name,
                worker_turn=worker_turn,
                action=turn.tool or REPORT_DONE_TOOL_NAME,
                observation=result_summary,
                arguments=bounded_arguments(turn.arguments),
                duration_ms=duration_ms,
            )
            break

        if turn.refused or turn.decision is None:
            observation = turn.error or "the worker did not select a production tool"
            tool = (turn.tool or "invalid_tool")[:120]
            handoff.turns = worker_turn
            observations.append(observation)
            state.observations.append(f"{spec.name}/{tool}: {observation}")
            state.record_turn(
                tool=tool,
                arguments=bounded_arguments(turn.arguments),
                observation=observation,
                refused=True,
                actor=spec.name,
            )
            append_worker_turn(
                state,
                handoff_id=handoff.handoff_id,
                role=spec.name,
                worker_turn=worker_turn,
                action=tool,
                observation=observation,
                arguments=bounded_arguments(turn.arguments),
                duration_ms=duration_ms,
                refused=True,
            )
            continue

        decision = turn.decision
        actions.append(decision.action)
        if decision.action not in spec.actions:
            observation = (
                f"{spec.name} cannot use {decision.action}; allowed: {', '.join(spec.actions)}"
            )
            handoff.turns = worker_turn
            observations.append(observation)
            state.observations.append(f"{spec.name}/{decision.action}: {observation}")
            state.record_turn(
                tool=decision.action,
                arguments=bounded_arguments(turn.arguments),
                observation=observation,
                refused=True,
                actor=spec.name,
            )
            append_worker_turn(
                state,
                handoff_id=handoff.handoff_id,
                role=spec.name,
                worker_turn=worker_turn,
                action=decision.action,
                observation=observation,
                arguments=bounded_arguments(turn.arguments),
                duration_ms=duration_ms,
                refused=True,
            )
            continue

        try:
            observation = await execute(state, decision, chat, image)
        except ChatBudgetExceeded as exc:
            stop = StopDecision("chat_budget", str(exc))
            handoff.status = "stopped"
            handoff.reason = str(exc)
            handoff.stop_reason = "chat_budget"
            break
        except Exception as exc:  # noqa: BLE001 — a tool bug is a worker observation
            if is_rate_limit_error(exc):
                stop = rate_limit_stop()
                handoff.status = "stopped"
                handoff.reason, handoff.stop_reason = stop.detail, stop.reason
                break
            observation = f"worker tool failed: {type(exc).__name__}: {exc}"
            handoff.status = "error"
            handoff.reason = observation
        handoff.turns = worker_turn
        observations.append(observation)
        state.observations.append(f"{spec.name}/{decision.action}: {observation}")
        state.record_turn(
            tool=decision.action,
            arguments=bounded_arguments(turn.arguments),
            observation=observation,
            actor=spec.name,
        )
        append_worker_turn(
            state,
            handoff_id=handoff.handoff_id,
            role=spec.name,
            worker_turn=worker_turn,
            action=decision.action,
            observation=observation,
            arguments=bounded_arguments(turn.arguments),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        if on_event is not None:
            on_event(f"{spec.name}/{decision.action}", observation)
        if handoff.status == "error":
            break

    if handoff.status == "completed" and not completed_early:
        handoff.status = "stopped"
        handoff.reason = f"worker turn limit reached ({state.max_worker_turns})"
    if handoff.status == "completed" and handoff.turns == 0 and not result_summary:
        # A worker that calls done on its first turn did no work; keep it
        # completed but say so rather than claiming production.
        result_summary = f"{spec.name} reported done without touching an artifact"
    elif handoff.status == "completed" and not result_summary:
        result_summary = f"{spec.name} completed {handoff.turns} turn(s)"
    if handoff.status not in {"completed", "stopped", "error"}:
        handoff.status = "completed"
    if handoff.status == "stopped" and not handoff.reason:
        handoff.reason = "worker stopped before finishing"

    handoff.finished_at = now_iso()
    handoff.actions = actions
    handoff.observations = observations[-8:]
    handoff.artifacts = [
        art.cas_key for art in state.panels if art.cas_key and art.cas_key not in before_cas
    ]
    handoff.page_ids = (
        [page.page_id for page in state.pages.pages] if state.pages is not None else []
    )
    state.handoffs.append(handoff)
    append_handoff(
        state,
        handoff_id=handoff.handoff_id,
        role=handoff.role,
        task=handoff.task,
        status=handoff.status,
        reason=handoff.reason,
        turns=handoff.turns,
        actions=handoff.actions,
        artifacts=handoff.artifacts,
        page_ids=handoff.page_ids,
    )
    summary = f"{spec.name} {handoff.status}"
    if handoff.reason:
        summary += f": {handoff.reason}"
    if actions:
        summary += f" (actions: {', '.join(actions)})"
    if handoff.artifacts:
        summary += f"; artifacts: {len(handoff.artifacts)}"
    return WorkerOutcome(handoff=handoff, stop=stop, summary=summary)


__all__ = ["WorkerOutcome", "run_worker"]
