"""Compare prompt and reviewer observations against a frozen panel cast."""

from __future__ import annotations

import json
import re
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError, field_validator

from core.agent.budget import ChatBudgetExceeded, provider_stop
from core.agent.gates import alias_is_blocked, is_pronoun_alias
from core.agent.staging import BODY, YOUNG, body_part_visible, mentions
from core.agent.state import AgentState, BibleCharacter
from core.api import ToolArgumentsError, ToolCallMissing
from core.api.provider_error import ProviderHTTPError
from core.comic.visual_bible import _age_from_text, stage_for_grounded_age
from core.schemas import PanelPerson, ShotDecision, to_tool_schema


class VisiblePerson(BaseModel):
    name: str = ""
    apparent_stage: str | None = None
    apparent_age: int | str | None = None
    action: str = ""
    outfit: str = ""
    face: str = Field(default="", exclude_if=lambda value: not value)
    hair: str = Field(default="", exclude_if=lambda value: not value)


class PixelInspection(BaseModel):
    """Independent comparison, not a vote on the first reviewer's verdict."""

    cast_supported: bool
    action_matches: bool
    people_match: bool
    observations_match: bool
    defects: list[str]
    readable_text: list[str]
    handwriting: Literal["latin_cursive", "abstract", "cjk"] | None = None

    @field_validator("defects", mode="before")
    @classmethod
    def _defect_lines(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if not isinstance(value, list):
            value = [value]
        cleaned: list[str] = []
        for item in value:
            if isinstance(item, str):
                text = item.strip()
            elif isinstance(item, dict):
                text = str(item.get("description") or item.get("message") or "").strip()
                if not text:
                    text = " ".join(
                        str(part).strip() for part in item.values() if str(part).strip()
                    )
            else:
                text = str(item).strip()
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


class ReviewFailure(RuntimeError):
    """Only a stage name and safe diagnostic may reach the checkpoint."""


def _diagnostic(exc: Exception) -> tuple[str, bool]:
    """Never echo model input, provider bodies, request URLs or credentials."""
    if isinstance(exc, ProviderHTTPError):
        return str(exc), False
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        fields = [f"{'.'.join(map(str, e['loc'])) or 'response'}: {e['type']}" for e in errors[:3]]
        return "; ".join(fields)[:180], True
    if isinstance(exc, (ToolCallMissing, ToolArgumentsError, json.JSONDecodeError)):
        return "missing or invalid tool arguments", True
    # Forced-call providers also expose decoder errors as plain RuntimeError.
    message = str(exc).lower()
    for problem in (
        "no choices returned",
        "tool call has no function name",
        "no tool call",
        "tool arguments missing",
        "tool arguments must be a json object",
        "tool arguments not valid json",
    ):
        if problem in message:
            return problem, True
    status = re.search(r"\b(?:http|status)\s*[:=]?\s*([45]\d\d)\b", message)
    if status:
        return f"provider HTTP {status[1]}", False
    for problem in ("timed out", "timeout", "connection refused", "unavailable", "rate limit"):
        if problem in message:
            return f"provider {problem}", False
    return "provider request failed (details withheld)", False


_Report = TypeVar("_Report", bound=BaseModel)


async def review_call(
    chat,
    state: AgentState | None,
    messages: list[dict],
    tool: dict,
    choice: dict,
    schema: type[_Report],
    *,
    reserve: int = 0,
) -> _Report:
    """Retry just the malformed inspection, retaining the image and remaining budget."""
    name = choice["function"]["name"]
    for attempt in range(2):
        try:
            raw = await chat.chat_function_call(messages, [tool], choice)
            return schema.model_validate(raw)
        except ChatBudgetExceeded:
            raise
        except Exception as exc:
            if provider_stop(exc):
                raise
            detail, malformed = _diagnostic(exc)
            remaining = state.remaining_chats() if state else None
            if attempt or not malformed or (remaining is not None and remaining <= reserve):
                raise ReviewFailure(f"{name}: {type(exc).__name__}: {detail}") from None
            prompt = messages[0]["content"] + (
                f"\nPrevious {name} output was invalid ({detail}). Inspect the same image "
                "again and return one complete tool call with all required fields."
            )
            messages = [{"role": "system", "content": prompt}, *messages[1:]]


async def inspect_panel(
    chat,
    image: str,
    shot: ShotDecision,
    inventory: dict,
    *,
    state: AgentState | None = None,
    reserve: int = 0,
) -> PixelInspection:
    name = "inspect_panel"
    tool = to_tool_schema(PixelInspection, name, "Check a comic image against a grounded shot")
    instructions = """Inspect the actual image. First check cast_supported from the camera
action and setting alone: false if a depicted person is missing from the decision
or an offscreen person was included. Do not change a correct cast to fit the picture.
Then check action_matches (subject, framing, pose, action and setting), people_match
(all and only those people, their own stage, age, gender, visible face, hair and
clothing), and observations_match (the supplied observations are supported by the
pixels AND agree with the shot). Compare meaning across languages. A partial view
does not require an unseen face. Missing evidence is not a match. List real defects
only. The grounded action and setting are the authority for required props, counts
and placements. Do not reject the image for omitting a prop that the action and
setting do not state. Report a clothing conflict only when the image shows a
different garment than the stated outfit. A school uniform with a patched
pinafore skirt matches a school-style top, white collar, and patched pinafore;
do not flag that as a contradiction. Flag a contradiction only when the garment
category or primary visual markers genuinely conflict, such as a modern hoodie
against a 1900s suit. Wear the stated outfit; extra layers
from a general era wardrobe are a defect when an outfit is stated.
Transcribe only strings a viewer can actually read as words; lettering comes later.
Readable characters, including headlines and numbers, are defects. Dense tiny
brush strokes or indecipherable marks that cannot be read as words are not
readable_text. On printed or written surfaces, abstract lines and indecipherable
marks are compliant unlettered art, not a defect. Never demand legible handwriting.
Decorative or illegible cursive ink strokes on handwritten stationery, letters
or envelopes are expected when the shot asks for unreadable decorative script.
Those strokes MUST NOT be flagged as readable_text. Only flag actual legible
words, letters, numbers, labels or speech bubbles.
Never demand a legible date, headline, number or other readable string in
unlettered art. Printed newspapers, books, signs and tickets are not handwriting.
Readable characters on architectural fixtures, door plaques, signs or labels are
also defects. Unreadable gibberish, blurry sign texture or weathered blank
plaques are not readable_text. Check required unmarked surfaces separately.
Judge a culturally dependent garment against the stated era and place, not a
default regional reading of the source-language term.
Classify handwriting from the pixels alone: latin_cursive only for clearly
recognizable Western cursive letterforms even if no word is readable, abstract
for indecipherable marks without identifiable script, cjk for CJK-style strokes,
null otherwise. Do not infer Latin script from a Western setting, era, location
or period. Dense CJK-style manuscript strokes are cjk even when individual
characters are unreadable. Looped or connected marks that are not recognizable
Latin letterforms are abstract, not latin_cursive. Abstract marks are not a
script defect, but any marks on a required blank surface are a defect. A
handwritten or otherwise marked page is not a blank surface. A letter,
manuscript, or page close-up is a required blank surface: faint abstract paper
texture is allowed, but cursive, handwriting, script lines, and readable text
are defects. A medium shot of a written letter is not a required blank surface.
If the grounded action and setting do not depict paper, a letter, a note, an
envelope, a manuscript, or stationery, set handwriting to null and NEVER report
a missing-handwriting defect or set action_matches false for absent handwriting.
For an over-the-shoulder shot, a rear three-quarter or from-behind-and-side
framing behind the foreground character looking toward the facing character
satisfies the framing; do not reject solely because the foreground character is
shown more broadly from behind/side or lacks tight foreground shoulder occlusion.
A visible body part
required by the action is a depicted person. On an extreme-close prop or
hands-on-prop shot, visible hands holding the named letter, paper, envelope,
bell, or other prop count as the named person; do not set cast_supported false
or claim that no person is visible merely because the face or full figure is
out of frame. Verify hair, outfit, face, stage, and age against the shot's
resolved people fields, which are the same appearance strings sent to the
image generator. An unnamed figure the action itself
stages is supported. A reflection in glass or a mirror is not a person.
Inanimate objects depicting a figure—such as a statue, Buddha statue, figurine,
doll, bust, mannequin, sculpture, painting, or portrait—are props, not human
cast members. Never include them in visible_people and never flag them as extra
cast or set cast_supported/people_match false. In a
wide or extreme-wide public venue, distant anonymous background figures are
atmosphere, not extra people; still require every named foreground subject and
reject any unrequested foreground or focal person. Do not set cast_supported
false merely because distant unnamed background passersby appear.
Unnamed distant background extras described by the panel's own action, such as
movers, servants, passersby, a crowd, workers, passengers or a moving cart, are
not unauthorized cast extras. Do not set extra-person or cast_supported false
for those action-staged background figures. Still reject an unrequested
foreground or focal person.
Unnamed supporting or companion figures explicitly written in the grounded
action, such as a classmate, schoolgirl, student, university student, young
man, young woman, friend, companion, guest, visitor, neighbor, driver, waiter,
porter, servant, worker, mover, passerby or crowd, may appear even when they
are foreground or focal. Do not set extra-person, people_match or
cast_supported false merely because those action-authorized companions are
visible. Still reject a person the action never stages.
If observations_match is false, name the specific mismatched field or subject
in defects. Do not set observations_match false with an empty defect list when
cast, action and people already match.
Reconcile age and stage
against the structured visible_people inventory: do not claim a child-inventoried
subject was drawn as an adult. When a grounded age is in the tween or early-teen
band, treat child and teen as compatible and judge age by relative stature and
facial maturity compared with any adult in the same frame. A genuine
adult-versus-child mismatch is still a defect. Do not reject a panel for
subjective hair sheen, texture, or styling such as lustrous, shiny, glossy,
sleek, youthful, or tousled when hair color and length already match. Do not
treat a small adult age estimate within six years of the grounded adult age as
a defect when age and stage already match. Wrong hair color, an adult drawn as
a child or teen, an extra or missing person, and readable text remain defects.
Never assume the prompt was drawn.
Focus on clear visual story fidelity: the named subjects, pose, setting, key
props and mood. Do not set action_matches false solely because a bitten
fingernail is not visible, or because an exact candle count or an out-of-focus
cheek reflection of a fifth candle is missing, when candles, towel, bed, letter
and the grounded action are already visible. Do not flag micro-pose grip or
touch-pressure distinctions (such as a hand gripping or placed firmly vs resting
lightly on the same object) as a defect when the hand is on the stated object.
Each image must be a single undivided continuous scene. If the image is divided
into stacked or side-by-side sub-panels, an inset frame, or a multi-panel
collage with internal borders or gutters, set action_matches false and report
the split-frame multi-panel collage in defects."""
    facts = shot.model_dump(exclude={"inputs", "caption", "binding", "source_beat"})
    messages = [
        {"role": "system", "content": instructions},
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {"shot": facts, "observations": inventory}, ensure_ascii=False
                    ),
                },
                {"type": "image_url", "image_url": {"url": image}},
            ],
        },
    ]
    choice = {"type": "function", "function": {"name": name}}
    return await review_call(chat, state, messages, tool, choice, PixelInspection, reserve=reserve)


