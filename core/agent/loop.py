"""Director loop. The model picks one tool per turn; the loop does not order the stages.

What the loop owns (not the model): the budget caps, the operator stop file,
the wall-clock deadline, the human gates, and the checkpoint. What the model
owns: the order of production. That split is the point of this surface — the
same checkpoint can be resumed by a human, a later run, or a different model
without losing the decisions already made.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from core.agent.artifacts import AgentArtifacts
from core.agent.budget import (
    ChatBudgetExceeded,
    CountingChat,
    StopDecision,
    provider_stop,
    record_stop,
    resolve_stop_file,
    stop_before_turn,
    touch_started,
)
from core.agent.budget import is_rate_limit_error as _is_rate_limit_error  # noqa: F401
from core.agent.gates import refresh_gates
from core.agent.roles import ROLE_NAMES, role_catalog_text, role_spec
from core.agent.state import AgentState, ChapterRef, bounded_arguments, now_iso
from core.agent.team import run_worker
from core.agent.tools import (
    DECIDE_CHOICE,
    DECIDE_TOOL,
    DIRECTOR_PROMPT,
    TOOL_CONTRACT_DECIDE,
    TOOL_CONTRACT_DIRECT,
    Decision,
    apply_user_panel_acceptance,
    execute,
)
from core.agent.toolset import (
    ToolCallError,
    ToolTurn,
    director_tool_schemas,
    normalize_decision,
    normalize_tool_call,
    split_tool_call,
    supplied_arguments,
)
from core.agent.trace import append_answer, append_stop, append_turn, summarize
from core.api.chat_provider import (
    ToolArgumentsError,
    ToolCallMissing,
    ToolNameUnavailable,
    supports_tool_selection,
)
from core.comic.runs import append_run
from core.comic.segmentation import source_units

Observer = Callable[[str, str], None]

# Two retries after an unusable reply: enough for a provider that emitted prose
# or an incomplete fragment, without hiding a model that cannot call a tool.
_TOOL_CALL_ATTEMPTS = 3


def fresh_state(
    source_text: str,
    *,
    source_path: str,
    out_dir: str,
    image_budget: int,
    max_turns: int,
    chat_budget: int = 0,
    deadline_minutes: int = 0,
    stop_file: str = "",
    knowledge_enabled: bool = True,
    require_review: bool = False,
    min_review_coverage: float = 1.0,
    max_redraws: int = 2,
    team_enabled: bool = False,
    max_delegations: int = 6,
    max_worker_turns: int = 4,
    chapter_index: int | None = None,
    chapter_heading: str = "",
    knowledge_max_rounds: int = 2,
) -> AgentState:
    """A run that has not read any chapter yet."""
    units = source_units(source_text)
    chapters = [
        ChapterRef(index=index, heading=unit.heading, chars=len(unit.text))
        for index, unit in enumerate(units)
    ]
    if not chapters and source_text.strip():
        chapters = [ChapterRef(index=0, heading="", chars=len(source_text))]
    state = AgentState(
        require_grounding=True,
        source_path=source_path,
        source_text=source_text,
        out_dir=out_dir,
        image_budget=image_budget,
        max_turns=max_turns,
        chat_budget=chat_budget,
        deadline_minutes=deadline_minutes,
        stop_file=stop_file,
        knowledge_enabled=knowledge_enabled,
        max_redraws=max_redraws,
        team_enabled=team_enabled,
        max_delegations=max_delegations,
        max_worker_turns=max_worker_turns,
        chapter_index=chapter_index,
        chapter_heading=chapter_heading,
        knowledge_max_rounds=knowledge_max_rounds,
        chapters=chapters,
        started_at=now_iso(),
    )
    state.gates.require_review = require_review
    state.gates.min_review_coverage = min(1.0, max(0.0, min_review_coverage))
    return state


async def run_comic_agent(
    state: AgentState,
    chat,
    image,
    *,
    state_path: Path | None = None,
    answer: str | None = None,
    on_event: Observer | None = None,
    stop_file: str | None = None,
) -> AgentState:
    """Continue ``state`` until the director finishes or a stop rule fires.

    ``answer`` is the user's reply to a previous ``ask_user``. It is recorded
    and the loop continues. The director sees that reply in the next state view.
    """
    state.require_grounding = True
    touch_started(state)
    stop_path = resolve_stop_file(state, stop_file)
    artifacts = AgentArtifacts(state)
    artifacts.start()
    state._chat_passes.clear()
    counted = CountingChat(chat, state)

    if answer is not None:
        if state.status != "awaiting_user":
            state.error = "an answer only resumes a run that is waiting for the user"
            state.status = "error"
            state.stop_reason = "error"
            _persist(state, state_path)
            artifacts.finish()
            return state
        state.observations.append(f"user: {answer.strip()}")
        append_answer(state, answer)
        apply_user_panel_acceptance(state)
        state.pending_question = ""
        state.status = "running"
        state.stop_reason = ""
        _persist(state, state_path)

    while state.status == "running":
        stop = stop_before_turn(state, stop_file=stop_path)
        if stop is not None:
            _finish_stop(state, stop, state_path)
            break
        started = time.monotonic()
        try:
            turn = await _decide_with_recovery(counted, state)
        except ChatBudgetExceeded as exc:
            _finish_stop(state, StopDecision("chat_budget", str(exc)), state_path)
            break
        except ToolCallMissing as exc:
            # Not a successful finish and not a poisoned checkpoint: pause so
            # a plain rerun (without --fresh) can ask the director again.
            _finish_stop(
                state,
                StopDecision(
                    "tool_call_missing",
                    f"director reply had no usable tool call: {exc}",
                ),
                state_path,
            )
            break
        except Exception as exc:  # noqa: BLE001 — surface provider failures on the state
            if stop := provider_stop(exc):
                _finish_stop(state, stop, state_path)
            else:
                _finish_error(state, exc, state_path)
            break
        worker_stop: StopDecision | None = None
        if turn.refused or turn.decision is None:
            action = (turn.tool or "invalid_tool")[:120]
            observation = turn.error or "the model did not select a production tool"
            if not turn.refused:
                # Defensive: keep a decoded turn without a decision auditable.
                turn = ToolTurn(
                    tool=action,
                    arguments=turn.arguments,
                    refused=True,
                    error=observation,
                )
        else:
            decision = turn.decision
            action = decision.action
            if action == "delegate":
                observation, worker_stop = await _delegate(
                    state, decision, counted, image, stop_path
                )
            else:
                try:
                    observation = await execute(state, decision, counted, image)
                except ChatBudgetExceeded as exc:
                    _finish_stop(state, StopDecision("chat_budget", str(exc)), state_path)
                    break
                except Exception as exc:  # noqa: BLE001 — a tool bug must not drop the checkpoint
                    if stop := provider_stop(exc):
                        if stop.reason == "rate_limit":
                            _finish_stop(state, stop, state_path)
                            break
                        observation = f"{action} failed: {stop.detail}"
                        worker_stop = stop
                    else:
                        observation = f"error: {type(exc).__name__}: {exc}"
        state.observations.append(f"{action}: {observation}")
        state.turns += 1
        refresh_gates(state)
        state.record_turn(
            tool=action,
            arguments=turn.arguments,
            observation=observation,
            refused=turn.refused,
        )
        append_turn(
            state,
            action=action,
            observation=observation,
            duration_ms=int((time.monotonic() - started) * 1000),
            arguments=_trace_arguments(turn),
            refused=turn.refused,
        )
        state._chat_passes.clear()
        if on_event is not None:
            on_event(action, observation)
        _persist(state, state_path)
        if worker_stop is not None:
            _finish_stop(state, worker_stop, state_path)
            break
        if state.status != "running":
            if state.status in {"awaiting_user", "paused"}:
                state.summary = summarize(state)
            break

    if state.status == "running":
        # Only reachable when the loop body never ran: keep the old contract.
        stop = stop_before_turn(state, stop_file=stop_path)
        _finish_stop(
            state,
            stop or StopDecision("turn_limit", f"turn limit reached ({state.max_turns})"),
            state_path,
        )
    artifacts.finish()
    return state


async def _delegate(
    state: AgentState,
    decision: Decision,
    chat,
    image,
    stop_file: Path | None,
) -> tuple[str, StopDecision | None]:
    """Validate and run one specialist delegation; return (observation, stop).

    The supervisor owns the delegation cap. A worker's own turn limit is not a
    run-level stop; a worker that hits the operator stop file, deadline or chat
    budget returns the stop so the supervisor writes the single stop record.
    """
    if not state.team_enabled:
        return "multi-agent mode is off; restart with --team to delegate", None
    if state.delegations >= state.max_delegations:
        return (
            f"delegation limit reached ({state.delegations}/{state.max_delegations}); "
            "continue with your own tools",
            None,
        )
    role = decision.worker_role.strip().lower()
    spec = role_spec(role)
    if spec is None:
        return (
            f"unknown worker role {decision.worker_role!r}; choose from {', '.join(ROLE_NAMES)}",
            None,
        )
    if decision.done:
        return "the supervisor cannot set done=true; delegate a bounded task instead", None
    state.delegations += 1
    outcome = await run_worker(
        state,
        role=spec.name,
        task=decision.task or decision.note,
        chat=chat,
        image=image,
        stop_file=stop_file,
    )
    return outcome.summary, outcome.stop


def _director_messages(
    state: AgentState, tool_contract: str, retry_instruction: str = ""
) -> list[dict]:
    messages = [
        {
            "role": "system",
            "content": DIRECTOR_PROMPT.format(
                max_redraws=state.max_redraws,
                worker_roles=role_catalog_text(),
                tool_contract=tool_contract,
            ),
        },
        {"role": "user", "content": state.prompt_view()},
    ]
    if retry_instruction:
        messages.append({"role": "user", "content": retry_instruction})
    return messages


def _tool_retry_instruction(state: AgentState) -> str:
    """Tell the director the last reply was prose and a tool call is required."""
    from core.agent.tools import production_next_step

    hint = production_next_step(state)
    text = (
        "Your previous reply contained prose with no tool call. "
        "You MUST respond ONLY with a single valid tool call. "
        "Do not include prose or markdown analysis."
    )
    if hint:
        text += f" Legal next action: {hint}."
    return text


def _accepts_tool_choice(chat) -> bool:
    method = getattr(chat, "chat_tool_call", None)
    if method is None:
        return False
    try:
        import inspect

        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False
    return "tool_choice" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )


async def _decide_with_recovery(chat, state: AgentState) -> ToolTurn:
    """Retry a missing/fragmentary tool call within the existing chat budget."""
    last: ToolCallMissing | None = None
    for attempt in range(_TOOL_CALL_ATTEMPTS):
        try:
            return await _decide(
                chat,
                state,
                retry_instruction=_tool_retry_instruction(state) if attempt else "",
                force_tool_call=attempt > 0,
            )
        except ToolCallMissing as exc:
            last = exc
            state.observations.append(f"tool_call_missing: {str(exc)[:400]}")
            if attempt + 1 < _TOOL_CALL_ATTEMPTS:
                continue
    assert last is not None
    raise last


async def _decide(
    chat,
    state: AgentState,
    *,
    retry_instruction: str = "",
    force_tool_call: bool = False,
) -> ToolTurn:
    """Ask the model one turn, normalizing either tool-selection path.

    A provider that reports the selected function name chooses from the closed
    production tool schemas. A provider that cannot gets the legacy single
    ``decide`` call. Unknown tools and invalid arguments come back as a refused
    ``ToolTurn``; provider and budget failures still raise.
    """
    if supports_tool_selection(chat):
        try:
            call_kwargs = {}
            if force_tool_call and _accepts_tool_choice(chat):
                call_kwargs["tool_choice"] = "required"
            call = await chat.chat_tool_call(
                _director_messages(state, TOOL_CONTRACT_DIRECT, retry_instruction),
                director_tool_schemas(),
                **call_kwargs,
            )
        except ToolNameUnavailable:
            # The backend said it cannot report a name after all; use the legacy
            # forced call rather than pretending the choice was observed.
            pass
        except ToolArgumentsError as exc:
            return ToolTurn(
                tool=exc.tool or "decide",
                refused=True,
                error=str(exc),
            )
        else:
            name, arguments = split_tool_call(call)
            return _normalized_turn(name, arguments)

    messages = _director_messages(state, TOOL_CONTRACT_DECIDE, retry_instruction)
    try:
        raw = await chat.chat_function_call(messages, [DECIDE_TOOL], DECIDE_CHOICE)
    except ToolArgumentsError as exc:
        return ToolTurn(
            tool=exc.tool or "decide",
            refused=True,
            error=str(exc),
        )
    return _legacy_turn(raw)


def _normalized_turn(name: str, arguments: object) -> ToolTurn:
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


def _legacy_turn(raw: object) -> ToolTurn:
    try:
        decision = normalize_decision(raw)
    except ToolCallError as exc:
        return ToolTurn(
            tool=exc.tool or "decide",
            arguments=supplied_arguments(raw),
            refused=True,
            error=exc.reason,
        )
    return ToolTurn(
        tool=decision.action,
        arguments=supplied_arguments(raw),
        decision=decision,
    )


def _trace_arguments(turn: ToolTurn) -> dict:
    if turn.decision is not None:
        return turn.decision.model_dump(exclude_defaults=True)
    if turn.arguments:
        prefix = {"action": turn.tool} if turn.tool else {}
        return {**prefix, **bounded_arguments(turn.arguments)}
    return {}


def _finish_stop(state: AgentState, stop: StopDecision, state_path: Path | None) -> None:
    record_stop(state, stop)
    state.summary = summarize(state)
    append_stop(state, reason=stop.reason, detail=stop.detail)
    _audit_stop(state, reason=stop.reason, detail=stop.detail)
    _persist(state, state_path)


def _finish_error(state: AgentState, exc: Exception, state_path: Path | None) -> None:
    state.status = "error"
    state.stop_reason = "error"
    state.error = f"{type(exc).__name__}: {exc}"
    state.observations.append(f"error: {state.error}")
    state.summary = summarize(state)
    append_stop(state, reason="error", detail=state.error)
    _audit_stop(state, reason="error", detail=state.error)
    _persist(state, state_path)


def _audit_stop(state: AgentState, *, reason: str, detail: str) -> None:
    """Record the stop in ``runs.jsonl`` too, so the project audit sees it."""
    try:
        append_run(
            Path(state.out_dir),
            {
                "kind": "stop",
                "source": "agent",
                "reason": reason,
                "detail": detail[:400],
                "turn": state.turns,
                "image_calls": state.image_calls,
                "chat_calls": state.chat_calls,
                "ts": now_iso(),
            },
        )
    except OSError:
        # The checkpoint already carries the stop; an audit-write failure must
        # not turn a clean stop into an error.
        pass


def _persist(state: AgentState, path: Path | None) -> None:
    if path is not None:
        state.save(path)


def status_text(state: AgentState) -> str:
    """One-screen status for ``inkstone agent --status`` (no model call)."""
    planned, rendered = len(state.planned_panel_ids()), len(state.rendered_panel_ids())
    lines = [f"status: {state.status}"]
    if state.chapter_index is not None:
        heading = f" {state.chapter_heading}" if state.chapter_heading else ""
        lines.append(f"chapter: {state.chapter_index}{heading}")
    lines += [
        f"spent: {state.spent_summary()}",
        f"chapters: {sum(1 for chapter in state.chapters if chapter.read)}/{len(state.chapters)}",
        f"cast: {len(state.characters)}  bible: {len(state.bible)}",
        f"panels: {rendered}/{planned} drawn, {len(state.reviewed_panel_ids())} reviewed",
        f"lettered pages: {len(state.lettering)}",
        f"gates: export_blocked={state.gates.export_blocked}"
        + (f" ({state.gates.blocked_reason})" if state.gates.blocked_reason else ""),
        f"pending question: {state.pending_question or '-'}",
        f"stop reason: {state.stop_reason or '-'}",
        f"export: {state.export_path or '-'}",
        f"review: {state.review_path or '-'}",
        f"team: {'on' if state.team_enabled else 'off'}"
        f" ({state.delegations}/{state.max_delegations} delegation(s), "
        f"{len(state.handoffs)} handoff(s))",
    ]
    if state.summary:
        lines.append(f"summary: {state.summary}")
    return "\n".join(lines)
