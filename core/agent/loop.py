"""Director loop. The model picks one tool per turn; the loop does not order the stages."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from core.agent.state import AgentState, ChapterRef
from core.agent.tools import DECIDE_CHOICE, DECIDE_TOOL, DIRECTOR_PROMPT, Decision, execute
from core.comic.segmentation import source_units

Observer = Callable[[str, str], None]


def fresh_state(
    source_text: str,
    *,
    source_path: str,
    out_dir: str,
    image_budget: int,
    max_turns: int,
) -> AgentState:
    """A run that has not read any chapter yet."""
    units = source_units(source_text)
    chapters = [
        ChapterRef(index=index, heading=unit.heading, chars=len(unit.text))
        for index, unit in enumerate(units)
    ]
    if not chapters and source_text.strip():
        chapters = [ChapterRef(index=0, heading="", chars=len(source_text))]
    return AgentState(
        source_path=source_path,
        source_text=source_text,
        out_dir=out_dir,
        image_budget=image_budget,
        max_turns=max_turns,
        chapters=chapters,
    )


async def run_comic_agent(
    state: AgentState,
    chat,
    image,
    *,
    state_path: Path | None = None,
    answer: str | None = None,
    on_event: Observer | None = None,
) -> AgentState:
    """Continue ``state`` until the director finishes, asks the user, or hits the turn limit.

    ``answer`` is the user's reply to a previous ``ask_user``. It is recorded
    and the loop continues. The director sees that reply in the next state view.
    """
    if answer is not None:
        if state.status != "awaiting_user":
            state.error = "an answer only resumes a run that is waiting for the user"
            state.status = "error"
            _persist(state, state_path)
            return state
        state.observations.append(f"user: {answer.strip()}")
        state.pending_question = ""
        state.status = "running"

    while state.status == "running" and state.turns < state.max_turns:
        try:
            decision = await _decide(chat, state)
        except Exception as exc:  # noqa: BLE001 — surface provider failures on the state
            state.status = "error"
            state.error = f"{type(exc).__name__}: {exc}"
            state.observations.append(f"error: {state.error}")
            break
        try:
            observation = await execute(state, decision, chat, image)
        except Exception as exc:  # noqa: BLE001 — a tool bug should not drop the checkpoint
            observation = f"error: {type(exc).__name__}: {exc}"
        line = f"{decision.action}: {observation}"
        state.observations.append(line)
        state.turns += 1
        if on_event is not None:
            on_event(decision.action, observation)
        _persist(state, state_path)
        if state.status != "running":
            break

    if state.status == "running" and state.turns >= state.max_turns:
        state.status = "paused"
        state.observations.append("paused: turn limit reached")
        _persist(state, state_path)
    return state


async def _decide(chat, state: AgentState) -> Decision:
    messages = [
        {"role": "system", "content": DIRECTOR_PROMPT},
        {"role": "user", "content": state.prompt_view()},
    ]
    raw = await chat.chat_function_call(messages, [DECIDE_TOOL], DECIDE_CHOICE)
    try:
        return Decision.model_validate(raw)
    except ValidationError as exc:
        raise RuntimeError(f"invalid decide payload: {exc}") from exc


def _persist(state: AgentState, path: Path | None) -> None:
    if path is not None:
        state.save(path)