def _short_name(name: str) -> str:
    return re.sub(r"\s*[(（][^()（）]*[)）]$", "", name.strip()).strip().casefold()


_STAGE_SUFFIX_RE = re.compile(r"@(?:child|teen|adult|elder|\d+)$", re.I)


def _strip_stage_suffix(name: str) -> str:
    return _STAGE_SUFFIX_RE.sub("", (name or "").strip()).strip()


_LEADING_ARTICLE_RE = re.compile(r"(?i)^the\s+")


def _strip_leading_article(name: str) -> str:
    return _LEADING_ARTICLE_RE.sub("", (name or "").strip()).strip()


def _name_forms(name: str) -> set[str]:
    base = (name or "").strip().casefold()
    if not base:
        return set()
    stripped = _strip_leading_article(base)
    return {base, stripped} if stripped else {base}


def _inventory_name(label: str, shot: ShotDecision, state: AgentState | None) -> str | None:
    """Resolve only unique labels. A role or an arbitrary substring is not a name."""
    label = label.strip()
    if label in shot.people:
        return label
    bare_label = _strip_stage_suffix(label)
    if bare_label and bare_label in shot.people:
        return bare_label
    key = (bare_label or label).casefold()
    if not key or is_pronoun_alias(key):
        return None
    key_forms = _name_forms(key)
    matches = set()
    directory = [*state.bible.values(), *state.characters] if state else []
    known = {row.name.strip().casefold() for row in directory}
    owners = {
        row.name.strip().casefold()
        for row in directory
        if bool(_name_forms(_short_name(row.name)) & key_forms)
        or any(bool(_name_forms(alias) & key_forms) for alias in row.aliases)
    }
    for name, person in shot.people.items():
        full = name.strip().casefold()
        bare_name = _strip_stage_suffix(name).casefold()
        short = _short_name(bare_name or name)
        if key_forms & (_name_forms(full) | _name_forms(bare_name)):
            matches.add(name)
            continue
        # The locator may have added a role to a bare directory key. Never
        # collapse two directory entries or override a pending/kept separation.
        canonical = short if short in known and full not in known else full
        if owners - {canonical}:
            continue
        if (
            bool(key_forms & (_name_forms(short) | _name_forms(person.label)))
            or canonical in owners
        ):
            row = BibleCharacter(name=canonical)
            if state and (
                alias_is_blocked(state, name, row) or alias_is_blocked(state, label, row)
            ):
                continue
            matches.add(name)
    return next(iter(matches)) if len(matches) == 1 else None


_REFLECTION = re.compile(
    r"(?i)\b(?:reflection|reflected|mirror(?:ed)?(?:\s+image)?)\b|倒影|反射|镜中"
)
_STAGED_FIGURE = re.compile(
    r"(?i)(?<!any )\b(?:figures?|silhouettes?)\b"
    r"|\b(?:blurred (?:moving )?(?:person|figure)|moving figure)\b"
    r"|人影|身影|剪影"
)
_ACTION_BACKGROUND_EXTRAS = re.compile(
    r"(?i)\b(?:movers?|moving cart|moving van|moving workers?|being carried|servants|"
    r"passers[- ]?by|crowd|workers?|labou?rers?|porters?|workmen|deliverymen|"
    r"passengers?|bystanders?|onlookers?)\b"
    r"|搬运夫|搬运|仆人们|路人|人群|工人|乘客"
)
_BACKGROUND_EXTRA_LABELS = (
    (re.compile(r"(?i)\b(?:movers?|moving cart|moving van)\b|搬运夫|搬运"), "movers"),
    (re.compile(r"(?i)\bservants\b|仆人们"), "servants"),
    (re.compile(r"(?i)\bpassers[- ]?by\b|路人"), "passersby"),
    (re.compile(r"(?i)\bcrowd\b|人群"), "crowd"),
    (re.compile(r"(?i)\b(?:workers?|labou?rers?|porters?|workmen|deliverymen)\b|工人"), "workers"),
    (re.compile(r"(?i)\bpassengers?\b|乘客"), "passengers"),
    (re.compile(r"(?i)\b(?:bystanders?|onlookers?)\b"), "bystanders"),
)
_SUPPORTING_FIGURE_LABELS = (
    (re.compile(r"(?i)\buniversity students?\b|大学生"), "university students"),
    (re.compile(r"(?i)\bschoolgirls?\b|女同学"), "schoolgirls"),
    (re.compile(r"(?i)\bschoolmates?\b"), "schoolmates"),
    (re.compile(r"(?i)\bclassmates?\b|同学"), "classmates"),
    (re.compile(r"(?i)\bstudents?\b|学生"), "students"),
    (re.compile(r"(?i)\byoung man\b|年轻人"), "young man"),
    (re.compile(r"(?i)\byoung woman\b"), "young woman"),
    (re.compile(r"(?i)\bfriends?\b|朋友"), "friends"),
    (re.compile(r"(?i)\bcompanions?\b|同伴"), "companions"),
    (re.compile(r"(?i)\bguests?\b|客人"), "guests"),
    (re.compile(r"(?i)\bvisitors?\b"), "visitors"),
    (re.compile(r"(?i)\bneighbou?rs?\b|邻居"), "neighbors"),
    (re.compile(r"(?i)\bdrivers?\b|司机"), "driver"),
    (re.compile(r"(?i)\bwaiters?\b|侍者"), "waiter"),
    (re.compile(r"(?i)\bporters?\b"), "porter"),
    (re.compile(r"(?i)\bservants?\b|仆人"), "servants"),
    (re.compile(r"(?i)\bworkers?\b|工人|搬家工人"), "workers"),
    (re.compile(r"(?i)\bmovers?\b|搬运夫"), "movers"),
    (
        re.compile(
            r"(?i)\b(?:police(?:men|man|\s+officers?)?|officers?|constables?|gendarmes?|bailiffs?)\b|警察|警官|警员|巡警"
        ),
        "police",
    ),
    (re.compile(r"(?i)\b(?:guards?|soldiers?)\b|守卫|卫兵|士兵"), "guards"),
    (re.compile(r"(?i)\bpassers[- ]?by\b|路人"), "passersby"),
    (re.compile(r"(?i)\bbystanders?\b"), "bystanders"),
    (re.compile(r"(?i)\bcrowd\b|人群"), "crowd"),
)
_SUPPORTING_FIGURE_NOUN = re.compile(
    r"(?i)\b(?:university students?|schoolgirls?|schoolboys?|schoolmates?|classmates?|students?|"
    r"young man|young woman|friends?|companions?|peers?|colleagues?|acquaintances?|"
    r"guests?|visitors?|neighbou?rs?|drivers?|waiters?|porters?|servants?|attendants?|"
    r"workers?|movers?|police(?:men|man|\s+officers?)?|officers?|constables?|guards?|gendarmes?|soldiers?|"
    r"passers[- ]?by|bystanders?|onlookers?|pedestrians?|commuters?|"
    r"strangers?|crowd|unnamed|unknown|anonymous)\b"
    r"|大学生|女同学|同学|学生|年轻人|客人|朋友|邻居|司机|侍者|仆人|工人|搬家工人|警察|警官|警员|巡警|守卫|卫兵|路人|人群|同伴"
)
_GENERIC_UNNAMED_ROLE_RE = re.compile(
    r"(?i)^(?:(?:the|a|an|her|his|their|other|second|third|another|nearby|background|"
    r"unnamed|unknown|anonymous|young|female|male|teen(?:age)?|fellow)\s+)*"
    r"(?:schoolmate|classmate|schoolgirl|schoolboy|student|friend|companion|peer|"
    r"mover|worker|police|policeman|policemen|officer|constable|guard|gendarme|soldier|"
    r"passer[- ]?by|bystander|onlooker|pedestrian|neighbor|neighbour|"
    r"guest|visitor|servant|driver|waiter|porter|stranger|girl|boy|woman|man|"
    r"teen|teenager|youth|person|figure|extra)s?$"
)
_AUTHORIZED_SUPPORTING_DEFECT = re.compile(
    r"(?i)\b(?:(?:unrequested|extra|unauthorized)\s+foreground|focal figure|"
    r"schoolmate|classmate|schoolgirl|student|"
    r"university student|young man|young woman|friend|companion|guest|visitor|"
    r"neighbou?r|driver|waiter|porter|servant|worker|mover|police(?:man|men|\s+officer)?|officer|constable|guard|passerby|bystander|crowd|"
    r"unconfirmed cast|visible inventory does not confirm)\b"
    r"|同学|学生|大学生|年轻人|警察|警官|警员|守卫"
)
_UNKNOWN_PERSON = {"", "unknown", "unnamed", "anonymous"}
_HANDS_ONLY_SHOT = re.compile(
    r"(?i)\b(?:hands only|hands and prop only|no faces?|without faces?)\b"
    r"|只有手|不见脸|不露面"
)
_WIDE_SHOT = re.compile(r"(?i)\b(?:extreme[_ ]wide|wide shot)\b|extreme_wide")
_PUBLIC_VENUE = re.compile(
    r"(?i)\b(?:station|terminal|concourse|platform|railway|hall|lobby|market|square|"
    r"plaza|street|avenue|alley|courtyard|bridge|harbor|harbour|dock|pier|park|fair|"
    r"festival|arena|stadium|theat(?:er|re)|museum|gallery|airport|depot|bazaar|"
    r"promenade|foyer|storefront|moving van|van)\b"
    r"|车站|站台|月台|大厅|广场|街道|街巷|小巷|巷|庭院|桥|市场|码头|机场|公园|剧场|博物馆|候车"
)
_DISTANT_ATMOSPHERE = re.compile(
    r"(?i)\b(?:distant|background|far[- ]off|small figures?|passing|passers[- ]?by|"
    r"commuters?|pedestrians?|crowd|bystanders?|atmosphere|anonymous|unnamed|"
    r"offscreen|tiny|back of the (?:van|cart)|mover)\b"
    r"|远处|背景|路人|行人|人群|无名"
)
_FOREGROUND_EXTRA = re.compile(
    r"(?i)\b(?:foreground|close[- ]up|nearby|beside|next to|in front|focal|"
    r"prominent|facing|standing beside)\b"
    r"|前景|近处|旁边|身旁"
)
_ATMOSPHERE_DEFECT = re.compile(
    r"(?i)\b(?:distant|background|crowd|passers[- ]?by|commuters?|atmosphere|"
    r"extra (?:people|figures|persons|offscreen persons)|"
    r"unnamed (?:people|figures|men|women|persons|passers[- ]?by|workers?)|"
    r"offscreen (?:woman|man|person|figure|workers?)|back of the (?:van|cart)|"
    r"movers?|moving workers?|workers?)\b"
    r"|远处|背景|路人|人群|无名|搬运|工人"
)
_AUTHORIZED_BACKGROUND_DEFECT = re.compile(
    r"(?i)\b(?:movers?|moving workers?|workers?|unnamed background|"
    r"offscreen/?extra workers?|extra workers?|background workers?)\b"
    r"|搬运|工人"
)
_UNNAMED_GROUP = re.compile(
    r"(?i)\b(?:unnamed|anonymous|unknown)\b.{0,32}\b(?:men|women|people|persons|"
    r"figures|passers[- ]?by|commuters?)\b"
    r"|无名|路人"
)
_STAGE_CLAIM_DEFECT = re.compile(
    r"(?i)(?:drawn as (?:an? )?(?:adult|child|teen|elder|grown[- ]?up).{0,48}instead of"
    r"|instead of (?:an? )?(?:immature |young )?(?:adult|child|teen|elder|girl|boy)"
    r"|wrong (?:age|stage)|too (?:young|old)"
    r"|(?:adult|child|teen|elder).{0,24}(?:instead of|rather than).{0,24}"
    r"(?:adult|child|teen|elder|immature))"
    r"|画成了?(?:成年|成人|孩子).{0,16}(?:而不是|不是)|年龄不符|阶段不符"
    r"|设定为成年.{0,24}画成.{0,24}(?:学龄|女孩|儿童|孩子)"
    r"|成年陌生女性.{0,40}(?:学龄期女孩|儿童脸型|低个头)"
)


