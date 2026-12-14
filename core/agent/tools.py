"""Tools the comic director may call.

Each tool mutates ``AgentState`` and returns a short observation. A refused
call is an observation too, so the director can pick a legal action next turn.
Layout, lettering and PDF binding stay in the existing engines.

The tools cover the production stages the fixed pipeline runs, not a parallel
toy path: ``build_bible`` calls the same Visual Bible stage, ``plan_pages``
calls the same page planner, ``letter_pages`` composes through the same
deferred-lettering compositor, and ``export`` binds with the same export
engine. The agent decides the order; the stage implementations are shared.
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import re
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from core.agent.artifacts import AgentArtifacts
from core.agent.budget import charge_image
from core.agent.gates import (
    alias_is_blocked,
    apply_merge,
    bible_row,
    find_alias_candidates,
    merge_alias_candidates,
    normalize_name,
    prune_blocked_aliases,
    refresh_gates,
    resolve_alias,
)
from core.agent.state import (
    AgentState,
    AliasCandidate,
    AliasDecision,
    BibleCharacter,
    KnowledgeRef,
    KnowledgeRound,
    PageLettering,
    PanelArt,
    StructureCheck,
    StructureEvidence,
    now_iso,
)
from core.comic.export import ExportEngine
from core.comic.interventions import append_intervention
from core.comic.lettering_lang import (
    normalize_lettering_to_source,
    retain_source_lettering,
    source_lettering_script,
)
from core.comic.page_compose import compose_page_panels
from core.comic.runs import append_run, image_failure, image_intent, image_result
from core.comic.visual_bible import (
    _age_from_text,
    apply_stated_age_to_face_lock,
    deterministic_outfit_lock,
    format_identity_line,
    infer_gender,
    infer_narrative_function,
    infer_stage_from_text,
    normalize_face_lock,
    present_age_from_text,
    stated_present_age,
    strip_age_expressions,
    strip_age_phrases,
    strip_possessive_mentions,
)
from core.config import panel_size
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    StoryElements,
    to_tool_schema,
)
from core.screenwriter import extract_story_elements, plan_comic_pages, reconcile_visual_bible

ActionName = Literal[
    "read_chapter",
    "extract_cast",
    "build_bible",
    "plan_pages",
    "render_panel",
    "review_panel",
    "redraw_panel",
    "resolve_alias",
    "letter_pages",
    "check_structure",
    "retrieve_knowledge",
    "ask_user",
    "export",
    "finish",
    "delegate",
]

logger = logging.getLogger(__name__)

EXCERPT_CHARS = 2000
PANEL_BUDGET = 4
EXPORT_FORMATS = ("pdf", "cbz", "png")


class Decision(BaseModel):
    """One director turn: which tool to run, and the arguments that tool uses."""

    model_config = ConfigDict(extra="ignore")

    action: ActionName
    chapter_index: int = 0
    panel_id: str = ""
    note: str = ""
    question: str = ""
    summary: str = ""
    alias: str = ""
    canonical: str = ""
    alias_decision: str = ""
    knowledge_query: str = ""
    knowledge_kind: str = ""
    knowledge_max_rounds: int = 0
    export_format: str = ""
    # Multi-agent fields. ``worker_role``/``task`` are the supervisor's
    # delegation request; ``done`` is set by a worker to end its bounded run.
    # The supervisor never sets ``done``.
    worker_role: str = ""
    task: str = ""
    done: bool = False


class PanelReview(BaseModel):
    """What the vision call says about one rendered panel."""

    model_config = ConfigDict(extra="ignore")

    consistent: bool
    redraw: bool = False
    issues: list[str] = Field(default_factory=list)
    note: str = ""
    # Structured self-checks for the two locks a recognizable name cannot
    # excuse: a female-locked character drawn as male (or the reverse), and a
    # clearly different present-day age. ``None`` means the model did not say.
    gender_consistent: bool | None = None
    age_consistent: bool | None = None
    stage_consistent: bool | None = None
    appearance_consistent: bool | None = None
    missing_named: bool | None = None
    extra_person: bool | None = None
    latin_handwriting: bool | None = None


DECIDE_TOOL = to_tool_schema(
    Decision,
    "decide",
    "Choose the single next production step from the current comic state.",
)
REVIEW_TOOL = to_tool_schema(
    PanelReview,
    "review_panel",
    "Look at one comic panel and say whether the drawn characters match the cast.",
)
DECIDE_CHOICE = {"type": "function", "function": {"name": "decide"}}
REVIEW_CHOICE = {"type": "function", "function": {"name": "review_panel"}}

REVIEW_SYSTEM_PROMPT = """\
You review one comic panel image against its panel spec and the cast facts the
source actually states. Call review_panel.

The panel's own time and each person's own stage are the authority:
- The panel may be present or a past/flashback scene. Judge appearance by that
  time, not by a later frame. A past scene may show a younger person; a present
  scene must not import a remembered younger look.
- Each named person has a stage in the panel (child, teen, adult, elder, or
  unstated). Judge that person at that stage. Do not apply one person's stage to
  another person who happens to share a gender or be in the same scene.
- If the stated appearance gives hair, outfit, face or age for this person at
  this time, compare against it. If a detail is not stated, any reasonable
  choice is acceptable and is not a defect. Do not require a specific number,
  hair colour, garment, or family role unless the stated appearance gives it.

Request a redraw when:
- a named character in the panel spec is missing, not visible, or replaced by
  another person. Naming a different visible person does not fix it; set
  ``missing_named`` to true.
- a named character is the wrong species;
- the image clearly contradicts an appearance fact stated for that person at
  this panel's stage and time;
- the image clearly contradicts the panel action or setting;
- the stated locked gender is male but the visible person is clearly female,
  or the stated locked gender is female but the visible person is clearly male.
  A review note that names the character correctly does not excuse this;
- the visible person's stage contradicts that person's own stage in this panel,
  or a child/teen is drawn with a later-life face instead of the face the source
  gives at that stage. Set ``stage_consistent`` to false;
- the stated age for this person at this panel's time is clearly different from
  the visible age. Set ``age_consistent`` to false. Do not apply this check to a
  child/teen or to a past scene that has no stated age;
- an extra person appears who is not in the named cast and is not staged by the
  action. Set ``extra_person`` to true; do not remove a person the action
  actually stages.
- the panel shows a Chinese letter and the visible handwriting is western/
  Latin cursive, even when no complete English word is readable. Set
  ``latin_handwriting`` to true; Chinese-style strokes or indecipherable marks
  are acceptable.

Set ``gender_consistent``, ``age_consistent`` and ``stage_consistent`` to false
for a real contradiction; otherwise true or null. Do not use a structured flag
for a detail the stated appearance leaves open.

Do not request a redraw for:
- appearance the cast text does not state. If the cast text does not state a
  hair color, blond hair or dark hair is not a contradiction; nor are an
  unstated hair texture, an unstated gender, or an unstated age;
- a detail that belongs to another time or another person's stage;
- scene details the panel action does not require;
- style, lighting or composition preferences.

The panel action and setting are the authority for pose, location and clothing
in this panel. Unspecified details are allowed to vary; they are not defects.
"""

DIRECTOR_PROMPT = """\
You direct a novel-to-comic production. Each turn you must call exactly one tool:
{tool_contract}
Choose from the state you are shown. Do not repeat a step the state already finished.

Actions:
- read_chapter: read one unread chapter before using it. chapter_index is 0-based.
- extract_cast: extract characters and settings from chapters that have been read.
- build_bible: lock each character's face, hair and outfit into the Visual Bible from
  the read text. Costs one chat call. Run it after the cast and before planning pages.
- plan_pages: plan readable pages (panels and lettering) from the cast and read text.
  Costs one chat call. It uses the locked bible rows and any scene knowledge retrieved.
- render_panel: draw one planned panel. Costs one image call.
  Pass panel_id when more than one panel is pending.
- review_panel: look at a rendered panel and record whether it matches the cast.
- redraw_panel: draw a panel again when its review requested a redraw,
  or when note says why. Costs one image call. At most {max_redraws} redraws per panel.
- resolve_alias: settle a cast-name pair. Pass alias, canonical, and
  alias_decision ("merge" or "keep"). Export is refused while a pair is undecided.
- letter_pages: compose the planned lettering onto the drawn pages, then report
  which captions/dialogue/sfx were a contiguous span of the source.
- check_structure: run the run's structural self-check and record the evidence.
- retrieve_knowledge: retrieve comic craft/style/cast reference documents into the
  run. Pass knowledge_query (what you are about to draw). Retrieved notes are
  injected into the next plan_pages call.
- delegate: opt-in multi-agent mode only. Hand one bounded task to a specialist
  worker and receive its observations. Set worker_role and task. Available roles:
{worker_roles}
  The worker uses the same production state and tools; the supervisor keeps the
  budgets, human gates, checkpoint and export. Do not delegate export, finish,
  ask_user, alias decisions, or another delegation.
- ask_user: pause and ask one question when a name, an alias, or a style choice is
  ambiguous, or when a gate needs a human decision.
- export: compose and bind the pages as pdf, cbz, or png. Gate-blocked export is
  refused with the reason; fix the reason first.
- finish: stop after a successful export. Put a one-line summary in summary.

Rules:
- When image_calls_remaining is 0, do not render or redraw. Letter, check, export,
  or finish what exists.
- A planned panel that was never drawn blocks export. Do not plan pages you cannot draw.
- Use only panel_id values that appear in the state.
- Do not claim quality you did not check. review_panel is the evidence for one panel,
  check_structure is the evidence for the run, and letter_pages reports source fidelity.
- If a budget or a gate stops you, say so with ask_user or finish. Never invent completion.
- Never set done=true on a decide payload. Only a delegated worker ends its own
  bounded run (through its report_done tool, or done=true on the legacy path).
"""

TOOL_CONTRACT_DIRECT = "one of the production tools you are given, with that tool's own arguments"
TOOL_CONTRACT_DECIDE = "the decide function once, with the action name and that action's arguments"


def _elements(state: AgentState) -> StoryElements:
    """The cast as the planner sees it: bible identity lines first, then L1."""
    characters: list[CharacterAsset] = []
    for character in state.characters:
        row = bible_row(state, character.name)
        prompt = _locked_l1(character, row)
        characters.append(character.model_copy(update={"l1_prompt": prompt}))
    return StoryElements(
        characters=characters,
        settings=list(state.settings),
        style_guide=state.style_guide,
    )


def _locked_l1(character: CharacterAsset, row: BibleCharacter | None) -> str:
    if row is None:
        return character.l1_prompt.strip()
    parts = [row.identity_line, row.face_lock, row.outfit_lock, character.l1_prompt]
    out: list[str] = []
    for part in parts:
        text = (part or "").strip()
        if text and text not in out:
            out.append(text)
    return ", ".join(out)


def _find_spec(state: AgentState, panel_id: str) -> tuple[ComicPagePlan, PagePanelSpec] | None:
    if state.pages is None:
        return None
    for page in state.pages.pages:
        for spec in page.panels:
            if spec.panel_id == panel_id:
                return page, spec
    return None


def _pending_panel_id(state: AgentState) -> str:
    if state.pages is None:
        return ""
    for page in state.pages.pages:
        for spec in page.panels:
            art = state.panel(spec.panel_id)
            if art is None or not art.path:
                return spec.panel_id
    return ""


def _unreviewed_panel_id(state: AgentState) -> str:
    for art in state.panels:
        if art.path and art.consistent is None:
            return art.panel_id
    return ""


def _unreviewed_other_panel_ids(state: AgentState, panel_id: str) -> list[str]:
    return [
        art.panel_id
        for art in state.panels
        if art.path and art.consistent is None and art.panel_id != panel_id
    ]


def _unresolved_redraws(state: AgentState) -> list[str]:
    planned = set(state.planned_panel_ids())
    return [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned and art.path and art.redraw_requested
    ]


def _pending_redraws(state: AgentState) -> list[str]:
    """Redraws that can still be bought with the remaining image/redraw budget."""
    planned = set(state.planned_panel_ids())
    return [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned
        and art.path
        and art.redraw_requested
        and art.redraws < state.max_redraws
        and state.remaining_images() > 0
    ]


def _redraw_hint(state: AgentState, pending: list[str]) -> str:
    first = pending[0]
    unreviewed = [
        panel_id
        for panel_id in _pending_other_panel_ids(state, first)
        if (art := state.panel(panel_id)) is not None and art.path and art.consistent is None
    ]
    if unreviewed:
        return "review " + ", ".join(unreviewed) + f" then redraw {first}"
    return f"redraw {first}"


def _pending_other_panel_ids(state: AgentState, panel_id: str) -> list[str]:
    """Other planned panels that are undrawn or drawn but unreviewed."""
    pending = _unreviewed_other_panel_ids(state, panel_id)
    if state.pages is not None:
        for page in state.pages.pages:
            for spec in page.panels:
                if spec.panel_id == panel_id or spec.panel_id in pending:
                    continue
                art = state.panel(spec.panel_id)
                if art is None or not art.path:
                    pending.append(spec.panel_id)
    return pending


# Identity text is face / hair / age / stable clothing. A character card often
# also contains a scene and a pose ("standing in his Vienna apartment parlor"),
# which must not compete with the panel's own setting and action.
_SCENE_PLACE_WORDS = (
    "apartment",
    "parlor",
    "parlour",
    "room",
    "house",
    "home",
    "street",
    "station",
    "platform",
    "office",
    "kitchen",
    "bedroom",
    "garden",
    "park",
    "forest",
    "train",
    "carriage",
    "cafe",
    "café",
    "restaurant",
    "shop",
    "store",
    "school",
    "church",
    "cemetery",
    "hospital",
    "library",
    "archive",
    "balcony",
    "stairs",
    "hallway",
    "corridor",
    "courtyard",
    "city",
    "village",
    "town",
    "window",
    "door",
    "table",
    "desk",
    "bed",
    "chair",
    "sofa",
    "couch",
    "mirror",
    "counter",
)
_SCENE_PLACE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in _SCENE_PLACE_WORDS) + r")\b",
    re.I,
)
_SCENE_TAIL_RE = re.compile(
    r"\b(?:standing|sitting|seated|lying|walking|running|leaning|waiting|"
    r"kneeling|crouching|reclining|posing|looking\s+(?:at|toward|towards)|"
    r"gazing|holding)\b"
    r"|\b(?:in|at|on|inside|outside|near|by|before|behind|beside|across)\s+"
    r"(?:the|his|her|their|a|an)\s+[^,;]*?\b(?:"
    + "|".join(re.escape(word) for word in _SCENE_PLACE_WORDS)
    + r")\b",
    re.I,
)
_HAIR_PHRASE_RE = re.compile(
    r"\b(?:with\s+)?(?:(?:short|long|curly|straight|dark|black|brown|blond|"
    r"blonde|grey|gray|white|red|glossy|silver|auburn|thick|thin|wavy)\s+){0,4}"
    r"hair\b",
    re.I,
)
_IDENTITY_MARKER_RE = re.compile(
    r"\b(?:hair|eyes?|face|skin|age|young|old|elderly|teen|boy|girl|man|woman|"
    r"beard|moustache|mustache|scar|glasses|expression|smile|tall|short|build|"
    r"complexion|brow|nose|mouth|jaw|cheek|forehead|bald)\b",
    re.I,
)
_OUTFIT_WORD_RE = re.compile(
    r"\b(?:wear(?:s|ing)?|dress(?:ed)?|shirt|blouse|coat|jacket|trousers|pants|"
    r"skirt|suit|sportswear|uniform|cardigan|vest|tunic|sweater|hoodie|scarf|"
    r"hat|boots|shoes|clothes|clothing|gown|robe|wardrobe)\b",
    re.I,
)
_OUTFIT_START_RE = re.compile(r"\b(?:wearing|dressed\s+in|in|with)\b", re.I)
_HAIR_COLOR_WORDS = (
    "blond",
    "blonde",
    "dark",
    "black",
    "brown",
    "red",
    "ginger",
    "auburn",
    "grey",
    "gray",
    "white",
    "silver",
    "golden",
)
_HAIR_COLOR_RE = re.compile(
    r"\b(?:" + "|".join(_HAIR_COLOR_WORDS) + r")\b"
    r"[^.;,]{0,40}\bhair(?:ed)?\b"
    r"|\bhair(?:ed)?\b[^.;,]{0,40}\b(?:" + "|".join(_HAIR_COLOR_WORDS) + r")\b",
    re.I,
)
_HAIR_MENTION_RE = re.compile(r"(?i)\bhair(?:ed)?\b|\bhairstyle\b|\bhairline\b|头发|发型|发色")
_HAIR_DEFECT_RE = re.compile(
    r"(?i)(invent|unspecified|not stated|does not state|unstated|different|wrong|"
    r"mismatch|contradict|incorrect|should|could be|blond|dark|color|colour|"
    r"texture|shade|length)|不实|未说明|不符|颜色|发质"
)
_REAL_DEFECT_RE = re.compile(
    r"(?i)\b(?:missing|absent|not (?:present|shown|visible)|"
    r"wrong\s+(?:species|gender|sex|age|person|character|scene|setting|action|"
    r"outfit|clothing)|"
    r"contradicts?\s+the\s+(?:panel|action|setting)|"
    r"extra\s+(?:person|character|figure)|duplicate|deformed|cropped|obscured|"
    r"illegible|not in the panel|does not match the panel)\b"
    r"|缺少|没有画出|多余|重复|畸形|裁切|遮挡|看不清"
)
_NON_DEFECT_RE = re.compile(
    r"(?i)\b(?:consistent|matches|match|correct|accurate|fine|acceptable|"
    r"minor detail|not a defect|no issue|okay|good|as expected|faithful)\b"
    r"|一致|正确|匹配|没问题|细节"
)
_HIDE_HEAD_NOTE_RE = re.compile(
    r"(?i)\b(?:hide|conceal|cover|obscure|shadow|shade)\b[^.;,]{0,50}"
    r"\b(?:head|face|hair)\b"
    r"|\b(?:head|face|hair)\b[^.;,]{0,50}\b(?:hidden|in shadow|covered|obscured)\b"
    r"|\b(?:in|into)\s+(?:deep\s+)?shadow\b|\bshadowed\b"
    r"|遮住.{0,12}(?:头|脸|头发)|(?:头|脸|头发).{0,12}(?:阴影|遮住|藏起)|阴影"
)
_DIEGETIC_WRITING_RE = re.compile(
    r"\b(?:letter|letters|handwrit(?:ing|ten)|hand-written|written|writing|"
    r"missive|envelope|postcard|note(?:book)?|diary|journal|manuscript|"
    r"inscription|signature|calligraphy|document|telegram|words?|text|"
    r"sign|signs|letterhead)\b"
    r"|信纸|信件|书信|手写|笔迹|字迹|文字|书写",
    re.I,
)


def _split_clauses(text: str) -> list[str]:
    return [part.strip(" ,;") for part in re.split(r"[,;]", text or "") if part.strip(" ,;")]


def _trim_scene_tail(clause: str) -> str:
    match = _SCENE_TAIL_RE.search(clause)
    if match is None:
        return clause
    return clause[: match.start()].strip(" ,;")


def _without_hair_phrase(text: str) -> str:
    """Remove hair detail from a face lock; the explicit hair lock replaces it."""
    cleaned = _HAIR_PHRASE_RE.sub("", text or "")
    cleaned = re.sub(r"\bwith\s*(?=,|;|$)", "", cleaned, flags=re.I)
    return cleaned.strip(" ,;")


def _trim_outfit_tail(clause: str) -> str:
    """Drop a clothing phrase from a face lock; the outfit lock wins."""
    if not _OUTFIT_WORD_RE.search(clause):
        return clause
    parts = _OUTFIT_START_RE.split(clause, maxsplit=1)
    return parts[0].strip(" ,;") if len(parts) > 1 else ""


_STYLE_FACE_RE = re.compile(
    r"(?i)(?:\bmanhua/comic\s+style\s*:?|\bclean black ink line art\b|"
    r"\bsoft cel shading\b|\bflat colors\b|\bcinematic panel composition\b|"
    r"\bsingle cinematic scene\b|\bmanhua ink\b)"
)


def _strip_style_from_face(text: str, style_guide: str = "") -> str:
    """Do not copy the style guide sentence into a character's face lock."""
    cleaned = text or ""
    guide = (style_guide or "").strip()
    if guide and guide.casefold() in cleaned.casefold():
        cleaned = re.sub(re.escape(guide), " ", cleaned, flags=re.I)
    cleaned = _STYLE_FACE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s*:\s*", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*,\s*(?=,|$)", "", cleaned)
    return cleaned.strip(" ,;.-:")


