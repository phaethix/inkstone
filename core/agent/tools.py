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
    apply_merge,
    bible_row,
    find_alias_candidates,
    merge_alias_candidates,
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
from core.comic.lettering_lang import retain_source_lettering
from core.comic.page_compose import compose_page_panels
from core.comic.runs import append_run, image_failure, image_intent, image_result
from core.comic.visual_bible import (
    _age_from_text,
    apply_stated_age_to_face_lock,
    deterministic_outfit_lock,
    format_identity_line,
    infer_gender,
    infer_narrative_function,
    normalize_face_lock,
    present_age_from_text,
    stated_present_age,
    strip_age_phrases,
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

Request a redraw when:
- a named character in the panel spec is missing;
- a named character is the wrong species;
- the image clearly contradicts an appearance fact stated in the cast text;
- the image clearly contradicts the panel action or setting;
- the stated locked gender is male but the visible person is clearly female,
  or the stated locked gender is female but the visible person is clearly male.
  A review note that names the character correctly does not excuse this;
- the stated present-day age is clearly different from the visible age. A
  younger remembered/flashback age does not override the present frame's age.

Set ``gender_consistent`` to false for a locked-gender contradiction and
``age_consistent`` to false for a locked present-age contradiction; otherwise
true or null.

Do not request a redraw for:
- appearance the cast text does not state. If the cast text does not state a
  hair color, blond hair or dark hair is not a contradiction; nor are an
  unstated hair texture, an unstated gender, or an unstated age;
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
    r"hat|boots|shoes|clothing|wardrobe)\b",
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


def _identity_text(text: str, *, keep_outfit: bool) -> str:
    """Identity clauses once, with scene / pose / outfit-conflict tails removed."""
    kept: list[str] = []
    seen: set[str] = set()
    for clause in _split_clauses(text):
        clause = _trim_scene_tail(clause)
        if not clause:
            continue
        if not keep_outfit:
            clause = _trim_outfit_tail(clause)
            if not clause:
                continue
        if _SCENE_PLACE_RE.search(clause) and not _IDENTITY_MARKER_RE.search(clause):
            continue
        key = clause.casefold()
        if key in seen:
            continue
        seen.add(key)
        kept.append(clause)
    return ", ".join(kept)


def _character_identity(state: AgentState, name: str, panel_text: str = "") -> str:
    """One visual-identity block per character, never the card plus the locks."""
    known = {character.name: character for character in state.characters}
    character = known.get(name)
    row = bible_row(state, name)
    if row is not None:
        bits = [row.identity_line.strip() or f"identity: {name}"]
        face_source = row.face_lock
        if row.hair_lock.strip():
            face_source = _without_hair_phrase(face_source)
        face = _identity_text(face_source, keep_outfit=False)
        if face:
            bits.append(f"face: {face}")
        if row.hair_lock.strip():
            bits.append(f"hair: {row.hair_lock.strip()}")
        outfit = _identity_text(row.outfit_lock, keep_outfit=True)
        if outfit:
            bits.append(f"outfit: {outfit}")
        return "; ".join(bits)
    if character is not None and character.l1_prompt.strip():
        # With no bible row there is no outfit lock to arbitrate. If the panel
        # itself names clothing, let the panel win over the character card.
        keep_outfit = not _OUTFIT_WORD_RE.search(panel_text)
        body = _identity_text(character.l1_prompt, keep_outfit=keep_outfit)
        if body:
            return f"{name}: {body}"
    return ""


def _scene_place_terms(text: str) -> set[str]:
    lowered = (text or "").casefold()
    return {word for word in _SCENE_PLACE_WORDS if re.search(rf"\b{re.escape(word)}\b", lowered)}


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
    kept: list[str] = []
    for clause in _split_clauses(text):
        terms = _scene_place_terms(clause)
        if terms and (terms & card_terms) and not (terms & panel_terms):
            continue
        # A note that says "hide the head/hair in shadow" is chasing an
        # unstated hair detail, not a real defect; do not send it to the model.
        if hide_head and _HIDE_HEAD_NOTE_RE.search(clause):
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
    text = re.sub(
        r"(?is)^\s*(?:an?\s+)?(?:small(?:er)?\s+)?inset(?:\s+of)?"
        r"(?:\s+(?:in|at)\s+the\s+(?:upper|lower)[-\s](?:right|left))?"
        r"\s*(?:shows?|holds?|contains?|has)?\s*[:\-]?\s*",
        "",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:comic[- ]page|panel borders?|gutters?|sub-?panels?|"
        r"split panels?|collage)\b",
        " ",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:in|at)\s+the\s+(?:upper|lower)[-\s](?:right|left)\b",
        " ",
        text,
    )
    text = re.sub(r"\s+", " ", text).strip(" ,;.-")
    return text or (spec.action or "").strip()