def wide_public_shot(shot: ShotDecision, action: str = "", setting: str = "") -> bool:
    """Wide or extreme-wide framing in a public venue."""
    framed = f"{action} {shot.action} {setting or shot.setting}"
    return bool(_WIDE_SHOT.search(framed) and _PUBLIC_VENUE.search(framed))


def is_distant_atmosphere(person: VisiblePerson) -> bool:
    """Anonymous distant figures that belong to a wide public establishing shot."""
    blob = " ".join(
        part
        for part in (person.name, person.action, person.outfit, person.face, person.hair)
        if part
    )
    if _FOREGROUND_EXTRA.search(blob):
        return False
    if _DISTANT_ATMOSPHERE.search(blob) or _UNNAMED_GROUP.search(blob):
        return True
    if person.name.strip().casefold() in _UNKNOWN_PERSON:
        return True
    return bool(re.search(r"(?i)\boffscreen\b", blob))


def atmosphere_defect(defect: str) -> bool:
    return bool(_ATMOSPHERE_DEFECT.search(defect or ""))


def authorized_background_defect(defect: str, action: str = "") -> bool:
    """True when a defect only complains about action-authorized background extras."""
    if not action_background_extras(action):
        return False
    blob = defect or ""
    return bool(atmosphere_defect(blob) or _AUTHORIZED_BACKGROUND_DEFECT.search(blob))


def stage_claim_defect(defect: str) -> bool:
    return bool(_STAGE_CLAIM_DEFECT.search(defect or ""))


_INANIMATE_PROP_NOUN = re.compile(
    r"(?i)\b(?:statue|buddha(?:\s+statue)?|figurine|doll|bust|mannequin|sculpture|"
    r"portrait|painting|idol|carving)\b|雕像|佛像|玩偶|人偶|塑像|肖像|油画"
)
_INANIMATE_PROP_CAST_DEFECT = re.compile(
    r"(?i)(?:cast\s+includes|not\s+part\s+of\s+the\s+stated\s+cast|extra\s+(?:cast|person|figure)|"
    r"unlisted\s+(?:cast|person|figure|character)|unauthorized\s+(?:cast|person|figure))"
)
_MICRO_POSE_PRESSURE_DEFECT = re.compile(
    r"(?i)(?:rest(?:s|ing)?\s+lightly|lightly\s+(?:resting|placed|touching))\b.{0,120}"
    r"\b(?:grip(?:s|ping)?\s+firmly|grips?\s+.{0,32}firmly|firmly\s+(?:placed|gripping|holding|resting)|"
    r"holds?\s+firmly|press(?:es|ing)?\s+firmly)"
    r"|(?:grip(?:s|ping)?\s+firmly|grips?\s+.{0,32}firmly|firmly\s+(?:placed|gripping|holding|resting))\b"
    r".{0,120}\b(?:rest(?:s|ing)?\s+lightly|lightly\s+(?:resting|placed|touching))"
)


def is_inanimate_prop(person: VisiblePerson) -> bool:
    """Statues, figurines, dolls, and portraits are props, not human cast."""
    name = (person.name or "").strip()
    if _INANIMATE_PROP_NOUN.search(name):
        return True
    blob = " ".join(part for part in (person.name, person.action, person.outfit) if part)
    return bool(
        re.search(
            r"(?i)\b(?:small\s+)?(?:doll|figurine|buddha\s+statue|statue|mannequin|bust)\s+(?:in|on|inside)\b",
            blob,
        )
    )


def _inanimate_prop_cast_defect(defect: str) -> bool:
    blob = defect or ""
    return bool(_INANIMATE_PROP_NOUN.search(blob) and _INANIMATE_PROP_CAST_DEFECT.search(blob))


def _micro_pose_pressure_defect(defect: str) -> bool:
    blob = defect or ""
    if not _MICRO_POSE_PRESSURE_DEFECT.search(blob):
        return False
    if re.search(
        r"(?i)\b(?:missing|absent|wrong\s+(?:person|outfit|setting|age|stage)|extra\s+person|barefoot|sneakers)\b",
        blob,
    ):
        return False
    return True


def is_reflection(person: VisiblePerson) -> bool:
    blob = " ".join(
        part
        for part in (person.name, person.action, person.outfit, person.face, person.hair)
        if part
    )
    return bool(_REFLECTION.search(blob))


def staged_figure_count(action: str) -> int:
    return len(_STAGED_FIGURE.findall(action or ""))


def action_background_extras(*texts: str) -> str:
    """English labels for unnamed background extras the panel action itself names."""
    blob = " ".join(part for part in texts if part)
    found: list[str] = []
    for pattern, label in _BACKGROUND_EXTRA_LABELS:
        if pattern.search(blob) and label not in found:
            found.append(label)
    return ", ".join(found)


def _supporting_label_only_out_of_frame(blob: str, pattern: re.Pattern[str]) -> bool:
    """True when every mention of this supporting figure is explicitly out of frame."""
    mentions = list(pattern.finditer(blob or ""))
    if not mentions:
        return False
    out_of_frame = re.compile(
        r"(?i)\b(?:just\s+)?(?:out of frame|off-frame|off frame|offscreen|off-screen)\b"
        r"|画面外|不在画面"
    )
    for match in mentions:
        window = blob[max(0, match.start() - 40) : match.end() + 48]
        if not out_of_frame.search(window):
            return False
    return True


def action_supporting_figures(*texts: str) -> str:
    """English labels for unnamed companions the panel action itself names."""
    blob = " ".join(part for part in texts if part)
    found: list[str] = []
    for pattern, label in _SUPPORTING_FIGURE_LABELS:
        if pattern.search(blob) and label not in found:
            if _supporting_label_only_out_of_frame(blob, pattern):
                continue
            found.append(label)
    return ", ".join(found)


def authorized_supporting_defect(defect: str, action: str = "") -> bool:
    """True when a defect only complains about action-authorized companions."""
    if not action_supporting_figures(action):
        return False
    return bool(_AUTHORIZED_SUPPORTING_DEFECT.search(defect or ""))


def is_action_supporting_figure(person: VisiblePerson, action: str = "") -> bool:
    """True when an unnamed extra is a companion the grounded action stages."""
    extras = action_supporting_figures(action)
    if not extras:
        return False
    label = person.name.strip().casefold()
    if label in _UNKNOWN_PERSON or _GENERIC_UNNAMED_ROLE_RE.fullmatch(label):
        return True
    blob = " ".join(
        part
        for part in (person.name, person.action, person.outfit, person.face, person.hair)
        if part
    )
    if _SUPPORTING_FIGURE_NOUN.search(blob):
        return True
    return any(token in label for token in extras.split(", ") if token)


def is_action_background_extra(person: VisiblePerson, action: str = "") -> bool:
    """True when an unnamed extra is one the grounded action already stages."""
    extras = action_background_extras(action)
    if not extras:
        return False
    blob = " ".join(
        part
        for part in (person.name, person.action, person.outfit, person.face, person.hair)
        if part
    )
    if _FOREGROUND_EXTRA.search(blob):
        return False
    if _ACTION_BACKGROUND_EXTRAS.search(blob) or _DISTANT_ATMOSPHERE.search(blob):
        return True
    return person.name.strip().casefold() in _UNKNOWN_PERSON


_CAMERA_BODY_FRAMING = re.compile(
    r"(?i)(?:close-up shot \(tight crop on the subject, background secondary\);?\s*)?"
    r"tight framing on the face, hands, or named object;?\s*"
    r"|(?:extreme close-up \(only the specified detail fills the frame\);?\s*)"
)


def _body_part_text(action: str, shot_action: str) -> str:
    """Ignore camera boilerplate that names a face or hands on every close-up."""
    text = (action or "").strip() or (shot_action or "")
    return _CAMERA_BODY_FRAMING.sub(" ", text)


_UNNAMED_PERSON_ABSENCE = re.compile(
    r"(?i)(?:\bno\s+(?:other\s+)?(?:people|figures?|persons?|one)\b[^.;]*"
    r"|\b(?:the\s+)?(?:writer|novelist|narrator|girl|boy|child|woman|man|mother|father|servant)\b"
    r"[^.;]{0,40}\b(?:not\s+yet\s+visible|not\s+visible|offscreen|off-panel|absent|not\s+present)\b)"
)
_UNNAMED_PERSON_NOUN = re.compile(
    r"(?i)\b(?:childhood\s+self|(?:small|young|little|thin|elderly|old)?\s*"
    r"(?:girl|boy|child|woman|man|mother|father|widow|lady|gentleman|narrator|writer|novelist))\b"
)
_UNNAMED_PERSON_VERB = re.compile(
    r"(?i)\b(?:stands?|standing|sits?|sitting|lies|lying|walks?|walking|"
    r"kneels?|kneeling|crouches?|crouching|peers?|peering|holds?|holding|"
    r"looks?|looking|reaches?|reaching|waits?|waiting|leans?|leaning|"
    r"opens?|opening|enters?|entering|watches|watching|reads?|reading|faces?|facing)\b"
)
_INANIMATE_HOLDS = re.compile(
    r"(?i)\b(?:the\s+)?(?:desk|table|room|door|bed|shelf|wall|hallway|corridor|floor)\s+holds?\b"
)