def _forbidden_wardrobe_in_scene(state: AgentState, panel_text: str) -> list[str]:
    """Banned wardrobe items that this panel's own scene does not state."""
    scene = (panel_text or "").casefold()
    return [
        item.strip()
        for item in (state.era_forbidden_wardrobe or [])
        if item and item.strip() and item.casefold() not in scene
    ]


def _filter_forbidden_outfit(state: AgentState, outfit: str, panel_text: str) -> str:
    """Drop an unsourced outfit clause the current book's era forbids."""
    banned = _forbidden_wardrobe_in_scene(state, panel_text)
    if not outfit or not banned:
        return outfit
    kept: list[str] = []
    for clause in _split_clauses(outfit):
        lowered = clause.casefold()
        if any(item.casefold() in lowered for item in banned):
            continue
        kept.append(clause)
    return ", ".join(kept)


def _identity_text(text: str, *, keep_outfit: bool) -> str:
    """Identity clauses once, with scene / pose / outfit-conflict tails removed."""
    kept: list[str] = []
    seen: set[str] = set()
    for clause in _split_clauses(text):
        clause = _trim_scene_tail(clause)
        clause = re.sub(r"\s+", " ", clause).strip(" ,;")
        if not clause:
            continue
        if not keep_outfit:
            clause = _trim_outfit_tail(clause)
            if not clause:
                continue
        if (
            not keep_outfit
            and _SCENE_PLACE_RE.search(clause)
            and not _IDENTITY_MARKER_RE.search(clause)
        ):
            continue
        key = clause.casefold()
        if key in seen:
            continue
        seen.add(key)
        kept.append(clause)
    return ", ".join(kept)


_POSSESSIVE_STAGE_RE = re.compile(
    r"(?i)\b(?:child|boy|girl|man|woman|mother|father)'s\b"
    r"|(?:孩子|男孩|女孩|男人|女人|母亲|父亲)的"
)


def _panel_stage(text: str) -> str:
    """Stage of the panel's subject, not of a prop ("a child's bed")."""
    normalized = (text or "").replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    cleaned = _POSSESSIVE_STAGE_RE.sub(" ", normalized)
    return infer_stage_from_text(cleaned)


def _stage_from_names(names: list[str]) -> str:
    for name in names:
        if "@" not in (name or ""):
            continue
        stage = name.rsplit("@", 1)[1].strip().lower()
        if stage in {"child", "teen", "adult", "elder"}:
            return stage
    return ""


def _panel_stage_for_spec(spec: PagePanelSpec | None, text: str) -> str:
    if spec is None:
        return _panel_stage(text)
    return _stage_from_names(list(spec.characters)) or _panel_stage(text)


def _panel_is_present(spec: PagePanelSpec | None) -> bool:
    """A past/liminal panel is not the present-day frame."""
    if spec is None:
        return True
    return (spec.timeline or "").strip().casefold() not in {"past", "liminal"}


_ADULT_GENDER_WORD_RE = re.compile(r"(?i)\b(?:adult\s+)?(?:man|woman|male|female|gentleman|lady)\b")

_YOUTH_WORD_RE = re.compile(r"(?i)\b(?:young(?:er)?|youthful)\s+(?=(?:man|men|guy|male)\b)")
_YOUTH_AGE_RE = re.compile(
    r"(?i)\bin\s+his\s+(?:"
    r"(?:early|mid|late)\s*"
    r"(?:(?:-|–|—)?\s*to\s*(?:-|–|—)?|(?:-|–|—))\s*"
    r"(?:early|mid|late)\s*"
    r"|(?:early|mid|late)\s*"
    r")?(?:twenties|thirties|\d0s)\b"
)


def _strip_youth_words(text: str) -> str:
    """Remove "young" from a present-day action without erasing the servant."""
    cleaned = _YOUTH_WORD_RE.sub("", text or "")
    cleaned = _YOUTH_AGE_RE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.-")


