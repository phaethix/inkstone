"""The closed tool surface the director and its workers may call.

One schema per production action, each carrying only the arguments that action
uses. The action list is the same closed set the dispatcher in
:mod:`core.agent.tools` executes; this module does not add production stages,
dynamic tools, or plugins.

There are two call paths:

* a provider that reports the selected function name calls one of these tools
  directly (``ChatProvider.chat_tool_call``);
* a provider that can only force a single function keeps the legacy ``decide``
  tool, whose ``action`` field is normalized into the same ``Decision``.

Both paths end at :func:`core.agent.tools.execute`, so budgets, gates, CAS,
review, and checkpoints are unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.agent.tools import ActionName, Decision
from core.schemas import to_tool_schema


class ToolCallError(ValueError):
    """The model chose an unknown tool or arguments that do not validate.

    The loop turns this into an observation and continues; it is not a
    provider or run failure.
    """

    def __init__(self, reason: str, *, tool: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.tool = tool


@dataclass(frozen=True)
class ToolTurn:
    """One decoded model turn, before dispatch.

    ``decision`` is set only for an accepted production tool. ``refused`` marks
    a call that must not execute; ``error`` names the problem. A worker's
    ``done`` control call carries ``summary`` instead of a production decision.
    """

    tool: str = ""
    arguments: dict = field(default_factory=dict)
    decision: Decision | None = None
    refused: bool = False
    error: str = ""
    done: bool = False
    summary: str = ""


class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ReadChapterArgs(_Args):
    chapter_index: int = Field(0, description="0-based chapter index to read.")


class EmptyArgs(_Args):
    """A production action that takes no arguments."""


class PlanPagesArgs(_Args):
    replan: bool = Field(
        False, description="Discard a pending draft instead of retrying grounding."
    )


class RenderPanelArgs(_Args):
    panel_id: str = Field("", description="Panel id from the current page plan.")
    note: str = Field("", description="Optional reason or drawing note.")


class ReviewPanelArgs(_Args):
    panel_id: str = Field(
        "", description="Panel id to review; defaults to the next unreviewed panel."
    )


class RedrawPanelArgs(_Args):
    panel_id: str = Field("", description="Panel id to draw again.")
    note: str = Field("", description="Why this panel is redrawn.")


class ResolveAliasArgs(_Args):
    alias: str = Field("", description="The ambiguous cast name.")
    canonical: str = Field("", description="The name to merge onto, or keep separate from.")
    alias_decision: Literal["", "merge", "keep"] = Field(
        "", description="merge collapses the pair; keep records them as distinct."
    )
    note: str = Field("", description="Why this decision was made.")


class RetrieveKnowledgeArgs(_Args):
    knowledge_query: str = Field("", description="What scene or craft reference is needed.")
    knowledge_kind: str = Field("", description="Optional document kind filter.")
    knowledge_max_rounds: int = Field(0, description="Optional round cap; 0 uses the run default.")


class AskUserArgs(_Args):
    question: str = Field("", description="One question for the human operator.")


class ExportArgs(_Args):
    export_format: str = Field("", description="pdf, cbz, or png; defaults to the run format.")


class FinishArgs(_Args):
    summary: str = Field("", description="One-line result of the run.")


class DelegateArgs(_Args):
    worker_role: str = Field("", description="One fixed specialist role.")
    task: str = Field("", description="One bounded task for that worker.")


class ReportDoneArgs(_Args):
    summary: str = Field("", description="One-line result of the delegated task.")


@dataclass(frozen=True)
class ToolSpec:
    """One closed production action and the arguments it accepts."""

    name: str
    args: type[BaseModel]
    description: str

    def schema(self) -> dict:
        return to_tool_schema(self.args, self.name, self.description)


PRODUCTION_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "read_chapter",
        ReadChapterArgs,
        "Read one unread chapter from the source. chapter_index is 0-based; "
        "returns a bounded excerpt.",
    ),
    ToolSpec(
        "extract_cast",
        EmptyArgs,
        "Extract characters and settings from the chapters read so far.",
    ),
    ToolSpec(
        "build_bible",
        EmptyArgs,
        "Lock each character's face, hair and outfit into the Visual Bible from "
        "the read text. Costs one chat call.",
    ),
    ToolSpec(
        "plan_pages",
        PlanPagesArgs,
        "Plan readable pages (panels and lettering) from the cast and read text. "
        "For mixed plans, render ready panels first; repair only gaps. Retry once if "
        "malformed output prevented repair. Allow four chat calls, plus one each for "
        "proposed looks, disputed staging and a visibility recheck.",
    ),
    ToolSpec(
        "render_panel",
        RenderPanelArgs,
        "Draw one panel. Auto-review when affordable: two checks, one malformed retry each.",
    ),
    ToolSpec(
        "review_panel",
        ReviewPanelArgs,
        "Inspect an unreviewed panel. Two calls plus at most one malformed retry per check. "
        "Unchanged reviews are reused.",
    ),
    ToolSpec(
        "redraw_panel",
        RedrawPanelArgs,
        "After all ready panels are drawn, redraw a flagged panel or supply a reason. "
        "Auto-review when affordable: two checks, one malformed retry each.",
    ),
    ToolSpec(
        "resolve_alias",
        ResolveAliasArgs,
        "Settle one cast-name pair as merge or keep. Export is refused while a pair is undecided.",
    ),
    ToolSpec(
        "letter_pages",
        EmptyArgs,
        "Compose the planned lettering onto drawn pages and report source fidelity.",
    ),
    ToolSpec(
        "check_structure",
        EmptyArgs,
        "Run the run's structural self-check and record the evidence.",
    ),
    ToolSpec(
        "retrieve_knowledge",
        RetrieveKnowledgeArgs,
        "Retrieve comic craft/style/cast reference documents into the run. The "
        "notes feed the next plan_pages call.",
    ),
    ToolSpec(
        "ask_user",
        AskUserArgs,
        "Pause and ask one question when a name, alias, style choice, or gate "
        "needs a human decision.",
    ),
    ToolSpec(
        "export",
        ExportArgs,
        "Compose and bind the pages as pdf, cbz, or png. A gate-blocked export "
        "is refused with the reason.",
    ),
    ToolSpec(
        "finish",
        FinishArgs,
        "Stop after a successful export. Put a one-line summary in summary.",
    ),
    ToolSpec(
        "delegate",
        DelegateArgs,
        "Opt-in team mode only: hand one bounded task to a fixed specialist role.",
    ),
)

TOOL_SPECS: dict[str, ToolSpec] = {spec.name: spec for spec in PRODUCTION_TOOL_SPECS}
PRODUCTION_ACTIONS: tuple[str, ...] = tuple(TOOL_SPECS)

# The registry must stay exactly the dispatcher's closed action list. A new
# production action is a product decision, not something either list adds alone.
if set(TOOL_SPECS) != set(get_args(ActionName)):
    missing = sorted(set(get_args(ActionName)) - set(TOOL_SPECS))
    extra = sorted(set(TOOL_SPECS) - set(get_args(ActionName)))
    raise RuntimeError(f"agent tool registry drift: missing={missing} extra={extra}")

# A worker's only control tool. It ends the bounded delegation; it is not a
# production action and has no side effect on the comic.
REPORT_DONE_TOOL_NAME = "report_done"
REPORT_DONE_TOOL = to_tool_schema(
    ReportDoneArgs,
    REPORT_DONE_TOOL_NAME,
    "Finish this delegated worker task and return a one-line summary.",
)


def director_tool_schemas() -> list[dict]:
    """Every production tool, in the fixed registry order."""
    return [spec.schema() for spec in PRODUCTION_TOOL_SPECS]


def tool_schemas_for(actions: tuple[str, ...] | list[str]) -> list[dict]:
    """Only the named production tools, in the caller's role order."""
    return [TOOL_SPECS[name].schema() for name in actions]


