"""Single-source-of-truth rendering & review contract for comic panels.

Establishes a frozen PanelContract derived once from structured state,
PagePanelSpec, and ShotDecision, and shared by both draw prompt generation
(_grounded_prompt / _redraw_prompt) and VLM review (camera_view / _compare_art /
panel_review).

Mutually exclusive enums (PaperSurface, BedState) and explicit cast /
supporting-figure flags eliminate the class of bugs where scattered regex
post-processors independently append contradictory clauses (e.g., blank-paper
+ written-letter script, solo-corridor + action-staged police, or empty-bed +
occupied bed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from core.agent.panel_review import (
    action_background_extras,
    action_supporting_figures,
    staged_figure_count,
)
from core.agent.panel_scene import camera_view
from core.agent.state import AgentState
from core.agent.unlettered import (
    handwritten_marks,
    surface_is_blank,
    unquoted,
    visible_written_stationery,
)
from core.comic.visual_bible import canonical_outfit as canonical_outfit
from core.comic.visual_bible import canonical_stage_outfit as canonical_stage_outfit
from core.comic.visual_bible import is_placeholder_outfit as is_placeholder_outfit
from core.comic.visual_bible import is_school_attire_outfit as is_school_attire_outfit
from core.comic.visual_bible import stage_incompatible_outfit as stage_incompatible_outfit
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision

PaperSurface = Literal[
    "none",
    "blank",
    "written_ink_page",
    "written_unreadable",
    "newspaper",
]

BedState = Literal[
    "none",
    "occupied",
    "empty_visible",
    "empty_or_out_of_view",
]

# Unreadable-ink rule for written letters that are NOT blank paper.
# Deliberately avoids "blank unlettered paper" / "zero ink lines" so blank-paper
# normalizers never rewrite it into a blank-paper prohibition.
WRITTEN_UNREADABLE_INK_RULE = (
    "abstract unreadable ink texture suggesting handwriting on the letter surface only, "
    "zero readable letters, words, or recognizable characters"
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z]{2,}")

_STALE_BLANK_BOILERPLATE_RE = re.compile(
    r"(?i)\b(?:plain\s+)?blank\s+unruled\s+cream\s+paper"
    r"(?:\s+with\s+an\s+empty\s+clean\s+surface)?(?:,\s*zero[^.;]*)*"
    r"|\bcompletely\s+blank,\s*unmarked\s+paper[^.;]*"
    r"|\bblank\s+unlettered\s+paper[^.;]*"
)

_EXPLICIT_BLANK_SHEET_RE = re.compile(
    r"(?i)\b(?:blank|unmarked|empty)\s+(?:sheet|paper|page|surface|envelope|letter)\b|空白"
)

_READING_LETTER_PROP_RE = re.compile(
    r"(?i)\b(?:open(?:ed)?\s+letter|letter(?:['’]s)?\s+(?:surface|page|top\s+edge|edge)|"
    r"letter\s+at\s+reading\s+distance|the\s+letter)\b|信纸|信页|打开的信"
)

_READING_LETTER_ACTION_RE = re.compile(
    r"(?i)\bat\s+reading\s+distance\b"
    r"|\beyes?\s+(?:move|moving|scan|scanning|sweep|sweeping|travel|traveling|trace|tracing|"
    r"follow|following)\b"
    r"[^.;]{0,50}\b(?:top\s+line|first\s+line|opening\s+line|"
    r"letter(?:['’]s)?\s+surface|surface|page|open(?:ed)?\s+letter|letter)\b"
    r"|\b(?:read|reads|reading)\b[^.;]{0,40}\b(?:open(?:ed)?\s+letter|the\s+letter|"
    r"top\s+line|first\s+line|letter\s+page)\b"
    r"|\b(?:holds?|holding)\b[^.;]{0,30}\bopen(?:ed)?\s+letter\b[^.;]{0,30}\breading\b"
    r"|读信|看信|目光.{0,12}(?:信|第一行)"
)

_CORRIDOR_RE = re.compile(r"(?i)\b(?:corridor|hallway|hall|landing|stairwell)\b|走廊|门道|楼道")
_OTHER_PERSON_CORRIDOR_RE = re.compile(
    r"(?i)\b(?:figures?|silhouettes?|passers?|someone|somebody|people|crowd|"
    r"police|policemen|policeman|officers?|constables?|guards?|gendarmes?|"
    r"soldiers?|movers?|porters?|workers?|servants?|bystanders?|onlookers?|"
    r"drunk(?:ard)?|strangers?|neighbou?rs?)\b"
    r"|人影|身影|警察|警官|警员|巡警|守卫|卫兵|搬运|人群|路人"
)
_FEMALE_STAGED_PERSON_RE = re.compile(
    r"(?i)\b(?:the|a)\s+(?:(?:teen(?:age)?|young|adolescent|little|thin|pale|unnamed|unknown)\s+){0,2}"
    r"(?:girl|woman|lady|mother|daughter)\b|女孩|姑娘|少女|女人|妇人"
)
_MALE_STAGED_PERSON_RE = re.compile(
    r"(?i)\b(?:the|a)\s+(?:(?:teen(?:age)?|young|elderly|old|tall|unnamed|unknown)\s+){0,2}"
    r"(?:boy|man|gentleman|father|son)\b|男孩|男人|男子|老人"
)

_BED_SCENE_RE = re.compile(r"(?i)\b(?:beds?|bedrooms?|cots?|deathbeds?|sickbeds?)\b|床|病床|卧室")
_CAMP_BED_RE = re.compile(r"(?i)\bcamp beds?\b|行军床")
_BED_OCCUPANT_ACTION_RE = re.compile(
    r"(?i)\b(?:lies|lying|lay|asleep|sleeping)\b.{0,48}\b(?:bed|deathbed|sickbed|cot)\b|"
    r"\b(?:bed|deathbed|sickbed|cot)\b.{0,48}\b(?:lies|lying|asleep|sleeping)\b|"
    r"\beyes closed\b.{0,48}\bwhite shirt\b|"
    r"\bwhite shirt\b.{0,48}\b(?:candles?|eyes closed)\b|"
    r"床上躺|躺在.{0,16}床"
)
_CHILD_BED_RE = re.compile(r"(?i)\bchild(?:['’]s)?\s+(?:bed|cot)\b|\bcrib\b|儿童床|小床")
_BED_CHILD_ACTION_RE = re.compile(
    r"(?i)\b(?:boy|child|son)\b.{0,40}\b(?:bed|cot|sleep\w*|asleep|lying|lies)\b|"
    r"\b(?:bed|cot|sleep\w*|asleep|lying|lies)\b.{0,40}\b(?:boy|child|son)\b|"
    r"\bchild(?:['’]s)?\s+hand\b.{0,40}\b(?:bed|cot|blanket|sheet|mother)\b|"
    r"男孩.{0,20}(?:床|睡)|(?:儿童床|小床|床上).{0,20}(?:男孩|孩子|儿子|睡)"
)
_VISIBLE_BED_NOUN_RE = re.compile(r"(?i)\b(?:narrow|single|small|wooden)\s+bed\b|\bbed\b")
_PAST_BED_RE = re.compile(r"(?i)\b(?:stretches past|past a|past the)\b")

_OVER_SHOULDER_RE = re.compile(
    r"(?i)\b(?:over[_ -]the[_ -]shoulder|over[_ -]shoulder|"
    r"from\s+behind\s+[^.;,]{1,40}['’]s\s+(?:left\s+|right\s+)?shoulder|"
    r"behind\s+[^.;,]{1,40}['’]s\s+(?:left\s+|right\s+)?shoulder)\b"
)
_NEWSPAPER_PROP_RE = re.compile(r"(?i)\b(?:newspapers?|morning\s+paper|daily\s+paper)\b|报纸")
_EXPLICIT_WRITTEN_SCRIPT_IN_ACTION_RE = re.compile(
    r"(?i)\b(?:first|opening|top)\s+line\s+of\s+(?:the\s+)?(?:script|letter|page|writing|handwriting|text)\b"
    r"|\b(?:script|handwriting|ink\s+lines?)\s+faces?\s+(?:the\s+)?(?:viewer|camera)\b"
    r"|\bunreadable\s+handwritten\s+ink\s+(?:lines|strokes)\b"
    r"|\bhandwrit(?:ing|ten)\b.{0,40}\b(?:letter|page|paper|manuscript|line|script)\b"
    r"|\b(?:letter|page|paper|manuscript)\b.{0,40}\bhandwrit(?:ing|ten)\b"
    r"|\bink\s+(?:strokes?|lines?|runs?)\b"
    r"|笔迹|字迹|第一行"
)

# Prompt-consistency validation patterns (mutually exclusive clauses)
_PROMPT_BLANK_PAPER_RE = re.compile(
    r"(?i)plain\s+blank\s+unruled\s+cream\s+paper"
    r"|completely\s+blank,\s*unmarked\s+paper"
    r"|blank\s+unlettered\s+paper"
    r"|\bzero\s+ink\s+lines\b"
    r"|\bzero\s+handwriting\b"
)
_PROMPT_WRITTEN_INK_RE = re.compile(
    r"(?i)dense,\s*tightly\s+packed\s+unreadable\s+handwritten\s+ink\s+strokes"
    r"|visible\s+dark\s+ink\s+lines"
    r"|abstract\s+illegible\s+dark\s+ink\s+lines\s+suggesting\s+handwriting"
    r"|first\s+line\s+of\s+the\s+script\s+faces\s+the\s+viewer"
)
_PROMPT_SOLO_CORRIDOR_RE = re.compile(r"(?i)\balone\s+in\s+the\s+corridor\b")
_PROMPT_NO_SECOND_PERSON_RE = re.compile(
    r"(?i)\bno\s+second\s+face\s+or\s+other\s+person\s+visible\s+anywhere\s+in\s+the\s+frame\b"
)
_PROMPT_ONLY_PEOPLE_RE = re.compile(r"(?i)\bthe\s+only\s+people\s+in\s+the\s+image\s+are:")
_PROMPT_EMPTY_BED_RE = re.compile(
    r"(?i)\bthe\s+bed\s+is\s+empty\s+or\s+out\s+of\s+view\b"
    r"|\bthe\s+bed\s+stays\s+empty\s+and\s+visible\b"
)
_PROMPT_EMPTY_BED_OOV_RE = re.compile(r"(?i)\bthe\s+bed\s+is\s+empty\s+or\s+out\s+of\s+view\b")
_PROMPT_IDENTITY_RE = re.compile(r"(?i)\bidentity:\s*person\s+[A-Z0-9]+\b")
_PROMPT_OTS_FACING_RE = re.compile(r"(?i)\blooking\s+toward\s+the\s+facing\s+character\b")
_PROMPT_CROPPED_ABOVE_WAIST_RE = re.compile(
    r"(?i)\b(?:cropped\s+above\s+the\s+waist|crop\s+at\s+the\s+shoulders)\b"
)
_PROMPT_IDENTITY_OUTFIT_RE = re.compile(
    r"(?i)\bidentity:\s*person\s+[A-Z0-9]+\b[^.]*?\boutfit:\s*([^.]+)"
)
_PROMPT_LOWER_BODY_OUTFIT_RE = re.compile(
    r"(?i)\b(?:skirts?|trousers|pants|slacks|shoes?|boots?|socks?|stockings?|"
    r"long\s+dress|floor[- ]length|ankle[- ]length)\b"
)
_PROMPT_IDENTITY_BLOCK_RE = re.compile(
    r"(?i)\bidentity:\s*person\s+[A-Z0-9]+\b.*?(?=\.\s*(?:identity:\s*person\s+[A-Z0-9]+|named\s+people|scene:|camera:|the\s+only\s+people)|$)"
)
_PROMPT_ELDER_STAGE_RE = re.compile(r"(?i)\bstage:\s*elder\b")
_PROMPT_ELDER_CUE_RE = re.compile(
    r"(?i)\belderly\s+(?:woman|man|person|figure)\b|\b60s[-–]70s\b|"
    r"\bwhite[- ]gray\s+hair\b|\bgr[ae]y[- ]streaked\s+hair\b"
)
_PROMPT_MALE_GENDER_RE = re.compile(
    r"(?i)\bgender:\s*male\b|\belderly\s+man\b|\bin\s+his\s+(?:60s|70s|80s)\b"
)
_PROMPT_FEMALE_GENDER_RE = re.compile(
    r"(?i)\bgender:\s*female\b|\belderly\s+woman\b|\bin\s+her\s+(?:60s|70s|80s)\b"
)
_INHERENT_ELDER_NAME_RE = re.compile(
    r"(?i)(?:^|[\s,;])老|\b(?:old\s+(?:man|woman|servant|john|butler)|elder(?:ly)?\s+(?:man|woman|servant))\b"
)


@dataclass(frozen=True)
class PanelContract:
    """Frozen, mutually-exclusive rendering and review contract for one panel."""

    paper_surface: PaperSurface
    bed_state: BedState
    solo_corridor: bool
    has_action_supporting_figures: bool
    action_supporting_roles: tuple[str, ...]
    action_background_roles: tuple[str, ...]
    cast_count: int
    cast_names: tuple[str, ...]
    over_shoulder_solo: bool
    canonical_setting: str = ""
    tight_closeup: bool = False
    cast_planned_stages: tuple[tuple[str, str], ...] = ()
    cast_genders: tuple[tuple[str, str], ...] = ()

    @property
    def is_blank_paper(self) -> bool:
        return self.paper_surface == "blank"

    @property
    def is_written_paper(self) -> bool:
        return self.paper_surface in {"written_ink_page", "written_unreadable"}

    @property
    def is_newspaper(self) -> bool:
        return self.paper_surface == "newspaper"


def _split_roles(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in (raw or "").split(",") if item.strip())


def strip_blank_paper_boilerplate(text: str) -> str:
    """Remove stale blank-paper boilerplate so intent checks see the real action."""
    cleaned = _STALE_BLANK_BOILERPLATE_RE.sub(" ", text or "")
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.")


def is_reading_written_letter(text: str) -> bool:
    """True when the action depicts reading an opened written letter, not blank stationery."""
    cleaned = strip_blank_paper_boilerplate(text)
    if not cleaned:
        return False
    if _EXPLICIT_BLANK_SHEET_RE.search(cleaned):
        return False
    return bool(
        _READING_LETTER_PROP_RE.search(cleaned) and _READING_LETTER_ACTION_RE.search(cleaned)
    )


def resolve_canonical_setting(spec: PagePanelSpec, shot: ShotDecision | None) -> str:
    """Resolve one canonical setting shared by draw and review.

    When shot.setting is grounded and non-empty, it takes precedence over
    spec.setting_ref so a stale planner setting_ref (e.g. 'Empty apartment with
    two cots') never overrides a grounded setting (e.g. "R's apartment interior; ...").
    """
    grounded_setting = (shot.setting or "").strip() if (shot is not None and shot.grounded) else ""
    if grounded_setting:
        if not _CJK_RE.search(grounded_setting):
            return grounded_setting
        english_segments = [
            seg.strip(" ,;:.-")
            for seg in re.split(r"[;；]", grounded_setting)
            if seg.strip(" ,;:.-") and not _CJK_RE.search(seg) and _ASCII_WORD_RE.search(seg)
        ]
        if english_segments:
            return "; ".join(english_segments)
        return grounded_setting
    return (spec.setting_ref or "").strip()


_SUBCLAUSE_SPLIT_RE = re.compile(
    r"(?i)[;；。.!?]+|(?:,\s*(?:and|while|whereas|but)\s+)|[，,]\s*(?:而|但|同时)?"
)
_OFF_FRAME_CLAUSE_RE = re.compile(
    r"(?i)\b(?:(?:just\s+)?outside\s+(?:the\s+|of\s+)?frame|"
    r"(?:just\s+)?out\s+of\s+frame|"
    r"off[- ]?frame|off[- ]?screen|offscreen|off-panel|not\s+in\s+frame|"
    r"not\s+yet\s+visible|not\s+visible|absent\s+from\s+(?:the\s+)?(?:frame|shot|panel)|"
    r"remains?\s+off-panel|does\s+not\s+appear|never\s+appears?)\b"
    r"|画面外|不在画面|不出镜|未出镜|未露面"
)


def _person_mention_labels(
    name: str,
    *,
    person: PanelPerson | None = None,
    state: AgentState | None = None,
) -> tuple[str, ...]:
    labels: list[str] = []
    for raw in (name, person.label if person is not None else ""):
        clean = (raw or "").split("@", 1)[0].strip()
        if clean and clean not in labels:
            labels.append(clean)
    if state is not None:
        row = state.bible.get(name)
        if row is not None:
            for alias in row.aliases:
                clean = (alias or "").split("@", 1)[0].strip()
                if clean and len(clean) >= 2 and clean not in labels:
                    labels.append(clean)
    return tuple(labels)


def _label_matches_text(label: str, text: str) -> bool:
    if not label or not text:
        return False
    if label.isascii():
        return bool(re.search(rf"(?<!\w){re.escape(label)}(?!\w)", text, re.I))
    return label in text


def is_person_off_frame(
    name: str,
    action_text: str,
    *,
    person: PanelPerson | None = None,
    state: AgentState | None = None,
) -> bool:
    """True when every mention of name in action_text places them off-frame."""
    if person is not None:
        if person.action_only:
            return True
        if (person.depicted_role or "").strip().lower() == "offscreen":
            return True
    blob = (action_text or "").strip()
    if not blob:
        return False
    labels = _person_mention_labels(name, person=person, state=state)
    if not labels:
        return False
    subclauses = [seg.strip() for seg in _SUBCLAUSE_SPLIT_RE.split(blob) if seg.strip()]
    matched_clauses = [
        clause for clause in subclauses if any(_label_matches_text(lbl, clause) for lbl in labels)
    ]
    if not matched_clauses:
        return False
    return all(bool(_OFF_FRAME_CLAUSE_RE.search(clause)) for clause in matched_clauses)


def depicted_cast_names(
    spec: PagePanelSpec,
    shot: ShotDecision | None,
    *,
    state: AgentState | None = None,
) -> tuple[str, ...]:
    """Canonical depicted cast names, excluding off-frame/offscreen/action_only people."""
    if shot is None or not shot.people:
        return ()
    view = camera_view(shot)
    action_text = " ".join(filter(None, (spec.action, view.action)))
    kept: list[str] = []
    for name, person in view.people.items():
        if is_person_off_frame(name, action_text, person=person, state=state):
            continue
        kept.append(name)
    return tuple(kept)


def _filter_cast_covered_roles(
    roles: tuple[str, ...],
    cast_names: tuple[str, ...],
    shot: ShotDecision | None,
) -> tuple[str, ...]:
    """Drop supporting/background role labels already represented by a depicted cast member."""
    if not roles or not cast_names:
        return roles
    cast_labels: list[str] = []
    for name in cast_names:
        bare = (name or "").split("@", 1)[0].strip()
        if bare:
            cast_labels.append(bare)
        if shot is not None and name in shot.people:
            lbl = (shot.people[name].label or "").split("@", 1)[0].strip()
            if lbl and lbl not in cast_labels:
                cast_labels.append(lbl)
    if not cast_labels:
        return roles
    covered = set(_split_roles(action_supporting_figures(*cast_labels))) | set(
        _split_roles(action_background_extras(*cast_labels))
    )
    if not covered:
        return roles
    return tuple(role for role in roles if role not in covered)


def is_solo_corridor(
    spec: PagePanelSpec,
    shot: ShotDecision | None,
    *,
    supporting_roles: tuple[str, ...] | None = None,
    background_roles: tuple[str, ...] | None = None,
    cast_names: tuple[str, ...] | None = None,
    depicted_action: str | None = None,
) -> bool:
    """True only when 1 depicted cast person is genuinely alone in a corridor/hallway."""
    if shot is None:
        return False
    depicted = cast_names if cast_names is not None else depicted_cast_names(spec, shot)
    if len(depicted) != 1:
        return False
    canonical_setting = resolve_canonical_setting(spec, shot)
    grounded_action = (shot.action or "").strip()
    action = (
        depicted_action
        if depicted_action is not None
        else (grounded_action or (spec.action or "").strip())
    )
    place = f"{canonical_setting} {spec.action or ''} {grounded_action}"
    if not _CORRIDOR_RE.search(place):
        return False
    if supporting_roles is None:
        supporting_roles = _filter_cast_covered_roles(
            _split_roles(action_supporting_figures(action)), depicted, shot
        )
    if background_roles is None:
        background_roles = _filter_cast_covered_roles(
            _split_roles(action_background_extras(action)), depicted, shot
        )
    if supporting_roles or background_roles:
        return False
    if staged_figure_count(action):
        return False
    if _OTHER_PERSON_CORRIDOR_RE.search(action):
        return False
    sole_person = shot.people[depicted[0]]
    if sole_person.gender == "male" and _FEMALE_STAGED_PERSON_RE.search(action):
        return False
    if sole_person.gender == "female" and _MALE_STAGED_PERSON_RE.search(action):
        return False
    return True


def derive_bed_state(
    spec: PagePanelSpec,
    shot: ShotDecision | None,
    *,
    canonical_setting: str = "",
    rendered_setting: str = "",
    rendered_action: str = "",
    wide_or_establishing: bool = False,
) -> BedState:
    """Derive a single mutually-exclusive bed state for draw and review."""
    if shot is None:
        return "none"
    resolved_setting = canonical_setting or resolve_canonical_setting(spec, shot)
    grounded_setting = bool(shot.grounded and (shot.setting or "").strip())
    setting_parts = (
        (resolved_setting, shot.setting, rendered_setting)
        if grounded_setting
        else (spec.setting_ref, resolved_setting, shot.setting, rendered_setting)
    )
    scene_blob = " ".join(
        filter(
            None,
            (
                *setting_parts,
                spec.action,
                shot.action,
                rendered_action,
            ),
        )
    )
    if not _BED_SCENE_RE.search(scene_blob):
        return "none"
    action_blob = f"{spec.action or ''} {shot.action or ''}"
    if _CAMP_BED_RE.search(action_blob):
        return "none"

    has_child_in_cast = any(
        (person.stage or "") == "child"
        or bool(re.search(r"(?i)\b(?:boy|child|son)\b|男孩|孩子|儿子", name))
        for name, person in shot.people.items()
    )
    occupied = bool(
        _BED_OCCUPANT_ACTION_RE.search(scene_blob)
        or (
            _CHILD_BED_RE.search(scene_blob)
            and (has_child_in_cast or _BED_CHILD_ACTION_RE.search(scene_blob))
        )
        or _BED_CHILD_ACTION_RE.search(scene_blob)
    )
    if occupied:
        return "occupied"
    if len(shot.people) != 1:
        return "occupied" if len(shot.people) > 1 else "none"

    bed_text = " ".join(
        filter(
            None,
            (
                spec.action,
                shot.action,
                *setting_parts,
                rendered_action,
            ),
        )
    )
    if _VISIBLE_BED_NOUN_RE.search(bed_text) and (
        wide_or_establishing or _PAST_BED_RE.search(bed_text)
    ):
        return "empty_visible"
    return "empty_or_out_of_view"


def derive_paper_surface(
    spec: PagePanelSpec,
    shot: ShotDecision | None,
    *,
    note: str = "",
    blank_mode: bool | None = None,
    written_page_closeup: bool = False,
    unlettered_closeup: bool = False,
    written_letter_shot: bool = False,
    handwritten_ink_page: bool = False,
    newspaper_page: bool = False,
) -> PaperSurface:
    """Derive a single mutually-exclusive paper surface state.

    Precedence guarantees mutual exclusion:
    1. Written letter page close-up -> written_ink_page.
    2. Newspaper prop in panel action/setting (without explicit written script
       in action) -> newspaper.
    3. Reading an opened written letter (when shot.blank_paper is False) ->
       written_unreadable (wins over stale blank-paper boilerplate).
    4. Unlettered paper close-up -> blank.
    5. Written letter / handwritten ink page -> written_unreadable.
    6. Blank paper mode -> blank.
    7. Otherwise -> none.
    """
    canonical_setting = resolve_canonical_setting(spec, shot)
    action_only = " ".join(filter(None, (spec.action, shot.action if shot else "")))
    clean_action = strip_blank_paper_boilerplate(action_only)
    action_setting = " ".join(
        filter(
            None,
            (
                clean_action,
                canonical_setting,
                shot.setting if shot else "",
            ),
        )
    )
    action_shows_newspaper = bool(_NEWSPAPER_PROP_RE.search(action_setting))
    action_shows_written_letter = bool(_EXPLICIT_WRITTEN_SCRIPT_IN_ACTION_RE.search(action_setting))
    explicitly_blank = bool(shot and shot.grounded and shot.blank_paper)
    reading_written = (not explicitly_blank) and is_reading_written_letter(clean_action)

    if written_page_closeup:
        return "written_ink_page"
    if (
        action_shows_newspaper
        and not action_shows_written_letter
        and not reading_written
        and not unlettered_closeup
    ):
        return "newspaper"
    if newspaper_page and not action_shows_written_letter and not reading_written:
        return "newspaper"
    if reading_written:
        return "written_unreadable"
    if unlettered_closeup:
        return "blank"
    if blank_mode is True:
        return "blank"
    if action_shows_written_letter:
        return "written_unreadable"
    if written_letter_shot or handwritten_ink_page:
        source_blob = " ".join(
            filter(None, (action_setting, spec.source_beat, shot.source_beat if shot else ""))
        )
        if re.search(
            r"(?i)\b(?:writ(?:e|es|ing)|read(?:s|ing)?|pen|quill|script|"
            r"ink\s+(?:lines|strokes))\b|写信|读|念|笔迹|字迹",
            source_blob,
        ):
            return "written_unreadable"
        return "blank"

    if blank_mode is None:
        action = unquoted(shot.action) if (shot and shot.grounded) else (spec.action or "")
        setting = canonical_setting
        source = (shot.source_beat if (shot and shot.grounded) else None) or spec.source_beat or ""
        flagged = bool(shot.blank_paper) if (shot and shot.grounded) else False
        extra = " ".join(part for part in (spec.lettering_notes, note) if part)
        if surface_is_blank(action, setting, source, flagged=flagged, extra=extra):
            return "blank"
        if handwritten_marks(action_setting) or visible_written_stationery(action_setting):
            return "written_unreadable"
        return "none"

    if blank_mode:
        return "blank"
    return "none"


def build_panel_contract(
    state: AgentState | None,
    spec: PagePanelSpec,
    shot: ShotDecision | None = None,
    *,
    note: str = "",
    camera_tokens: tuple[str, ...] | list[str] = (),
    rendered_setting: str = "",
    rendered_action: str = "",
    wide_or_establishing: bool = False,
    blank_mode: bool | None = None,
    written_page_closeup: bool = False,
    unlettered_closeup: bool = False,
    written_letter_shot: bool = False,
    handwritten_ink_page: bool = False,
    newspaper_page: bool = False,
) -> PanelContract:
    """Build the canonical PanelContract shared by draw and review."""
    resolved_shot = shot if shot is not None else spec.shot_decision
    cast_names = depicted_cast_names(spec, resolved_shot, state=state)
    cast_count = len(cast_names)
    canonical_setting = resolve_canonical_setting(spec, resolved_shot)

    # Prefer grounded shot.action for depicted supporting figures so stale clauses
    # dropped from spec.action (e.g. "the receding figure") never create false extras.
    grounded_action = (resolved_shot.action or "").strip() if resolved_shot else ""
    primary_action = grounded_action or (spec.action or "").strip()
    depicted_action = " ".join(filter(None, (primary_action, rendered_action)))
    action_blob = " ".join(
        filter(
            None,
            (
                spec.action,
                grounded_action,
                rendered_action,
            ),
        )
    )
    # Scope supporting/background figures strictly to the panel's grounded depicted
    # action — never review/redraw critique prose (note) and never background source
    # prose copied into shot.setting — and exclude roles already in the cast.
    supporting_roles = _filter_cast_covered_roles(
        _split_roles(action_supporting_figures(depicted_action)),
        cast_names,
        resolved_shot,
    )
    background_roles = _filter_cast_covered_roles(
        _split_roles(action_background_extras(depicted_action)),
        cast_names,
        resolved_shot,
    )
    has_supporting = bool(
        supporting_roles or background_roles or staged_figure_count(depicted_action)
    )

    solo_corr = is_solo_corridor(
        spec,
        resolved_shot,
        supporting_roles=supporting_roles,
        background_roles=background_roles,
        cast_names=cast_names,
        depicted_action=depicted_action,
    )
    bed_state = derive_bed_state(
        spec,
        resolved_shot,
        canonical_setting=canonical_setting,
        rendered_setting=rendered_setting,
        rendered_action=rendered_action,
        wide_or_establishing=wide_or_establishing,
    )
    paper_surface = derive_paper_surface(
        spec,
        resolved_shot,
        note=note,
        blank_mode=blank_mode,
        written_page_closeup=written_page_closeup,
        unlettered_closeup=unlettered_closeup,
        written_letter_shot=written_letter_shot,
        handwritten_ink_page=handwritten_ink_page,
        newspaper_page=newspaper_page,
    )

    is_ots = "over_shoulder" in camera_tokens or bool(_OVER_SHOULDER_RE.search(action_blob))
    over_shoulder_solo = bool(is_ots and cast_count == 1 and not has_supporting)
    tight_closeup = bool(
        ("close" in camera_tokens or "extreme_close" in camera_tokens) and not wide_or_establishing
    )

    planned_stage_map: dict[str, str] = {}
    for raw in spec.characters or []:
        base, sep, tag = (raw or "").partition("@")
        clean_base = base.strip()
        clean_tag = tag.strip().lower()
        if sep and clean_base and clean_tag in {"child", "teen", "adult", "elder"}:
            planned_stage_map[clean_base] = clean_tag
            planned_stage_map[clean_base.casefold()] = clean_tag

    cast_planned_stages: list[tuple[str, str]] = []
    cast_genders: list[tuple[str, str]] = []
    bible = state.bible if state is not None else {}
    shot_people = resolved_shot.people if resolved_shot is not None else {}
    for cname in cast_names:
        stage_tag = planned_stage_map.get(cname) or planned_stage_map.get(cname.casefold()) or ""
        if not stage_tag and cname in bible:
            for alias in bible[cname].aliases or []:
                stage_tag = (
                    planned_stage_map.get(alias) or planned_stage_map.get(alias.casefold()) or ""
                )
                if stage_tag:
                    break
        cast_planned_stages.append((cname, stage_tag))

        gender_val = ""
        if cname in bible and bible[cname].gender in {"male", "female"}:
            gender_val = bible[cname].gender
        elif cname in shot_people and shot_people[cname].gender in {"male", "female"}:
            gender_val = shot_people[cname].gender
        cast_genders.append((cname, gender_val))

    return PanelContract(
        paper_surface=paper_surface,
        bed_state=bed_state,
        solo_corridor=solo_corr,
        has_action_supporting_figures=has_supporting,
        action_supporting_roles=supporting_roles,
        action_background_roles=background_roles,
        cast_count=cast_count,
        cast_names=cast_names,
        over_shoulder_solo=over_shoulder_solo,
        canonical_setting=canonical_setting,
        tight_closeup=tight_closeup,
        cast_planned_stages=tuple(cast_planned_stages),
        cast_genders=tuple(cast_genders),
    )


def validate_prompt_consistency(contract: PanelContract, prompt_text: str) -> list[str]:
    """Verify no mutually-exclusive clauses coexist in a rendered draw prompt.

    Returns an empty list when the prompt is consistent with contract.
    """
    text = prompt_text or ""
    violations: list[str] = []

    # 1. Paper surface mutual exclusion
    if contract.paper_surface in {"written_ink_page", "written_unreadable"}:
        if _PROMPT_BLANK_PAPER_RE.search(text):
            violations.append(
                f"paper_surface={contract.paper_surface!r} contradicts blank-paper clause in prompt"
            )
    elif contract.paper_surface == "blank":
        if _PROMPT_WRITTEN_INK_RE.search(text):
            violations.append(
                "paper_surface='blank' contradicts written-ink/script clause in prompt"
            )
    elif contract.paper_surface == "newspaper":
        if _PROMPT_BLANK_PAPER_RE.search(text):
            violations.append("paper_surface='newspaper' contradicts blank-paper clause in prompt")

    # 2. Solo corridor vs action-supporting figures / multi-person cast
    if not contract.solo_corridor and _PROMPT_SOLO_CORRIDOR_RE.search(text):
        violations.append(
            "solo_corridor=False contradicts 'alone in the corridor' clause in prompt"
        )
    if contract.has_action_supporting_figures:
        if _PROMPT_NO_SECOND_PERSON_RE.search(text):
            violations.append(
                "has_action_supporting_figures=True contradicts "
                "'no second face or other person' clause"
            )
        if _PROMPT_ONLY_PEOPLE_RE.search(text):
            violations.append(
                "has_action_supporting_figures=True contradicts "
                "'the only people in the image are' clause"
            )

    # 3. Bed state mutual exclusion
    if contract.bed_state in {"none", "occupied"} and _PROMPT_EMPTY_BED_RE.search(text):
        violations.append(
            f"bed_state={contract.bed_state!r} contradicts empty-bed clause in prompt"
        )
    elif contract.bed_state == "empty_visible" and _PROMPT_EMPTY_BED_OOV_RE.search(text):
        violations.append("bed_state='empty_visible' contradicts 'empty or out of view' bed clause")

    # 4. Canonical cast count & solo OTS guard
    identities = _PROMPT_IDENTITY_RE.findall(text)
    if contract.cast_count > 0 and identities and len(identities) != contract.cast_count:
        violations.append(
            f"prompt declares {len(identities)} identities, contradicting "
            f"contract cast_count={contract.cast_count}"
        )
    if contract.over_shoulder_solo and _PROMPT_OTS_FACING_RE.search(text):
        violations.append(
            "over_shoulder_solo=True contradicts 'looking toward the facing character' OTS cue"
        )

    # 5. Tight close-up above-the-waist crop vs lower-body garment demands
    if contract.tight_closeup and _PROMPT_CROPPED_ABOVE_WAIST_RE.search(text):
        for outfit_clause in _PROMPT_IDENTITY_OUTFIT_RE.findall(text):
            match = _PROMPT_LOWER_BODY_OUTFIT_RE.search(outfit_clause)
            if match:
                violations.append(
                    f"tight_closeup=True cropped above waist contradicts lower-body garment "
                    f"{match.group(0)!r} in identity outfit"
                )
                break

    # 6. Explicit plan stage (@child/@teen/@adult) vs elder prompt cues & gender parity
    identity_blocks = _PROMPT_IDENTITY_BLOCK_RE.findall(text)
    if identity_blocks and (contract.cast_planned_stages or contract.cast_genders):
        stage_by_name = dict(contract.cast_planned_stages)
        gender_by_name = dict(contract.cast_genders)
        paired_names = (
            list(contract.cast_names)
            if len(identity_blocks) == len(contract.cast_names)
            else (list(contract.cast_names[:1]) if len(identity_blocks) == 1 else [])
        )
        for cname, block in zip(paired_names, identity_blocks, strict=False):
            planned_stage = stage_by_name.get(cname, "")
            if planned_stage in {"child", "teen"}:
                if _PROMPT_ELDER_STAGE_RE.search(block) or _PROMPT_ELDER_CUE_RE.search(block):
                    violations.append(
                        f"planned stage={planned_stage!r} for {cname!r} "
                        "contradicts elder cue in prompt identity"
                    )
            elif planned_stage == "adult":
                if _PROMPT_ELDER_STAGE_RE.search(block):
                    violations.append(
                        f"planned stage='adult' for {cname!r} "
                        "contradicts stage='elder' in prompt identity"
                    )
                elif _PROMPT_ELDER_CUE_RE.search(block) and not _INHERENT_ELDER_NAME_RE.search(
                    cname
                ):
                    violations.append(
                        f"planned stage='adult' for {cname!r} "
                        "contradicts elderly 60s-70s cue in prompt identity"
                    )

            expected_gender = gender_by_name.get(cname, "")
            if expected_gender == "female" and _PROMPT_MALE_GENDER_RE.search(block):
                violations.append(
                    f"expected gender='female' for {cname!r} "
                    "contradicts male cue in prompt identity"
                )
            elif expected_gender == "male" and _PROMPT_FEMALE_GENDER_RE.search(block):
                violations.append(
                    f"expected gender='male' for {cname!r} "
                    "contradicts female cue in prompt identity"
                )

    return violations