def _young_face(text: str) -> str:
    """Drop an adult gender noun when a child/teen stage owns the panel."""
    cleaned = _ADULT_GENDER_WORD_RE.sub("", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;")
    cleaned = re.sub(r"(?i)^(?:a|an|the)\s+", "", cleaned).strip(" ,;")
    return cleaned if cleaned.casefold() not in {"a", "an", "the"} else ""


_NARRATIVE_FUNCTIONS = (
    "letter_reader",
    "letter_writer",
    "protagonist",
    "love_interest",
    "servant",
    "parent",
    "child",
    "extra",
)


def _stored_narrative_function(row: BibleCharacter | None) -> str:
    if row is None:
        return ""
    match = re.search(r"\(([^,]+),\s*([^)]+)\)\s*$", row.identity_line.strip())
    if match is None:
        return ""
    function = match.group(2).strip().lower()
    return function if function in _NARRATIVE_FUNCTIONS else ""


def _row_gender(
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
) -> str:
    if row is not None and row.gender in {"male", "female"}:
        return row.gender
    role = (row.role if row is not None else "") or (
        character.role if character is not None else ""
    )
    face = (row.face_lock if row is not None else "") or (
        character.l1_prompt if character is not None else ""
    )
    return infer_gender(name=name, role=role, face_lock=face)


def _row_function(
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
) -> str:
    role = (row.role if row is not None else "") or (
        character.role if character is not None else ""
    )
    inferred = infer_narrative_function(name=name, role=role)
    stored = (row.narrative_function if row is not None else "").strip().lower()
    if stored not in _NARRATIVE_FUNCTIONS:
        stored = _stored_narrative_function(row)
    specific = {"letter_reader", "letter_writer", "servant", "parent", "child", "love_interest"}
    if inferred in specific or not stored:
        return inferred
    if inferred == "extra" or (inferred == "protagonist" and stored in specific):
        return stored
    return inferred


_PLACEHOLDER_LOCK_RE = re.compile(
    r"(?i)^(?:n\s*/?\s*a\.?|na|none|null|nil|unknown|unspecified|not\s+stated|"
    r"待定|未知|无|不适用|-+|—+)$"
)


def _is_placeholder_lock(value: str | None) -> bool:
    """An empty or placeholder stage value is not a real appearance lock."""
    text = (value or "").strip().strip(" .。;；,，")
    return not text or bool(_PLACEHOLDER_LOCK_RE.fullmatch(text))


def _stage_value(mapping: dict[str, str] | None, stage: str) -> str:
    """One real stage value; placeholders never count as a stage."""
    if not mapping:
        return ""
    value = (mapping.get(stage) or "").strip()
    return "" if _is_placeholder_lock(value) else value


def _real_stage_keys(*mappings: dict[str, str] | None) -> set[str]:
    keys: set[str] = set()
    for mapping in mappings:
        for key, value in (mapping or {}).items():
            if not _is_placeholder_lock(value):
                keys.add((key or "").strip().lower())
    return keys


def _row_stage_lock(
    row: BibleCharacter,
    mapping: dict[str, str],
    stage: str,
    fallback: str,
) -> str:
    selected = _stage_value(mapping, stage)
    if selected:
        return selected
    if stage in {"child", "teen"}:
        # A younger stage must not borrow an adult/default lock.
        return ""
    generic = _stage_value(mapping, "default") or _stage_value(mapping, "adult")
    if generic:
        return generic
    real_keys = _real_stage_keys(mapping)
    if real_keys and not (real_keys & {"adult", "elder", "default"}):
        # The map only describes a younger stage; the row-level lock may be
        # that same earlier look. Do not borrow it for a later scene.
        return ""
    return "" if _is_placeholder_lock(fallback) else (fallback or "").strip()


_CHILD_CUE_RE = re.compile(
    r"(?i)\b(?:girl|boy|child|schoolgirl|schoolboy|daughter|son|teen|teenager|"
    r"adolescent)\b|女孩|男孩|孩子|少女|少年|女儿|儿子|儿童"
)
_YOUNG_ROLE_RE = re.compile(
    r"(?i)\b(?:girl|boy|child|schoolgirl|schoolboy|daughter|son|teen|teenager|"
    r"adolescent)\b|女孩|男孩|孩子|少女|少年|女儿|儿子|儿童"
)
_OLDER_STAGE_KEYS = {"adult", "elder", "default"}


_ADULT_ROLE_RE = re.compile(
    r"(?i)\b(?:adult|grown[- ]?up|woman|man|gentleman|lady|mother|father|parent|"
    r"widow|widower|butler|servant|maid|writer|novelist|author)\b|"
    r"成年|成人|母亲|父亲|寡妇|作家|小说家"
)
# A kinship/occupation role that should never inherit a generic child cue just
# because the panel also stages a girl/boy. A writer/novelist may legitimately
# appear as a younger flashback, so those markers are not in this narrower set.
_CUE_BLOCKING_ADULT_ROLE_RE = re.compile(
    r"(?i)\b(?:adult|grown[- ]?up|woman|man|gentleman|lady|mother|father|parent|"
    r"widow|widower|butler|servant|maid)\b|成年|成人|母亲|父亲|寡妇"
)


def _own_stage_cue(name: str, row: BibleCharacter | None, character: CharacterAsset | None) -> str:
    own_text = " ".join(
        part
        for part in (
            name,
            row.role if row is not None else "",
            row.face_lock if row is not None else "",
            character.role if character is not None else "",
            character.l1_prompt if character is not None else "",
        )
        if part
    )
    stage = infer_stage_from_text(
        own_text,
        excluded_names=[row.name if row is not None else (name or "").split("@", 1)[0]],
    )
    if stage:
        return stage
    # A mother/father/butler is an adult even when the generic stage vocabulary
    # has no explicit cue; this keeps another person's child cue from owning
    # their stage.
    if _ADULT_ROLE_RE.search(own_text):
        return "adult"
    return ""


def _young_role_tokens(
    name: str, row: BibleCharacter | None, character: CharacterAsset | None
) -> set[str]:
    blob = " ".join(
        part
        for part in (
            name,
            row.role if row is not None else "",
            row.face_lock if row is not None else "",
            character.role if character is not None else "",
            character.l1_prompt if character is not None else "",
        )
        if part
    )
    return {match.group(0).casefold() for match in _YOUNG_ROLE_RE.finditer(blob)}


def _role_is_explicitly_adult(
    name: str, row: BibleCharacter | None, character: CharacterAsset | None
) -> bool:
    blob = " ".join(
        part
        for part in (
            name,
            row.role if row is not None else "",
            character.role if character is not None else "",
        )
        if part
    )
    return bool(_CUE_BLOCKING_ADULT_ROLE_RE.search(blob))


def _has_stage_entries(row: BibleCharacter | None) -> bool:
    return bool(row is not None and (row.stage_outfits or row.stage_hair or row.stage_faces))


def _only_listed_person(spec: PagePanelSpec | None, name: str) -> bool:
    if spec is None:
        return False
    listed = {
        (item or "").split("@", 1)[0].strip().casefold()
        for item in spec.characters
        if (item or "").strip()
    }
    base = (name or "").split("@", 1)[0].strip().casefold()
    return bool(base) and listed == {base}


def _cue_refers_to(
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
    panel_text: str,
    stage: str,
    real_stages: set[str],
    spec: PagePanelSpec | None,
) -> bool:
    """Whether a child/teen cue plausibly describes this character.

    Sharing a gender with the cue is not evidence. The cue must match the
    character's own role/description, a real stage lock for this panel, or a
    scene that lists only this person and has no competing stage map.
    """
    lowered = (panel_text or "").casefold()
    tokens = _young_role_tokens(name, row, character)
    if tokens and any(
        re.search(rf"(?i)(?<!\w){re.escape(token)}(?!\w)", lowered) for token in tokens
    ):
        return True
    gender = _row_gender(name, row, character)
    female_cue = bool(re.search(r"(?i)\b(?:girl|schoolgirl|daughter)\b|女孩|少女|女儿", lowered))
    male_cue = bool(re.search(r"(?i)\b(?:boy|schoolboy|son)\b|男孩|少年|儿子", lowered))
    if gender == "male" and female_cue and not male_cue:
        return False
    if gender == "female" and male_cue and not female_cue:
        return False
    if stage in real_stages:
        # A real stage lock can belong to this person; a placeholder or an
        # absent map cannot, and another adult in the scene stays adult.
        if _role_is_explicitly_adult(name, row, character) and not tokens:
            return False
        return not (real_stages - {stage}) or _only_listed_person(spec, name)
    if (
        not _has_stage_entries(row)
        and _only_listed_person(spec, name)
        and not _role_is_explicitly_adult(name, row, character)
    ):
        # Legacy checkpoint with no stage map: a single listed non-adult-role
        # person owns a generic "the girl/boy" cue. A row carrying only
        # placeholder stage values, or a mother/father/butler role, is excluded.
        return True
    return False


def _character_stage(
    state: AgentState,
    name: str,
    panel_text: str,
    spec: PagePanelSpec | None = None,
) -> str:
    """Stage of one character, not of the whole panel's child cue."""
    explicit = _stage_from_names([name])
    if explicit:
        return explicit
    base_name = (name or "").split("@", 1)[0]
    known = {character.name: character for character in state.characters}
    character = known.get(base_name) or known.get(name)
    row = bible_row(state, name)
    own_stage = _own_stage_cue(name, row, character)
    real_stages = (
        _real_stage_keys(row.stage_outfits, row.stage_hair, row.stage_faces)
        if row is not None
        else set()
    )
    panel_lower = panel_text.casefold()
    adult_cue = bool(re.search(r"(?i)\b(?:woman|man|adult|grown[- ]?up)\b|成年|成人", panel_lower))
    if adult_cue and not _CHILD_CUE_RE.search(panel_text):
        if own_stage in {"adult", "elder"}:
            return own_stage
        if "adult" in real_stages or not real_stages:
            return "adult"
    if own_stage in {"child", "teen"}:
        return own_stage
    panel_stage = (
        _panel_stage_for_spec(spec, panel_text) if spec is not None else _panel_stage(panel_text)
    )
    if panel_stage in {"child", "teen"}:
        if _cue_refers_to(name, row, character, panel_text, panel_stage, real_stages, spec):
            return panel_stage
    if "child" in real_stages and not ({"adult", "elder"} & real_stages):
        return "child"
    if "teen" in real_stages and not ({"adult", "elder"} & real_stages):
        return "teen"
    if "elder" in real_stages and not ({"adult", "child", "teen"} & real_stages):
        return "elder"
    if "adult" in real_stages:
        return "adult"
    return own_stage or ""


def _has_older_stage(row: BibleCharacter, stage: str) -> bool:
    """True when a young person also has an adult/elder lock to keep separate."""
    real = _real_stage_keys(row.stage_outfits, row.stage_hair, row.stage_faces)
    return stage in {"child", "teen"} and bool(real & _OLDER_STAGE_KEYS)


_LATER_LIFE_FACE_RE = re.compile(
    r"(?i)\b(?:gaunt|sunken|wrinkled|aged|frail|hollow[- ]cheeked|"
    r"sick-looking|eye sockets?|deep lines)\b"
)
_YOUNG_FACE_MARKER_RE = re.compile(
    r"(?i)\b(?:child|girl|boy|teen|schoolgirl|schoolboy|young|youthful)\b"
    r"|孩子|女孩|男孩|少年|少女|儿童"
)


def _stage_face(row: BibleCharacter, stage: str) -> str:
    """Stage-specific face details from the reconciled source, if any."""
    selected = _stage_value(row.stage_faces, stage)
    if selected:
        return selected
    if _has_older_stage(row, stage):
        # One shared face lock cannot be both the child's face and the later
        # adult's face; leave it unstated instead of leaking the later look.
        return ""
    if stage in {"child", "teen"}:
        stated_age = _age_from_text(row.face_lock)
        if stated_age is not None and stated_age > 19:
            # A lock that states an adult number cannot be the child's face.
            return ""
        if _LATER_LIFE_FACE_RE.search(row.face_lock) and not _YOUNG_FACE_MARKER_RE.search(
            row.face_lock
        ):
            # Even without an adult stage key, a shared lock that reads as a
            # later life is not evidence for the child's face.
            return ""
    return "" if _is_placeholder_lock(row.face_lock) else row.face_lock


def _character_identity(
    state: AgentState,
    name: str,
    panel_text: str = "",
    *,
    stage: str | None = None,
    present_frame: bool = True,
) -> str:
    """One visual-identity block per character, never the card plus the locks."""
    base_name = (name or "").split("@", 1)[0]
    known = {character.name: character for character in state.characters}
    character = known.get(base_name) or known.get(name)
    row = bible_row(state, name)
    # ``None`` means "derive from the panel"; an explicit empty stage means this
    # person has no stage cue and must not inherit another person's child cue.
    panel_stage = stage if stage is not None else _panel_stage(panel_text)
    young_stage = panel_stage in {"child", "teen"}
    action_clothing = bool(_OUTFIT_WORD_RE.search(panel_text))
    if row is not None:
        gender = _row_gender(name, row, character)
        function = _row_function(name, row, character)
        stored_function = _stored_narrative_function(row)
        gender_changed = row.gender not in {"male", "female"} and gender in {"male", "female"}
        function_changed = bool(stored_function) and stored_function != function
        identity = f"identity: {row.name or name} ({gender or 'unknown'}, {function or 'extra'})"
        if not (gender_changed or function_changed):
            identity = row.identity_line.strip() or identity
        bits = [identity]
        if panel_stage:
            # Show every resolved stage, so an adult in a child scene is not
            # implicitly treated as a child and review can judge each person.
            bits.append(f"stage: {panel_stage}")
        hair_text = _row_stage_lock(row, row.stage_hair, panel_stage, row.hair_lock)
        face_source = _strip_style_from_face(_stage_face(row, panel_stage), state.style_guide)
        age: int | None = None
        if young_stage:
            face_source = strip_age_phrases(face_source)
        elif present_frame:
            age = _source_age(state, name, row, character)
            if age is not None:
                face_source = apply_stated_age_to_face_lock(face_source, age)
            else:
                # No stated age for this panel: do not smuggle a numeric age
                # from another time into the face.
                face_source = strip_age_expressions(face_source)
        else:
            # A past/flashback identity drops present-frame age wording but
            # keeps the source's younger look (for example "young man").
            face_source = strip_age_expressions(face_source)
        if hair_text or (young_stage and row.hair_lock.strip()):
            face_source = _without_hair_phrase(face_source)
        face = _identity_text(face_source, keep_outfit=False)
        if young_stage:
            face = _young_face(face)
        if face:
            bits.append(f"face: {face}")
        if hair_text:
            if age is not None:
                hair_text = strip_age_phrases(hair_text)
            elif not present_frame:
                hair_text = strip_age_expressions(hair_text)
            bits.append(f"hair: {hair_text}")
        # The panel action's clothing wins over a hashed default outfit; a
        # child/teen panel only uses a reconciled stage outfit, never the adult
        # hashed anchor.
        if not action_clothing:
            outfit_text = _row_stage_lock(row, row.stage_outfits, panel_stage, row.outfit_lock)
            outfit_text = _filter_forbidden_outfit(state, outfit_text, panel_text)
            outfit = _identity_text(outfit_text, keep_outfit=True)
            if outfit:
                bits.append(f"outfit: {outfit}")
        return "; ".join(bits)
    if character is not None and character.l1_prompt.strip():
        # With no bible row there is no outfit lock to arbitrate. If the panel
        # itself names clothing, let the panel win over the character card.
        if young_stage:
            body_text = strip_age_phrases(character.l1_prompt)
        else:
            age = _source_age(state, name, None, character) if present_frame else None
            card_text = _strip_style_from_face(character.l1_prompt, state.style_guide)
            if age is not None:
                body_text = apply_stated_age_to_face_lock(card_text, age)
            elif present_frame:
                body_text = strip_age_expressions(card_text)
            else:
                body_text = strip_age_expressions(card_text)
        body = _identity_text(body_text, keep_outfit=not young_stage and not action_clothing)
        if young_stage:
            body = _young_face(body)
        if body:
            prefix = f"stage {panel_stage}; " if young_stage else ""
            return f"{name}: {prefix}{body}"
    return ""


def _scene_place_terms(text: str) -> set[str]:
    lowered = (text or "").casefold()
    return {word for word in _SCENE_PLACE_WORDS if re.search(rf"\b{re.escape(word)}\b", lowered)}


_STEPPED_STAGE_NOTE_RE = re.compile(
    r"(?i)\b(?:adult|grown[- ]?up|woman|man)\b[^.]{0,80}"
    r"\b(?:child|boy|girl|teen|schoolgirl|schoolboy)\b"
    r"|\b(?:child|boy|girl|teen|schoolgirl|schoolboy)\b[^.]{0,80}"
    r"\b(?:adult|grown[- ]?up|woman|man)\b"
    r"|(?:成年|成人)[^。]{0,40}(?:孩子|男孩|女孩|少年)|"
    r"(?:孩子|男孩|女孩|少年)[^。]{0,40}(?:成年|成人)"
)
_EXTRA_PERSON_NOTE_RE = re.compile(
    r"(?i)\b(?:extra|additional|unplanned|third)\s+"
    r"(?:person|child|figure|boy|girl|man|woman)\b|多出|额外"
)
_MISSING_NAMED_NOTE_RE = re.compile(
    r"(?i)\b(?:not visible|not shown|missing|absent|replaced by|instead of)\b"
)
_CHILD_NOUN_NOTE_RE = re.compile(
    r"(?i)\b(?:the\s+)?(?:boy|child|girl|schoolboy|schoolgirl)\b"
    r"|\b(?:drawn|depicted|shown|appears?|looks?)\s+(?:like\s+)?(?:a\s+)?(?:young\s+)?"
    r"(?:boy|child|girl|schoolboy|schoolgirl)\b"
)
_CHILD_WORD_RE = re.compile(r"(?i)\b(?:boy|child|girl|schoolboy|schoolgirl)\b")
_ADULT_NOUN_RE = re.compile(
    r"(?i)\b(?:adult|grown[- ]?up|woman|man|mother|father|parent)\b|成年|成人|母亲|父亲"
)
_LATIN_HANDWRITING_NOTE_RE = re.compile(
    r"(?i)\b(?:western|latin|roman|english)\s+(?:cursive|script|handwriting|letters)\b"
    r"|\bcursive\s+(?:latin|english|western)\b|拉丁字母|西文草书"
)
_NEGATION_RE = re.compile(r"(?i)\b(?:no|not|without|zero|none|never)\b|没有|无|并非")
_YOUTH_PROMPT_RE = re.compile(
    r"(?i)\b(?:youthful|youth)\b|\b(?:mid-to-late|early|late)[-\s]twenties\b"
    r"|\byoung\s+man\b"
)


def _has_unnegated_match(pattern: re.Pattern[str], text: str) -> bool:
    """A match inside "no extra person" / "not Latin cursive" is not a defect."""
    haystack = text or ""
    for match in pattern.finditer(haystack):
        start = max(0, match.start() - 40)
        if _NEGATION_RE.search(haystack[start : match.start()]):
            continue
        return True
    return False


_PERSON_NOUN_RE = re.compile(
    r"(?i)\b(?:child|boy|girl|woman|man|mother|father|servant|maid|butler|"
    r"count|countess|guest|driver|clerk|nurse|doctor|porter)\b"
    r"|孩子|男孩|女孩|女人|男人|母亲|父亲|仆人|女仆|管家|伯爵|客人"
)
_REMOVE_PERSON_RE = re.compile(
    r"(?i)\b(?:remove|omit|delete|drop|without|leave out|keep only|only the)\b"
    r"|移除|去掉|删除|只保留|只要"
)
_OVERRIDE_OUTFIT_RE = re.compile(
    r"(?i)\b(?:outfit lock|bible outfit|per bible|derived outfit|wardrobe lock)\b"
    r"|服装锁|圣经服装"
)
_WEAR_OVERRIDE_RE = re.compile(
    r"(?i)\b(?:use|wear|wearing|put on|change into|replace)\b[^,;]*"
    r"\b(?:cardigan|dress|suit|coat|shirt|trousers|gown|robe)\b"
    r"|(?:穿|换|改用)[^，,；;]*(?:开衫|连衣裙|西装|外套|衬衫|长裤|长袍)"
)


def _filter_redraw_note(state: AgentState, spec: PagePanelSpec, note: str) -> str:
    """Let a redraw note correct the panel without restoring the card's scene."""
    text = (note or "").strip()
    if not text:
        return ""
    panel_terms = _scene_place_terms(f"{spec.setting_ref} {spec.action}")
    known = {character.name: character for character in state.characters}
    card_terms: set[str] = set()
    for name in spec.characters:
        character = known.get(name)
        if character is not None:
            card_terms |= _scene_place_terms(character.l1_prompt)
    hide_head = not _stated_hair_color(state, spec)
    panel_text = f"{spec.setting_ref} {spec.action}".replace("’", "'").replace("‘", "'")
    scene_people = {match.group(0).casefold() for match in _PERSON_NOUN_RE.finditer(panel_text)}
    kept: list[str] = []
    for clause in _split_clauses(text):
        terms = _scene_place_terms(clause)
        if terms and (terms & card_terms) and not (terms & panel_terms):
            continue
        # A note that says "hide the head/hair in shadow" is chasing an
        # unstated hair detail, not a real defect; do not send it to the model.
        if hide_head and _HIDE_HEAD_NOTE_RE.search(clause):
            continue
        # Do not delete a person the planned scene shows (the child in the
        # deathbed is part of the scene, not an accidental extra).
        if _REMOVE_PERSON_RE.search(clause) and _PERSON_NOUN_RE.search(clause):
            if scene_people or spec.characters:
                continue
        # Do not replace action-stated clothing with the derived outfit lock.
        if _OVERRIDE_OUTFIT_RE.search(clause) or _WEAR_OVERRIDE_RE.search(clause):
            continue
        kept.append(clause)
    return ", ".join(kept)


_INSET_LAYOUT_RE = re.compile(
    r"(?i)\b(?:inset|sub-?panel|split panel|comic[- ]page|panel borders?|"
    r"gutters?|collage)\b|嵌格|分格|画格|漫画页"
)


def _is_inset_panel(spec: PagePanelSpec) -> bool:
    return (spec.shape_hint or "").strip().casefold() == "inset" or bool(
        _INSET_LAYOUT_RE.search(spec.action or "")
    )


def _scene_action(spec: PagePanelSpec) -> str:
    """For an inset, keep its content and drop layout instructions."""
    text = (spec.action or "").strip()
    if not _is_inset_panel(spec):
        return text
    # "Outside the inset, in the margin:" must become "in the margin:", not
    # "Outside the , in the margin:".
    text = re.sub(
        r"(?is)\b(?:inside|outside|within|in|on|at)\s+(?:of\s+)?the\s+"
        r"(?:(?:small(?:er)?|framed|drawn|boxed)\s+)?inset\b\s*[,;:]?\s*",
        "",
        text,
    )
    text = re.sub(
        r"(?is)\bthe\s+(?:(?:small(?:er)?|framed|drawn|boxed)\s+)?inset\b"
        r"\s*[,;:]?\s*",
        "",
        text,
    )
    # "A small framed inset inside the letter page:" / "A small inset on the
    # right edge shows ...": the layout phrase is not scene content.
    text = re.sub(
        r"(?is)^\s*(?:an?\s+|the\s+)?(?:(?:small(?:er)?|large(?:r)?|wide|narrow)\s+)?"
        r"(?:(?:framed|drawn|boxed|rectangular|circular)\s+)?inset\b"
        r"[^:.;]*?(?::|\s+[–-]\s+)\s*",
        "",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:an?\s+)?(?:(?:small(?:er)?|large(?:r)?|wide|narrow)\s+)?"
        r"(?:(?:framed|drawn|boxed|rectangular|circular)\s+)?inset\b"
        r"(?:\s+(?:inside|on|at|in|within)\s+(?:the\s+)?"
        r"(?:letter\s+page|page|right\s+edge|left\s+edge|upper[- ]right|"
        r"upper[- ]left|lower[- ]right|lower[- ]left|center))?",
        " ",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:letter\s+page|comic[- ]page|panel\s+borders?|gutters?|"
        r"sub-?panels?|split\s+panels?|collage|framed|frame)\b",
        " ",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:inside|on|at|in|within)\s+(?:the\s+)?"
        r"(?:letter\s+page|page|right\s+edge|left\s+edge|upper[- ]right|"
        r"upper[- ]left|lower[- ]right|lower[- ]left|center)\b",
        " ",
        text,
    )
    text = re.sub(r"(?i)^\s*of\s+", "", text)
    text = re.sub(r"(?i)^\s*(?:shows?|holds?|contains?|has)\s+", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;.-")
    return text


_EXTRA_PERSON_RE = re.compile(
    r"(?i)\b(servant|maid|butler|waiter|waitress|driver|coachman|clerk|"
    r"shopkeeper|guard|soldier|doctor|nurse|mother|father|count|countess|"
    r"factory owner|accountant|widow|neighbor|neighbour|guest|porter|couple|"
    r"crowd|child|son|daughter|boy|girl)\b|仆人|女仆|男仆|管家|侍者|司机|"
    r"店员|门房|医生|护士|母亲|父亲|伯爵|工厂主|会计|寡妇|邻居|客人|人群|"
    r"孩子|儿子|女儿|男孩|女孩"
)
_PERSON_FAMILIES: dict[str, tuple[str, ...]] = {
    "servant": ("servant", "butler", "maid", "仆", "管家"),
    "maid": ("servant", "maid", "仆", "女仆"),
    "butler": ("servant", "butler", "仆", "管家"),
    "waiter": ("waiter", "侍者"),
    "waitress": ("waitress", "侍者"),
    "driver": ("driver", "coachman", "司机"),
    "coachman": ("driver", "coachman", "司机"),
    "clerk": ("clerk", "店员"),
    "shopkeeper": ("shopkeeper", "店员"),
    "guard": ("guard", "门房"),
    "soldier": ("soldier", "士兵"),
    "doctor": ("doctor", "医生"),
    "nurse": ("nurse", "护士"),
    "mother": ("parent", "mother", "母", "妈"),
    "father": ("parent", "father", "父"),
    "count": ("count", "伯爵"),
    "countess": ("countess", "伯爵"),
    "factory owner": ("factory", "工厂"),
    "accountant": ("accountant", "会计"),
    "widow": ("parent", "widow", "寡妇"),
    "neighbor": ("neighbour", "neighbor", "邻居"),
    "neighbour": ("neighbour", "neighbor", "邻居"),
    "guest": ("guest", "客人"),
    "porter": ("porter", "门房"),
    "couple": ("couple", "夫妇"),
    "crowd": ("crowd", "人群"),
    "child": ("child", "son", "daughter", "孩子", "儿子", "女儿"),
    "son": ("child", "son", "儿子", "孩子"),
    "daughter": ("child", "daughter", "女儿", "孩子"),
    "boy": ("boy", "son", "男孩", "儿子"),
    "girl": ("girl", "daughter", "女孩", "女儿"),
}


def _person_texts(state: AgentState) -> list[tuple[str, str]]:
    """(name, searchable role/identity text) for every known character."""
    rows: dict[str, tuple[str, str]] = {}
    for character in state.characters:
        rows[character.name] = (character.name, f"{character.role} {character.l1_prompt}")
    for row in state.bible.values():
        previous = rows.get(row.name, (row.name, ""))
        rows[row.name] = (row.name, f"{previous[1]} {row.role} {row.identity_line}")
    return list(rows.values())


def _family(text: str, token: str) -> bool:
    lowered = text.casefold()
    return any(marker.casefold() in lowered for marker in _PERSON_FAMILIES.get(token, (token,)))


def _action_extra_people(
    state: AgentState,
    listed: list[str],
    action: str,
    panel_stage: str = "",
    setting: str = "",
) -> tuple[list[str], list[str]]:
    """People the action/setting stages outside the plan's character list.

    Returns known character names (with identities available) and generic role
    words that have no matching cast row. The caller must not then claim the
    listed names are the only people.
    """
    text = action or ""
    scene_text = f"{setting} {action}".strip()
    lowered = text.casefold()
    if not lowered.strip() and not (setting or "").strip():
        return [], []
    listed_keys = {name.split("@", 1)[0].casefold() for name in listed}
    people = _person_texts(state)
    known = {character.name: character for character in state.characters}
    listed_rows = [bible_row(state, name) for name in listed]
    extra_names: list[str] = []
    extra_tokens: list[str] = []

    def _already_listed(candidate: str) -> bool:
        if candidate.casefold() in listed_keys:
            return True
        candidate_row = bible_row(state, candidate)
        return candidate_row is not None and any(row is candidate_row for row in listed_rows)

    # A name written in the action but missing from the plan cast.
    for name, _role in people:
        if _already_listed(name) or len(name.strip()) < 2:
            continue
        if name.casefold() in lowered:
            extra_names.append(name)
    child_tokens = {"child", "son", "daughter", "boy", "girl"}
    known_characters = {character.name: character for character in state.characters}
    for match in _EXTRA_PERSON_RE.finditer(scene_text):
        token = match.group(0).casefold()
        if token in extra_tokens:
            continue
        if token in child_tokens and panel_stage in {"child", "teen"}:
            # The listed character is the child in this panel.
            continue
        if token in {"girl", "boy", "child", "son", "daughter"}:
            another = bool(
                re.search(
                    rf"(?i)\b(?:another|other|second|third)\s+{token}\b",
                    scene_text,
                )
            )
            if not another:
                listed_match = False
                for listed_name in listed:
                    gender = _row_gender(
                        listed_name,
                        bible_row(state, listed_name),
                        known_characters.get(listed_name.split("@", 1)[0]),
                    )
                    stage = _character_stage(state, listed_name, scene_text)
                    if token == "girl" and gender == "female":
                        listed_match = True
                    elif token == "boy" and gender == "male":
                        listed_match = True
                    elif token in {"child", "son", "daughter"} and stage in {
                        "child",
                        "teen",
                    }:
                        listed_match = True
                    if listed_match:
                        break
                if listed_match:
                    # "the girl" is the named letter writer, not another child.
                    continue
        # The token may describe the listed character herself (mother, widow).
        if any(_family(role, token) for name, role in people if name.casefold() in listed_keys):
            continue
        if len(listed) == 1 and token in {"mother", "father", "widow"}:
            gender = _row_gender(
                listed[0],
                bible_row(state, listed[0]),
                known_characters.get(listed[0].split("@", 1)[0]),
            )
            if (token in {"mother", "widow"} and gender == "female") or (
                token == "father" and gender == "male"
            ):
                continue
        known = next(
            (
                name
                for name, role in people
                if name.casefold() not in listed_keys
                and name not in extra_names
                and _family(role, token)
            ),
            None,
        )
        if known is not None:
            if not _already_listed(known):
                extra_names.append(known)
        else:
            extra_tokens.append(token)
    return extra_names, extra_tokens


def _cjk_source(state: AgentState) -> bool:
    return source_lettering_script(state.read_text() or state.source_text) in {"cjk", "mixed"}


def _depicts_writing(spec: PagePanelSpec) -> bool:
    text = " ".join((spec.action or "", spec.setting_ref or ""))
    # "the letter writer" is a person, not a letter in the picture.
    text = re.sub(
        r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b",
        " ",
        text,
    )
    return bool(_DIEGETIC_WRITING_RE.search(text))


_COMPOSITION_STYLE_RE = re.compile(
    r"(?i)\b(?:diagonal|split(?:-screen)?|inset|splash|collage|triptych|"
    r"multi[- ]?(?:panel|scene))\b"
)
_SPLIT_ACTION_RE = re.compile(
    r"(?i)\b(?:diagonal\s+split|split[- ]screen|split\s+panel|collage|triptych|"
    r"multi[- ]?(?:panel|scene))\b"
)


def _sanitize_style_guide(text: str) -> str:
    """A single panel prompt must not advertise split/multi-scene layouts."""
    cleaned = re.sub(
        r"\([^)]*\)",
        lambda match: "" if _COMPOSITION_STYLE_RE.search(match.group(0)) else match.group(0),
        text or "",
    )
    cleaned = _COMPOSITION_STYLE_RE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.-")


def _era_wardrobe_line(state: AgentState, spec: PagePanelSpec) -> str:
    """Era and the run's own forbidden list, never a fixed wardrobe list."""
    era = (state.era or "").strip()
    forbidden = [
        item.strip() for item in (state.era_forbidden_wardrobe or []) if item and item.strip()
    ]
    if not era and not forbidden:
        return ""
    scene = f"{spec.setting_ref} {spec.action}".casefold()
    # Clothing the scene itself states may stay even when the era list bans the
    # same garment category: the source for this panel is the authority.
    forbidden = [item for item in forbidden if item.casefold() not in scene]
    parts: list[str] = []
    if era:
        parts.append(f"era: {era}")
    if forbidden:
        parts.append(
            "wardrobe not stated in this scene must stay within this era and "
            "must not add: " + ", ".join(forbidden)
        )
    elif era:
        parts.append("wardrobe not stated in this scene must stay within this era")
    return "; ".join(parts)


def panel_prompt(state: AgentState, spec: PagePanelSpec, note: str = "") -> str:
    """Style + each visual identity once + the panel's own setting/action.

    The panel's ``setting_ref`` and ``action`` are appended after the identity,
    so they win over any scene or pose left in a character card. Overlay
    lettering stays a later step; diegetic handwriting is not suppressed.
    """
    parts: list[str] = []
    style = _sanitize_style_guide(state.style_guide.strip()) or (
        "clean black ink line art, soft cel shading, flat colors, single cinematic scene"
    )
    parts.append(style)
    era_line = _era_wardrobe_line(state, spec)
    if era_line:
        parts.append(era_line)
    panel_text = f"{spec.setting_ref} {spec.action}"
    names: list[str] = []
    seen_names: set[str] = set()
    for name in spec.characters:
        key = (name or "").casefold()
        if key in seen_names:
            continue
        seen_names.add(key)
        names.append(name)
    panel_stage = _panel_stage_for_spec(spec, panel_text)
    present_frame = _panel_is_present(spec)
    present_age = _locked_present_age(state, spec) if present_frame else None
    for name in names:
        identity = _character_identity(
            state,
            name,
            panel_text,
            stage=_character_stage(state, name, panel_text, spec),
            present_frame=present_frame,
        )
        if identity:
            parts.append(identity)
    # The action may stage a known person outside the plan's character list
    # (e.g. "a servant in the background" while the plan lists only 作家).
    extra_names, extra_tokens = _action_extra_people(
        state, names, spec.action, panel_stage, spec.setting_ref
    )
    for name in extra_names:
        identity = _character_identity(
            state,
            name,
            panel_text,
            stage=_character_stage(state, name, panel_text, spec),
            present_frame=present_frame,
        )
        if identity:
            parts.append(identity)
    if extra_names or extra_tokens:
        cast_line = f"named cast in this panel: {', '.join(names) or 'none'}"
        if extra_names:
            cast_line += f"; also in the scene: {', '.join(extra_names)}"
        if extra_tokens:
            cast_line += f"; the action also stages: {', '.join(extra_tokens)}"
        cast_line += "; do not add anyone else"
        parts.append(cast_line)
    elif names:
        parts.append(f"the only people in the image are: {', '.join(names)}")
    else:
        parts.append("no people in the image; scenery only")
    if spec.setting_ref.strip():
        parts.append(spec.setting_ref.strip())
    action = _scene_action(spec)
    if action:
        action = _SPLIT_ACTION_RE.sub("single scene", action)
    if action and present_age is not None:
        # "Young" in a present-day action must not override the locked 41;
        # keep an elderly servant elsewhere in the same action.
        action = _strip_youth_words(action)
    clean_note = _filter_redraw_note(state, spec, note)
    writing = _depicts_writing(spec)
    cjk_writing = writing and _cjk_source(state)
    if cjk_writing:
        # A Chinese letter should not be filled with invented English prose.
        action = re.sub(r"(?i)\b(?:in\s+)?English\b", "", action or "")
        action = re.sub(r"(?i)\b(?:legible|readable)\b", "", action)
        action = re.sub(r"(?i)\bin\s*$", "", action)
        action = re.sub(r"\s+", " ", action).strip(" ,;.-")
    if action:
        parts.append(action)
    if present_age is not None:
        parts.append(
            f"present-day age about {present_age}; do not make the age-locked adult look younger"
        )
    if clean_note:
        parts.append(clean_note)
    if cjk_writing:
        parts.append(
            "visible handwriting is decorative and must not be readable as English "
            "sentences; use Chinese-style strokes or indecipherable marks, no English "
            "words or salutation"
        )
    inset = _is_inset_panel(spec)
    if inset:
        suffix = (
            "one continuous single scene, not a comic page divided into panels, "
            "no panel borders, no gutters, no sub-panels"
        )
    else:
        suffix = "single comic panel, one continuous scene"
    suffix += ", no speech balloons, no captions"
    if not writing:
        suffix += ", no letters"
    parts.append(suffix)
    return ". ".join(parts)


def _png_data_url(path: Path) -> str:
    with Image.open(path) as image:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


def _stated_hair_color(state: AgentState, spec: PagePanelSpec | None) -> bool:
    """True only when the cast text actually states a hair color."""
    if spec is None:
        return False
    known = {character.name: character for character in state.characters}
    texts: list[str] = []
    for name in spec.characters:
        row = bible_row(state, name)
        if row is not None:
            texts.extend(
                value
                for value in [*row.stage_hair.values(), row.hair_lock, row.face_lock]
                if not _is_placeholder_lock(value)
            )
            continue
        character = known.get(name.split("@", 1)[0]) or known.get(name)
        if character is not None:
            texts.append(character.l1_prompt)
    return bool(_HAIR_COLOR_RE.search(" ".join(texts)))


def _locked_genders(state: AgentState, spec: PagePanelSpec | None) -> set[str]:
    if spec is None:
        return set()
    genders = set()
    known = {character.name: character for character in state.characters}
    for name in spec.characters:
        row = bible_row(state, name)
        gender = _row_gender(name, row, known.get(name))
        if gender in {"male", "female"}:
            genders.add(gender)
    return genders


def _locked_present_age(state: AgentState, spec: PagePanelSpec | None) -> int | None:
    if spec is None or not _panel_is_present(spec):
        return None
    known = {character.name: character for character in state.characters}
    panel_text = f"{spec.setting_ref} {spec.action}"
    for name in spec.characters:
        if _character_stage(state, name, panel_text, spec) in {"child", "teen"}:
            # This character is a child; the adult age lock is not hers.
            continue
        age = _source_age(
            state,
            name,
            bible_row(state, name),
            known.get(name.split("@", 1)[0]) or known.get(name),
        )
        if age is not None:
            return age
    return None


def _stage_note_indicates_child(note: str, panel_text: str) -> bool:
    """A child noun in a defect sentence, not a positive "child is consistent"."""
    action_nouns = {
        match.group(0).casefold() for match in _CHILD_WORD_RE.finditer(panel_text or "")
    }
    for part in re.split(r"[.;。；\n]", note or ""):
        if not part.strip():
            continue
        stepped = bool(_STEPPED_STAGE_NOTE_RE.search(part))
        if _is_non_defect(part) and not stepped:
            continue
        note_nouns = {match.group(0).casefold() for match in _CHILD_WORD_RE.finditer(part)}
        if stepped or (note_nouns - action_nouns):
            return True
    return False


def _panel_has_young_stage(state: AgentState, spec: PagePanelSpec | None) -> bool:
    if spec is None:
        return False
    panel_text = f"{spec.setting_ref} {spec.action}"
    return any(
        _character_stage(state, name, panel_text, spec) in {"child", "teen"}
        for name in spec.characters
    )


def _panel_has_adult(state: AgentState, spec: PagePanelSpec | None) -> bool:
    if spec is None:
        return False
    panel_text = f"{spec.setting_ref} {spec.action}"
    for name in spec.characters:
        if _character_stage(state, name, panel_text, spec) not in {"child", "teen"}:
            return True
    # The action may stage an adult outside the plan's character list.
    return bool(_ADULT_NOUN_RE.search(panel_text))


def _enforce_locked_verdicts(
    review: PanelReview,
    state: AgentState,
    spec: PagePanelSpec | None,
    prompt: str = "",
) -> PanelReview:
    """A visible contradiction with this panel's own facts is a redraw."""
    forced: list[str] = []
    review_text = " ".join([review.note or "", *review.issues])
    if review.gender_consistent is False and _locked_genders(state, spec):
        forced.append("the visible gender contradicts the locked gender")
    age = _locked_present_age(state, spec)
    if review.age_consistent is False and age is not None:
        forced.append(
            "the visible age contradicts the age stated for this panel "
            "(present-day age when the panel is present)"
        )
    if (
        age is not None
        and review.age_consistent is not False
        and _YOUTH_PROMPT_RE.search(prompt or "")
    ):
        forced.append(
            "the draw prompt still describes a younger face than the age stated for this panel"
        )
    if review.stage_consistent is False:
        forced.append("a named person is drawn at the wrong stage for this panel: child/teen stage")
    if review.appearance_consistent is False:
        forced.append("the visible appearance contradicts the appearance stated for this time")
    if _panel_has_young_stage(state, spec):
        source_face = _stated_appearance(state, spec) if spec is not None else ""
        later_life_visible = bool(
            _LATER_LIFE_FACE_RE.search(prompt or "")
            or _has_unnegated_match(_LATER_LIFE_FACE_RE, review_text)
        )
        if later_life_visible and not _LATER_LIFE_FACE_RE.search(source_face):
            forced.append("a child/teen stage is drawn with a later-life face")
            review.stage_consistent = False
    if review.stage_consistent is not False and _panel_has_adult(state, spec):
        panel_text = f"{spec.setting_ref} {spec.action}" if spec is not None else ""
        if _stage_note_indicates_child(review_text, panel_text):
            forced.append("a named adult is drawn at a child/teen stage")
            review.stage_consistent = False
    if review.missing_named is True:
        forced.append("a named character in the panel spec is missing or replaced")
    if spec is not None:
        note_lower = review_text.casefold()
        missing_named = []
        for name in spec.characters:
            base_name = re.sub(r"[（(].*?[)）]", "", name)
            base_name = base_name.split("@", 1)[0].casefold()
            at = note_lower.find(base_name)
            if at < 0:
                continue
            window = note_lower[max(0, at - 120) : at + len(base_name) + 160]
            if _has_unnegated_match(_MISSING_NAMED_NOTE_RE, window):
                missing_named.append(name)
        if missing_named:
            forced.append("a named character is missing or replaced: " + ", ".join(missing_named))
    if review.extra_person is True or _has_unnegated_match(_EXTRA_PERSON_NOTE_RE, review_text):
        forced.append("the image adds a person outside the planned cast")
        review.extra_person = True
    if (
        (
            review.latin_handwriting is True
            or _has_unnegated_match(_LATIN_HANDWRITING_NOTE_RE, review_text)
        )
        and _cjk_source(state)
        and spec is not None
        and _depicts_writing(spec)
    ):
        forced.append("the Chinese letter is drawn with Latin cursive handwriting")
        review.latin_handwriting = True
    if not forced:
        return review
    review.consistent = False
    review.redraw = True
    if age is not None and any("age" in issue.casefold() for issue in forced):
        review.age_consistent = False
    existing = {issue.casefold() for issue in review.issues}
    for issue in forced:
        if issue.casefold() not in existing:
            review.issues.append(issue)
    return review


def _is_hair_complaint(text: str) -> bool:
    """A complaint only about hair the cast text does not state."""
    if not _HAIR_MENTION_RE.search(text or ""):
        return False
    if _REAL_DEFECT_RE.search(text or ""):
        return False
    return bool(_HAIR_DEFECT_RE.search(text or ""))


def _is_non_defect(text: str) -> bool:
    """A positive/neutral reviewer sentence, not a defect."""
    return bool(_NON_DEFECT_RE.search(text or "")) and not _REAL_DEFECT_RE.search(text or "")


def _note_is_only_hair(note: str) -> bool:
    parts = [part.strip() for part in re.split(r"[.;。；\n]", note or "") if part.strip()]
    if not parts:
        return False
    hair = any(_is_hair_complaint(part) for part in parts)
    real = any(_REAL_DEFECT_RE.search(part) for part in parts)
    return hair and not real


def _without_unstated_hair_redraw(
    review: PanelReview,
    state: AgentState,
    spec: PagePanelSpec | None,
) -> PanelReview:
    """Drop hair-only and non-defect complaints before deciding a redraw."""
    if not review.redraw or spec is None or _stated_hair_color(state, spec):
        return review
    remaining: list[str] = []
    dropped_hair = False
    for issue in review.issues:
        if _is_hair_complaint(issue):
            dropped_hair = True
            continue
        if _is_non_defect(issue):
            continue
        remaining.append(issue)
    if dropped_hair or (review.issues and not remaining):
        review.issues = remaining
    note_hair = _note_is_only_hair(review.note)
    note_has_real_defect = bool(_REAL_DEFECT_RE.search(review.note or "")) and not note_hair
    if note_has_real_defect:
        return review
    note_non_defect = _is_non_defect(review.note)
    if not (dropped_hair or note_hair or note_non_defect or (review.issues and not remaining)):
        return review
    if remaining:
        return review
    review.redraw = False
    review.consistent = True
    note = review.note.strip()
    reason = (
        "unstated hair color is not a defect"
        if dropped_hair or note_hair
        else "non-defect review text is not a redraw reason"
    )
    review.note = f"{note}. {reason}" if note else reason
    return review


def _source_age(
    state: AgentState,
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
) -> int | None:
    """The source-stated present age for this character, if any.

    A stored face lock or extracted card is not evidence for the panel's own
    time: it may describe a younger remembered look or a later scene. Only a
    numeric age the source states for this person in a present-scene sentence
    becomes a present-age lock.
    """
    role = (row.role if row is not None else "") or (
        character.role if character is not None else ""
    )
    identity_name = row.name if row is not None else name
    alias_blob = " ".join(row.aliases) if row is not None else ""
    role_for_age = " ".join(part for part in (role, alias_blob) if part.strip())
    return stated_present_age(
        state.read_text() or state.source_text,
        name=identity_name,
        role=role_for_age,
    )


def _stated_appearance(
    state: AgentState,
    spec: PagePanelSpec | None,
    extra_names: list[str] | None = None,
) -> str:
    """Only appearance facts the cast text states; unspecified hair stays open."""
    names = list(spec.characters) if spec is not None else []
    for name in extra_names or []:
        if name not in names:
            names.append(name)
    panel_text = f"{spec.setting_ref} {spec.action}" if spec is not None else ""
    present_frame = _panel_is_present(spec)
    action_clothing = bool(_OUTFIT_WORD_RE.search(panel_text))
    known = {character.name: character for character in state.characters}
    lines: list[str] = []
    for name in names:
        base_name = (name or "").split("@", 1)[0]
        row = bible_row(state, name)
        character = known.get(base_name) or known.get(name)
        char_stage = _character_stage(state, name, panel_text, spec) if spec is not None else ""
        young_stage = char_stage in {"child", "teen"}
        if row is not None:
            facts: list[str] = []
            gender = _row_gender(name, row, character)
            if gender in {"male", "female"}:
                facts.append(f"gender: {gender} (locked)")
            if char_stage:
                facts.append(f"stage: {char_stage}")
            hair_text = _row_stage_lock(row, row.stage_hair, char_stage, row.hair_lock)
            face_source = _strip_style_from_face(_stage_face(row, char_stage), state.style_guide)
            age = (
                None
                if young_stage or not present_frame
                else _source_age(state, name, row, character)
            )
            if young_stage:
                face_source = strip_age_phrases(face_source)
            elif age is not None:
                # The present-age lock owns the age look; the canon's "young"
                # belongs to the flashback, not to this panel.
                face_source = apply_stated_age_to_face_lock(face_source, age)
            else:
                face_source = strip_age_expressions(face_source)
            if hair_text or (young_stage and row.hair_lock.strip()):
                face_source = _without_hair_phrase(face_source)
            face = _identity_text(face_source, keep_outfit=False)
            if young_stage:
                face = _young_face(face)
            if face:
                facts.append(f"face: {face}")
            if hair_text:
                if age is not None:
                    hair_text = strip_age_phrases(hair_text)
                elif not present_frame:
                    hair_text = strip_age_expressions(hair_text)
            facts.append(f"hair: {hair_text or 'not stated (do not infer a color)'}")
            if not action_clothing:
                outfit_text = _row_stage_lock(row, row.stage_outfits, char_stage, row.outfit_lock)
                outfit_text = _filter_forbidden_outfit(state, outfit_text, panel_text)
                outfit = _identity_text(outfit_text, keep_outfit=True)
                if outfit:
                    facts.append(f"outfit: {outfit}")
            if age is not None:
                facts.append(f"age: about {age} (present-day)")
            lines.append(f"- {name}: " + "; ".join(facts))
            continue
        if character is not None and character.l1_prompt.strip():
            facts = []
            gender = infer_gender(
                name=character.name,
                role=character.role,
                face_lock=character.l1_prompt,
            )
            if gender in {"male", "female"}:
                facts.append(f"gender: {gender} (stated)")
            if char_stage:
                facts.append(f"stage: {char_stage}")
            age = (
                None
                if young_stage or not present_frame
                else _source_age(state, name, None, character)
            )
            card_text = _strip_style_from_face(character.l1_prompt, state.style_guide)
            if young_stage:
                body_text = strip_age_phrases(card_text)
            elif age is not None:
                body_text = apply_stated_age_to_face_lock(card_text, age)
            else:
                body_text = strip_age_expressions(card_text)
            body = _identity_text(
                body_text,
                keep_outfit=not young_stage and not action_clothing,
            )
            if young_stage:
                body = _young_face(body)
            if body:
                facts.append(body)
            if age is not None:
                facts.append(f"age: about {age} (present-day)")
            lines.append(
                f"- {name}: " + "; ".join(facts) if facts else f"- {name}: no appearance text"
            )
        else:
            lines.append(f"- {name}: no appearance text")
    return "\n".join(lines) if lines else "- (no named character in the panel spec)"


async def _review_image(chat, state: AgentState, art: PanelArt) -> PanelReview:
    found = _find_spec(state, art.panel_id)
    spec = found[1] if found else None
    action = spec.action if spec is not None else ""
    setting = spec.setting_ref if spec is not None else ""
    names = list(spec.characters) if spec is not None else []
    review_stage = _panel_stage_for_spec(spec, f"{setting} {action}")
    extra_names, extra_tokens = _action_extra_people(state, names, action, review_stage, setting)
    appearance = _stated_appearance(state, spec, extra_names)
    script = source_lettering_script(state.read_text() or state.source_text)
    characters_line = ", ".join([*names, *extra_names]) or "(none)"
    if extra_tokens:
        characters_line += "; the action also stages: " + ", ".join(extra_tokens)
    messages = [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Panel: {art.panel_id}\n"
                        f"Timeline: "
                        f"{(spec.timeline or 'present') if spec is not None else 'present'}\n"
                        f"Action: {action or '(none)'}\n"
                        f"Setting: {setting or '(none)'}\n"
                        f"Characters: {characters_line}\n"
                        f"Source script: {script}\n"
                        f"Stated appearance:\n{appearance}\n"
                        f"Draw prompt: {art.prompt}"
                    ),
                },
                {"type": "image_url", "image_url": {"url": _png_data_url(Path(art.path))}},
            ],
        },
    ]
    raw = await chat.chat_function_call(messages, [REVIEW_TOOL], REVIEW_CHOICE)
    return PanelReview.model_validate(raw)


