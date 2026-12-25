"""Budget and stop control for one agent-directed comic run.

The director chooses a step; this module decides whether the run may afford it.
Four independent caps exist because they fail differently:

- ``image_budget`` — the expensive one. A spent image budget is a hard stop:
  the director may still letter, check, and export what exists.
- ``chat_budget`` — counts every forced call (decide, extract, plan, bible,
  review), so a runaway reasoning loop cannot bill indefinitely.
- ``max_turns`` — the original turn cap, kept for resume compatibility.
- ``deadline_minutes`` — wall clock from ``started_at``; a long image queue
  must not run past an operator deadline.

An operator can also stop a running loop by creating the stop file. The stop
file is checked before every turn, never mid-call, so a stop lands on a
checkpoint boundary.

Every stop carries a ``reason`` that is written to the checkpoint and the
trace; a paused run resumes with ``--answer``/plain rerun, and the reason tells
the operator why it paused. No stop silently discards work.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.agent.state import AgentState, now_iso
from core.api import ChatProvider, supports_tool_selection
from core.api.provider_error import ProviderHTTPError

IMAGE_ACTIONS = frozenset({"render_panel", "redraw_panel"})
CHAT_ACTIONS = frozenset({"extract_cast", "build_bible", "plan_pages", "review_panel"})


class ChatBudgetExceeded(RuntimeError):
    """The next forced chat call would exceed this run's chat budget."""


class ImageBudgetExceeded(RuntimeError):
    """The next image call would exceed this run's image budget."""


@dataclass(frozen=True)
class StopDecision:
    """Why the loop must not start another turn, and how it should stop."""

    reason: str
    detail: str
    status: str = "paused"


def is_rate_limit_error(exc: Exception) -> bool:
    """Only match exhausted transport retries, not a bare status or a tool refusal."""
    text = str(exc).lower()
    return "last status 429" in text or ("max retries" in text and "http 429" in text)


def rate_limit_stop() -> StopDecision:
    return StopDecision("rate_limit", "provider rate limit exhausted retries (HTTP 429)")


def provider_stop(exc: Exception) -> StopDecision | None:
    if isinstance(exc, ProviderHTTPError):
        if exc.terminal:
            return StopDecision(
                "provider_error",
                f"{exc}; correct provider access or model settings before resuming",
            )
        return None
    return rate_limit_stop() if is_rate_limit_error(exc) else None


def _stop(reason: str, detail: str, status: str = "paused") -> StopDecision:
    return StopDecision(reason=reason, detail=detail, status=status)