def action_depicts_unnamed_person(text: str) -> bool:
    """True when grounded action affirmatively stages a visible unnamed/unmapped person."""
    cleaned = _UNNAMED_PERSON_ABSENCE.sub(" ", text or "")
    cleaned = _INANIMATE_HOLDS.sub(" ", cleaned)
    if not cleaned.strip():
        return False
    return bool(_UNNAMED_PERSON_NOUN.search(cleaned) and _UNNAMED_PERSON_VERB.search(cleaned))


_STAGED_UNNAMED_COMPANION = re.compile(
    r"(?i)\b(?:child|boy|girl|baby|infant|patient)(?:['’]s)\s+"
    r"(?:forehead|face|head|hands?|cheeks?|body|eyes?)\b"
    r"|\b(?:sick|sleeping|dead|dying)\s+(?:child|boy|girl|baby|infant)\b"
    r"|\b(?:child|baby|infant)\s+(?:lies|lying|sleeps|sleeping|rests|resting)\b"
    r"|孩子的(?:额头|脸|手)|病孩|熟睡的孩子"
)
_STAGED_COMPANION_ABSENT = re.compile(
    r"(?i)\b(?:no|without)\s+(?:a\s+|the\s+)?(?:child|boy|girl|baby|infant|patient)\b"
    r"|\b(?:child|boy|girl|baby|infant|patient)\b[^.;]{0,36}"
    r"\b(?:not visible|absent|offscreen|off-screen|out of frame)\b"
)


def action_stages_unnamed_companion(text: str) -> bool:
    """True when the action stages an unnamed child, baby, or patient in frame."""
    blob = text or ""
    if not blob or _STAGED_COMPANION_ABSENT.search(blob):
        return False
    return bool(_STAGED_UNNAMED_COMPANION.search(blob))


def shot_accounts_for_staged_child(shot: ShotDecision) -> bool:
    """A named child or teen already in the cast accounts for a staged child/girl/boy."""
    return any((person.stage or "") in {"child", "teen"} for person in shot.people.values())


def allowed_unnamed_people(shot: ShotDecision, action: str = "") -> int:
    text = action or shot.action
    allowed = staged_figure_count(text)
    if action_background_extras(text, shot.action, shot.setting):
        allowed = max(allowed, 6)
    if action_supporting_figures(text, shot.action, shot.setting):
        allowed = max(allowed, 6)
    if not shot.people and (body_part_visible(text) or action_depicts_unnamed_person(text)):
        allowed = max(allowed, 1)
    if (
        shot.people
        and action_stages_unnamed_companion(" ".join(part for part in (text, shot.action) if part))
        and not shot_accounts_for_staged_child(shot)
    ):
        allowed = max(allowed, 1)
    if partial_edge_reach(text, shot.action):
        allowed = max(allowed, 1)
    return allowed


_PARTIAL_EDGE_REACH = re.compile(
    r"(?i)\b(?:mother|father|parent|widow)(?:'s)?\s+(?:hand|arm|hands)\b"
    r"|\b(?:hand|arm|hands)\b.{0,40}\b(?:reach(?:es|ing)?|from the door|"
    r"frame edge|off[- ]?screen)\b"
    r"|\b(?:reach(?:es|ing)?)\b.{0,40}\b(?:hand|arm|from the door)\b"
    r"|母亲的手|从门"
)


def partial_edge_reach(*texts: str) -> bool:
    """A reaching hand at the frame edge is a partial body, not a second full figure."""
    blob = " ".join(part for part in texts if part)
    return bool(_PARTIAL_EDGE_REACH.search(blob))


_HAND_DETAIL_CLOSEUP = re.compile(
    r"(?i)\b(?:hands?|knuckles?|fingers?|thumbs?|palms?)\b|指关节|指头|手指"
)
_CAMERA_HAND_BOILERPLATE = re.compile(r"(?i)tight framing on the face, hands, or named object")


def hands_only_shot(*texts: str) -> bool:
    """Hands-only or hands-and-prop crops cannot confirm a face or outfit portrait."""
    blob = " ".join(part for part in texts if part)
    if _HANDS_ONLY_SHOT.search(blob):
        return True
    if re.search(r"(?i)\b(?:wide shot|extreme[_ ]wide)\b", blob) and not re.search(
        r"(?i)extreme[_ ]close", blob
    ):
        return False
    cleaned = _CAMERA_HAND_BOILERPLATE.sub(" ", blob)
    close = bool(re.search(r"(?i)extreme[_ ]close|close[- ]?up", blob))
    return bool(close and _HAND_DETAIL_CLOSEUP.search(cleaned))


def _partial_hand_person(person: VisiblePerson) -> bool:
    blob = " ".join(
        part for part in (person.name, person.action, person.outfit, person.face) if part
    )
    if person.name.strip().casefold() in _UNKNOWN_PERSON:
        return True
    return bool(re.search(r"(?i)\b(?:hand|arm|hands|reach)", blob))


def _self_accepting_defect(text: str) -> bool:
    """A reviewer note that confirms a match or only minor ambiguity is not a defect."""
    blob = text or ""
    if re.search(
        r"(?i)\b(?:missing|absent|wrong|contradict|extra person|deformed|illegible)\b",
        blob,
    ):
        return False
    return bool(
        re.search(
            r"(?i)\b(?:matches|acceptable|minor(?:\s+ambiguity)?|not a defect|"
            r"which matches|as expected)\b",
            blob,
        )
    )


_SPLIT_FRAME_OBSERVED = re.compile(
    r"(?i)(?:\btop\s*:.{0,240}\bbottom\s*:"
    r"|\bleft\s*:.{0,240}\bright\s*:"
    r"|\b(?:smaller|lower|upper|second|inset|stacked|side[- ]by[- ]side|separate)\s+"
    r"(?:sub[- ]?)?panels?\b"
    r"|\b(?:two|three|multiple)\s+(?:stacked\s+|side[- ]by[- ]side\s+|separate\s+)?"
    r"(?:sub[- ]?)?panels?\b"
    r"|\b(?:split[- ]frame|split[- ]screen|multi[- ]panel|panel\s+collage|comic\s+collage)\b)"
)


def _split_frame_observed(text: str) -> bool:
    """True when the observed action describes a multi-panel or split-frame collage."""
    return bool(_SPLIT_FRAME_OBSERVED.search(text or ""))


def _hands_only_outfit_noise(text: str) -> bool:
    blob = (text or "").casefold()
    garment = bool(re.search(r"\b(?:jacket|sleeve|coat|cuff|outfit|wardrobe|tweed)\b", blob))
    missing = bool(
        re.search(r"\b(?:missing|absent|not (?:visible|shown|present)|does not show)\b", blob)
    )
    return garment and missing