async def _draw(state: AgentState, image, spec: PagePanelSpec, art: PanelArt, note: str) -> str:
    if state.remaining_images() <= 0:
        return "image budget is spent; export the panels already drawn, or finish"
    prompt = panel_prompt(state, spec, note)
    size = panel_size()
    try:
        charge_image(state)
    except Exception as exc:  # noqa: BLE001 — a refusal is an observation
        return str(exc)
    try:
        image_intent(
            Path(state.out_dir), stage="render", key=spec.panel_id, prompt=prompt, size=size
        )
    except OSError:
        pass
    started = time.monotonic()
    try:
        output = await image.generate_single_image(prompt, size=size)
    except Exception as exc:  # noqa: BLE001 — the director must see a failed draw
        try:
            image_failure(Path(state.out_dir), stage="render", key=spec.panel_id, error=exc)
        except OSError:
            pass
        return f"render failed: {type(exc).__name__}: {exc}"
    try:
        image_result(
            Path(state.out_dir),
            stage="render",
            key=spec.panel_id,
            duration_ms=round((time.monotonic() - started) * 1000),
            status="ok",
        )
    except OSError:
        pass
    directory = Path(state.out_dir) / "agent_panels"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{spec.panel_id}.png"
    output.save(str(path))
    art.prompt = prompt
    art.path = str(path)
    art.consistent = None
    art.redraw_requested = False
    art.issues = []
    art.review_note = ""
    # A new draw invalidates any letters composed for that page.
    state.lettering = [entry for entry in state.lettering if entry.page_id != art.page_id]
    detail = f"drew {spec.panel_id} ({state.remaining_images()} image calls left)"
    try:
        AgentArtifacts(state).record_panel(art, prompt=prompt, size=size)
    except Exception as exc:  # noqa: BLE001 — evidence must not drop a drawn panel
        detail += f"; artifact not recorded: {type(exc).__name__}"
    return detail


