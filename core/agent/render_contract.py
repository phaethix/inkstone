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
from core.agent.state import AgentState
from core.agent.unlettered import (
    handwritten_marks,
    surface_is_blank,
    unquoted,
    visible_written_stationery,
)
from core.schemas import PagePanelSpec, ShotDecision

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


def is_solo_corridor(
    spec: PagePanelSpec,
    shot: ShotDecision | None,
    *,
    supporting_roles: tuple[str, ...] | None = None,
    background_roles: tuple[str, ...] | None = None,
) -> bool:
    """True only when 1 cast person is genuinely alone in a corridor/hallway."""
    if shot is None or len(shot.people) != 1:
        return False
    canonical_setting = resolve_canonical_setting(spec, shot)
    place = f"{canonical_setting} {spec.action or ''} {shot.action or ''}"
    if not _CORRIDOR_RE.search(place):
        return False
    action = f"{spec.action or ''} {shot.action or ''}"
    if supporting_roles is None:
        supporting_roles = _split_roles(action_supporting_figures(action))
    if background_roles is None:
        background_roles = _split_roles(action_background_extras(action))
    if supporting_roles or background_roles:
        return False
    if staged_figure_count(action):
        return False
    if _OTHER_PERSON_CORRIDOR_RE.search(action):
        return False
    sole_person = next(iter(shot.people.values()))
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
    del state  # Reserved for future bible/era contract fields.
    resolved_shot = shot if shot is not None else spec.shot_decision
    cast_names = tuple(resolved_shot.people.keys()) if resolved_shot else ()
    cast_count = len(cast_names)
    canonical_setting = resolve_canonical_setting(spec, resolved_shot)

    action_blob = " ".join(
        filter(
            None,
            (
                spec.action,
                resolved_shot.action if resolved_shot else "",
                rendered_action,
            ),
        )
    )
    # Scope supporting/background figures strictly to the panel's depicted action
    # (and explicit redraw note), never background source prose copied into shot.setting.
    supporting_roles = _split_roles(action_supporting_figures(action_blob, note))
    background_roles = _split_roles(action_background_extras(action_blob, note))
    has_supporting = bool(supporting_roles or background_roles or staged_figure_count(action_blob))

    solo_corr = is_solo_corridor(
        spec,
        resolved_shot,
        supporting_roles=supporting_roles,
        background_roles=background_roles,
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

    return violations