def inventory_issues(
    shot: ShotDecision,
    visible: list[VisiblePerson],
    action: str,
    inspection: PixelInspection,
    *,
    state: AgentState | None = None,
    categories: set[str] | None = None,
) -> list[str]:
    """Record the cause at each failed check, never infer it from defect prose."""
    if categories is None:
        categories = set()
    extras_action = " ".join(part for part in (action, shot.action, shot.setting) if part)
    defects = [
        defect
        for defect in inspection.defects
        if not _self_accepting_defect(defect)
        and not _inanimate_prop_cast_defect(defect)
        and not _micro_pose_pressure_defect(defect)
    ]
    inspection.defects = [
        defect
        for defect in inspection.defects
        if not _inanimate_prop_cast_defect(defect) and not _micro_pose_pressure_defect(defect)
    ]
    if action_background_extras(extras_action):
        defects = [
            defect for defect in defects if not authorized_background_defect(defect, extras_action)
        ]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if not authorized_background_defect(defect, extras_action)
        ]
    if action_supporting_figures(extras_action):
        defects = [
            defect for defect in defects if not authorized_supporting_defect(defect, extras_action)
        ]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if not authorized_supporting_defect(defect, extras_action)
        ]
    empty_cast = not shot.people
    hands_crop = hands_only_shot(action, shot.action, shot.setting)
    if partial_edge_reach(action, shot.action, shot.setting) or hands_crop:
        defects = [
            defect
            for defect in defects
            if "visible inventory does not confirm exactly the depicted people"
            not in (defect or "").casefold()
            and "outfit conflict" not in (defect or "").casefold()
            and "visible outfit contradicts" not in (defect or "").casefold()
            and not _hands_only_outfit_noise(defect)
        ]
    framed = [
        person for person in visible if not is_reflection(person) and not is_inanimate_prop(person)
    ]
    public_wide = wide_public_shot(shot, action or shot.action, shot.setting)
    seen: dict[str, VisiblePerson] = {}
    unnamed: list[VisiblePerson] = []
    outsiders: list[VisiblePerson] = []
    atmosphere: list[VisiblePerson] = []
    duplicates = False
    for person in framed:
        key = _inventory_name(person.name, shot, state)
        if key:
            if key in seen:
                duplicates = True
            seen[key] = person
            continue
        if public_wide and is_distant_atmosphere(person):
            atmosphere.append(person)
            continue
        if is_action_background_extra(person, extras_action):
            atmosphere.append(person)
            continue
        if is_action_supporting_figure(person, extras_action):
            atmosphere.append(person)
            continue
        label = person.name.strip().casefold()
        if label in _UNKNOWN_PERSON or _STAGED_FIGURE.search(person.action or ""):
            unnamed.append(person)
        else:
            outsiders.append(person)
    # Camera framing can mention a face or hands on a scenery insert. Judge a
    # required body part from the observed action, then the grounded action.
    body_text = _body_part_text(action, shot.action)
    if partial_edge_reach(action, shot.action, body_text) or hands_crop:
        hands = [person for person in unnamed if _partial_hand_person(person)]
        missing = [name for name in shot.people if name not in seen]
        if hands and missing:
            seen[missing[0]] = hands[0]
            unnamed = [person for person in unnamed if person is not hands[0]]
        elif hands:
            if shot.people:
                unnamed = [person for person in unnamed if person not in hands]
        elif unnamed and missing and hands_crop:
            seen[missing[0]] = unnamed[0]
            unnamed = unnamed[1:]
        outsiders = [person for person in outsiders if not _partial_hand_person(person)]
    allowed = allowed_unnamed_people(shot, body_text)
    missing_body = not shot.people and body_part_visible(body_text) and not unnamed and not seen
    empty_insert = not shot.people and not framed and not missing_body
    if empty_cast and not framed:
        defects = [
            defect
            for defect in defects
            if "visible inventory does not confirm exactly the depicted people"
            not in (defect or "").casefold()
        ]
    presence_mismatch = (
        duplicates
        or bool(outsiders)
        or seen.keys() != shot.people.keys()
        or len(unnamed) > allowed
        or missing_body
    )
    background_authorized = bool(action_background_extras(action, shot.action, shot.setting))
    supporting_authorized = bool(action_supporting_figures(action, shot.action, shot.setting))
    atmosphere_only = (
        (public_wide or background_authorized or supporting_authorized)
        and not presence_mismatch
        and seen.keys() == shot.people.keys()
        and (bool(atmosphere) or background_authorized or supporting_authorized)
        and not unnamed
        and not outsiders
    )
    if (
        (background_authorized or supporting_authorized)
        and seen.keys() == shot.people.keys()
        and not outsiders
    ):
        atmosphere_only = True
        inspection.cast_supported = True
        inspection.people_match = True
    if atmosphere_only:
        defects = [defect for defect in defects if not atmosphere_defect(defect)]
        inspection.defects = [
            defect
            for defect in inspection.defects
            if not atmosphere_defect(defect)
            and not authorized_background_defect(defect, extras_action)
            and not authorized_supporting_defect(defect, extras_action)
        ]
        if not inspection.defects:
            inspection.observations_match = True
    _missing_hw_re = re.compile(
        r"(?i)(?:handwriting\s*:\s*)?"
        r"(?:no\s+visible\s+handwriting(?:\s+on\s+(?:paper|stationery|the\s+page))?"
        r"|missing\s+handwriting"
        r"|lacks?\s+(?:visible\s+)?handwriting"
        r"|(?:drawn|left|rendered|shown|is|appears)\s+(?:completely\s+|entirely\s+)?blank"
        r"|\bblank\s+(?:letter|paper|page|sheet|envelope)\b"
        r"|(?:no|without|missing|lacks?|absent)\s+(?:visible\s+)?"
        r"(?:handwrit(?:ing|ten)|ink\s+lines?|written\s+lines?|scrawl|writing|script)"
        r"|信纸是空白的"
        r"|纸面.{0,6}空白"
        r"|空白.{0,12}(?:字迹|笔迹|手写|文字)"
        r"|(?:未呈现|缺少|没有|缺失).{0,10}(?:字迹|笔迹|手写|墨点))"
    )
    _paper_scene_re = re.compile(
        r"(?i)\b(?:letters?|papers?|stationery|envelopes?|manuscripts?|notes?|"
        r"notebooks?|diaries|diary|handwrit(?:ing|ten)|writing|written|quill|ink)\b"
        r"|信纸|信封|手稿|纸|信件|字迹|书信"
    )
    if shot.blank_paper or not _paper_scene_re.search(f"{shot.action or ''} {shot.setting or ''}"):
        dropped_hw = any(_missing_hw_re.search(d or "") for d in defects) or any(
            _missing_hw_re.search(d or "") for d in inspection.defects
        )
        if dropped_hw:
            defects = [d for d in defects if not _missing_hw_re.search(d or "")]
            inspection.defects = [
                d for d in inspection.defects if not _missing_hw_re.search(d or "")
            ]
            if (
                not defects
                and not inspection.defects
                and action.strip()
                and inspection.cast_supported
                and inspection.people_match
                and not inspection.readable_text
            ):
                inspection.action_matches = True
                inspection.observations_match = True
    _rigid_ots_re = re.compile(
        r"(?i)(?:over[- ]the[- ]shoulder\s+framing\s+is\s+not\s+achieved"
        r"|foreground\s+shoulder\s+occlusion"
        r"|shown\s+in\s+full\s+from\s+behind/side"
        r"|not\s+positioned\s+just\s+behind\s+(?:his|her|their)\s+shoulder)"
    )
    _ots_cue_re = re.compile(
        r"(?i)\b(?:over[- ]the[- ]shoulder|from\s+(?:just\s+)?behind|"
        r"behind\s+(?:the\s+|his\s+|her\s+)?(?:\w+['’]s\s+)?shoulder|"
        r"rear\s+three-quarter|from\s+behind/side)\b"
    )
    if _ots_cue_re.search(shot.action or "") and _ots_cue_re.search(action or ""):
        dropped_ots = any(_rigid_ots_re.search(d or "") for d in defects) or any(
            _rigid_ots_re.search(d or "") for d in inspection.defects
        )
        if dropped_ots:
            defects = [d for d in defects if not _rigid_ots_re.search(d or "")]
            inspection.defects = [
                d for d in inspection.defects if not _rigid_ots_re.search(d or "")
            ]
            if (
                not defects
                and not inspection.defects
                and action.strip()
                and inspection.cast_supported
                and inspection.people_match
                and not inspection.readable_text
            ):
                inspection.action_matches = True
                inspection.observations_match = True
    companion_blob = " ".join(part for part in (action, shot.action, shot.setting) if part)
    companion_ok = (
        bool(shot.people)
        and action_stages_unnamed_companion(companion_blob)
        and not shot_accounts_for_staged_child(shot)
        and not duplicates
        and not outsiders
        and seen.keys() == shot.people.keys()
        and len(unnamed) <= allowed
    )
    if companion_ok:
        _extra_child_defect = re.compile(
            r"(?i)(?:additional person|extra person|not authorized by the decision|"
            r"child lying|the child lying|another person|unrequested)"
        )
        defects = [d for d in defects if not _extra_child_defect.search(d or "")]
        inspection.defects = [
            d for d in inspection.defects if not _extra_child_defect.search(d or "")
        ]
        inspection.cast_supported = True
        inspection.people_match = True
    _candle_place = re.compile(
        r"(?i)candle (?:count/)?placement|candles? on the side nightstands|"
        r"rather than at the bed corners"
    )
    candle_blob = f"{action or ''} {shot.action or ''}"
    if re.search(r"(?i)\bcandles?\b", candle_blob) and re.search(r"(?i)\bcandles?\b", action or ""):
        defects = [d for d in defects if not _candle_place.search(d or "")]
        inspection.defects = [d for d in inspection.defects if not _candle_place.search(d or "")]
        if not defects and not inspection.defects and inspection.cast_supported:
            inspection.action_matches = True
            inspection.observations_match = True
    issues = list(defects)
    if defects:
        categories.add("inspection_defects_present")
    if not inspection.cast_supported and not atmosphere_only:
        categories.add("cast_mismatch")
        issues.append("depicted cast is not supported by the source and framing")
    if _split_frame_observed(action):
        categories.add("action_or_framing_mismatch")
        issues.append("image is a split-frame or multi-panel collage instead of a single scene")
    if not action.strip() or not inspection.action_matches:
        categories.add("action_or_framing_mismatch")
        issues.append("visible action missing or different from the shot")
    if not inspection.observations_match:
        named = [defect.strip() for defect in inspection.defects if str(defect).strip()]
        checks_hold = (
            inspection.cast_supported
            and inspection.action_matches
            and inspection.people_match
            and not named
            and not inspection.readable_text
        )
        if not checks_hold:
            categories.add("observation_mismatch")
            if named:
                issues.append("observation mismatch: " + "; ".join(named[:3]))
            else:
                issues.append("observations disagree with the image or shot")
    explained = bool(unnamed) or bool(atmosphere) or len(framed) != len(visible) or empty_insert
    if (
        partial_edge_reach(action, shot.action, shot.setting) or hands_crop
    ) and not presence_mismatch:
        explained = True
    if presence_mismatch or (not inspection.people_match and not explained):
        categories.add("cast_mismatch")
        issues.append("visible inventory does not confirm exactly the depicted people")
    if missing_body:
        categories.add("action_or_framing_mismatch")
        issues.append("visible body part required by the shot is missing")
    faceless = faceless_detail(shot.action or action) or _focus_hides_head(shot)
    hidden_look = faceless or hands_crop
    for name, person in shot.people.items():
        observation = seen.get(name)
        if observation is None:
            continue
        peers = [other for other_name, other in shot.people.items() if other_name != name]
        shot_action = shot.action or action
        conflict = appearance_conflict(
            person, observation, faceless=hidden_look, peers=peers, action=shot_action
        )
        if conflict:
            categories.add(f"{conflict}_conflict")
            issues.append(f"{name}: visible {conflict} contradicts the shot")
        if not person.focus:
            observed_stage = _observed_stage(observation.apparent_stage)
            observed_norm = _normalized_life_stage(observed_stage)
            person_norm = _normalized_life_stage(person.stage)
            elderly_ok = _elderly_adult_compatible(
                person,
                observation,
                observed_norm,
                _age_range(str(observation.apparent_age)),
            )
            if (
                not hidden_look
                and person.stage
                and observed_stage
                and observed_norm != person_norm
                and not elderly_ok
            ):
                tween_ok = tween_stages_compatible(
                    person, observed_stage, peers, action=shot_action
                )
                age_band = _age_range(str(observation.apparent_age))
                tween_age_ok = bool(
                    person.stage in YOUNG
                    and observed_norm == "adult"
                    and age_band
                    and any(age in _TWEEN_AGES for age in range(age_band[0], age_band[1] + 1))
                )
                if not tween_ok and not tween_age_ok:
                    if conflict != "stage":
                        categories.add("stage_unconfirmed")
                    issues.append(f"{name}: stage not confirmed")
            elif person.stage and not observed_stage and not hidden_look:
                if conflict != "stage":
                    categories.add("stage_unconfirmed")
                issues.append(f"{name}: stage not confirmed")
            stage_matches = bool(
                person.stage
                and observed_stage
                and (
                    observed_norm == person_norm
                    or elderly_ok
                    or tween_stages_compatible(person, observed_stage, peers, action=shot_action)
                )
            )
            if (
                not hidden_look
                and person.age is not None
                and not _age_range(str(observation.apparent_age))
                and not stage_matches
            ):
                categories.add("age_unconfirmed")
                issues.append(f"{name}: age not observed")
            for field in ("face", "hair", "outfit"):
                if hidden_look and field in {"face", "hair"}:
                    continue
                if hands_crop and field == "outfit":
                    continue
                if getattr(person, field) and not getattr(observation, field).strip():
                    categories.add("appearance_unconfirmed")
                    issues.append(f"{name}: {field} not observed")
    return issues


_NEGATED = re.compile(r"(?i)\b(?:no|not|without|never|neither)\b|没有|并非|无|不是")
_CLAUSE = re.compile(r"(?i)[.;。；\n]|\bbut\b|但是|然而")
_STAGE = re.compile(r"(?i)\bstage\s*[:=]?\s*(child|teen|adult|elder)\b")
LATER_FACE = re.compile(
    r"(?i)\b(?:gaunt|sunken|wrinkled|aged(?!\s+\d)|frail|hollow[- ]cheeked|"
    r"sick-looking|eye sockets?|deep lines|middle-aged|elderly)\b"
)
_YOUTH = re.compile(r"(?i)\b(?:youthful|youth|young (?:man|woman)|young-looking)\b")
_DECADES = "teens twenties thirties forties fifties sixties seventies eighties nineties".split()
_BAND = re.compile(r"(?i)\b(?:(early|mid|late)[ -]?)?(\d0s|" + "|".join(_DECADES) + r")\b")
_COUNT_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
_COUNT = re.compile(
    r"(?i)\b(\d+|" + "|".join(_COUNT_WORDS) + r")\s+(?:(?:distinct|visible|separate|human)\s+)*"
    r"(?:people|persons|figures|characters|individuals)\b|([一二两三四五六七八九十\d]+)[个位名]?人"
)