def _read_chapter(state: AgentState, index: int) -> str:
    chapter = state.chapter(index)
    if chapter is None:
        last = len(state.chapters) - 1
        return f"no chapter {index}; valid indexes are 0..{last}"
    if chapter.read:
        return f"chapter {index} was already read ({chapter.chars} chars)"
    from core.comic.segmentation import source_units

    units = source_units(state.source_text)
    if index >= len(units):
        return f"no chapter {index}"
    chapter.text = units[index].text
    chapter.read = True
    chapter.chars = len(chapter.text)
    excerpt = chapter.text.strip()[:EXCERPT_CHARS]
    heading = f"{chapter.heading}: " if chapter.heading else ""
    return f"read chapter {index}. {heading}{excerpt}"


def _merge_cast(state: AgentState, elements: StoryElements) -> None:
    by_name = {character.name: character for character in state.characters}
    for character in elements.characters:
        by_name[character.name] = character
    state.characters = list(by_name.values())
    by_setting = {setting.name: setting for setting in state.settings}
    for setting in elements.settings:
        by_setting[setting.name] = setting
    state.settings = list(by_setting.values())
    if elements.style_guide.strip():
        state.style_guide = elements.style_guide.strip()
    names = [character.name for character in state.characters]
    state.alias_candidates = merge_alias_candidates(
        state.alias_candidates, find_alias_candidates(names)
    )
    refresh_gates(state)