def worker_tool_schemas(actions: tuple[str, ...] | list[str]) -> list[dict]:
    """The role's production tools plus the ``report_done`` control tool."""
    return [*tool_schemas_for(actions), REPORT_DONE_TOOL]


def _validation_message(tool: str, exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return f"invalid arguments for {tool}"
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ())) or "value"
    message = first.get("msg", "did not validate")
    value = first.get("input")
    if value is not None and not isinstance(value, (dict, list)):
        shown = repr(value)
        if len(shown) > 80:
            shown = shown[:80] + "…"
        message = f"{message} (got {shown})"
    return f"invalid arguments for {tool}: {location}: {message}"


def _arguments_error(tool: str, exc: ValidationError) -> ToolCallError:
    return ToolCallError(_validation_message(tool, exc), tool=tool)


def normalize_decision(raw: object) -> Decision:
    """Validate the legacy forced ``decide`` payload."""
    try:
        return Decision.model_validate(raw)
    except ValidationError as exc:
        nested = ""
        if isinstance(raw, dict) and isinstance(raw.get("action"), str):
            nested = raw["action"]
        raise ToolCallError(_validation_message("decide", exc), tool=nested) from exc


def normalize_tool_call(name: str, arguments: object) -> Decision:
    """Turn a selected function name plus arguments into a ``Decision``."""
    tool = (name or "").strip()
    if tool == "function_name" and isinstance(arguments, dict):
        selectors = {"action", "parameter_name", "function_name", "tool", "name"}
        choices = [value for key, value in arguments.items() if key in selectors]
        if all(isinstance(value, str) for value in choices):
            choices = set(choices) - {"function_name", "parameter_name"}
            if len(choices) == 1 and choices <= TOOL_SPECS.keys():
                tool = choices.pop()
                arguments = {key: value for key, value in arguments.items() if key not in selectors}
    if tool.startswith("function="):
        # Some OpenAI-compatible providers echo the schema prefix in the name.
        candidate = tool.split("=", 1)[1].strip()
        if candidate == "decide" or candidate in TOOL_SPECS:
            tool = candidate
    if tool == "decide":
        # A provider may still force the legacy decide function even though it
        # reports the name; normalize its nested action with the same rules.
        return normalize_decision(arguments)
    spec = TOOL_SPECS.get(tool)
    if spec is None:
        raise ToolCallError(
            f"unknown tool {tool!r}; available: {', '.join(PRODUCTION_ACTIONS)}",
            tool=tool,
        )
    if not isinstance(arguments, dict):
        raise ToolCallError(
            f"invalid arguments for {tool}: expected a JSON object, got {type(arguments).__name__}",
            tool=tool,
        )
    try:
        parsed = spec.args.model_validate(arguments)
    except ValidationError as exc:
        raise _arguments_error(tool, exc) from exc
    return Decision(action=tool, **parsed.model_dump())