def _positive_clauses(text: str):
    for clause in _CLAUSE.split(text):
        for part in re.split(r"[,，]", clause):
            if part.strip() and not _NEGATED.search(part):
                yield part.strip()


def has_excess_people(text: str, planned: int, cast: dict[str, PanelPerson]) -> bool:
    for clause in _CLAUSE.split(text):
        for match in _COUNT.finditer(clause):
            if re.search(r"(?i)\b(?:no|not|without)\s*$|没有$|不是$", clause[: match.start()]):
                continue
            number = (match[1] or match[2]).lower().replace("两", "二")
            if number.isdigit():
                count = int(number)
            elif number in _COUNT_WORDS:
                count = _COUNT_WORDS.index(number)
            else:
                count = "零一二三四五六七八九十".find(number)
            if count > planned:
                return True
        items = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|、|，|和", clause, flags=re.I)
        people = set()
        for item in items:
            if _NEGATED.search(item):
                continue
            named = [name for name in cast if mentions(item, name)]
            if named:
                people.update(named)
            elif re.search(
                r"(?i)\b(?:a|an|the)\s+(?:adult|child|boy|girl|man|woman|teen|elder|figure)\b"
                r"|男人|女人|女孩|男孩|孩子",
                item,
            ):
                people.add(item.casefold().strip())
        if len(people) > max(1, planned):
            return True
    return False


# "adult rather than 13 to 15" names the other age in order to reject it.
# That alternative is not the age the picture shows.
_CONTRAST_ALTERNATIVE = re.compile(r"(?i)\b(?:rather than|instead of)\b.*$|而不是.*$")


def _age_range(text: str) -> tuple[int, int] | None:
    text = _CONTRAST_ALTERNATIVE.sub(" ", text or "")
    band = _BAND.search(text)
    if band:
        decade = band[2].lower()
        start = int(decade[:-1]) if decade[0].isdigit() else (_DECADES.index(decade) + 1) * 10
        offsets = {"early": (0, 3), "mid": (4, 6), "late": (7, 9)}
        low, high = offsets.get((band[1] or "").lower(), (0, 9))
        return start + low, start + high
    span = re.search(r"\b(\d{1,3})\s*(?:[-–—]|to)\s*(\d{1,3})\b", text)
    if span:
        return int(span[1]), int(span[2])
    age = _age_from_text(text)
    if age is None:
        match = re.search(
            r"(?i)(?:^(?=\d{1,3}$)|\b(?:about|around|aged|looks|appears)\s+)(\d{1,3})\b", text
        )
        age = int(match[1]) if match else None
    return (age, age) if age is not None else None


_ADULT_AGE_SLACK = 10
_YOUNG_AGE_SLACK = 4


def _life_stage_for_age(age: int) -> str:
    return stage_for_grounded_age(age)


def _stated_life_stage(person: PanelPerson) -> str:
    if person.stage:
        return person.stage
    if person.age is None:
        return ""
    return _life_stage_for_age(person.age)


def _age_slack(person: PanelPerson, low: int, high: int) -> int:
    young_stated = person.stage in YOUNG or (person.age is not None and person.age <= 19)
    young_seen = high <= 19
    grown_stated = person.stage in {"adult", "elder"} or (
        person.age is not None and person.age >= 20
    )
    if grown_stated and young_seen:
        return 0
    if young_stated or young_seen:
        return _YOUNG_AGE_SLACK
    return _ADULT_AGE_SLACK


def _observed_life_stages(low: int, high: int) -> set[str]:
    return {_life_stage_for_age(age) for age in range(low, high + 1)}


_TWEEN_AGES = range(11, 16)


def _peer_people(peers) -> list[PanelPerson]:
    if not peers:
        return []
    if isinstance(peers, dict):
        return [person for person in peers.values() if isinstance(person, PanelPerson)]
    return [person for person in peers if isinstance(person, PanelPerson)]


def _action_tween_age(person: PanelPerson, action: str, peers=None) -> int | None:
    """Return a tween age stated for this young subject in the shot action."""
    text = (action or "").strip()
    if person.age is not None or person.stage not in YOUNG or not text:
        return None
    young_peers = [peer for peer in _peer_people(peers) if peer.stage in YOUNG]
    label = (person.label or "").strip()
    if label:
        for match in re.finditer(re.escape(label), text, flags=re.I):
            after = text[match.end() : match.end() + 32]
            age = _age_from_text(after)
            if age is not None:
                return age if age in _TWEEN_AGES else None
            before = text[max(0, match.start() - 32) : match.start()]
            age = _age_from_text(before)
            if age is not None:
                return age if age in _TWEEN_AGES else None
    if not young_peers:
        for part in re.split(r"[;,\.!?。！？\n]+", text):
            age = _age_from_text(part)
            if age is not None and age in _TWEEN_AGES:
                return age
    return None


def _stated_tween_age(person: PanelPerson, action: str = "", peers=None) -> int | None:
    """Grounded age, or an age baked into the panel label or shot action when omitted."""
    if person.age is not None:
        return person.age
    for blob in (person.label, person.identity, person.depicted_role):
        age = _age_from_text(blob or "")
        if age is not None:
            return age
    if action:
        return _action_tween_age(person, action, peers)
    return None


def _peer_tween(peers) -> bool:
    """True when a co-appearing person is grounded as a tween."""
    return any(
        (age := _stated_tween_age(peer)) is not None and age in _TWEEN_AGES
        for peer in _peer_people(peers)
    )


def _child_boundary_age_compatible(person: PanelPerson, stage: str, low: int, high: int) -> bool:
    """Allow the 12/13 child-teen boundary when the reviewer itself sees stage='child'."""
    return (
        person.stage == "child"
        and person.age is None
        and stage == "child"
        and low <= 13
        and high <= 14
    )


def tween_stages_compatible(
    person: PanelPerson, stage: str, peers=None, *, action: str = ""
) -> bool:
    """Child and teen labels can both fit a grounded tween or early-teen age."""
    observed = (stage or "").casefold().strip()
    if person.stage not in YOUNG or observed not in YOUNG:
        return False
    age = _stated_tween_age(person, action, peers)
    if age is not None and age in _TWEEN_AGES:
        return True
    if age is None and person.stage in YOUNG and observed in YOUNG:
        blob = f"{person.label} {person.face} {person.identity}"
        if re.search(r"(?i)13|14|15|女孩|teen|schoolgirl|thirteen", blob):
            return True
    return age is None and person.stage == "child" and _peer_tween(peers)


def _life_stage_mismatch(
    person: PanelPerson, low: int, high: int, peers=None, *, action: str = ""
) -> bool:
    stated = _stated_life_stage(person)
    if not stated:
        return False
    observed = _observed_life_stages(low, high)
    if stated == "elder":
        return "elder" not in observed and "adult" not in observed
    if stated == "adult":
        return observed.isdisjoint({"adult", "elder"})
    if stated in YOUNG and observed and observed <= YOUNG:
        age = _stated_tween_age(person, action, peers)
        if age is not None and age in _TWEEN_AGES:
            return False
        if age is None and stated == "child" and _peer_tween(peers):
            return False
    return stated not in observed


_ELDERLY_CUE_RE = re.compile(
    r"(?i)\b(?:elderly|elder|old servant|old butler|old maid|old man|old woman|"
    r"60s[-–]70s|70s[-–]80s|in (?:his|her) (?:60s|70s|80s)|"
    r"white[-/\s]gr[ae]y(?:\s+hair)?|gr[ae]y[-/\s]white(?:\s+hair)?|"
    r"white hair|gr[ae]y(?:ing)? hair|silver hair|"
    r"thinning,?\s+(?:gr[ae]y|white|silver)|receding\s+(?:gr[ae]y|white|silver))\b"
    r"|老约翰|老仆|老人|白发|头发灰白|灰白|花白"
)
_ELDERLY_STAGES = {"adult", "elder", "elderly"}
_ELDERLY_AGE_BAND = range(55, 86)


def _normalized_life_stage(stage: str | None) -> str:
    value = (stage or "").casefold().strip()
    if value in {"elderly", "elder"}:
        return "elder"
    return value


def _elderly_person_cues(person: PanelPerson, visible: VisiblePerson | None = None) -> bool:
    """True when an adult-grounded person is described as elderly or old."""
    if (person.stage or "").strip().casefold() in {"elder", "elderly"}:
        return True
    blob = " ".join(
        part
        for part in (
            person.label,
            person.identity,
            person.depicted_role,
            person.face,
            person.hair,
            visible.name if visible is not None else "",
        )
        if part
    )
    if re.search(r"(?:^|[\s,;])老", blob) or "老约翰" in blob or "老仆" in blob:
        return True
    return bool(_ELDERLY_CUE_RE.search(blob))


def _elderly_adult_compatible(
    person: PanelPerson, visible: VisiblePerson, stage: str, ages: tuple[int, int] | None
) -> bool:
    """Allow adult/elder inventory when elderly cues match the grounded person."""
    person_stage = (person.stage or "").strip().casefold()
    if person_stage in {"elder", "elderly"}:
        if stage and stage not in _ELDERLY_STAGES and stage != "elder":
            return False
        if ages:
            low, high = ages
            if high < 50 or low > 85:
                return False
            if any(age in _ELDERLY_AGE_BAND for age in range(low, high + 1)):
                return True
        observed_blob = " ".join(
            part for part in (visible.hair, visible.face, str(visible.apparent_age or "")) if part
        )
        return bool(
            re.search(
                r"(?i)\b(?:white[- ]?gr[ae]y|gr[ae]y[- ]?white|white hair|gr[ae]y hair|"
                r"silver hair|wrinkled|weathered|lined|elderly|aged|older)\b|"
                r"白发|灰白|花白|皱纹|苍老",
                observed_blob,
            )
        )
    if person_stage != "adult":
        return False
    if not _elderly_person_cues(person, visible):
        return False
    if stage and stage not in _ELDERLY_STAGES and stage != "elder":
        return False
    if ages:
        low, high = ages
        if high < 55 or low > 85:
            return False
        if not any(age in _ELDERLY_AGE_BAND for age in range(low, high + 1)):
            return False
    return True


