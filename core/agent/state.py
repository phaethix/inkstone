"""Persisted state for one agent-directed comic run.

The director sees ``prompt_view`` only. Source text stays on the state so a
tool can read a chapter, and so a resumed run does not depend on the model
remembering it.

The file is one inspectable checkpoint (``agent_state.json``). Everything the
agent learned, spent, produced, or was refused is written here before the next
turn, so a human can read the run after it stops and a resume can continue it:

- budgets and stop reason (``image_calls`` / ``chat_calls`` / ``turns``);
- the Visual Bible rows the draw prompts use, plus alias decisions;
- the planned pages and every panel's art path, review verdict, and redraws;
- lettering results and the structural self-check evidence;
- which scene-knowledge documents were retrieved, and why;
- the human gates that blocked export.

Extra keys from a newer build are ignored on load and preserved by pydantic's
``extra="ignore"`` only for the current fields; the state is rewritten in full.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from core.comic.atomic import atomic_write_text
from core.schemas import CharacterAsset, ComicPagePlanSet, Setting

# 4 -> 6 skips 5: the knowledge-round fields and the chapter fields were prepared
# in the same unreleased working tree, so 5 was never a committed checkpoint
# schema. The number is not renumbered; older files load additively.
SCHEMA_VERSION = 6
# The model view is a prompt, so it is bounded even when a long source adds
# pages and cast faster than the budget would suggest.
MAX_PROMPT_PAGES = 30
MAX_PROMPT_BIBLE = 40
# Structured recent turns are a bounded history, not a transcript: enough for
# the director and a worker to see what was just tried, never a prompt body.
MAX_RECENT_TURNS = 8
MAX_TURN_OBSERVATION_CHARS = 600
MAX_TURN_ARGUMENT_CHARS = 300

AgentStatus = Literal["running", "awaiting_user", "completed", "paused", "error"]

STOP_REASONS = (
    "image_budget",
    "chat_budget",
    "turn_limit",
    "deadline",
    "operator_stop",
    "human_gate",
    "rate_limit",
    "provider_error",
    "error",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChapterRef(BaseModel):
    """One source chapter the director can ask to read."""

    model_config = ConfigDict(extra="ignore")

    index: int
    heading: str = ""
    chars: int = 0
    read: bool = False
    text: str = ""


class PanelArt(BaseModel):
    """One planned panel and the image the director has drawn for it."""

    model_config = ConfigDict(extra="ignore")

    panel_id: str
    page_id: str
    prompt: str = ""
    path: str = ""
    # Content-addressed key + prompt digest written by ``core.agent.artifacts``.
    # Empty on a panel drawn before this field existed, or with the packet off.
    cas_key: str = ""
    prompt_digest: str = ""
    consistent: bool | None = None
    redraw_requested: bool = False
    redraws: int = 0
    issues: list[str] = Field(default_factory=list)
    review_note: str = ""
    # The reviewer's own inventory, not just its verdict.  Keeping this beside
    # the panel makes a kept image inspectable: who was visible, at what stage,
    # and which structured checks the reviewer actually asserted.
    review_visible_people: list[dict] = Field(default_factory=list)
    review_visible_action: str = ""
    review_checks: dict[str, bool | None] = Field(default_factory=dict)
    # Digest of the inspected image and the decision it was inspected against.
    reviewed_shot: str = ""
    review_failed: bool = False
    # Set only when a recorded ask_user answer explicitly accepts this drawn
    # panel as-is. The director cannot mark this on its own.
    user_accepted: bool = False


class BibleCharacter(BaseModel):
    """One Visual Bible row. The draw prompt reads this, not a re-derivation."""

    model_config = ConfigDict(extra="ignore")

    name: str
    identity_line: str = ""
    face_lock: str = ""
    hair_lock: str = ""
    outfit_lock: str = ""
    # Per-stage locks from the reconciled bible (adult/child/teen/...); older
    # checkpoints load with an empty map and use outfit_lock/hair_lock.
    stage_outfits: dict[str, str] = Field(default_factory=dict)
    stage_hair: dict[str, str] = Field(default_factory=dict)
    # Stage-specific face details are optional and only filled when the
    # reconciled source describes that stage; the shared face_lock remains the
    # single default for a person whose stages reuse one face.
    stage_faces: dict[str, str] = Field(default_factory=dict)
    stage_evidence: dict[str, dict[str, str]] = Field(default_factory=dict)
    role: str = ""
    gender: str = "unknown"
    narrative_function: str = ""
    aliases: list[str] = Field(default_factory=list)
    source: Literal["reconcile", "derived"] = "derived"


class AliasCandidate(BaseModel):
    """A name pair a human (or the bible stage) has not settled yet."""

    model_config = ConfigDict(extra="ignore")

    alias: str
    canonical: str
    reason: str = ""
    confidence: Literal["high", "low", "human"] = "human"
    decision: Literal["", "merge", "keep"] = ""


class AliasDecision(BaseModel):
    """The recorded resolution of one alias pair. Auditable, never rewritten."""

    model_config = ConfigDict(extra="ignore")

    alias: str
    canonical: str
    decision: Literal["merge", "keep"]
    reason: str = ""
    at: str = ""


class PageLettering(BaseModel):
    """The lettered projection of one composed page and its source fidelity."""

    model_config = ConfigDict(extra="ignore")

    page_id: str
    boxes: int = 0
    valid_spans: int = 0
    invalid_spans: int = 0
    blank_path: str = ""
    lettered_path: str = ""
    issues: list[str] = Field(default_factory=list)


class KnowledgeRef(BaseModel):
    """One retrieved scene-knowledge document, kept so a human can audit it."""

    model_config = ConfigDict(extra="ignore")

    doc_id: str
    title: str
    kind: str = ""
    score: float = 0.0
    matched: list[str] = Field(default_factory=list)
    retrieval: str = "keyword"
    digest: str = ""


class StructureCheck(BaseModel):
    """One agent-side structural check. ``absent`` is not a pass."""

    model_config = ConfigDict(extra="ignore")

    name: str
    status: Literal["pass", "fail", "warn", "absent"] = "absent"
    detail: str = ""


class StructureEvidence(BaseModel):
    """The last ``check_structure`` result, stored for ``inkstone eval``."""

    model_config = ConfigDict(extra="ignore")

    ok: bool = False
    checks: list[StructureCheck] = Field(default_factory=list)
    checked_at: str = ""


class KnowledgeRound(BaseModel):
    """One retrieve call in the episode, so retrieve-again is inspectable."""

    model_config = ConfigDict(extra="ignore")

    round: int
    query: str = ""
    kind: str = ""
    retrieval: str = "keyword"
    backend: str = ""
    decision: str = ""
    reason: str = ""
    doc_ids: list[str] = Field(default_factory=list)
    digest: str = ""
    error: str = ""
    at: str = ""


class TurnRecord(BaseModel):
    """One recent turn kept for the next model view.

    This is the structured tool-call / tool-result history, not a prompt
    transcript: the tool name, the accepted or rejected arguments, the
    observation, and whether the call was refused. Observations and argument
    strings are bounded by the module constants above.
    """

    model_config = ConfigDict(extra="ignore")

    turn: int = 0
    tool: str = ""
    arguments: dict = Field(default_factory=dict)
    observation: str = ""
    refused: bool = False
    actor: str = "director"
    at: str = ""


class Handoff(BaseModel):
    """One supervisor -> specialist worker delegation, written for inspection.

    The handoff is not a message bus: it is a record of the role, the task,
    the worker's bounded turns, and the artifacts it touched. The supervisor
    still owns the checkpoint, budgets, gates and final export.
    """

    model_config = ConfigDict(extra="ignore")

    handoff_id: str
    role: str
    task: str = ""
    status: Literal["completed", "stopped", "error"] = "completed"
    reason: str = ""
    started_at: str = ""
    finished_at: str = ""
    turns: int = 0
    actions: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    page_ids: list[str] = Field(default_factory=list)
    stop_reason: str = ""


class GateState(BaseModel):
    """Human-gate status. Gates block the product action, not the model's turn."""

    model_config = ConfigDict(extra="ignore")

    require_review: bool = False
    min_review_coverage: float = 1.0
    review_coverage: float = 0.0
    export_blocked: bool = False
    alias_pending: int = 0
    blocked_reason: str = ""