async def _extract_cast(state: AgentState, chat) -> str:
    text = state.read_text()
    if not text.strip():
        return "read a chapter before extracting the cast"
    elements = await extract_story_elements(text, chat=chat)
    _merge_cast(state, elements)
    names = ", ".join(character.name for character in state.characters) or "none"
    pending = len(state.pending_alias_candidates())
    extra = f"; {pending} alias pair(s) need resolve_alias" if pending else ""
    return f"cast: {names}{extra}"


def _is_literary_character(name: str, role: str) -> bool:
    own_role = strip_possessive_mentions(role)
    blob = f"{name or ''} {own_role}".casefold()
    return any(marker in blob for marker in ("小说家", "作家", "novelist", "author"))


def _derive_bible_rows(
    state: AgentState,
    *,
    aliases: dict[str, list[str]] | None = None,
    source: Literal["reconcile", "derived"] = "derived",
) -> None:
    """Build one identity row per extracted character, preserving old locks.

    A ``face_lock`` that already exists is never silently replaced: redrawing a
    face is a human decision, not a side effect of re-running the bible stage.
    """
    aliases = aliases or {}
    rows: dict[str, BibleCharacter] = {}
    # Bible construction normally runs after read_chapter; the source fallback
    # keeps age locking useful for a checkpoint built from a preloaded state.
    source_text = state.read_text() or state.source_text
    literary = [
        character.name
        for character in state.characters
        if _is_literary_character(character.name, character.role)
    ]
    # Prose often states the novelist's birthday with a pronoun ("今天是他的
    # 生日。'四十一岁了'") and never repeats the cast name. When there is one
    # literary protagonist, that present age belongs to them; a servant or
    # child never inherits it.
    fallback_age = present_age_from_text(source_text) if len(literary) == 1 else None
    for character in state.characters:
        l1 = character.l1_prompt.strip()
        gender = infer_gender(name=character.name, role=character.role, face_lock=l1)
        function = infer_narrative_function(name=character.name, role=character.role)
        face = normalize_face_lock(l1) or l1
        face = _strip_style_from_face(face, state.style_guide)
        # A numeric age stated in the present scene outranks a younger memory
        # or an extracted "early 20s" card.
        present_age = stated_present_age(source_text, name=character.name, role=character.role)
        if present_age is None and literary == [character.name]:
            present_age = fallback_age
        if present_age is not None:
            face = apply_stated_age_to_face_lock(face, present_age)
        canon = CharacterCanon(
            canonical_name=character.name,
            face_lock=face,
            role=character.role,
            gender=gender,
            narrative_function=function,
        )
        row = BibleCharacter(
            name=character.name,
            identity_line=format_identity_line(character.name, canon),
            face_lock=face,
            outfit_lock=deterministic_outfit_lock(character.name, gender),
            role=character.role,
            gender=gender,
            narrative_function=function,
            aliases=list(aliases.get(character.name, [])),
            source=source,
        )
        previous = state.bible.get(character.name)
        if previous is not None:
            previous_age = _age_from_text(previous.face_lock)
            if present_age is None:
                # Do not keep an unsourced numeric age (the old inherited 41
                # on a neighbour/servant); keep non-numeric richer face text.
                if previous_age is None:
                    row.face_lock = (
                        _strip_style_from_face(previous.face_lock, state.style_guide)
                        or row.face_lock
                    )
                else:
                    row.face_lock = strip_age_expressions(row.face_lock)
            elif previous_age == present_age:
                # Keep richer existing face text but clean younger age wording.
                row.face_lock = apply_stated_age_to_face_lock(
                    _strip_style_from_face(previous.face_lock, state.style_guide),
                    present_age,
                )
            # else: the source states a different present age; use the new
            # source-backed lock rather than the older card.
            row.outfit_lock = previous.outfit_lock or row.outfit_lock
            row.hair_lock = previous.hair_lock
            if present_age is not None:
                row.hair_lock = strip_age_phrases(row.hair_lock)
            if previous.narrative_function in _NARRATIVE_FUNCTIONS and row.narrative_function in {
                "extra",
                "protagonist",
            }:
                row.narrative_function = previous.narrative_function
            row.stage_outfits = {
                key: value
                for key, value in {**previous.stage_outfits, **row.stage_outfits}.items()
                if not _is_placeholder_lock(value)
            }
            row.stage_hair = {
                key: value
                for key, value in {**previous.stage_hair, **row.stage_hair}.items()
                if not _is_placeholder_lock(value)
            }
            row.stage_faces = {
                **previous.stage_faces,
                **row.stage_faces,
            }
            if present_age is not None:
                for stage_key in ("default", "adult", "elder"):
                    if stage_key not in row.stage_hair:
                        continue
                    cleaned_hair = strip_age_phrases(row.stage_hair[stage_key])
                    if cleaned_hair.strip():
                        row.stage_hair[stage_key] = cleaned_hair
                    else:
                        row.stage_hair.pop(stage_key, None)
            row.aliases = list(dict.fromkeys([*previous.aliases, *row.aliases]))
        # If the source states no hair for this stage, leave it unstated.
        rows[character.name] = row
    state.bible = rows
    prune_blocked_aliases(state)


def _stage_face_from_canon(stage) -> str:
    """Source-described face details for one reconciled stage, if any."""
    appearance = getattr(stage, "appearance", None)
    if appearance is None:
        return ""
    parts = [
        (getattr(appearance, field, "") or "").strip()
        for field in ("distinguishing", "body_type", "eyewear")
    ]
    text = ", ".join(part for part in parts if part)
    return text.strip(" ,;")


def _apply_recon_stages(state: AgentState, canons) -> None:
    """Copy reconciled stage outfits/hair and narrative functions into rows."""
    prune_blocked_aliases(state)
    for canon in canons or ():
        name = (canon.canonical_name or "").strip()
        row = bible_row(state, name) if name else None
        if row is None:
            for alias in canon.aliases:
                row = bible_row(state, alias)
                if row is not None:
                    break
        if row is None and name:
            row = BibleCharacter(
                name=name,
                face_lock=canon.face_lock,
                role=canon.role,
                gender=canon.gender,
                narrative_function=canon.narrative_function,
                aliases=list(canon.aliases),
                source="reconcile",
            )
            state.bible[name] = row
            if not any(
                character.name.casefold() == name.casefold() for character in state.characters
            ):
                state.characters.append(
                    CharacterAsset(name=name, role=canon.role, l1_prompt=canon.face_lock)
                )
        if row is None:
            continue
        for alias in (canon.canonical_name, *canon.aliases):
            cleaned_alias = (alias or "").strip()
            if (
                cleaned_alias
                and cleaned_alias not in row.aliases
                and (
                    normalize_name(cleaned_alias) == normalize_name(row.name)
                    or not alias_is_blocked(state, cleaned_alias, row)
                )
            ):
                row.aliases.append(cleaned_alias)
        if row.gender not in {"male", "female"} and canon.gender in {"male", "female"}:
            row.gender = canon.gender
        if not row.role.strip() and canon.role.strip():
            row.role = canon.role
        if canon.narrative_function.strip() and canon.narrative_function in _NARRATIVE_FUNCTIONS:
            row.narrative_function = canon.narrative_function.strip().lower()
        stage_outfits = {
            (stage.stage or "default").strip().lower(): stage.outfit_lock.strip()
            for stage in canon.stages
            if stage.outfit_lock.strip() and not _is_placeholder_lock(stage.outfit_lock)
        }
        stage_hair = {
            (stage.stage or "default").strip().lower(): stage.hair_lock.strip()
            for stage in canon.stages
            if stage.hair_lock.strip() and not _is_placeholder_lock(stage.hair_lock)
        }
        stage_faces = {
            (stage.stage or "default").strip().lower(): _stage_face_from_canon(stage)
            for stage in canon.stages
            if _stage_face_from_canon(stage)
        }
        if stage_outfits:
            row.stage_outfits.update(stage_outfits)
            chosen = stage_outfits.get("adult") or stage_outfits.get("default")
            if chosen:
                row.outfit_lock = chosen
        if stage_hair and _age_from_text(row.face_lock) is not None:
            stage_hair = {key: strip_age_phrases(value) for key, value in stage_hair.items()}
            stage_hair = {
                key: value for key, value in stage_hair.items() if not _is_placeholder_lock(value)
            }
        if stage_hair:
            row.stage_hair.update(stage_hair)
            chosen_hair = stage_hair.get("adult") or stage_hair.get("default")
            if chosen_hair:
                row.hair_lock = chosen_hair
        if stage_faces:
            row.stage_faces.update(stage_faces)
        if _age_from_text(row.face_lock) is not None:
            row.hair_lock = strip_age_phrases(row.hair_lock)


async def _build_bible(state: AgentState, chat) -> str:
    text = state.read_text()
    if not state.characters:
        return "extract the cast before building the bible"
    if not text.strip():
        return "read a chapter before building the bible"
    state_characters = {character.name: character for character in state.characters}
    try:
        recon = await reconcile_visual_bible(
            text,
            state_characters,
            None,
            preferred_style=state.style_guide,
            chat=chat,
        )
    except Exception as exc:  # noqa: BLE001 — the director must see a failed stage
        return f"bible stage failed: {type(exc).__name__}: {exc}"

    auto_merged: list[str] = []
    for merge in recon.merges:
        if merge.confidence != "high":
            continue
        if apply_merge(state, merge.alias, merge.canonical):
            state.alias_decisions.append(
                _alias_decision(merge.alias, merge.canonical, "merge", merge.reason)
            )
            auto_merged.append(f"{merge.alias}->{merge.canonical}")
    if recon.era.strip():
        state.era = recon.era.strip()
    if recon.era_forbidden_wardrobe:
        state.era_forbidden_wardrobe = list(recon.era_forbidden_wardrobe)
    if recon.style_guide.strip():
        state.style_guide = recon.style_guide.strip()

    # A low-confidence merge is a question, not an alias. Never copy it onto
    # the canonical row; resolve_alias/keep will keep the names separate.
    _derive_bible_rows(state, source="reconcile")
    _apply_recon_stages(state, recon.canons)

    pending = [
        f"{merge.alias}/{merge.canonical}" for merge in recon.merges if merge.confidence != "high"
    ]
    if pending:
        state.alias_candidates = merge_alias_candidates(
            state.alias_candidates,
            [
                _low_confidence_candidate(merge)
                for merge in recon.merges
                if merge.confidence != "high"
            ],
        )
    prune_blocked_aliases(state)
    refresh_gates(state)
    AgentArtifacts(state).record_plan("bible", recon.model_dump(mode="json"))
    rows = len(state.bible)
    detail = f"bible: {rows} row(s)"
    if state.era:
        detail += f", era {state.era}"
    if auto_merged:
        detail += f"; merged {', '.join(auto_merged)}"
    if pending:
        detail += f"; resolve_alias needed for {', '.join(pending)}"
    return detail


def _alias_decision(alias: str, canonical: str, decision: str, reason: str) -> AliasDecision:
    return AliasDecision(
        alias=alias,
        canonical=canonical,
        decision=decision,  # type: ignore[arg-type]
        reason=reason,
        at=now_iso(),
    )


def _low_confidence_candidate(merge) -> AliasCandidate:
    return AliasCandidate(
        alias=merge.alias,
        canonical=merge.canonical,
        reason=merge.reason or "the bible stage suggested this merge with low confidence",
        confidence="low",
    )


async def _plan_pages(state: AgentState, chat) -> str:
    if not state.characters and not state.settings:
        return "extract the cast before planning pages"
    text = state.read_text()
    if not text.strip():
        return "read a chapter before planning pages"
    pages = await plan_comic_pages(
        text,
        _elements(state),
        chat=chat,
        lettering=True,
        panel_budget=PANEL_BUDGET,
        enforce_budget=True,
        extra_user_note=state.knowledge_notes,
    )
    if not pages.pages or not any(page.panels for page in pages.pages):
        return "planner returned no panels"
    _keep_existing_plans(state, pages)
    _normalize_plan_captions(pages, text)
    _sanitize_plan_lettering_notes(pages)
    AgentArtifacts(state).record_plan("page_plan", pages.model_dump(mode="json"))
    ids = [spec.panel_id for page in pages.pages for spec in page.panels]
    plan = "planned panels: " + ", ".join(ids)
    if state.knowledge_refs:
        titles = ", ".join(ref.title for ref in state.knowledge_refs)
        plan += f" (scene knowledge injected: {titles})"
    return plan


def _keep_existing_plans(state: AgentState, pages: ComicPagePlanSet) -> None:
    """Keep the art already drawn for panels that survived the new plan."""
    known = {spec.panel_id for page in pages.pages for spec in page.panels}
    state.pages = pages
    state.panels = [art for art in state.panels if art.panel_id in known]
    # A new plan re-stages the page, so any earlier lettered projection is stale.
    state.lettering = []
    state.structure = None


