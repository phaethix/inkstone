"""Fixed specialist roles for the vertical multi-agent comic mode.

These are not a general agent framework. Each role is a bounded view of the
same comic production tools, and every role operates on the supervising
director's ``AgentState``. The supervisor keeps the checkpoint, budgets, human
gates, stop rules and final export; a worker never owns those.

The catalog is intentionally small and closed. A new role is a product
decision about comic production, not a plugin.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkerRole:
    """One specialist: an allowlist of tools and the prompt that frames it."""

    name: str
    description: str
    actions: tuple[str, ...]
    prompt: str


SCREENWRITER = WorkerRole(
    name="screenwriter",
    description="Read the source, extract cast, lock the Visual Bible, plan pages.",
    actions=(
        "read_chapter",
        "extract_cast",
        "build_bible",
        "plan_pages",
        "retrieve_knowledge",
    ),
    prompt=(
        "You are the screenwriter worker on a comic production. Prepare the "
        "story for drawing: read the needed chapter(s), extract the cast, lock "
        "the Visual Bible, retrieve any needed scene knowledge, and plan pages. "
        "Do not draw, letter, review, export, finish, ask the user, resolve "
        "aliases, or delegate."
    ),
)

PAINTER = WorkerRole(
    name="painter",
    description="Draw, review and redraw planned panels on the shared page plan.",
    actions=("render_panel", "review_panel", "redraw_panel"),
    prompt=(
        "You are the panel painter worker on a comic production. Draw planned "
        "panels, review the art against the cast, and redraw only when a review "
        "or a concrete note asks for it. Do not plan pages, change the cast, "
        "letter, export, finish, ask the user, resolve aliases, or delegate."
    ),
)

LETTERER = WorkerRole(
    name="letterer",
    description="Compose planned lettering onto drawn pages and report source fidelity.",
    actions=("letter_pages",),
    prompt=(
        "You are the lettering worker on a comic production. Compose the "
        "planned captions, dialogue and SFX onto pages whose panels are all "
        "drawn, and report source-span fidelity. Do not draw, plan, review, "
        "export, finish, ask the user, resolve aliases, or delegate."
    ),
)

REVIEWER = WorkerRole(
    name="reviewer",
    description="Review panels, check structural evidence, and retrieve craft notes.",
    actions=("review_panel", "check_structure", "retrieve_knowledge"),
    prompt=(
        "You are the structure and review worker on a comic production. Look at "
        "drawn panels, record review verdicts, run the structural self-check, "
        "and retrieve craft reference when it will improve the check. Do not "
        "draw, plan, letter, export, finish, ask the user, resolve aliases, or "
        "delegate."
    ),
)


ROLE_SPECS: dict[str, WorkerRole] = {
    role.name: role for role in (SCREENWRITER, PAINTER, LETTERER, REVIEWER)
}
ROLE_NAMES: tuple[str, ...] = tuple(ROLE_SPECS)
WORKER_EXCLUDED_ACTIONS = frozenset(
    {
        "ask_user",
        "export",
        "finish",
        "resolve_alias",
        "delegate",
    }
)


def role_spec(name: str) -> WorkerRole | None:
    return ROLE_SPECS.get((name or "").strip().lower())


def role_catalog_text() -> str:
    """One prompt line per role, used by the supervisor and the operator docs."""
    return "\n".join(f"- {role.name}: {role.description}" for role in ROLE_SPECS.values())


def action_allowed(role: str, action: str) -> bool:
    spec = role_spec(role)
    return spec is not None and action in spec.actions


__all__ = [
    "PAINTER",
    "LETTERER",
    "REVIEWER",
    "ROLE_NAMES",
    "ROLE_SPECS",
    "SCREENWRITER",
    "WORKER_EXCLUDED_ACTIONS",
    "WorkerRole",
    "action_allowed",
    "role_catalog_text",
    "role_spec",
]