def _bounded_value(value, depth: int = 0):
    """Shrink a history argument value without keeping prompt or source bodies."""
    if isinstance(value, str):
        if len(value) <= MAX_TURN_ARGUMENT_CHARS:
            return value
        return value[:MAX_TURN_ARGUMENT_CHARS] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 3:
        return "…"
    if isinstance(value, dict):
        return {str(key): _bounded_value(item, depth + 1) for key, item in list(value.items())[:12]}
    if isinstance(value, (list, tuple)):
        return [_bounded_value(item, depth + 1) for item in list(value)[:8]]
    return str(value)[:MAX_TURN_ARGUMENT_CHARS]


def bounded_arguments(arguments: dict | None) -> dict:
    """The arguments as stored in ``recent_turns`` (bounded string values)."""
    bounded = _bounded_value(arguments or {})
    return bounded if isinstance(bounded, dict) else {}


class PendingPlan(BaseModel):
    """A paid planner response awaiting grounding. Never a renderable page set."""

    inputs: str
    pages: ComicPagePlanSet


class AgentState(BaseModel):
    """Everything a resumed director needs, apart from the providers."""

    model_config = ConfigDict(extra="ignore")

    schema_version: int = SCHEMA_VERSION
    # In-memory standalone previews have no provider. Never use that preview
    # resolver for a director run or to reconstruct an old checkpoint.
    require_grounding: bool = Field(default=False, exclude=True)
    source_path: str = ""
    source_text: str = ""
    # Multi-chapter scaffolding: the original chapter index and heading for a
    # chapter-scoped checkpoint; None for the single-director root run.
    chapter_index: int | None = None
    chapter_heading: str = ""
    out_dir: str
    # Budget and stop control. ``chat_budget=0`` means unlimited chat calls;
    # the image budget is always a hard cap because images cost the most.
    image_budget: int = 4
    image_calls: int = 0
    chat_budget: int = 0
    chat_calls: int = 0
    # Transient audit data for the current director turn, including any delegation.
    _chat_passes: list[str] = PrivateAttr(default_factory=list)
    _worker_chat_start: int | None = PrivateAttr(default=None)
    max_turns: int = 16
    turns: int = 0
    max_redraws: int = 2
    # Output scale. Defaults keep the historical 4-panel / 2000-char smoke run.
    # ``excerpt_chars=0`` means read the whole chapter.
    target_pages: int = 0
    panel_budget: int = 4
    excerpt_chars: int = 2000
    full_chapter: bool = False
    deadline_minutes: int = 0
    started_at: str = Field(default_factory=now_iso)
    stop_file: str = ""
    stop_reason: str = ""
    status: AgentStatus = "running"
    pending_question: str = ""
    # Production state.
    style_guide: str = ""
    era: str = ""
    # Wardrobe the reconciled bible forbids for this book's era. Empty means
    # the source/bible did not state a list; never substitute a fixed one.
    era_forbidden_wardrobe: list[str] = Field(default_factory=list)
    chapters: list[ChapterRef] = Field(default_factory=list)
    characters: list[CharacterAsset] = Field(default_factory=list)
    settings: list[Setting] = Field(default_factory=list)
    bible: dict[str, BibleCharacter] = Field(default_factory=dict)
    # Canonical names seeded from the shared book-level Visual Bible. Later
    # chapters keep those locks instead of inventing a translated duplicate.
    established_bible_names: list[str] = Field(default_factory=list)
    alias_candidates: list[AliasCandidate] = Field(default_factory=list)
    alias_decisions: list[AliasDecision] = Field(default_factory=list)
    pages: ComicPagePlanSet | None = None
    pending_plan: PendingPlan | None = None
    partial_repair_used: bool = False
    partial_repair_malformed: bool = False
    partial_repair_followup_used: bool = False
    gap_repair_disagreements: dict[str, str] = Field(default_factory=dict)
    panels: list[PanelArt] = Field(default_factory=list)
    # Panels the user explicitly accepted after a blocked redraw pause.
    user_accepted_panels: list[str] = Field(default_factory=list)
    user_accept_answer: str = ""
    lettering: list[PageLettering] = Field(default_factory=list)
    structure: StructureEvidence | None = None
    knowledge_refs: list[KnowledgeRef] = Field(default_factory=list)
    knowledge_enabled: bool = True
    knowledge_notes: str = ""
    knowledge_rounds: list[KnowledgeRound] = Field(default_factory=list)
    knowledge_mode: str = "keyword"
    knowledge_max_rounds: int = 2
    # Opt-in vertical multi-agent mode. One supervisor still owns the
    # checkpoint, budgets, gates and export; workers are role-bounded.
    team_enabled: bool = False
    handoffs: list[Handoff] = Field(default_factory=list)
    delegations: int = 0
    max_delegations: int = 6
    max_worker_turns: int = 4
    gates: GateState = Field(default_factory=GateState)
    observations: list[str] = Field(default_factory=list)
    # Additive field: older checkpoints load with an empty history, and schema
    # 6 is not renumbered for it.
    recent_turns: list[TurnRecord] = Field(default_factory=list)
    summary: str = ""
    export_path: str = ""
    export_format: str = ""
    export_cas_key: str = ""
    review_path: str = ""
    error: str = ""
    trace_path: str = ""

    def save(self, path: Path) -> None:
        """Write the checkpoint atomically; a crash leaves the previous one."""
        atomic_write_text(path, self.model_dump_json(indent=2) + "\n")

    def rebind_out_dir(self, directory: str | Path) -> None:
        """Point this run at ``directory`` and rewrite paths saved under the old out_dir."""
        new = Path(directory)
        old = Path(self.out_dir) if self.out_dir else new
        self.out_dir = str(new)
        try:
            same = old.resolve() == new.resolve()
        except OSError:
            same = str(old) == str(new)
        if same:
            return

        def rewrite(value: str) -> str:
            if not value:
                return value
            current = Path(value)
            if not current.is_absolute():
                return value
            try:
                relative = current.resolve().relative_to(old.resolve())
            except (OSError, ValueError):
                prefix = str(old)
                text = str(current)
                if text == prefix:
                    return str(new)
                if text.startswith(prefix.rstrip("/") + "/"):
                    return str(new / text[len(prefix.rstrip("/")) + 1 :])
                return value
            return str(new / relative)

        for art in self.panels:
            art.path = rewrite(art.path)
        self.export_path = rewrite(self.export_path)
        self.review_path = rewrite(self.review_path)
        self.trace_path = rewrite(self.trace_path)
        for entry in self.lettering:
            entry.blank_path = rewrite(entry.blank_path)
            entry.lettered_path = rewrite(entry.lettered_path)

    @classmethod
    def load(cls, path: Path) -> AgentState:
        state = cls.model_validate_json(path.read_text(encoding="utf-8"))
        state.require_grounding = True
        return state

    # -- budgets ---------------------------------------------------------

    def remaining_images(self) -> int:
        return max(0, self.image_budget - self.image_calls)

    def remaining_chats(self) -> int | None:
        """``None`` means this run has no chat cap."""
        if self.chat_budget <= 0:
            return None
        return max(0, self.chat_budget - self.chat_calls)

    def remaining_turns(self) -> int:
        return max(0, self.max_turns - self.turns)

    def deadline_at(self) -> str:
        if self.deadline_minutes <= 0:
            return ""
        try:
            start = datetime.fromisoformat(self.started_at)
        except ValueError:
            return ""
        return (start + timedelta(minutes=self.deadline_minutes)).isoformat()

    def deadline_reached(self, now: datetime | None = None) -> bool:
        stamp = self.deadline_at()
        if not stamp:
            return False
        moment = now or datetime.now(timezone.utc)
        try:
            return moment >= datetime.fromisoformat(stamp)
        except ValueError:
            return False

    def spent_summary(self) -> str:
        chat = "unlimited" if self.chat_budget <= 0 else f"{self.chat_calls}/{self.chat_budget}"
        return (
            f"images {self.image_calls}/{self.image_budget}, chat {chat}, "
            f"turns {self.turns}/{self.max_turns}"
        )

    def record_turn(
        self,
        *,
        tool: str,
        arguments: dict | None,
        observation: str,
        refused: bool = False,
        actor: str = "director",
    ) -> None:
        """Append one bounded structured turn for the next model view."""
        text = observation or ""
        if len(text) > MAX_TURN_OBSERVATION_CHARS:
            text = text[:MAX_TURN_OBSERVATION_CHARS] + "…"
        self.recent_turns.append(
            TurnRecord(
                turn=self.turns,
                tool=str(tool or "")[:120],
                arguments=bounded_arguments(arguments),
                observation=text,
                refused=refused,
                actor=actor,
                at=now_iso(),
            )
        )
        self.recent_turns = self.recent_turns[-MAX_RECENT_TURNS:]

    # -- lookups ---------------------------------------------------------

    def chapter(self, index: int) -> ChapterRef | None:
        for chapter in self.chapters:
            if chapter.index == index:
                return chapter
        return None

    def panel(self, panel_id: str) -> PanelArt | None:
        for art in self.panels:
            if art.panel_id == panel_id:
                return art
        return None

    def page_lettering(self, page_id: str) -> PageLettering | None:
        for entry in self.lettering:
            if entry.page_id == page_id:
                return entry
        return None

    def read_text(self) -> str:
        parts = [chapter.text for chapter in self.chapters if chapter.read and chapter.text.strip()]
        return "\n\n".join(parts)

    def planned_panel_ids(self) -> list[str]:
        if self.pages is None:
            return []
        return [spec.panel_id for page in self.pages.pages for spec in page.panels]

    def rendered_panel_ids(self) -> list[str]:
        return [art.panel_id for art in self.panels if art.path]

    def reviewed_panel_ids(self) -> list[str]:
        return [art.panel_id for art in self.panels if art.path and art.consistent is not None]

    def pending_alias_candidates(self) -> list[AliasCandidate]:
        from core.comic.identity import kinship_possessive_pair

        return [
            candidate
            for candidate in self.alias_candidates
            if not candidate.decision
            and not kinship_possessive_pair(candidate.alias, candidate.canonical)
        ]

    def gate_blocks_export(self) -> str:
        """The one reason export is blocked, or ``""`` when it may proceed."""
        pending = self.pending_alias_candidates()
        if pending:
            pair = f"{pending[0].alias} / {pending[0].canonical}"
            return (
                f"{len(pending)} alias pair(s) still undecided (first: {pair}); call resolve_alias"
            )
        planned = self.planned_panel_ids()
        rendered = self.rendered_panel_ids()
        if planned and len(rendered) < len(planned):
            missing = [panel_id for panel_id in planned if panel_id not in set(rendered)]
            return f"{len(missing)} planned panel(s) not drawn yet (first: {missing[0]})"
        if self.gates.require_review:
            coverage = self.gates.review_coverage
            if coverage < self.gates.min_review_coverage:
                return (
                    f"review coverage {coverage:.0%} is below the "
                    f"{self.gates.min_review_coverage:.0%} gate"
                )
        return ""

    # -- model view ------------------------------------------------------

    def prompt_view(self) -> str:
        """JSON the director sees. Omits unread source text and file paths of no use."""
        pages = []
        if self.pages is not None:
            for page in self.pages.pages[:MAX_PROMPT_PAGES]:
                panels = []
                for spec in page.panels:
                    art = self.panel(spec.panel_id)
                    shot = spec.shot_decision
                    panels.append(
                        {
                            "panel_id": spec.panel_id,
                            "role": spec.role,
                            "shot": spec.shot,
                            "action": shot.action if shot else spec.action,
                            "characters": list(shot.people) if shot else spec.characters,
                            "source_beat": shot.source_beat if shot else spec.source_beat,
                            "incomplete": bool(shot and shot.grounded and not shot.complete),
                            "has_lettering": bool(spec.dialogue or spec.caption or spec.sfx),
                            "rendered": bool(art and art.path),
                            "reviewed": art.consistent is not None if art else False,
                            "review_failed": bool(art and art.review_failed),
                            "redraw_requested": bool(art and art.redraw_requested),
                            "redraws": art.redraws if art else 0,
                            "issues": art.issues if art else [],
                        }
                    )
                lettering = self.page_lettering(page.page_id)
                pages.append(
                    {
                        "page_id": page.page_id,
                        "purpose": page.purpose,
                        "lettering": (
                            {
                                "boxes": lettering.boxes,
                                "valid_spans": lettering.valid_spans,
                                "invalid_spans": lettering.invalid_spans,
                            }
                            if lettering is not None
                            else None
                        ),
                        "panels": panels,
                    }
                )
        payload = {
            "schema_version": self.schema_version,
            "status": self.status,
            "spent": {
                "images_remaining": self.remaining_images(),
                "chats_remaining": self.remaining_chats(),
                "turns_used": self.turns,
                "turn_limit": self.max_turns,
                "deadline_at": self.deadline_at(),
            },
            "chapter_index": self.chapter_index,
            "chapter_heading": self.chapter_heading,
            "source_scope": {
                "authoritative": True,
                "loaded": bool(self.source_text.strip() or self.chapters),
                "book_chapter_index": self.chapter_index,
                "book_chapter_heading": self.chapter_heading,
                "local_chapters": len(self.chapters),
                "note": (
                    "The loaded chapter is the exact authoritative source text "
                    "for this run. Adapt this text; do not ask which novel or "
                    "source to use."
                ),
            },
            "chapters": [
                {
                    "index": chapter.index,
                    "heading": chapter.heading,
                    "chars": chapter.chars,
                    "read": chapter.read,
                }
                for chapter in self.chapters
            ],
            "cast": [
                {"name": character.name, "l1_prompt": character.l1_prompt}
                for character in self.characters
            ],
            "bible": [
                {
                    "name": row.name,
                    "identity_line": row.identity_line,
                    "face_lock": row.face_lock,
                    "outfit_lock": row.outfit_lock,
                    "aliases": row.aliases,
                }
                for row in list(self.bible.values())[:MAX_PROMPT_BIBLE]
            ],
            "bible_rows_total": len(self.bible),
            "pages_total": len(self.pages.pages) if self.pages is not None else 0,
            "plan_awaiting_grounding": self.pending_plan is not None,
            "partial_repair_used": self.partial_repair_used,
            "partial_repair_malformed": self.partial_repair_malformed,
            "partial_repair_followup_used": self.partial_repair_followup_used,
            "alias_pending": [
                {"alias": item.alias, "canonical": item.canonical, "reason": item.reason}
                for item in self.pending_alias_candidates()
            ],
            "alias_decisions": [
                {"alias": item.alias, "canonical": item.canonical, "decision": item.decision}
                for item in self.alias_decisions[-6:]
            ],
            "settings": [setting.name for setting in self.settings],
            "style_guide": self.style_guide,
            "era": self.era,
            "era_forbidden_wardrobe": list(self.era_forbidden_wardrobe or []),
            "scene_knowledge": [
                {
                    "doc_id": ref.doc_id,
                    "title": ref.title,
                    "kind": ref.kind,
                    "retrieval": ref.retrieval,
                }
                for ref in self.knowledge_refs
            ],
            "knowledge_mode": self.knowledge_mode,
            "knowledge_rounds": [
                {
                    "round": entry.round,
                    "query": entry.query[:120],
                    "retrieval": entry.retrieval,
                    "doc_ids": entry.doc_ids,
                }
                for entry in self.knowledge_rounds[-4:]
            ],
            "pages": pages,
            "structure": (
                {"ok": self.structure.ok, "checks": [c.model_dump() for c in self.structure.checks]}
                if self.structure is not None
                else None
            ),
            "gates": {
                "require_review": self.gates.require_review,
                "review_coverage": round(self.gates.review_coverage, 3),
                "export_blocked": self.gates.export_blocked,
                "blocked_reason": self.gates.blocked_reason,
            },
            "pending_question": self.pending_question,
            "next_step": _prompt_next_step(self),
            "exported": bool(self.export_path),
            "export_format": self.export_format,
            "stop_reason": self.stop_reason,
            "summary": self.summary,
            "team": {
                "enabled": self.team_enabled,
                "delegations": self.delegations,
                "max_delegations": self.max_delegations,
                "max_worker_turns": self.max_worker_turns,
                "handoffs": [
                    {"role": h.role, "status": h.status, "task": h.task[:160]}
                    for h in self.handoffs[-6:]
                ],
            },
            "recent_observations": self.observations[-8:],
            "recent_turns": [
                {
                    "turn": turn.turn,
                    "tool": turn.tool,
                    "arguments": turn.arguments,
                    "observation": turn.observation,
                    "refused": turn.refused,
                    "actor": turn.actor,
                }
                for turn in self.recent_turns[-MAX_RECENT_TURNS:]
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)


def _prompt_next_step(state: AgentState) -> str:
    from core.agent.tools import production_next_step

    return production_next_step(state)