async def _render(state: AgentState, image, panel_id: str, note: str, *, redraw: bool) -> str:
    if not panel_id:
        panel_id = _pending_panel_id(state) if not redraw else ""
    if not panel_id:
        return "pass a panel_id" if redraw else "nothing left to draw"
    found = _find_spec(state, panel_id)
    if found is None:
        return f"unknown panel {panel_id}"
    page, spec = found
    art = state.panel(panel_id)
    if art is None:
        if redraw:
            return f"{panel_id} has not been drawn yet"
        art = PanelArt(panel_id=panel_id, page_id=page.page_id)
        state.panels.append(art)
    if redraw:
        if not art.path:
            return f"{panel_id} has not been drawn yet"
        if art.redraws >= state.max_redraws:
            return f"{panel_id} already used {state.max_redraws} redraws"
        if not art.redraw_requested and not note.strip():
            return f"{panel_id} was not flagged for redraw; pass note to explain why"
        pending = _pending_other_panel_ids(state, panel_id)
        if art.redraws >= 1 and pending:
            shown = ", ".join(pending[:3])
            return (
                f"{panel_id} already has a redraw; finish or review the other planned "
                f"panel(s) before another redraw ({shown}). Next: "
                f"{_redraw_hint(state, [panel_id])}. Do not spend the image "
                "budget on one panel while other panels are unreviewed"
            )
    elif art.path:
        return f"{panel_id} is already drawn; review it or redraw it"
    message = await _draw(state, image, spec, art, note)
    if redraw and message.startswith("drew "):
        art.redraws += 1
        message += "; it is unreviewed until review_panel runs on it"
    return message


async def _review(state: AgentState, chat, panel_id: str) -> str:
    if not panel_id:
        panel_id = _unreviewed_panel_id(state)
    art = state.panel(panel_id) if panel_id else None
    if art is None or not art.path:
        return "draw a panel before reviewing it"
    try:
        review = await _review_image(chat, state, art)
    except Exception as exc:  # noqa: BLE001 — a failed look must not kill the run
        art.consistent = False
        art.redraw_requested = False
        art.review_note = f"review failed: {type(exc).__name__}"
        return art.review_note
    found = _find_spec(state, art.panel_id)
    spec = found[1] if found else None
    review = _enforce_locked_verdicts(review, state, spec, art.prompt)
    review = _without_unstated_hair_redraw(review, state, spec)
    art.consistent = review.consistent
    art.redraw_requested = review.redraw
    art.issues = list(review.issues)
    art.review_note = review.note
    refresh_gates(state)
    flag = "redraw" if review.redraw else "keep"
    issues = "; ".join(review.issues)
    detail = f" ({issues})" if issues else ""
    return f"{art.panel_id}: {flag}{detail}. {review.note}".strip()


def _resolve_alias(state: AgentState, decision: Decision) -> str:
    if not decision.alias.strip() or not decision.canonical.strip():
        return "resolve_alias needs alias and canonical"
    result = resolve_alias(
        state,
        alias=decision.alias.strip(),
        canonical=decision.canonical.strip(),
        decision=decision.alias_decision.strip().lower(),
        reason=decision.note.strip(),
    )
    if result.startswith(("merged ", "kept ")):
        try:
            append_intervention(
                state.out_dir,
                "alias_resolve",
                source="agent",
                actor="director",
                alias=decision.alias.strip(),
                canonical=decision.canonical.strip(),
                decision=decision.alias_decision.strip().lower(),
                reason=decision.note.strip(),
            )
        except OSError:
            pass
    return result


_LAYOUT_NOTE_RE = re.compile(
    r"(?i)\b(?:diagonal|split(?:-screen)?|collage|splash|multi[- ]panel|multi[- ]scene)\b"
)


def _sanitize_plan_lettering_notes(pages) -> None:
    """Remove layout words from lettering notes without changing captions."""
    for page in getattr(pages, "pages", ()):
        for spec in page.panels:
            note = getattr(spec, "lettering_notes", "")
            if not note:
                continue
            cleaned = _LAYOUT_NOTE_RE.sub("", note)
            cleaned = re.sub(r"\s+", " ", cleaned)
            cleaned = re.sub(r"\s+([.,;])", r"\1", cleaned)
            spec.lettering_notes = cleaned.strip(" ,;-")


def _normalize_plan_captions(pages, source: str) -> None:
    """A plan caption must be a source span, not an invented paraphrase."""
    for page in getattr(pages, "pages", ()):
        for spec in page.panels:
            caption = getattr(spec, "caption", None)
            if not isinstance(caption, str) or not caption.strip():
                continue
            spec.caption = normalize_lettering_to_source(caption, source, kind="caption")
        by_id = {spec.panel_id: spec for spec in page.panels}
        page.lettering_boxes = [
            box
            for box in page.lettering_boxes
            if (spec := by_id.get(box.panel_id)) is not None and getattr(spec, box.kind, None)
        ]


def _normalize_page_lettering(page, source: str) -> bool:
    """Make stored plan text and drawn lettering the same source span."""
    changed = False
    for spec in page.panels:
        for kind in ("caption", "dialogue", "sfx"):
            current = getattr(spec, kind, None)
            if not isinstance(current, str) or not current.strip():
                if current is not None:
                    setattr(spec, kind, None)
                    changed = True
                continue
            normalized = normalize_lettering_to_source(current, source, kind=kind)
            if normalized != current:
                setattr(spec, kind, normalized)
                changed = True
    by_id = {spec.panel_id: spec for spec in page.panels}
    kept_boxes = []
    for box in page.lettering_boxes:
        spec = by_id.get(box.panel_id)
        if spec is None or getattr(spec, box.kind, None):
            kept_boxes.append(box)
    if len(kept_boxes) != len(page.lettering_boxes):
        page.lettering_boxes = kept_boxes
        changed = True
    return changed