def _depicts_writing(spec: PagePanelSpec, note: str) -> bool:
    text = " ".join((spec.action or "", spec.setting_ref or "", note or ""))
    return bool(_DIEGETIC_WRITING_RE.search(text))


def panel_prompt(state: AgentState, spec: PagePanelSpec, note: str = "") -> str:
    """Style + each visual identity once + the panel's own setting/action.

    The panel's ``setting_ref`` and ``action`` are appended after the identity,
    so they win over any scene or pose left in a character card. Overlay
    lettering stays a later step; diegetic handwriting is not suppressed.
    """
    parts: list[str] = []
    style = state.style_guide.strip() or (
        "clean black ink line art, soft cel shading, flat colors, single cinematic scene"
    )
    parts.append(style)
    panel_text = f"{spec.setting_ref} {spec.action}"
    names: list[str] = []
    seen_names: set[str] = set()
    for name in spec.characters:
        key = (name or "").casefold()
        if key in seen_names:
            continue
        seen_names.add(key)
        names.append(name)
        identity = _character_identity(state, name, panel_text)
        if identity:
            parts.append(identity)
    if names:
        parts.append(f"the only people in the image are: {', '.join(names)}")
    else:
        parts.append("no people in the image; scenery only")
    if spec.setting_ref.strip():
        parts.append(spec.setting_ref.strip())
    action = _scene_action(spec)
    if action:
        parts.append(action)
    clean_note = _filter_redraw_note(state, spec, note)
    if clean_note:
        parts.append(clean_note)
    inset = _is_inset_panel(spec)
    if inset:
        suffix = (
            "one continuous single scene, not a comic page divided into panels, "
            "no panel borders, no gutters, no sub-panels"
        )
    else:
        suffix = "single comic panel"
    suffix += ", no speech balloons, no captions"
    if not _depicts_writing(spec, clean_note):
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
            texts.extend([row.hair_lock, row.face_lock])
            continue
        character = known.get(name)
        if character is not None:
            texts.append(character.l1_prompt)
    return bool(_HAIR_COLOR_RE.search(" ".join(texts)))


def _locked_genders(state: AgentState, spec: PagePanelSpec | None) -> set[str]:
    if spec is None:
        return set()
    genders = set()
    for name in spec.characters:
        row = bible_row(state, name)
        if row is not None and row.gender in {"male", "female"}:
            genders.add(row.gender)
    return genders


def _locked_present_age(state: AgentState, spec: PagePanelSpec | None) -> int | None:
    if spec is None:
        return None
    known = {character.name: character for character in state.characters}
    for name in spec.characters:
        age = _locked_age(state, name, bible_row(state, name), known.get(name))
        if age is not None:
            return age
    return None


def _enforce_locked_verdicts(
    review: PanelReview,
    state: AgentState,
    spec: PagePanelSpec | None,
) -> PanelReview:
    """A visible gender/age contradiction is a redraw even if the name is right."""
    forced: list[str] = []
    if review.gender_consistent is False and _locked_genders(state, spec):
        forced.append("the visible gender contradicts the locked gender")
    if review.age_consistent is False and _locked_present_age(state, spec) is not None:
        forced.append("the visible age contradicts the stated present-day age")
    if not forced:
        return review
    review.consistent = False
    review.redraw = True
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