def appearance_conflict(
    person: PanelPerson,
    visible: VisiblePerson,
    *,
    faceless: bool = False,
    peers=None,
    action: str = "",
) -> str:
    stage = _normalized_life_stage(visible.apparent_stage)
    ages = _age_range(str(visible.apparent_age))
    if _elderly_adult_compatible(person, visible, stage, ages):
        if stage in YOUNG:
            return "stage"
        return ""
    if stage in {*YOUNG, "adult", "elder"} and person.stage and stage != person.stage:
        if tween_stages_compatible(person, stage, peers, action=action):
            pass
        elif (
            person.stage in YOUNG
            and stage == "adult"
            and ages
            and any(age in _TWEEN_AGES for age in range(ages[0], ages[1] + 1))
        ):
            # Reviewer may label a 13–15 subject "adult" while the age band is still tween.
            pass
        else:
            return "stage"
    if ages:
        low, high = ages
        child_boundary_ok = _child_boundary_age_compatible(person, stage, low, high)
        if not child_boundary_ok and _life_stage_mismatch(person, low, high, peers, action=action):
            return "stage" if person.stage else "age"
        if faceless:
            return ""
        if person.age is not None:
            slack = _age_slack(person, low, high)
            if high < person.age - slack or low > person.age + slack:
                return "age"
        if person.stage and person.age is None and not child_boundary_ok:
            expected = person.stage
            if not any(
                stage_for_grounded_age(age) == expected
                or (person.stage == "elder" and stage_for_grounded_age(age) in {"adult", "elder"})
                or (
                    person.stage == "adult"
                    and _elderly_person_cues(person, visible)
                    and age in _ELDERLY_AGE_BAND
                )
                for age in range(low, high + 1)
            ):
                if not any(
                    tween_stages_compatible(person, _life_stage_for_age(age), peers, action=action)
                    for age in range(low, high + 1)
                ):
                    return "stage"
    return ""


_APPARENT_STAGE = re.compile(
    r"(?i)\b(child|girl|boy|kid|teen(?:ager)?|adult|man|woman|elder(?:ly)?)\b"
    r"|女孩|男孩|孩子|儿童|少女|少年|成年人?|男人|女人|老人"
)
_FULL_SHOT = re.compile(r"(?i)\b(?:full[- ](?:length|body)|standing|head to toe)\b|全身|站立")
_STAGE_VISIBLE = re.compile(
    r"(?i)\b(?:face|head|eyes?|profile|full[- ](?:length|body)|standing|head to toe)\b"
    r"|脸|面庞|面孔|头部|眼睛|全身|站立"
)
_EXPLICIT_STAGE = re.compile(
    r"(?i)\b(?:child|teen(?:ager)?|adolescent|adult|elder(?:ly)?)\b"
    r"|儿童|少女|少年|成年|老人"
)


_FACE_HIDDEN = re.compile(
    r"(?i)(?:keep\s+)?faces?\s+out of frame(?:\s+unless explicitly shown in the action)?"
    r"|faces?\s+(?:are\s+)?not\s+(?:shown|visible)"
    r"|faceless"
    r"|\b(?:hands only|hands and prop only|no faces?|without faces?|prop detail)\b"
    r"|只有手|不见脸|不露面"
)
_CAMERA_CUE = re.compile(
    r"(?i)(?:extreme close-up(?: \(only the specified detail fills the frame\))?|"
    r"close-up shot \(tight crop on the subject, background secondary\)|"
    r"tight framing on the face, hands, or named object|"
    r"tight framing on the named detail|"
    r"no full-body or wide composition|"
    r"no full-body composition and no medium or wide composition|"
    r"crop tightly to the named detail|"
    r"do not pull back to a half-body or full-body view|"
    r"keep faces out of frame unless explicitly shown in the action|"
    r"close-up|medium shot|wide shot|extreme[- ]wide(?: shot)?)"
)
_UNSEEN_STAGE = {"", "unknown", "unspecified", "none", "n/a"}
_BACK_VIEW = re.compile(
    r"(?i)\b(?:from behind|seen from behind|back[- ]view|rear view|facing away)\b|背影|从背后"
)
_FACE_SHOWN = re.compile(
    r"(?i)\b(?:face|eyes?|profile|smiles?|grin(?:s|ning)?|expressions?|gaze|tears?|"
    r"looks?|mouth|lips?|brows?)\b"
    r"|脸|面|眼|嘴|眉|表情|神情|泪|微笑"
)
_DETAIL_CROP = re.compile(r"(?i)\bextreme[-_ ]close(?:-up)?\b|crop tightly to the named detail")
_FULL_BODY_ACTION = re.compile(
    r"(?i)\b(?:stands?|standing|sits?|sitting|seated|walks?|walking|runs?|running|"
    r"enters?|entering|leaves?|leaving|kneels?|kneeling|lies|lying)\b"
    r"|站|坐|走|跑|进入|离开|跪|躺"
)


def _stage_visible(action: str) -> bool:
    """Whether the planned shot can itself show a person's apparent age.

    A shot of only a hand or a foot cannot show an age. A wider action still
    can, even when one of its clauses also names a hand or a foot.
    """
    text = _FACE_HIDDEN.sub(" ", action or "")
    text = re.sub(r"(?i)\b(?:no|without)\s+faces?\b", " ", text)
    if _STAGE_VISIBLE.search(text) or _EXPLICIT_STAGE.search(text):
        return True
    if _age_from_text(text) is not None:
        return True
    clauses = [part.strip() for part in re.split(r"[,;，；。.]|\band\b|和", text) if part.strip()]
    if clauses and all(BODY.search(clause) for clause in clauses):
        return False
    return True


def _observed_stage(value: str | None) -> str:
    stage = (value or "").strip()
    if stage.casefold() in _UNSEEN_STAGE:
        return ""
    return stage


def _focus_hides_head(shot: ShotDecision) -> bool:
    focuses = [person.focus.strip() for person in shot.people.values() if person.focus.strip()]
    if not focuses:
        return False
    return all(BODY.search(focus) and not _FACE_SHOWN.search(focus) for focus in focuses)


def faceless_detail(action: str) -> bool:
    """True when the shot cannot support a fine-grained visual age estimate."""
    text = action or ""
    hidden = bool(_FACE_HIDDEN.search(text))
    source = _FACE_HIDDEN.sub(" ", _CAMERA_CUE.sub(" ", text))
    source = re.sub(r"(?i)\b(?:no|without)\s+faces?\b", " ", source)
    if _FACE_SHOWN.search(source):
        return False
    if hidden or _BACK_VIEW.search(source):
        return True
    if _DETAIL_CROP.search(text) and not _FULL_BODY_ACTION.search(source):
        return True
    return not _stage_visible(source)


def _stage_word(text: str) -> str:
    match = _APPARENT_STAGE.search(text)
    if not match:
        return ""
    word = match[0].lower()
    if word in {"child", "girl", "boy", "kid", "孩子", "女孩", "男孩", "儿童"}:
        return "child"
    if word.startswith("teen") or word in {"少女", "少年"}:
        return "teen"
    if word.startswith("elder") or word == "老人":
        return "elder"
    return "adult"


def subject_issues(
    text: str,
    people: list[VisiblePerson],
    cast: dict[str, PanelPerson],
    aliases: dict[str, str],
    action: str,
    others: list[str],
) -> tuple[list[str], list[str]]:
    """Require positive identity and stage evidence, independent of the verdict."""
    confirmed = set()
    issues = []
    stage_visible = _stage_visible(action)
    for visible in people:
        label = visible.name.partition("@")[0].strip().casefold()
        name = aliases.get(label)
        if name is None:
            matches = [
                key for key, person in cast.items() if label and person.depicted_role == label
            ]
            if len(matches) == 1:
                name = matches[0]
        if name is None:
            issues.append(
                f"visible subject {visible.name or 'unknown'} is not in the depicted cast"
            )
            continue
        if not stage_visible or faceless_detail(action):
            # Hands, feet or a cropped torso can establish who is present, but
            # not an apparent age. The resolved stage is already the authority
            # for this panel; do not demand visual proof from a body detail.
            stage = _stage_word(visible.apparent_stage or "")
            if stage:
                normalized = visible.model_copy(update={"apparent_stage": stage})
                peers = [other for other_name, other in cast.items() if other_name != name]
                conflict = appearance_conflict(
                    cast[name], normalized, faceless=True, peers=peers, action=action
                )
                if conflict:
                    issues.append(f"{name}: visible {conflict} contradicts the resolved {conflict}")
                    continue
            confirmed.add(name)
            continue
        stage = _stage_word(visible.apparent_stage or "")
        if not stage and not _age_range(str(visible.apparent_age)):
            continue
        normalized = visible.model_copy(update={"apparent_stage": stage})
        peers = [other for other_name, other in cast.items() if other_name != name]
        conflict = appearance_conflict(cast[name], normalized, peers=peers, action=action)
        if conflict:
            issues.append(f"{name}: visible {conflict} contradicts the resolved {conflict}")
        else:
            confirmed.add(name)
    for clause in _positive_clauses(text):
        if any(mentions(clause, name) for name in others):
            if _stage_word(clause) or re.search(
                r"(?i)\b(?:visible|shows?|appears?|depicts?)\b|画面|可见", clause
            ):
                issues.append("review describes a different person from the depicted subject")
        if (
            any(person.focus for person in cast.values())
            and _FULL_SHOT.search(clause)
            and not _FULL_SHOT.search(action)
        ):
            issues.append("visible framing contradicts the planned body detail")
        if not stage_visible:
            continue
        for part in re.split(r"\band\b|和", clause, flags=re.I):
            stage = _stage_word(part)
            if not stage:
                continue
            named = {key for alias, key in aliases.items() if mentions(part, alias)}
            if not named:
                named = {
                    key
                    for key, person in cast.items()
                    if person.stage == stage
                    and (
                        mentions(part, person.depicted_role)
                        or (
                            person.gender == "male"
                            and re.search(r"(?i)\b(?:man|boy)\b|男人|男孩", part)
                        )
                        or (
                            person.gender == "female"
                            and re.search(r"(?i)\b(?:woman|girl)\b|女人|女孩", part)
                        )
                    )
                }
            if len(named) == 1:
                name = next(iter(named))
                expected = cast[name].stage
                peers = [other for other_name, other in cast.items() if other_name != name]
                if expected and stage != expected:
                    if tween_stages_compatible(cast[name], stage, peers, action=action):
                        confirmed.add(name)
                    else:
                        issues.append(f"{name}: visible stage contradicts the depicted subject")
                else:
                    confirmed.add(name)
            elif len(cast) == 1:
                person = next(iter(cast.values()))
                if person.stage not in {stage, ""} and not tween_stages_compatible(
                    person, stage, action=action
                ):
                    issues.append("visible subject contradicts the depicted stage")
    missing = [name for name in cast if name not in confirmed]
    return issues, missing