def normalize_report_done(arguments: object) -> ReportDoneArgs:
    """Validate a worker's ``report_done`` call."""
    if not isinstance(arguments, dict):
        raise ToolCallError(
            f"invalid arguments for {REPORT_DONE_TOOL_NAME}: expected a JSON object, "
            f"got {type(arguments).__name__}",
            tool=REPORT_DONE_TOOL_NAME,
        )
    try:
        return ReportDoneArgs.model_validate(arguments)
    except ValidationError as exc:
        raise _arguments_error(REPORT_DONE_TOOL_NAME, exc) from exc


def supplied_arguments(raw: object) -> dict:
    """The arguments the model actually supplied, without a legacy ``action``."""
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items() if key != "action"}


def split_tool_call(call: object) -> tuple[str, object]:
    """Read ``(name, arguments)`` from a ToolCall, a plain tuple, or a mapping."""
    if isinstance(call, tuple) and len(call) == 2:
        name, arguments = call
        return str(name or ""), arguments
    if isinstance(call, dict):
        return str(call.get("name") or ""), call.get("arguments", {})
    return str(getattr(call, "name", "") or ""), getattr(call, "arguments", {})


__all__ = [
    "PRODUCTION_ACTIONS",
    "PRODUCTION_TOOL_SPECS",
    "REPORT_DONE_TOOL",
    "REPORT_DONE_TOOL_NAME",
    "TOOL_SPECS",
    "ToolCallError",
    "ToolSpec",
    "ToolTurn",
    "director_tool_schemas",
    "normalize_decision",
    "normalize_report_done",
    "normalize_tool_call",
    "split_tool_call",
    "supplied_arguments",
    "tool_schemas_for",
    "worker_tool_schemas",
]