def _locked_age(
    state: AgentState,
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
) -> int | None:
    """The present-day numeric age the cast/source states, if any."""
    role = (row.role if row is not None else "") or (
        character.role if character is not None else ""
    )
    # A source-stated present age outranks a stale stored face lock.
    present = stated_present_age(
        state.read_text() or state.source_text,
        name=name,
        role=role,
    )
    if present is not None:
        return present
    if row is not None:
        stated = _age_from_text(row.face_lock)
        if stated is not None:
            return stated
    if character is not None:
        return _age_from_text(character.l1_prompt)
    return None


def _stated_appearance(state: AgentState, names: list[str]) -> str:
    """Only appearance facts the cast text states; unspecified hair stays open."""
    known = {character.name: character for character in state.characters}
    lines: list[str] = []
    for name in names:
        row = bible_row(state, name)
        character = known.get(name)
        if row is not None:
            facts: list[str] = []
            if row.gender in {"male", "female"}:
                facts.append(f"gender: {row.gender} (locked)")
            face_source = row.face_lock
            if row.hair_lock.strip():
                face_source = _without_hair_phrase(face_source)
            face = _identity_text(face_source, keep_outfit=False)
            if face:
                facts.append(f"face: {face}")
            facts.append(f"hair: {row.hair_lock.strip() or 'not stated (do not infer a color)'}")
            outfit = _identity_text(row.outfit_lock, keep_outfit=True)
            if outfit:
                facts.append(f"outfit: {outfit}")
            age = _locked_age(state, name, row, character)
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
            body = _identity_text(character.l1_prompt, keep_outfit=True)
            if body:
                facts.append(body)
            age = _locked_age(state, name, None, character)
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
    appearance = _stated_appearance(state, names)
    messages = [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Panel: {art.panel_id}\n"
                        f"Action: {action or '(none)'}\n"
                        f"Setting: {setting or '(none)'}\n"
                        f"Characters: {', '.join(names) or '(none)'}\n"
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
    blob = f"{name or ''} {role or ''}".casefold()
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
            aliases=list(aliases.get(character.name, [])),
            source=source,
        )
        previous = state.bible.get(character.name)
        if previous is not None:
            if present_age is None:
                row.face_lock = previous.face_lock or row.face_lock
            elif _age_from_text(previous.face_lock) == present_age:
                # Another lock-free run; keep the richer existing face text.
                row.face_lock = previous.face_lock
            # else: the source states a different present age; use the new
            # source-backed lock rather than the older card.
            row.outfit_lock = previous.outfit_lock or row.outfit_lock
            row.hair_lock = previous.hair_lock
            if present_age is not None:
                row.hair_lock = strip_age_phrases(row.hair_lock)
            row.aliases = list(dict.fromkeys([*previous.aliases, *row.aliases]))
        rows[character.name] = row
    state.bible = rows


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
    if recon.style_guide.strip():
        state.style_guide = recon.style_guide.strip()

    aliases: dict[str, list[str]] = {}
    for merge in recon.merges:
        if merge.confidence == "high":
            continue
        aliases.setdefault(merge.canonical, []).append(merge.alias)
    _derive_bible_rows(state, aliases=aliases, source="reconcile")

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
                f"panel(s) before another redraw ({shown}). Do not spend the image "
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
    review = _enforce_locked_verdicts(review, state, spec)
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
    source = state.read_text()
    if not source.strip():
        return "read a chapter before lettering"
    page_dir = Path(state.out_dir) / "agent_pages"
    page_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    boxes = 0
    valid = 0
    issues: list[str] = []
    state.lettering = []
    for index, page in enumerate(state.pages.pages, start=1):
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
    return f"exported {written} page(s) as {fmt} to {target}{extra}"


def _finish(state: AgentState, decision: Decision) -> str:
    if not state.export_path:
        return "export the comic before finish"
    reason = refresh_gates(state)
    if reason:
        return f"cannot finish: {reason}"
    state.status = "completed"
    state.stop_reason = ""
    from core.agent.trace import summarize

    state.summary = decision.summary.strip() or summarize(state)
    return state.summary


def _ask_user(state: AgentState, decision: Decision) -> str:
    question = decision.question.strip()
    if not question:
        return "ask_user needs a question"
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
        return await _render(state, image, decision.panel_id, decision.note, redraw=True)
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