def resolve_stop_file(state: AgentState, cli_path: str | None) -> Path | None:
    """The stop file this run watches: CLI wins, then the resumed run's own."""
    raw = (cli_path or state.stop_file or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    state.stop_file = str(path)
    return path


def operator_stop_requested(stop_file: Path | None) -> bool:
    return stop_file is not None and stop_file.is_file()


def stop_before_turn(
    state: AgentState,
    *,
    stop_file: Path | None = None,
    now: datetime | None = None,
) -> StopDecision | None:
    """Checks that do not need to know which tool the director will pick."""
    if operator_stop_requested(stop_file):
        return _stop("operator_stop", f"stop file present: {stop_file}")
    if state.deadline_reached(now):
        return _stop("deadline", f"deadline reached at {state.deadline_at()}")
    if state.turns >= state.max_turns:
        return _stop("turn_limit", f"turn limit reached ({state.max_turns})")
    remaining = state.remaining_chats()
    if remaining == 0:
        return _stop("chat_budget", f"chat budget spent ({state.chat_budget} calls)")
    return None


def stop_before_worker_turn(
    state: AgentState,
    *,
    stop_file: Path | None = None,
    now: datetime | None = None,
) -> StopDecision | None:
    """Worker turns do not consume the director's turn cap, but share every cap.

    The operator stop file, deadline, chat budget and image budget are still
    authoritative while a specialist works. A worker stop is returned to the
    supervisor, which writes the single stop record.
    """
    if operator_stop_requested(stop_file):
        return _stop("operator_stop", f"stop file present: {stop_file}")
    if state.deadline_reached(now):
        return _stop("deadline", f"deadline reached at {state.deadline_at()}")
    remaining = state.remaining_chats()
    if remaining == 0:
        return _stop("chat_budget", f"chat budget spent ({state.chat_budget} calls)")
    return None


def stop_before_action(
    state: AgentState,
    action: str,
    *,
    stop_file: Path | None = None,
) -> StopDecision | None:
    """A last look before a tool that costs money. The tool also refuses."""
    if action in IMAGE_ACTIONS and state.remaining_images() <= 0:
        return _stop(
            "image_budget",
            f"image budget spent ({state.image_calls}/{state.image_budget})",
        )
    if action in CHAT_ACTIONS and state.remaining_chats() == 0:
        return _stop("chat_budget", f"chat budget spent ({state.chat_budget} calls)")
    if operator_stop_requested(stop_file):
        return _stop("operator_stop", f"stop file present: {stop_file}")
    return None


def charge_image(state: AgentState) -> None:
    """Count one attempted image call, refusing when the cap is already spent."""
    if state.remaining_images() <= 0:
        raise ImageBudgetExceeded(f"image budget spent ({state.image_calls}/{state.image_budget})")
    state.image_calls += 1


class CountingChat(ChatProvider):
    """Forward to the run's provider and count (and cap) every forced call.

    The count happens before the call: a call that raised may still have been
    billable, and a budget that only counts successes is not a budget.
    An exhausted HTTP 429 is not a completed chat turn, so that charge is
    refunded and does not consume ``chat_budget``.
    """

    def __init__(self, inner: ChatProvider, state: AgentState) -> None:
        self.inner = inner
        self.state = state
        self.model = getattr(inner, "model", "")
        # Resolve the capability once so a wrapper around a legacy provider
        # keeps using the single forced ``decide`` call.
        self.reports_tool_name = supports_tool_selection(inner)

    def _charge(self, name: str) -> None:
        remaining = self.state.remaining_chats()
        if remaining is not None and remaining <= 0:
            raise ChatBudgetExceeded(
                f"chat budget spent ({self.state.chat_calls}/{self.state.chat_budget})"
            )
        self.state.chat_calls += 1
        if name == "decide":
            name = "director" if self.state._worker_chat_start is None else "worker"
        self.state._chat_passes.append(name)

    def _refund_rate_limit(self) -> None:
        if self.state.chat_calls > 0:
            self.state.chat_calls -= 1
        if self.state._chat_passes:
            self.state._chat_passes.pop()

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        # Only the application-selected function name, never provider output or arguments.
        choice = tool_choice if isinstance(tool_choice, dict) else {}
        self._charge(choice.get("function", {}).get("name", "chat"))
        try:
            return await self.inner.chat_function_call(messages, tools, tool_choice, **kwargs)
        except Exception as exc:
            if is_rate_limit_error(exc):
                self._refund_rate_limit()
            raise

    async def chat_tool_call(self, messages, tools, **kwargs):
        self._charge("decide")
        try:
            return await self.inner.chat_tool_call(messages, tools, **kwargs)
        except Exception as exc:
            if is_rate_limit_error(exc):
                self._refund_rate_limit()
            raise

    def __getattr__(self, name: str):
        # Only reached for attributes this wrapper does not define. Guard the
        # instance attributes set in ``__init__`` so construction cannot recurse.
        if name in {"inner", "state"}:
            raise AttributeError(name)
        return getattr(self.inner, name)


def record_stop(state: AgentState, decision: StopDecision) -> None:
    """Apply a stop decision to the checkpoint; the caller persists it."""
    state.status = decision.status  # type: ignore[assignment]
    state.stop_reason = decision.reason
    state.observations.append(f"stopped: {decision.detail}")


def stop_reason_text(state: AgentState) -> str:
    if not state.stop_reason:
        return ""
    return f"{state.stop_reason} ({state.spent_summary()})"


def mark_export_gate(state: AgentState, blocked_reason: str) -> None:
    """Keep the human-gate state visible to the director and to ``eval``."""
    state.gates.export_blocked = bool(blocked_reason)
    state.gates.blocked_reason = blocked_reason
    state.gates.alias_pending = len(state.pending_alias_candidates())
    state.gates.review_coverage = review_coverage(state)


def review_coverage(state: AgentState) -> float:
    rendered = len(state.rendered_panel_ids())
    if rendered == 0:
        return 0.0
    return len(state.reviewed_panel_ids()) / rendered


def touch_started(state: AgentState) -> None:
    """A loaded legacy checkpoint may predate ``started_at``; stamp it once."""
    if not state.started_at:
        state.started_at = now_iso()