def _source_span_ok(text: str, source: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if retain_source_lettering(cleaned, source) is not None:
        return True
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", cleaned))
    compact_source = re.sub(r"\s+", "", unicodedata.normalize("NFKC", source))
    return bool(compact) and compact in compact_source


def _lettering_texts(spec: PagePanelSpec) -> list[str]:
    return [
        text.strip()
        for text in (spec.caption, spec.dialogue, spec.sfx)
        if isinstance(text, str) and text.strip()
    ]


def _letter_pages(state: AgentState) -> str:
    if state.pages is None:
        return "plan pages before lettering"
    pending_redraw = _pending_redraws(state)
    if pending_redraw:
        return (
            "cannot letter: "
            + ", ".join(pending_redraw)
            + " still marked for redraw; "
            + _redraw_hint(state, pending_redraw)
        )
    source = state.read_text() or state.source_text
    if not source.strip():
        return "read a chapter before lettering"
    _sanitize_plan_lettering_notes(state.pages)
    page_dir = Path(state.out_dir) / "agent_pages"
    page_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    boxes = 0
    valid = 0
    issues: list[str] = []
    state.lettering = []
    for index, page in enumerate(state.pages.pages, start=1):
        _normalize_page_lettering(page, source)
        images: list[Image.Image] = []
        missing = False
        try:
            for spec in page.panels:
                art = state.panel(spec.panel_id)
                if art is None or not art.path or not Path(art.path).is_file():
                    missing = True
                    break
                images.append(Image.open(art.path).convert("RGB"))
            if missing or not images:
                continue
            blank_path = page_dir / f"page_{index:02d}.png"
            lettered_path = page_dir / f"lettered_{index:02d}.png"
            compose_page_panels(
                page,
                images,
                blank_path,
                lettered_path,
                lettering=True,
            )
            page_boxes = 0
            page_valid = 0
            page_issues: list[str] = []
            for spec in page.panels:
                for text in _lettering_texts(spec):
                    page_boxes += 1
                    if _source_span_ok(text, source):
                        page_valid += 1
                    else:
                        page_issues.append(f"{spec.panel_id}: not a source span: {text[:40]}")
            try:
                AgentArtifacts(state).record_page(lettered_path, page_id=page.page_id)
            except Exception:  # noqa: BLE001 — a missing CAS record is not a failed page
                pass
            state.lettering.append(
                PageLettering(
                    page_id=page.page_id,
                    boxes=page_boxes,
                    valid_spans=page_valid,
                    invalid_spans=page_boxes - page_valid,
                    blank_path=str(blank_path),
                    lettered_path=str(lettered_path),
                    issues=page_issues,
                )
            )
            boxes += page_boxes
            valid += page_valid
            issues.extend(page_issues)
            written += 1
        finally:
            for image in images:
                image.close()
    AgentArtifacts(state).record_plan("page_plan", state.pages.model_dump(mode="json"))
    if written == 0:
        return "no page has every panel drawn; draw the missing panels before lettering"
    detail = f"lettered {written} page(s): {valid}/{boxes} lettering text(s) are source spans"
    if issues:
        detail += f"; first issue: {issues[0]}"
    refresh_gates(state)
    return detail


def _planned_ids(state: AgentState) -> tuple[int, int, int]:
    planned = len(state.planned_panel_ids())
    rendered = len(state.rendered_panel_ids())
    reviewed = len(state.reviewed_panel_ids())
    return planned, rendered, reviewed


def _check_structure(state: AgentState) -> str:
    planned, rendered, reviewed = _planned_ids(state)
    checks: list[StructureCheck] = []
    checks.append(
        _check(
            "pages_planned",
            "pass" if planned else "fail",
            f"{planned} panel(s) planned" if planned else "no page has been planned",
        )
    )
    if planned:
        checks.append(
            _check(
                "panels_drawn",
                "pass" if rendered == planned else "fail",
                f"{rendered}/{planned} planned panel(s) drawn",
            )
        )
    else:
        checks.append(_check("panels_drawn", "absent", "no plan"))
    checks.append(
        _check(
            "panels_reviewed",
            (
                "pass"
                if rendered and reviewed == rendered
                else ("fail" if state.gates.require_review else "warn")
            ),
            f"{reviewed}/{rendered} drawn panel(s) reviewed",
        )
    )
    boxes = sum(entry.boxes for entry in state.lettering)
    valid = sum(entry.valid_spans for entry in state.lettering)
    if not state.lettering:
        checks.append(_check("lettering_fidelity", "absent", "letter_pages has not run"))
    else:
        status = "pass" if boxes and valid == boxes else "fail"
        checks.append(
            _check("lettering_fidelity", status, f"{valid}/{boxes} lettering span(s) faithful")
        )
    checks.append(
        _check(
            "alias_gate",
            "pass" if not state.pending_alias_candidates() else "fail",
            f"{len(state.pending_alias_candidates())} alias pair(s) pending",
        )
    )
    checks.append(
        _check(
            "exported",
            "pass" if state.export_path else "warn",
            state.export_path or "not exported yet",
        )
    )
    ok = all(check.status != "fail" for check in checks)
    state.structure = StructureEvidence(ok=ok, checks=checks, checked_at=now_iso())
    refresh_gates(state)
    failing = [check.name for check in checks if check.status == "fail"]
    passing = len([check for check in checks if check.status == "pass"])
    if failing:
        return f"structure: not ok ({passing}/{len(checks)} pass); failing: {', '.join(failing)}"
    return f"structure: ok ({passing}/{len(checks)} pass)"


def _check(name: str, status: str, detail: str) -> StructureCheck:
    return StructureCheck(name=name, status=status, detail=detail)  # type: ignore[arg-type]


def _knowledge_genre() -> str:
    try:
        from core.config import genre as config_genre

        return config_genre()
    except Exception:  # noqa: BLE001 — an unknown genre must not block retrieval
        return "general"


def _knowledge_query(state: AgentState) -> str:
    if state.pages is not None:
        actions = " ".join(
            spec.action for page in state.pages.pages for spec in page.panels if spec.action
        )
        if actions.strip():
            return actions
    return state.read_text()[:2000]


def _knowledge_round_digest(hits) -> str:
    digest = hashlib.sha256()
    for hit in hits:
        digest.update(f"{hit.doc.id}:{_digest_text(hit.doc)}".encode())
    return "sha256:" + digest.hexdigest() if hits else ""


def _digest_text(doc) -> str:
    return "sha256:" + hashlib.sha256(getattr(doc, "text", "").encode("utf-8")).hexdigest()


def _retrieve_knowledge(state: AgentState, decision: Decision) -> str:
    """Run the bounded agentic retrieval controller and record every round."""
    query = decision.knowledge_query.strip() or _knowledge_query(state)
    if not query.strip():
        return "pass knowledge_query, or read a chapter so one can be derived"
    if not state.knowledge_enabled:
        return "scene knowledge retrieval is disabled for this run"
    try:
        from core.agent.trace import append_knowledge_round
        from core.knowledge import AgenticRetriever, default_store, format_scene_notes
        from core.knowledge.embeddings import (
            EmbeddingError,
            LocalHashEmbedder,
            embedder_from_env,
            settings_from_env,
        )
    except ImportError:
        return "the knowledge package is not installed in this build"

    kind = decision.knowledge_kind.strip() or None
    backend = "keyword"
    embedder = None
    config_error = ""
    try:
        settings = settings_from_env()
        embedder = embedder_from_env()
        if settings is not None:
            backend = settings.backend
        elif isinstance(embedder, LocalHashEmbedder):
            backend = "local"
        elif embedder is not None:
            backend = "embedding"
    except EmbeddingError as exc:
        config_error = str(exc)

    context_terms = [
        *[character.name for character in state.characters],
        *[setting.name for setting in state.settings],
        _knowledge_genre(),
    ]
    rounds = decision.knowledge_max_rounds or state.knowledge_max_rounds
    rounds = max(1, min(4, int(rounds)))
    controller = AgenticRetriever(
        default_store(),
        embed=embedder,
        backend=backend,
        max_rounds=rounds,
    )
    try:
        result = controller.run(
            query,
            kind=kind,
            genre=_knowledge_genre(),
            limit=3,
            context_terms=context_terms,
        )
    except Exception as exc:  # noqa: BLE001 — retrieval must not kill the run
        return f"knowledge search failed: {type(exc).__name__}: {exc}"

    if result.hits:
        merged = {ref.doc_id: ref for ref in state.knowledge_refs}
        for hit in result.hits:
            merged[hit.doc.id] = KnowledgeRef(
                doc_id=hit.doc.id,
                title=hit.doc.title,
                kind=hit.doc.kind,
                score=round(float(hit.score), 4),
                matched=list(hit.matched),
                retrieval=hit.retrieval,
                digest=_digest_text(hit.doc),
            )
        state.knowledge_refs = list(merged.values())
        state.knowledge_notes = format_scene_notes(result.hits)
    state.knowledge_mode = result.backend
    base = len(state.knowledge_rounds)
    for index, round_row in enumerate(result.rounds, start=1):
        state.knowledge_rounds.append(
            KnowledgeRound(
                round=base + index,
                query=round_row.query,
                kind=kind or "",
                retrieval=(
                    "keyword_fallback"
                    if (config_error or round_row.fallback) and round_row.backend == "keyword"
                    else round_row.backend
                ),
                backend=round_row.backend,
                decision=round_row.decision,
                reason=round_row.reason,
                doc_ids=round_row.doc_ids,
                digest=(
                    "sha256:" + hashlib.sha256("".join(round_row.digests).encode()).hexdigest()
                    if round_row.digests
                    else ""
                ),
                error=config_error or round_row.fallback,
                at=now_iso(),
            )
        )
        try:
            append_knowledge_round(
                state,
                round_number=base + index,
                query=round_row.query,
                backend=round_row.backend,
                decision=round_row.decision,
                reason=round_row.reason,
                doc_ids=round_row.doc_ids,
                fallback=round_row.fallback,
            )
        except OSError:
            pass
    state.knowledge_rounds = state.knowledge_rounds[-12:]

    prefix = (
        f"embedding configuration failed ({config_error}); keyword fallback. "
        if config_error
        else ""
    )
    if not result.hits:
        return (
            prefix + f"no scene knowledge matched over {len(result.rounds)} round(s); "
            "nothing will be injected"
        )
    titles = ", ".join(hit.doc.title for hit in result.hits)
    stop = result.stop_reason
    return (
        f"{prefix}retrieved {len(result.hits)} document(s) via {result.backend} "
        f"over {len(result.rounds)} round(s) (stop: {stop}): {titles}; "
        "plan_pages will receive them"
    )


def _plan_has_lettering_text(state: AgentState) -> bool:
    if state.pages is None:
        return False
    for page in state.pages.pages:
        for spec in page.panels:
            for kind in ("caption", "dialogue", "sfx"):
                value = getattr(spec, kind, None)
                if isinstance(value, str) and value.strip():
                    return True
    return False


def _all_pages_lettered(state: AgentState) -> bool:
    if state.pages is None:
        return True
    for page in state.pages.pages:
        entry = state.page_lettering(page.page_id)
        if entry is None or not entry.lettered_path:
            return False
        if not Path(entry.lettered_path).is_file():
            return False
    return True


def _letter_before_export(state: AgentState) -> str:
    """Run lettering when planned text exists; return an observation or refusal."""
    if not _plan_has_lettering_text(state) or _all_pages_lettered(state):
        return ""
    detail = _letter_pages(state)
    if detail.startswith("lettered "):
        return detail
    return f"export refused: planned panels have lettering; run letter_pages first ({detail})"


def _export_page_dir(state: AgentState) -> tuple[Path, int, int]:
    """Compose the bindable page directory; return (dir, pages, art_only_pages)."""
    assert state.pages is not None
    page_dir = Path(state.out_dir) / "agent_export"
    page_dir.mkdir(parents=True, exist_ok=True)
    for old in page_dir.glob("page_*.png"):
        old.unlink()
    written = 0
    art_only = 0
    for page in state.pages.pages:
        entry = state.page_lettering(page.page_id)
        if entry is not None and entry.lettered_path and Path(entry.lettered_path).is_file():
            number = written + 1
            shutil.copyfile(entry.lettered_path, page_dir / f"page_{number:02d}.png")
            written += 1
            continue
        images: list[Image.Image] = []
        missing = False
        try:
            for spec in page.panels:
                art = state.panel(spec.panel_id)
                if art is None or not art.path or not Path(art.path).is_file():
                    missing = True
                    break
                images.append(Image.open(art.path).convert("RGB"))
            if missing or not images:
                continue
            number = written + 1
            compose_page_panels(
                page,
                images,
                page_dir / f"page_{number:02d}.png",
                page_dir / f"page_{number:02d}.png",
                lettering=False,
            )
            art_only += 1
            written += 1
        finally:
            for image in images:
                image.close()
    return page_dir, written, art_only


def _export(state: AgentState, decision: Decision) -> str:
    if state.pages is None:
        return "plan pages before exporting"
    pending_redraw = _pending_redraws(state)
    if pending_redraw:
        return (
            "export refused: "
            + ", ".join(pending_redraw)
            + " still marked for redraw; "
            + _redraw_hint(state, pending_redraw)
        )
    reason = refresh_gates(state)
    if reason:
        try:
            append_run(
                Path(state.out_dir),
                {"kind": "gate", "source": "agent", "gate": "export", "reason": reason[:400]},
            )
        except OSError:
            pass
        return f"export refused: {reason}"
    fmt = (decision.export_format or state.export_format or "pdf").strip().lower()
    if fmt not in EXPORT_FORMATS:
        return f"unknown export format {fmt!r}; use one of {', '.join(EXPORT_FORMATS)}"
    lettering_detail = _letter_before_export(state)
    if lettering_detail.startswith("export refused:"):
        return lettering_detail
    page_dir, written, art_only = _export_page_dir(state)
    if written == 0:
        return "no rendered page to export"
    out_dir = Path(state.out_dir)
    if fmt == "pdf":
        target = str(out_dir / "comic.pdf")
        ExportEngine().export_pdf(page_dir, target)
    elif fmt == "cbz":
        target = str(out_dir / "comic.cbz")
        ExportEngine().export_cbz(page_dir, target)
    else:
        png_dir = out_dir / "agent_png"
        if png_dir.is_dir():
            shutil.rmtree(png_dir)
        png_dir.mkdir(parents=True, exist_ok=True)
        for page in sorted(page_dir.glob("page_*.png")):
            shutil.copyfile(page, png_dir / page.name)
        target = str(png_dir)
    state.export_path = target
    state.export_format = fmt
    refresh_gates(state)
    pages = sorted(page_dir.glob("page_*.png"))
    try:
        AgentArtifacts(state).record_export(target, pages, fmt=fmt)
    except Exception as exc:  # noqa: BLE001 — the export already exists on disk
        logger.warning("export artifact not recorded (%s)", exc)
    try:
        append_run(
            Path(state.out_dir),
            {
                "kind": "export",
                "source": "agent",
                "format": fmt,
                "pages": written,
                "path": target,
            },
        )
    except OSError:
        pass
    extra = f"; {art_only} page(s) exported art-only (run letter_pages first)" if art_only else ""
    prefix = f"{lettering_detail}; " if lettering_detail else ""
    return f"{prefix}exported {written} page(s) as {fmt} to {target}{extra}"


_SUMMARY_STOP_RE = re.compile(r"(?i)\b(?:stopped|paused|halted|exhausted|ran out|hit)\b")
_SUMMARY_BUDGET_RE = re.compile(r"(?i)\b(?:budget|rate[- ]?limit|429|quota)\b")


def _false_budget_summary(state: AgentState, summary: str) -> bool:
    """A stop claim is false when counters show room and no active 429 pause."""
    text = (summary or "").strip()
    if not text or state.stop_reason == "rate_limit":
        return False
    if not (_SUMMARY_STOP_RE.search(text) and _SUMMARY_BUDGET_RE.search(text)):
        return False
    chats = state.remaining_chats()
    return (
        (chats is None or chats > 0)
        and state.remaining_turns() > 0
        and state.remaining_images() > 0
    )


def _finish(state: AgentState, decision: Decision) -> str:
    if not state.export_path:
        return "export the comic before finish"
    pending_redraw = _pending_redraws(state)
    if pending_redraw:
        return (
            "cannot finish: "
            + ", ".join(pending_redraw)
            + " still marked for redraw; "
            + _redraw_hint(state, pending_redraw)
        )
    if _plan_has_lettering_text(state) and not _all_pages_lettered(state):
        return "cannot finish: planned panels have lettering; run letter_pages and export again"
    reason = refresh_gates(state)
    if reason:
        return f"cannot finish: {reason}"
    state.status = "completed"
    state.stop_reason = ""
    from core.agent.trace import summarize

    summary = decision.summary.strip()
    if _false_budget_summary(state, summary):
        summary = "completed; " + summarize(state)
    unresolved = _unresolved_redraws(state)
    if unresolved and not _pending_redraws(state):
        if re.search(
            r"(?i)\b(?:accepted|fully reviewed|no pending)\b|\b\d+/\d+\b[^.]*\breviewed\b",
            summary,
        ):
            summary = "completed; " + summarize(state)
        note = (
            "pending redraw: "
            + ", ".join(unresolved)
            + " (image budget or per-panel redraw limit exhausted)"
        )
        if "pending redraw" not in summary.casefold():
            summary = f"{summary}; {note}" if summary else note
    state.summary = summary or summarize(state)
    return state.summary


_ASK_PANEL_CLAIM_RE = re.compile(
    r"(?i)\b(?:remaining|undrawn|not drawn|not yet drawn|still to draw|"
    r"need(?:s|ed)? to (?:draw|redraw)|pending|missing)\b|未画|还没画|仍需"
)
_ASK_PANEL_NEGATED_RE = re.compile(
    r"(?i)\b(?:already drawn|not remaining|not undrawn|no longer remaining)\b|已画|画好"
)
_ASK_BUDGET_CLAIM_RE = re.compile(
    r"(?i)\b(?:no|zero|0)\s+(?:image calls?|image slots?|image budget)\b"
    r"|\b(?:no|zero|0)\s+images?\s+(?:left|remaining)\b"
    r"|image budget (?:is )?(?:spent|exhausted|gone|used up)|out of image"
    r"|(?:cannot|can't|can not|unable to) (?:redraw|draw)"
    r"|only image slot|last image slot|final image slot"
)
_ASK_PRODUCTION_RE = re.compile(
    r"(?i)\b(?:redraw|image budget|image calls?|images? remaining|chat budget|"
    r"chats? remaining|turns? remaining|remaining panels?|undrawn|draw panels?|"
    r"skip (?:a |the )?panel)\b"
)
_ASK_HUMAN_RE = re.compile(
    r"(?i)\b(?:alias|name|spelling|style|tone|design|approve|choose|"
    r"prefer|caption|dialogue|wording|gate|merge|identity)\b"
)


def _ask_user_audit(state: AgentState, question: str) -> str | None:
    """Reject a budget/panel stop whose premise the checkpoint contradicts."""
    q = (question or "").strip()
    if not q:
        return None
    planned = state.planned_panel_ids()
    drawn = set(state.rendered_panel_ids())
    undrawn = [panel_id for panel_id in planned if panel_id not in drawn]
    unreviewed = [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned and art.path and art.consistent is None
    ]
    redraw = [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned and art.path and art.redraw_requested
    ]
    remaining_images = state.remaining_images()
    remaining_chats = state.remaining_chats()
    remaining_turns = state.remaining_turns()

    false_premise = ""
    clauses = [part.strip() for part in re.split(r"[.;。；\n]", q) if part.strip()]
    for clause in clauses:
        lowered = clause.casefold()
        for panel_id in planned:
            key = panel_id.casefold()
            at = lowered.find(key)
            if at < 0:
                continue
            window = clause[max(0, at - 60) : at + len(panel_id) + 60]
            if panel_id in drawn and _ASK_PANEL_CLAIM_RE.search(window):
                if not _ASK_PANEL_NEGATED_RE.search(window):
                    false_premise = (
                        f"the question calls {panel_id} undrawn/remaining, but it is already drawn"
                    )
                    break
        if false_premise:
            break
    if (
        not false_premise
        and planned
        and not undrawn
        and re.search(r"(?i)\bremaining\s+(?:\d+\s+)?panels?\b|\bundrawn\s+panels?\b", q)
        and not _ASK_PANEL_NEGATED_RE.search(q)
    ):
        false_premise = "the question says panels remain undrawn, but every planned panel is drawn"
    if not false_premise and remaining_images > 0 and _ASK_BUDGET_CLAIM_RE.search(q):
        false_premise = (
            f"the question says the image budget cannot cover a redraw, "
            f"but {remaining_images}/{state.image_budget} image calls remain"
        )

    production_only = bool(_ASK_PRODUCTION_RE.search(q)) and not _ASK_HUMAN_RE.search(q)
    exhausted = remaining_images == 0 or remaining_chats == 0 or remaining_turns == 0
    if not false_premise and not (production_only and not exhausted):
        return None

    chats = "unlimited" if remaining_chats is None else f"{remaining_chats}/{state.chat_budget}"
    facts = [
        "ask_user refused: the checkpoint does not support that question.",
        f"budgets: images {remaining_images}/{state.image_budget}, "
        f"chats {chats}, turns {remaining_turns}/{state.max_turns}.",
    ]
    if planned:
        facts.append(
            "planned panels: "
            + ", ".join(planned)
            + f"; drawn: {', '.join(sorted(drawn)) or 'none'}"
            + f"; undrawn: {', '.join(undrawn) or 'none'}"
        )
    if unreviewed:
        facts.append(f"drawn but unreviewed: {', '.join(unreviewed)}")
    if redraw:
        facts.append(f"marked redraw: {', '.join(redraw)}")
    next_steps: list[str] = []
    if redraw and remaining_images > 0:
        next_steps.append(f"redraw {redraw[0]} now (image budget remains)")
    if unreviewed:
        next_steps.append(f"review {', '.join(unreviewed)}")
    if undrawn:
        next_steps.append(f"draw {', '.join(undrawn)}")
    if not next_steps:
        next_steps.append("continue to letter/check/export")
    facts.append("next: " + "; ".join(next_steps) + ".")
    gate = state.gate_blocks_export()
    facts.append(
        f"open human gate: {gate}." if gate else "no human gate is open for this question."
    )
    return " ".join(fact.rstrip(".") + "." for fact in facts)


def _ask_user(state: AgentState, decision: Decision) -> str:
    question = decision.question.strip()
    if not question:
        return "ask_user needs a question"
    audit = _ask_user_audit(state, question)
    if audit is not None:
        return audit
    state.pending_question = question
    state.status = "awaiting_user"
    try:
        append_intervention(
            state.out_dir,
            "ask_user",
            source="agent",
            question=question,
            actor="director",
        )
    except OSError:
        pass
    return f"paused for the user: {question}"


def export_checkpoint(state: AgentState, fmt: str = "pdf") -> str:
    """Export an existing checkpoint without a model call; gates still apply."""
    return _export(state, Decision(action="export", export_format=fmt))


def letter_checkpoint(state: AgentState) -> str:
    """Letter an existing checkpoint without a model call."""
    return _letter_pages(state)


def structure_checkpoint(state: AgentState) -> str:
    """Run the structural self-check over an existing checkpoint."""
    return _check_structure(state)


async def _redraw_with_prerequisite_reviews(
    state: AgentState,
    chat,
    image,
    panel_id: str,
    note: str,
) -> str:
    """Review the panels that postpone a second redraw, then draw it."""
    art = state.panel(panel_id) if panel_id else None
    reviewed: list[str] = []
    if art is not None and art.redraws >= 1:
        for pending_id in _pending_other_panel_ids(state, panel_id):
            pending = state.panel(pending_id)
            if pending is None or not pending.path or pending.consistent is not None:
                continue
            reviewed.append(f"{pending_id}: {await _review(state, chat, pending_id)}")
    result = await _render(state, image, panel_id, note, redraw=True)
    if reviewed:
        return "reviewed postponed panels first: " + "; ".join(reviewed) + "; " + result
    return result


async def execute(state: AgentState, decision: Decision, chat, image) -> str:
    """Run ``decision`` against ``state``. Refusals stay in the observation."""
    action = decision.action
    if action == "read_chapter":
        return _read_chapter(state, decision.chapter_index)
    if action == "extract_cast":
        return await _extract_cast(state, chat)
    if action == "build_bible":
        return await _build_bible(state, chat)
    if action == "plan_pages":
        return await _plan_pages(state, chat)
    if action == "render_panel":
        return await _render(state, image, decision.panel_id, decision.note, redraw=False)
    if action == "review_panel":
        return await _review(state, chat, decision.panel_id)
    if action == "redraw_panel":
        return await _redraw_with_prerequisite_reviews(
            state, chat, image, decision.panel_id, decision.note
        )
    if action == "resolve_alias":
        return _resolve_alias(state, decision)
    if action == "letter_pages":
        return _letter_pages(state)
    if action == "check_structure":
        return _check_structure(state)
    if action == "retrieve_knowledge":
        return _retrieve_knowledge(state, decision)
    if action == "ask_user":
        return _ask_user(state, decision)
    if action == "export":
        return _export(state, decision)
    if action == "finish":
        return _finish(state, decision)
    if action == "delegate":
        return "delegate is handled by the supervisor loop, not a tool"
    return f"unknown action {action}"
