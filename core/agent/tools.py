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
import json
import logging
import re
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator
from requests import HTTPError

from core.agent import grounding
from core.agent.artifacts import AgentArtifacts
from core.agent.budget import ChatBudgetExceeded, charge_image, provider_stop
from core.agent.gates import (
    alias_is_blocked,
    apply_merge,
    bible_row,
    find_alias_candidates,
    is_pronoun_alias,
    merge_alias_candidates,
    normalize_name,
    prune_blocked_aliases,
    refresh_gates,
    resolve_alias,
)
from core.agent.grounding import counted_prop_phrases
from core.agent.panel_review import (
    _DECADES,
    _PUBLIC_VENUE,
    LATER_FACE,
    PixelInspection,
    ReviewFailure,
    VisiblePerson,
    _age_range,
    _elderly_adult_compatible,
    _inventory_name,
    _normalized_life_stage,
    _stage_visible,
    action_background_extras,
    action_depicts_unnamed_person,
    action_stages_unnamed_companion,
    action_supporting_figures,
    allowed_unnamed_people,
    appearance_conflict,
    atmosphere_defect,
    authorized_background_defect,
    authorized_supporting_defect,
    faceless_detail,
    hands_only_shot,
    has_excess_people,
    has_unplanned_text,
    inspect_panel,
    inventory_issues,
    is_action_background_extra,
    is_action_supporting_figure,
    is_distant_atmosphere,
    is_reflection,
    keep_review_defect,
    micro_detail_review_noise,
    numeric_age_reject_is_spurious,
    observed_people,
    partial_edge_reach,
    prompt_conflicts,
    review_call,
    review_issue_is_nitpick,
    shot_accounts_for_staged_child,
    stage_claim_defect,
    staged_figure_count,
    subject_issues,
    tween_stages_compatible,
    wide_public_shot,
)
from core.agent.panel_scene import _COLLECTIVE, _single_scene, camera_view, drawing_references
from core.agent.panel_scene import INSET_LAYOUT as _INSET_LAYOUT_RE
from core.agent.render_contract import (
    WRITTEN_UNREADABLE_INK_RULE,
    PanelContract,
    build_panel_contract,
    canonical_outfit,
    depicted_cast_names,
    is_placeholder_outfit,
    is_reading_written_letter,
    is_solo_corridor,
    resolve_canonical_setting,
    stage_incompatible_outfit,
    strip_blank_paper_boilerplate,
)
from core.agent.scene_evidence import (
    local_scene_look,
    look_statement,
    main_clause,
    narrative_moment,
    possessed_by_other,
    quote_in_text,
    scene_jump_between,
    scene_look,
    scene_passages,
    scene_start,
    scene_time_at,
    source_beat,
    timeline_accepts,
    worn_phrase,
)
from core.agent.shot import depicts_moment, settle_moment
from core.agent.staging import (
    YOUNG,
    Subject,
    bind_stages,
    body_part_visible,
    depicted_subjects,
    mentions,
    named_ages,
    pronoun_refers_to,
    time_hint,
    visual_name,
    young_role,
)
from core.agent.state import (
    SCHEMA_VERSION,
    AgentState,
    AliasCandidate,
    AliasDecision,
    BibleCharacter,
    KnowledgeRef,
    KnowledgeRound,
    PageLettering,
    PanelArt,
    PendingPlan,
    StructureCheck,
    StructureEvidence,
    now_iso,
)
from core.agent.unlettered import art_only as _art_only
from core.agent.unlettered import (
    depicts_writing,
    handwritten_marks,
    surface_is_blank,
    unquoted,
    visible_written_stationery,
    visual_text,
    without_blank_claims,
)
from core.api.provider_error import ProviderHTTPError
from core.comic.atomic import atomic_write_text
from core.comic.export import ExportEngine
from core.comic.identity import kinship_possessive_pair
from core.comic.interventions import append_intervention
from core.comic.lettering_lang import (
    normalize_lettering_to_source,
    retain_source_lettering,
    source_lettering_script,
)
from core.comic.page_compose import compose_page_panels
from core.comic.runs import append_run, image_failure, image_intent, image_result
from core.comic.visual_bible import (
    PERIOD_SPORT_JACKET_RE,
    _age_from_text,
    _is_literary_identity,
    apply_stated_age_to_face_lock,
    blocked_bible_alias,
    classify_era,
    default_outfit_for_era,
    deterministic_outfit_lock,
    format_identity_line,
    identities_compatible,
    infer_gender,
    infer_narrative_function,
    infer_stage_from_text,
    is_generic_fallback_outfit,
    is_placeholder_character_name,
    is_placeholder_visual_text,
    life_stages_conflict,
    narrator_keep_rank,
    narrator_variant_name,
    normalize_face_lock,
    outfit_has_modern_tokens,
    outfit_is_hair_description,
    outfit_violates_era,
    repair_look_prose,
    repair_outfit_lock,
    roles_incompatible,
    sanitize_face_lock_age,
    singleton_narrator_identity,
    stage_for_grounded_age,
    stated_present_age,
    strip_age_expressions,
    strip_age_phrases,
    strip_possessive_mentions,
    youth_narrator_clone_identity,
)
from core.config import panel_size
from core.harness.spec import PAGE_PLAN_SHOTS
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    CharacterCanon,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
    StoryElements,
    coerce_str,
    to_tool_schema,
)
from core.screenwriter import (
    build_extract_request,
    extract_story_elements,
    plan_comic_pages,
    reconcile_visual_bible,
)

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
PANELS_PER_PAGE = 4
EXPORT_FORMATS = ("pdf", "cbz", "png")


class Decision(BaseModel):
    """One director turn: which tool to run, and the arguments that tool uses."""

    model_config = ConfigDict(extra="ignore")

    action: ActionName
    chapter_index: int = 0
    replan: bool = False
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
    visible_people: list[VisiblePerson] = Field(default_factory=list)
    visible_action: str = ""
    action_consistent: bool | None = None
    _needs_inventory: bool = PrivateAttr(default=False)
    # Derived locally only; never ask the provider to choose redraw instructions.
    _defects: set[str] = PrivateAttr(default_factory=set)
    readable_text: list[str] = Field(default_factory=list)

    @field_validator("issues", mode="before")
    @classmethod
    def _coerce_issues(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if not isinstance(value, list):
            text = coerce_str(value).strip()
            return [text] if text else []
        cleaned: list[str] = []
        for item in value:
            text = coerce_str(item).strip()
            if text:
                cleaned.append(text)
        return cleaned

    @field_validator("readable_text", mode="before")
    @classmethod
    def _readable_lines(cls, value):
        if isinstance(value, str):
            return [value] if value.strip() else []
        if isinstance(value, bool):
            return ["readable text"] if value else []
        return value or []


class EnglishVisualScene(BaseModel):
    """Chat rewrite of leftover Chinese action/setting before T2I."""

    model_config = ConfigDict(extra="ignore")

    action: str = ""
    setting: str = ""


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

Independently of the verdict, inventory every distinct visible person once in
visible_people. Use the cast name (or unknown), apparent_stage (child, teen,
adult, elder or unknown), apparent_age (estimate or age range, null if
unclear), face, hair and outfit (describe what you can see, empty when not
visible). Include partial views, identifying whose body part is shown.
Describe the actual subject, framing and action in visible_action, and put
that same action on the person when you can tell whose action it is. Set
action_consistent=false for the wrong subject, pose, action or shot.
Report what is visible, not the intended age from the prompt.
Transcribe every readable string in readable_text. Return [] for decorative
unreadable marks, dense brush strokes and indecipherable handwriting that cannot
be read as words. Overlay lettering is added later, not part of the art.
When a panel depicts handwritten stationery, letters or envelopes, decorative or
illegible cursive ink strokes on the paper are EXPECTED and MUST NOT be flagged
as readable_text. Only flag actual legible words, letters, numbers, labels or
speech bubbles.

The panel's own time and each person's own stage are the authority:
- A character's name or role label is an identifier, not this panel's age. A
  name that contains an age or a word such as child/teen does not override the
  explicit timeline/stage/age fields for this shot.
- The panel may be present or a past/flashback scene. Judge appearance by that
  time, not by a later frame. A past scene may show a younger person; a present
  scene must not import a remembered younger look.
- Each named person has a stage in the panel (child, teen, adult, elder, or
  unstated). Judge that person at that stage. Do not apply one person's stage to
  another person who happens to share a gender or be in the same scene.
- When a grounded age is in the tween or early-teen band, child and teen are
  compatible labels for that same person. Judge each figure's age and stage by
  relative stature and facial maturity compared with any adult in the same
  frame. A genuine adult-versus-child mismatch is still a defect.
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
- the image clearly contradicts the panel action or setting. The Action and
  Setting are the authority for required props, counts and placements. Do not
  reject the image for a source-beat detail omitted from the Action and Setting;
- the stated locked gender is male but the visible person is clearly female,
  or the stated locked gender is female but the visible person is clearly male.
  A review note that names the character correctly does not excuse this;
- the visible person's stage contradicts that person's own stage in this panel,
  or a child/teen is drawn with a later-life face instead of the face the source
  gives at that stage. Set ``stage_consistent`` to false;
- the stated age for this person at this panel's time is clearly different from
  the visible age. Set ``age_consistent`` to false. Do not apply this check to a
  child/teen or to a past scene that has no stated age. A drawn face cannot be
  aged to a single year: keep ``age_consistent`` true when the visible age is
  the same life stage and within about ten years for an adult, or about four
  years for a child or teen. On a faceless detail, hands-only, or back-view
  shot, do not set ``age_consistent`` false from a numeric estimate unless the
  life stage is unmistakably wrong;
- an extra person appears who is not in the named cast and is not staged by the
  action. Set ``extra_person`` to true; do not remove a person the action
  actually stages. Include a visible hand, thumb or other body part as a person.
  Do not list a reflection in glass or a mirror as a person. In a wide or
  extreme-wide public venue, distant anonymous background figures are atmosphere,
  not extra people; still flag any unrequested foreground or focal person.
- unnamed distant background extras described by the panel's own action, such as
  movers, servants, passersby, a crowd, workers, passengers or a moving cart,
  are NOT unauthorized cast extras. Do not set extra_person for those figures.
  Still reject an unrequested foreground or focal person.
- the image is divided into multiple panels, stacked or side-by-side
  sub-panels, an inset vignette, or a split-frame comic collage with internal
  borders or gutters instead of one single undivided continuous scene. Set
  action_consistent to false and report the split-frame collage in issues;
- reconcile age and stage against the structured visible_people inventory. Do
  not reject a child-inventoried subject by claiming they were drawn as an adult.
- readable characters on architectural fixtures, door plaques, signs or labels
  are defects, even when no paper or book is shown. Unreadable gibberish, blurry
  sign texture or weathered blank plaques are not readable text.
- decorative or illegible cursive ink strokes on handwritten letters, envelopes
  or stationery are expected paper texture. Do not flag those strokes as
  readable_text. Flag only actual legible words, letters, numbers, labels or
  speech bubbles.
- a tailored tweed or wool jacket, or a period suit jacket, is consistent with
  the stated early-1900s jacket outfit. Do not reject it as too formal for a
  sport suit or sport outfit.
- Unlettered art must not contain readable text, dates, headlines or numbers.
  Do not demand a legible date, headline or other readable string on a printed
  prop such as a newspaper, book, sign or ticket. Unreadable printed marks are
  acceptable. Handwriting-script checks apply to handwritten letters and
  manuscripts, not to printed props.
- In a wide or extreme-wide public venue, distant unnamed background passersby
  are atmosphere. Do not reject the cast for those figures alone. Still reject
  any extra foreground or focal person.
- judge a culturally dependent garment against the stated era and place.
- for a CJK or mixed source, set ``latin_handwriting`` true ONLY when the
  pixels show clearly recognizable Western/Latin cursive letterforms, even if
  no complete word is readable. Set it false for CJK-style strokes or abstract
  marks without recognizable script. Indecipherable marks alone are not CJK
  and are not Latin. Do not infer a script from the setting, era, location or
  direction of the strokes. If uncertain, use null.

Set ``gender_consistent``, ``age_consistent`` and ``stage_consistent`` to false
for a real contradiction; otherwise true or null. Do not use a structured flag
for a detail the stated appearance leaves open.

Do not request a redraw for:
- appearance the cast text does not state. If the cast text does not state a
  hair color, blond hair or dark hair is not a contradiction; nor are an
  unstated hair texture, an unstated gender, or an unstated age;
- a detail that belongs to another time or another person's stage;
- scene details the panel action does not require;
- style, lighting or composition preferences;
- unrenderable micro-anatomical minutiae such as a bitten fingernail, or exact
  candle-count / out-of-focus cheek-reflection optics, when the core visual
  story is already present: the named subjects, pose, setting, key props
  (candles, towel, bed, letter) and the grounded action.

The panel action and setting are the authority for pose, location and clothing
in this panel. Unspecified details are allowed to vary; they are not defects.
Judge clear visual story fidelity rather than hard-failing solely on a missing
bitten nail or an exact fifth-candle reflection on a cheek.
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
  Allow four chat calls: plan, locate moments, stage people and extract appearance.
  Verifying looks, disputed staging and rechecking an over-listed cast each cost
  at most one additional batch call before any malformed-output retries.
  If plan_awaiting_grounding, call plan_pages to retry the saved draft. Set replan=true
  only to replace it with a fresh plan. A draft is not drawable.
  For a mixed plan, render the ready panels first. Then plan_pages can retry only
  the incomplete panels once. Never discard ready panels. If partial_repair_malformed
  and not partial_repair_used, retry plan_pages once: no repair was applied.
  If that repair changes a remaining gap's failure reason, plan_pages may retry
  those remaining gaps once more. If partial_repair_used and no follow-up remains
  and gaps remain, finish the ready draws, reviews and pending redraws, then
  ask_user how to resolve the blocked panels. Do not repeat plan_pages after
  repair is exhausted: even replan=true cannot replace a mixed plan and discard
  its ready art.
- render_panel: draw one planned panel. Costs one image call.
  Pass panel_id when more than one panel is pending.
- review_panel: inventory and independently inspect a rendered panel (two chat calls).
  Each check may retry malformed output once. A review cannot change the shot.
  Automatic review reserves a decision and two checks per remaining ready drawing
  and per already drawn unreviewed panel.
  Only call review_panel for an unreviewed image. Never repeat a current verdict.
  Review an unreviewed replacement before drawing anything else. Draw every ready
  panel and give each its initial review before any redraw. Do not redraw while
  another planned panel is still incomplete, undrawn or unreviewed, unless this
  panel is the only remaining planned panel. Never spend a second redraw when
  remaining chat is needed to review unreviewed panels or finish the run.
  Never draw or redraw an incomplete panel, or offer to redraw undrawn art.
  Drawing already reviews the new image. Do not call review_panel unless a drawn
  panel is still unreviewed. Do not re-render a panel that is already drawn.
  Do not call letter_pages, check_structure or export while a redraw is pending
  or while any panel is still unaccepted. Do not retry letter_pages after a
  cannot letter refusal. After every panel is kept, call letter_pages, then
  export, then check_structure. Do not call check_structure before lettering
  and export: the final structure report must include lettering and the export.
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
- ask_user: pause and ask one question only when a human gate is actually open:
  an undecided alias, an exhausted redraw, exhausted gap-repair blocked panels,
  a spent budget, or another checkpoint blocker. Exhausted source gaps are a
  human decision once ready art is finished, even if budget remains.
  After the chapter is read, do not ask_user when the next production step is
  already determined (extract_cast, build_bible, plan_pages, draw, review).
  The loaded chapter is the exact authoritative source text for this run, even
  when its heading is a book chapter title and this run indexes it locally as
  chapter 0, and even when a shared Visual Bible is already loaded. Never ask
  which novel or source text to adapt.
  When target_pages is already set and no pages are planned yet, do not ask
  whether to read remaining chapters or adapt the whole book versus a partial
  book. The page budget is decided: plan and draw those target_pages pages.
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
    stages = _real_stage_keys(row.stage_faces, row.stage_hair, row.stage_outfits) - {"default"}
    parts = [row.identity_line, row.role]
    if stages:
        parts.append("available stages: " + "/".join(sorted(stages)))
    out: list[str] = []
    for part in parts:
        text = (part or "").strip()
        if text and text not in out:
            out.append(text)
    return ", ".join(out)


def _find_spec(state: AgentState, panel_id: str) -> tuple[ComicPagePlan, PagePanelSpec] | None:
    if state.pages is None or not panel_id:
        return None
    wanted = panel_id.casefold()
    for page in state.pages.pages:
        for spec in page.panels:
            if spec.panel_id == panel_id or spec.panel_id.casefold() == wanted:
                return page, spec
    return None


def _incomplete(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    return bool(shot and shot.grounded and not shot.complete)


_USER_ACCEPT_RE = re.compile(
    r"(?i)\b(?:accept|approve|keep)\b.{0,100}\b(?:panels?|art|drawings?|images?|as[- ]is|current)\b"
    r"|\b(?:as[- ]is|current drawn panels)\b"
    r"|接受.{0,24}(?:画面|面板|当前)|按现有画面|保持当前画面"
)
_USER_ACCEPT_REFUSAL_RE = re.compile(
    r"(?i)\b(?:do not|don't|never|reject|redraw|stop)\b.{0,40}\b(?:accept|keep|approve)\b"
)
_HANDWRITTEN_PROP = re.compile(
    r"(?i)\b(?:handwrit(?:ten|ing)|manuscript|cursive|scrawled|scribbled|"
    r"letters?|envelopes?|diary)\b"
    r"|手写|手稿|信纸|书信|信封|笔迹|字迹|潦草|草草"
)
_PRINTED_PROP = re.compile(
    r"(?i)\b(?:newspapers?|tickets?|signs?|magazines?|posters?|printed|print)\b"
    r"|报纸|车票|招牌|印刷|书刊"
)
_LEGIBLE_DEMAND_RE = re.compile(
    r"(?i)(?:\b(?:legible|readable)\b.{0,48}\b(?:date|text|headline|number|glyph|letter|string)s?\b"
    r"|\b(?:date|text|headline|number)s?\b.{0,48}"
    r"\b(?:not visible|illegible|unreadable|not legible)\b"
    r"|看不清.{0,12}(?:日期|文字)|(?:日期|文字).{0,12}(?:看不清|无法辨认))"
)


def _latest_user_answer(state: AgentState) -> str:
    for line in reversed(state.observations):
        if line.startswith("user: "):
            return line[6:].strip()
    return ""


def _explicit_user_accept(answer: str) -> bool:
    text = (answer or "").strip()
    if not text or _USER_ACCEPT_REFUSAL_RE.search(text):
        return False
    return bool(_USER_ACCEPT_RE.search(text))


def apply_user_panel_acceptance(state: AgentState) -> list[str]:
    """Accept already-drawn rejected panels only after an explicit user answer.

    The director cannot call this into existence: without a recorded ask_user
    answer that accepts the current art as-is, the redraw block stays.
    """
    answer = _latest_user_answer(state)
    if not _explicit_user_accept(answer):
        return []
    accepted: list[str] = []
    planned = set(state.planned_panel_ids())
    for art in state.panels:
        if art.panel_id not in planned or not art.path or art.user_accepted:
            continue
        if art.consistent is None:
            continue
        if not (art.redraw_requested or art.consistent is False):
            continue
        art.user_accepted = True
        art.redraw_requested = False
        accepted.append(art.panel_id)
    if not accepted:
        return []
    state.user_accepted_panels = list(dict.fromkeys([*state.user_accepted_panels, *accepted]))
    state.user_accept_answer = answer
    state.observations.append("user_accept: " + ", ".join(accepted))
    try:
        append_run(
            Path(state.out_dir),
            {
                "kind": "user_accept",
                "source": "user",
                "panels": accepted,
                "answer": answer[:400],
            },
        )
    except OSError:
        pass
    return accepted


def _printed_prop_text(action: str = "", setting: str = "", source: str = "") -> bool:
    text = f"{action} {setting} {source}"
    handwritten = bool(_HANDWRITTEN_PROP.search(text))
    printed = bool(_PRINTED_PROP.search(text) or _PRINT_MEDIA.search(text))
    return printed and not (handwritten and not _PRINTED_PROP.search(text))


def _legible_text_demand(text: str) -> bool:
    return bool(_LEGIBLE_DEMAND_RE.search(text or ""))


def _ungrounded_incomplete(spec: PagePanelSpec) -> bool:
    """An incomplete panel with no supported source moment."""
    shot = spec.shot_decision
    if shot is None or shot.complete:
        return False
    if shot.source_ids:
        return False
    reason = (shot.disagreement or "").strip()
    return not reason or reason == "no supported source moment"


def _ungrounded_orphan(spec: PagePanelSpec) -> bool:
    """A planned inset/filler with no action, source beat, or supported moment."""
    if not _ungrounded_incomplete(spec):
        return False
    shot = spec.shot_decision
    action = (spec.action or "").strip()
    beat = (spec.source_beat or (shot.source_beat if shot else "") or "").strip()
    if not action and not beat:
        return True
    return _is_inset_panel(spec) and (not action or not beat)


def _drop_matching_panels(pages: ComicPagePlanSet, predicate) -> list[str]:
    planned = [spec for page in pages.pages for spec in page.panels]
    matched = [spec.panel_id for spec in planned if predicate(spec)]
    if not matched or len(matched) == len(planned):
        return []
    kept_pages = []
    dropped: list[str] = []
    for page in pages.pages:
        kept = []
        for spec in page.panels:
            if predicate(spec):
                dropped.append(spec.panel_id)
            else:
                kept.append(spec)
        if kept:
            page.panels = kept
            kept_pages.append(page)
    pages.pages = kept_pages
    return dropped


def _drop_ungrounded_orphans(pages: ComicPagePlanSet) -> list[str]:
    return _drop_matching_panels(pages, _ungrounded_orphan)


def _drop_ungrounded_incomplete(pages: ComicPagePlanSet) -> list[str]:
    """After gap repair, prune panels that still have no drawable source span."""
    return _drop_matching_panels(pages, _ungrounded_incomplete)


def _neighbor_source_beat(page: ComicPagePlan, index: int) -> str:
    panels = page.panels
    for other in [*reversed(panels[:index]), *panels[index + 1 :]]:
        beat = (other.source_beat or "").strip()
        if not beat and other.shot_decision:
            beat = (other.shot_decision.source_beat or "").strip()
        if beat:
            return beat
    return ""


async def _resolve_ungrounded_orphans(
    state: AgentState, pages: ComicPagePlanSet, chat, *, prune_ungrounded: bool = False
) -> list[str]:
    """Re-anchor filler insets to a sibling beat, then drop any still ungrounded."""
    reanchored: list[PagePanelSpec] = []
    for page in pages.pages:
        for index, spec in enumerate(page.panels):
            if not _ungrounded_orphan(spec):
                continue
            beat = _neighbor_source_beat(page, index)
            if not beat:
                continue
            if not (spec.source_beat or "").strip():
                spec.source_beat = beat
            if not (spec.action or "").strip():
                spec.action = beat
            spec.shot_decision = None
            reanchored.append(spec)
    if reanchored and chat is not None:
        try:
            await grounding.ground_shots(state, reanchored, chat)
        except grounding.GroundingFailure:
            pass
        for spec in reanchored:
            if spec.shot_decision and spec.shot_decision.grounded:
                spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    dropped = (
        _drop_ungrounded_incomplete(pages) if prune_ungrounded else _drop_ungrounded_orphans(pages)
    )
    if dropped:
        known = {spec.panel_id for page in pages.pages for spec in page.panels}
        state.panels = [art for art in state.panels if art.panel_id in known]
        state.lettering = []
        state.structure = None
    return dropped


def _repair_exhausted_incomplete(state: AgentState, spec: PagePanelSpec) -> None:
    """After gap repair is exhausted, fill a bound cast and repair outside-moment blocking."""
    if not _incomplete(spec) or not _gap_repair_exhausted(state):
        return
    grounding.repair_incomplete_bound_shot(state, spec)
    if spec.shot_decision and spec.shot_decision.complete:
        spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)


def _pending_panel_id(state: AgentState) -> str:
    if state.pages is None:
        return ""
    for page in state.pages.pages:
        for spec in page.panels:
            _repair_exhausted_incomplete(state, spec)
            art = state.panel(spec.panel_id)
            if not _incomplete(spec) and (art is None or not art.path):
                return spec.panel_id
    return ""


def _undrawn_ready(state: AgentState) -> list[str]:
    if not state.pages or not state.remaining_images():
        return []
    drawn = set(state.rendered_panel_ids())
    ready = []
    for page in state.pages.pages:
        for spec in page.panels:
            _repair_exhausted_incomplete(state, spec)
            if (
                spec.panel_id not in drawn
                and spec.shot_decision
                and spec.shot_decision.complete
                and grounding.current(state, spec)
            ):
                ready.append(spec.panel_id)
    return ready


def _review_reserve(state: AgentState, panel_id: str = "") -> int:
    # One director decision and the two mandatory checks per affordable first draw,
    # plus two checks for every other drawn panel that still lacks a verdict.
    pending_draws = min(state.remaining_images(), len(_undrawn_ready(state)))
    unreviewed = sum(
        1
        for art in state.panels
        if art.path and art.consistent is None and art.panel_id != panel_id
    )
    return 3 * pending_draws + 2 * unreviewed


def _incomplete_other_ids(state: AgentState, panel_id: str) -> list[str]:
    if state.pages is None:
        return []
    return [
        spec.panel_id
        for page in state.pages.pages
        for spec in page.panels
        if spec.panel_id != panel_id and _incomplete(spec)
    ]


def _finish_chat_reserve(state: AgentState) -> int:
    """Director turns still needed to letter, check, export and finish."""
    if state.export_path:
        return 1
    return 4


def _redraw_refusal(state: AgentState, panel_id: str, art: PanelArt) -> str:
    """Keep redraws behind first draws and initial reviews of every other panel."""
    planned = state.planned_panel_ids()
    only_remaining = len(planned) == 1 and planned[0] == panel_id
    if ready := [key for key in _undrawn_ready(state) if key != panel_id]:
        return f"render_panel {ready[0]} before redrawing {panel_id}; draw ready panels first"
    if unreviewed := _unreviewed_other_panel_ids(state, panel_id):
        if art.redraws >= 1:
            shown = ", ".join(unreviewed[:3])
            return (
                f"{panel_id} already has a redraw; finish or review the other planned "
                f"panel(s) before another redraw ({shown}). Next: "
                f"{_redraw_hint(state, [panel_id])}. Do not spend the image "
                "budget on one panel while other panels are unreviewed"
            )
        return f"review_panel {unreviewed[0]} before redrawing {panel_id}"
    incomplete = _incomplete_other_ids(state, panel_id)
    if incomplete and not only_remaining and not _gap_repair_exhausted(state):
        shown = ", ".join(incomplete[:3])
        return (
            f"{panel_id} cannot redraw while other planned panel(s) remain incomplete "
            f"({shown}); finish ready draws and reviews, then repair the gaps"
        )
    remaining = state.remaining_chats()
    if remaining is not None and remaining < 2:
        return f"{panel_id} cannot redraw without 2 chat calls to review the replacement"
    if art.redraws >= 1:
        remaining = state.remaining_chats()
        need = 2 + _finish_chat_reserve(state)
        if remaining is not None and remaining < need:
            return (
                f"{panel_id} already has a redraw; remaining chat is needed to review "
                "panels or finish structure, lettering and export"
            )
        pending = _pending_other_panel_ids(state, panel_id)
        if pending:
            shown = ", ".join(pending[:3])
            return (
                f"{panel_id} already has a redraw; finish or review the other planned "
                f"panel(s) before another redraw ({shown}). Next: "
                f"{_redraw_hint(state, [panel_id])}. Do not spend the image "
                "budget on one panel while other panels are unreviewed"
            )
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


def _unreviewed_redraws(state: AgentState) -> list[str]:
    """Panels whose current bytes came from a redraw and have no verdict yet."""
    planned = set(state.planned_panel_ids())
    return [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned and art.path and art.redraws > 0 and art.consistent is None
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


def _blocked_redraws(state: AgentState) -> tuple[list[str], str]:
    """Panels whose current art must not be lettered or exported.

    A panel still marked for redraw, or a redraw that has not been reviewed,
    stays unresolved after the image budget or the per-panel redraw limit is
    spent. Exhausting that budget means the defect cannot be repaired in this
    run. It does not make the rejected art acceptable.
    """
    pending = _pending_redraws(state)
    if pending:
        return pending, "still marked for redraw; " + _redraw_hint(state, pending)
    unresolved = [
        panel_id
        for panel_id in _unresolved_redraws(state)
        if not (art := state.panel(panel_id)) or not art.user_accepted
    ]
    if unresolved:
        return unresolved, (
            "still marked for redraw; image budget or per-panel redraw limit "
            "exhausted, rejected art cannot be accepted"
        )
    unreviewed = _unreviewed_redraws(state)
    if unreviewed:
        return unreviewed, "was redrawn but has no review verdict yet"
    for page in state.pages.pages if state.pages else ():
        for spec in page.panels:
            if _incomplete(spec):
                return [spec.panel_id], "has an incomplete source shot"
            art = state.panel(spec.panel_id)
            if not art or not art.path:
                continue
            if not (spec.action or spec.shot_decision or art.prompt or art.reviewed_shot):
                # Standalone lettering of imported art with no director shot.
                continue
            if art.user_accepted:
                try:
                    _png_data_url(Path(art.path))
                except OSError:
                    return [spec.panel_id], "reviewed image missing or unreadable"
                continue
            if not grounding.current(state, spec) or not spec.shot_decision.complete:
                return [spec.panel_id], "needs a source-grounded shot and review"
            if art.consistent is not True or not art.reviewed_shot:
                return [spec.panel_id], "has no accepted image review (review coverage incomplete)"
            try:
                image = _png_data_url(Path(art.path))
            except OSError:
                return [spec.panel_id], "reviewed image missing or unreadable"
            if art.reviewed_shot != _review_key(spec.shot_decision, image):
                return [spec.panel_id], "image or shot changed after review"
    return [], ""


def _redraw_hint(state: AgentState, pending: list[str]) -> str:
    first = pending[0]
    if ready := _undrawn_ready(state):
        return f"render_panel {ready[0]} before redrawing {first}"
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
                if spec.panel_id == panel_id or spec.panel_id in pending or _incomplete(spec):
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
    r"hat|boots|shoes|clothes|clothing|gown|robe|wardrobe|outfit|apron|pinafore|"
    r"collar|patch)\b|穿着|身穿|衣服|外套|裙子|围裙|衣领|补丁",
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
    r"minor detail|not a defect|no issue|okay|good|as expected|faithful|"
    r"single continuous (?:scene|panel|image)(?:\s+with\s+no\s+split\s+panels?)?|"
    r"no split panels?)\b"
    r"|一致|正确|匹配|没问题|细节"
)
_HIDE_HEAD_NOTE_RE = re.compile(
    r"(?i)\b(?:hide|conceal|cover|obscure|shadow|shade)\b[^.;,]{0,50}"
    r"\b(?:head|face|hair)\b"
    r"|\b(?:head|face|hair)\b[^.;,]{0,50}\b(?:hidden|in shadow|covered|obscured)\b"
    r"|\b(?:in|into)\s+(?:deep\s+)?shadow\b|\bshadowed\b"
    r"|遮住.{0,12}(?:头|脸|头发)|(?:头|脸|头发).{0,12}(?:阴影|遮住|藏起)|阴影"
)
_PRINT_MEDIA = re.compile(
    r"(?i)(?:papers?|books?)\b|\b(?:print(?:ed|ing)?|pages?|broadsheets?|magazines?|"
    r"posters?|pamphlets?|flyers?|leaflets?|periodicals?|headlines?|signage|signs?|"
    r"plaques?|labels?|fixtures?)\b"
    r"|印刷|出版物|刊物|书页|海报|杂志|招牌|报刊|牌匾|门牌"
)
_BLANK_RULE = "keep every surface free of readable marks"
_WORDLESS_RULE = "wordless comic art, plain unadorned walls, no speech bubbles, no text"
_PRINT_RULE = (
    "completely blank, unmarked paper with an empty clean surface and zero "
    "handwriting, ink lines, or printed letters"
)
_NEWSPAPER_RULE = "indistinct gray print columns on the newspaper, no readable letters"
_NEWSPAPER_MASTHEAD_RULE = (
    "folded newspaper with abstract gray column lines only, "
    "zero masthead title or readable headlines"
)
_PAPER_PRINT_RULE = (
    "blurred indistinct gray print texture only, NO legible numbers, NO digits, "
    "NO words on the paper"
)
_NEWSPAPER_PROP = re.compile(r"(?i)\bnewspapers?\b|报纸|报刊")
_STAGE_TAG = re.compile(r"@(?:child|teen|adult|elder|\d+)\b", re.I)
_PERSON_STAGE_TAG = re.compile(r"(person [A-Z])@(?:child|teen|adult|elder|\d+)\b", re.I)
_FIXTURE_RULE = _WORDLESS_RULE
_PUBLIC_SIGN_RULE = "plain unadorned surfaces"
_COLOR_LOCK = "full-color comic art, consistent warm color palette"
_COLD_NIGHT_COLOR_LOCK = (
    "full-color comic art, cold dim dark winter-night lighting, cool blue-grey shadow palette"
)
_COLD_DARK_NIGHT_RE = re.compile(
    r"(?i)\b(?:freezing|frozen|winter\s+night|january\s+night|cold\s+night|"
    r"icy\s+night|cold,\s*(?:dark|hard))\b|寒夜|严冬|冰冷.{0,12}(?:夜|走廊|地板)|冻僵"
)
_MONOCHROME_STYLE = re.compile(
    r"(?i)\b(?:black[- ]and[- ]white|monochrome|grayscale|greyscale|pencil sketch)\b"
)
_WRITTEN_PROP = re.compile(
    r"(?i)\b(?:letters?|envelopes?|newspapers?|books?|notes?|packets?)\b"
    r"|信封|报纸|书信|信纸"
)
_ERA_OUTFIT = (
    "render each stated outfit as clothing appropriate to the stated era and place; "
    "casual or athletic clothing stays era-appropriate and must not become modern streetwear; "
    "a culturally dependent garment follows that era and place"
)
_SCRIPT_RULE = "faint unreadable texture"
_HORIZONTAL_SCRIPT_RULE = "faint unreadable texture"
_INK_SCRIPT_RULE = (
    "blank unlettered paper with an empty clean surface, zero handwriting, "
    "ink lines, or printed letters, no readable words"
)
_ABSTRACT_INK_RULE = (
    "blank unlettered paper with faint out-of-focus texture only, "
    "zero letters, words, or handwriting, no readable words"
)
_WRITTEN_INK_REDRAW_RULE = (
    "abstract illegible dark ink strokes / unreadable scribbled texture suggesting "
    "handwriting, with zero readable letters, words, or recognizable characters"
)
_UNMARKED_ENVELOPE_RULE = (
    "plain unmarked white envelope with no handwriting, no address, no signature, no marks"
)
_LETTER_EYES_CLOSEUP_RULE = (
    "tight close-up of the reader's surprised, softened eyes looking down at "
    "the top edge of the opened letter"
)
_HANDWRITTEN_MANUSCRIPT = re.compile(
    r"(?i)\b(?:handwrit(?:ing|ten)|hand-written|manuscript|scrawled|scribbled|"
    r"ink strokes?|dense\s+\w+\s+handwrit|slanting\s+\w+\s+handwrit)\b"
    r"|手写|笔迹|字迹|信纸|信封|潦草|草草"
)
_CONCEALED_STATIONERY = re.compile(
    r"(?i)\b(?:folded|sealed|closed|unopened)\s+(?:letter|envelope|note|packet)s?\b"
    r"|密封|未拆封"
)


_EXPLICIT_BLANK_SURFACE = re.compile(
    r"(?i)\b(?:blank|unmarked)\b|\b(?:no stamp|no signature|no return address)\b"
    r"|空白|没写字|没有字|无署名|没有写上寄信人的地址|连个签名也没有"
)


def _explicit_blank_surface(spec: PagePanelSpec, note: str = "") -> bool:
    """The panel action itself asks for a blank or unmarked paper surface."""
    shot = spec.shot_decision
    drawn = " ".join(
        part
        for part in (
            spec.action,
            unquoted(shot.action) if shot and shot.grounded else "",
            note,
        )
        if part
    )
    source = " ".join(
        part
        for part in (
            spec.source_beat or "",
            shot.source_beat if shot and shot.grounded else "",
        )
        if part
    )
    if handwritten_marks(drawn) or re.search(
        r"(?i)\b(?:scrawled|scribbled|cursive|handwrit(?:ing|ten))\b", drawn
    ):
        return False
    blob = f"{drawn} {source}"
    if not _EXPLICIT_BLANK_SURFACE.search(blob):
        return False
    envelope = bool(re.search(r"(?i)\benvelopes?\b|信封", blob))
    if re.search(r"(?i)\bno return address\b", blob) and not envelope:
        return bool(
            re.search(
                r"(?i)\b(?:blank|unmarked|no stamp|no signature)\b"
                r"|空白|没写字|没有字|无署名|没有写上寄信人的地址|连个签名也没有",
                blob,
            )
        )
    return True


def _requires_blank_paper(spec: PagePanelSpec, note: str = "") -> bool:
    """The panel itself asks for blank paper, an unmarked prop, or no writing."""
    shot = spec.shot_decision
    action = spec.action
    setting = spec.setting_ref
    source = spec.source_beat or ""
    flagged = False
    extra = " ".join(part for part in (spec.lettering_notes, note) if part)
    if shot and shot.grounded:
        # The frozen shot is the authority. A planner line that only asked for
        # handwriting is not evidence that a rewritten blank chart is marked.
        action = unquoted(shot.action)
        setting = unquoted(shot.setting)
        source = shot.source_beat or source
        flagged = shot.blank_paper
    else:
        extra = " ".join(part for part in (spec.action, extra) if part)
    return surface_is_blank(action, setting, source, flagged=flagged, extra=extra)


_LAYOUT_PAGE_REF_RE = re.compile(
    r"(?i)(?:\b(?:inside|on|at|across|along|from|to|of|near)\s+the\s+page(?:['’]s)?\s+"
    r"(?:left|right|top|bottom|upper|lower|center|centre|middle|margin|edge|corner|border|gutter|layout|grid|width|height)\b"
    r"|\bpage(?:['’]s)\s+(?:left|right|top|bottom|upper|lower|center|centre|middle|margin|edge|corner|border|gutter|layout)\b"
    r"|\b(?:comic|manga|manhua|inset|splash|full|half|double|panel)\s+page(?:['’]s)?\b"
    r"|\bpage\s+\d+\b)"
)


def _strip_layout_page_refs(text: str) -> str:
    """Strip comic-page layout phrases like 'inside the page's left edge' before paper checks."""
    return _LAYOUT_PAGE_REF_RE.sub(" ", text or "")


def _shot_has_paper_prop(spec: PagePanelSpec, note: str = "") -> bool:
    """Blank-paper boilerplate belongs only on a shot that actually shows paper."""
    shot = spec.shot_decision
    if shot and shot.grounded:
        parts = (unquoted(shot.action), unquoted(shot.setting), spec.action, spec.setting_ref, note)
    else:
        parts = (spec.action, spec.setting_ref, spec.lettering_notes, note)
    blob = " ".join(part for part in parts if part)
    blob = _strip_layout_page_refs(blob)
    blob = re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " ", blob)
    return bool(_PAPER_PROP.search(blob))


def _strip_stage_tags(text: str) -> str:
    """Drop malformed ``@child`` suffixes from person placeholders and names."""
    cleaned = _PERSON_STAGE_TAG.sub(r"\1", text or "")
    return _STAGE_TAG.sub("", cleaned)


def _punctuation_only(text: str) -> bool:
    blob = (text or "").strip()
    if not blob:
        return True
    return not re.search(r"[A-Za-z0-9\u3400-\u9fff]", blob)


_BARE_SETTING_VERB = re.compile(
    r"(?i)^(?:stands?|standing|sits?|sitting|walks?|walking|looks?|looking|"
    r"holds?|holding|waits?|waiting|reads?|reading)$"
)


def _usable_setting_text(text: str) -> bool:
    """A setting names a place. Empty brackets and a bare verb are not a location."""
    blob = _normalize_t2i_punctuation(text or "")
    blob = re.sub(r"\(\s*\)", "", blob).strip(" ,;:.-")
    if not blob or _punctuation_only(blob) or _BARE_SETTING_VERB.match(blob):
        return False
    return _english_visual_text(blob)


_FULLWIDTH_PUNCT = str.maketrans(
    {
        "（": "(",
        "）": ")",
        "，": ",",
        "。": ".",
        "；": ";",
        "：": ":",
        "！": "!",
        "？": "?",
        "、": ",",
        "【": "[",
        "】": "]",
    }
)
_TRUNCATED_VISUAL_RE = re.compile(
    r"(?i)\b(?:as if|as though|because|when|while|and|or|but|with|to|the|a|an|"
    r"described as|described|implying|as)\s*[.]?$"
)
_HOLD_LETTER_CLAUSE_RE = re.compile(
    r"(?i)(?:^|[.;]\s*)?(?:[A-Z][\w.]*\s+)?holds the letter and envelope\.?"
)


def _normalize_t2i_punctuation(text: str) -> str:
    """ASCII-normalize full-width CJK punctuation and collapse extra whitespace."""
    blob = (text or "").translate(_FULLWIDTH_PUNCT)
    blob = re.sub(r"\(\s+", "(", blob)
    blob = re.sub(r"\s+\)", ")", blob)
    blob = re.sub(r"\s+", " ", blob)
    return blob.strip()


def _truncated_visual_clause(text: str) -> bool:
    blob = (text or "").strip()
    return bool(blob) and bool(_TRUNCATED_VISUAL_RE.search(blob))


def _strip_dangling_look_clause(text: str) -> str:
    """Drop a trailing look clause that stops mid-sentence."""
    blob = (text or "").strip()
    if not blob:
        return blob
    clauses = [part.strip(" ,;，；") for part in re.split(r"[;；]", blob) if part.strip(" ,;，；")]
    while clauses and _truncated_visual_clause(clauses[-1]):
        clauses.pop()
    if ";" in blob or "；" in blob:
        return "; ".join(clauses)
    return clauses[0] if len(clauses) == 1 else ", ".join(clauses)


def _join_prompt_clauses(parts: list[str] | tuple[str, ...]) -> str:
    """Join prompt or correction clauses, dropping empties and doubled semicolons."""
    cleaned: list[str] = []
    for part in parts:
        text = re.sub(r"\s+", " ", str(part or "")).strip()
        text = re.sub(r"(?:;\s*)+", "; ", text).strip(" ;")
        if text:
            cleaned.append(text)
    return "; ".join(cleaned)


def _split_prompt_sentences(text: str) -> list[str]:
    """Split on sentence periods without breaking abbreviations like 'c.'."""
    blob = text or ""
    parts: list[str] = []
    start = 0
    index = 0
    while index < len(blob):
        if blob[index] == "." and index + 1 < len(blob) and blob[index + 1].isspace():
            word_end = index
            word_start = word_end
            while word_start > 0 and blob[word_start - 1].isalpha():
                word_start -= 1
            if word_end - word_start <= 1:
                index += 1
                continue
            parts.append(blob[start : index + 1])
            index += 1
            while index < len(blob) and blob[index].isspace():
                index += 1
            start = index
            continue
        index += 1
    if start < len(blob):
        parts.append(blob[start:])
    return parts


def _dedupe_prompt_clauses(text: str) -> str:
    """Drop empty semicolon/comma segments and identical repeated clauses."""
    blob = text or ""
    if not blob:
        return blob
    blob = re.sub(r"(?:;\s*){2,}", "; ", blob)
    blob = re.sub(r"(?:,\s*){2,}", ", ", blob)
    sentences: list[str] = []
    seen_sentences: set[str] = set()
    for sentence in _split_prompt_sentences(blob):
        piece = sentence.strip()
        trailing_period = piece.endswith(".")
        piece = piece.rstrip(".")
        if not piece:
            continue
        clauses: list[str] = []
        seen_clauses: set[str] = set()
        for clause in piece.split(";"):
            item = re.sub(r"\s+", " ", clause).strip(" ,;")
            if not item:
                continue
            key = item.casefold()
            if key in seen_clauses:
                continue
            seen_clauses.add(key)
            clauses.append(item)
        if not clauses:
            continue
        rebuilt = "; ".join(clauses)
        if trailing_period:
            rebuilt += "."
        sentence_key = rebuilt.casefold().rstrip(".")
        if sentence_key in seen_sentences:
            continue
        seen_sentences.add(sentence_key)
        sentences.append(rebuilt)
    cleaned = " ".join(sentences)
    cleaned = re.sub(r"(?:;\s*){2,}", "; ", cleaned)
    cleaned = re.sub(r"(?:,\s*){2,}", ", ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" ;,")


def _strip_injected_hold_from_setting(text: str) -> str:
    """Setting lines describe the environment, never a held-letter action."""
    blob = _HOLD_LETTER_CLAUSE_RE.sub(" ", text or "")
    blob = re.sub(r"\s+", " ", blob)
    return blob.strip(" ,;:.-")


_DOUBLED_WORD_RE = re.compile(
    r"(?i)\b(the|a|an|of|to|in|on|at|with|and|or|from|by|for|his|her|their)\s+\1\b"
)
_SPEECH_BUBBLE_TERM_RE = re.compile(
    r"(?i)\b(?:speech|dialogue|dialog|word|thought)\s+(?:bubbles?|balloons?)\b"
    r"|\bcaption\s+box(?:es)?\b"
    r"|对话气泡|气泡框|对话框|旁白框|文字框|气泡"
)
_NEGATIVE_SPEECH_BUBBLE_RE = re.compile(
    r"(?i)^\s*(?:no|without|zero|never|avoid)\s+(?:any\s+)?"
    r"(?:speech|dialogue|dialog|word|thought)\s+(?:bubbles?|balloons?)"
    r"|^\s*(?:no|without|zero|never|avoid)\s+(?:any\s+)?caption\s+box(?:es)?"
)


def _dedupe_doubled_words(text: str) -> str:
    """Collapse duplicated articles/function words like `the the` or `a the` -> `the`."""
    blob = text or ""
    if not blob:
        return blob
    prev = None
    while prev != blob:
        prev = blob
        blob = _DOUBLED_WORD_RE.sub(r"\1", blob)
        blob = re.sub(r"(?i)\b(?:a|an)\s+(the)\b", r"\1", blob)
    return blob


def _strip_speech_bubble_clauses(text: str) -> str:
    """Remove positive clauses asking for speech bubbles / word balloons / caption boxes."""
    blob = (text or "").strip()
    if not blob or not _SPEECH_BUBBLE_TERM_RE.search(blob):
        return blob
    kept_sentences: list[str] = []
    for sentence in re.split(r"(?<=[;；.。])\s*", blob):
        piece = sentence.strip()
        if not piece:
            continue
        if not _SPEECH_BUBBLE_TERM_RE.search(piece) or _NEGATIVE_SPEECH_BUBBLE_RE.search(piece):
            kept_sentences.append(piece)
            continue
        subclauses = [part.strip() for part in re.split(r"\s*[,，]\s*", piece) if part.strip()]
        kept_subs: list[str] = []
        for sub in subclauses:
            if _SPEECH_BUBBLE_TERM_RE.search(sub) and not _NEGATIVE_SPEECH_BUBBLE_RE.search(sub):
                cleaned_sub = re.sub(
                    r"(?i)\b(?:with|and|while|where|as)?\s*"
                    r"(?:a\s+)?(?:small\s+|tiny\s+|large\s+)?"
                    r"(?:speech|dialogue|dialog|word|thought)\s+(?:bubbles?|balloons?)[^,;.]*",
                    " ",
                    sub,
                )
                cleaned_sub = re.sub(
                    r"(?i)\b(?:with|and|while|where|as)?\s*"
                    r"(?:a\s+)?(?:small\s+|tiny\s+|large\s+)?"
                    r"caption\s+box(?:es)?[^,;.]*",
                    " ",
                    cleaned_sub,
                )
                cleaned_sub = re.sub(
                    r"(?:带有|配有|加上|出现)?[^，。；,;]*(?:对话气泡|气泡框|对话框|旁白框|文字框|气泡)[^，。；,;]*",
                    " ",
                    cleaned_sub,
                )
                cleaned_sub = re.sub(r"\s+", " ", cleaned_sub).strip(" ,;:.，。；")
                if cleaned_sub and not _SPEECH_BUBBLE_TERM_RE.search(cleaned_sub):
                    kept_subs.append(cleaned_sub)
                continue
            kept_subs.append(sub)
        if kept_subs:
            rebuilt = ", ".join(kept_subs).strip(" ,;")
            if rebuilt:
                kept_sentences.append(rebuilt)
    cleaned = " ".join(kept_sentences)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"(?:;\s*){2,}", "; ", cleaned)
    return cleaned.strip(" ,;")


def _finalize_t2i_prompt(prompt: str) -> str:
    """ASCII-normalize punctuation on the assembled prompt; keep identity names."""
    cleaned = _normalize_t2i_punctuation(prompt or "")
    cleaned = _collapse_blank_paper_clauses(cleaned)
    cleaned = _strip_blank_paper_ink_texture(cleaned)
    cleaned = _dedupe_doubled_words(cleaned)
    return _dedupe_prompt_clauses(cleaned)


def _english_visual_text(text: str) -> bool:
    blob = _normalize_t2i_punctuation(text or "")
    return bool(blob) and not _CJK_RUN.search(blob) and not _punctuation_only(blob)


def _strip_raw_cjk(text: str) -> str:
    """Drop residual Chinese after translation; never the only cleaning step."""
    if not text or not _CJK_RUN.search(text):
        return _strip_stage_tags(text or "")
    cleaned = _normalize_t2i_punctuation(text)
    cleaned = _CJK_RUN.sub(" ", cleaned)
    cleaned = re.sub(r"[，。；：、！？]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*([,;:])\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"(?:[,;:]\s*){2,}", "; ", cleaned)
    return _strip_stage_tags(cleaned.strip(" ,;:.-"))


_CJK_VISUAL_PHRASES = (
    ("把那封摸上去挺厚的信拿过来", "picks up the thick letter"),
    ("摸上去挺厚的信", "thick letter"),
    ("拆开信封", "opens the envelope"),
    ("厚厚的信", "thick letter"),
    ("给你把门打开", "opens the door"),
    ("挡了你的道", "blocks the way"),
    ("想走进门去", "walks toward the door"),
    ("走进房间", "walks into the room"),
    ("走进", "walks into"),
    ("火车站", "train station"),
    ("售票窗口", "ticket window"),
    ("售票窗", "ticket window"),
    ("下了车", "steps down from the car"),
    ("我跟一个女同学去散了一会儿步", "walks with a classmate"),
    ("散了一会儿步", "walks for a while"),
    ("躺在他那窄小的儿童床上", "lies on the small child's bed"),
    ("窄小的儿童床", "small child's bed"),
    ("儿童床", "child's bed"),
    ("昏暗的书房", "a dim study"),
    ("昏暗的卧室", "a dim bedroom"),
    ("桌上放着", "on the desk"),
    ("三只风筝飞过跑道", "three kites fly over the runway"),
    ("从悬崖跃入上升气流", "leap from the cliff into the rising air"),
    ("借山崖边的热风腾空", "rise on the thermal beside the cliff"),
    ("拿起信纸", "picks up the letter paper"),
    ("近景", "close-up"),
    ("斜体潦草的字迹占据画面", "slanting messy handwriting fills the frame"),
    ("潦草的字迹", "messy handwriting"),
    ("字迹占据画面", "handwriting fills the frame"),
    ("拇指捏着信稿边缘", "thumb pinches the manuscript edge"),
    ("的拇指捏着信稿边缘", "thumb pinches the manuscript edge"),
    ("信稿边缘", "manuscript edge"),
    ("站在床边", "stands beside the bed"),
    ("坐在一把硬椅子上", "sits on a hard chair"),
    ("睡了三四个钟头", "sleeps"),
    ("信纸", "letter paper"),
    ("信封", "envelope"),
    ("书房", "study"),
    ("卧室", "bedroom"),
    ("门口", "doorway"),
    ("报纸", "newspaper"),
    ("点上一支雪茄", "lights a cigar"),
    ("雪茄", "cigar"),
    ("儿童", "child"),
    ("昏暗", "dim"),
)

_CJK_IDENTITY_PHRASES = (
    ("身上穿着校服", "wearing a dark period school dress"),
    ("单薄的衣裳", "thin plain cotton shift/dress"),
    ("校服罩裙", "dark period school dress"),
    ("校服", "dark period school dress"),
    ("总是穿着孝服", "always wears mourning clothes"),
    ("头发灰白", "gray-white hair"),
    ("鬓角已经花白", "temples already graying"),
    ("鬓角花白", "graying temples"),
    ("身材颀长", "tall slender figure"),
    ("小毛丫头", "young girl"),
    ("橙色滑翔连体服", "orange gliding jumpsuit"),
    ("银色竞速装", "silver racing suit"),
    ("小个子", "short stature"),
    ("白衬衫", "white shirt"),
    ("运动服", "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"),
    ("运动装", "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"),
    ("卷曲", "curly"),
    ("圆脸", "round face"),
    ("孝服", "mourning clothes"),
    ("灰白", "gray-white"),
    ("鬓角", "temples"),
    ("花白", "graying"),
    ("一件旧罩衣", "an old smock"),
    ("旧罩衣", "old smock"),
    ("光泽年轻的头发", "glossy youthful hair"),
    ("尖脸", "pointed face"),
    ("男仆", "manservant"),
    ("女仆", "maid"),
    ("老仆", "old servant"),
    ("仆人", "servant"),
    ("颀长", "tall and slender"),
)


def _english_identity_look(text: str) -> str:
    """Translate Visual Bible identity clauses and drop leftover CJK."""
    blob = (text or "").strip()
    if not blob:
        return ""
    cleaned = re.sub(r"[（(][^）)]*[\u3400-\u9fff][^）)]*[）)]", " ", blob)
    for source, english in _CJK_IDENTITY_PHRASES:
        cleaned = cleaned.replace(source, f" {english} ")
    if _CJK_RUN.search(cleaned):
        cleaned = _strip_raw_cjk(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*([,;:])\s*", r"\1 ", cleaned)
    return cleaned.strip(" ,;:.-")


_ELDERLY_NAME_RE = re.compile(
    r"(?i)\b(?:elder(?:ly)?|old servant|old man|old woman|"
    r"60s[-–]70s|white[- ]gray hair|white hair)\b"
    r"|老约翰|老仆|老人|白发|头发灰白|灰白"
)
_ELDERLY_FACE_CUES = {
    "female": "elderly woman in her 60s-70s, weathered lined wrinkled face, white-gray hair",
    "male": "elderly man in his 60s-70s, weathered lined wrinkled face, white-gray hair",
}


_YOUNG_GROUNDED_STAGES = {"child", "teen", "young_adult"}


def _elderly_subject(person: PanelPerson, *, name: str = "", role: str = "") -> bool:
    """True when this shot's stage or the person's name/role is elderly."""
    stage = (person.stage or "").strip().casefold()
    if stage in _YOUNG_GROUNDED_STAGES:
        return False
    if stage in {"elder", "elderly"}:
        return True
    blob = " ".join(
        part
        for part in (
            name,
            role,
            person.label,
            person.depicted_role,
            person.identity,
            person.face,
            person.hair,
        )
        if part
    )
    if re.search(r"(?:^|[\s,;])老", blob):
        return True
    return bool(_ELDERLY_NAME_RE.search(blob))


def _elderly_face_cue(person: PanelPerson) -> str:
    if person.gender == "female":
        return _ELDERLY_FACE_CUES["female"]
    return _ELDERLY_FACE_CUES["male"]


_POSSESSIVE_DOOR_RE = re.compile(
    r"(?i)\b(?:[A-Za-z]\.?|[A-Za-z][\w.-]{1,40}|person [A-Z]\.?)"
    r"(?:['’]s|\.'s|\.’s)\s+door\b"
)
_HALL_DOOR_RE = re.compile(
    r"(?i)\b(?:hallway|corridor|across the hall|doorway|landing)\b|走廊|门厅|门口"
)
_DOOR_SHOT_RE = re.compile(r"(?i)\b(?:doors?|doorways?|hallway|corridor|hall)\b|门|走廊")
_UNMARKED_DOOR_RULE = "plain unmarked wooden door with no nameplate or plaque"
_CALENDAR_PROP = re.compile(
    r"(?i)\b(?:calendars?|clocks?|signs?|plaques?|date blocks?|wall calendars?)\b"
    r"|日历|挂钟|招牌|门牌"
)
_CALENDAR_RULE = (
    "no readable numbers, letters, or labels — only abstract blank grid squares/tick marks"
)
_BLANK_SIGN_PHRASE = "a blank unmarked weathered wooden sign with no readable letters or words"
_SIGN_PHRASE_RE = re.compile(
    r"(?i)\b(?:(?:a|an|the)\s+)?"
    r"(?:(?:small|little|tiny|wooden|blank|unmarked|weathered|for[- ]rent|rental)\s+)*"
    r"(?:signs?|placards?|posters?)\b"
    r"|\b(?:a |an |the )notices?\b"
    r"|\bfor[- ]rent\b|\bfor rent\b"
    r"|招租的?条子|招租|告示牌?"
)
_SCENERY_WORKER_CLAUSE_RE = re.compile(
    r"(?i)(?:^|[;,.]\s*)(?:the\s+)?(?:painters?(?:\s+and\s+workers?)?|"
    r"workers?(?:\s+and\s+painters?)?|cleaners?|paperhangers?|decorators?|"
    r"people)\s+(?:move|moving|work|working|bustle|bustling)\s+around[^;.]*"
    r"|油漆匠|粉刷匠|清洁工|裱糊匠"
)
_MISSING_BACKGROUND_WORK_RE = re.compile(
    r"(?i)\b(?:painters?|workers?|cleaners?|paperhangers?|decorators?|"
    r"background (?:people|figures|workers|painters))\b.{0,40}\bmissing\b"
    r"|\bmissing\b.{0,40}\b(?:painters?|workers?|cleaners?|paperhangers?)\b"
    r"|油漆匠|粉刷匠|工人"
)
_SCENERY_ACTION_MISMATCH_RE = re.compile(
    r"(?i)visible action missing or different from the shot|"
    r"the observed action contradicts the shot|"
    r"observations disagree with the image or shot"
)


def _scene_name_labels(state: AgentState, shot: ShotDecision | None = None) -> list[str]:
    labels: list[str] = []
    if shot is not None:
        labels.extend(shot.people)
        labels.extend(person.label for person in shot.people.values() if person.label)
    for row in [*state.characters, *state.bible.values()]:
        labels.append(row.name)
        labels.extend(row.aliases)
    return [label.strip() for label in labels if label and label.strip()]


def _person_tag_for_label(label: str, state: AgentState, shot: ShotDecision | None) -> str:
    """Map a character label onto ``person A`` / ``person B`` when the shot knows them."""
    if shot is None or not label:
        return ""
    tags, _neutral = drawing_references(state, shot)
    folded = label.casefold()
    for name, tag in tags.items():
        if name.casefold() == folded:
            return tag
        person = shot.people.get(name)
        if person is not None and (person.label or "").casefold() == folded:
            return tag
    row = bible_row(state, label)
    if row is not None and row.name in tags:
        return tags[row.name]
    return ""


def _possessive_person_repl(
    label: str, state: AgentState, shot: ShotDecision | None, *, hall: bool
) -> str:
    tag = _person_tag_for_label(label, state, shot)
    if tag:
        return f"{tag}'s"
    return "the apartment's" if hall else "this person's"


def _neutralize_possessive_refs(
    text: str, state: AgentState, shot: ShotDecision | None = None
) -> str:
    """Replace character-name possessives with person tags, never ``the the``."""
    blob = text or ""
    if not blob:
        return blob
    hall = bool(_HALL_DOOR_RE.search(blob))
    door_repl = "the apartment door" if hall else "the closed wooden door"
    blob = _POSSESSIVE_DOOR_RE.sub(door_repl, blob)
    labels = sorted(set(_scene_name_labels(state, shot)), key=len, reverse=True)
    for label in labels:
        escaped = re.escape(label)
        repl = _possessive_person_repl(label, state, shot, hall=hall)
        blob = re.sub(
            rf"(?i)(?<!\w)(?:the\s+)?{escaped}(?:\.)?(?:['’]s)\b",
            repl,
            blob,
        )
        blob = re.sub(rf"(?i)(?<!\w){escaped}\.(?:['’]s)\b", repl, blob)
    girl_tag = ""
    novelist_tag = ""
    if shot is not None:
        ranked: list[tuple[int, str]] = []
        narrator = grounding._narrator_bible_name(state)
        for name, person in shot.people.items():
            tag = _person_tag_for_label(name, state, shot)
            if not tag:
                continue
            gender = person.gender or ""
            female = gender == "female" or grounding.classmate_name(name) or "女孩" in name
            if not female:
                continue
            role = ""
            row = bible_row(state, name)
            if row is not None:
                role = row.role or ""
            motherish = bool(
                re.search(r"(?i)\b(?:mother|widow|parent)\b|母亲|寡妇", f"{name} {role}")
            )
            narratorish = bool(
                name == narrator
                or "女孩" in name
                or "陌生女人" in name
                or "叙述者" in name
                and "母亲" not in name
            )
            young = person.stage in YOUNG or (
                person.age is not None and grounding.stage_for_grounded_age(person.age) in YOUNG
            )
            score = (4 if narratorish else 0) + (2 if young else 0) + (-10 if motherish else 1)
            ranked.append((score, tag))
        if ranked:
            best_score, best_tag = max(ranked, key=lambda item: item[0])
            if best_score >= 0:
                girl_tag = best_tag
        for name in shot.people:
            tag = _person_tag_for_label(name, state, shot)
            if not novelist_tag and (
                _is_literary_identity(name, "")
                or "novelist" in name.casefold()
                or name in {"R", "R."}
            ):
                novelist_tag = tag
    if girl_tag:
        blob = re.sub(r"(?i)\b(?:the\s+)?(?:teen\s+)?girl['’]s\b", f"{girl_tag}'s", blob)
        blob = re.sub(r"(?i)\b(?:the\s+)?teen\s+girl\b", girl_tag, blob)
        blob = re.sub(r"(?i)\b(?:the\s+)?girl\b", girl_tag, blob)
        blob = blob.replace("女孩的", f"{girl_tag}'s ")
        blob = blob.replace("女孩", girl_tag)
    if novelist_tag:
        blob = re.sub(
            r"(?i)\b(?:the\s+)?(?:young\s+)?novelist(?:['’]s)\b",
            f"{novelist_tag}'s",
            blob,
        )
    blob = re.sub(r"(?i)\bthe the\b", "the", blob)
    return re.sub(r"\s+", " ", blob).strip()


def _cjk_visual_keywords(text: str, *, setting: bool = False) -> str:
    """Compose a short English visual clause from remaining Chinese cues."""
    blob = text or ""
    bits: list[str] = []
    if re.search(r"信|信封|信纸", blob):
        bits.append("a letter and envelope" if setting else "holds the letter and envelope")
    if re.search(r"报纸", blob):
        bits.append("looks at the newspaper")
    if re.search(r"雪茄", blob):
        bits.append("holds a lit cigar")
    if re.search(r"儿童床|床", blob):
        bits.append("beside the bed")
    if re.search(r"躺", blob):
        bits.append("lies down")
    if re.search(r"睡", blob):
        bits.append("sleeps")
    if re.search(r"双臂抱紧|抱紧自己|抱紧双臂|抱臂", blob):
        bits.append("hugging herself tightly with both arms")
    if re.search(r"窥视孔|小窗孔", blob):
        bits.append("peering through a brass peephole in the closed door")
    if re.search(r"抱书|拿着.{0,4}书", blob):
        bits.append("holding a closed book")
    if re.search(r"静坐|坐", blob):
        bits.append("sitting quietly")
    if re.search(r"站", blob):
        bits.append("stands")
    if re.search(r"冰冷.{0,4}门道|黑咕隆咚.{0,4}门道|门道", blob):
        bits.append("in a cold dark doorway hallway")
    elif re.search(r"门", blob):
        bits.append("at the door")
    if re.search(r"寒风|冷风", blob):
        bits.append("with cold wind blowing from outside")
    if re.search(r"书房", blob):
        bits.append("in the study")
    if re.search(r"卧室", blob):
        bits.append("in the bedroom")
    if re.search(r"桌", blob):
        bits.append("at the desk")
    if re.search(r"散步|走", blob):
        bits.append("walks")
    if re.search(r"风筝", blob):
        bits.append("kites fly")
    if re.search(r"跑道", blob):
        bits.append("over the runway")
    if re.search(r"悬崖|山崖", blob):
        bits.append("from the cliff")
    if re.search(r"跃|腾空|飞", blob):
        bits.append("leap into the air")
    return ", ".join(dict.fromkeys(bits))


def _translate_cjk_visual(text: str, *, setting: bool = False) -> str:
    """Rewrite Chinese visual action/setting into concise English prose."""
    blob = _strip_stage_tags(text or "")
    if not blob or not _CJK_RUN.search(blob):
        return _normalize_t2i_punctuation(blob)
    translated = blob
    for source, english in _CJK_VISUAL_PHRASES:
        translated = translated.replace(source, f" {english} ")
    if _CJK_RUN.search(translated):
        keywords = _cjk_visual_keywords(blob, setting=setting)
        latin = _strip_raw_cjk(translated)
        if keywords:
            translated = " ".join(part for part in (latin, keywords) if part)
        else:
            translated = latin
    translated = _normalize_t2i_punctuation(translated)
    translated = re.sub(r"[，。；：、！？]+", " ", translated)
    translated = re.sub(r"\s+", " ", translated)
    translated = re.sub(r"\s*([,;:])\s*", r"\1 ", translated)
    return _strip_stage_tags(translated.strip(" ,;:.-"))


def _without_spoken_dark_marks(text: str) -> str:
    """Keep ink-stroke wording on paper; never leave marks floating by a mouth."""
    blob = text or ""
    if not re.search(r"(?i)indecipherable dark marks", blob):
        return blob
    paper = bool(
        _PAPER_SURFACE.search(blob) or _WRITTEN_PROP.search(blob) or _PAPER_PROP.search(blob)
    )
    near_mouth = bool(re.search(r"(?i)\b(?:mouth|lips?|speak(?:s|ing)?|says?)\b", blob))
    if paper and not near_mouth:
        return blob
    cleaned = _SPOKEN_DARK_MARKS.sub(" ", blob)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:.-")


def _keep_english_or_translate(text: str, fallback: str = "", *, setting: bool = False) -> str:
    """Prefer English visual prose; translate leftover CJK; never emit punctuation-only."""
    original = text or ""
    cleaned = _normalize_t2i_punctuation(_strip_stage_tags(_without_spoken_dark_marks(original)))
    fallback_clean = _normalize_t2i_punctuation(
        _strip_stage_tags(_without_spoken_dark_marks(fallback or ""))
    )
    english_fallback = fallback_clean if _english_visual_text(fallback_clean) else ""
    if setting:
        cleaned = re.sub(r"\(\s*\)", "", cleaned).strip(" ,;:.-")
        fallback_clean = re.sub(r"\(\s*\)", "", fallback_clean).strip(" ,;:.-")
        english_fallback = fallback_clean if _usable_setting_text(fallback_clean) else ""
        if not _usable_setting_text(cleaned):
            return english_fallback
    source_had_cjk = bool(_CJK_RUN.search(original) or _CJK_RUN.search(cleaned))
    if _english_visual_text(cleaned) and not _truncated_visual_clause(cleaned):
        chosen = _strip_injected_hold_from_setting(cleaned) if setting else cleaned
        if setting and not _usable_setting_text(chosen):
            return english_fallback
        return chosen
    if source_had_cjk:
        grounded_english_setting = ""
        if setting:
            eng_parts = [
                seg.strip(" ,;:.-")
                for seg in re.split(r"[;；]", cleaned)
                if seg.strip(" ,;:.-") and not _CJK_RUN.search(seg)
            ]
            candidate = "; ".join(eng_parts)
            if candidate and _usable_setting_text(candidate):
                grounded_english_setting = candidate
        if grounded_english_setting:
            chosen = grounded_english_setting
        elif english_fallback:
            chosen = english_fallback
        else:
            translated = _translate_cjk_visual(cleaned or original, setting=setting)
            if _english_visual_text(translated) and not _truncated_visual_clause(translated):
                chosen = translated
            else:
                residual = _strip_raw_cjk(translated or cleaned)
                if _english_visual_text(residual):
                    chosen = residual
                else:
                    chosen = english_fallback
        if not setting and _collapsed_action_prose(chosen) and english_fallback:
            chosen = english_fallback
        if setting:
            chosen = _strip_injected_hold_from_setting(chosen)
            return chosen if _usable_setting_text(chosen) else english_fallback
        return chosen
    # Blank-paper rewriting may empty an English line on purpose. Do not put
    # the uncleaned planner sentence back in that case.
    if _punctuation_only(cleaned):
        return ""
    chosen = _normalize_t2i_punctuation(cleaned)
    if setting:
        chosen = _strip_injected_hold_from_setting(chosen)
        return chosen if _usable_setting_text(chosen) else english_fallback
    return chosen


def _drawable_scene_text(text: str, fallback: str = "", *, setting: bool = False) -> str:
    """Keep English or grounded visual action; translate leftover Chinese scene text."""
    return _keep_english_or_translate(text, fallback, setting=setting)


def _paper_scene_text(spec: PagePanelSpec, note: str = "") -> str:
    """Planner English and the frozen shot both describe the paper prop."""
    shot = spec.shot_decision
    inset = _is_inset_panel(spec)
    spec_action = _scene_action(spec) if inset else spec.action
    parts = [spec_action, spec.setting_ref, spec.source_beat, spec.lettering_notes, note]
    if shot and shot.grounded:
        shot_action = _one_scene_action(unquoted(shot.action)) if inset else unquoted(shot.action)
        parts.extend((shot_action, unquoted(shot.setting), shot.source_beat))
    blob = _strip_layout_page_refs(" ".join(part for part in parts if part))
    return re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " ", blob)


def _newspaper_print_page(spec: PagePanelSpec, note: str = "") -> bool:
    """A newspaper uses gray print columns, not unmarked stationery or cursive ink."""
    if not _newspaper_mentioned(spec, note):
        return False
    text = _paper_scene_text(spec, note)
    if not _NEWSPAPER_PROP.search(text):
        return False
    if _handwritten_ink_candidate(spec, note):
        return False
    return True


def _newspaper_mentioned(spec: PagePanelSpec, note: str = "") -> bool:
    """True when the drawn panel's action, setting, or note names a newspaper."""
    shot = spec.shot_decision
    blob = " ".join(
        part
        for part in (
            spec.action,
            spec.setting_ref,
            shot.action if shot is not None else "",
            shot.setting if shot is not None else "",
            note,
        )
        if part
    )
    return bool(_NEWSPAPER_PROP.search(blob))


def _decorative_ink_marks(text: str) -> bool:
    """Unreadable cursive or scrawled page texture, not a readable handwriting demand."""
    blob = text or ""
    if re.search(
        r"(?i)\bcursive handwriting\b|\bscrawled pages\b|\bvisible dark ink\b"
        r"|\bdense\s+\w+\s+handwrit|\bslanting\s+\w+\s+handwrit"
        r"|\b(?:scrawled|scribbled)\b",
        blob,
    ):
        return True
    if re.search(r"笔迹|字迹|潦草|草草", blob):
        return True
    readable = bool(
        _READABLE_LINE_DEMAND.search(blob)
        or re.search(r"(?i)\bhandwritten characters\b|\bhandwriting on\b", blob)
    )
    if readable:
        return False
    pages = bool(re.search(r"(?i)\b(?:pages?|manuscript)\b", blob) or re.search(r"信纸", blob))
    return bool(pages and (handwritten_marks(blob) or _HANDWRITTEN_MANUSCRIPT.search(blob)))


_PROP_FOCUS_RE = re.compile(
    r"(?i)\b(?:letters?|papers?|envelopes?|bells?|doorbells?|hands?)\b"
    r"|信纸|信页|信封|门铃|手"
)
_HANDS_PROP_CLOSEUP_RULE = "hands and prop close-up only; no face or full figure required"
_WRITTEN_LETTER_INK_RULE = (
    "abstract illegible dark ink lines suggesting handwriting; "
    "zero readable letters, words, or recognizable characters"
)
_LEGIBLE_QUOTE_RE = re.compile(
    r"""(?ix)
    (?:the\s+)?(?:first|opening|top)\s+line\s+
    (?:is\s+)?(?:legible|readable)?\s*:?\s*
    ["“「][^"”」]+["”」]
    |
    \blegible\s*:?\s*["“「][^"”」]+["”」]
    |
    ["“「][^"”」]{4,}["”」]
    """
)


def _shot_focus_blob(spec: PagePanelSpec, shot: ShotDecision | None = None) -> str:
    decision = shot or spec.shot_decision
    focuses = []
    people = {}
    if decision is not None:
        people = decision.people or {}
    elif spec.resolved_cast:
        people = spec.resolved_cast
    for person in people.values():
        if person.focus:
            focuses.append(person.focus)
    return " ".join(
        filter(
            None,
            (
                spec.shot,
                spec.action,
                spec.setting_ref,
                decision.action if decision is not None else "",
                *focuses,
            ),
        )
    )


_ECU_OBJECT_FOCUS = re.compile(
    r"(?i)\b(?:fingers?|hands?|thumb|doorbell|door\s*knob|doorknob|knocker|key|keys|"
    r"letter|envelope|bell|button|ring)\b|手指|门铃|门把手|钥匙|信"
)
_ECU_FACE_FOCUS = re.compile(
    r"(?i)\b(?:eyes?|brow|brows|gaze|expression|face|lips|mouth|eyelids?)\b|眼睛|眼神|表情|脸|眉"
)
_ECU_OBJECT_RULE = (
    "macro extreme close-up: the frame is filled ONLY with the hand or finger and the object "
    "it touches; no face, no head, no torso, no shoulders, and no room wall or doorway in frame; "
    "do not pull back to a medium close-up"
)
_ECU_PROP_ONLY_RULE = (
    "macro extreme close-up: the frame is filled ONLY with the specified object or detail; "
    "no hands, no fingers, no face, no head, no torso, no person, and no room wall or doorway "
    "in frame; do not pull back to a medium close-up"
)
_ECU_HAND_MENTION_RE = re.compile(
    r"(?i)\b(?:hands?|fingers?|fingertips?|thumbs?|palms?|wrists?)\b|手|指"
)
_ECU_FACE_RULE = (
    "extreme tight crop: ONLY the face, eyes, and expression fill at least 75% of the frame, "
    "with the forehead and chin cropped at the frame edges; no shoulders, no chest, no torso, "
    "and no background doorway or room; do not pull back to a medium close-up or "
    "head-and-shoulders portrait"
)
_ECU_PEEPHOLE_EYE_RULE = (
    "extreme close-up centered on the small circular brass peephole set into the wooden door, "
    "with one eye pressed directly against the peephole opening; do not show a detached "
    "full-face portrait standing away from the peephole"
)
_ECU_LOOSE_FRAMING = (
    "tight head-and-shoulders / face framing; crop at the shoulders; no full-body view",
)


def _extreme_closeup_kind(spec: PagePanelSpec) -> str:
    """'object', 'peephole', or 'face' for an extreme close-up, else ''."""
    shot = spec.shot_decision
    action = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    planned = f"{spec.shot or ''} {action}"
    explicit = bool(re.search(r"(?i)extreme[_\s-]*close|\bECU\b|大特写", planned))
    if not explicit:
        return ""
    if not action:
        return ""
    if re.search(r"(?i)\bpeephole\b|窥视孔", action) and re.search(r"(?i)\beyes?\b|眼", action):
        return "peephole"
    # The subject named right after the framing words decides the crop.
    head = re.split(r"[;.]", action, maxsplit=1)[0]
    obj = _ECU_OBJECT_FOCUS.search(head)
    face = _ECU_FACE_FOCUS.search(head)
    if obj and (not face or obj.start() <= face.start()):
        return "object"
    if face:
        return "face"
    obj = _ECU_OBJECT_FOCUS.search(action)
    face = _ECU_FACE_FOCUS.search(action)
    if obj and not face:
        return "object"
    if face and not obj:
        return "face"
    return ""


def _enforce_extreme_closeup_prompt(prompt: str, spec: PagePanelSpec) -> str:
    kind = _extreme_closeup_kind(spec)
    if not kind or not prompt:
        return prompt
    text = prompt
    for loose in _ECU_LOOSE_FRAMING:
        text = text.replace(loose, "")
    text = text.replace(_CLOSEUP_CROP_RULE, "")
    if kind == "object":
        shot = spec.shot_decision
        action_blob = " ".join(filter(None, (spec.action, shot.action if shot else "")))
        has_hand_or_cast = bool((shot and shot.people) or _ECU_HAND_MENTION_RE.search(action_blob))
        obj_rule = _ECU_OBJECT_RULE if has_hand_or_cast else _ECU_PROP_ONLY_RULE
        text = text.replace(
            "tight close-up filling the frame with the specified eyes, face, "
            "or expression; keep the face in frame; no full-body person or portrait; "
            "do not pull back to a portrait crop",
            obj_rule,
        )
        rule = obj_rule
    elif kind == "peephole":
        text = text.replace(
            "tight close-up filling the frame with the specified eyes, face, "
            "or expression; keep the face in frame; no full-body person or portrait; "
            "do not pull back to a portrait crop",
            _ECU_PEEPHOLE_EYE_RULE,
        )
        rule = _ECU_PEEPHOLE_EYE_RULE
    else:
        rule = _ECU_FACE_RULE
    text = re.sub(r"(?:\.\s*){2,}", ". ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if rule not in text:
        text = f"{text} {rule}"
    return text


def _extreme_close_shot(spec: PagePanelSpec) -> bool:
    tokens = _effective_camera_tokens(spec)
    return "extreme_close" in tokens or "extreme_close" in (spec.shot or "")


_FULL_BED_SCENE_RE = re.compile(
    r"(?i)\bfour\s+corners\s+of\s+the\s+bed\b"
    r"|\bfour\s+candles\b.{0,48}\b(?:four\s+corners|bed)\b"
    r"|\b(?:at\s+the\s+)?four\s+corners\b.{0,48}\b(?:bed|candles?)\b"
    r"|\b(?:child'?s|narrow)\s+bed\b"
    r"|\bdeathbed\b"
    r"|床四角|四角的蜡烛|儿童床|窄小的床"
)
_SETTING_EYES_FACE_RE = re.compile(
    r"(?i)\b(?:closed\s+eyes?|eyes?\b[^.;]{0,36}\bclosed|clever\s+black\s+eyes?|"
    r"his\s+eyes?|her\s+eyes?|their\s+eyes?|facial\s+expression|face\s+in\s+profile|"
    r"pale\s+face|closed\s+eyelids?)\b"
    r"|闭着的?眼|闭上眼|合上眼|眼睛|面容|脸庞"
)


def _scene_forbids_hands_only_crop(spec: PagePanelSpec, shot: ShotDecision | None = None) -> bool:
    """True when setting or action depicts eyes/face or a full-bed/four-corner framing."""
    active_shot = shot if shot is not None else spec.shot_decision
    setting_blob = " ".join(
        part for part in (spec.setting_ref, active_shot.setting if active_shot else "") if part
    )
    action_blob = " ".join(
        part for part in (spec.action, active_shot.action if active_shot else "") if part
    )
    combined = _CAMERA_FACE_BOILERPLATE.sub(" ", f"{setting_blob} {action_blob}")
    combined = _NEGATED_FACE.sub(" ", combined)
    if _FULL_BED_SCENE_RE.search(combined):
        return True
    return bool(_SETTING_EYES_FACE_RE.search(combined))


def _prop_focus_extreme_close(spec: PagePanelSpec, shot: ShotDecision | None = None) -> bool:
    """Extreme-close prop or hands-on-prop framing keeps the holder in the crop."""
    if not _extreme_close_shot(spec):
        return False
    if _scene_forbids_hands_only_crop(spec, shot):
        return False
    blob = _shot_focus_blob(spec, shot)
    if _cast_wants_face_focus(shot, blob):
        return False
    return bool(_PROP_FOCUS_RE.search(blob) or _hands_only_frame(blob))


def _written_letter_shot(spec: PagePanelSpec, note: str = "") -> bool:
    """An opened written letter or inked manuscript page, not a blank envelope."""
    shot = spec.shot_decision
    clean_act = strip_blank_paper_boilerplate(
        " ".join(filter(None, (spec.action, shot.action if shot else "")))
    )
    if not (shot and shot.grounded and shot.blank_paper) and is_reading_written_letter(clean_act):
        return True
    if _unlettered_paper_closeup(spec, note):
        return False
    if _explicit_blank_surface(spec, note):
        return False
    blob = _shot_focus_blob(spec)
    extra = " ".join(part for part in (spec.source_beat, note) if part)
    text = f"{blob} {extra}"
    blank_surface = re.search(r"(?i)\b(?:blank|unmarked)\s+(?:envelope|paper|page)\b|空白", text)
    written_page = re.search(
        r"(?i)\b(?:opened|open)\s+letter\b|\bletter\s+page\b|信纸|信页|"
        r"unreadable handwritten ink lines",
        text,
    )
    if blank_surface and not written_page:
        return False
    return bool(written_page)


def _sanitize_legible_letter_action(text: str) -> str:
    """Replace quoted readable lettering with unreadable handwritten ink lines."""
    blob = text or ""
    if not blob:
        return blob
    if not re.search(r"""["“「][^"”」]{4,}["”」]""", blob):
        return blob
    if not re.search(r"(?i)\bletter\b|\bpaper\b|\bpage\b|信纸|信页|信封", blob):
        return blob
    if not re.search(r"(?i)\blegible\b|\breadable\b|第一行|first line|opening line", blob):
        return blob
    cleaned = _LEGIBLE_QUOTE_RE.sub(" unreadable handwritten ink lines ", blob)
    cleaned = re.sub(r"(?i)\b(?:legible|readable)\b", " ", cleaned)
    cleaned = re.sub(r"(?i)\bink lines of the page\b", "ink lines on the page", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:.")
    if "unreadable handwritten ink lines" not in cleaned.casefold():
        cleaned = f"{cleaned} unreadable handwritten ink lines".strip()
    return cleaned


def _blank_paper_clause_present(text: str) -> bool:
    blob = (text or "").casefold()
    return (
        _BLANK_CREAM_PAPER_CLOSEUP.casefold() in blob
        or "blank cream paper" in blob
        or "blank unruled cream paper" in blob
        or "blank unlettered paper" in blob
    )


def _strip_blank_paper_ink_texture(text: str) -> str:
    """Blank unruled paper never also asks for faint ink or ruling texture."""
    blob = text or ""
    if not blob:
        return blob
    if not (
        "blank unruled cream paper" in blob.casefold()
        or "blank cream paper" in blob.casefold()
        or _BLANK_CREAM_PAPER_CLOSEUP.casefold() in blob.casefold()
        or "zero ink lines" in blob.casefold()
    ):
        return blob
    cleaned = _FAINT_INK_TEXTURE.sub(" ", blob)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ;,")
    if _BLANK_CREAM_PAPER_CLOSEUP not in cleaned:
        cleaned = f"{cleaned} {_BLANK_CREAM_PAPER_CLOSEUP}".strip()
    return cleaned


def _collapse_blank_paper_clauses(text: str) -> str:
    """Keep a single blank-paper clause after redraw or keyword rewrites."""
    blob = _strip_blank_paper_ink_texture(text or "")
    if not blob:
        return blob
    cream = _BLANK_CREAM_PAPER_CLOSEUP
    pattern = re.compile(
        r"(?:plain\s+)?blank unruled cream paper[^.;]*|"
        r"blank cream paper[^.;]*|"
        r"blank unlettered paper[^.;]*",
        re.I,
    )
    matches = list(pattern.finditer(blob))
    if len(matches) <= 1 and cream in blob:
        return blob
    if not matches:
        return blob
    kept = pattern.sub(" ", blob)
    kept = re.sub(r"\s+", " ", kept).strip(" ,;:.")
    return f"{kept} {cream}".strip()


def _blank_unlettered_paper_action(text: str) -> str:
    """Rewrite letter close-up wording so the generator draws blank paper, not script."""
    cleaned = text or ""
    if not cleaned:
        return cleaned
    if _blank_paper_clause_present(cleaned) and (
        cleaned.casefold().count("blank cream paper")
        + cleaned.casefold().count("blank unruled cream paper")
        <= 1
    ):
        return _collapse_blank_paper_clauses(_strip_blank_paper_ink_texture(cleaned))
    cleaned = _sanitize_legible_letter_action(cleaned)
    prefix = cleaned
    if _BLANK_CREAM_PAPER_CLOSEUP in prefix:
        prefix = prefix.replace(_BLANK_CREAM_PAPER_CLOSEUP, " ")
    # Keep negated mentions ("no handwriting, no ink lines"): deleting only the
    # noun left dangling "no , no ," fragments in the draw prompt.
    prefix = re.sub(
        r"(?i)(?<!\bno )(?<!\bzero )(?<!\bwithout )"
        r"\b(?:handwritten|hand-written|handwriting|cursive|manuscript|scrawled|"
        r"scribbled)\b",
        " ",
        prefix,
    )
    prefix = re.sub(
        r"(?i)(?<!\bno )(?<!\bzero )(?<!\bwithout )\b(?:ink lines?|script lines?)\b",
        " ",
        prefix,
    )
    prefix = re.sub(r"\s+", " ", prefix).strip(" ,;:.")
    cleaned = f"{prefix} {_BLANK_CREAM_PAPER_CLOSEUP}".strip()
    return _collapse_blank_paper_clauses(cleaned)


def _sanitize_panel_letter_action(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    changed = False
    clean_action = strip_blank_paper_boilerplate(
        " ".join(filter(None, (spec.action, shot.action if shot else "")))
    )
    reading_written = not (
        shot and shot.grounded and shot.blank_paper
    ) and is_reading_written_letter(clean_action)
    if _written_letter_page_closeup(spec) or reading_written:
        for owner in (spec, shot):
            if owner is None:
                continue
            current = owner.action or ""
            cleaned = _BLANK_PAPER_CLAUSE_RE.sub(" ", current)
            cleaned = re.sub(r"(?i)\s*(?:plain\s+)?blank unruled cream paper[^.;]*", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;.")
            if cleaned != current:
                owner.action = cleaned
                changed = True
        return changed
    if _stale_blank_paper_clause(spec):
        for owner in (spec, shot):
            if owner is None:
                continue
            current = owner.action or ""
            cleaned = _strip_stale_blank_paper(current)
            if cleaned != current:
                owner.action = cleaned
                changed = True
        return changed
    rewrite = (
        _blank_unlettered_paper_action
        if _unlettered_paper_closeup(spec)
        else _sanitize_legible_letter_action
    )
    planned = rewrite(spec.action or "")
    if planned != (spec.action or ""):
        spec.action = planned
        changed = True
    if shot is not None:
        current = rewrite(shot.action or "")
        if current != (shot.action or ""):
            shot.action = current
            changed = True
    return changed


def _letter_page_closeup(spec: PagePanelSpec) -> bool:
    """A letter-page close-up keeps decorative unreadable ink, not a later quoted scene."""
    shot = spec.shot_decision
    text = " ".join(filter(None, (spec.action, shot.action if shot else "", spec.setting_ref)))
    if grounding.letter_page_action(text):
        return True
    return bool(
        re.search(r"(?i)\b(?:letter page|page of the letter)\b|信纸|信页", text)
        and re.search(r"(?i)close|fills the frame|first line|占满", f"{text} {spec.shot}")
    )


def _fragment_of_planned_action(drawn: str, planned: str) -> bool:
    """True when the drawn action is a mid-clause truncation such as 'She blurts'."""
    current = (drawn or "").strip()
    full = (planned or "").strip()
    if not current or not full or current.casefold() == full.casefold():
        return False
    index = full.casefold().find(current.casefold())
    if index < 0:
        return False
    remainder = full[index + len(current) :]
    if not remainder or len(full) < len(current) + 8:
        return False
    stripped = remainder.lstrip()
    if remainder[:1] in ",;:，；。.!?" or stripped[:1] in ",;:，；。.!?":
        return False
    return bool(stripped)


def _deathbed_white_shirt(moment: str) -> bool:
    blob = moment or ""
    return bool(re.search(r"白衬衫|white shirt", blob, re.I)) and bool(
        re.search(r"儿童床|child'?s bed|合上|eyes closed|蜡烛|candles", blob, re.I)
    )


def _deathbed_action_panel(spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """Deathbed looks belong only to a planned action that shows the vigil."""
    action = " ".join(filter(None, (spec.action, shot.action)))
    return bool(
        re.search(
            r"(?i)dead (?:boy|child|son)|child'?s bed|deathbed|vigil|"
            r"儿童床|窄小的儿童床|死去的孩子",
            action,
        )
    )


def _deathbed_visible_constraints(spec: PagePanelSpec, shot: ShotDecision) -> str:
    if not _deathbed_action_panel(spec, shot):
        return ""
    blob = " ".join(
        filter(
            None,
            (spec.action, spec.source_beat, shot.action, shot.source_beat, shot.setting),
        )
    )
    if not re.search(
        r"儿童床|白衬衫|四支蜡烛|合上了|child'?s bed|white shirt|four candles", blob, re.I
    ):
        return ""
    bits = []
    if re.search(r"合上|闭着|eyes closed|closed eyes|眼睛", blob, re.I):
        bits.append("eyes closed")
    if re.search(r"白衬衫|white shirt", blob, re.I):
        action_blob = " ".join(filter(None, (spec.action, shot.action)))
        has_mourning_caregiver = any(
            re.search(r"(?i)\bmourning\b|丧服|黑衣", person.outfit or "")
            for person in shot.people.values()
        )
        if re.search(r"白衬衫|white shirt", action_blob, re.I) or not has_mourning_caregiver:
            bits.append("the child lying in the bed wears a white shirt")
    if re.search(r"四支蜡烛|床的四角|four candles|four lit candles", blob, re.I):
        bits.append("four lit candles, one at each corner")
    return "; ".join(bits)


def _handwritten_ink_candidate(spec: PagePanelSpec, note: str = "") -> bool:
    """Open handwritten pages, letters, or envelopes keep visible ink strokes."""
    if _unlettered_paper_closeup(spec, note):
        return False
    if _explicit_blank_surface(spec, note):
        return False
    if _letter_page_closeup(spec) or _written_letter_shot(spec, note):
        return True
    if not _shot_has_paper_prop(spec, note) and not _PAPER_SURFACE.search(
        _paper_scene_text(spec, note)
    ):
        return False
    text = _paper_scene_text(spec, note)
    if _NEWSPAPER_PROP.search(text) and not _decorative_ink_marks(text):
        return False
    visible_pages = bool(
        re.search(r"(?i)\b(?:scrawled|scribbled|pages?|sheets?|manuscript)\b", text)
        or re.search(r"信纸|笔迹|字迹|手写|潦草|草草", text)
    )
    if _CONCEALED_STATIONERY.search(text) and not visible_pages:
        return False
    if not (_PAPER_SURFACE.search(text) or depicts_writing(text) or _WRITTEN_PROP.search(text)):
        return False
    hands_letter = _hands_only_frame(text) and bool(
        re.search(r"(?i)\b(?:handwrit(?:ing|ten)|hand-written|pages?|thick letter)\b", text)
        or re.search(r"手写|笔迹|字迹", text)
    )
    explicit_blank = bool(re.search(r"(?i)\b(?:blank|unmarked)\b|空白", text))
    if hands_letter and not explicit_blank:
        return True
    if _WRITTEN_INK_PAGE.search(text) and not explicit_blank:
        return True
    return _decorative_ink_marks(text)


_WRITTEN_PAGE_CUE = re.compile(
    r"(?i)\b(?:strokes|dense|densely|tightly packed|handwrit\w*|written|writing|"
    r"salutation|script|ink)\b|写|笔迹|字迹|称呼"
)
_BLANK_PAPER_CLAUSE_RE = re.compile(
    r"(?i)\s*(?:plain\s+)?blank unruled cream paper(?:(?!\b(?:letter|page)\b)[^.;])*\.?"
    r"|\s*completely blank, unmarked paper[^.]*\.?"
    r"|\s*blank cream paper[^.]*\.?"
)
_WRITTEN_PAGE_INK_RULE = (
    "the letter page is covered with dense, tightly packed unreadable handwritten ink strokes "
    "and visible dark ink lines, illegible marks only, no readable letters or words; "
    "dense dark handwritten ink lines and strokes run across the cream sheet, "
    "pure stylized cursive ink strokes, no readable text or glyphs, no readable words"
)
_SINGLE_LINE_LETTER_RE = re.compile(
    r"(?i)\b(?:first|opening|top|single|address|salutation)\s+line\b"
    r"[^.;]{0,60}\b(?:alone|only|fills?\s+the\s+frame|without\s+a\s+signature)\b"
    r"|\b(?:address|salutation)\s+line\s+(?:alone|only)\b"
    r"|\bonly\s+the\s+(?:first|opening|top|address|salutation)\s+line\b"
)
_SINGLE_LINE_LETTER_INK_RULE = (
    "show ONLY a single slanted horizontal row of abstract, illegible dark ink squiggles "
    "near the top of the cream sheet with wide blank cream paper below; zero readable letters, "
    "zero English or Latin words, no multi-line paragraphs, no signature"
)
_LETTER_RESTS_APART_RE = re.compile(
    r"(?i)\b(?:letter|envelope)\b[^.;]{0,40}\b(?:rests?|lies?|lying|set|laid|placed)\s+"
    r"(?:apart|aside|separately|separate)\b"
    r"|\b(?:apart|aside|separate)\s+from\s+(?:the\s+)?(?:mail|tray|envelopes?|stack|pile)\b"
    r"|搁在一边的信|放在一旁的信"
)
_LETTER_RESTS_APART_RULE = (
    "place the single thick cream envelope clearly separated on the bare tabletop with a "
    "visible open gap away from the mail tray of stacked envelopes; do not stack it inside "
    "or touching the tray"
)


_PLURAL_YOUNG_GROUP_RE = re.compile(
    r"(?i)\b(?:young\s+men|young\s+women|group\s+of\s+young|several\s+young)\b"
    r"|一帮年轻人|几个年轻人|一群年轻人"
)


def _cast_filtered_supporting_figures(
    shot: ShotDecision | None,
    *texts: str,
    identities: list[str] | None = None,
) -> str:
    """Drop singular 'young man'/'young woman' when a matching young-adult cast member is staged."""
    supporting = action_supporting_figures(*texts)
    if not supporting:
        return ""
    blob = " ".join(part for part in texts if part)
    if _PLURAL_YOUNG_GROUP_RE.search(blob):
        return supporting
    has_young_male = False
    has_young_female = False
    if shot is not None and shot.people:
        for person in shot.people.values():
            stage = (person.stage or "").strip().casefold()
            gender = (person.gender or "").strip().casefold()
            age = person.age
            if stage == "adult" and (age is None or age <= 35):
                if gender == "male":
                    has_young_male = True
                elif gender == "female":
                    has_young_female = True
    if identities:
        for ident in identities:
            low = (ident or "").casefold()
            if "stage: adult" in low:
                if "gender: male" in low:
                    has_young_male = True
                elif "gender: female" in low:
                    has_young_female = True
    cast_blob = ""
    if shot is not None and shot.people:
        cast_blob = " ".join(
            part
            for name, person in shot.people.items()
            for part in (name, person.label, person.depicted_role)
            if part
        ).casefold()
    kept = []
    for item in (part.strip() for part in supporting.split(",")):
        if not item:
            continue
        if item == "young man" and has_young_male:
            continue
        if item == "young woman" and has_young_female:
            continue
        low_item = item.casefold().strip()
        if low_item.endswith(("ches", "shes", "sses", "xes", "zes")):
            stem = low_item[:-2]
        elif low_item.endswith("s"):
            stem = low_item[:-1]
        else:
            stem = low_item
        if (
            stem
            and len(stem) >= 4
            and cast_blob
            and re.search(rf"\b{re.escape(stem)}s?\b", cast_blob)
            and not re.search(
                rf"(?i)\b(?:several|many|other|more|group\s+of|crowd\s+of|"
                rf"two|three|four|five)\s+{re.escape(item)}\b",
                blob,
            )
        ):
            continue
        kept.append(item)
    return ", ".join(kept)


def _written_letter_page_closeup(spec: PagePanelSpec) -> bool:
    """A letter-page close-up that asks for ink strokes must not also demand blank paper.

    Earlier rounds appended the blank-paper clause to written letter pages, so the
    prompt asked for dense illegible strokes and completely blank paper at once.
    """
    shot = spec.shot_decision
    if not _paper_closeup_shot(spec):
        return False
    action = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    rest = _BLANK_PAPER_CLAUSE_RE.sub(" ", action)
    rest = re.sub(r"(?i)plain blank unruled cream paper.*$", " ", rest)
    written_cue = bool(_WRITTEN_LETTER_CUE.search(rest))
    if not re.search(r"(?i)\b(?:letter|page|manuscript|envelope)\b|信|纸", rest):
        return False
    if re.search(r"(?i)\b(?:strokes|tightly packed|illegible)\b|笔迹|字迹", rest):
        return True
    if written_cue:
        return True
    if re.search(r"(?i)\b(?:blank|unmarked|empty)\s+(?:sheet|paper|page|surface)\b|空白", rest):
        return False
    # A sheet whose first/opening line or handwriting is described as visible is written.
    return bool(_VISIBLE_WRITTEN_LINE.search(rest))


_WRITTEN_LETTER_CUE = re.compile(
    r"(?i)\b(?:first|opening|top)\s+(?:handwritten\s+|written\s+|unfamiliar\s+)?line\b"
    r"[^.;]{0,50}\b(?:written|visible|ink|handwrit\w*)\b"
    r"|\b(?:written|handwrit\w*)\b[^.;]{0,40}\b(?:first|opening|top)\s+line\b"
    r"|\b(?:finger|fingertip|fingers)\b[^.;]{0,40}\b(?:line|lines)\s+of\s+"
    r"(?:the\s+)?(?:text|writing|handwriting|letter)\b"
    r"|\bline\s+of\s+(?:the\s+)?(?:text|writing|handwriting)\b"
    r"|\b(?:read|reads|reading)\b[^.;]{0,30}\b(?:many|several)\s+times\b"
    r"|\bcreased\s+from\s+being\s+read\b"
    r"|第一行|字迹|笔迹"
)


_VISIBLE_WRITTEN_LINE = re.compile(
    r"(?i)\b(?:first|opening|top)\s+(?:handwritten\s+|written\s+)?line\s+"
    r"(?:is\s+|was\s+)?(?:visible|shown|seen)\b"
    r"|\b(?:visible|shows?|showing)\s+(?:the\s+)?(?:first|opening|top)\s+"
    r"(?:handwritten\s+)?line\b"
    r"|\b(?:top|first|opening)\s+line\s+of\s+the\s+(?:first\s+)?(?:page|letter)\b"
    r"[^.;]{0,60}\b(?:ink|handwrit\w*|written|smudged)\b"
)


def _strip_blank_paper_clauses_for_written_page(text: str) -> str:
    cleaned = _BLANK_PAPER_CLAUSE_RE.sub(" ", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _stale_blank_paper_clause(spec: PagePanelSpec) -> bool:
    """A blank-paper clause left on a scene that shows no paper sheet is stale."""
    if _blank_paper_mode(spec) or _unlettered_paper_closeup(spec):
        return False
    if _paper_closeup_shot(spec) or _written_letter_page_closeup(spec):
        return False
    blob = " ".join(
        filter(None, (spec.action, spec.shot_decision.action if spec.shot_decision else ""))
    )
    return _blank_paper_clause_present(blob)


def _strip_stale_blank_paper(text: str) -> str:
    cleaned = _BLANK_PAPER_CLAUSE_RE.sub(" ", text or "")
    cleaned = re.sub(
        r"(?i)\b(?:plain\s+)?(?:blank\s+)?unruled cream paper with an empty clean surface"
        r"(?:,\s*zero[^,.;]*)*",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"(?i)\bplain blank unruled cream paper[^.;]*", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.")


def _unlettered_paper_closeup(spec: PagePanelSpec, note: str = "") -> bool:
    """Letter, manuscript, or page close-ups stay blank so unlettered art has no script."""
    if _written_letter_page_closeup(spec):
        return False
    shot_obj = spec.shot_decision
    if not (shot_obj and shot_obj.grounded and shot_obj.blank_paper) and is_reading_written_letter(
        " ".join(filter(None, (spec.action, shot_obj.action if shot_obj else "")))
    ):
        return False
    if _is_inset_panel(spec):
        cleaned_inset = _scene_action(spec)
        if not re.search(
            r"(?i)\b(?:letters?|manuscripts?|pages?|papers?|envelopes?|stationery)\b|信|纸|手稿",
            cleaned_inset,
        ):
            return False
    shot = spec.shot_decision
    if _deathbed_action_panel(spec, shot or ShotDecision()):
        action_blob = _strip_layout_page_refs(
            " ".join(filter(None, (spec.action, shot.action if shot else "", spec.setting_ref)))
        )
        if not re.search(
            r"(?i)\b(?:letters?|manuscripts?|envelopes?|stationery)\b|信纸|信封|手稿",
            action_blob,
        ):
            return False
    text = _paper_scene_text(spec, note)
    if _NEWSPAPER_PROP.search(text):
        return False
    if not _paper_closeup_shot(spec):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:letters?|manuscripts?|pages?|papers?|envelopes?|stationery)\b|信|纸|手稿",
            text,
        )
    )


def _blank_paper_mode(spec: PagePanelSpec, note: str = "") -> bool:
    """One blank-paper decision for both the draw prompt and the review input."""
    if _written_letter_page_closeup(spec):
        return False
    shot_obj = spec.shot_decision
    if not (shot_obj and shot_obj.grounded and shot_obj.blank_paper) and is_reading_written_letter(
        " ".join(filter(None, (spec.action, shot_obj.action if shot_obj else "")))
    ):
        return False
    if _unlettered_paper_closeup(spec, note):
        return True
    if not _shot_has_paper_prop(spec, note):
        return False
    if _newspaper_print_page(spec, note):
        return False
    if _explicit_blank_surface(spec, note):
        return True
    if _WRITTEN_INK_PAGE.search(_paper_scene_text(spec, note)) and not re.search(
        r"(?i)\b(?:blank|unmarked)\b|空白", _paper_scene_text(spec, note)
    ):
        return False
    if _written_letter_shot(spec, note):
        return False
    if _handwritten_ink_candidate(spec, note):
        return False
    if _requires_blank_paper(spec, note):
        return True
    shot = spec.shot_decision
    if shot and shot.grounded:
        action = unquoted(shot.action)
        setting = unquoted(shot.setting)
        source = shot.source_beat or spec.source_beat or ""
    else:
        action = spec.action
        setting = spec.setting_ref
        source = spec.source_beat or ""
    extra = " ".join(part for part in (spec.lettering_notes, note, spec.action) if part)
    text = f"{action} {setting} {source} {extra}"
    if _PRINT_MEDIA.search(text) and not _PAPER_SURFACE.search(text):
        return False
    if not _PAPER_SURFACE.search(text):
        return False
    # A marked page that only asks for indecipherable marks is not blank-paper mode.
    # Visible heading, letter, or written-text demands cannot be drawn, so the
    # prompt and review both treat the sheet as unmarked paper.
    if not _VISIBLE_WRITING_DEMAND.search(text):
        return False
    if handwritten_marks(text) and not _READABLE_LINE_DEMAND.search(text):
        return False
    if visible_written_stationery(text) and not _READABLE_LINE_DEMAND.search(text):
        return False
    return True


def _handwritten_ink_page(spec: PagePanelSpec, note: str = "") -> bool:
    """An open handwritten letter uses the blank-unlettered paper rule."""
    if _blank_paper_mode(spec, note):
        return False
    if _newspaper_print_page(spec, note):
        return False
    return _handwritten_ink_candidate(spec, note)


def _opened_handwritten_letter_page(spec: PagePanelSpec) -> bool:
    """An opened handwritten letter page, not a blank envelope."""
    if _blank_paper_mode(spec):
        return False
    if _letter_page_closeup(spec):
        return True
    shot = spec.shot_decision
    text = " ".join(filter(None, (spec.action, shot.action if shot else "", spec.setting_ref)))
    return bool(
        re.search(r"(?i)\b(?:opened|open)\s+letter(?:\s+page)?\b|信纸|信页", text)
        and re.search(r"(?i)handwrit|first line|shaky|fills the frame|笔迹|手写", text)
    )


def _ink_page_rule(spec: PagePanelSpec) -> str:
    del spec
    return WRITTEN_UNREADABLE_INK_RULE


def _panel_contract(
    state: AgentState | None,
    spec: PagePanelSpec,
    shot: ShotDecision | None = None,
    *,
    note: str = "",
    rendered_setting: str = "",
    rendered_action: str = "",
) -> PanelContract:
    """Single-source-of-truth PanelContract builder shared by draw and review."""
    return build_panel_contract(
        state,
        spec,
        shot,
        note=note,
        camera_tokens=_effective_camera_tokens(spec),
        rendered_setting=rendered_setting,
        rendered_action=rendered_action,
        wide_or_establishing=_wide_or_establishing(spec),
        blank_mode=_blank_paper_mode(spec, note),
        written_page_closeup=_written_letter_page_closeup(spec),
        unlettered_closeup=_unlettered_paper_closeup(spec, note),
        written_letter_shot=_written_letter_shot(spec, note),
        handwritten_ink_page=_handwritten_ink_page(spec, note),
        newspaper_page=_newspaper_print_page(spec, note),
    )


def _blank_envelope_panel(spec: PagePanelSpec, note: str = "") -> bool:
    if not _blank_paper_mode(spec, note):
        return False
    shot = spec.shot_decision
    text = " ".join(
        filter(
            None,
            (
                spec.action,
                spec.source_beat,
                shot.action if shot else "",
                shot.source_beat if shot else "",
                note,
            ),
        )
    )
    return bool(re.search(r"(?i)\benvelopes?\b|信封", text))


def _exclusive_paper_prompt(
    prompt: str,
    spec: PagePanelSpec,
    note: str = "",
    *,
    contract: PanelContract | None = None,
) -> str:
    """Blank-paper, cursive-ink, and newspaper clauses never share one prompt."""
    text = prompt or ""
    resolved = contract or _panel_contract(None, spec, spec.shot_decision, note=note)
    if resolved.is_written_paper:
        text = text.replace(_PRINT_RULE, "")
        text = text.replace(_INK_SCRIPT_RULE, "")
        text = text.replace(_ABSTRACT_INK_RULE, "")
        text = _BLANK_PAPER_CLAUSE_RE.sub(" ", text)
        text = re.sub(r"(?i)completely blank, unmarked paper[^.]*", "", text)
        text = re.sub(r"(?i)\bblank\b[^.]*?(?:zero handwriting|zero ink lines)[^.]*\.?", " ", text)
        text = re.sub(r"(?i)\bzero handwriting\b,?|\bzero ink lines\b,?", " ", text)
        if resolved.paper_surface == "written_ink_page" and _WRITTEN_PAGE_INK_RULE not in text:
            text = f"{text}. {_WRITTEN_PAGE_INK_RULE}"
    elif resolved.is_blank_paper:
        text = text.replace(WRITTEN_UNREADABLE_INK_RULE, "")
        text = re.sub(r"(?i)\bcursive handwriting\b", "unmarked paper", text)
        text = re.sub(r"(?i)visible dark ink[^.]*", "", text)
        text = _collapse_blank_paper_clauses(text)
    elif resolved.is_newspaper:
        text = text.replace(_PRINT_RULE, "")
        text = text.replace(_INK_SCRIPT_RULE, "")
        text = text.replace(_ABSTRACT_INK_RULE, "")
        text = text.replace(WRITTEN_UNREADABLE_INK_RULE, "")
        text = _BLANK_PAPER_CLAUSE_RE.sub(" ", text)
        text = re.sub(r"(?i)completely blank, unmarked paper[^.]*", "", text)
        text = re.sub(r"(?i)\bcursive handwriting\b", "", text)
        if _NEWSPAPER_RULE not in text:
            text = f"{text}. {_NEWSPAPER_RULE}"
        if _NEWSPAPER_MASTHEAD_RULE not in text:
            text = f"{text}. {_NEWSPAPER_MASTHEAD_RULE}"
    else:
        text = text.replace(_INK_SCRIPT_RULE, "")
        text = text.replace(_ABSTRACT_INK_RULE, "")
        text = text.replace(WRITTEN_UNREADABLE_INK_RULE, "")
        text = re.sub(r"(?i)\bcursive handwriting\b", "", text)
        if not _shot_has_paper_prop(spec, note) and "Correction:" not in text:
            text = text.replace(_PRINT_RULE, "")
            text = re.sub(r"(?i)completely blank, unmarked paper[^.]*", "", text)
            text = re.sub(r"(?i)visible dark ink[^.]*", "", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .")


_INDOOR_CORRIDOR_RE = re.compile(
    r"(?i)\b(?:apartment\s+corridor|corridor|hallway|stairwell|staircase|landing|"
    r"foyer|living\s+room|bedroom|study|parlour|parlor|dining\s+room|"
    r"apartment\s+interior|indoors?)\b"
)
_OUTDOOR_VEHICLE_VIEW_RE = re.compile(
    r"(?i)\b(?:through\s+(?:the\s+|a\s+)?window|outside\s+the\s+window|"
    r"on\s+the\s+street|street\s+below|curbside|in\s+front\s+of\s+the\s+building|"
    r"outside\s+the\s+building|in\s+the\s+courtyard)\b"
)
_INDOOR_MOTOR_VEHICLE_AND_RE = re.compile(
    r"(?i)\b(?:a|an|the|one)\s+(?:modern\s+)?(?:moving|delivery|cargo|box)\s+"
    r"(?:van|truck|lorry)\s+and\s+"
)
_INDOOR_MOTOR_VEHICLE_RE = re.compile(
    r"(?i)\b(?:a|an|the|one)\s+(?:modern\s+)?(?:moving|delivery|cargo|box)\s+"
    r"(?:van|truck|lorry)\b"
)


def _sanitize_indoor_vehicle_action(action: str, setting: str) -> str:
    """Keep outdoor moving vans/trucks out of interior corridors and rooms."""
    text = action or ""
    if not text or not _INDOOR_CORRIDOR_RE.search(f"{setting or ''} {text}"):
        return text
    if _OUTDOOR_VEHICLE_VIEW_RE.search(f"{setting or ''} {text}"):
        return text
    if not _INDOOR_MOTOR_VEHICLE_RE.search(text):
        return text
    cleaned = _INDOOR_MOTOR_VEHICLE_AND_RE.sub("", text)
    cleaned = _INDOOR_MOTOR_VEHICLE_RE.sub("stacked moving crates and furniture", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _drawn_surface(spec: PagePanelSpec, shot: ShotDecision) -> tuple[str, str, bool]:
    """Prompt and review share one reconciled action, setting and blank flag."""
    blank = _blank_paper_mode(spec)
    action = shot.action
    setting = shot.setting
    if not blank:
        action = without_blank_claims(action) or action
        setting = without_blank_claims(setting) or setting
    action = _sanitize_indoor_vehicle_action(action, setting)
    return action, setting, blank


def _people_constraint(shot: ShotDecision, tags: dict[str, str], action: str) -> str:
    framed = shot.action or action
    if (
        not shot.people
        and not action_depicts_unnamed_person(framed)
        and (
            _EMPTY_OF_PEOPLE.search(framed)
            or _ABSENT_SUBJECT_SCENERY.search(framed)
            or re.search(r"(?i)\bnot present\b", framed)
        )
    ):
        return "no people in the image; scenery only"
    if shot.people:
        named = ", ".join(tags.values())
        extras = action_background_extras(framed, action, shot.action)
        supporting = _cast_filtered_supporting_figures(shot, framed, action, shot.action)
        if staged_figure_count(framed):
            if supporting:
                return (
                    f"named people in the image: {named}; "
                    f"unnamed supporting figures described in the action may appear: {supporting}; "
                    "other figures only as the action stages them; no other people"
                )
            return (
                f"named people in the image: {named}; "
                "other figures only as the action stages them; no other people"
            )
        if extras:
            return (
                f"foreground named characters are strictly: {named}; "
                f"distant unnamed background {extras} in the action are allowed"
            )
        if supporting:
            return (
                f"named characters in the image: {named}; "
                f"unnamed supporting figures described in the action may appear: {supporting}; "
                "no other people"
            )
        if wide_public_shot(shot, f"{framed} {action}", shot.setting):
            return (
                f"named foreground people in the image: {named}; "
                "distant anonymous background figures may appear as public atmosphere; "
                "no other foreground or focal people"
            )
        companion = action_stages_unnamed_companion(
            " ".join(part for part in (framed, action, shot.action) if part)
        ) and not shot_accounts_for_staged_child(shot)
        if companion:
            return (
                f"named people in the image: {named}; "
                "the unnamed child or person the action stages may appear; "
                "no other people"
            )
        only = "the only people in the image are: " + named
        if len(shot.people) == 1:
            return only + ". " + _solo_person_guard(f"{framed} {action} {shot.setting}")
        return only
    if (
        body_part_visible(framed)
        or staged_figure_count(framed)
        or allowed_unnamed_people(shot, framed)
        or (shot.binding is not None and shot.binding.subjects)
    ):
        return "show only the body parts or figures the action requires; no other people"
    return "no people in the image; scenery only"


def _split_clauses(text: str) -> list[str]:
    return [
        part.strip(" ,;，；") for part in re.split(r"[,;，；]", text or "") if part.strip(" ,;，；")
    ]


def _appearance_key(text: str) -> str:
    """Compare appearance text without treating punctuation as a different outfit."""
    folded = (text or "").casefold()
    folded = re.sub(r"[,:;，；、。.!！？?]+", " ", folded)
    return re.sub(r"\s+", " ", folded).strip()


def _values_match(left: str, right: str) -> bool:
    """True when two stored looks are the same text, or one contains the other.

    A comma versus a semicolon is not a different outfit. A leading article is
    not a different look. A short shared word is not enough to treat two
    descriptions as the same one.
    """

    def folded(text: str) -> str:
        key = _appearance_key(text)
        key = re.sub(r"(?i)\b(?:a|an|the)\b", " ", key)
        return re.sub(r"\s+", " ", key).strip()

    a, b = folded(left), folded(right)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 12 and short in long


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


_FACE_GARMENT_CLAUSE = re.compile(
    r"(?i)\b(?:sewn|sewing|mended|mending|patch|apron|pinafore|dress|skirt|"
    r"collar|pocket|sleeve)\b"
    r"|缝|补丁|围裙|衣领"
)
_FACE_PROP_CLAUSE = re.compile(
    r"(?i)\b(?:travel\s+bags?|suitcases?|luggage|bags?\s+belonging\s+to|"
    r"yellow\s+travel\s+bag|trays?|candlesticks?|books?|parcels?|packets?)\b"
    r"|旅行袋|行李箱|行李|托盘|烛台"
)
_PROP_LEFTOVER = re.compile(r"(?i)^(?:sturdy|heavy|worn|scuffed|broad)$")
_DANGLING_PLACEMENT = re.compile(
    r"(?i)^(?:sewn\s+)?(?:on\s+)?(?:the\s+)?(?:left|right)\s+side(?:\s+of)?$"
    r"|^(?:缝在)?(?:左|右)侧(?:的)?$"
)


def _trim_outfit_tail(clause: str) -> str:
    """Drop clothing mixed into a face, and keep the demeanor or build."""
    if not _OUTFIT_WORD_RE.search(clause):
        return clause
    parts = _OUTFIT_START_RE.split(clause, maxsplit=1)
    if len(parts) > 1:
        return parts[0].strip(" ,;")
    cleaned = _GARMENT_PHRASE_RE.sub(" ", clause)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*,\s*(?=,|$)", "", cleaned)
    return cleaned.strip(" ,;")


def _strip_clothing_from_face(text: str) -> str:
    """Keep facial traits; drop garment clauses that leaked into a face lock."""
    kept: list[str] = []
    saw_prop = bool(_FACE_PROP_CLAUSE.search(text or ""))
    for clause in _split_clauses(text):
        if _FACE_GARMENT_CLAUSE.search(clause) or _FACE_PROP_CLAUSE.search(clause):
            continue
        if saw_prop and _PROP_LEFTOVER.search(clause.strip()):
            continue
        cleaned = _trim_outfit_tail(clause)
        cleaned = re.sub(r"(?i)^(?:on|in|with|wearing|and)\s+", "", cleaned).strip(" ,;")
        if not cleaned or cleaned.casefold() in {"on", "in", "with", "and", "a", "an", "the"}:
            continue
        if _DANGLING_PLACEMENT.search(cleaned):
            continue
        if _OUTFIT_WORD_RE.search(cleaned) and not _IDENTITY_MARKER_RE.search(cleaned):
            continue
        kept.append(cleaned)
    if ";" in (text or ""):
        return repair_look_prose("; ".join(kept))
    return repair_look_prose(", ".join(kept))


_STYLE_FACE_RE = re.compile(
    r"(?i)(?:\bmanhua/comic\s+style\s*:?|\bclean black ink line art\b|"
    r"\bsoft cel shading\b|\bflat colors\b|\bcinematic panel composition\b|"
    r"\bsingle cinematic scene\b|\bmanhua ink\b|\bcinematic\b|"
    r"\bmanhua/comic\b|\bpanel composition\b|\bart style\b)"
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


def _stage_from_names(names: list[str]) -> str:
    for name in names:
        if "@" not in (name or ""):
            continue
        stage = name.rsplit("@", 1)[1].strip().lower()
        if stage in {"child", "teen", "adult", "elder"}:
            return stage
        if stage.isdigit():
            age = int(stage)
            if 0 < age < 120:
                return stage_for_grounded_age(age)
    return ""


_ADULT_GENDER_WORD_RE = re.compile(r"(?i)\b(?:adult\s+)?(?:man|woman|male|female|gentleman|lady)\b")

_YOUTH_WORD_RE = re.compile(
    r"(?i)\b(?:young(?:er)?|youthful)(?:-looking)?\s+(?=(man|woman|guy|male|female)\b)"
)
_YOUTH_AGE_RE = re.compile(
    r"(?i)\bin\s+(his|her|their)\s+(?:"
    r"(?:early|mid|late)\s*"
    r"(?:(?:-|–|—)?\s*to\s*(?:-|–|—)?|(?:-|–|—))\s*"
    r"(?:early|mid|late)\s*"
    r"|(?:early|mid|late)\s*"
    r")?(?:twenties|thirties|\d0s)\b"
)


def _strip_youth_words(text: str, cast: dict[str, PanelPerson]) -> str:
    """A present-age lock replaces age wording only for its own subject."""
    adults = [person for person in cast.values() if person.stage not in YOUNG]

    def replace(match: re.Match[str]) -> str:
        noun = match[1].casefold()
        gender = "female" if noun in {"her", "woman", "female"} else "male"
        owners = [
            person for person in adults if noun == "their" or person.gender in {gender, "unknown"}
        ]
        if len(owners) == 1 and owners[0].timeline == "present" and owners[0].age is not None:
            return ""
        return match[0]

    cleaned = _YOUTH_WORD_RE.sub(replace, text)
    cleaned = _YOUTH_AGE_RE.sub(replace, cleaned)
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


_STYLE_BOILERPLATE_RE = re.compile(
    r"(?i)\b(?:cinematic|manhua(?:/comic)?|comic panel|panel composition|art style)\b"
)


def _is_placeholder_lock(value: str | None) -> bool:
    """An empty or placeholder stage value is not a real appearance lock."""
    return is_placeholder_visual_text(value)


def _is_invalid_outfit_lock(value: str | None) -> bool:
    """An empty, placeholder, or non-garment action/scene phrase is not an outfit lock."""
    return is_placeholder_outfit(value)


_YOUNG_ROLE_IDENTITY_RE = re.compile(
    r"(?i)\b(?:daughter|son|child|children|boy|girl|teen|teenager|youth|kid|infant|baby|"
    r"schoolgirl|schoolboy)\b|女儿|儿子|女孩|男孩|孩子|少女|少年"
)
_ELDER_ROLE_IDENTITY_RE = re.compile(
    r"(?i)\b(?:older|elderly|elder|aged|old)\s+"
    r"(?:servant|man|woman|butler|valet|maid|housekeeper|lady|gentleman|cook|porter|"
    r"coachman|footman)\b"
    r"|\b(?:elderly|aged)\b|老仆|老人|年迈|老管家"
)
_ADULT_ROLE_IDENTITY_RE = re.compile(
    r"(?i)\b(?:servant|butler|valet|footman|maid|housekeeper|porter|coachman|mother|"
    r"father|stepfather|widow|widower|wife|husband|doctor|"
    r"professor|landlord|landlady|concierge)\b"
    r"|仆人|男仆|女仆|管家|母亲|父亲|继父|寡妇|妻子|丈夫|医生|教授"
)


def _adult_or_elder_role_floor(name: str, role: str = "", label: str = "") -> str:
    """Minimum life stage for an explicitly adult/elder occupational or parental role."""
    blob = " ".join(part.strip() for part in (name, role, label) if part and part.strip())
    if not blob or _YOUNG_ROLE_IDENTITY_RE.search(blob):
        return ""
    if _ELDER_ROLE_IDENTITY_RE.search(blob):
        return "elder"
    if _ADULT_ROLE_IDENTITY_RE.search(blob):
        return "adult"
    return ""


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
                keys.add((key or "").split("@", 1)[0].strip().lower())
    return keys


def _subject(state: AgentState, name: str, refs: list[str]) -> Subject:
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    role = (row.role if row else "") or (card.role if card else "")
    role = strip_possessive_mentions(role)
    stages = _real_stage_keys(row.stage_faces, row.stage_hair, row.stage_outfits) if row else set()
    stages &= {"adult", "elder", *YOUNG}
    face = row.face_lock if row else card.l1_prompt if card else ""
    default = infer_stage_from_text(role) or infer_stage_from_text(face) or ""
    if len(stages) == 1:
        default = next(iter(stages))
    elif "adult" in stages or (not default and _ADULT_NOUN_RE.search(f"{role} {face}")):
        default = "adult"
    return Subject(
        names=[
            name,
            *(row.aliases if row else []),
            *(card.aliases if card else []),
            *(ref.split("@")[0] for ref in refs),
        ],
        gender=_row_gender(name, row, card),
        role=role,
        stages=stages,
        explicit=_stage_from_names(refs),
        default=default,
    )


def _timed_lock(
    mapping: dict[str, str],
    fallback: str,
    person: PanelPerson,
    *,
    shared: bool,
    cross_timeline: bool = False,
) -> str:
    stage, timeline = person.stage, person.timeline
    timed = _stage_value(mapping, f"{stage}@{timeline}")
    if shared and not timed:
        timed = _stage_value(mapping, f"default@{timeline}")
    if timed:
        return timed
    if not cross_timeline:
        for key in mapping:
            key_stage, _, key_timeline = (key or "").partition("@")
            if key_stage.strip().lower() == (stage or "").strip().lower() and key_timeline:
                other = _stage_value(mapping, key)
                if other:
                    return other
        bare = _stage_value(mapping, stage)
        if bare and time_hint(bare) in {"", timeline}:
            return bare
    if any(key.startswith((f"{stage}@", "default@")) for key in mapping) and not cross_timeline:
        return ""
    value = _stage_value(mapping, stage)
    if not value and shared and not (_real_stage_keys(mapping) - {"default"}):
        value = _stage_value(mapping, "default") or fallback
    if value and not _is_placeholder_lock(value) and time_hint(value) in {"", timeline}:
        return value
    if cross_timeline:
        for key in mapping:
            key_stage, _, key_timeline = (key or "").partition("@")
            if key_stage.strip().lower() == (stage or "").strip().lower() and key_timeline:
                other = _stage_value(mapping, key)
                if other:
                    return other
        if fallback and not _is_placeholder_lock(fallback):
            return fallback
    return ""


_SOURCE_SENTENCE = re.compile(r"[^.!?。！？;；\n]+[.!?。！？;；\n]?")
_YOUNG_NEIGHBOR = {"child": "teen", "teen": "child"}
_EMPTY_WEAR_CLAUSE = re.compile(
    r"(?i)^(?:(?:she|he|they|her|him|his|hers|their|the|a|an|is|was|were|"
    r"wearing|wears|wore|dressed|clad|in|with|and|still|one|her|his)\s*)+$"
)
_DANGLING_WEAR = re.compile(
    r"(?i)\b(?:wearing|wears|wore|dressed in|clad in)\b\s*(?=[,.;]|$)"
    r"|\b(?:in|with)\s+(?:a|an|the)?\s*(?=[,.;]|$)"
)
_GARMENT_WORD = re.compile(
    r"(?i)\b(?:shirt|blouse|coat|jacket|trousers|pants|skirt|suit|cardigan|"
    r"vest|tunic|sweater|hoodie|scarf|gown|robe|dress|cloak|cape|smock|shawl|"
    r"hat|boots|shoes|pinafore|uniform)\b"
)
_OUTFIT_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "with",
        "her",
        "his",
        "him",
        "she",
        "they",
        "their",
        "this",
        "that",
        "from",
        "into",
        "onto",
        "over",
        "under",
        "wearing",
        "wears",
        "wore",
        "dressed",
        "clad",
        "still",
        "keep",
        "outfit",
        "clothing",
        "clothes",
        "garment",
        "wardrobe",
    }
)


_STABLE_LOOK_RE = re.compile(
    r"(?i)\b(?:has not changed|had not changed|never changed|unchanged|"
    r"(?:same|identical) (?:face|look|appearance)|"
    r"no different (?:now|today)|"
    r"the same as (?:he|she|they|it) (?:is|was|looks?) today)\b"
    r"|始终没有变化|没有变化|跟[^。]{0,16}今天的样子|和今天[^。]{0,8}一样|"
    r"模样[^。]{0,12}(?:完全)?相似"
)


def _sentence_scene_time(source: str, start: int, sentence: str) -> str:
    """When the source places this sentence.

    A narrative "now", "today", or "现在" that only means "at that moment"
    inside a recollection stays in that recollection. It does not move the
    sentence into the story's present-day frame.
    """
    del sentence
    return scene_time_at(source, start)


def _look_is_stable(source: str) -> bool:
    """True when the source says a face or hair did not change across time."""
    return bool(_STABLE_LOOK_RE.search(source or ""))


def _lock_conflicts_with_source(
    source: str,
    values: list[str],
    timeline: str,
    *,
    field: str = "",
) -> bool:
    """True when every source occurrence of a lock belongs to another time.

    A bible key is a claim about a person, not proof that the clothing or
    hair in the quote belongs to this panel's time.  Keep the lock when the
    source does not place it at a conflicting time (or says nothing at all),
    but do not import a lock the source explicitly places in the past into a
    present display, or vice versa. Finding the quote somewhere in the book
    is not itself a conflict.
    """
    if not source or not timeline:
        return False
    found_other = False
    found_current = False
    for value in values:
        needle = (value or "").strip(" .。;；,").casefold()
        if len(needle) < 3:
            continue
        for match in _SOURCE_SENTENCE.finditer(source):
            sentence = match.group(0)
            if needle not in sentence.casefold():
                continue
            hint = _sentence_scene_time(source, match.start(), sentence)
            if timeline_accepts(timeline, hint):
                found_current = True
            else:
                found_other = True
    if found_other and not found_current:
        # Clothing stays in its scene. A face or hair the source presents as
        # unchanged still belongs to the later time it is compared with.
        if field in {"face", "hair"} and timeline == "present" and _look_is_stable(source):
            return False
        return True
    return False


def _appearance_lock(
    row: BibleCharacter,
    field: str,
    mapping: dict[str, str],
    fallback: str,
    person: PanelPerson,
    *,
    shared: bool,
    source: str,
) -> str:
    value = _timed_lock(mapping, fallback, person, shared=shared)
    if not value:
        return ""
    quotes = _stage_field_quotes(row, field, person)
    if _lock_conflicts_with_source(source, [value, *quotes], person.timeline, field=field):
        return ""
    return value


def _stage_field_quotes(row: BibleCharacter, field: str, person: PanelPerson) -> list[str]:
    quotes = []
    for key, quote in (row.stage_evidence.get(field) or {}).items():
        base, separator, timeline = key.partition("@")
        if base not in {person.stage, "default"}:
            continue
        if separator and timeline != person.timeline:
            continue
        if quote.strip():
            quotes.append(quote)
    return quotes


_SOURCE_AGE = re.compile(
    r"(?i)\b(?:about\s+)?\d{1,3}[-\s]?(?:year|yr)s?[-\s]?old\b"
    r"|\d{1,3}\s*岁|[一二三四五六七八九十]{1,3}\s*岁"
)


def _source_young_stage(
    state: AgentState,
    spec: PagePanelSpec,
    subjects: dict[str, Subject],
    stages: dict[str, tuple[str | None, int | None]],
) -> tuple[str, str, int] | None:
    """A nearby first-person age can override a stale age label.

    Unnamed narrators are often first introduced as "9-year-old ..." and then
    appear years later. The panel's source beat and its preceding context are
    the authority for that panel's age. This only acts when exactly one young
    subject is in the panel, so an unrelated age statement cannot be assigned
    to a different child.
    """
    beat = (spec.source_beat or "").strip()
    source = state.read_text() or state.source_text
    if not beat or not source:
        return None
    position = source.find(beat)
    if position < 0:
        return None
    young = []
    for name in subjects:
        explicit = subjects[name].explicit
        # An explicit adult label stays. A neighboring young label does not
        # outrank the age the source states for this scene.
        if explicit and explicit not in YOUNG:
            continue
        if not (
            explicit in YOUNG
            or stages.get(name, ("", None))[0] in YOUNG
            or bool(subjects[name].stages & YOUNG)
            or bool(young_role(name))
            or bool(young_role(subjects[name].role))
        ):
            continue
        young.append(name)
    if len(young) != 1:
        return None
    # The age has to be in this scene. A scene jump closes the previous one.
    # Character distance does not, and neither does a 2,000-character window.
    start = scene_start(source, position)
    beat_offset = position - start
    window = source[start : position + len(beat)]
    candidates: list[tuple[int, int]] = []
    for match in _SOURCE_AGE.finditer(window):
        # An age inside a parenthetical is about the aside (where a garment
        # came from, who else was there), not the person this sentence wears.
        if _inside_paren(window, match.start()):
            continue
        age = _age_from_text(match.group(0))
        if age is None or grounding.stage_for_grounded_age(age) not in YOUNG:
            continue
        local = window[max(0, match.start() - 80) : match.end() + 80]
        if not (
            re.search(r"(?i)\b(?:i|me|my)\b|我|俺|咱", local)
            or re.search(
                r"(?i)\b(?:girl|boy|child|son|daughter|teen(?:ager)?|adolescent)\b"
                r"|女孩|男孩|孩子|少女|少年|儿童",
                local,
            )
        ):
            continue
        candidates.append((abs(match.start() - beat_offset), age))
    if not candidates:
        return None
    age = min(candidates)[1]
    return young[0], grounding.stage_for_grounded_age(age), age


def _inside_paren(text: str, index: int) -> bool:
    """True when ``index`` sits inside parentheses or fullwidth parentheses."""
    before = text[:index]
    return before.count("(") > before.count(")") or before.count("（") > before.count("）")


def _about_someone_else(state: AgentState, name: str, subject: Subject, text: str) -> bool:
    """True when ``text`` names another person and not this one.

    A parenthetical or a comparison can name someone else — where a garment
    came from, who it is like — without making the sentence theirs.
    """
    text = main_clause(text)
    if subject.mentioned(text):
        return False
    others: list[str] = []
    for card in state.characters:
        if card.name != name:
            others.append(card.name)
            others.extend(card.aliases)
            others.extend(_other_person_look_labels(state, card.name))
    for row in state.bible.values():
        if row.name == name:
            continue
        others.append(row.name)
        others.extend(row.aliases)
        others.extend(_other_person_look_labels(state, row.name))
    return any(mentions(text, other) for other in others if other and other != name)


def _other_person_look_labels(state: AgentState, other_name: str) -> list[str]:
    """Role aliases that mark a hair or face sentence as belonging to someone else."""
    labels: list[str] = []
    if grounding._servant_bible_name(state) == other_name:
        labels.extend(grounding._SERVANT_CAST_ALIASES)
    if grounding._literary_bible_name(state) == other_name:
        labels.extend(grounding._NOVELIST_CAST_ALIASES)
        labels.append("你")
    if grounding._narrator_bible_name(state) == other_name:
        labels.extend(grounding._NARRATOR_CAST_ALIASES)
    return labels


def _established_age(
    state: AgentState,
    source: str,
    offset: int,
    name: str,
    subject: Subject,
) -> tuple[int | None, str]:
    """Age and stage the source has already established for this person here.

    The clothing sentence does not have to repeat the number. The latest age
    stated for this person in the same scene time still covers it.
    """
    age: int | None = None
    stage = ""
    here = _sentence_scene_time(source, offset, "")
    for match in _SOURCE_SENTENCE.finditer(source):
        if match.start() > offset:
            break
        sentence = match.group(0)
        if _about_someone_else(state, name, subject, sentence):
            continue
        found = _age_from_text(main_clause(sentence))
        if found is None:
            continue
        when = _sentence_scene_time(source, match.start(), sentence)
        if when and here and when != here:
            continue
        age = found
        stage = grounding.stage_for_grounded_age(found)
    return age, stage


def _quote_matches_resolved_age(
    state: AgentState,
    source: str,
    quote: str,
    name: str,
    subject: Subject,
    person: PanelPerson,
) -> bool:
    """The quote describes this person at the life stage resolved for this panel.

    An evidence quote may be abbreviated, paraphrased, or broken by an ellipsis.
    The age may be stated in another sentence of the same life stage. An adult
    appearance is not this younger self, and another person's sentence is not
    this person's appearance.
    """
    if not source or not quote_in_text(quote, source):
        return False
    for match in _SOURCE_SENTENCE.finditer(source):
        sentence = match.group(0)
        if not quote_in_text(quote, sentence):
            continue
        if possessed_by_other(sentence, quote, subject.gender):
            continue
        when = _sentence_scene_time(source, match.start(), sentence)
        if not timeline_accepts(person.timeline, when):
            continue
        if _about_someone_else(state, name, subject, sentence):
            continue
        age, stage = _established_age(state, source, match.start(), name, subject)
        local_age = _age_from_text(main_clause(sentence))
        if local_age is not None:
            age = local_age
            stage = grounding.stage_for_grounded_age(local_age)
        if stage and stage not in YOUNG and person.stage in YOUNG:
            continue
        if person.age is not None and age is not None and age != person.age:
            continue
        if stage and person.stage and stage != person.stage:
            continue
        if person.stage in YOUNG and stage == person.stage:
            return True
        if age is not None and grounding.stage_for_grounded_age(age) == person.stage:
            return True
    return False


def _young_neighbor_lock(
    state: AgentState,
    row: BibleCharacter,
    field: str,
    mapping: dict[str, str],
    name: str,
    subject: Subject,
    person: PanelPerson,
    source: str,
) -> str:
    """Appearance stored under the other young stage for this same person and age.

    A 9-year-old is a child even when the bible filed that child's clothes under
    teen. The source age has to be the age resolved for this panel. An adult
    lock is not a neighboring young stage, and another person's quote is not
    this person's appearance.
    """
    neighbor = _YOUNG_NEIGHBOR.get(person.stage, "")
    if not neighbor or person.age is None:
        return ""
    ranked: list[tuple[int, str]] = []
    for key, quote in (row.stage_evidence.get(field) or {}).items():
        base, separator, timeline = key.partition("@")
        if base != neighbor:
            continue
        value = _stage_value(mapping, key)
        if not value:
            continue
        # The bible may have filed this younger self under the other young
        # label, or under the other timeline label. The source's life stage
        # decides, not that key.
        if not _quote_matches_resolved_age(state, source, quote, name, subject, person):
            continue
        same_time = not separator or not timeline or timeline == person.timeline
        ranked.append((1 if same_time else 0, value))
    if not ranked:
        return ""
    ranked.sort(reverse=True)
    return ranked[0][1]


def _remember_phrase(phrases: list[str], seen: set[str], text: str) -> None:
    cleaned = (text or "").strip(" .。;；,，")
    key = cleaned.casefold()
    if len(key) < 3 or key in seen:
        return
    seen.add(key)
    phrases.append(cleaned)


def _panel_scene_origin(source: str, spec: PagePanelSpec) -> int:
    beat = (spec.source_beat or "").strip()
    if not source or not beat:
        return -1
    return source.find(beat)


def _depicted_origin(source: str, spec: PagePanelSpec | None) -> int:
    """Where the settled source span sits. Shared words do not choose a sentence."""
    if spec is None:
        return -1
    return _panel_scene_origin(source, spec)


def _same_paragraph(source: str, origin: int, start: int) -> bool:
    """True when no paragraph break sits between the two offsets."""
    if origin < 0 or start < 0 or not source:
        return False
    lo, hi = sorted((origin, start))
    return "\n" not in source[lo:hi]


def _other_time_outfit_phrases(
    state: AgentState,
    name: str,
    subject: Subject,
    person: PanelPerson,
    spec: PagePanelSpec | None = None,
) -> list[str]:
    """Clothing the source places in another time or another scene.

    The stored lock is often a translation of the evidence quote. Forbidding
    only the source-language quote leaves the translation in the action.
    """
    source = state.read_text() or state.source_text
    if not source or not person.timeline:
        return []
    row = bible_row(state, name)
    phrases: list[str] = []
    seen: set[str] = set()
    origin = _panel_scene_origin(source, spec) if spec is not None else -1
    if row is not None:
        evidence = row.stage_evidence.get("outfit") or {}
        for key, quote in evidence.items():
            value = row.stage_outfits.get(key, "")
            other = False
            if quote and _lock_conflicts_with_source(source, [quote], person.timeline):
                other = True
            elif value and _lock_conflicts_with_source(source, [value], person.timeline):
                other = True
            elif (
                quote
                and origin >= 0
                and spec is not None
                and _quote_is_other_scene(state, source, quote, origin, person, spec, name, subject)
            ):
                other = True
            if not other:
                continue
            if quote:
                _remember_phrase(phrases, seen, quote)
            if value:
                _remember_phrase(phrases, seen, value)
        for text in (row.outfit_lock, *row.stage_outfits.values()):
            if _lock_conflicts_with_source(source, [text], person.timeline):
                _remember_phrase(phrases, seen, text)
    for match in _SOURCE_SENTENCE.finditer(source):
        sentence = match.group(0)
        when = _sentence_scene_time(source, match.start(), sentence)
        if timeline_accepts(person.timeline, when):
            continue
        if not subject.mentioned(sentence):
            continue
        if possessed_by_other(sentence, worn_phrase(sentence), subject.gender):
            continue
        _remember_phrase(phrases, seen, worn_phrase(sentence))
    return phrases


def _garment_tokens(text: str) -> set[str]:
    """Garment nouns, including the last two characters of a longer CJK garment."""
    found = {match.group(0).casefold() for match in _GARMENT_WORD.finditer(text or "")}
    for chunk in re.findall(r"[\u3400-\u9fff]{2,}", text or ""):
        if chunk in _COLOR_WORDS:
            continue
        found.add(chunk)
        if len(chunk) > 2:
            suffix = chunk[-2:]
            if suffix not in _COLOR_WORDS:
                found.add(suffix)
    return {token for token in found if token not in _GENERIC_OUTFIT_WORDS}


def _panel_shares_scene(spec: PagePanelSpec, sentence: str, quote: str) -> bool:
    """The sentence states a garment this panel's beat, action, or setting also states."""
    panel = " ".join(part for part in (spec.source_beat, spec.action, spec.setting_ref) if part)
    beat = (spec.source_beat or "").strip()
    for text in (sentence, quote):
        if not text:
            continue
        if beat and (beat in text or text.strip() in beat):
            return True
        if panel and _garment_tokens(text) & _garment_tokens(panel):
            return True
    return False


def _sentence_matches_resolved_age(
    state: AgentState,
    source: str,
    start: int,
    sentence: str,
    name: str,
    subject: Subject,
    person: PanelPerson,
) -> bool:
    """The sentence is still this younger person at the age resolved for the panel."""
    if person.age is None or person.stage not in YOUNG:
        return False
    if _about_someone_else(state, name, subject, sentence):
        return False
    when = _sentence_scene_time(source, start, sentence)
    if when and not timeline_accepts(person.timeline, when):
        return False
    age, stage = _established_age(state, source, start, name, subject)
    local_age = _age_from_text(main_clause(sentence))
    if local_age is not None:
        age = local_age
        stage = grounding.stage_for_grounded_age(local_age)
    if age is None or age != person.age:
        return False
    return not stage or stage == person.stage


def _same_depicted_scene(
    state: AgentState,
    source: str,
    spec: PagePanelSpec | None,
    start: int,
    sentence: str,
    quote: str,
    name: str,
    subject: Subject,
    person: PanelPerson,
) -> bool:
    """A jump word does not by itself move this sentence into another scene.

    The person, the resolved age, and the clothing can still belong to the
    scene this panel depicts. A narrative "now" that returns to that same
    moment is the same scene too.
    """
    if spec is None:
        return False
    if _about_someone_else(state, name, subject, sentence):
        return False
    if possessed_by_other(sentence, quote, subject.gender):
        return False
    when = _sentence_scene_time(source, start, sentence)
    if when and not timeline_accepts(person.timeline, when):
        return False
    if (
        person.stage in YOUNG
        and person.age is not None
        and (
            _quote_matches_resolved_age(state, source, quote, name, subject, person)
            or _sentence_matches_resolved_age(state, source, start, sentence, name, subject, person)
        )
    ):
        return True
    return bool(narrative_moment(sentence) and _panel_shares_scene(spec, sentence, quote))


def _quote_is_other_scene(
    state: AgentState,
    source: str,
    quote: str,
    origin: int,
    person: PanelPerson,
    spec: PagePanelSpec,
    name: str,
    subject: Subject,
) -> bool:
    """True when the quote occurs and none of its hits describe this scene.

    Later text is not another scene by position alone. The same test that
    accepts clothing for this person decides it, including when the age was
    not stored.
    """
    found = False
    if origin < 0:
        origin = _depicted_origin(source, spec)
    for match in _SOURCE_SENTENCE.finditer(source):
        sentence = match.group(0)
        if not quote_in_text(quote, sentence):
            continue
        found = True
        if _hit_supports_panel(
            state,
            source,
            origin,
            match.start(),
            sentence,
            quote,
            name,
            subject,
            person,
            "outfit",
            spec,
        ):
            return False
    return found


def _forbidden_outfit_phrases(
    state: AgentState, cast: dict[str, PanelPerson], spec: PagePanelSpec | None = None
) -> list[str]:
    """Other-time or other-scene clothing that must not re-enter this panel's prompt."""
    resolved = [person.outfit.casefold() for person in cast.values() if person.outfit]
    decided = set()
    for person in cast.values():
        decided |= _specific_garments(person.outfit)
    phrases: list[str] = []
    seen: set[str] = set()
    for name, person in cast.items():
        subject = _subject(state, name, [name])
        for phrase in _other_time_outfit_phrases(state, name, subject, person, spec):
            folded = phrase.casefold()
            if any(folded in outfit or outfit in folded for outfit in resolved):
                continue
            garments = _specific_garments(phrase)
            # A paraphrase of clothing already decided for this scene is not
            # another scene's garment, even when the words differ.
            if garments and decided and garments <= decided:
                continue
            _remember_phrase(phrases, seen, _clean_cjk_garment(phrase))
    return phrases


_GARMENT_HEAD = (
    r"shirt|blouse|coat|jacket|trousers|pants|skirt|suit|cardigan|vest|tunic|"
    r"sweater|hoodie|scarf|gown|robe|dress|cloak|cape|smock|shawl|hat|boots|shoes|"
    r"outfit|attire|uniform|costume|clothing|garment|apron|pinafore|collar|patch"
)
# Modifiers stop before an action verb, so "lifting his hat" is not one
# clothing phrase. A generic head such as "outfit" still counts: a paraphrase
# often ends in that word instead of a garment noun.
_GARMENT_PHRASE_RE = re.compile(
    rf"(?i)(?<![a-z'-])(?:\b(?:a|an|the|her|his|their|my)\s+)?"
    rf"(?:(?!(?:lift(?:ing|s|ed)?|hold(?:ing|s)?|rais(?:e|ing|es|ed)|"
    rf"grip(?:ping|s|ped)?|clutch(?:ing|es|ed)?|reach(?:ing|es|ed)|"
    rf"pull(?:ing|s|ed)?|touch(?:ing|es|ed)?|tip(?:ping|s|ped)?|"
    rf"step(?:ping|s|ped)?|walk(?:ing|s|ed)?|wait(?:ing|s|ed)?|"
    rf"wear(?:ing|s)?|dressed|clad)\b)"
    rf"[a-z][a-z'-]{{2,}}\s+){{0,4}}"
    rf"\b(?:{_GARMENT_HEAD})\b"
)
_CLOTHING_INTRO_RE = re.compile(
    r"(?i)(?:\b(?:wearing|dressed\s+in|clad\s+in|into|in|with)\s+"
    r"(?:(?:a|an|the|her|his|their|my)\s+)?)?$"
)
_ACTION_OBJECT_RE = re.compile(
    r"(?i)\b(?:lift(?:ing|s|ed)?|hold(?:ing|s)?|rais(?:e|ing|es|ed)|"
    r"grip(?:ping|s|ped)?|clutch(?:ing|es|ed)?|reach(?:ing|es|ed)?|"
    r"pull(?:ing|s|ed)?|touch(?:ing|es|ed)?|tip(?:ping|s|ped)?|"
    r"remov(?:e|ing|es|ed)|wav(?:e|ing|es|ed)|carry(?:ing|ies|ied)?|"
    r"press(?:ing|es|ed)?|grab(?:bing|s|bed)?|clasp(?:ing|s|ed)?)\s+"
    r"(?:(?:his|her|their|the|a|an|my)\s+)?$"
)


def _clothing_span_start(text: str, start: int) -> int | None:
    """Where a clothing phrase begins, including the words that only introduce it.

    ``None`` means the phrase is the object of a separate action (``lifting his
    hat``) and must stay. A bare introducer (``in a``, ``wearing``) is removed
    with the phrase so the sentence does not keep a preposition with no object.
    """
    prefix = text[:start]
    if _ACTION_OBJECT_RE.search(prefix):
        return None
    intro = _CLOTHING_INTRO_RE.search(prefix)
    if intro and intro.end() == start and intro.group(0).strip():
        return intro.start()
    return start


def _cut_clothing_spans(text: str, pattern: re.Pattern[str], banned: set[str] | None) -> str:
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        if banned is not None and not (_outfit_content_words(match.group(0)) & banned):
            continue
        start = _clothing_span_start(text, match.start())
        if start is None or start < cursor:
            continue
        pieces.append(text[cursor:start])
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces)


def _strip_outfit_phrases(text: str, phrases: list[str]) -> str:
    """Drop clothing from another scene, including a translation or paraphrase.

    Literal deletion of the source-language phrase is not enough: the plan may
    have said the same garment in other words, including a phrase that ends in
    a generic word such as outfit. Remove the clothing and the words that only
    introduce it. Keep a neighboring action, and do not leave a preposition
    with no object.
    """
    if not text or not phrases:
        return text
    cleaned = text
    for phrase in sorted(phrases, key=len, reverse=True):
        cleaned = _cut_clothing_spans(cleaned, re.compile(re.escape(phrase), re.I), None)
    banned: set[str] = set()
    for phrase in phrases:
        banned |= _outfit_content_words(phrase)
    if banned:
        cleaned = _cut_clothing_spans(cleaned, _GARMENT_PHRASE_RE, banned)
    cleaned = _DANGLING_WEAR.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;.-")
    kept = [
        clause
        for clause in _split_clauses(cleaned)
        if clause and not _EMPTY_WEAR_CLAUSE.fullmatch(clause)
    ]
    return ", ".join(kept)


def _scene_window(state: AgentState, spec: PagePanelSpec) -> str:
    """Source text of this panel's scene, without another time or a later scene.

    A paragraph break bounds the scene when nothing else ties the sentence to
    this person here. Distance in characters does not.
    """
    source = state.read_text() or state.source_text
    origin = _depicted_origin(source, spec)
    if origin < 0:
        return spec.source_beat or spec.caption or ""
    parts = []
    for match in _SOURCE_SENTENCE.finditer(source):
        if not _same_paragraph(source, origin, match.start()):
            continue
        when = scene_time_at(source, match.start())
        if when and spec.timeline and not timeline_accepts(spec.timeline, when):
            continue
        if scene_jump_between(source, origin, match.start()):
            continue
        parts.append(match.group(0))
    return " ".join(parts)


def _clothing_is_grounded(phrase: str, scene_text: str) -> bool:
    if not phrase or not scene_text:
        return False
    if quote_in_text(phrase, scene_text):
        return True
    words = _outfit_content_words(phrase)
    return bool(words) and words <= _outfit_content_words(scene_text)


def _with_ungrounded_clothing(
    state: AgentState,
    spec: PagePanelSpec,
    cast: dict[str, PanelPerson],
    phrases: list[str],
) -> list[str]:
    """Drop clothing the plan names when this scene does not state it.

    A translated action can rename another scene's clothes without quoting
    them. Clothing this scene does state, and the outfit resolved for this
    scene, stay. With no source text, a stored lock is left untouched.
    """
    source = state.read_text() or state.source_text
    if not phrases and not source:
        return phrases
    if not source:
        return phrases
    scene_text = _scene_window(state, spec)
    resolved = [person.outfit for person in cast.values() if person.outfit]
    decided = any(resolved)
    extra = list(phrases)
    seen = {item.casefold() for item in extra}
    blob = " ".join(part for part in (spec.setting_ref, spec.action) if part)
    for match in _GARMENT_PHRASE_RE.finditer(blob):
        if _clothing_span_start(blob, match.start()) is None:
            continue
        phrase = re.sub(r"\s+", " ", match.group(0)).strip()
        if len(phrase) < 3 or phrase.casefold() in seen:
            continue
        folded = phrase.casefold()
        if any(folded in outfit.casefold() or outfit.casefold() in folded for outfit in resolved):
            continue
        if _clothing_is_grounded(phrase, scene_text):
            continue
        # English words do not have to appear in a source written in another
        # language. Once this scene has decided the clothing, a paraphrase of
        # it stays. A phrase that matches clothing already forbidden as another
        # scene still goes.
        if decided and not _phrase_matches_forbidden(phrase, phrases):
            continue
        seen.add(folded)
        extra.append(phrase)
    return extra


def _phrase_matches_forbidden(phrase: str, forbidden: list[str]) -> bool:
    """True when this action phrase is clothing already known to be another scene."""
    garments = _specific_garments(phrase)
    folded = phrase.casefold()
    for item in forbidden:
        if not item:
            continue
        if folded in item.casefold() or item.casefold() in folded:
            return True
        item_garments = _specific_garments(item)
        if garments and item_garments and garments <= item_garments:
            return True
    return False


_COLOR_WORDS = frozenset(
    {
        "dark",
        "light",
        "black",
        "white",
        "red",
        "blue",
        "green",
        "grey",
        "gray",
        "brown",
        "cream",
        "charcoal",
        "golden",
        "scarlet",
        "crimson",
        "pale",
        "bright",
        "navy",
        "ivory",
        "silver",
        "yellow",
        "pink",
        "purple",
        "orange",
        "beige",
        "tan",
        "blond",
        "blonde",
        "fair",
        "深色",
        "黑色",
        "白色",
        "红色",
        "蓝色",
        "灰色",
        "金色",
        "暗色",
    }
)
_SIZE_WORDS = frozenset(
    {
        "small",
        "large",
        "long",
        "short",
        "little",
        "big",
        "fitted",
        "loose",
        "old",
        "new",
        "young",
        "plain",
        "simple",
        "modest",
        "tiny",
        "wide",
    }
)
_GENERIC_OUTFIT_WORDS = frozenset(
    {"outfit", "attire", "clothing", "costume", "garment", "wardrobe"}
)
_MATCHES_CLOTHING_RE = re.compile(r"(?i)\bmatch(?:es|ed|ing)?\b|\bconsistent with\b|相符|一致|符合")


def _outfit_content_words(text: str) -> set[str]:
    words = set(re.findall(r"[a-z]{3,}", (text or "").casefold()))
    words.update(re.findall(r"[\u3400-\u9fff]{2,}", text or ""))
    return {word for word in words if word not in _OUTFIT_STOPWORDS}


def _specific_garments(text: str) -> set[str]:
    """Garment nouns, not colors, sizes, or the generic word outfit."""
    found = {match.group(0).casefold() for match in _GARMENT_WORD.finditer(text or "")}
    for chunk in re.findall(r"[\u3400-\u9fff]{2,}", text or ""):
        if chunk not in _COLOR_WORDS:
            found.add(chunk)
    return {token for token in found if token not in _GENERIC_OUTFIT_WORDS}


def _visible_outfit_contradicts(
    review_text: str, person: PanelPerson, forbidden: list[str] | None = None
) -> bool:
    """A described garment that is not the clothing decided for this panel.

    The resolved outfit is the authority. When that outfit is empty because
    the source states none for this scene, a picture of clothing the source
    places in another scene is still a contradiction. Emptiness is not
    permission to keep the other scene's garment.
    """
    forbidden = forbidden or []
    if not person.outfit:
        # Emptiness is not permission to keep another scene's garment. A shared
        # color, size, or other non-garment word is not that garment. A clause
        # that says the visible clothing matches is not overridden by one.
        for clause in re.split(r"[.;。；\n]", review_text or ""):
            if not clause.strip() or not _has_unnegated_match(_GARMENT_WORD, clause):
                continue
            if _MATCHES_CLOTHING_RE.search(clause):
                visible_garments = _specific_garments(clause)
                if not any(visible_garments & _specific_garments(phrase) for phrase in forbidden):
                    continue
            visible_garments = _specific_garments(clause)
            for phrase in forbidden:
                if phrase.casefold() in clause.casefold():
                    return True
                garments = _specific_garments(phrase)
                if visible_garments and garments and (visible_garments & garments):
                    return True
        return False
    expected = _outfit_content_words(person.outfit)
    if not expected:
        return False
    for clause in re.split(r"[.;。；\n]", review_text or ""):
        if not clause.strip() or not _observation_describes_garment(clause):
            continue
        visible = _outfit_content_words(clause)
        if not visible or visible & expected:
            continue
        # Another script with no shared words can still be this garment.
        # A different garment in the same script cannot.
        if _has_cjk(clause) != _has_cjk(person.outfit):
            continue
        return True
    return False


def _key_eligible(key: str, person: PanelPerson) -> bool:
    base = (key or "").split("@", 1)[0]
    if base in {person.stage, "default"}:
        return True
    neighbor = _YOUNG_NEIGHBOR.get(person.stage, "")
    return bool(neighbor) and base == neighbor


def _quote_hits(source: str, quote: str) -> list[tuple[int, str]]:
    hits = []
    for match in _SOURCE_SENTENCE.finditer(source or ""):
        sentence = match.group(0)
        if quote_in_text(quote, sentence):
            hits.append((match.start(), sentence))
    return hits


_FACE_CUE = re.compile(
    r"(?i)\b(?:face|eyed|eyes|freckles|cheeks?|jaw|nose|chin|scar|complexion|"
    r"rouged|hollow)\b"
    r"|脸|面容|面庞|眼睛|雀斑|脸颊|下巴|疤|憔悴"
)
_HAIR_CUE = re.compile(
    r"(?i)\b(?:hair|braids?|curls?|bun|beard|ponytail|bangs|fringe|locks)\b"
    r"|头发|发丝|短发|长发|卷发|辫子|发髻|辫"
)
_OUTFIT_CUE = re.compile(
    r"(?i)\b(?:outfits?|attire|uniform|costume|clothing|garments?|wardrobe)\b"
    r"|服装|衣裳|衣服|衣着|一身"
)


def _outfit_described(text: str) -> bool:
    if worn_phrase(text):
        return True
    if _garment_tokens(text):
        return True
    return bool(_OUTFIT_CUE.search(text or ""))


_TIME_ONLY = re.compile(
    r"(?i)^(?:years ago|today|now|then|later|the next year|that (?:day|night|year))$"
    r"|^(?:那年|后来|今天|此时|当时|第二天)$"
)
_PLACE_ONLY = re.compile(
    r"(?i)^(?:in|on|at|beside|near|by|inside|outside|into|onto|from|over|under)\s+"
    r"(?:the|a|an|that|this|his|her|their)?\s*[a-z][a-z\s-]*$"
)
_BARE_NP = re.compile(r"(?i)^(?:the|a|an|this|that|his|her|their|its)\s+[a-z]+(?:\s+[a-z]+){0,3}$")
_IRREGULAR_EVENT = re.compile(
    r"(?i)\b(?:sat|sits|stood|stands|went|goes|gone|came|comes|lay|lies|"
    r"held|holds|bought|buys|brought|brings|took|takes|gave|gives|"
    r"made|makes|ran|runs|saw|seen|sees|left|leaves|found|finds|"
    r"put|puts|got|gets|let|lets|set|sets|spoke|speaks|told|tells|"
    r"knew|knows|thought|thinks|began|begins)\b"
)
_COPULA_BEFORE = re.compile(
    r"(?i)\b(?:is|am|are|was|were|been|be|being|seem(?:s|ed)?|appear(?:s|ed)?|"
    r"feel(?:s)?|felt|become|becomes|became)\s*$"
)
_THIRD_PERSON = re.compile(r"\b(?:[Hh]e|[Ss]he|[Tt]hey|[Ii]t|[A-Z][a-z]+)\s+[a-z]{4,}(?:es|s)\b")
_ED_WORD = re.compile(r"(?i)\b[a-z]{3,}ed\b")
# A degree complement states a condition. A coverb 在 or a directional states an event.
_CJK_DEGREE = re.compile(r"得(?:厉害|很|慌|紧|不行|不得了)|非常|十分|有些|很|太|极了")
_CJK_EVENT = re.compile(
    r"进来|进去|出来|出去|上来|上去|下来|下去|回来|回去|过来|过去|起来|(?<![现存])在"
)


def _english_finite_event(text: str) -> bool:
    """True when the clause narrates an action rather than a state."""
    if _IRREGULAR_EVENT.search(text):
        return True
    if _THIRD_PERSON.search(text):
        return True
    for match in _ED_WORD.finditer(text):
        if _COPULA_BEFORE.search(text[: match.start()]):
            continue
        return True
    return False


def _descriptive_clause(clause: str) -> bool:
    """One clause that says how a person is, not only what they do."""
    text = re.sub(r"(?i)^(?:and|but|then|so)\s+", "", (clause or "").strip())
    if not text or _TIME_ONLY.search(text) or _PLACE_ONLY.search(text) or _BARE_NP.search(text):
        return False
    if _FACE_CUE.search(text) or _HAIR_CUE.search(text):
        return True
    if _has_cjk(text):
        # A degree complement or 已经 states a condition. Leftover characters
        # do not: an action clause is not a face, and a demeanor word is not
        # a face noun.
        if _CJK_DEGREE.search(text):
            return True
        if _CJK_EVENT.search(text):
            return False
        if "已经" in text:
            return True
        return False
    if _english_finite_event(text):
        return False
    return bool(re.search(r"[A-Za-z]{3,}", text))


def _person_description(text: str) -> bool:
    """The evidence states a look, demeanor, build, or condition of a person.

    A narrow face noun is not required. A bare action, a place, or a bare
    object does not describe a look. Which field the evidence was filed under
    is the caller's concern; this only asks whether the span describes someone.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if _FACE_CUE.search(raw) or _HAIR_CUE.search(raw):
        return True
    parts = [part.strip() for part in re.split(r"[,，;；]", raw) if part.strip()]
    return any(_descriptive_clause(part) for part in parts)


def _field_described(field: str, sentence: str, quote: str) -> bool:
    """The quote or its sentence actually describes this kind of appearance."""
    if field in {"face", "hair"}:
        return _person_description(sentence) or _person_description(quote)
    if field == "outfit":
        return _outfit_described(sentence) or _outfit_described(quote)
    return True


def _states_other_age(sentence: str, person: PanelPerson) -> bool:
    """A sentence that states another age of this person is another moment.

    The same scene window is not enough. No scene-jump marker is required.
    A sentence that states no age can still be this stage.
    """
    age = _age_from_text(main_clause(sentence))
    if age is None:
        return False
    if person.age is not None and age != person.age:
        return True
    stage = grounding.stage_for_grounded_age(age)
    return bool(person.stage and stage and stage != person.stage)


def _hit_supports_panel(
    state: AgentState,
    source: str,
    origin: int,
    start: int,
    sentence: str,
    quote: str,
    name: str,
    subject: Subject,
    person: PanelPerson,
    field: str,
    spec: PagePanelSpec | None = None,
) -> bool:
    """The quote describes this person in the scene this panel depicts.

    Who, the life stage, and the scene are decided before the quote is
    accepted. A sentence after the beat is still this scene when it describes
    this person here. A missing age is not another scene. Distance in
    characters is not a boundary. A quote that does not describe this field
    does not support the appearance stored beside it.
    """
    if possessed_by_other(sentence, quote, subject.gender):
        return False
    if _about_someone_else(state, name, subject, sentence):
        return False
    if _states_other_age(sentence, person):
        return False
    if not _field_described(field, sentence, quote):
        return False
    # A face or hair the source says did not change still belongs to a later
    # scene. Clothing does not.
    stable_look = _stable_look_field(field, person, source)
    if stable_look:
        return True
    if spec is not None and origin < 0:
        origin = _depicted_origin(source, spec)
    when = _sentence_scene_time(source, start, sentence)
    if not timeline_accepts(person.timeline, when):
        return False
    # An empty beat that cannot be located must not accept unlabeled clothing.
    # Clothing whose sentence names another story time was already rejected.
    if origin < 0:
        return bool(when)
    same_scene = _same_depicted_scene(
        state, source, spec, start, sentence, quote, name, subject, person
    )
    jumped = scene_jump_between(source, origin, start)
    if jumped and not same_scene:
        return False
    if field == "outfit":
        # The age can be missing and the sentence can follow the beat. Another
        # paragraph is another moment unless the person and the age still match.
        if same_scene:
            return True
        return _same_paragraph(source, origin, start)
    # A paragraph break is not another scene for a face or a hair this sentence
    # states about this person. A scene jump was already rejected above.
    return True


def _stable_look_field(field: str, person: PanelPerson, source: str) -> bool:
    """Face and hair may follow the source across time; clothing stays put."""
    return field in {"face", "hair"} and person.timeline == "present" and _look_is_stable(source)


def _clause_placement(
    state: AgentState,
    spec: PagePanelSpec,
    clause: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> str:
    """Where a clothing clause is stated: here, another scene, or nowhere."""
    if not clause or not source:
        return "none"
    origin = _depicted_origin(source, spec)
    here = False
    other = False

    def note(start: int, sentence: str, quote: str) -> None:
        nonlocal here, other
        if _hit_supports_panel(
            state, source, origin, start, sentence, quote, name, subject, person, "outfit", spec
        ):
            here = True
        else:
            other = True

    hits = _quote_hits(source, clause)
    if hits:
        for start, sentence in hits:
            note(start, sentence, clause)
    else:
        garments = _garment_tokens(clause)
        if garments:
            for match in _SOURCE_SENTENCE.finditer(source):
                sentence = match.group(0)
                if not garments & _garment_tokens(sentence):
                    continue
                note(match.start(), sentence, clause)
    if here:
        return "here"
    if other:
        return "other"
    return "none"


_LATER_CLAUSE = re.compile(
    r"(?i)^(?:later|afterwards|afterward|after that|then|the next)\b"
    r"|^(?:后来|随后|其后|之后)"
)
_CLAUSE_ACTION = re.compile(
    r"(?i)\s+(?:and\s+)?(?:lay|lies|lying|sat|sits|sitting|stood|stands|standing|"
    r"leaned|leans|leaning|waited|waits|waiting|knelt|kneels|kneeling)\b.*"
    r"|[躺趴跪蹲].*"
    r"|(?:坐|站|靠)[在着到].*"
)


def _clothing_clause(clause: str) -> str:
    """The garment in a clause, without the posture or place that follows it."""
    worn = worn_phrase(clause)
    if worn:
        return worn
    return _CLAUSE_ACTION.sub("", clause).strip(" ,;，；")


def _outfit_clauses(text: str) -> list[str]:
    """Clothing clauses, split before a later scene glued onto this one."""
    clauses: list[str] = []
    for clause in _split_clauses(text):
        pieces = re.split(
            r"(?i)\s+(?=later\b|afterwards\b|afterward\b|after that\b|the next\b)"
            r"|(?=后来|随后|其后)",
            clause,
        )
        for piece in pieces:
            piece = re.sub(r"(?i)\s+for\s*$", "", piece).strip(" ,;，；")
            if piece and not _LATER_CLAUSE.search(piece):
                clauses.append(piece)
    return clauses


def _quotes_for_outfit(row: BibleCharacter, outfit: str) -> list[str]:
    """Evidence for this outfit, including a lock whose stage map is empty.

    A quote filed under another bible key is still evidence when this outfit
    has none of its own. A key name does not prove the sentence belongs to
    that time. A lock with no quotes at all is silent.
    """
    evidence = row.stage_evidence.get("outfit") or {}
    if not (outfit or "").strip():
        return []
    own: list[str] = []
    other: list[str] = []
    for key, quote in evidence.items():
        text = (quote or "").strip()
        if not text:
            continue
        stored = (row.stage_outfits.get(key) or "").strip()
        if stored and _values_match(stored, outfit):
            own.append(text)
        else:
            other.append(text)
    if own:
        return own
    lock = (row.outfit_lock or "").strip()
    stage_values = [(key, (value or "").strip()) for key, value in row.stage_outfits.items()]
    stage_values = [(key, value) for key, value in stage_values if value]
    matched = any(_values_match(value, outfit) for _key, value in stage_values)
    if matched or not stage_values or (lock and _values_match(lock, outfit)):
        return other
    return []


def _quote_supports_outfit(
    state: AgentState,
    spec: PagePanelSpec,
    quote: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    origin = _depicted_origin(source, spec)
    for start, sentence in _quote_hits(source, quote):
        if _hit_supports_panel(
            state, source, origin, start, sentence, quote, name, subject, person, "outfit", spec
        ):
            return True
    return False


def _evidence_supports_outfit(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    outfit: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """True when a quote stored for this outfit describes it in this scene."""
    if not outfit or not source:
        return False
    return any(
        _quote_supports_outfit(state, spec, quote, person, source, name, subject)
        for quote in _quotes_for_outfit(row, outfit)
    )


def _trim_unsupported_outfit(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    outfit: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> str:
    """Keep clothing this scene states, and a lock the source never mentions.

    Clauses are judged one by one. Punctuation does not make a new outfit.
    A clause from another scene is dropped, and so is a later garment joined
    onto this scene. If nothing left belongs here, the saved outfit goes.
    A translation stays when its evidence quote describes this scene. A quote
    from another scene drops the lock, including a generated lock stored only
    as outfit_lock. Silence is not another scene: a lock with no quote stays,
    unless this scene already describes the person and states no clothing.
    """
    if not outfit or not source:
        return outfit or ""
    here: list[str] = []
    untouched: list[str] = []
    saw_other = False
    for clause in _outfit_clauses(outfit):
        clause = _clothing_clause(clause)
        if not clause:
            continue
        kind = _clause_placement(state, spec, clause, person, source, name, subject)
        if kind == "here":
            here.append(clause)
        elif kind == "other":
            saw_other = True
        else:
            untouched.append(clause)
    if here:
        return ", ".join(here)
    supported = _evidence_supports_outfit(state, spec, row, outfit, person, source, name, subject)
    if saw_other:
        if supported and untouched:
            return ", ".join(untouched)
        return ""
    if supported:
        return ", ".join(untouched)
    if _outfit_quote_is_elsewhere(state, spec, row, outfit, person, source, name, subject):
        return ""
    if _scene_describes_person(state, spec, person, source, name, subject):
        return ""
    return ", ".join(untouched)


def _outfit_quote_is_elsewhere(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    outfit: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """True when a quote stored for this outfit occurs, and not in this scene."""
    found = False
    for quote in _quotes_for_outfit(row, outfit):
        if not _quote_hits(source, quote):
            continue
        found = True
        if _quote_supports_outfit(state, spec, quote, person, source, name, subject):
            return False
    return found


def _scene_describes_person(
    state: AgentState,
    spec: PagePanelSpec,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """True when this scene describes the person and does not state an outfit.

    A source that never discusses appearance leaves a silent lock alone. A
    source that already says what the person looks like, and does not give
    this clothing, is not a reason to add a garment.
    """
    origin = _depicted_origin(source, spec)
    if origin < 0 or not source:
        return False
    described = False
    for match in _SOURCE_SENTENCE.finditer(source):
        if not _same_paragraph(source, origin, match.start()):
            continue
        if scene_jump_between(source, origin, match.start()):
            continue
        sentence = match.group(0)
        if _about_someone_else(state, name, subject, sentence):
            continue
        if _person_description(sentence):
            described = True
        if worn_phrase(sentence) or _garment_tokens(sentence):
            return False
    return described


def _wearer_is_someone_else(state: AgentState, name: str, subject: Subject, sentence: str) -> bool:
    """True when a wearing phrase is about another person in the sentence."""
    match = re.search(
        r"(?i)\b(?:wears?|wore|wearing|dressed in|clad in)\s+",
        sentence or "",
    )
    if match is None and not re.search(r"身穿|穿着|穿了|穿上|披着|身着", sentence or ""):
        return False
    if _about_someone_else(state, name, subject, sentence):
        return True
    before = sentence[: match.start()] if match is not None else sentence
    role = re.search(
        r"(?i)\b(child|boy|girl|son|daughter|baby|infant|man|woman|mother|father)\b",
        before,
    )
    if role is None:
        return False
    token = role.group(1).casefold()
    if token in f"{name} {subject.role}".casefold():
        return False
    wearer_young = bool(young_role(token))
    person_young = bool(
        young_role(subject.role)
        or young_role(name)
        or subject.default in YOUNG
        or (subject.stages & YOUNG)
    )
    return wearer_young != person_young


def _outfit_stated_for_scene(
    state: AgentState,
    spec: PagePanelSpec,
    outfit: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """True when this outfit is clothing the source gives this scene."""
    if not outfit or not source:
        return False
    return any(
        _clause_placement(state, spec, clause, person, source, name, subject) == "here"
        for clause in _split_clauses(outfit)
    )


def _outfit_backed_for_scene(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    outfit: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """True when this scene, not another one, is why the outfit was kept.

    A translation of a quote this scene states counts. A generated lock with
    no such quote does not.
    """
    if _outfit_stated_for_scene(state, spec, outfit, person, source, name, subject):
        return True
    return _evidence_supports_outfit(state, spec, row, outfit, person, source, name, subject)


_CJK_GARMENT_RE = re.compile(
    r"[\u3400-\u9fff]{0,6}(?:衬衫|衣裳|衣服|裙子|罩裙|罩衣|制服|外套|大衣|礼服|背心|长袍|短衫|校服)"
)
_CJK_GARMENT_TAIL = re.compile(r"(?:上面|下面|里面|里头)$")


def _clean_cjk_garment(text: str) -> str:
    return _CJK_GARMENT_TAIL.sub("", text or "").strip()


def _stated_garment_phrases(sentence: str) -> list[str]:
    """Garments a sentence names, without the posture or place that follows."""
    found: list[str] = []
    seen: set[str] = set()

    def add(phrase: str) -> None:
        cleaned = _clean_cjk_garment(re.sub(r"\s+", " ", phrase or "").strip(" ,;，；"))
        # Keep the possessive in the sentence so "his shirt" stays his, not hers.
        cleaned = re.sub(r"(?i)^(?:his|her|their|my)\s+", "", cleaned)
        cleaned = re.sub(r"^(?:他的|她的|我的)", "", cleaned)
        if len(cleaned) < 2:
            return
        key = cleaned.casefold()
        if key in seen:
            return
        seen.add(key)
        found.append(cleaned)

    worn = worn_phrase(sentence)
    if worn:
        add(worn)
    for match in _GARMENT_PHRASE_RE.finditer(sentence or ""):
        add(match.group(0))
    for match in _CJK_GARMENT_RE.finditer(sentence or ""):
        add(match.group(0))
    return found


def _source_stated_clothing(
    state: AgentState,
    spec: PagePanelSpec,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> str:
    """Clothing the source states for this person in this scene.

    The character bible does not have to have stored the sentence. A garment
    the sentence names counts even when it is not the object of a wearing verb.
    The closest phrase the scene test accepts wins. No phrase means the scene
    states no clothing.
    """
    if not source:
        return ""
    origin = _depicted_origin(source, spec)
    beat = spec.source_beat or spec.caption or ""
    ranked: list[tuple[int, int, str]] = []
    for match in _SOURCE_SENTENCE.finditer(source):
        sentence = match.group(0)
        if _wearer_is_someone_else(state, name, subject, sentence):
            continue
        for phrase in _stated_garment_phrases(sentence):
            phrase = look_statement("outfit", phrase, subject.gender)
            if not phrase:
                continue
            if not _hit_supports_panel(
                state,
                source,
                origin,
                match.start(),
                sentence,
                phrase,
                name,
                subject,
                person,
                "outfit",
                spec,
            ):
                continue
            gap = abs(match.start() - origin) if origin >= 0 else 0
            in_beat = 0 if beat and phrase.casefold() in beat.casefold() else 1
            ranked.append((gap, in_beat, phrase))
    if not ranked:
        return ""
    ranked.sort()
    return ranked[0][2]


def _choose_scene_field(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    field: str,
    mapping: dict[str, str],
    current: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> str:
    """Pick the appearance for this scene, not merely for stage@timeline.

    Two moments can share a stage and a timeline label. Evidence from the
    other side of a scene break, or evidence that describes someone else,
    does not justify this panel. A face or hair the source says is unchanged
    may still cross from an earlier time. Clothing may not.
    """
    if not source:
        return current
    origin = _depicted_origin(source, spec)
    evidence = row.stage_evidence.get(field) or {}
    ranked: list[tuple[tuple[int, int, int], str]] = []
    # Distance only ranks candidates the scene test has already accepted.
    # A 2,000-character window is not a scene boundary.
    for key, value in (mapping or {}).items():
        if not value or not _key_eligible(key, person):
            continue
        quote = (evidence.get(key) or "").strip()
        if not quote:
            continue
        base = key.split("@", 1)[0]
        if person.stage in YOUNG and base not in {person.stage, "default"}:
            if not _quote_matches_resolved_age(state, source, quote, name, subject, person):
                continue
        distance = None
        for start, sentence in _quote_hits(source, quote):
            if not _hit_supports_panel(
                state,
                source,
                origin,
                start,
                sentence,
                quote,
                name,
                subject,
                person,
                field,
                spec,
            ):
                continue
            gap = abs(start - origin) if origin >= 0 else 0
            if distance is None or gap < distance:
                distance = gap
        if distance is None:
            continue
        _, _, key_time = key.partition("@")
        ranked.append(
            (
                (
                    distance,
                    0 if not key_time or key_time == person.timeline else 1,
                    0 if base == person.stage else 1,
                ),
                value,
            )
        )
    if ranked:
        ranked.sort()
        best = ranked[0][1]
    elif _scene_rejects_current(
        state, spec, row, field, mapping, current, person, source, name, subject
    ):
        best = ""
    else:
        best = current
    if field == "outfit":
        best = _trim_unsupported_outfit(state, spec, row, best, person, source, name, subject)
    return look_statement(field, best, subject.gender)


def _scene_rejects_current(
    state: AgentState,
    spec: PagePanelSpec,
    row: BibleCharacter,
    field: str,
    mapping: dict[str, str],
    current: str,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
) -> bool:
    """Drop a lock whose only evidence belongs to another scene or person."""
    if not current or not source:
        return False
    evidence = row.stage_evidence.get(field) or {}
    quotes = [
        (evidence.get(key) or "").strip()
        for key, value in (mapping or {}).items()
        if _values_match(value, current) and (evidence.get(key) or "").strip()
    ]
    if field == "outfit":
        quotes = _quotes_for_outfit(row, current) or quotes
    if not quotes:
        quotes = [current]
        quotes.extend(
            clause
            for clause in _split_clauses(current)
            if len(_appearance_key(clause)) >= 8 and clause.strip() != current.strip()
        )
    origin = _depicted_origin(source, spec)
    saw_good = False
    saw_bad = False
    for quote in quotes:
        for start, sentence in _quote_hits(source, quote):
            if _hit_supports_panel(
                state, source, origin, start, sentence, quote, name, subject, person, field, spec
            ):
                saw_good = True
            else:
                saw_bad = True
    return saw_bad and not saw_good


def _resolve_person(
    state: AgentState,
    spec: PagePanelSpec,
    name: str,
    subject: Subject,
    stage: str | None,
    age: int | None,
    ages: dict[str, int],
    passages: list[tuple[str | None, str, bool]],
    label: str = "",
) -> PanelPerson:
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    if spec.timeline == "present" and stage is not None and stage not in YOUNG:
        stated = _source_age(state, name, row, card, ages)
        if stated is not None and (
            not subject.explicit or grounding.stage_for_grounded_age(stated) == stage
        ):
            age = stated
            stage = grounding.stage_for_grounded_age(stated)
    function = _row_function(name, row, card)
    role_floor = _adult_or_elder_role_floor(
        name,
        (row.role if row else "") or (card.role if card else ""),
        label,
    )
    if role_floor == "adult" and _own_elder_identity(state, name):
        role_floor = "elder"
    if role_floor and (stage or "") in YOUNG and name != grounding._narrator_bible_name(state):
        stage = role_floor
        if age is not None and grounding.stage_for_grounded_age(age) in YOUNG:
            age = None
    if function == "child" and not role_floor and (stage or "") not in {"child", "teen"}:
        adult_age = age is not None and grounding.stage_for_grounded_age(age) in {
            "adult",
            "elder",
        }
        if not adult_age:
            stage = "child"
            if age is not None and grounding.stage_for_grounded_age(age) != "child":
                age = None
    label = label or name
    person = PanelPerson(
        identity=f"identity: {label} ({subject.gender}, {function or 'extra'})",
        label=label,
        gender=subject.gender,
        stage=stage or "",
        age=age,
        timeline=spec.timeline,
    )
    if stage is None or (not stage and subject.stages):
        return person
    if row is None:
        row = BibleCharacter(name=name, face_lock=card.l1_prompt if card else "")
    source = state.read_text() or state.source_text
    look = scene_look(
        passages,
        name,
        subject,
        stage,
        row.stage_evidence,
        {"face": row.stage_faces, "hair": row.stage_hair, "outfit": row.stage_outfits},
    )
    local = local_scene_look(
        source,
        spec,
        stage,
        row.stage_evidence,
        {"face": row.stage_faces, "hair": row.stage_hair, "outfit": row.stage_outfits},
    )
    look.face = look.face or local.face
    look.hair = look.hair or local.hair
    look.outfit = look.outfit or local.outfit
    if person.age is None and look.age is not None:
        person.age = look.age
        person.stage = stage = stage or grounding.stage_for_grounded_age(look.age)
    young = stage in YOUNG
    shared = not young and (not subject.stages or stage in subject.stages)
    face, hair = look.face, look.hair
    if not face:
        face = _appearance_lock(
            row,
            "face",
            row.stage_faces,
            row.face_lock,
            person,
            shared=shared,
            source=source,
        )
    if not face:
        face = _young_neighbor_lock(
            state, row, "face", row.stage_faces, name, subject, person, source
        )
    if not hair:
        hair = _appearance_lock(
            row,
            "hair",
            row.stage_hair,
            row.hair_lock,
            person,
            shared=shared,
            source=source,
        )
    if not hair:
        hair = _young_neighbor_lock(
            state, row, "hair", row.stage_hair, name, subject, person, source
        )
    outfit = look.outfit
    # A quote that merely occurs somewhere in the book is not a reason to drop
    # the appearance this panel's time still owns. Another time is a conflict
    # inside _appearance_lock; distance from the beat is not.
    if not outfit:
        outfit = _appearance_lock(
            row,
            "outfit",
            row.stage_outfits,
            row.outfit_lock,
            person,
            shared=shared,
            source=source,
        )
    if not outfit:
        outfit = _young_neighbor_lock(
            state, row, "outfit", row.stage_outfits, name, subject, person, source
        )
    face = _choose_scene_field(
        state, spec, row, "face", row.stage_faces, face, person, source, name, subject
    )
    hair = _choose_scene_field(
        state, spec, row, "hair", row.stage_hair, hair, person, source, name, subject
    )
    outfit = _choose_scene_field(
        state, spec, row, "outfit", row.stage_outfits, outfit, person, source, name, subject
    )
    # Clothing the source states for this scene wins over a bible garment from
    # another scene. A translation whose quote does describe this scene stays.
    stated_now = _source_stated_clothing(state, spec, person, source, name, subject)
    if stated_now and not _outfit_backed_for_scene(
        state, spec, row, outfit, person, source, name, subject
    ):
        outfit = stated_now
    face = _strip_style_from_face(face, state.style_guide)
    if young or (person.timeline == "present" and (person.age is not None or source)):
        face, hair = strip_age_phrases(face), strip_age_phrases(hair)
    else:
        face, hair = strip_age_expressions(face), strip_age_expressions(hair)
    if hair or young:
        face = _without_hair_phrase(face)
    face = _identity_text(face, keep_outfit=False)
    person.face = _young_face(face) if young else face
    person.hair = hair
    scene = f"{spec.setting_ref} {spec.action}"
    # Clothing the source states for this person in this scene is stored even
    # when the action already names that garment. A fallback lock still yields
    # when the action names clothing the source did not give this scene.
    stated = _outfit_stated_for_scene(state, spec, outfit, person, source, name, subject)
    if outfit and (look.outfit or stated or not _OUTFIT_WORD_RE.search(scene)):
        if not look.outfit:
            outfit = _filter_forbidden_outfit(state, outfit, scene)
        person.outfit = _identity_text(outfit, keep_outfit=True)
    if not person.face:
        person.face = _source_stated_feature(state, spec, person, source, name, subject, "face")
    if not person.hair:
        person.hair = _source_stated_feature(state, spec, person, source, name, subject, "hair")
    if person.hair and _hair_copied_from_other(state, name, person.hair):
        person.hair = ""
    person.face = look_statement("face", person.face, person.gender)
    person.hair = _strip_invented_hair_hedge(look_statement("hair", person.hair, person.gender))
    person.outfit = look_statement("outfit", person.outfit, person.gender)
    return person


_FACE_FEATURE = re.compile(
    r"(?i)\b(?:face|eyes|freckles|cheeks|jaw|nose|chin|scar)\b|脸|面庞|眼睛|雀斑|下巴|疤"
)
_HAIR_FEATURE = re.compile(
    r"(?i)\b(?:hair|braids?|curls?|bun|ponytail|bangs|fringe)\b"
    r"|头发|发丝|短发|长发|卷发|辫子|发髻|鬓"
)


def _hair_copied_from_other(state: AgentState, name: str, hair: str) -> bool:
    """True when ``hair`` matches another character's lock and not this person's."""
    blob = (hair or "").strip()
    if not blob:
        return False
    english = (_english_identity_look(blob) or blob).casefold()
    own = bible_row(state, name)
    own_values = []
    if own is not None:
        own_values = [own.hair_lock, *(own.stage_hair or {}).values()]
    own_folded = {
        (_english_identity_look(value) or value).casefold()
        for value in own_values
        if (value or "").strip()
    }
    if english in own_folded or blob.casefold() in {
        (value or "").strip().casefold() for value in own_values if (value or "").strip()
    }:
        return False
    for other, row in state.bible.items():
        if other == name:
            continue
        for value in (row.hair_lock, *(row.stage_hair or {}).values()):
            text = (value or "").strip()
            if not text:
                continue
            other_english = (_english_identity_look(text) or text).casefold()
            if blob.casefold() == text.casefold() or english == other_english:
                return True
            if "灰白" in blob and ("灰白" in text or "gray-white" in other_english):
                return True
    return False


def _source_stated_feature(
    state: AgentState,
    spec: PagePanelSpec,
    person: PanelPerson,
    source: str,
    name: str,
    subject: Subject,
    field: str,
) -> str:
    """A face or hair the source states for this person in this moment.

    A bible lock is not required. Build, an action, and another age are not
    this statement. The closest sentence this moment still accepts wins.
    """
    if not source:
        return ""
    origin = _depicted_origin(source, spec)
    feature = _FACE_FEATURE if field == "face" else _HAIR_FEATURE
    ranked: list[tuple[int, str]] = []
    for match in _SOURCE_SENTENCE.finditer(source):
        sentence = match.group(0)
        if _about_someone_else(state, name, subject, sentence):
            continue
        if _wearer_is_someone_else(state, name, subject, sentence):
            continue
        detail = look_statement(field, sentence, subject.gender)
        if not detail or not feature.search(detail):
            continue
        if not _hit_supports_panel(
            state,
            source,
            origin,
            match.start(),
            sentence,
            detail,
            name,
            subject,
            person,
            field,
            spec,
        ):
            continue
        gap = abs(match.start() - origin) if origin >= 0 else 0
        ranked.append((gap, detail))
    if not ranked:
        return ""
    ranked.sort()
    return ranked[0][1]


def _held_object(text: str) -> bool:
    """A clause that handles an object, rather than a face, hair, or garment."""
    return bool(
        re.search(
            r"(?i)\b(?:hold(?:ing|s)?|grip(?:ping|s|ped)?|lift(?:ing|s|ed)?|"
            r"tip(?:ping|s|ped)?|clutch(?:ing|es|ed)?|carr(?:y|ies|ying|ied))\s+"
            r"(?:(?:his|her|their|the|a|an|my)\s+)?[a-z]",
            text or "",
        )
    )


_IN_HAND = re.compile(r"(?i)\bin (?:(?:his|her|their|the|a|an)\s+)?hands?\b")
_PASSIVE_HELD = re.compile(r"(?i)\b(?:held|carried|clutched|gripped)\b(?!\s+back\b)")
_SCENE_SETTING = re.compile(
    r"(?i)\b(?:seated|sitting|standing|crouched|kneeling|lying|leaning|hunched|"
    r"perched|resting|reclining|slumped)\s+(?:at|in|on|by|beside|near|against)\b"
    r"|\b(?:at|by|beside|near)\s+(?:a|an|the)\s+(?:(?:small|large|wooden|narrow|candlelit|old)\s+)*"
    r"(?:writing\s+)?(?:table|desk|bed|chair|bench|door|doorway|window|staircase|stairs|wall|counter|mantel)\b"
    r"|\b(?:desk|table)\s+with\b"
    r"|\bwriting\s+(?:table|desk)\b"
    r"|\bat\s+hand\b"
    r"|\b(?:apartment|room)\s+interior\b"
    r"|\binterior\s+with\b"
    r"|\b(?:candlelight|lamplight)\b"
    r"|\bsewn\s+onto\b"
)
_WEARABLE_ACCESSORY_RE = re.compile(
    r"(?i)\b(?:satchel|hat|cap|gloves?|scarf|shawl|cloak|coat|cape|"
    r"handbag|purse|bag|umbrella|parasol|spectacles|glasses)\b"
)
_LOCOMOTION = re.compile(
    r"(?i)\b(?:climb(?:s|ing|ed)?|walk(?:s|ing|ed)?|ran|run(?:s|ning)?|"
    r"gait|stride|locomotion|(?:lively|light|quick|brisk)\s+steps|steps)\b"
    r"|\btwo-steps-at-a-time\b"
    r"|\b(?:up|down)\s+the\s+stairs\b"
    r"|\bstaircase\b"
    r"|\bwhen\s+(?:he|she|they)\b"
    r"|\bcovered\s+by\b"
    r"|步伐|步态|脚步|上楼|下楼|两步一级|走路|行走|奔跑|跑步|攀爬|举止"
)
_FACE_SCENERY = re.compile(
    r"(?i)\b(?:visible in the background|background|beds?|candles?|"
    r"burning at the corners|tables?|windows?|doors?|rooms?|corridors?|"
    r"furniture)\b"
    r"|背景|床|蜡烛|桌子|窗户|门廊"
)
_FACE_KEEP = re.compile(r"(?i)\b(?:eyes?|face|feverish|exhausted|brow|mouth|smile|cheeks?|lips?)\b")
_NEGATED_LOOK = re.compile(
    r"(?i)\b(?:no|without|not)\b.{0,24}\b(?:grey|gray|white|silver|glasses|spectacles|"
    r"cap|hat)\b"
)
_STAGE_METAPHOR = re.compile(
    r"(?i)\b(?:elder|elderly|old man|old woman|youth|child|children|teen|teenager)\b"
)
_ELDER_METAPHOR = re.compile(r"(?i)\b(?:elder|elderly|old man|old woman)\b")
_HANDWRITING_CUE = re.compile(
    r"(?i)\b(?:with\s+)?(?:handwritten|hand-written|handwriting|written)\s+"
    r"(?:lines|text|words|letters|notes|characters)\b"
    r"|\b(?:small|unsteady|uneven|shaky)\s+(?:handwritten\s+)?(?:characters|letters|lines|handwriting)\b"
    r"|\b(?:scrawled|handwritten)\s+(?:heading|title|line|text|lettering)\b"
    # "visible letter" can demand readable mail text; "written letter" after a hyphen
    # (stranger-written letter) is a physical mail prop, not a handwriting cue.
    r"|\bvisible\s+(?:letter|text|words|writing|handwriting)\b"
    r"|(?<![\w-])written\s+(?:text|words|writing|handwriting)\b"
    r"|手写|笔迹|字迹|标题|一行[^。；;]{0,12}(?:字|手写)"
)
_FEMININE_GARMENT = re.compile(
    r"(?i)\b(?:skirts?|dress(?:es)?|blouses?|gowns?|pinafores?)\b|裙|女衫"
)
_MASCULINE_GARMENT = re.compile(
    r"(?i)\b(?:trousers|pants|suit|necktie|waistcoat|breeches)\b|长裤|西装|马甲"
)
_FACE_ACTION = re.compile(
    r"(?i)\b(?:writing|wearing)\b"
    r"|\bhands?\s+clasped\b"
    r"|\blooking\s+(?:across|toward|towards|at)\b"
    r"|笔迹"
)
_CJK_HELD = re.compile(r"拿在手中|手里拿着")


def _held_prop_clause(clause: str) -> bool:
    """A held object, including a Chinese clause that keeps a prop in hand."""
    text = clause or ""
    return bool(
        _held_object(text)
        or _IN_HAND.search(text)
        or _PASSIVE_HELD.search(text)
        or _CJK_HELD.search(text)
    )


def _outfit_transient_clause(clause: str) -> bool:
    """Held props and pose/location clauses are not a permanent outfit."""
    text = (clause or "").strip()
    if _SCENE_SETTING.search(text):
        return True
    if _held_prop_clause(text):
        if _WEARABLE_ACCESSORY_RE.search(text) and not re.search(
            r"(?i)\b(?:feather\s+duster|duster|candle|letter|book|pen|lamp|cup|glass|tray)\b",
            text,
        ):
            if re.search(r"(?i)\b(?:satchel|gloves?|scarf|shawl|bag|handbag|purse)\b", text):
                return False
        return True
    return False


def _transient_look_clause(clause: str) -> bool:
    """A held object or scene action, not a permanent face or hair trait."""
    text = clause or ""
    return bool(
        _held_prop_clause(text)
        or _SCENE_SETTING.search(text)
        or _LOCOMOTION.search(text)
        or _FACE_ACTION.search(text)
        or _FACE_PROP_CLAUSE.search(text)
        or _cjk_action_clause(text)
    )


_MEMORY_OUTFIT_CLAUSE = re.compile(
    r"(?i)\b(?:mentioned|recalled|remembered)\s+in\s+memory\b|记忆中|回忆中"
)


def strip_transient_look(field: str, value: str) -> str:
    """Keep permanent look traits; drop held props and scene actions."""
    text = (value or "").strip()
    if not text:
        return text
    if field in {"face", "hair"}:
        drop = _transient_look_clause
    elif field == "outfit":
        drop = _outfit_transient_clause
    else:
        return text
    kept = [
        clause
        for clause in _split_clauses(text)
        if not drop(clause) and not _MEMORY_OUTFIT_CLAUSE.search(clause)
    ]
    if field == "face":
        kept = [clause for clause in kept if not _face_scenery_clause(clause)]
        kept = _drop_duplicate_worded_age(kept)
    kept = [clause for clause in kept if not _NEGATED_LOOK.search(clause)]
    kept = [clause for clause in kept if clause.casefold() != "none"]
    if ";" in text:
        return "; ".join(kept)
    return ", ".join(kept)


def _face_scenery_clause(clause: str) -> bool:
    return bool(_FACE_SCENERY.search(clause) and not _FACE_KEEP.search(clause))


def _drop_duplicate_worded_age(clauses: list[str]) -> list[str]:
    joined = " ".join(clauses)
    if not re.search(r"\d{1,3}", joined):
        return clauses
    return [
        clause
        for clause in clauses
        if not re.search(
            r"(?i)\bin\s+(?:his|her|their)\s+(?:early|mid|late)[-\s]+"
            r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
            r"twenties|thirties|forties|fifties)\b",
            clause,
        )
    ]


def sanitize_stage_look(stage: str, field: str, value: str, *, role: str = "") -> str:
    """Drop stage-contradictory metaphors, school attire on adults, and negated clauses."""
    text = strip_transient_look(field, value)
    if not text:
        return text
    stage = (stage or "").split("@", 1)[0]
    kept = []
    for clause in _split_clauses(text):
        if clause.casefold() == "none" or _NEGATED_LOOK.search(clause):
            continue
        if stage == "adult" and _STAGE_METAPHOR.search(clause):
            continue
        if field == "outfit" and stage_incompatible_outfit(clause, stage=stage, role=role):
            continue
        if stage in {"child", "teen"} and (
            _ELDER_METAPHOR.search(clause) or _ADULT_FACE_ON_YOUNG.search(clause)
        ):
            continue
        kept.append(clause)
    if ";" in (value or ""):
        return "; ".join(kept)
    return ", ".join(kept)


_BLANK_WRITING_EXPECTATION = re.compile(
    r"(?i)\b(?:opening|first|top)\s+line\b"
    r"|\b(?:written|visible)\s+(?:across|on)\b"
    r"|\b(?:readable|visible)\s+(?:text|words|writing|handwriting|letter)\b"
    r"|\b(?:scrawled|handwritten|uneven)\s+(?:heading|title|handwriting|text|lettering)\b"
    r"|(?<!\bno )(?<!\bzero )(?<!\bwithout )\b(?:handwritten|hand-written|handwriting)\b"
    r"|第一行|开篇|写着|标题|手写|笔迹|字迹"
)
_PAPER_SURFACE = re.compile(
    r"(?i)\b(?:letters?|notes?|papers?|sheets?|pages?|envelopes?|cards?)\b"
    r"|信纸|信封|纸页|信笺|便条|纸张"
)
_PAPER_PROP = re.compile(
    r"(?i)\b(?:letters?|notes?|papers?|sheets?|pages?|envelopes?|cards?|"
    r"documents?|newspapers?|permits?|blueprints?|manuscripts?|charts?|"
    r"books?|packets?)\b"
    r"|信纸|信封|纸页|信笺|便条|纸张|报纸|文件|证件"
)
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_SPOKEN_DARK_MARKS = re.compile(
    r"(?i)(?:[,;]\s*)?(?:a few\s+)?indecipherable dark marks"
    r"(?:\s+floating)?(?:\s+near\s+(?:his|her|their|the)\s+(?:mouth|lips?))?"
)
_READABLE_LINE_DEMAND = re.compile(
    r"(?i)\b(?:opening|first|top|last)\s+(?:handwritten\s+)?line\b"
    r"|\b(?:scrawled|uneven|handwritten|hand-written)\s+(?:heading|title|handwriting|lines?)\b"
    r"|\b(?:visible|written|readable)\s+(?:letter|text|words|writing|handwriting)\b"
    r"|第一行|开篇|标题"
)
_VISIBLE_WRITING_DEMAND = re.compile(
    r"(?i)\b(?:scrawled|uneven)\s+(?:heading|handwriting|title)\b"
    r"|\b(?:visible|written|readable)\s+(?:letter|text|words|writing|handwriting)\b"
    r"|\b(?:opening|first|top|last)\s+(?:handwritten\s+)?line\b"
    r"|\bhandwritten\s+(?:lines?|letter|heading|text)\b"
    r"|(?<!\bno )(?<!\bzero )(?<!\bwithout )\b(?:handwrit(?:ing|ten)|hand-written)\b"
    r"|\b(?:script|written|heading|marks?|text)\b"
    r"|标题|第一行|开篇|写着|手写的信|手写字|手写|笔迹"
)


_POSE_KEEP_CLAUSE_RE = re.compile(
    r"(?i)\b(?:leans?(?:\s+back)?|leaning|sits?|sitting|seated|stands?|standing|"
    r"lies|lying|kneels?|kneeling|walks?|walking|waits?|waiting|holds?|holding|"
    r"resting|reaches?|reaching)\b"
    r"|往.{0,8}一靠|靠|坐|站|躺|跪|走|等|拿|握|伸"
)


def _blank_paper_wording(text: str) -> str:
    """Strip handwriting demands without deleting a person-pose clause that names a letter prop."""
    kept = []
    cream = _BLANK_CREAM_PAPER_CLOSEUP
    for clause in re.split(r"(?<=[.!?。！？;；])\s*", text or ""):
        if not clause.strip():
            continue
        if cream in clause:
            kept.append(clause.strip())
            continue
        if _HANDWRITING_CUE.search(clause):
            if _POSE_KEEP_CLAUSE_RE.search(clause) or _FULL_BODY_POSE.search(clause):
                cleaned_clause = _HANDWRITING_CUE.sub(" ", clause)
                cleaned_clause = re.sub(r"\s+", " ", cleaned_clause).strip(" ,;.-")
                if cleaned_clause:
                    kept.append(cleaned_clause)
                continue
            continue
        kept.append(clause.strip())
    cleaned = " ".join(kept)
    if cream in cleaned:
        cleaned = cleaned.replace(cream, "BLANKPAPERCLAUSETOKEN")
        cleaned = _HANDWRITING_CUE.sub("", cleaned)
        cleaned = cleaned.replace("BLANKPAPERCLAUSETOKEN", cream)
    else:
        cleaned = _HANDWRITING_CUE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.-")


_BLANK_DEMAND_PHRASES = (
    (re.compile(r"(?i)\bvisible handwriting on the opening line(?: of)?\b"), " "),
    (re.compile(r"(?i)\bthe top line of handwriting\b"), "the surface"),
    (re.compile(r"(?i)\b(?:opening|first|top|last)\s+(?:handwritten\s+)?line\b"), "surface"),
    (re.compile(r"(?i)\bhandwritten\s+(?:heading|title|lines?|characters|text)\b"), " "),
    (re.compile(r"(?i)\bthe handwriting is\b"), "the surface is"),
    (
        re.compile(
            r"(?i)\b(?:visible|written|readable)\s+(?:letter|text|words|writing|handwriting)\b"
        ),
        " ",
    ),
    (
        re.compile(
            r"(?i)(?<!\bno )(?<!\bzero )(?<!\bwithout )\b(?:handwrit(?:ing|ten)|hand-written)\b"
        ),
        " ",
    ),
    (re.compile(r"手写|笔迹|字迹|标题|第一行|开篇|写着"), " "),
)


def _blank_paper_review_text(text: str) -> str:
    if not (text or "").strip():
        return ""
    # Keep the blank-paper constraint intact; it names handwriting only to forbid it.
    cream = _BLANK_CREAM_PAPER_CLOSEUP
    protected = cream in (text or "")
    source = (text or "").replace(cream, "BLANKPAPERCLAUSETOKEN") if protected else text
    # Replace writing-demand phrases as units so nouns and prepositions stay.
    cleaned = unquoted(source)
    # Phrase replacements first, then the older demand regexes, then repair
    # any leftover broken fragments such as "The is" or "on the of".
    for pattern, replacement in _BLANK_DEMAND_PHRASES:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = _HANDWRITING_CUE.sub(" ", cleaned)
    cleaned = _BLANK_WRITING_EXPECTATION.sub(" ", cleaned)
    cleaned = _VISIBLE_WRITING_DEMAND.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"(?i)\bthe\s+is\b", "the surface is", cleaned)
    cleaned = re.sub(r"(?i)\bon\s+the\s+of\b", "of", cleaned)
    cleaned = re.sub(r"(?i)\bno address it\b", "no address on it", cleaned)
    cleaned = re.sub(r"(?i)\bno signature the\b", "no signature on the", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:.-")
    cleaned = re.sub(r"(?i)(^|[;:.]\s*)of the page\b", r"\1the page", cleaned)
    if protected:
        cleaned = cleaned.replace("BLANKPAPERCLAUSETOKEN", cream)
    return cleaned or "blank unmarked paper"


def _female_teen_fallback(state: AgentState, name: str, person: PanelPerson) -> str:
    row = bible_row(state, name)
    return deterministic_outfit_lock(
        name,
        "female",
        era=state.era,
        style_guide=state.style_guide,
        forbidden=state.era_forbidden_wardrobe,
        role=row.role if row is not None else person.label or name,
        narrative_function=row.narrative_function if row is not None else "",
        stage=person.stage or "teen",
    )


def _male_outfit_on_female(outfit: str) -> bool:
    text = outfit or ""
    if not text or _FEMININE_GARMENT.search(text):
        return False
    return bool(_MASCULINE_GARMENT.search(text))


def _outfit_stage_fallback(
    state: AgentState,
    name: str,
    person: PanelPerson,
    mapping: dict[str, str] | None,
    fallback: str,
) -> str:
    """Fill a missing stage outfit from the lock, a same-stage look, or the era."""
    outfits = mapping or {}
    stage = (person.stage or "").strip().lower()
    row = bible_row(state, name)
    role = (row.role if row is not None else "") or person.depicted_role or person.label

    def _stage_ok(text: str) -> bool:
        if not text or _is_invalid_outfit_lock(text):
            return False
        if stage_incompatible_outfit(text, stage=stage, role=role):
            return False
        if stage in {"adult", "elder"} and _young_stage_look(state, name, text):
            return False
        return True

    timed = _timed_lock(outfits, fallback, person, shared=person.stage not in YOUNG)
    if _stage_ok(timed):
        return timed
    lock = (fallback or "").strip()
    if _stage_ok(lock):
        return lock
    for key, value in outfits.items():
        key_stage, _, _timeline = (key or "").partition("@")
        text = (value or "").strip()
        if key_stage.strip().lower() == stage and _stage_ok(text):
            return text
    if stage not in YOUNG:
        for fallback_key in ("adult@present", "adult", "adult@past", "default@present", "default"):
            text = (outfits.get(fallback_key) or "").strip()
            if _stage_ok(text):
                return text
    row = bible_row(state, name)
    gender = person.gender if person.gender in {"male", "female"} else ""
    if not gender and row is not None and row.gender in {"male", "female"}:
        gender = row.gender
    if (state.era or "").strip():
        return deterministic_outfit_lock(
            name,
            gender,
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
            role=row.role if row is not None else "",
            narrative_function=row.narrative_function if row is not None else "",
            stage=person.stage,
        ) or default_outfit_for_era(state.era, state.style_guide)
    return ""


def _gendered_outfit(state: AgentState, name: str, person: PanelPerson) -> str:
    """Keep this character's own outfit, and never a feminine fallback on a male."""
    row = bible_row(state, name)
    role = (row.role if row is not None else "") or person.depicted_role or person.label
    outfit = strip_transient_look("outfit", (person.outfit or "").strip())
    if _is_invalid_outfit_lock(outfit) or stage_incompatible_outfit(
        outfit, stage=person.stage, role=role
    ):
        outfit = ""
    gender = person.gender
    if gender not in {"male", "female"} and row is not None:
        gender = row.gender
    if gender not in {"male", "female"}:
        inferred = infer_gender(
            name=name, role=(row.role if row is not None else person.label) or name
        )
        if inferred in {"male", "female"}:
            gender = inferred
    own = ""
    if row is not None:
        own = (
            _timed_lock(
                row.stage_outfits or {},
                "",
                person,
                shared=person.stage not in YOUNG,
            )
            or row.outfit_lock
        )
        own = strip_transient_look("outfit", own)
        if _is_invalid_outfit_lock(own) or stage_incompatible_outfit(
            own, stage=person.stage, role=role
        ):
            fallback_lock = strip_transient_look("outfit", (row.outfit_lock or "").strip())
            own = (
                ""
                if (
                    _is_invalid_outfit_lock(fallback_lock)
                    or stage_incompatible_outfit(fallback_lock, stage=person.stage, role=role)
                )
                else fallback_lock
            )
    if outfit:
        outfit = _rewrite_period_sport_coat(outfit, state.era, state.style_guide)
    if outfit and re.search(
        r"(?i)运动服|运动装|\b(?:dashing\s+)?(?:casual\s+)?sports?\s+(?:jacket|coat|outfit|suit)\b",
        outfit,
    ):
        outfit = repair_outfit_lock(
            outfit,
            era=state.era,
            style_guide=state.style_guide,
            canonical_name=name,
            gender=gender if gender in {"male", "female"} else "",
        )
    if own:
        own = _rewrite_period_sport_coat(own, state.era, state.style_guide)
    if own and re.search(
        r"(?i)运动服|运动装|\b(?:dashing\s+)?(?:casual\s+)?sports?\s+(?:jacket|coat|outfit|suit)\b",
        own,
    ):
        own = repair_outfit_lock(
            own,
            era=state.era,
            style_guide=state.style_guide,
            canonical_name=name,
            gender=gender if gender in {"male", "female"} else "",
        )
    if gender == "male" and _FEMININE_GARMENT.search(outfit):
        if own and not _FEMININE_GARMENT.search(own):
            return own
        return deterministic_outfit_lock(
            name,
            "male",
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
        )
    if gender == "female" and _male_outfit_on_female(outfit):
        if own and not _male_outfit_on_female(own):
            return own
        if person.stage in {"child", "teen"}:
            return _female_teen_fallback(state, name, person)
        return deterministic_outfit_lock(
            name,
            "female",
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
            role=row.role if row is not None else "",
            narrative_function=row.narrative_function if row is not None else "",
            stage=person.stage,
        )
    if outfit:
        return outfit
    if (
        own
        and not _is_placeholder_lock(own)
        and not (gender == "male" and _FEMININE_GARMENT.search(own))
        and not (gender == "female" and _male_outfit_on_female(own))
    ):
        return own
    if not outfit:
        fallback = deterministic_outfit_lock(
            name,
            gender if gender in {"male", "female"} else "",
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
            role=row.role if row is not None else "",
            narrative_function=row.narrative_function if row is not None else "",
            stage=person.stage,
        )
        if gender == "female" and person.stage in {"child", "teen"}:
            return _female_teen_fallback(state, name, person)
        return fallback
    return outfit


_SHOT_GARMENT_STOP = (
    r"(?:in|on|at|of|off|to|from|by|with|into|onto|over|under|through|"
    r"across|along|around|near|beside|behind|between|against|toward|towards|"
    r"and|or|but|while|as|that|which|who|whose|when|where|"
    r"his|her|their|my|your|our|the|a|an|"
    r"is|are|was|were|be|been|being|has|have|had|"
    r"wear|wears|wore|wearing|dressed|clad|"
    r"step|steps|stepped|stepping|walk|walks|walked|walking|"
    r"stand|stands|stood|standing|sit|sits|sat|sitting|"
    r"hold|holds|held|holding|pull|pulls|pulled|pulling|"
    r"open|opens|opened|opening|enter|enters|entered|entering|"
    r"leave|leaves|left|leaving|cross|crosses|crossed|crossing)"
)
_SHOT_GARMENT = re.compile(
    rf"(?i)\b((?:a|an|the|his|her|their)\s+"
    rf"(?:(?!{_SHOT_GARMENT_STOP}\b)[\w'-]+\s+){{0,4}}"
    r"(?:shirt|blouse|coat|jacket|trousers|pants|skirt|suit|cardigan|"
    r"vest|tunic|sweater|hoodie|scarf|gown|robe|dress|cloak|cape|smock|shawl|"
    r"apron|pinafore))\b"
    r"|((?:[\u4e00-\u9fff]{0,4})(?:衬衫|外套|长裙|短裙|长裤|罩衫|袍子|毛衣|罩裙))"
)


def _generic_outfit(state: AgentState, name: str, outfit: str, row: BibleCharacter | None) -> bool:
    text = (outfit or "").strip()
    if not text:
        return True
    gender = row.gender if row is not None else ""
    defaults = {
        (row.outfit_lock if row is not None else "") or "",
        deterministic_outfit_lock(
            name,
            gender if gender in {"male", "female"} else "",
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
        ),
        default_outfit_for_era(state.era, state.style_guide),
    }
    if text in defaults:
        return True
    if row is None:
        return False
    stage_values = {
        (value or "").strip()
        for value in (row.stage_outfits or {}).values()
        if (value or "").strip() and not _is_placeholder_lock(value)
    }
    return text not in stage_values and text == (row.outfit_lock or "").strip()


def _shot_garment(name: str, moment: str, *, sole: bool) -> str:
    text = moment or ""
    if not text:
        return ""
    window = text
    if not sole:
        clauses = [part.strip() for part in re.split(r"(?<=[.;。；])\s*", text) if part.strip()]
        named = [clause for clause in clauses if name and name.casefold() in clause.casefold()]
        if not named:
            return ""
        window = " ".join(named)
    match = _SHOT_GARMENT.search(window)
    if not match:
        return ""
    garment = (match.group(1) or match.group(2) or "").strip()
    if match.group(1):
        poss = re.match(r"(?i)^(?:his|her|their)\s+(.+)$", garment)
        if poss:
            rest = poss.group(1).strip()
            article = "an" if rest[:1].lower() in {"a", "e", "i", "o", "u"} else "a"
            garment = f"{article} {rest}"
    return garment


def _prefer_shot_garment(
    state: AgentState,
    name: str,
    person: PanelPerson,
    moment: str,
    *,
    sole: bool,
) -> str:
    outfit = (person.outfit or "").strip()
    if sole and _SCHOOL_APRON.search(moment or ""):
        return (
            "a patched school apron"
            if re.search(r"(?i)\bpatched\b|补", moment or "")
            else "a school apron"
        )
    garment = _shot_garment(name, moment, sole=sole)
    if not garment:
        return outfit
    # "搁在他的白衬衫上面" is the dead boy's shirt, not the grieving woman's clothes.
    if sole and (person.stage or "") not in {"child", "teen"}:
        noun = re.sub(r"^(?:在)?(?:他的|她的|(?i:his|her|their)\s+)", "", garment).strip()
        owned_by_other = (
            re.search(
                r"(他的|她的|\bhis\s+|\bher\s+)" + re.escape(noun),
                moment or "",
                re.I,
            )
            if noun
            else None
        )
        row_owner = bible_row(state, name)
        owner_gender = (person.gender or "") or (row_owner.gender if row_owner is not None else "")
        if (
            owned_by_other
            and owner_gender == "female"
            and re.search(r"他的|\bhis\s+", owned_by_other.group(0), re.I)
        ):
            return outfit
        if (
            owned_by_other
            and owner_gender == "male"
            and re.search(r"她的|\bher\s+", owned_by_other.group(0), re.I)
        ):
            return outfit
    if _pre_1935_era(state.era, state.style_guide) and _PERIOD_SPORT_COAT_RE.search(garment):
        if outfit and not _is_placeholder_lock(outfit) and not _PERIOD_SPORT_COAT_RE.search(outfit):
            return outfit
        garment = _rewrite_period_sport_coat(garment, state.era, state.style_guide)
    if garment.casefold() in outfit.casefold():
        return outfit
    row = bible_row(state, name)
    if _generic_outfit(state, name, outfit, row):
        return garment
    return outfit


def _cjk_action_clause(text: str) -> bool:
    """A Chinese event clause, not a condition.

    A face, hair, or clothing word in the same clause does not cancel the
    event. The event is still an action.
    """
    if not text or not _has_cjk(text):
        return False
    if _CJK_DEGREE.search(text) or "已经" in text:
        return False
    return bool(_CJK_EVENT.search(text))


def _look_fragment(value: str) -> bool:
    if _is_placeholder_lock(value):
        return True
    return len(re.sub(r"[^A-Za-z\u3400-\u9fff]", "", value or "")) < 2


def _narrated_action(text: str) -> bool:
    """Someone does something. An adjective such as ``distinguished`` does not."""
    if _THIRD_PERSON.search(text or ""):
        return True
    return bool(
        _IRREGULAR_EVENT.search(text or "")
        and re.search(r"(?i)\b(?:he|she|they|[A-Z][a-z]+)\b", text or "")
    )


def _scene_only_clause(text: str) -> bool:
    """A place or a prop, not a face, a head of hair, or a garment."""
    raw = (text or "").strip()
    if not raw or not _SCENE_PLACE_RE.search(raw):
        return False
    if worn_phrase(raw) or _garment_tokens(raw) or _GARMENT_PHRASE_RE.search(raw):
        return False
    if _IDENTITY_MARKER_RE.search(raw) or _HAIR_PHRASE_RE.search(raw):
        return False
    return True


def _kept_look_clause(field: str, clause: str) -> str:
    """One clause that is this field, not an action, a held object, or a place."""
    clause = (clause or "").strip(" ,;，；")
    if not clause or _look_fragment(clause) or _scene_only_clause(clause):
        return ""
    action = _narrated_action(clause) or _held_object(clause) or _cjk_action_clause(clause)
    if field == "outfit":
        clothing = worn_phrase(clause)
        if not clothing and (_garment_tokens(clause) or _GARMENT_PHRASE_RE.search(clause)):
            clothing = _clothing_clause(clause)
        if clothing:
            return clothing
        if action:
            return ""
        return clause
    if action:
        return ""
    return clause


def _stored_look(field: str, value: str) -> str:
    """Keep a look. Drop a fragment, an action, a held object, or a place.

    A garment phrase stays on outfit. A condition with no finite verb stays.
    A cue word does not turn an action or a place into a face, hair, or outfit.
    """
    value = (value or "").strip()
    if not value or _look_fragment(value):
        return ""
    kept = []
    for clause in _split_clauses(value):
        piece = _kept_look_clause(field, clause)
        if piece:
            kept.append(piece)
    return ", ".join(kept)


def _panel_subjects(state: AgentState, spec: PagePanelSpec):
    _normalize_shot_inputs(state, spec)
    action = _art_only(spec.action)
    refs: dict[str, list[str]] = {}
    for ref in spec.characters:
        row = bible_row(state, ref)
        name = row.name if row else ref.split("@", 1)[0]
        refs.setdefault(name, []).append(ref)
    known = {name: _subject(state, name, names) for name, names in refs.items()}
    for name, _role in _person_texts(state):
        if name not in known:
            known[name] = _subject(state, name, [name])
    depicted = depicted_subjects(action, spec.lettering_notes, spec.source_beat, set(refs), known)
    focused = any(focus for _, focus in depicted.values())
    if any(name not in known and young_role(name) for name in depicted):
        other_roles = any(not young_role(match[0]) for match in _EXTRA_PERSON_RE.finditer(action))
        focused = focused or not (_ADULT_NOUN_RE.search(action) or other_roles)
    beat = spec.source_beat or ""
    caption = spec.caption or ""
    subjects = {
        name: known[name]
        for name in refs
        if not focused
        or name in depicted
        or known[name].mentioned(action)
        or known[name].mentioned(beat)
        or known[name].mentioned(caption)
        or (known[name].role and mentions(action, known[name].role))
        or pronoun_refers_to(action, name, known, set(refs))
    }
    for name in depicted:
        subjects[name] = known.get(name) or _subject(state, name, [name])
    extra_names, roles = _action_extra_people(
        state, list(subjects), action, _art_only(spec.setting_ref)
    )
    for name in extra_names:
        subjects[name] = known[name]
    groups = []
    for role in roles:
        if role in {"crowd", "couple", "人群", "夫妇"}:
            groups.append(role)
        else:
            subjects[role] = _subject(state, role, [role])
            depicted[role] = (role, "")
    return subjects, depicted, groups, refs, known


def _bound_stages(
    state: AgentState,
    spec: PagePanelSpec,
    subjects: dict[str, Subject],
    depicted: dict[str, tuple[str, str]],
) -> dict[str, tuple[str | None, int | None]]:
    """Life stage and age for the scene this panel depicts.

    A saved stage, a plan label, and a bible key are not this decision. The
    source age for the one young person in the scene replaces them.
    """
    stages = bind_stages(_art_only(spec.action), subjects, depicted)
    source_stage = _source_young_stage(state, spec, subjects, stages)
    if source_stage is not None:
        source_name, source_value, source_age = source_stage
        stages[source_name] = (source_value, source_age)
    # The age this moment states for one person is that person's stage.
    # A default adult label does not outrank it.
    beat = spec.source_beat or ""
    stated = _age_from_text(beat)
    if stated is not None:
        owners = [
            name
            for name, subject in subjects.items()
            if subject.mentioned(beat) or mentions(beat, name)
        ]
        if len(owners) == 1:
            stages[owners[0]] = (grounding.stage_for_grounded_age(stated), stated)
    return stages


def _normalize_shot_inputs(state: AgentState, spec: PagePanelSpec) -> None:
    """Fill timeline and source beat from the plan and the source.

    This locates the panel's own beat. It does not choose the drawn action.
    """
    action = _art_only(spec.action)
    spec.source_beat = source_beat(state.read_text() or state.source_text, spec)
    if not spec.timeline:
        found = _find_spec(state, spec.panel_id)
        page_time = found[0].timeline if found and found[1] is spec else ""
        spec.timeline = time_hint(f"{spec.setting_ref} {action}") or page_time or "present"
    if spec.timeline == "present" and _explicit_youth_flashback(spec):
        spec.timeline = "past"


def _shot_digest(state: AgentState, spec: PagePanelSpec) -> str:
    """Fingerprint the plan and the source. A saved cast is not an input."""
    found = _find_spec(state, spec.panel_id)
    page_timeline = found[0].timeline if found and found[1] is spec else ""
    payload = {
        "source": state.read_text() or state.source_text or "",
        "style_guide": state.style_guide or "",
        "page_timeline": page_timeline,
        "panel": {
            "panel_id": spec.panel_id,
            "role": spec.role,
            "shot": spec.shot,
            "shape_hint": spec.shape_hint,
            "action": spec.action,
            "source_beat": spec.source_beat,
            "caption": spec.caption or "",
            "dialogue": spec.dialogue or "",
            "setting_ref": spec.setting_ref,
            "lettering_notes": spec.lettering_notes,
            "speaker": spec.speaker,
            "timeline": spec.timeline,
            "characters": list(spec.characters),
            "beat_ids": list(spec.beat_ids),
        },
        "bible": [
            {
                "name": row.name,
                "identity_line": row.identity_line,
                "face_lock": row.face_lock,
                "hair_lock": row.hair_lock,
                "outfit_lock": row.outfit_lock,
                "stage_outfits": row.stage_outfits,
                "stage_hair": row.stage_hair,
                "stage_faces": row.stage_faces,
                "stage_evidence": row.stage_evidence,
                "role": row.role,
                "gender": row.gender,
                "narrative_function": row.narrative_function,
                "aliases": list(row.aliases),
            }
            for row in sorted(state.bible.values(), key=lambda item: item.name)
        ],
        "characters": [
            {
                "name": card.name,
                "role": card.role,
                "l1_prompt": card.l1_prompt,
                "aliases": list(card.aliases),
            }
            for card in sorted(state.characters, key=lambda item: item.name)
        ],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _quote_in_moment(
    state: AgentState,
    source: str,
    spec: PagePanelSpec,
    quote: str,
    name: str,
    person: PanelPerson,
    field: str,
) -> tuple[str, bool]:
    """The sentence of this moment that states ``quote``, and whether it is elsewhere.

    The moment is the settled source span. The same scene test that chose the
    look decides whether the quote belongs to it. Shared words do not locate
    the span. A face or hair the source says did not change can be stated earlier.
    """
    origin = _depicted_origin(source, spec)
    subject = _subject(state, name, [name])
    inside = ""
    outside = False
    for start, sentence in _quote_hits(source, quote):
        if _hit_supports_panel(
            state, source, origin, start, sentence, quote, name, subject, person, field, spec
        ):
            inside = inside or sentence.strip()
        else:
            outside = True
    return inside, outside


def _appearance_evidence(
    state: AgentState, source: str, spec: PagePanelSpec, name: str, person: PanelPerson
) -> dict[str, str]:
    """A source sentence of this moment for each look, or ``unspecified``.

    The field stays empty when the source does not state that look for this
    person at this stage in this moment. A look is not stored while its
    evidence is ``unspecified``. Evidence from another moment is not stored.
    The field does not store the word ``unspecified``.
    """
    row = bible_row(state, name)
    locks = {
        "face": row.stage_faces if row is not None else {},
        "hair": row.stage_hair if row is not None else {},
        "outfit": row.stage_outfits if row is not None else {},
    }
    quotes = row.stage_evidence if row is not None else {}
    recorded: dict[str, str] = {}
    for field in ("face", "hair", "outfit"):
        value = look_statement(field, getattr(person, field) or "", person.gender)
        setattr(person, field, value)
        if not value:
            recorded[field] = "unspecified"
            continue
        sentence, _outside = _quote_in_moment(state, source, spec, value, name, person, field)
        if not sentence:
            mapping = locks.get(field) or {}
            for key, quote in (quotes.get(field) or {}).items():
                stored = (mapping.get(key) or "").strip()
                quote = (quote or "").strip()
                if not quote or not stored or not _values_match(stored, value):
                    continue
                found, _quote_outside = _quote_in_moment(
                    state, source, spec, quote, name, person, field
                )
                if found:
                    sentence = found
                    break
        if sentence:
            recorded[field] = sentence
            continue
        setattr(person, field, "")
        recorded[field] = "unspecified"
    return recorded


def _decide_cast(
    state: AgentState, spec: PagePanelSpec
) -> tuple[dict[str, PanelPerson], list[str], dict[str, dict[str, str]]]:
    """Who this moment depicts, after the moment's action is on the spec."""
    subjects, depicted, roles, listed, known = _panel_subjects(state, spec)
    stages = _bound_stages(state, spec, subjects, depicted)
    source = state.read_text() or state.source_text or ""
    passages = scene_passages(source, spec, known)
    ages = _named_ages(state) if spec.timeline == "present" else {}
    labels = {name: visual_name(name) for name in subjects}
    for name, label in labels.items():
        if not label or sum(other == label for other in labels.values()) > 1:
            labels[name] = name
    cast: dict[str, PanelPerson] = {}
    evidence: dict[str, dict[str, str]] = {}
    for name, subject in subjects.items():
        role, focus = depicted.get(name, ("", ""))
        stage, age = stages[name]
        if young_role(role) and not subject.explicit and stage not in YOUNG:
            stage = "teen" if role == "teen" or subject.default == "teen" else "child"
            age = None
        person = _resolve_person(
            state,
            spec,
            name,
            subject,
            stage,
            age,
            ages,
            passages,
            label=labels[name],
        )
        person.action_only = name not in listed and not focus
        person.depicted_role, person.focus = role, focus
        evidence[name] = _appearance_evidence(state, source, spec, name, person)
        cast[name] = person
    return cast, roles, evidence


def _install_shot(spec: PagePanelSpec, decision: ShotDecision) -> None:
    """Copy the decision onto the saved cast. The saved cast is only a cache."""
    spec.resolved_cast = {
        name: person.model_copy(deep=True) for name, person in decision.people.items()
    }
    spec.staged_roles = list(decision.staged_roles)


_CAST_ACTION = re.compile(
    r"(?i)\b(?:stands?(?!\s+out)|standing|sits?|sitting|leans?|leaning|holds?|holding|"
    r"walks?|walking|waits?|waiting|looks?|looking|carries|carrying)\b"
    r"|站|坐|靠|拿|持|握|走|等|看"
)
_LATIN_ACTOR = re.compile(
    r"\b([A-Z][a-z]{1,20})\s+(?:stands?|sits?|leans?|holds?|holding|walks?|waits?|looks?|carries)\b"
)
_ROLE_SYNONYMS = (
    ("novelist", "author", "writer"),
    ("butler", "servant", "valet", "footman", "maid"),
    ("widow", "寡妇"),
    ("protagonist",),
    ("narrator",),
    ("courier",),
)
_FUNCTION_ROLE_NOUNS = {
    "protagonist": ("novelist", "author", "writer", "protagonist"),
    "servant": ("butler", "servant", "valet", "footman", "maid"),
    "parent": ("mother", "father", "widow", "parent", "母亲", "父亲", "寡妇"),
}


def _role_synonyms(blob: str) -> list[str]:
    text = blob or ""
    found = []
    for group in _ROLE_SYNONYMS:
        matched = False
        for marker in group:
            if marker.isascii():
                if (
                    marker == "writer"
                    and re.search(r"(?i)letter[- ]writer", text)
                    and not re.search(r"(?i)\b(?:novelist|author)\b", text)
                ):
                    continue
                if re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", text, re.I):
                    matched = True
                    break
            elif marker in text:
                matched = True
                break
        if matched:
            found.extend(group)
    return found


def _character_role(state: AgentState, name: str) -> str:
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    return (row.role if row is not None else "") or (card.role if card is not None else "")


def _function_role_in_action(state: AgentState, name: str, action: str) -> bool:
    function = infer_narrative_function(name=name, role=_character_role(state, name))
    nouns = _FUNCTION_ROLE_NOUNS.get(function, ())
    if _person_labels_absent(state, name, action):
        return False
    return any(_label_physically_present(noun, action) for noun in nouns)


def _planned_labels(state: AgentState, name: str) -> list[str]:
    labels = [name]
    stripped = re.sub(r"\s*[\(（][^)）]*[\)）]", "", name or "").strip()
    if stripped:
        labels.append(stripped)
    for match in re.finditer(r"[\(（]([^)）]+)[\)）]", name or ""):
        labels.append(match.group(1).strip())
    row = bible_row(state, name)
    card = next(
        (
            item
            for item in state.characters
            if item.name == name or name in item.aliases or item.name in labels
        ),
        None,
    )
    identity = [name]
    if row is not None:
        labels.extend(row.aliases)
        labels.append(row.role)
        identity.extend([row.name, row.role, *row.aliases])
    if card is not None:
        labels.extend(card.aliases)
        labels.append(card.role)
        identity.extend([card.name, card.role, *card.aliases])
    labels.extend(_role_synonyms(" ".join(identity)))
    if grounding._servant_bible_name(state) == name:
        labels.extend(grounding._SERVANT_CAST_ALIASES)
    if grounding._literary_bible_name(state) == name:
        labels.extend(grounding._NOVELIST_CAST_ALIASES)
    if grounding._narrator_bible_name(state) == name:
        labels.extend(grounding._NARRATOR_CAST_ALIASES)
        labels.extend(("thin daughter", "the thin daughter", "the daughter"))
    found = []
    for label in labels:
        text = (label or "").strip()
        if text and text not in found:
            found.append(text)
    return found


def _label_in_action(label: str, action: str) -> bool:
    if not label or not action:
        return False
    if label.isascii():
        # A hyphen joins a compound name: "writer" inside "letter-writer" is not the writer.
        return bool(re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", action, re.I))
    return label.casefold() in action.casefold()


def _label_physically_present(label: str, action: str) -> bool:
    """True when a label is an on-screen actor, not a possessive or place cue."""
    if not _label_in_action(label, action):
        return False
    blob = action or ""
    if label.isascii():
        pattern = re.compile(rf"(?<![\w-]){re.escape(label)}(?![\w-])", re.I)
    else:
        pattern = re.compile(re.escape(label))
    kinds = [
        grounding._mention_kind(blob, match.start(), match.end())
        for match in pattern.finditer(blob)
    ]
    return any(kind != "offscreen" for kind in kinds)


def _reconcile_planned_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep a planned character who is visibly acting in the shot text."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = " ".join(filter(None, (shot.action, spec.action)))
    index = grounding._name_index(state)
    planned = [
        grounding._canonical_name(name.split("@", 1)[0], index) or name.split("@", 1)[0]
        for name in spec.characters
        if name
    ]
    if not planned and spec.characters:
        planned = [card.name for card in state.characters]
    if not planned:
        return False
    roles = {name: grounding.depicted_role(name, action) for name in planned}
    has_subject = any(role == "subject" for role in roles.values())
    visible_planned = any(
        roles.get(name) == "subject"
        or any(_label_in_action(label, action) for label in _planned_labels(state, name))
        or _function_role_in_action(state, name, action)
        for name in planned
    )
    if not has_subject and not _CAST_ACTION.search(action) and not visible_planned:
        return False
    present = {grounding._canonical_name(name, index) or name for name in shot.people}
    missing = []
    for name in planned:
        if name and name not in present and name not in missing:
            missing.append(name)
    if not missing:
        return False
    added = []
    for name in missing:
        role = roles.get(name) or grounding.depicted_role(name, action)
        visible = (
            role == "subject"
            or any(_label_in_action(label, action) for label in _planned_labels(state, name))
            or _function_role_in_action(state, name, action)
            or _name_shown_in_action(state, spec, name, action)
        )
        if role == "offscreen" or (has_subject and role != "subject" and not visible):
            continue
        if visible:
            added.append(name)
    if not added:
        known = []
        for name in shot.people:
            known.extend(_planned_labels(state, name))
        actors = [
            match.group(1)
            for match in _LATIN_ACTOR.finditer(action)
            if not any(_label_in_action(label, match.group(1)) for label in known)
        ]
        if len(missing) == 1 and len(set(actors)) == 1:
            added.append(missing[0])
    if not added:
        return False
    for name in added:
        shot.people[name] = _restored_person(state, spec, shot, name)
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
    return True


_ADULT_ROLE_EXTRAS = {
    "older man",
    "old man",
    "stepfather",
    "mother",
    "father",
    "widow",
    "servant",
    "maid",
    "butler",
    "footman",
    "valet",
}


_EMPTY_OF_PEOPLE = re.compile(
    r"(?i)\b(?:"
    r"empty of people|"
    r"no people(?: present)?|"
    r"no figures?(?: in frame)?|"
    r"scenery only|"
    r"nobody(?: present)?|"
    r"no one (?:present|in|around|visible|there)|"
    r"empty (?:frame|corridor|room)|"
    r"neither (?:person|figure|character)s? (?:is|are) shown|"
    r"prop[- ]only(?: shot)?|"
    r"not present"
    r")\b"
    r"|无人|空无一人|没有人|空镜头"
)
_ABSENT_SUBJECT_SCENERY = re.compile(
    r"(?i)\b(?:is not yet visible|are not yet visible|not yet visible|"
    r"is not visible|are not visible|not visible|offscreen|off-screen|"
    r"off-panel|not in frame|out of frame|empty chair|empty room|"
    r"does not appear|do not appear|doesn't appear|don't appear|"
    r"did not appear|is absent|are absent|not shown)\b"
    r"|不出镜|不出现|未出现|不在画面中|未露面"
)
_OFF_PANEL_CLAUSE = re.compile(
    r"(?i)(?:^|[;；]\s*|(?<=\.)\s+)"
    r"[^;；.]*\b(?:off-panel|off-screen|offscreen|"
    r"(?:barely\s+)?(?:suggested|implied|hinted)\s+off[- ]?frame)\b[^;；.]*"
    r"|(?:^|[;；]\s*|(?<=\.)\s+)[^;；.]*画外[^;；.]*"
)
_ABSENCE_MENTION = re.compile(
    r"(?i)\b(?:does not appear|do not appear|doesn't appear|don't appear|"
    r"did not appear|didn't appear|is absent|are absent|not visible|"
    r"not in frame|not shown|off-panel|off-screen|offscreen)\b"
    r"|不出镜|不出现|未出现|不在画面中|未露面"
)
_BODY_PART_HIDDEN = re.compile(
    r"(?i)\b(?:faces?|eyes?|heads?|hands?|profiles?)\b.{0,32}"
    r"\b(?:not visible|not shown|out of frame|hidden|unseen)\b"
    r"|\b(?:not visible|not shown|out of frame)\b.{0,16}\b(?:faces?|eyes?|heads?)\b"
    r"|脸.{0,8}(?:不在|不见|未露)|不露面"
)
_PERSON_TAG = re.compile(r"(?i)\bperson\s+([A-Z])\b")
_POSSESSIVE_PERSON_TAG = re.compile(r"(?i)\bperson\s+[A-Z](?:['’]s)\b")
_CLAUSE_STARTS_WITH_VERB = re.compile(
    r"(?i)^(?:then\s+|and\s+)?(?:drags?|dragging|peers?|peering|sees?|seeing|"
    r"pulls?|pulling|pushes?|pushing|carries|carrying|lifts?|lifting|"
    r"places?|placing|holds?|holding|stands?|standing|sits?|sitting|"
    r"looks?|looking|watches?|watching|walks?|walking)\b"
)
_ONLY_OBJECT_SCENERY = re.compile(r"(?i)\bonly the\b")
_VISIBLE_PERSON_ACTING = re.compile(
    r"(?i)\b(?:stands?|standing|sits?|sitting|lies|lying|waits?|waiting|"
    r"walks?|walking|looks?|looking|holds?|holding|reads?|reading|"
    r"closes|closing|peers?|peering|presses|pressing|grips?|gripping|"
    r"watches|watching|drags?|dragging|pulls?|pulling|carries|carrying|"
    r"lifts?|lifting|places?|placing)\b"
)


def _panel_action_blob(spec: PagePanelSpec) -> str:
    shot = spec.shot_decision
    return " ".join(
        part
        for part in (
            spec.action,
            shot.action if shot is not None else "",
        )
        if part
    )


def _visible_person_acting(blob: str) -> bool:
    """True when a person is visibly acting, ignoring absence clauses."""
    cleaned = _ABSENT_SUBJECT_SCENERY.sub(" ", blob or "")
    cleaned = re.sub(
        r"(?i)\b(?:the\s+)?(?:writer|novelist|narrator|girl|woman|man|servant)\b"
        r"[^.;]{0,40}\b(?:not yet visible|not visible|offscreen|off-panel)\b",
        " ",
        blob or "",
    )
    cleaned = re.sub(
        r"(?i)\b(?:the\s+)?(?:desk|table|room|door|bed|shelf|wall)\s+holds?\b",
        " ",
        cleaned,
    )
    if not _VISIBLE_PERSON_ACTING.search(cleaned):
        return False
    return bool(_PERSON_IN_ACTION.search(cleaned) or _NAMED_ACTOR.search(cleaned))


def _absent_subject_scenery_panel(spec: PagePanelSpec) -> bool:
    """True for an empty-chair / not-yet-visible object shot with nobody acting."""
    blob = _panel_action_blob(spec)
    if not blob or _visible_person_acting(blob):
        return False
    absent = bool(_ABSENT_SUBJECT_SCENERY.search(blob))
    only_object = bool(_ONLY_OBJECT_SCENERY.search(blob))
    empty_place = bool(re.search(r"(?i)\bempty (?:chair|room|apartment)\b", blob))
    return bool(absent and (only_object or empty_place))


def _action_depicts_visible_person(spec: PagePanelSpec) -> bool:
    """True when the grounded action stages a person acting in frame."""
    blob = _panel_action_blob(spec)
    if not blob:
        return False
    if _visible_person_acting(blob):
        return True
    cleaned = _ABSENT_SUBJECT_SCENERY.sub(" ", blob)
    cleaned = re.sub(
        r"(?i)\b(?:the\s+)?(?:desk|table|room|door|bed)\s+holds?\b",
        " ",
        cleaned,
    )
    if re.search(
        r"(?i)\b(?:the|a)\s+(?:girl|boy|child|woman|man|mother|servant|"
        r"narrator|writer|novelist)\b"
        r"[^.;]{0,48}\b(?:sits?|sitting|stands?|standing|lies|lying|"
        r"hugg(?:ing|ed)|grips?|watching|looks?|looking|holds?|holding|"
        r"closes|closing|peers?|peering|presses|pressing)\b"
        r"|\bperson [A-Z]\b[^.;]{0,40}\b(?:peers?|peering|stands?|sits?|"
        r"lies|holds?|presses|closes|looks?)\b"
        r"|女孩.{0,12}(?:坐|抱)|母亲.{0,12}(?:握|抓|关)",
        cleaned,
    ):
        return True
    setting = ""
    if spec.shot_decision is not None:
        setting = spec.shot_decision.setting or ""
    bed_blob = f"{cleaned} {spec.setting_ref or ''} {setting}"
    return bool(
        re.search(r"(?i)\beyes closed\b", bed_blob)
        and re.search(r"(?i)\bwhite shirt\b|白衬衫", bed_blob)
        and re.search(r"(?i)\b(?:bed|deathbed|candles?)\b|床|蜡烛", bed_blob)
    )


def _empty_of_people_panel(spec: PagePanelSpec) -> bool:
    """True when the drawable action states that nobody is in frame."""
    if _action_depicts_visible_person(spec):
        return False
    blob = _panel_action_blob(spec)
    return bool(_EMPTY_OF_PEOPLE.search(blob) or _absent_subject_scenery_panel(spec))


def _prompt_emits_scenery_only(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """True when the grounded prompt builder would ask for a people-free frame."""
    scenery = _scenery_close_up(state, spec, shot)
    framed_action = f"{shot.action} {spec.action}"
    if _wide_or_establishing(spec):
        framed_action = _strip_wide_closeup_rules(framed_action) or framed_action
    forbids_hands_only = _scene_forbids_hands_only_crop(spec, shot)
    face_focus = _cast_wants_face_focus(shot, framed_action) or forbids_hands_only
    wide = _wide_or_establishing(spec)
    hands_on_prop = (
        (not forbids_hands_only)
        and _prop_focus_extreme_close(spec, shot)
        and bool(shot.people or spec.characters)
    )
    hands_only = (
        (not wide)
        and (not face_focus)
        and (not forbids_hands_only)
        and (
            hands_on_prop
            or _hands_only_frame(framed_action)
            or _inset_hand_only(framed_action)
            or _hand_detail_closeup(framed_action)
            or (
                _detail_frame(spec)
                and body_part_visible(framed_action)
                and not _face_shot(spec)
                and not _non_hand_body_detail(framed_action)
            )
        )
    )
    object_crop = _object_detail_crop(spec, shot) or scenery or hands_only
    hands_crop = object_crop and (body_part_visible(framed_action) or hands_only or hands_on_prop)
    person_pose = bool(
        re.search(
            r"(?i)\b(?:sits?|sitting|sleeps?|stands?|standing|lies|lying|"
            r"closes|closing|peers?|peering|holds?|holding|presses|pressing)\b",
            framed_action,
        )
    )
    if hands_on_prop:
        return False
    if _action_depicts_visible_person(spec):
        return False
    if not shot.people and _empty_of_people_panel(spec):
        return True
    return bool(object_crop and not hands_crop and not person_pose)


def _no_people_shot(state: AgentState, spec: PagePanelSpec) -> bool:
    """Scenery, empty-frame, and prop-only shots never keep a depicted cast."""
    shot = spec.shot_decision
    blob = _panel_action_blob(spec)
    hands_visible = bool(_hands_only_frame(blob) or body_part_visible(blob))
    if _empty_of_people_panel(spec) and not hands_visible:
        return True
    if shot is None:
        return not spec.characters
    if hands_visible:
        return False
    if _prop_focus_extreme_close(spec, shot) and (shot.people or spec.characters):
        return False
    if (
        not spec.characters
        and _prompt_emits_scenery_only(state, spec, shot)
        and not _action_shows_person(state, spec, shot)
    ):
        return True
    if spec.characters:
        return False
    return not _action_shows_person(state, spec, shot)


def _clear_no_people_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop resolved_cast, sd.people, and plan_chars on a no-people shot."""
    shot = spec.shot_decision
    if shot is None or not _no_people_shot(state, spec):
        return False
    if not shot.people and not spec.resolved_cast and not spec.characters:
        return False
    shot.people = {}
    shot.person_evidence = {}
    if shot.binding is not None:
        shot.binding.subjects = []
        shot.binding.narrator = ""
        shot.binding.narrator_at = None
        shot.binding.narrator_span = ""
    spec.resolved_cast = {}
    spec.characters = []
    return True


def _clear_empty_of_people_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """An empty, scenery-only, or nobody-present shot keeps no resolved cast."""
    shot = spec.shot_decision
    if shot is None:
        return False
    blob = _panel_action_blob(spec)
    if _action_depicts_visible_person(spec):
        return False
    classic_empty = bool(_EMPTY_OF_PEOPLE.search(blob))
    scenery = classic_empty or _absent_subject_scenery_panel(spec)
    if not scenery:
        return False
    if classic_empty:
        if not shot.people and not spec.resolved_cast:
            return False
        shot.people = {}
        if shot.binding is not None:
            shot.binding.subjects = []
            shot.binding.narrator = ""
            shot.binding.narrator_at = None
            shot.binding.narrator_span = ""
        spec.resolved_cast = {}
        spec.characters = []
        return True
    # Absent-subject scenery: drop offscreen and unplanned people, and never
    # keep an auto-injected narrator. A planned person who is still staged stays.
    planned = _planned_panel_names(state, spec)
    kept: dict[str, PanelPerson] = {}
    for name, person in list(shot.people.items()):
        canonical = grounding._canonical_name(name, grounding._name_index(state)) or name
        offscreen = (
            grounding.depicted_role(canonical, blob) == "offscreen"
            or grounding._explicitly_absent(canonical, blob)
            or _person_labels_absent(state, canonical, blob)
            or _person_labels_absent(state, name, blob)
        )
        if offscreen:
            continue
        if name in planned or canonical in planned:
            kept[name] = person
            continue
        if _name_shown_in_action(state, spec, canonical, blob):
            kept[name] = person
    if kept == shot.people and (kept or not spec.resolved_cast):
        if kept:
            return False
        if not shot.people and not spec.resolved_cast:
            return False
    shot.people = kept
    if shot.binding is not None:
        shot.binding.subjects = [
            subject for subject in shot.binding.subjects if subject.name in kept
        ]
        if not kept:
            shot.binding.narrator = ""
            shot.binding.narrator_at = None
            shot.binding.narrator_span = ""
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in kept.items()}
    if not kept:
        spec.characters = []
    return True


def _retain_listed_characters(state: AgentState, spec: PagePanelSpec) -> bool:
    """Never drop a character the panel plan already listed, unless they are offscreen."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = " ".join(part for part in (shot.action, spec.action) if part)
    index = grounding._name_index(state)
    present = {grounding._canonical_name(name, index) or name for name in shot.people}
    added = False
    for raw in spec.characters:
        name = (
            grounding._canonical_name((raw or "").split("@", 1)[0], index)
            or (raw or "").split("@", 1)[0]
        )
        if not name or name in present:
            continue
        evidence = " ".join(
            part
            for part in (action, spec.source_beat, shot.source_beat if shot is not None else "")
            if part
        )
        if (
            grounding.depicted_role(name, evidence) == "offscreen"
            or grounding._explicitly_absent(name, evidence)
            or _person_labels_absent(state, name, evidence)
        ):
            continue
        depicted = " ".join(part for part in (action, spec.shot) if part)
        visible = (
            grounding.depicted_role(name, depicted) == "subject"
            or _function_role_in_action(state, name, depicted)
            or _name_shown_in_action(state, spec, name, depicted)
            or (
                grounding._joint_presence(depicted)
                and (
                    grounding.classmate_name(name) or name == grounding._narrator_bible_name(state)
                )
            )
        )
        if not visible and not (
            name == grounding._narrator_bible_name(state)
            and _narrator_depicted_in_action(state, spec, depicted)
        ):
            continue
        shot.people[name] = _restored_person(state, spec, shot, name)
        present.add(name)
        added = True
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
    if added:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return added


def _bind_action_extras(state: AgentState, spec: PagePanelSpec) -> bool:
    """Bind a servant, mother, widow, or older man the action stages in frame."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    listed = [*shot.people, *spec.characters]
    extra_names, extra_tokens = _action_extra_people(state, listed, action, "")
    added = False
    for name in extra_names:
        if name in shot.people:
            continue
        shot.people[name] = _restored_person(state, spec, shot, name)
        added = True
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
    for token in extra_tokens:
        label = token.strip()
        if not label or label in shot.people or label in {"crowd", "couple", "人群", "夫妇"}:
            continue
        gender = (
            "male"
            if label in {"older man", "old man", "stepfather", "father"}
            else "female"
            if label in {"mother", "widow"}
            else ""
        )
        shot.people[label] = PanelPerson(
            timeline=shot.timeline or spec.timeline or "present",
            label=label,
            gender=gender,
            stage="adult",
        )
        added = True
    if shot.people and all(_person_gender(state, spec, name) == "male" for name in shot.people):
        female_pronoun_staged = bool(
            re.search(
                r"(?i)\bher\s+(?:eyes?|hands?|fingers?|face|head|gaze|arm|shoulder)\b"
                r"|\bshe\s+(?:reaches?|watches?|looks?|hovers?|stands?|peeks?|freezes?)\b",
                action,
            )
        )
        girl_name = _unique_girl_bible_name(state) if female_pronoun_staged else ""
        if girl_name and girl_name not in shot.people:
            shot.people[girl_name] = _restored_person(state, spec, shot, girl_name)
            if shot.binding is None:
                shot.binding = ShotBinding(subjects=[ActionSubject(name=girl_name)])
            elif all(subject.name != girl_name for subject in shot.binding.subjects):
                shot.binding.subjects.append(ActionSubject(name=girl_name))
            existing_bases = {(raw or "").split("@", 1)[0] for raw in spec.characters}
            if girl_name not in existing_bases:
                stage_tag = shot.people[girl_name].stage or "teen"
                spec.characters.append(f"{girl_name}@{stage_tag}")
            added = True
    if added:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return added


_KINSHIP_ACTION_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wife", re.compile(r"(?i)\bwife\b|妻子|老婆")),
    ("mother", re.compile(r"(?i)\bmother(?:['’]s)?\b|母亲|妈妈")),
    ("father", re.compile(r"(?i)\bfather(?:['’]s)?\b|父亲|爸爸")),
)
_KINSHIP_MARKERS = {
    "wife": ("wife", "妻子", "老婆"),
    "mother": ("mother", "母亲", "妈妈"),
    "father": ("father", "父亲", "爸爸"),
}


_PRONOUN_CAST_LABELS = {
    "i",
    "me",
    "my",
    "you",
    "your",
    "he",
    "she",
    "him",
    "her",
    "they",
    "我",
    "你",
    "他",
    "她",
}


def _explicit_bible_labels(state: AgentState, name: str) -> list[str]:
    """Canonical name and stored aliases only; skip pronouns and role synonyms."""
    labels = [name]
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    if row is not None:
        labels.extend(row.aliases or [])
    if card is not None:
        labels.extend(card.aliases or [])
    kept: list[str] = []
    for label in labels:
        text = (label or "").strip()
        if not text or text.casefold() in _PRONOUN_CAST_LABELS or len(text) < 2:
            continue
        kept.append(text)
    return list(dict.fromkeys(kept))


def _bible_kinship_blob(state: AgentState, name: str) -> str:
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    parts = [name]
    if row is not None:
        parts.extend([row.role, row.identity_line, *(row.aliases or [])])
    if card is not None:
        parts.extend([card.role, *(card.aliases or [])])
    return " ".join(part for part in parts if part)


def _unique_kinship_bible_name(state: AgentState, kind: str) -> str:
    markers = _KINSHIP_MARKERS.get(kind, ())
    matches: list[str] = []
    for row in state.bible.values():
        blob = _bible_kinship_blob(state, row.name).casefold()
        if any(marker.casefold() in blob for marker in markers):
            matches.append(row.name)
    unique = list(dict.fromkeys(matches))
    return unique[0] if len(unique) == 1 else ""


_GIRL_IDENTITY_RE = re.compile(r"(?i)\bgirl\b|女孩|姑娘")
_GIRL_ACTION_RE = re.compile(
    r"(?i)\b(?:the|a)\s+(?:(?:young|small|little|shy|tiny|thin|teenage|school|\d{1,2}-year-old)\s+)*"
    r"girl(?:['’]s)?\b|\bteenage woman\b|女孩|姑娘|少女"
)
_ADULT_WOMAN_ACTION_RE = re.compile(
    r"(?i)\b(?:the|a)\s+(?:(?:older|adult|grieving|weary|pale|mourning|unknown|strange)\s+)*"
    r"(?:woman|mother|lady|widow|narrator)(?:['’]s)?\b|母亲|妈妈|女人|叙述者"
)


def _unique_girl_bible_name(state: AgentState) -> str:
    """The single bible row that is the chapter's girl, if there is exactly one."""
    names: list[str] = []
    for row in state.bible.values():
        blob = f"{row.name} {' '.join(row.aliases or [])} {row.role or ''}"
        if row.name in {"我", "女孩"} or _GIRL_IDENTITY_RE.search(blob):
            names.append(row.name)
    unique = list(dict.fromkeys(name for name in names if name))
    if len(unique) == 1:
        return unique[0]
    narrator = grounding._narrator_bible_name(state)
    if narrator and narrator in unique:
        non_narrator = [name for name in unique if name != narrator]
        if len(non_narrator) == 1:
            return non_narrator[0]
    return ""


def _unique_role_depicted_in_action(state: AgentState, name: str, action: str) -> bool:
    """True when the action stages this person by a unique role noun."""
    blob = action or ""
    if not blob:
        return False
    if (
        grounding.depicted_role(name, blob) == "offscreen"
        or grounding._explicitly_absent(name, blob)
        or _person_labels_absent(state, name, blob)
    ):
        return False
    if (
        re.search(r"(?i)\bout of frame\b|不在画面|画面外", blob)
        and re.search(r"(?i)\b(?:boy|son|child)\b|儿子|男孩", blob)
        and name != grounding._narrator_bible_name(state)
    ):
        return False
    if name == _unique_girl_bible_name(state) and _GIRL_ACTION_RE.search(blob):
        return True
    if _unique_kinship_bible_name(state, "mother") == name and re.search(
        r"(?i)\bmother(?:['’]s)?\b|母亲|妈妈",
        blob,
    ):
        return True
    servant = grounding._servant_bible_name(state)
    if (
        servant
        and name == servant
        and re.search(
            r"(?i)(?:\b(?:older|old|elderly)\s+(?:figure|person|man|servant|butler)\b"
            r"|\ban\s+older\b)"
            r".{0,80}\b(?:dust\w*|cloth|books?)\b"
            r"|\b(?:dust\w*|cloth)\b.{0,80}"
            r"\b(?:older|old|elderly)\s+(?:figure|person|man|servant|butler)?\b"
            r"|掸|灰尘",
            blob,
        )
    ):
        return True
    return False


def _action_references_bible_name(state: AgentState, name: str, action: str) -> bool:
    blob = action or ""
    if not blob:
        return False
    if _person_labels_absent(state, name, blob):
        return False
    if (mentions(blob, name) or name in blob) and _label_physically_present(name, blob):
        return True
    if any(_label_physically_present(label, blob) for label in _explicit_bible_labels(state, name)):
        return True
    if _unique_role_depicted_in_action(state, name, blob):
        return True
    identity = _bible_kinship_blob(state, name)
    for kind, pattern in _KINSHIP_ACTION_TOKENS:
        if pattern.search(blob) and _unique_kinship_bible_name(state, kind) == name:
            if any(marker.casefold() in identity.casefold() for marker in _KINSHIP_MARKERS[kind]):
                return True
    return False


def _source_supports_bible_name(
    state: AgentState, spec: PagePanelSpec, shot: ShotDecision, name: str
) -> bool:
    beat = f"{spec.source_beat or ''} {shot.source_beat or ''}".strip()
    if not beat:
        return True
    labels = _explicit_bible_labels(state, name)
    if any(label and (mentions(beat, label) or label in beat) for label in labels):
        return True
    identity = _bible_kinship_blob(state, name)
    for kind, pattern in _KINSHIP_ACTION_TOKENS:
        if not pattern.search(beat):
            continue
        if _unique_kinship_bible_name(state, kind) == name:
            return True
        if any(marker.casefold() in identity.casefold() for marker in _KINSHIP_MARKERS[kind]):
            return True
    if _unique_role_depicted_in_action(state, name, beat):
        return True
    return False


_CHILD_NAME_RE = re.compile(r"男孩|小孩|孩子|儿童|\b(?:child|boy|girl|kid)\b", re.I)
_NON_LEAD_AGE_FUNCTIONS = {"servant", "parent", "child", "extra"}


def _sync_resolved_cast_into_plan(spec: PagePanelSpec, names: list[str] | None = None) -> bool:
    """Keep plan_chars aligned with people resolved_cast told the generator to draw."""
    shot = spec.shot_decision
    people = shot.people if shot is not None else (spec.resolved_cast or {})
    if not people:
        return False
    planned = {(raw or "").split("@", 1)[0] for raw in spec.characters}
    changed = False
    wanted = names if names is not None else list(people)
    for name in wanted:
        person = people.get(name)
        if person is None:
            continue
        base = (name or "").split("@", 1)[0]
        if not base or base in planned:
            continue
        stage = (person.stage or "").strip()
        spec.characters.append(f"{base}@{stage}" if stage else base)
        planned.add(base)
        changed = True
    return changed


_SEPARATE_NARRATOR_MOTHER = re.compile(r"我妈|我的母亲|我母亲|妈妈")
_FIRST_PERSON_SEEN = re.compile(r"(?:^|[。！？；;，,\s\"“「])我")
_ACTION_MOTHER_ROLE = re.compile(r"(?i)\b(?:the\s+)?(?:mother|widow)\b|母亲|妈妈")
_ACTION_NARRATOR_ROLE = re.compile(r"(?i)\b(?:the\s+)?(?:girl|narrator|woman)\b|女孩|姑娘|叙述者")
_ACTION_GIRL_ROLE = re.compile(
    r"(?i)\b(?:(?:young|teen(?:age)?|little)\s+)?(?:girl|schoolgirl|daughter)\b|女孩|少女|女儿|小姑娘"
)
_GIRL_EVIDENCE_NAME = re.compile(
    r"女孩|少女|女儿|\b(?:girl|teen(?:ager)?|schoolgirl|daughter)\b", re.I
)
_ACTION_CHILD_ROLE = re.compile(r"(?i)\b(?:boy|son|child)\b|儿子|男孩|孩子")
_BEREAVED_PARENT_BEAT = re.compile(
    r"我的儿子|我死了的孩子|我那死了的孩子|儿子昨天死了|"
    r"\bmy (?:dead |lost )?son\b|\bmy dead child\b|"
    r"the mother sits at the table",
    re.I,
)
_FLASHBACK_YOUTH_BEAT = re.compile(
    r"十三岁|小时候|当年我还|放学回家|搬运车停在楼前|搬运夫|印度的佛像|搬来好些书|"
    r"上楼.{0,8}两级一步|两级一步|as a child|childhood flashback",
    re.I,
)
_FLASHBACK_YOUNG_GIRL_CUE = re.compile(
    r"(?i)\b(?:the\s+small\s+girl|the\s+girl|schoolgirl|young\s+girl)\b|"
    r"小女孩|十三岁|放学回家",
)
_PRESENT_ADULT_NARRATOR_CUE = re.compile(
    r"(?i)\b(?:adult\s+woman|dying\s+woman|writing\s+a\s+letter|writing\s+desk)\b|"
    r"写信|我的儿子|儿子昨天死了|我死了的孩子|我那死了的孩子",
)
_BITTEN_NAIL_SPEC = re.compile(
    r"(?i)(?:[,;]?\s*)?(?:a |the )?(?:bitten\s+(?:finger)?nails?|nails?\s+bitten)"
    r"|咬过的指甲|咬着的指甲|咬指甲"
)
_FIFTH_CANDLE_OPTICS = re.compile(
    r"(?i)(?:the\s+)?(?:exact\s+)?(?:fifth|5th)\s+candle(?:'s)?"
    r"(?:\s+(?:flame|out[- ]of[- ]focus|bokeh|reflection|flicker)){1,4}"
    r"(?:\s+on\s+(?:her|his|the)\s+cheek)?"
    r"|(?:the\s+)?(?:exact\s+)?(?:fifth|5th)\s+candle(?:'s)?"
    r"\s+(?:out[- ]of[- ]focus\s+)?(?:reflection|bokeh|flicker)"
    r"|第五支蜡烛(?:的烛焰)?(?:及其)?(?:在她脸颊上的)?(?:闪烁|倒影)+"
    r"|第五支蜡烛的烛焰"
)
_FIFTH_CANDLE_PROP = re.compile(r"(?i)\b(?:the\s+)?(?:fifth|5th)\s+candle\b|第五支蜡烛")
_WRITTEN_INK_PAGE = re.compile(
    r"(?i)\bink of the letter\b"
    r"|\bink\b.{0,48}\b(?:letter|page|manuscript)\b"
    r"|\b(?:letter|page|manuscript)\b.{0,48}\bink\b"
    r"|\bwritten letter\b|\bmanuscript page\b"
    r"|\bcandle-glow makes the ink\b"
    r"|信上的墨|墨迹|烛光.{0,16}墨|写信"
)


def _source_depicts_separate_mother(source: str) -> bool:
    """True when the beat names the narrator's own mother as a distinct person."""
    text = source or ""
    if _SEPARATE_NARRATOR_MOTHER.search(text):
        return True
    if "母亲" not in text:
        return False
    return not bool(re.search(r"我的儿子|我死了的孩子|我那死了的孩子|儿子昨天死了", text))


def _is_mother_evidence_key(state: AgentState, key: str) -> bool:
    folded = (key or "").strip()
    if not folded:
        return False
    if folded in {"母亲", "妈妈", "mother", "the mother", "寡妇母亲"}:
        return True
    narrator = grounding._narrator_bible_name(state)
    canonical = grounding._canonical_name(folded, grounding._name_index(state)) or folded
    if narrator and canonical == narrator:
        return False
    if re.search(r"母亲|妈妈|\bmother\b", canonical, re.I):
        return True
    row = bible_row(state, canonical)
    role = (row.role if row is not None else "") or _character_role(state, canonical)
    function = (row.narrative_function if row is not None else "") or ""
    return function == "parent" and bool(
        re.search(r"(?i)\bmother\b|母亲|妈妈", f"{canonical} {role}")
    )


def _evidence_seen_for(shot: ShotDecision, name: str, state: AgentState) -> str:
    index = grounding._name_index(state)
    for key, evidence in (shot.person_evidence or {}).items():
        canonical = grounding._canonical_name(key, index) or key
        if key == name or canonical == name:
            return ((evidence or {}).get("seen") or "").strip()
    return ""


def _depicted_evidence_name(state: AgentState, spec: PagePanelSpec, raw: str, seen: str) -> str:
    """Bind a grounded evidence key to the person the shot actually depicts."""
    shot = spec.shot_decision
    index = grounding._name_index(state)
    narrator = grounding._narrator_bible_name(state)
    canonical = grounding._canonical_name(raw, index) or raw
    source = " ".join(
        part
        for part in (
            spec.source_beat,
            shot.source_beat if shot is not None else "",
        )
        if part
    )
    if raw in {"我", "narrator"} and narrator:
        return narrator
    if (
        narrator
        and _is_mother_evidence_key(state, raw)
        and _FIRST_PERSON_SEEN.search(seen or "")
        and not _source_depicts_separate_mother(source)
    ):
        return narrator
    return canonical


def _evidence_person_depicted(
    state: AgentState,
    spec: PagePanelSpec,
    name: str,
    raw: str,
    action: str,
    seen: str,
) -> bool:
    if _person_visible_in_panel(state, spec, name):
        return True
    narrator = grounding._narrator_bible_name(state)
    if name == narrator and (
        _ACTION_NARRATOR_ROLE.search(action or "")
        or _ACTION_MOTHER_ROLE.search(action or "")
        or grounding._FIRST_PERSON.search(action or "")
        or _FIRST_PERSON_SEEN.search(seen or "")
        or _narrator_depicted_in_action(state, spec, action)
    ):
        return True
    if _is_mother_evidence_key(state, raw) or _is_mother_evidence_key(state, name):
        if _ACTION_MOTHER_ROLE.search(action or ""):
            return True
    if re.search(r"儿子|男孩|boy|child|son", f"{name} {raw}", re.I) and _ACTION_CHILD_ROLE.search(
        action or ""
    ):
        return True
    if _GIRL_EVIDENCE_NAME.search(f"{name} {raw}") and _ACTION_GIRL_ROLE.search(action or ""):
        return True
    return bool(mentions(action, name) or mentions(action, raw) or name in (action or ""))


def _grounded_evidence_keeps(state: AgentState, spec: PagePanelSpec, name: str) -> bool:
    """Keep a person who has grounded seen-text and is visibly depicted."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    seen = _evidence_seen_for(shot, name, state)
    raw = name
    if not seen:
        index = grounding._name_index(state)
        for key, evidence in (shot.person_evidence or {}).items():
            bound = _depicted_evidence_name(state, spec, key, ((evidence or {}).get("seen") or ""))
            if bound == name:
                seen = ((evidence or {}).get("seen") or "").strip()
                raw = key
                break
        else:
            canonical = grounding._canonical_name(name, index) or name
            seen = _evidence_seen_for(shot, canonical, state)
    if not seen:
        return False
    return _evidence_person_depicted(state, spec, name, raw, action, seen)


def _bind_shot_subject(shot: ShotDecision, name: str) -> None:
    if shot.binding is None:
        shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
    elif all(subject.name != name for subject in shot.binding.subjects):
        shot.binding.subjects.append(ActionSubject(name=name))


def _drop_shot_person(spec: PagePanelSpec, name: str) -> None:
    shot = spec.shot_decision
    if shot is None:
        return
    shot.people.pop(name, None)
    if shot.binding is not None:
        shot.binding.subjects = [
            subject for subject in shot.binding.subjects if subject.name != name
        ]


def _promote_grounded_person_evidence(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep grounded, depicted person_evidence people in the resolved cast."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    source = f"{spec.source_beat or ''} {shot.source_beat or ''}"
    narrator = grounding._narrator_bible_name(state)
    changed = False
    for raw, evidence in list((shot.person_evidence or {}).items()):
        seen = ((evidence or {}).get("seen") or "").strip()
        if not seen:
            continue
        name = _depicted_evidence_name(state, spec, raw, seen)
        if not name or is_placeholder_character_name(name):
            continue
        if not _evidence_person_depicted(state, spec, name, raw, action, seen):
            continue
        if name not in shot.people:
            shot.people[name] = _restored_person(state, spec, shot, name)
            _bind_shot_subject(shot, name)
            changed = True
        if (
            narrator
            and name == narrator
            and raw != narrator
            and raw in shot.people
            and _is_mother_evidence_key(state, raw)
            and not _source_depicts_separate_mother(source)
            and not _ACTION_MOTHER_ROLE.search(action)
            and not _person_tag_mentioned(spec, raw, action)
        ):
            _drop_shot_person(spec, raw)
            changed = True
        row_for_name = bible_row(state, name)
        is_grounded_female_youth = bool(
            _GIRL_EVIDENCE_NAME.search(f"{name} {raw}")
            or (
                row_for_name is not None
                and row_for_name.narrative_function == "child"
                and (row_for_name.gender or "").strip() == "female"
            )
        )
        if (
            is_grounded_female_youth
            and narrator
            and name != narrator
            and narrator in shot.people
            and narrator not in (shot.person_evidence or {})
            and not _ACTION_MOTHER_ROLE.search(action)
            and not _source_depicts_separate_mother(source)
            and not re.search(
                r"(?i)\b(?:adult\s+woman|the\s+woman|both\s+women|mother\s+and\s+daughter)\b|成年女子|母女",
                action,
            )
        ):
            _drop_shot_person(spec, narrator)
            if spec.characters:
                person_obj = shot.people.get(name)
                stage = (person_obj.stage if person_obj is not None else "") or ""
                replacement = f"{name}@{stage}" if stage else name
                rebuilt: list[str] = []
                seen_bases: set[str] = set()
                for token in spec.characters:
                    base = (token or "").split("@", 1)[0].strip()
                    if base == narrator:
                        if name not in seen_bases:
                            rebuilt.append(replacement)
                            seen_bases.add(name)
                        continue
                    if base and base not in seen_bases:
                        rebuilt.append(token)
                        seen_bases.add(base)
                if name not in seen_bases:
                    rebuilt.append(replacement)
                spec.characters = rebuilt
            spec.resolved_cast = {
                key: value.model_copy(deep=True) for key, value in shot.people.items()
            }
            changed = True
    extras = [
        extra
        for extra in list(shot.people)
        if extra.casefold() in {"widow", "mother", "the mother", "the widow"}
        and extra not in (shot.person_evidence or {})
    ]
    keep_mother = ""
    if _source_depicts_separate_mother(source):
        keep_mother = next(
            (
                person
                for person in shot.people
                if person != narrator and _is_mother_evidence_key(state, person)
            ),
            "",
        )
    elif narrator and narrator in shot.people:
        keep_mother = narrator
    if keep_mother:
        for extra in extras:
            if extra != keep_mother and not (
                _is_mother_evidence_key(state, extra) and _ACTION_MOTHER_ROLE.search(action)
            ):
                _drop_shot_person(spec, extra)
                changed = True
    for name in list(shot.people):
        if _grounded_evidence_keeps(state, spec, name):
            continue
        depicted = bool(
            mentions(action, name)
            or any(_label_in_action(label, action) for label in _explicit_bible_labels(state, name))
            or _function_role_in_action(state, name, action)
            or (name == narrator and _narrator_depicted_in_action(state, spec, action))
            or (
                _is_mother_evidence_key(state, name)
                and _ACTION_MOTHER_ROLE.search(action)
                and _source_depicts_separate_mother(source)
            )
            or (
                re.search(r"儿子|男孩|boy|child|son", name, re.I)
                and _ACTION_CHILD_ROLE.search(action)
            )
        )
        if depicted:
            continue
        dialogue_only = bool(
            (_REPORTED_SPEECH.search(source) or re.search(r"说道|求婚", source))
            and not (shot.person_evidence or {}).get(name)
            and name not in (shot.person_evidence or {})
        )
        bound_names = {
            subject.name
            for subject in (shot.binding.subjects if shot.binding is not None else [])
            if subject.name
        }
        visible_actor = bool(
            re.search(
                r"(?i)\b(?:man|valet|butler|servant|footman)\b|男人|仆人|男仆",
                action,
            )
        )
        if dialogue_only and name in bound_names and visible_actor:
            continue
        planned_here = {
            (raw or "").split("@", 1)[0].strip() for raw in spec.characters if (raw or "").strip()
        }
        tag_keeps = False
        if dialogue_only and name in planned_here:
            tags, _neutral = drawing_references(state, camera_view(shot))
            tag = tags.get(name, "")
            tag_keeps = bool(tag and tag in action)
        if dialogue_only and name not in planned_here:
            _drop_shot_person(spec, name)
            changed = True
        elif (
            dialogue_only and name in planned_here and not tag_keeps and not mentions(action, name)
        ):
            _drop_shot_person(spec, name)
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _bereaved_parent_beat(spec: PagePanelSpec, shot: ShotDecision | None = None) -> bool:
    source = " ".join(
        part
        for part in (
            spec.source_beat,
            shot.source_beat if shot is not None else "",
        )
        if part
    )
    action = " ".join(
        part
        for part in (
            spec.action,
            shot.action if shot is not None else "",
        )
        if part
    )
    if not _BEREAVED_PARENT_BEAT.search(f"{source} {action}"):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:mother|deathbed|candle|letter|writing table|narrow bed)\b"
            r"|儿童床|蜡烛|写信|母亲|桌子",
            action,
        )
        or (
            re.search(r"我的儿子|儿子昨天死了|我死了的孩子", source)
            and re.search(r"(?i)\b(?:bed|table|candle|letter|mother)\b|床|桌|蜡烛|信", action)
        )
    )


def _explicit_youth_flashback(spec: PagePanelSpec, shot: ShotDecision | None = None) -> bool:
    blob = " ".join(
        part
        for part in (
            spec.source_beat,
            spec.caption,
            spec.action,
            shot.source_beat if shot is not None else "",
            shot.caption if shot is not None else "",
            shot.action if shot is not None else "",
        )
        if part
    )
    if re.search(r"我的儿子|儿子昨天死了|我死了的孩子|我那死了的孩子", blob):
        return False
    return bool(_FLASHBACK_YOUTH_BEAT.search(blob))


def _stage_bereaved_narrator_adult(state: AgentState, spec: PagePanelSpec) -> bool:
    """A bereaved-mother beat keeps the narrator adult on the present timeline."""
    shot = spec.shot_decision
    if shot is None or not _bereaved_parent_beat(spec, shot):
        return False
    if _explicit_youth_flashback(spec, shot):
        return False
    narrator = grounding._narrator_bible_name(state)
    if not narrator:
        return False
    changed = False
    if (spec.timeline or "") != "present":
        spec.timeline = "present"
        changed = True
    if (shot.timeline or "") != "present":
        shot.timeline = "present"
        changed = True
    action = f"{spec.action or ''} {shot.action or ''}"
    if narrator not in shot.people and (
        _narrator_depicted_in_action(state, spec, action)
        or _ACTION_MOTHER_ROLE.search(action)
        or _grounded_evidence_keeps(state, spec, narrator)
    ):
        shot.people[narrator] = _restored_person(state, spec, shot, narrator)
        _bind_shot_subject(shot, narrator)
        changed = True
    person = shot.people.get(narrator)
    if person is not None:
        if person.stage != "adult":
            person.stage = "adult"
            changed = True
        if person.timeline != "present":
            person.timeline = "present"
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
            "child",
            "teen",
        }:
            person.age = None
            changed = True
    rewritten = []
    for raw in spec.characters:
        base, _, stage = (raw or "").partition("@")
        canonical = grounding._canonical_name(base, grounding._name_index(state)) or base
        if canonical == narrator or base == narrator or base in {"我", "narrator"}:
            rewritten.append(f"{narrator}@adult")
            if raw != f"{narrator}@adult":
                changed = True
        else:
            rewritten.append(raw)
    if rewritten != list(spec.characters):
        spec.characters = rewritten
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _stage_youth_flashback_past(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep letter-body youth flashbacks on past timeline with teen narrator, no age=41."""
    shot = spec.shot_decision
    if shot is None or _bereaved_parent_beat(spec, shot):
        return False
    blob = " ".join(
        part
        for part in (
            spec.source_beat,
            spec.caption,
            spec.action,
            shot.source_beat,
            shot.caption,
            shot.action,
        )
        if part
    )
    if _PRESENT_ADULT_NARRATOR_CUE.search(blob):
        return False
    narrator = grounding._narrator_bible_name(state)
    index = grounding._name_index(state)
    narrator_in_panel = bool(
        narrator
        and (
            narrator in shot.people
            or any(
                (
                    grounding._canonical_name((raw or "").partition("@")[0], index)
                    or (raw or "").partition("@")[0]
                )
                == narrator
                for raw in spec.characters
            )
        )
    )
    bound_narrator_age: int | None = None
    if narrator and shot.binding is not None:
        for subj in shot.binding.subjects or []:
            canon = grounding._canonical_name(subj.name, index) or subj.name
            if canon == narrator and subj.age is not None and 1 <= subj.age <= 17:
                bound_narrator_age = subj.age
                break
    narrator_row = bible_row(state, narrator) if narrator else None
    has_past_youth_bible = bool(
        narrator_row is not None
        and any(
            "@past" in (k or "").lower() and (k or "").lower().split("@", 1)[0] in {"child", "teen"}
            for mapping in (
                narrator_row.stage_outfits or {},
                narrator_row.stage_hair or {},
                narrator_row.stage_faces or {},
            )
            for k in mapping
        )
    )
    explicit = _explicit_youth_flashback(spec, shot)
    girl_flashback = bool(
        narrator_in_panel
        and _FLASHBACK_YOUNG_GIRL_CUE.search(blob)
        and (bound_narrator_age is not None or has_past_youth_bible)
    )
    if not (explicit or girl_flashback):
        return False
    changed = False
    if (spec.timeline or "") != "past":
        spec.timeline = "past"
        changed = True
    if (shot.timeline or "") != "past":
        shot.timeline = "past"
        changed = True
    target_stage = "teen"
    if bound_narrator_age is not None:
        target_stage = grounding.stage_for_grounded_age(bound_narrator_age)
    for name, person in shot.people.items():
        canon = grounding._canonical_name(name, index) or name
        if (person.timeline or "") != "past":
            person.timeline = "past"
            changed = True
        if narrator and canon == narrator:
            if person.stage != target_stage:
                person.stage = target_stage
                changed = True
            if bound_narrator_age is not None and person.age != bound_narrator_age:
                person.age = bound_narrator_age
                changed = True
            elif person.age is not None and grounding.stage_for_grounded_age(person.age) not in {
                "child",
                "teen",
            }:
                person.age = None
                changed = True
            if person.hair and re.search(r"(?i)low bun|mourning", person.hair):
                person.hair = ""
                changed = True
            if narrator_row is not None:
                past_outfit = (
                    (narrator_row.stage_outfits or {}).get(f"{target_stage}@past")
                    or (narrator_row.stage_outfits or {}).get("teen@past")
                    or (narrator_row.stage_outfits or {}).get("child@past")
                    or ""
                ).strip()
                adult_outfit = (
                    (narrator_row.stage_outfits or {}).get("adult@present")
                    or narrator_row.outfit_lock
                    or ""
                ).strip()
                if past_outfit and (
                    not (person.outfit or "").strip()
                    or (person.outfit or "").strip() == adult_outfit
                    or re.search(r"(?i)mourning", person.outfit or "")
                ):
                    person.outfit = past_outfit
                    changed = True
        else:
            if person.age is not None and person.age >= 35 and not _own_elder_identity(state, name):
                person.age = None
                changed = True
            if person.face and re.search(r"(?i)\b(?:4\d|forties|middle[- ]aged)\b", person.face):
                stripped = strip_age_phrases(person.face)
                if stripped != person.face:
                    person.face = stripped
                    changed = True
    if narrator:
        rewritten = []
        for raw in spec.characters:
            base, _, _stage = (raw or "").partition("@")
            canon = grounding._canonical_name(base, index) or base
            if canon == narrator or base == narrator or base in {"我", "narrator"}:
                rewritten.append(f"{narrator}@{target_stage}")
            else:
                rewritten.append(raw)
        if rewritten != list(spec.characters):
            spec.characters = rewritten
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _sanitize_unrenderable_micro_details(spec: PagePanelSpec) -> bool:
    """Drop bitten-nail and exact candle-reflection demands the image cannot keep."""
    shot = spec.shot_decision
    changed = False

    def _clean(text: str) -> str:
        raw = text or ""
        cleaned = _BITTEN_NAIL_SPEC.sub(" ", raw)
        cleaned = _FIFTH_CANDLE_OPTICS.sub(" lit candles ", cleaned)
        cleaned = _FIFTH_CANDLE_PROP.sub(" candle ", cleaned)
        if cleaned == raw:
            return raw
        return re.sub(r"\s+", " ", cleaned).strip(" ,;.")

    for owner, field in ((spec, "action"), (spec, "setting_ref")):
        current = getattr(owner, field) or ""
        cleaned = _clean(current)
        if cleaned != current:
            setattr(owner, field, cleaned)
            changed = True
    if shot is not None:
        for field in ("action", "setting"):
            current = getattr(shot, field) or ""
            cleaned = _clean(current)
            if cleaned != current:
                setattr(shot, field, cleaned)
                changed = True
    source = f"{spec.source_beat or ''} {(shot.source_beat if shot is not None else '') or ''}"
    if re.search(r"四支蜡烛|\bfour\s+(?:tall\s+)?candles\b", source, re.I):
        extra = re.compile(
            r"(?i)(?:[,;]?\s*)?(?:and\s+)?a woman's hand reaches in from the edge"
            r" to set a (?:fifth |five )?candles? on the table beside the bed"
        )
        for owner, field in ((spec, "action"), (shot, "action")):
            if owner is None:
                continue
            current = getattr(owner, field) or ""
            cleaned = extra.sub("", current)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;.")
            if cleaned != current:
                setattr(owner, field, cleaned)
                changed = True
    return changed


def _align_plan_chars_with_resolved_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Rewrite plan_chars to the resolved names and stages, dropping offscreen extras."""
    shot = spec.shot_decision
    people = shot.people if shot is not None else (spec.resolved_cast or {})
    if not people or not spec.characters:
        return False
    index = grounding._name_index(state)
    wanted: list[str] = []
    seen: set[str] = set()
    for raw in spec.characters:
        base = (raw or "").split("@", 1)[0]
        canonical = grounding._canonical_name(base, index) or base
        name = canonical if canonical in people else base if base in people else ""
        if not name or name in seen:
            continue
        person = people[name]
        stage = (person.stage or "").strip()
        wanted.append(f"{name}@{stage}" if stage else name)
        seen.add(name)
    for name, person in people.items():
        if name in seen:
            continue
        stage = (person.stage or "").strip()
        wanted.append(f"{name}@{stage}" if stage else name)
        seen.add(name)
    if wanted == list(spec.characters):
        return False
    spec.characters = wanted
    return True


def _child_function_person(state: AgentState, name: str) -> bool:
    """True when this bible row is a child, including a child-named extra."""
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    function = _row_function(name, row, card)
    if function != "child":
        return False
    stored = (row.narrative_function if row is not None else "").strip().lower()
    blob = " ".join(
        part
        for part in (
            name,
            row.role if row is not None else "",
            card.role if card is not None else "",
        )
        if part
    )
    return stored == "child" or bool(_CHILD_NAME_RE.search(blob)) or function == "child"


def _explicit_adult_age_evidence(state: AgentState, name: str, person: PanelPerson) -> bool:
    if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
        "adult",
        "elder",
    }:
        return True
    row = bible_row(state, name)
    card = next((item for item in state.characters if item.name == name), None)
    stated = _source_age(state, name, row, card, _named_ages(state))
    return stated is not None and stated >= 18


def _clamp_child_function_stages(state: AgentState, spec: PagePanelSpec) -> bool:
    """A child-function person stays child unless the source states an adult age."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    for name, person in shot.people.items():
        if not _child_function_person(state, name):
            continue
        if _explicit_adult_age_evidence(state, name, person):
            continue
        if person.stage in {"child", "teen"}:
            continue
        if person.stage != "child":
            person.stage = "child"
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) != "child":
            person.age = None
            changed = True
        if changed:
            _align_stage_outfit(state, name, person)
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _include_action_bible_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Add bible people the planned action names but the plan cast omitted."""
    shot = spec.shot_decision
    if shot is None:
        return False
    blob = _panel_action_blob(spec)
    if (
        (_EMPTY_OF_PEOPLE.search(blob) and not _action_depicts_visible_person(spec))
        or _absent_subject_scenery_panel(spec)
        or _no_people_shot(state, spec)
    ):
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    added = False
    promoted: list[str] = []
    for row in state.bible.values():
        name = row.name
        if not name or name in shot.people:
            continue
        if is_placeholder_character_name(name):
            continue
        if (
            grounding.depicted_role(name, action) == "offscreen"
            or grounding._explicitly_absent(name, action)
            or _person_labels_absent(state, name, action)
        ):
            continue
        if not _action_references_bible_name(state, name, action):
            continue
        if _girl_marked_off_frame(state, name, action):
            continue
        if not _source_supports_bible_name(state, spec, shot, name) and not (
            _unique_role_depicted_in_action(state, name, action)
        ):
            continue
        shot.people[name] = _restored_person(state, spec, shot, name)
        promoted.append(name)
        added = True
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
    if added:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        _sync_resolved_cast_into_plan(spec, promoted)
    return added


def _reconcile_action_depicted_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep every chapter-cast person the grounded action actually depicts."""
    shot = spec.shot_decision
    if shot is None:
        return False
    if _empty_of_people_panel(spec) or _no_people_shot(state, spec):
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    added = False
    promoted: list[str] = []
    names = list(
        dict.fromkeys(
            [
                *[card.name for card in state.characters],
                *state.bible,
            ]
        )
    )
    for name in names:
        if not name or name in shot.people:
            continue
        if is_placeholder_character_name(name):
            continue
        if (
            grounding.depicted_role(name, action) == "offscreen"
            or grounding._explicitly_absent(name, action)
            or _person_labels_absent(state, name, action)
        ):
            continue
        if not (
            _action_references_bible_name(state, name, action)
            or _unique_role_depicted_in_action(state, name, action)
        ):
            continue
        if _girl_marked_off_frame(state, name, action):
            continue
        if re.search(r"(?i)peephole|circular opening|窥视", action) and name != (
            grounding._narrator_bible_name(state)
        ):
            continue
        shot.people[name] = _restored_person(state, spec, shot, name)
        promoted.append(name)
        added = True
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
    if added:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        _sync_resolved_cast_into_plan(spec, promoted)
    return added


def _planned_parent_name(state: AgentState, spec: PagePanelSpec) -> str:
    index = grounding._name_index(state)
    for raw in spec.characters:
        name = (
            grounding._canonical_name((raw or "").split("@", 1)[0], index)
            or (raw or "").split("@", 1)[0]
        )
        row = bible_row(state, name)
        blob = " ".join(
            part
            for part in (
                name,
                row.role if row is not None else "",
                row.narrative_function if row is not None else "",
                " ".join(row.aliases) if row is not None else "",
            )
            if part
        )
        if re.search(r"(?i)\b(?:parent|mother|widow|father)\b|母亲|父亲|寡妇|妻子", blob):
            return name
    return ""


_GENERIC_FEMALE_PARENT_ROLES = frozenset({"mother", "widow", "母亲", "寡妇", "妈妈"})
_GENERIC_MALE_PARENT_ROLES = frozenset(
    {"father", "stepfather", "older man", "old man", "父亲", "爸爸"}
)
_SPECIFIC_MALE_PARENT_RE = re.compile(r"(?i)\bstepfather\b|继父|父亲")
_SPECIFIC_FEMALE_PARENT_RE = re.compile(r"(?i)\bmother\b|母亲|继母")


def _collapse_role_extras_onto_planned(state: AgentState, spec: PagePanelSpec) -> bool:
    """Map staged generic parent role extras onto the planned parent character."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    parent = _planned_parent_name(state, spec)
    planned_names = {
        (raw or "").split("@", 1)[0].strip() for raw in spec.characters if (raw or "").strip()
    }
    if parent:
        extras = [
            name
            for name in list(shot.people)
            if name != parent
            and name.casefold() in {"mother", "widow", "母亲", "寡妇"}
            and name not in planned_names
        ]
        if extras:
            if parent not in shot.people:
                shot.people[parent] = shot.people[extras[0]].model_copy(deep=True)
                shot.people[parent].label = parent
            for extra in extras:
                shot.people.pop(extra, None)
                if shot.binding is not None:
                    shot.binding.subjects = [
                        subject for subject in shot.binding.subjects if subject.name != extra
                    ]
                    if all(subject.name != parent for subject in shot.binding.subjects):
                        shot.binding.subjects.append(ActionSubject(name=parent))
            changed = True
    # Also dedupe generic English/role parent duplicates when a specific parent
    # of the same gender is already staged (e.g. 继父 + father, 母亲 + mother).
    for specific_re, generic_set in (
        (_SPECIFIC_MALE_PARENT_RE, _GENERIC_MALE_PARENT_ROLES),
        (_SPECIFIC_FEMALE_PARENT_RE, _GENERIC_FEMALE_PARENT_ROLES),
    ):
        specific = next(
            (
                name
                for name in shot.people
                if specific_re.search(name) and name.casefold() not in {"father", "mother"}
            ),
            "",
        )
        if not specific:
            continue
        dups = [
            name
            for name in list(shot.people)
            if name != specific and name.casefold() in generic_set
        ]
        if not dups:
            continue
        for dup in dups:
            shot.people.pop(dup, None)
            if shot.binding is not None:
                shot.binding.subjects = [
                    subject for subject in shot.binding.subjects if subject.name != dup
                ]
            spec.characters = [
                raw for raw in spec.characters if (raw or "").split("@", 1)[0].strip() != dup
            ]
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


_GENERIC_SERVANT_ROLES = frozenset(
    {"the servant", "servant", "the butler", "butler", "仆人", "管家"}
)


def _named_servant_in_panel(state: AgentState, spec: PagePanelSpec) -> str:
    """The named servant already planned or staged on this panel, if any."""
    shot = spec.shot_decision
    names = [
        *[(raw or "").split("@", 1)[0] for raw in spec.characters],
        *(shot.people if shot is not None else {}),
        *(spec.resolved_cast or {}),
    ]
    for name in names:
        cleaned = (name or "").strip()
        if not cleaned or cleaned.casefold() in _GENERIC_SERVANT_ROLES:
            continue
        row = bible_row(state, cleaned)
        function = (row.narrative_function if row is not None else "") or infer_narrative_function(
            name=cleaned,
            role=(row.role if row is not None else _character_role(state, cleaned)),
        )
        if function == "servant":
            return row.name if row is not None else cleaned
        if grounding._servant_bible_name(state) == cleaned:
            return cleaned
    return ""


def _collapse_generic_servant_onto_named(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a generic servant extra when the named servant is already staged."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    named = _named_servant_in_panel(state, spec)
    if not named:
        return False
    extras = [
        name
        for name in list(shot.people)
        if name != named and name.casefold() in _GENERIC_SERVANT_ROLES
    ]
    if not extras:
        return False
    if named not in shot.people:
        shot.people[named] = shot.people[extras[0]].model_copy(deep=True)
        shot.people[named].label = named
    for extra in extras:
        shot.people.pop(extra, None)
        if shot.binding is not None:
            shot.binding.subjects = [
                subject for subject in shot.binding.subjects if subject.name != extra
            ]
            if all(subject.name != named for subject in shot.binding.subjects):
                shot.binding.subjects.append(ActionSubject(name=named))
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _present_mother_scene(spec: PagePanelSpec, shot: ShotDecision) -> bool:
    timeline = shot.timeline or spec.timeline or ""
    if timeline == "past":
        return False
    blob = " ".join(part for part in (spec.action, shot.action) if part)
    return bool(
        _SINGULAR_MOTHER_ACTION.search(blob)
        or _BED_CHILD_ACTION.search(blob)
        or re.search(r"(?i)\b(?:letter|candle|deathbed|griev)", blob)
        or "写信" in blob
        or "蜡烛" in blob
    )


def _planned_woman_names(spec: PagePanelSpec) -> list[str]:
    names = []
    for raw in spec.characters:
        name = (raw or "").split("@", 1)[0].strip()
        if name:
            names.append(name)
    return names


def _mother_clone_name(state: AgentState, name: str) -> bool:
    folded = (name or "").strip()
    if folded in _MOTHER_CLONE_NAMES or folded.casefold() in _MOTHER_CLONE_NAMES:
        return True
    if folded == grounding._narrator_bible_name(state) or narrator_variant_name(folded):
        return True
    row = bible_row(state, folded)
    blob = " ".join(
        part
        for part in (
            folded,
            row.role if row is not None else "",
            row.narrative_function if row is not None else "",
        )
        if part
    )
    return bool(re.search(r"(?i)\b(?:mother|widow)\b|母亲|寡妇", blob))


def _collapse_singular_present_mother(state: AgentState, spec: PagePanelSpec) -> bool:
    """Present-timeline grieving scenes keep one mother, never 2–3 clones."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    if not _present_mother_scene(spec, shot):
        return False
    planned = _planned_woman_names(spec)
    planned_women = [
        name
        for name in planned
        if not grounding.classmate_name(name)
        and name not in {"陌生女人的儿子", "boy", "child", "儿子", "男孩"}
    ]
    action = " ".join(part for part in (spec.action, shot.action) if part)
    singular = bool(_SINGULAR_MOTHER_ACTION.search(action)) or len(planned_women) == 1
    if not singular:
        return False
    clones = [name for name in list(shot.people) if _mother_clone_name(state, name)]
    if len(clones) < 2:
        narrator = grounding._narrator_bible_name(state)
        if narrator and narrator in shot.people:
            person = shot.people[narrator]
            if person.stage in {"child", "teen", ""}:
                person.stage = "adult"
                person.age = None
                spec.resolved_cast = {
                    key: value.model_copy(deep=True) for key, value in shot.people.items()
                }
                return True
        return False
    narrator = grounding._narrator_bible_name(state)
    keep = ""
    if narrator and narrator in shot.people:
        keep = narrator
    elif narrator and any(narrator_variant_name(name) or name == narrator for name in clones):
        keep = narrator
    elif planned_women:
        keep = (
            grounding._canonical_name(planned_women[0], grounding._name_index(state))
            or (planned_women[0])
        )
    else:
        keep = narrator or clones[0]
    if keep not in shot.people:
        source = shot.people[clones[0]].model_copy(deep=True)
        source.label = keep
        shot.people[keep] = source
    kept = shot.people[keep]
    kept.label = keep
    kept.stage = "adult"
    if kept.age is not None and grounding.stage_for_grounded_age(kept.age) in {"child", "teen"}:
        kept.age = None
    for name in list(shot.people):
        if name != keep and name in clones:
            shot.people.pop(name, None)
            if shot.binding is not None:
                shot.binding.subjects = [
                    subject for subject in shot.binding.subjects if subject.name != name
                ]
    if shot.binding is not None and all(subject.name != keep for subject in shot.binding.subjects):
        shot.binding.subjects.append(ActionSubject(name=keep))
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _cast_name_is_narrator_clone(state: AgentState, name: str) -> bool:
    """True when this cast key is the narrator or a youth/adult narrator clone."""
    folded = (name or "").strip()
    if not folded or grounding.classmate_name(folded):
        return False
    # ``女孩`` stays a distinct staged youth row when the bible already keeps it.
    if folded == "女孩" and bible_row(state, "女孩") is not None:
        narrator = grounding._narrator_bible_name(state)
        if narrator and narrator != "女孩" and bible_row(state, narrator) is not None:
            return False
    narrator = grounding._narrator_bible_name(state)
    if narrator and folded == narrator:
        return True
    if narrator_variant_name(folded) or youth_narrator_clone_identity(name=folded):
        return True
    row = bible_row(state, folded)
    if row is None:
        return False
    if (row.gender or "").strip() == "male":
        return False
    if youth_narrator_clone_identity(
        name=folded,
        role=row.role,
        gender=row.gender,
        aliases=row.aliases,
    ):
        return True
    narrator_row = bible_row(state, narrator) if narrator else None
    aliases = {
        item.strip()
        for item in (narrator_row.aliases if narrator_row is not None else ())
        if item and item.strip()
    }
    if narrator:
        aliases.add(narrator)
    return folded in aliases and folded != "女孩"


_YOUNG_NARRATOR_ROLE_RE = re.compile(
    r"(?i)(?:\b(?:young|teen(?:age)?|child|girl|schoolgirl|(?:13|thirteen)-year-old)\b|"
    r"十三岁|少女|女孩|年少|小女儿)"
)


def _is_co_cast_young_narrator_row(state: AgentState, name: str, narrator: str) -> bool:
    """True when a separate youth bible row explicitly describes the young narrator."""
    if not name or name == narrator or grounding.classmate_name(name):
        return False
    row = bible_row(state, name)
    if row is None or (row.gender or "").strip() == "male":
        return False
    blob = f"{row.name} {row.role}"
    if re.search(r"(?i)\b(?:mother|widow|parent|son|boy)\b|母亲|寡妇|妈妈|儿子|男孩", blob):
        return False
    if not _YOUNG_NARRATOR_ROLE_RE.search(blob):
        return False
    if re.search(
        r"(?i)(?:\bnarrator\b|\bletter[- ]?writer\b|"
        r"\b(?:version|self|form)\s+of\s+(?:the\s+)?"
        r"(?:(?:letter[- ]?)?writer|woman|unknown\s+woman|protagonist)\b|"
        r"叙述者|写信人)",
        row.role or "",
    ):
        return True
    # Catalogued thirteen-year-old / schoolgirl self of the letter writer, e.g.
    # 「十三岁的小女孩」 whose role is "the girl when she first met the novelist".
    return bool(
        re.search(
            r"(?i)(?:十三岁|第一次|初遇|初见|first\s+met|when\s+she\s+(?:first\s+)?met|"
            r"schoolgirl|at\s+the\s+entrance|门口)",
            blob,
        )
    )


_GENERIC_YOUTH_NARRATOR_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:the\s+)?(?:young\s+|teen(?:age)?\s+|little\s+)?(?:girl|schoolgirl|daughter)$"
    r"|^女孩$|^少女$|^小女孩$|^十三岁的小女孩$|^13[- ]?year[- ]?old\s+girl$"
)


def _is_uncatalogued_narrator_girl_clone(
    state: AgentState,
    spec: PagePanelSpec,
    shot: ShotDecision,
    name: str,
    narrator: str,
) -> bool:
    """True for an uncatalogued generic 'Girl' placeholder duplicating the narrator."""
    if not name or name == narrator or grounding.classmate_name(name):
        return False
    if bible_row(state, name) is not None:
        return False
    if not _GENERIC_YOUTH_NARRATOR_PLACEHOLDER_RE.match(name.strip()):
        return False
    person = shot.people.get(name)
    if person is None:
        return False
    if (person.gender or "").strip() == "male":
        return False
    if (person.stage or "").strip() in {"adult", "elderly"}:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if grounding._joint_presence(action):
        return False
    ev = (shot.person_evidence or {}).get(name)
    if isinstance(ev, dict):
        ev_text = f"{ev.get('seen', '')} {ev.get('stage', '')}"
        if grounding._FIRST_PERSON.search(ev_text):
            return True
    if narrator in shot.people:
        if narrator not in (shot.person_evidence or {}):
            return True
        if person.stage in {"child", "teen"} and shot.people[narrator].stage in {"child", "teen"}:
            return True
    return False


def _collapse_narrator_clone_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Two narrator clones never share one resolved_cast / sd.people frame."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    narrator = grounding._narrator_bible_name(state)
    clones = [name for name in list(shot.people) if _cast_name_is_narrator_clone(state, name)]
    if narrator and narrator in shot.people:
        for name in list(shot.people):
            if name not in clones and (
                _is_co_cast_young_narrator_row(state, name, narrator)
                or _is_uncatalogued_narrator_girl_clone(state, spec, shot, name, narrator)
            ):
                clones.append(name)
    if not clones:
        return False
    narrator = grounding._narrator_bible_name(state)
    keep = narrator if narrator and narrator in shot.people else ""
    if not keep and narrator:
        keep = narrator
    if not keep:
        keep = clones[0]
    changed = False
    if keep not in shot.people:
        source = shot.people[clones[0]].model_copy(deep=True)
        source.label = keep
        shot.people[keep] = source
        changed = True
    for name in clones:
        if name == keep:
            continue
        dropped = shot.people.pop(name, None)
        if dropped is not None:
            if (
                dropped.stage in {"child", "teen"}
                and shot.people[keep].stage in {"", "adult"}
                and any(
                    (raw or "").partition("@")[0] == name
                    and (raw or "").partition("@")[2] in {"child", "teen"}
                    for raw in (spec.characters or ())
                )
            ):
                shot.people[keep].stage = dropped.stage
            keep_ev = (shot.person_evidence or {}).get(keep)
            drop_ev = (shot.person_evidence or {}).pop(name, None)
            if keep_ev is None and drop_ev is not None:
                shot.person_evidence[keep] = drop_ev
                if dropped.outfit:
                    shot.people[keep].outfit = dropped.outfit
            elif dropped.outfit and not shot.people[keep].outfit:
                shot.people[keep].outfit = dropped.outfit
            if dropped.hair and not shot.people[keep].hair:
                shot.people[keep].hair = dropped.hair
        changed = True
        if shot.binding is not None:
            shot.binding.subjects = [
                subject for subject in shot.binding.subjects if subject.name != name
            ]
    if shot.binding is not None and all(subject.name != keep for subject in shot.binding.subjects):
        shot.binding.subjects.append(ActionSubject(name=keep))
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        if spec.characters:
            rewritten = []
            seen = set()
            for raw in spec.characters:
                base, _, stage = (raw or "").partition("@")
                if base in clones or _cast_name_is_narrator_clone(state, base):
                    base = keep
                token = f"{base}@{stage}" if stage else base
                if base in seen:
                    continue
                seen.add(base)
                rewritten.append(token)
            spec.characters = rewritten
    return changed


def _bed_child_bible_name(state: AgentState) -> str:
    found: list[str] = []
    narrator = grounding._narrator_bible_name(state)
    named: list[str] = []
    for row in state.bible.values():
        # The narrator / letter writer is never the bed child, even when the
        # canonical spelling (陌生的女人) is not in the narrator-variant list and
        # her role mentions "her son's death".
        if row.name == narrator or narrator_variant_name(row.name):
            continue
        if (row.gender or "") == "female" and (row.narrative_function or "") != "child":
            continue
        if re.search(r"(?i)\b(?:son|boy|child)\b|儿子|男孩", row.name or ""):
            named.append(row.name)
            continue
        blob = f"{row.name} {row.role} {row.narrative_function}"
        if re.search(r"(?i)\b(?:son|boy|child)\b|儿子|男孩", blob):
            found.append(row.name)
    unique = list(dict.fromkeys([*named, *found]))
    if "陌生女人的儿子" in unique:
        return "陌生女人的儿子"
    return unique[0] if unique else ""


def _restore_bible_gender(state: AgentState, spec: PagePanelSpec) -> bool:
    """A catalogued character keeps the gender locked in the bible."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    for name, person in shot.people.items():
        row = bible_row(state, name)
        if row is None or row.gender not in {"male", "female"}:
            continue
        if person.gender in {"male", "female"} and person.gender != row.gender:
            person.gender = row.gender
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _clear_absent_trace_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """A bare place whose only content is a trace of absent people shows nobody.

    "John's yellow travel bag ... the only sign of the absent writer" names
    people only through a possession or an absence. When nobody in the action
    is visibly acting, the planned cast must not be drawn.
    """
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if not re.search(
        r"(?i)\bthe only (?:sign|trace|evidence) of\b[^.;]{0,40}\babsent\b"
        r"|\babsent\b[^.;]{0,20}\b(?:writer|owner|man|woman)\b[^.;]{0,20}"
        r"\bthe only (?:sign|trace)\b",
        action,
    ):
        return False
    if _action_depicts_visible_person(spec):
        return False
    if re.search(
        r"(?i)\b(?:girl|boy|woman|man|mother|child|figure|person [A-Z])\b"
        r"[^.;]{0,40}\b(?:stands?|standing|sits?|sitting|lies|lying|walks?|"
        r"walking|waits?|waiting|kneels?|kneeling|crouches|huddled|curled)\b"
        r"|\b(?:distant|small|far)\s+(?:figure|girl|silhouette)\b",
        action,
    ):
        return False
    shot.people = {}
    shot.person_evidence = {}
    if shot.binding is not None:
        shot.binding.subjects = []
        shot.binding.narrator = ""
        shot.binding.narrator_at = None
        shot.binding.narrator_span = ""
    spec.resolved_cast = {}
    spec.characters = []
    return True


def _retain_depicted_bed_child(state: AgentState, spec: PagePanelSpec) -> bool:
    """A boy/child lying in bed stays in resolved_cast at stage child."""
    shot = spec.shot_decision
    if shot is None:
        return False
    blob = " ".join(
        part
        for part in (
            spec.action,
            shot.action,
            spec.setting_ref,
            shot.setting,
        )
        if part
    )
    if not _BED_CHILD_ACTION.search(blob):
        return False
    if _child_out_of_frame(blob):
        return _drop_out_of_frame_child(state, spec)
    # A letter close-up may quote the deathbed; do not invent a child there.
    if not shot.people and not spec.characters:
        return False
    child = _bed_child_bible_name(state) or "boy"
    changed = False
    if child not in shot.people:
        shot.people[child] = PanelPerson(
            timeline=shot.timeline or spec.timeline or "present",
            label=child,
            gender="male",
            stage="child",
        )
        changed = True
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=child)])
        elif all(subject.name != child for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=child))
    person = shot.people[child]
    if person.stage != "child":
        person.stage = "child"
        changed = True
    if person.gender != "male":
        person.gender = "male"
        changed = True
    narrator = grounding._narrator_bible_name(state)
    mother_names = [
        name for name in shot.people if name != child and _mother_clone_name(state, name)
    ]
    for name in mother_names:
        person = shot.people[name]
        if person.stage != "adult":
            person.stage = "adult"
            person.age = None
            changed = True
    if narrator and narrator in shot.people and shot.people[narrator].stage != "adult":
        shot.people[narrator].stage = "adult"
        shot.people[narrator].age = None
        changed = True
    action_only = " ".join(part for part in (spec.action, shot.action) if part)
    child_only = bool(_BED_CHILD_ACTION.search(blob)) and not re.search(
        r"(?i)\b(?:mother|woman|narrator|girl|widow|she|her)\b|母亲|女人|她|女孩",
        action_only,
    )
    planned_names = {(raw or "").split("@", 1)[0].strip() for raw in spec.characters}
    if (
        child_only
        and narrator
        and narrator in shot.people
        and narrator != child
        and not (
            narrator in planned_names
            and re.search(
                r"(?i)\b(?:boy|son|child)\b[^.;]{0,40}\b(?:lies|lying|lay)\b"
                r"|\b(?:lies|lying|lay)\b[^.;]{0,40}\b(?:boy|son|child)\b",
                action_only,
            )
        )
        and not (narrator in planned_names and child in planned_names)
    ):
        _drop_shot_person(spec, narrator)
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _grieving_mother_name(state: AgentState, name: str) -> bool:
    if _mother_clone_name(state, name) or narrator_variant_name(name):
        return True
    folded = (name or "").strip().casefold()
    return folded in {
        "the stranger woman",
        "the narrator girl",
        "narrator",
        "陌生女人",
    }


def _stage_grieving_mother_adult(state: AgentState, spec: PagePanelSpec) -> bool:
    """Deathbed / grieving-mother scenes keep the mother adult in mourning clothes."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    timeline = grounding._panel_timeline(spec, shot)
    if timeline != "present":
        return False
    blob = " ".join(part for part in (spec.action, shot.action, spec.source_beat) if part)
    if not _GRIEVING_MOTHER_SCENE.search(blob) and not _BED_CHILD_ACTION.search(blob):
        return False
    changed = False
    for name, person in shot.people.items():
        if not _grieving_mother_name(state, name):
            continue
        if person.stage != "adult":
            person.stage = "adult"
            person.age = None
            changed = True
        face = (person.face or "").casefold()
        if "child facial" in face or "round cheeks" in face or person.stage == "adult":
            row = bible_row(state, name)
            adult_face = (row.face_lock if row is not None else "") or person.face
            if adult_face and ("child facial" in face or "round cheeks" in face or not person.face):
                person.face = adult_face
                changed = True
        outfit = (person.outfit or "").casefold()
        if "white shirt" in outfit or not person.outfit:
            person.outfit = _MOURNING_OUTFIT
            changed = True
        elif "mourning" not in outfit and "dark" not in outfit:
            person.outfit = _MOURNING_OUTFIT
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _honor_planned_cast_stages(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep resolved_cast on the explicit plan_chars stage prompt and review share."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    timeline = grounding._panel_timeline(spec, shot)
    blob = " ".join(part for part in (spec.action, shot.action, spec.source_beat) if part)
    grieving_present = timeline == "present" and (
        bool(_GRIEVING_MOTHER_SCENE.search(blob)) or bool(_BED_CHILD_ACTION.search(blob))
    )
    index = grounding._name_index(state)
    planned_map = grounding._planned_stages(spec, index)
    changed = False
    inset = _inset_hand_only(f"{spec.action or ''} {shot.action or ''}")
    for name, person in shot.people.items():
        canonical = grounding._canonical_name(name, index) or name
        planned = planned_map.get(canonical) or planned_map.get(name) or ""
        if inset:
            continue
        bed_child = _bed_child_bible_name(state)
        if (
            bed_child
            and bed_child in {name, canonical}
            and person.stage == "child"
            and _BED_CHILD_ACTION.search(blob)
        ):
            # The dead child lying in bed stays a child whatever the plan tag says.
            continue
        if grieving_present and _grieving_mother_name(state, name):
            wanted = "adult"
        else:
            if person.age is not None:
                band = grounding.stage_for_grounded_age(person.age)
                if band and planned and band != planned:
                    tween_pair = {band, planned} <= {"child", "teen"}
                    if not tween_pair:
                        continue
                    if band == "child":
                        wanted = "child"
                    elif planned == "child" and band == "teen":
                        wanted = "teen"
                    else:
                        wanted = band
                    if person.stage != wanted:
                        person.stage = wanted
                        changed = True
                    continue
            if grounding.action_stage_override(state, spec, name, shot=shot) == "adult":
                continue
            if timeline == "present" and planned in {"child", "teen"}:
                continue
            if planned == "teen" and timeline == "past":
                wanted = "teen"
            elif planned == "child" and timeline == "past":
                tween_cue = bool(
                    re.search(
                        r"女孩|十三|13\s*[–-]\s*15|\b(?:teen|schoolgirl)\b",
                        f"{name} {person.label or ''} {person.face or ''}",
                    )
                )
                tween = _tween_schoolgirl_stage(spec, person) and (
                    person.stage == "teen"
                    or (person.age is not None and 13 <= person.age <= 15)
                    or tween_cue
                )
                wanted = "teen" if tween else "child"
            elif planned in {"adult", "elder"}:
                youth_hold = timeline == "past" and (
                    grounding._row_is_young(state, name)
                    or grounding.youth_stage_from_cues(state, spec, name, person, shot=shot)
                    in {"child", "teen"}
                    or bool(grounding._past_young_stage(state, name, timeline))
                )
                if (
                    planned == "adult"
                    and youth_hold
                    and person.stage in {"child", "teen"}
                    and not (
                        person.age is not None
                        and grounding.stage_for_grounded_age(person.age) == "adult"
                    )
                ):
                    continue
                wanted = planned
            else:
                continue
        if person.stage != wanted:
            person.stage = wanted
            if wanted in {"child", "teen"} and person.age is not None:
                if grounding.stage_for_grounded_age(person.age) not in {"child", "teen"}:
                    person.age = None
            if wanted in {"adult", "elder"} and person.age is not None:
                if grounding.stage_for_grounded_age(person.age) in {"child", "teen"}:
                    person.age = None
            changed = True
            _align_stage_outfit(state, name, person)
        face = (person.face or "").casefold()
        if wanted == "teen" and "child facial" in face:
            person.face = _YOUTH_STAGE_FACE["teen"]
            changed = True
        elif wanted == "child" and "teen facial" in face:
            person.face = _YOUTH_STAGE_FACE["child"]
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


_KEY_PROP_RESTORE = (
    (re.compile(r"(?i)\bcigars?\b|雪茄"), "a lit cigar"),
    (re.compile(r"(?i)\bletters?\b|信纸|信页"), "the letter"),
    (re.compile(r"(?i)\benvelopes?\b|信封"), "the envelope"),
    (re.compile(r"(?i)\bnewspapers?\b|报纸"), "the newspaper"),
    (re.compile(r"(?i)\bcandles?\b|蜡烛"), "the candle"),
    (re.compile(r"(?i)\bvases?\b|花瓶"), "the vase"),
)


def _keep_stated_key_props(action: str, spec: PagePanelSpec) -> str:
    """Keep every key prop named in the planned action or grounded shot action."""
    shot = spec.shot_decision
    sources = " ".join(
        part
        for part in (
            spec.action,
            shot.action if shot is not None else "",
        )
        if part
    )
    drawn = action or ""
    # "letter-writer" names a person; it never states a letter prop.
    sources = _strip_letter_writer_name(sources)
    drawn_check = _strip_letter_writer_name(drawn)
    missing = []
    for pattern, phrase in _KEY_PROP_RESTORE:
        if pattern.search(sources) and not pattern.search(drawn_check):
            missing.append(phrase)
    if not missing:
        return drawn
    return f"{drawn.rstrip(' .')}; {', '.join(missing)}".strip(" ;")


def _restore_stated_key_props(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    if shot is None:
        return False
    kept = _keep_stated_key_props(shot.action or "", spec)
    if kept == (shot.action or ""):
        return False
    shot.action = kept
    return True


def _restore_named_props(spec: PagePanelSpec) -> bool:
    """Keep a named vase/letter/envelope/candle when a rewrite left an orphan pronoun."""
    shot = spec.shot_decision
    if shot is None:
        return False
    evidence = " ".join(part for part in (spec.action, shot.action) if part)
    current = shot.action or ""
    props = [match.group(0).strip() for match in _NAMED_PROP.finditer(evidence)]
    if not props:
        return False
    missing = [
        prop
        for prop in dict.fromkeys(props)
        if not any(
            noun in current.casefold()
            for noun in (
                "vase",
                "花瓶",
                "envelope",
                "信封",
                "letter",
                "candle",
                "蜡烛",
                "cigar",
                "雪茄",
            )
            if noun in prop.casefold()
        )
    ]
    if not missing:
        return False
    prop = missing[0]
    if _ORPHAN_PROP_PRONOUN.search(current):
        shot.action = _ORPHAN_PROP_PRONOUN.sub(
            lambda match: re.sub(r"(?i)\b(?:it|them|this|that)\b", prop, match.group(0)),
            current,
            count=1,
        )
        return True
    restored = "a lit cigar" if re.search(r"(?i)cigar|雪茄", prop) else prop
    shot.action = f"{current.rstrip(' .')}, beside the {restored}".strip(" ,")
    return True


def _restored_person(
    state: AgentState, spec: PagePanelSpec, shot: ShotDecision, name: str
) -> PanelPerson:
    """Fill a planned person from the same roster evidence used for the rest of the cast."""
    names = [
        item.split("@", 1)[0]
        for item in [*(spec.characters or []), *[card.name for card in state.characters], name]
        if item
    ]
    known = {item: _subject(state, item, spec.characters) for item in dict.fromkeys(names)}
    source = state.read_text() or state.source_text or ""
    passages = scene_passages(source, spec, known)
    subject = known.get(name) or _subject(state, name, spec.characters)
    timeline = shot.timeline or spec.timeline or "present"
    timed = spec if spec.timeline else spec.model_copy(update={"timeline": timeline})
    ages = _named_ages(state) if timeline == "present" else {}
    person = _resolve_person(
        state,
        timed,
        name,
        subject,
        subject.default or None,
        None,
        ages,
        passages,
    )
    person.timeline = timeline
    person.label = person.label or name
    row = bible_row(state, name)
    if (
        row is not None
        and person.gender not in {"male", "female"}
        and row.gender
        in {
            "male",
            "female",
        }
    ):
        person.gender = row.gender
    planned_stage = grounding._planned_stages(spec, grounding._name_index(state)).get(name) or ""
    if planned_stage in {"child", "teen", "adult", "elder"}:
        person.stage = planned_stage
    if not person.stage:
        person.stage = (
            infer_stage_from_text(
                " ".join(
                    filter(
                        None,
                        (
                            subject.role,
                            subject.default,
                            shot.source_beat,
                            spec.source_beat,
                        ),
                    )
                )
            )
            or ""
        )
    return person


_REPORTED_SPEECH = re.compile(
    r"(?i)告诉|说起|听说|来访|打来电话|有两位客人|"
    r"\b(?:told|reported|mentioned|visited)\b"
)


def _restore_planned_letter_action(spec: PagePanelSpec) -> bool:
    """Keep a planned letter-page close-up instead of quoted letter narration."""
    shot = spec.shot_decision
    if shot is None:
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    if grounding.keep_planned_visible_action(planned, current):
        shot.action = planned
        return True
    return False


_TRUNCATED_SUBJECT_POSE_RE = re.compile(
    r"(?i)\b(?:girl|boy|woman|man|mother|father|servant|novelist|writer|daughter|son|"
    r"she|he|person\s+[A-Z]|crouch(?:es|ing)?|kneels?|kneeling|stands?|standing|"
    r"sits?|sitting|opens?|opening|blocks?|blocking|watches?|watching|peers?|peering|"
    r"holds?|holding|walks?|walking|looks?|looking|leans?|leaning)\b"
    r"|女孩|少女|女人|男人|母亲|仆人|蹲|站|坐|推开|看着|窥视|握着|拿着"
)


def _restore_truncated_subject_clause(state: AgentState, spec: PagePanelSpec) -> bool:
    """Restore a grounded leading subject clause when shot.action kept only a trailing clause."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    if not planned or not current or planned.casefold() == current.casefold():
        return False
    if re.match(r"^\s*['’]s\b", current):
        if re.search(r"""["“「'].+["”」']|\b\d{2,}\b""", planned) and not re.search(
            r"""["“「'].+["”」']|\b\d{2,}\b""", current
        ):
            return False
        if _TRUNCATED_SUBJECT_POSE_RE.search(planned):
            shot.action = planned
            return True
    if ";" not in planned:
        return False
    parts = [part.strip() for part in planned.split(";") if part.strip()]
    if len(parts) < 2:
        return False
    norm_cur = current.rstrip(" .").casefold()
    norm_tail = parts[-1].rstrip(" .").casefold()
    if norm_cur != norm_tail:
        return False
    if re.search(r"""["“「'].+["”」']|\b\d{2,}\b""", planned) and not re.search(
        r"""["“「'].+["”」']|\b\d{2,}\b""", current
    ):
        return False
    sole = next(iter(shot.people)) if len(shot.people) == 1 else ""
    kept_leading = []
    for clause in parts[:-1]:
        if _OFF_PANEL_CLAUSE.search(clause) or _ABSENCE_MENTION.search(clause):
            continue
        if sole and _clause_names_uncast_person(state, spec, sole, clause):
            continue
        kept_leading.append(clause)
    if not kept_leading:
        return False
    leading_blob = "; ".join(kept_leading)
    if not _TRUNCATED_SUBJECT_POSE_RE.search(leading_blob):
        return False
    needs_restore = not _TRUNCATED_SUBJECT_POSE_RE.search(current) or bool(
        sole and _ORPHAN_SOLO_COLLISION_RE.search(current)
    )
    if not needs_restore:
        return False
    shot.action = f"{leading_blob}; {current}"
    return True


def _restore_displaced_planned_action(spec: PagePanelSpec) -> bool:
    """Keep the planned visible beat when grounding substituted another sentence."""
    shot = spec.shot_decision
    if shot is None:
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    if not planned or not current or planned == current:
        return False
    if not grounding.planned_action_displaced(planned, current):
        return False
    source = f"{spec.source_beat or ''} {shot.source_beat or ''}"
    if _english_action_supported(current, source) and not _english_action_supported(
        planned, source
    ):
        return False
    shot.action = planned
    return True


def _english_action_supported(action: str, source: str) -> bool:
    """True when an English action shares content words with an English source beat."""
    source_text = source or ""
    if not source_text.strip() or re.search(r"[\u3400-\u9fff]", source_text):
        return False
    source_tokens = {token for token in re.findall(r"[A-Za-z]{4,}", source_text.casefold())}
    action_tokens = {token for token in re.findall(r"[A-Za-z]{4,}", (action or "").casefold())}
    return bool(source_tokens and action_tokens and source_tokens & action_tokens)


def _prefer_full_planned_action(spec: PagePanelSpec) -> bool:
    """Do not leave a truncated fragment such as 'She blurts' as the shot action."""
    shot = spec.shot_decision
    if shot is None:
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    if not _fragment_of_planned_action(current, planned):
        return False
    # Grounding may already have stripped quoted lettering or digits from the shot.
    if re.search(r"""["“「'].+["”」']|\b\d{2,}\b""", planned) and not re.search(
        r"""["“「'].+["”」']|\b\d{2,}\b""", current
    ):
        return False
    shot.action = planned
    return True


def _planned_face_action(spec: PagePanelSpec | None) -> bool:
    """True when the planned action asks for eyes, face, mouth, or expression."""
    if spec is None:
        return False
    planned = spec.action or ""
    cleaned = _NEGATED_FACE.sub(" ", planned)
    return bool(_FACE_FOCUS_WORDS.search(cleaned))


def _restore_planned_face_action(spec: PagePanelSpec) -> bool:
    """Keep a planned facial reaction instead of a collapsed hands-only crop."""
    shot = spec.shot_decision
    if shot is None or not _planned_face_action(spec):
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    if not planned or planned == current:
        return False
    collapsed = bool(
        hands_only_shot(current)
        or _HANDS_ONLY_FRAME.search(current)
        or _NEGATED_FACE.search(current)
        or not _FACE_FOCUS_WORDS.search(_NEGATED_FACE.sub(" ", current))
    )
    if not collapsed:
        return False
    shot.action = planned
    return True


def _clause_names_uncast_person(
    state: AgentState, spec: PagePanelSpec, sole: str, clause: str
) -> bool:
    """True when a clause stages a person who is not the sole resolved cast member."""
    blob = clause or ""
    if not blob:
        return False
    index = grounding._name_index(state)
    sole_canonical = grounding._canonical_name(sole, index) or sole
    for name, role in _person_texts(state):
        canonical = grounding._canonical_name(name, index) or name
        if canonical == sole_canonical or name == sole:
            continue
        if mentions(blob, name) or _name_in_text(name, blob):
            return True
        role_text = (role or "").strip()
        if len(role_text) >= 4 and role_text.casefold() in blob.casefold():
            if role_text.casefold() not in {
                (bible_row(state, sole).role if bible_row(state, sole) is not None else ""),
                sole,
            }:
                return True
    if _UNCAST_FIGURE.search(blob):
        sole_row = bible_row(state, sole)
        sole_blob = " ".join(
            part
            for part in (
                sole,
                sole_row.role if sole_row is not None else "",
                sole_row.identity_line if sole_row is not None else "",
            )
            if part
        ).casefold()
        figure = _UNCAST_FIGURE.search(blob)
        token = (figure.group(0) if figure else "").casefold()
        if token and token not in sole_blob and "novelist" not in sole_blob:
            if "elderly" in token or "old man" in token or "老年人" in token:
                return True
            if "novelist" in token or "小说家" in token:
                return True
    shot = spec.shot_decision
    sole_person = shot.people.get(sole) if shot is not None else None
    sole_gender = (sole_person.gender or "").strip().casefold() if sole_person is not None else ""
    sole_label = " ".join(
        part for part in (sole, sole_person.label if sole_person is not None else "") if part
    )
    if re.search(r"(?i)女人|女孩|少女|母亲|女性|\b(?:woman|girl|mother|female)\b", sole_label):
        sole_gender = "female"
    elif re.search(r"(?i)男人|男孩|少年|父亲|男性|\b(?:man|boy|father|male)\b", sole_label):
        sole_gender = "male"
    if sole_gender in {"male", "female"}:
        if sole_gender == "female" and _BED_CHILD_ACTION.search(blob):
            return False
        opp_re = _FEMALE_PERSON_REF if sole_gender == "male" else _MALE_PERSON_REF
        for match in opp_re.finditer(blob):
            before = blob[max(0, match.start() - 24) : match.start()]
            if _NEGATED_PERSON_BEFORE.search(before):
                continue
            token = match.group(0)
            if token.endswith(("'s", "’s")):
                after = blob[match.end() :]
                if (
                    not _PERSON_BODY_POSSESSIVE.search(after)
                    and grounding._mention_kind(blob, match.start(), match.end()) != "subject"
                ):
                    continue
            return True
    return False


_FEMALE_PERSON_REF = re.compile(
    r"(?i)\b(?:the|a|an|her|sleeping|young|little|teenage|small)\s+"
    r"(?:(?:young|little|sleeping|teenage|small)\s+)*"
    r"(?:girl|woman|lady|mother|daughter)(?:['’]s)?\b|女孩|少女|女人|母亲"
)
_MALE_PERSON_REF = re.compile(
    r"(?i)\b(?:the|a|an|his|sleeping|young|little|old|elderly)\s+"
    r"(?:(?:young|little|sleeping|old|elderly)\s+)*"
    r"(?:boy|man|gentleman|writer|novelist|father|son)(?:['’]s)?\b|男孩|少年|男人|作家|小说家|父亲"
)
_PERSON_BODY_POSSESSIVE = re.compile(
    r"(?i)^\s*(?:(?:sleeping|small|thin|slight|pale|young|fragile|dim|dark|shadowy|ghostly)\s+)*"
    r"(?:form|silhouette|figure|body|face|eyes?|hands?|head|profile|shoulders?|arms?|legs?|back|"
    r"shadow|posture|frame)\b"
)
_NEGATED_PERSON_BEFORE = re.compile(r"(?i)\b(?:no|without|not|neither)\s+(?:other\s+)?$")


_CAMERA_ONLY_ACTION = re.compile(
    r"(?i)^\s*(?:(?:extreme[_ -])?(?:wide|medium|close(?:-up)?|extreme close-up)"
    r"(?:\s+shot)?\s*;?\s*)+$"
)


def _blank_sign_replacement(match: re.Match[str]) -> str:
    """ "the only sign of" is an idiom, not a signboard."""
    text = match.string
    before = text[max(0, match.start() - 16) : match.start()]
    after = text[match.end() : match.end() + 8]
    if re.search(r"(?i)\bonly\s+$", before) and re.search(r"(?i)^\s+of\b", after):
        return match.group(0)
    if re.search(r"(?i)\b(?:a|any)\s+$", before) and re.search(r"(?i)^\s+of\b", after):
        return match.group(0)
    return _BLANK_SIGN_PHRASE


def _rewrite_unreadable_signs(text: str) -> str:
    """Keep a sign as a blank wooden prop so the image never paints readable words."""
    blob = text or ""
    if not blob:
        return blob
    token = "\x00BLANK_SIGN\x00"
    rewritten = blob.replace(_BLANK_SIGN_PHRASE, token)
    if _SIGN_PHRASE_RE.search(rewritten.replace(token, " ")):
        rewritten = _SIGN_PHRASE_RE.sub(_blank_sign_replacement, rewritten)
    rewritten = rewritten.replace(token, _BLANK_SIGN_PHRASE)
    rewritten = re.sub(
        rf"(?:{re.escape(_BLANK_SIGN_PHRASE)}\s*){{2,}}",
        _BLANK_SIGN_PHRASE + " ",
        rewritten,
    )
    rewritten = re.sub(
        rf"({re.escape(_BLANK_SIGN_PHRASE)})(?=[A-Za-z])",
        r"\1 ",
        rewritten,
    )
    return re.sub(r"\s+", " ", rewritten).strip(" ,;")


def _scrub_scenery_workers(text: str) -> str:
    """Drop background worker/painter motion from an empty-cast scenery action."""
    blob = text or ""
    if not blob:
        return blob
    if not _SCENERY_WORKER_CLAUSE_RE.search(blob):
        return blob
    cleaned = _SCENERY_WORKER_CLAUSE_RE.sub(" ", blob)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*;\s*;+", "; ", cleaned)
    cleaned = cleaned.strip(" ,;")
    return cleaned or "the location stands empty"


_SCENERY_PERSON_ACTION_RE = re.compile(
    r"(?i)(?:^|[;,.]\s*)(?:the\s+)?(?:girl|boy|woman|man|servant|narrator|writer|"
    r"novelist|child|person)\b[^.;]{0,90}\b(?:sits?|sitting|stands?|standing|"
    r"hugg(?:ing|ed)|walks?|walking|looks?|looking|holds?|holding)\b[^.;]*"
)


def _scenery_safe_scene_text(text: str, *, empty_cast: bool) -> str:
    rewritten = _rewrite_unreadable_signs(text)
    if empty_cast:
        rewritten = _scrub_scenery_workers(rewritten)
        rewritten = _SCENERY_PERSON_ACTION_RE.sub(" ", rewritten)
        rewritten = re.sub(r"\s+", " ", rewritten).strip(" ,;:")
        rewritten = _rewrite_unreadable_signs(rewritten)
    return rewritten


def _scenery_review_issues(
    shot: ShotDecision,
    visible: list[VisiblePerson],
    prompt: str,
    inspection: PixelInspection,
    issues: list[str],
) -> list[str]:
    """Empty-cast scenery panels are never rejected for missing background workers."""
    if shot.people:
        return list(issues)
    prompt_blob = (prompt or "").casefold()
    scenery_only = "no people" in prompt_blob or "scenery only" in prompt_blob or not shot.people
    if not scenery_only:
        return list(issues)
    kept: list[str] = []
    worker_complaint = False
    for issue in issues:
        text = issue or ""
        if _MISSING_BACKGROUND_WORK_RE.search(text):
            worker_complaint = True
            continue
        kept.append(text)
    if worker_complaint:
        kept = [issue for issue in kept if not _SCENERY_ACTION_MISMATCH_RE.search(issue or "")]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if not _MISSING_BACKGROUND_WORK_RE.search(defect or "")
        ]
        if not visible:
            inspection.action_matches = True
    return kept


def _preserve_action_clause(cleaned: str, original: str) -> str:
    """Never leave a camera prefix such as ``medium shot;`` as the whole action."""
    text = (cleaned or "").strip()
    source = (original or "").strip()
    if not source:
        return cleaned
    if (
        not text
        or _collapsed_action_prose(text)
        or _CAMERA_ONLY_ACTION.match(text)
        or text.rstrip("; ").casefold()
        in {
            "medium shot",
            "wide shot",
            "close-up shot",
            "close shot",
            "extreme close-up",
            "extreme_close",
        }
    ):
        if _collapsed_action_prose(source):
            return text or source
        prefix = text.rstrip("; ").strip()
        if prefix and original and prefix.casefold() not in original.casefold():
            if _collapsed_action_prose(prefix) or _CAMERA_ONLY_ACTION.match(prefix):
                return f"{prefix}; {original}" if prefix else original
            return original
        return original
    return cleaned


def _child_out_of_frame(blob: str) -> bool:
    text = blob or ""
    if not re.search(
        r"(?i)\b(?:out of frame|off-frame|off frame|offscreen|off-screen|not visible)\b",
        text,
    ):
        return False
    return bool(re.search(r"(?i)\b(?:boy|son|child)(?:'s|’s)?\b|男孩|儿子|孩子", text))


def _drop_out_of_frame_child(state: AgentState, spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    child = _bed_child_bible_name(state)
    dropped = []
    for name in list(shot.people):
        blob = f"{name} {_character_role(state, name)}"
        if name == child or re.search(r"(?i)\b(?:son|boy|child)\b|儿子|男孩", blob):
            dropped.append(name)
    if not dropped:
        return False
    for name in dropped:
        shot.people.pop(name, None)
        if shot.binding is not None:
            shot.binding.subjects = [
                subject for subject in shot.binding.subjects if subject.name != name
            ]
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _girl_marked_off_frame(state: AgentState, name: str, action: str) -> bool:
    """The girl is named only as off-frame, so she must not be restored to the cast."""
    row = bible_row(state, name)
    female = (row.gender if row is not None else "") == "female" or name == (
        grounding._narrator_bible_name(state)
    )
    if not female:
        return False
    return bool(
        re.search(
            r"(?i)\b(?:the\s+)?(?:girl|woman)\b[^.;]{0,24}"
            r"\((?:off-frame|off frame|offscreen|off-screen)\)",
            action or "",
        )
    )


def _drop_out_of_frame_people(state: AgentState, spec: PagePanelSpec) -> bool:
    """Exclude a person whose body or bed is explicitly out of frame."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    blob = _panel_action_blob(spec)
    if not _child_out_of_frame(blob) and not re.search(
        r"(?i)\b(?:out of frame|off-frame|off frame|offscreen|off-screen|not visible)\b",
        blob,
    ):
        return False
    dropped = []
    for name in list(shot.people):
        if (
            grounding.depicted_role(name, blob) == "offscreen"
            or grounding._explicitly_absent(name, blob)
            or _person_labels_absent(state, name, blob)
        ):
            dropped.append(name)
            continue
        if _child_out_of_frame(blob) and (
            name == _bed_child_bible_name(state)
            or re.search(
                r"(?i)\b(?:son|boy|child)\b|儿子|男孩",
                f"{name} {_character_role(state, name)}",
            )
        ):
            dropped.append(name)
            continue
        person = shot.people[name]
        if (
            (person.gender or "") == "female"
            and re.search(
                r"(?i)\b(?:the\s+)?(?:girl|woman)\b[^.;]{0,24}"
                r"\((?:off-frame|off frame|offscreen|off-screen)\)",
                blob,
            )
            and not re.search(
                rf"(?i)\b{re.escape(name)}\b(?![^.;]{{0,24}}\((?:off-frame|off frame)\))",
                blob,
            )
        ):
            dropped.append(name)
    if not dropped:
        return False
    for name in dropped:
        shot.people.pop(name, None)
        if shot.binding is not None:
            shot.binding.subjects = [
                subject for subject in shot.binding.subjects if subject.name != name
            ]
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


_OFF_CAST_DEPICTION = re.compile(
    r"(?i)\b(?:glares?|glaring|stares?|staring|smirks?|smirking|smiles?|smiling|"
    r"looks?|looking|gazes?|gazing|watches?|watching|frowns?|frowning|"
    r"stands?|standing|sits?|sitting|walks?|walking|faces?|eyes?|gaze|"
    r"expression|blush(?:es|ing)?|superiority)\b"
    r"|瞪|盯|嘲|脸|目光|看着"
)


def _off_cast_search_labels(state: AgentState, spec: PagePanelSpec) -> list[str]:
    """Names, aliases, and roles for bible people who are not in the resolved cast."""
    shot = spec.shot_decision
    kept = set((shot.people if shot is not None else spec.resolved_cast) or {})
    index = grounding._name_index(state)
    labels: list[str] = []
    seen: set[str] = set()
    for name, role in _person_texts(state):
        canonical = grounding._canonical_name(name, index) or name
        if canonical in kept or name in kept:
            continue
        for raw in (name, role, *_planned_labels(state, name)):
            token = (raw or "").strip()
            folded = token.casefold()
            if len(token) < 3 or folded in seen:
                continue
            seen.add(folded)
            labels.append(token)
        row = bible_row(state, name)
        if row is not None:
            for raw in (row.role, *(row.aliases or [])):
                token = (raw or "").strip()
                folded = token.casefold()
                if len(token) < 3 or folded in seen:
                    continue
                seen.add(folded)
                labels.append(token)
    return labels


_META_SETTING_DIRECTIVE = re.compile(
    r"(?i)\b(?:dream[- ]vision\s+panel|struck\s+through|crossed\s+out|"
    r"split[- ](?:screen|frame|panel)|multi[- ]panel|inset\s+(?:panel|frame|vignette))\b"
)
_OFF_CAST_DREAM_DEPICTION = re.compile(
    r"(?i)\b(?:dream(?:s|ed|t|ing|like|-vision)?|imagin(?:ed|ing)|wearing|beard|glasses|"
    r"struck\s+through|crossed\s+out)\b|梦见|戴眼镜|白胡子|模样|出现"
)


def _uncast_figure_is_off_cast(state: AgentState, spec: PagePanelSpec, blob: str) -> bool:
    match = _UNCAST_FIGURE.search(blob)
    if not match:
        return False
    token = match.group(0).casefold()
    shot = spec.shot_decision
    kept = (shot.people if shot is not None else spec.resolved_cast) or {}
    kept_blobs = []
    for name, person in kept.items():
        row = bible_row(state, name)
        kept_blobs.append(
            " ".join(
                part
                for part in (
                    name,
                    person.label,
                    person.stage,
                    row.role if row is not None else "",
                    row.identity_line if row is not None else "",
                )
                if part
            ).casefold()
        )
    if "elderly" in token or "old man" in token or "older man" in token or "老年人" in token:
        return not any(
            "elder" in b or "old man" in b or "older man" in b or "老" in b for b in kept_blobs
        )
    if "novelist" in token or "小说家" in token:
        return not any(
            "novelist" in b or "writer" in b or "小说家" in b or "作家" in b for b in kept_blobs
        )
    return True


def _clause_describes_off_cast_person(state: AgentState, spec: PagePanelSpec, clause: str) -> bool:
    """True when a setting clause stages an off-cast person's face, gaze, or action."""
    blob = clause or ""
    if not blob:
        return False
    if _META_SETTING_DIRECTIVE.search(blob):
        return True
    folded = blob.casefold()
    named = any(
        mentions(blob, label) or label.casefold() in folded
        for label in _off_cast_search_labels(state, spec)
    )
    uncast_fig = _uncast_figure_is_off_cast(state, spec, blob)
    if not named and not uncast_fig:
        return False
    return bool(
        _OFF_CAST_DEPICTION.search(blob)
        or _VISIBLE_PERSON_ACTING.search(blob)
        or (uncast_fig and _OFF_CAST_DREAM_DEPICTION.search(blob))
    )


def _strip_off_cast_scene_text(state: AgentState, spec: PagePanelSpec, text: str) -> str:
    """Keep setting as environment, lighting, and atmosphere — never an off-cast person."""
    blob = text or ""
    if not blob.strip():
        return blob
    clauses = [part.strip() for part in re.split(r"(?<=[.;。；])\s*", blob) if part.strip()]
    if not clauses:
        return blob
    kept = [
        clause for clause in clauses if not _clause_describes_off_cast_person(state, spec, clause)
    ]
    return " ".join(kept).strip()


def _strip_off_cast_setting(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop off-cast face/gaze/action clauses from the shot setting."""
    shot = spec.shot_decision
    if shot is None:
        return False
    changed = False
    current = shot.setting or ""
    cleaned = _strip_off_cast_scene_text(state, spec, current)
    if cleaned != current:
        shot.setting = cleaned
        changed = True
    current_ref = spec.setting_ref or ""
    cleaned_ref = _strip_off_cast_scene_text(state, spec, current_ref)
    if cleaned_ref != current_ref:
        spec.setting_ref = cleaned_ref
        changed = True
    return changed


def _strip_uncast_from_action(state: AgentState, spec: PagePanelSpec, text: str) -> str:
    shot = spec.shot_decision
    if shot is None or len(shot.people) != 1 or not (text or "").strip():
        return text
    sole = next(iter(shot.people))
    clauses = [part.strip() for part in re.split(r"(?<=[.;。；])\s*", text) if part.strip()]
    if len(clauses) <= 1:
        if _clause_names_uncast_person(state, spec, sole, text):
            cleaned = _UNCAST_FIGURE.sub(" ", text)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;.")
            return _preserve_action_clause(cleaned, text)
        return text
    kept = [
        clause for clause in clauses if not _clause_names_uncast_person(state, spec, sole, clause)
    ]
    cleaned = _strip_solo_orphaned_two_person_clauses(" ".join(kept).strip())
    return _preserve_action_clause(cleaned, text)


def _strip_uncast_sole_cast_action(state: AgentState, spec: PagePanelSpec) -> bool:
    """A one-person cast must not keep an uncast second face in the shot action."""
    shot = spec.shot_decision
    if shot is None or len(shot.people) != 1:
        return False
    current = shot.action or ""
    cleaned = _strip_uncast_from_action(state, spec, current)
    if cleaned == current:
        return False
    shot.action = cleaned
    return True


def _rename_shot_person(spec: PagePanelSpec, old: str, new: str) -> None:
    shot = spec.shot_decision
    if shot is None or not old or not new or old == new:
        return
    person = shot.people.pop(old, None)
    if person is not None:
        person.label = new
        shot.people[new] = person
    if shot.binding is not None:
        for subject in shot.binding.subjects:
            if subject.name == old:
                subject.name = new
        if shot.binding.narrator == old:
            shot.binding.narrator = new
    spec.characters = [
        (new + raw[len(old) :] if (raw or "").split("@", 1)[0] == old else raw)
        for raw in spec.characters
    ]


def _rebind_letter_narrator(state: AgentState, spec: PagePanelSpec) -> bool:
    """First-person 我 is the narrator, never a classmate standing in for her."""
    shot = spec.shot_decision
    narrator = grounding._narrator_bible_name(state)
    if shot is None or not narrator:
        return False
    if _absent_subject_scenery_panel(spec) or bool(
        _EMPTY_OF_PEOPLE.search(_panel_action_blob(spec))
    ):
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    blob = " ".join(filter(None, (spec.action, shot.action, spec.source_beat, shot.source_beat)))
    timeline = shot.timeline or spec.timeline or ""
    if grounding.classmate_actor(action):
        return False
    planned = [(raw or "").split("@", 1)[0] for raw in spec.characters]
    planned_classmate = any(grounding.classmate_name(name) for name in planned)
    planned_girl = any((name or "").strip() in {"女孩", "少女"} for name in planned)
    classmate_staged = bool(
        grounding.classmate_actor(action)
        or grounding.classmate_actor(blob)
        or "女同学" in blob
        or "classmate" in blob.casefold()
    )
    first_person = bool(grounding._FIRST_PERSON.search(action))
    if not first_person and timeline != "present":
        first_person = bool(grounding._FIRST_PERSON.search(blob))
    if timeline == "present" and not _narrator_depicted_in_action(state, spec, action):
        first_person = False
    two_person = grounding._joint_presence(action)
    if not two_person and timeline != "present":
        two_person = grounding._joint_presence(f"{spec.source_beat or ''} {shot.source_beat or ''}")
    changed = False
    index = grounding._name_index(state)
    for name in list(shot.people):
        canonical = grounding._canonical_name(name, index) or name
        if grounding.classmate_name(name):
            canonical = name
        if canonical != name and canonical not in shot.people:
            _rename_shot_person(spec, name, canonical)
            changed = True
    # Keep a staged classmate distinct from the adult narrator. A plan that
    # listed 女同学 for a first-person narrator beat still rebinds to 我.
    if narrator not in planned and (planned_girl or (planned_classmate and classmate_staged)):
        return changed
    if not first_person and not two_person:
        return changed
    classmates = [name for name in list(shot.people) if grounding.classmate_name(name)]
    if two_person:
        if narrator not in shot.people and narrator in planned:
            shot.people[narrator] = _restored_person(state, spec, shot, narrator)
            if shot.binding is None:
                shot.binding = ShotBinding(subjects=[ActionSubject(name=narrator)])
            elif all(subject.name != narrator for subject in shot.binding.subjects):
                shot.binding.subjects.append(ActionSubject(name=narrator))
            changed = True
        return changed
    if first_person and classmates and narrator not in shot.people and not classmate_staged:
        _rename_shot_person(spec, classmates[0], narrator)
        for extra in classmates[1:]:
            shot.people.pop(extra, None)
        changed = True
    elif first_person and narrator not in shot.people and not classmates:
        placeholders = [
            name
            for name in list(shot.people)
            if _is_uncatalogued_narrator_girl_clone(state, spec, shot, name, narrator)
        ]
        if placeholders:
            _rename_shot_person(spec, placeholders[0], narrator)
            if (
                placeholders[0] in (shot.person_evidence or {})
                and narrator not in shot.person_evidence
            ):
                shot.person_evidence[narrator] = shot.person_evidence.pop(placeholders[0])
            for extra in placeholders[1:]:
                shot.people.pop(extra, None)
            changed = True
        elif narrator in planned or not shot.people:
            shot.people[narrator] = _restored_person(state, spec, shot, narrator)
            changed = True
    if first_person and narrator in shot.people:
        for name in list(shot.people):
            if (
                grounding.classmate_name(name)
                and name != narrator
                and not two_person
                and not classmate_staged
            ):
                shot.people.pop(name, None)
                changed = True
        if shot.binding is not None:
            shot.binding.subjects = [
                subject
                for subject in shot.binding.subjects
                if not grounding.classmate_name(subject.name) or two_person or classmate_staged
            ]
            if all(subject.name != narrator for subject in shot.binding.subjects):
                shot.binding.subjects.insert(0, ActionSubject(name=narrator, reference="narrator"))
            shot.binding.narrator = narrator
    return changed


def _ensure_two_person_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """A two-girl action keeps both the narrator and the classmate."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if not grounding._joint_presence(action):
        return False
    narrator = grounding._narrator_bible_name(state)
    classmate = next(
        (
            name
            for name in [
                *shot.people,
                *[(raw or "").split("@", 1)[0] for raw in spec.characters],
                *[card.name for card in state.characters],
                *state.bible,
            ]
            if grounding.classmate_name(name)
        ),
        "",
    )
    changed = False
    for name in (narrator, classmate):
        if not name or name in shot.people:
            continue
        shot.people[name] = _restored_person(state, spec, shot, name)
        if shot.binding is None:
            shot.binding = ShotBinding(subjects=[ActionSubject(name=name)])
        elif all(subject.name != name for subject in shot.binding.subjects):
            shot.binding.subjects.append(ActionSubject(name=name))
        changed = True
    return changed


def _person_gender(state: AgentState, spec: PagePanelSpec, name: str) -> str:
    shot = spec.shot_decision
    if shot is not None and name in shot.people and shot.people[name].gender:
        return shot.people[name].gender
    row = bible_row(state, name)
    return row.gender if row is not None else ""


def _pronoun_shows_person(state: AgentState, spec: PagePanelSpec, name: str, action: str) -> bool:
    gender = _person_gender(state, spec, name)
    shot = spec.shot_decision
    peers = list(shot.people) if shot is not None else []
    planned = [(raw or "").split("@", 1)[0] for raw in spec.characters]
    others = [
        other
        for other in dict.fromkeys([*peers, *planned])
        if other
        and other != name
        and _person_gender(state, spec, other) == gender
        and grounding.depicted_role(other, action) != "offscreen"
    ]
    if others:
        return False
    if gender == "female" and re.search(r"(?i)\b(?:she|her|herself)\b|她", action):
        return True
    if gender == "male" and re.search(r"(?i)\b(?:he|him|his|himself)\b|他", action):
        return True
    return False


def _shot_person_tag(shot: ShotDecision | None, name: str) -> str:
    """``person A`` / ``person B`` for this name in the current shot order."""
    if shot is None or not name or name not in shot.people:
        return ""
    index = list(shot.people).index(name)
    letter = chr(ord("A") + index) if index < 26 else str(index + 1)
    return f"person {letter}"


def _person_tag_labels(spec: PagePanelSpec | None, name: str) -> list[str]:
    shot = spec.shot_decision if spec is not None else None
    tag = _shot_person_tag(shot, name)
    return [tag] if tag else []


def _person_labels_absent(
    state: AgentState, name: str, action: str, spec: PagePanelSpec | None = None
) -> bool:
    """True when every mention of this person is absent, possessive, or offscreen."""
    blob = action or ""
    if not blob or not name:
        return False
    labels = [name, *_planned_labels(state, name), *_person_tag_labels(spec, name)]
    hits = False
    visible_hit = False
    narrator = grounding._narrator_bible_name(state)
    for label in dict.fromkeys(
        label.strip() for label in labels if label and len(label.strip()) >= 2
    ):
        # Role sentences are descriptions, not drawable names.
        if len(label) > 40 or ";" in label:
            continue
        # The narrator's role text mentions the novelist; that word is not her label.
        if name == narrator and label.casefold() in {"novelist", "author", "writer"}:
            continue
        if label.isascii():
            pattern = re.compile(rf"(?<!\w){re.escape(label)}(?!\w)", re.I)
        else:
            pattern = re.compile(re.escape(label))
        for match in pattern.finditer(blob):
            hits = True
            clause = grounding._local_clause(blob, match.start(), match.end())
            if _ABSENCE_MENTION.search(clause) and not _BODY_PART_HIDDEN.search(clause):
                continue
            if grounding._mention_kind(blob, match.start(), match.end()) != "offscreen":
                visible_hit = True
    return bool(hits and not visible_hit)


def _strip_off_panel_clauses(text: str) -> str:
    """Drop off-panel / 画外 clauses from the image-generation prompt."""
    blob = text or ""
    if not blob:
        return blob
    cleaned = _OFF_PANEL_CLAUSE.sub(" ", blob)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*;\s*;+", "; ", cleaned)
    return cleaned.strip(" ;,")


def _strip_absent_character_mentions(text: str, labels: list[str]) -> str:
    """Remove clauses that only keep a character out of frame."""
    blob = text or ""
    if not blob:
        return blob
    if not (_ABSENCE_MENTION.search(blob) or _OFF_PANEL_CLAUSE.search(blob)):
        return blob
    kept = []
    for clause in re.split(r"(?<=[;；.])\s*", blob):
        piece = clause.strip()
        if not piece:
            continue
        hidden_part = bool(_BODY_PART_HIDDEN.search(piece))
        absent = bool(
            (_ABSENCE_MENTION.search(piece) and not hidden_part) or _OFF_PANEL_CLAUSE.search(piece)
        )
        named = any(_label_in_action(label, piece) for label in labels if label)
        if absent and named:
            remainder = _ABSENCE_MENTION.sub(" ", piece)
            remainder = re.sub(
                r"(?i)\b(?:person\s+[A-Z]|"
                + "|".join(re.escape(label) for label in labels if label)
                + r")\b",
                " ",
                remainder,
            )
            remainder = re.sub(r"\s+", " ", remainder).strip(" ;,。；，、")
            if remainder and not _ABSENCE_MENTION.search(remainder):
                kept.append(remainder)
            continue
        kept.append(piece)
    cleaned = " ".join(kept)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ;,")
    return cleaned or blob


_ORPHAN_SOLO_OTS_RE = re.compile(
    r"(?i)(^|[,;.]\s*)(?:from\s+behind|behind|over)\s+(?:the\s+)+shoulder\s*[,;:]?\s*"
)
_ORPHAN_SOLO_COLLISION_RE = re.compile(
    r"(?i)(?:[,;]\s*)?\b(?:"
    r"their\s+(?:torsos?|bodies|shoulders?|chests?|faces?)\s+"
    r"(?:(?:nearly|almost)\s+)?(?:touch(?:ing)?|brush(?:ing)?|bump(?:ing)?)"
    r"(?:\s+and\s+|\s*[,;]\s*)?"
    r"|(?:their\s+(?:torsos?|bodies|shoulders?|chests?|faces?)\s+"
    r"(?:near-?colliding|colliding|almost\s+colliding|inches\s+apart|pressing)"
    r"|near-?colliding"
    r"|(?:the\s+)+forward\s+stride\s+is\s+broken"
    r")\b[^,;.]*[,;]?)"
)


def _strip_solo_orphaned_two_person_clauses(text: str) -> str:
    """Drop orphaned OTS/collision fragments left after removing a second person."""
    original = text or ""
    if not original:
        return original
    cleaned = _dedupe_doubled_words(original)
    cleaned = _ORPHAN_SOLO_OTS_RE.sub(r"\1", cleaned)
    cleaned = _ORPHAN_SOLO_COLLISION_RE.sub(" ", cleaned)
    cleaned = _dedupe_doubled_words(cleaned)
    if cleaned == original:
        return original
    cleaned = re.sub(r"\s+([,;:.])", r"\1", cleaned)
    cleaned = re.sub(r"([,;])\s*([,;])+", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ;,")
    if (
        cleaned
        and cleaned[0].islower()
        and original[:1].isupper()
        and not cleaned.startswith("person ")
    ):
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _strip_dropped_cast_from_action(text: str, labels: list[str]) -> str:
    """Remove absent mentions and leftover tags for people no longer in the shot."""
    cleaned = _strip_absent_character_mentions(text, labels)
    unique_labels = dict.fromkeys(
        label.strip() for label in labels if label and len(label.strip()) >= 2
    )
    for label in unique_labels:
        if len(label) > 40 or ";" in label:
            continue
        if label.isascii():
            cleaned = re.sub(
                rf"(?i)(?<![\w-])(?:the\s+)?{re.escape(label)}(?:['’]s)\s+",
                "the ",
                cleaned,
            )
            cleaned = re.sub(rf"(?i)(?<![\w-]){re.escape(label)}(?![\w-])", " ", cleaned)
        else:
            cleaned = cleaned.replace(f"{label}的", "")
            cleaned = cleaned.replace(label, " ")
    cleaned = _dedupe_doubled_words(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    return cleaned.strip(" ;,")


def _uncast_person_labels(state: AgentState, spec: PagePanelSpec) -> list[str]:
    shot = spec.shot_decision
    present = set(shot.people) if shot is not None else set()
    labels: list[str] = []
    names = [
        *present,
        *[(raw or "").split("@", 1)[0] for raw in spec.characters],
        *[card.name for card in state.characters],
        *state.bible,
    ]
    for name in dict.fromkeys(name for name in names if name):
        if name in present:
            continue
        labels.extend([name, *_planned_labels(state, name)])
    if shot is not None:
        for index in range(len(shot.people), 26):
            labels.append(f"person {chr(ord('A') + index)}")
    return labels


def _strip_uncast_tags_and_absence(text: str, labels: list[str], shot: ShotDecision | None) -> str:
    """Remove absence clauses and leftover tags; keep staged role nouns."""
    cleaned = _strip_absent_character_mentions(text, labels)
    allowed = set()
    if shot is not None:
        allowed = {f"person {chr(ord('A') + index)}" for index in range(len(shot.people))}
    for index in range(26):
        tag = f"person {chr(ord('A') + index)}"
        if tag in allowed:
            continue
        cleaned = re.sub(rf"(?i)(?<!\w){re.escape(tag)}(?:['’]s)\s+", "the ", cleaned)
        cleaned = re.sub(rf"(?i)(?<!\w){re.escape(tag)}(?!\w)", " ", cleaned)
    unique_labels = dict.fromkeys(
        label.strip() for label in labels if label and len(label.strip()) >= 2
    )
    for label in unique_labels:
        if len(label) > 40 or ";" in label or label.casefold().startswith("person "):
            continue
        if label.isascii():
            cleaned = re.sub(
                rf"(?i)(?<![\w-])(?:the\s+)?{re.escape(label)}(?:['’]s)\s+",
                "the ",
                cleaned,
            )
        else:
            cleaned = cleaned.replace(f"{label}的", "")
    cleaned = _dedupe_doubled_words(cleaned)
    if shot is not None and len(shot.people) == 1:
        cleaned = _strip_solo_orphaned_two_person_clauses(cleaned) or cleaned
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" ;,")


def _strip_shot_absent_and_uncast_text(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop negated mentions and leftover uncast tags from the drawable action."""
    shot = spec.shot_decision
    labels = _uncast_person_labels(state, spec)
    changed = False
    if spec.action:
        cleaned = _strip_uncast_tags_and_absence(spec.action, labels, shot)
        cleaned = _strip_off_panel_clauses(cleaned) or cleaned
        cleaned = _strip_negation_fragments(cleaned) or cleaned
        cleaned = _preserve_action_clause(cleaned, spec.action)
        if cleaned != spec.action:
            spec.action = cleaned
            changed = True
    if shot is not None and shot.action:
        cleaned = _strip_uncast_tags_and_absence(shot.action, labels, shot)
        cleaned = _strip_off_panel_clauses(cleaned) or cleaned
        cleaned = _strip_negation_fragments(cleaned) or cleaned
        cleaned = _preserve_action_clause(cleaned, spec.action or shot.action)
        if cleaned != shot.action:
            shot.action = cleaned
            changed = True
    return changed


def _restore_action_subjects(
    action: str, shot: ShotDecision | None, tags: dict[str, str] | None = None
) -> str:
    """Put person A / person B back when a rewrite dropped the acting subjects."""
    blob = (action or "").strip()
    if not blob or shot is None or not shot.people:
        return action or ""
    names = list(shot.people)
    tag_for = tags or {name: f"person {chr(ord('A') + index)}" for index, name in enumerate(names)}
    clauses = [part.strip() for part in re.split(r"\s*;\s*", blob) if part.strip()]
    if not clauses:
        return blob
    restored = []
    actor_index = 0
    changed = False
    for clause in clauses:
        acting_tag = _PERSON_TAG.search(_POSSESSIVE_PERSON_TAG.sub(" ", clause))
        if _CLAUSE_STARTS_WITH_VERB.search(clause) and not acting_tag and actor_index < len(names):
            tag = tag_for.get(names[actor_index]) or f"person {chr(ord('A') + actor_index)}"
            restored.append(f"{tag} {clause}")
            actor_index += 1
            changed = True
            continue
        if acting_tag:
            actor_index = min(actor_index + 1, len(names))
        restored.append(clause)
    return "; ".join(restored) if changed else blob


def _restore_shot_action_subjects(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep planned person tags, or restore them when the grounded action lost them."""
    shot = spec.shot_decision
    if shot is None:
        return False
    planned = (spec.action or "").strip()
    current = (shot.action or "").strip()
    tags, _neutral = drawing_references(state, shot)
    planned_subjects = set(_PERSON_TAG.findall(planned))
    current_subjects = set(_PERSON_TAG.findall(current))
    if (
        planned
        and planned_subjects - current_subjects
        and (not current_subjects or _CLAUSE_STARTS_WITH_VERB.search(current))
    ):
        shot.action = planned
        return True
    restored = _restore_action_subjects(current or planned, shot, tags)
    if restored and restored != current:
        shot.action = restored
        if not _PERSON_TAG.search(planned) and _CLAUSE_STARTS_WITH_VERB.search(planned):
            spec.action = _restore_action_subjects(planned, shot, tags)
        return True
    return False


def _person_visually_staged(state: AgentState, spec: PagePanelSpec, name: str, action: str) -> bool:
    """True when the drawable action shows this person by name, role, tag, or pronoun."""
    blob = action or ""
    if not blob or not name:
        return False
    if _person_labels_absent(state, name, blob, spec):
        return False
    if grounding._explicitly_absent(name, blob, grounding._name_index(state)):
        return False
    if grounding.depicted_role(name, blob, grounding._name_index(state)) == "offscreen":
        return False
    labels = [name, *_planned_labels(state, name), *_person_tag_labels(spec, name)]
    if any(
        _label_physically_present(label, blob) or _label_in_action(label, blob)
        for label in labels
        if label and len(label.strip()) >= 2 and len(label) <= 40 and ";" not in label
    ):
        # A remaining physical or tagged mention that is not absence/possessive.
        if not _person_labels_absent(state, name, blob, spec):
            return True
    if _function_role_in_action(state, name, blob):
        return True
    if _pronoun_stages_person(state, spec, name, blob):
        return True
    if _planned_pronoun_stages_person(state, spec, name, blob):
        return True
    if _short_alias_in_action(state, name, blob):
        return True
    if _unlisted_actor_stages_person(state, spec, name, blob):
        return True
    if _joint_schoolgirl_staged(state, name, blob):
        return True
    if _girl_noun_stages_person(state, name, blob):
        return True
    if _unique_role_depicted_in_action(state, name, blob):
        return True
    narrator = grounding._narrator_bible_name(state)
    if name == narrator and (
        mentions(blob, narrator)
        or grounding._FIRST_PERSON.search(blob)
        or re.search(
            r"(?i)\b(?:the|a)\s+(?:(?:(?:\d+|thirteen|fourteen|fifteen)[- ]year[- ]old|"
            r"teen(?:age)?|young|adolescent|little|thin|pale|unnamed|unknown)\s+){0,2}"
            r"(?:girl|woman|narrator)\b"
            r"|女孩|姑娘|少女",
            blob,
        )
    ):
        return True
    return False


def _drop_absent_possessive_unmentioned_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop negated, possessive-only, and unmentioned people from sd.people."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    bed_blob = " ".join(
        part for part in (spec.action, shot.action, spec.setting_ref, shot.setting) if part
    )
    bed_child_scene = bool(_BED_CHILD_ACTION.search(bed_blob) or _BED_CHILD_ACTION.search(action))
    # English "child's bed" / "child's small clenched hand" stages a child who is
    # already planned in this shot, but never invents one (a background child's
    # bed alone is not a depicted child).
    planned_bed_child_scene = bed_child_scene or bool(_EN_CHILD_POSSESSIVE_STAGE.search(bed_blob))
    dropped: list[str] = []
    staged = [
        name
        for name in shot.people
        if not _background_cast_label(name)
        and (
            _person_visually_staged(state, spec, name, action)
            or (planned_bed_child_scene and bool(re.search(r"儿子|男孩|child|boy|son", name, re.I)))
        )
    ]
    bed_child_bible = _bed_child_bible_name(state)
    for name in list(shot.people):
        if _background_cast_label(name):
            continue
        absent = (
            _person_labels_absent(state, name, action, spec)
            or grounding._explicitly_absent(name, action, grounding._name_index(state))
            or grounding.depicted_role(name, action, grounding._name_index(state)) == "offscreen"
        )
        unmentioned = bool(staged) and name not in staged
        bed_child = planned_bed_child_scene and (
            name == bed_child_bible or bool(re.search(r"儿子|男孩|child|boy|son", name, re.I))
        )
        if bed_child:
            continue
        narrator = grounding._narrator_bible_name(state)
        planned_names = {(raw or "").split("@", 1)[0].strip() for raw in spec.characters}
        if (
            name == narrator
            and name in planned_names
            and bed_child_bible
            and bed_child_bible in shot.people
            and bed_child_scene
        ):
            # The planned bereaved mother stays beside her dead child in bed.
            continue
        if (
            name == narrator
            and name in planned_names
            and bed_child_scene
            and any(re.search(r"儿子|男孩|child|boy|son", other, re.I) for other in shot.people)
        ):
            # Synthetic bed child ("boy") co-cast with the planned bereaved mother.
            continue
        if absent or unmentioned:
            dropped.append(name)
    if not dropped:
        return False
    remaining = [name for name in shot.people if name not in dropped]
    if not remaining and staged:
        return False
    if not remaining:
        return False
    labels = []
    for name in dropped:
        labels.extend([name, *_planned_labels(state, name), *_person_tag_labels(spec, name)])
        _drop_shot_person(spec, name)
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    shot.action = _strip_dropped_cast_from_action(shot.action or spec.action, labels) or shot.action
    spec.action = _strip_dropped_cast_from_action(spec.action, labels) or spec.action
    shot.action = _strip_off_panel_clauses(shot.action) or shot.action
    spec.action = _strip_off_panel_clauses(spec.action) or spec.action
    return True


def _strip_shot_off_panel_text(spec: PagePanelSpec) -> bool:
    """Always strip off-panel clauses from the drawable action."""
    shot = spec.shot_decision
    changed = False
    if spec.action:
        cleaned = _strip_off_panel_clauses(spec.action)
        if cleaned != spec.action:
            spec.action = cleaned
            changed = True
    if shot is not None and shot.action:
        cleaned = _strip_off_panel_clauses(shot.action)
        if cleaned != shot.action:
            shot.action = cleaned
            changed = True
    return changed


def _name_shown_in_action(state: AgentState, spec: PagePanelSpec, name: str, action: str) -> bool:
    if (
        grounding.depicted_role(name, action) == "offscreen"
        or grounding._explicitly_absent(name, action)
        or _person_labels_absent(state, name, action, spec=spec)
    ):
        return False
    if grounding.depicted_role(name, action) == "subject" or mentions(action, name):
        return True
    person_tag = _shot_person_tag(spec.shot_decision, name)
    if person_tag and _label_in_action(person_tag, action):
        return True
    if grounding._joint_presence(action) and (
        grounding.classmate_name(name)
        or name == grounding._narrator_bible_name(state)
        or "女孩" in name
        or "陌生女人" in name
    ):
        return True
    shot = spec.shot_decision
    if shot is not None and name in (shot.person_evidence or {}):
        planned = [(raw or "").split("@", 1)[0] for raw in spec.characters if raw]
        if name in planned or grounding.classmate_name(name):
            return True
    if any(_label_in_action(label, action) for label in _planned_labels(state, name)):
        return grounding.depicted_role(name, action) != "offscreen"
    if _function_role_in_action(state, name, action):
        return True
    role = _character_role(state, name)
    _role_stopwords = {
        "the",
        "and",
        "for",
        "with",
        "from",
        "her",
        "his",
        "who",
        "that",
        "this",
        "not",
        "but",
        "are",
        "was",
        "has",
        "have",
        "into",
        "onto",
        "over",
        "under",
        "narrator",
        "protagonist",
        "character",
        "unknown",
        "unnamed",
    }
    if role and any(
        _label_in_action(token, action)
        for token in re.findall(r"[A-Za-z]{3,}|[\u3400-\u9fff]{2,}", role)
        if token.casefold() not in _role_stopwords
    ):
        return True
    shot = spec.shot_decision
    planned = [(raw or "").split("@", 1)[0] for raw in spec.characters if raw]
    known = []
    for other in dict.fromkeys([*(shot.people if shot is not None else {}), *planned]):
        known.extend(_planned_labels(state, other))
    actors = [
        match.group(1)
        for match in _LATIN_ACTOR.finditer(action)
        if not any(_label_in_action(label, match.group(1)) for label in known)
    ]
    unnamed_planned = [
        other
        for other in planned
        if other
        and not any(_label_in_action(label, action) for label in _planned_labels(state, other))
        and not _function_role_in_action(state, other, action)
    ]
    if name in unnamed_planned and len(set(actors)) == 1 and unnamed_planned == [name]:
        return True
    narrator = grounding._narrator_bible_name(state)
    if name == narrator and re.search(
        r"(?i)\b(?:the|a)\s+(?:thin\s+)?(?:girl|daughter)\b|\bthin daughter\b|"
        r"\b(?:she|her|herself)\b|女孩|姑娘|女儿|她",
        action,
    ):
        return not grounding.classmate_actor(action)
    if _generic_actor_shows_person(state, spec, name, action):
        return True
    return _pronoun_shows_person(state, spec, name, action)


def _generic_actor_shows_person(
    state: AgentState, spec: PagePanelSpec, name: str, action: str
) -> bool:
    """A listed boy, girl, or child stays when the action stages that role."""
    shot = spec.shot_decision
    person = shot.people.get(name) if shot is not None else None
    stage = (person.stage if person is not None else "") or ""
    gender = _person_gender(state, spec, name)
    role = _character_role(state, name)
    child_like = stage in {"child", "teen"} or bool(
        re.search(r"(?i)\b(?:son|daughter|child|boy|girl)\b|儿子|女儿|孩子", f"{name} {role}")
    )
    if (
        child_like
        and gender != "female"
        and re.search(r"(?i)\b(?:boy|son|child)\b|男孩|儿子|孩子", action)
    ):
        others = [
            other
            for other in (shot.people if shot is not None else {})
            if other != name
            and (
                ((shot.people[other].stage or "") in {"child", "teen"})
                or re.search(
                    r"(?i)\b(?:son|child|boy)\b|儿子|孩子",
                    f"{other} {_character_role(state, other)}",
                )
            )
        ]
        return not others
    if (
        child_like
        and gender != "male"
        and re.search(r"(?i)\b(?:girl|daughter)\b|女孩|女儿|姑娘", action)
    ):
        others = [
            other
            for other in (shot.people if shot is not None else {})
            if other != name and _person_gender(state, spec, other) == "female"
        ]
        return not others
    return False


def _narrator_depicted_in_action(state: AgentState, spec: PagePanelSpec, action: str) -> bool:
    """True when this panel's visible action actually stages the narrator."""
    narrator = grounding._narrator_bible_name(state)
    if not narrator or grounding.classmate_actor(action):
        return False
    shot = spec.shot_decision
    girl = _unique_girl_bible_name(state)
    has_distinct_young_female = bool(
        shot is not None
        and any(
            other != narrator
            and _person_gender(state, spec, other) == "female"
            and ((person.stage or "") in {"child", "teen"} or other == girl)
            for other, person in shot.people.items()
        )
    )
    if has_distinct_young_female or (
        girl and girl != narrator and _GIRL_ACTION_RE.search(action or "")
    ):
        if mentions(action, narrator):
            return True
        return bool(_ADULT_WOMAN_ACTION_RE.search(action or ""))
    if mentions(action, narrator) or _name_shown_in_action(state, spec, narrator, action):
        return True
    if grounding._FIRST_PERSON.search(action or ""):
        return True
    return bool(
        re.search(
            r"(?i)\b(?:the|a)\s+(?:teenage\s+)?(?:girl|woman|narrator)\b|女孩|姑娘|少女",
            action or "",
        )
    )


def _planned_panel_names(state: AgentState, spec: PagePanelSpec) -> set[str]:
    index = grounding._name_index(state)
    names: set[str] = set()
    for raw in spec.characters or []:
        base = (raw or "").split("@", 1)[0]
        if not base:
            continue
        names.add(base)
        canonical = grounding._canonical_name(base, index)
        if canonical:
            names.add(canonical)
    return names


def _past_flashback_person(
    state: AgentState, name: str, person: PanelPerson, timeline: str
) -> bool:
    """A youth flashback identity does not belong in a present-timeline mail scene."""
    if timeline != "present":
        return False
    if (person.timeline or "") == "past":
        return True
    narrator = grounding._narrator_bible_name(state)
    youth = (person.stage or "") in {"child", "teen"} or bool(
        re.search(r"十三岁|@teen|\bteen\b", name or "", re.I)
    )
    return bool(youth and (name == narrator or "十三岁" in (name or "") or name.endswith("@teen")))


_ACTION_ROLE_SLOT = re.compile(
    r"(?i)\b(?:novelists?|authors?|navigators?|flyers?|divers?|butlers?|servants?|"
    r"maids?|schoolgirls?|schoolboys?|girls?|boys?|women|woman|men|man|friends?|"
    r"mothers?|fathers?|widows?|children|child)\b"
    r"|小说家|管家|仆人|领航员|飞行者|女孩|男孩|同学"
)


def _action_role_slots(action: str) -> int:
    """Count people the drawable action stages by role noun."""
    text = action or ""
    roles = _ACTION_ROLE_SLOT.findall(text)
    if re.search(r"(?i)\b(?:two|both)\b", text) and roles:
        return max(len(roles), 2)
    if roles:
        return len(roles)
    if re.search(r"(?i)\b(?:he|she|they|his|her|himself|herself)\b", text):
        return 1
    return 0


def _prune_context_cast_pollution(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop people pulled from surrounding context who are not in this panel."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    planned = _planned_panel_names(state, spec)
    timeline = shot.timeline or spec.timeline or ""
    index = grounding._name_index(state)
    narrator = grounding._narrator_bible_name(state)
    joint = grounding._joint_presence(action)
    slot_action = shot.action or spec.action or ""
    staged_fit = _action_role_slots(slot_action) >= len(shot.people) > 0 or (
        grounding._joint_presence(slot_action) and len(shot.people) >= 2
    )
    solo_alone = bool(
        re.search(r"(?i)\balone\b|\bby\s+(?:her|him)self\b|独自|一个人|孤零零", slot_action)
    )
    source_blob = f"{spec.source_beat or ''} {shot.source_beat or ''}"
    parent_absent_in_source = bool(
        re.search(
            r"(?i)(?:我妈|母亲|妈妈)(?:不在家|外出|刚躺下睡着|睡着了|已经睡着)"
            r"|\bmother\s+(?:is|was)\s+(?:not\s+home|away|out|asleep)\b",
            source_blob,
        )
    )
    visibility = {}
    for name in shot.people:
        canonical = grounding._canonical_name(name, index) or name
        visibility[name] = (
            _name_shown_in_action(state, spec, canonical, action)
            or mentions(action, canonical)
            or mentions(action, name)
            or _function_role_in_action(state, canonical, action)
            or any(_label_in_action(label, action) for label in _planned_labels(state, canonical))
            or (canonical == narrator and _narrator_depicted_in_action(state, spec, action))
        )
    any_visible = any(visibility.values())
    dropped = []
    for name, person in list(shot.people.items()):
        canonical = grounding._canonical_name(name, index) or name
        visible = visibility[name]
        in_plan = name in planned or canonical in planned
        joint_member = joint and (
            canonical == narrator
            or name == narrator
            or grounding.classmate_name(canonical)
            or grounding.classmate_name(name)
        )
        if _past_flashback_person(state, name, person, timeline) and not visible:
            dropped.append(name)
            continue
        if _grounded_evidence_keeps(state, spec, name) or _grounded_evidence_keeps(
            state, spec, canonical
        ):
            continue
        bed_blob = " ".join(
            part
            for part in (
                action,
                spec.setting_ref,
                shot.setting,
            )
            if part
        )
        if _BED_CHILD_ACTION.search(bed_blob) and (
            canonical == _bed_child_bible_name(state)
            or bool(re.search(r"儿子|男孩|child|boy|son", f"{name} {canonical}", re.I))
        ):
            continue
        if (
            len(shot.people) >= 2
            and any_visible
            and not visible
            and not joint_member
            and (
                solo_alone
                or (_parent_role_name(state, canonical) and parent_absent_in_source)
                or (_parent_role_name(state, canonical) and not _BED_CHILD_ACTION.search(bed_blob))
            )
        ):
            dropped.append(name)
            continue
        if planned and not in_plan and not visible and not joint_member and not staged_fit:
            dropped.append(name)
    if not dropped or len(dropped) >= len(shot.people):
        return False
    dropped_set = set(dropped)
    dropped_canon = {grounding._canonical_name(n, index) or n for n in dropped}
    for name in dropped:
        shot.people.pop(name, None)
        if shot.binding is not None:
            shot.binding.subjects = [
                subject for subject in shot.binding.subjects if subject.name != name
            ]
    spec.characters = [
        raw
        for raw in spec.characters
        if (raw or "").split("@", 1)[0].strip() not in dropped_set
        and (grounding._canonical_name((raw or "").split("@", 1)[0].strip(), index) or "")
        not in dropped_canon
    ]
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _person_visible_in_panel(state: AgentState, spec: PagePanelSpec, name: str) -> bool:
    shot = spec.shot_decision
    action = " ".join(filter(None, (spec.action, shot.action if shot else "", spec.shot)))
    if name == grounding._narrator_bible_name(state) and _narrator_depicted_in_action(
        state, spec, action
    ):
        return True
    if (
        grounding.depicted_role(name, action) == "offscreen"
        or grounding._explicitly_absent(name, action)
        or _person_labels_absent(state, name, action)
    ):
        return False
    if mentions(action, name) or grounding.depicted_role(name, action) == "subject":
        return True
    if any(_label_in_action(label, action) for label in _planned_labels(state, name)):
        return True
    if _function_role_in_action(state, name, action):
        return True
    if _name_shown_in_action(state, spec, name, action):
        return True
    planned = [(raw or "").split("@", 1)[0] for raw in spec.characters]
    narrator = grounding._narrator_bible_name(state)
    timeline = (shot.timeline if shot is not None else "") or spec.timeline or ""
    if name == narrator and grounding._FIRST_PERSON.search(action):
        return not grounding.classmate_actor(action)
    if (
        name == narrator
        and timeline != "present"
        and grounding._FIRST_PERSON.search(
            f"{spec.source_beat or ''} {(shot.source_beat if shot else '')}"
        )
    ):
        return not grounding.classmate_actor(action)
    if name in planned or any(
        bible_row(state, item) is not None and bible_row(state, item) is bible_row(state, name)
        for item in planned
    ):
        source = f"{spec.source_beat or ''} {(shot.source_beat if shot else '')}"
        if (
            _REPORTED_SPEECH.search(source)
            and mentions(source, name)
            and not mentions(action, name)
            and not _name_shown_in_action(state, spec, name, action)
        ):
            return False
        return grounding.depicted_role(name, action) != "offscreen"
    return False


def _prune_unseen_panel_people(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop people only mentioned in reported speech, and undescribed extras."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    dropped = []
    action = f"{spec.action or ''} {shot.action or ''}"
    source = f"{spec.source_beat or ''} {shot.source_beat or ''}"
    generic_extra = {"客人", "仆人", "guest", "visitor", "extra", "guests"}
    planned = [(raw or "").split("@", 1)[0] for raw in spec.characters]
    shown = {name: _name_shown_in_action(state, spec, name, action) for name in list(shot.people)}
    others_shown = any(shown.values())
    for name in list(shot.people):
        visible = _person_visible_in_panel(state, spec, name)
        reported_only = bool(
            _REPORTED_SPEECH.search(source)
            and (mentions(source, name) or name in source)
            and not mentions(action, name)
            and name.casefold() not in action.casefold()
            and not shown.get(name)
        )
        offscreen = grounding.depicted_role(
            name, action
        ) == "offscreen" or grounding._explicitly_absent(name, action)
        listed_extra = (
            others_shown
            and not shown.get(name)
            and (
                name in planned
                or any(
                    bible_row(state, item) is not None
                    and bible_row(state, item) is bible_row(state, name)
                    for item in planned
                )
            )
        )
        narrator_name = grounding._narrator_bible_name(state)
        is_narrator = bool(narrator_name and name == narrator_name)
        person_obj = shot.people.get(name)
        has_distinct_young_female = bool(
            is_narrator
            and (person_obj is None or (person_obj.stage or "") not in {"child", "teen"})
            and any(
                other != name
                and _person_gender(state, spec, other) == "female"
                and (
                    (other_person.stage or "") in {"child", "teen"}
                    or other == _unique_girl_bible_name(state)
                )
                for other, other_person in shot.people.items()
            )
        )
        if has_distinct_young_female and not _narrator_depicted_in_action(state, spec, action):
            dropped.append(name)
            continue
        planned_narrator = is_narrator and name in planned
        if planned_narrator and _narrator_depicted_in_action(state, spec, action):
            continue
        if (
            name in planned
            and _deathbed_action_panel(spec, shot)
            and (is_narrator or narrator_variant_name(name) or _mother_clone_name(state, name))
        ):
            continue
        if _grounded_evidence_keeps(state, spec, name):
            continue
        if reported_only or offscreen or listed_extra or (not visible and name in generic_extra):
            dropped.append(name)
            continue
        if visible:
            continue
    if dropped:
        dropped_set = set(dropped)
        index = grounding._name_index(state)
        for name in dropped:
            shot.people.pop(name, None)
            if shot.binding is not None:
                shot.binding.subjects = [
                    subject for subject in shot.binding.subjects if subject.name != name
                ]
        spec.characters = [
            raw
            for raw in spec.characters
            if (
                (raw or "").split("@", 1)[0].strip() not in dropped_set
                and (grounding._canonical_name((raw or "").split("@", 1)[0].strip(), index) or "")
                not in dropped_set
            )
        ]
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        shot.action = _strip_offscreen_action(shot.action or spec.action, dropped, state)
        spec.action = _strip_offscreen_action(spec.action, dropped, state) or spec.action
    cast_names = set(shot.people)
    ots_changed = False
    for attr_obj, attr_name in ((shot, "action"), (spec, "action")):
        current_act = getattr(attr_obj, attr_name) or ""
        cleaned_act = _strip_uncast_ots_framing(current_act, cast_names, state)
        if cleaned_act and cleaned_act != current_act:
            setattr(attr_obj, attr_name, cleaned_act)
            ots_changed = True
    if ots_changed and len(cast_names) == 1 and spec.shot:
        shot_tokens = [
            tok.strip()
            for tok in re.split(r"[,;]+", spec.shot)
            if tok.strip() and tok.strip().casefold() != "over_shoulder"
        ]
        if shot_tokens:
            spec.shot = ", ".join(shot_tokens)
    return bool(dropped or ots_changed)


_UNCAST_OTS_EN_RE = re.compile(
    r"(?i)(^|[,;，；.]\s*)(?:over|(?:from\s+)?behind)\s+(?:the\s+)?([^,;，；.\n]{1,32}?)(?:'s|’s)\s+shoulder\s*[,;，；:]?\s*"
)
_UNCAST_OTS_ZH_RE = re.compile(
    r"(^|[，。；,;]\s*)(?:越过|从)\s*([^，。；,;\n]{1,20}?)的肩(?:膀|头|后)\s*[，,、;；]?\s*"
)


def _strip_uncast_ots_framing(action: str, cast_names: set[str], state: AgentState) -> str:
    """Drop over-the-shoulder framing naming a known character absent from the panel cast."""
    text = action or ""
    if not text or not cast_names:
        return text
    cast_row_ids = {id(row) for name in cast_names if (row := bible_row(state, name)) is not None}
    cast_folded = {name.casefold() for name in cast_names}
    for name in cast_names:
        for label in _planned_labels(state, name):
            if label:
                cast_folded.add(label.casefold())

    def _is_uncast_known_person(raw_name: str) -> bool:
        candidate = raw_name.split("@", 1)[0].strip()
        if not candidate or candidate.casefold() in cast_folded:
            return False
        row = bible_row(state, candidate)
        if row is not None:
            return id(row) not in cast_row_ids and row.name.casefold() not in cast_folded
        for card in state.characters:
            names = [card.name, *(card.aliases or [])]
            if any(n and n.casefold() == candidate.casefold() for n in names):
                return card.name.casefold() not in cast_folded
        return False

    stripped = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal stripped
        if _is_uncast_known_person(match.group(2)):
            stripped = True
            return match.group(1) or ""
        return match.group(0)

    updated = _UNCAST_OTS_EN_RE.sub(_replace, text)
    updated = _UNCAST_OTS_ZH_RE.sub(_replace, updated)
    if not stripped:
        if len(cast_names) == 1:
            solo = _strip_solo_orphaned_two_person_clauses(text)
            if solo and solo != text:
                return solo
        return text
    if len(cast_names) == 1:
        updated = re.sub(r"(?i)\s+between\s+them\b", "", updated)
        updated = _strip_solo_orphaned_two_person_clauses(updated) or updated
    updated = re.sub(r"\s+", " ", updated).strip(" ,;，；")
    if updated and updated[0].islower():
        updated = updated[0].upper() + updated[1:]
    return updated or text


_THROUGH_PEEPHOLE_POV_RE = re.compile(
    r"(?i)\b(?:view|seen|looking)\s+through\s+(?:a|the)\s+(?:small\s+)?(?:round\s+)?(?:brass\s+)?peephole\b"
)
_PEEPHOLE_EYE_APERTURE_RE = re.compile(
    r"(?i)\b(?:eye|eyes|eyebrow|brow)\b.{0,48}\b(?:aperture|peephole|edge|rim)\b"
)


def _normalize_solo_peephole_pov(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep a solo-watcher peephole panel on the watcher's side instead of mixing two viewpoints."""
    shot = spec.shot_decision
    if shot is None or len(shot.people) != 1:
        return False
    action = shot.action or spec.action or ""
    if not action or not re.search(r"(?i)\bpeephole\b|窥视孔", action):
        return False
    if action_supporting_figures(action, spec.action or ""):
        return False
    mixed_pov = bool(
        _THROUGH_PEEPHOLE_POV_RE.search(action) or _PEEPHOLE_EYE_APERTURE_RE.search(action)
    )
    if not mixed_pov:
        return False
    lone_name, person = next(iter(shot.people.items()))
    narrator = grounding._narrator_bible_name(state)
    is_watcher = bool(
        (narrator and lone_name == narrator) or _PEEPHOLE_EYE_APERTURE_RE.search(action)
    )
    if not is_watcher:
        return False
    if person.gender == "female" and person.stage in {"teen", "child"}:
        age_label = "thirteen-year-old girl" if person.age == 13 else "young girl"
        watcher_ref = f"The {age_label}"
        pronoun = "she"
    elif person.gender == "male" and person.stage in {"teen", "child"}:
        watcher_ref = "The young boy"
        pronoun = "he"
    else:
        watcher_ref = person.label or lone_name
        pronoun = (
            "she" if person.gender == "female" else "he" if person.gender == "male" else "they"
        )
    rewritten = (
        f"{watcher_ref} leans close to the closed wooden door, peering intently through "
        f"the small round brass peephole; only {pronoun} is visible on this side of the door, "
        "with no other person in the frame."
    )
    if shot.action == rewritten and spec.action == rewritten:
        return False
    shot.action = rewritten
    spec.action = rewritten
    return True


_INVISIBLE_CUE = (
    r"(?:invisible|unseen|off[- ]camera|off[- ]screen|offscreen|"
    r"hidden out of frame|out of frame)"
)


def _person_reference_labels(state: AgentState, name: str) -> list[str]:
    labels = [name]
    row = bible_row(state, name)
    if row is not None:
        labels.append(row.name)
        labels.extend(row.aliases or [])
    labels.extend(_planned_labels(state, name))
    out: list[str] = []
    for label in labels:
        text = (label or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _mention_is_invisible(label: str, action: str) -> bool:
    esc = re.escape(label)
    blob = action or ""
    patterns = (
        rf"(?i)\b{esc}(?:@(?:child|teen|adult|elder|\d+))?(?:['’]s)\s+{_INVISIBLE_CUE}\s+"
        rf"(?:position|place|vantage|spot|viewpoint)\b",
        rf"(?i)\b(?:unseen|invisible|off[- ]camera)\s+{esc}\b",
        rf"(?i)\b{esc}(?:@(?:child|teen|adult|elder|\d+))?\b[^.;]{{0,48}}"
        rf"\b(?:is|are|was|were|remains?)?\s*{_INVISIBLE_CUE}\b",
    )
    return any(re.search(pattern, blob) for pattern in patterns)


def _drop_explicitly_invisible_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a cast member the action marks invisible, unseen, or off-camera."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    changed = False
    if action:
        for name in list(shot.people):
            labels = _person_reference_labels(state, name)
            if not any(_mention_is_invisible(label, action) for label in labels):
                continue
            # Keep the person if another clause visibly stages them.
            visible_clause = False
            for clause in re.split(r"[;；]", action):
                if any(_mention_is_invisible(label, clause) for label in labels):
                    continue
                if any(re.search(rf"(?i)\b{re.escape(label)}\b", clause) for label in labels):
                    if re.search(
                        r"(?i)\b(?:stands?|standing|sits?|sitting|looks?|looking|"
                        r"holds?|holding|walks?|walking|faces?|facing)\b",
                        clause,
                    ):
                        visible_clause = True
            if visible_clause:
                continue
            shot.people.pop(name, None)
            if shot.binding is not None:
                shot.binding.subjects = [
                    subject for subject in shot.binding.subjects if subject.name != name
                ]
            changed = True
        if changed:
            spec.resolved_cast = {
                key: value.model_copy(deep=True) for key, value in shot.people.items()
            }
            spec.characters = [
                raw
                for raw in spec.characters
                if (raw or "").split("@", 1)[0] in shot.people
                or grounding._canonical_name(
                    (raw or "").split("@", 1)[0], grounding._name_index(state)
                )
                in shot.people
            ]
    for attr_obj, attr_name in ((shot, "action"), (spec, "action")):
        current = getattr(attr_obj, attr_name) or ""
        cleaned = _strip_stage_tags(current)
        cleaned = re.sub(
            rf"(?i)\b(?:(?-i:[A-Z][\w'.-]*(?:\s+(?-i:[A-Z])[\w'.-]*){0, 3})(?:['’]s)\s+)?"
            rf"{_INVISIBLE_CUE}\s+(?:position|place|vantage|spot|viewpoint)\b",
            "a point outside the frame",
            cleaned,
        )
        cleaned = re.sub(
            r"\b(?-i:[A-Z][\w'.-]*(?:\s+[A-Z][\w'.-]*){0,3})(?:['’]s)\s+a point outside the frame",
            "a point outside the frame",
            cleaned,
        )
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;")
        if cleaned != current:
            setattr(attr_obj, attr_name, cleaned)
            changed = True
    return changed


def _strip_offscreen_action(action: str, dropped: list[str], state: AgentState) -> str:
    """Remove absence clauses so the prompt never lists a person it also hides."""
    text = action or ""
    if not text:
        return text
    labels = []
    for name in dropped:
        labels.append(name)
        labels.extend(_planned_labels(state, name))
    kept = []
    for clause in re.split(r"(?<=[,;，；])\s*", text):
        piece = clause.strip()
        if not piece:
            continue
        absent = bool(
            re.search(
                r"(?i)\b(?:is not yet visible|not yet visible|has not yet appeared|"
                r"yet to appear|not yet arrived|still unseen|is not visible|not visible|"
                r"remains off-panel|off-panel|offscreen|not in frame|out of frame)\b",
                piece,
            )
        )
        named = any(_label_in_action(label, piece) for label in labels if label)
        if absent and (named or not kept):
            remainder = re.sub(
                r"(?i)^(?:.*?\b(?:is not yet visible|not yet visible|has not yet appeared|"
                r"yet to appear|not yet arrived|still unseen|is not visible|not visible|"
                r"remains off-panel|off-panel|offscreen|not in frame|out of frame)\b[,:]?\s*)",
                "",
                piece,
            ).strip(" ,;")
            if remainder and not re.search(
                r"(?i)\b(?:is not yet visible|not yet visible|has not yet appeared|"
                r"yet to appear|not yet arrived|still unseen|is not visible|not visible|"
                r"remains off-panel|off-panel)\b",
                remainder,
            ):
                kept.append(remainder)
            continue
        kept.append(piece)
    cleaned = " ".join(kept)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;")
    return cleaned or text


_ELDER_LOOK = re.compile(
    r"(?i)\b(?:elderly|elder|butler|"
    r"white[- ]gray hair|gray[- ]white hair|grey[- ]white hair|"
    r"in (?:his|her) (?:60s|70s|80s)|60s[-–]70s|70s[-–]80s)\b"
    r"|(?<!year-)(?<!years-)(?<!year )(?<!years )\bold\b"
    r"|年长|苍老|花白|灰白|白发|六十|七十|管家|老约翰"
)
_TEEN_FACE_LOOK = re.compile(
    r"(?i)teen facial proportions|child facial proportions|round cheeks, no age lines"
)


def _own_elder_identity(state: AgentState, name: str) -> bool:
    """True when this person's own name, role, or bible lock is elderly."""
    row = bible_row(state, name)
    look = " ".join(
        filter(
            None,
            (
                name,
                row.role if row is not None else "",
                row.face_lock if row is not None else "",
                row.hair_lock if row is not None else "",
                row.name if row is not None else "",
            ),
        )
    )
    return bool(_ELDER_LOOK.search(look) or re.search(r"(?i)\bgr[ae]y hair\b|灰白|花白", look))


def _elder_role_identity(state: AgentState, name: str) -> bool:
    """Elderly by name or role, not by a face lock that can belong to a teen."""
    row = bible_row(state, name)
    look = " ".join(
        filter(
            None,
            (name, row.role if row is not None else "", row.name if row is not None else ""),
        )
    )
    return bool(_ELDER_LOOK.search(look))


def _align_elder_look_stage(state: AgentState, shot: ShotDecision) -> bool:
    """An elderly, butler, or grey-haired look is elder, never child or adult."""
    changed = False
    for name, person in shot.people.items():
        stage = (person.stage or "").strip().casefold()
        if stage == "adult":
            continue
        if (stage in _YOUNG_GROUNDED_STAGES and stage not in {"child", "teen"}) or (
            stage in {"child", "teen"} and not _elder_role_identity(state, name)
        ):
            continue
        if grounding.adult_stage_locked(state, name, person) and not _own_elder_identity(
            state, name
        ):
            continue
        row = bible_row(state, name)
        look = " ".join(
            filter(
                None,
                (
                    person.face,
                    person.hair,
                    person.label,
                    name,
                    row.role if row is not None else "",
                    row.face_lock if row is not None else "",
                    row.name if row is not None else "",
                ),
            )
        )
        elder = bool(
            re.search(
                r"(?i)\b(?:elderly|elder|butler|"
                r"white[- ]gray hair|gray[- ]white hair|grey[- ]white hair|"
                r"in (?:his|her) (?:60s|70s|80s)|60s[-–]70s|70s[-–]80s)\b"
                r"|(?<!year-)(?<!years-)(?<!year )(?<!years )\bold\b"
                r"|年长|苍老|花白|灰白|白发|六十|七十|管家|老约翰",
                look,
            )
        )
        grey_hair = bool(re.search(r"(?i)\bgr[ae]y hair\b|灰白|花白", look))
        if not elder and not (grey_hair and person.stage in {"child", "teen"}):
            continue
        if person.stage != "elder":
            person.stage = "elder"
            changed = True
        if person.age is not None and stage_for_grounded_age(person.age) != "elder":
            person.age = None
            changed = True
    return changed


def _restore_adult_locked_looks(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """Drop a co-present elder or teen look that bled onto an adult."""
    changed = False
    for name, person in shot.people.items():
        if not grounding.adult_stage_locked(state, name, person, spec):
            continue
        if _own_elder_identity(state, name):
            continue
        row = bible_row(state, name)
        if person.stage != "adult":
            person.stage = "adult"
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
            "child",
            "teen",
        }:
            person.age = None
            changed = True
        face = person.face or ""
        hair = person.hair or ""
        if face and (
            _ELDER_LOOK.search(face) or _TEEN_FACE_LOOK.search(face) or _YOUNG_LOOK.search(face)
        ):
            replacement = _adult_face_cues(state, name)
            person.face = replacement
            changed = True
        if hair and (
            _ELDER_LOOK.search(hair) or re.search(r"(?i)\bgr[ae]y[- ]white hair\b|灰白|花白", hair)
        ):
            person.hair = (row.hair_lock if row is not None else "") or ""
            changed = True
    return changed


_EXPLICIT_TEEN_ACTION = re.compile(
    r"(?i)\b(?:teen(?:age)?\s+girl|teenage\s+girl|schoolgirl|young\s+girl|teen\s+girl)\b"
    r"|\bteen(?:age)?\b"
    r"|少女|女学生"
)
_EXPLICIT_CHILD_ACTION = re.compile(
    r"(?i)\b(?:young\s+child|little\s+girl|small\s+child|schoolchild)\b(?!['’]s)|小女孩|小孩"
)
_EXPLICIT_ADULT_FOR_SUBJECT = re.compile(
    r"(?i)\b(?:adult\s+woman|grown\s+woman|middle[- ]aged\s+woman|adult\s+man)\b"
)


def _align_explicit_youth_action_stage(state: AgentState, spec: PagePanelSpec) -> bool:
    """Align a staged person to teen/child when the action explicitly says so."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    if not action:
        return False
    teen = bool(_EXPLICIT_TEEN_ACTION.search(action))
    child = bool(_EXPLICIT_CHILD_ACTION.search(action))
    if not teen and not child:
        return False
    if _EXPLICIT_ADULT_FOR_SUBJECT.search(action):
        return False
    wanted = "teen" if teen else "child"
    names = list(shot.people)
    targets: list[str] = []
    if len(names) == 1:
        targets = names
    else:
        narrator = grounding._narrator_bible_name(state)
        for name in names:
            if name and name in action:
                targets.append(name)
        if (
            not targets
            and narrator
            and narrator in shot.people
            and re.search(
                r"(?i)\b(?:teen(?:age)?\s+girl|schoolgirl|young\s+girl|girl)\b|女孩|少女",
                action,
            )
        ):
            targets = [narrator]
    changed = False
    for name in targets:
        person = shot.people.get(name)
        if person is None:
            continue
        if grounding.adult_only_character(state, name) or _own_elder_identity(state, name):
            continue
        stages = grounding.bible_stages(state, name)
        if stages and wanted not in stages and not (wanted == "teen" and "child" in stages):
            continue
        if (
            wanted == "teen"
            and person.stage == "child"
            and not re.search(r"(?i)\bteen(?:age)?\b|少女", action)
        ):
            continue
        if person.stage != wanted:
            person.stage = wanted
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) not in {
            "child",
            "teen",
        }:
            person.age = None
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


_STATED_CANDLE_COUNT = re.compile(
    r"(?i)\b(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:lit\s+)?candles\b"
)


def _restore_stated_candle_count(spec: PagePanelSpec) -> bool:
    """Keep an explicit candle count from the action in the drawn setting."""
    shot = spec.shot_decision
    if shot is None:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    match = _STATED_CANDLE_COUNT.search(action)
    if not match:
        return False
    count = match.group(1)
    changed = False
    for owner, field in ((spec, "setting_ref"), (shot, "setting")):
        current = getattr(owner, field) or ""
        if not re.search(r"(?i)candles?|蜡烛", current):
            continue
        if re.search(rf"(?i)\b{re.escape(count)}\s+(?:lit\s+)?candles\b", current):
            continue
        updated = re.sub(
            r"(?i)\b(?:lit\s+)?candles\b",
            f"{count} lit candles",
            current,
            count=1,
        )
        if updated != current:
            setattr(owner, field, updated)
            changed = True
    return changed


def _person_tag_mentioned(spec: PagePanelSpec, name: str, action: str) -> bool:
    """A translated prompt names cast members as person A / person B."""
    shot = spec.shot_decision
    tag = _shot_person_tag(shot, name) if shot is not None else ""
    return bool(tag and re.search(rf"(?i)\b{re.escape(tag)}\b", action or ""))


def _drop_off_frame_smiler(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a person whose smile or voice reaches the subject from out of frame."""
    shot = spec.shot_decision
    if shot is None or len(shot.people) < 2:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if not re.search(
        r"(?i)\b(?:just\s+)?(?:out of frame|off-frame|off frame|off-screen|offscreen)\b",
        action,
    ):
        return False
    if not re.search(r"(?i)\b(?:smile|smiles|smiling|voice|gaze)\b|微笑|笑", action):
        return False
    narrator = grounding._narrator_bible_name(state)
    dropped = []
    for name in list(shot.people):
        if name == narrator:
            continue
        if _person_tag_mentioned(spec, name, action) and re.search(
            rf"(?i)\b{re.escape(_shot_person_tag(shot, name) or name)}\b[^.;]{{0,40}}"
            r"\b(?:stands?|standing|faces?|facing|looks? at)\b",
            action,
        ):
            continue
        # The off-frame person is the one not named as the close-up subject.
        if re.search(r"(?i)close-up on", action) and name != narrator:
            dropped.append(name)
    if len(dropped) != 1:
        return False
    name = dropped[0]
    shot.people.pop(name, None)
    if shot.binding is not None:
        shot.binding.subjects = [s for s in shot.binding.subjects if s.name != name]
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    spec.characters = [
        raw for raw in spec.characters if (raw or "").split("@", 1)[0].strip() in shot.people
    ]
    return True


def _sibling_past_stage(state: AgentState, spec: PagePanelSpec, name: str) -> str:
    """Reuse this person's past-timeline stage from another panel of the same plan."""
    pages = state.pages.pages if state.pages is not None else []
    for page in pages:
        if (page.timeline or "").casefold() not in {"", "past"} and (
            spec.timeline or ""
        ).casefold() != "past":
            continue
        for panel in page.panels:
            if panel.panel_id == spec.panel_id or panel.shot_decision is None:
                continue
            if (panel.shot_decision.timeline or panel.timeline or "").casefold() != "past":
                continue
            person = panel.shot_decision.people.get(name)
            stage = (person.stage or "").casefold() if person is not None else ""
            if stage in {"child", "teen"}:
                return stage
    return ""


def _restore_over_shoulder_foreground(state: AgentState, spec: PagePanelSpec) -> bool:
    """Keep the foreground person of an over-the-shoulder shot in the cast.

    Translation can erase that person's possessive name ("From  's shoulder"),
    which later reads as if nobody stands in front of the camera.
    """
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if not re.search(
        r"(?i)(?:from behind|over[- ]the[- ]shoulder|over[- ]the[- ]shoulder shot)"
        r"[^.;]{0,40}shoulder|['’]s\s+shoulder",
        action,
    ):
        return False
    planned = [
        (raw or "").split("@", 1)[0].strip() for raw in spec.characters if (raw or "").strip()
    ]
    narrator = grounding._narrator_bible_name(state)
    candidates = [name for name in planned if name and name not in shot.people]
    if not candidates and narrator and narrator not in shot.people:
        if re.search(r"(?i)\b(?:her|she)\b|她", action) or "over_shoulder" in (spec.shot or ""):
            candidates = [narrator]
    if len(candidates) != 1:
        return False
    name = candidates[0]
    if bible_row(state, name) is None and name != narrator:
        return False
    restored = _restored_person(state, spec, shot, name)
    timeline = (shot.timeline or spec.timeline or "").casefold()
    if timeline == "past" and (restored.stage or "").casefold() in {"", "adult"}:
        if re.search(r"(?i)\bteen\b", action):
            restored.stage = "teen"
        elif re.search(r"(?i)\bchild\b", action):
            restored.stage = "child"
        else:
            row = bible_row(state, name)
            past_stages = {
                key.split("@", 1)[0].casefold()
                for key in ((row.stage_faces or {}) if row is not None else {})
                if key.casefold().endswith("@past")
            }
            sibling = _sibling_past_stage(state, spec, name)
            if "child" in past_stages and "teen" not in past_stages:
                restored.stage = "child"
            elif sibling:
                restored.stage = sibling
    shot.people[name] = restored
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    if not any((raw or "").split("@", 1)[0].strip() == name for raw in spec.characters):
        stage = shot.people[name].stage or ""
        spec.characters = [*spec.characters, f"{name}@{stage}" if stage else name]
    return True


def _drop_unstaged_classmate(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a classmate who is not named or staged by this panel's action."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    if re.search(
        r"(?i)\b(?:classmates?|schoolmates?|schoolgirls?|school friends?)\b|女同学|同学", action
    ):
        return False
    narrator = grounding._narrator_bible_name(state)
    if not narrator or narrator not in shot.people:
        return False
    dropped = False
    for name in list(shot.people):
        if name == narrator or not grounding.classmate_name(name):
            continue
        if name in action:
            continue
        tag = _shot_person_tag(shot, name)
        if tag and re.search(rf"(?i)\b{re.escape(tag)}\b", action):
            continue
        _drop_shot_person(spec, name)
        dropped = True
    if dropped:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        spec.characters = [
            raw for raw in spec.characters if (raw or "").split("@", 1)[0].strip() in shot.people
        ]
    return dropped


_POSSESSIVE_PROP_NOUNS = (
    r"(?:closed|open|locked|dark|bare|yellow|brown|old|front|wooden|heavy|thick|"
    r"empty|quiet|dim|apartment|building|corridor|hallway)?\s*"
    r"(?:door|doorway|threshold|room|apartment|flat|house|bag|travel\s+bag|"
    r"suitcase|luggage|letter|envelope|desk|window|bell|doorbell|corridor|hallway|books?)"
)


def _drop_possessive_only_people(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a staged character who appears in the action only as a possessive prop owner."""
    shot = spec.shot_decision
    if shot is None or len(shot.people) < 2:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    if not action.strip():
        return False
    dropped = False
    for name in list(shot.people):
        if len(shot.people) < 2:
            break
        row = bible_row(state, name)
        labels = [name]
        if row is not None:
            for alias in row.aliases or []:
                if alias and alias not in labels:
                    labels.append(alias)
        labels = sorted(
            {lbl.strip() for lbl in labels if lbl and lbl.strip()}, key=len, reverse=True
        )
        matched_possessive = False
        remainder = action
        for lbl in labels:
            pat = re.compile(
                rf"(?i)(?<![A-Za-z0-9_]){re.escape(lbl)}(?:'s|’s)\s+{_POSSESSIVE_PROP_NOUNS}\b"
            )
            if pat.search(remainder):
                matched_possessive = True
                remainder = pat.sub(" ", remainder)
        if not matched_possessive:
            continue
        still_named = False
        for lbl in labels:
            pat = re.compile(rf"(?i)(?<![A-Za-z0-9_]){re.escape(lbl)}(?![A-Za-z0-9_])")
            if pat.search(remainder):
                still_named = True
                break
        if still_named:
            continue
        gender = (shot.people[name].gender or (row.gender if row else "") or "").strip().casefold()
        other_same_gender = any(
            other != name and ((shot.people[other].gender or "").strip().casefold() == gender)
            for other in shot.people
        )
        if gender == "male" and not other_same_gender:
            if re.search(r"(?i)\b(?:he|him|his|himself)\b", remainder):
                continue
        elif gender == "female" and not other_same_gender:
            if re.search(r"(?i)\b(?:she|her|hers|herself)\b", remainder):
                continue
        _drop_shot_person(spec, name)
        dropped = True
    if dropped:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        spec.characters = [
            raw for raw in spec.characters if (raw or "").split("@", 1)[0].strip() in shot.people
        ]
    return dropped


def _panel_people_are_servants_only(state: AgentState, spec: PagePanelSpec) -> bool:
    """True when every staged person is the named/generic servant role."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    servant = grounding._servant_bible_name(state)
    for name in shot.people:
        folded = (name or "").strip().casefold()
        if folded in _GENERIC_SERVANT_ROLES:
            continue
        if servant and name == servant:
            continue
        row = bible_row(state, name)
        function = (row.narrative_function if row is not None else "") or infer_narrative_function(
            name=name,
            role=(row.role if row is not None else _character_role(state, name)),
        )
        if function == "servant":
            continue
        if row is not None and re.search(r"(?i)\bservant\b|仆人|男仆|管家", row.role or ""):
            continue
        return False
    return True


def _action_depicts_entering_recipient(action: str) -> bool:
    """Establishing beats where the letter recipient enters with a newspaper."""
    blob = action or ""
    enters = bool(
        re.search(
            r"(?i)\b(?:enters?|entering|returns?|returning|comes? home|"
            r"steps? into)\b|走进|回到|进入",
            blob,
        )
    )
    figure = bool(
        re.search(
            r"(?i)\b(?:lean,? elegant man|elegant man|young(?:er)? man|sports? jacket|"
            r"outing jacket|newspaper|date line)\b|报纸|日期",
            blob,
        )
    )
    return enters and figure


def _ensure_protagonist_when_servant_only(state: AgentState, spec: PagePanelSpec) -> bool:
    """When the action stages the recipient entering but cast is only a servant, add him."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    novelist = _male_novelist_bible_name(state)
    if not novelist or novelist in shot.people:
        return False
    if not _panel_people_are_servants_only(state, spec):
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if not _action_depicts_entering_recipient(action):
        return False
    shot.people[novelist] = _restored_person(state, spec, shot, novelist)
    person = shot.people[novelist]
    if person.stage not in {"adult", "elder"}:
        person.stage = "adult"
    if (person.gender or "") != "male":
        person.gender = "male"
    _bind_shot_subject(shot, novelist)
    if not any((raw or "").split("@", 1)[0].strip() == novelist for raw in spec.characters):
        spec.characters = [f"{novelist}@adult", *spec.characters]
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _male_novelist_bible_name(state: AgentState) -> str:
    found = [name for name in state.bible if _adult_male_novelist(state, name)]
    return found[0] if len(found) == 1 else ""


def _strip_undrawn_presence_clauses(action: str) -> str:
    """Remove unseen/not-drawn presence asides so they do not count as on-screen women."""
    text = action or ""
    if not text:
        return text
    kept: list[str] = []
    for clause in re.split(r"(?<=[.;；。])\s*", text):
        piece = clause.strip()
        if not piece:
            continue
        if re.search(r"(?i)\bunseen presence\b", piece):
            continue
        if re.search(
            r"(?i)\bwithout being drawn\b|\bnot drawn as(?:\s+a)?\s+second\s+body\b"
            r"|\bher grief presses into the scene\b",
            piece,
        ):
            continue
        kept.append(piece)
    return " ".join(kept).strip()


def _rebind_male_reader_action(state: AgentState, spec: PagePanelSpec) -> bool:
    """A male-only action must not stay bound to the female letter writer."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    novelist = _male_novelist_bible_name(state)
    narrator = grounding._narrator_bible_name(state)
    if not novelist or novelist == narrator:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    visible_action = _strip_undrawn_presence_clauses(action)
    male = bool(
        re.search(
            r"(?i)\b(?:the man|a man|man's|he|his\s+(?:hand|hands|eyes?|thumb|lap|jaw))\b",
            visible_action,
        )
    )
    if re.search(
        r"(?i)\b(?:not visible|off-panel|offscreen|off-screen|out of frame)\b", visible_action
    ):
        return False
    if re.search(r"(?i)\bnarrator\b", visible_action):
        return False
    female = bool(
        re.search(
            r"(?i)\b(?:woman|girl|she|her|hers|herself)\b|女人|女孩|她",
            visible_action,
        )
    )
    if not male or female:
        return False
    if re.search(r"(?i)\b(?:boy|child|son|children)\b|男孩|儿子|孩子", action):
        return False
    changed = False
    if narrator and narrator in shot.people and novelist not in shot.people:
        _rename_shot_person(spec, narrator, novelist)
        changed = True
    person = shot.people.get(novelist)
    if person is not None:
        if person.stage != "adult":
            person.stage = "adult"
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
            "child",
            "teen",
        }:
            person.age = None
            changed = True
        if (person.gender or "") != "male":
            person.gender = "male"
            changed = True
    servant = grounding._servant_bible_name(state)
    if (
        servant
        and servant not in shot.people
        and re.search(r"(?i)\b(?:valet|butler|servant)\b|仆人|男仆", action)
    ):
        shot.people[servant] = _restored_person(state, spec, shot, servant)
        _bind_shot_subject(shot, servant)
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        spec.characters = [
            f"{name}@{person.stage}" if person.stage else name
            for name, person in shot.people.items()
        ]
    return changed


def _drop_undepicted_male_novelist(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop the male novelist when the action does not show him in the frame."""
    shot = spec.shot_decision
    novelist = _male_novelist_bible_name(state)
    if shot is None or not novelist or novelist not in shot.people:
        return False
    if len(shot.people) < 2:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    visible = bool(
        re.search(
            r"(?i)\b(?:young man|arriving young man|the man|a man|writer|novelist)\b(?!'s\s+door)"
            r"|\bperson B leaps\b",
            action,
        )
        or re.search(
            r"(?i)\bhis (?:warm )?gaze\b|\bmeets his\b|\bhis smile\b|\b(?:he|him)\b"
            r"|\bhis\s+(?:face|eyes|head|hand|hands|arm|arms|cap|hat|coat|suit|jacket|youth|step|steps|stride|figure|manner)\b",
            action,
        )
        or (
            not _person_labels_absent(state, novelist, action, spec=spec)
            and not grounding._explicitly_absent(novelist, action)
            and (
                _action_references_bible_name(state, novelist, action) or mentions(action, novelist)
            )
        )
    )
    if re.search(r"(?i)\bimplied\b", action):
        visible = False
    if visible:
        return False
    if not re.search(r"(?i)\b(?:narrator|girl|classmate)\b|她", action):
        return False
    _drop_shot_person(spec, novelist)
    classmate = next((name for name in state.bible if grounding.classmate_name(name)), "")
    if (
        classmate
        and classmate not in shot.people
        and re.search(r"(?i)\bclassmate\b|女同学", action)
    ):
        shot.people[classmate] = _restored_person(state, spec, shot, classmate)
        _bind_shot_subject(shot, classmate)
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    spec.characters = [
        f"{name}@{person.stage}" if person.stage else name for name, person in shot.people.items()
    ]
    return True


def ensure_shot(state: AgentState, spec: PagePanelSpec) -> ShotDecision:
    """The one decision for this panel. Later steps read it and do not decide again.

    The moment is fixed before appearance. A saved cast is replaced whenever
    it is not this record. ``verify`` does not select a second resolution.
    A quotation, an age, or a feeling is not restored when the moment has no
    drawable action. A redraw note is not an input.
    """
    if spec.shot_decision and spec.shot_decision.grounded:
        if not grounding.current(state, spec) and not grounding.reconcile_changed_shot(state, spec):
            raise ValueError(f"{spec.panel_id}: ground the changed shot before use")
        if not spec.shot_decision.complete:
            grounding.repair_incomplete_bound_shot(state, spec)
        if not spec.shot_decision.complete:
            raise ValueError(f"{spec.panel_id}: incomplete source shot; replan before use")
        if grounding.dedupe_panel_identities(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _sanitize_panel_letter_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _normalize_period_moving_vehicle_action(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _reconcile_planned_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if grounding.dedupe_panel_identities(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _prune_undepicted_people(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _retain_listed_characters(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _bind_action_extras(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_role_extras_onto_planned(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_generic_servant_onto_named(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_singular_present_mother(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_planned_letter_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_planned_face_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _prefer_full_planned_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_truncated_subject_clause(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _strip_uncast_sole_cast_action(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _rebind_letter_narrator(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _ensure_two_person_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _prune_unseen_panel_people(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _retain_depicted_bed_child(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _promote_grounded_person_evidence(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _stage_bereaved_narrator_adult(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _stage_youth_flashback_past(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_singular_present_mother(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _sanitize_panel_letter_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _normalize_period_moving_vehicle_action(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_named_props(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_stated_key_props(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _prune_context_cast_pollution(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _inherit_panel_marks(state, spec, spec.shot_decision):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if any(
            grounding.enforce_age_stage(person) for person in spec.shot_decision.people.values()
        ):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        kept_young = False
        for name, person in spec.shot_decision.people.items():
            if grounding.keep_past_young_stage(state, spec, spec.shot_decision, name, person):
                kept_young = True
            if grounding.keep_planned_young_stage(state, spec, spec.shot_decision, name, person):
                kept_young = True
            if grounding.keep_grounded_young_stage(state, spec, spec.shot_decision, name, person):
                kept_young = True
            planned_stage = grounding._planned_stages(spec, grounding._name_index(state)).get(
                grounding._canonical_name(name, grounding._name_index(state)) or name
            )
            past_planned_young = (
                spec.shot_decision.timeline or spec.timeline or ""
            ) == "past" and planned_stage in {"child", "teen"}
            if grounding.keep_adult_only_stage(state, name, person) and not past_planned_young:
                kept_young = True
            elif past_planned_young and person.stage != planned_stage:
                tween_keep = (
                    planned_stage == "child"
                    and person.stage == "teen"
                    and _tween_schoolgirl_stage(spec, person)
                )
                if not tween_keep:
                    person.stage = planned_stage
                    if person.age is not None and grounding.stage_for_grounded_age(
                        person.age
                    ) not in {
                        "child",
                        "teen",
                    }:
                        person.age = None
                    kept_young = True
            if grounding.keep_past_girl_stage(state, spec, spec.shot_decision, name, person):
                kept_young = True
            if grounding.keep_youth_cues_stage(state, spec, spec.shot_decision, name, person):
                kept_young = True
            planned_stage = grounding._planned_stages(spec, grounding._name_index(state)).get(
                grounding._canonical_name(name, grounding._name_index(state)) or name
            )
            past_planned_young = (
                spec.shot_decision.timeline or spec.timeline or ""
            ) == "past" and planned_stage in {"child", "teen"}
            if (
                grounding.adult_stage_locked(state, name, person, spec)
                and person.stage in {"child", "teen", "elder", ""}
                and not past_planned_young
            ):
                if not _own_elder_identity(state, name):
                    person.stage = "adult"
                    kept_young = True
            planned_stage = grounding._planned_stages(spec, grounding._name_index(state)).get(
                grounding._canonical_name(name, grounding._name_index(state)) or name
            )
            past_planned_young = (
                spec.shot_decision.timeline or spec.timeline or ""
            ) == "past" and planned_stage in {"child", "teen"}
            if (
                grounding.action_stage_override(state, spec, name, shot=spec.shot_decision)
                == "adult"
                and person.stage in {"child", "teen", ""}
                and not past_planned_young
            ):
                person.stage = "adult"
                kept_young = True
            if _inset_hand_only(
                f"{spec.action or ''} {spec.shot_decision.action or ''}"
            ) and not _scene_forbids_hands_only_crop(spec, spec.shot_decision):
                if person.stage in {"child", "teen", ""}:
                    person.stage = "adult"
                person.depicted_role = "hands_only"
                kept_young = True
        if kept_young:
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _align_elder_look_stage(state, spec.shot_decision):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_adult_locked_looks(state, spec, spec.shot_decision):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _stage_grieving_mother_adult(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _honor_planned_cast_stages(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _strip_uncast_sole_cast_action(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _retain_listed_characters(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_narrator_clone_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _clear_empty_of_people_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_out_of_frame_people(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _collapse_generic_servant_onto_named(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_displaced_planned_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if spec.action:
            repaired = _repair_truncated_older_cloth(spec.action)
            if repaired != spec.action:
                spec.action = repaired
        if spec.shot_decision is not None and spec.shot_decision.action:
            repaired = _repair_truncated_older_cloth(spec.shot_decision.action)
            if repaired != spec.shot_decision.action:
                spec.shot_decision.action = repaired
                spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _include_action_bible_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _reconcile_action_depicted_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _clamp_child_function_stages(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _promote_grounded_person_evidence(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _stage_bereaved_narrator_adult(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _stage_youth_flashback_past(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _sanitize_unrenderable_micro_details(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_shot_action_subjects(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_possessive_only_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_ungrounded_undepicted_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_absent_possessive_unmentioned_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _reconcile_grounded_outfit_action(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _strip_shot_off_panel_text(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _strip_shot_absent_and_uncast_text(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _normalize_solo_peephole_pov(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_shot_action_subjects(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_explicitly_invisible_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if spec.characters and _sync_resolved_cast_into_plan(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _align_plan_chars_with_resolved_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _strip_off_cast_setting(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _clear_no_people_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _align_explicit_youth_action_stage(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _align_elder_look_stage(state, spec.shot_decision):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_stated_candle_count(spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_unstaged_classmate(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_possessive_only_people(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_over_shoulder_foreground(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_off_frame_smiler(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _clear_absent_trace_cast(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_bible_gender(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restage_framed_girl_memory(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_parent_adult_stage(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _override_explicit_teen_age_stage(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _restore_adult_novelist_stage(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _replace_furniture_outfits(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _ensure_protagonist_when_servant_only(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _rebind_male_reader_action(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if _drop_undepicted_male_novelist(state, spec):
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        _sync_bible_hair_locks(state)
        _install_shot(spec, spec.shot_decision)
        return spec.shot_decision
    if state.require_grounding:
        raise ValueError(f"{spec.panel_id}: ground the source shot before use")
    return _preview_shot(state, spec)


def _preview_shot(state: AgentState, spec: PagePanelSpec) -> ShotDecision:
    """Compatibility preview for standalone specs, never accepted by production."""
    source = state.read_text() or state.source_text or ""
    _normalize_shot_inputs(state, spec)
    planned = spec.action
    span, drawn = settle_moment(source, spec.source_beat, spec.caption or "", _scene_action(spec))
    if span:
        spec.source_beat = span
    digest = _shot_digest(state, spec)
    cached = spec.shot_decision
    if cached is not None and cached.inputs == digest:
        _install_shot(spec, cached)
        return cached
    spec.action = drawn
    try:
        cast, roles, evidence = _decide_cast(state, spec)
    finally:
        spec.action = planned
    digest = _shot_digest(state, spec)
    people = {name: person.model_copy(deep=True) for name, person in cast.items()}
    decision = ShotDecision(
        inputs=digest,
        timeline=spec.timeline if spec.timeline in {"present", "past", "liminal"} else "",
        source_beat=spec.source_beat,
        caption=spec.caption or "",
        action=drawn,
        people=people,
        staged_roles=list(roles),
        evidence=evidence,
        complete=False,
    )
    spec.shot_decision = decision
    for person in decision.people.values():
        grounding.enforce_age_stage(person)
    _install_shot(spec, decision)
    return decision


def _resolve_cast(
    state: AgentState, spec: PagePanelSpec, *, verify: bool = False
) -> dict[str, PanelPerson]:
    """Return this panel's shot. ``verify`` does not choose a different cast."""
    del verify
    if spec is None:
        return {}
    ensure_shot(state, spec)
    return spec.resolved_cast or {}


def _age_cue(person: PanelPerson) -> str:
    """Proportions only. A life band is not evidence of particular facial features."""
    age = person.age
    if age is None:
        return ""
    stage = person.stage or grounding.stage_for_grounded_age(age)
    if stage not in {"adult", "elder"}:
        return f"{stage} facial proportions appropriate to the stated age"
    decade = age // 10
    band = _DECADES[decade - 1] if 1 <= decade <= len(_DECADES) else f"{decade * 10}s"
    maturity = "young" if decade < 3 else "older" if decade >= 6 else "mature"
    return f"{maturity} adult in their {band}, age-appropriate facial structure"


def _inherit_panel_marks(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """Fill empty stage, age and bible anchors so prompts and review stay aligned."""
    changed = False
    index = grounding._name_index(state)
    planned_ages = grounding._planned_ages(spec, index)
    for name, person in shot.people.items():
        subject = _subject(state, name, spec.characters)
        named = " ".join(
            sentence
            for sentence in re.split(r"(?<=[。！？.!?])\s*", shot.source_beat or "")
            if name.casefold() in sentence.casefold()
        )
        supported = infer_stage_from_text(named) or ""
        if person.age is not None:
            supported = supported or grounding.stage_for_grounded_age(person.age)
        planned = grounding._planned_stages(spec, index).get(name)
        planned_age = planned_ages.get(name)
        resolved = grounding.resolve_panel_stage(state, spec, name, shot=shot, person=person)
        locked = ""
        timeline = shot.timeline or spec.timeline or person.timeline or ""
        adult_override = grounding.action_stage_override(state, spec, name, shot=shot) == "adult"
        if (
            planned in {"child", "teen"}
            and not adult_override
            and (
                resolved == planned
                or timeline == "past"
                or grounding._young_stage_holds(state, name, planned)
            )
        ):
            locked = planned
        elif not planned:
            locked = grounding.single_bible_stage(state, name)
        elif resolved and resolved != planned:
            locked = resolved
        intended = locked or (
            supported
            or resolved
            or subject.explicit
            or (subject.default if not person.stage else "")
        )
        narrator = grounding._narrator_bible_name(state)
        if (
            person.stage in {"adult", "elder"}
            and intended in YOUNG
            and not grounding._row_is_young(state, name)
            and name != narrator
        ):
            intended = person.stage
        row_for_floor = bible_row(state, name)
        card_for_floor = next((item for item in state.characters if item.name == name), None)
        role_floor = _adult_or_elder_role_floor(
            name,
            (row_for_floor.role if row_for_floor else "")
            or (card_for_floor.role if card_for_floor else ""),
            person.label or "",
        )
        if role_floor == "adult" and _own_elder_identity(state, name):
            role_floor = "elder"
        if (
            name.casefold() in _ADULT_ROLE_EXTRAS
            or (person.label or "").casefold() in _ADULT_ROLE_EXTRAS
        ):
            intended = person.stage if person.stage in {"adult", "elder"} else "adult"
        if (
            planned in {"child", "teen"}
            and not adult_override
            and not (role_floor and name != narrator)
            and (timeline == "past" or grounding._young_stage_holds(state, name, planned))
        ):
            intended = planned
        if role_floor and name != narrator and (intended in YOUNG or person.stage in YOUNG):
            intended = person.stage if person.stage in {"adult", "elder"} else role_floor
            if person.face and re.search(
                r"(?i)child facial proportions|round cheeks, no age lines", person.face
            ):
                person.face = ""
                changed = True
        young_hold = (
            intended in {"child", "teen"}
            and not adult_override
            and (
                timeline == "past"
                or grounding._young_stage_holds(state, name, intended)
                or grounding._panel_states_youth(spec, shot)
            )
        )
        if (
            person.stage in {"child", "teen"}
            or (person.age is not None and grounding.stage_for_grounded_age(person.age) in YOUNG)
        ) and grounding._panel_states_youth(spec, shot):
            young_hold = young_hold or not adult_override
        if (
            intended
            and person.stage != intended
            and (
                person.age is None
                or young_hold
                or (planned in {"child", "teen"} and timeline == "past")
            )
        ):
            person.stage = intended
            changed = True
        elif person.age is None and not person.stage and intended:
            person.stage = intended
            changed = True
        if planned_age is not None and person.age != planned_age:
            person.age = planned_age
            person.stage = grounding.stage_for_grounded_age(planned_age)
            changed = True
        grounded_stage = (
            grounding.stage_for_grounded_age(person.age) if person.age is not None else ""
        )
        if young_hold and grounded_stage not in {"", "child", "teen"}:
            person.age = None
            changed = True
        if person.gender not in {"male", "female"}:
            inferred = infer_gender(name=name, role=person.label or name, face_lock=person.face)
            if inferred in {"male", "female"}:
                person.gender = inferred
                changed = True
        if (
            person.age is None
            and (shot.timeline or spec.timeline or "present") == "present"
            and not young_hold
        ):
            row = bible_row(state, name)
            card = next((item for item in state.characters if item.name == name), None)
            age = _source_age(state, name, row, card, _named_ages(state))
            if age is not None:
                person.age = age
                changed = True
        if grounding.enforce_age_stage(person):
            changed = True
        if grounding.lock_timeline_stage(state, spec, shot, name, person):
            changed = True
        if grounding.keep_past_young_stage(state, spec, shot, name, person):
            changed = True
        if grounding.keep_planned_young_stage(state, spec, shot, name, person):
            changed = True
        if grounding.keep_grounded_young_stage(state, spec, shot, name, person):
            changed = True
        planned_stage = grounding._planned_stages(spec, index).get(name)
        past_planned_young = (timeline == "past") and planned_stage in {"child", "teen"}
        if grounding.keep_adult_only_stage(state, name, person) and not past_planned_young:
            changed = True
        if grounding.keep_past_girl_stage(state, spec, shot, name, person):
            changed = True
        if grounding.keep_youth_cues_stage(state, spec, shot, name, person):
            changed = True
        if (
            grounding.adult_stage_locked(state, name, person, spec)
            and person.stage in {"child", "teen", "elder", ""}
            and not past_planned_young
        ):
            if not _own_elder_identity(state, name):
                person.stage = "adult"
                changed = True
        if (
            grounding.action_stage_override(state, spec, name, shot=shot) == "adult"
            and person.stage in {"child", "teen", ""}
            and not past_planned_young
        ):
            person.stage = "adult"
            if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
                "child",
                "teen",
            }:
                person.age = None
            changed = True
        if _inset_hand_only(f"{spec.action or ''} {shot.action or ''}"):
            if person.stage in {"child", "teen", ""}:
                person.stage = "adult"
                changed = True
            if person.depicted_role != "hands_only":
                person.depicted_role = "hands_only"
                changed = True
        if role_floor and name != narrator and person.stage in YOUNG:
            person.stage = role_floor
            if person.age is not None and grounding.stage_for_grounded_age(person.age) in YOUNG:
                person.age = None
            if person.face and re.search(
                r"(?i)child facial proportions|round cheeks, no age lines", person.face
            ):
                person.face = ""
            changed = True
        if _align_stage_outfit(state, name, person):
            changed = True
        outfit = person.outfit or ""
        for source, english in (
            ("身上穿着校服", "wearing a dark period school dress"),
            ("单薄的衣裳", "thin plain cotton shift/dress"),
            ("校服罩裙", "dark period school dress"),
            ("校服", "dark period school dress"),
        ):
            outfit = outfit.replace(source, english)
        if outfit != (person.outfit or ""):
            person.outfit = outfit
            changed = True
        if _drop_conflicting_present_age(person, planned_age=planned_age):
            changed = True
        if person.stage in YOUNG and person.face:
            stripped = _strip_adult_face_for_young_stage(person.stage, person.face)
            if stripped != person.face:
                person.face = stripped
                changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _align_stage_outfit(state: AgentState, name: str, person: PanelPerson) -> bool:
    """Use the active stage outfit instead of a conflicting default outfit_lock."""
    row = bible_row(state, name)
    if row is None:
        return False
    timed = _timed_lock(
        row.stage_outfits or {},
        "",
        person,
        shared=person.stage not in YOUNG,
    )
    if not timed:
        return False
    current = (person.outfit or "").strip()
    if current == timed:
        return False
    if not current or current == (row.outfit_lock or "").strip():
        person.outfit = timed
        return True
    return False


_ADULT_FACE_ON_YOUNG = re.compile(
    r"(?i)\b(?:about|around|roughly|approximately)?\s*\d{2,3}\s*[-\s]?\s*years?[-\s]old\b"
    r"|\b(?:about|around|roughly|approximately)\s+\d{2,3}(?:\s+years?\s+old)?\b"
    r"|\b(?:mature|middle-aged|gaunt|pallid|haggard|anguished|grief|widow)\b"
    r"|\b(?:adult woman|a woman|woman to)\b"
    r"|manhua panel"
)
_YOUTH_STAGE_FACE = {
    "child": "child facial proportions, round cheeks, no age lines",
    "teen": "teen facial proportions, round cheeks, no age lines",
}


def _strip_adult_face_for_young_stage(stage: str, face: str) -> str:
    """A child or teen must not inherit an adult age or gaunt present-day face."""
    young = (stage or "").split("@", 1)[0]
    if young not in YOUNG:
        return face or ""
    cleaned = strip_age_phrases(face or "")
    if _ADULT_FACE_ON_YOUNG.search(cleaned) or re.search(
        r"(?i)\b(?:woman|widow|grief|fever|apartment)\b|成年", cleaned
    ):
        return _YOUTH_STAGE_FACE.get(young, _YOUTH_STAGE_FACE["teen"])
    cleaned = _ADULT_FACE_ON_YOUNG.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+([,;，；])", r"\1", cleaned)
    cleaned = re.sub(r"\s*[,，]\s*(?=[,，]|$)", "", cleaned)
    cleaned = cleaned.strip(" ,;，；")
    return cleaned or _YOUTH_STAGE_FACE.get(young, _YOUTH_STAGE_FACE["teen"])


def _drop_conflicting_present_age(person: PanelPerson, *, planned_age: int | None = None) -> bool:
    """Past or younger staging must not keep a present-frame age such as 41."""
    younger = planned_age is not None and planned_age < 30
    young_stage = person.stage in YOUNG or (
        person.age is not None and grounding.stage_for_grounded_age(person.age) in YOUNG
    )
    if person.timeline != "past" and not younger and not young_stage:
        return False
    changed = False
    if person.face:
        stripped = (
            _strip_adult_face_for_young_stage(person.stage or "teen", person.face)
            if young_stage
            else strip_age_phrases(person.face)
        )
        if stripped != person.face:
            person.face = stripped
            changed = True
    if planned_age is not None and person.age != planned_age:
        person.age = planned_age
        person.stage = grounding.stage_for_grounded_age(planned_age)
        changed = True
    elif person.age is not None and person.age >= 35 and person.timeline == "past":
        person.age = planned_age
        changed = True
    return changed


def _shot_moment(shot: ShotDecision | None, spec: PagePanelSpec | None = None) -> str:
    parts = []
    if spec is not None:
        parts.extend((spec.action or "", spec.source_beat or "", spec.caption or ""))
    if shot is not None:
        parts.extend((shot.action or "", shot.source_beat or "", shot.caption or ""))
    return " ".join(part for part in parts if part)


def _youth_review_role(name: str, person: PanelPerson, role: str) -> str:
    """Review a grounded child or teen against that stage, never an adult bio."""
    if (person.stage or "") not in YOUNG:
        return role
    cleaned = re.sub(r"成年陌生女性|成年女性|成年|成人|about\s*30|adult woman", " ", role or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;，；")
    if person.stage == "child":
        return cleaned or "schoolgirl"
    return cleaned or "teen girl"


def _review_appearance_line(
    state: AgentState, name: str, person: PanelPerson, shot: ShotDecision | None
) -> str:
    row = bible_row(state, name)
    reviewed = _review_person(state, name, person, shot)
    role = row.role if row else (person.label or name)
    role = _youth_review_role(name, reviewed, role)
    text = _appearance(
        reviewed,
        reviewing=True,
        name=name,
        role=role,
    )
    if reviewed.stage in YOUNG:
        text = re.sub(r"成年陌生女性|成年女性|adult woman|about 30", " ", text)
        text = re.sub(r"\s+", " ", text).strip(" ;")
    return text


def _review_person(
    state: AgentState, name: str, person: PanelPerson, shot: ShotDecision | None
) -> PanelPerson:
    if shot and shot.grounded:
        return _with_bible_anchors(
            state,
            name,
            person,
            moment=_shot_moment(shot),
            sole=len(shot.people) == 1,
        )
    return person


def _resolve_shot_appearance(
    state: AgentState, shot: ShotDecision | None, spec: PagePanelSpec | None = None
) -> ShotDecision | None:
    """Copy a shot with the same resolved hair/outfit/face/stage/age the prompt uses."""
    if shot is None:
        return None
    if not shot.people:
        return shot
    _sync_bible_hair_locks(state)
    moment = _shot_moment(shot, spec)
    sole = len(shot.people) == 1
    people = {
        name: _with_bible_anchors(state, name, person, moment=moment, sole=sole)
        for name, person in shot.people.items()
    }
    return shot.model_copy(update={"people": people})


_HAIR_LONG_RE = re.compile(r"(?i)\blong\b|长发|长头发")
_HAIR_SHORT_RE = re.compile(r"(?i)\bshort\b|短发")
_ADULT_HAIR_STAGE_RE = re.compile(r"^(?:adult|default|elder)(?:@|$)", re.I)


def _source_grew_hair_not_long(source: str) -> bool:
    blob = source or ""
    return "长了一头" in blob and "长发" not in blob and "长头发" not in blob


def _rewrite_mistranslated_long_hair(hair: str) -> str:
    cleaned = re.sub(r"(?i)\blong\b", "short", hair or "")
    return repair_look_prose(cleaned)


_SOURCE_LIGHT_HAIR_CUE_RE = re.compile(
    r"(?i)银|白|灰|花白|金|浅|淡|红|棕|silver|white|gr[ae]y|blond|blonde|light|fair|pale|auburn"
)
_UNGROUNDED_LIGHT_HAIR_RE = re.compile(
    r"(?i)\b(?:(?:light|pale)\s+)?(?:silver|white|gr[ae]y)"
    r"(?:\s*[/,-]\s*(?:light|pale|silver|white|gr[ae]y))*(?:\s+hair)?\b"
)


def _strip_ungrounded_light_hair(text: str) -> str:
    cleaned = _UNGROUNDED_LIGHT_HAIR_RE.sub("", text or "")
    cleaned = re.sub(r"(?i)\bwith\s*(?=[,.;]|$)", "", cleaned)
    cleaned = re.sub(r"(?i)\band\s*,", ",", cleaned)
    cleaned = re.sub(r"\s*[,;/]\s*(?=[,.;/]|$)", "", cleaned)
    cleaned = re.sub(r"^[\s,;/]+", "", cleaned)
    return repair_look_prose(cleaned)


def _row_hair_evidence(row: BibleCharacter) -> str:
    quotes = (row.stage_evidence or {}).get("hair") or {}
    if isinstance(quotes, dict):
        return " ".join(str(value) for value in quotes.values() if value)
    return str(quotes or "")


def _sync_row_hair_locks(row: BibleCharacter, source: str) -> None:
    is_elder_row = bool(
        re.search(r"(?i)\belder(?:ly)?\b|老|年迈", f"{row.role or ''} {row.identity_line or ''}")
    )
    hair_evidence_map = (
        (row.stage_evidence or {}).get("hair")
        if isinstance((row.stage_evidence or {}).get("hair"), dict)
        else {}
    )
    if not is_elder_row:
        stripped_any = False
        cleaned_stage_hair: dict[str, str] = {}
        for key, value in (row.stage_hair or {}).items():
            if not value:
                continue
            stage_is_elder = "elder" in str(key).casefold()
            quote = str(hair_evidence_map.get(key) or _row_hair_evidence(row) or "").strip()
            if (
                not stage_is_elder
                and quote
                and not _SOURCE_LIGHT_HAIR_CUE_RE.search(quote)
                and _UNGROUNDED_LIGHT_HAIR_RE.search(value)
            ):
                new_val = _strip_ungrounded_light_hair(value)
                cleaned_stage_hair[key] = new_val
                stripped_any = True
            else:
                cleaned_stage_hair[key] = value
        row.stage_hair = {k: v for k, v in cleaned_stage_hair.items() if v}
        if stripped_any:
            if row.hair_lock and _UNGROUNDED_LIGHT_HAIR_RE.search(row.hair_lock):
                row.hair_lock = _strip_ungrounded_light_hair(row.hair_lock)
            if row.face_lock and _UNGROUNDED_LIGHT_HAIR_RE.search(row.face_lock):
                row.face_lock = _strip_ungrounded_light_hair(row.face_lock)
    male = (row.gender or "") == "male"
    evidence = _row_hair_evidence(row)
    grew_not_long = _source_grew_hair_not_long(evidence) or (
        _source_grew_hair_not_long(source)
        and "长发" not in evidence
        and "长头发" not in evidence
        and (row.narrative_function or "") in {"letter_reader", "writer", ""}
        and male
    )
    if male and grew_not_long:
        if row.hair_lock and _HAIR_LONG_RE.search(row.hair_lock):
            row.hair_lock = _rewrite_mistranslated_long_hair(row.hair_lock)
        row.stage_hair = {
            key: (
                _rewrite_mistranslated_long_hair(value)
                if value and _HAIR_LONG_RE.search(value)
                else value
            )
            for key, value in (row.stage_hair or {}).items()
        }
    lock = row.hair_lock or ""
    lock_short = bool(_HAIR_SHORT_RE.search(lock))
    lock_long = bool(_HAIR_LONG_RE.search(lock))
    synced = dict(row.stage_hair or {})
    for key, value in list(synced.items()):
        if not value or not _ADULT_HAIR_STAGE_RE.search(str(key)):
            continue
        stage_long = bool(_HAIR_LONG_RE.search(value))
        stage_short = bool(_HAIR_SHORT_RE.search(value))
        if lock_short and stage_long:
            synced[key] = _rewrite_mistranslated_long_hair(value)
        elif lock_long and stage_short:
            synced[key] = re.sub(r"(?i)\bshort\b", "long", value)
        elif lock and (stage_long or stage_short) and lock_short != stage_short:
            synced[key] = lock
    row.stage_hair = {key: value for key, value in synced.items() if value}


def _sync_bible_hair_locks(state: AgentState) -> None:
    source = ""
    try:
        source = state.read_text() or state.source_text or ""
    except Exception:  # noqa: BLE001 — source may be unavailable in unit fixtures
        source = state.source_text or ""
    for row in state.bible.values():
        _sync_row_hair_locks(row, source)


_GENERIC_CAST_LABELS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "her",
    "his",
    "she",
    "him",
    "man",
    "woman",
    "person",
}


def _cast_person_depicted(state: AgentState, spec: PagePanelSpec, name: str, action: str) -> bool:
    if (
        grounding.depicted_role(name, action) == "offscreen"
        or grounding._explicitly_absent(name, action)
        or _person_labels_absent(state, name, action)
    ):
        return False
    if mentions(action, name) or grounding.depicted_role(name, action) == "subject":
        return True
    for label in _planned_labels(state, name):
        token = (label or "").strip()
        if not token or token.casefold() in _GENERIC_CAST_LABELS:
            continue
        if token.isascii() and len(token) < 4:
            continue
        if _label_in_action(token, action):
            return True
    if _function_role_in_action(state, name, action):
        return True
    if _generic_actor_shows_person(state, spec, name, action):
        return True
    narrator = grounding._narrator_bible_name(state)
    if name == narrator and _narrator_depicted_in_action(state, spec, action):
        return True
    return False


def _person_has_evidence(state: AgentState, spec: PagePanelSpec, name: str) -> bool:
    shot = spec.shot_decision
    if shot is None:
        return False
    if name in (shot.person_evidence or {}):
        return True
    index = grounding._name_index(state)
    canonical = grounding._canonical_name(name, index) or name
    if canonical in (shot.person_evidence or {}):
        return True
    for key in shot.person_evidence or {}:
        bound = grounding._canonical_name(key, index) or key
        if bound == canonical or bound == name:
            return True
    return False


def _background_cast_label(name: str) -> bool:
    """Collective or unnamed background labels are not extra named cast."""
    text = (name or "").strip()
    if not text:
        return False
    if _COLLECTIVE.fullmatch(text):
        return True
    return bool(re.search(r"(?i)\b(?:background|anonymous|unnamed)\s+onlookers?\b", text))


def _short_alias_in_action(state: AgentState, name: str, action: str) -> bool:
    """Keep a one-to-three letter alias such as ``r`` when the action uses it."""
    for label in _planned_labels(state, name):
        token = (label or "").strip()
        core = token.rstrip(".")
        if not token.isascii() or not (1 <= len(core) < 4):
            continue
        if _label_physically_present(token, action) or (
            core != token and _label_physically_present(core, action)
        ):
            return True
    return False


def _girl_noun_stages_person(state: AgentState, name: str, action: str) -> bool:
    """``the girl`` stages a girl, child, or narrator even without a bible alias."""
    identity = f"{name} {_character_role(state, name)} {' '.join(_planned_labels(state, name))}"
    if re.search(r"儿子|\bson\b|\bboy\b|男孩", identity) and not re.search(
        r"(?i)\bgirl\b|女孩|姑娘|少女", identity
    ):
        return False
    if not re.search(r"(?i)\bgirl\b|narrator|女孩|姑娘|少女", identity):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:the|a)\s+(?:(?:\d+|thirteen|fourteen|fifteen)[- ]year[- ]old\s+|"
            r"teenage\s+)?girl\b|女孩|姑娘|少女",
            action or "",
        )
    )


def _joint_schoolgirl_staged(state: AgentState, name: str, action: str) -> bool:
    """Two schoolgirls, we, or classmate-together beats keep both girls."""
    if not grounding._joint_presence(action) and not re.search(
        r"(?i)\b(?:schoolgirls?|classmates?)\b|女同学|同学", action or ""
    ):
        return False
    blob = f"{name} {_character_role(state, name)}"
    return bool(
        grounding.classmate_name(name)
        or name == grounding._narrator_bible_name(state)
        or re.search(r"(?i)\b(?:girl|daughter|classmate|schoolgirl)\b|女孩|女儿|同学", blob)
    )


def _pronoun_stages_person(state: AgentState, spec: PagePanelSpec, name: str, action: str) -> bool:
    """A lone gendered pronoun keeps the only matching person in the shot."""
    shot = spec.shot_decision
    if shot is None:
        return False
    gender = _person_gender(state, spec, name)
    if gender == "male" and re.search(r"(?i)\b(?:he|him|his)\b", action or ""):
        males = [
            other
            for other in shot.people
            if _person_gender(state, spec, other) == "male" and not _background_cast_label(other)
        ]
        return males == [name]
    if gender == "female" and re.search(r"(?i)\b(?:she|her|hers)\b", action or ""):
        females = [
            other
            for other in shot.people
            if _person_gender(state, spec, other) == "female" and not _background_cast_label(other)
        ]
        return females == [name]
    return False


def _planned_pronoun_stages_person(
    state: AgentState, spec: PagePanelSpec, name: str, action: str
) -> bool:
    """A gendered pronoun still stages the planned addressee beside another person."""
    planned = _planned_panel_names(state, spec)
    narrator = grounding._narrator_bible_name(state)
    if name not in planned and name != narrator:
        return False
    gender = _person_gender(state, spec, name)
    blob = action or ""
    if gender == "female" and re.search(r"(?i)\b(?:she|her|hers)\b|她", blob):
        return True
    if gender == "male" and re.search(r"(?i)\b(?:he|him|his)\b|他", blob):
        return True
    return False


def _unlisted_actor_stages_person(
    state: AgentState, spec: PagePanelSpec, name: str, action: str
) -> bool:
    """An unlisted romanized actor keeps the remaining planned bible person."""
    shot = spec.shot_decision
    if shot is None or name not in shot.people:
        return False
    actor = _NAMED_ACTOR.search(action or "")
    if actor is None:
        return False
    token = actor.group(0).split()[0]
    known = {card.name for card in state.characters} | set(state.bible)
    if token in known or any(mentions(token, known_name) for known_name in known):
        return False
    others = [other for other in shot.people if other != name and not _background_cast_label(other)]
    planned = {
        grounding._canonical_name((raw or "").split("@", 1)[0], grounding._name_index(state))
        or (raw or "").split("@", 1)[0]
        for raw in spec.characters
    }
    return name in planned and all(
        _cast_person_depicted(state, spec, other, action)
        or _person_has_evidence(state, spec, other)
        for other in others
    )


def _person_staged_for_cast_drop(
    state: AgentState, spec: PagePanelSpec, name: str, action: str
) -> bool:
    """True when drop must keep this person: evidenced, depicted, or still staged."""
    if _background_cast_label(name):
        return True
    person_tag = _shot_person_tag(spec.shot_decision, name)
    if (
        person_tag
        and _label_in_action(person_tag, action)
        and not _person_labels_absent(state, name, action, spec=spec)
    ):
        return True
    if (
        _person_has_evidence(state, spec, name)
        or _cast_person_depicted(state, spec, name, action)
        or _grounded_evidence_keeps(state, spec, name)
        or _short_alias_in_action(state, name, action)
        or _joint_schoolgirl_staged(state, name, action)
        or _pronoun_stages_person(state, spec, name, action)
        or _unlisted_actor_stages_person(state, spec, name, action)
        or (
            _action_references_bible_name(state, name, action)
            and not _person_labels_absent(state, name, action)
        )
    ):
        return True
    role = _character_role(state, name)
    role_scan = re.sub(r"(?i)\b(?:letter_writer|letter_reader)\b", " ", role or "")
    stop = {"the", "old", "and", "with", "from", "letter", "reader", "famous", "voice"}
    if any(
        token.casefold() not in stop and _label_in_action(token, action)
        for token in re.findall(r"[A-Za-z]{4,}|[\u3400-\u9fff]{2,}", role_scan)
    ):
        return True
    shot = spec.shot_decision
    individuals = [
        other
        for other in (shot.people if shot is not None else {})
        if not _background_cast_label(other)
    ]
    return individuals == [name]


def _drop_possessive_only_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop a person whose only mention is a possessive or spatial reference."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = (
        f"{spec.action or ''} {shot.action or ''} {spec.setting_ref or ''} {shot.setting or ''}"
    )
    bed_child = _bed_child_bible_name(state)
    action_only = " ".join(part for part in (spec.action, shot.action) if part)
    depicted_bed_child = bool(
        bed_child
        and _BED_CHILD_ACTION.search(action_only)
        and re.search(r"(?i)\b(?:boy|son|child)\b|男孩|孩子", action_only)
        and not _child_out_of_frame(action_only)
    )
    dropped = [
        name
        for name in list(shot.people)
        if not _background_cast_label(name)
        and not (depicted_bed_child and name == bed_child)
        and (
            _person_labels_absent(state, name, action, spec)
            or grounding._explicitly_absent(name, action, grounding._name_index(state))
            or grounding.depicted_role(name, action, grounding._name_index(state)) == "offscreen"
        )
    ]
    if not dropped:
        extras = [
            name
            for name in list(shot.people)
            if name.casefold() in {"neighbor", "neighbour", "邻居"}
            and not _label_physically_present(name, action)
        ]
        dropped = extras
    if not dropped:
        return False
    remaining = [name for name in shot.people if name not in dropped]
    if not remaining:
        return False
    labels = []
    for name in dropped:
        labels.extend([name, *_planned_labels(state, name), *_person_tag_labels(spec, name)])
    for name in dropped:
        _drop_shot_person(spec, name)
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    shot.action = _strip_dropped_cast_from_action(shot.action or spec.action, labels) or shot.action
    spec.action = _strip_dropped_cast_from_action(spec.action, labels) or spec.action
    return True


def _drop_ungrounded_undepicted_cast(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop extras with no person_evidence and no depiction when another person is kept."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    kept = {name for name in shot.people if _person_staged_for_cast_drop(state, spec, name, action)}
    bed_child = _bed_child_bible_name(state)
    if (
        bed_child
        and bed_child in shot.people
        and bed_child not in kept
        and _BED_CHILD_ACTION.search(action)
        and not _child_out_of_frame(action)
        and re.search(
            r"(?i)\b(?:boy|son|child)\b[^.;]{0,40}\b(?:lies|lying|lay)\b"
            r"|\b(?:lies|lying|lay)\b[^.;]{0,40}\b(?:boy|son|child)\b"
            r"|\bwith the (?:boy|son|child)\b"
            r"|\bchild'?s\s+bed\b[^.;]{0,40}\b(?:small\s+body|little\s+body|body|form|figure)\b"
            r"|\b(?:small|little|tiny|still)\s+body\b[^.;]{0,40}\b(?:beneath|under|on|in)\b[^.;]{0,30}\b(?:linen|sheets?|blanket|bed|cover|shroud)\b",
            action,
        )
    ):
        kept.add(bed_child)
    if _deathbed_action_panel(spec, shot) and bed_child and bed_child in kept:
        planned = {(raw or "").split("@", 1)[0].strip() for raw in spec.characters if raw}
        narrator = grounding._narrator_bible_name(state)
        for name in shot.people:
            if name in planned and (
                name == narrator or narrator_variant_name(name) or _mother_clone_name(state, name)
            ):
                kept.add(name)
    # A planned child already in this shot stays when the English action or
    # setting stages the child by possessive ("child's bed", "child's small
    # clenched hand"). Only an existing planned child is kept; none is invented.
    en_blob = " ".join(
        part for part in (spec.action, shot.action, spec.setting_ref, shot.setting) if part
    )
    if _EN_CHILD_POSSESSIVE_STAGE.search(en_blob):
        planned_tags = {
            (raw or "").split("@", 1)[0].strip(): (raw or "").partition("@")[2].strip().lower()
            for raw in spec.characters
            if raw
        }
        for name, person in shot.people.items():
            if name in kept or name not in planned_tags:
                continue
            child_named = bool(re.search(r"儿子|男孩|child|boy|son", name, re.I)) or (
                bed_child and name == bed_child
            )
            if child_named and (
                planned_tags[name] in {"child", "teen"} or (person.stage or "") == "child"
            ):
                kept.add(name)
    if not kept:
        return False
    dropped = [name for name in list(shot.people) if name not in kept]
    if not dropped:
        return False
    for name in dropped:
        _drop_shot_person(spec, name)
    spec.resolved_cast = {key: value.model_copy(deep=True) for key, value in shot.people.items()}
    return True


def _with_bible_anchors(
    state: AgentState,
    name: str,
    person: PanelPerson,
    *,
    moment: str = "",
    sole: bool = False,
) -> PanelPerson:
    """Put bible stage anchors on the draw prompt without rewriting the shot."""
    row = bible_row(state, name)
    filled = person.model_copy(deep=True)
    if row is None:
        for field in ("face", "hair", "outfit"):
            if grounding._narrative_look(getattr(filled, field)):
                setattr(filled, field, "")
        return _unprofiled_identity_cues(name, filled)
    shared = filled.stage not in YOUNG
    for field, mapping, fallback in (
        ("face", row.stage_faces, row.face_lock),
        ("hair", row.stage_hair, row.hair_lock),
        ("outfit", row.stage_outfits, row.outfit_lock),
    ):
        current = getattr(filled, field)
        if _is_placeholder_lock(current):
            current = ""
            setattr(filled, field, "")
        narrative = grounding._narrative_look(current)
        fallback = _clean_bible_lock(field, fallback, state.style_guide)
        value = _timed_lock(
            mapping,
            fallback if field != "face" or filled.stage not in YOUNG else "",
            filled,
            shared=shared,
            cross_timeline=field == "hair" or (field == "face" and filled.stage not in YOUNG),
        )
        value = _clean_bible_lock(field, value, state.style_guide)
        if field in {"face", "hair"}:
            if value and not grounding._narrative_look(value):
                if field == "face":
                    value = strip_age_phrases(value)
                    value = _strip_adult_face_for_young_stage(filled.stage, value)
                value = sanitize_stage_look(filled.stage, field, value)
                setattr(filled, field, value)
            elif narrative:
                setattr(filled, field, "")
            elif field == "face" and filled.stage in YOUNG:
                filled.face = _strip_adult_face_for_young_stage(filled.stage, filled.face)
            continue
        if field == "outfit" and current:
            if outfit_is_hair_description(current):
                if not (filled.hair or "").strip():
                    filled.hair = current
                current = ""
                setattr(filled, field, "")
            elif stage_incompatible_outfit(current, stage=filled.stage, role=row.role):
                current = ""
                setattr(filled, field, "")
            else:
                cleaned = strip_transient_look("outfit", current)
                if cleaned != current:
                    setattr(filled, field, cleaned)
                    current = cleaned
        if current and not narrative:
            continue
        if not current:
            locked = _timed_lock(mapping, fallback, filled, shared=True)
        elif narrative:
            locked = _timed_lock(mapping, fallback, filled, shared=True) or ""
        else:
            continue
        if field == "outfit" and (
            not locked
            or _is_placeholder_lock(locked)
            or stage_incompatible_outfit(locked, stage=filled.stage, role=row.role)
        ):
            locked = _outfit_stage_fallback(state, name, filled, mapping, fallback)
        if locked and not grounding._narrative_look(locked):
            if field == "outfit":
                locked = strip_transient_look("outfit", locked)
                locked = sanitize_stage_look(filled.stage, "outfit", locked, role=row.role)
            if locked:
                setattr(filled, field, locked)
        elif narrative:
            setattr(filled, field, "")
    filled = _neutral_adult_looks(state, name, filled)
    filled.outfit = _gendered_outfit(state, name, filled)
    if (state.era or "").strip() and (
        not (filled.outfit or "").strip() or _is_placeholder_lock(filled.outfit)
    ):
        filled.outfit = _outfit_stage_fallback(
            state,
            name,
            filled,
            row.stage_outfits if row is not None else {},
            row.outfit_lock if row is not None else "",
        )
    if filled.stage in {"adult", "elder"} and (
        _young_stage_look(state, name, filled.outfit)
        or stage_incompatible_outfit(
            filled.outfit, stage=filled.stage, role=row.role if row is not None else ""
        )
    ):
        filled.outfit = _outfit_stage_fallback(
            state,
            name,
            filled,
            row.stage_outfits if row is not None else {},
            row.outfit_lock if row is not None else "",
        ) or default_outfit_for_era(state.era, state.style_guide)
    filled.outfit = _prefer_shot_garment(state, name, filled, moment, sole=sole)
    if outfit_is_hair_description(filled.outfit):
        row = bible_row(state, name)
        filled.outfit = repair_outfit_lock(
            "",
            era=state.era,
            style_guide=state.style_guide,
            canonical_name=name,
            gender=(row.gender if row is not None and row.gender in {"male", "female"} else ""),
        )
    if _barefoot_action(moment):
        filled.outfit = _strip_footwear_clauses(filled.outfit)
    else:
        # A bible outfit that records one cold night scene ("bare feet in cold;
        # no blanket") must not make every panel of that stage barefoot.
        filled.outfit = _strip_scene_barefoot_clauses(filled.outfit)
    if _deathbed_white_shirt(moment) and filled.stage == "child":
        filled.outfit = "white shirt"
    if (
        filled.stage in {"adult", "elder"}
        and _GRIEVING_MOTHER_SCENE.search(moment or "")
        and (
            narrator_variant_name(name)
            or _mother_clone_name(state, name)
            or (filled.gender or "") == "female"
        )
        and "white shirt" in (filled.outfit or "").casefold()
    ):
        filled.outfit = _MOURNING_OUTFIT
    _drop_conflicting_present_age(filled)
    return filled


def _unprofiled_extra(name: str) -> bool:
    blob = name or ""
    return bool(
        re.search(r"同学|女仆|男仆|女孩|男孩|少女|少年", blob)
        or re.search(r"(?i)\b(?:girl|boy|classmate|maid)\b", blob)
    )


def _unprofiled_identity_cues(name: str, person: PanelPerson) -> PanelPerson:
    """Give an unprofiled extra explicit gender and youth cues."""
    filled = person.model_copy(deep=True)
    if filled.gender not in {"male", "female"}:
        inferred = infer_gender(name=name, role=filled.label or name, face_lock=filled.face)
        if inferred in {"male", "female"}:
            filled.gender = inferred
    if not _unprofiled_extra(name):
        return filled
    stage = filled.stage or ""
    if stage not in YOUNG:
        return filled
    female = filled.gender == "female"
    classmate = "同学" in (name or "") or "classmate" in (name or "").casefold()
    if stage == "teen":
        if classmate and female:
            youth = "13-year-old schoolgirl, petite youth build"
        elif classmate:
            youth = "13-year-old schoolboy, petite youth build"
        elif female:
            youth = "13-year-old girl, petite youth build"
        else:
            youth = "13-year-old boy, petite youth build"
        garment = "simple period dress" if female else "simple period clothes"
    else:
        youth = "small child, petite youth build"
        garment = "simple child's period clothes"
    if not filled.face:
        filled.face = youth
    elif youth.split(",", 1)[0] not in filled.face:
        filled.face = f"{youth}, {filled.face}"
    if not filled.outfit:
        filled.outfit = garment
    if filled.age is None and stage == "teen":
        filled.age = 13
    elif filled.age is None and stage == "child":
        filled.age = 8
    return filled


_YOUNG_LOOK = re.compile(
    r"(?i)\b(?:youthful|youth|no age lines|early teens|small (?:girl|boy)|"
    r"child(?:'s|ren's)?|schoolgirl|schoolboy|teen(?:age|ager)?|girl|"
    r"school\s+(?:attire|uniform|smock|dress|pinafore|outfit|clothes|clothing)|"
    r"student\s+(?:attire|uniform|outfit)|"
    r"teen facial proportions|child facial proportions|"
    r"(?:boy|girl|child|children)(?:'s)?\s+(?:clothes|clothing|outfit|garments?|attire)|"
    r"boyish\s+(?:clothes|clothing|outfit))\b"
    r"|稚气|幼小|无皱纹|少女|女孩|童装|男童装|女童装|校服|学生装|学生制服"
)
_ADULT_FACE_CUES = "adult facial proportions, mature adult face"


def _young_stage_keys(state: AgentState, name: str) -> set[str]:
    row = bible_row(state, name)
    if row is None:
        return set()
    keys = set()
    for mapping in (row.stage_faces, row.stage_hair, row.stage_outfits):
        for key in mapping or {}:
            stage = (key or "").split("@", 1)[0].strip().lower()
            if stage in YOUNG:
                keys.add(stage)
    return keys


def _young_stage_look(state: AgentState, name: str, value: str) -> bool:
    text = (value or "").strip()
    if not text:
        return False
    if _YOUNG_LOOK.search(text):
        return True
    row = bible_row(state, name)
    if row is None:
        return False
    for mapping in (row.stage_faces, row.stage_hair, row.stage_outfits):
        for key, stored in (mapping or {}).items():
            stage = (key or "").split("@", 1)[0].strip().lower()
            if stage in YOUNG and (stored or "").strip() == text:
                return True
    young = _young_stage_keys(state, name)
    stages = set(grounding.bible_stages(state, name))
    return bool(young) and (row.outfit_lock or "").strip() == text and young == stages


def _adult_face_cues(state: AgentState, name: str) -> str:
    """Adult facial cues that never keep a girl, child, or teen descriptor."""
    row = bible_row(state, name)
    if row is not None:
        for key in ("adult@present", "adult@past", "adult"):
            stored = ((row.stage_faces or {}).get(key) or "").strip()
            if stored and not _is_placeholder_lock(stored) and not _YOUNG_LOOK.search(stored):
                return stored
        locked = (row.face_lock or "").strip()
        if locked and not _is_placeholder_lock(locked) and not _YOUNG_LOOK.search(locked):
            return locked
    return _ADULT_FACE_CUES


def _neutral_adult_looks(state: AgentState, name: str, person: PanelPerson) -> PanelPerson:
    """An adult shot must not inherit a child-only face, build, or wardrobe."""
    if person.stage not in {"adult", "elder"}:
        return person
    stages = grounding.bible_stages(state, name)
    young_only = bool(stages) and stages <= YOUNG
    filled = person.model_copy(deep=True)
    if young_only or _young_stage_look(state, name, filled.face):
        filled.face = _adult_face_cues(state, name)
    row = bible_row(state, name)
    if (
        young_only
        or _young_stage_look(state, name, filled.outfit)
        or stage_incompatible_outfit(
            filled.outfit, stage=filled.stage, role=row.role if row is not None else ""
        )
    ):
        filled.outfit = (
            _outfit_stage_fallback(
                state,
                name,
                filled,
                row.stage_outfits if row is not None else {},
                row.outfit_lock if row is not None else "",
            )
            if row is not None and not young_only
            else ""
        ) or default_outfit_for_era(state.era, state.style_guide)
    if _young_stage_look(state, name, filled.hair):
        filled.hair = strip_age_phrases(filled.hair)
    return filled


_MATURE_FEMALE_PARENT_RE = re.compile(
    r"(?i)\b(?:mother|stepmother|widow|mom|mama)\b|母亲|妈妈|继母|寡妇"
)
_MATURE_MALE_PARENT_RE = re.compile(r"(?i)\b(?:father|stepfather|dad|papa)\b|父亲|爸爸|继父")
_MATURE_MOTHER_CUE = (
    "mature middle-aged woman around 38-45 years old, visibly older adult facial "
    "structure with mature features, distinctly older than a teenager"
)
_MATURE_MOTHER_HAIR_CUE = (
    "mature adult hair styled in a neat pinned bun or chignon, distinctly different "
    "from any teen's hairstyle"
)
_MATURE_FATHER_CUE = (
    "mature middle-aged man around 40-50 years old, visibly older adult facial "
    "structure with mature features, distinctly older than a teenager"
)


def _mature_parent_gender(person: PanelPerson, *, name: str = "", role: str = "") -> str:
    """Identify an adult parent who needs an explicit mature-age cue to avoid teen cloning."""
    if (person.stage or "") != "adult":
        return ""
    if person.age is not None and person.age < 30:
        return ""
    # Check primary identity labels; avoid matching a narrator whose role merely mentions family.
    blob = " ".join(part for part in (name, person.label, person.depicted_role, role) if part)
    if _MATURE_FEMALE_PARENT_RE.search(blob) and person.gender != "male":
        return "female"
    if _MATURE_MALE_PARENT_RE.search(blob) and person.gender != "female":
        return "male"
    return ""


def _appearance(
    person: PanelPerson,
    *,
    reviewing: bool = False,
    face_visible: bool = True,
    distant: bool = False,
    name: str = "",
    role: str = "",
) -> str:
    parts = [f"timeline: {person.timeline}"]
    if person.depicted_role:
        parts.append(f"depicted as: {_english_identity_look(person.depicted_role)}")
    if person.focus:
        parts.append(f"shot focuses on this person's {person.focus}")
    if person.age is not None and not (
        person.timeline == "past" and person.stage in {"child", "teen"}
    ):
        young_stage = person.stage in {"child", "teen"}
        adult_age = grounding.stage_for_grounded_age(person.age) not in {"child", "teen"}
        if not (young_stage and adult_age):
            grounding.enforce_age_stage(person)
    elderly = _elderly_subject(person, name=name, role=role)
    mature_parent = (
        ""
        if reviewing or distant or elderly
        else _mature_parent_gender(person, name=name, role=role)
    )
    if person.stage:
        parts.append(f"stage: {person.stage}")
    if (person.stage or "") == "teen" and not distant:
        parts.append(_TEEN_STAGE_CUE)
    elif mature_parent == "female":
        parts.append(_MATURE_MOTHER_CUE)
        if not (person.hair or "").strip():
            parts.append(_MATURE_MOTHER_HAIR_CUE)
    elif mature_parent == "male":
        parts.append(_MATURE_FATHER_CUE)
    if distant:
        if elderly:
            parts.append(
                "elderly figure in their 60s-70s, distinctly older posture and weathered features"
            )
        else:
            parts.append("distant figure, era-appropriate silhouette")
    elif person.age is not None and 0 < person.age < 120:
        time = "present-day" if person.timeline == "present" else person.timeline
        parts.append(
            f"age: about {person.age} ({time})" if reviewing else f"about {person.age} years old"
        )
        if not reviewing and face_visible:
            parts.append(_age_cue(person))
    if reviewing and person.gender in {"male", "female"}:
        parts.append(f"gender: {person.gender} (locked)")
    if elderly and not distant:
        parts.append(_elderly_face_cue(person))
    fields = ("hair", "outfit") if distant else ("face", "hair", "outfit")
    for field in fields:
        raw_val = getattr(person, field) or ""
        if field == "outfit" and raw_val:
            raw_val = strip_transient_look("outfit", raw_val)
        value = _english_identity_look(raw_val)
        if field == "hair" and value:
            value = _strip_invented_hair_hedge(value)
        if value and (
            _is_invalid_outfit_lock(value) if field == "outfit" else _is_placeholder_lock(value)
        ):
            value = ""
        if value:
            parts.append(f"{field}: {value}")
        elif reviewing and field == "hair":
            parts.append("hair: not stated (do not infer a color)")
        elif reviewing and field == "outfit":
            parts.append("outfit: not stated (any era-appropriate clothing is acceptable)")
        elif elderly and field == "face" and not distant:
            parts.append(f"face: {_elderly_face_cue(person)}")
        elif elderly and field == "hair":
            parts.append("hair: white-gray hair")
    return "; ".join(part for part in parts if part)


def _scene_place_terms(text: str) -> set[str]:
    lowered = (text or "").casefold()
    return {word for word in _SCENE_PLACE_WORDS if re.search(rf"\b{re.escape(word)}\b", lowered)}


_EXTRA_PERSON_NOTE_RE = re.compile(
    r"(?i)\b(?:extra|additional|unplanned|third)\s+"
    r"(?:person|child|figure|boy|girl|man|woman)\b|多出|额外"
)
_MISSING_NAMED_NOTE_RE = re.compile(
    r"(?i)\b(?:not visible|not shown|missing|absent|replaced by|instead of)\b"
)
_AGE_STAGE_DEFECT = re.compile(
    r"(?i)\b(?:wrong (?:age|stage)|(?:age|stage) mismatch|too (?:young|old))\b"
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


def _has_unnegated_match(pattern: re.Pattern[str], text: str) -> bool:
    """A match inside "no extra person" / "not Latin cursive" is not a defect."""
    haystack = text or ""
    for match in pattern.finditer(haystack):
        start = max(0, match.start() - 40)
        prefix = re.split(r"[.;,，。；\n]|\bbut\b", haystack[start : match.start()], flags=re.I)[-1]
        if _NEGATION_RE.search(prefix):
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
_REDRAW_STAGE_CLAIM_RE = re.compile(
    r"(?i)\b\d{1,3}[-\s]?(?:year|yr)s?[-\s]?old\b"
    r"|\b(?:child|teen(?:ager)?|adolescent|grown[- ]?up|adult|elder(?:ly)?)\b"
    r"|\d{1,3}\s*岁|[一二三四五六七八九十]{1,3}\s*岁"
    r"|儿童|孩童|小孩|少女|少年|成年|成人|老人"
)
# "age ~13-15" and "13 to 15" name an age without writing "years old" or 岁.
_REDRAW_AGE_RANGE_RE = re.compile(
    r"(?i)\bage\s*[~≈大约约]*\s*\d{1,3}\s*[-–—~到至]\s*\d{1,3}"
    r"|\b(?:about|around|age|aged|looks|appears)\s*[~≈]?\s*\d{1,3}\s*(?:[-–—]|to)\s*\d{1,3}\b"
)
_REDRAW_YOUNG_WORD_RE = re.compile(r"(?i)\byoung(?:er|-looking)?\b|年轻")
_REDRAW_BIBLE_RE = re.compile(
    r"(?i)\b(?:visual\s+bible|bible\s+row|match(?:es|ing)?\s+the\s+(?:visual\s+)?bible|"
    r"outfit\s+matches)\b|视觉圣经|圣经"
)
_STYLE_BAN_TOPICS: dict[str, re.Pattern[str]] = {
    "smoking": re.compile(
        r"(?i)\bcigarette\b|\bcigar\b|\bpipe\b|\bsmok(?:e|ing)\b|\btobacco\b"
        r"|雪茄|香烟|吸烟|抽烟"
    ),
    "nudity": re.compile(r"(?i)\bnud(?:e|ity)\b|\bnaked\b|裸体|裸"),
    "sexual content": re.compile(r"(?i)\bsexual\b|\berotic\b|色情|性内容"),
    "graphic violence": re.compile(r"(?i)\bgore\b|\bgraphic violence\b|\bblood spray\b|血腥|断肢"),
    "alcohol": re.compile(r"(?i)\balcohol\b|\bwhisk(?:e)?y\b|\bwine\b|\bbeer\b|酒精|威士忌"),
}
_STYLE_BAN_SENTENCE = re.compile(r"(?i)\b(?:no|avoid|avoiding|without)\b")


def _style_ban_patterns(style: str) -> list[re.Pattern[str]]:
    """Action terms contradicted by an explicit style prohibition."""
    patterns: list[re.Pattern[str]] = []
    for sentence in re.split(r"[.;\n]", style or ""):
        if not _STYLE_BAN_SENTENCE.search(sentence):
            continue
        for topic, pattern in _STYLE_BAN_TOPICS.items():
            if re.search(rf"(?i)\b{re.escape(topic)}\b", sentence):
                patterns.append(pattern)
    return patterns


def _without_style_bans(text: str, style: str) -> str:
    patterns = _style_ban_patterns(style)
    if not patterns or not text:
        return text
    clauses = [
        clause.strip(" ,;，；")
        for clause in re.split(r"[,;，；]|\s+and\s+", text)
        if clause.strip(" ,;，；")
    ]
    kept = [clause for clause in clauses if not any(p.search(clause) for p in patterns)]
    return ", ".join(kept)


def _filter_redraw_note(state: AgentState, spec: PagePanelSpec, note: str) -> str:
    """Let a redraw note correct the panel without restoring the card's scene."""
    if spec.shot_decision and spec.shot_decision.grounded:
        return ""
    text = (note or "").strip()
    if not text:
        return ""
    known = {character.name: character for character in state.characters}
    card_terms: set[str] = set()
    for name in spec.characters:
        character = known.get(name)
        if character is not None:
            card_terms |= _scene_place_terms(character.l1_prompt)
    hide_head = not _stated_hair_color(state, spec)
    cast = _resolve_cast(state, spec)
    scene_action = spec.shot_decision.action if spec.shot_decision is not None else spec.action
    panel_terms = _scene_place_terms(f"{spec.setting_ref} {scene_action}")
    panel_text = f"{spec.setting_ref} {scene_action}".replace("’", "'").replace("‘", "'")
    scene_people = {match.group(0).casefold() for match in _PERSON_NOUN_RE.finditer(panel_text)}
    kept: list[str] = []
    for clause in _split_clauses(text):
        if any(person.focus or person.depicted_role for person in cast.values()):
            if re.search(
                r"(?i)\b(?:her|his|him|he|she|crop|hide|exclude|obscure)\b|他|她|遮挡|裁掉", clause
            ):
                continue
            if any(mentions(clause, name) for name in spec.characters if name not in cast):
                continue
        if re.search(r"(?i)\b(?:identity|stage|timeline|face|hair|outfit)\s*:", clause):
            continue
        # The resolved age, stage, and outfit are the authority. A note must
        # not install another age, another life stage, or another outfit.
        if _REDRAW_STAGE_CLAIM_RE.search(clause) or _REDRAW_AGE_RANGE_RE.search(clause):
            continue
        if (
            _REDRAW_YOUNG_WORD_RE.search(clause)
            and any(person.stage in {"adult", "elder"} for person in cast.values())
            and not any(person.stage in YOUNG for person in cast.values())
        ):
            continue
        if (
            _REDRAW_BIBLE_RE.search(clause)
            or _clause_replaces_outfit(clause, cast)
            or _clause_inserts_other_clothing(clause, cast)
        ):
            continue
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
        # A quotation stripped out of a note leaves a broken instruction.
        # "keep the coat" and "keep the face" are long enough to stay.
        letters = re.sub(r"[^A-Za-z0-9\u3400-\u9fff]", "", clause)
        if len(letters) < 8:
            continue
        if re.fullmatch(r"(?i)\s*(?:redraw|fix|instruction|note)\s*:?\s*", clause):
            continue
        kept.append(clause)
    return ", ".join(kept)


_WEAR_OBJECT_RE = re.compile(
    r"(?i)\b(?:wear|wears|wearing|wore|put on|change into|dressed in|clad in)\s+(.+)$"
)
_WEAR_OBJECT_ZH_RE = re.compile(r"(?:穿上|穿着|换上|改穿)(.+)$")


def _clause_inserts_other_clothing(clause: str, cast: dict[str, PanelPerson]) -> bool:
    """A wear verb's object is clothing only when the shot chose that clothing.

    The object is whatever the verb takes. A garment noun list is not the test.
    An empty outfit means the shot chose no clothing, so the object is an insertion.
    """
    match = _WEAR_OBJECT_RE.search(clause or "")
    obj = (match.group(1) if match else "") or ""
    if not obj:
        found = _WEAR_OBJECT_ZH_RE.search(clause or "")
        obj = found.group(1) if found else ""
    words = _outfit_content_words(obj)
    if not words:
        return False
    decided: set[str] = set()
    for person in cast.values():
        decided |= _outfit_content_words(person.outfit)
    if not decided:
        return True
    return not words <= decided


def _clause_replaces_outfit(clause: str, cast: dict[str, PanelPerson]) -> bool:
    """True when a note tells the artist to wear a garment this scene did not decide."""
    if not re.search(r"(?i)\b(?:in|wearing|wears|wore|dressed in|clad in)\b", clause or ""):
        return False
    outfits = " ".join(person.outfit for person in cast.values() if person.outfit).casefold()
    for match in _GARMENT_PHRASE_RE.finditer(clause or ""):
        phrase = re.sub(r"\s+", " ", match.group(0)).strip().casefold()
        if phrase and phrase not in outfits:
            return True
    return False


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
        r"(?is)(?:[;,]\s*)?\bthe\s+main\s+(?:panel|frame|image|scene)\s+"
        r"(?:keeps?|shows?|holds?|retains?|remains?)[^.;]*",
        "",
        text,
    )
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
    # "fill the frame" and "into the frame" are the picture, not a layout
    # instruction. Drop a frame word only when it names the page or the border.
    text = re.sub(
        r"(?i)\b(?:letter\s+page|comic[- ]page|panel\s+borders?|gutters?|"
        r"sub-?panels?|split\s+panels?|collage)\b"
        r"|\b(?:panel|page|comic|border)\s+frames?\b",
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
    r"(?i)\b(servant|maid|butler|valet|waiter|waitress|driver|coachman|clerk|"
    r"shopkeeper|guard|soldier|doctor|nurse|mother|father|stepfather|wife|"
    r"older man|old man|count|countess|"
    r"factory owner|accountant|widow|neighbor|neighbour|guest|porter|couple|"
    r"crowd|child|son|daughter|boy|girl)\b|仆人|女仆|男仆|管家|侍者|司机|"
    r"店员|门房|医生|护士|母亲|父亲|继父|妻子|老婆|伯爵|工厂主|会计|寡妇|邻居|客人|人群|"
    r"孩子|儿子|女儿|男孩|女孩"
)
_PERSON_FAMILIES: dict[str, tuple[str, ...]] = {
    "servant": ("servant", "butler", "valet", "maid", "仆", "管家"),
    "valet": ("servant", "butler", "valet", "仆", "管家"),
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
    "wife": ("wife", "妻子", "老婆"),
    "妻子": ("wife", "妻子", "老婆"),
    "老婆": ("wife", "妻子", "老婆"),
    "stepfather": ("stepfather", "older man", "old man", "继父", "上了年纪"),
    "older man": ("stepfather", "older man", "old man", "继父", "上了年纪", "商人"),
    "old man": ("stepfather", "older man", "old man", "继父", "上了年纪"),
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
    setting: str = "",
) -> tuple[list[str], list[str]]:
    """People the action/setting stages outside the plan's character list.

    Returns known character names (with identities available) and generic role
    words that have no matching cast row. The caller must not then claim the
    listed names are the only people.
    """
    text = _single_scene(action or "", set())
    setting_clean = _single_scene(setting or "", set())
    scene_text = f"{setting_clean} {text}".strip()
    lowered = text.casefold()
    if not lowered.strip() and not (setting or "").strip():
        return [], []
    listed_keys = {name.split("@", 1)[0].casefold() for name in listed}
    people = _person_texts(state)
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
        if mentions(text, name) and _label_physically_present(name, text):
            extra_names.append(name)
    for match in _EXTRA_PERSON_RE.finditer(scene_text):
        token = match.group(0).casefold()
        after = scene_text[match.end() :]
        if re.match(r"(?:['’]s|的)", after):
            # Body-part possessives ("the mother's hand") still stage the owner.
            if grounding._mention_kind(scene_text, match.start(), match.end()) != "subject":
                continue
        before = scene_text[max(0, match.start() - 24) : match.start()]
        if re.search(
            r"(?i)(?:outside|across from|beside|near|past|opposite)\s+(?:the\s+)?$", before
        ):
            continue
        if young_role(token) or token in extra_tokens:
            continue
        # The token may describe a listed character directly (e.g. 继父 -> father, 母亲 -> mother).
        if any(_family(listed_name, token) for listed_name in listed_keys):
            continue
        if any(_family(role, token) for name, role in people if name.casefold() in listed_keys):
            continue
        if len(listed) == 1 and token in {"mother", "father", "widow"}:
            listed_name = listed[0].split("@", 1)[0]
            listed_role = " ".join(
                role for name, role in people if name.casefold() == listed_name.casefold()
            )
            if _family(listed_role, token) or _family(listed_name, token):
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
        elif any(
            _family(role, token)
            for name, role in people
            if name in extra_names or name.casefold() in listed_keys
        ):
            continue
        else:
            extra_tokens.append(token)
    return extra_names, extra_tokens


def _cjk_source(state: AgentState) -> bool:
    return source_lettering_script(state.read_text() or state.source_text) in {"cjk", "mixed"}


def _cjk_lettering(state: AgentState) -> bool:
    """Prompt marks follow the era when it is known, otherwise the source script."""
    era = (state.era or "").strip()
    if era:
        if _has_cjk(era):
            return True
        if re.search(r"[A-Za-z]", era):
            return False
    return _cjk_source(state)


def _script_rule(state: AgentState) -> str:
    return _SCRIPT_RULE if _cjk_lettering(state) else _HORIZONTAL_SCRIPT_RULE


_MARK_DESCRIPTION_RE = re.compile(
    r"(?i)\b(?:indecipherable|illegible|unreadable|abstract|brush marks?|"
    r"handwriting-style marks?|dense(?:\s+\w+){0,3}\s+marks?|"
    r"blurry|gibberish|weathered|texture|smudge)\b"
    r"|无法辨认|不可读|手写痕迹|难以辨认|模糊"
)
_READABLE_LATIN_RE = re.compile(r"[A-Za-z]{2,}")
_READABLE_CJK_RE = re.compile(r"[\u3400-\u9fff]{2,}")


_DECORATIVE_CURSIVE_RE = re.compile(
    r"(?i)\b(?:clear |decorative |illegible |unreadable |dark[- ]ink )?"
    r"(?:cursive(?: handwriting)?(?: lines| strokes)?|"
    r"handwriting(?: lines| strokes)?|ink (?:lines|strokes)|decorative script)\b"
)


def _decorative_cursive_text(text: str) -> bool:
    """Decorative cursive descriptions are paper texture, not readable words."""
    blob = (text or "").strip()
    if not blob or not _DECORATIVE_CURSIVE_RE.search(blob):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", blob)
    if any(
        _READABLE_LATIN_RE.search(item)
        or _READABLE_CJK_RE.search(item)
        or re.search(r"\d{2,}", item)
        for item in quoted
        if not _DECORATIVE_CURSIVE_RE.search(item)
    ):
        return False
    remainder = _DECORATIVE_CURSIVE_RE.sub(" ", blob)
    remainder = re.sub(
        r"(?i)\b(?:clear|visible|dark|ink|lines?|strokes?|across|the|stationery|"
        r"letter|envelope|paper|page|pages|on|with|and|of|a|an)\b",
        " ",
        remainder,
    )
    remainder = re.sub(r"[^A-Za-z0-9\u3400-\u9fff]+", "", remainder)
    return not remainder


_CURSIVE_COMPLAINT_RE = re.compile(
    r"(?i)\b(?:cursive|handwriting|ink (?:lines|strokes)|decorative script|"
    r"illegible|unreadable|unlettered|western-style|opening line)\b"
)
_STATIONERY_RE = re.compile(
    r"(?i)\b(?:letters?|envelopes?|manuscripts?|stationery|note[- ]paper|"
    r"letter page|page of the letter)\b"
    r"|信封|信纸|信页|手稿|书信"
)
_STATIONERY_SCRIPT_RE = re.compile(
    r"(?i)wrong handwriting script|"
    r"grounded opening line|"
    r"visible script is|"
    r"western-style cursive|"
    r"latin cursive"
)
_LEGIBLE_STATIONERY_TEXT_RE = re.compile(
    r"(?i)\b(?:speech bubbles?|speech balloons?|captions?)\b"
    r"|对话气泡|"
    r"\bforty-one\s*10\b|"
    r"[\"“「'][^\"”」']*(?:[A-Za-z]{3,}|\d{2,}|[\u3400-\u9fff]{2,})[^\"”」']*[\"”」']"
)
_BLOCKING_READABLE_RE = re.compile(
    r"(?i)\b(?:speech bubbles?|speech balloons?|door (?:signs?|plaques?)|"
    r"nameplates?|plaques?|legible (?:words?|letters?|numbers?)|"
    r"readable (?:words?|letters?|numbers?|text that reads))\b"
    r"|对话气泡|门牌|招牌"
)


def _cursive_only_readable_complaint(text: str) -> bool:
    """True when a readable-text complaint only describes decorative letter cursive."""
    blob = (text or "").strip()
    if not blob:
        return False
    if _BLOCKING_READABLE_RE.search(blob):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", blob)
    if any(
        re.search(r"[A-Za-z]{3,}|\d{2,}|[\u3400-\u9fff]{2,}", item)
        and not _CURSIVE_COMPLAINT_RE.search(item)
        for item in quoted
    ):
        return False
    if _decorative_cursive_text(blob) or _CURSIVE_COMPLAINT_RE.search(blob):
        return not re.search(r"\b[A-Z]{2,}\b", blob)
    if re.search(r"(?i)faint unreadable texture|unreadable texture|illegible texture", blob):
        return not re.search(r"\b[A-Z]{2,}\b", blob)
    return blob.casefold() in {
        "readable text",
        "readable_text",
        "true",
        "readable text in unlettered art",
    }


def _decorative_cursive_script_complaint(text: str) -> bool:
    """True when a complaint only names decorative stationery cursive or its script."""
    blob = (text or "").strip()
    if not blob or _BLOCKING_READABLE_RE.search(blob):
        return False
    if re.search(r"\b[A-Z]{2,}\b", blob):
        return False
    parts = [part.strip() for part in re.split(r"[;；]", blob) if part.strip()]
    allowed = re.compile(
        r"(?i)^(?:readable text in unlettered art|wrong handwriting script|"
        r"readable text|readable_text|"
        r"the chinese letter is drawn with latin cursive handwriting|"
        r"latin cursive(?: handwriting)?)$"
    )
    return bool(parts) and all(
        allowed.search(part)
        or _cursive_only_readable_complaint(part)
        or _decorative_cursive_text(part)
        for part in parts
    )


def _apply_decorative_cursive_exemption(
    spec: PagePanelSpec,
    prompt: str,
    report: PanelReview,
    inspection,
) -> bool:
    """Drop a cursive-only readable_text complaint on a handwritten-letter panel."""
    lines = _prompt_requests_decorative_cursive_lines(spec, prompt)
    stationery = _stationery_panel(spec, prompt)
    if not _prompt_requests_decorative_cursive(spec, prompt) and not lines and not stationery:
        return False

    def exemptable(part: str) -> bool:
        pieces = [item.strip() for item in re.split(r"[;；]", part or "") if item.strip()]
        if len(pieces) > 1:
            return all(exemptable(item) for item in pieces)
        if _cursive_only_readable_complaint(part) or _decorative_cursive_text(part):
            return True
        if stationery and _stationery_script_complaint(part):
            return True
        return bool((lines or stationery) and _decorative_cursive_script_complaint(part))

    complaints = [
        part
        for part in (
            *inspection.readable_text,
            *report.readable_text,
            report.note,
            *report.issues,
            *inspection.defects,
        )
        if part
    ]
    text_complaints = [
        part
        for part in complaints
        if exemptable(part)
        or re.search(r"(?i)readable|legible|text|handwriting|cursive|script", part)
    ]
    if not text_complaints:
        return False
    if not all(exemptable(part) for part in text_complaints):
        return False
    inspection.readable_text = []
    report.readable_text = []
    inspection.defects = [defect for defect in inspection.defects if not exemptable(defect)]
    report.issues = [issue for issue in report.issues if not exemptable(issue)]
    if report.note and exemptable(report.note):
        report.note = ""
    if lines or stationery:
        report.latin_handwriting = False
        inspection.handwriting = None
    return True


_NEWSPAPER_PRINT_RE = re.compile(
    r"(?i)\b(?:indistinct|blurred|blurry|unreadable|illegible|gray|grey)\b"
    r".{0,48}\b(?:print(?:ed)?(?:\s+columns?)?|newspaper|columns?)\b"
    r"|\b(?:newspaper|print(?:ed)?\s+columns?)\b"
    r".{0,48}\b(?:indistinct|blurred|blurry|unreadable|illegible|gray|grey)\b"
)


def _newspaper_print_text(text: str) -> bool:
    """Indistinct newspaper print columns are texture, not readable words."""
    blob = (text or "").strip()
    if not blob or not _NEWSPAPER_PRINT_RE.search(blob):
        return False
    if _BLOCKING_READABLE_RE.search(blob):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", blob)
    if any(
        _READABLE_LATIN_RE.search(item)
        or _READABLE_CJK_RE.search(item)
        or re.search(r"\d{2,}", item)
        for item in quoted
        if not _NEWSPAPER_PRINT_RE.search(item)
    ):
        return False
    remainder = _NEWSPAPER_PRINT_RE.sub(" ", blob)
    remainder = re.sub(
        r"(?i)\b(?:visible|on|the|a|an|of|and|with|columns?|print|newspaper|gray|grey|"
        r"indistinct|blurred|blurry|unreadable|illegible)\b",
        " ",
        remainder,
    )
    remainder = re.sub(r"[^A-Za-z0-9\u3400-\u9fff]+", "", remainder)
    return not remainder


_NEWSPAPER_META_RE = re.compile(
    r"(?i)\b(?:newspaper|folded\s+paper|broadsheet)\b"
    r"|\b(?:print(?:ed)?\s+(?:columns?|lines?|text)|masthead|headline|date\s+on\s+(?:the\s+)?(?:newspaper|paper))\b"
    r"|报纸(?:上|的|表面)?(?:的)?(?:印刷|文字|标题|日期|栏目|字样)"
)


def _newspaper_meta_description(text: str) -> bool:
    """True for an unquoted meta-description of newspaper print rather than transcribed words."""
    blob = (text or "").strip()
    if not blob or not _NEWSPAPER_META_RE.search(blob):
        return False
    if _BLOCKING_READABLE_RE.search(blob):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", blob)
    if any(
        _READABLE_LATIN_RE.search(item)
        or _READABLE_CJK_RE.search(item)
        or re.search(r"\d{2,}", item)
        for item in quoted
        if not _NEWSPAPER_PRINT_RE.search(item)
    ):
        return False
    if re.search(r"\b[A-Z]{2,}\b", blob) or re.search(r"\d{2,}", blob):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:text|print(?:ed)?|lines?|columns?|letters?|words?|headline|masthead|"
            r"header|title|date|marks?|texture|faint|small|tiny|indistinct|blurred|blurry|"
            r"unreadable|illegible|gray|grey|on\s+(?:the\s+)?(?:newspaper|paper))\b"
            r"|印刷|文字|标题|日期|栏目|纹理|模糊|不可读",
            blob,
        )
    )


def _newspaper_print_complaint(text: str) -> bool:
    """True when a readable-text complaint only describes indistinct newspaper print."""
    blob = (text or "").strip()
    if not blob:
        return False
    if _BLOCKING_READABLE_RE.search(blob):
        return False
    if (
        _newspaper_print_text(blob)
        or _NEWSPAPER_PRINT_RE.search(blob)
        or _newspaper_meta_description(blob)
    ):
        return not re.search(r"\b[A-Z]{2,}\b", blob)
    return blob.casefold() in {
        "readable text",
        "readable_text",
        "true",
        "readable text in unlettered art",
    }


def _prompt_requests_newspaper_print(spec: PagePanelSpec, prompt: str = "") -> bool:
    blob = " ".join(
        part
        for part in (
            prompt,
            spec.action,
            spec.setting_ref,
            spec.shot_decision.action if spec.shot_decision else "",
            spec.shot_decision.setting if spec.shot_decision else "",
        )
        if part
    )
    return bool(
        _newspaper_print_page(spec)
        or _NEWSPAPER_RULE in (prompt or "")
        or _NEWSPAPER_PRINT_RE.search(blob)
    )


def _apply_newspaper_print_exemption(
    spec: PagePanelSpec,
    prompt: str,
    report: PanelReview,
    inspection,
) -> bool:
    """Drop an indistinct-newspaper readable_text complaint when the prompt asked for it."""
    if not _prompt_requests_newspaper_print(spec, prompt):
        return False
    complaints = [
        part
        for part in (
            *inspection.readable_text,
            *report.readable_text,
            report.note,
            *report.issues,
            *inspection.defects,
        )
        if part
    ]
    text_complaints = [
        part
        for part in complaints
        if _newspaper_print_complaint(part)
        or _newspaper_print_text(part)
        or re.search(r"(?i)readable|legible|text|print|newspaper", part)
    ]
    if not text_complaints:
        return False
    if not all(
        _newspaper_print_complaint(part) or _newspaper_print_text(part) for part in text_complaints
    ):
        return False
    inspection.readable_text = []
    report.readable_text = []
    inspection.defects = [
        defect
        for defect in inspection.defects
        if not (_newspaper_print_complaint(defect) or _newspaper_print_text(defect))
    ]
    report.issues = [
        issue
        for issue in report.issues
        if not (_newspaper_print_complaint(issue) or _newspaper_print_text(issue))
    ]
    if report.note and (
        _newspaper_print_complaint(report.note) or _newspaper_print_text(report.note)
    ):
        report.note = ""
    return True


def _prompt_requests_decorative_cursive_lines(spec: PagePanelSpec, prompt: str = "") -> bool:
    """True when this panel asks for decorative unreadable cursive on stationery."""
    action = " ".join(
        part
        for part in (
            spec.action,
            spec.shot_decision.action if spec.shot_decision else "",
        )
        if part
    )
    blob = f"{action} {prompt or ''}".replace(_INK_SCRIPT_RULE, " ")
    return bool(
        re.search(
            r"(?i)decorative unreadable cursive|"
            r"unreadable cursive (?:ink )?(?:lines|strokes)|"
            r"decorative(?: unreadable)? cursive handwriting lines|"
            r"cursive ink strokes",
            blob,
        )
    )


def _stationery_panel(spec: PagePanelSpec, prompt: str = "") -> bool:
    """Letter, envelope, manuscript, or stationery panels keep decorative ink."""
    del prompt
    blob = " ".join(
        part
        for part in (
            spec.action,
            spec.setting_ref,
            spec.source_beat,
            spec.shot_decision.action if spec.shot_decision else "",
            spec.shot_decision.setting if spec.shot_decision else "",
            spec.shot_decision.source_beat if spec.shot_decision else "",
        )
        if part
    )
    if _newspaper_print_page(spec):
        return False
    return bool(_STATIONERY_RE.search(blob) or _letter_page_closeup(spec))


def _stationery_script_complaint(text: str) -> bool:
    """True when a complaint only names stationery script or decorative cursive."""
    blob = (text or "").strip()
    if not blob:
        return False
    parts = [part.strip() for part in re.split(r"[;；]", blob) if part.strip()]
    if len(parts) > 1:
        return all(_stationery_script_complaint(part) for part in parts)
    if _BLOCKING_READABLE_RE.search(blob) or _LEGIBLE_STATIONERY_TEXT_RE.search(blob):
        return False
    if _readable_strings([blob]) and not (
        _CURSIVE_COMPLAINT_RE.search(blob) or _STATIONERY_SCRIPT_RE.search(blob)
    ):
        return False
    if re.search(r"\b[A-Z]{2,}\b", blob) and not _STATIONERY_SCRIPT_RE.search(blob):
        return False
    if _STATIONERY_SCRIPT_RE.search(blob) or _decorative_cursive_script_complaint(blob):
        return True
    return _cursive_only_readable_complaint(blob)


def _visible_hands_hold_prop(report: PanelReview, inspection: PixelInspection) -> bool:
    blob = " ".join(
        part
        for part in (
            report.visible_action,
            report.note,
            *(person.action for person in report.visible_people),
            *(person.name for person in report.visible_people),
            *inspection.defects,
        )
        if part
    )
    hands = bool(re.search(r"(?i)\bhands?\b|手", blob))
    prop = bool(
        _PROP_FOCUS_RE.search(blob) or re.search(r"(?i)\b(?:letter|envelope|paper|page)\b", blob)
    )
    return hands and prop


def _hands_only_panel(spec: PagePanelSpec | None, *texts: str) -> bool:
    parts = list(texts)
    if spec is not None:
        if _wide_or_establishing(spec):
            return False
        if _planned_face_action(spec):
            return False
        parts.extend(
            (
                spec.action,
                spec.shot,
                spec.shot_decision.action if spec.shot_decision else "",
            )
        )
    blob = " ".join(part for part in parts if part)
    if spec is not None and _explicit_extreme_close_action(spec) and _hands_only_frame(blob):
        return True
    if spec is not None and _prop_focus_extreme_close(spec):
        return True
    return hands_only_shot(*parts) or _inset_hand_only(blob) or _hand_detail_closeup(blob)


_PERIOD_UNDERLAYER_RE = re.compile(r"(?i)\b(?:vest|waistcoat|tie|cravat|necktie|bow[- ]tie)\b")
_PERIOD_JACKET_RE = re.compile(r"(?i)\b(?:jacket|coat|tweed|suit)\b")
_COLLARED_SHIRT_RE = re.compile(r"(?i)\b(?:collared shirt|dress shirt|shirt)\b")
_UNDERLAYER_COMPLAINT_RE = re.compile(
    r"(?i)(?:vest|waistcoat|tie|cravat).{0,80}(?:not stated|not in the grounded|outfit)"
    r"|(?:outfit includes).{0,40}(?:vest|waistcoat|tie|cravat)"
)


def _period_underlayer_matches(stated: str, observed: str) -> bool:
    """Vest, waistcoat, tie, or cravat under a period jacket is not a contradiction."""
    stated_blob = stated or ""
    observed_blob = observed or ""
    if not (_PERIOD_JACKET_RE.search(stated_blob) and _COLLARED_SHIRT_RE.search(stated_blob)):
        return False
    if re.search(r"(?i)\b(?:hoodie|sneaker|gown|tracksuit|sportswear)\b", observed_blob):
        return False
    return bool(
        _PERIOD_UNDERLAYER_RE.search(observed_blob)
        or _UNDERLAYER_COMPLAINT_RE.search(observed_blob)
    )


_UNSTATED_UNDERLAYER_OBS_RE = re.compile(
    r"(?i)\b(?:not\s+(?:wearing\s+)?(?:a\s+)?|missing\s+(?:a\s+|the\s+)?|without\s+(?:a\s+)?|"
    r"no\s+)(?:white\s+)?(?:collared\s+shirt|dress\s+shirt|white\s+shirt|shirt|"
    r"(?:dark\s+|black\s+)?(?:neck)?tie|bow[- ]tie|cravat|vest|waistcoat)\b"
    r"[^.;]{0,60}\b(?:observations?|observed|described)\b"
)


def _unstated_underlayer_observation_noise(text: str, camera: ShotDecision | None) -> bool:
    """Drop observation-vs-underlayer quibbles not required by the grounded outfit."""
    blob = text or ""
    if not _UNSTATED_UNDERLAYER_OBS_RE.search(blob):
        return False
    if camera is None or not camera.people:
        return False
    matched_people = [
        person
        for name, person in camera.people.items()
        if name and re.search(rf"(?i)\b{re.escape(name)}\b", blob)
    ]
    targets = matched_people or list(camera.people.values())
    for person in targets:
        outfit = person.outfit or ""
        if not outfit:
            continue
        if _COLLARED_SHIRT_RE.search(blob) and _COLLARED_SHIRT_RE.search(outfit):
            return False
    return any(_PERIOD_JACKET_RE.search(person.outfit or "") for person in targets)


def _period_underlayer_complaint(text: str, stated: str = "") -> bool:
    blob = text or ""
    if not _UNDERLAYER_COMPLAINT_RE.search(blob) and not (
        _PERIOD_UNDERLAYER_RE.search(blob) and re.search(r"(?i)outfit", blob)
    ):
        return False
    if stated and not (_PERIOD_JACKET_RE.search(stated) and _COLLARED_SHIRT_RE.search(stated)):
        return False
    return True


_PAPER_DATE_READ_RE = re.compile(
    r"(?i)\b(?:reads?|reading|glances? at|looks? at)\b.{0,48}\b(?:date|number|headline|print)\b"
    r"|\bthe (?:date|number|headline)\b"
)
_PRINTED_NUMBER_RE = re.compile(
    r"(?i)\b(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
    r"eighteen|nineteen|zero|hundred|thousand)\b"
    r"|\b\d+\b"
)


def _paper_date_reading(spec: PagePanelSpec, action: str = "") -> bool:
    blob = " ".join(
        part
        for part in (
            action,
            spec.action,
            spec.source_beat,
            spec.shot_decision.action if spec.shot_decision else "",
            spec.shot_decision.source_beat if spec.shot_decision else "",
        )
        if part
    )
    return bool(_PAPER_DATE_READ_RE.search(blob))


def _scrub_printed_numbers(text: str) -> str:
    cleaned = _PRINTED_NUMBER_RE.sub(" ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" ,;:.-")


def _hands_only_review_noise(text: str) -> bool:
    blob = (text or "").casefold()
    if "era wardrobe" in blob and re.search(
        r"(?i)\b(?:hoodie|sneakers?|jeans|t-shirts?|modern)\b", blob
    ):
        return False
    if any(
        token in blob
        for token in (
            "outfit conflict",
            "visible outfit contradicts",
            "visible clothing contradicts",
            "visible inventory does not confirm",
            "outfit not observed",
            "unconfirmed visible outfit",
            "outfit portrait",
            "stage not confirmed",
            "age not observed",
            "hair not observed",
            "face not observed",
        )
    ):
        return True
    garment = bool(re.search(r"\b(?:jacket|sleeve|coat|cuff|outfit|wardrobe|tweed)\b", blob))
    missing = bool(
        re.search(
            r"\b(?:missing|absent|not (?:visible|shown|present)|does not show|no )\b",
            blob,
        )
    )
    if garment and missing:
        return True
    if re.search(r"two-handed|two hands|both hands|single (?:right |left )?hand", blob):
        return True
    if re.search(
        r"\b(?:no face|missing (?:named|face)|not visible|unknown)\b",
        blob,
    ):
        return True
    if re.search(
        r"(?i)no person is visible|named adult person beside the letter|"
        r"depicted cast is not supported",
        blob,
    ):
        return True
    return False


def _prompt_requests_decorative_cursive(spec: PagePanelSpec, prompt: str = "") -> bool:
    blob = " ".join(
        part
        for part in (
            prompt,
            spec.action,
            spec.setting_ref,
            spec.shot_decision.action if spec.shot_decision else "",
            spec.shot_decision.setting if spec.shot_decision else "",
        )
        if part
    )
    return bool(
        _handwritten_ink_page(spec)
        or _letter_page_closeup(spec)
        or _INK_SCRIPT_RULE in (prompt or "")
        or WRITTEN_UNREADABLE_INK_RULE in (prompt or "")
        or _SCRIPT_RULE in (prompt or "")
        or "faint unreadable texture" in blob.casefold()
        or re.search(
            r"(?i)visible dark ink cursive|unreadable decorative script|"
            r"cursive handwriting lines and strokes|faint unreadable texture|"
            r"blank unlettered paper",
            blob,
        )
    )


_TWO_HANDS_GRIP_PEEPHOLE_RE = re.compile(
    r"(?i)\b(?:two|both)\s+hands?\b[^.;]{0,48}\b(?:grip(?:ping)?|hold(?:ing)?|grasp(?:ing)?|clutch(?:ing)?)\b"
    r"[^.;]{0,48}\b(?:peephole|rim|hole)\b"
    r"|\b(?:grip(?:ping)?|hold(?:ing)?|grasp(?:ing)?|clutch(?:ing)?)\b[^.;]{0,24}\b(?:the\s+)?peephole\s+rim\b[^.;]{0,36}\b(?:with\s+)?(?:two|both)\s+hands?\b"
)
_SINGLE_HAND_WALL_PEEPHOLE_RE = re.compile(
    r"(?i)\b(?:trembling\s+hand|a\s+hand|one\s+hand|her\s+hand|his\s+hand)\b[^.;]{0,48}\b(?:wall|corridor|doorframe)\b"
)
_EXPLICIT_CONTRADICTION_RE = re.compile(
    r"(?i)\b(?:instead\s+of|rather\s+than|contradicts?\s+the\s+(?:action|shot)|"
    r"does\s+not\s+show|fails?\s+to\s+show)\b"
)
_REQUIRED_HELD_PROPS = (
    (
        "newspaper",
        re.compile(r"(?i)\bnewspaper\b|报纸"),
        re.compile(
            r"(?i)\b(?:no|without|missing|not\s+holding)\s+(?:a\s+|the\s+)?newspaper\b"
            r"|\bempty\s+hands?\b"
        ),
    ),
    (
        "letter",
        re.compile(r"(?i)\bletter\b|信纸|信封"),
        re.compile(
            r"(?i)\b(?:no|without|missing|not\s+holding)\s+(?:a\s+|the\s+)?letter\b"
            r"|\bempty\s+hands?\b"
        ),
    ),
    (
        "doorway",
        re.compile(
            r"(?i)\bdoorway\s+visible\s+through\b"
            r"|\bthrough\s+(?:the\s+)?peephole\b[^.;]{0,48}\bdoorway\b"
        ),
        re.compile(r"(?i)\bno\s+doorway\b|\bdoorway\s+(?:is\s+)?not\s+visible\b"),
    ),
)


def _observed_action_contradicts_shot(
    required: str,
    observed: str,
    note: str = "",
    *,
    cast_count: int = 1,
) -> str:
    """Return a defect reason when the reviewer's own observation clearly contradicts the shot."""
    req = (required or "").strip()
    obs = (observed or "").strip()
    note_text = (note or "").strip()
    if not req or not (obs or note_text):
        return ""
    seen_blob = f"{obs} {note_text}".strip()
    if _SINGLE_HAND_WALL_PEEPHOLE_RE.search(req) and _TWO_HANDS_GRIP_PEEPHOLE_RE.search(seen_blob):
        return (
            "observed action contradicts the shot: "
            "two hands gripping peephole rim instead of single hand against wall"
        )
    for prop_name, req_re, neg_re in _REQUIRED_HELD_PROPS:
        if req_re.search(req) and neg_re.search(seen_blob):
            return f"observed action contradicts the shot: missing required {prop_name}"
    if _EXPLICIT_CONTRADICTION_RE.search(seen_blob):
        for prop_name, req_re, _neg_re in _REQUIRED_HELD_PROPS:
            if req_re.search(req) and re.search(
                rf"(?i)\b(?:instead\s+of|rather\s+than|does\s+not\s+show|fails?\s+to\s+show)\b"
                rf"[^.;]{{0,48}}\b{prop_name}\b",
                seen_blob,
            ):
                return f"observed action contradicts the shot: reviewer notes {prop_name} mismatch"
        if re.search(
            r"(?i)\b(?:instead\s+of|rather\s+than)\b[^.;]{0,48}"
            r"\b(?:wall|corridor|peephole|hand|sitting|standing|holding|reading)\b",
            seen_blob,
        ):
            return "observed action contradicts the shot"
    if cast_count == 1:
        req_sit = bool(re.search(r"(?i)\b(?:sits?|sitting|seated)\b", req))
        req_stand = bool(re.search(r"(?i)\b(?:stands?|standing)\b", req))
        obs_sit = bool(re.search(r"(?i)\b(?:sits?|sitting|seated)\b", obs))
        obs_stand = bool(re.search(r"(?i)\b(?:stands?|standing)\b", obs))
        if req_sit and not req_stand and obs_stand and not obs_sit:
            return "observed action contradicts the shot: standing instead of seated"
    return ""


_ACTION_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "in",
        "on",
        "at",
        "to",
        "of",
        "for",
        "with",
        "by",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "his",
        "her",
        "their",
        "its",
        "he",
        "she",
        "they",
        "him",
        "them",
        "who",
        "that",
        "this",
        "close",
        "shot",
        "medium",
        "wide",
        "view",
        "frame",
        "framing",
        "angle",
        "high",
        "low",
        "tight",
        "camera",
        "person",
        "very",
        "just",
        "into",
        "over",
        "under",
        "near",
        "beside",
        "behind",
    }
)
_DIRECT_ACTION_CONTRADICTION_RE = re.compile(
    r"(?i)\b(?:instead\s+of|rather\s+than|missing\s+from|swapped|wrong\s+(?:person|action|pose|prop)|"
    r"contradicts?|not\s+(?:visible|shown|present)|absent|does\s+not\s+show|fails?\s+to\s+show|"
    r"no\s+[a-z][a-z\s-]{1,24}\s+(?:visible|shown|present))\b"
)


def _observation_affirms_action(
    required: str,
    observed: str,
    visible_people: list[VisiblePerson] | None = None,
) -> bool:
    """True when the reviewer's own seen text already states the required action."""
    need = (required or "").casefold()
    seen_parts = [observed or ""]
    for person in visible_people or ():
        if getattr(person, "action", ""):
            seen_parts.append(person.action)
    seen = " ".join(part for part in seen_parts if part).casefold()
    if not need or not seen:
        return False
    if _DIRECT_ACTION_CONTRADICTION_RE.search(seen):
        return False
    phrases = []
    for clause in re.split(r"[.;]", need):
        clause = re.sub(r"\s+", " ", clause).strip(" ,")
        if len(clause) >= 16:
            phrases.append(clause)
    for match in re.finditer(
        r"(?:half[- ]turning toward the stairs|half[- ]turn(?:ing)? toward [^,.;]+)",
        need,
    ):
        phrases.append(match.group(0))
    if any(phrase in seen for phrase in phrases):
        return True
    need_tokens = {tok for tok in re.findall(r"[a-z]{4,}", need) if tok not in _ACTION_STOPWORDS}
    seen_tokens = set(re.findall(r"[a-z]{4,}", seen))
    overlap = need_tokens & seen_tokens
    return len(overlap) >= 3


_CLOCK_FACE_NUMERAL_RE = re.compile(
    r"(?ix)^(?:"
    r"0?[1-9]|1[0-2]|"
    r"XII|XI|IX|VIII|VII|VI|IV|III|II|X|V|I|"
    r"(?:0?[1-9]|1[0-2])(?:\s*[-–—,/]\s*(?:0?[1-9]|1[0-2]))+|"
    r"(?:XII|XI|IX|VIII|VII|VI|IV|III|II|X|V|I)"
    r"(?:\s*[-–—,/]\s*(?:XII|XI|IX|VIII|VII|VI|IV|III|II|X|V|I))+"
    r")$"
)
_CLOCK_NUMERAL_CONTEXT_RE = re.compile(
    r"(?i)clock(?:[- ]face)?(?:\s+(?:numbers?|numerals?))?|"
    r"clock[- ]face|dial numbers?|wall clock|roman numerals?|"
    r"挂钟|钟面|钟盘"
)


def _clock_face_numeral(text: str) -> bool:
    """True for a pure clock-dial token such as 12, 1-11, or XII."""
    return bool(_CLOCK_FACE_NUMERAL_RE.fullmatch((text or "").strip()))


def _clock_numeral_context(*parts: str) -> bool:
    blob = " ".join(part for part in parts if part)
    return bool(_CLOCK_NUMERAL_CONTEXT_RE.search(blob))


def _clock_numeral_only_defect(defect: str) -> bool:
    """Clock-face numerals named as clock numbers are not readable lettering."""
    text = (defect or "").strip()
    if not text or not _clock_numeral_context(text):
        return False
    remainder = _CLOCK_NUMERAL_CONTEXT_RE.sub(" ", text)
    remainder = re.sub(
        r"(?i)\b(?:readable|text|numbers?|numerals?|digits?|face|and|the|on|with|"
        r"shows?|showing|visible|standard)\b",
        " ",
        remainder,
    )
    remainder = re.sub(r"[\dIVXLCDMivxlcdm]+(?:\s*[-–—,/]\s*[\dIVXLCDMivxlcdm]+)*", " ", remainder)
    remainder = re.sub(r"[^A-Za-z\u3400-\u9fff]+", " ", remainder).strip()
    return not remainder


def _drop_clock_face_numerals(lines: list[str] | None, *context: str) -> list[str]:
    kept = list(lines or [])
    if not _clock_numeral_context(*context, *kept):
        return kept
    return [line for line in kept if not _clock_face_numeral(line)]


def _readable_strings(lines: list[str] | None) -> list[str]:
    """Keep only strings a viewer can actually read as words."""
    kept = []
    for line in lines or []:
        text = (line or "").strip()
        if (
            not text
            or _MARK_DESCRIPTION_RE.search(text)
            or _decorative_cursive_text(text)
            or _newspaper_meta_description(text)
            or _unsubstantiated_readable_text_defect(text)
            or text.casefold()
            in {
                "readable text",
                "readable_text",
                "readable text in unlettered art",
                "wrong handwriting script",
            }
        ):
            continue
        if (
            _READABLE_LATIN_RE.search(text)
            or _READABLE_CJK_RE.search(text)
            or re.search(r"\d{2,}", text)
        ):
            kept.append(text)
    return kept


def _unsubstantiated_readable_text_defect(defect: str) -> bool:
    """Vague readable-text claim with zero transcribed/quoted text and no comic text box."""
    text = defect or ""
    if not re.search(
        r"(?i)\b(?:readable|legible)\b|\btext\s*/\s*characters\b|"
        r"\b(?:readable|legible)\s+(?:text|characters|letters|words|lettering)\b|"
        r"可读(?:的)?[^\n，。；;]{0,12}(?:文字|字符|标题|印刷|内容)",
        text,
    ):
        return False
    if re.search(
        r"(?i)\b(?:speech\s+(?:bubble|balloon)|dialogue\s+(?:bubble|balloon)|"
        r"caption(?:\s+box)?|subtitle|watermark)\b|字幕|气泡|旁白框",
        text,
    ):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", text)
    if any(_readable_strings([item]) for item in quoted):
        return False
    return not re.search(r"\b[A-Z]{2,}\b", text)


def _indecipherable_mark_defect(defect: str) -> bool:
    """Indecipherable marks or tiny faint hardware/door-plate marks without legible words."""
    text = defect or ""
    faint_fixture = bool(
        re.search(r"(?i)\breadable-looking\b", text)
        and (
            re.search(
                r"(?i)\b(?:door\s+plate|nameplate|plaque|door\s+edge|door\s+handle|hardware|label|plate)\b",
                text,
            )
            or re.search(r"(?i)\b(?:faint|small|tiny)\b", text)
        )
    )
    if not _MARK_DESCRIPTION_RE.search(text) and not faint_fixture:
        return False
    if not re.search(r"(?i)readable|lettering|text|characters|label|plate|文字|可读", text):
        return False
    quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", text)
    if any(_readable_strings([item]) for item in quoted):
        return False
    return not re.search(r"\b[A-Z]{2,}\b", text)


def _omitted_source_prop(defect: str, shot) -> bool:
    """Never reject a missing prop that the grounded camera view itself omitted."""
    grounded = f"{shot.action} {shot.setting}".casefold()
    source = shot.source_beat or ""
    haystack = (defect or "").casefold()
    for prop in counted_prop_phrases(source):
        key = prop.casefold()
        if key in haystack and key not in grounded:
            return True
    return False


def _depicts_writing(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    if shot and shot.grounded:
        return depicts_writing(f"{shot.action} {shot.setting}")
    return depicts_writing(f"{shot.action if shot else spec.action} {spec.setting_ref}")


_COMPOSITION_STYLE_RE = re.compile(
    r"(?i)\b(?:diagonal|split(?:-screen)?|inset|splash|collage|triptych|"
    r"multi[- ]?(?:panel|scene))\b"
)
_SPLIT_ACTION_RE = re.compile(
    r"(?i)\b(?:diagonal\s+split|split[- ]screen|split\s+panel|collage|triptych|"
    r"multi[- ]?(?:panel|scene))\b"
)
_SUBPANEL_WRAPPER_RE = re.compile(
    r"(?i)(?:\bin\s+)?(?:a\s+|the\s+)?(?:smaller\s+|larger\s+|separate\s+|second\s+)?"
    r"(?:upper|lower|top|bottom|left|right|inset|mini|sub)[- ]?(?:panel|frame|vignette)\b[,;:\s]*"
)
_SPLIT_PREFIX_RE = re.compile(r"(?i)^\s*split\s*:\s*")


def _one_scene_action(text: str) -> str:
    """Keep one continuous scene; drop a split-panel layout wrapper."""
    cleaned = _SPLIT_PREFIX_RE.sub("", text or "")
    cleaned = re.sub(
        r"(?:画面)?(?:[上下左右]+角|[上下左右]方)?插入(?:一帧|一小帧|一个小)?"
        r"(?:记忆|回忆|画面|插图|小图)?[：:，,]?\s*",
        "",
        cleaned,
    )
    cleaned = re.sub(r"画中画[：:，,]?\s*", "", cleaned)
    cleaned = re.sub(
        r"(?i)(?:^|[;.]\s*)(?:a\s+|the\s+)?(?:small\s+|smaller\s+)?"
        r"(?:memory|flashback|inset)\s+(?:frame|vignette|panel)\s+"
        r"(?:inserts?|appears?|shows?|sits?)\s+(?:at|in)\s+(?:the\s+)?"
        r"(?:upper|lower|top|bottom)[- ]?(?:left|right)(?:\s+corner)?[:;,\s]*",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?is)(?:[;,]\s*)?\bthe\s+main\s+(?:panel|frame|image|scene)\s+"
        r"(?:keeps?|shows?|holds?|retains?|remains?)[^.;]*",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?is)^\s*(?:an?\s+|the\s+)?(?:(?:small(?:er)?|large(?:r)?|wide|narrow)\s+)?"
        r"(?:(?:framed|drawn|boxed|rectangular|circular)\s+)?inset\b"
        r"(?:\s+(?:inside|on|at|in|within)\s+(?:the\s+)?"
        r"(?:letter\s+page|page|right\s+edge|left\s+edge|upper[- ]right|"
        r"upper[- ]left|lower[- ]right|lower[- ]left|center))?\s*(?:shows?|depicts?|frames?)?\s*",
        "",
        cleaned,
    )
    cleaned = _SUBPANEL_WRAPPER_RE.sub("", cleaned)
    cleaned = _SPLIT_ACTION_RE.sub("single scene", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;")


_SPLIT_LAYOUT_RE = re.compile(
    r"(?i)\b(?:split_timeline|split[- ]?(?:screen|panel|page|scene|timeline)|"
    r"vertical (?:dark )?seam|divided by a (?:vertical )?(?:dark )?seam)\b"
)


def _one_scene_layout(intent: str) -> str:
    """Keep each page one continuous scene; drop split-seam layout instructions."""
    text = (intent or "").strip()
    if not text:
        return ""
    if _SPLIT_LAYOUT_RE.search(text) or "split_timeline" in text.casefold():
        return "environmental_wide"
    return _one_scene_action(text) or text


def _panel_budget(state: AgentState) -> int:
    budget = getattr(state, "panel_budget", PANEL_BUDGET) or PANEL_BUDGET
    target = int(getattr(state, "target_pages", 0) or 0)
    if target:
        budget = max(int(budget), target * PANELS_PER_PAGE, target * 3)
    return max(1, int(budget))


def _panel_floor(state: AgentState) -> int:
    target = int(getattr(state, "target_pages", 0) or 0)
    if target:
        return max(1, target * 3)
    return 1


def _setting_fallback(state: AgentState, spec: PagePanelSpec | None = None) -> str:
    candidates = []
    if spec is not None:
        shot_setting = spec.shot_decision.setting if spec.shot_decision else ""
        candidates.extend((spec.setting_ref, shot_setting))
    candidates.extend(item.name for item in state.settings)
    for candidate in candidates:
        cleaned = re.sub(r"\(\s*\)", "", candidate or "").strip(" ,;:.-")
        if _usable_setting_text(cleaned):
            return cleaned
    return ""


def _is_generic_panel_id(panel_id: str) -> bool:
    return (panel_id or "").strip().casefold() in {"", "panel"}


def _uniquify_panel_ids(pages: ComicPagePlanSet) -> bool:
    """Give every panel a chapter-unique ID so page 2 cannot reuse p1..p4."""
    ids = [spec.panel_id for page in pages.pages for spec in page.panels]
    if ids and len(ids) == len(set(ids)) and not any(_is_generic_panel_id(pid) for pid in ids):
        return False
    changed = False
    reserved: set[str] = {(pid or "").strip() for pid in ids if not _is_generic_panel_id(pid or "")}
    used: set[str] = set()
    for page_index, page in enumerate(pages.pages, start=1):
        mapping: dict[str, str] = {}
        for slot, spec in enumerate(page.panels, start=1):
            raw_old = (spec.panel_id or "").strip()
            if _is_generic_panel_id(raw_old):
                candidate_idx = 1
                new = f"p{page_index}-{candidate_idx:02d}"
                while new in used or new in reserved:
                    candidate_idx += 1
                    new = f"p{page_index}-{candidate_idx:02d}"
                old = raw_old or f"p{slot}"
            else:
                old = raw_old
                new = old
                if new in used:
                    new = f"p{page_index}s{slot}"
                    suffix = 2
                    while new in used or new in reserved:
                        new = f"p{page_index}s{slot}_{suffix}"
                        suffix += 1
            mapping.setdefault(old, new)
            if spec.panel_id != new:
                spec.panel_id = new
                changed = True
            used.add(new)
        for box in page.lettering_boxes:
            mapped = mapping.get(box.panel_id)
            if mapped and box.panel_id != mapped:
                box.panel_id = mapped
                changed = True
    return changed


def _sanitize_plan_settings(state: AgentState, pages: ComicPagePlanSet) -> None:
    """Replace empty brackets and bare verbs with the scene's actual location."""
    fallback = _setting_fallback(state)
    for page in pages.pages:
        for spec in page.panels:
            chosen = _drawable_scene_text(spec.setting_ref, fallback, setting=True) or fallback
            spec.setting_ref = chosen
            if spec.shot_decision is not None:
                spec.shot_decision.setting = _strip_figurative_atmosphere(
                    _drawable_scene_text(
                        spec.shot_decision.setting, chosen or fallback, setting=True
                    )
                    or chosen
                    or fallback
                )
            spec.setting_ref = _strip_figurative_atmosphere(spec.setting_ref)
            if spec.action:
                spec.action = _repair_truncated_older_cloth(spec.action)
            if spec.shot_decision is not None and spec.shot_decision.action:
                spec.shot_decision.action = _repair_truncated_older_cloth(spec.shot_decision.action)


def _stamp_plan_stages(state: AgentState, pages: ComicPagePlanSet) -> None:
    """Write Name@stage when the bible has a stage and the planner omitted it."""
    for page in pages.pages:
        for spec in page.panels:
            if not spec.timeline and page.timeline:
                spec.timeline = page.timeline
            rewritten = []
            seen = set()
            index = grounding._name_index(state)
            for raw in spec.characters:
                base = (raw or "").split("@", 1)[0]
                name = grounding._resolve_placeholder_identity(state, base, index) or (
                    "" if is_placeholder_character_name(base) else base
                )
                if not name or name in seen:
                    continue
                seen.add(name)
                if "@" in (raw or ""):
                    stage = grounding._canonical_stage_tag(raw.rsplit("@", 1)[1])
                    timeline = spec.timeline or page.timeline or ""
                    past_young = grounding._past_young_stage(state, name, timeline)
                    if (
                        timeline == "past"
                        and past_young
                        and stage in {"adult", "elder", ""}
                        and grounding.action_stage_override(state, spec, name) != "adult"
                    ):
                        stage = past_young
                    if (
                        grounding.adult_only_character(state, name)
                        and stage in {"child", "teen"}
                        and timeline != "past"
                    ):
                        stage = "adult"
                    rewritten.append(f"{name}@{stage}" if stage else name)
                    continue
                stages = grounding.bible_stages(state, name)
                if not stages:
                    rewritten.append(name)
                    continue
                timeline = spec.timeline or page.timeline or ""
                past_young = grounding._past_young_stage(state, name, timeline)
                if timeline == "past" and past_young:
                    stage = past_young
                else:
                    stage = grounding.action_stage_override(state, spec, name) or (
                        grounding.single_bible_stage(state, name)
                        or grounding.resolve_panel_stage(state, spec, name)
                    )
                if (
                    grounding.adult_only_character(state, name)
                    and stage in {"child", "teen"}
                    and timeline != "past"
                ):
                    stage = "adult"
                rewritten.append(f"{name}@{stage}" if stage else name)
            spec.characters = rewritten


def _repack_target_pages(pages: ComicPagePlanSet, target_pages: int) -> ComicPagePlanSet:
    """Redistribute ordered panels across exactly ``target_pages`` pages."""
    if target_pages <= 0 or not pages.pages:
        return pages
    panels = [spec for page in pages.pages for spec in page.panels]
    if not panels or len(pages.pages) == target_pages:
        return pages
    count = target_pages if len(panels) >= target_pages else len(panels)
    if count == len(pages.pages):
        return pages
    boxes = [box for page in pages.pages for box in page.lettering_boxes]
    base, extra = divmod(len(panels), count)
    rebuilt = []
    start = 0
    for index in range(count):
        size = base + (1 if index < extra else 0)
        chunk = panels[start : start + size]
        start += size
        ids = {spec.panel_id for spec in chunk}
        source = next(
            (page for page in pages.pages if any(spec.panel_id in ids for spec in page.panels)),
            pages.pages[0],
        )
        rebuilt.append(
            ComicPagePlan(
                page_id=f"page{index + 1}",
                purpose=source.purpose,
                layout_intent=_one_scene_layout(source.layout_intent),
                timeline=chunk[0].timeline or source.timeline,
                panels=chunk,
                lettering_boxes=[box for box in boxes if box.panel_id in ids],
                reference_characters=list(
                    dict.fromkeys(
                        name.split("@", 1)[0] for spec in chunk for name in spec.characters
                    )
                ),
                setting_refs=list(
                    dict.fromkeys(spec.setting_ref for spec in chunk if spec.setting_ref)
                ),
                covers_beats=list(dict.fromkeys(beat for spec in chunk for beat in spec.beat_ids)),
            )
        )
    return pages.model_copy(update={"pages": rebuilt})


def _excerpt_limit(state: AgentState) -> int | None:
    if getattr(state, "full_chapter", False) or getattr(state, "target_pages", 0):
        return None
    if _panel_budget(state) > PANEL_BUDGET:
        return None
    limit = getattr(state, "excerpt_chars", EXCERPT_CHARS)
    if limit == 0:
        return None
    return int(limit or EXCERPT_CHARS)


_WARDROBE_CATALOG_RE = re.compile(r"(?i)(?:period[- ]accurate\s+)?[^.;]*\bwardrobe\s*:\s*[^.;]+")
_INDOOR_SCENE_RE = re.compile(
    r"(?i)\b(?:indoor|indoors|bedroom|bedside|bed|cot|asleep|sleeping|study|room|"
    r"parlor|parlour|apartment|house|interior)\b"
    r"|室内|卧室|床|睡着|书房|房间|寓所|屋内"
)
_OUTDOOR_SCENE_RE = re.compile(
    r"(?i)\b(?:outdoor|outdoors|outside|platform|station|street|alley|courtyard|"
    r"plaza|square|dock|pier|bridge|park|harbor|harbour|promenade)\b"
    r"|室外|户外|月台|站台|车站|街道|小巷|巷|庭院|广场|码头|桥|公园"
    r"|\b(?:building\s+)?entrance\b|门口|入口"
)
_OUTFIT_LOCK = (
    "wear each stated outfit exactly as written; do not add extra garments, "
    "hats, coats or layers from the general style"
)
_INDOOR_OUTFIT = (
    "indoor scene: do not add outdoor hats or coats unless the stated outfit includes them"
)


def _with_color_lock(style: str, *, scene: str = "") -> str:
    """Keep color panels in one palette unless the style asks for monochrome."""
    text = (style or "").strip()
    if not text or _MONOCHROME_STYLE.search(text) or re.search(r"(?i)full[- ]color", text):
        return text
    lock = _COLD_NIGHT_COLOR_LOCK if _COLD_DARK_NIGHT_RE.search(scene or "") else _COLOR_LOCK
    return f"{text}, {lock}"


_STYLE_META_CLAUSE_RE = re.compile(
    r"(?i)\b(?:sfx|onomatopoeia|sound[- ]?effects?|source\s+language|never\s+translate|"
    r"romanize|art[- ]direction\s+fields|style_guide|scene_prompt|l1_prompt|"
    r"image[- ]model\s+prompting|letterboxing|panel\s+geometry|manga\s+terms|"
    r"(?:generous|ample|abundant|extensive|negative)\s+white\s*space|"
    r"(?:manhua|manga|webcomic|comic)(?:\s*/\s*(?:manhua|manga|webcomic|comic))?\s+layout\s*:)\b"
)


def _sanitize_style_guide(text: str) -> str:
    """Keep one-panel style prose free of split layouts, SFX/meta notes, and wardrobe menus."""
    cleaned = re.sub(
        r"\([^)]*\)",
        lambda match: (
            ""
            if _COMPOSITION_STYLE_RE.search(match.group(0))
            or _STYLE_META_CLAUSE_RE.search(match.group(0))
            else match.group(0)
        ),
        text or "",
    )
    clauses = [
        part.strip(" ,;.-")
        for part in re.split(r"[,;。；\n]|\.\s+", cleaned)
        if part.strip(" ,;.-") and not _STYLE_META_CLAUSE_RE.search(part)
    ]
    cleaned = ", ".join(clauses)
    cleaned = _COMPOSITION_STYLE_RE.sub("", cleaned)
    cleaned = _WARDROBE_CATALOG_RE.sub("", cleaned)
    cleaned = re.sub(r"(?i)\bsfx\b", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.-")


_LEADING_CJK_WEAR_RE = re.compile(r"^(?:穿着|身穿|身着|穿)\s*(?=[A-Za-z])")
_CONFLICTING_GARMENT_TERMS = (
    ("jumper", re.compile(r"(?i)\bjumper\b")),
    ("sweater", re.compile(r"(?i)\bsweater\b")),
    ("hoodie", re.compile(r"(?i)\bhoodie\b")),
    ("sweatshirt", re.compile(r"(?i)\bsweatshirt\b")),
    ("cardigan", re.compile(r"(?i)\bcardigan\b")),
)
_PRE_1935_EXTRA_FORBIDDEN = ("sweatshirts", "ribbed-cuff knit jumpers")
_NON_HAND_BODY_DETAIL_RE = re.compile(
    r"(?i)\b(?:bare\s+feet|barefoot|feet|foot|toes|ankles?|legs?|knees?|shins?|calves|"
    r"chest|torso|waist|hips|shift|nightgown|dress|skirt|blouse|pinafore|smock)\b"
    r"|赤脚|光脚|双脚|两脚|脚踝|小腿|双腿|胸口|衣裳"
)


def _non_hand_body_detail(text: str) -> bool:
    """Feet, legs, torso, or garment detail shots are not hands-only crops."""
    return bool(_NON_HAND_BODY_DETAIL_RE.search(text or ""))


def _reconcile_grounded_outfit_action(spec: PagePanelSpec) -> bool:
    """Clean stray CJK wear prefixes and drop conflicting action garment clauses."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    for person in shot.people.values():
        cleaned = _LEADING_CJK_WEAR_RE.sub("", (person.outfit or "").strip())
        if cleaned != (person.outfit or ""):
            person.outfit = cleaned
            changed = True
    for person in (spec.resolved_cast or {}).values():
        cleaned = _LEADING_CJK_WEAR_RE.sub("", (person.outfit or "").strip())
        if cleaned != (person.outfit or ""):
            person.outfit = cleaned
            changed = True
    grounded_outfits = [
        person.outfit.strip()
        for name, person in shot.people.items()
        if (person.outfit or "").strip()
        and (shot.evidence or {}).get(name, {}).get("outfit", "unspecified") != "unspecified"
    ]
    if not grounded_outfits:
        return changed
    outfit_blob = " ".join(grounded_outfits).casefold()
    beat_blob = f"{spec.source_beat or ''} {shot.source_beat or ''}".casefold()
    conflicting = [
        pattern
        for _term, pattern in _CONFLICTING_GARMENT_TERMS
        if not pattern.search(outfit_blob) and not pattern.search(beat_blob)
    ]
    if not conflicting:
        return changed

    def _strip_conflicting_clauses(text: str) -> str:
        if not text:
            return text
        if not any(pat.search(text) for pat in conflicting):
            return text
        clauses = [c.strip() for c in re.split(r"\s*;\s*", text) if c.strip()]
        kept = [c for c in clauses if not any(pat.search(c) for pat in conflicting)]
        return "; ".join(kept) if kept else text

    new_shot_action = _strip_conflicting_clauses(shot.action or "")
    if new_shot_action != (shot.action or ""):
        shot.action = new_shot_action
        changed = True
    new_spec_action = _strip_conflicting_clauses(spec.action or "")
    if new_spec_action != (spec.action or ""):
        spec.action = new_spec_action
        changed = True
    return changed


def _era_wardrobe_line(state: AgentState, spec: PagePanelSpec) -> str:
    """Era and the run's own forbidden list, never a fixed wardrobe list."""
    era = (state.era or "").strip()
    forbidden = [
        item.strip() for item in (state.era_forbidden_wardrobe or []) if item and item.strip()
    ]
    if _pre_1935_era(era, state.style_guide):
        seen_lower = {item.casefold() for item in forbidden}
        for extra in _PRE_1935_EXTRA_FORBIDDEN:
            if extra.casefold() not in seen_lower:
                forbidden.append(extra)
                seen_lower.add(extra.casefold())
    if not era and not forbidden:
        return ""
    shot = spec.shot_decision
    action = shot.action if shot is not None else spec.action
    outfits = " ".join(
        person.outfit for person in (shot.people.values() if shot else ()) if person.outfit
    )
    evidence = ""
    if shot is not None:
        evidence = " ".join(
            str(fields.get("outfit") or "")
            for fields in (shot.evidence or {}).values()
            if isinstance(fields, dict)
        )
    scene = f"{spec.setting_ref} {action} {spec.source_beat} {outfits} {evidence}".casefold()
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


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", text or ""))


def _depicted_action(state: AgentState, spec: PagePanelSpec) -> str:
    """The action stored on this panel's shot. The caption is not rewritten."""
    if spec is None:
        return ""
    return ensure_shot(state, spec).action


_CAMERA_FRAMING = {
    "extreme_wide": "extreme wide shot (the environment dominates; any figures are small)",
    "wide": "wide shot",
    "medium": "medium shot",
    "close": (
        "close-up shot (tight crop on the subject, background secondary); "
        "tight framing on the face, hands, or named object; "
        "no full-body or wide composition"
    ),
    "extreme_close": (
        "extreme close-up (only the specified detail fills the frame); "
        "tight framing on the named detail; "
        "no full-body composition and no medium or wide composition"
    ),
    "over_shoulder": (
        "over-the-shoulder shot (camera behind the foreground character's shoulder "
        "in a rear three-quarter view looking toward the facing character)"
    ),
    "low_angle": "low angle (camera below the subject looking up)",
    "high_angle": "high angle (camera above the subject looking down)",
    "dutch": "Dutch angle (tilt the camera so the horizon is diagonal)",
}
_FACIAL_DETAIL = re.compile(
    r"(?i)\b(?:face|head|eyes?|brows?|nose|mouth|lips?|cheeks?|chin|profile|"
    r"expressions?|gaze|tears?|smile[sd]?|looks?)\b"
    r"|脸|面|眼|眉|鼻|嘴|唇|下巴|表情|神情|泪"
)
_HANDS_ONLY_FRAME = re.compile(
    r"(?i)\b(?:hands only|hands and prop only|no faces?|without faces?|prop detail|"
    r"detail[- ]only|hands[- ]and[- ](?:tray|prop|letter)|detail shot)\b"
    r"|只有手|不见脸|不露面"
)
_INSET_HAND_SHOT = re.compile(
    r"(?i)(?:\binset\b.{0,120}\bhands?\b|"
    r"\b(?:woman|man|mother|father)(?:['’]s)\s+hands?\b|"
    r"女人的手|母亲的手)"
)
_FACE_FOCUS_WORDS = re.compile(
    r"(?i)\b(?:eyes?|face|mouth|gaze|expressions?|surprised|soften(?:s|ed)?)\b"
    r"|眼|眼神|脸|表情|嘴"
)
_NO_SECOND_PERSON = "no second face or other person visible anywhere in the frame"
_DOORWAY_OR_PEEPHOLE = re.compile(r"(?i)\b(?:doorways?|peepholes?)\b|门道|门口|窥视")
_BED_SCENE = re.compile(r"(?i)\b(?:beds?|bedrooms?|cots?|deathbeds?|sickbeds?)\b|床|病床|卧室")
_TEEN_STAGE_CUE = (
    "young teenager around 13-15 years old, youthful adolescent facial proportions, "
    "slight teenage build, clearly a school-age teen rather than an adult in their twenties"
)
_SCHOOL_APRON = re.compile(r"(?i)\b(?:patched\s+)?school\s+apron\b|校服罩裙|罩裙")
_NEGATION_FRAGMENT = re.compile(
    r"(?i)(?:"
    r"\s*[—–-]\s*(?:(?:he|she|they|him|her)\s+)?"
    r"(?:(?:is|are|was|were|does|do|did)\s+)?"
    r"(?:not present|does not appear|do not appear|doesn't appear|don't appear|"
    r"is not present|are not present)\s*[—–-]?"
    r"|"
    r"\s*\(\s*(?:(?:he|she|they|him|her)\s+)?"
    r"(?:(?:is|are|was|were|does|do|did)\s+)?"
    r"(?:not present|does not appear|do not appear|doesn't appear|don't appear|"
    r"is not present|are not present)\s*\)"
    r")"
)
_CAMERA_TOKEN_WORDS = re.compile(
    r"(?i)\b(?:extreme[_ -]?wide|extreme[_ -]?close(?:-up)?|wide(?:\s+shot)?|"
    r"medium(?:\s+shot)?|close(?:-up)?(?:\s+shot)?|low_angle|high_angle|"
    r"over_shoulder|dutch|low angle(?:\s+\([^)]*\))?|high angle(?:\s+\([^)]*\))?|"
    r"over-the-shoulder(?:\s+shot)?)\b"
)
_BARE_ACTION_VERB = re.compile(
    r"(?i)^\s*(?:walks?|walking|stands?|standing|sits?|sitting|looks?|looking)\s*$"
)


def _solo_person_guard(scene: str) -> str:
    """Solo-cast exclusivity; mention doorway or peephole only when the scene does."""
    blob = scene or ""
    extras: list[str] = []
    if re.search(r"(?i)\bdoorways?\b|门道|门口", blob):
        extras.append("doorway")
    if re.search(r"(?i)\bpeepholes?\b|窥视", blob):
        extras.append("peephole")
    if extras == ["doorway", "peephole"]:
        return _NO_SECOND_PERSON + ", doorway, or peephole"
    if extras:
        return _NO_SECOND_PERSON + ", or " + extras[0]
    return _NO_SECOND_PERSON


def _collapsed_action_prose(text: str) -> bool:
    """True when sanitizing left only camera labels or a bare verb."""
    blob = (text or "").strip()
    if not blob:
        return True
    stripped = _CAMERA_TOKEN_WORDS.sub(" ", blob)
    stripped = re.sub(r"[,;:]+", " ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip(" .")
    if not stripped:
        return True
    return bool(_BARE_ACTION_VERB.match(stripped) or _CAMERA_ONLY_ACTION.match(blob))


def _strip_negation_fragments(text: str) -> str:
    """Drop leftover absence fragments such as '—he is not present—'."""
    blob = text or ""
    if not blob or not _NEGATION_FRAGMENT.search(blob):
        return blob
    cleaned = _NEGATION_FRAGMENT.sub(" ", blob)
    cleaned = re.sub(r"\s*[—–]\s*[—–]\s*", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" ;,—–-")


_UNCAST_FIGURE = re.compile(
    r"(?i)\b(?:the face of the famous novelist|famous novelist|"
    r"imagined elderly man(?: with glasses)?|elderly man(?: with glasses)?|"
    r"older man|old man)\b"
    r"|著名小说家|戴眼镜的和蔼可亲的老年人|老年人"
)
_CAMERA_FACE_BOILERPLATE = re.compile(
    r"(?i)tight framing on the face, hands, or named object|"
    r"keep faces out of frame unless explicitly shown in the action|"
    r"crop tightly to the named detail"
)
_NEGATED_FACE = re.compile(
    r"(?i)\b(?:no|without)\s+faces?\b|\bfaces?\s+out of frame\b|"
    r"\b(?:the )?(?:mother'?s |her |his )?faces? (?:is|are) not visible\b|"
    r"没有脸|不露面"
)
_EXPLICIT_EXTREME_CLOSE = re.compile(
    r"(?i)\bextreme[_ -]close[- ]?ups?\b"
    r"|\bclose[- ]?up of the letter\b"
    r"|\b(?:the )?(?:mother'?s |her |his )?faces? (?:is|are) not visible\b"
)
_NAMED_PROP = re.compile(
    r"(?i)\b(?:(?:blue|crystal|white|lit)\s+)*(?:crystal\s+)?(?:vases?|envelopes?|candles?|cigars?)\b"
    r"|\bletters?\b(?![-\s]+writer)"
    r"|蓝色的?水晶花瓶|花瓶|信封|蜡烛|雪茄"
)
_ORPHAN_PROP_PRONOUN = re.compile(
    r"(?i)\b(?:near|beside|by|on|onto|with|toward|towards|to|at)\s+(?:it|them|this|that)\b"
)
_SINGULAR_MOTHER_ACTION = re.compile(
    r"(?i)\b(?:the|a|her)\s+mother(?:'s)?\b|\bmother(?:'s)?\s+(?:face|hand|eyes?|lifts?|opens?|reaches?)\b"
    r"|母亲"
)
_BED_CHILD_ACTION = re.compile(
    r"(?i)\b(?:dead\s+)?(?:boy|son)\b.{0,80}"
    r"\b(?:lies?|lying|still|bed|white shirt|eyes closed|closed eyes)\b"
    r"|\b(?:boy|son)\s+lies\b"
    r"|\bchild'?s small cold hand\b"
    r"|\b(?:boy|child|son).{0,40}\bwhite shirt\b"
    r"|\bchild'?s\s+(?:closed\s+)?eyes\b"
    r"|\bchild lies still\b"
    r"|\bnarrow bed\b"
    r"|\b(?:eyes closed|closed eyes)\b.{0,60}\bwhite shirt\b"
    r"|\bwhite shirt\b.{0,60}"
    r"\b(?:candles?|candlelight|eyes closed|closed eyes)\b"
    r"|男孩|儿子|儿童床|白衬衫"
)
# English possessive staging of the child (translation of 儿童床 / 孩子的手).
_EN_CHILD_POSSESSIVE_STAGE = re.compile(
    r"(?i)\bchild(?:'|’)s\s+(?:small\s+|little\s+|narrow\s+)?(?:bed|cot)\b"
    r"|\b(?:small\s+|little\s+|narrow\s+)?child(?:'|’)s\s+(?:bed|cot)\b"
    r"|\bchild(?:'|’)s\s+(?:small\s+|little\s+)?(?:clenched\s+|cold\s+)?hands?\b"
)
_GRIEVING_MOTHER_SCENE = re.compile(
    r"(?i)\b(?:child lies still|narrow bed|four candles|woman'?s hand|deathbed|"
    r"dead (?:boy|child|son)|griev(?:e|ing))\b"
    r"|死|儿子|儿童床|四支蜡烛|女人的手"
)
_MOURNING_OUTFIT = "dark mourning dress"
_MOTHER_CLONE_NAMES = frozenset(
    {"母亲", "寡妇母亲", "妈妈", "mother", "widow", "the mother", "the widow"}
)
_SCHOOL_UNIFORM_MARKERS = re.compile(
    r"(?i)\b(?:school(?:girl)?(?:[- ]style)?(?:\s+uniform|\s+top|\s+dress)?|"
    r"uniform|pinafore|collar|skirt)\b|校服|罩裙"
)
_BLATANT_MODERN_OUTFIT = re.compile(
    r"(?i)\b(?:hoodie|sneaker|sneakers|tracksuit|jeans|t-shirt|tee shirt)\b"
)


_FRAMING_SIZES = ("extreme_wide", "wide", "medium", "close", "extreme_close")
_CAMERA_ANGLES = ("over_shoulder", "low_angle", "high_angle", "dutch")


def _camera_tokens(shot: str) -> list[str]:
    """Keep one primary framing and at most one camera angle."""
    framing = ""
    angle = ""
    extras = []
    for part in shot.split(","):
        token = part.strip().casefold()
        if not token:
            continue
        if token in _FRAMING_SIZES:
            if not framing:
                framing = token
            continue
        if token in _CAMERA_ANGLES:
            if not angle:
                angle = token
            continue
        if token not in extras:
            extras.append(token)
    return [token for token in (framing, angle, *extras) if token]


_WIDER_REDRAW = re.compile(
    r"(?i)\b(?:face and shoulders|head and shoulders|half[- ]body|medium shot|"
    r"pull back|show (?:the )?faces?)\b"
    r"|脸和肩|面部和肩|半身"
)
_FULL_BODY_POSE = re.compile(
    r"(?i)\b(?:sits?|sitting|seated|stands?(?!\s+out)|standing|leans?(?:\s+back)?|leaning|"
    r"lies|lying|kneels?|kneeling|walks?|walking|runs?|running|"
    r"crouch(?:es|ing)?|drags?|dragging|peers?|peering|pulls?|pulling|"
    r"pushes?|pushing|carries|carrying|lifts?|lifting)\b"
    r"|坐|站|躺|跪|走|跑|蹲|倚靠|往.{0,8}一靠|拖|拉"
)
_PERSON_IN_ACTION = re.compile(
    r"(?i)\b(?:man|woman|girl|boy|child|person(?:\s+[A-Z])?|people|figure|someone|"
    r"narrator|writer|novelist|servant|butler|mother|father|daughter|son|"
    r"parent|widow|maid)\b"
    r"|男人|女人|女孩|男孩|孩子|作家|小说家|仆人|母亲|父亲"
)
_NAMED_ACTOR = re.compile(
    r"\b[A-Z][a-z]{1,30}\s+(?:stands?|standing|sits?|sitting|leans?|leaning|"
    r"lies|lying|walks?|walking|waits?|waiting|looks?|looking|holds?|holding|"
    r"checks?|checking|reads?|reading|reaches?|reaching|writes?|writing)\b"
)
_HAND_DETAIL = re.compile(
    r"(?i)\b(?:hands?|knuckles?|thumbs?|fingers?|palms?)\b|手|指关节|拇指|手指"
)
_HAND_CLOSE_DETAIL = re.compile(
    r"(?i)\b(?:hands?|knuckles?|fingers?|thumbs?|palms?)\b|指关节|指头|手指|手"
)
_CLOSEUP_CROP_LEAK = re.compile(
    r"(?i)(?:^|[;；]\s*)(?:"
    r"hands only(?:, no face(?:, hair, or outfit portrait)?)?|"
    r"hands and prop only(?:, no faces?)?|"
    r"crop tightly to the named detail|"
    r"do not pull back to a half-body or full-body view|"
    r"keep faces out of frame unless explicitly shown in the action"
    r")\s*"
)


def _primary_action_clause(text: str) -> str:
    return re.split(r"[;；]", text or "", maxsplit=1)[0]


def _hand_detail_closeup(text: str) -> bool:
    """Extreme close-up of hands, knuckles, or fingers stays a hands-only crop."""
    blob = text or ""
    if not blob:
        return False
    if re.search(r"(?i)\b(?:wide shot|extreme[_ ]wide)\b", blob) and not re.search(
        r"(?i)extreme[_ ]close", blob
    ):
        return False
    cleaned = re.sub(r"(?i)tight framing on the face, hands, or named object", " ", blob)
    close = bool(re.search(r"(?i)extreme[_ ]close|close[- ]?up", blob))
    if close and _HAND_CLOSE_DETAIL.search(cleaned):
        return True
    primary = _primary_action_clause(cleaned)
    return bool(
        re.search(r"(?i)extreme[_ ]close|close[- ]?up", primary)
        and _HAND_CLOSE_DETAIL.search(primary)
    )


def _wide_or_establishing(spec: PagePanelSpec) -> bool:
    tokens = _camera_tokens(spec.shot)
    if any(token in {"wide", "extreme_wide"} for token in tokens):
        return True
    blob = " ".join(filter(None, (spec.shot, spec.action)))
    return bool(re.search(r"(?i)\b(?:wide shot|establishing(?: shot)?)\b", blob))


def _strip_wide_closeup_rules(text: str) -> str:
    cleaned = _CLOSEUP_CROP_LEAK.sub(" ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" ;")


def _framing_text(spec: PagePanelSpec) -> str:
    """Framing follows the drawable action, not a narrative source beat."""
    shot = spec.shot_decision
    return " ".join(filter(None, (spec.action, shot.action if shot else "")))


def _planned_and_shot_names(spec: PagePanelSpec) -> list[str]:
    names = [raw.split("@", 1)[0] for raw in spec.characters if raw]
    shot = spec.shot_decision
    if shot is not None:
        names.extend(shot.people)
    return [name for name in names if name]


def _name_in_text(name: str, text: str) -> bool:
    if not name or not text:
        return False
    if name.isascii():
        return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I))
    return name.casefold() in text.casefold()


def _person_subject_in_action(spec: PagePanelSpec) -> bool:
    action = _framing_text(spec)
    if _PERSON_IN_ACTION.search(action) or _NAMED_ACTOR.search(action):
        return True
    return any(_name_in_text(name, action) for name in _planned_and_shot_names(spec))


_WIDE_ROOM_FURNITURE_RE = re.compile(
    r"(?i)(?:emptied|sparse|bare)\s+(?:apartment|room)"
    r"|\btwo\s+(?:thin\s+)?(?:camp\s+)?beds\b"
    r"|\bpacked\s+(?:moving\s+)?boxes\b.*\bbeds?\b"
    r"|\bbeds?\b.*\bpacked\s+(?:moving\s+)?boxes\b"
)


def _wide_room_furniture_action(spec: PagePanelSpec) -> bool:
    """True when room-scale multi-furniture inventory conflicts with a tight close-up."""
    return bool(_WIDE_ROOM_FURNITURE_RE.search(_framing_text(spec)))


def _full_posture_action(spec: PagePanelSpec) -> bool:
    """A seated, standing or multi-step body action cannot be a headless crop."""
    if not _FULL_BODY_POSE.search(_framing_text(spec)):
        return False
    # "a packet stands out" and "a sheet lies on the table" are object poses.
    return _person_subject_in_action(spec)


def _multi_person_full_action(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    people = shot.people if shot and shot.people else spec.resolved_cast or {}
    return len(people) > 1


def _promoted_shot_token(spec: PagePanelSpec) -> str:
    return "medium" if _multi_person_full_action(spec) else "close"


def _explicit_extreme_close_action(spec: PagePanelSpec) -> bool:
    """Grounded action that names an extreme close-up, letter crop, or hidden face."""
    return bool(_EXPLICIT_EXTREME_CLOSE.search(_framing_text(spec)))


_CORNER_CANDLES_RE = re.compile(
    r"(?i)(?:\bfour\s+(?:lit\s+)?candles?\b.{0,80}\bcorners?\b"
    r"|\bcorners?\b.{0,80}\bfour\s+(?:lit\s+)?candles?\b"
    r"|\b4\s+(?:lit\s+)?candles?\b.{0,80}\bcorners?\b"
    r"|床的四角.{0,30}四支蜡烛|四支蜡烛.{0,30}床的四角)"
)
_AJAR_DOOR_ROOM_RE = re.compile(
    r"(?i)(?:\b(?:slightly\s+|partly\s+|half[- ]?)?ajar\b|\bcracked\s+open\b|\bpartly\s+open\b)"
    r".{0,80}\b(?:show(?:s|ing)?|reveal(?:s|ing)?|into|glimpse|view(?:ing)?)\b"
    r".{0,80}\b(?:room|interior|bedroom|study|parlor|parlour|chamber|apartment|flat)\b"
    r"|(?:微开|半开|虚掩).{0,40}(?:露出|可见|看到|显现).{0,40}(?:房间|屋里|室内|卧室)"
)


def _four_corner_candles_scene(spec: PagePanelSpec) -> bool:
    """True when the panel requires four candles at all four corners of a bed/furniture."""
    shot = spec.shot_decision
    blob = " ".join(
        part
        for part in (
            spec.action,
            shot.action if shot else "",
            spec.setting_ref,
            shot.setting if shot else "",
        )
        if part
    )
    return bool(_CORNER_CANDLES_RE.search(blob))


def _has_cross_generation_same_gender(people: dict[str, PanelPerson]) -> bool:
    """True when a panel pairs a child/teen and an adult/elderly character of the same gender."""
    for gender in ("female", "male"):
        stages = {
            (person.stage or "").strip().casefold()
            for person in people.values()
            if person.gender == gender
        }
        has_young = bool(stages & {"child", "teen"})
        has_older = bool(stages & {"adult", "elderly"})
        if has_young and has_older:
            return True
    return False


def _effective_camera_tokens(spec: PagePanelSpec) -> list[str]:
    tokens = _camera_tokens(spec.shot)
    # Four corner candles need a room-scale frame; even an explicit extreme close
    # on the face cannot show candles at all four bed corners.
    if _four_corner_candles_scene(spec):
        angle = [token for token in tokens if token in _CAMERA_ANGLES]
        extras = [
            token for token in tokens if token not in _FRAMING_SIZES and token not in _CAMERA_ANGLES
        ]
        return ["wide", *angle, *extras]
    if _explicit_extreme_close_action(spec):
        angle = [token for token in tokens if token in _CAMERA_ANGLES]
        extras = [
            token for token in tokens if token not in _FRAMING_SIZES and token not in _CAMERA_ANGLES
        ]
        return ["extreme_close", *angle, *extras]
    if "extreme_close" in tokens and (
        _multi_person_full_action(spec) or _full_posture_action(spec)
    ):
        replacement = _promoted_shot_token(spec)
        return [replacement if token == "extreme_close" else token for token in tokens]
    if "close" in tokens and _full_posture_action(spec) and _wide_room_furniture_action(spec):
        return ["medium" if token == "close" else token for token in tokens]
    return tokens


_SPEAKING_OR_POSTURE_RE = re.compile(
    r"(?i)\b(?:speaks?|speaking|talks?|talking|whispers?|whispering|replies?|replying|"
    r"murmurs?|murmuring|posture|shoulders?|leaning|two[- ]?shot|conversation)\b"
    r"|说话|开口|低声|姿态|交谈"
)
_EXPLICIT_HANDS_ONLY_RE = re.compile(
    r"(?i)\b(?:inset|hands[- ]?only|only\s+(?:the\s+)?hands?|no\s+face|faceless|"
    r"crop(?:ped)?\s+to\s+(?:the\s+)?hands?)\b|只有手|不见脸|不露面"
)


def _inset_hand_only(text: str) -> bool:
    """An inset or isolated woman's/mother's hand is a hands-only crop."""
    blob = text or ""
    if not blob or not _INSET_HAND_SHOT.search(blob):
        return False
    cleaned = _NEGATED_FACE.sub(" ", blob)
    if _FACE_FOCUS_WORDS.search(cleaned):
        return False
    if _SPEAKING_OR_POSTURE_RE.search(cleaned) and not _EXPLICIT_HANDS_ONLY_RE.search(cleaned):
        return False
    return True


def _cast_wants_face_focus(shot: ShotDecision | None, action: str = "") -> bool:
    """Eyes, face, or expression focus is never a hands-and-prop crop."""
    if shot is not None and any(
        (person.focus or "").strip().casefold() in {"eyes", "eye", "face", "expression"}
        for person in shot.people.values()
    ):
        return True
    cleaned = _CAMERA_FACE_BOILERPLATE.sub(" ", action or "")
    cleaned = _NEGATED_FACE.sub(" ", cleaned)
    return bool(_FACE_FOCUS_WORDS.search(cleaned))


def _hands_only_frame(text: str) -> bool:
    """Hands, props, or an explicit no-face crop cannot demand a facial portrait."""
    blob = text or ""
    if _cast_wants_face_focus(None, blob):
        return False
    if _inset_hand_only(blob) or _hand_detail_closeup(blob):
        return True
    if _EXPLICIT_EXTREME_CLOSE.search(blob) and (
        _NEGATED_FACE.search(blob) or re.search(r"(?i)close[- ]?up of the letter", blob)
    ):
        return True
    if _HANDS_ONLY_FRAME.search(blob) or _NEGATED_FACE.search(blob):
        return not bool(_FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", blob)))
    return False


def _face_shot(spec: PagePanelSpec) -> bool:
    """A reaction or facial close-up must keep the face in frame."""
    framed = _framing_text(spec)
    if _hands_only_frame(framed):
        return False
    if spec.role == "reaction":
        return True
    return bool(_FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", framed)))


def _object_detail_crop(spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """An object or detail extreme close-up is not a character portrait."""
    if not _detail_frame(spec):
        return False
    if _scene_forbids_hands_only_crop(spec, shot):
        return False
    text = f"{spec.action} {shot.action} {spec.setting_ref}"
    if _non_hand_body_detail(text) and not _hands_only_frame(text):
        return False
    if _action_depicts_visible_person(spec) and not _hands_only_frame(text):
        return False
    if _hands_only_frame(text):
        return True
    if _prop_focus_extreme_close(spec, shot):
        return True
    if _FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", text)):
        return False
    return True


def _action_shows_person(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    action = _framing_text(spec)
    names = [card.name for card in state.characters]
    names.extend(_planned_and_shot_names(spec))
    names.extend(shot.people)
    named = any(_name_in_text(name, action) for name in names)
    hands = bool(_HAND_DETAIL.search(action))
    depicted = bool(
        named or hands or _PERSON_IN_ACTION.search(action) or _NAMED_ACTOR.search(action)
    )
    if not spec.characters:
        # An empty planned cast does not inherit a narrator or a face mentioned
        # only as part of an object detail. A named person or a requested hand stays.
        return depicted
    if _prop_focus_extreme_close(spec, shot):
        return True
    if _FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", action)) or body_part_visible(action):
        return True
    if _PERSON_IN_ACTION.search(action) or named:
        return True
    # A held or handled prop keeps its owner even when the plan used a role noun.
    if _PERSON_OBJECT_ACTION.search(action) and (spec.characters or shot.people):
        return True
    return bool(_FULL_BODY_POSE.search(action) and _person_subject_in_action(spec))


def _scenery_close_up(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """Object, detail, or empty-cast close-ups with no depicted person."""
    if _prop_focus_extreme_close(spec, shot) and (spec.characters or shot.people):
        return False
    if _action_shows_person(state, spec, shot):
        return False
    tokens = _effective_camera_tokens(spec)
    close = "close" in tokens or "extreme_close" in tokens
    action = _framing_text(spec)
    objectish = bool(
        spec.role == "detail"
        or _OBJECT_DETAIL.search(action)
        or re.search(r"(?i)\btop[- ]down\b|directly above", action)
    )
    if not spec.characters and (close or objectish or not shot.people):
        return True
    return bool((close or objectish) and not _action_shows_person(state, spec, shot))


def _object_or_empty_cast_shot(spec: PagePanelSpec) -> bool:
    tokens = _effective_camera_tokens(spec)
    close = "close" in tokens or "extreme_close" in tokens
    action = _framing_text(spec)
    objectish = bool(
        spec.role == "detail"
        or _OBJECT_DETAIL.search(action)
        or re.search(r"(?i)\btop[- ]down\b|directly above", action)
    )
    return (not spec.characters) or bool(close and objectish) or objectish


def _prune_undepicted_people(state: AgentState, spec: PagePanelSpec) -> bool:
    """Drop off-screen people when the drawable action shows no person."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    if _prop_focus_extreme_close(spec, shot):
        return False
    if _action_shows_person(state, spec, shot):
        return False
    action = _framing_text(spec)
    planned = _planned_panel_names(state, spec)
    if any(
        name in shot.people
        and (
            _name_shown_in_action(state, spec, name, action)
            or _function_role_in_action(state, name, action)
            or any(_label_in_action(label, action) for label in _planned_labels(state, name))
        )
        for name in planned
    ):
        return False
    if not _object_or_empty_cast_shot(spec):
        return False
    shot.people = {}
    if shot.binding is not None:
        shot.binding.subjects = []
        shot.binding.narrator = ""
        shot.binding.narrator_at = None
        shot.binding.narrator_span = ""
    return True


_OBJECT_DETAIL = re.compile(
    r"(?i)\b(?:envelopes?|packets?|cards?|keys?|papers?|sheets?|notes?|letters?|"
    r"cups?|props?|objects?|parcels?|boxes?)\b"
    r"|\btop[- ]down\b|信封|纸页|卡片|钥匙"
)
_PERSON_OBJECT_ACTION = re.compile(
    r"(?i)\b(?:holds?|holding|grips?|gripping|reads?|reading|looks?|looking|"
    r"reaches?|reaching|touches|touching|writes?|writing|opens?|opening|"
    r"carries|carrying|picks?|picking|handing|shows?|showing)\b"
)


def _object_close_crop(spec: PagePanelSpec) -> bool:
    """A close shot of a prop or top-down object is not a character portrait."""
    tokens = _effective_camera_tokens(spec)
    shot = spec.shot_decision
    text = " ".join(filter(None, (spec.action, shot.action if shot else "", spec.setting_ref)))
    close = "close" in tokens or bool(re.search(r"(?i)\bclose[- ]?up\b|\btop[- ]down\b", text))
    if not close:
        return False
    if _hands_only_frame(text):
        return True
    if _FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", text)):
        return False
    if not _OBJECT_DETAIL.search(text):
        return False
    if re.search(r"(?i)\btop[- ]down\b", text):
        return True
    return not _PERSON_OBJECT_ACTION.search(text)


def _medium_character_shot(spec: PagePanelSpec) -> bool:
    """Medium character framing, including a live ``medium shot`` label."""
    if _hands_only_frame(_framing_text(spec)):
        return False
    tokens = _effective_camera_tokens(spec)
    if "medium" in tokens:
        return True
    shot = spec.shot_decision
    blob = " ".join(filter(None, (spec.shot, spec.action, shot.action if shot is not None else "")))
    return bool(re.search(r"(?i)\bmedium shot\b", blob))


def _detail_frame(spec: PagePanelSpec) -> bool:
    if _wide_or_establishing(spec) or _medium_character_shot(spec):
        return False
    if _hands_only_frame(_framing_text(spec)):
        return True
    if _action_depicts_visible_person(spec) and not _hands_only_frame(_framing_text(spec)):
        return False
    if _full_posture_action(spec) or _face_shot(spec):
        return False
    return (
        spec.role == "detail"
        or "extreme_close" in _effective_camera_tokens(spec)
        or _object_close_crop(spec)
    )


def _camera_prefix_tokens(action: str) -> tuple[list[str], str]:
    prefix, separator, rest = (action or "").partition(";")
    tokens = _camera_tokens(prefix)
    if separator and tokens and all(token in PAGE_PLAN_SHOTS for token in tokens):
        return tokens, rest.strip()
    return [], action or ""


def _face_in_frame(spec: PagePanelSpec, person: PanelPerson, action: str) -> bool:
    if _HIDE_HEAD_NOTE_RE.search(action) or "extreme_wide" in _camera_tokens(spec.shot):
        return False
    if _hands_only_frame(action):
        return False
    if person.focus or _detail_frame(spec):
        return bool(_FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", person.focus or action)))
    return _stage_visible(action)


_BEDSIDE_MEMORY_SCENE = re.compile(
    r"(?i)\b(?:bedside|bed|deathbed|memory|memories|flashback|inset|boy|candles?|"
    r"forehead|towel)\b|床|蜡烛|回忆"
)


def _letter_eyes_closeup(spec: PagePanelSpec, action: str = "") -> bool:
    """A close letter page that also shows the reader's eyes or expression."""
    tokens = _effective_camera_tokens(spec)
    if "extreme_close" not in tokens and "close" not in tokens:
        return False
    shot = spec.shot_decision
    if _deathbed_action_panel(spec, shot or ShotDecision()):
        return False
    shot_action = shot.action if shot else ""
    blob = _strip_layout_page_refs(" ".join(filter(None, (action, spec.action, shot_action))))
    blob = _strip_narrative_letter_refs(blob)
    scene = f"{blob} {spec.setting_ref or ''} {(shot.setting if shot else '') or ''}"
    if _BEDSIDE_MEMORY_SCENE.search(scene):
        return False
    if re.search(
        r"(?i)\b(?:leans?\s+back|chest\s+height|cigars?|cigarettes?|"
        r"smolders?|smoulders?|armchair|high[- ]backed\s+chair)\b|靠回|倚着|雪茄",
        blob,
    ):
        return False
    if not _paper_closeup_shot(spec):
        return False
    letter = bool(
        re.search(
            r"(?i)\b(?:letter|letter\s+page|page\s+of\s+the\s+letter|"
            r"opened\s+page|handwritten\s+page|stationery)\b|信纸|信页",
            blob,
        )
    )
    eye_blob = re.sub(
        r"(?i)\b(?:closed\s+eyes?|eyes?\s+closed|eyes?\s+shut|shut\s+eyes?)\b|合上|闭着",
        " ",
        blob,
    )
    eyes = bool(
        re.search(
            r"(?i)\b(?:reading eyes|eyes soften|eyes?|expression|surprised)\b|眼|表情",
            eye_blob,
        )
    )
    return letter and eyes


def _camera_action(spec: PagePanelSpec, shot: ShotDecision) -> str:
    """Expand camera shorthand without changing the source-grounded action."""
    tokens = _effective_camera_tokens(spec)
    if _letter_eyes_closeup(spec, shot.action):
        cues = [_LETTER_EYES_CLOSEUP_RULE]
    else:
        cues = [
            (
                "over-the-shoulder shot (rear three-quarter angle past the single "
                "character's shoulder looking toward the prop or scene; only one person "
                "in frame, no second foreground or facing figure)"
                if t == "over_shoulder" and len(shot.people) <= 1
                else _CAMERA_FRAMING[t]
            )
            for t in tokens
            if t in PAGE_PLAN_SHOTS
        ]
        if (
            _detail_frame(spec)
            and not _action_depicts_visible_person(spec)
            and not _scene_forbids_hands_only_crop(spec, shot)
        ):
            cues.append(
                "crop tightly to the named detail; do not pull back to a "
                "half-body or full-body view; "
                "keep faces out of frame unless explicitly shown in the action"
            )
    _, action = _camera_prefix_tokens(shot.action)
    drawn = action or shot.action
    if _wide_or_establishing(spec):
        drawn = _strip_wide_closeup_rules(drawn) or drawn
    if not cues:
        return drawn
    # Blocking repairs already carry a camera token; drop a mismatched prefix
    # so the prompt never mixes close-up, extreme_close and a detail crop.
    return "; ".join([*cues, drawn])


def _redraw_correction(
    art: PanelArt | None,
    action: str,
    setting: str,
    identities: list[str],
    blank: bool,
    script_rule: str = _SCRIPT_RULE,
    framing: str = "",
    scenery: bool = False,
    hands_only: bool = False,
    face_focus: bool = False,
    written_ink: bool = False,
) -> str:
    """Use only the rejected verdict and structured checks, never generated review prose.

    An unreviewed/manual reroll has no grounded correction. For unclassified
    defects reinforce the existing subject and framing constraints only.
    """
    if not art or not art.redraw_requested or art.consistent is not False:
        return ""
    checks = art.review_checks
    instructions = []
    framed = action
    if identities:
        supporting = _cast_filtered_supporting_figures(
            None, framed, action, setting, identities=identities
        )
        if staged_figure_count(framed):
            if supporting:
                instructions.append(
                    "show exactly the specified named people once each, "
                    "plus the unnamed supporting figures described in the action: " + supporting
                )
            else:
                instructions.append(
                    "show exactly the specified named people once each, "
                    "plus only figures the action stages"
                )
        elif supporting:
            instructions.append(
                "show exactly the specified named people once each, "
                "plus the unnamed supporting figures described in the action: " + supporting
            )
        elif wide_public_shot(
            ShotDecision(action=action, setting=setting), f"{action} {setting}", setting
        ):
            instructions.append(
                "show the specified named foreground people once each; "
                "distant anonymous background atmosphere is allowed; "
                "no other foreground people"
            )
        else:
            if action_stages_unnamed_companion(framed):
                instructions.append(
                    "show exactly the specified named people once each, "
                    "plus the unnamed child or person the action stages; no others"
                )
            else:
                instructions.append("show exactly the specified people once each, no others")
    elif (
        body_part_visible(framed)
        or staged_figure_count(framed)
        or action_depicts_unnamed_person(framed)
    ):
        instructions.append(
            "show the body part or figures the action requires; do not add other people"
        )
    else:
        instructions.append("keep the entire frame free of people")
    if checks.get("cast_mismatch") or checks.get("extra_person") or checks.get("missing_named"):
        instructions.append("check the background and frame edges for duplicates or omissions")
    # Older checkpoints have only the original consistency flags.
    fields = [
        field
        for field in ("age", "stage", "gender")
        if checks.get(f"{field}_conflict")
        or checks.get(f"{field}_unconfirmed")
        or checks.get(f"{field}_consistent") is False
    ]
    if fields and identities and not (hands_only or _hands_only_frame(action)):
        instructions.append(
            f"match the grounded {', '.join(fields)} for each subject: " + "; ".join(identities)
        )
    if checks.get("appearance_unconfirmed"):
        instructions.append("preserve each subject's stated visible features within the given crop")
    if written_ink:
        blank = False
    if checks.get("blank_surface_marks") or (
        blank and (checks.get("readable_text") or checks.get("handwriting_script"))
    ):
        instructions.append(_BLANK_RULE)
    elif checks.get("readable_text"):
        instructions.append(_WRITTEN_INK_REDRAW_RULE if written_ink else _PRINT_RULE)
    if written_ink and (
        checks.get("handwriting_script")
        or checks.get("latin_handwriting")
        or checks.get("readable_text")
    ):
        if _WRITTEN_INK_REDRAW_RULE not in instructions:
            instructions.append(_WRITTEN_INK_REDRAW_RULE)
    elif not blank and checks.get("handwriting_script"):
        instructions.append(script_rule)
    detail = checks.get("observation_mismatch") or checks.get("inspection_defects_present")
    if checks.get("action_or_framing_mismatch") or checks.get("action_consistent") is False:
        # When both checks fail, the detail clause already repeats the entire shot.
        instructions.append(
            "match this framing and visible action precisely" + ("" if detail else ": " + action)
        )
        tokens = _camera_tokens(framing)
        letter_action = _strip_narrative_letter_refs(action)
        letter_eyes = bool(
            re.search(r"(?i)\b(?:letter|page)\b", letter_action)
            and re.search(
                r"(?i)\b(?:reading eyes|eyes soften|eyes?|expression|surprised)\b",
                letter_action,
            )
            and not _BEDSIDE_MEMORY_SCENE.search(letter_action)
        )
        if "extreme_wide" in tokens and identities and not scenery:
            instructions.append(
                "pull the camera far back; the figure is tiny in the distant environment"
            )
        elif letter_eyes and ("extreme_close" in tokens or "close" in tokens):
            instructions.append(_LETTER_EYES_CLOSEUP_RULE)
        elif "extreme_close" in tokens:
            if face_focus or _cast_wants_face_focus(None, action):
                instructions.append(
                    "tight close-up filling the frame with the specified eyes, face, "
                    "or expression; keep the face in frame; no full-body person or portrait; "
                    "do not pull back to a portrait crop"
                )
            else:
                instructions.append(
                    "tight close-up filling the frame with the specified object/detail; "
                    "hands and prop only, no faces; no full-body person or portrait; "
                    "do not pull back to a portrait crop"
                )
        elif "close" in tokens:
            _hand_prop_close = bool(
                re.search(
                    r"(?i)\b(?:hand|hands|fingers?|holds?|holding|grips?|gripping|grasps?|"
                    r"grasping|touches?|touching)\b|手|握|拿|抓",
                    action or "",
                )
                and re.search(
                    r"(?i)\b(?:carpet|rug|cloth|curtain|door|doorknob|latch|handle|desk|"
                    r"table|vase|flowers?|letter|paper|book|candle|pen|quill|cup|tray|brush)\b"
                    r"|地毯|门|桌|花瓶|信|纸|书|蜡烛",
                    action or "",
                )
            )
            if scenery or hands_only or _hands_only_frame(action):
                instructions.append(
                    "tight close-up filling the frame with the specified object/detail; "
                    "hands and prop only, no faces; no full-body person or portrait"
                )
            elif _hand_prop_close:
                instructions.append(
                    "tight chest-up close-up framing the face and the hand holding the named "
                    "prop clearly in frame, subject filling the frame; "
                    "no full-body or full-bed wide view"
                )
            elif face_focus or _cast_wants_face_focus(None, action):
                instructions.append(
                    "tight crop on the upper torso and face, subject filling the frame; "
                    "no full-body or full-bed wide view"
                )
            else:
                instructions.append(
                    "tight crop on the upper torso and face, subject filling the frame; "
                    "no full-body or full-bed wide view"
                )
    if detail:
        detail_action = _blank_paper_review_text(action) if blank else action
        detail_setting = _blank_paper_review_text(setting) if blank else setting
        instructions.append(
            "reproduce every stated prop, placement, count and detail exactly as written: "
            + "; ".join(filter(None, (detail_setting, detail_action)))
        )
    if setting:
        instructions.append(f"keep the grounded setting: {setting.strip(' ;')}")
    if len(instructions) == 1:
        instructions.append("preserve the specified crop and pose without adding another view")
    # Vary the priority on consecutive rejects even when the same checks fail.
    if art.redraws % 2:
        instructions.reverse()
    return "Correction: " + _join_prompt_clauses(instructions)


_UNDIVIDED_FRAME = "single undivided frame, no split-screen, no multi-panel collage"
_UNREADABLE_PAPER_CLOSEUP = (
    "blank or faint unreadable ink texture only, no legible letters, words, or cursive script"
)
_BLANK_CREAM_PAPER_CLOSEUP = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
)
_FAINT_INK_TEXTURE = re.compile(
    r"(?i)(?:blank cream paper with )?faint out-of-focus(?: ink)? texture(?: only)?"
    r"|faint unreadable(?: ink)? texture(?: only)?"
    r"|blank or faint unreadable ink texture only"
    r"(?:, no legible letters, words, or cursive script)?"
)
_PERIOD_SPORT_COAT_REWRITE = (
    "period early-1900s tailored light wool outing jacket over a waistcoat, white shirt, and tie"
)
_PERIOD_SPORT_COAT_RE = re.compile(
    r"(?i)\b(?:a\s+|an\s+)?(?:(?:light[- ]colored|light|stylish|dashing|casual|"
    r"charming|smart|bright)\s+)*"
    r"sports?\s+(?:coats?|suits?|jackets?|outfits?|attire)\b|运动服|运动装"
)
_EXTREME_CLOSE_DETAIL = re.compile(
    r"(?i)\b(?:eyes?|face|hands?|paper|letter|page|quill|object|reflection)\b"
    r"|眼|脸|手|纸|信"
)
# A blank-paper close-up still has to be a drawn sheet, not a flat colour field.
_CLOSEUP_CROP_RULE = (
    "tight crop: the subject fills most of the frame and is cropped above the waist; "
    "do not show the legs, feet, shoes, skirt hem, or a standing full-length figure; "
    "no three-quarter or full-body composition"
)

_PAPER_SHEET_RULE = (
    "draw the paper as a physical sheet: show the sheet's edges or corners, "
    "subtle paper grain, faint creases and a soft shadow along at least one edge, "
    "with a narrow margin of the desk, table or background visible around the sheet; "
    "never a flat uniform colour field filling the whole frame"
)
# Blank paper must stay a clean empty surface: asking for grain, creases or
# shadows made the generator draw faint lines that review rejects as marks.
_BLANK_PAPER_SHEET_RULE = (
    "draw the paper as a physical sheet: show the sheet's edges or corners, "
    "with a narrow margin of the desk, table or background visible around the sheet; "
    "the sheet surface stays plain, smooth and empty, with no grain lines, no creases, "
    "no hatching and no shadow lines drawn across the paper; "
    "never a flat uniform colour field filling the whole frame"
)
_EMPTY_BED_RULE = (
    "no second person lying on the bed or anywhere else in the frame; "
    "the bed is empty or out of view"
)
_VISIBLE_EMPTY_BED_RULE = (
    "no second person lying on the bed or anywhere else in the frame; "
    "the bed stays empty and visible as part of the room"
)
_BAREFOOT_RULE = "barefoot, no shoes or socks"
_SOLO_CORRIDOR_RULE = (
    "she is alone in the corridor; no other person, background figure, bystander, "
    "or distant silhouette anywhere in the frame"
)
_FOOTWEAR_RE = re.compile(r"(?i)\b(?:shoes?|boots?|socks?|slippers?|footwear|heels?)\b")
_LOWER_BODY_RE = re.compile(
    r"(?i)\b(?:skirts?|trousers|pants|slacks|footwear|shoes?|boots?|socks?|stockings?|"
    r"ankle[- ]length|floor[- ]length|knee[- ]length|"
    r"travell?ing bag|suitcase|luggage|kept at the door)\b"
)
_DISTANT_INVENTORY_RE = re.compile(
    r"(?i)\b(?:cabinets?|paintings?|books?|curtained windows?|distant furniture|"
    r"bookshelves?|wardrobes?)\b"
)
_PAPER_CLOSEUP_RE = re.compile(
    r"(?i)\b(?:letter|newspaper|paper|page|envelope|stationery|manuscript)\b|信|报纸|纸"
)
_HANDWRITING_LINE_RE = re.compile(
    r"(?i)\b(?:the\s+)?(?:opening|first|top)\s+line(?:\s+of\s+the\s+first\s+page)?\b"
    r"|\btop line of the first page\b"
    r"|\bwritten in a shaky slanting hand\b"
    r"|\bshaky slanting hand\b"
    r"|\bfresh paper\b"
    r"|\bhandwritten letter\b"
    r"|\bhandwritten(?:\s+chinese)?\s+salutation(?:\s+is\s+legible)?\b"
    r"|\bsalutation\b"
    r"|\blegible\b"
)


def _barefoot_action(text: str) -> bool:
    return bool(re.search(r"(?i)\b(?:bare feet|barefoot)\b|赤脚|光脚", text or ""))


def _strip_scene_barefoot_clauses(outfit: str) -> str:
    """Drop barefoot / no-blanket scene notes from a stage outfit lock."""
    kept = []
    for clause in re.split(r"\s*;\s*", outfit or ""):
        piece = clause.strip()
        if not piece:
            continue
        if re.search(r"(?i)\b(?:bare\s*feet|barefoot)\b|赤脚|光脚", piece):
            continue
        if re.fullmatch(r"(?i)no blanket|without (?:a )?blanket", piece):
            continue
        kept.append(piece)
    return "; ".join(kept)


def _strip_footwear_clauses(outfit: str) -> str:
    kept = []
    for clause in re.split(r"\s*[,;]\s*", outfit or ""):
        piece = clause.strip()
        if not piece or _FOOTWEAR_RE.search(piece):
            continue
        kept.append(piece)
    return ", ".join(kept)


def _tight_close_shot(spec: PagePanelSpec) -> bool:
    tokens = _effective_camera_tokens(spec)
    if "extreme_close" in tokens:
        return True
    if "close" not in tokens:
        return False
    blob = _framing_text(spec)
    return bool(
        _FACIAL_DETAIL.search(_NEGATED_FACE.sub(" ", blob))
        or _OBJECT_DETAIL.search(blob)
        or spec.role == "detail"
        or _letter_page_closeup(spec)
    )


def _strip_closeup_full_body_cues(text: str) -> str:
    """Close-ups keep face framing; drop contradictory full-body pose cues."""
    cleaned = re.sub(
        r"(?i)(?<!half-body or )(?<!no )(?<!no-)\b(?:full[- ]body(?: view| shot| composition)?|"
        r"full figure|head[- ]to[- ]toe)\b",
        " ",
        text or "",
    )
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:.")


_UPPER_BODY_GARMENT_RE = re.compile(
    r"(?i)\b(?:jacket|coat|overcoat|tailcoat|waistcoat|vest|shirt|blouse|smock|"
    r"suit|dress|gown|livery|sweater|cardigan|collar|tie|cravat|cape|shawl|robe|tunic)\b"
)


def _strip_closeup_leg_cues(outfit: str) -> str:
    """A close-up does not need legs, stockings, skirt hems, or shoes."""
    kept = []
    for clause in re.split(r"\s*[;,]\s*", outfit or ""):
        piece = clause.strip()
        if not piece:
            continue
        if re.search(
            r"(?i)\b(?:bare legs|stockings?|tights|skirt hem|hems?|ankles?|feet)\b",
            piece,
        ):
            continue
        kept.append(piece)
    return "; ".join(kept)


_FULL_LENGTH_DRESS_MOD_RE = re.compile(
    r"(?i)\b(?:long|full[- ]length|floor[- ]length|ankle[- ]length)\s+(?=(?:dress|gown)\b)"
)


def _strip_closeup_outfit(outfit: str) -> str:
    kept = []
    for clause in re.split(r"\s*[,;]\s*", outfit or ""):
        piece = clause.strip()
        if not piece:
            continue
        if _LOWER_BODY_RE.search(piece):
            if _UPPER_BODY_GARMENT_RE.search(piece):
                subparts = [
                    sub.strip()
                    for sub in re.split(r"\s+\b(?:and|with)\b\s+", piece, flags=re.I)
                    if sub.strip() and not _LOWER_BODY_RE.search(sub)
                ]
                if subparts:
                    piece = " and ".join(subparts)
                else:
                    continue
            else:
                continue
        piece = _FULL_LENGTH_DRESS_MOD_RE.sub("", piece).strip()
        if piece:
            kept.append(piece)
    return ", ".join(kept)


def _omit_extreme_close_outfit(spec: PagePanelSpec) -> bool:
    """Extreme close-ups of paper, eyes, hands, or objects do not need a full outfit."""
    tokens = _effective_camera_tokens(spec)
    if "extreme_close" not in tokens:
        return False
    blob = _framing_text(spec)
    return bool(_EXTREME_CLOSE_DETAIL.search(blob) or spec.role == "detail")


def _pre_1935_era(era: str, style_guide: str = "") -> bool:
    if classify_era(era, style_guide) == "historical":
        return True
    years = [
        int(year) for year in re.findall(r"\b(1[0-9]{3}|20[0-2][0-9])\b", f"{era} {style_guide}")
    ]
    return bool(years) and max(years) < 1935


def _rewrite_period_sport_coat(text: str, era: str, style_guide: str = "") -> str:
    blob = text or ""
    if not blob or not _pre_1935_era(era, style_guide):
        return blob
    return _PERIOD_SPORT_COAT_RE.sub(_PERIOD_SPORT_COAT_REWRITE, blob)


def _strip_closeup_inventory(text: str, action: str = "") -> str:
    kept = []
    action_blob = action or ""
    for clause in re.split(r"\s*[,;]\s*", text or ""):
        piece = clause.strip()
        if not piece:
            continue
        if _DISTANT_INVENTORY_RE.search(piece):
            continue
        if re.search(r"(?i)\bcandle\b", piece) and not re.search(r"(?i)\bcandle\b", action_blob):
            continue
        kept.append(piece)
    return ", ".join(kept)


def _neutralize_paper_closeup_text(text: str) -> str:
    cleaned = text or ""
    if not cleaned:
        return cleaned
    if re.search(
        r"(?i)\b(?:letter|manuscript|page|paper|envelope|handwrit|cursive)\b|信|纸|手稿",
        cleaned,
    ):
        return _blank_unlettered_paper_action(cleaned)
    sanitized = _sanitize_legible_letter_action(cleaned)
    quoted_ink = sanitized != cleaned
    cleaned = sanitized or cleaned
    demanded = bool(
        re.search(
            r"(?i)\b(?:salutation|legible|top line of the first page|handwritten chinese)\b",
            cleaned,
        )
    )
    cleaned = _HANDWRITING_LINE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:.")
    if quoted_ink:
        return cleaned
    if demanded and _BLANK_CREAM_PAPER_CLOSEUP not in cleaned:
        cleaned = f"{cleaned} {_BLANK_CREAM_PAPER_CLOSEUP}".strip()
    return cleaned


def _strip_narrative_letter_refs(text: str) -> str:
    """'the present letter scene' / 'letter-writer' name the story frame, not a letter prop."""
    blob = _strip_letter_writer_name(text or "")
    return re.sub(
        r"(?i)\b(?:the\s+)?(?:present|current|ongoing|framing|surrounding)?\s*letter\s+"
        r"(?:scene|narrative|story|frame|sequence)\b|信中(?:的)?(?:场景|回忆)",
        " scene ",
        blob,
    )


def _strip_letter_writer_name(text: str) -> str:
    """The character name 'letter-writer' is a person, never a letter or paper prop."""
    return re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " person ", text or "")


def _paper_closeup_shot(spec: PagePanelSpec) -> bool:
    if not _tight_close_shot(spec):
        return False
    blob = _strip_layout_page_refs(
        " ".join(
            filter(
                None,
                (
                    spec.action,
                    spec.setting_ref,
                    spec.shot_decision.action if spec.shot_decision else "",
                    spec.shot_decision.setting if spec.shot_decision else "",
                ),
            )
        )
    )
    blob = _strip_narrative_letter_refs(blob)
    blob = _BLANK_PAPER_CLAUSE_RE.sub(" ", blob)
    blob = re.sub(r"(?i)plain blank unruled cream paper.*$", " ", blob)
    return bool(_PAPER_CLOSEUP_RE.search(blob))


def _hands_only_identity_cues(state: AgentState, name: str, visual: PanelPerson) -> str:
    """Gender and sleeve cues for a hands-only crop, without face or full-body looks."""
    row = bible_row(state, name)
    gender = visual.gender if visual.gender in {"male", "female"} else ""
    if not gender and row is not None and row.gender in {"male", "female"}:
        gender = row.gender
    bits = []
    if gender:
        noun = "woman's" if gender == "female" else "man's"
        if (visual.stage or "") in {"child", "teen"}:
            noun = "girl's" if gender == "female" else "boy's"
        bits.append(f"; gender: {gender}; {noun} hands and wrists")
    skin_blob = " ".join(
        filter(
            None,
            (
                visual.face,
                row.face_lock if row is not None else "",
                row.identity_line if row is not None else "",
            ),
        )
    )
    if re.search(
        r"(?i)vienna|central european|austrian|european", state.era or ""
    ) and not re.search(
        r"(?i)\b(?:dark[- ]skinned|brown skin|black skin|olive skin|tanned|bronze|ebony)\b",
        skin_blob,
    ):
        bits.append("; fair light European skin tone matching the character's complexion")
    outfit = (visual.outfit or "").strip()
    if not outfit and row is not None:
        outfit = (
            _timed_lock(row.stage_outfits or {}, row.outfit_lock or "", visual, shared=True) or ""
        ).strip()
    sleeves = []
    for clause in re.split(r"\s*[;,]\s*|\s+\b(?:with|and|over)\b\s+", outfit):
        piece = clause.strip()
        if not piece or _LOWER_BODY_RE.search(piece):
            continue
        if re.search(
            r"(?i)\b(?:blouse|shirt|dress|gown|jacket|coat|sleeve|uniform|jumper|"
            r"sweater|cardigan|bodice|tunic|robe|smock)\b",
            piece,
        ):
            sleeves.append(piece)
    if sleeves:
        bits.append(
            "; visible sleeve at the wrist: "
            + ", ".join(
                dict.fromkeys(
                    re.sub(r"(?i)\b(?:schoolgirl|schoolboy|girl's|boy's)\s+", "", x)
                    for x in sleeves
                )
            )
            + " (only the sleeve and cuff are visible)"
        )
    return "".join(bits)


def _parent_role_name(state: AgentState, name: str) -> bool:
    """A parent, mother, or widow is an adult, never a child."""
    row = bible_row(state, name)
    if row is not None:
        fn = (row.narrative_function or "").strip().casefold()
        if fn == "parent":
            return True
        if fn in {"letter_writer", "narrator"}:
            return False
    narrator = grounding._narrator_bible_name(state)
    if narrator and name == narrator:
        return False
    if grounding.bible_stages(state, name) & YOUNG:
        return False
    blob = " ".join(
        part
        for part in (
            name,
            row.name if row is not None else "",
            row.role if row is not None else "",
            row.narrative_function if row is not None else "",
        )
        if part
    )
    # "the widow's grown daughter" names the child of a widow, not the widow.
    blob = re.sub(
        r"(?i)\b(?:mother|widow|parent|father)['’]s\b|\b(?:daughter|son|child)\s+of\b[^.;]*",
        " ",
        blob,
    )
    blob = re.sub(r"寡妇的(?:女儿|儿子|孩子)|母亲的(?:女儿|儿子)", " ", blob)
    if re.search(r"母亲|妈妈|(?<!era )寡妇|父母|父亲|爸爸", blob) and "widow-era" not in blob:
        return True
    if re.search(r"(?i)\b(?:mother|widow|parent|father)\b(?!-era)", blob):
        return True
    return bool(row is not None and (row.narrative_function or "") == "parent")


def _candle_vigil_blob(spec: PagePanelSpec) -> str:
    shot = spec.shot_decision
    return " ".join(
        part
        for part in (
            spec.action,
            shot.action if shot else "",
            spec.setting_ref,
            shot.setting if shot else "",
        )
        if part
    )


_CANDLE_CHILD_BED_VIGIL = re.compile(
    r"(?is)(?=.*(?:child'?s bed|children'?s bed|deathbed|narrow bed|儿童床|窄小的床))"
    r"(?=.*(?:candles?|candlelight|蜡烛))"
)


_EXPLICIT_TEEN_AGE_CUE = re.compile(
    r"(?i)\b(?:1[3-7])\s*(?:-|\s)?years?[- ]old\b"
    r"|\b(?:thirteen|fourteen|fifteen|sixteen|seventeen)(?:[- ]years?[- ]old)?\b"
    r"(?=\s+(?:girl|narrator|schoolgirl|young woman|year))"
    r"|\b(?:is|was|aged|age)\s+(?:thirteen|fourteen|fifteen|sixteen|seventeen|1[3-7])\b"
    r"|\b1[3-7]\s*岁|(?:十三|十四|十五|十六|十七)\s*岁"
    r"|\bschoolgirl\b|少女|女学生"
)
_TEEN_GIRL_SUBJECT = re.compile(r"(?i)\b(?:girl|narrator|schoolgirl|she|woman)\b|女孩|少女|姑娘|她")


def _override_explicit_teen_age_stage(state: AgentState, spec: PagePanelSpec) -> bool:
    """An explicit teen age in the panel's own action beats an @adult stage."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    action = " ".join(part for part in (spec.action, shot.action) if part)
    if not _EXPLICIT_TEEN_AGE_CUE.search(action):
        return False
    if _EXPLICIT_ADULT_FOR_SUBJECT.search(action):
        return False
    names = list(shot.people)
    narrator = grounding._narrator_bible_name(state)
    if len(names) == 1:
        targets = names if _TEEN_GIRL_SUBJECT.search(action) else []
    else:
        targets = [
            name
            for name in names
            if name == narrator or narrator_variant_name(name) or _mother_clone_name(state, name)
        ]
        if not targets and _TEEN_GIRL_SUBJECT.search(action):
            targets = [name for name in names if (shot.people[name].gender or "") == "female"]
            if len(targets) != 1:
                targets = []
    child = _bed_child_bible_name(state)
    changed = False
    for name in targets:
        if child and name == child:
            continue
        if _adult_male_novelist(state, name) or _parent_role_name(state, name):
            continue
        person = shot.people.get(name)
        if person is None or _own_elder_identity(state, name):
            continue
        if (person.gender or "") == "male":
            continue
        if person.stage != "teen":
            person.stage = "teen"
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) != "teen":
            person.age = None
            changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        planned = []
        for raw in spec.characters:
            base, _, tag = (raw or "").partition("@")
            canonical = grounding._canonical_name(base, grounding._name_index(state)) or base
            if (
                tag
                and tag != "teen"
                and any(canonical == n or base.strip() == n for n in targets)
                and shot.people.get(canonical, shot.people.get(base.strip())) is not None
                and (shot.people.get(canonical) or shot.people.get(base.strip())).stage == "teen"
            ):
                planned.append(f"{base}@teen")
            else:
                planned.append(raw)
        spec.characters = planned
    return changed


def _adult_male_novelist(state: AgentState, name: str) -> bool:
    """The adult male letter reader / novelist is never a teen or a child."""
    row = bible_row(state, name)
    if row is None:
        return False
    if (row.gender or "") == "female":
        return False
    if _bed_child_bible_name(state) == name:
        return False
    blob = f"{name} {row.role or ''} {' '.join(row.aliases or [])}"
    if re.search(r"(?i)\b(?:boy|son|child)\b|儿子|男孩|孩子", blob):
        return False
    if (row.narrative_function or "").strip().casefold() == "servant" or re.search(
        r"(?i)\b(?:butler|servant|valet|footman)\b|仆人|管家",
        blob,
    ):
        return False
    return _letter_recipient_identity(row.role or "", row.narrative_function or "") or bool(
        re.search(r"(?i)novelist|writer|作家|小说家", blob)
    )


def _restore_adult_novelist_stage(state: AgentState, spec: PagePanelSpec) -> bool:
    """Undo a teen/child stage on the adult male novelist, whatever the plan tag says."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    fixed: set[str] = set()
    for name, person in shot.people.items():
        if not _adult_male_novelist(state, name):
            continue
        if (person.stage or "") in {"teen", "child"}:
            person.stage = "adult"
            fixed.add(name)
            changed = True
        if person.age is not None and grounding.stage_for_grounded_age(person.age) in {
            "child",
            "teen",
        }:
            person.age = None
            changed = True
    if fixed:
        index = grounding._name_index(state)
        planned = []
        for raw in spec.characters:
            base, _, tag = (raw or "").partition("@")
            canonical = grounding._canonical_name(base, index) or base
            if tag in {"teen", "child"} and (canonical in fixed or base.strip() in fixed):
                planned.append(f"{base}@adult")
                changed = True
            else:
                planned.append(raw)
        spec.characters = planned
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


def _restore_parent_adult_stage(state: AgentState, spec: PagePanelSpec) -> bool:
    """Parents and the bereaved mother beside her dead child are never staged as children."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    blob = " ".join(
        part for part in (spec.action, shot.action, spec.setting_ref, shot.setting) if part
    )
    bed = bool(_BED_CHILD_ACTION.search(blob)) and bool(
        re.search(
            r"(?i)\b(?:bed|candles?|dead|death|died|coffin)\b|床|蜡烛|死|灵",
            blob,
        )
    )
    # A candlelit child's-bed vigil is the deathbed even when the boy is not named.
    if not bed and _CANDLE_CHILD_BED_VIGIL.search(blob):
        bed = True
    # English translation of 儿童床 / 孩子的手 beside the planned adult narrator.
    if not bed and _EN_CHILD_POSSESSIVE_STAGE.search(blob):
        bed = True
    child = _bed_child_bible_name(state)
    narrator = grounding._narrator_bible_name(state)
    changed = False
    for name, person in shot.people.items():
        if child and name == child:
            continue
        parent = _parent_role_name(state, name)
        bereaved = bed and (
            name == narrator or narrator_variant_name(name) or _mother_clone_name(state, name)
        )
        if (
            bereaved
            and not parent
            and not _BED_CHILD_ACTION.search(blob)
            and not _CANDLE_CHILD_BED_VIGIL.search(blob)
        ):
            # The English possessive cue alone only protects a narrator the plan
            # itself staged as adult; a planned @child/@teen flashback stays young.
            planned_stage = grounding._planned_stages(spec, grounding._name_index(state)).get(name)
            planned_adult = planned_stage == "adult" or any(
                (raw or "").split("@", 1)[0].strip() == name
                and (raw or "").partition("@")[2].strip().lower() == "adult"
                for raw in spec.characters
            )
            if not planned_adult:
                bereaved = False
        if not parent and not bereaved:
            continue
        if (person.stage or "") in {"child", "teen", ""}:
            person.stage = "adult"
            person.age = None
            changed = True
            if re.search(r"(?i)schoolgirl|schoolboy|child", person.outfit or ""):
                person.outfit = _MOURNING_OUTFIT if bereaved else ""
            face = (person.face or "").casefold()
            if "child facial" in face or "round cheeks" in face or "teen facial" in face:
                person.face = ""
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
        planned = []
        for raw in spec.characters:
            base, _, tag = (raw or "").partition("@")
            if tag in {"child", "teen"} and any(
                base.strip() == n and shot.people[n].stage == "adult" for n in shot.people
            ):
                planned.append(f"{base}@adult")
            else:
                planned.append(raw)
        spec.characters = planned
    return changed


_FURNITURE_OUTFIT_RE = re.compile(
    r"(?i)^\s*(?:an?\s+|the\s+)?(?:arm\s*)?(?:chair|armchair|sofa|couch|desk|bed|"
    r"table|door|window|stool|bench|lamp)s?\s*$"
    r"|^\s*(?:靠背椅|椅子|扶手椅|沙发|书桌|桌子|床|门|窗|凳子|长椅|台灯)\s*$"
)


def _replace_furniture_outfits(state: AgentState, spec: PagePanelSpec) -> bool:
    """Furniture or room props never count as a character's outfit."""
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    changed = False
    for name, person in shot.people.items():
        outfit = (person.outfit or "").strip()
        if not outfit or not _FURNITURE_OUTFIT_RE.search(outfit):
            continue
        row = bible_row(state, name)
        replacement = ""
        if row is not None:
            replacement = (
                _timed_lock(row.stage_outfits or {}, row.outfit_lock or "", person, shared=True)
                or ""
            ).strip()
            if replacement and _FURNITURE_OUTFIT_RE.search(replacement):
                replacement = ""
        person.outfit = replacement
        changed = True
    if changed:
        spec.resolved_cast = {
            key: value.model_copy(deep=True) for key, value in shot.people.items()
        }
    return changed


_MODEST_FLOOR_RULE = (
    "modest period clothing matching her stated outfit: her stated dress or school skirt is "
    "full knee-length or longer and stays in place covering her lap and legs, with "
    "opaque dark stockings or tights and dark period shoes; do not replace her stated "
    "dress with a separate blouse and skirt; no bare legs, no underwear, no exposed thighs"
)
_LYING_FLOOR_CLOSEUP_RE = re.compile(
    r"(?i)\b(?:floor[- ]level|lying\s+(?:down|flat|prone|on\s+the\s+floor)|"
    r"lies?\s+(?:down|flat|prone|on\s+the\s+floor)|prone\s+on\s+the\s+floor|"
    r"cold\s+(?:hard\s+)?floor|no blanket|arms curled in)\b|躺在地板|趴在地板|冷冰冰的地板"
)
_LYING_FLOOR_CLOSEUP_RULE = (
    "floor-level horizontal close-up: camera resting low on the floorboards; "
    "the subject lies flat on the wooden floor with head and shoulders low near the floor, "
    "NOT standing or sitting upright"
)
_COLLAPSE_MID_MOTION_RE = re.compile(
    r"(?i)\b(?:throws?\s+(?:her|his|their)\s+head\s+back|arms?\s+out|"
    r"collaps\w*|falls?\s+(?:to|onto|toward)\s+the\s+floor|"
    r"body goes limp|like a lead weight)\b|往后一仰|摊开|瘫倒|铅块"
)
_COLLAPSE_MID_MOTION_RULE = (
    "catch the mid-collapse: head thrown backward, arms flung outward, "
    "body falling toward the floor — not a static seated slump or upright pose"
)
_LYING_FLOOR_POSE_RULE = (
    "the subject lies flat on the cold hard floor with arms curled in "
    "(not standing upright, not in front of a closed door); eyes open in the dark"
)
_FLOOR_POSE_RE = re.compile(
    r"(?i)\b(?:lies|lying|lay|prone|floor|kneel\w*|crouch\w*|huddled|curled|"
    r"collaps\w*|sits? on the (?:floor|ground))\b|躺|跪|蹲|地板|地上|蜷"
)


def _solo_corridor_shot(spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """One staged person alone in a corridor or hallway, with nobody else described."""
    return is_solo_corridor(spec, shot)


def _modest_floor_pose(state: AgentState, spec: PagePanelSpec, shot: ShotDecision) -> bool:
    """A young female character on the floor keeps full modest period clothing."""
    tokens = _effective_camera_tokens(spec)
    if "close" in tokens or "extreme_close" in tokens:
        return False
    blob = f"{spec.action or ''} {shot.action or ''}"
    if not _FLOOR_POSE_RE.search(blob):
        return False
    if _barefoot_action(blob):
        return False
    for name, person in shot.people.items():
        if (person.stage or "") not in {"child", "teen"}:
            continue
        row = bible_row(state, name)
        gender = person.gender or (row.gender if row is not None else "")
        if gender == "female":
            return True
    return False


_SETTING_ACTION_DRIFT_RE = re.compile(
    r"(?i)\b(?:cigars?|cigarettes?|smok\w*|picks? up|retriev\w*|reaches for|then)\b"
    r"|\blights?(?:\s+(?:a\s+|the\s+)?(?:cigar|cigarette|pipe|candle|lamp|match))\b"
    r"|(?<![\w-])lit\s+(?:cigar|cigarette|pipe|candle|lamp|match)\b"
    r"|雪茄|香烟|点上|拿过来"
)


_FIGURATIVE_ATMOSPHERE_RE = re.compile(
    r"(?i)(?:^|[.;；。]\s*)(?:[^.。;；]{0,40})?"
    r"(?:(?:faint\s+)?(?:glowing\s+)?(?:halo|aureole|aura)"
    r"|mysterious\s+atmosphere|rich,\s*exotic,\s*and\s*mysterious"
    r"|光圈|神秘的氛围|富有、奇特、神秘)"
    r"[^.。;；]*[.。;；]?"
)
_TRUNCATED_OLDER_CLOTH_RE = re.compile(
    r"(?i)\bdusted\s+by\s+an\s+older\s+the\s+cloth\b"
    r"|\ban\s+older\s+the\s+cloth\b"
    r"|\ban\s+older\s+holding\s+a\s+cloth\b"
)
_DUSTING_CROUCH_RE = re.compile(
    r"(?i)(?:\b(?:older|old|elderly)\s+(?:figure|person|man|servant)\b|\ban\s+older\b)"
    r".{0,100}\b(?:dust\w*|cloth)\b"
    r"|\b(?:dust\w*|cloth)\b.{0,100}\b(?:book|pile|floor|hallway)\b"
    r"|\bcrouch\w*.{0,40}\b(?:dust|book|cloth|floor)\b"
    r"|掸.{0,20}(?:书|灰)|用掸子"
)
_DUSTING_CROUCH_RULE = (
    "the older figure crouches or kneels low on the hallway floor while dusting "
    "the pile of books with a cloth — not standing upright; no glowing halo or aureole"
)
_INVENTED_HAIR_HEDGE_RE = re.compile(r"(?i)\s*\(\s*typical\s+for\s+(?:a\s+)?[^)]+\)\s*")
_STEREOTYPE_SCHOOLGIRL_HAIR_RE = re.compile(
    r"(?i)^\s*short\s+dark\s+hair(?:\s*\([^)]*\))?\s*$"
    r"|^\s*short\s+dark\s+hair,\s*typical\s+1900s\s+schoolgirl\s*$"
)


def _strip_figurative_atmosphere(text: str) -> str:
    """Drop literary halo/aura metaphors that must not become literal light FX."""
    blob = text or ""
    if not blob:
        return blob
    cleaned = _FIGURATIVE_ATMOSPHERE_RE.sub(" ", blob)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*([.;；。])\s*", r"\1 ", cleaned)
    return cleaned.strip(" ,;:.-。；")


def _repair_truncated_older_cloth(action: str) -> str:
    """Repair 'dusted by an older the cloth' into a drawable older-figure clause."""
    blob = action or ""
    if not blob:
        return blob
    repaired = re.sub(
        r"(?i)dusted\s+by\s+an\s+older\s+the\s+cloth\b",
        "dusted by an older figure holding a cloth",
        blob,
    )
    repaired = re.sub(
        r"(?i)\ban\s+older\s+the\s+cloth\b",
        "an older figure holding a cloth",
        repaired,
    )
    return repaired


def _strip_invented_hair_hedge(hair: str) -> str:
    """Drop unevidenced '(typical for a 1900s schoolgirl)' hair inventions only."""
    blob = (hair or "").strip()
    if not blob:
        return ""
    if _INVENTED_HAIR_HEDGE_RE.search(blob):
        return ""
    if "typical" in blob.casefold() and "schoolgirl" in blob.casefold():
        return ""
    return blob


def _strip_setting_action_drift(setting: str, action: str) -> str:
    """A setting must not carry a later story action (lighting a cigar, picking up the letter)."""
    kept = []
    for clause in re.split(r"(?<=[.;；。])\s*", setting or ""):
        piece = clause.strip()
        if not piece:
            continue
        if _SETTING_ACTION_DRIFT_RE.search(piece) and not _SETTING_ACTION_DRIFT_RE.search(
            action or ""
        ):
            # Keep only the place words before the action verb, if any.
            place = re.split(r"[;；]", piece)[0].strip()
            if place and place != piece and not _SETTING_ACTION_DRIFT_RE.search(place):
                kept.append(place)
            continue
        kept.append(piece)
    cleaned = " ".join(kept)
    return _strip_figurative_atmosphere(cleaned)


_STYLE_CANDLE_CLAUSE_RE = re.compile(r"(?i)\b(?:candlelight|candlelit|candles?|candle)\b|烛光|蜡烛")
_SCENE_CANDLE_RE = re.compile(r"(?i)\bcandles?\b|\bcandlelight\b|\bcandlesticks?\b|蜡烛|烛")
_NO_ADDED_CANDLE_RULE = (
    "no candles, candlesticks, or candle flames anywhere in the frame; "
    "light the scene with ordinary daylight or room light only"
)
_CIGAR_CLAUSE_RE = re.compile(
    r"(?i)\b(?:cigars?|cigarettes?|smoking|smokes)\b"
    r"|\b(?:holding|holds?|puffing|lighting|lit)\s+(?:a\s+)?smoke\b"
    r"|雪茄|香烟|卷烟|纸烟|烟卷|抽烟|吸烟"
    r"|(?:夹着|叼着|点着|点燃|抽着|吸着)(?:一根|一支|半支)?烟"
    r"|(?:一根|一支|半支)烟"
)
_OPEN_ENVELOPE_OR_LETTER_RE = re.compile(
    r"(?i)\b(?:open(?:ed|ing|s)?|unfold(?:ed|ing)?|spread(?:\s+open)?|torn\s+open|"
    r"reading|stops?\s+reading|letter\s+pages?|pages?|sheets?)\b"
    r"|摊开|打开|拆开|展开|翻开|信纸|阅读"
)


def _scene_mentions_candle(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    blob = " ".join(
        part
        for part in (
            spec.action,
            spec.setting_ref,
            shot.action if shot else "",
            shot.setting if shot else "",
        )
        if part
    )
    return bool(_SCENE_CANDLE_RE.search(blob))


_LYING_FLOOR_RULE = (
    "she lies down on the floor: her body is reclined and stretched along the floor, "
    "torso low and nearly horizontal, not sitting upright and not seated with knees drawn up; "
    "she is a young teenage girl of about 13-15 with a youthful adolescent face, not an adult woman"
)
_SPORTSWEAR_ACTION_RE = re.compile(
    r"(?i)\bsportswear\b|\bsports?\s+outfit\b|\bsporting\s+outfit\b|运动服"
)


def _sync_sportswear_outfit(spec: PagePanelSpec, camera: ShotDecision) -> None:
    """Keep review outfit in sync when the draw prompt overrides tweed with period sportswear."""
    shot = spec.shot_decision
    planned = " ".join(
        part for part in (spec.action, shot.action if shot else "", camera.action) if part
    )
    if not _SPORTSWEAR_ACTION_RE.search(planned):
        return
    for person in (camera.people or {}).values():
        if (person.gender or "").strip().casefold() == "male" and re.search(
            r"(?i)tailored brown tweed wool jacket",
            person.outfit or "",
        ):
            person.outfit = "period sportswear, a light sporting jacket"


_SPORTSWEAR_RULE = (
    "he wears period sportswear, a light sporting jacket or sporting suit of the era; "
    "not a formal tweed suit"
)
_THICK_ENVELOPE_RULE = (
    "the envelope on the side table is a thick, sealed, stuffed envelope with visible "
    "thickness and edges, not a flat sheet, note, or single page"
)


_CIGAR_FACE_RE = re.compile(
    r"(?i)\s*;?\s*(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?\s+in\s+(?:one|his|her)\s+hand"
)
_PERIOD_MOVERS_RULE = (
    "the moving vehicle outside is a plain wooden period horse-drawn furniture wagon or an "
    "early-1900s delivery cart (not an ornate upholstered passenger carriage, and not a modern "
    "van or truck); the movers are ordinary working men in plain work clothes, not a second "
    "copy of the elderly gray-haired servant; each named person appears exactly once"
)


def _rewrite_period_moving_vehicle(text: str, era: str, style_guide: str = "") -> str:
    """Rewrite modern moving van/truck phrasing to period furniture wagon under pre-1935 eras."""
    blob = text or ""
    if not blob or not _pre_1935_era(era, style_guide):
        return blob
    return re.sub(r"(?i)\bmoving\s+(?:van|truck)s?\b", "period furniture wagon", blob)


def _normalize_period_moving_vehicle_action(state: AgentState, spec: PagePanelSpec) -> bool:
    """Normalize modern moving truck/van phrasing on spec & shot actions under pre-1935 eras."""
    if not _pre_1935_era(state.era, state.style_guide):
        return False
    changed = False
    for owner in (spec, spec.shot_decision):
        if owner is None or not owner.action:
            continue
        rewritten = _rewrite_period_moving_vehicle(owner.action, state.era, state.style_guide)
        if rewritten != owner.action:
            owner.action = rewritten
            changed = True
    return changed


_DARK_HAIR_RULE = (
    "his hair is dark brown, glossy and neatly groomed; not blond, not golden, not white or gray"
)
_CLOSED_BOOK_SPINES_RULE = (
    "the books are closed and stacked, only their spines visible; no open book, no pages "
    "laid open; one small slender teenage girl's hand hovers near the stack without touching it"
)


def _panel_source_blob(spec: PagePanelSpec) -> str:
    shot = spec.shot_decision
    return " ".join(
        part
        for part in (
            spec.source_beat,
            shot.source_beat if shot else "",
            spec.action,
            shot.action if shot else "",
        )
        if part
    )


def _cigar_belongs(spec: PagePanelSpec) -> bool:
    """The cigar stays only when this panel's own source moment includes it."""
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    source = " ".join(part for part in (spec.source_beat, shot.source_beat if shot else "") if part)
    if not source:
        return bool(_CIGAR_CLAUSE_RE.search(planned))
    # A neighbouring sentence can mention the cigar while this panel's action does not.
    return bool(_CIGAR_CLAUSE_RE.search(source)) and bool(_CIGAR_CLAUSE_RE.search(planned))


_GIRL_PAPER_SLEEVE_RULE = (
    "the hand on the letter is a delicate young girl's hand with slender childlike fingers; "
    "the visible cuff is the cuff of her own established dress, school smock, or child's coat; "
    "no man's suit jacket sleeve, no man's white dress-shirt cuff, no adult male hand"
)
_PERIOD_STREET_VEHICLE_RULE = (
    "period early-1900s street only: no motorcycle, no motorbike, no modern car, no modern "
    "automobile, no van, no truck; any vehicle is a horse-drawn carriage, cart, or an early "
    "open motorcar of the period"
)
_TEEN_EXTERIOR_YOUTH_RULE = (
    "the girl is a young adolescent of about 13: slight youthful teenage proportions, a "
    "childlike adolescent face, and her two dark braids; she must not look like a young woman "
    "of about 20"
)
_TEEN_EXTERIOR_YOUTH_STATED_HAIR_RULE = (
    "the girl is a young adolescent of about 13: slight youthful teenage proportions, a "
    "childlike adolescent face, and her stated hairstyle; she must not look like a young woman "
    "of about 20"
)
_TEEN_EXTERIOR_YOUTH_GROUP_RULE = (
    "the teen girls are young adolescents of about 13 with slight youthful teenage proportions "
    "and distinct hair and outfits as stated for each person; they must not look like identical "
    "twins or young women of about 20"
)


def _girl_hands_paper_closeup(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    if shot is None or not shot.people:
        return False
    if not _paper_closeup_shot(spec):
        return False
    planned = " ".join(filter(None, (spec.action, shot.action or "")))
    if not re.search(r"(?i)\b(?:letter|note|paper|page|sheet|envelope)\b|信|纸", planned):
        return False
    girls = [
        person
        for person in shot.people.values()
        if (person.gender or "") == "female" and (person.stage or "") in {"child", "teen"}
    ]
    return len(girls) == len(shot.people) and bool(girls)


def _period_exterior_street(spec: PagePanelSpec, state: AgentState) -> bool:
    era = state.era or ""
    if not re.search(r"1900|1910|early[- ]20th|二十世纪", era, re.I):
        return False
    shot = spec.shot_decision
    blob = " ".join(
        filter(
            None,
            (
                spec.action,
                spec.setting_ref,
                shot.action if shot else "",
                shot.setting if shot else "",
            ),
        )
    )
    setting = " ".join(filter(None, (spec.setting_ref, shot.setting if shot else "")))
    if re.search(r"(?i)\b(?:room|bedroom|corridor|hallway|interior)\b", setting) and not re.search(
        r"(?i)\b(?:exterior|street|outside)\b", setting
    ):
        return False
    if re.search(
        r"(?i)\b(?:corridor|hallway|bedroom|study|parlour|parlor|living room|indoors?)\b",
        blob,
    ) and not re.search(r"(?i)\b(?:exterior|street|doorway|threshold|facade|building)\b", blob):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:exterior|street|doorway|threshold|cobblestone|facade|building exterior|"
            r"apartment building|steps)\b|街|门外",
            blob,
        )
    )


def _teen_girl_exterior(spec: PagePanelSpec, state: AgentState) -> bool:
    if not _period_exterior_street(spec, state):
        return False
    shot = spec.shot_decision
    if shot is None:
        return False
    return any(
        (person.gender or "") == "female" and (person.stage or "") == "teen"
        for person in shot.people.values()
    )


_FRAMED_GIRL_MEMORY_RULE = (
    "draw only the small framed memory picture: inside that frame a young girl in a plain "
    "dress stands at a doorway, and an adult's hand rests on the doorframe; do not draw a "
    "boy, a male teenager, or a standing figure in the bedroom outside the picture frame"
)
_VISIBLE_CIGAR_SMOKE_RULE = (
    "the lit cigar is visible in his hand or at his lips, and the smoke rises from that cigar; "
    "no floating smoke without a cigar, no cigarette"
)
_GIRL_TEEN_RUG_RULE = (
    "the girl helping with the rug is a young adolescent of about 13, with a schoolgirl's "
    "proportions and face, not a tiny toddler or a child of about 8"
)


def _framed_girl_memory(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    return bool(
        re.search(r"(?i)\bframed memory\b", planned)
        and re.search(r"(?i)\b(?:young girl|girl)\b", planned)
    )


def _restage_framed_girl_memory(state: AgentState, spec: PagePanelSpec) -> bool:
    """A framed memory that names a young girl must not stay staged as a male child."""
    del state
    if not _framed_girl_memory(spec):
        return False
    shot = spec.shot_decision
    if shot is None:
        return False
    changed = False
    for person in shot.people.values():
        if (person.gender or "") != "female":
            person.gender = "female"
            changed = True
        if (person.stage or "") not in {"child", "teen"}:
            person.stage = "teen"
            changed = True
    return changed


def _cigar_smoke_planned(spec: PagePanelSpec) -> bool:
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    source = " ".join(part for part in (spec.source_beat, shot.source_beat if shot else "") if part)
    if not re.search(r"(?i)\b(?:cigar|cigarette)\s+smoke\b|\bsmoke\b", planned):
        return False
    return bool(re.search(r"(?i)cigar|cigarette|雪茄", planned + " " + source))


def _round78_prompt_fixes(prompt: str, spec: PagePanelSpec, state: AgentState) -> str:
    text = prompt or ""
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    if _framed_girl_memory(spec):
        text = re.sub(r"(?i)gender:\s*male", "gender: female", text)
        text = text.replace(
            "no candles, candlesticks, or candle flames anywhere in the frame; "
            "light the scene with ordinary daylight or room light only",
            "the remembered room is candlelit",
        )
        if _FRAMED_GIRL_MEMORY_RULE not in text:
            text = f"{text}. {_FRAMED_GIRL_MEMORY_RULE}"
    if _cigar_smoke_planned(spec) and "no cigar, cigarette, or smoking" not in text:
        if _VISIBLE_CIGAR_SMOKE_RULE not in text:
            text = f"{text}. {_VISIBLE_CIGAR_SMOKE_RULE}"
    elif re.search(r"(?i)\bsmoke\b", text) and "no cigar, cigarette, or smoking" in text:
        text = re.sub(
            r"(?i)\b(?:cigar|cigarette)\s+smoke\b|\bsmoke rising\b|\bexhaling smoke\b",
            " ",
            text,
        )
    if (
        re.search(r"(?i)\b(?:valet|servant|butler)\b", planned)
        and re.search(r"(?i)\b(?:rug|carpet)\b", planned)
        and shot is not None
        and any((person.gender or "") == "female" for person in shot.people.values())
        and _GIRL_TEEN_RUG_RULE not in text
    ):
        text = f"{text}. {_GIRL_TEEN_RUG_RULE}"
    text = re.sub(r"\.\s*\.", ".", text)
    return re.sub(r"\s+", " ", text).strip()


def _round77_prompt_fixes(prompt: str, spec: PagePanelSpec, state: AgentState) -> str:
    text = prompt or ""
    shot = spec.shot_decision
    action_blob = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    if _written_letter_page_closeup(spec):
        text = text.replace(_UNREADABLE_PAPER_CLOSEUP, "")
        text = re.sub(
            r"(?i)\bblank or faint unreadable ink texture only"
            r"(?:, no legible letters, words, or cursive script)?\.?",
            " ",
            text,
        )
        text = re.sub(r"(?i)\bplain unmarked white envelope[^.]*\.?", " ", text)
        text = _BLANK_PAPER_CLAUSE_RE.sub(" ", text)
        ink_rule = (
            _SINGLE_LINE_LETTER_INK_RULE
            if _SINGLE_LINE_LETTER_RE.search(action_blob)
            else _WRITTEN_PAGE_INK_RULE
        )
        if ink_rule not in text:
            text = f"{text}. {ink_rule}"
    if _LETTER_RESTS_APART_RE.search(action_blob) and _LETTER_RESTS_APART_RULE not in text:
        text = f"{text}. {_LETTER_RESTS_APART_RULE}"
    if _girl_hands_paper_closeup(spec) and _GIRL_PAPER_SLEEVE_RULE not in text:
        text = f"{text}. {_GIRL_PAPER_SLEEVE_RULE}"
    if _period_exterior_street(spec, state):
        text = re.sub(r"(?i)\bmotorcycles?\b|\bmotorbikes?\b", "period carriage", text)
        _action_has_vehicle_or_street = bool(
            re.search(
                r"(?i)\b(?:street|curb|road|car|automobile|motorcar|carriage|wagon|cart|"
                r"truck|van|motorcycle|motorbike|vehicle)\b|街|马车|汽车|轿车|车",
                action_blob,
            )
        )
        if (
            not _tight_close_shot(spec) or _action_has_vehicle_or_street
        ) and _PERIOD_STREET_VEHICLE_RULE not in text:
            text = f"{text}. {_PERIOD_STREET_VEHICLE_RULE}"
    if _teen_girl_exterior(spec, state):
        text = re.sub(
            r"(identity:[^.]*?\bgender:\s*female\b[^.]*?\bstage:\s*teen\b[^.]*?)"
            r"distant figure, era-appropriate silhouette",
            r"\1young adolescent girl of about 13, youthful proportions",
            text,
        )
        teen_girls = [
            (name, person)
            for name, person in ((shot.people if shot else {}) or {}).items()
            if (person.gender or "") == "female" and (person.stage or "") == "teen"
        ]
        if len(teen_girls) > 1:
            youth_rule = _TEEN_EXTERIOR_YOUTH_GROUP_RULE
        else:
            has_braids = False
            for tg_name, tg_person in teen_girls:
                tg_row = bible_row(state, tg_name)
                hair_blob = " ".join(
                    filter(
                        None,
                        (
                            tg_person.hair,
                            tg_row.hair_lock if tg_row is not None else "",
                            *(tg_row.stage_hair.values() if tg_row is not None else ()),
                        ),
                    )
                )
                if re.search(r"(?i)\bbraids?\b|\bplaits?\b|辫", hair_blob):
                    has_braids = True
                    break
            youth_rule = (
                _TEEN_EXTERIOR_YOUTH_RULE if has_braids else _TEEN_EXTERIOR_YOUTH_STATED_HAIR_RULE
            )
        if youth_rule not in text:
            text = f"{text}. {youth_rule}"
    text = re.sub(r"\.\s*\.", ".", text)
    return re.sub(r"\s+", " ", text).strip()


_UNSTAGED_WATCHER_RE = re.compile(
    r"(?i)\b(?:a|an|the)\s+"
    r"(?:(?:thin|small|young|slender|little|thirteen-year-old|\d+-year-old)\s+){0,3}"
    r"(girl|boy|child)\b"
    r"[^,.;]{0,90}?"
    r"\b(?:stands?|standing|waits?|waiting|lingers?|lingering)\b"
    r"[^,.;]{0,80}?"
    r",\s*(?:watching|looking at|observing)\s+"
)


def _staged_includes_watcher(shot: ShotDecision, noun: str) -> bool:
    """True when a staged person could be the girl/boy/child named as the watcher."""
    for person in (shot.people or {}).values():
        gender = (person.gender or "").strip().casefold()
        stage = (person.stage or "").strip().casefold()
        if noun == "girl" and gender == "female":
            return True
        if noun == "boy" and gender == "male" and stage in {"child", "teen", ""}:
            return True
        if noun == "child" and stage in {"child", "teen"}:
            return True
    return False


def _strip_unstaged_watcher(prompt: str, spec: PagePanelSpec) -> str:
    """Drop an unstaged watcher clause so a solo staged person is not joined by them."""
    shot = spec.shot_decision
    if shot is None or not shot.people or not prompt:
        return prompt
    action = " ".join(part for part in (spec.action, shot.action) if part)
    if action_supporting_figures(action):
        return prompt

    def repl(match: re.Match[str]) -> str:
        if _staged_includes_watcher(shot, match.group(1).casefold()):
            return match.group(0)
        return ""

    cleaned = _UNSTAGED_WATCHER_RE.sub(repl, prompt)
    if cleaned == prompt:
        return prompt
    males = [
        person
        for person in shot.people.values()
        if (person.gender or "").strip().casefold() == "male"
    ]
    if (
        len(shot.people) == 1
        and males
        and re.search(r"(?i)\bgirl\b[^.;]{0,48}\bplain dress\b", action)
    ):
        cleaned = re.sub(r"(?i)outfit:\s*a plain dress\b", "outfit: not stated", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _round76_prompt_fixes(prompt: str, spec: PagePanelSpec, state: AgentState) -> str:
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    text = prompt or ""
    if not _cigar_belongs(spec):
        text = _strip_unplanned_cigar(text, "")
        text = _CIGAR_FACE_RE.sub("", text)
        if "no cigar, cigarette, or smoking" not in text:
            text = f"{text}. no cigar, cigarette, or smoking in the frame"
    else:
        text = text.replace(". no cigar, cigarette, or smoking in the frame", "")
        text = text.replace("no cigar, cigarette, or smoking in the frame", "")
    if re.search(
        r"(?i)\bmovers?\b|\bmoving\s+(?:van|truck|wagon|cart|furniture|day|men|workers?|company)\b"
        r"|\bfurniture\s+(?:van|wagon)\b|\bmoving\s+house\b|搬运|搬家",
        planned,
    ):
        text = _rewrite_period_moving_vehicle(text, state.era, state.style_guide)
        if _PERIOD_MOVERS_RULE not in text:
            text = f"{text}. {_PERIOD_MOVERS_RULE}"

    def _novelist_stage_hair(name: str, person: PanelPerson) -> str:
        row = bible_row(state, name)
        if row is None or not row.stage_hair:
            return ""
        parts: list[str] = []
        if person.stage and person.timeline:
            val = row.stage_hair.get(f"{person.stage}@{person.timeline}")
            if val:
                parts.append(val)
        if person.stage:
            val = row.stage_hair.get(person.stage)
            if val and val not in parts:
                parts.append(val)
        return " ".join(parts)

    novelist_hair_blob = " ".join(
        " ".join(
            part
            for part in (
                person.hair,
                (bible_row(state, name).hair_lock if bible_row(state, name) else ""),
                _novelist_stage_hair(name, person),
            )
            if part
        )
        for name, person in (shot.people.items() if shot is not None else ())
        if _adult_male_novelist(state, name)
    )
    if shot is not None and len(shot.people) == 1:
        prompt_hair = " ".join(re.findall(r"(?i)\bhair:\s*([^.;]+)", text))
        if prompt_hair:
            novelist_hair_blob = f"{novelist_hair_blob} {prompt_hair}".strip()
    non_dark_novelist_hair = bool(
        re.search(
            r"(?i)\b(?:silver|white|gr[ae]y|light|blond|blonde|golden|red|auburn)\b",
            novelist_hair_blob,
        )
        or re.search(
            r"(?i)\b(?:silver|white|gr[ae]y|light|blond|blonde|golden|red|auburn)"
            r"(?:-haired|\s+hair)\b",
            planned,
        )
    )
    if (
        shot is not None
        and any(_adult_male_novelist(state, name) for name in shot.people)
        and re.search(r"(?i)\b(?:hair|young hair)\b", planned + " " + text)
        and not non_dark_novelist_hair
        and _DARK_HAIR_RULE not in text
    ):
        text = f"{text}. {_DARK_HAIR_RULE}"
    if (
        re.search(r"(?i)\bbooks?\b", planned)
        and re.search(r"(?i)\bspines?\b", planned)
        and _CLOSED_BOOK_SPINES_RULE not in text
    ):
        text = re.sub(r"(?i)\bteen son(?:'|’)s hand\b", "teen girl's hand", text)
        if _CLOSED_BOOK_SPINES_RULE not in text:
            text = f"{text}. {_CLOSED_BOOK_SPINES_RULE}"
    return re.sub(r"\s+", " ", text).strip()


def _round75_prompt_fixes(prompt: str, spec: PagePanelSpec) -> str:
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    text = prompt or ""
    if not _CIGAR_CLAUSE_RE.search(planned):
        text = _strip_unplanned_cigar(text, planned)
        if "no smoking" not in text.casefold():
            text = f"{text}. no cigar, cigarette, or smoking in the frame"
    if not _scene_mentions_candle(spec) and _NO_ADDED_CANDLE_RULE not in text:
        text = f"{text}. {_NO_ADDED_CANDLE_RULE}"
    if (
        re.search(r"(?i)\bthick\s+envelope\b", planned)
        and not _OPEN_ENVELOPE_OR_LETTER_RE.search(planned)
        and _THICK_ENVELOPE_RULE not in text
    ):
        text = f"{text}. {_THICK_ENVELOPE_RULE}"
    if (
        re.search(r"(?i)\b(?:lies|lying)\b[^.;]{0,40}\b(?:floor|ground)\b", planned)
        and shot is not None
        and any((person.stage or "") in {"teen", "child"} for person in shot.people.values())
        and _LYING_FLOOR_RULE not in text
    ):
        text = f"{text}. {_LYING_FLOOR_RULE}"
    if _SPORTSWEAR_ACTION_RE.search(planned):
        text = re.sub(
            r"(?i)outfit: tailored brown tweed wool jacket[^.;]*",
            "outfit: period sportswear, a light sporting jacket",
            text,
        )
        if _SPORTSWEAR_RULE not in text:
            text = f"{text}. {_SPORTSWEAR_RULE}"
        if re.search(r"(?i)\bhat\b", planned) and "hat in his hand" not in text:
            text = f"{text}. his hat is visible in his hand"
    return re.sub(r"\s+", " ", text).strip()


def _style_without_unplanned_candles(style: str, spec: PagePanelSpec) -> str:
    """A global candlelight mood must not put candles into scenes that have none."""
    if not style or _scene_mentions_candle(spec):
        return style
    clauses = [
        part.strip(" ,;.-")
        for part in re.split(r"[,;。；\n]|\.\s+", style)
        if part.strip(" ,;.-") and not _STYLE_CANDLE_CLAUSE_RE.search(part)
    ]
    return ", ".join(clauses)


def _strip_unplanned_cigar(text: str, planned: str) -> str:
    """Drop an unplanned cigar but keep the rest of its clause."""
    if not text or _CIGAR_CLAUSE_RE.search(planned or ""):
        return text
    cleaned = text
    cleaned = re.sub(
        r"(?i),?\s*(?:and|while|as)\s+(?:his|her|their)\s+(?:left|right|other)\s+hand\s+"
        r"(?:reaches?|reaching)\s+(?:for|toward|towards)\s+(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i),?\s*(?:his|her|their)\s+(?:left|right|other)\s+hand\s+"
        r"(?:reaches?|reaching)\s+(?:for|toward|towards)\s+(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i),?\s*(?:and|then|while|as)?\s*(?:reaches?|reaching)\s+(?:for|toward|towards)\s+"
        r"(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\s+(?:beside|next\s+to)\s+(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i),?\s*(?:and|then)\s+(?:lifts?|holds?|raises?)\s+(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?"
        r"(?:\s+to\s+(?:his|her)\s+lips)?(?:\s+with\s+the\s+other(?:\s+hand)?)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\s*(?:and|then)?\s*(?:lifts?|holds?|raises?|lights?)\s+(?:a\s+|the\s+)?(?:lit\s+)?cigar(?:ette)?"
        r"(?:\s+to\s+(?:his|her)\s+lips)?(?:\s+with\s+the\s+other(?:\s+hand)?)?,?",
        " ",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i),?\s*(?:and\s+|while\s+)?(?:the\s+other|his\s+other|her\s+other)(?:\s+hand)?\s+"
        r"(?:is\s+)?(?:holding|holds?|raising|raises?|lifting|lifts?|with)\s+"
        r"(?:a\s+|the\s+)?(?:lit\s+)?(?:cigar(?:ette)?|smoke)\b"
        r"(?:\s+between\s+(?:two|his|her)\s+fingers)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i),?\s*(?:and\s+|while\s+)?(?:one|his|her)\s+hand\s+"
        r"(?:is\s+)?(?:holding|holds?|raising|raises?|lifting|lifts?)\s+"
        r"(?:a\s+|the\s+)?(?:lit\s+)?(?:cigar(?:ette)?|smoke)\b"
        r"(?:\s+between\s+(?:two|his|her)\s+fingers)?",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"[，,]?\s*(?:而|并|且)?(?:另一只手|另一手|左手|右手|一只手|手中|手里|手上|嘴里|口中)?"
        r"(?:夹着|叼着|拿着|举着|握着|点着|点燃|抽着|吸着)(?:一根|一支|半支)?(?:雪茄|香烟|卷烟|纸烟|烟卷|烟)",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"[，,]?\s*(?:而|并|且)?(?:正在)?(?:抽烟|吸烟)",
        "",
        cleaned,
    )
    cleaned = re.sub(r"[，,]\s*([；;。\.])", r"\1", cleaned)
    cleaned = re.sub(r"([；;])\s*[，,]+", r"\1 ", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    kept = []
    for clause in re.split(r"(?<=[.;；。])\s*", cleaned):
        piece = clause.strip()
        if not piece:
            continue
        if _CIGAR_CLAUSE_RE.search(piece):
            continue
        kept.append(piece)
    return re.sub(r"\s+", " ", " ".join(kept)).strip()


def _grounded_prompt(state: AgentState, spec: PagePanelSpec, style: str) -> str:
    shot = camera_view(ensure_shot(state, spec))
    if not shot.complete:
        raise ValueError(f"{spec.panel_id}: no confirmed source moment; replan the panel")
    _sync_shot_framing(state, spec)
    shot = camera_view(spec.shot_decision or shot)
    depicted = set(depicted_cast_names(spec, shot, state=state))
    if depicted != set(shot.people):
        shot = shot.model_copy(
            update={"people": {k: v for k, v in shot.people.items() if k in depicted}}
        )
    tags, neutral = drawing_references(state, shot)
    planned_action = _strip_speech_bubble_clauses(neutral(spec.action) or spec.action)
    visible_action = _strip_speech_bubble_clauses(
        _drawable_scene_text(neutral(shot.action), planned_action)
    )
    visible_action = _preserve_action_clause(visible_action, planned_action)
    if _fragment_of_planned_action(visible_action, spec.action):
        visible_action = spec.action
    parts = [_style_without_unplanned_candles(style, spec)]
    identities = []
    if not state.era:
        state.era = _source_period(state)
    if state.era:
        parts.append(f"era: {state.era}; use period details only where unspecified")
    camera_tokens = _effective_camera_tokens(spec)
    distant = "extreme_wide" in camera_tokens and bool(shot.people)
    if distant:
        parts.append(
            "camera far back; distant small figure occupying a small fraction of the frame; "
            "expansive environment dominating the scene"
        )
    scenery = _scenery_close_up(state, spec, shot)
    framed_action = f"{shot.action} {spec.action}"
    if _wide_or_establishing(spec):
        framed_action = _strip_wide_closeup_rules(framed_action) or framed_action
    forbids_hands_only = _scene_forbids_hands_only_crop(spec, shot)
    face_focus = _cast_wants_face_focus(shot, framed_action) or forbids_hands_only
    wide = _wide_or_establishing(spec)
    hands_on_prop = (
        (not forbids_hands_only)
        and _prop_focus_extreme_close(spec, shot)
        and bool(shot.people or spec.characters)
    )
    hands_only = (
        (not wide)
        and (not face_focus)
        and (not forbids_hands_only)
        and (
            hands_on_prop
            or _hands_only_frame(framed_action)
            or _inset_hand_only(framed_action)
            or _hand_detail_closeup(framed_action)
            or (
                _detail_frame(spec)
                and body_part_visible(framed_action)
                and not _face_shot(spec)
                and not _non_hand_body_detail(framed_action)
            )
        )
    )
    object_crop = _object_detail_crop(spec, shot) or scenery or hands_only
    hands_crop = object_crop and (body_part_visible(framed_action) or hands_only or hands_on_prop)
    moment = _shot_moment(shot, spec)
    sole = len(shot.people) == 1
    if not object_crop or hands_crop:
        for name, person in shot.people.items():
            visual = person.model_copy(update={"depicted_role": "", "focus": neutral(person.focus)})
            visual = _with_bible_anchors(state, name, visual, moment=moment, sole=sole)
            gender = f"; gender: {visual.gender}" if visual.gender in {"male", "female"} else ""
            visible = _face_in_frame(spec, visual, visible_action)
            focus_hand_only = (
                "extreme_close" in _effective_camera_tokens(spec)
                and bool(visual.focus)
                and bool(
                    re.search(
                        r"(?i)\b(?:hands?|fingers?|fingertips?|wrists?|arms?)\b|手", visual.focus
                    )
                )
                and not bool(
                    re.search(
                        r"(?i)\b(?:face|eyes?|head|profile|mouth|lips?)\b|脸|眼", visual.focus
                    )
                )
            )
            if object_crop or hands_only or focus_hand_only:
                identity = f"{tags[name]}; hands only, no face, hair, or outfit portrait"
                if hands_crop or hands_only or focus_hand_only:
                    identity += _hands_only_identity_cues(state, name, visual)
                if (
                    focus_hand_only
                    and visual.gender == "female"
                    and (visual.stage or "") in {"child", "teen"}
                ):
                    identity += (
                        "; delicate young girl's hand and dress/blouse sleeve cuff only; "
                        "do not draw a boy, male child, or second face"
                    )
            else:
                row = bible_row(state, name)
                role = row.role if row else visual.label
                if _omit_extreme_close_outfit(spec):
                    visual.outfit = ""
                elif _tight_close_shot(spec) or "close" in _effective_camera_tokens(spec):
                    visual.outfit = _strip_closeup_outfit(visual.outfit)
                    visual.outfit = _strip_closeup_leg_cues(visual.outfit)
                if visual.outfit:
                    visual.outfit = _rewrite_period_sport_coat(
                        visual.outfit, state.era, state.style_guide
                    )
                if _barefoot_action(f"{spec.action or ''} {shot.action or ''}"):
                    visual.outfit = _strip_footwear_clauses(visual.outfit)
                appearance = _appearance(
                    visual,
                    face_visible=visible,
                    distant=distant,
                    name=name,
                    role=role,
                )
                identity = f"{tags[name]}{gender}; {appearance}"
            identities.append(identity)
            parts.append(f"identity: {identity}")
    # Older checkpoints may still contain literal lettering in either field.
    contract = _panel_contract(state, spec, shot)
    drawn_action, drawn_setting, _ = _drawn_surface(spec, shot)
    blank = contract.is_blank_paper
    ink_page = contract.is_written_paper
    newspaper = contract.is_newspaper
    if blank:
        drawn_action = _blank_paper_review_text(drawn_action)
        drawn_setting = _blank_paper_review_text(drawn_setting)
    elif newspaper:
        drawn_action = without_blank_claims(drawn_action) or drawn_action
        drawn_setting = without_blank_claims(drawn_setting) or drawn_setting
    elif not ink_page and depicts_writing(f"{drawn_action} {drawn_setting}"):
        drawn_action = _blank_paper_wording(drawn_action)
        drawn_setting = _blank_paper_wording(drawn_setting)
    drawn_action = _one_scene_action(drawn_action)
    drawn_action = _drawable_scene_text(neutral(drawn_action), neutral(spec.action) or spec.action)
    drawn_action = _strip_negation_fragments(drawn_action) or drawn_action
    drawn_action = _preserve_action_clause(
        drawn_action, neutral(spec.action) or spec.action or drawn_action
    )
    if _fragment_of_planned_action(drawn_action, spec.action):
        drawn_action = spec.action
    if grounding.keep_planned_visible_action(spec.action, drawn_action):
        drawn_action = spec.action
    drawn_action = _strip_negation_fragments(neutral(drawn_action)) or drawn_action
    drawn_action = _preserve_action_clause(drawn_action, planned_action or drawn_action)
    drawn_setting = _strip_off_cast_scene_text(state, spec, drawn_setting)
    drawn_setting = _strip_setting_action_drift(
        drawn_setting, f"{spec.action or ''} {shot.action or ''}"
    )
    drawn_setting = _strip_figurative_atmosphere(drawn_setting)
    canonical_setting = contract.canonical_setting or spec.setting_ref
    drawn_setting = _drawable_scene_text(drawn_setting, canonical_setting, setting=True)
    drawn_setting = _strip_figurative_atmosphere(drawn_setting)
    drawn_action = _repair_truncated_older_cloth(drawn_action)
    if _tight_close_shot(spec):
        drawn_setting = _strip_closeup_inventory(drawn_setting, drawn_action) or drawn_setting
        if _paper_closeup_shot(spec) and contract.is_blank_paper:
            drawn_action = _neutralize_paper_closeup_text(drawn_action) or drawn_action
            drawn_setting = _neutralize_paper_closeup_text(drawn_setting) or drawn_setting
    if _paper_date_reading(spec, drawn_action):
        drawn_action = _scrub_printed_numbers(drawn_action) or drawn_action
        drawn_setting = _scrub_printed_numbers(drawn_setting) or drawn_setting
    drawn_action = _strip_off_panel_clauses(drawn_action) or drawn_action
    drawn_setting = _strip_off_panel_clauses(drawn_setting) or drawn_setting
    drawn_action = (
        _strip_uncast_tags_and_absence(drawn_action, _uncast_person_labels(state, spec), shot)
        or drawn_action
    )
    drawn_action = _strip_negation_fragments(drawn_action) or drawn_action
    drawn_action = _restore_action_subjects(drawn_action, shot, tags)
    drawn_action = _neutralize_possessive_refs(drawn_action, state, shot)
    drawn_setting = _neutralize_possessive_refs(drawn_setting, state, shot)
    if len(shot.people) == 1:
        drawn_action = _preserve_action_clause(
            _strip_uncast_from_action(state, spec, drawn_action),
            spec.action or drawn_action,
        )
    camera_shot = shot.model_copy(update={"action": drawn_action, "setting": drawn_setting})
    setting = _strip_off_cast_scene_text(state, spec, drawn_setting)
    setting = _strip_figurative_atmosphere(setting)
    setting = _drawable_scene_text(visual_text(neutral(setting)), canonical_setting, setting=True)
    setting = _strip_figurative_atmosphere(setting)
    action = _drawable_scene_text(
        visual_text(neutral(_camera_action(spec, camera_shot))), planned_action
    )
    action = _repair_truncated_older_cloth(action)
    action = _one_scene_action(action)
    action = _preserve_action_clause(action, _one_scene_action(planned_action) or action)
    if _tight_close_shot(spec):
        setting = _strip_closeup_inventory(setting, action) or setting
        if _paper_closeup_shot(spec) and contract.is_blank_paper:
            action = _neutralize_paper_closeup_text(action) or action
            setting = _neutralize_paper_closeup_text(setting) or setting
        elif shot.people:
            action = _strip_closeup_full_body_cues(action) or action
            drawn_action = _strip_closeup_full_body_cues(drawn_action) or drawn_action
    setting = _neutralize_possessive_refs(setting, state, shot)
    action = _neutralize_possessive_refs(action, state, shot)
    if len(shot.people) == 1:
        action = _preserve_action_clause(
            _strip_uncast_from_action(state, spec, action),
            planned_action or action,
        )
    action = _strip_speech_bubble_clauses(action) or action
    drawn_action = _strip_speech_bubble_clauses(drawn_action) or drawn_action
    action = _strip_off_panel_clauses(action) or action
    action = (
        _strip_uncast_tags_and_absence(action, _uncast_person_labels(state, spec), shot) or action
    )
    action = _strip_negation_fragments(action) or action
    action = _restore_action_subjects(action, shot, tags)
    action = _preserve_action_clause(action, planned_action or action)
    if shot.people and _collapsed_action_prose(action) and planned_action:
        if not _collapsed_action_prose(planned_action):
            action = planned_action
    action = _keep_stated_key_props(action, spec)
    drawn_action = _keep_stated_key_props(drawn_action, spec)
    empty_cast = not shot.people
    action = _scenery_safe_scene_text(action, empty_cast=empty_cast)
    setting = _scenery_safe_scene_text(setting, empty_cast=empty_cast)
    drawn_action = _scenery_safe_scene_text(drawn_action, empty_cast=empty_cast)
    drawn_setting = _scenery_safe_scene_text(drawn_setting, empty_cast=empty_cast)
    action = _rewrite_period_sport_coat(action, state.era, state.style_guide)
    drawn_action = _rewrite_period_sport_coat(drawn_action, state.era, state.style_guide)
    if _paper_date_reading(spec, action):
        action = _scrub_printed_numbers(action) or action
        setting = _scrub_printed_numbers(setting) or setting
    person_pose = bool(
        re.search(
            r"(?i)\b(?:sits?|sitting|sleeps?|stands?|standing|lies|lying|"
            r"crouch(?:es|ing)?|kneels?|kneeling|watches?|watching|opens?|opening|"
            r"blocks?|blocking|looks?|looking|walks?|walking|leans?|leaning|"
            r"closes|closing|peers?|peering|holds?|holding|presses|pressing)\b",
            f"{drawn_action} {action}",
        )
    )
    if hands_on_prop:
        parts.append(_HANDS_PROP_CLOSEUP_RULE)
        if shot.people:
            parts.append(_people_constraint(shot, tags, action))
    elif (not shot.people and _empty_of_people_panel(spec)) or (
        object_crop and not hands_crop and not person_pose
    ):
        parts.append("no people, no figures in frame; scenery only")
    else:
        parts.append(_people_constraint(shot, tags, action))
    if (
        not object_crop
        and not _omit_extreme_close_outfit(spec)
        and any(person.outfit for person in shot.people.values())
    ):
        parts.append(_OUTFIT_LOCK)
        parts.append(_ERA_OUTFIT)
    era_line = _era_wardrobe_line(state, spec)
    if era_line:
        parts.append(era_line)
    if not object_crop and any(person.hair for person in shot.people.values()):
        parts.append("keep each stated hair color exactly as written; do not drift hair color")
    scene = f"{setting} {action} {canonical_setting}"
    outdoor = bool(_OUTDOOR_SCENE_RE.search(scene) or _PUBLIC_VENUE.search(scene))
    if not outdoor and _INDOOR_SCENE_RE.search(scene):
        parts.append(_INDOOR_OUTFIT)
    if not object_crop and _has_cross_generation_same_gender(shot.people):
        parts.append(
            "clearly distinguish the adult and the younger character in apparent age, "
            "facial structure, hairstyle, and clothing so they never look like twins or duplicates"
        )
    candle_scene = " ".join(
        part for part in (spec.action, shot.action, action, setting, shot.setting) if part
    )
    candle_count = _STATED_CANDLE_COUNT.search(candle_scene)
    if candle_count:
        parts.append(
            f"draw exactly {candle_count.group(1)} lit candles, all visible in the frame; "
            "do not omit candles and do not draw a different number"
        )
    if _CORNER_CANDLES_RE.search(candle_scene):
        parts.append(
            "frame the entire bed with all four corners (head-left, head-right, foot-left, "
            "foot-right) completely visible and uncropped inside the frame from a pulled-back "
            "three-quarter elevated view; place one tall lit candle clearly visible at each of "
            "the four corners, and position any kneeling or standing figure beside the bed "
            "without blocking any of the four corner candles"
        )
    if _AJAR_DOOR_ROOM_RE.search(f"{setting} {shot.setting or ''} {action} {spec.action or ''}"):
        parts.append(
            "open the ajar door wide enough to clearly reveal the dimly lit room interior "
            "beyond, showing recognizable interior details (interior wall, floor, and a glimpse "
            "of modest room furniture in soft dim ambient light) rather than a narrow black slit "
            "or dark void"
        )
    correction = _strip_speech_bubble_clauses(
        _redraw_correction(
            state.panel(spec.panel_id),
            action,
            setting,
            identities,
            blank,
            script_rule=_script_rule(state),
            framing=spec.shot,
            scenery=scenery or (object_crop and not hands_crop),
            hands_only=hands_only or hands_crop,
            face_focus=face_focus,
            written_ink=bool(_WRITTEN_INK_PAGE.search(_paper_scene_text(spec))),
        )
    )
    if correction:
        grounded_action = neutral(shot.action or spec.action or "")
        missing_bits = []
        for sentence in re.split(r"(?<=[.!?])\s+", grounded_action):
            piece = sentence.strip()
            if len(piece) < 24 or _collapsed_action_prose(piece):
                continue
            if re.search(r"(?i)handwrit|手写|ink lines", piece):
                continue
            key = piece[:48].casefold()
            if key and key not in correction.casefold():
                missing_bits.append(piece)
        if missing_bits:
            correction = (
                correction.rstrip() + " Keep this staged action visible: " + " ".join(missing_bits)
            )
        if re.search(r"(?i)\bturns? her back\b", f"{spec.action} {shot.action}"):
            correction += (
                " Show the girl from behind, her back turned to the camera "
                "and her face not visible."
            )
        if re.search(r"(?i)\bentrance\b|门口|入口", f"{setting} {shot.setting} {spec.setting_ref}"):
            if "entrance" not in correction.casefold():
                correction += (
                    " Keep the location at the apartment building entrance, "
                    "outdoors, not an interior hallway."
                )
    if re.search(r"(?i)\bentrance hall\b|门厅|入口大厅", f"{setting} {shot.setting or ''}"):
        hall_cue = (
            "Show the street-lit entrance hall with the building doorway "
            "and exterior street light visible, not a closed interior corridor."
        )
        if hall_cue not in parts:
            parts.append(hall_cue)
    parts.extend(filter(None, (setting, action, correction)))
    surfaces = f"{action} {setting}"
    script_rule = _script_rule(state)
    written = bool(
        depicts_writing(surfaces)
        or _PRINT_MEDIA.search(surfaces)
        or _WRITTEN_PROP.search(f"{surfaces} {shot.source_beat}")
    )
    held_prop = bool(_WRITTEN_PROP.search(f"{surfaces} {shot.source_beat}"))
    if blank:
        if _BLANK_RULE not in correction:
            parts.append(_BLANK_RULE)
        if _PRINT_RULE not in correction:
            parts.append(_PRINT_RULE)
        if _blank_envelope_panel(spec) and _UNMARKED_ENVELOPE_RULE not in correction:
            parts.append(_UNMARKED_ENVELOPE_RULE)
    elif ink_page:
        ink_rule = _ink_page_rule(spec)
        if ink_rule not in correction:
            parts.append(ink_rule)
        if script_rule not in correction:
            parts.append(script_rule)
    elif newspaper or _newspaper_mentioned(spec):
        if _NEWSPAPER_RULE not in correction:
            parts.append(_NEWSPAPER_RULE)
        if _NEWSPAPER_MASTHEAD_RULE not in correction:
            parts.append(_NEWSPAPER_MASTHEAD_RULE)
        if _paper_date_reading(spec, action) and _PAPER_PRINT_RULE not in correction:
            parts.append(_PAPER_PRINT_RULE)
    elif written or held_prop:
        if script_rule not in correction:
            parts.append(script_rule)
    if outdoor and _PUBLIC_SIGN_RULE not in correction:
        parts.append(_PUBLIC_SIGN_RULE)
    scene_blob = f"{setting} {action} {spec.setting_ref} {spec.action}"
    if _CALENDAR_PROP.search(scene_blob) and _CALENDAR_RULE not in correction:
        parts.append(_CALENDAR_RULE)
    if _paper_date_reading(spec, action) and _PAPER_PRINT_RULE not in parts:
        parts.append(_PAPER_PRINT_RULE)
    if _DOOR_SHOT_RE.search(scene_blob) and _UNMARKED_DOOR_RULE not in correction:
        parts.append(_UNMARKED_DOOR_RULE)
    if _FIXTURE_RULE not in correction:
        parts.append(_FIXTURE_RULE)
    deathbed = _deathbed_visible_constraints(spec, shot)
    if deathbed:
        parts.append(deathbed)
    if _tight_close_shot(spec) and _UNDIVIDED_FRAME not in parts:
        parts.append(_UNDIVIDED_FRAME)
    if (
        (_blank_paper_mode(spec) or _written_letter_page_closeup(spec))
        and _paper_closeup_shot(spec)
        and _PAPER_SHEET_RULE not in parts
        and _BLANK_PAPER_SHEET_RULE not in parts
    ):
        if _blank_paper_mode(spec) and not _written_letter_page_closeup(spec):
            parts.append(_BLANK_PAPER_SHEET_RULE)
        else:
            parts.append(_PAPER_SHEET_RULE)
    written_letter = _written_letter_shot(spec)
    if _unlettered_paper_closeup(spec):
        joined = " ".join(parts)
        if not _blank_paper_clause_present(joined):
            parts.append(_BLANK_CREAM_PAPER_CLOSEUP)
    elif _paper_closeup_shot(spec) and written_letter:
        if _WRITTEN_LETTER_INK_RULE not in parts:
            parts.append(_WRITTEN_LETTER_INK_RULE)
    elif _paper_closeup_shot(spec) and _UNREADABLE_PAPER_CLOSEUP not in parts:
        parts.append(_UNREADABLE_PAPER_CLOSEUP)
    close_tokens = _effective_camera_tokens(spec)
    if (
        shot.people
        and not _paper_closeup_shot(spec)
        and not object_crop
        and not hands_only
        and not _non_hand_body_detail(f"{spec.action or ''} {shot.action or ''}")
        and ("close" in close_tokens or "extreme_close" in close_tokens)
        and "head-and-shoulders" not in " ".join(parts)
    ):
        _closeup_blob = f"{spec.action or ''} {shot.action or ''}"
        _tabletop_hands_prop = bool(
            re.search(
                r"(?i)\b(?:hand|hands|holds?|holding|grips?|gripping|grasps?|grasping|"
                r"places?|placing|sets?|setting|writes?|writing)\b|手|握|拿|抓|放",
                _closeup_blob,
            )
            and re.search(
                r"(?i)\b(?:table|desk|candle|pen|quill|paper|letter|envelope|book|tray|"
                r"cup|brush|carpet|rug|cloth|curtain|door|doorknob|latch|handle|vase|flowers?)\b"
                r"|桌|蜡烛|笔|纸|信|书|托盘|地毯|门|花瓶",
                _closeup_blob,
            )
        )
        if _LYING_FLOOR_CLOSEUP_RE.search(_closeup_blob):
            parts.append(_LYING_FLOOR_CLOSEUP_RULE)
        elif _COLLAPSE_MID_MOTION_RE.search(_closeup_blob):
            parts.append(_COLLAPSE_MID_MOTION_RULE)
        elif _tabletop_hands_prop:
            parts.append(
                "tight chest-up close-up framing the face and the hand holding the named prop "
                "clearly in frame"
            )
            parts.append(_CLOSEUP_CROP_RULE)
        else:
            parts.append(
                "tight head-and-shoulders / face framing; crop at the shoulders; no full-body view"
            )
            parts.append(_CLOSEUP_CROP_RULE)
    elif (
        shot.people
        and not _paper_closeup_shot(spec)
        and ("close" in close_tokens or "extreme_close" in close_tokens)
        and _CLOSEUP_CROP_RULE not in parts
        and not _wide_or_establishing(spec)
    ):
        parts.append(_CLOSEUP_CROP_RULE)
    _pose_blob = f"{spec.action or ''} {shot.action or ''}"
    if _COLLAPSE_MID_MOTION_RE.search(_pose_blob) and _COLLAPSE_MID_MOTION_RULE not in parts:
        parts.append(_COLLAPSE_MID_MOTION_RULE)
    if (
        _LYING_FLOOR_CLOSEUP_RE.search(_pose_blob)
        and _LYING_FLOOR_POSE_RULE not in parts
        and _LYING_FLOOR_CLOSEUP_RULE not in parts
    ):
        parts.append(_LYING_FLOOR_POSE_RULE)
    if _DUSTING_CROUCH_RE.search(_pose_blob) and _DUSTING_CROUCH_RULE not in parts:
        parts.append(_DUSTING_CROUCH_RULE)
    if (
        _paper_closeup_shot(spec)
        and not written_letter
        and not _unlettered_paper_closeup(spec)
        and not _blank_paper_clause_present(" ".join(parts))
    ):
        if re.search(
            r"(?i)\b(?:salutation|legible|top line of the first page|handwritten chinese)\b",
            f"{spec.action or ''} {shot.action or ''}",
        ):
            parts.append(_BLANK_CREAM_PAPER_CLOSEUP)
    if _stale_blank_paper_clause(spec):
        parts = [_strip_stale_blank_paper(part) for part in parts]
        parts = [part for part in parts if part]
        for _owner in (spec, shot):
            if _owner is not None and _owner.action:
                _cleaned_action = _strip_stale_blank_paper(_owner.action)
                if _cleaned_action != _owner.action:
                    _owner.action = _cleaned_action
    if _written_letter_page_closeup(spec):
        parts = [
            _strip_blank_paper_clauses_for_written_page(
                re.sub(
                    r"(?i)\bplain unruled cream paper with an empty clean surface"
                    r"(?:,\s*zero[^,.;]*)*",
                    " ",
                    part,
                )
            )
            for part in parts
        ]
        parts = [part for part in parts if part]
        if _WRITTEN_PAGE_INK_RULE not in parts:
            parts.append(_WRITTEN_PAGE_INK_RULE)
    final_contract = _panel_contract(
        state, spec, shot, rendered_setting=setting, rendered_action=action
    )
    if final_contract.bed_state == "empty_visible" and _VISIBLE_EMPTY_BED_RULE not in parts:
        parts.append(_VISIBLE_EMPTY_BED_RULE)
    elif final_contract.bed_state == "empty_or_out_of_view" and _EMPTY_BED_RULE not in parts:
        parts.append(_EMPTY_BED_RULE)
    if _barefoot_action(f"{spec.action or ''} {shot.action or ''} {action}") and (
        _BAREFOOT_RULE not in parts
    ):
        parts.append(_BAREFOOT_RULE)
    if _modest_floor_pose(state, spec, shot):
        parts.append(_MODEST_FLOOR_RULE)
    if final_contract.solo_corridor and _SOLO_CORRIDOR_RULE not in parts:
        parts.append(_SOLO_CORRIDOR_RULE)
    parts.append("single continuous comic scene, no speech balloons, no captions, no readable text")
    final = _finalize_t2i_prompt(
        _collapse_blank_paper_clauses(
            _exclusive_paper_prompt(". ".join(parts), spec, contract=final_contract)
        )
    )
    if _stale_blank_paper_clause(spec):
        final = _strip_stale_blank_paper(final)
    if _written_letter_page_closeup(spec):
        final = _BLANK_PAPER_CLAUSE_RE.sub(" ", final)
        final = re.sub(
            r"(?i)\bplain unruled cream paper with an empty clean surface(?:,\s*zero[^,.;]*)*",
            " ",
            final,
        )
        final = re.sub(r"\s+", " ", final).strip()
        if _WRITTEN_PAGE_INK_RULE not in final:
            final = f"{final} {_WRITTEN_PAGE_INK_RULE}"
        if "wordless" not in final.casefold():
            final = f"{final}. {_WORDLESS_RULE}"
    prompt = _strip_unstaged_watcher(
        _round78_prompt_fixes(
            _round77_prompt_fixes(
                _round76_prompt_fixes(
                    _round75_prompt_fixes(_enforce_extreme_closeup_prompt(final, spec), spec),
                    spec,
                    state,
                ),
                spec,
                state,
            ),
            spec,
            state,
        ),
        spec,
    )
    if _wide_or_establishing(spec) and not _paper_closeup_shot(spec):
        prompt = re.sub(
            r"(?i)\s*plain blank unruled cream paper with an empty clean surface,?"
            r"\s*zero handwriting, zero ink lines, zero printed letters\.?",
            " ",
            prompt,
        )
        prompt = re.sub(r"\s+", " ", prompt).strip()
    shot = spec.shot_decision
    hair_blob = " ".join(
        (person.hair or "") + " " + (person.face or "")
        for person in ((shot.people if shot else {}) or {}).values()
    )
    grey_identity = hair_blob + " " + prompt
    if (
        re.search(r"(?i)\b(?:grey|gray)\s+at\s+(?:the\s+)?temples\b", grey_identity)
        or re.search(
            r"(?i)\b(?:silver|white|gr[ae]y|light|blond|blonde|golden|red|auburn)\b",
            hair_blob,
        )
    ) and _DARK_HAIR_RULE in prompt:
        prompt = prompt.replace(_DARK_HAIR_RULE, "").replace("..", ".")
        prompt = re.sub(r"\s+", " ", prompt).strip(" .")
    prompt = _round89_edge_sliver_prompt(prompt, spec)
    return prompt


_EDGE_SLIVER_EYE_RE = re.compile(
    r"(?i)\bsliver\s+of\s+(?:the\s+)?(?P<who>person\s+[A-Z](?:'s|’s)|"
    r"(?:young\s+|little\s+|teen(?:age)?\s+)?(?:girl|woman|boy|child|narrator)(?:'s|’s))"
    r"\s+(?:eye|eyes|face)\b"
)
_FRAME_EDGE_RE = re.compile(r"(?i)\b(?:frame|panel)\s+edge\b|\bedge\s+of\s+the\s+(?:frame|panel)\b")
_EDGE_SLIVER_RULE = (
    "edge-sliver framing: {who} is almost entirely outside the frame; only a narrow "
    "sliver of {who_poss} eye and a thin edge of {who_poss} face are cut off by the extreme "
    "foreground frame edge; do not show {who_poss} full face, head, shoulders, torso, dress, "
    "or body, and do not place {who} as a broad foreground figure"
)
_EDGE_SLIVER_OUTFIT = "not visible; only a narrow sliver of one eye at the frame edge"


def _edge_sliver_person(spec: PagePanelSpec, prompt: str) -> str:
    """Prompt label ('person B') of a person staged only as an eye sliver at the frame edge."""
    shot = spec.shot_decision
    planned = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    if not _FRAME_EDGE_RE.search(planned):
        return ""
    match = _EDGE_SLIVER_EYE_RE.search(planned) or _EDGE_SLIVER_EYE_RE.search(prompt or "")
    if not match:
        return ""
    who = re.sub(r"(?:'s|’s)$", "", match.group("who").strip())
    if re.fullmatch(r"(?i)person\s+[A-Z]", who):
        return who.lower().replace("person", "person").strip()
    prompt_match = _EDGE_SLIVER_EYE_RE.search(prompt or "")
    if prompt_match:
        label = re.sub(r"(?:'s|’s)$", "", prompt_match.group("who").strip())
        if re.fullmatch(r"(?i)person\s+[A-Z]", label):
            return label
    if shot is None:
        return ""
    names = list(shot.people)
    girl_like = re.search(r"(?i)girl|woman|narrator", who)
    for index, name in enumerate(names):
        person = shot.people[name]
        if girl_like and (person.gender or "").strip().casefold() == "female":
            return f"person {chr(ord('A') + index)}"
        if name and name in who:
            return f"person {chr(ord('A') + index)}"
    return ""


def _round89_edge_sliver_prompt(prompt: str, spec: PagePanelSpec) -> str:
    """Keep a foreground observer staged as an eye sliver from becoming a full figure."""
    text = prompt or ""
    who = _edge_sliver_person(spec, text)
    if not who:
        return text
    who = "person " + who.strip()[-1].upper()
    poss = f"{who}'s"
    rule = _EDGE_SLIVER_RULE.format(who=who, who_poss=poss)
    clause = re.search(
        rf"(?i)identity:\s*{re.escape(who)}\s*;.*?(?=\sidentity:\s*person\s+[A-Z]\s*;|"
        r"\s*the only people|$)",
        text,
    )
    if clause:
        body = clause.group(0)
        fixed = re.sub(
            r"(?i)outfit:\s*[^.;]+(?:\.[^.;]+)?(?=\.|;|$)",
            f"outfit: {_EDGE_SLIVER_OUTFIT}",
            body,
            count=1,
        )
        if "outfit:" not in body.casefold():
            fixed = body.rstrip() + f" outfit: {_EDGE_SLIVER_OUTFIT}."
        text = text[: clause.start()] + fixed + text[clause.end() :]
    if rule not in text:
        text = f"{text.rstrip(' .')}. {rule}"
    # A full-figure youth description would pull the sliver back into a visible body.
    text = re.sub(
        r"(?i)\s*the girl is a young adolescent of about \d+:[^.;]*(?:;[^.]*)?\.",
        " ",
        text,
    )
    return re.sub(r"\s+", " ", text).strip()


def panel_prompt(state: AgentState, spec: PagePanelSpec, note: str = "") -> str:
    """Style + each visual identity once + the panel's own setting/action.

    The panel's ``setting_ref`` and ``action`` are appended after the identity,
    so they win over any scene or pose left in a character card. Overlay
    lettering stays a later step; diegetic handwriting is not suppressed.
    """
    parts: list[str] = []
    scene_lighting_blob = " ".join(
        part
        for part in (
            spec.setting_ref,
            spec.action,
            spec.shot_decision.setting if spec.shot_decision else "",
            spec.shot_decision.action if spec.shot_decision else "",
        )
        if part
    )
    style = _with_color_lock(
        _sanitize_style_guide(_art_only(state.style_guide))
        or "clean black ink line art, soft cel shading, flat colors, single cinematic scene",
        scene=scene_lighting_blob,
    )
    if spec.shot_decision and spec.shot_decision.grounded:
        return _grounded_prompt(state, spec, style)
    parts.append(style)
    if not state.era and spec.resolved_cast is None and spec.shot_decision is None:
        state.era = _source_period(state)
    cast = _resolve_cast(state, spec)
    era_line = _era_wardrobe_line(state, spec)
    if era_line:
        parts.append(era_line)
    names = [person.label or name for name, person in cast.items() if not person.action_only]
    extra_names = [person.label or name for name, person in cast.items() if person.action_only]
    extra_tokens = spec.staged_roles
    for name, person in cast.items():
        row = bible_row(state, name)
        role = row.role if row else person.label
        appearance = _appearance(person, face_visible=False, name=name, role=role)
        parts.append(f"{person.identity}; {appearance}")
    extras_in_action = action_background_extras(
        spec.action, spec.setting_ref, spec.shot_decision.action if spec.shot_decision else ""
    )
    if extra_names or extra_tokens:
        cast_line = f"named cast in this panel: {', '.join(names) or 'none'}"
        if extra_names:
            cast_line += f"; also in the scene: {', '.join(extra_names)}"
        if extra_tokens:
            cast_line += f"; the action also stages: {', '.join(extra_tokens)}"
        cast_line += "; do not add anyone else"
        parts.append(cast_line)
    elif names and extras_in_action:
        parts.append(
            "foreground named characters are strictly: "
            + ", ".join(names)
            + f"; distant unnamed background {extras_in_action} in the action are allowed"
        )
    elif (
        names
        and action_stages_unnamed_companion(_panel_action_blob(spec))
        and not (
            spec.shot_decision is not None and shot_accounts_for_staged_child(spec.shot_decision)
        )
    ):
        parts.append(
            f"named people in the image: {', '.join(names)}; "
            "the unnamed child or person the action stages may appear; no other people"
        )
    elif names:
        parts.append(f"the only people in the image are: {', '.join(names)}")
    elif action_depicts_unnamed_person(_panel_action_blob(spec)):
        parts.append("show only the person described in the action; no other people")
    else:
        parts.append("no people in the image; scenery only")
    forbidden_outfits = _forbidden_outfit_phrases(state, cast, spec)
    forbidden_outfits = _with_ungrounded_clothing(state, spec, cast, forbidden_outfits)
    setting = _strip_outfit_phrases(
        _without_style_bans(_art_only(spec.setting_ref), state.style_guide),
        forbidden_outfits,
    )
    if setting:
        parts.append(
            _neutralize_possessive_refs(
                _drawable_scene_text(setting, spec.setting_ref, setting=True),
                state,
                spec.shot_decision,
            )
        )
    action = _without_style_bans(_art_only(_depicted_action(state, spec)), state.style_guide)
    if action:
        action = _one_scene_action(action)
    action = _strip_youth_words(action, cast)
    clean_note = _without_style_bans(
        _filter_redraw_note(state, spec, _art_only(note)),
        state.style_guide,
    )
    action = _strip_outfit_phrases(action, forbidden_outfits)
    clean_note = _strip_outfit_phrases(clean_note, forbidden_outfits)
    writing = _depicts_writing(spec)
    contract = _panel_contract(state, spec, spec.shot_decision, note=note)
    blank_paper = contract.is_blank_paper
    ink_page = contract.is_written_paper
    newspaper = contract.is_newspaper
    # A prop the panel says is blank is not a place for decorative marks.
    # The no-readable-text rule covers captions; it does not license marks.
    if blank_paper:
        writing = False
    cjk_writing = writing and _cjk_lettering(state)
    if cjk_writing:
        # A Chinese letter should not be filled with invented English prose.
        action = re.sub(r"(?i)\b(?:in\s+)?English\b", "", action or "")
        action = re.sub(r"(?i)\b(?:legible|readable)\b", "", action)
        action = re.sub(r"(?i)\bin\s*$", "", action)
        action = re.sub(r"\s+", " ", action).strip(" ,;.-")
    if blank_paper:
        action = _blank_paper_review_text(action)
        clean_note = _blank_paper_review_text(clean_note)
    elif newspaper:
        action = without_blank_claims(action) or action
        clean_note = without_blank_claims(clean_note) or clean_note
    elif not ink_page and (writing or depicts_writing(f"{action} {spec.setting_ref}")):
        action = _blank_paper_wording(action)
        clean_note = _blank_paper_wording(clean_note)
    action = _neutralize_possessive_refs(
        _drawable_scene_text(action, spec.action), state, spec.shot_decision
    )
    if action:
        parts.append(action)
    if clean_note:
        parts.append(clean_note)
    if blank_paper:
        parts.append(_PRINT_RULE)
        if _blank_envelope_panel(spec, note):
            parts.append(_UNMARKED_ENVELOPE_RULE)
    elif ink_page:
        parts.append(_ink_page_rule(spec))
        parts.append(_BLANK_RULE)
    elif newspaper or _newspaper_mentioned(spec, note):
        parts.append(_NEWSPAPER_RULE)
        parts.append(_NEWSPAPER_MASTHEAD_RULE)
    elif cjk_writing or writing:
        parts.append(_BLANK_RULE)
    inset = _is_inset_panel(spec)
    if inset:
        suffix = (
            "one continuous single scene, not a comic page divided into panels, "
            "no panel borders, no gutters, no sub-panels"
        )
    else:
        suffix = "single comic panel, one continuous scene"
    suffix += ", no speech balloons, no captions, no readable text"
    if blank_paper:
        suffix += f", {_PRINT_RULE}"
    elif ink_page:
        suffix += f", {_ink_page_rule(spec)}"
    elif newspaper or _newspaper_mentioned(spec, note):
        suffix += f", {_NEWSPAPER_RULE}, {_NEWSPAPER_MASTHEAD_RULE}"
    elif writing:
        suffix += f", {_BLANK_RULE}"
    if not writing and not blank_paper:
        suffix += ", no letters"
    suffix += f", {_WORDLESS_RULE}"
    scene_blob = f"{spec.setting_ref} {spec.action} {action}"
    if _CALENDAR_PROP.search(scene_blob):
        suffix += f", {_CALENDAR_RULE}"
    if _DOOR_SHOT_RE.search(scene_blob):
        suffix += f", {_UNMARKED_DOOR_RULE}"
    parts.append(suffix)
    return _enforce_extreme_closeup_prompt(
        _finalize_t2i_prompt(
            _collapse_blank_paper_clauses(
                _exclusive_paper_prompt(". ".join(parts), spec, note, contract=contract)
            )
        ),
        spec,
    )


def _png_data_url(path: Path) -> str:
    with Image.open(path) as image:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


def _review_key(shot: ShotDecision, image: str) -> str:
    return hashlib.sha256((shot.inputs + image).encode()).hexdigest()


def _hair_color_keys(text: str) -> set[str]:
    found = set()
    for word in re.findall(
        r"\b(?:" + "|".join(_HAIR_COLOR_WORDS) + r")\b",
        text or "",
        flags=re.I,
    ):
        found.add(_HAIR_COLOR_ALIAS.get(word.casefold(), word.casefold()))
    return found


_EXTREME_WIDE = re.compile(r"(?i)\bextreme[_ ]wide\b")
_OUTER_GARMENT = re.compile(r"(?i)\b(?:jackets?|coats?|suits?|blazers?)\b")
_DRESS_GARMENT = re.compile(r"(?i)\b(?:gowns?|dresses|dress|skirts?|evening)\b")
_LOUD_COLOR = re.compile(r"(?i)\b(?:bright\s+)?(?:red|pink|yellow|orange|green|purple|gold)\b")
_QUIET_COLOR = re.compile(r"(?i)\b(?:navy|blue|black|dark|white|gray|grey|brown|beige)\b")


def _extreme_wide_shot(
    state: AgentState, shot: ShotDecision, spec: PagePanelSpec | None = None
) -> bool:
    if spec is not None and (
        spec.shot == "extreme_wide" or "extreme_wide" in _effective_camera_tokens(spec)
    ):
        return True
    blob = f"{shot.action} {shot.setting}"
    if _EXTREME_WIDE.search(blob):
        return True
    if state.pages is None:
        return False
    for page in state.pages.pages:
        for panel in page.panels:
            if panel.shot_decision is shot or (
                panel.shot_decision is not None
                and shot.inputs
                and panel.shot_decision.inputs == shot.inputs
            ):
                if panel.shot == "extreme_wide" or "extreme_wide" in _effective_camera_tokens(
                    panel
                ):
                    return True
    return False


_EXTREME_WIDE_OUTFIT_NITPICK_RE = re.compile(
    r"(?i)(?:visible outfit contradicts|"
    r"(?:conflicts? with|contradicts?|does not match|differs? from)\s+the\s+stated\s+outfit|"
    r"(?:non-uniform|extra|added|adding\s+a)\s+(?:outer\s+)?(?:jacket|coat|cardigan|layer)|"
    r"outer\s+(?:jacket|coat)\s+layer)"
)
_BLATANT_ANACHRONISM_DEFECT_RE = re.compile(
    r"(?i)\b(?:hoodie|sneakers?|athleisure|jeans|denim|t-shirt|tee|streetwear|"
    r"modern\s+sportswear|kimono|hanfu|qipao|cheongsam|ballgown|evening\s+gown)\b"
)


def _extreme_wide_minor_outfit_defect(defect: str) -> bool:
    """True for minor outer-layer/outfit wording nitpicks on distant extreme-wide figures."""
    text = defect or ""
    if not _EXTREME_WIDE_OUTFIT_NITPICK_RE.search(text):
        return False
    return not _BLATANT_ANACHRONISM_DEFECT_RE.search(text)


def _extreme_wide_outfit_blatant(stated: str, observed: str) -> bool:
    """Fine wardrobe drift is invisible on a small distant figure; a gown or loud color is not."""
    stated_blob = stated or ""
    observed_blob = observed or ""
    if (
        _OUTER_GARMENT.search(stated_blob)
        and _DRESS_GARMENT.search(observed_blob)
        and not _OUTER_GARMENT.search(observed_blob)
    ):
        return True
    if (
        _DRESS_GARMENT.search(stated_blob)
        and _OUTER_GARMENT.search(observed_blob)
        and not _DRESS_GARMENT.search(observed_blob)
    ):
        return True
    if _LOUD_COLOR.search(observed_blob) and not _LOUD_COLOR.search(stated_blob):
        return True
    if (
        _QUIET_COLOR.search(stated_blob)
        and _LOUD_COLOR.search(observed_blob)
        and not _QUIET_COLOR.search(observed_blob)
    ):
        return True
    return False


_PERIOD_SPORT_WORDING_RE = re.compile(
    r"(?i)\b(?:sportswear|sports?\s+jackets?|sporting\s+(?:jackets?|suits?)|sports?\s+suits?)\b"
)
_PERIOD_SPORT_GARMENT_RE = re.compile(
    r"(?i)\b(?:jackets?|coats?|shirts?|trousers|waistcoats?|vests?|suits?|ties?)\b"
)
_MODERN_SPORT_MARKER_RE = re.compile(
    r"(?i)\b(?:modern|hoodies?|sneakers?|tracksuits?|jeans|denim|sweatpants|t-?shirts?|"
    r"tees?|athleisure|trainers|leggings|joggers)\b|卫衣|运动鞋|运动裤|牛仔"
)


def _period_sport_tailoring_observation(observed: str, planned: str) -> bool:
    """A period sport jacket described as 'sportswear' or 'sport jacket' is not athleisure.

    Only applies when the shot itself stages period sportswear, the observation
    names tailored garments (jacket, shirt, trousers...), and no genuinely
    modern marker (hoodie, sneakers, tracksuit, jeans, 'modern') appears.
    """
    seen = observed or ""
    if not _SPORTSWEAR_ACTION_RE.search(planned or "") and not re.search(
        r"(?i)\bperiod\s+sportswear\b|\bsporting\s+jacket\b", planned or ""
    ):
        return False
    if not _PERIOD_SPORT_WORDING_RE.search(seen):
        return False
    if _MODERN_SPORT_MARKER_RE.search(seen):
        return False
    return bool(_PERIOD_SPORT_GARMENT_RE.search(seen))


def _look_lock_issues(
    state: AgentState,
    shot: ShotDecision,
    visible: list[VisiblePerson],
    spec: PagePanelSpec | None = None,
) -> list[str]:
    """Reject hair-color drift and anachronistic or wrong-culture wardrobe."""
    issues: list[str] = []
    seen: dict[str, VisiblePerson] = {}
    explicit_look_keys = {
        _inventory_name(person.name, shot, state) for person in visible if not is_reflection(person)
    }
    explicit_look_keys.discard(None)
    for person in visible:
        if is_reflection(person):
            continue
        key = _inventory_name(person.name, shot, state)
        if key is None and len(shot.people) == 1 and not explicit_look_keys and len(visible) == 1:
            key = next(iter(shot.people))
        if key:
            seen[key] = person
    era_blob = f"{state.era} {state.style_guide}"
    historical = classify_era(state.era, state.style_guide) == "historical"
    european = bool(_EUROPEAN_ERA.search(era_blob))
    for name, person in shot.people.items():
        observation = seen.get(name)
        if observation is None:
            continue
        stated_hair = person.hair
        row = bible_row(state, name)
        if _is_placeholder_lock(stated_hair):
            stated_hair = ""
        if row and row.hair_lock and not stated_hair and not _is_placeholder_lock(row.hair_lock):
            stated_hair = row.hair_lock
        stated_colors = _hair_color_keys(stated_hair)
        observed_colors = _hair_color_keys(observation.hair)
        if stated_colors and observed_colors and stated_colors.isdisjoint(observed_colors):
            issues.append(f"{name}: visible hair color contradicts the shot")
        observed_outfit = observation.outfit or ""
        observed_garments = " ".join(
            part for part in (observed_outfit, observation.action, observation.face) if part
        )
        stated_sport_outfit = person.outfit or ""
        forbidden_seen = any(
            item and item.casefold() in observed_garments.casefold()
            for item in (state.era_forbidden_wardrobe or [])
        )
        sport_planned = " ".join(
            part
            for part in (
                shot.action,
                spec.action if spec is not None else "",
                person.outfit,
                stated_sport_outfit,
            )
            if part
        )
        period_sport_seen = _period_sport_tailoring_observation(observed_garments, sport_planned)
        if historical and (
            outfit_has_modern_tokens(observed_garments)
            or _BLATANT_MODERN_OUTFIT.search(observed_garments)
            or forbidden_seen
        ):
            if not (period_sport_seen and not forbidden_seen):
                issues.append(f"{name}: visible outfit contradicts the era wardrobe")
        elif historical and re.search(r"(?i)\bmodern\b", observed_garments):
            issues.append(f"{name}: visible outfit contradicts the era wardrobe")
        if european and _WRONG_CULTURE_GARMENT.search(observed_garments):
            issues.append(f"{name}: visible outfit contradicts the era wardrobe")
        raw_outfit = canonical_outfit(person.outfit)
        bible_outfit = ""
        if row:
            bible_outfit = _timed_lock(
                row.stage_outfits,
                row.outfit_lock,
                person,
                shared=person.stage not in YOUNG,
            )
            if not bible_outfit and not (row.stage_outfits or {}):
                bible_outfit = row.outfit_lock or ""
        placeholder_stated = is_placeholder_outfit(raw_outfit) and is_placeholder_outfit(
            bible_outfit
        )
        anchored = _with_bible_anchors(
            state,
            name,
            person,
            moment=_shot_moment(shot),
            sole=len(shot.people) == 1,
        )
        stated_outfit = anchored.outfit or person.outfit or ""
        if _is_invalid_outfit_lock(stated_outfit):
            stated_outfit = ""
        if not stated_outfit and row and not (row.stage_outfits or {}):
            stated_outfit = row.outfit_lock
        if _is_invalid_outfit_lock(stated_outfit):
            stated_outfit = ""
        if stated_outfit:
            stated_outfit = repair_outfit_lock(
                stated_outfit,
                era=state.era,
                style_guide=state.style_guide,
                canonical_name=name,
                gender=person.gender if person.gender in {"male", "female"} else "",
            )
        hands_crop = _hands_only_panel(spec, shot.action, observation.action)
        if (
            stated_outfit
            and observed_outfit
            and not placeholder_stated
            and not hands_crop
            and _observation_shows_other_garment(
                observed_outfit, person.model_copy(update={"outfit": stated_outfit})
            )
            and not _period_jacket_matches_sport_rewrite(stated_outfit, observed_outfit)
            and not _period_underlayer_matches(stated_outfit, observed_outfit)
            and not _outfit_semantically_matches(stated_outfit, observed_outfit)
            and not (
                _extreme_wide_shot(state, shot, spec)
                and not _extreme_wide_outfit_blatant(stated_outfit, observed_outfit)
            )
        ):
            issues.append(f"{name}: visible outfit contradicts the stated outfit")
    return list(dict.fromkeys(issues))


def _stated_hair_color(state: AgentState, spec: PagePanelSpec | None) -> bool:
    return bool(spec) and any(
        _HAIR_COLOR_RE.search(f"{person.hair} {person.face}")
        for person in _resolve_cast(state, spec).values()
    )


def _unexpected_child(note: str, cast: dict[str, PanelPerson], roles: list[str]) -> bool:
    """An observed child inconsistent with any young member of the planned cast."""
    if not cast or any(role in {"child", "boy", "girl", "daughter", "son"} for role in roles):
        return False
    young = [person.gender for person in cast.values() if person.stage in YOUNG]
    for part in re.split(r"[.;。；\n]", note or ""):
        if _is_non_defect(part) or not _has_unnegated_match(_CHILD_WORD_RE, part):
            continue
        if not young and any(person.stage in {"adult", "elder"} for person in cast.values()):
            return True
        if not young and _ADULT_NOUN_RE.search(part):
            return True
        for noun in _CHILD_WORD_RE.findall(part.lower()):
            if young and "boy" in noun and all(gender == "female" for gender in young):
                return True
            if young and "girl" in noun and all(gender == "male" for gender in young):
                return True
    return False


def _shot_action(spec: PagePanelSpec | None) -> str:
    if spec is None:
        return ""
    if spec.shot_decision is not None and spec.shot_decision.action:
        return spec.shot_decision.action
    return spec.action or ""


def _action_findings(
    state: AgentState, spec: PagePanelSpec, review: PanelReview
) -> tuple[str, str]:
    """A missing action is unconfirmed. A different moment is a contradiction.

    Each reported action is judged on its own. Joining them would hide a
    sentence that is another moment's wording.
    """
    expected = _shot_action(spec).strip()
    if not expected:
        return "", ""
    parts = [
        part.strip()
        for part in (review.visible_action, *(person.action for person in review.visible_people))
        if part and part.strip()
    ]
    if not parts:
        return "", "unconfirmed visible action"
    decision = spec.shot_decision
    source = state.read_text() or state.source_text or ""
    beat = decision.source_beat if decision is not None else spec.source_beat
    caption = decision.caption if decision is not None else (spec.caption or "")
    if any(not depicts_moment(source, beat, caption, part) for part in parts):
        return "the visible action shows a different moment", ""
    return "", ""


def _observation_text(review: PanelReview) -> str:
    """What the review says it saw. Issue text is not an observation."""
    parts = [review.note, review.visible_action]
    for person in review.visible_people:
        parts.extend(
            part
            for part in (
                person.action,
                person.outfit,
                person.apparent_stage or "",
                "" if person.apparent_age is None else str(person.apparent_age),
            )
            if part
        )
    return "; ".join(parts)


_OBSERVED_GARMENT_RE = re.compile(
    r"衬衫|衣裳|衣服|裙子|罩裙|罩衫|校服|大衣|外套|礼服|背心|长袍|制服|罩衣"
)


def _observation_describes_garment(observation: str) -> bool:
    if _has_unnegated_match(_GARMENT_WORD, observation or ""):
        return True
    return bool(_OBSERVED_GARMENT_RE.search(observation or ""))


def _observation_matches_stage(observation: str, person: PanelPerson, peers=None) -> bool:
    """The observation names this person's stage or age, and not a different one.

    Saying nothing about the stage is not a match.
    """
    text = observation or ""
    stages = {item.lower() for item in re.findall(r"(?i)\b(child|teen|adult|elder)\b", text)}
    ages = [int(number) for number in re.findall(r"\b(\d{1,3})\b", text)]
    if person.stage and stages and person.stage not in stages:
        if not any(tween_stages_compatible(person, stage, peers) for stage in stages):
            return False
    if person.age is not None:
        other = [age for age in ages if 0 < age < 120 and age != person.age]
        if other and person.age not in ages:
            return False
    named_stage = bool(
        person.stage
        and (
            person.stage in stages
            or any(tween_stages_compatible(person, stage, peers) for stage in stages)
        )
    )
    named_age = person.age is not None and person.age in ages
    if person.stage or person.age is not None:
        return named_stage or named_age
    return True


def _observation_matches_outfit(observation: str, person: PanelPerson) -> bool:
    """The observation describes this outfit.

    Shared words are enough when the scripts match. A garment described in the
    other script is not rejected for having no shared words. A different
    garment in the same script does not match.
    """
    if not person.outfit:
        return False
    expected = _outfit_content_words(person.outfit)
    if not expected:
        return False
    if expected & _outfit_content_words(observation):
        return True
    if _outfit_semantically_matches(person.outfit, observation):
        return True
    if not _observation_describes_garment(observation):
        return False
    return _has_cjk(observation) != _has_cjk(person.outfit)


def _outfit_semantically_matches(stated: str, observed: str) -> bool:
    """True when observed garments satisfy the stated outfit without a category clash."""
    stated_blob = (stated or "").strip()
    observed_blob = (observed or "").strip()
    if not stated_blob or not observed_blob:
        return False
    if _BLATANT_MODERN_OUTFIT.search(observed_blob) and not _BLATANT_MODERN_OUTFIT.search(
        stated_blob
    ):
        return False
    stated_school = bool(_SCHOOL_UNIFORM_MARKERS.search(stated_blob))
    observed_school = bool(_SCHOOL_UNIFORM_MARKERS.search(observed_blob))
    if stated_school and observed_school:
        return True
    expected = _outfit_content_words(stated_blob)
    visible = _outfit_content_words(observed_blob)
    if expected and visible and expected & visible:
        stated_garments = _specific_garments(stated_blob)
        observed_garments = _specific_garments(observed_blob)
        if not stated_garments or not observed_garments or (stated_garments & observed_garments):
            return True
        if stated_school or observed_school:
            return bool(stated_garments & observed_garments) or (stated_school and observed_school)
    return False


def _drop_matched_outfit_complaints(
    issues: list[str],
    report,
    inspection,
    stated: str,
    observed: str,
) -> None:
    """Drop a pedantic outfit contradiction when the observed garments match."""
    if not _outfit_semantically_matches(stated, observed):
        return
    issues[:] = [issue for issue in issues if "visible outfit contradicts" not in issue.casefold()]
    if report.note and "visible outfit contradicts" in report.note.casefold():
        report.note = ""
    report.issues = [
        issue for issue in report.issues if "visible outfit contradicts" not in issue.casefold()
    ]
    inspection.defects = [
        defect
        for defect in inspection.defects
        if "visible outfit contradicts" not in (defect or "").casefold()
    ]


def _period_jacket_matches_sport_rewrite(stated: str, observed: str) -> bool:
    """A tailored tweed/wool or period suit jacket matches the rewritten sport lock."""
    stated_blob = (stated or "").casefold()
    observed_blob = (observed or "").casefold()
    if "tweed" not in stated_blob and "sport" not in stated_blob:
        return False
    if re.search(r"(?i)\b(?:hoodie|sneaker|tracksuit|sportswear)\b", observed_blob):
        return False
    return bool(
        PERIOD_SPORT_JACKET_RE.search(observed or "")
        or re.search(
            r"(?i)\b(?:suit jacket|tweed|wool jacket|tailored jacket|period jacket|"
            r"dark coat|wool coat|suit coat|formal jacket)\b",
            observed_blob,
        )
    )


def _observation_shows_other_garment(observation: str, person: PanelPerson) -> bool:
    """A same-script garment in the observation that is not the stored one."""
    if not person.outfit:
        return False
    expected = _outfit_content_words(person.outfit)
    if _has_cjk(observation) != _has_cjk(person.outfit):
        return False
    for clause in re.split(r"[.;。；\n]", observation or ""):
        if not clause.strip() or not _observation_describes_garment(clause):
            continue
        visible = _outfit_content_words(clause)
        if visible and expected and not (visible & expected):
            return True
    return False


_CLOTHING_ISSUE_RE = re.compile(
    r"(?i)clothing contradicts the clothing|visible clothing contradicts"
)


def _drop_false_clothing_issues(
    review: PanelReview, observation: str, cast: dict[str, PanelPerson]
) -> None:
    """An issue that calls the clothing wrong does not outrank the observation.

    The issue is dropped only when the observation already describes the stored
    clothing and stage, and the observation itself does not show another garment.
    A readable-text defect is not this issue.
    """
    dressed = [person for person in cast.values() if person.outfit]
    if not dressed:
        return
    if any(_observation_shows_other_garment(observation, person) for person in dressed):
        return
    if not all(
        _observation_matches_outfit(observation, person)
        and _observation_matches_stage(
            observation,
            person,
            [other for other in cast.values() if other is not person],
        )
        for person in dressed
    ):
        return
    review.issues = [issue for issue in review.issues if not _CLOTHING_ISSUE_RE.search(issue or "")]


def _outfit_gaps(review: PanelReview, cast: dict[str, PanelPerson], action: str) -> list[str]:
    """Clothing the shot states, and the picture can show, has to be observed."""
    if not _stage_visible(action):
        return []
    blob = _observation_text(review)
    seen = _outfit_content_words(blob)
    gaps = []
    for name, person in cast.items():
        if not person.outfit or person.focus:
            continue
        if _observation_matches_outfit(blob, person):
            continue
        expected = _outfit_content_words(person.outfit)
        if expected and not (expected & seen):
            gaps.append(f"unconfirmed visible outfit: {name}")
    return gaps


def _enforce_locked_verdicts(
    review: PanelReview,
    state: AgentState,
    spec: PagePanelSpec | None,
    prompt: str = "",
) -> PanelReview:
    """Legacy preview checks; these cannot accept a production shot.

    The review model's keep or redraw flag is not this decision. A missing
    person, stage, outfit, or action is not confirmation.
    """
    if spec and spec.shot_decision and spec.shot_decision.grounded:
        raise ValueError("a grounded shot requires image inspection")
    forced: list[str] = []
    cast = _resolve_cast(state, spec) if spec else {}
    observation = _observation_text(review)
    if cast:
        _drop_false_clothing_issues(review, observation, cast)
    review_text = "; ".join([review.note, review.visible_action, *review.issues])
    drawn = _shot_action(spec)
    aliases = {}
    for name in cast:
        row = bible_row(state, name)
        for alias in row.aliases if row else []:
            aliases[alias.casefold()] = name
        aliases[name.casefold()] = name
        label = cast[name].label or name
        aliases[label.casefold()] = name
    missing = []
    if spec:
        observations = "; ".join(
            [review.note, review.visible_action, *(item.action for item in review.visible_people)]
        )
        others = [name for name, _role in _person_texts(state) if name.casefold() not in aliases]
        contradictions, missing = subject_issues(
            observations, review.visible_people, cast, aliases, drawn, others
        )
        forced.extend(contradictions)
    if review.gender_consistent is False and any(
        person.gender in {"male", "female"} for person in cast.values()
    ):
        forced.append("the visible gender contradicts the locked gender")
    if review.age_consistent is False and any(person.age is not None for person in cast.values()):
        forced.append(
            "the visible age contradicts the age stated for this panel "
            "(present-day age when the panel is present)"
        )
    forced.extend(prompt_conflicts(prompt, cast))
    for visible in observed_people(review_text, cast):
        row = bible_row(state, visible.name) if visible.name else None
        key = normalize_name(row.name if row else visible.name.split("@")[0])
        name = next((item for item in cast if normalize_name(item) == key), None)
        if name is None and len(cast) == 1:
            name = next(iter(cast))
        if name is None:
            continue
        peers = [other for other_name, other in cast.items() if other_name != name]
        conflict = appearance_conflict(
            cast[name], visible, faceless=faceless_detail(drawn), peers=peers, action=drawn
        )
        if conflict:
            forced.append(f"{name}: visible {conflict} contradicts the resolved {conflict}")
            if conflict == "age":
                review.age_consistent = False
            else:
                review.stage_consistent = False
    if _has_unnegated_match(_AGE_STAGE_DEFECT, review_text):
        forced.append("the review reports a wrong age or stage")
    if review.stage_consistent is False:
        forced.append("a named person is drawn at the wrong stage for this panel: child/teen stage")
    observation_agrees = bool(cast) and all(
        (not person.outfit or _observation_matches_outfit(observation, person))
        and _observation_matches_stage(
            observation,
            person,
            [other for other in cast.values() if other is not person],
        )
        and not _observation_shows_other_garment(observation, person)
        for person in cast.values()
    )
    if review.appearance_consistent is False and not observation_agrees:
        forced.append("the visible appearance contradicts the appearance stated for this time")
    if spec is not None and cast:
        forbidden_outfits = _with_ungrounded_clothing(
            state, spec, cast, _forbidden_outfit_phrases(state, cast, spec)
        )
        for phrase in forbidden_outfits:
            if _has_unnegated_match(re.compile(re.escape(phrase), re.I), review_text):
                forced.append("visible clothing belongs to another time")
                break
        hands_crop = _hands_only_panel(spec, drawn, review.visible_action)
        for name, person in cast.items():
            if hands_crop:
                continue
            if _period_underlayer_matches(person.outfit, observation):
                continue
            if _visible_outfit_contradicts(observation, person, forbidden_outfits):
                forced.append(
                    f"{name}: visible clothing contradicts the clothing decided for this time"
                )
    for name, person in cast.items():
        if person.stage not in YOUNG or LATER_FACE.search(person.face):
            continue
        if any(
            _has_unnegated_match(LATER_FACE, clause)
            and (
                len(cast) == 1
                or name.casefold() in clause.casefold()
                or _CHILD_WORD_RE.search(clause)
            )
            for clause in re.split(r"[.,;。，；\n]|\band\b", review_text)
        ):
            forced.append("a child/teen stage is drawn with a later-life face")
            review.stage_consistent = False
    if spec and _unexpected_child(review_text, cast, spec.staged_roles):
        forced.append("a named adult is drawn at a child/teen stage")
        review.stage_consistent = False
    if review.missing_named is True:
        forced.append("a named character in the panel spec is missing or replaced")
    if spec is not None:
        note_lower = review_text.casefold()
        missing_named = []
        for name in cast:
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
    if spec is not None:
        planned = len(cast) + len(spec.staged_roles)
        if len(review.visible_people) > planned or has_excess_people(review_text, planned, cast):
            review.extra_person = True
        source = state.read_text() or state.source_text
        required = {line for line in _lettering_texts(spec) if line in source}
        stationery = _stationery_panel(spec, prompt)
        readable_kept = _drop_clock_face_numerals(
            _readable_strings(review.readable_text),
            review.note,
            review.visible_action,
        )
        decorative_only = (
            stationery
            and not readable_kept
            and not _LEGIBLE_STATIONERY_TEXT_RE.search(review_text)
            and not _BLOCKING_READABLE_RE.search(review_text)
        )
        if not decorative_only and has_unplanned_text(review_text, readable_kept, required):
            forced.append("the artwork includes readable text not required by this panel's source")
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
        and not _prompt_requests_decorative_cursive_lines(spec, prompt)
        and not _stationery_panel(spec, prompt)
    ):
        forced.append("the Chinese letter is drawn with Latin cursive handwriting")
        review.latin_handwriting = True
    if spec is not None and _stated_hair_color(state, spec):
        hair_text = [*review.issues, review.note]
        if any(_is_hair_complaint(text) for text in hair_text):
            forced.append("visible hair contradicts the hair stated for this person")
    unconfirmed: list[str] = []
    if missing:
        unconfirmed.append("unconfirmed visible identity or stage: " + ", ".join(missing))
    if spec is not None:
        contradiction, gap = _action_findings(state, spec, review)
        if contradiction:
            forced.append(contradiction)
        elif gap:
            unconfirmed.append(gap)
        if not _hands_only_panel(spec, drawn, review.visible_action):
            unconfirmed.extend(_outfit_gaps(review, cast, drawn))
    review._needs_inventory = bool(
        unconfirmed and not forced and review.consistent and not review.redraw
    )
    forced.extend(unconfirmed)
    if not forced:
        review.consistent = True
        review.redraw = False
        return review
    review.consistent = False
    review.redraw = True
    existing = {issue.casefold() for issue in review.issues}
    for issue in forced:
        if issue.casefold() not in existing:
            review.issues.append(issue)
    # A keep sentence is not confirmation. The note must not still say the
    # picture was accepted once the observation is missing or contradicts.
    if _acceptance_note(review.note):
        review.note = "; ".join(review.issues) or "the observation does not confirm the shot"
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


def _acceptance_note(note: str) -> bool:
    """True when the note claims the picture may be kept and names no defect."""
    text = (note or "").strip()
    if not text or _REAL_DEFECT_RE.search(text):
        return False
    if _NON_DEFECT_RE.search(text):
        return True
    return bool(re.search(r"(?i)\bno redraw\b|无需重绘|不需要重绘|不用重绘", text))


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


def _named_ages(state: AgentState) -> dict[str, int]:
    names = {card.name: [card.name, *card.aliases] for card in state.characters}
    names.update({row.name: [row.name, *row.aliases] for row in state.bible.values()})
    return named_ages(state.read_text() or state.source_text, names)


def _source_age(
    state: AgentState,
    name: str,
    row: BibleCharacter | None,
    character: CharacterAsset | None,
    ages: dict[str, int],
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
    function = (
        (row.narrative_function if row is not None else "")
        or infer_narrative_function(name=identity_name, role=role)
    ).strip()
    if identity_name in ages:
        found = ages[identity_name]
        if function in _NON_LEAD_AGE_FUNCTIONS and found == 41:
            return None
        return found
    alias_blob = " ".join(row.aliases) if row is not None else ""
    if function in _NON_LEAD_AGE_FUNCTIONS:
        role_for_age = role
        pronoun_fallback = False
    else:
        role_for_age = " ".join(part for part in (role, alias_blob) if part.strip())
        literary = sum(
            1 for card in state.characters if _is_literary_identity(card.name, card.role)
        )
        pronoun_fallback = literary <= 1
    age = stated_present_age(
        state.read_text() or state.source_text,
        name=identity_name,
        role=role_for_age,
        pronoun_fallback=pronoun_fallback,
    )
    if function in _NON_LEAD_AGE_FUNCTIONS and age == 41:
        return None
    return None if age in ages.values() else age


async def _review_image(
    chat,
    state: AgentState,
    art: PanelArt,
    *,
    require_inventory: bool = False,
    image: str = "",
    reserve: int = 0,
) -> PanelReview:
    found = _find_spec(state, art.panel_id)
    spec = found[1] if found else None
    shot = ensure_shot(state, spec) if spec else None
    if spec is not None:
        _sync_shot_framing(state, spec)
        shot = spec.shot_decision or shot
    if shot and shot.grounded:
        shot = camera_view(shot)
    cast = shot.people if shot else {}
    if shot and shot.grounded:
        drawn_action, drawn_setting, blank = _drawn_surface(spec, shot)
        if spec is not None and not _cigar_belongs(spec):
            drawn_action = _strip_unplanned_cigar(drawn_action, "")
        if blank:
            drawn_action = _blank_paper_review_text(drawn_action)
            drawn_setting = _blank_paper_review_text(drawn_setting)
        camera_shot = shot.model_copy(update={"action": drawn_action, "setting": drawn_setting})
        action, setting, source_beat = (
            _camera_action(spec, camera_shot),
            drawn_setting,
            _blank_paper_review_text(shot.source_beat) if blank else shot.source_beat,
        )
        draw_prompt = "Use the stated shot, not any earlier draw prompt."
        if blank:
            draw_prompt += (
                " Keep every surface free of readable marks."
                " Blank unmarked paper is the intended visual state."
                " Do not reject for missing handwriting or text on the paper."
            )
    else:
        action = _without_style_bans(_art_only(shot.action if shot else ""), state.style_guide)
        setting = _without_style_bans(
            _art_only(spec.setting_ref if spec else ""), state.style_guide
        )
        source_beat = _without_style_bans(spec.source_beat if spec else "", state.style_guide)
        draw_prompt = art.prompt
    empty_cast = not cast
    action = _scenery_safe_scene_text(action, empty_cast=empty_cast)
    setting = _scenery_safe_scene_text(setting, empty_cast=empty_cast)
    if empty_cast:
        source_beat = _scenery_safe_scene_text(source_beat, empty_cast=True)
    appearance_lines = []
    for name, person in cast.items():
        reviewed = _review_appearance_line(state, name, person, shot)
        appearance_lines.append(f"- {person.label or name}: {reviewed}")
    appearance = "\n".join(appearance_lines) or "- (no named character in the panel spec)"
    script = source_lettering_script(state.read_text() or state.source_text)
    characters_line = ", ".join(person.label or name for name, person in cast.items()) or "(none)"
    if spec and spec.staged_roles:
        characters_line += "; the action also stages: " + ", ".join(spec.staged_roles)
    elif (
        shot
        and shot.grounded
        and (staged_figure_count(action) or (not cast and body_part_visible(action)))
    ):
        characters_line += "; include every body part or unnamed figure the action stages"
    extras = action_background_extras(
        action,
        setting,
        _scenery_safe_scene_text(shot.action, empty_cast=empty_cast) if shot else "",
        spec.action if spec is not None else "",
    )
    supporting = _cast_filtered_supporting_figures(
        shot,
        action,
        setting,
        _scenery_safe_scene_text(shot.action, empty_cast=empty_cast) if shot else "",
        spec.action if spec is not None else "",
    )
    if extras:
        characters_line += (
            f"; distant unnamed background {extras} described by the action are allowed"
        )
        characters_line += (
            "; unnamed background workers, movers, passersby, servants, or crowd "
            "staged by the action are authorized and are not extra cast"
        )
    if supporting:
        characters_line += (
            "; unnamed supporting figures described in the action may appear: " + supporting
        )
        characters_line += (
            "; classmates, students, companions, guests, and other action-named "
            "supporting figures are authorized even when foreground or focal"
        )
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
                        "Source beat (context only; required props are those "
                        f"in Action and Setting): {source_beat}\n"
                        f"Setting: {setting or '(none)'}\n"
                        f"Characters: {characters_line}\n"
                        f"Source script: {script}\n"
                        f"Stated appearance:\n{appearance}\n"
                        f"Draw prompt: {draw_prompt}"
                        + (
                            "\nBlank unmarked paper is the intended visual state. "
                            "Do not reject for missing handwriting or text on the paper. "
                            "Reject readable or garbled text on the paper or background."
                            if spec is not None and shot and shot.grounded and blank
                            else ""
                        )
                    ),
                },
                {"type": "image_url", "image_url": {"url": image or _png_data_url(Path(art.path))}},
            ],
        },
    ]
    if require_inventory:
        messages[0]["content"] += (
            "\nThe previous review did not confirm every visible subject. Inventory each person "
            "in visible_people with their name, apparent_stage and apparent_age. If a person "
            "cannot be confirmed, report that explicitly and request a redraw."
        )
    return await review_call(
        chat,
        state,
        messages,
        REVIEW_TOOL,
        REVIEW_CHOICE,
        PanelReview,
        reserve=reserve + (1 if shot and shot.grounded else 0),
    )


def _sync_shot_framing(state: AgentState, spec: PagePanelSpec, note: str = "") -> None:
    """Keep spec.shot, the grounded camera prefix and the crop cues in agreement."""
    shot = spec.shot_decision
    normalized = ", ".join(_camera_tokens(spec.shot))
    tokens = _camera_tokens(spec.shot)
    prefix_tokens, body = _camera_prefix_tokens(shot.action if shot else "")
    changed = False
    if normalized and normalized != (spec.shot or "").strip():
        spec.shot = normalized
        changed = True
    full = _full_posture_action(spec)
    multi = _multi_person_full_action(spec)
    wider = bool(_WIDER_REDRAW.search(note or ""))
    if _explicit_extreme_close_action(spec):
        angle = [token for token in tokens if token in _CAMERA_ANGLES]
        desired = ", ".join(["extreme_close", *angle])
        if spec.shot != desired:
            spec.shot = desired
            changed = True
        tokens = _camera_tokens(spec.shot)
    elif "extreme_close" in tokens and (multi or full or wider):
        replacement = "medium" if multi else "close"
        spec.shot = ",".join(replacement if token == "extreme_close" else token for token in tokens)
        tokens = _camera_tokens(spec.shot)
        changed = True
    elif "extreme_close" in prefix_tokens and (multi or full or wider) and not tokens:
        spec.shot = _promoted_shot_token(spec)
        tokens = _camera_tokens(spec.shot)
        changed = True
    elif "close" in tokens and full and _wide_room_furniture_action(spec):
        spec.shot = ",".join("medium" if token == "close" else token for token in tokens)
        tokens = _camera_tokens(spec.shot)
        changed = True
    if full and spec.role == "detail":
        spec.role = "action"
        changed = True
    if shot is not None and prefix_tokens:
        desired = _effective_camera_tokens(spec) or tokens or prefix_tokens
        if prefix_tokens != desired:
            shot.action = "; ".join(filter(None, [", ".join(desired), body]))
            changed = True
    if changed and shot is not None:
        shot.inputs = grounding.fingerprint(state, spec, shot)


def _align_panel_framing(state: AgentState, spec: PagePanelSpec, note: str = "") -> None:
    """Keep extreme_close off multi-person action, and honor a wider redraw crop."""
    _sync_shot_framing(state, spec, note)


_ENGLISH_SCENE_TOOL = to_tool_schema(
    EnglishVisualScene,
    "english_visual_scene",
    "Rewrite comic action and setting as concise English visual prose.",
)


def _usable_english_scene_text(text: str) -> bool:
    blob = _normalize_t2i_punctuation(text or "")
    return _english_visual_text(blob) and not _truncated_visual_clause(blob)


def _usable_english_action_text(text: str) -> bool:
    return _usable_english_scene_text(text) and not _collapsed_action_prose(text)


def _lossy_cjk_visual(text: str) -> bool:
    """True when local CJK phrase replacement still leaves untranslated CJK."""
    blob = _strip_stage_tags(text or "")
    if not blob or not _CJK_RUN.search(blob):
        return False
    translated = blob
    for source, english in _CJK_VISUAL_PHRASES:
        translated = translated.replace(source, f" {english} ")
    return bool(_CJK_RUN.search(translated))


async def _translate_cjk_for_prompt(
    chat, spec: PagePanelSpec, state: AgentState | None = None
) -> PagePanelSpec:
    """Ask the chat model to rewrite leftover CJK before T2I prompt assembly."""
    shot = spec.shot_decision
    action = (shot.action if shot and shot.grounded else spec.action) or ""
    setting = (shot.setting if shot and shot.grounded else spec.setting_ref) or ""
    planned_action = spec.action or ""
    if (
        shot is not None
        and shot.people
        and (_CJK_RUN.search(action) or _CJK_RUN.search(setting) or _CJK_RUN.search(planned_action))
    ):
        _tags, neutral = drawing_references(state, camera_view(shot))
        if _CJK_RUN.search(action):
            action = neutral(action)
        if _CJK_RUN.search(setting):
            setting = neutral(setting)
        if _CJK_RUN.search(planned_action):
            planned_action = neutral(planned_action)
    action = _strip_speech_bubble_clauses(action) or action
    planned_action = _strip_speech_bubble_clauses(planned_action) or planned_action
    if _CJK_RUN.search(action):
        action = _one_scene_action(action)
    if _CJK_RUN.search(planned_action):
        planned_action = _one_scene_action(planned_action)
    input_person_tags = list(dict.fromkeys(re.findall(r"\bperson [A-Z]\b", action)))
    local_action = _drawable_scene_text(action, planned_action)
    if local_action and planned_action:
        if (
            (_collapsed_action_prose(local_action) and not _collapsed_action_prose(planned_action))
            or _fragment_of_planned_action(local_action, planned_action)
            or grounding.keep_planned_visible_action(planned_action, local_action)
        ):
            local_action = planned_action
    canonical_setting = resolve_canonical_setting(spec, shot)
    local_setting = _drawable_scene_text(
        setting, canonical_setting or spec.setting_ref, setting=True
    )
    planned_clean_english = bool(
        planned_action
        and not _CJK_RUN.search(planned_action)
        and _usable_english_action_text(planned_action)
    )
    setting_fallback = canonical_setting or spec.setting_ref
    setting_ref_clean_english = bool(
        setting_fallback
        and not _CJK_RUN.search(setting_fallback)
        and _usable_english_scene_text(setting_fallback)
    )
    action_ready = (not action) or (
        _usable_english_action_text(local_action)
        and not (_CJK_RUN.search(action) and not local_action)
        and not (_lossy_cjk_visual(action) and not planned_clean_english)
    )
    setting_ready = (not setting) or (
        _usable_english_scene_text(local_setting)
        and not (_CJK_RUN.search(setting) and not local_setting)
        and not (_lossy_cjk_visual(setting) and not setting_ref_clean_english)
    )
    needs_model = not (action_ready and setting_ready)
    drawn = spec.model_copy(deep=True)
    if local_action:
        if drawn.shot_decision is not None and _CJK_RUN.search(drawn.shot_decision.action or ""):
            drawn.shot_decision.action = local_action
        if _CJK_RUN.search(drawn.action or ""):
            drawn.action = local_action
    if local_setting:
        if drawn.shot_decision is not None:
            drawn.shot_decision.setting = local_setting
        drawn.setting_ref = local_setting
    if state is not None and drawn.shot_decision is not None and drawn.shot_decision.grounded:
        drawn.shot_decision.inputs = grounding.fingerprint(state, drawn, drawn.shot_decision)
    if not needs_model or chat is None:
        return drawn

    async def _ask(instruction: str) -> dict:
        return await chat.chat_function_call(
            [
                {"role": "system", "content": instruction},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "action": action,
                            "setting": setting,
                            "english_action": planned_action,
                            "english_setting": setting_fallback,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            [_ENGLISH_SCENE_TOOL],
            {"type": "function", "function": {"name": "english_visual_scene"}},
        )

    try:
        payload = await _ask(
            "Rewrite the comic action and setting as concise English "
            "visual-action prose. Never copy dialogue, never leave "
            "Chinese characters, never return punctuation-only text."
        )
    except Exception:  # noqa: BLE001 — prompt assembly still has a local fallback
        return spec
    english_action = _normalize_t2i_punctuation(coerce_str((payload or {}).get("action")).strip())
    english_setting = _normalize_t2i_punctuation(coerce_str((payload or {}).get("setting")).strip())
    if not _usable_english_action_text(english_action) or (
        setting and not _usable_english_scene_text(english_setting)
    ):
        try:
            payload = await _ask(
                "Translate completely into concise English visual description "
                "with zero Chinese characters"
            )
            retry_action = _normalize_t2i_punctuation(
                coerce_str((payload or {}).get("action")).strip()
            )
            retry_setting = _normalize_t2i_punctuation(
                coerce_str((payload or {}).get("setting")).strip()
            )
            if _usable_english_action_text(retry_action):
                english_action = retry_action
            if _usable_english_scene_text(retry_setting):
                english_setting = retry_setting
        except Exception:  # noqa: BLE001 — keep the first rewrite or local fallback
            pass
    english_action = _one_scene_action(english_action)
    if input_person_tags and english_action:
        out_tags = list(dict.fromkeys(re.findall(r"\bperson [A-Z]\b", english_action)))
        if out_tags and len(out_tags) == len(input_person_tags) and out_tags != input_person_tags:
            remap = dict(zip(out_tags, input_person_tags, strict=True))
            english_action = re.sub(
                r"\b(?:" + "|".join(re.escape(k) for k in remap) + r")\b",
                lambda m: remap[m.group(0)],
                english_action,
            )
    drawn = spec.model_copy(deep=True)
    if _usable_english_action_text(english_action):
        if drawn.shot_decision is not None:
            drawn.shot_decision.action = english_action
        drawn.action = english_action
    elif (
        local_action
        and _english_visual_text(local_action)
        and not _collapsed_action_prose(local_action)
    ):
        if drawn.shot_decision is not None:
            drawn.shot_decision.action = local_action
        drawn.action = local_action
    if _usable_english_scene_text(english_setting):
        english_setting = _strip_injected_hold_from_setting(english_setting)
        if drawn.shot_decision is not None:
            drawn.shot_decision.setting = english_setting
        drawn.setting_ref = english_setting
    elif local_setting and _english_visual_text(local_setting):
        if drawn.shot_decision is not None:
            drawn.shot_decision.setting = local_setting
        drawn.setting_ref = local_setting
    if state is not None and drawn.shot_decision is not None and drawn.shot_decision.grounded:
        drawn.shot_decision.inputs = grounding.fingerprint(state, drawn, drawn.shot_decision)
    return drawn


async def _draw(
    state: AgentState, image, spec: PagePanelSpec, art: PanelArt, note: str, chat=None
) -> str:
    if state.remaining_images() <= 0:
        return "image budget is spent; export the panels already drawn, or finish"
    ensure_shot(state, spec)
    _align_panel_framing(state, spec, note)
    prompt_spec = spec
    remaining = state.remaining_chats()
    if chat is not None and (remaining is None or remaining > 0):
        prompt_spec = await _translate_cjk_for_prompt(chat, spec, state=state)
    prompt = panel_prompt(state, prompt_spec, note)
    if (
        prompt_spec is not spec
        and prompt_spec.shot_decision is not None
        and spec.shot_decision is not None
        and spec.shot_decision.people
        and set(prompt_spec.shot_decision.people) > set(spec.shot_decision.people)
    ):
        allowed = set(spec.shot_decision.people)
        prompt_spec.shot_decision.people = {
            k: v.model_copy(deep=True)
            for k, v in prompt_spec.shot_decision.people.items()
            if k in allowed
        }
        prompt_spec.resolved_cast = {
            k: v.model_copy(deep=True) for k, v in prompt_spec.shot_decision.people.items()
        }
        prompt_spec.characters = [
            raw for raw in prompt_spec.characters if (raw or "").split("@", 1)[0].strip() in allowed
        ]
        prompt_spec.shot_decision.inputs = grounding.fingerprint(
            state, prompt_spec, prompt_spec.shot_decision
        )
        prompt = panel_prompt(state, prompt_spec, note)
    if (
        prompt_spec is not spec
        and prompt_spec.shot_decision is not None
        and spec.shot_decision is not None
        and prompt_spec.shot_decision.people
        and set(prompt_spec.shot_decision.people) < set(spec.shot_decision.people)
    ):
        kept = set(prompt_spec.shot_decision.people)
        spec.shot_decision.people = {
            k: v.model_copy(deep=True) for k, v in spec.shot_decision.people.items() if k in kept
        }
        spec.characters = [
            raw for raw in spec.characters if (raw or "").split("@", 1)[0].strip() in kept
        ]
        spec.resolved_cast = {
            k: v.model_copy(deep=True) for k, v in spec.shot_decision.people.items()
        }
        if spec.shot_decision.binding is not None:
            spec.shot_decision.binding.subjects = [
                subj for subj in spec.shot_decision.binding.subjects if subj.name in kept
            ]
        spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    if (
        prompt_spec is not spec
        and prompt_spec.shot_decision is not None
        and spec.shot_decision is not None
        and "peering intently through" in (prompt_spec.shot_decision.action or "")
        and "peering intently through" not in (spec.shot_decision.action or "")
    ):
        spec.action = prompt_spec.action
        spec.characters = list(prompt_spec.characters)
        spec.resolved_cast = {
            k: v.model_copy(deep=True) for k, v in prompt_spec.shot_decision.people.items()
        }
        spec.shot_decision.action = prompt_spec.shot_decision.action
        spec.shot_decision.people = {
            k: v.model_copy(deep=True) for k, v in prompt_spec.shot_decision.people.items()
        }
        if prompt_spec.shot_decision.binding is not None:
            spec.shot_decision.binding = prompt_spec.shot_decision.binding.model_copy(deep=True)
        spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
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
        error = exc
        if isinstance(exc, HTTPError) and not isinstance(exc, ProviderHTTPError):
            if exc.response is not None:
                error = ProviderHTTPError(exc.response, getattr(image, "headers", None))
        try:
            image_failure(Path(state.out_dir), stage="render", key=spec.panel_id, error=error)
        except OSError:
            pass
        if provider_stop(error):
            raise error from None
        return f"render failed: {type(error).__name__}: {error}"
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
    art.review_visible_people = []
    art.review_visible_action = ""
    art.review_checks = {}
    art.reviewed_shot = ""
    art.review_failed = False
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
    text = chapter.text.strip()
    limit = _excerpt_limit(state)
    excerpt = text if limit is None else text[:limit]
    heading = f"{chapter.heading}: " if chapter.heading else ""
    return f"read chapter {index}. {heading}{excerpt}\n{_source_scope_note(state)}"


def _canonical_cast_name(state: AgentState, name: str) -> str:
    index = grounding._name_index(state)
    resolved = grounding._resolve_placeholder_identity(state, name, index)
    if resolved:
        mapped = grounding._canonical_name(resolved, index) or resolved
        return mapped
    mapped = grounding._canonical_name(name, index)
    if mapped:
        return mapped
    if is_placeholder_character_name(name):
        return ""
    return (name or "").split("@", 1)[0].strip() or name


def _merge_cast(state: AgentState, elements: StoryElements) -> None:
    by_name = {character.name: character for character in state.characters}
    for character in elements.characters:
        canonical = _canonical_cast_name(state, character.name)
        if not canonical:
            continue
        if canonical != character.name:
            character = character.model_copy(update={"name": canonical})
        by_name[character.name] = character
    state.characters = [
        character
        for character in by_name.values()
        if character.name and not is_placeholder_character_name(character.name)
    ]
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


def _established_cast_prompt(state: AgentState) -> str:
    if not state.bible:
        return ""
    lines = [
        "",
        "Established Visual Bible cast from earlier chapters. Reuse these exact "
        "canonical names for returning people. Do not invent a translated or "
        "descriptive duplicate of someone already listed. Keep the established "
        "era, era_forbidden_wardrobe, and style_guide.",
    ]
    for row in state.bible.values():
        aliases = ", ".join(alias for alias in row.aliases if alias and alias != row.name)
        detail = f"- {row.name}"
        if aliases:
            detail += f" (aliases: {aliases})"
        if row.role:
            detail += f"; role: {row.role}"
        lines.append(detail)
    if state.era:
        lines.append(f"Established era: {state.era}")
    if state.style_guide:
        lines.append(f"Established style_guide: {state.style_guide}")
    return "\n".join(lines)


async def _extract_cast(state: AgentState, chat) -> str:
    text = state.read_text()
    if not text.strip():
        return "read a chapter before extracting the cast"
    request = build_extract_request(text, model=getattr(chat, "model", "") or "")
    suffix = _established_cast_prompt(state)
    if suffix:
        request = request.with_user_suffix(suffix)
    elements = await extract_story_elements(text, chat=chat, request=request)
    _merge_cast(state, elements)
    _reuse_established_cast(state)
    _keep_established_book_locks(state)
    names = ", ".join(character.name for character in state.characters) or "none"
    pending = len(state.pending_alias_candidates())
    extra = f"; {pending} alias pair(s) need resolve_alias" if pending else ""
    return f"cast: {names}{extra}"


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
    _reuse_established_cast(state)
    rows: dict[str, BibleCharacter] = {}
    # Bible construction normally runs after read_chapter; the source fallback
    # keeps age locking useful for a checkpoint built from a preloaded state.
    ages = _named_ages(state)
    established = set(state.established_bible_names)
    for character in state.characters:
        if is_placeholder_character_name(character.name):
            continue
        l1 = character.l1_prompt.strip()
        gender = infer_gender(
            name=character.name,
            role=character.role,
            face_lock=l1,
            aliases=[*character.aliases, *aliases.get(character.name, [])],
        )
        function = infer_narrative_function(name=character.name, role=character.role)
        face = normalize_face_lock(l1) or l1
        face = _strip_style_from_face(face, state.style_guide)
        # A numeric age stated in the present scene outranks a younger memory
        # or an extracted "early 20s" card.
        present_age = _source_age(
            state, character.name, state.bible.get(character.name), character, ages
        )
        locked_age = _age_from_text(face)
        if locked_age is not None and locked_age != present_age:
            face = strip_age_expressions(face)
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
            outfit_lock=deterministic_outfit_lock(
                character.name,
                gender,
                era=state.era,
                style_guide=state.style_guide,
                forbidden=state.era_forbidden_wardrobe,
                role=character.role,
                narrative_function=function,
            ),
            role=character.role,
            gender=gender,
            narrative_function=function,
            aliases=list(aliases.get(character.name, [])),
            source=source,
        )
        previous = state.bible.get(character.name) or _matching_bible_character(
            state.bible,
            character.name,
            role=character.role,
            gender=gender,
            narrative_function=function,
        )
        if previous is not None:
            previous_age = _age_from_text(previous.face_lock)
            established_row = previous.name in established or character.name in established
            if established_row and not _is_placeholder_lock(previous.face_lock):
                # A later chapter must keep the book's locked face, including
                # the established present age, rather than a flashback card.
                row.face_lock = previous.face_lock
            elif present_age is None:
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
            if previous.role.strip() and (
                established_row
                or (
                    _letter_writer_identity(previous.role, previous.narrative_function)
                    and _letter_recipient_identity(character.role, function)
                )
            ):
                row.role = previous.role
                if previous.narrative_function:
                    row.narrative_function = previous.narrative_function
            row.hair_lock = previous.hair_lock
            if present_age is not None:
                row.hair_lock = strip_age_phrases(row.hair_lock)
            if previous.narrative_function in _NARRATIVE_FUNCTIONS and row.narrative_function in {
                "extra",
                "protagonist",
            }:
                row.narrative_function = previous.narrative_function
            if previous.identity_line.strip():
                row.identity_line = previous.identity_line
            if (
                previous.role.strip()
                and not _CJK_RUN.search(previous.role)
                and _CJK_RUN.search(row.role or "")
            ):
                row.role = previous.role
            if previous.narrative_function == "child" and row.narrative_function in {
                "",
                "extra",
                "protagonist",
            }:
                row.narrative_function = "child"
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
            row.stage_evidence = previous.stage_evidence
            if present_age is not None:
                for stage_key in ("default", "adult", "elder"):
                    if stage_key not in row.stage_hair:
                        continue
                    cleaned_hair = strip_age_phrases(row.stage_hair[stage_key])
                    if cleaned_hair.strip():
                        row.stage_hair[stage_key] = cleaned_hair
                    else:
                        row.stage_hair.pop(stage_key, None)
            row.aliases = list(dict.fromkeys([*previous.aliases, *row.aliases, previous.name]))
            inferred_gender = infer_gender(
                name=row.name,
                role=row.role,
                face_lock=row.face_lock,
                aliases=row.aliases,
            )
            if inferred_gender == "male":
                row.gender = "male"
            elif previous.name != character.name:
                if previous.gender in {"male", "female"}:
                    row.gender = previous.gender
                if not _is_placeholder_lock(previous.face_lock):
                    row.face_lock = previous.face_lock
                if not _is_placeholder_lock(previous.hair_lock):
                    row.hair_lock = previous.hair_lock
                if not _is_placeholder_lock(previous.outfit_lock):
                    row.outfit_lock = previous.outfit_lock
        row.face_lock = sanitize_face_lock_age(
            row.face_lock,
            name=row.name,
            role=row.role,
            narrative_function=row.narrative_function,
        )
        if not row.identity_line.strip():
            row.identity_line = format_identity_line(
                row.name,
                CharacterCanon(
                    canonical_name=row.name,
                    face_lock=row.face_lock,
                    role=row.role,
                    gender=row.gender,
                    narrative_function=row.narrative_function,
                ),
            )
        # If the source states no hair for this stage, leave it unstated.
        rows[character.name] = row
    for name, previous in state.bible.items():
        if name in rows or is_placeholder_character_name(name):
            continue
        if (
            name in established
            or _established_lead_row(previous)
            or (previous.narrative_function or "").strip() == "child"
            or grounding._row_is_young(state, name)
        ):
            kept = previous.model_copy(deep=True)
            if not kept.identity_line.strip():
                kept.identity_line = format_identity_line(
                    kept.name,
                    CharacterCanon(
                        canonical_name=kept.name,
                        face_lock=kept.face_lock,
                        role=kept.role,
                        gender=kept.gender,
                        narrative_function=kept.narrative_function,
                    ),
                )
            rows[name] = kept
    state.bible = rows
    _stamp_lead_aliases(state)
    _sanitize_bible_looks(state)
    _assign_distinct_outfit_fallbacks(state)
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


def _stage_key(stage) -> str:
    return f"{stage.stage}@{stage.timeline}" if stage.timeline else stage.stage


def _canon_matches_row(canon, row: BibleCharacter) -> bool:
    """False when a reconciled canon is a different person from this bible row."""
    return identities_compatible(
        gender_a=row.gender
        if row.gender in {"male", "female"}
        else infer_gender(name=row.name, role=row.role, face_lock=row.face_lock),
        gender_b=canon.gender
        if canon.gender in {"male", "female"}
        else infer_gender(name=canon.canonical_name, role=canon.role, face_lock=canon.face_lock),
        function_a=row.narrative_function or infer_narrative_function(name=row.name, role=row.role),
        function_b=canon.narrative_function
        or infer_narrative_function(name=canon.canonical_name, role=canon.role),
        role_a=row.role,
        role_b=canon.role,
        name_a=row.name,
        name_b=canon.canonical_name,
        face_a=row.face_lock,
        face_b=canon.face_lock,
    )


def _compatible_recon_row(state: AgentState, canon) -> BibleCharacter | None:
    """Find a bible row that can legally receive this reconciled canon."""
    names = [canon.canonical_name, *list(canon.aliases or ())]
    for candidate in names:
        row = bible_row(state, candidate) if candidate else None
        if row is not None and _canon_matches_row(canon, row):
            return row
    match = _matching_bible_character(
        state.bible,
        canon.canonical_name,
        list(canon.aliases or ()),
        role=canon.role,
        narrative_function=canon.narrative_function,
        gender=canon.gender,
    )
    if match is not None and _canon_matches_row(canon, match):
        return match
    return None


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
            if is_placeholder_character_name(name):
                mapped = _canonical_cast_name(state, name)
                if not mapped:
                    continue
                name = mapped
                row = bible_row(state, name)
            if row is None:
                row = BibleCharacter(
                    name=name,
                    face_lock=canon.face_lock,
                    role=canon.role,
                    gender=canon.gender,
                    narrative_function=canon.narrative_function,
                    aliases=list(canon.aliases),
                    source="reconcile",
                )
                row.identity_line = format_identity_line(
                    name,
                    CharacterCanon(
                        canonical_name=name,
                        face_lock=canon.face_lock,
                        role=canon.role,
                        gender=canon.gender,
                        narrative_function=canon.narrative_function,
                    ),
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
        if not _canon_matches_row(canon, row):
            row = _compatible_recon_row(state, canon)
            if row is None and name:
                if is_placeholder_character_name(name):
                    mapped = _canonical_cast_name(state, name)
                    if not mapped:
                        continue
                    name = mapped
                    row = bible_row(state, name)
                if row is None:
                    existing = state.bible.get(name)
                    if existing is not None:
                        row = existing
                    else:
                        row = BibleCharacter(
                            name=name,
                            face_lock=canon.face_lock,
                            role=canon.role if not _CJK_RUN.search(canon.role or "") else "",
                            gender=canon.gender,
                            narrative_function=canon.narrative_function,
                            aliases=list(canon.aliases),
                            source="reconcile",
                        )
                        row.identity_line = format_identity_line(
                            name,
                            CharacterCanon(
                                canonical_name=name,
                                face_lock=canon.face_lock,
                                role=row.role,
                                gender=canon.gender,
                                narrative_function=canon.narrative_function,
                            ),
                        )
                        state.bible[name] = row
                        if not any(
                            character.name.casefold() == name.casefold()
                            for character in state.characters
                        ):
                            state.characters.append(
                                CharacterAsset(
                                    name=name, role=canon.role, l1_prompt=canon.face_lock
                                )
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
        if not row.role.strip() and canon.role.strip() and not _CJK_RUN.search(canon.role):
            row.role = canon.role
        elif (
            row.role.strip() and not _CJK_RUN.search(row.role) and _CJK_RUN.search(canon.role or "")
        ):
            pass
        incoming_function = canon.narrative_function.strip().lower()
        if incoming_function and incoming_function in _NARRATIVE_FUNCTIONS:
            if row.narrative_function == "child" and incoming_function in {
                "protagonist",
                "extra",
                "narrator",
            }:
                pass
            elif not row.narrative_function or identities_compatible(
                gender_a=row.gender,
                gender_b=canon.gender,
                function_a=row.narrative_function,
                function_b=incoming_function,
                role_a=row.role,
                role_b=canon.role,
                name_a=row.name,
                name_b=canon.canonical_name,
                face_a=row.face_lock,
                face_b=canon.face_lock,
            ):
                if not row.narrative_function or row.narrative_function in {
                    "extra",
                    "protagonist",
                    incoming_function,
                }:
                    row.narrative_function = incoming_function
        if not (row.identity_line or "").strip():
            row.identity_line = format_identity_line(
                row.name,
                CharacterCanon(
                    canonical_name=row.name,
                    face_lock=row.face_lock,
                    role=row.role,
                    gender=row.gender,
                    narrative_function=row.narrative_function,
                ),
            )
        adult_stages = [
            s for s in canon.stages if (s.stage or "").strip().lower() in {"adult", "elder"}
        ]
        adult_outfits = {
            s.outfit_lock.strip().casefold() for s in adult_stages if s.outfit_lock.strip()
        }
        adult_hairs = {s.hair_lock.strip().casefold() for s in adult_stages if s.hair_lock.strip()}

        def _normalized_stage_key(
            stage,
            *,
            _adult_stages=adult_stages,
            _adult_outfits=adult_outfits,
            _adult_hairs=adult_hairs,
            _row=row,
        ) -> str:
            key = _stage_key(stage)
            st, _, tl = key.partition("@")
            if st in {"child", "teen"} and tl == "past":
                age_look = (getattr(stage, "age_look", "") or "").strip()
                explicit_adult_look = bool(
                    re.search(
                        r"(?i)\b(?:same\s+adult|adult\s+(?:man|woman)|young\s+man|"
                        r"novelist|writer|twenty[- ]?(?:one|two|three|four|five|"
                        r"six|seven|eight|nine)?|2[0-9]|3[0-9]|4[0-9])\b",
                        age_look,
                    )
                )
                same_as_adult = bool(
                    _adult_stages
                    and stage.outfit_lock.strip().casefold() in _adult_outfits
                    and (
                        not stage.hair_lock.strip()
                        or stage.hair_lock.strip().casefold() in _adult_hairs
                    )
                    and not grounding._YOUTH_ROLE_OR_LOOK_RE.search(
                        f"{stage.outfit_lock} {_stage_face_from_canon(stage)}"
                    )
                )
                adult_func = (_row.narrative_function or "").strip().lower() in {
                    "letter_reader",
                    "servant",
                    "parent",
                }
                if (
                    explicit_adult_look
                    or same_as_adult
                    or (
                        adult_func
                        and not grounding._YOUTH_ROLE_OR_LOOK_RE.search(
                            f"{stage.outfit_lock} {_stage_face_from_canon(stage)}"
                        )
                    )
                ):
                    return "adult@past"
            return key

        stage_outfits = {
            _normalized_stage_key(stage): stage.outfit_lock.strip()
            for stage in canon.stages
            if stage.outfit_lock.strip() and not _is_placeholder_lock(stage.outfit_lock)
        }
        stage_hair = {
            _normalized_stage_key(stage): stage.hair_lock.strip()
            for stage in canon.stages
            if stage.hair_lock.strip() and not _is_placeholder_lock(stage.hair_lock)
        }
        stage_faces = {
            _normalized_stage_key(stage): _stage_face_from_canon(stage)
            for stage in canon.stages
            if _stage_face_from_canon(stage)
        }
        if stage_outfits:
            row.stage_outfits.update(stage_outfits)
            chosen = (
                stage_outfits.get("adult")
                or stage_outfits.get("adult@present")
                or stage_outfits.get("default")
                or stage_outfits.get("default@present")
                or ""
            )
            if not chosen and row.name not in state.established_bible_names:
                chosen = next(
                    (
                        value
                        for key, value in stage_outfits.items()
                        if value
                        and not str(key).startswith(("child", "teen"))
                        and not outfit_violates_era(
                            value,
                            era=state.era,
                            style_guide=state.style_guide,
                            forbidden=state.era_forbidden_wardrobe,
                        )
                    ),
                    "",
                )
            established_outfit = (
                row.name in state.established_bible_names
                and not _is_placeholder_lock(row.outfit_lock)
                and not outfit_violates_era(
                    row.outfit_lock,
                    era=state.era,
                    style_guide=state.style_guide,
                    forbidden=state.era_forbidden_wardrobe,
                )
            )
            if chosen and not established_outfit:
                row.outfit_lock = chosen
        if stage_hair and _age_from_text(row.face_lock) is not None:
            stage_hair = {
                key: strip_age_phrases(value) if key in {"adult", "default", "elder"} else value
                for key, value in stage_hair.items()
            }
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
        card = next((item for item in state.characters if item.name == row.name), None)
        shared_evidence = [*canon.appearance_evidence]
        if card:
            shared_evidence.extend(card.appearance.appearance_evidence)
        for stage in canon.stages:
            quotes = stage.appearance.appearance_evidence
            if len(canon.stages) == 1:
                quotes = [*shared_evidence, *quotes]
            for item in quotes:
                field = item.field.split("_")[0]
                if field in {"outfit", "hair", "face", "distinguishing"}:
                    if field == "distinguishing":
                        field = "face"
                    row.stage_evidence.setdefault(field, {})[_stage_key(stage)] = item.quote
        if _age_from_text(row.face_lock) is not None:
            row.hair_lock = strip_age_phrases(row.hair_lock)
    _sanitize_bible_looks(state)
    _drop_canonical_row_aliases(state)


_FACE_PERSON = re.compile(
    r"(?i)\b(?:face|eyes?|hair|man|woman|boy|girl|person|brow|jaw|skin|build|"
    r"age|years?\s+old)\b|脸|眼|发|男|女|岁"
)
_SCENE_ONLY_FACE = re.compile(
    r"(?i)\b(?:candles?|bed|room|lamps?|windows?|table|desk|walls?|floor|"
    r"light(?:ing)?|curtains?|doors?)\b|蜡烛|床|房间|灯|窗"
)
_LIFE_STAGES = {"child", "teen", "adult", "elder"}


def _refile_youth_present_keys(mapping: dict[str, str], age: int | None = None) -> dict[str, str]:
    """Keep a youth flashback on ``past`` when this identity is an adult in ``present``."""
    has_adult_present = any(
        (key or "").split("@", 1)[0].strip().lower() in {"adult", "elder"}
        and (
            "@" not in (key or "")
            or (key or "").split("@", 1)[1].strip().lower() in {"", "present"}
        )
        for key in mapping or {}
    )
    if not has_adult_present or (age is not None and age < 20):
        return mapping
    refiled: dict[str, str] = {}
    for key, value in (mapping or {}).items():
        stage, _, timeline = (key or "").partition("@")
        stage = stage.strip().lower()
        timeline = timeline.strip().lower()
        if stage in {"child", "teen"} and timeline in {"", "present"}:
            key = f"{stage}@past"
        refiled.setdefault(key, value)
    return refiled


def _remap_stage_keys(mapping: dict[str, str], age: int) -> dict[str, str]:
    """Move a present-timeline stage key onto the stage that age can depict."""
    expected = stage_for_grounded_age(age)
    remapped: dict[str, str] = {}
    for key, value in (mapping or {}).items():
        stage, _, timeline = (key or "").partition("@")
        stage = stage.strip().lower()
        timeline = timeline.strip().lower()
        contradicted = stage in _LIFE_STAGES and stage != expected
        present_key = timeline in {"", "present"}
        impossible_elder = stage == "elder" and expected != "elder"
        youth_expected = expected in {"child", "teen"}
        adult_present = stage in {"adult", "elder"} and present_key
        if contradicted and adult_present and youth_expected:
            remapped.setdefault(key, value)
            continue
        if contradicted and (present_key or impossible_elder):
            key = f"{expected}@{timeline}" if timeline else expected
        remapped.setdefault(key, value)
    return _refile_youth_present_keys(remapped, age)


def _known_bible_age(state: AgentState, row: BibleCharacter) -> int | None:
    age = _age_from_text(row.face_lock)
    if age is not None:
        return age
    return _named_ages(state).get(row.name)


def _clean_bible_lock(field: str, value: str, style_guide: str = "") -> str:
    """Drop placeholder, style, and transient clauses from one bible lock."""
    text = (value or "").strip()
    if _is_placeholder_lock(text):
        return ""
    if field == "face":
        text = _strip_style_from_face(text, style_guide)
        text = _strip_clothing_from_face(text)
    else:
        text = _STYLE_BOILERPLATE_RE.sub(" ", text)
        text = re.sub(r"\s+", " ", text).strip(" ,;.-")
    if _is_placeholder_lock(text):
        return ""
    cleaned = strip_transient_look(field, text)
    english = _english_identity_look(cleaned)
    return _strip_dangling_look_clause(repair_look_prose(english or cleaned))


def _sanitize_bible_looks(state: AgentState) -> None:
    """Drop held props and scene actions from stored face and hair anchors."""
    for row in state.bible.values():
        repaired = infer_narrative_function(
            name=row.name,
            role=row.role,
            explicit=row.narrative_function or "",
            aliases=row.aliases,
        )
        if repaired == "letter_writer" and row.narrative_function != "letter_writer":
            row.narrative_function = "letter_writer"
        elif (row.name or "").strip().casefold() in {
            "the stranger woman",
            "the narrator girl",
            "narrator",
            "narrator girl",
        } and (row.narrative_function or "").strip() in {
            "",
            "extra",
            "child",
            "protagonist",
            "narrator",
        }:
            row.narrative_function = "letter_writer"
        if row.narrative_function:
            row.identity_line = format_identity_line(
                row.name,
                CharacterCanon(
                    canonical_name=row.name,
                    face_lock=row.face_lock,
                    role=row.role,
                    gender=row.gender,
                    narrative_function=row.narrative_function,
                ),
            )
        row.face_lock = _clean_bible_lock("face", row.face_lock, state.style_guide)
        row.face_lock = strip_transient_look("face", row.face_lock)
        row.face_lock = sanitize_face_lock_age(
            row.face_lock,
            name=row.name,
            role=row.role,
            narrative_function=row.narrative_function,
        )
        if row.face_lock:
            row.face_lock = sanitize_stage_look(
                "adult" if (_age_from_text(row.face_lock) or 0) >= 20 else "",
                "face",
                row.face_lock,
            )
        if (
            row.face_lock
            and _SCENE_ONLY_FACE.search(row.face_lock)
            and not _FACE_PERSON.search(row.face_lock)
            and _age_from_text(row.face_lock) is None
        ):
            row.face_lock = ""
        age = _known_bible_age(state, row)
        if age is not None:
            row.stage_faces = _remap_stage_keys(row.stage_faces, age)
            row.stage_hair = _remap_stage_keys(row.stage_hair, age)
            row.stage_outfits = _remap_stage_keys(row.stage_outfits, age)
            row.stage_evidence = {
                field: _remap_stage_keys(quotes, age)
                for field, quotes in (row.stage_evidence or {}).items()
            }
        has_adult_present = any(
            k.split("@", 1)[0].strip().lower() in {"adult", "elder"}
            for m in (row.stage_outfits, row.stage_hair, row.stage_faces)
            for k in (m or {})
        )
        if has_adult_present:
            adult_outfit_val = (
                (
                    (row.stage_outfits or {}).get("adult@present")
                    or (row.stage_outfits or {}).get("adult")
                    or row.outfit_lock
                    or ""
                )
                .strip()
                .casefold()
            )
            adult_hair_val = (
                (
                    (row.stage_hair or {}).get("adult@present")
                    or (row.stage_hair or {}).get("adult")
                    or row.hair_lock
                    or ""
                )
                .strip()
                .casefold()
            )
            adult_func = (row.narrative_function or "").strip().lower() in {
                "letter_reader",
                "servant",
                "parent",
            }
            adult_role = bool(grounding._ADULT_ONLY_PAST_ROLE_RE.search(f"{row.name} {row.role}"))
            for bad_key in ("child@past", "teen@past"):
                b_outfit = ((row.stage_outfits or {}).get(bad_key) or "").strip()
                b_hair = ((row.stage_hair or {}).get(bad_key) or "").strip()
                b_face = ((row.stage_faces or {}).get(bad_key) or "").strip()
                if not (b_outfit or b_hair or b_face):
                    continue
                if grounding._YOUTH_ROLE_OR_LOOK_RE.search(f"{b_outfit} {b_face}"):
                    continue
                matches_adult = bool(
                    adult_outfit_val
                    and b_outfit.casefold() == adult_outfit_val
                    and (not b_hair or not adult_hair_val or b_hair.casefold() == adult_hair_val)
                )
                if adult_func or adult_role or matches_adult:
                    for mapping in (row.stage_faces, row.stage_hair, row.stage_outfits):
                        if mapping and bad_key in mapping:
                            val = mapping.pop(bad_key)
                            mapping.setdefault("adult@past", val)
                    for quotes in (row.stage_evidence or {}).values():
                        if quotes and bad_key in quotes:
                            val = quotes.pop(bad_key)
                            quotes.setdefault("adult@past", val)
        row.hair_lock = _clean_bible_lock("hair", row.hair_lock, state.style_guide)
        row.stage_faces = {
            key: cleaned
            for key, value in (row.stage_faces or {}).items()
            if (
                cleaned := sanitize_face_lock_age(
                    sanitize_stage_look(
                        key, "face", _clean_bible_lock("face", value, state.style_guide)
                    ),
                    name=row.name,
                    role=row.role,
                    narrative_function=row.narrative_function,
                )
            )
        }
        row.stage_hair = {
            key: cleaned
            for key, value in (row.stage_hair or {}).items()
            if (
                cleaned := sanitize_stage_look(
                    key, "hair", _clean_bible_lock("hair", value, state.style_guide)
                )
            )
        }
        row.outfit_lock = _clean_bible_lock("outfit", row.outfit_lock, state.style_guide)
        if outfit_is_hair_description(row.outfit_lock):
            if not (row.hair_lock or "").strip():
                row.hair_lock = row.outfit_lock
            row.outfit_lock = ""
        if row.outfit_lock:
            row.outfit_lock = repair_outfit_lock(
                row.outfit_lock,
                era=state.era,
                style_guide=state.style_guide,
                canonical_name=row.name,
                gender=row.gender if row.gender in {"male", "female"} else "",
            )
        row.stage_outfits = {
            key: cleaned
            for key, value in (row.stage_outfits or {}).items()
            if (
                cleaned := sanitize_stage_look(
                    key,
                    "outfit",
                    _clean_bible_lock("outfit", value, state.style_guide),
                    role=row.role,
                )
            )
        }
        cleaned_stage_outfits: dict[str, str] = {}
        for key, value in row.stage_outfits.items():
            if outfit_is_hair_description(value):
                if not (row.stage_hair or {}).get(key) and not (row.hair_lock or "").strip():
                    row.hair_lock = value
                value = ""
            if not value:
                continue
            cleaned_stage_outfits[key] = repair_outfit_lock(
                value,
                era=state.era,
                style_guide=state.style_guide,
                canonical_name=row.name,
                gender=row.gender if row.gender in {"male", "female"} else "",
            )
        row.stage_outfits = cleaned_stage_outfits
        if row.gender == "female":
            young_stage = next(
                (
                    key.split("@", 1)[0]
                    for key in (row.stage_outfits or {})
                    if str(key).startswith(("child", "teen"))
                ),
                "",
            )
            if _male_outfit_on_female(row.outfit_lock):
                row.outfit_lock = deterministic_outfit_lock(
                    row.name,
                    "female",
                    era=state.era,
                    style_guide=state.style_guide,
                    forbidden=state.era_forbidden_wardrobe,
                    role=row.role,
                    narrative_function=row.narrative_function,
                    stage=young_stage,
                )
            for key, value in list(row.stage_outfits.items()):
                if _male_outfit_on_female(value):
                    row.stage_outfits[key] = deterministic_outfit_lock(
                        row.name,
                        "female",
                        era=state.era,
                        style_guide=state.style_guide,
                        forbidden=state.era_forbidden_wardrobe,
                        role=row.role,
                        narrative_function=row.narrative_function,
                        stage=str(key).split("@", 1)[0],
                    )
        row.stage_outfits = {
            key: value
            for key, value in row.stage_outfits.items()
            if not outfit_violates_era(
                value,
                era=state.era,
                style_guide=state.style_guide,
                forbidden=state.era_forbidden_wardrobe,
            )
        }
        if outfit_violates_era(
            row.outfit_lock,
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
        ):
            replacement = next(
                (
                    value
                    for value in row.stage_outfits.values()
                    if value
                    and not outfit_violates_era(
                        value,
                        era=state.era,
                        style_guide=state.style_guide,
                        forbidden=state.era_forbidden_wardrobe,
                    )
                ),
                "",
            )
            row.outfit_lock = replacement or deterministic_outfit_lock(
                row.name,
                row.gender if row.gender in {"male", "female"} else "",
                era=state.era,
                style_guide=state.style_guide,
                forbidden=state.era_forbidden_wardrobe,
                role=row.role,
                narrative_function=row.narrative_function,
            )
        elif (
            is_generic_fallback_outfit(row.outfit_lock)
            and row.name not in state.established_bible_names
        ):
            grounded = next(
                (
                    value
                    for key, value in row.stage_outfits.items()
                    if value
                    and not str(key).startswith(("child", "teen"))
                    and not is_generic_fallback_outfit(value)
                    and not _is_placeholder_lock(value)
                    and not _young_stage_outfit(value, row)
                    and not outfit_violates_era(
                        value,
                        era=state.era,
                        style_guide=state.style_guide,
                        forbidden=state.era_forbidden_wardrobe,
                    )
                ),
                "",
            )
            if grounded:
                row.outfit_lock = grounded
        row.face_lock = repair_look_prose(row.face_lock)
        row.stage_faces = {
            key: repair_look_prose(value) for key, value in (row.stage_faces or {}).items() if value
        }
        _sync_row_hair_locks(
            row,
            (state.read_text() if hasattr(state, "read_text") else "") or state.source_text or "",
        )
    _collapse_singleton_narrator_rows(state)
    _collapse_alias_owned_rows(state)
    _drop_canonical_row_aliases(state)
    _drop_placeholder_bible_rows(state)
    prune_blocked_aliases(state)


def _collapse_singleton_narrator_rows(state: AgentState) -> None:
    """Merge letter-writer / narrator clones onto one canonical narrator row."""
    for key, row in state.bible.items():
        repaired = infer_narrative_function(
            name=row.name or key,
            role=row.role,
            explicit=row.narrative_function or "",
            aliases=row.aliases,
        )
        if repaired == "letter_writer":
            row.narrative_function = "letter_writer"
        elif (row.name or key).strip().casefold() in {
            "the stranger woman",
            "the narrator girl",
            "narrator",
            "narrator girl",
        }:
            row.narrative_function = "letter_writer"
    keys = [
        key
        for key, row in state.bible.items()
        if singleton_narrator_identity(
            name=row.name or key,
            role=row.role,
            narrative_function=row.narrative_function,
            aliases=row.aliases,
        )
        and (row.gender or "unknown") in {"female", "unknown", ""}
        and not grounding.classmate_name(row.name or key)
        and (row.name or key).strip() != "女孩"
    ]
    if len(keys) < 2:
        return
    keep = min(
        keys,
        key=lambda key: (
            is_placeholder_character_name(state.bible[key].name or key),
            narrator_keep_rank(
                state.bible[key].name or key,
                state.bible[key].narrative_function,
                len(state.bible[key].aliases),
            ),
        ),
    )
    owner = state.bible[keep]
    for drop in list(keys):
        if drop == keep or drop not in state.bible:
            continue
        other = state.bible[drop]
        merged = owner.model_copy(deep=True)
        merged.stage_faces = _merge_stage_locks(merged.stage_faces, other.stage_faces)
        merged.stage_hair = _merge_stage_locks(merged.stage_hair, other.stage_hair)
        merged.stage_outfits = _merge_stage_locks(merged.stage_outfits, other.stage_outfits)
        aliases = [
            item
            for item in dict.fromkeys([*merged.aliases, other.name, *other.aliases])
            if item
            and item != merged.name
            and not blocked_bible_alias(
                item,
                owner_name=merged.name,
                owner_role=merged.role,
                owner_function=merged.narrative_function,
                owner_aliases=merged.aliases,
            )
        ]
        merged.aliases = aliases
        if not merged.face_lock and other.face_lock:
            merged.face_lock = other.face_lock
        state.bible[keep] = merged
        owner = merged
        del state.bible[drop]
        state.characters = [
            character
            for character in state.characters
            if normalize_name(character.name) != normalize_name(other.name)
        ]
        for character in state.characters:
            if normalize_name(character.name) == normalize_name(keep):
                if other.name not in character.aliases:
                    character.aliases.append(other.name)


def _drop_placeholder_bible_rows(state: AgentState) -> None:
    """Placeholder labels never persist as Visual Bible identities."""
    for key in list(state.bible):
        row = state.bible[key]
        if is_placeholder_character_name(key) or is_placeholder_character_name(row.name):
            del state.bible[key]
            continue
        row.aliases = [
            alias
            for alias in row.aliases
            if alias
            and (
                not is_placeholder_character_name(alias)
                or (
                    alias.strip().casefold() == "narrator"
                    and (row.narrative_function or "").strip() == "letter_writer"
                )
            )
        ]
    state.characters = [
        character
        for character in state.characters
        if character.name and not is_placeholder_character_name(character.name)
    ]


def _drop_canonical_row_aliases(state: AgentState) -> None:
    """A canonical bible row name is never kept as another row's alias."""
    canonical = {normalize_name(key) for key in state.bible if key} | {
        normalize_name(row.name) for row in state.bible.values() if row.name
    }
    for row in state.bible.values():
        own = normalize_name(row.name)
        row.aliases = [
            alias
            for alias in row.aliases
            if alias and (normalize_name(alias) == own or normalize_name(alias) not in canonical)
        ]


def _collapse_alias_owned_rows(state: AgentState) -> None:
    """Drop a duplicate row whose name is already another row's alias.

    Compatible same-band rows merge. A youth row claimed as an alias of an
    adult owner stays distinct, and the conflicting alias claim is removed.
    """
    changed = True
    while changed:
        changed = False
        for owner_name, owner in list(state.bible.items()):
            for alias in list(owner.aliases):
                alias_key = next(
                    (
                        key
                        for key, row in state.bible.items()
                        if key != owner_name
                        and (
                            normalize_name(key) == normalize_name(alias)
                            or normalize_name(row.name) == normalize_name(alias)
                        )
                    ),
                    None,
                )
                if alias_key is None:
                    continue
                other = state.bible[alias_key]
                conflict = life_stages_conflict(
                    name_a=owner.name,
                    name_b=other.name,
                    role_a=owner.role,
                    role_b=other.role,
                    function_a=owner.narrative_function,
                    function_b=other.narrative_function,
                    face_a=owner.face_lock,
                    face_b=other.face_lock,
                )
                compatible = _rows_compatible(
                    owner,
                    name=other.name,
                    role=other.role,
                    aliases=other.aliases,
                    narrative_function=other.narrative_function,
                    gender=other.gender,
                )
                if compatible and not conflict:
                    state.bible[owner_name] = _merge_bible_character(owner, other)
                    del state.bible[alias_key]
                    state.characters = [
                        character
                        for character in state.characters
                        if normalize_name(character.name) != normalize_name(other.name)
                    ]
                    changed = True
                    break
                owner.aliases = [
                    item for item in owner.aliases if normalize_name(item) != normalize_name(alias)
                ]
                changed = True
                break
            if changed:
                break


_PERIOD = re.compile(
    r"(?i)(?:\b(?:early|mid|late)[ -]?)?\d{1,2}(?:st|nd|rd|th)[ -]century\b"
    r"|\b(?-i:[A-Z][a-z]+)[ -](?:dynasty|era|period)\b"
    r"|\b(?:1\d{3}|2\d{3})(?:s|[–-]\d{4})?\b|\d{4}年(?:代)?"
    r"|[一二三四五六七八九十\d]{1,3}世纪(?:初|末)?|[一二三四五六七八九〇零]{4}年(?:代)?"
)


def _source_period(state: AgentState) -> str:
    settings = [f"{item.name} {item.description}" for item in state.settings]
    for text in [state.read_text() or state.source_text, *settings, state.style_guide]:
        match = _PERIOD.search(text)
        if match:
            return match[0]
    return ""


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
        if isinstance(exc, ChatBudgetExceeded) or provider_stop(exc):
            raise
        return f"bible stage failed: {type(exc).__name__}: {exc}"

    # A pronoun points at whoever the current clause is about. Turning "he" or
    # "她" into a stable alias makes every later mention of that pronoun resolve
    # to one chosen lead, including clauses about a different person.
    merges = [
        merge
        for merge in recon.merges
        if not is_pronoun_alias(merge.alias)
        and not is_pronoun_alias(merge.canonical)
        and not kinship_possessive_pair(merge.alias, merge.canonical)
    ]
    for keep in recon.keeps:
        kept = (keep.name or "").strip()
        if not kept:
            continue
        state.alias_candidates = merge_alias_candidates(
            state.alias_candidates,
            [
                AliasCandidate(
                    alias=kept,
                    canonical=kept,
                    reason=keep.reason or "cast planning kept this name distinct",
                    confidence="high",
                    decision="keep",
                )
            ],
        )
    auto_merged: list[str] = []
    for merge in merges:
        if merge.confidence != "high":
            continue
        if apply_merge(state, merge.alias, merge.canonical):
            state.alias_decisions.append(
                _alias_decision(merge.alias, merge.canonical, "merge", merge.reason)
            )
            auto_merged.append(f"{merge.alias}->{merge.canonical}")
    if recon.style_guide.strip():
        state.style_guide = recon.style_guide.strip()
    if _is_placeholder_lock(state.era):
        state.era = _source_period(state) if _is_placeholder_lock(recon.era) else recon.era.strip()
    state.era_forbidden_wardrobe = list(
        dict.fromkeys([*state.era_forbidden_wardrobe, *recon.era_forbidden_wardrobe])
    )
    _keep_established_book_locks(state)
    recon.era = state.era
    recon.era_forbidden_wardrobe = list(state.era_forbidden_wardrobe)

    # A low-confidence merge is a question, not an alias. Never copy it onto
    # the canonical row; resolve_alias/keep will keep the names separate.
    _derive_bible_rows(state, source="reconcile")
    _apply_recon_stages(state, recon.canons)
    _sanitize_bible_looks(state)
    _assign_distinct_outfit_fallbacks(state)

    pending = [f"{merge.alias}/{merge.canonical}" for merge in merges if merge.confidence != "high"]
    if pending:
        state.alias_candidates = merge_alias_candidates(
            state.alias_candidates,
            [_low_confidence_candidate(merge) for merge in merges if merge.confidence != "high"],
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
    persist_shared_bible(state)
    _keep_established_book_locks(state)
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


def _book_out_dir(state: AgentState, parent: str | Path | None = None) -> Path:
    if parent is not None:
        return Path(parent)
    out = Path(state.out_dir)
    if out.name.startswith("chapter_") and out.parent.name == "chapters":
        return out.parent.parent
    return out


_BIBLE_GLOSS = re.compile(r"\s*[\(（][^)）]*[\)）]")


_AGE_GLOSS = re.compile(
    r"(?i)(?:\bage\s*\d{1,3}\b|\b\d{1,3}\s*(?:years?\s*old|y/?o)\b|"
    r"\b(?:child|teen|adult|elder|flashback)\b|\d{1,3}\s*岁)"
)


def _bible_base_name(name: str) -> str:
    """Drop parenthetical role glosses so ``我（叙述者）`` matches ``我``.

    Age and life-stage parentheses stay on the name: ``(age 13)`` is a
    different depicted stage from the adult narrator, not a gloss.
    """
    text = unicodedata.normalize("NFKC", name or "").strip()

    def _keep_stage_gloss(match: re.Match[str]) -> str:
        return match.group(0) if _AGE_GLOSS.search(match.group(0)) else ""

    stripped = _BIBLE_GLOSS.sub(_keep_stage_gloss, text).strip()
    return stripped or text


def _bible_match_keys(name: str, aliases: list[str] | None = None) -> set[str]:
    keys = {normalize_name(name), normalize_name(_bible_base_name(name))}
    for alias in aliases or ():
        keys.add(normalize_name(alias))
        keys.add(normalize_name(_bible_base_name(alias)))
    keys.discard("")
    return keys


def _matching_bible_character(
    bible: dict[str, BibleCharacter],
    name: str,
    aliases: list[str] | None = None,
    *,
    role: str = "",
    narrative_function: str = "",
    gender: str = "",
) -> BibleCharacter | None:
    key = _matching_bible_key(
        bible,
        name,
        aliases,
        role=role,
        narrative_function=narrative_function,
        gender=gender,
    )
    return bible.get(key) if key is not None else None


def _bible_row_fields(row: BibleCharacter | dict) -> tuple[str, list[str], str, str, str]:
    if isinstance(row, BibleCharacter):
        return (
            row.name,
            list(row.aliases),
            row.role,
            row.narrative_function,
            row.gender,
        )
    return (
        str(row.get("name") or ""),
        [str(item) for item in row.get("aliases") or [] if str(item).strip()],
        str(row.get("role") or ""),
        str(row.get("narrative_function") or ""),
        str(row.get("gender") or ""),
    )


def _row_identity(
    name: str,
    role: str = "",
    aliases: list[str] | None = None,
    narrative_function: str = "",
    gender: str = "",
) -> tuple[str, str, str]:
    function = (narrative_function or "").strip() or infer_narrative_function(name=name, role=role)
    locked_gender = gender if gender in {"male", "female"} else infer_gender(name=name, role=role)
    slot = _cast_identity_slot(name, role, aliases, function)
    return slot, locked_gender, function


def _rows_compatible(
    left: BibleCharacter | dict,
    *,
    name: str,
    role: str = "",
    aliases: list[str] | None = None,
    narrative_function: str = "",
    gender: str = "",
) -> bool:
    row_name, row_aliases, row_role, row_function, row_gender = _bible_row_fields(left)
    if grounding.classmate_name(name) != grounding.classmate_name(row_name) and normalize_name(
        name
    ) != normalize_name(row_name):
        return False
    slot_a, gender_a, function_a = _row_identity(
        row_name, row_role, row_aliases, row_function, row_gender
    )
    slot_b, gender_b, function_b = _row_identity(name, role, aliases, narrative_function, gender)
    if not identities_compatible(
        gender_a=gender_a,
        gender_b=gender_b,
        function_a=function_a,
        function_b=function_b,
        role_a=row_role,
        role_b=role,
        slot_a=slot_a,
        slot_b=slot_b,
        name_a=row_name,
        name_b=name,
    ):
        return False
    linked = _bible_match_keys(name, aliases) & _bible_match_keys(row_name, row_aliases)
    same_narrator = singleton_narrator_identity(
        name=row_name,
        role=row_role,
        narrative_function=row_function,
        aliases=row_aliases,
    ) and singleton_narrator_identity(
        name=name,
        role=role,
        narrative_function=narrative_function,
        aliases=aliases,
    )
    if (
        life_stages_conflict(
            name_a=row_name,
            name_b=name,
            role_a=row_role,
            role_b=role,
            function_a=row_function,
            function_b=narrative_function,
        )
        and not linked
        and not same_narrator
    ):
        return False
    return True


def _cast_identity_slot(
    name: str, role: str = "", aliases: list[str] | None = None, narrative_function: str = ""
) -> str:
    """A unique returning-cast slot, or empty when the person is a new extra."""
    own_name = strip_possessive_mentions(name).strip()
    own_role = strip_possessive_mentions(role)
    blob = strip_possessive_mentions(
        " ".join(part for part in (name, role, narrative_function, *(aliases or ())) if part)
    )
    folded = blob.casefold()
    head = f"{own_name} {own_role}".casefold()
    if _is_literary_identity(name, role) or own_name in {"作家", "小说家"}:
        return "literary"
    if re.search(r"(?i)\bjohn\b|约翰|butler|servant|男仆|忠仆|管家", f"{head} {folded}"):
        return "servant"
    if own_name in {"母亲", "妈妈", "mother", "寡妇", "widow"} or (
        re.search(r"(?i)\b(?:mother|widow)\b|母亲|寡妇", head)
        and own_name not in {"她", "我"}
        and "同学" not in folded
        and "classmate" not in folded
    ):
        return "parent"
    if (
        own_name in {"她", "我", "narrator"}
        or narrative_function in {"letter_writer", "narrator"}
        or narrator_variant_name(own_name)
        or re.search(r"(?i)narrator|叙述者|letter.?writer|写信", head)
    ):
        if "同学" in folded or "classmate" in folded:
            return ""
        return "narrator"
    return ""


def _matching_identity_key(
    bible: dict[str, BibleCharacter] | dict[str, dict],
    name: str,
    aliases: list[str] | None = None,
    *,
    role: str = "",
    narrative_function: str = "",
    gender: str = "",
) -> str | None:
    slot = _cast_identity_slot(name, role, aliases, narrative_function)
    if not slot:
        return None
    matches: list[str] = []
    for key, row in bible.items():
        row_name, row_aliases, row_role, row_function, _row_gender = _bible_row_fields(row)
        if _cast_identity_slot(row_name or key, row_role, row_aliases, row_function) != slot:
            continue
        if not _rows_compatible(
            row,
            name=name,
            role=role,
            aliases=aliases,
            narrative_function=narrative_function,
            gender=gender,
        ):
            continue
        matches.append(key)
    if len(matches) == 1:
        return matches[0]
    return None


def _matching_bible_key(
    bible: dict[str, BibleCharacter] | dict[str, dict],
    name: str,
    aliases: list[str] | None = None,
    *,
    role: str = "",
    narrative_function: str = "",
    gender: str = "",
) -> str | None:
    wanted = _bible_match_keys(name, aliases)
    for key, row in bible.items():
        row_name, row_aliases, row_role, row_function, row_gender = _bible_row_fields(row)
        row_name = row_name or key
        if grounding.classmate_name(name) != grounding.classmate_name(row_name) and (
            normalize_name(name) != normalize_name(row_name)
            and normalize_name(name) != normalize_name(key)
        ):
            continue
        if wanted & _bible_match_keys(key, row_aliases) or wanted & _bible_match_keys(
            row_name, row_aliases
        ):
            if _rows_compatible(
                row,
                name=name,
                role=role or row_role,
                aliases=aliases,
                narrative_function=narrative_function or row_function,
                gender=gender or row_gender,
            ):
                return key
            # The same named person can be mis-tagged writer vs recipient later.
            same_name = normalize_name(key) == normalize_name(name) or normalize_name(
                row_name
            ) == normalize_name(name)
            functions = {
                (row_function or "").strip().lower(),
                (narrative_function or row_function or "").strip().lower(),
            }
            if same_name and functions <= {"letter_writer", "letter_reader", ""}:
                return key
            continue
    return _matching_identity_key(
        bible,
        name,
        aliases,
        role=role,
        narrative_function=narrative_function,
        gender=gender,
    )


def _established_lead_row(row: BibleCharacter) -> bool:
    """A returning protagonist or letter lead must survive later-chapter extract."""
    function = (row.narrative_function or "").strip()
    if function in {"letter_writer", "letter_reader", "narrator", "protagonist"}:
        return True
    if _is_literary_identity(row.name, row.role):
        return True
    return (row.name or "").strip() in {"陌生女人", "R", "R."}


def _inherit_established_leads(state: AgentState) -> None:
    """Keep established narrator and novelist rows when a later extract omitted them."""
    if not state.bible:
        return
    present = {character.name for character in state.characters}
    for row in state.bible.values():
        if is_placeholder_character_name(row.name) or not _established_lead_row(row):
            continue
        if row.name in present:
            card = next((item for item in state.characters if item.name == row.name), None)
            if card is not None:
                card.aliases = list(dict.fromkeys([*card.aliases, *row.aliases]))
            continue
        state.characters.append(
            CharacterAsset(
                name=row.name,
                role=row.role,
                l1_prompt=row.face_lock,
                aliases=list(row.aliases),
            )
        )
        present.add(row.name)


def _stamp_lead_aliases(state: AgentState) -> None:
    """Keep novelist and narrator aliases on the canonical bible rows."""
    literary = grounding._literary_bible_name(state)
    if literary and literary in state.bible:
        row = state.bible[literary]
        if (row.narrative_function or "").strip() not in _NON_LEAD_AGE_FUNCTIONS:
            taken = {name for name in state.bible if name != literary}
            row.aliases = list(
                dict.fromkeys(
                    [
                        *row.aliases,
                        *[
                            alias
                            for alias in grounding._NOVELIST_CAST_ALIASES
                            if alias
                            and alias != row.name
                            and alias not in taken
                            and not blocked_bible_alias(
                                alias,
                                owner_name=row.name,
                                owner_role=row.role,
                                owner_function=row.narrative_function,
                                owner_aliases=row.aliases,
                            )
                        ],
                    ]
                )
            )
    narrator = grounding._narrator_bible_name(state)
    if narrator and narrator in state.bible:
        row = state.bible[narrator]
        taken = {name for name in state.bible if name != narrator}
        row.aliases = list(
            dict.fromkeys(
                [
                    *row.aliases,
                    *[
                        alias
                        for alias in grounding._NARRATOR_CAST_ALIASES
                        if alias
                        and alias != row.name
                        and alias not in taken
                        and not blocked_bible_alias(
                            alias,
                            owner_name=row.name,
                            owner_role=row.role,
                            owner_function=row.narrative_function,
                            owner_aliases=row.aliases,
                        )
                    ],
                ]
            )
        )


def _reuse_established_cast(state: AgentState) -> None:
    """Rename later-chapter extracts onto the shared canonical cast."""
    if not state.bible:
        return
    kept: list[CharacterAsset] = []
    seen: set[str] = set()
    for character in state.characters:
        match = _matching_bible_character(
            state.bible,
            character.name,
            role=character.role,
            gender=infer_gender(name=character.name, role=character.role),
            narrative_function=infer_narrative_function(name=character.name, role=character.role),
        )
        if match is not None:
            old = character.name
            if old != match.name:
                character.name = match.name
                if old not in match.aliases:
                    match.aliases.append(old)
            if match.name in seen:
                continue
            seen.add(match.name)
        kept.append(character)
    state.characters = kept
    _inherit_established_leads(state)
    _stamp_lead_aliases(state)


def _keep_established_book_locks(state: AgentState) -> None:
    """Keep the shared book's era, forbidden wardrobe, and style guide."""
    payload = _load_shared_bible(_book_out_dir(state))
    if not payload:
        return
    era = str(payload.get("era") or "")
    style = str(payload.get("style_guide") or "")
    if era and not _is_placeholder_lock(era):
        state.era = era
    if style.strip():
        state.style_guide = style.strip()
    forbidden = [
        item.strip()
        for item in payload.get("era_forbidden_wardrobe") or []
        if isinstance(item, str) and item.strip()
    ]
    if forbidden:
        # Established book bans stay intact; a later chapter may add, never drop.
        state.era_forbidden_wardrobe = list(
            dict.fromkeys([*forbidden, *state.era_forbidden_wardrobe])
        )
    names = [str(name) for name in (payload.get("bible") or {})]
    if names:
        state.established_bible_names = list(
            dict.fromkeys([*state.established_bible_names, *names])
        )


def _locked_gender(value: str | None) -> bool:
    return (value or "").strip() in {"male", "female"}


def _keep_established_lock(existing: str, incoming: str) -> str:
    if not _is_placeholder_lock(existing):
        return existing
    return incoming


def _young_stage_outfit(outfit: str, row: BibleCharacter | None = None) -> bool:
    """True when an outfit is a child or teen garment, not an adult lock."""
    text = (outfit or "").strip()
    if re.search(
        r"(?i)\b(?:child(?:'s|ren's)?|school(?:girl|boy| dress| uniform)?|pinafore|teen)\b"
        r"|校服|童装|少女",
        text,
    ):
        return True
    if row is None or not text:
        return False
    return any(
        str(key).startswith(("child", "teen")) and (value or "").strip() == text
        for key, value in (row.stage_outfits or {}).items()
    )


def _keep_outfit_lock(
    existing: str, incoming: str, incoming_row: BibleCharacter | None = None
) -> str:
    """Prefer a grounded outfit over a generic fallback; otherwise keep the lock."""
    if (
        existing
        and not _is_placeholder_lock(existing)
        and _young_stage_outfit(incoming, incoming_row)
    ):
        return existing
    if (
        is_generic_fallback_outfit(existing)
        and incoming
        and not is_generic_fallback_outfit(incoming)
        and not _is_placeholder_lock(incoming)
        and not _young_stage_outfit(incoming, incoming_row)
    ):
        return incoming
    return _keep_established_lock(existing, incoming)


def _assign_distinct_outfit_fallbacks(state: AgentState) -> None:
    """Give each fallback outfit a role-true lock that no other row already wears."""
    used: set[str] = set()
    pending: list[BibleCharacter] = []
    for row in state.bible.values():
        grounded = next(
            (
                value
                for key, value in (row.stage_outfits or {}).items()
                if value
                and not str(key).startswith(("child", "teen"))
                and not is_generic_fallback_outfit(value)
                and not _is_placeholder_lock(value)
                and not _young_stage_outfit(value, row)
                and not outfit_violates_era(
                    value,
                    era=state.era,
                    style_guide=state.style_guide,
                    forbidden=state.era_forbidden_wardrobe,
                )
            ),
            "",
        )
        established = row.name in state.established_bible_names
        if (
            grounded
            and not established
            and (
                not row.outfit_lock
                or _is_placeholder_lock(row.outfit_lock)
                or is_generic_fallback_outfit(row.outfit_lock)
            )
        ):
            row.outfit_lock = grounded
        if established and row.outfit_lock and not _is_placeholder_lock(row.outfit_lock):
            used.add(row.outfit_lock)
            continue
        if (
            row.outfit_lock
            and not _is_placeholder_lock(row.outfit_lock)
            and not is_generic_fallback_outfit(row.outfit_lock)
        ):
            used.add(row.outfit_lock)
            continue
        pending.append(row)
    for row in pending:
        outfit = deterministic_outfit_lock(
            row.name,
            row.gender if row.gender in {"male", "female"} else "",
            era=state.era,
            style_guide=state.style_guide,
            forbidden=state.era_forbidden_wardrobe,
            role=row.role,
            narrative_function=row.narrative_function,
            used=used,
        )
        row.outfit_lock = outfit
        used.add(outfit)


def _merge_stage_locks(existing: dict[str, str], incoming: dict[str, str]) -> dict[str, str]:
    merged = dict(existing or {})
    for key, value in (incoming or {}).items():
        if key not in merged or _is_placeholder_lock(merged.get(key)):
            if not _is_placeholder_lock(value):
                merged[key] = value
    return merged


def _with_bible_aliases(row: BibleCharacter) -> BibleCharacter:
    aliases = [
        item
        for item in dict.fromkeys([*row.aliases, row.name, _bible_base_name(row.name)])
        if item and item != row.name
    ]
    updated = row.model_copy(deep=True)
    updated.aliases = aliases
    return updated


def _letter_writer_identity(role: str, function: str = "") -> bool:
    blob = f"{role or ''} {function or ''}"
    return (function or "").strip().lower() == "letter_writer" or bool(
        re.search(r"(?i)letter[-\s]writer|写信人|写信", blob)
    )


def _letter_recipient_identity(role: str, function: str = "") -> bool:
    blob = f"{role or ''} {function or ''}"
    return (function or "").strip().lower() == "letter_reader" or bool(
        re.search(r"(?i)recipient|letter[-\s]reader|收信|收件", blob)
    )


def _merge_bible_character(existing: BibleCharacter, incoming: BibleCharacter) -> BibleCharacter:
    """Keep established identity locks; fill only missing fields from the new row."""
    if not _rows_compatible(
        existing,
        name=incoming.name,
        role=incoming.role,
        aliases=incoming.aliases,
        narrative_function=incoming.narrative_function,
        gender=incoming.gender,
    ):
        same_name = normalize_name(existing.name) == normalize_name(incoming.name)
        functions = {
            (existing.narrative_function or "").strip().lower(),
            (incoming.narrative_function or "").strip().lower(),
        }
        if not (
            same_name
            and functions <= {"letter_writer", "letter_reader", ""}
            and not roles_incompatible(existing.role, incoming.role)
        ):
            return existing.model_copy(deep=True)
        merged = existing.model_copy(deep=True)
        merged.stage_outfits = _merge_stage_locks(merged.stage_outfits, incoming.stage_outfits)
        merged.stage_hair = _merge_stage_locks(merged.stage_hair, incoming.stage_hair)
        merged.stage_faces = _merge_stage_locks(merged.stage_faces, incoming.stage_faces)
        return merged
    merged = existing.model_copy(deep=True)
    if not _locked_gender(merged.gender) and _locked_gender(incoming.gender):
        merged.gender = incoming.gender
    merged.face_lock = _keep_established_lock(merged.face_lock, incoming.face_lock)
    merged.hair_lock = _keep_established_lock(merged.hair_lock, incoming.hair_lock)
    merged.outfit_lock = _keep_outfit_lock(
        merged.outfit_lock, incoming.outfit_lock, incoming_row=incoming
    )
    merged.stage_outfits = _merge_stage_locks(merged.stage_outfits, incoming.stage_outfits)
    merged.stage_hair = _merge_stage_locks(merged.stage_hair, incoming.stage_hair)
    merged.stage_faces = _merge_stage_locks(merged.stage_faces, incoming.stage_faces)
    writer_kept = _letter_writer_identity(merged.role, merged.narrative_function)
    recipient_incoming = _letter_recipient_identity(incoming.role, incoming.narrative_function)
    if (
        not (writer_kept and recipient_incoming)
        and not merged.role.strip()
        and incoming.role.strip()
        and not _CJK_RUN.search(incoming.role)
    ):
        merged.role = incoming.role
    elif (
        merged.role.strip()
        and not _CJK_RUN.search(merged.role)
        and _CJK_RUN.search(incoming.role or "")
    ):
        pass
    if merged.narrative_function == "child" and (incoming.narrative_function or "").strip() in {
        "protagonist",
        "extra",
        "narrator",
    }:
        merged.narrative_function = "child"
    if merged.identity_line.strip():
        pass
    elif incoming.identity_line.strip():
        merged.identity_line = incoming.identity_line
    aliases = [
        item
        for item in dict.fromkeys(
            [
                *merged.aliases,
                incoming.name,
                _bible_base_name(incoming.name),
                *incoming.aliases,
                _bible_base_name(merged.name),
            ]
        )
        if item
        and item != merged.name
        and not blocked_bible_alias(
            item,
            owner_name=merged.name,
            owner_role=merged.role,
            owner_function=merged.narrative_function,
            owner_aliases=merged.aliases,
        )
    ]
    merged.aliases = aliases
    return merged


def _read_shared_bible_file(root: Path) -> dict:
    path = root / _SHARED_BIBLE_NAME
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _drop_merged_alias_rows(merged_bible: dict[str, BibleCharacter], state: AgentState) -> None:
    """Drop shared keys that now exist only as an alias of a kept canonical row."""
    owners: dict[str, str] = {}
    for name, row in state.bible.items():
        owners[name] = name
        owners[_bible_base_name(name)] = name
        for alias in row.aliases:
            if alias:
                owners[alias] = name
                owners[_bible_base_name(alias)] = name
    for key in list(merged_bible):
        if key in state.bible:
            continue
        row = merged_bible[key]
        owner = owners.get(key) or owners.get(_bible_base_name(key)) or owners.get(row.name)
        if not owner or owner == key:
            continue
        owner_key = (
            owner
            if owner in merged_bible
            else _matching_bible_key(
                merged_bible, owner, state.bible[owner].aliases if owner in state.bible else None
            )
        )
        if not owner_key or owner_key == key or owner_key not in merged_bible:
            if owner not in merged_bible:
                kept = row.model_copy(deep=True)
                kept.name = owner
                merged_bible[owner] = kept
            owner_key = owner if owner in merged_bible else owner_key
        if owner_key and owner_key in merged_bible and owner_key != key:
            if not _rows_compatible(
                merged_bible[owner_key],
                name=row.name or key,
                role=row.role,
                aliases=row.aliases,
                narrative_function=row.narrative_function,
                gender=row.gender,
            ):
                continue
            merged_bible[owner_key] = _merge_bible_character(merged_bible[owner_key], row)
            del merged_bible[key]


def persist_shared_bible(state: AgentState, parent: str | Path | None = None) -> Path | None:
    """Merge this chapter's Visual Bible into the book-level shared file."""
    if not state.bible:
        return None
    root = _book_out_dir(state, parent)
    root.mkdir(parents=True, exist_ok=True)
    existing = _read_shared_bible_file(root)
    merged_bible: dict[str, BibleCharacter] = {}
    for name, raw in (existing.get("bible") or {}).items():
        if is_placeholder_character_name(name):
            continue
        try:
            merged_bible[name] = _with_bible_aliases(BibleCharacter.model_validate(raw))
        except Exception:  # noqa: BLE001 — a broken shared row is skipped
            continue
    for name, row in state.bible.items():
        if is_placeholder_character_name(name) or is_placeholder_character_name(row.name):
            continue
        incoming = _with_bible_aliases(row)
        match = _matching_bible_key(
            merged_bible,
            name,
            incoming.aliases,
            role=incoming.role,
            narrative_function=incoming.narrative_function,
            gender=incoming.gender,
        )
        if match is None:
            merged_bible[name] = incoming
        else:
            merged_bible[match] = _merge_bible_character(merged_bible[match], incoming)
    _drop_merged_alias_rows(merged_bible, state)
    for row in merged_bible.values():
        row.face_lock = sanitize_face_lock_age(
            row.face_lock,
            name=row.name,
            role=row.role,
            narrative_function=row.narrative_function,
        )
        if row.outfit_lock:
            row.outfit_lock = repair_outfit_lock(
                row.outfit_lock,
                era=state.era,
                style_guide=state.style_guide,
                canonical_name=row.name,
                gender=row.gender if row.gender in {"male", "female"} else "",
            )
    existing_era = str(existing.get("era") or "")
    existing_style = str(existing.get("style_guide") or "")
    forbidden = [
        item.strip()
        for item in existing.get("era_forbidden_wardrobe") or []
        if isinstance(item, str) and item.strip()
    ]
    payload = {
        "era": existing_era if not _is_placeholder_lock(existing_era) else state.era,
        "era_forbidden_wardrobe": list(dict.fromkeys([*forbidden, *state.era_forbidden_wardrobe])),
        "style_guide": existing_style.strip() or state.style_guide,
        "bible": {
            name: row.model_dump(mode="json")
            for name, row in merged_bible.items()
            if not is_placeholder_character_name(name)
            and not is_placeholder_character_name(row.name)
        },
    }
    path = root / _SHARED_BIBLE_NAME
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def _load_shared_bible(parent: Path) -> dict:
    path = parent / _SHARED_BIBLE_NAME
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        if isinstance(payload, dict) and payload.get("bible"):
            return payload
    chapters = parent / "chapters"
    if not chapters.is_dir():
        return {}
    merged: dict = {"bible": {}, "era": "", "era_forbidden_wardrobe": [], "style_guide": ""}
    for state_path in sorted(chapters.glob("chapter_*/agent_state.json")):
        try:
            earlier = AgentState.load(state_path)
        except Exception:  # noqa: BLE001 — a broken sibling checkpoint is skipped
            continue
        if earlier.era and not merged["era"]:
            merged["era"] = earlier.era
        if earlier.style_guide and not merged["style_guide"]:
            merged["style_guide"] = earlier.style_guide
        merged["era_forbidden_wardrobe"] = list(
            dict.fromkeys([*merged["era_forbidden_wardrobe"], *earlier.era_forbidden_wardrobe])
        )
        for name, row in earlier.bible.items():
            incoming = _with_bible_aliases(row)
            match = _matching_bible_key(
                merged["bible"],
                name,
                incoming.aliases,
                role=incoming.role,
                narrative_function=incoming.narrative_function,
                gender=incoming.gender,
            )
            if match is None:
                merged["bible"][name] = incoming.model_dump(mode="json")
                continue
            existing_row = BibleCharacter.model_validate(merged["bible"][match])
            merged["bible"][match] = _merge_bible_character(existing_row, incoming).model_dump(
                mode="json"
            )
    return merged if merged["bible"] else {}


def seed_shared_bible(state: AgentState, parent: str | Path | None = None) -> None:
    """Seed a later chapter from the shared book-level Visual Bible."""
    payload = _load_shared_bible(_book_out_dir(state, parent))
    if not payload:
        return
    if payload.get("era") and _is_placeholder_lock(state.era):
        state.era = str(payload["era"])
    if payload.get("style_guide") and not state.style_guide.strip():
        state.style_guide = str(payload["style_guide"])
    forbidden = [
        item.strip()
        for item in payload.get("era_forbidden_wardrobe") or []
        if isinstance(item, str) and item.strip()
    ]
    state.era_forbidden_wardrobe = list(dict.fromkeys([*state.era_forbidden_wardrobe, *forbidden]))
    for name, raw in (payload.get("bible") or {}).items():
        if is_placeholder_character_name(str(name)):
            continue
        incoming = _with_bible_aliases(BibleCharacter.model_validate(raw))
        if is_placeholder_character_name(incoming.name):
            continue
        match = _matching_bible_key(
            state.bible,
            name,
            incoming.aliases,
            role=incoming.role,
            narrative_function=incoming.narrative_function,
            gender=incoming.gender,
        )
        if match is None:
            state.bible[name] = incoming
            continue
        # Shared locks win over a later chapter's unseeded local row.
        state.bible[match] = _merge_bible_character(incoming, state.bible[match])
    shared_names = [str(name) for name in (payload.get("bible") or {})]
    state.established_bible_names = list(
        dict.fromkeys([*state.established_bible_names, *shared_names, *state.bible.keys()])
    )
    _sanitize_bible_looks(state)


def _startup_next_step(state: AgentState) -> str:
    """A fresh run reads, extracts, locks the bible, then plans."""
    if any(not chapter.read for chapter in state.chapters):
        return "read_chapter"
    if state.chapters and not state.read_text().strip():
        return "read_chapter"
    if state.read_text().strip() and not state.characters:
        return "extract_cast"
    missing_bible = bool(state.characters) and (
        not state.bible or any(character.name not in state.bible for character in state.characters)
    )
    if missing_bible:
        return "build_bible"
    return "plan_pages"


def _structure_covers_export(state: AgentState) -> bool:
    if not state.export_path or state.structure is None:
        return False
    exported = next((check for check in state.structure.checks if check.name == "exported"), None)
    lettering = next(
        (check for check in state.structure.checks if check.name == "lettering_fidelity"),
        None,
    )
    return bool(
        exported
        and exported.status == "pass"
        and lettering
        and lettering.status == "pass"
        and state.structure.ok
    )


def production_next_step(state: AgentState) -> str:
    """The single next production tool the director should call."""
    if replacements := _unreviewed_redraws(state):
        return f"review_panel {replacements[0]}"
    if state.remaining_images() and (ready := _pending_panel_id(state)):
        return f"render_panel {ready}"
    if unreviewed := _unreviewed_panel_id(state):
        return f"review_panel {unreviewed}"
    if redraws := _pending_redraws(state):
        return f"redraw_panel {redraws[0]}"
    if state.pages is None:
        return _startup_next_step(state)
    apply_user_panel_acceptance(state)
    accept_best_so_far_panels(state)
    blocked, _reason = _blocked_redraws(state)
    if blocked:
        return "ask_user how to resolve the blocked panels"
    if not state.lettering:
        return "letter_pages"
    if not state.export_path:
        return "export"
    if not _structure_covers_export(state):
        return "check_structure"
    return "finish"


def _recoverable_subject_mismatch(reason: str) -> bool:
    text = reason or ""
    return "Action subjects:" in text and "staged subjects:" in text


def _gap_disagreement_progressed(state: AgentState) -> bool:
    """True when a first repair changed a remaining gap's failure reason."""
    if not state.partial_repair_used or state.partial_repair_followup_used:
        return False
    stored = state.gap_repair_disagreements or {}
    if not stored or state.pages is None:
        return False
    for page in state.pages.pages:
        for spec in page.panels:
            if grounding.panel_frozen(state, spec):
                continue
            current = (spec.shot_decision.disagreement if spec.shot_decision else "") or ""
            previous = stored.get(spec.panel_id, "")
            if current and previous and current != previous:
                return True
            if _recoverable_subject_mismatch(current) or _recoverable_subject_mismatch(previous):
                return True
    return False


def _gap_repair_exhausted(state: AgentState) -> bool:
    """A mixed plan is exhausted after the allowed repair passes."""
    return bool(state.partial_repair_used) and not _gap_disagreement_progressed(state)


def _gap_next_step(state: AgentState) -> str:
    """A gap never becomes drawable just because its repair was spent."""
    if replacements := _unreviewed_redraws(state):
        return f"review_panel {replacements[0]}"
    if state.remaining_images() and (ready := _pending_panel_id(state)):
        return f"render_panel {ready}"
    if unreviewed := _unreviewed_panel_id(state):
        return f"review_panel {unreviewed}"
    if redraws := _pending_redraws(state):
        return f"redraw_panel {redraws[0]}"
    if _gap_repair_exhausted(state):
        return "ask_user how to resolve the blocked panels"
    if state.partial_repair_used:
        return "plan_pages to repair the remaining gaps"
    return "plan_pages to repair the gaps once"


def _blocked_panel_refusal(state: AgentState, spec: PagePanelSpec) -> str:
    reason = spec.shot_decision.disagreement
    detail = f" ({reason})" if reason else ""
    exhausted = "repair exhausted; " if _gap_repair_exhausted(state) else ""
    return (
        f"{spec.panel_id} cannot be drawn or redrawn: source shot is incomplete{detail}; "
        f"{exhausted}next: {_gap_next_step(state)}"
    )


def _plan_status(state: AgentState, specs: list[PagePanelSpec]) -> str:
    ready = [s.panel_id for s in specs if not _incomplete(s)]
    gaps = [s.panel_id for s in specs if _incomplete(s)]
    if not ready:
        return "no supported source moments; replan before drawing: " + ", ".join(gaps)
    result = "planned panels: " + ", ".join(ready)
    if not gaps and (next_id := _pending_panel_id(state)):
        result += f"; render_panel {next_id}"
    if gaps:
        result += "; incomplete (blocked): " + ", ".join(gaps)
        if _gap_repair_exhausted(state):
            result += "; repair exhausted"
        elif state.partial_repair_used:
            result += "; finish ready panels before the follow-up gap repair"
        else:
            result += "; finish ready panels before the single gap repair"
        result += f"; next: {_gap_next_step(state)}"
    return result


async def _repair_partial_plan(state: AgentState, chat, specs: list[PagePanelSpec]) -> str:
    """A mixed plan protects ready art even when replan=true was requested."""
    if state.pages is not None:
        _uniquify_panel_ids(state.pages)
        specs = [spec for page in state.pages.pages for spec in page.panels]
    gaps = [s for s in specs if not grounding.panel_frozen(state, s)]
    followup = _gap_disagreement_progressed(state)
    if state.partial_repair_used and not followup:
        reconciled = False
        for spec in gaps:
            if grounding.reconcile_pure_staging_only(state, spec):
                if spec.shot_decision is not None:
                    spec.shot_decision.inputs = grounding.fingerprint(
                        state, spec, spec.shot_decision
                    )
                reconciled = True
        if reconciled:
            remaining = [s for page in state.pages.pages for s in page.panels]
            AgentArtifacts(state).record_plan("page_plan", state.pages.model_dump(mode="json"))
            return _plan_status(state, remaining)
        dropped = _drop_ungrounded_incomplete(state.pages) if state.pages is not None else []
        if dropped:
            known = {spec.panel_id for page in state.pages.pages for spec in page.panels}
            state.panels = [art for art in state.panels if art.panel_id in known]
            remaining = [s for page in state.pages.pages for s in page.panels]
            AgentArtifacts(state).record_plan("page_plan", state.pages.model_dump(mode="json"))
            return _plan_status(state, remaining)
        blocked = ", ".join(s.panel_id for s in gaps)
        return (
            f"gap repair exhausted (already attempted for {blocked}); nothing changed; "
            "replan=true is not applied while blocked gaps remain, to preserve ready art; "
            f"next: {_gap_next_step(state)}"
        )
    try:
        await grounding.ground_shots(state, gaps, chat)
    except grounding.GroundingFailure as exc:
        if exc.malformed and not state.partial_repair_malformed:
            state.partial_repair_malformed = True
            return (
                f"partial repair failed: {exc}; no repair was applied; "
                "plan_pages can retry the gaps once"
            )
        if followup:
            state.partial_repair_followup_used = True
        else:
            state.partial_repair_used = True
        if state.pages is not None:
            await _resolve_ungrounded_orphans(state, state.pages, chat, prune_ungrounded=True)
            specs = [spec for page in state.pages.pages for spec in page.panels]
            state.gap_repair_disagreements = {
                spec.panel_id: (spec.shot_decision.disagreement if spec.shot_decision else "")
                for spec in specs
                if not grounding.panel_frozen(state, spec)
            }
        return f"partial repair failed: {exc}; " + _plan_status(state, specs)
    if followup:
        state.partial_repair_followup_used = True
    else:
        state.partial_repair_used = True
    for spec in gaps:
        if spec.shot_decision and spec.shot_decision.grounded:
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    if state.pages is not None:
        await _resolve_ungrounded_orphans(state, state.pages, chat, prune_ungrounded=True)
        specs = [spec for page in state.pages.pages for spec in page.panels]
        gaps = [s for s in specs if not grounding.panel_frozen(state, s)]
    state.gap_repair_disagreements = {
        spec.panel_id: (spec.shot_decision.disagreement if spec.shot_decision else "")
        for spec in gaps
    }
    for spec in gaps:
        if art := state.panel(spec.panel_id):
            art.consistent = None
            art.reviewed_shot = ""
            state.lettering = [p for p in state.lettering if p.page_id != art.page_id]
    state.structure = None
    AgentArtifacts(state).record_plan("page_plan", state.pages.model_dump(mode="json"))
    return _plan_status(state, specs)


def _degenerate_panel(spec: PagePanelSpec) -> bool:
    """A default ``panel`` id with no cast or shot is a planner placeholder."""
    panel_id = (spec.panel_id or "").strip().casefold()
    if panel_id != "panel":
        return False
    empty_cast = not [name for name in (spec.characters or []) if str(name).strip()]
    empty_shot = not (spec.shot or "").strip()
    empty_action = not (spec.action or "").strip()
    return empty_cast and empty_shot and empty_action


def _drop_degenerate_panels(pages: ComicPagePlanSet) -> None:
    """Keep placeholder panels out of the published plan and image budget."""
    for page in pages.pages:
        page.panels = [spec for spec in page.panels if not _degenerate_panel(spec)]
    pages.pages = [page for page in pages.pages if page.panels]


async def _plan_pages(state: AgentState, chat, *, replan: bool = False) -> str:
    if state.pages and not state.pending_plan:
        published = [s for page in state.pages.pages for s in page.panels]
        frozen = [s for s in published if grounding.panel_frozen(state, s)]
        if published and frozen:
            gaps = [s for s in published if not grounding.panel_frozen(state, s)]
            if gaps:
                return await _repair_partial_plan(state, chat, published)
            return _plan_status(state, published)
        if published and all(grounding.current(state, s) for s in published):
            if 0 < sum(map(_incomplete, published)) < len(published):
                return await _repair_partial_plan(state, chat, published)
            if _gap_repair_exhausted(state) and not replan:
                return _plan_status(state, published)
    if not state.characters and not state.settings:
        return "extract the cast before planning pages"
    text = state.read_text()
    if not text.strip():
        return "read a chapter before planning pages"
    elements = _elements(state)
    target = int(getattr(state, "target_pages", 0) or 0)
    page_rule = ""
    if target:
        floor = max(target * 3, 1)
        page_rule = (
            f"Produce exactly {target} pages, about {PANELS_PER_PAGE} panels per page, "
            f"and at least {floor} panels. Cover the full chapter, spreading beats from "
            "the opening through the close; do not stop at the opening scene. "
        )
    note = (
        page_rule + "Set each panel timeline. Use Name@stage for explicit life stages. "
        "When a character has more than one life stage, write Name@stage on that "
        "panel, inferred from the panel timeline and any stated age or youth cue. "
        "Copy source_beat verbatim for each shot, including who owns any visible body part. "
        "Describe only this scene's source-stated clothing in action; put all "
        "lettering in caption/dialogue/sfx, never in action or setting. "
        "Never mention speech bubbles, dialogue bubbles, word balloons, "
        "thought bubbles, or caption boxes in action or setting. "
        "Every panel is one single continuous scene: do not plan Split:, "
        "split-panel, or inset-panel compositions inside a single panel. "
        "Every page is one continuous scene: do not use split_timeline or a "
        "layout divided by a seam. "
        "Keep each panel to one single physical location and moment: never combine "
        "an exterior vehicle arrival with an interior doorway/room, never place "
        "outdoor motor vehicles inside an indoor hallway or corridor, and match "
        "vehicles and props to the story's era. "
        "Do not specify unrenderable micro-anatomical details such as a bitten "
        "fingernail, and do not require exact bokeh optics such as a fifth "
        "candle's out-of-focus reflection on a cheek.\n" + state.knowledge_notes
    )
    budget = _panel_budget(state)
    inputs = json.dumps(
        [text, elements.model_dump(mode="json"), note, budget, target], sort_keys=True
    )
    digest = hashlib.sha256(inputs.encode()).hexdigest()
    if not replan and state.pending_plan and state.pending_plan.inputs == digest:
        pages = state.pending_plan.pages.model_copy(deep=True)
        _drop_degenerate_panels(pages)
        _uniquify_panel_ids(pages)
    else:
        state.pending_plan = None
        pages = await plan_comic_pages(
            text,
            elements,
            chat=chat,
            lettering=True,
            panel_budget=budget,
            enforce_budget=True,
            extra_user_note=note,
        )
        if not pages.pages or not any(page.panels for page in pages.pages):
            return "planner returned no panels"
        _drop_degenerate_panels(pages)
        _uniquify_panel_ids(pages)
        if not pages.pages or not any(page.panels for page in pages.pages):
            return "planner returned no panels"
        _normalize_plan_captions(pages, text)
        _sanitize_plan_lettering_notes(pages)
        for page in pages.pages:
            page.layout_intent = _one_scene_layout(page.layout_intent)
            _normalize_page_lettering(page, text)
            for spec in page.panels:
                spec.action = _one_scene_action(spec.action)
                spec.resolved_cast = None
                spec.shot_decision = None
                spec.staged_roles = []
        _stamp_plan_stages(state, pages)
        pages = _repack_target_pages(pages, target)
        _sanitize_plan_settings(state, pages)
        planned_count = sum(len(page.panels) for page in pages.pages)
        if target and planned_count < _panel_floor(state) and not replan:
            retry_note = (
                note + " The previous plan under-covered the chapter. "
                f"Return at least {_panel_floor(state)} panels spanning the full chapter."
            )
            pages = await plan_comic_pages(
                text,
                elements,
                chat=chat,
                lettering=True,
                panel_budget=budget,
                enforce_budget=True,
                extra_user_note=retry_note,
            )
            if pages.pages and any(page.panels for page in pages.pages):
                _drop_degenerate_panels(pages)
                _uniquify_panel_ids(pages)
                _normalize_plan_captions(pages, text)
                _sanitize_plan_lettering_notes(pages)
                for page in pages.pages:
                    page.layout_intent = _one_scene_layout(page.layout_intent)
                    _normalize_page_lettering(page, text)
                    for spec in page.panels:
                        spec.action = _one_scene_action(spec.action)
                        spec.resolved_cast = None
                        spec.shot_decision = None
                        spec.staged_roles = []
                _stamp_plan_stages(state, pages)
                pages = _repack_target_pages(pages, target)
                _sanitize_plan_settings(state, pages)
        state.pending_plan = PendingPlan(inputs=digest, pages=pages.model_copy(deep=True))
    for page in pages.pages:
        page.layout_intent = _one_scene_layout(page.layout_intent)
        for spec in page.panels:
            spec.action = _one_scene_action(spec.action)
    _stamp_plan_stages(state, pages)
    _uniquify_panel_ids(pages)
    pages = _repack_target_pages(pages, target)
    _sanitize_plan_settings(state, pages)
    specs = [spec for page in pages.pages for spec in page.panels]
    try:
        await grounding.ground_shots(state, specs, chat)
    except grounding.GroundingFailure as exc:
        for spec in specs:
            if spec.shot_decision and spec.shot_decision.grounded:
                spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
        if state.pending_plan is not None:
            state.pending_plan.pages = pages.model_copy(deep=True)
        return f"grounding failed: {exc}; draft saved, retry plan_pages or use replan=true"
    await _resolve_ungrounded_orphans(state, pages, chat)
    specs = [spec for page in pages.pages for spec in page.panels]
    _keep_existing_plans(state, pages)
    state.pending_plan = None
    for spec in specs:
        if spec.shot_decision and spec.shot_decision.grounded:
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    AgentArtifacts(state).record_plan("page_plan", pages.model_dump(mode="json"))
    plan = _plan_status(state, specs)
    if state.knowledge_refs:
        titles = ", ".join(ref.title for ref in state.knowledge_refs)
        plan += f" (scene knowledge injected: {titles})"
    return plan


def _keep_existing_plans(state: AgentState, pages: ComicPagePlanSet) -> None:
    """Keep the art already drawn for panels that survived the new plan."""
    known = {spec.panel_id for page in pages.pages for spec in page.panels}
    state.pages = pages
    state.partial_repair_used = False
    state.partial_repair_malformed = False
    state.partial_repair_followup_used = False
    state.gap_repair_disagreements = {}
    state.panels = [art for art in state.panels if art.panel_id in known]
    for art in state.panels:
        if not art.redraw_requested:
            art.consistent = None
        art.reviewed_shot = ""
    # A new plan re-stages the page, so any earlier lettered projection is stale.
    state.lettering = []
    state.structure = None


async def _render(
    state: AgentState, image, panel_id: str, note: str, *, redraw: bool, chat=None
) -> str:
    if not panel_id:
        panel_id = _pending_panel_id(state) if not redraw else ""
    if not panel_id:
        return "pass a panel_id" if redraw else "nothing left to draw"
    found = _find_spec(state, panel_id)
    if found is None and not redraw:
        pending = _pending_panel_id(state)
        if pending:
            panel_id = pending
            found = _find_spec(state, panel_id)
    if found is None:
        return f"unknown panel {panel_id}"
    panel_id = found[1].panel_id
    page, spec = found
    _repair_exhausted_incomplete(state, spec)
    if _incomplete(spec):
        return _blocked_panel_refusal(state, spec)
    unreviewed_redraws = _unreviewed_redraws(state)
    if unreviewed_redraws:
        return (
            "review "
            + ", ".join(unreviewed_redraws)
            + " after its redraw before drawing or redrawing another panel; "
            "a replacement image needs its own inspection"
        )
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
        if refusal := _redraw_refusal(state, panel_id, art):
            return refusal
    elif art.path:
        return f"{panel_id} is already drawn; review it or redraw it"
    message = await _draw(state, image, spec, art, note, chat=chat)
    if not message.startswith("drew "):
        return message
    if redraw:
        art.redraws += 1
    remaining = state.remaining_chats()
    review_ready = remaining is None or remaining >= 2 + _review_reserve(state, panel_id)
    if chat is not None and review_ready:
        result = f"{message}; {await _review(state, chat, panel_id)}"
        if not _undrawn_ready(state):
            extras = []
            seen = {panel_id}
            while other := _unreviewed_panel_id(state):
                if other in seen:
                    break
                left = state.remaining_chats()
                if left is not None and left < 2:
                    break
                seen.add(other)
                extras.append(await _review(state, chat, other))
            if extras:
                result += "; " + "; ".join(extras)
        if not redraw and art.consistent:
            chained = [result]
            while ready := _undrawn_ready(state):
                left = state.remaining_chats()
                if left is not None and left < 2:
                    break
                if not state.remaining_images():
                    break
                nxt = ready[0]
                chained.append(await _render(state, image, nxt, "", redraw=False, chat=chat))
                peer = state.panel(nxt)
                if peer is None or peer.consistent is not True:
                    break
            return "; ".join(chained)
        return result
    if ready := _undrawn_ready(state):
        return f"{message}; unreviewed; render_panel {ready[0]} before spending chat on review"
    return message + "; it is unreviewed until review_panel runs on it"


_ADULT_ROLE_SCENE = re.compile(
    r"(?i)\b(?:woman|mother|widow|mourning|grieving|thirty)\b"
    r"|三十|寡妇|母亲|女人|守丧|孝服"
)
_TWEEN_SUBJECT = re.compile(
    r"(?i)\b(?:thirteen|fourteen|fifteen|13|14|15)(?:-year-old)?\b"
    r"|\b(?:teen|schoolgirl)\b|女孩|十三岁|尚未长成"
)
_YOUTH_SUBJECT = re.compile(
    r"(?i)\b(?:child|girl|boy|teen|thirteen-year-old|13-year-old|"
    r"fourteen-year-old|fifteen-year-old)\b|女孩|男孩|小孩|十三岁|尚未长成"
)


def _panel_stage_blob(spec: PagePanelSpec, person: PanelPerson) -> str:
    return " ".join(
        part
        for part in (
            spec.action,
            spec.source_beat,
            spec.shot_decision.action if spec.shot_decision is not None else "",
            person.label,
            person.face,
            person.identity,
            person.outfit,
        )
        if part
    )


def _panel_depicts_adult_role(spec: PagePanelSpec, person: PanelPerson) -> bool:
    action = " ".join(
        part
        for part in (
            spec.action,
            spec.source_beat,
            spec.shot_decision.action if spec.shot_decision is not None else "",
        )
        if part
    )
    if person.age is not None and person.age < 20:
        return False
    if _YOUTH_SUBJECT.search(action):
        return False
    return bool(_ADULT_ROLE_SCENE.search(_panel_stage_blob(spec, person)))


def _tween_schoolgirl_stage(spec: PagePanelSpec, person: PanelPerson) -> bool:
    """A 13–15-year-old girl can be planned @child and drawn teen."""
    if person.age is not None:
        return 11 <= person.age <= 15
    return bool(_TWEEN_SUBJECT.search(_panel_stage_blob(spec, person)))


def _expected_panel_stage(
    state: AgentState, spec: PagePanelSpec | None, name: str, person: PanelPerson
) -> str:
    """Keep a resolved adult or tween stage when the panel itself supports it.

    A stale planned @child/@teen tag still outranks a wrongly resolved adult
    on a past youth action such as ``The teen girl stands at the gate.``
    """
    if spec is None:
        return person.stage or ""
    timeline = grounding._panel_timeline(spec, spec.shot_decision)
    planned = grounding._planned_stages(spec, grounding._name_index(state)).get(name) or ""
    resolved = person.stage or ""
    override = grounding.action_stage_override(state, spec, name, shot=spec.shot_decision)
    if planned and resolved and planned == resolved:
        return resolved
    if resolved == "adult" and override == "adult":
        return "adult"
    if resolved == "adult" and _panel_depicts_adult_role(spec, person):
        return "adult"
    if (
        planned in {"child", "teen"}
        and resolved in {"child", "teen"}
        and _tween_schoolgirl_stage(spec, person)
    ):
        return resolved
    if timeline == "past" and planned in {"child", "teen"}:
        if grounding._is_adult_only_in_past(state, name):
            return "adult"
        return planned
    past_young = grounding._past_young_stage(state, name, timeline)
    if timeline == "past" and past_young and planned not in {"adult", "elder"}:
        return planned or past_young
    if (
        planned in {"child", "teen"}
        and grounding._young_stage_holds(state, name, planned)
        and override != "adult"
    ):
        return planned
    return resolved


def _planned_stage_conflict(expected: str, observation: VisiblePerson) -> bool:
    if expected not in {"child", "teen"}:
        return False
    stage = (observation.apparent_stage or "").casefold().strip()
    if stage in {"adult", "elder"}:
        return True
    raw_age = observation.apparent_age
    ages: list[int] = []
    if isinstance(raw_age, int):
        ages = [raw_age]
    elif isinstance(raw_age, str):
        ages = [int(token) for token in re.findall(r"\d{1,3}", raw_age)]
    return bool(ages) and min(ages) >= 20


def _inventory_confirms_stages(
    shot: ShotDecision,
    visible: list[VisiblePerson],
    state: AgentState,
    spec: PagePanelSpec | None = None,
) -> bool:
    """True when every named subject is inventoried at the grounded stage."""
    seen: dict[str, VisiblePerson] = {}
    for person in visible:
        if is_reflection(person):
            continue
        key = _inventory_name(person.name, shot, state)
        if key:
            seen[key] = person
    if seen.keys() != shot.people.keys():
        return False
    for name, person in shot.people.items():
        observation = seen[name]
        peers = [other for other_name, other in shot.people.items() if other_name != name]
        expected = _expected_panel_stage(state, spec, name, person)
        judged = (
            person
            if not expected or expected == person.stage
            else person.model_copy(update={"stage": expected})
        )
        shot_action = shot.action or (spec.action if spec is not None else "")
        if appearance_conflict(
            judged,
            observation,
            faceless=faceless_detail(shot.action or ""),
            peers=peers,
            action=shot_action,
        ):
            return False
        if _planned_stage_conflict(expected, observation):
            return False
        stage = (observation.apparent_stage or "").casefold().strip()
        wanted = expected or person.stage
        if wanted and stage not in {wanted}:
            if _elderly_adult_compatible(
                judged,
                observation,
                _normalized_life_stage(stage),
                _age_range(str(observation.apparent_age)),
            ):
                continue
            if not tween_stages_compatible(judged, stage, peers, action=shot_action):
                return False
    return True


def _synthesize_visible_action(visible_people) -> str:
    """Build a fallback visible_action from per-person observations when top-level is blank."""
    has_action = any(
        (getattr(person, "action", "") or "").strip()
        for person in visible_people
        if not is_reflection(person)
    )
    if not has_action:
        return ""
    parts: list[str] = []
    for person in visible_people:
        if is_reflection(person):
            continue
        name = (getattr(person, "name", "") or "").strip()
        act = (getattr(person, "action", "") or "").strip()
        face = (getattr(person, "face", "") or "").strip()
        detail = act or face
        if not detail:
            continue
        parts.append(f"{name}: {detail}" if name else detail)
    return "; ".join(parts)


async def _compare_art(
    state: AgentState, chat, spec: PagePanelSpec, art: PanelArt, image: str, *, reserve: int = 0
) -> PanelReview:
    """Inspect the same pixels twice against a frozen decision. Never restage in review."""
    shot = ensure_shot(state, spec)
    _sync_shot_framing(state, spec)
    shot = spec.shot_decision or shot
    report = await _review_image(chat, state, art, image=image, reserve=reserve)
    if (
        report.action_consistent is True
        and not (report.visible_action or "").strip()
        and report.visible_people
    ):
        synthesized = _synthesize_visible_action(report.visible_people)
        if synthesized:
            report.visible_action = synthesized
    inventory = report.model_dump(include={"visible_people", "visible_action"})
    camera = camera_view(shot)
    contract = _panel_contract(state, spec, camera)
    drawn_action, drawn_setting, _ = _drawn_surface(spec, camera)
    blank = contract.is_blank_paper
    if not _cigar_belongs(spec):
        drawn_action = _strip_unplanned_cigar(drawn_action, "")
    if blank:
        drawn_action = _blank_paper_review_text(drawn_action)
        drawn_setting = _blank_paper_review_text(drawn_setting)
    camera.action = drawn_action
    camera.setting = drawn_setting
    camera.action = _camera_action(spec, camera)
    camera.blank_paper = blank
    _sync_sportswear_outfit(spec, camera)
    inspect_camera = _resolve_shot_appearance(state, camera, spec) or camera
    _sync_sportswear_outfit(spec, inspect_camera)
    if _omit_extreme_close_outfit(spec):
        for person in inspect_camera.people.values():
            person.outfit = ""
        for person in camera.people.values():
            person.outfit = ""
    inspect_camera.blank_paper = blank
    inspection = await inspect_panel(
        chat, image, inspect_camera, inventory, state=state, reserve=reserve
    )
    if contract.is_written_paper:
        inspection.defects = [
            defect
            for defect in inspection.defects
            if "marks on a required blank surface" not in (defect or "").casefold()
        ]
        report.issues = [
            issue
            for issue in report.issues
            if "marks on a required blank surface" not in (issue or "").casefold()
        ]
    inspection.readable_text = _readable_strings(inspection.readable_text)
    report.readable_text = _readable_strings(report.readable_text)
    clock_context = (
        *inspection.defects,
        *report.issues,
        report.note or "",
        report.visible_action or "",
    )
    inspection.readable_text = _drop_clock_face_numerals(inspection.readable_text, *clock_context)
    report.readable_text = _drop_clock_face_numerals(report.readable_text, *clock_context)
    if _clock_numeral_context(*clock_context, *inspection.readable_text, *report.readable_text):
        inspection.defects = [
            defect for defect in inspection.defects if not _clock_numeral_only_defect(defect)
        ]
        report.issues = [issue for issue in report.issues if not _clock_numeral_only_defect(issue)]
    _apply_decorative_cursive_exemption(spec, art.prompt, report, inspection)
    _apply_newspaper_print_exemption(spec, art.prompt, report, inspection)
    hands_crop = _hands_only_panel(spec, camera.action, spec.action, report.visible_action)
    stationery = _stationery_panel(spec, art.prompt)
    stated_outfit = next((person.outfit for person in camera.people.values() if person.outfit), "")
    if hands_crop:
        inspection.defects = [
            defect for defect in inspection.defects if not _hands_only_review_noise(defect)
        ]
        report.issues = [issue for issue in report.issues if not _hands_only_review_noise(issue)]
        if report.note and _hands_only_review_noise(report.note) and ";" not in report.note:
            report.note = ""
        elif report.note:
            report.note = "; ".join(
                part.strip()
                for part in re.split(r"[;；]", report.note)
                if part.strip() and not _hands_only_review_noise(part)
            )
        inspection.people_match = True
        report.missing_named = False
        complaint = " ".join(
            part
            for part in (report.note, report.visible_action, *report.issues, *inspection.defects)
            if part
        )
        if _hands_only_review_noise(complaint) or re.search(
            r"(?i)two-handed|two hands|both hands|single (?:right |left )?hand",
            complaint,
        ):
            report.action_consistent = True
            inspection.action_matches = True
            inspection.observations_match = True
    if stationery:
        inspection.defects = [
            defect for defect in inspection.defects if not _stationery_script_complaint(defect)
        ]
        report.issues = [
            issue for issue in report.issues if not _stationery_script_complaint(issue)
        ]
        if report.note:
            kept_note = [
                part.strip()
                for part in re.split(r"[;；]", report.note)
                if part.strip() and not _stationery_script_complaint(part)
            ]
            report.note = "; ".join(kept_note)
        if not inspection.readable_text and not report.readable_text:
            report.latin_handwriting = False
            inspection.handwriting = None
            report.issues = [
                issue
                for issue in report.issues
                if "readable text not required" not in issue.casefold()
                and "latin cursive handwriting" not in issue.casefold()
            ]
    all_stated_outfits = " ; ".join(
        person.outfit for person in camera.people.values() if person.outfit
    )
    pre_underlayer_defects = list(inspection.defects)
    inspection.defects = [
        defect
        for defect in inspection.defects
        if not _period_underlayer_complaint(defect, all_stated_outfits)
        and not _unstated_underlayer_observation_noise(defect, camera)
    ]
    if pre_underlayer_defects and not inspection.defects:
        inspection.observations_match = True
        if (
            inspection.cast_supported
            and report.extra_person is not True
            and report.missing_named is not True
        ):
            inspection.people_match = True
    report.issues = [
        issue
        for issue in report.issues
        if not _period_underlayer_complaint(issue, all_stated_outfits)
        and not _unstated_underlayer_observation_noise(issue, camera)
    ]
    if report.note and (
        _period_underlayer_complaint(report.note, all_stated_outfits)
        or _unstated_underlayer_observation_noise(report.note, camera)
    ):
        report.note = ""
    public_wide = wide_public_shot(camera, camera.action, camera.setting)
    extras = [
        person
        for person in report.visible_people
        if not is_reflection(person) and not _inventory_name(person.name, camera, state)
    ]
    extras_blob = f"{camera.action} {camera.setting} {spec.action}"
    background_action = action_background_extras(camera.action, camera.setting, spec.action)
    supporting_action = action_supporting_figures(camera.action, camera.setting, spec.action)
    atmosphere_only = bool(
        extras
        and (
            (public_wide and all(is_distant_atmosphere(person) for person in extras))
            or (
                background_action
                and all(
                    is_distant_atmosphere(person) or is_action_background_extra(person, extras_blob)
                    for person in extras
                )
            )
            or (
                supporting_action
                and all(
                    is_distant_atmosphere(person)
                    or is_action_background_extra(person, extras_blob)
                    or is_action_supporting_figure(person, extras_blob)
                    for person in extras
                )
            )
        )
    )
    if atmosphere_only:
        report.extra_person = False
    companion_blob = " ".join(part for part in (camera.action, spec.action, camera.setting) if part)
    if (
        report.extra_person
        and camera.people
        and action_stages_unnamed_companion(companion_blob)
        and not shot_accounts_for_staged_child(camera)
    ):
        named_seen = {
            _inventory_name(person.name, camera, state)
            for person in report.visible_people
            if not is_reflection(person)
        }
        unnamed_seen = [
            person
            for person in report.visible_people
            if not is_reflection(person) and _inventory_name(person.name, camera, state) is None
        ]
        if set(camera.people) <= named_seen and len(unnamed_seen) <= 1:
            report.extra_person = False
            report.issues = [
                issue
                for issue in report.issues
                if "extra person" not in (issue or "").casefold()
                and "additional person" not in (issue or "").casefold()
                and "unconfirmed cast" not in (issue or "").casefold()
            ]
    extra_complaint = " ".join(part for part in (report.note, *report.issues) if part)
    resolved_named_as_extra = any(name and name in extra_complaint for name in camera.people)
    visible_keys = [
        _inventory_name(person.name, camera, state)
        for person in report.visible_people
        if not is_reflection(person)
    ]
    if (
        report.extra_person
        and resolved_named_as_extra
        and visible_keys
        and all(key in camera.people for key in visible_keys)
    ):
        report.extra_person = False
        report.issues = [
            issue
            for issue in report.issues
            if "extra person" not in (issue or "").casefold()
            and "unconfirmed cast" not in (issue or "").casefold()
            and "outside the planned cast" not in (issue or "").casefold()
        ]
    dropped_stage_claims = False
    if _inventory_confirms_stages(camera, report.visible_people, state, spec):
        kept_defects = [defect for defect in inspection.defects if not stage_claim_defect(defect)]
        dropped_stage_claims = kept_defects != inspection.defects
        inspection.defects = kept_defects
        report.issues = [issue for issue in report.issues if not stage_claim_defect(issue)]
        if report.note and stage_claim_defect(report.note):
            report.note = ""
        if dropped_stage_claims:
            report.stage_consistent = True
            if report.age_consistent is False:
                report.age_consistent = True
    if any((person.stage or "") in YOUNG for person in camera.people.values()):
        inspection.defects = [
            defect for defect in inspection.defects if not stage_claim_defect(defect)
        ]
        report.issues = [issue for issue in report.issues if not stage_claim_defect(issue)]
    if not inspection.readable_text and not report.readable_text:
        report.issues = [
            issue for issue in report.issues if not _unsubstantiated_readable_text_defect(issue)
        ]
        if report.note:
            kept_note = [
                part.strip()
                for part in re.split(r"[;；]", report.note)
                if part.strip() and not _unsubstantiated_readable_text_defect(part)
            ]
            report.note = "; ".join(kept_note)
    raw_defects = list(inspection.defects)
    printed_prop = _printed_prop_text(camera.action, camera.setting, camera.source_beat)
    inspection.defects = [
        defect
        for defect in inspection.defects
        if not _omitted_source_prop(defect, camera)
        and not _indecipherable_mark_defect(defect)
        and not (
            not inspection.readable_text
            and not report.readable_text
            and _unsubstantiated_readable_text_defect(defect)
        )
        and not _decorative_cursive_text(defect)
        and not (
            _prompt_requests_decorative_cursive_lines(spec, art.prompt)
            and _decorative_cursive_script_complaint(defect)
        )
        and not (public_wide and atmosphere_defect(defect))
        and not (
            action_background_extras(camera.action, camera.setting, spec.action)
            and authorized_background_defect(
                defect,
                " ".join(part for part in (camera.action, camera.setting, spec.action) if part),
            )
        )
        and not (
            action_supporting_figures(camera.action, camera.setting, spec.action)
            and authorized_supporting_defect(
                defect,
                " ".join(part for part in (camera.action, camera.setting, spec.action) if part),
            )
        )
        and not (printed_prop and not inspection.readable_text and _legible_text_demand(defect))
        and not (
            partial_edge_reach(camera.action, spec.action, camera.setting)
            and "visible inventory does not confirm exactly the depicted people"
            in (defect or "").casefold()
        )
        and not (
            not camera.people
            and not report.visible_people
            and "visible inventory does not confirm exactly the depicted people"
            in (defect or "").casefold()
        )
        and not (hands_crop and _hands_only_review_noise(defect))
        and not (stationery and _stationery_script_complaint(defect))
        and not micro_detail_review_noise(defect)
        and not _period_underlayer_complaint(defect, all_stated_outfits)
        and not _unstated_underlayer_observation_noise(defect, camera)
        and not (
            "visible outfit contradicts" in (defect or "").casefold()
            and _outfit_semantically_matches(
                stated_outfit,
                next((person.outfit for person in report.visible_people if person.outfit), ""),
            )
        )
        and not (
            _extreme_wide_shot(state, camera, spec)
            and _extreme_wide_minor_outfit_defect(defect)
            and report.appearance_consistent is not False
            and not _extreme_wide_outfit_blatant(
                next((person.outfit for person in camera.people.values() if person.outfit), ""),
                next((person.outfit for person in report.visible_people if person.outfit), ""),
            )
        )
        and keep_review_defect(
            defect,
            {
                "gender_consistent": report.gender_consistent,
                "age_consistent": report.age_consistent,
                "stage_consistent": report.stage_consistent,
                "missing_named": report.missing_named,
                "extra_person": report.extra_person,
                "latin_handwriting": report.latin_handwriting,
                "action_consistent": report.action_consistent,
                "age": next(
                    (person.age for person in camera.people.values() if person.age is not None),
                    None,
                ),
                "stage": next(
                    (person.stage for person in camera.people.values() if person.stage),
                    "",
                ),
            },
        )
    ]
    if raw_defects and not inspection.defects:
        if all(_omitted_source_prop(defect, camera) for defect in raw_defects):
            inspection.action_matches = True
            inspection.observations_match = True
        elif all(
            _unstated_underlayer_observation_noise(defect, camera)
            or _period_underlayer_complaint(defect, all_stated_outfits)
            for defect in raw_defects
        ):
            inspection.observations_match = True
            if (
                inspection.cast_supported
                and report.extra_person is not True
                and report.missing_named is not True
            ):
                inspection.people_match = True
        if printed_prop and all(_legible_text_demand(defect) for defect in raw_defects):
            inspection.action_matches = True
            inspection.observations_match = True
            if report.action_consistent is False:
                report.action_consistent = True
        if all(
            _indecipherable_mark_defect(defect)
            or (
                not inspection.readable_text
                and not report.readable_text
                and _unsubstantiated_readable_text_defect(defect)
            )
            for defect in raw_defects
        ):
            inspection.observations_match = True
        if (
            _extreme_wide_shot(state, camera, spec)
            and report.appearance_consistent is not False
            and not _extreme_wide_outfit_blatant(
                next((person.outfit for person in camera.people.values() if person.outfit), ""),
                next((person.outfit for person in report.visible_people if person.outfit), ""),
            )
            and all(_extreme_wide_minor_outfit_defect(defect) for defect in raw_defects)
        ):
            inspection.observations_match = True
            inspection.people_match = True
        if raw_defects and all(micro_detail_review_noise(defect) for defect in raw_defects):
            inspection.action_matches = True
            inspection.observations_match = True
            if report.action_consistent is False:
                report.action_consistent = True
            report.issues = [
                issue for issue in report.issues if not micro_detail_review_noise(issue)
            ]
        if _prompt_requests_decorative_cursive_lines(spec, art.prompt) and all(
            _decorative_cursive_script_complaint(defect)
            or _cursive_only_readable_complaint(defect)
            or _decorative_cursive_text(defect)
            for defect in raw_defects
        ):
            inspection.observations_match = True
            inspection.people_match = True
        extras_blob = " ".join(
            part for part in (camera.action, camera.setting, spec.action) if part
        )
        if (public_wide or background_action or supporting_action) and all(
            atmosphere_defect(defect)
            or authorized_background_defect(defect, extras_blob)
            or authorized_supporting_defect(defect, extras_blob)
            or _omitted_source_prop(defect, camera)
            or _indecipherable_mark_defect(defect)
            for defect in raw_defects
        ):
            inspection.cast_supported = True
            inspection.people_match = True
            inspection.observations_match = True
    if atmosphere_only and not inspection.defects:
        inspection.cast_supported = True
        inspection.people_match = True
    if dropped_stage_claims and not inspection.defects:
        inspection.cast_supported = True
        inspection.people_match = True
        inspection.observations_match = True
    if partial_edge_reach(camera.action, spec.action, camera.setting) and not inspection.defects:
        inspection.cast_supported = True
        inspection.people_match = True
        inspection.observations_match = True
    hands_hold_prop = _visible_hands_hold_prop(report, inspection)
    if (hands_crop or _prop_focus_extreme_close(spec)) and hands_hold_prop:
        inspection.defects = [
            defect for defect in inspection.defects if not _hands_only_review_noise(defect)
        ]
        report.issues = [issue for issue in report.issues if not _hands_only_review_noise(issue)]
        inspection.cast_supported = True
        inspection.people_match = True
        report.missing_named = False
    if hands_crop and not inspection.defects:
        inspection.cast_supported = True
        inspection.people_match = True
        inspection.observations_match = True
    if stationery and not inspection.defects and not inspection.readable_text:
        inspection.observations_match = True
    report.issues = [issue for issue in report.issues if not micro_detail_review_noise(issue)]
    if report.note and micro_detail_review_noise(report.note):
        report.note = ""
    micro_items = [item for item in (*(raw_defects or []), *(report.issues or [])) if item]
    if (
        report.action_consistent is False
        and micro_items
        and not inspection.defects
        and all(micro_detail_review_noise(item) for item in micro_items)
    ):
        report.action_consistent = True
        inspection.action_matches = True
    if (
        raw_defects
        and not inspection.defects
        and all(
            not keep_review_defect(
                defect,
                {
                    "gender_consistent": report.gender_consistent,
                    "age_consistent": report.age_consistent,
                    "stage_consistent": report.stage_consistent,
                    "missing_named": report.missing_named,
                    "extra_person": report.extra_person,
                    "latin_handwriting": report.latin_handwriting,
                    "action_consistent": report.action_consistent,
                    "age": next(
                        (person.age for person in camera.people.values() if person.age is not None),
                        None,
                    ),
                    "stage": next(
                        (person.stage for person in camera.people.values() if person.stage),
                        "",
                    ),
                },
            )
            for defect in raw_defects
        )
    ):
        inspection.observations_match = True
        inspection.people_match = True
    action_contradiction = _observed_action_contradicts_shot(
        camera.action or spec.action,
        report.visible_action,
        report.note,
        cast_count=len(camera.people),
    )
    if action_contradiction:
        report.action_consistent = False
    elif report.action_consistent is False:
        raw_action_prose = " ".join(
            part for part in (report.note, *report.issues, *inspection.defects) if part
        )
        direct_contradiction = bool(_DIRECT_ACTION_CONTRADICTION_RE.search(raw_action_prose))
        affirmed = _observation_affirms_action(
            camera.action or spec.action, report.visible_action, report.visible_people
        )
        if affirmed and not direct_contradiction:
            report.action_consistent = True
            inspection.action_matches = True
            inspection.observations_match = True
            report.issues = [
                issue
                for issue in report.issues
                if "contradict" not in issue.casefold() and "not supported" not in issue.casefold()
            ]
            if report.note and (
                "contradict" in report.note.casefold() or "not supported" in report.note.casefold()
            ):
                report.note = ""
    defects = report._defects
    issues = inventory_issues(
        camera,
        report.visible_people,
        report.visible_action,
        inspection,
        state=state,
        categories=defects,
    )
    prose = "; ".join([report.note, *report.issues, *inspection.defects])
    if printed_prop and not inspection.readable_text:
        prose = "; ".join(
            part
            for part in (report.note, *report.issues, *inspection.defects)
            if part and not _legible_text_demand(part)
        )
    if _apply_decorative_cursive_exemption(spec, art.prompt, report, inspection):
        prose = "; ".join(
            part
            for part in (report.note, *report.issues, *inspection.defects)
            if part
            and not _cursive_only_readable_complaint(part)
            and not _decorative_cursive_text(part)
            and not (
                _prompt_requests_decorative_cursive_lines(spec, art.prompt)
                and _decorative_cursive_script_complaint(part)
            )
            and not (stationery and _stationery_script_complaint(part))
            and not (hands_crop and _hands_only_review_noise(part))
            and not _period_underlayer_complaint(part, stated_outfit)
        )
    if _apply_newspaper_print_exemption(spec, art.prompt, report, inspection):
        prose = "; ".join(
            part
            for part in (report.note, *report.issues, *inspection.defects)
            if part and not _newspaper_print_complaint(part)
        )
    stationery_only = (
        stationery
        and not inspection.readable_text
        and (
            not prose
            or _stationery_script_complaint(prose)
            or all(
                _stationery_script_complaint(part) or _cursive_only_readable_complaint(part)
                for part in re.split(r"[;；]", prose)
                if part.strip()
                and re.search(r"(?i)readable|legible|text|handwriting|cursive|script", part)
            )
        )
    )
    if inspection.readable_text or (
        not stationery_only and has_unplanned_text(prose, report.readable_text, set())
    ):
        defects.add("readable_text")
        issues.append("readable text in unlettered art")
    observed = "; ".join(
        part for part in (report.note, report.visible_action, *report.issues) if part
    )
    cjk_or_abstract = bool(
        re.search(
            r"(?i)\b(?:cjk|chinese-style|chinese style|abstract)\b"
            r"|汉字|中文|毛笔",
            observed,
        )
    ) and not _has_unnegated_match(_LATIN_HANDWRITING_NOTE_RE, observed)
    if inspection.handwriting == "latin_cursive":
        report.latin_handwriting = True
    elif inspection.handwriting in {"cjk", "abstract"}:
        report.latin_handwriting = False
    elif inspection.handwriting is None and cjk_or_abstract:
        report.latin_handwriting = False
    if stationery and not inspection.readable_text:
        report.latin_handwriting = False
    written_ink_page = _written_letter_shot(spec) or _handwritten_ink_page(spec)
    if written_ink_page:
        issues[:] = [
            issue
            for issue in issues
            if "marks on a required blank surface" not in (issue or "").casefold()
        ]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if "marks on a required blank surface" not in (defect or "").casefold()
        ]
        if not inspection.readable_text and not report.readable_text:
            issues[:] = [
                issue
                for issue in issues
                if "readable text in unlettered art" not in (issue or "").casefold()
            ]
            report.issues = [
                issue
                for issue in report.issues
                if "readable text in unlettered art" not in (issue or "").casefold()
            ]
    elif (
        _unlettered_paper_closeup(spec)
        and camera.blank_paper
        and inspection.handwriting in {None, "abstract"}
        and not inspection.readable_text
        and not report.readable_text
    ):
        issues[:] = [
            issue
            for issue in issues
            if "marks on a required blank surface" not in (issue or "").casefold()
        ]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if "marks on a required blank surface" not in (defect or "").casefold()
        ]
        report.issues = [
            issue
            for issue in report.issues
            if "marks on a required blank surface" not in (issue or "").casefold()
        ]
    elif inspection.handwriting is not None and camera.blank_paper:
        defects.add("blank_surface_marks")
        issues.append("marks on a required blank surface")
    if (
        report.latin_handwriting
        and _cjk_source(state)
        and not printed_prop
        and not _prompt_requests_decorative_cursive_lines(spec, art.prompt)
        and not stationery
    ):
        defects.add("handwriting_script")
        issues.append("wrong handwriting script")
    known_life = any(person.stage or person.age is not None for person in camera.people.values())
    if known_life:
        explicit_stage_keys = {
            _inventory_name(person.name, camera, state)
            for person in report.visible_people
            if not is_reflection(person)
        }
        explicit_stage_keys.discard(None)
        for visible in report.visible_people:
            if is_reflection(visible):
                continue
            key = _inventory_name(visible.name, camera, state)
            if (
                key is None
                and len(camera.people) == 1
                and not explicit_stage_keys
                and len(report.visible_people) == 1
            ):
                key = next(iter(camera.people))
            if key is None or key not in camera.people:
                continue
            peers = [other for other_name, other in camera.people.items() if other_name != key]
            expected = _expected_panel_stage(state, spec, key, camera.people[key])
            judged = (
                camera.people[key]
                if not expected or expected == camera.people[key].stage
                else camera.people[key].model_copy(update={"stage": expected})
            )
            conflict = appearance_conflict(
                judged,
                visible,
                faceless=faceless_detail(camera.action or ""),
                peers=peers,
                action=camera.action or spec.action,
            )
            if not conflict and _planned_stage_conflict(expected, visible):
                conflict = "stage"
            if conflict and (report.age_consistent is None or expected in {"child", "teen"}):
                report.age_consistent = False
                if conflict == "stage":
                    report.stage_consistent = False
                issues.append(f"{key}: visible {conflict} contradicts the shot")
                defects.add(f"{conflict}_conflict")
    if report.action_consistent is None and (camera.action or "").strip():
        observed = (report.visible_action or "").strip()
        if not inspection.action_matches or not observed:
            report.action_consistent = False
    if (
        printed_prop
        and not inspection.readable_text
        and _legible_text_demand(
            " ".join(part for part in (report.note, *report.issues, *raw_defects) if part)
        )
    ):
        report.action_consistent = True
        inspection.action_matches = True
        inspection.observations_match = True
    if action_contradiction:
        report.action_consistent = False
        defects.add("action_or_framing_mismatch")
        issues.append(action_contradiction)
    elif report.action_consistent is False:
        defects.add("action_or_framing_mismatch")
        issues.append("the observed action contradicts the shot")
    issues.extend(_look_lock_issues(state, camera, report.visible_people, spec=spec))
    if hands_crop:
        issues[:] = [issue for issue in issues if not _hands_only_review_noise(issue)]
    issues[:] = [
        issue
        for issue in issues
        if not _period_underlayer_complaint(issue, all_stated_outfits)
        and not _unstated_underlayer_observation_noise(issue, camera)
    ]
    stated_seen = next((person.outfit for person in camera.people.values() if person.outfit), "")
    observed_seen = next(
        (person.outfit for person in report.visible_people if person.outfit),
        "",
    )
    _drop_matched_outfit_complaints(issues, report, inspection, stated_seen, observed_seen)
    if _extreme_wide_shot(state, camera, spec):
        stated = stated_seen
        observed = observed_seen
        if not _extreme_wide_outfit_blatant(stated, observed):
            issues[:] = [issue for issue in issues if not _extreme_wide_minor_outfit_defect(issue)]
            if report.note and _extreme_wide_minor_outfit_defect(report.note):
                report.note = ""
            report.issues = [
                issue for issue in report.issues if not _extreme_wide_minor_outfit_defect(issue)
            ]
    if report.age_consistent is False and numeric_age_reject_is_spurious(
        camera, report.visible_people, state=state
    ):
        report.age_consistent = True
    if report.gender_consistent is False or report.age_consistent is False:
        issues.append("reported identity or age conflict")
    if report.stage_consistent is False:
        issues.append("reported stage conflict")
    if atmosphere_only:
        report.extra_person = False
    extra_complaint = " ".join(part for part in (report.note, *report.issues, *issues) if part)
    resolved_named_as_extra = any(name and name in extra_complaint for name in camera.people)
    visible_keys = [
        _inventory_name(person.name, camera, state)
        for person in report.visible_people
        if not is_reflection(person)
    ]
    if (
        report.extra_person
        and resolved_named_as_extra
        and visible_keys
        and all(key in camera.people for key in visible_keys)
    ):
        report.extra_person = False
    if hands_crop:
        report.missing_named = False
        issues[:] = [
            issue
            for issue in issues
            if "missing or replaced" not in issue.casefold()
            and "unconfirmed cast" not in issue.casefold()
        ]
    if report.extra_person or report.missing_named:
        defects.add("cast_mismatch")
        issues.append("unconfirmed cast in the image")
    # Reconcile only after collecting the original issues. A local conflict
    # overrides a positive flag without attributing it to the first reviewer.
    for field in ("age", "stage", "gender"):
        flag = f"{field}_consistent"
        category = f"{field}_conflict"
        if getattr(report, flag) is False:
            defects.add(category)
        elif category in defects:
            setattr(report, flag, False)
    if "action_or_framing_mismatch" in defects:
        report.action_consistent = False
    if not camera.people:
        before_scenery = list(issues)
        issues[:] = _scenery_review_issues(
            camera,
            report.visible_people,
            art.prompt,
            inspection,
            issues,
        )
        dropped_workers = any(
            _MISSING_BACKGROUND_WORK_RE.search(issue or "") for issue in before_scenery
        )
        if dropped_workers and inspection.action_matches:
            report.action_consistent = True
            defects.discard("action_or_framing_mismatch")
            issues[:] = [
                issue
                for issue in issues
                if "observed action contradicts" not in (issue or "").casefold()
            ]
    sport_blob = " ".join(
        part
        for part in (
            camera.action,
            spec.action,
            *(person.outfit or "" for person in camera.people.values()),
        )
        if part
    )
    observed_outfits = " ".join(person.outfit or "" for person in report.visible_people)
    if (
        _pre_1935_era(state.era, state.style_guide)
        and re.search(r"(?i)sports?\s+(?:jackets?|suits?|coats?)|outing jacket|运动服", sport_blob)
        and re.search(r"(?i)\b(?:wool|tweed|suit|jacket|waistcoat)\b", observed_outfits)
        and not re.search(r"(?i)\b(?:hoodie|sneaker|tracksuit|sportswear)\b", observed_outfits)
    ):
        sport_complaint = re.compile(
            r"(?i)(?:outfit contradicts|sports? jacket|sport jacket|flat cap|"
            r"modern-style|outing jacket)"
        )
        issues[:] = [issue for issue in issues if not sport_complaint.search(issue or "")]
        inspection.defects = [
            defect for defect in inspection.defects if not sport_complaint.search(defect or "")
        ]
        if not issues and not inspection.defects:
            report.action_consistent = True
            inspection.action_matches = True
    report.issues = list(dict.fromkeys(issues))
    review_checks = {
        "gender_consistent": report.gender_consistent,
        "age_consistent": report.age_consistent,
        "stage_consistent": report.stage_consistent,
        "missing_named": report.missing_named,
        "extra_person": report.extra_person,
        "latin_handwriting": report.latin_handwriting,
        "action_consistent": report.action_consistent,
        "age": next(
            (person.age for person in camera.people.values() if person.age is not None),
            None,
        ),
        "stage": next(
            (person.stage for person in camera.people.values() if person.stage),
            "",
        ),
    }
    report.issues = [
        issue for issue in report.issues if not review_issue_is_nitpick(issue, review_checks)
    ]
    if not report.issues:
        report.action_consistent = True
    report.redraw = bool(report.issues)
    report.consistent = not report.issues
    report.appearance_consistent = inspection.people_match and not defects.intersection(
        {
            "age_conflict",
            "stage_conflict",
            "gender_conflict",
            "age_unconfirmed",
            "stage_unconfirmed",
            "appearance_unconfirmed",
        }
    )
    report.note = "; ".join(report.issues) if issues else "image checked against the shot"
    art.reviewed_shot = _review_key(shot, image)
    return report


def image_is_nearly_uniform(path: str | Path) -> bool:
    """True when a rendered panel is a nearly blank, uniform-colour canvas."""
    try:
        with Image.open(path) as opened:
            # Tiny synthetic placeholders are not production panels.
            if min(opened.size) < 512:
                return False
            grey = opened.convert("L").resize((64, 64))
            pixels = list(grey.tobytes())
    except Exception:  # noqa: BLE001 - an unreadable file is not judged here
        return False
    if not pixels:
        return False
    ordered = sorted(pixels)
    median = ordered[len(ordered) // 2]
    near = sum(1 for value in pixels if abs(value - median) <= 8) / len(pixels)
    mean = sum(pixels) / len(pixels)
    std = (sum((value - mean) ** 2 for value in pixels) / len(pixels)) ** 0.5
    if near >= 0.85 and std <= 20.0:
        return True
    return _inner_area_is_blank(path)


def _inner_area_is_blank(path: str | Path) -> bool:
    """A blank sheet whose only detail is a border or drop shadow is still blank.

    The inner 60% of the frame is measured on its own, so edges, borders and
    shadows around a sheet do not hide an empty paper surface.
    """
    try:
        with Image.open(path) as opened:
            if min(opened.size) < 512:
                return False
            grey = opened.convert("L")
            width, height = grey.size
            inner = grey.crop(
                (
                    int(width * 0.2),
                    int(height * 0.2),
                    int(width * 0.8),
                    int(height * 0.8),
                )
            ).resize((64, 64))
            pixels = list(inner.tobytes())
    except Exception:  # noqa: BLE001 - an unreadable file is not judged here
        return False
    if not pixels:
        return False
    mean = sum(pixels) / len(pixels)
    std = (sum((value - mean) ** 2 for value in pixels) / len(pixels)) ** 0.5
    edges = 0
    size = 64
    for y in range(size - 1):
        for x in range(size - 1):
            here = pixels[y * size + x]
            if (
                abs(here - pixels[y * size + x + 1]) > 12
                or abs(here - pixels[(y + 1) * size + x]) > 12
            ):
                edges += 1
    return std <= 6.0 and edges / (size * size) <= 0.01


def _reject_blank_canvas(art) -> bool:
    """A nearly blank canvas is never KEEP, whatever the reviewer reported."""
    if art is None or not art.path or art.consistent is not True:
        return False
    if not image_is_nearly_uniform(art.path):
        return False
    issue = "the rendered image is a nearly blank uniform canvas with no drawn scene"
    art.consistent = False
    art.redraw_requested = True
    if issue not in art.issues:
        art.issues = [*art.issues, issue]
    art.review_note = "; ".join(part for part in (art.review_note, issue) if part)
    art.review_checks = {**(art.review_checks or {}), "blank_canvas": True}
    return True


async def _review(state: AgentState, chat, panel_id: str) -> str:
    if not panel_id:
        panel_id = _unreviewed_panel_id(state)
    art = state.panel(panel_id) if panel_id else None
    if art is None or not art.path:
        return "draw a panel before reviewing it"
    found = _find_spec(state, art.panel_id)
    spec = found[1] if found else None
    grounded = spec and spec.shot_decision and spec.shot_decision.grounded
    try:
        if grounded:
            shot = ensure_shot(state, spec)
            image = _png_data_url(Path(art.path))
            if (
                shot.complete
                and not art.review_failed
                and art.consistent is not None
                and art.redraw_requested == (not art.consistent)
                and art.reviewed_shot == _review_key(shot, image)
            ):
                flag = "keep" if art.consistent else "redraw"
                return f"{panel_id}: {flag} (current review). {art.review_note}"
            if art.reviewed_shot:
                state.lettering = [p for p in state.lettering if p.page_id != art.page_id]
                state.structure = None
            reserve = _review_reserve(state, panel_id)
            remaining = state.remaining_chats()
            if reserve and remaining is not None and remaining < reserve + 2:
                # An unreviewed replacement already blocks every other draw.
                if not art.redraws:
                    art.consistent = None
                    art.reviewed_shot = ""
                    if ready := _undrawn_ready(state):
                        return f"review deferred; render_panel {ready[0]} first"
                    others = _unreviewed_other_panel_ids(state, panel_id)
                    if others:
                        other = others[0]
                        return f"review deferred; review_panel {other} first"
                reserve = 0
            review = await _compare_art(state, chat, spec, art, image, reserve=reserve)
        else:
            review = await _review_image(chat, state, art)
    except Exception as exc:  # noqa: BLE001 — a failed look must not kill the run
        # A failed inspection is not evidence that the picture was rejected.
        # Keeping the panel unreviewed lets the director retry the look and
        # keeps the review-coverage gate honest.
        art.consistent = None
        art.reviewed_shot = ""
        art.issues = []
        art.review_visible_people = []
        art.review_visible_action = ""
        art.review_checks = {}
        art.review_failed = True
        detail = str(exc) if isinstance(exc, ReviewFailure) else type(exc).__name__
        art.review_note = f"review failed: {detail}"
        if isinstance(exc, ChatBudgetExceeded) or provider_stop(exc):
            raise
        return art.review_note
    if not grounded:
        review = _without_unstated_hair_redraw(review, state, spec)
        review = _enforce_locked_verdicts(review, state, spec, art.prompt)
    if review._needs_inventory:
        try:
            second = await _review_image(chat, state, art, require_inventory=True)
        except Exception as exc:
            if isinstance(exc, ChatBudgetExceeded) or provider_stop(exc):
                raise
            review.issues.append(f"inventory retry failed: {type(exc).__name__}")
        else:
            review = _enforce_locked_verdicts(second, state, spec, art.prompt)
    art.consistent = review.consistent
    art.redraw_requested = review.redraw
    art.issues = list(review.issues)
    art.review_note = review.note
    _reject_blank_canvas(art)
    art.review_visible_people = [person.model_dump() for person in review.visible_people]
    art.review_visible_action = review.visible_action
    art.review_failed = False
    art.review_checks = {
        name: getattr(review, name)
        for name in (
            "gender_consistent",
            "age_consistent",
            "stage_consistent",
            "appearance_consistent",
            "missing_named",
            "extra_person",
            "latin_handwriting",
            "action_consistent",
        )
    }
    art.review_checks.update(dict.fromkeys(sorted(review._defects), True))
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


_SEVERE_PANEL_ISSUE = re.compile(
    r"(?i)\b(?:blank|missing|unreadable|extra person|replaced|readable text|"
    r"child|teen|teenager|era wardrobe|wrong hair|hair color|gender|"
    r"stage contradicts|age contradicts|outfit contradicts|stage not confirmed|"
    r"identity or age conflict|stage conflict)\b"
)
_GENERIC_REJECTED_ART = re.compile(r"(?i)\brejected art\b")


def _panel_image_unusable(art: PanelArt) -> bool:
    path = Path(art.path) if art.path else None
    if path is None or not path.is_file():
        return True
    try:
        with Image.open(path) as image:
            low, high = image.convert("L").getextrema()
    except OSError:
        return True
    return low >= 250 and high >= 250


def _panel_issues_are_severe(art: PanelArt) -> bool:
    blob = " ".join([*(art.issues or []), art.review_note or ""])
    if _SEVERE_PANEL_ISSUE.search(blob):
        return True
    if not art.issues and _GENERIC_REJECTED_ART.search(art.review_note or ""):
        return True
    if not art.issues:
        # An exhausted redraw with no recorded nitpick stays a human gate.
        return True
    return False


def accept_best_so_far_panels(state: AgentState) -> list[str]:
    """Keep usable best-so-far art once redraws or the image budget are spent.

    Nitpick leftovers may proceed to lettering. Blank, missing, or severe
    panels stay blocked so a human still decides those.
    """
    if _pending_redraws(state):
        return []
    accepted: list[str] = []
    planned = set(state.planned_panel_ids())
    for art in state.panels:
        if art.panel_id not in planned or not art.redraw_requested:
            continue
        if _panel_image_unusable(art) or _panel_issues_are_severe(art):
            continue
        if any(not review_issue_is_nitpick(issue) for issue in art.issues):
            continue
        art.redraw_requested = False
        art.consistent = True
        art.user_accepted = True
        accepted.append(art.panel_id)
    if accepted:
        state.user_accepted_panels = list(dict.fromkeys([*state.user_accepted_panels, *accepted]))
        state.observations.append("best_so_far: " + ", ".join(accepted))
    return accepted


def _letter_pages(state: AgentState) -> str:
    if state.pages is None:
        return "plan pages before lettering"
    apply_user_panel_acceptance(state)
    accept_best_so_far_panels(state)
    blocked, reason = _blocked_redraws(state)
    if blocked:
        return (
            "cannot letter: "
            + ", ".join(blocked)
            + " "
            + reason
            + "; do not retry letter_pages while any panel is unaccepted; next: "
            + production_next_step(state)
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
    apply_user_panel_acceptance(state)
    accept_best_so_far_panels(state)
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
    drawn_arts = [art for art in state.panels if art.path]
    rejected = [
        art.panel_id
        for art in drawn_arts
        if not art.user_accepted and (art.consistent is False or art.redraw_requested)
    ]
    unreviewed = [art.panel_id for art in drawn_arts if art.consistent is None]
    redrawn_unreviewed = _unreviewed_redraws(state)
    failed_reviews = [art.panel_id for art in drawn_arts if art.review_failed]
    if not drawn_arts:
        checks.append(_check("panels_consistent", "absent", "no drawn panel"))
    elif rejected or redrawn_unreviewed or failed_reviews:
        checks.append(
            _check(
                "panels_consistent",
                "fail",
                "drawn panel(s) not accepted: "
                + ", ".join([*rejected, *redrawn_unreviewed, *failed_reviews]),
            )
        )
    elif unreviewed:
        checks.append(
            _check(
                "panels_consistent",
                "warn",
                "no accepted verdict yet: " + ", ".join(unreviewed),
            )
        )
    else:
        checks.append(
            _check(
                "panels_consistent",
                "pass",
                f"{len(drawn_arts)}/{len(drawn_arts)} drawn panel(s) accepted",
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
    apply_user_panel_acceptance(state)
    accept_best_so_far_panels(state)
    blocked, reason = _blocked_redraws(state)
    if blocked:
        return "export refused: " + ", ".join(blocked) + " " + reason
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
    if not _structure_covers_export(state):
        _check_structure(state)
    pending_redraw = _pending_redraws(state)
    if pending_redraw:
        return (
            "cannot finish: "
            + ", ".join(pending_redraw)
            + " still marked for redraw; "
            + _redraw_hint(state, pending_redraw)
        )
    unreviewed_redraw = _unreviewed_redraws(state)
    if unreviewed_redraw:
        return (
            "cannot finish: "
            + ", ".join(unreviewed_redraw)
            + " was redrawn but has no review verdict yet"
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
    r"|only image slot|last image slot|final image slot"
)
_ASK_CANNOT_DRAW_RE = re.compile(r"(?i)\b(?:cannot|can't|can not|unable to) (?:redraw|draw)\b")
_ASK_GAP_RE = re.compile(
    r"(?i)\b(?:(?:blocked|incomplete|unresolved|undrawn|remaining)\s+(?:source\s+)?"
    r"(?:panels?|shots?)|gaps?|skip (?:a |the )?panel)\b"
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


_STARTUP_ASK_RE = re.compile(
    r"(?i)\b(?:read(?:ing)? (?:the |that |this |a )?(?:selected )?chapter|"
    r"extract(?:ing)? (?:the )?cast|build(?:ing)? (?:the )?(?:visual )?bible|"
    r"plan(?:ning)? (?:the )?pages|read_chapter|extract_cast|build_bible|"
    r"plan_pages|unread)\b"
)
_HAIR_COLOR_ALIAS = {
    "black": "black",
    "dark": "black",
    "brown": "brown",
    "blond": "blonde",
    "blonde": "blonde",
    "golden": "blonde",
    "red": "red",
    "ginger": "red",
    "auburn": "red",
    "grey": "grey",
    "gray": "grey",
    "white": "white",
    "silver": "white",
}
_WRONG_CULTURE_GARMENT = re.compile(
    r"(?i)\b(?:frog[- ]buttons?|pankou|qipao|cheongsam|hanfu|mandarin[- ]collar)\b"
    r"|盘扣|旗袍|汉服"
)
_EUROPEAN_ERA = re.compile(r"(?i)\b(?:europe(?:an)?|vienna|london|paris|western)\b")
_SHARED_BIBLE_NAME = "visual_bible.json"


_SCOPE_ASK_RE = re.compile(
    r"(?i)\b(?:remaining chapters?|more chapters?|other chapters?|all chapters?|"
    r"whole book|full[- ]book|entire book|partial book|rest of the (?:book|novel)|"
    r"read (?:all|the rest|further)|continue reading)\b"
    r"|其余章节|剩下的章|全书|整本书"
)
_SOURCE_ASK_RE = re.compile(
    r"(?i)(?:which|what)\s+(?:source|novel|text|book)\b"
    r"|source do you want"
    r"|adapt(?:ed)? from"
    r"|named novel"
    r"|which source"
    r"|source text"
)


def _premature_scope_question(state: AgentState, question: str) -> str | None:
    """A set page budget already decides scope before any page is planned."""
    if int(getattr(state, "target_pages", 0) or 0) <= 0:
        return None
    if state.pages is not None and state.pages.pages:
        return None
    if not _SCOPE_ASK_RE.search(question or ""):
        return None
    pages = int(state.target_pages)
    return (
        "ask_user refused: the page budget is already set. "
        f"Proceed directly to planning and drawing the requested {pages} pages."
    )


def _exhausted_redraw_blocker(state: AgentState) -> bool:
    """Rejected panels that cannot be redrawn, lettered, or exported."""
    if state.pages is None or not state.pages.pages:
        return False
    planned = state.planned_panel_ids()
    drawn = set(state.rendered_panel_ids())
    if any(panel_id not in drawn for panel_id in planned):
        return False
    if any(art.panel_id in planned and art.path and art.consistent is None for art in state.panels):
        return False
    if _pending_redraws(state) or _unreviewed_redraws(state):
        return False
    blocked, _reason = _blocked_redraws(state)
    return bool(blocked)


def _startup_question(state: AgentState, question: str) -> str | None:
    """Refuse a pause that only asks whether to run mandatory startup steps."""
    if state.pages is not None:
        return None
    step = _startup_next_step(state)
    if step not in {"read_chapter", "extract_cast", "build_bible", "plan_pages"}:
        return None
    if not _STARTUP_ASK_RE.search(question or ""):
        return None
    if _ASK_HUMAN_RE.search(question or "") and not re.search(
        r"(?i)\b(?:read_chapter|extract_cast|build_bible|plan_pages|visual bible)\b",
        question or "",
    ):
        return None
    return f"ask_user refused: startup steps are mandatory and nothing is blocked. next: {step}."


def _source_scope_note(state: AgentState) -> str:
    """Tell the director the loaded chapter is the exact source for this run."""
    parts = ["This loaded chapter is the exact authoritative source text for this run."]
    if state.chapter_index is not None:
        heading = f" ({state.chapter_heading})" if state.chapter_heading else ""
        parts.append(f"Book chapter {state.chapter_index}{heading}.")
    local = state.chapters[0].heading if state.chapters else ""
    if local and local != state.chapter_heading:
        parts.append(f"Local chapter heading: {local}.")
    elif local and state.chapter_index is None:
        parts.append(f"Chapter heading: {local}.")
    parts.append("Adapt this text; do not ask which novel or source to use.")
    return " ".join(parts)


def _source_is_loaded(state: AgentState) -> bool:
    return bool(state.source_text.strip() or state.chapters)


def _chapter_is_read(state: AgentState) -> bool:
    return any(chapter.read for chapter in state.chapters) or bool(state.read_text().strip())


def _gap_decision_open(state: AgentState) -> bool:
    """True when exhausted gap repair is waiting on a human decision."""
    if state.pages is None or not _gap_repair_exhausted(state):
        return False
    blocked, _reason = _blocked_redraws(state)
    if not blocked:
        return False
    if _unreviewed_redraws(state) or _pending_redraws(state):
        return False
    if state.remaining_images() and _pending_panel_id(state):
        return False
    if _unreviewed_panel_id(state):
        return False
    return True


def _budget_gate_open(state: AgentState) -> bool:
    chats = state.remaining_chats()
    if chats == 0 or state.remaining_turns() == 0:
        return True
    if state.pages is None or state.remaining_images() > 0:
        return False
    planned = state.planned_panel_ids()
    drawn = set(state.rendered_panel_ids())
    if any(panel_id not in drawn for panel_id in planned):
        return True
    blocked, _reason = _blocked_redraws(state)
    return bool(blocked or _pending_redraws(state))


def _open_human_gate(state: AgentState) -> bool:
    """Checkpoint blockers that may pause the run for a human decision."""
    if state.pending_alias_candidates():
        return True
    if _exhausted_redraw_blocker(state):
        return True
    if _gap_decision_open(state):
        return True
    return _budget_gate_open(state)


def _source_selection_question(state: AgentState, question: str) -> str | None:
    """Refuse a pause that asks which already-loaded source to adapt."""
    if not _source_is_loaded(state):
        return None
    if not _SOURCE_ASK_RE.search(question or ""):
        return None
    step = production_next_step(state)
    return (
        "ask_user refused: the loaded chapter is already the exact authoritative "
        f"source for this run. next: {step}."
    )


def _post_read_question_without_gate(state: AgentState, question: str) -> str | None:
    """After the chapter is read, pause only for a real human gate."""
    del question
    if not _chapter_is_read(state):
        return None
    if _open_human_gate(state):
        return None
    step = production_next_step(state)
    return f"ask_user refused: the chapter is already read and no human gate is open. next: {step}."


def _ask_user_audit(state: AgentState, question: str) -> str | None:
    """Reject a budget/panel stop whose premise the checkpoint contradicts."""
    q = (question or "").strip()
    if not q:
        return None
    source = _source_selection_question(state, q)
    if source is not None:
        return source
    startup = _startup_question(state, q)
    if startup is not None:
        return startup
    scope = _premature_scope_question(state, q)
    if scope is not None:
        return scope
    if _exhausted_redraw_blocker(state):
        return None
    planned = state.planned_panel_ids()
    drawn = set(state.rendered_panel_ids())
    undrawn = [panel_id for panel_id in planned if panel_id not in drawn]
    blocked = [
        spec.panel_id
        for page in (state.pages.pages if state.pages else ())
        for spec in page.panels
        if spec.panel_id not in drawn and _incomplete(spec)
    ]
    drawable = [panel_id for panel_id in undrawn if panel_id not in blocked]
    unreviewed = [
        art.panel_id
        for art in state.panels
        if art.panel_id in planned and art.path and art.consistent is None
    ]
    redraw = _pending_redraws(state)
    blocked_only = bool(blocked) and not drawable and not unreviewed and not redraw
    needs_decision = blocked_only and _gap_repair_exhausted(state)
    about_gap = bool(blocked) and (
        bool(_ASK_GAP_RE.search(q))
        or any(re.search(rf"(?<!\w){re.escape(key)}(?!\w)", q, re.I) for key in blocked)
    )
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
    if (
        not false_premise
        and remaining_images > 0
        and (_ASK_BUDGET_CLAIM_RE.search(q) or (not about_gap and _ASK_CANNOT_DRAW_RE.search(q)))
    ):
        false_premise = (
            f"the question says the image budget cannot cover a redraw, "
            f"but {remaining_images}/{state.image_budget} image calls remain"
        )
    page_claim = re.search(
        r"(?i)\bpage\s*(\d+)\b.{0,80}\b(?:fully drawn|accepted|complete)\b"
        r"|\bfully drawn and accepted\b",
        q,
    )
    if not false_premise and page_claim and state.pages is not None:
        page_no = int(page_claim.group(1) or 1)
        pages = state.pages.pages
        page = pages[page_no - 1] if 1 <= page_no <= len(pages) else None
        if page is not None:
            unfinished = []
            for spec in page.panels:
                art = state.panel(spec.panel_id)
                if art is None or not art.path or art.consistent is not True:
                    unfinished.append(spec.panel_id)
            if unfinished:
                false_premise = (
                    f"the question says page {page_no} was fully drawn and accepted, "
                    f"but {', '.join(unfinished)} is not KEEP"
                )

    production_only = (about_gap or _ASK_PRODUCTION_RE.search(q)) and not _ASK_HUMAN_RE.search(q)
    exhausted = remaining_images == 0 or remaining_chats == 0 or remaining_turns == 0
    if not false_premise and (not production_only or exhausted or (needs_decision and about_gap)):
        return _post_read_question_without_gate(state, q)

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
    if blocked:
        facts.append("incomplete source shots (blocked): " + ", ".join(blocked))
    next_steps: list[str] = []
    if drawable and remaining_images > 0:
        next_steps.append(f"draw {', '.join(drawable)}")
    elif redraw:
        blocked_redraw = bool(blocked) and not _gap_repair_exhausted(state)
        if blocked_redraw:
            next_steps.append(_gap_next_step(state))
        else:
            next_steps.append(f"redraw {redraw[0]} now (image budget remains)")
    if unreviewed:
        next_steps.append(f"review {', '.join(unreviewed)}")
    if blocked_only:
        if needs_decision:
            facts.append("gap repair exhausted")
        next_steps.append(_gap_next_step(state))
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
    from core.agent.trace import summarize

    state.summary = summarize(state)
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
    if art and art.path and _undrawn_ready(state):
        # Refuse before spending chat on a stale rejection or other prerequisites.
        return await _render(state, image, panel_id, note, redraw=True, chat=chat)
    if art and art.path and art.redraw_requested and not art.reviewed_shot:
        # An old rejection may have been about the old cast, not the image.
        result = await _review(state, chat, panel_id)
        if art.consistent is not False or not art.redraw_requested:
            return result
    if art is not None and art.redraws >= 1:
        # Don't turn a replacement into an unbounded sweep of unrelated images.
        pending = _unreviewed_other_panel_ids(state, panel_id)
        if len(pending) > 1:
            return f"review_panel {pending[0]} before redrawing {panel_id}"
        for pending_id in pending:
            reviewed.append(f"{pending_id}: {await _review(state, chat, pending_id)}")
    result = await _render(state, image, panel_id, note, redraw=True, chat=chat)
    if reviewed:
        return "reviewed postponed panels first: " + "; ".join(reviewed) + "; " + result
    return result


async def execute(state: AgentState, decision: Decision, chat, image) -> str:
    """Run ``decision`` against ``state``. Refusals stay in the observation."""
    state.require_grounding = True
    action = decision.action
    if action == "read_chapter":
        return _read_chapter(state, decision.chapter_index)
    if action == "extract_cast":
        return await _extract_cast(state, chat)
    if action == "build_bible":
        return await _build_bible(state, chat)
    if action == "plan_pages":
        return await _plan_pages(state, chat, replan=decision.replan)
    if action in {"render_panel", "redraw_panel", "review_panel"} and state.pages:
        target = decision.panel_id or (
            _unreviewed_panel_id(state) if action == "review_panel" else _pending_panel_id(state)
        )
        found = _find_spec(state, target)
        if found is None and action == "render_panel":
            target = _pending_panel_id(state)
            found = _find_spec(state, target) if target else None
        if found and action in {"render_panel", "redraw_panel"} and _incomplete(found[1]):
            return _blocked_panel_refusal(state, found[1])
        if action == "review_panel":
            # Imported, pre-grounding artwork needs an initial source decision.
            # Never re-ground a frozen shot, or unrelated panels, to review pixels.
            if not found:
                if ready := _undrawn_ready(state):
                    return await _render(state, image, ready[0], "", redraw=False, chat=chat)
                if redraws := _pending_redraws(state):
                    return await _redraw_with_prerequisite_reviews(
                        state, chat, image, redraws[0], ""
                    )
                return "draw a planned panel before reviewing it"
            spec = found[1]
            if grounding.current(state, spec):
                stale = []
            elif state.schema_version < SCHEMA_VERSION and spec.shot_decision is None:
                stale = [spec]
            else:
                return f"{target}: replan with source grounding before review"
        else:
            for page in state.pages.pages:
                for spec in page.panels:
                    if not grounding.current(state, spec):
                        grounding.reconcile_changed_shot(state, spec)
            stale = [
                spec
                for page in state.pages.pages
                for spec in page.panels
                if not grounding.current(state, spec) and not grounding.panel_frozen(state, spec)
            ]
            if (
                found
                and action in {"render_panel", "redraw_panel"}
                and not grounding.current(state, found[1])
                and found[1] not in stale
            ):
                stale.append(found[1])
        if stale:
            if chat is None:
                return "replan with source grounding before drawing this checkpoint"
            await grounding.ground_shots(state, stale, chat)
            state.lettering = []
            state.structure = None
            for spec in stale:
                art = state.panel(spec.panel_id)
                if art:
                    if not art.redraw_requested:
                        art.consistent = None
                    art.reviewed_shot = ""
        if found and _incomplete(found[1]):
            if action in {"render_panel", "redraw_panel"}:
                return _blocked_panel_refusal(state, found[1])
            return _plan_status(state, [s for page in state.pages.pages for s in page.panels])
    if action == "render_panel":
        target = decision.panel_id or _pending_panel_id(state)
        if target and _find_spec(state, target) is None:
            target = _pending_panel_id(state)
        art = state.panel(target) if target else None
        if art and art.path:
            if art.consistent is None:
                return await _review(state, chat, target)
            if (
                decision.panel_id
                and art.redraw_requested
                and art.redraws < state.max_redraws
                and state.remaining_images() > 0
            ):
                return await _redraw_with_prerequisite_reviews(
                    state, chat, image, target, decision.note
                )
            if ready := _undrawn_ready(state):
                return await _render(state, image, ready[0], "", redraw=False, chat=chat)
            if redraws := _pending_redraws(state):
                return await _redraw_with_prerequisite_reviews(
                    state, chat, image, redraws[0], decision.note
                )
        return await _render(
            state, image, decision.panel_id, decision.note, redraw=False, chat=chat
        )
    if action == "review_panel":
        if not _unreviewed_panel_id(state) and not (
            decision.panel_id and (art := state.panel(decision.panel_id)) and art.consistent is None
        ):
            if ready := _undrawn_ready(state):
                return await _render(state, image, ready[0], "", redraw=False, chat=chat)
            if redraws := _pending_redraws(state):
                return await _redraw_with_prerequisite_reviews(state, chat, image, redraws[0], "")
        return await _review(state, chat, decision.panel_id)
    if action == "redraw_panel":
        target = decision.panel_id or ""
        if ready := [key for key in _undrawn_ready(state) if key != target]:
            return await _render(state, image, ready[0], "", redraw=False, chat=chat)
        return await _redraw_with_prerequisite_reviews(
            state, chat, image, decision.panel_id, decision.note
        )
    if action == "resolve_alias":
        return _resolve_alias(state, decision)
    if action == "letter_pages":
        if _pending_redraws(state) or _unreviewed_panel_id(state) or _undrawn_ready(state):
            if unreviewed := _unreviewed_panel_id(state):
                return await _review(state, chat, unreviewed)
            if ready := _undrawn_ready(state):
                return await _render(state, image, ready[0], "", redraw=False, chat=chat)
            if redraws := _pending_redraws(state):
                return await _redraw_with_prerequisite_reviews(state, chat, image, redraws[0], "")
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