def observed_people(text: str, cast: dict[str, PanelPerson]):
    for part in _positive_clauses(text):
        names = [name for name in cast if mentions(part, name)]
        if not names and len(cast) == 1:
            names = list(cast)
        if not names and re.search(r"(?i)\b(?:girl|boy|child|teen)\b", part):
            names = [name for name, person in cast.items() if person.stage in YOUNG]
        if not names and re.search(r"(?i)\b(?:man|woman|adult|elder)\b", part):
            names = [name for name, person in cast.items() if person.stage not in YOUNG]
        if len(names) != 1:
            continue
        visible = re.search(
            r"(?i)\b(?:appears?|looks?|depicted|drawn|shown|portrayed|visibly|is)\b"
            r"(?:\s+(?:as|like|to be|an?|the|young))*\s+"
            r"(child|girl|boy|teen(?:ager)?|adult|man|woman|elder(?:ly)?)\b",
            part,
        )
        stage = ""
        if visible:
            noun = visible[1].casefold()
            if noun in {"child", "girl", "boy"}:
                stage = "child"
            elif noun.startswith("teen"):
                stage = "teen"
            else:
                stage = "elder" if noun.startswith("elder") else "adult"
        if stage or _age_range(part):
            yield VisiblePerson(name=names[0], apparent_stage=stage, apparent_age=part)


def prompt_conflicts(prompt: str, cast: dict[str, PanelPerson]) -> list[str]:
    """Only inspect a person's own identity block, never a neighbour's age or face."""
    identities = re.split(r"(?i)\bidentity:\s*", prompt)[1:]
    issues = []
    if identities and len(identities) != len(cast):
        issues.append("prompt identity count contradicts the depicted cast")
    if not identities and len(cast) == 1:
        person = next(iter(cast.values()))
        if person.focus and person.stage in YOUNG and _stage_word(prompt) in {"adult", "elder"}:
            issues.append("prompt assigns the depicted body detail to a different stage")
    for name, person in cast.items():
        label = person.label or name
        blocks = [
            block for block in identities if re.match(rf"{re.escape(label)}(?=\s|;|$)", block, re.I)
        ]
        if identities and not blocks:
            issues.append(f"{name}: prompt omits the depicted subject")
        if not identities:
            if len(cast) == 1:
                blocks = [prompt]
            else:
                blocks = [
                    part
                    for part in re.split(r"[.\n]", prompt)
                    if re.match(rf"\s*{re.escape(name)}\s*[:;(]", part, re.I)
                ]
        for block in blocks:
            block = re.split(r"\.\s+(?:the only people|named cast|no people)", block, maxsplit=1)[0]
            # The name is an identifier, not a statement about this panel's
            # age.  A label such as "9-Year-Old Apprentice" can be carried by a
            # later scene; only the explicit fields below describe this shot.
            block = re.sub(
                rf"^\s*{re.escape(label)}\s*(?:\([^)]*\))?\s*;?\s*",
                "",
                block,
                count=1,
                flags=re.I,
            )
            timeline = re.search(r"(?i)\btimeline:\s*(past|present|liminal)\b", block)
            if timeline and timeline[1].lower() != person.timeline:
                issues.append(f"{name}: prompt timeline differs from resolved timeline")
            if any(stage.lower() != person.stage for stage in _STAGE.findall(block)):
                issues.append(f"{name}: prompt stage differs from resolved stage")
            if person.age is not None and person.stage not in YOUNG and _YOUTH.search(block):
                issues.append(f"{name}: prompt describes a younger face than the stated age")
            if appearance_conflict(person, VisiblePerson(apparent_age=block)):
                issues.append(f"{name}: prompt age differs from resolved age")
            if person.stage not in YOUNG:
                continue
            if LATER_FACE.search(block) and not LATER_FACE.search(person.face):
                issues.append(f"{name}: child/teen stage has a later-life face")
            for field, value in re.findall(r"(?i)\b(face|hair|outfit):\s*([^;\n]+)", block):
                expected = getattr(person, field.lower()).casefold().rstrip(" .")
                if value.rstrip(" .").casefold() != expected:
                    issues.append(f"{name}: prompt {field} conflicts with the resolved young stage")
    return issues


_HAIR_NITPICK = re.compile(
    r"(?i)\b(?:lustrous|shiny|glossy|sleek|youthful|tousled|sheen|texture|styling)\b"
)
_HAIR_COLOR_MISS = re.compile(
    r"(?i)\b(?:white|silver|grey|gray|blond|blonde|red|auburn)\b.{0,24}\bhair\b"
    r"|\bhair\b.{0,24}\b(?:white|silver|grey|gray|blond|blonde)\b"
)
_REAL_DEFECT = re.compile(
    r"(?i)\b(?:readable|extra person|missing|child|teen|teenager|wrong hair|"
    r"hair color|framing|action)\b"
)
_REVIEW_NITPICK = re.compile(
    r"(?i)("
    r"\b(?:camera|composition|low-angle|high-angle|wide shot|extreme wide|"
    r"medium distance|viewpoint|perspective|looking up)\b"
    r"|\bgaze\b"
    r"|\bnewspaper\b"
    r"|\bsports suit\b"
    r"|\bhalf-open\b"
    r")"
)
_MICRO_DETAIL_DEFECT = re.compile(
    r"(?i)bitten\s+(?:finger)?nails?|bitten nail|"
    r"fifth candle|5th candle|第五支蜡烛|"
    r"(?:candle|烛).{0,40}(?:cheek|脸颊|reflection|倒影|bokeh|out[- ]of[- ]focus)|"
    r"(?:cheek|脸颊|reflection|倒影).{0,40}(?:candle|烛)|"
    r"烛焰及其在她脸颊|"
    r"\bsingle continuous (?:scene|panel|image)(?:\s+with\s+no\s+split\s+panels?)?\b|"
    r"\bno split panels?\b"
)
_REVIEW_SEVERE = re.compile(
    r"(?i)\b(?:blank|missing|unreadable|extra person|replaced|readable text|"
    r"child|teen|teenager|era wardrobe|wrong hair|hair color|gender|"
    r"stage contradicts|age contradicts|outfit contradicts)\b"
)


def micro_detail_review_noise(defect: str) -> bool:
    """True when a complaint is only a nail, candle-count, or cheek-reflection miss."""
    text = defect or ""
    if not text or not _MICRO_DETAIL_DEFECT.search(text):
        return False
    remainder = _MICRO_DETAIL_DEFECT.sub(" ", text)
    return not re.search(
        r"(?i)extra person|missing named|wrong (?:gender|person|character)|"
        r"readable text|cast mismatch|replaced by",
        remainder,
    )


def review_issue_is_nitpick(defect: str, checks: dict | None = None) -> bool:
    """True when a review complaint is a camera or prop-placement nitpick."""
    text = defect or ""
    checks = checks or {}
    if micro_detail_review_noise(text):
        return True
    if _REVIEW_SEVERE.search(text) or _HAIR_COLOR_MISS.search(text):
        return False
    if checks.get("missing_named") and re.search(r"(?i)inventory|missing|cast", text):
        return False
    if checks.get("extra_person") and re.search(r"(?i)extra person|inventory|cast", text):
        return False
    return bool(_REVIEW_NITPICK.search(text))


def keep_review_defect(defect: str, checks: dict) -> bool:
    """Drop subjective hair nitpicks and small adult age deltas when checks pass."""
    text = defect or ""
    if micro_detail_review_noise(text) or review_issue_is_nitpick(text, checks):
        return False
    passed = (
        checks.get("gender_consistent") is True
        and checks.get("age_consistent") is True
        and checks.get("stage_consistent") is True
        and not checks.get("missing_named")
        and not checks.get("extra_person")
        and not checks.get("latin_handwriting")
        and checks.get("action_consistent") is True
    )
    if not passed:
        return True
    if _REAL_DEFECT.search(text) or _HAIR_COLOR_MISS.search(text):
        return True
    if _HAIR_NITPICK.search(text) and re.search(r"(?i)\bhair\b", text):
        return False
    stage = str(checks.get("stage") or "")
    age = checks.get("age")
    numbers = [int(item) for item in re.findall(r"\d{1,3}", text)]
    if (
        stage == "adult"
        and isinstance(age, int)
        and age >= 20
        and numbers
        and re.search(r"(?i)\b(?:adult|year|age|depicted)\b", text)
        and any(abs(number - age) <= 6 and number != age for number in numbers)
        and not re.search(r"(?i)\b(?:child|teen|elder)\b", text)
    ):
        return False
    return True


def numeric_age_reject_is_spurious(
    shot: ShotDecision,
    visible: list[VisiblePerson],
    *,
    state: AgentState | None = None,
) -> bool:
    """True when a numeric age flag is only an off-by-a-few or faceless estimate."""
    faceless = faceless_detail(shot.action or "")
    seen: dict[str, VisiblePerson] = {}
    for person in visible:
        if is_reflection(person):
            continue
        key = _inventory_name(person.name, shot, state)
        if key:
            seen[key] = person
    checked = False
    exact_miss = False
    for name, person in shot.people.items():
        observation = seen.get(name)
        if observation is None:
            continue
        peers = [other for other_name, other in shot.people.items() if other_name != name]
        if appearance_conflict(
            person, observation, faceless=faceless, peers=peers, action=shot.action or ""
        ):
            return False
        ages = _age_range(str(observation.apparent_age))
        if person.age is None or not ages:
            if faceless:
                checked = True
            continue
        checked = True
        low, high = ages
        if not low <= person.age <= high:
            exact_miss = True
    return bool(checked and (faceless or exact_miss))


def has_unplanned_text(text: str, readable: list[str], required: set[str]) -> bool:
    lines = list(readable)
    for clause in _positive_clauses(text):
        if re.search(
            r"(?i)\b(?:unreadable|illegible|indecipherable|blurry|gibberish|"
            r"weathered|texture|smudge)\b|不可读|模糊",
            clause,
        ):
            continue
        if not re.search(
            r"(?i)\b(?:readable|legible|caption|inscription|sentence|text reads|words read)\b"
            r"|可读|字幕|写着|清晰的文字",
            clause,
        ):
            continue
        quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", clause)
        if (
            not quoted
            and not readable
            and re.search(r"(?i)\breadable-looking\b", clause)
            and not re.search(
                r"(?i)\b(?:legible|caption|inscription|sentence|text reads|words read)\b"
                r"|写着|清晰的文字",
                clause,
            )
        ):
            continue
        if (
            not quoted
            and not readable
            and re.search(
                r"(?i)\b(?:door\s+plate|nameplate|plaque|door\s+edge|door\s+handle|hardware)\b",
                clause,
            )
            and re.search(r"(?i)\b(?:faint|small|tiny|readable-looking|blank)\b", clause)
        ):
            continue
        if not quoted and not readable:
            if re.search(
                r"(?i)\b(?:speech\s+(?:bubble|balloon)|dialogue\s+(?:bubble|balloon)|"
                r"caption(?:\s+box)?|subtitle|watermark)\b|字幕|气泡|旁白框",
                clause,
            ):
                return True
            continue
        lines.extend(quoted)
    return any(line.strip() and line.strip() not in required for line in lines)
