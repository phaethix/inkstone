"""Bounded specialist workers over the same comic production state.

The supervisor delegates one task to one fixed-role worker. The worker sees the
same ``AgentState`` and calls the same stage tools, but its action allowlist is
closed by :mod:`core.agent.roles`. It cannot ask the user, resolve an alias,
export, finish, or delegate again; those belong to the supervisor and the human.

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

from core.agent.budget import ChatBudgetExceeded, StopDecision, stop_before_worker_turn
from core.agent.roles import ROLE_NAMES, role_spec
from core.agent.state import AgentState, Handoff, now_iso
from core.agent.tools import DECIDE_CHOICE, DECIDE_TOOL, Decision, execute
from core.agent.trace import append_handoff, append_worker_turn

WORKER_PROMPT = """\
You are a specialist worker in a comic production, working under a supervising
director. The director delegated this task:
{task}

Your role: {role}
{role_prompt}

Allowed actions for this role (nothing else):
{allowed}

Rules:
- Call decide exactly once per turn. Do not call a tool directly.
- Set done=true and put a one-line result in summary when the task is finished
  or cannot proceed. The action you send with done=true is ignored.
- Never ask the user, export, finish, resolve an alias, or delegate. The
  supervisor owns those.
- Do not invent completion. Report what you did in the observation.
- If the state lacks something you need, say so in summary with done=true.

Current state:
"""


@dataclass
class WorkerOutcome:
    """What one delegation produced, including a possible run-level stop."""

    handoff: Handoff
    stop: StopDecision | None = None
    summary: str = ""


def _decision_messages(state: AgentState, role: str, task: str, remaining: int) -> list[dict]:
    spec = role_spec(role)
    assert spec is not None
    prompt = WORKER_PROMPT.format(
        task=task.strip() or "(the supervisor did not add a task note)",
        role=spec.name,
        role_prompt=spec.prompt,
        allowed=", ".join(spec.actions),
    )
    prompt += state.prompt_view()
    prompt += f"\n\nYou have at most {remaining} worker turn(s) left in this delegation."
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"Complete the delegated {spec.name} task."},
    ]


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
            raw = await chat.chat_function_call(
                _decision_messages(state, spec.name, task, remaining),
                [DECIDE_TOOL],
                DECIDE_CHOICE,
            )
            decision = Decision.model_validate(raw)
        except ChatBudgetExceeded as exc:
            stop = StopDecision("chat_budget", str(exc))
            handoff.status = "stopped"
            handoff.reason = str(exc)
            handoff.stop_reason = "chat_budget"
            break
        except Exception as exc:  # noqa: BLE001 — a worker failure is an observation
            handoff.status = "error"
            handoff.reason = f"{type(exc).__name__}: {exc}"
            break

        if decision.done:
            handoff.status = "completed"
            completed_early = True
            result_summary = decision.summary.strip() or f"{spec.name} reported done"
            handoff.turns = worker_turn - 1
            break

        actions.append(decision.action)
        if decision.action not in spec.actions:
            observation = (
                f"{spec.name} cannot use {decision.action}; allowed: {', '.join(spec.actions)}"
            )
            handoff.turns = worker_turn
            observations.append(observation)
            state.observations.append(f"{spec.name}/{decision.action}: {observation}")
            append_worker_turn(
                state,
                handoff_id=handoff.handoff_id,
                role=spec.name,
                worker_turn=worker_turn,
                action=decision.action,
                observation=observation,
                arguments=decision.model_dump(exclude_defaults=True),
                duration_ms=int((time.monotonic() - started) * 1000),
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
            observation = f"worker tool failed: {type(exc).__name__}: {exc}"
            handoff.status = "error"
            handoff.reason = observation
        handoff.turns = worker_turn
        observations.append(observation)
        state.observations.append(f"{spec.name}/{decision.action}: {observation}")
        append_worker_turn(
            state,
            handoff_id=handoff.handoff_id,
            role=spec.name,
            worker_turn=worker_turn,
            action=decision.action,
            observation=observation,
            arguments=decision.model_dump(exclude_defaults=True),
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
