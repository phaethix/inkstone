"""core.comic.visual_bible — hash, reconcile apply, and ref helpers for Visual Bible."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable
from typing import Literal

from core.comic.identity import (
    kinship_possessive_pair,
    merge_character_alias,
    offer_alias_suggestion,
    suggestion_from_alias,
)
from core.comic.stage_contract import stage_source_hash
from core.schemas import (
    NON_CHARACTER_MARKERS,
    CharacterAsset,
    CharacterCanon,
    CharacterStage,
    ColorBible,
    ColorSwatch,
    ComicPagePlan,
    ComicPagePlanSet,
    KeyBeatSet,
    ProjectState,
    VisualBible,
    VisualBibleReconcileResult,
)

logger = logging.getLogger(__name__)

COSTUME_CHANGE_LOCK_LINE = (
    "locked identity: hair color, outfit colors, and skin tone stay stable "
    "across panels, with a stable age and one declared outfit per character"
)

ANTI_CHARACTER_SHEET_LINE = (
    "one continuous fully colored painted scene fills the page, with the "
    "declared cast staged in their shared environment"
)

PERIOD_WARDROBE_LINE = (
    "period-accurate wardrobe stays consistent across panels, and the locked "
    "historical outfit stays on its named character"
)

CONTEMPORARY_WARDROBE_LINE = (
    "wardrobe matches the locked project era, with one consistent contemporary "
    "outfit on its named character"
)

DIEGETIC_TEXT_LINE = (
    "physical props and unmarked surfaces stay integrated into the painted "
    "scene, with continuous edge-to-edge artwork"
)

ANTI_MULTI_AGE_COLLAGE_LINE = (
    "one stable age per character across the whole page, with the declared "
    "locked identity repeated consistently in every panel"
)

HAIR_STABILITY_LINE = (
    "locked identity: hair color and hair length stay stable for each person "
    "across panels, matching the declared character stage"
)

# Generic age/stage cues (CN + EN) → CharacterStageLiteral. Order matters: first
# match wins. Vocabulary here must hold for ANY story, not one source text:
# tokens pinned to a specific book ("写信", "boarding school") minted stages for
# unrelated runs and planted a second hallucinated face next to the canonical
# one. Story-specific ages belong in the bible's per-stage age_look instead.
_EXPLICIT_ADULT_CUE = re.compile(
    r"(?i)\b(?:adult now|as an adult|grown[- ]?up|fully grown|now an adult|\badult\b)\b"
    r"|成年|成人"
)
_OWN_CHILDHOOD_CUE = re.compile(
    r"(?i)\b(?:as a child|in childhood|childhood|when (?:she|he|they) (?:was|were) (?:a )?child)\b"
    r"|小时候|童年|幼年"
)

_STAGE_CUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "child",
        re.compile(
            r"(童年|孩童|小孩|幼年|儿童|小男孩|小女孩|as a child|childhood|"
            r"schoolgirl|schoolboy|\bchild\b|\bgirl\b|\bboy\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "teen",
        re.compile(r"(青少年|青春期|少女|少年|teenager|adolescent|\bteen\b)", re.IGNORECASE),
    ),
    (
        "elder",
        re.compile(r"(老年|暮年|白发苍苍|\belderly\b|\bold man\b|\bold woman\b)", re.IGNORECASE),
    ),
    (
        "adult",
        re.compile(r"(成年|成人|临终|\badult\b|dying|deathbed)", re.IGNORECASE),
    ),
)

_CN_DIGIT_VALUES = {
    "零": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def _cn_number_to_int(text: str) -> int | None:
    """Parse a simple CN number (一 to 九十九); None when not parseable."""
    if not text:
        return None
    if text == "十":
        return 10
    tens, sep, ones = text.partition("十")
    if not sep:
        return _CN_DIGIT_VALUES.get(text)
    value = 10 * (_CN_DIGIT_VALUES.get(tens, 1) if tens else 1)
    if ones:
        digit = _CN_DIGIT_VALUES.get(ones)
        if digit is None:
            return None
        value += digit
    return value


_AGE_RE = re.compile(r"(\d{1,3}|[一二三四五六七八九十]{1,3})\s*岁")
_AGE_EN_RE = re.compile(
    r"\b(?:aged?\s+)?(\d{1,3})\s*[-\s]\s*years?[-\s]old\b"
    r"|\b(?:aged?\s+)?(\d{1,3})\s*(?:y/o|yo)\b|\bage\s+(\d{1,3})\b",
    re.I,
)
_AGE_RANGE_PREFIX_RE = re.compile(
    r"(?i)(?:\d{1,3}|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty)\s*(?:-|–|—|to)\s*$"
)
_SPELLED_AGE_ONES = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
_SPELLED_AGE_TEENS = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_SPELLED_AGE_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_SPELLED_AGE_RE = re.compile(
    r"(?i)\b((?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[-\s](?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
    r"eighteen|nineteen)\s*[-\s]\s*years?[-\s]old\b"
)


def _spelled_age_to_int(text: str) -> int | None:
    parts = re.split(r"[-\s]+", (text or "").strip().casefold())
    if not parts or not parts[0]:
        return None
    if len(parts) == 1:
        if parts[0] in _SPELLED_AGE_TEENS:
            return _SPELLED_AGE_TEENS[parts[0]]
        return _SPELLED_AGE_TENS.get(parts[0])
    tens = _SPELLED_AGE_TENS.get(parts[0])
    ones = _SPELLED_AGE_ONES.get(parts[1])
    if tens is None or ones is None:
        return None
    return tens + ones


def _age_match_is_range_end(blob: str, start: int) -> bool:
    """True when this number is the end of a youth range such as 13-to-18."""
    prefix = (blob or "")[:start]
    return bool(_AGE_RANGE_PREFIX_RE.search(prefix))


def _age_from_text(blob: str) -> int | None:
    """Extract a stated age from the text, CN or English/Arabic numerals."""
    text = blob or ""
    for match in _AGE_RE.finditer(text):
        if _age_match_is_range_end(text, match.start()):
            continue
        raw = match.group(1)
        if raw.isdigit():
            return int(raw)
        value = _cn_number_to_int(raw)
        if value is not None:
            return value
    for match in _AGE_EN_RE.finditer(text):
        if _age_match_is_range_end(text, match.start()):
            continue
        raw = match.group(1) or match.group(2) or match.group(3)
        if raw:
            return int(raw)
    spelled = _SPELLED_AGE_RE.search(text)
    if spelled and not _age_match_is_range_end(text, spelled.start()):
        return _spelled_age_to_int(spelled.group(1))
    return None


# Age expressions that must not survive next to a source-stated present age.
# Kept separate from age-look words ("young", "elderly") so a flashback can
# drop only the present-frame number and keep the source's younger look.
_AGE_EXPRESSION_PATTERNS = (
    re.compile(
        r"(?i)(?<!to-)(?<!to )(?<!–)(?<!—)\b(?:of\s+)?"
        r"(?:about|around|roughly|approximately)?\s*\d{1,3}\s*"
        r"[-\s]\s*years?[-\s]old\b"
    ),
    re.compile(r"(?i)\b\d{1,3}\s*(?:y/o|yo)\b"),
    re.compile(
        r"(?i)\bin\s+(?:his|her|their)\s+(?:early|mid|late)\s*"
        r"(?:(?:-|–|—)?\s*to\s*(?:-|–|—)?|-|–|—)\s*(?:early|mid|late)\s*"
        r"(?:teens|twenties|thirties|forties|fifties|sixties|seventies|"
        r"eighties|nineties)\b"
    ),
    re.compile(
        r"(?i)\b(?:early|mid|late)\s*"
        r"(?:(?:-|–|—)?\s*to\s*(?:-|–|—)?|-|–|—)\s*(?:early|mid|late)\s*"
        r"(?:teens|twenties|thirties|forties|fifties|sixties|seventies|"
        r"eighties|nineties)\b"
    ),
    re.compile(
        r"(?i)\bin\s+(?:his|her|their)\s+(?:early|mid|late)?[-\s]?\s*"
        r"(?:\d0s|teens|twenties|thirties|forties|fifties|sixties|seventies|"
        r"eighties|nineties)\b"
    ),
    re.compile(
        r"(?i)\bin\s+(?:his|her|their)\s+(?:early|mid|late)[-\s]+"
        r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
        r"twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties)\b"
    ),
    re.compile(
        r"(?i)\b(?:early|mid|late)[-\s]?"
        r"(?:teens|twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties)\b"
    ),
    # "early 41s" and similar digit forms, not only the conventional "40s".
    re.compile(r"(?i)\bin\s+(?:his|her|their)\s+(?:early|mid|late)?[-\s]?\d{1,3}s\b"),
    re.compile(r"(?i)\b(?:early|mid|late)[-\s]?\d{1,3}s\b"),
    re.compile(r"(?i)\b(?:age|aged)\s+\d{1,3}\b"),
    re.compile(r"(?i)\b(?:about|around|roughly)\s+\d{1,3}\b(?=\s*[,;.]|$)"),
    re.compile(
        r"(?i)\b(?:about|around|roughly)\s+"
        r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b"
    ),
    re.compile(r"\d{1,3}\s*岁"),
    re.compile(r"[一二三四五六七八九十]{1,3}\s*岁"),
    _SPELLED_AGE_RE,
)

# Age-look words, not numeric age expressions. They belong to a stage; a
# present-day age lock replaces them, while a flashback may keep them.
_AGE_LOOK_PATTERNS = (
    re.compile(
        r"(?i)\b(?:young|youthful|youth|teenage|adolescent|middle-aged|elderly|boyish)"
        r"(?:[-‐‑– ]looking)?\b"
    ),
    re.compile(r"(?:年轻|少年|少女|青年|老年)的?"),
)

_AGE_PHRASE_PATTERNS = _AGE_EXPRESSION_PATTERNS + _AGE_LOOK_PATTERNS


def strip_age_expressions(text: str) -> str:
    """Remove a stated age (number or age band) but keep stage-look wording."""
    cleaned = text or ""
    for pattern in _AGE_EXPRESSION_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+([,;，；])", r"\1", cleaned)
    cleaned = re.sub(r"\s*[,，]\s*(?=[,，]|$)", "", cleaned)
    return cleaned.strip(" ,;，；")


_AGE_LOOK_RANGE_RE = re.compile(
    r"(?i)\b(?:young|youthful|youth|teenage|adolescent|middle-aged|elderly|boyish)"
    r"(?:[-‐‑– ]looking)?"
    r"\s*(?:-to-|‐to‐|‑to‑|–to–|—to—|\s+to\s+|-)\s*"
    r"(?:young|youthful|youth|teenage|adolescent|middle-aged|elderly|boyish)"
    r"(?:[-‐‑– ]looking)?\b"
)


def repair_look_prose(text: str) -> str:
    """Collapse leftover punctuation after a look-lock word or clause is removed."""
    cleaned = text or ""
    cleaned = re.sub(r"(?i)\b(an?|the)\s*,\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"(?i)\b(is|was|are|were)\s*,\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"(?<!\d)\s*-to-\s*(?!\d)", " ", cleaned)
    cleaned = re.sub(r",\s*and\s*(?=[.。]|$)", "", cleaned)
    cleaned = re.sub(r"(?i)\bdepicted\s*,\s*and\s*", "", cleaned)
    cleaned = re.sub(r"(?i)\bin a with\b,?\s*(?:and\s*)?", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+([,;，；.。])", r"\1", cleaned)
    cleaned = re.sub(r"\s*[,，]\s*(?=[,，.。]|$)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip(" ,;，；")


def strip_age_phrases(text: str) -> str:
    """Remove age/age-look phrases so one source age can replace them."""
    cleaned = strip_age_expressions(text)
    cleaned = _AGE_LOOK_RANGE_RE.sub("", cleaned)
    for pattern in _AGE_LOOK_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return repair_look_prose(cleaned)


def apply_stated_age_to_face_lock(face_lock: str, age: int) -> str:
    """Prepend a source-stated present age and drop a contradictory young look."""
    cleaned = strip_age_phrases(face_lock)
    age_phrase = f"about {age} years old"
    if cleaned.casefold().startswith(age_phrase):
        return cleaned
    return f"{age_phrase}, {cleaned}" if cleaned else age_phrase


def sanitize_face_lock_age(
    face_lock: str,
    *,
    name: str = "",
    role: str = "",
    narrative_function: str = "",
) -> str:
    """Drop an age phrase that cannot belong to this row's life stage."""
    text = (face_lock or "").strip()
    age = _age_from_text(text)
    if age is None:
        return text
    band = life_stage_band(name=name, role=role, narrative_function=narrative_function)
    if band == "youth" and age >= 18:
        return strip_age_expressions(text)
    if band == "adult" and age < 18:
        return strip_age_expressions(text)
    return text


_PRESENT_AGE_CUES = (
    "今天",
    "今日",
    "这天",
    "现在",
    "此刻",
    "目前",
    "如今",
    "this morning",
    "today",
    "tonight",
    "right now",
    "currently",
    "now",
)
_PAST_AGE_CUES = (
    "当时",
    "那时",
    "从前",
    "当年",
    "曾经",
    "回忆",
    "记得",
    "小时候",
    "年轻时",
    "多年前",
    "从那天起",
    "从这天起",
    "at that time",
    "back then",
    "years ago",
    "when he was",
    "when she was",
    "in memory",
    "remember",
    "remembers",
    "remembered",
)
_AGE_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?;；\n.])")


def _has_age_cue(text: str, cue: str) -> bool:
    if any(ord(char) > 127 for char in cue):
        return cue in text
    return bool(re.search(rf"\b{re.escape(cue)}\b", text, re.I))


def _age_sentence_windows(text: str):
    parts = [part for part in _AGE_SENTENCE_SPLIT_RE.split(text or "") if part.strip()]
    for index, part in enumerate(parts):
        age = _age_from_text(part)
        if age is None:
            continue
        # Two preceding sentences of context: prose often introduces the
        # character, then the birthday, then the number. Do not include the
        # following sentences: a servant mentioned after the number must not
        # inherit the master's age. Past-scene cues still make a remembered age
        # lose to a present one.
        yield age, " ".join(parts[max(0, index - 2) : index + 1])


_AGE_STOP_TERMS = frozenset(
    {"the", "of", "a", "an", "and", "or", "to", "for", "with", "from", "by", "in", "on", "at"}
)
_GENERIC_AGE_ROLE_TERMS = frozenset(
    {
        "孩子",
        "小孩",
        "儿童",
        "child",
        "kid",
        "儿子",
        "女儿",
        "son",
        "daughter",
        "母亲",
        "妈妈",
        "mother",
        "父亲",
        "爸爸",
        "father",
        "parent",
        "仆人",
        "servant",
        "butler",
        "男人",
        "女人",
        "man",
        "woman",
        "boy",
        "girl",
        "男孩",
        "女孩",
        "女孩子",
        "男孩子",
        "person",
        "老人",
        "elder",
    }
)
_OTHER_PERSON_AGE_RE = re.compile(
    r"(十三岁的女孩|十五岁的女孩|女孩|女孩子|男孩|男孩子|"
    r"\b(?:schoolgirl|schoolboy|girl|boy)\b|我那时才|我这个.{0,6}孩子)",
    re.I,
)


_LITERARY_IDENTITY_MARKERS = ("小说家", "作家", "novelist", "author")


_NON_LITERARY_IDENTITY_MARKERS = (
    "仆人",
    "男仆",
    "管家",
    "butler",
    "servant",
    "母亲",
    "寡妇",
    "mother",
    "widow",
    "father",
    "男孩",
    "女孩",
    "孩子",
    "小孩",
    "child",
    "classmate",
    "同学",
)


def _literary_marker_token(blob: str, marker: str) -> bool:
    """True when ``marker`` is this person's own identity token, not a substring."""
    text = blob or ""
    if not text or not marker:
        return False
    if marker.isascii() and marker.isalpha():
        return bool(re.search(rf"\b{re.escape(marker)}\b", text, re.I))
    # CJK has no word boundary: ``作家`` must not match inside ``作家仆人``.
    return bool(re.search(rf"{re.escape(marker)}(?!仆)", text))


def _is_literary_identity(name: str, role: str) -> bool:
    own_name = strip_possessive_mentions(name)
    own_role = strip_possessive_mentions(role)
    blob = f"{own_name} {own_role}"
    if _blob_has_marker(blob, _NON_LITERARY_IDENTITY_MARKERS):
        return False
    return any(_literary_marker_token(blob, marker) for marker in _LITERARY_IDENTITY_MARKERS)


def _age_identity_terms(name: str, role: str) -> set[str]:
    own_name = strip_possessive_mentions(name)
    own_role = strip_possessive_mentions(role)
    terms = {own_name.strip(), own_role.strip()}
    for token in re.split(r"[,，;；/、|（）()\s]+", own_role):
        token = token.strip()
        if len(token) >= 2:
            terms.add(token)
    # Generic family/role words are too common to anchor an age: a servant
    # mentioned after the master's birthday must not inherit 41, and a child
    # must not inherit the narrator's remembered 13.
    terms = {
        term
        for term in terms
        if term.casefold() not in _GENERIC_AGE_ROLE_TERMS and term.casefold() not in _AGE_STOP_TERMS
    }
    # A novelist may be called 作家 in the cast and 小说家 in the prose; search
    # the literary-role synonyms only. Do not expand a generic 主角/protagonist
    # into 小说家: another protagonist would inherit the novelist's age.
    if _is_literary_identity(name, role):
        terms.update(_LITERARY_IDENTITY_MARKERS)
    return {term for term in terms if term and len(term) >= 2}


def _age_sentence(window: str) -> str:
    parts = [part for part in _AGE_SENTENCE_SPLIT_RE.split(window or "") if part.strip()]
    return parts[-1] if parts else (window or "")


def _age_belongs_to_other_person(sentence: str) -> bool:
    """True when the age sentence is about a child/narrator, not the novelist."""
    text = sentence or ""
    if re.search(r"小说家|作家|novelist", text, re.I):
        return False
    return bool(_OTHER_PERSON_AGE_RE.search(text))


def present_age_from_text(text: str) -> int | None:
    """The best present-scene age in the text, without a character match.

    Used only as a single-protagonist fallback when the prose states the age
    with a pronoun ("今天是他的生日。'四十一岁了'") and never repeats the name.
    """
    candidates: list[tuple[bool, int, int]] = []
    for age, window in _age_sentence_windows(text):
        sentence = _age_sentence(window)
        if _age_belongs_to_other_person(sentence):
            continue
        # Judge tense on the age-bearing sentence. A preceding flashback cue
        # must not hide a later present-scene age, and a narrator's remembered
        # childhood age must not become the novelist's lock.
        present = any(_has_age_cue(sentence, cue) for cue in _PRESENT_AGE_CUES)
        past = any(_has_age_cue(sentence, cue) for cue in _PAST_AGE_CUES)
        if past:
            continue
        # A bare "四十一岁了" with no tense cue is still the current statement
        # when it is the only age in the excerpt; a past cue excludes it.
        candidates.append((present, 2 if present else 1, age))
    if not candidates:
        return None
    return max(candidates, key=lambda candidate: candidate[1])[2]


def stated_present_age(
    text: str, *, name: str = "", role: str = "", pronoun_fallback: bool = True
) -> int | None:
    """A numeric age stated for this character in a present-scene sentence.

    The window includes two preceding sentences because prose often introduces
    the character, then the birthday, then the number
    ("今天是他的生日。'四十一岁了'"). A present age outranks a remembered one;
    a role/name match is required, so an age stated for another character is
    not borrowed. A single literary protagonist may fall back to a pronoun-only
    birthday sentence when the cast name never appears in the prose.
    """
    terms = _age_identity_terms(name, role)
    if not terms:
        return None
    candidates: list[tuple[bool, int, int]] = []
    for age, window in _age_sentence_windows(text):
        if not any(term in window for term in terms):
            continue
        sentence = _age_sentence(window)
        named_in_sentence = any(term in sentence for term in terms)
        pronoun_age = not named_in_sentence and bool(
            re.search(r"岁|years?[-\s]old", sentence, re.I)
        )
        # A bystander named only in a neighbouring sentence must not inherit
        # the age stated for someone else.
        if not named_in_sentence and not pronoun_age:
            continue
        if _age_belongs_to_other_person(sentence) and not named_in_sentence:
            continue
        present = any(_has_age_cue(sentence, cue) for cue in _PRESENT_AGE_CUES)
        past = any(_has_age_cue(sentence, cue) for cue in _PAST_AGE_CUES)
        if past and not present:
            # A remembered/flashback age must not become the present lock.
            continue
        score = 4 + (2 if present else 0) - (5 if past else 0)
        candidates.append((present and not past, score, age))
    if not candidates:
        if pronoun_fallback and _is_literary_identity(name, role):
            return present_age_from_text(text)
        return None
    present = [candidate for candidate in candidates if candidate[0]]
    return max(present or candidates, key=lambda candidate: candidate[1])[2]


def stage_for_grounded_age(age: int) -> str:
    """Map a grounded numeric age onto the only stage that age can depict."""
    if age <= 12:
        return "child"
    if age <= 19:
        return "teen"
    if age <= 59:
        return "adult"
    return "elder"


def _stage_for_age(age: int) -> str:
    """Same age band as grounding, prompts, and panel review."""
    return stage_for_grounded_age(age)


def default_age_look_for_stage(stage: str) -> str:
    """Soft age_look default from stage literal (not novel-specific)."""
    mapping = {
        "child": "about 10–13 years old, clearly a child",
        "teen": "about 16–18 years old, adolescent",
        "adult": "adult, roughly late twenties to forties",
        "elder": "elderly, visibly aged",
        "default": "age matching the story role",
    }
    return mapping.get(stage, mapping["default"])


def infer_stage_from_text(text: str, excluded_names: Iterable[str] = ()) -> str | None:
    """Infer a stage literal from action/purpose/caption cues, or None.

    ``excluded_names`` are cast names removed from the text first: a character
    literally named 少年 must not mint a teen stage every time she appears.
    Vocabulary here is generic age language only; a stated age ("十三岁",
    "18 years old") maps through the age band instead of per-token patterns.
    """
    blob = text or ""
    for name in excluded_names:
        if name:
            blob = blob.replace(name, " ")
    if not blob.strip():
        return None
    # A stated age is more precise than any vocabulary cue: "十三岁的少女" is
    # a 13-year-old, whatever 少女 says.
    age = _age_from_text(blob)
    if age is not None:
        return _stage_for_age(age)
    # "adult now" outranks a child noun that names someone else in the same
    # clause ("kneels beside a child's bed"). An explicit childhood phrase
    # still describes this person's own younger stage.
    if _EXPLICIT_ADULT_CUE.search(blob) and not _OWN_CHILDHOOD_CUE.search(blob):
        return "adult"
    for stage, pattern in _STAGE_CUE_PATTERNS:
        if pattern.search(blob):
            return stage
    return None


def _stage_ref_name(canonical: str, stage: str) -> str:
    return f"{canonical}@{stage}"


def _canon_has_stage(canon: CharacterCanon, stage: str) -> bool:
    return any(s.stage == stage for s in canon.stages)


def _rewrite_name_to_stage(name: str, stage: str, bible: VisualBible) -> str:
    """Rewrite bare canonical/alias to Name@stage when that stage exists."""
    base, existing = parse_stage_ref(name)
    if existing != "default" and "@" in (name or ""):
        return name  # already staged
    canonical = resolve_canonical_name(base, bible)
    canon = bible.characters.get(canonical)
    if canon is None or not _canon_has_stage(canon, stage):
        return name
    return _stage_ref_name(canonical, stage)


def resolve_panel_stage_refs(plan: ComicPagePlan, bible: VisualBible) -> ComicPagePlan:
    """Rewrite bare character names to Name@stage using age cues in page/panel text."""
    updated = plan.model_copy(deep=True)
    page_cue = " ".join(
        part
        for part in (
            updated.purpose or "",
            updated.layout_intent or "",
            " ".join(p.action or "" for p in updated.panels),
            " ".join(p.caption or "" for p in updated.panels),
        )
        if part
    )
    cast_names = set(updated.reference_characters)
    for panel in updated.panels:
        cast_names.update(panel.characters)
    page_stage = infer_stage_from_text(page_cue, excluded_names=cast_names)

    for panel in updated.panels:
        panel_cue = " ".join(
            part for part in (panel.action or "", panel.caption or "", panel.dialogue or "") if part
        )
        stage = infer_stage_from_text(panel_cue, excluded_names=cast_names) or page_stage
        if not stage:
            continue
        panel.characters = [_rewrite_name_to_stage(name, stage, bible) for name in panel.characters]

    if page_stage:
        updated.reference_characters = [
            _rewrite_name_to_stage(name, page_stage, bible) for name in updated.reference_characters
        ]
    return updated


GENDER_NO_SWAP_LINE = (
    "single human matching the locked gender exactly, with a stable human "
    "figure and the declared face"
)

_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_PROSE_MARKER_RE = re.compile(
    r"(?i)(,|\bwith\b|\bhair\b|\bexpression\b|\bwearing\b|\bbuild\b|\beyes\b|\bage\b|\bold\b)",
)
_PARENTHETICAL_RE = re.compile(r"（[^）]*）|\([^)]*\)")
_CJK_PROSE_MARKERS = (
    "眼神",
    "衣衫",
    "神情",
    "正在",
    "脸色",
    "瑟瑟",
    "颤抖",
    "衣着",
    "搬运",
    "惊恐",
    "苍白",
    "痴迷",
    "虔诚",
)
_OUTFIT_WORD_RE = re.compile(
    r"(?i)\b("
    r"wearing|hoodie|athletic|sneakers|jacket|suit|dress|skirt|pants|boots|coat|"
    r"sweater|jeans|uniform|robe|vest|tie|blouse|shirt|trousers|athleisure"
    r")\b",
)

_MODERN_WARDROBE_RE = re.compile(
    r"\b("
    r"hoodie|hoodies|sneakers|athleisure|zip-?up|jeans|t-?shirts?|"
    r"sweatpants|trainers|sportswear|sporty|tracksuit|converse|"
    r"sports?\s*shoes|light\s+sports|sporty\s+jacket|athletic\s+wear|"
    r"track\s*jackets?|athletic\s+(?:track\s+)?jackets?|striped\s+athletic|"
    r"sports?\s+(?:jacket|coat)|fashionable\s+sport|no suit jacket"
    r")\b",
    re.IGNORECASE,
)
_SPORT_PARAPHRASE_RE = re.compile(
    r"(?i)运动服|运动装|"
    r"\b(?:dashing\s+)?(?:casual\s+)?sports?\s+(?:jacket|coat|outfit|suit)\b|"
    r"\bsport\s+coat\b|\bno suit jacket\b|\bsportswear\b"
)
_HISTORICAL_SPORT_MALE = (
    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
)
_HISTORICAL_SPORT_FEMALE = "a tailored wool dress with a high collar"
PERIOD_SPORT_JACKET_RE = re.compile(
    r"(?i)\b(?:tweed|wool|tailored|period|suit)\s+(?:wool\s+)?(?:jacket|coat)\b"
    r"|\b(?:jacket|coat)\b.{0,24}\b(?:tweed|wool|shirt|trousers)\b"
)
# Chinese tokens have no ASCII word boundary, so they cannot share ``\b``.
_MODERN_WARDROBE_CN_RE = re.compile(
    r"运动服|运动装|休闲服|休闲装|卫衣|连帽衫|运动裤|牛仔裤|[Tt]恤|球鞋|运动鞋|"
    r"现代.{0,12}装"
)

_HISTORICAL_ERA_MARKERS = (
    "1900",
    "1910",
    "1920",
    "18th",
    "19th",
    "20th century",
    "early-20th",
    "early 20th",
    "victorian",
    "edwardian",
    "vienna",
    "period",
    "qing",
    "民国",
    "清末",
    "vienna",
    "belle epoque",
    "meiji",
    "historical",
    "century european",
)
_CONTEMPORARY_ERA_MARKERS = (
    "contemporary",
    "modern day",
    "present day",
    "21st",
    "today",
    "current era",
    "现代",
    "当代",
)

_FEMALE_MARKERS = (
    "寡妇",
    "母亲",
    "少女",
    "女儿",
    "女人",
    "女孩",
    "女士",
    "女仆",
    "mother",
    "widow",
    "girl",
    "woman",
    "female",
    "lady",
    "she",
    "her",
)
_MALE_MARKERS = (
    "男仆",
    "男人",
    "先生",
    "小说家",
    "作家",
    "男孩",
    "gentleman",
    "man",
    "male",
    "butler",
    "boy",
    "he",
    "him",
    "儿子",
    "son",
    "stepfather",
    "继父",
    "novelist",
    "商人",
    "未婚夫",
    "fiancé",
    "fiance",
    "斐迪南",
    "Ferdinand",
    "businessman",
)

_LETTER_WRITER_MARKERS = (
    "写信",
    "写信人",
    "letter writer",
    "letter-writer",
    "writes the letter",
    "writes the letters",
)
# Author of a letter, including the possessive form that marker stripping
# would reduce to a bare "作者". A personal name is not this role.
_LETTER_AUTHOR_RE = re.compile(
    r"写信人|写信|信(?:件)?的作者"
    r"|(?i:\bletter[-\s]writer\b)"
    r"|(?i:\b(?:author|writer)\s+of\s+(?:the\s+)?(?:anonymous\s+)?letters?\b)"
    r"|(?i:\bletters?(?:'s|’s)\s+(?:author|writer)\b)"
    r"|(?i:\bwrites the letters?\b)"
)
_DIRECT_LETTER_AUTHOR_RE = re.compile(
    r"信(?:件)?的作者"
    r"|(?i:\b(?:author|writer)\s+of\s+(?:the\s+)?(?:anonymous\s+)?letters?\b)"
    r"|(?i:\bletters?(?:'s|’s)\s+(?:author|writer)\b)"
)


def _matches_letter_author(raw: str, stripped: str) -> bool:
    """Match letter-author wording on own identity without possessive owner leakage."""
    return bool(
        _LETTER_AUTHOR_RE.search(stripped or "") or _DIRECT_LETTER_AUTHOR_RE.search(raw or "")
    )


_ENGLISH_NARRATOR_WRITER_NAMES = frozenset(
    {
        "the stranger woman",
        "the narrator girl",
        "narrator girl",
        "narrator",
    }
)
_RELATIONAL_CHILD_RE = re.compile(
    r"(?i)\b(?:lost|losing)\s+(?:her|his|their)\s+(?:son|daughter|child)\b"
    r"|\b(?:her|his|their)\s+(?:dead\s+)?(?:son|daughter|child)\b"
)
_LETTER_READER_MARKERS = (
    "收信",
    "收信人",
    "收件人",
    "收件者",
    "读信",
    "读信人",
    "看信",
    "信件接收者",
    "接收者",
    "letter reader",
    "letter-reader",
    "letter recipient",
    "reading the letter",
    "reads the letter",
    "read the letter",
)
_SERVANT_FUNCTION_MARKERS = ("仆", "butler", "servant", "男仆")
_PARENT_FUNCTION_MARKERS = (
    "母",
    "妈",
    "寡妇",
    "mother",
    "widow",
    "父",
    "father",
    "parent",
)
_CHILD_FUNCTION_MARKERS = (
    "孩子",
    "男孩",
    "女孩",
    "child",
    "son",
    "daughter",
    "儿子",
    "女儿",
    "独子",
    "独女",
)
_LOVE_INTEREST_MARKERS = ("情人", "lover", "love interest", "被爱")
_PROTAGONIST_MARKERS = ("protagonist", "主角", "novelist", "小说家", "作家")

_MOTHER_ROLE_MARKERS = ("母", "妈", "mother", "widow", "寡妇")
_DAUGHTER_ROLE_MARKERS = ("女", "孩", "narrator", "少女", "女儿", "叙述者")
_COUNT_LOVER_ROLE_MARKERS = ("伯爵", "count", "工厂主", "情人")
_NOVELIST_ROLE_MARKERS = ("小说家", "作家", "novelist")
_SERVANT_ROLE_MARKERS = ("仆", "butler", "servant", "男仆")
_MASTER_ROLE_MARKERS = ("主人", "novelist", "作家")


EraClass = Literal["historical", "contemporary", "unspecified"]
GenderLiteral = Literal["male", "female", "nonbinary", "unknown"]


def classify_era(era: str, style_guide: str = "") -> EraClass:
    """Classify project era for wardrobe defaults and banlines."""
    blob = f"{era or ''} {style_guide or ''}".casefold()
    if any(marker in blob for marker in _CONTEMPORARY_ERA_MARKERS):
        return "contemporary"
    if any(marker.casefold() in blob for marker in _HISTORICAL_ERA_MARKERS):
        return "historical"
    return "unspecified"


def infer_era_text(era: str, style_guide: str) -> str:
    """Keep explicit era, else lift a short hint from style_guide, else unspecified."""
    text = (era or "").strip()
    if text:
        return text
    style = (style_guide or "").strip()
    if not style:
        return "unspecified"
    # Prefer a short clause that looks era-like.
    lower = style.casefold()
    for marker in _HISTORICAL_ERA_MARKERS + _CONTEMPORARY_ERA_MARKERS:
        if marker.casefold() in lower:
            return style[:120].strip()
    return "unspecified"


def default_outfit_for_era(era: str, style_guide: str = "") -> str:
    """Era-aware outfit default (no Vienna hardcode for every project)."""
    era_class = classify_era(era, style_guide)
    era_text = (era or "").strip()
    if era_class == "contemporary":
        return "contemporary everyday clothing matching the story setting"
    if era_class == "historical":
        if era_text and era_text.casefold() != "unspecified":
            return f"period-accurate clothing for {era_text}"
        return "period-accurate historical clothing matching the story era"
    return "clothing matching the story setting and era"


_PERIOD_TAILORED_JACKET_RE = re.compile(
    r"(?i)\b(?:(?:light|tailored|period|wool|tweed)\s+){0,3}"
    r"(?:sports?\s+coat|outing jacket|suit jacket)\b"
    r"|\b(?:sport coat|outing jacket|suit jacket)\b"
)
_ATHLEISURE_WARDROBE_RE = re.compile(
    r"(?i)\b(?:hoodie|hoodies|sneakers|athleisure|sweatpants|trainers|"
    r"sportswear|tracksuit|track\s*jackets?|athletic(?:\s+wear)?|"
    r"sporty(?:\s+jacket)?)\b"
)


def outfit_has_modern_tokens(outfit: str) -> bool:
    """True when outfit text contains modern streetwear tokens."""
    text = outfit or ""
    if _MODERN_WARDROBE_CN_RE.search(text):
        return True
    if _ATHLEISURE_WARDROBE_RE.search(text):
        return True
    # A tailored sport coat / outing jacket / suit jacket is period tailoring,
    # not modern athleisure.
    stripped = _PERIOD_TAILORED_JACKET_RE.sub(" ", text)
    return bool(_MODERN_WARDROBE_RE.search(stripped))


_VAGUE_HISTORICAL_WARDROBE_RE = re.compile(
    r"(?i)\b(?:"
    r"sport(?:s)?\s+(?:outfit|suit)|sportswear|athletic(?:\s+wear)?|"
    r"casual\s+(?:clothing|outfit|clothes|wear)|"
    r"(?:dashing\s+)?casual\s+sport(?:s)?\s+suit|"
    r"casual\s+(?:early[-\s]?)?(?:\d{4}s?|\d{1,2}(?:st|nd|rd|th)[-\s]?century|"
    r"early[-\s]?1910s|period)\s+\w+\s+clothing|"
    r"casual\s+early[-\s]?1910s\s+\w+\s+clothing"
    r")\b"
)
_VAGUE_HISTORICAL_WARDROBE_CN_RE = re.compile(r"运动服|运动装|休闲服|休闲装|现代.{0,12}装")
_CONCRETE_PERIOD_GARMENT_RE = re.compile(
    r"(?i)\b(?:jacket|waistcoat|vest|shirt|blouse|trousers|skirt|dress|"
    r"coat|overcoat|suit|tweed|wool|necktie|tie|cravat|gown|frock)\b"
)
_CONCRETE_PERIOD_GARMENT_CN_RE = re.compile(r"长袍|西装|大衣|礼服|马甲|燕尾服|连衣裙|外套|衬衫")


def outfit_has_vague_historical_tokens(outfit: str) -> bool:
    """True when a historical outfit uses modern-triggering vague wardrobe words."""
    text = outfit or ""
    vague = _VAGUE_HISTORICAL_WARDROBE_RE.search(text) or _VAGUE_HISTORICAL_WARDROBE_CN_RE.search(
        text
    )
    if not vague:
        return False
    return not (
        _CONCRETE_PERIOD_GARMENT_RE.search(text) or _CONCRETE_PERIOD_GARMENT_CN_RE.search(text)
    )


def repair_outfit_lock(
    outfit: str,
    *,
    era: str = "",
    style_guide: str = "",
    canonical_name: str = "",
    gender: str = "",
) -> str:
    """Fill blank or vacuous outfits and rewrite modern tokens under historical eras."""
    text = (outfit or "").strip()
    era_class = classify_era(era, style_guide)
    # A held prop is not a garment. "holding an old acoustic guitar" used to
    # survive as the outfit lock, so the portrait and the page had no clothes
    # to keep stable and borrowed the shared palette instead.
    if (
        not text
        or _VACUOUS_OUTFIT_RE.search(text)
        or _outfit_is_held_prop(text)
        or outfit_is_hair_description(text)
        or outfit_is_non_garment_text(text)
    ):
        if canonical_name:
            return deterministic_outfit_lock(
                canonical_name, gender=gender, era=era, style_guide=style_guide
            )
        return default_outfit_for_era(era, style_guide)
    if _SPORT_PARAPHRASE_RE.search(text) and era_class != "contemporary":
        if (gender or "").strip() == "female":
            return _HISTORICAL_SPORT_FEMALE
        return _HISTORICAL_SPORT_MALE
    if era_class == "historical" and (
        outfit_has_modern_tokens(text) or outfit_has_vague_historical_tokens(text)
    ):
        if canonical_name:
            return deterministic_outfit_lock(
                canonical_name, gender=gender, era=era, style_guide=style_guide
            )
        return default_outfit_for_era(era, style_guide)
    if outfit_violates_era(text, era=era, style_guide=style_guide):
        if canonical_name:
            return deterministic_outfit_lock(
                canonical_name, gender=gender, era=era, style_guide=style_guide
            )
        return default_outfit_for_era(era, style_guide)
    return _strip_dangling_outfit_clause(text)


_DANGLING_OUTFIT_RE = re.compile(
    r"(?i)\b(?:as if|as though|because|when|while|and|or|but|with|to|the|a|an|"
    r"described as|described|implying|as)\s*[.]?$"
)


def _strip_dangling_outfit_clause(text: str) -> str:
    """Drop a mid-sentence outfit clause that was cut off before it finished."""
    blob = (text or "").strip()
    if not blob:
        return blob
    separator = ";" if ";" in blob else ","
    clauses = [part.strip(" ,;，；") for part in re.split(r"[;；]", blob) if part.strip(" ,;，；")]
    while clauses and _DANGLING_OUTFIT_RE.search(clauses[-1]):
        clauses.pop()
    if not clauses:
        return ""
    joiner = "; " if separator == ";" else ", "
    return joiner.join(clauses)


def wardrobe_banline_for_bible(bible: VisualBible) -> str:
    """Era-conditioned wardrobe hard line for image prompts."""
    era_class = classify_era(bible.era, bible.style_guide)
    if era_class == "contemporary":
        line = CONTEMPORARY_WARDROBE_LINE
    else:
        line = PERIOD_WARDROBE_LINE
    if bible.era and bible.era.strip().casefold() != "unspecified":
        line = f"Era lock: {bible.era.strip()}. {line}"
    return line


def _blob_has_marker(blob: str, markers: tuple[str, ...]) -> bool:
    lower = blob.casefold()
    for marker in markers:
        if marker.isascii() and marker.isalpha():
            if re.search(rf"\b{re.escape(marker)}\b", lower):
                return True
        elif marker in blob or marker.casefold() in lower:
            return True
    return False


_POSSESSIVE_MENTION_RE = re.compile(r"[^，,;；。！？\s]+的(?=[^，,;；。！？\s])")
# Head-noun identity must ignore a related person named only as a modifier:
# "son of the narrator" is the son, "the widow's suitor" is the suitor.
_RELATIONAL_PERSON = (
    r"narrators?|protagonists?|heroines?|heroes|hero|"
    r"novelists?|writers?|authors?|letter[-\s]?writers?|"
    r"mothers?|fathers?|parents?|widows?|"
    r"sons?|daughters?|girls?|boys?|women|woman|men|man|child(?:ren)?|"
    r"husbands?|wives|wife"
)
_EN_POSSESSIVE_RE = re.compile(rf"(?i)\b(?:the\s+)?(?:{_RELATIONAL_PERSON})(?:'s|’s)\b")
_EN_RELATIONAL_TAIL_RE = re.compile(
    rf"(?i)\b(?:for|of|to|about|when|from|by|with)\s+(?:the\s+)?"
    rf"(?:[\w-]+\s+){{0,4}}(?:{_RELATIONAL_PERSON})\b"
)


def strip_possessive_mentions(text: str) -> str:
    """Drop "X的" modifiers without dropping the noun they modify.

    A role like ``作家的女邻居`` describes the neighbour, not the novelist.
    ``某人的母亲`` describes the mother, not the person named in the modifier.
    ``The dead son of the narrator`` is the son, not the narrator.
    Marker matching must not read the possessive as this character's identity.
    """
    text = re.sub(r"(写信|读信|收信|看信)的", r"\1", text or "")
    text = re.sub(r"(?i)\bauthor of the letter\b", " ", text)
    text = _EN_POSSESSIVE_RE.sub(" ", text)
    text = _EN_RELATIONAL_TAIL_RE.sub(" ", text)
    text = re.sub(
        r"(?i)\b(?:to|for|with|of|at|from)\s+(?:him|her|them|his|their)\b",
        " ",
        text,
    )
    text = _RELATIONAL_CHILD_RE.sub(" ", text)
    return _POSSESSIVE_MENTION_RE.sub("", text)


def _gender_from_blob(blob: str) -> GenderLiteral | None:
    female = _blob_has_marker(blob, _FEMALE_MARKERS)
    male = _blob_has_marker(blob, _MALE_MARKERS)
    if female and not male:
        return "female"
    if male and not female:
        return "male"
    # Unprofiled extras are often labelled by a gendered role noun
    # (女同学, 女仆, 男同学) that the longer marker list does not cover.
    head = (blob or "").strip()
    if head.startswith("女") and not head.startswith("男人"):
        return "female"
    if head.startswith("男"):
        return "male"
    return None


def infer_gender(
    *,
    name: str = "",
    role: str = "",
    face_lock: str = "",
    aliases: Iterable[str] | None = None,
    explicit: str = "unknown",
) -> GenderLiteral:
    """Infer gender from an explicit field, then the name, the role, and the face.

    A gendered word in the name is read first. Possessive mentions are removed
    from the role before marker matching, so another person's gender cannot
    cancel this one. A personal name with no gendered word stays unknown.
    """
    if explicit in {"male", "female", "nonbinary"}:
        return explicit  # type: ignore[return-value]
    for blob in (
        strip_possessive_mentions(name),
        strip_possessive_mentions(role),
        face_lock or "",
    ):
        gender = _gender_from_blob(blob)
        if gender is not None:
            return gender
    for alias in aliases or ():
        gender = _gender_from_blob(alias or "")
        if gender is not None:
            return gender
    # Face-lock pronouns alone
    face = (face_lock or "").casefold()
    if re.search(r"\b(woman|girl|female|lady)\b", face):
        return "female"
    if re.search(r"\b(man|boy|male|gentleman)\b", face):
        return "male"
    return "unknown"


_STALE_AGE_PREFIX_RE = re.compile(
    r"(?i)^((adult\s+|young\s+)?(man|woman|male|female|nonbinary person|boy|girl))\s*,\s*"
)


def strip_stale_age_prefix(face: str) -> str:
    """Drop a leading gender/age phrase; callers re-add the age-aware one."""
    return _STALE_AGE_PREFIX_RE.sub("", (face or "").strip()).strip()


def gender_prefix(gender: str, age_look: str = "") -> str:
    """Age-aware idempotent face_lock gender phrase.

    A hard-coded ``adult man`` prefix used to contradict a young ``age_look``
    written further along the same L1 (``adult man, …, young boy``): the image
    model sampled whichever clause it liked per page, and the boy rendered as a
    different person on every page. The gender phrase now follows the stage age
    instead of asserting adulthood.
    """
    if age_look and _age_look_is_young(age_look):
        young = _young_gender_phrase(gender, age_look)
        if young:
            return young
    if gender == "male":
        return "adult man"
    if gender == "female":
        return "adult woman"
    if gender == "nonbinary":
        return "adult nonbinary person"
    return ""


def _age_look_is_young(age_look: str) -> bool:
    """True when the stage's age_look describes a child or adolescent.

    Structural test, not a story vocabulary list: CN/EN young markers plus
    bare age numbers (1x, 2-12) read as young unless an adult marker cancels
    them. A specific word like 少年 belongs to the bible's age_look text, not
    to this predicate.
    """
    text = (age_look or "").lower()
    if not text:
        return False
    if any(marker in text for marker in ("adult", "elder", "elderly", "中年", "成年")):
        return False
    young_markers = (
        "child",
        "boy",
        "girl",
        "teen",
        "adolescent",
        "kid",
        "young",
        "youth",
        "小孩",
        "孩子",
        "幼",
        "儿童",
        "青",
    )
    if any(marker in text for marker in young_markers):
        return True
    # Bare ages: "about 16-18 years old", "12 years old", "age 8".
    return bool(re.search(r"\b(?:1[0-9]|[2-9])\b", text))


def _young_gender_phrase(gender: str, age_look: str = "") -> str:
    """Teen-age the phrase when the age_look reads adolescent, child-age otherwise."""
    text = (age_look or "").lower()
    # Adolescent when the text says so, or pins an age in the teen band.
    teen = "adolescent" in text or bool(re.search(r"\b1[6-9]\b", text))
    if gender == "male":
        return "teenage boy" if teen else "young boy"
    if gender == "female":
        return "teenage girl" if teen else "young girl"
    if gender == "nonbinary":
        return "teenage person" if teen else "young person"
    return ""


def apply_gender_to_face_lock(face_lock: str, gender: str, age_look: str = "") -> str:
    """Prepend gender phrase when known; strip duplicate prefixes."""
    face = normalize_face_lock(face_lock) or (face_lock or "").strip()
    prefix = gender_prefix(gender, age_look)
    if not prefix:
        return face
    # Strip existing gender lead-ins for idempotency.
    face = re.sub(
        r"(?i)^((adult\s+|young\s+)?(man|woman|male|female|nonbinary person|boy|girl))\s*,\s*",
        "",
        face,
    ).strip()
    if face:
        return f"{prefix}, {face}"
    return prefix


def infer_narrative_function(
    *,
    name: str = "",
    role: str = "",
    explicit: str = "",
    aliases: Iterable[str] | None = None,
) -> str:
    """Infer a short narrative_function tag when markers are clear."""
    text = (explicit or "").strip()
    if text == "narrator":
        text = "letter_writer"
    allowed = {
        "letter_reader",
        "letter_writer",
        "protagonist",
        "love_interest",
        "servant",
        "parent",
        "child",
        "extra",
    }
    inferred = _infer_narrative_function_from_markers(name=name, role=role, aliases=aliases)
    if text in allowed:
        # A stored parent/child/extra tag must not hide the letter author or
        # the 13-year-old narrator clone. The widow mother stays parent.
        if inferred == "letter_writer" and text in {
            "child",
            "parent",
            "extra",
            "protagonist",
            "love_interest",
        }:
            return "letter_writer"
        return text
    return inferred


def _infer_narrative_function_from_markers(
    *,
    name: str = "",
    role: str = "",
    aliases: Iterable[str] | None = None,
) -> str:
    name_blob = strip_possessive_mentions(name)
    # "作家的女邻居" describes the neighbour, not the novelist. Remove the
    # possessive modifier before matching. Letter-author language is read on
    # the raw role first: stripping "信的" would leave only "作者".
    role_blob = strip_possessive_mentions(role)
    alias_blob = " ".join(alias for alias in (aliases or ()) if alias)
    blob = f"{name_blob} {role_blob}"
    # Reader before writer: a role that says "收信人, 叙述者" is the recipient,
    # not the author. "narrator"/"叙述者" is deliberately not a writer marker:
    # it is true of most characters in a first-person letter and must not
    # override a clearer child / parent / servant / protagonist role.
    if _blob_has_marker(blob, _LETTER_READER_MARKERS):
        return "letter_reader"
    # Parent only when both the name and the role say so. A name that merely
    # quotes another person does not make this character that person.
    if _blob_has_marker(name_blob, _PARENT_FUNCTION_MARKERS) and _blob_has_marker(
        role_blob, _PARENT_FUNCTION_MARKERS
    ):
        return "parent"
    if (
        _matches_letter_author(name or "", name_blob)
        or _matches_letter_author(role or "", role_blob)
        or _matches_letter_author(alias_blob, strip_possessive_mentions(alias_blob))
    ):
        return "letter_writer"
    if _blob_has_marker(name_blob, _LETTER_WRITER_MARKERS):
        return "letter_writer"
    if _blob_has_marker(role_blob, _LETTER_WRITER_MARKERS):
        return "letter_writer"
    if _blob_has_marker(alias_blob, _LETTER_WRITER_MARKERS):
        return "letter_writer"
    if (name or "").strip().casefold() in _ENGLISH_NARRATOR_WRITER_NAMES:
        return "letter_writer"
    if youth_narrator_clone_identity(name=name, role=role, aliases=aliases):
        return "letter_writer"
    if _narrator_alias_identity(name=name, aliases=aliases):
        return "letter_writer"
    if _blob_has_marker(blob, _SERVANT_FUNCTION_MARKERS):
        return "servant"
    if _blob_has_marker(blob, _PARENT_FUNCTION_MARKERS) and not youth_narrator_clone_identity(
        name=name, role=role, aliases=aliases
    ):
        return "parent"
    child_blob = _RELATIONAL_CHILD_RE.sub(" ", blob)
    if _blob_has_marker(child_blob, _CHILD_FUNCTION_MARKERS):
        return "child"
    if _blob_has_marker(blob, _LOVE_INTEREST_MARKERS):
        return "love_interest"
    if _blob_has_marker(blob, _PROTAGONIST_MARKERS):
        return "protagonist"
    return "extra"


_INCOMPATIBLE_NARRATIVE_FUNCTIONS = {
    frozenset({"letter_reader", "letter_writer"}),
    frozenset({"love_interest", "letter_writer"}),
    frozenset({"letter_reader", "parent"}),
    frozenset({"child", "parent"}),
    frozenset({"child", "protagonist"}),
    frozenset({"child", "servant"}),
    frozenset({"child", "letter_reader"}),
    frozenset({"child", "love_interest"}),
    frozenset({"child", "letter_writer"}),
    frozenset({"servant", "protagonist"}),
    frozenset({"servant", "parent"}),
    frozenset({"servant", "letter_writer"}),
    frozenset({"servant", "love_interest"}),
    frozenset({"parent", "protagonist"}),
    frozenset({"parent", "letter_writer"}),
    frozenset({"parent", "love_interest"}),
}


def narrative_functions_incompatible(a: str, b: str) -> bool:
    """True when functions must not high-merge (reader vs writer, child vs parent)."""
    left = (a or "").strip()
    right = (b or "").strip()
    if not left or not right or left == right:
        return False
    if left in {"extra"} or right in {"extra"}:
        return False
    return frozenset({left, right}) in _INCOMPATIBLE_NARRATIVE_FUNCTIONS


_YOUTH_STAGE_RE = re.compile(
    r"(?i)\b(?:child|teen|girl|boy|schoolgirl|schoolboy)\b|"
    r"少女|少年|孩子|女孩|男孩|十三岁"
)
_ADULT_STAGE_FUNCTIONS = frozenset(
    {"letter_writer", "letter_reader", "parent", "love_interest", "protagonist"}
)


def life_stage_band(
    *,
    name: str = "",
    role: str = "",
    narrative_function: str = "",
    face_lock: str = "",
) -> str:
    """Youth vs adult band for a bible row; empty when the stage is unknown."""
    function = (narrative_function or "").strip()
    if function == "child":
        return "youth"
    age = _age_from_text(name) or _age_from_text(role)
    if age is None:
        age = _age_from_text(face_lock)
    if age is not None:
        return "youth" if age < 18 else "adult"
    blob = f"{name} {role}"
    adult_noun = re.search(r"(?i)\b(?:woman|mother|widow)\b|女人|母亲", blob)
    if _YOUTH_STAGE_RE.search(blob) and not adult_noun:
        return "youth"
    if function in _ADULT_STAGE_FUNCTIONS:
        return "adult"
    if re.search(r"(?i)\b(?:woman|man|adult|mother|widow)\b|女人|母亲", blob):
        return "adult"
    return ""


def life_stages_conflict(
    *,
    name_a: str = "",
    name_b: str = "",
    role_a: str = "",
    role_b: str = "",
    function_a: str = "",
    function_b: str = "",
    face_a: str = "",
    face_b: str = "",
) -> bool:
    """True when one identity is a child/teen row and the other is an adult row."""
    band_a = life_stage_band(
        name=name_a, role=role_a, narrative_function=function_a, face_lock=face_a
    )
    band_b = life_stage_band(
        name=name_b, role=role_b, narrative_function=function_b, face_lock=face_b
    )
    return bool(band_a and band_b and band_a != band_b)


def identities_compatible(
    *,
    gender_a: str = "",
    gender_b: str = "",
    function_a: str = "",
    function_b: str = "",
    role_a: str = "",
    role_b: str = "",
    slot_a: str = "",
    slot_b: str = "",
    name_a: str = "",
    name_b: str = "",
    face_a: str = "",
    face_b: str = "",
) -> bool:
    """False when two rows are different people and must not merge or share aliases."""
    if genders_conflict(gender_a, gender_b):
        return False
    if roles_incompatible(role_a, role_b):
        return False
    if narrative_functions_incompatible(function_a, function_b):
        # The same narrator can be tagged child at 13 and letter_writer as the
        # adult letter author. A different child is not that returning slot.
        functions = {(function_a or "").strip(), (function_b or "").strip()}
        narrator_a = slot_a == "narrator" or _role_is_narrator_identity(role_a)
        narrator_b = slot_b == "narrator" or _role_is_narrator_identity(role_b)
        if functions == {"child", "letter_writer"} and narrator_a and narrator_b:
            return True
        return False
    return True


def _role_is_narrator_identity(role: str) -> bool:
    blob = strip_possessive_mentions(role or "")
    return bool(re.search(r"(?i)narrator|叙述者|letter.?writer|写信", blob))


_NARRATOR_VARIANT_NAMES = frozenset(
    {
        "陌生女人",
        "陌生女人（叙述者）",
        "叙述者",
        "瘦小的女儿",
        "尚未长成的瘦小的女儿",
        "小女儿",
        "十三岁的我",
        "narrator",
        "letter writer",
        "letter_writer",
        "the unknown woman",
        "the stranger woman",
        "the narrator girl",
        "narrator girl",
    }
)
_NARRATOR_KEEP_ORDER = (
    "陌生女人",
    "叙述者",
    "The Stranger Woman",
    "The Narrator Girl",
    "十三岁的我",
    "瘦小的女儿",
    "尚未长成的瘦小的女儿",
    "小女儿",
)
_SINGLETON_NARRATOR_FUNCTIONS = frozenset({"letter_writer", "narrator"})
_PRONOUN_ALIAS_NAMES = frozenset(
    {
        "我",
        "你",
        "他",
        "她",
        "它",
        "我们",
        "你们",
        "他们",
        "她们",
        "它们",
        "咱们",
        "i",
        "me",
        "you",
        "he",
        "him",
        "she",
        "her",
        "it",
        "we",
        "us",
        "they",
        "them",
    }
)
_OCCUPATION_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("servant", ("仆人", "男仆", "管家", "butler", "servant", "老约翰", "john")),
    ("novelist", ("小说家", "作家", "novelist", "writer", "letter_reader", "letter reader")),
    ("manager", ("歌剧院经理", "opera manager", "theatre manager", "theater manager", "经理")),
    ("mover", ("搬工人", "搬运工人", "搬运夫", "movers", "mover", "moving men")),
    ("merchant", ("商人", "merchant")),
    ("landlord", ("房东", "landlord")),
    ("doctor", ("医生", "大夫", "doctor")),
)


def _alias_key(name: str) -> str:
    return re.sub(
        r"[\s·・‐-—–_,，。.、:：;；'\"“”‘’()（）\[\]【】<>《》/\\|]+", "", name or ""
    ).casefold()


def is_pronoun_character_alias(name: str) -> bool:
    """True for a bare pronoun that must never be stored as a character alias."""
    return _alias_key(name) in _PRONOUN_ALIAS_NAMES


def narrator_variant_name(name: str) -> bool:
    """True for a listed narrator / letter-writer name variant."""
    raw = (name or "").split("@", 1)[0].strip()
    if not raw:
        return False
    stem = identity_stem(raw) or raw
    folded_names = {item.casefold() for item in _NARRATOR_VARIANT_NAMES}
    if stem.casefold() in folded_names or raw.casefold() in folded_names:
        return True
    folded = stem.casefold()
    # A possessive relative such as 叙述者的亡儿 is not the narrator.
    if re.search(r"的(?:儿子|孩子|男孩|亡儿|女儿)$", raw) or re.search(
        r"的(?:儿子|孩子|男孩|亡儿|女儿)$", stem
    ):
        return False
    if "叙述者" in stem or re.search(r"(?i)letter.?writer", folded):
        return "同学" not in stem and "classmate" not in folded
    if re.search(r"(?i)\bnarrator\b", folded) and "classmate" not in folded:
        return True
    return bool(re.fullmatch(r"尚未长成的?瘦小的女儿", stem))


_YOUTH_NARRATOR_CLONE_NAMES = frozenset(
    {
        "小女儿",
        "瘦小的女儿",
        "尚未长成的瘦小的女儿",
        "十三岁的我",
    }
)
_NARRATOR_ALIAS_MARKERS = (
    "letter_writer",
    "letter-writer",
    "letter writer",
    "十三岁的我",
    "陌生女人（叙述者）",
    "陌生女人(叙述者)",
)


def youth_narrator_clone_identity(
    *,
    name: str = "",
    role: str = "",
    gender: str = "",
    aliases: Iterable[str] | None = None,
) -> bool:
    """True for the 13-year-old neighbor girl who is the narrator, not her mother."""
    if classmate_identity(name, role):
        return False
    if (gender or "").strip() == "male":
        return False
    stem = identity_stem(name) or (name or "").strip()
    if stem in _YOUTH_NARRATOR_CLONE_NAMES or (name or "").strip() in _YOUTH_NARRATOR_CLONE_NAMES:
        return True
    if re.search(r"(?i)\b(?:mother|widow|parent)\b|母亲|寡妇|妈妈", stem):
        return False
    blob = " ".join(part for part in (name, role, *(aliases or ())) if part)
    if re.search(r"(?i)\b(?:son|boy)\b|儿子|男孩", blob) and not re.search(
        r"(?i)\b(?:daughter|girl)\b|女儿|女孩", blob
    ):
        return False
    youth = bool(
        re.search(
            r"(?i)\b(?:(?:13|thirteen)-year-old|thin daughter|little girl|young(?:er)?\s+girl|"
            r"child|teen(?:age)?|girl)\b|十三岁|瘦小的女儿|小女儿|年少|童年|少女",
            blob,
        )
    )
    narrator_version = bool(
        re.search(
            r"(?i)(?:\b(?:version|self|form)\s+of\s+(?:the\s+)?"
            r"(?:(?:letter[- ]?)?writer|narrator|unknown\s+woman|woman|protagonist)\b|"
            r"\byoung(?:er)?\s+(?:narrator|letter[- ]?writer|unknown\s+woman)\b|"
            r"叙述者的?(?:年少|童年|少女|十三岁)|"
            r"(?:年轻|年少|童年|十三岁)时的?(?:叙述者|陌生女人|写信人))",
            blob,
        )
    )
    if youth and narrator_version:
        return True
    daughter = bool(re.search(r"(?i)\b(?:daughter|girl|neighbor|neighbour)\b|女儿|女孩|邻居", blob))
    widow_daughter = bool(
        re.search(
            r"(?i)daughter of the accountant'?s widow|accountant's widow|"
            r"writer'?s neighbor|writer'?s neighbour",
            blob,
        )
        or "会计员的寡妇" in blob
    )
    return bool(youth and daughter and widow_daughter)


def _narrator_alias_identity(*, name: str = "", aliases: Iterable[str] | None = None) -> bool:
    """True when aliases identify the letter-writing narrator, not a classmate."""
    if classmate_identity(name, ""):
        return False
    blob = " ".join(alias for alias in (aliases or ()) if alias)
    if not blob:
        return False
    if any(marker.casefold() in blob.casefold() for marker in _NARRATOR_ALIAS_MARKERS):
        return True
    return bool(
        narrator_variant_name(name)
        and re.search(r"(?i)letter.?writer|十三岁的我|陌生女人（叙述者）", blob)
    )


def _mother_identity_row(name: str = "", role: str = "") -> bool:
    """True when this row is the widow/mother, not the narrator or her daughter."""
    if youth_narrator_clone_identity(name=name, role=role):
        return False
    if narrator_variant_name(name):
        return False
    stem = identity_stem(name) or (name or "").strip()
    if re.search(r"(?i)\b(?:mother|widow|parent)\b|母亲|寡妇|妈妈", stem):
        return True
    if re.search(r"(?i)\b(?:daughter|girl)\b|女儿|女孩", f"{name} {role}"):
        return False
    return bool(re.search(r"(?i)\b(?:mother|widow|parent)\b|母亲|寡妇|妈妈", f"{name} {role}"))


def classmate_identity(name: str = "", role: str = "") -> bool:
    return bool(re.search(r"同学|classmate", f"{name} {role}", re.I))


def singleton_narrator_identity(
    *,
    name: str = "",
    role: str = "",
    narrative_function: str = "",
    aliases: Iterable[str] | None = None,
) -> bool:
    """True when this row is the singleton narrator / letter-writer."""
    if classmate_identity(name, role):
        return False
    # A possessive child name such as 陌生女人的儿子 is not the narrator.
    if re.search(r"的(?:儿子|孩子|男孩)$", (name or "").strip()):
        return False
    function = (narrative_function or "").strip()
    if function in {"letter_reader", "servant"}:
        return False
    narrator_markers = bool(
        narrator_variant_name(name)
        or youth_narrator_clone_identity(name=name, role=role, aliases=aliases)
        or _narrator_alias_identity(name=name, aliases=aliases)
        or _matches_letter_author(role or "", strip_possessive_mentions(role or ""))
        or _matches_letter_author(name or "", strip_possessive_mentions(name or ""))
        or function in _SINGLETON_NARRATOR_FUNCTIONS
    )
    if _mother_identity_row(name, role) and not narrator_markers:
        return False
    if function == "parent" and not narrator_markers:
        return False
    if function in _SINGLETON_NARRATOR_FUNCTIONS:
        return True
    if narrator_variant_name(name):
        return True
    if youth_narrator_clone_identity(name=name, role=role, aliases=aliases):
        return True
    if _narrator_alias_identity(name=name, aliases=aliases):
        return True
    if function == "protagonist" and (
        narrator_variant_name(name) or _role_is_narrator_identity(role)
    ):
        return True
    blob = " ".join(part for part in (name, role, *(aliases or ())) if part)
    return bool(re.search(r"(?i)letter.?writer|陌生女人|叙述者", blob)) and not classmate_identity(
        name, role
    )


def occupation_group(text: str) -> str:
    """Return the occupation family named in ``text``, if any."""
    blob = (text or "").casefold()
    if not blob:
        return ""
    for group, markers in _OCCUPATION_GROUPS:
        if group == "novelist":
            if any(_literary_marker_token(text or "", marker) for marker in markers):
                return group
            continue
        if any(marker.casefold() in blob for marker in markers):
            return group
    return ""


def occupational_alias_conflict(
    alias: str,
    *,
    owner_name: str = "",
    owner_role: str = "",
    owner_function: str = "",
    owner_aliases: Iterable[str] | None = None,
) -> bool:
    """True when ``alias`` names a different occupation than the owner."""
    alias_group = occupation_group(alias)
    if not alias_group:
        return False
    owner_blob = " ".join(
        part for part in (owner_name, owner_role, owner_function, *(owner_aliases or ())) if part
    )
    owner_group = occupation_group(owner_blob)
    if owner_group:
        return owner_group != alias_group
    # A bare occupational noun is not an alias of a person whose name/role
    # never claims that occupation.
    return True


def blocked_bible_alias(
    alias: str,
    *,
    owner_name: str = "",
    owner_role: str = "",
    owner_function: str = "",
    owner_aliases: Iterable[str] | None = None,
) -> bool:
    """Pronouns and conflicting occupational nouns are never stored aliases."""
    cleaned = (alias or "").strip()
    if not cleaned:
        return True
    if _alias_key(cleaned) == _alias_key(owner_name):
        return False
    if is_pronoun_character_alias(cleaned):
        # A later chapter may name the lead ``我`` / ``你``; that pronoun is the
        # row's own identity stem, not a stolen alias of a different person.
        owner_stem = identity_stem(owner_name)
        return _alias_key(cleaned) not in {_alias_key(owner_name), _alias_key(owner_stem)}
    if kinship_possessive_pair(cleaned, owner_name):
        return True
    return occupational_alias_conflict(
        cleaned,
        owner_name=owner_name,
        owner_role=owner_role,
        owner_function=owner_function,
        owner_aliases=owner_aliases,
    )


def narrator_keep_rank(name: str, function: str = "", alias_count: int = 0) -> tuple:
    """Lower rank wins when collapsing narrator clones onto one canonical row."""
    stem = identity_stem(name) or (name or "")
    try:
        order = _NARRATOR_KEEP_ORDER.index(stem)
    except ValueError:
        order = len(_NARRATOR_KEEP_ORDER)
    function_rank = 0 if (function or "").strip() == "letter_writer" else 1
    return (order, function_rank, -alias_count, len(stem), stem)


def genders_conflict(a: str, b: str) -> bool:
    """True when both genders are known and disagree as male vs female."""
    left = (a or "unknown").strip()
    right = (b or "unknown").strip()
    if left in {"", "unknown", "nonbinary"} or right in {"", "unknown", "nonbinary"}:
        return False
    return left != right and {left, right} == {"male", "female"}


def format_identity_line(name: str, canon: CharacterCanon) -> str:
    """Prompt line: identity: Name (gender, narrative_function)."""
    gender = canon.gender or "unknown"
    function = (canon.narrative_function or "extra").strip() or "extra"
    return f"identity: {name} ({gender}, {function})"


def portrait_gender_era_suffix(
    bible: VisualBible,
    canon: CharacterCanon,
    age_look: str = "",
) -> str:
    """Extra portrait prompt clauses for gender + era wardrobe."""
    parts = [GENDER_NO_SWAP_LINE]
    if canon.gender in {"male", "female", "nonbinary"}:
        stage_age = age_look or _canon_default_age_look(canon)
        parts.insert(0, f"gender-locked {gender_prefix(canon.gender, stage_age)}")
    parts.append(wardrobe_banline_for_bible(bible))
    return ", ".join(parts)


def _canon_default_age_look(canon: CharacterCanon) -> str:
    for stage in canon.stages:
        if (stage.age_look or "").strip():
            return stage.age_look
    return ""


_PLACEHOLDER_VISUAL_FULL_RE = re.compile(
    r"(?i)^(?:n\s*/?\s*a\.?|na|none|null|nil|unknown|unspecified|not\s+specified|"
    r"not\s+stated|not\s+described|not\s+mentioned|not\s+given|unmentioned|"
    r"silent|(?:source|text|passage|story)\s+(?:is\s+)?silent|"
    r"same as above|as above|see above|ditto|untouched|"
    r"待定|未知|无|不适用|未详述|同上|如上|-+|—+)$"
)
_PLACEHOLDER_VISUAL_META_RE = re.compile(
    r"(?i)\b(?:no explicit(?:\s+source)? description|no\s+(?:new\s+)?description(?:\s+given)?|"
    r"no\s+(?:distinct|specific|particular|clear|explicit|stated|separate|special|definite|"
    r"fixed|certain|new|further|additional)?\s*"
    r"(?:outfit|wardrobe|clothing|clothes|attire|garment|dress|hair|face|facial|"
    r"appearance|visual|color|cut|style)"
    r"\s+(?:details?|specifics?|description|notes?|info)"
    r"(?:\s+(?:stated|specified|described|mentioned|given|noted|provided))?|"
    r"no\s+(?:distinct|specific|particular|clear|explicit|stated|separate|special|definite|"
    r"fixed|certain|new|further|additional)?\s*"
    r"(?:outfit|wardrobe|clothing|clothes|attire|garment|dress|hair|face|"
    r"appearance|visual\s+details?)"
    r"\s+(?:stated|specified|described|mentioned|given|noted|provided)|"
    r"no\s+(?:distinct|specific|particular|clear|explicit|separate|special|definite|fixed|certain)\s+"
    r"(?:outfit|wardrobe|clothing|clothes|attire|garment|dress)|"
    r"no\s+(?:stated|specified|described|mentioned|given|noted|provided)\s+"
    r"(?:outfit|wardrobe|clothing|clothes|attire|garment|dress|hair|face|facial|"
    r"appearance|visual|color|cut|style|details?|specifics?)"
    r"(?:\s+(?:details?|specifics?|description))?|"
    r"(?:outfit|wardrobe|clothing|clothes|attire|garment|dress|hair|face|appearance|"
    r"color|cut|style|details?|specifics?)"
    r"\s+(?:is\s+|are\s+)?(?:not\s+(?:stated|specified|described|mentioned|given|noted|provided)|"
    r"unknown|unspecified|unmentioned)|"
    r"none\s+(?:stated|specified|described|mentioned|given|noted|provided)|"
    r"left empty|"
    r"not\s+(?:further\s+)?(?:specified|described|mentioned|given|stated|noted|provided)|"
    r"unmentioned|unspecified|unknown(?:\s+at\s+(?:the\s+)?time\s+of\s+death)?|"
    r"(?:the\s+)?(?:source|text|passage|story)\s+(?:is\s+)?silent|"
    r"at\s+(?:the\s+)?time\s+of\s+death|same as above|"
    r"as above|see above|ditto)\b"
    r"|未描述(?:服装|衣着|着装)?|未指定(?:服装|衣着|着装)?|未提及(?:服装|衣着|着装)?|"
    r"未给出(?:服装|衣着|着装)?|未说明(?:服装|衣着|着装)?|无明确(?:服装|衣着|着装)|"
    r"没有(?:具体|明确|特定)(?:服装|衣着|着装)|无特定(?:服装|衣着|着装)|无服装描述|"
    r"(?:服装|衣着|着装)(?:未描述|未指定|未提及|未详述|未详|不详)|"
    r"未详述|留空|不详|同上|如上"
)
_PLACEHOLDER_SCOPE_QUALIFIER_RE = re.compile(
    r"(?i)\b(?:"
    r"for\s+(?:the\s+|this\s+|that\s+)?(?:[\w@'-]+\s+){0,4}"
    r"(?:stage|scene|panel|chapter|age|moment|era|period|timeline|part|section|"
    r"boy|girl|woman|man|child|teen|adult|elder)\b|"
    r"for\s+age[- ]?\d+(?:\s+[\w'-]+)?\b|"
    r"in\s+(?:the\s+|this\s+|that\s+)?(?:source|text|passage|story|chapter|"
    r"scene|panel|novel|book)(?:\s+\d+)?\b|"
    r"at\s+(?:the\s+|this\s+|that\s+)?(?:stage|age(?:\s+\d+)?|moment|time|point)\b|"
    r"source|untouched|here|yet|either|further"
    r")\b"
)


def is_placeholder_visual_text(text: str | None) -> bool:
    """True when a look lock is a non-descriptive sentinel, not drawable appearance."""
    raw = (text or "").strip().strip(" .。;；,，")
    if not raw or _PLACEHOLDER_VISUAL_FULL_RE.fullmatch(raw):
        return True
    folded = raw.casefold()
    if folded.startswith("untouched") or "no explicit source description" in folded:
        return True
    if folded.startswith(("unknown —", "unknown –", "unknown -")) and (
        "describes" in folded or "not the" in folded
    ):
        return True
    had_meta = bool(_PLACEHOLDER_VISUAL_META_RE.search(raw))
    leftover = _PLACEHOLDER_VISUAL_META_RE.sub(" ", raw)
    if had_meta:
        leftover = _PLACEHOLDER_SCOPE_QUALIFIER_RE.sub(" ", leftover)
    else:
        leftover = re.sub(r"(?i)\b(?:in(?: the)? source|source)\b", " ", leftover)
        leftover = re.sub(r"(?i)\buntouched\b", " ", leftover)
    leftover = re.sub(r"[\s\(\)\[\]（）:：,，.;；-]+", "", leftover)
    return not leftover


def is_placeholder_outfit(value: str | None) -> bool:
    """Canonical check: True when an outfit is empty, a meta-placeholder, or non-garment prose."""
    text = (value or "").strip()
    if not text:
        return True
    return is_placeholder_visual_text(text) or outfit_is_non_garment_text(text)


def canonical_outfit(value: str | None) -> str:
    """Normalize placeholder/unspecified/non-garment outfits to '' (unspecified)."""
    if is_placeholder_outfit(value):
        return ""
    return (value or "").strip()


_SCHOOL_ATTIRE_OUTFIT_RE = re.compile(
    r"(?i)\b(?:school\s+(?:attire|uniform|smock|dress|pinafore|outfit|clothes|clothing)"
    r"|student\s+(?:attire|uniform|outfit)"
    r"|schoolgirl(?:'s)?|schoolboy(?:'s)?)\b"
    r"|校服|学生装|学生制服|中学生制服"
)
_STUDENT_ROLE_RE = re.compile(
    r"(?i)\b(?:student|pupil|schoolgirl|schoolboy|classmate|schoolmate|apprentice)\b"
    r"|学生|同学|学徒"
)


def is_school_attire_outfit(value: str | None) -> bool:
    """True when an outfit string describes school/student uniform attire."""
    text = (value or "").strip()
    return bool(text and _SCHOOL_ATTIRE_OUTFIT_RE.search(text))


def is_student_role(role: str | None) -> bool:
    """True when a character's role genuinely grounds them as a student/pupil."""
    text = (role or "").strip()
    return bool(text and _STUDENT_ROLE_RE.search(text))


def stage_incompatible_outfit(value: str | None, *, stage: str = "", role: str = "") -> bool:
    """True when an adult/elder non-student character is given school/student attire."""
    base_stage = (stage or "").split("@", 1)[0].strip().lower()
    if base_stage not in {"adult", "elder"}:
        return False
    if is_student_role(role):
        return False
    return is_school_attire_outfit(value)


def canonical_stage_outfit(value: str | None, *, stage: str = "", role: str = "") -> str:
    """Normalize outfit text and drop stage-incompatible school attire on adults/elders."""
    cleaned = canonical_outfit(value)
    if not cleaned:
        return ""
    if stage_incompatible_outfit(cleaned, stage=stage, role=role):
        return ""
    return cleaned


_PLACEHOLDER_CHARACTER_NAMES = frozenset(
    {
        "unnamed",
        "unknown",
        "addressee",
        "narrator",
        "person",
        "character",
        "figure",
        "anonymous",
    }
)
_PLACEHOLDER_CHARACTER_RE = re.compile(r"(?i)^(?:unnamed|unknown|anonymous)(?:[_-]?\d+)?$")


def is_placeholder_character_name(name: str) -> bool:
    """True for a generic stand-in that must never become a Visual Bible row."""
    text = (name or "").strip()
    if not text:
        return False
    base = text.split("@", 1)[0].strip()
    folded = re.sub(r"[\s._-]+", "", base).casefold()
    if folded in _PLACEHOLDER_CHARACTER_NAMES or base.casefold() in _PLACEHOLDER_CHARACTER_NAMES:
        return True
    return bool(_PLACEHOLDER_CHARACTER_RE.fullmatch(base))


def is_illegal_character_name(name: str) -> bool:
    """True when ``name`` looks like a prose description, not a character label."""
    text = (name or "").strip()
    if not text:
        return False
    ascii_count = len(_ASCII_LETTER_RE.findall(text))
    if len(text) > 40 and ascii_count >= 10:
        return True
    if text.count(",") >= 2 and ascii_count >= max(len(text) // 3, 8):
        return True
    if ascii_count > 0 and _PROSE_MARKER_RE.search(text):
        if ascii_count >= max(len(text) // 4, 6):
            return True
    if text.count("，") >= 2:
        return True
    if "，" in text and len(text) >= 8:
        return True
    if len(text) >= 16 and any(marker in text for marker in _CJK_PROSE_MARKERS):
        return True
    return False


def is_non_character_asset(asset: CharacterAsset) -> bool:
    """True when a stored character row explicitly describes scenery."""
    text = " ".join(
        str(value or "")
        for value in (asset.name, asset.role, asset.l1_prompt, asset.portrait_prompt)
    ).casefold()
    return any(marker in text for marker in NON_CHARACTER_MARKERS)


def identity_stem(name: str) -> str:
    """Strip stage suffixes and parenthetical role tags: ``R（收信人）`` → ``R``."""
    base, _stage = parse_stage_ref(name)
    return _PARENTHETICAL_RE.sub("", base).strip()


def _identity_lookup_pairs(
    known_names: Iterable[str],
    bible: VisualBible | None,
) -> list[tuple[str, str]]:
    """``(lookup_key, resolved_name)`` pairs, longest key first."""
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(key: str, resolved: str) -> None:
        text = (key or "").strip()
        if not text or text in seen:
            return
        seen.add(text)
        pairs.append((text, resolved))

    if bible is not None:
        for key, canon in bible.characters.items():
            canonical = canon.canonical_name or key
            _add(canonical, canonical)
            _add(key, canonical)
            for alias in canon.aliases:
                _add(alias, canonical)
            stem = identity_stem(canonical)
            if stem:
                _add(stem, canonical)
    for name in known_names:
        resolved = resolve_canonical_name(name, bible) if bible is not None else name
        _add(name, resolved)
        stem = identity_stem(name)
        if stem:
            _add(stem, resolved)
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def match_plan_character_name(
    raw: str,
    known_names: Iterable[str],
    bible: VisualBible | None,
) -> str | None:
    """Map a planner character label onto a known canon/table name, or None."""
    text = (raw or "").strip()
    if not text:
        return None
    base, stage = parse_stage_ref(text)
    staged = stage != "default" and "@" in text
    pairs = _identity_lookup_pairs(known_names, bible)

    def _with_stage(resolved: str) -> str:
        if staged and "@" not in resolved:
            return f"{resolved}@{stage}"
        return resolved

    for key, resolved in pairs:
        if text == key or base == key:
            return _with_stage(resolved)

    best: str | None = None
    best_len = 1
    for key, resolved in pairs:
        if len(key) <= best_len:
            continue
        if key in text or text in key:
            best = resolved
            best_len = len(key)
    if best is None:
        return None
    return _with_stage(best)


def canonicalize_page_plan(
    plan: ComicPagePlan,
    *,
    known_names: Iterable[str],
    visual_bible: VisualBible | None,
) -> ComicPagePlan:
    """Rewrite page character lists onto known identities; drop unmatched prose."""
    known = [name for name in known_names if name]
    updated = plan.model_copy(deep=True)

    def _remap(names: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for name in names:
            mapped = match_plan_character_name(name, known, visual_bible)
            if not mapped or mapped in seen:
                continue
            seen.add(mapped)
            out.append(mapped)
        return out

    updated.reference_characters = _remap(updated.reference_characters)
    for panel in updated.panels:
        panel.characters = _remap(panel.characters)
        if not panel.characters:
            panel.characters = list(updated.reference_characters)
    return updated


def canonical_portrait_ref(
    name: str,
    characters_by_name: dict,
    bible: VisualBible | None,
) -> str | None:
    """Portrait path of the canonical face, when ``name`` is a stage/alias variant."""
    if bible is None:
        return None
    base, stage = parse_stage_ref(name)
    canonical = resolve_canonical_name(base, bible)
    is_base = "@" not in (name or "") and stage == "default" and name == canonical
    if is_base:
        return None
    char = characters_by_name.get(canonical)
    loc = getattr(char, "portrait_local", None) if char is not None else None
    if loc and name != canonical:
        return loc
    return None


def _merge_bible_canon(bible: VisualBible, keep_key: str, drop_key: str) -> None:
    keep = bible.characters[keep_key]
    drop = bible.characters[drop_key]
    merged = _upsert_canon(keep, drop)
    extras = [drop_key, drop.canonical_name, *drop.aliases]
    for alias in extras:
        if (
            alias
            and alias not in merged.aliases
            and alias != merged.canonical_name
            and not blocked_bible_alias(
                alias,
                owner_name=merged.canonical_name,
                owner_role=merged.role,
                owner_function=merged.narrative_function,
                owner_aliases=merged.aliases,
            )
        ):
            merged.aliases.append(alias)
    bible.characters[keep_key] = merged
    del bible.characters[drop_key]


def _fold_character_row(state: ProjectState, drop: str, keep: str) -> None:
    if drop == keep:
        return
    if keep not in state.characters and drop in state.characters:
        asset = state.characters.pop(drop)
        state.characters[keep] = asset.model_copy(update={"name": keep})
        if drop not in state.characters[keep].aliases:
            state.characters[keep].aliases.append(drop)
        return
    if drop in state.characters and keep in state.characters:
        try:
            merge_character_alias(state, drop, keep)
        except KeyError:
            state.characters.pop(drop, None)
        return
    state.characters.pop(drop, None)


def collapse_duplicate_identities(state: ProjectState) -> bool:
    """Merge forked canons that are the same person (stem or letter role duplicates)."""
    bible = state.visual_bible
    if bible is None:
        return False
    mutated = False

    stem_groups: dict[str, list[str]] = {}
    for key, canon in bible.characters.items():
        stem = identity_stem(canon.canonical_name or key)
        if not stem:
            continue
        # Casefold the group key only. ``identity_stem`` stays case-sensitive
        # because it also strips stage suffixes and parenthetical role tags, where
        # case carries no meaning; but two canons that differ *only* by the case
        # of a Latin letter are the same person — the excerpt writes ``r·`` and
        # the bible wrote ``R`` — and grouping them separately left one body
        # paying for two portraits and a page plan naming a character no canon
        # described.
        stem_groups.setdefault(stem.casefold(), []).append(key)

    for stem, keys in stem_groups.items():
        if len(keys) < 2:
            continue
        keep = next(
            (
                key
                for key in keys
                if identity_stem(bible.characters[key].canonical_name or key) == stem
                and (bible.characters[key].canonical_name or key) == stem
            ),
            min(keys, key=lambda key: (len(key), key)),
        )
        for drop in keys:
            if drop == keep or drop not in bible.characters or keep not in bible.characters:
                continue
            keep_canon = bible.characters[keep]
            drop_canon = bible.characters[drop]
            if not identities_compatible(
                gender_a=keep_canon.gender,
                gender_b=drop_canon.gender,
                function_a=keep_canon.narrative_function,
                function_b=drop_canon.narrative_function,
                role_a=keep_canon.role,
                role_b=drop_canon.role,
            ):
                continue
            _merge_bible_canon(bible, keep, drop)
            _fold_character_row(state, drop, keep)
            mutated = True

    role_groups: dict[tuple[str, str], list[str]] = {}
    for key, canon in bible.characters.items():
        function = (canon.narrative_function or "").strip()
        gender = (canon.gender or "unknown").strip()
        if function not in {"letter_writer", "letter_reader"}:
            continue
        if gender in {"", "unknown"}:
            continue
        role_groups.setdefault((function, gender), []).append(key)

    for keys in role_groups.values():
        if len(keys) < 2:
            continue
        keep = max(keys, key=lambda key: (len(bible.characters[key].aliases), -len(key)))
        for drop in keys:
            if drop == keep or drop not in bible.characters or keep not in bible.characters:
                continue
            keep_canon = bible.characters[keep]
            drop_canon = bible.characters[drop]
            if not identities_compatible(
                gender_a=keep_canon.gender,
                gender_b=drop_canon.gender,
                function_a=keep_canon.narrative_function,
                function_b=drop_canon.narrative_function,
                role_a=keep_canon.role,
                role_b=drop_canon.role,
            ):
                continue
            _merge_bible_canon(bible, keep, drop)
            _fold_character_row(state, drop, keep)
            mutated = True

    for key, canon in bible.characters.items():
        repaired = infer_narrative_function(
            name=canon.canonical_name or key,
            role=canon.role,
            explicit=canon.narrative_function or "",
            aliases=canon.aliases,
        )
        if repaired == "letter_writer" and canon.narrative_function != "letter_writer":
            canon.narrative_function = "letter_writer"
            mutated = True
        elif (canon.canonical_name or key).strip().casefold() in (
            _ENGLISH_NARRATOR_WRITER_NAMES
        ) and (canon.narrative_function or "").strip() in {
            "",
            "extra",
            "child",
            "protagonist",
            "narrator",
        }:
            canon.narrative_function = "letter_writer"
            mutated = True
    narrator_keys = [
        key
        for key, canon in bible.characters.items()
        if singleton_narrator_identity(
            name=canon.canonical_name or key,
            role=canon.role,
            narrative_function=canon.narrative_function,
            aliases=canon.aliases,
        )
        and (canon.gender or "unknown") in {"female", "unknown", ""}
        and not classmate_identity(canon.canonical_name or key, canon.role)
        and (canon.canonical_name or key).strip() != "女孩"
    ]
    if len(narrator_keys) >= 2:
        keep = min(
            narrator_keys,
            key=lambda key: (
                is_placeholder_character_name(bible.characters[key].canonical_name or key),
                narrator_keep_rank(
                    bible.characters[key].canonical_name or key,
                    bible.characters[key].narrative_function,
                    len(bible.characters[key].aliases),
                ),
            ),
        )
        for drop in list(narrator_keys):
            if drop == keep or drop not in bible.characters or keep not in bible.characters:
                continue
            keep_canon = bible.characters[keep]
            drop_canon = bible.characters[drop]
            if genders_conflict(keep_canon.gender, drop_canon.gender):
                continue
            kept_role = keep_canon.role
            kept_function = keep_canon.narrative_function
            kept_face = keep_canon.face_lock
            _merge_bible_canon(bible, keep, drop)
            merged = bible.characters[keep]
            if kept_role:
                merged.role = kept_role
            if kept_function:
                merged.narrative_function = kept_function
            if kept_face:
                merged.face_lock = kept_face
            _fold_character_row(state, drop, keep)
            mutated = True

    return mutated


def _role_contains_any(role: str, markers: tuple[str, ...]) -> bool:
    lower = role.casefold()
    for marker in markers:
        if marker in role or marker.casefold() in lower:
            return True
    return False


def roles_incompatible(role_a: str, role_b: str) -> bool:
    """True when two role strings describe incompatible person identities."""
    a = strip_possessive_mentions(role_a or "").strip()
    b = strip_possessive_mentions(role_b or "").strip()
    if not a or not b:
        return False
    if a == b:
        return False

    def _pair(
        left: str,
        right: str,
        markers_a: tuple[str, ...],
        markers_b: tuple[str, ...],
    ) -> bool:
        return _role_contains_any(left, markers_a) and _role_contains_any(right, markers_b)

    incompatible_pairs = (
        (_MOTHER_ROLE_MARKERS, _DAUGHTER_ROLE_MARKERS),
        (_DAUGHTER_ROLE_MARKERS, _MOTHER_ROLE_MARKERS),
        (_COUNT_LOVER_ROLE_MARKERS, _NOVELIST_ROLE_MARKERS),
        (_NOVELIST_ROLE_MARKERS, _COUNT_LOVER_ROLE_MARKERS),
        (_SERVANT_ROLE_MARKERS, _MASTER_ROLE_MARKERS),
        (_MASTER_ROLE_MARKERS, _SERVANT_ROLE_MARKERS),
        (_CHILD_FUNCTION_MARKERS, _PARENT_FUNCTION_MARKERS),
        (_PARENT_FUNCTION_MARKERS, _CHILD_FUNCTION_MARKERS),
        (_CHILD_FUNCTION_MARKERS, _NOVELIST_ROLE_MARKERS),
        (_NOVELIST_ROLE_MARKERS, _CHILD_FUNCTION_MARKERS),
    )
    return any(_pair(a, b, ma, mb) for ma, mb in incompatible_pairs)


def normalize_face_lock(text: str) -> str:
    """Strip outfit-related words so ``face_lock`` stays facial-only."""
    stripped = re.sub(r",?\s*wearing[^,;]*", "", (text or "").strip(), flags=re.IGNORECASE)
    parts: list[str] = []
    for part in re.split(r"[,;]", stripped):
        chunk = part.strip()
        if not chunk or _OUTFIT_WORD_RE.search(chunk):
            continue
        parts.append(chunk)
    return ", ".join(parts).strip()


_HAIR_MARKER_RE = re.compile(
    r"(?i)\b(hair|bald|balding|curly|straight|braid|ponytail)\b|[发髻鬃]",
)


def _default_hair_lock() -> str:
    return "dark hair"


def _hair_lock_from_canon_face(canon_face: str) -> str | None:
    """Derive a short hair lock from the first ``canon_face`` clause when it mentions hair."""
    text = (canon_face or "").strip()
    if not text:
        return None
    first_clause = re.split(r"[,;]", text, maxsplit=1)[0].strip()
    if not first_clause or not _HAIR_MARKER_RE.search(first_clause):
        return None
    # Hair locks are brief identity tags, not full face prose.
    return first_clause[:80].strip()


DEFAULT_OUTFIT_LOCK = "clothing matching the story setting and era"

# Deterministic per-name outfit anchors (Fix 2). "each character wears the exact
# outfit declared below" needs a garment to declare; a vacuous lock gave the
# image model license to invent a new wardrobe on every page. The bucket index
# comes from a SHA-256 of the character name, so the same name always gets the
# same outfit within a project and across runs, and different names spread
# across the buckets.
_DETERMINISTIC_OUTFITS: tuple[str, ...] = (
    "a plain grey high-collar shirt with dark trousers",
    "a navy school jacket over a white shirt",
    "a brown cardigan over a cream shirt with grey trousers",
    "a slate-blue mandarin-collar tunic",
    "a grey pleated skirt with a white blouse",
    "a faded blue work shirt with dark trousers",
    "a dark green tunic with a light sash",
    "a mustard vest over a white shirt with brown trousers",
)

# Gender-split anchors. The mixed list above hashed 少年 onto a pleated skirt,
# so a male character whose source named no clothes was painted as a woman and
# then copied onto every other face on the page.
_MALE_OUTFITS: tuple[str, ...] = (
    "a plain grey high-collar shirt with dark trousers",
    "a navy jacket over a white shirt and dark trousers",
    "a brown cardigan over a cream shirt with grey trousers",
    "a slate-blue mandarin-collar tunic with dark trousers",
    "a faded blue work shirt with dark trousers",
    "a dark green tunic with matching trousers",
    "a mustard vest over a white shirt with brown trousers",
    "a charcoal shirt with dark trousers",
)
_FEMALE_OUTFITS: tuple[str, ...] = (
    "a cream blouse with a long charcoal skirt",
    "a navy jacket over a white blouse and a grey skirt",
    "a brown cardigan over a cream dress",
    "a slate-blue mandarin-collar blouse with a dark skirt",
    "a grey pleated skirt with a white blouse",
    "a faded blue blouse with a dark skirt",
    "a dark green tunic with a light sash",
    "a mustard vest over a white blouse and a brown skirt",
)
# Historical fallbacks stay period-shaped. A generic brown cardigan is not a
# 1910s lock for a novelist, a neighbour, a widow, or a dead child.
_HISTORICAL_MALE_OUTFITS: tuple[str, ...] = (
    "a dark wool overcoat over a white shirt and dark trousers",
    "a tailored wool suit with a waistcoat and dark trousers",
    "a charcoal high-collar shirt with dark wool trousers",
    "a navy wool jacket over a white shirt and dark trousers",
    "a brown work jacket with dark trousers",
    "a grey waistcoat over a white shirt and dark trousers",
    "a dark green wool tunic with matching trousers",
    "a black frock coat over a white shirt and dark trousers",
)
_HISTORICAL_FEMALE_OUTFITS: tuple[str, ...] = (
    "a high-necked cream blouse with a long charcoal skirt",
    "a navy wool jacket over a white blouse and a grey skirt",
    "a dark wool walking dress with a high collar",
    "a slate-blue blouse with a long dark skirt",
    "a grey wool skirt with a white high-collar blouse",
    "a faded blue blouse with a long dark skirt",
    "a dark green wool dress with a light sash",
    "a mustard waist over a white blouse and a brown skirt",
)
_CHILD_MALE_OUTFITS: tuple[str, ...] = (
    "a dark wool child's jacket with short trousers",
    "a navy child's sailor suit with a white collar",
    "a grey child's shirt with dark knee trousers",
    "a brown child's coat with dark shorts",
)
_CHILD_FEMALE_OUTFITS: tuple[str, ...] = (
    "a plain dark child's dress with a white collar",
    "a navy child's coat over a grey wool dress",
    "a cream child's blouse with a dark skirt",
    "a brown child's pinafore over a cream dress",
)
_TEEN_FEMALE_OUTFITS: tuple[str, ...] = (
    "a dark wool school dress with a white collar",
    "a navy girl's coat over a grey wool dress",
    "a cream girl's blouse with a dark pinafore",
    "a brown girl's pinafore over a cream period dress",
)
_WIDOW_OUTFITS: tuple[str, ...] = (
    "a long dark high-necked mourning gown",
    "a black wool dress with a high collar",
    "a charcoal mourning dress with a dark shawl",
    "a dark grey high-necked dress with a long skirt",
)
_SERVANT_MALE_OUTFITS: tuple[str, ...] = (
    "formal dark livery with a wing collar",
    "a black servant's jacket with dark trousers",
    "a grey butler's waistcoat over a white shirt",
    "a dark uniform coat with matching trousers",
)
_NOVELIST_MALE_OUTFITS: tuple[str, ...] = (
    "a dark wool overcoat over a white shirt and a dark cravat",
    "a tailored wool three-piece suit with a waistcoat",
    "a charcoal morning coat over a white shirt and dark trousers",
    "a navy wool jacket over a white shirt and a dark tie",
)

_VACUOUS_OUTFIT_RE = re.compile(
    r"(?i)\bno specific\b|\bnot specified\b|"
    r"\bno\s+(?:wardrobe|outfit|clothing)\s+detail\b|"
    r"\bkeep simple period-neutral clothing\b|"
    r"\bmatching the story setting and era\b|"
    r"\buntouched\b|\bno explicit(?:\s+source)? description\b|"
    r"\bsame as above\b|\bas above\b|\bsee above\b|\bditto\b|\bunspecified\b|"
    r"同上|如上"
)


def outfit_is_hair_description(outfit: str) -> bool:
    """True when an outfit lock is only a hair phrase, not clothing."""
    text = (outfit or "").strip()
    if not text or not _HAIR_MARKER_RE.search(text):
        return False
    return not re.search(
        r"(?i)\b(?:shirt|blouse|jacket|coat|dress|skirt|tunic|vest|cardigan|"
        r"trousers|pants|suit|gown|uniform|clothes|clothing|outfit|robe|"
        r"apron|shawl|cloak|waistcoat|necktie|tie)\b"
        r"|衣|裙|裤|衫|服|外套|西装",
        text,
    )


_GARMENT_OR_FABRIC_RE = re.compile(
    r"(?i)\b(?:shirt|blouse|jacket|coat|overcoat|cloak|cape|shawl|scarf|dress|skirt|"
    r"frock|gown|smock|tunic|vest|waistcoat|cardigan|sweater|jumper|trousers|pants|"
    r"breeches|suit|uniform|clothes|clothing|outfit|wardrobe|attire|garment|robe|"
    r"apron|livery|collar|cuff|sleeve|tie|necktie|cravat|ribbon|hat|cap|bonnet|veil|"
    r"hood|boots?|shoes?|slippers?|stockings?|gloves?|tweed|wool|linen|cotton|silk|"
    r"velvet|lace|plaid|flannel|denim|leather|fur|corduroy|kerchief|kimono|hanfu|"
    r"qipao|mourning)\b"
    r"|衣|裙|裤|衫|服|袍|外套|西装|大衣|礼服|马甲|围巾|披肩|面纱|帽|鞋|靴|领|袖|补钉|校服|罩裙|丧服"
)
_NON_GARMENT_ACTION_OR_SCENE_RE = re.compile(
    r"(?i)\b(?:stepping|walking|running|leaping|jumping|standing|sitting|leaning|"
    r"looking|gazing|turning|opening|closing|entering|leaving|arriving|stopping|"
    r"moving|rushing|dashing|driving|riding|motion|movement|moment|gesture|posture|"
    r"expression|demeanor|temperament|aura|car|automobile|carriage|doorway|threshold|"
    r"gate|curb|street|stairs|staircase|corridor|hallway|room|window|desk|table)\b"
    r"|步出|迈出|走出|奔跑|动作|姿态|神情|瞬间|汽车|门口|街道"
)


def outfit_is_non_garment_text(outfit: str) -> bool:
    """True when an outfit lock describes an action, motion, or scene with no garment."""
    text = (outfit or "").strip()
    if not text:
        return False
    if _GARMENT_OR_FABRIC_RE.search(text):
        return False
    return bool(_NON_GARMENT_ACTION_OR_SCENE_RE.search(text))


def _outfit_is_held_prop(outfit: str) -> bool:
    """True when an outfit lock describes something in the hands, not worn.

    The reconcile model writes the one grounded source quote into outfit_lock.
    For a boy whose only quote is "抱着一把旧吉他", that stores the guitar as
    his clothes. A garment word in the same clause ("red scarf") is clothing
    and stays.
    """
    text = (outfit or "").strip()
    if not text:
        return False
    if not re.search(
        r"(?i)(吉他|guitars?|acoustic|抱着|手持|holding|holds?|"
        r"carr(?:y|ies|ying)|strumming|plucking|乐器|instrument)",
        text,
    ):
        return False
    return not re.search(
        r"(?i)(shirt|blouse|jacket|coat|dress|skirt|tunic|vest|cardigan|"
        r"trousers|scarf|sash|robe|gown|hanfu|kimono|衫|裙|袍|衣|裤|围巾)",
        text,
    )


_WRONG_CULTURE_OUTFIT = re.compile(
    r"(?i)\b(?:frog[- ]buttons?|pankou|qipao|cheongsam|hanfu|mandarin[- ]collar|"
    r"changshan|tangzhuang)\b|盘扣|旗袍|汉服|中山装"
)
_EUROPEAN_ERA_RE = re.compile(
    r"(?i)\b(?:europe(?:an)?|vienna|london|paris|western|austro-hungarian|"
    r"central european)\b"
)
_EAST_ASIAN_BAN_RE = re.compile(r"(?i)chinese|east[-\s]?asian|mandarin|qipao|hanfu|cheongsam")


def outfit_violates_era(
    outfit: str,
    *,
    era: str = "",
    style_guide: str = "",
    forbidden: list[str] | None = None,
) -> bool:
    """True when an outfit lock breaks the book's era or forbidden wardrobe."""
    text = (outfit or "").strip()
    if not text:
        return False
    bans = [item for item in (forbidden or []) if isinstance(item, str) and item.strip()]
    blob = f"{era} {style_guide} {' '.join(bans)}"
    european = bool(_EUROPEAN_ERA_RE.search(blob))
    bans_east_asian = european or any(_EAST_ASIAN_BAN_RE.search(item) for item in bans)
    if bans_east_asian and _WRONG_CULTURE_OUTFIT.search(text):
        return True
    # Tailored sport coat / outing jacket / suit jacket is period tailoring.
    # Strip those phrases before the sport-paraphrase check so they are not
    # treated as modern athleisure. ``运动服`` still violates and is rewritten.
    paraphrase_blob = _PERIOD_TAILORED_JACKET_RE.sub(" ", text)
    if classify_era(era, style_guide) == "historical" and (
        outfit_has_modern_tokens(text)
        or outfit_has_vague_historical_tokens(text)
        or _SPORT_PARAPHRASE_RE.search(paraphrase_blob)
    ):
        return True
    lowered = text.casefold()
    for item in bans:
        token = item.casefold()
        if "sportswear" in token or "athleisure" in token:
            if outfit_has_modern_tokens(text) or re.search(
                r"(?i)\b(?:sneaker|hoodie|tracksuit|sports suit)\b", text
            ):
                return True
        if "post-1920" in token and outfit_has_modern_tokens(text):
            return True
        if "tank top" in token and "tank top" in lowered:
            return True
    return False


def _fallback_wardrobe(
    gender: str = "",
    *,
    era: str = "",
    style_guide: str = "",
    role: str = "",
    narrative_function: str = "",
    name: str = "",
    stage: str = "",
) -> tuple[str, ...]:
    """Pick a wardrobe that matches gender, era, and the character's own role."""
    function = (narrative_function or "").strip() or infer_narrative_function(name=name, role=role)
    blob = strip_possessive_mentions(f"{name} {role} {stage}")
    historical = classify_era(era, style_guide) == "historical"
    child = function == "child" or _blob_has_marker(blob, _CHILD_FUNCTION_MARKERS)
    teen = (stage or "").strip() == "teen" or bool(re.search(r"(?i)\bteen\b|十三岁|少女", blob))
    parent = function == "parent" or _blob_has_marker(blob, ("寡妇", "widow", "母亲", "mother"))
    servant = function == "servant" or _blob_has_marker(blob, _SERVANT_FUNCTION_MARKERS)
    novelist = function in {"protagonist", "letter_reader"} or _is_literary_identity(name, role)
    if child or teen:
        if gender == "female":
            return _TEEN_FEMALE_OUTFITS if teen and not child else _CHILD_FEMALE_OUTFITS
        return _CHILD_MALE_OUTFITS
    if parent and gender != "male":
        return _WIDOW_OUTFITS
    if servant and gender != "female":
        return _SERVANT_MALE_OUTFITS
    if novelist and gender != "female":
        return _NOVELIST_MALE_OUTFITS
    if gender == "female":
        if (stage or "").strip() in {"child", "teen"}:
            teen_stage = (stage or "").strip() == "teen"
            return _TEEN_FEMALE_OUTFITS if teen_stage else _CHILD_FEMALE_OUTFITS
        return _HISTORICAL_FEMALE_OUTFITS if historical else _FEMALE_OUTFITS
    # Unknown gender must not fall through to a skirt, dress, or blouse.
    return _HISTORICAL_MALE_OUTFITS if historical else _MALE_OUTFITS


def generic_fallback_outfits() -> frozenset[str]:
    """Every deterministic fallback string, including era- and role-specific ones."""
    groups = (
        _DETERMINISTIC_OUTFITS,
        _MALE_OUTFITS,
        _FEMALE_OUTFITS,
        _HISTORICAL_MALE_OUTFITS,
        _HISTORICAL_FEMALE_OUTFITS,
        _CHILD_MALE_OUTFITS,
        _CHILD_FEMALE_OUTFITS,
        _TEEN_FEMALE_OUTFITS,
        _WIDOW_OUTFITS,
        _SERVANT_MALE_OUTFITS,
        _NOVELIST_MALE_OUTFITS,
    )
    return frozenset(item for group in groups for item in group)


def is_generic_fallback_outfit(outfit: str) -> bool:
    """True when ``outfit`` is one of the deterministic wardrobe anchors."""
    return (outfit or "").strip() in generic_fallback_outfits()


def _legal_wardrobe(
    wardrobe: tuple[str, ...],
    *,
    era: str = "",
    style_guide: str = "",
    forbidden: list[str] | None = None,
) -> tuple[str, ...]:
    legal = tuple(
        item
        for item in wardrobe
        if not outfit_violates_era(item, era=era, style_guide=style_guide, forbidden=forbidden)
    )
    return legal or wardrobe


def deterministic_outfit_lock(
    name: str,
    gender: str = "",
    *,
    era: str = "",
    style_guide: str = "",
    forbidden: list[str] | None = None,
    role: str = "",
    narrative_function: str = "",
    used: Iterable[str] | None = None,
    stage: str = "",
) -> str:
    """A concrete, stable outfit anchor derived from the character name.

    A known gender picks from that gender's wardrobe, so a missing source
    description cannot dress a man in a skirt or a woman in his jacket.
    Role and era pick a matching wardrobe, and ``used`` keeps two people in
    the same bible from sharing one fallback. When the era forbids a garment,
    the hash skips that entry.
    """
    digest = hashlib.sha256((name or "").encode("utf-8")).digest()
    wardrobe = _fallback_wardrobe(
        gender,
        era=era,
        style_guide=style_guide,
        role=role,
        narrative_function=narrative_function,
        name=name,
        stage=stage,
    )
    choices = _legal_wardrobe(wardrobe, era=era, style_guide=style_guide, forbidden=forbidden)
    taken = {item.strip() for item in (used or ()) if isinstance(item, str) and item.strip()}
    start = int.from_bytes(digest[:4], "big") % len(choices)
    for offset in range(len(choices)):
        candidate = choices[(start + offset) % len(choices)]
        if candidate not in taken:
            return candidate
    return choices[start]


def _default_outfit_lock(*, era: str = "", style_guide: str = "") -> str:
    return default_outfit_for_era(era, style_guide)


def ensure_stage_locks(
    stage: CharacterStage,
    *,
    canon_face: str,
    canonical_name: str = "",
    era: str = "",
    style_guide: str = "",
    gender: str = "",
) -> CharacterStage:
    """Fill empty stage locks and repair illegal ``portrait_key`` values."""
    canon_face = strip_stale_age_prefix(canon_face)
    age_look = (stage.age_look or "").strip() or default_age_look_for_stage(stage.stage)
    if canon_face:
        prefix = gender_prefix(gender or "unknown", age_look)
        if prefix and not canon_face.casefold().startswith(prefix.casefold()):
            canon_face = f"{prefix}, {canon_face}"
    hair_lock = (stage.hair_lock or "").strip()
    if not hair_lock:
        # Prefer a short hair hint from the canon face's first clause before generic default.
        hair_lock = _hair_lock_from_canon_face(canon_face) or _default_hair_lock()
    outfit_lock = repair_outfit_lock(
        (stage.outfit_lock or "").strip(),
        era=era,
        style_guide=style_guide,
        canonical_name=canonical_name or stage.portrait_key,
        gender=gender,
    )
    portrait_key = (stage.portrait_key or "").strip()
    if canonical_name and (not portrait_key or is_illegal_character_name(portrait_key)):
        portrait_key = f"{canonical_name}@{stage.stage}"
    return CharacterStage(
        stage=stage.stage,
        appearance=stage.appearance,
        outfit_lock=outfit_lock,
        hair_lock=hair_lock,
        age_look=age_look,
        portrait_key=portrait_key,
    )


def ensure_canon_locks(
    canon: CharacterCanon,
    *,
    era: str = "",
    style_guide: str = "",
) -> CharacterCanon:
    """Normalize face/gender locks and ensure every stage has hair/outfit/portrait locks."""
    gender = infer_gender(
        name=canon.canonical_name,
        role=canon.role,
        face_lock=canon.face_lock,
        aliases=canon.aliases,
        explicit=canon.gender or "unknown",
    )
    face_lock = apply_gender_to_face_lock(canon.face_lock, gender)
    function = infer_narrative_function(
        name=canon.canonical_name,
        role=canon.role,
        explicit=canon.narrative_function or "",
        aliases=canon.aliases,
    )
    stages = [
        ensure_stage_locks(
            stage,
            canon_face=face_lock,
            canonical_name=canon.canonical_name,
            era=era,
            style_guide=style_guide,
            gender=gender,
        )
        for stage in canon.stages
    ]
    return canon.model_copy(
        update={
            "face_lock": face_lock,
            "gender": gender,
            "narrative_function": function,
            "stages": stages,
        }
    )


def _canonical_for_character(state: ProjectState, name: str) -> str:
    """Resolve a character or alias string to its bible canonical name."""
    if not name:
        return name
    bible = state.visual_bible
    if bible is None:
        return name
    canon = bible.characters.get(name)
    if canon is not None:
        return canon.canonical_name or name
    return _build_alias_to_canonical_map(bible).get(name, name)


def _alias_loses_conflict(owner_role: str, other_role: str) -> bool:
    """True when ``owner_role`` should drop a contested alias to ``other_role``."""
    if not roles_incompatible(other_role, owner_role):
        return False
    loser_winner_pairs = (
        (_MOTHER_ROLE_MARKERS, _DAUGHTER_ROLE_MARKERS),
        (_COUNT_LOVER_ROLE_MARKERS, _NOVELIST_ROLE_MARKERS),
        (_SERVANT_ROLE_MARKERS, _MASTER_ROLE_MARKERS),
    )
    return any(
        _role_contains_any(owner_role, loser_markers)
        and _role_contains_any(other_role, winner_markers)
        for loser_markers, winner_markers in loser_winner_pairs
    )


def _canons_claiming_alias(
    bible: VisualBible,
    alias: str,
    alias_snapshot: dict[str, list[str]] | None = None,
) -> list[str]:
    """Return canonical names whose bible entry key, name, or alias list claims ``alias``."""
    claimed: list[str] = []
    for key, canon in bible.characters.items():
        canonical = canon.canonical_name or key
        aliases = alias_snapshot.get(key, canon.aliases) if alias_snapshot else canon.aliases
        if alias == key or alias == canonical or alias in aliases:
            if canonical not in claimed:
                claimed.append(canonical)
    return claimed


def _drop_incompatible_aliases(
    aliases: list[str],
    owner_role: str,
    state: ProjectState,
    owner_canonical: str = "",
    alias_snapshot: dict[str, list[str]] | None = None,
) -> list[str]:
    """Keep only aliases that are legal names and role-compatible with ``owner_role``."""
    owner_key = (owner_canonical or "").strip()
    owner_resolved = _canonical_for_character(state, owner_key) if owner_key else ""
    bible = state.visual_bible
    kept: list[str] = []
    for alias in aliases:
        if is_illegal_character_name(alias):
            continue
        if blocked_bible_alias(
            alias,
            owner_name=owner_key or owner_resolved,
            owner_role=owner_role,
        ):
            continue
        other_asset = state.characters.get(alias)
        owner_gender = _gender_for_character(state, owner_key) if owner_key else "unknown"
        owner_function = _narrative_function_for_character(state, owner_key) if owner_key else ""
        if (
            other_asset is not None
            and alias != owner_key
            and alias != owner_resolved
            and not identities_compatible(
                gender_a=owner_gender,
                gender_b=_gender_for_character(state, alias),
                function_a=owner_function,
                function_b=_narrative_function_for_character(state, alias),
                role_a=owner_role,
                role_b=other_asset.role or "",
            )
        ):
            continue
        if bible is not None:
            other_claimants = [
                canon
                for canon in _canons_claiming_alias(bible, alias, alias_snapshot)
                if canon != owner_resolved
            ]
            incompatible_others = [
                other
                for other in other_claimants
                if not identities_compatible(
                    gender_a=owner_gender,
                    gender_b=_gender_for_character(state, other),
                    function_a=owner_function,
                    function_b=_narrative_function_for_character(state, other),
                    role_a=owner_role,
                    role_b=_role_for_character(state, other),
                )
            ]
            if incompatible_others:
                continue
        kept.append(alias)
    return kept


def sanitize_visual_bible_state(state: ProjectState) -> bool:
    """Clean polluted bible/character state and bump to bible_v3. Returns True if mutated."""
    bible = state.visual_bible
    if bible is None:
        return False

    mutated = False

    non_people = {name for name, asset in state.characters.items() if is_non_character_asset(asset)}
    for key, canon in list(bible.characters.items()):
        if any(
            marker in f"{canon.face_lock or ''} {canon.role or ''}".casefold()
            for marker in NON_CHARACTER_MARKERS
        ):
            non_people.add(key)
            non_people.update(canon.aliases or [])
    for name in non_people:
        if state.characters.pop(name, None) is not None:
            mutated = True
        if bible.characters.pop(name, None) is not None:
            mutated = True
        state.generated.portraits.pop(name, None)
        state.needs_review = [item for item in state.needs_review if name not in str(item)]
    for canon in bible.characters.values():
        kept_aliases = [alias for alias in canon.aliases if alias not in non_people]
        if kept_aliases != canon.aliases:
            canon.aliases = kept_aliases
            mutated = True
    for pageset in state.page_cache.values():
        for plan in pageset.pages:
            refs = [name for name in plan.reference_characters if name not in non_people]
            if refs != plan.reference_characters:
                plan.reference_characters = refs
                mutated = True
            for panel in plan.panels:
                cast = [name for name in panel.characters if name not in non_people]
                if cast != panel.characters:
                    panel.characters = cast
                    mutated = True
    for beats in state.beat_cache.values():
        for beat in getattr(beats, "beats", []):
            cast = [name for name in getattr(beat, "characters", []) if name not in non_people]
            if cast != getattr(beat, "characters", []):
                beat.characters = cast
                mutated = True

    illegal_character_keys = [
        name for name in list(state.characters) if is_illegal_character_name(name)
    ]
    for name in illegal_character_keys:
        del state.characters[name]
        mutated = True

    for name, asset in state.characters.items():
        cleaned = _drop_incompatible_aliases(
            asset.aliases, asset.role or "", state, owner_canonical=name
        )
        if cleaned != asset.aliases:
            asset.aliases = cleaned
            mutated = True

    illegal_canon_keys = [key for key in list(bible.characters) if is_illegal_character_name(key)]
    for key in illegal_canon_keys:
        del bible.characters[key]
        mutated = True

    inferred_era = infer_era_text(bible.era, bible.style_guide)
    if inferred_era != (bible.era or "").strip():
        bible.era = inferred_era
        mutated = True

    canon_alias_snapshot = {key: list(canon.aliases) for key, canon in bible.characters.items()}

    for key, canon in list(bible.characters.items()):
        owner_role = canon.role or _role_for_character(state, key)
        cleaned_aliases = _drop_incompatible_aliases(
            canon.aliases,
            owner_role,
            state,
            owner_canonical=key,
            alias_snapshot=canon_alias_snapshot,
        )
        fixed = ensure_canon_locks(
            canon.model_copy(update={"aliases": cleaned_aliases, "role": owner_role or canon.role}),
            era=bible.era,
            style_guide=bible.style_guide,
        )
        if fixed.gender == "unknown":
            suggestion = suggestion_from_alias(
                fixed.canonical_name or key,
                "gender:unknown",
                "gender could not be inferred; set male/female explicitly",
            )
            _append_needs_review(state, suggestion)
        if cleaned_aliases != canon.aliases or fixed.model_dump() != canon.model_dump():
            mutated = True
        bible.characters[key] = fixed

    if bible.version != "bible_v3":
        bible.version = "bible_v3"
        mutated = True

    if collapse_duplicate_identities(state):
        mutated = True
        bible = state.visual_bible
        if bible is None:
            return mutated

    old_hash = bible.content_hash
    state.visual_bible = refresh_bible_hash(bible)
    if state.visual_bible.content_hash != old_hash:
        mutated = True

    return mutated


def parse_stage_ref(name: str) -> tuple[str, str]:
    """Split ``Name@stage`` into base name and stage (default ``default``)."""
    text = (name or "").strip()
    if "@" in text:
        base, stage = text.split("@", 1)
        base = base.strip()
        stage = stage.strip() or "default"
        return base, stage
    return text, "default"


def _bible_hash_payload(bible: VisualBible) -> dict:
    characters: dict[str, dict] = {}
    for name, canon in sorted(bible.characters.items()):
        stages = [
            {
                "stage": stage.stage,
                "outfit_lock": stage.outfit_lock,
                "hair_lock": stage.hair_lock,
                "age_look": stage.age_look,
            }
            for stage in canon.stages
        ]
        characters[name] = {
            "face_lock": canon.face_lock,
            "palette_notes": canon.palette_notes,
            "gender": canon.gender,
            "narrative_function": canon.narrative_function,
            "stages": stages,
            "appearance_evidence": [
                {"field": e.field, "quote": e.quote} for e in (canon.appearance_evidence or [])
            ],
        }
    return {
        "style_guide": bible.style_guide,
        "era": bible.era,
        "era_forbidden_wardrobe": list(bible.era_forbidden_wardrobe or []),
        "color": bible.color.model_dump(),
        "characters": characters,
    }


def compute_bible_hash(bible: VisualBible) -> str:
    """SHA-256 digest of style, color, and character locks (ignores content_hash)."""
    payload = json.dumps(_bible_hash_payload(bible), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def refresh_bible_hash(bible: VisualBible) -> VisualBible:
    """Return a copy of ``bible`` with ``content_hash`` set from current locks."""
    return bible.model_copy(update={"content_hash": compute_bible_hash(bible)})


def _ensure_canon_alias(bible: VisualBible, canonical: str, alias: str) -> None:
    if bible is None:
        return
    canon = bible.characters.get(canonical)
    if canon is None:
        return
    if alias not in canon.aliases and alias != canonical:
        if blocked_bible_alias(
            alias,
            owner_name=canon.canonical_name or canonical,
            owner_role=canon.role,
            owner_function=canon.narrative_function,
            owner_aliases=canon.aliases,
        ):
            return
        canon.aliases.append(alias)


def _apply_color_patches(color: ColorBible, patches: list[ColorSwatch]) -> None:
    """Append or update palette swatches by name."""
    if not patches:
        return
    by_name = {s.name: i for i, s in enumerate(color.palette) if s.name}
    for patch in patches:
        if patch.name and patch.name in by_name:
            color.palette[by_name[patch.name]] = patch
        else:
            color.palette.append(patch)
            if patch.name:
                by_name[patch.name] = len(color.palette) - 1


def _same_face_descriptor(a: str, b: str) -> bool:
    """Return True when two face_lock strings normalize to the same value."""
    return (a or "").strip().lower() == (b or "").strip().lower()


def _upsert_canon(existing: CharacterCanon, incoming: CharacterCanon) -> CharacterCanon:
    """Merge incoming canon fields into an existing canonical character.

    ``face_lock`` is treated as a read-once field: once it has been set on the
    canonical character, subsequent reconciles may not overwrite it unless the
    incoming value normalizes to the same descriptor. This prevents reconcile
    drift from silently mutating a character's locked face.
    """
    updates: dict = {}
    incoming_face = (incoming.face_lock or "").strip()
    existing_face = (existing.face_lock or "").strip()
    if incoming_face:
        if not existing_face or _same_face_descriptor(existing_face, incoming_face):
            updates["face_lock"] = incoming.face_lock
        # else: incoming tried to mutate a locked face — keep original.
    if incoming.palette_notes:
        updates["palette_notes"] = incoming.palette_notes
    if incoming.role:
        updates["role"] = incoming.role
    if incoming.gender and incoming.gender != "unknown":
        if not genders_conflict(existing.gender, incoming.gender):
            updates["gender"] = incoming.gender
    if incoming.narrative_function:
        if not narrative_functions_incompatible(
            existing.narrative_function, incoming.narrative_function
        ) and not life_stages_conflict(
            name_a=existing.canonical_name,
            name_b=incoming.canonical_name,
            role_a=existing.role,
            role_b=incoming.role,
            function_a=existing.narrative_function,
            function_b=incoming.narrative_function,
            face_a=existing.face_lock,
            face_b=incoming.face_lock,
        ):
            updates["narrative_function"] = incoming.narrative_function
    merged = existing.model_copy(update=updates) if updates else existing.model_copy(deep=True)

    for alias in incoming.aliases:
        if alias not in merged.aliases and alias != merged.canonical_name:
            if blocked_bible_alias(
                alias,
                owner_name=merged.canonical_name,
                owner_role=merged.role,
                owner_function=merged.narrative_function,
                owner_aliases=merged.aliases,
            ):
                continue
            if identities_compatible(
                gender_a=merged.gender,
                gender_b=infer_gender(name=alias),
                function_a=merged.narrative_function,
                function_b=infer_narrative_function(name=alias),
                role_a=merged.role,
                name_a=merged.canonical_name,
                name_b=alias,
                face_a=merged.face_lock,
            ):
                merged.aliases.append(alias)

    # Merge source-fidelity evidence: keep existing groundings, append new ones.
    existing_quotes = {(e.field, e.quote) for e in (merged.appearance_evidence or [])}
    for e in incoming.appearance_evidence or []:
        if (e.field, e.quote) not in existing_quotes:
            merged.appearance_evidence.append(e)

    stage_index = {s.stage: i for i, s in enumerate(merged.stages)}
    for stage in incoming.stages:
        if stage.stage in stage_index:
            idx = stage_index[stage.stage]
            old = merged.stages[idx]
            merged.stages[idx] = CharacterStage(
                stage=stage.stage,
                outfit_lock=stage.outfit_lock or old.outfit_lock,
                hair_lock=stage.hair_lock or old.hair_lock,
                age_look=stage.age_look or old.age_look,
                portrait_key=stage.portrait_key or old.portrait_key,
            )
        else:
            merged.stages.append(stage)
    return merged


def _adopt_existing_spelling(out: ProjectState, canonical: str) -> str:
    """Return the spelling already in use for ``canonical``, or ``canonical``.

    The reconcile call answers with its own spelling of a name — measured on a
    real run, ``著名小说家R`` for an extraction that wrote ``著名小说家r``. Storing
    the answer verbatim leaves the bible describing a name no character row and no
    panel carries: the canon's L1 never reaches the row the pages name, and the
    stage rows hang off a spelling nothing references.

    The row already on disk wins. It is the one with the portrait and the panel
    references, and a case difference is not a different person. Real differences
    are left alone — the alias machinery, not this function, is what may merge
    those.
    """
    row = _casefold_row_key(out, canonical)
    if row != canonical:
        return row
    # No character row yet (a first reconcile): the god's-eye table is the bible
    # itself, so an existing canon under the other spelling keeps its name.
    bible = out.visual_bible
    if bible is not None and canonical not in bible.characters:
        folded = canonical.casefold()
        matches = [key for key in bible.characters if key.casefold() == folded]
        if len(matches) == 1:
            return matches[0]
    return canonical


def _install_reconcile_bible(
    out: ProjectState,
    result: VisualBibleReconcileResult,
) -> None:
    """Create or update visual bible from reconcile style, color, and canons."""
    canons = [(c, _adopt_existing_spelling(out, c.canonical_name)) for c in result.canons]
    if out.visual_bible is None:
        out.visual_bible = VisualBible(
            version="bible_v1",
            style_guide=result.style_guide or "",
            era=result.era or "",
            era_forbidden_wardrobe=list(result.era_forbidden_wardrobe or []),
            color=result.color or ColorBible(palette=[], lighting="", forbidden=[]),
            characters={name: canon for canon, name in canons},
            sheet_ref_local=None,
            content_hash="",
        )
        _backfill_canon_evidence(out)
        return

    bible = out.visual_bible
    for canon, name in canons:
        existing = bible.characters.get(name)
        if existing is None:
            bible.characters[name] = canon.model_copy(update={"canonical_name": name})
        else:
            merged = _upsert_canon(existing, canon)
            bible.characters[name] = merged.model_copy(update={"canonical_name": name})

    if not bible.style_guide and result.style_guide:
        bible.style_guide = result.style_guide
    if not bible.era and result.era:
        bible.era = result.era
    if result.era_forbidden_wardrobe and not bible.era_forbidden_wardrobe:
        bible.era_forbidden_wardrobe = list(result.era_forbidden_wardrobe)

    if result.color_patches:
        _apply_color_patches(bible.color, result.color_patches)

    _backfill_canon_evidence(out)


def _backfill_canon_evidence(out: ProjectState) -> None:
    """Copy verbatim source-fidelity evidence from extraction assets onto canons.

    The bible canon does not re-extract quotes itself, so without this the
    reconcile step would silently drop the character's grounding and render
    prompts with no evidence. Matches by canonical name first, then by alias.
    Existing canon evidence is never overwritten.
    """
    bible = out.visual_bible
    if bible is None:
        return
    for canon in bible.characters.values():
        if canon.appearance_evidence:
            continue
        asset = out.characters.get(canon.canonical_name)
        if asset is None:
            for alias in canon.aliases:
                if alias in out.characters:
                    asset = out.characters[alias]
                    break
        if asset is None:
            continue
        quotes = asset.appearance.appearance_evidence or []
        if quotes:
            canon.appearance_evidence = list(quotes)


def _ensure_canonical_character(
    out: ProjectState,
    canonical: str,
    result: VisualBibleReconcileResult,
) -> None:
    """Ensure ``canonical`` exists in ``state.characters`` before alias merge."""
    if canonical in out.characters:
        return
    canon = None
    if out.visual_bible is not None:
        canon = out.visual_bible.characters.get(canonical)
    if canon is None:
        for row in result.canons:
            if row.canonical_name == canonical:
                canon = row
                break
    if canon is not None:
        l1 = l1_from_canon(canon)
        out.characters[canonical] = CharacterAsset(
            name=canonical,
            role=canon.role or "",
            l1_prompt=l1,
            portrait_prompt=l1,
        )
        return
    for merge in result.merges:
        if merge.canonical == canonical and merge.alias in out.characters:
            asset = out.characters[merge.alias]
            out.characters[canonical] = asset.model_copy(update={"name": canonical})
            return


def _append_needs_review(out: ProjectState, suggestion) -> None:
    offer_alias_suggestion(out, suggestion)


def _role_for_character(out: ProjectState, name: str) -> str:
    asset = out.characters.get(name)
    if asset is not None and (asset.role or "").strip():
        return asset.role.strip()
    if out.visual_bible is not None:
        canon = out.visual_bible.characters.get(name)
        if canon is not None and (canon.role or "").strip():
            return canon.role.strip()
        canonical = _build_alias_to_canonical_map(out.visual_bible).get(name)
        if canonical and canonical != name:
            return _role_for_character(out, canonical)
    return ""


def _gender_for_character(out: ProjectState, name: str) -> str:
    if out.visual_bible is not None:
        canon = out.visual_bible.characters.get(name)
        if canon is None:
            canonical = _build_alias_to_canonical_map(out.visual_bible).get(name)
            if canonical:
                canon = out.visual_bible.characters.get(canonical)
        if canon is not None and (canon.gender or "unknown") != "unknown":
            return canon.gender
    return "unknown"


def _narrative_function_for_character(out: ProjectState, name: str) -> str:
    if out.visual_bible is not None:
        canon = out.visual_bible.characters.get(name)
        if canon is None:
            canonical = _build_alias_to_canonical_map(out.visual_bible).get(name)
            if canonical:
                canon = out.visual_bible.characters.get(canonical)
        if canon is not None and (canon.narrative_function or "").strip():
            return canon.narrative_function.strip()
    return ""


def apply_reconcile(
    state: ProjectState,
    result: VisualBibleReconcileResult,
) -> ProjectState:
    """Apply reconcile merges, stage links, and low-confidence review rows."""
    out = state.model_copy(deep=True)

    _install_reconcile_bible(out, result)

    for merge in result.merges:
        if kinship_possessive_pair(merge.alias, merge.canonical):
            continue
        if merge.confidence == "high":
            role_alias = _role_for_character(out, merge.alias)
            role_canon = _role_for_character(out, merge.canonical)
            gender_alias = _gender_for_character(out, merge.alias)
            gender_canon = _gender_for_character(out, merge.canonical)
            fn_alias = _narrative_function_for_character(out, merge.alias)
            fn_canon = _narrative_function_for_character(out, merge.canonical)
            if not identities_compatible(
                gender_a=gender_alias,
                gender_b=gender_canon,
                function_a=fn_alias,
                function_b=fn_canon,
                role_a=role_alias,
                role_b=role_canon,
            ):
                suggestion = suggestion_from_alias(merge.alias, merge.canonical, merge.reason)
                _append_needs_review(out, suggestion)
                continue
            _ensure_canonical_character(out, merge.canonical, result)
            try:
                merge_character_alias(out, merge.alias, merge.canonical)
            except KeyError as exc:
                logger.warning(
                    "visual bible merge skipped (%s → %s): %s",
                    merge.alias,
                    merge.canonical,
                    exc,
                )
            if out.visual_bible is not None:
                _ensure_canon_alias(out.visual_bible, merge.canonical, merge.alias)
        else:
            suggestion = suggestion_from_alias(merge.alias, merge.canonical, merge.reason)
            _append_needs_review(out, suggestion)

    if out.visual_bible is not None:
        for link in result.stages:
            canon = out.visual_bible.characters.get(link.of_canonical)
            if canon is None:
                continue
            _ensure_canon_alias(out.visual_bible, link.of_canonical, link.name)
            existing = {s.stage for s in canon.stages}
            if link.stage not in existing:
                canon.stages.append(
                    CharacterStage(
                        stage=link.stage,
                        outfit_lock="",
                        hair_lock="",
                        portrait_key=f"{link.of_canonical}@{link.stage}",
                    )
                )

    return out


def alias_to_canonical_map(bible: VisualBible) -> dict[str, str]:
    """Public alias of ``_build_alias_to_canonical_map`` for pipeline callers."""
    return _build_alias_to_canonical_map(bible)


def _build_alias_to_canonical_map(bible: VisualBible) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for key, canon in bible.characters.items():
        canonical = canon.canonical_name or key
        for alias in canon.aliases:
            if alias and alias != canonical:
                mapping[alias] = canonical
    return mapping


def rewrite_pageset_from_bible(pageset: ComicPagePlanSet, bible: VisualBible) -> ComicPagePlanSet:
    """Rewrite panel/reference names in ``pageset`` using bible alias map."""
    mapping = _build_alias_to_canonical_map(bible)
    if not mapping:
        return pageset
    return pageset.model_copy(
        update={
            "pages": [rewrite_page_plan_names(plan, mapping) for plan in pageset.pages],
        }
    )


def ensure_stage_portrait_assets(state: ProjectState) -> None:
    """Ensure each stage ``portrait_key`` has a ``CharacterAsset`` for rendering."""
    bible = state.visual_bible
    if bible is None:
        return
    for key, canon in bible.characters.items():
        canonical = canon.canonical_name or key
        base_row = _casefold_row_key(state, canonical)
        base_asset = state.characters.get(base_row)
        for stage in canon.stages:
            portrait_key = (stage.portrait_key or "").strip()
            if not portrait_key or portrait_key == canonical:
                continue
            # The stage row must hang off the row the plan already names. A canon
            # spelled ``R`` beside an extracted ``r`` used to mint ``R@adult`` —
            # a second row, and a second portrait, of the face ``r@adult`` covers.
            # Rebuilding the key from the resolved base row keeps the suffix the
            # canon asked for while adopting the spelling in use.
            _base, stage_name = parse_stage_ref(portrait_key)
            if stage_name != "default" and base_row != canonical:
                portrait_key = f"{base_row}@{stage_name}"
            portrait_key = _casefold_row_key(state, portrait_key)
            if portrait_key in state.characters:
                continue
            l1 = l1_from_canon(canon, stage.stage)
            if base_asset is not None and not l1:
                state.characters[portrait_key] = base_asset.model_copy(
                    update={"name": portrait_key}
                )
            else:
                state.characters[portrait_key] = CharacterAsset(
                    name=portrait_key,
                    role=canon.role or (base_asset.role if base_asset else ""),
                    l1_prompt=l1,
                    portrait_prompt=l1,
                )


def bible_entries_for_page(
    bible: VisualBible | None, names: list[str]
) -> dict[str, CharacterCanon]:
    """Canons for the names on one page, not the rest of the book.

    An alias merge of someone who does not appear here must not change this
    page's inputs (§5). Global style and color stay on the bible object; they
    are not character entries.
    """
    if bible is None:
        return {}
    found: dict[str, CharacterCanon] = {}
    for name in names:
        base = resolve_canonical_name(name, bible)
        canon = bible.characters.get(base)
        if canon is not None:
            found[base] = canon
    return found


def page_scoped_bible(bible: VisualBible | None, names: list[str]) -> VisualBible | None:
    """A copy of ``bible`` whose character table is only ``names``."""
    if bible is None:
        return None
    return bible.model_copy(update={"characters": bible_entries_for_page(bible, names)})


def resolve_canonical_name(name: str, bible: VisualBible | None) -> str:
    """Resolve ``name`` to canonical bible character name when possible."""
    if bible is None:
        return name
    base, _stage = parse_stage_ref(name)
    if base in bible.characters:
        return base
    mapping = _build_alias_to_canonical_map(bible)
    return mapping.get(base, base)


def resolve_character_asset(
    name: str,
    characters_by_name: dict[str, CharacterAsset],
    bible: VisualBible | None = None,
) -> CharacterAsset | None:
    """Look up a character asset, resolving bible aliases and stage portrait keys."""
    if name in characters_by_name:
        return characters_by_name[name]
    if bible is None:
        return None
    base, stage = parse_stage_ref(name)
    canon = bible.characters.get(base)
    if canon is None:
        canonical = resolve_canonical_name(base, bible)
        canon = bible.characters.get(canonical)
        base = canonical
    if canon is not None:
        stage_row = next((s for s in canon.stages if s.stage == stage), None)
        if stage_row is not None and stage_row.portrait_key:
            key = stage_row.portrait_key
            if key in characters_by_name:
                return characters_by_name[key]
    canonical = resolve_canonical_name(base, bible)
    return characters_by_name.get(canonical)


def _has_case_variant_stage_row(state: ProjectState) -> bool:
    """True when a ``Name@stage`` row's base is spelled with a different case.

    Checked separately from the base collisions because the two can be repaired by
    different runs: a base folded by an earlier resume leaves its stage row behind
    with no collision left to notice.
    """
    base_rows = {name.casefold(): name for name in state.characters if "@" not in name}
    for name in state.characters:
        base, stage = parse_stage_ref(name)
        if stage == "default":
            continue
        keep_base = base_rows.get(base.casefold())
        if keep_base is not None and keep_base != base:
            return True
    return False


def fold_case_variant_characters(state: ProjectState) -> bool:
    """Fold character rows that spell one person apart only by case.

    Runs from the load path, before any chunk can short-circuit: the broken
    project this repairs resumed in 0.1 seconds, skipped every chunk as complete,
    and kept ``著名小说家r`` beside ``著名小说家R`` forever — the page plan naming
    one, the bible describing the other, and two portraits of one face on disk.
    Sanitize and sync only run inside the chunk loop, so a healthy-looking project
    could never shed a duplicate it had already paid for.

    Which row survives is decided, not incidental:

    * The spelling the page plans reference wins: it is what prompts resolve
      against, and folding onto any other name would leave the plan pointing at a
      character no canon describes.
    * Then the row with a portrait, since it is the one already billed.
    * The canon's spelling is only a tie-breaker: a bible that agrees with itself
      is worth less than a plan that resolves.

    Returns ``True`` when anything changed, so the caller can persist.
    """
    bible = state.visual_bible
    groups: dict[str, list[str]] = {}
    for name in state.characters:
        # Stage rows are grouped separately: they follow their base row and are
        # handled once the base is settled, not folded against each other.
        base, stage = parse_stage_ref(name)
        if stage != "default":
            continue
        groups.setdefault(name.casefold(), []).append(name)
    has_base_collision = any(len(names) > 1 for names in groups.values())
    if not has_base_collision and not _has_case_variant_stage_row(state):
        return False

    canon_keys: dict[str, str] = {}
    if bible is not None:
        for key, canon in bible.characters.items():
            canonical = canon.canonical_name or key
            canon_keys.setdefault(canonical.casefold(), canonical)

    referenced: set[str] = set()
    for pageset in state.page_cache.values():
        for plan in pageset.pages:
            referenced.update(plan.reference_characters)
            for panel in plan.panels:
                referenced.update(panel.characters)

    renamed: dict[str, str] = {}
    for folded, names in groups.items():
        if len(names) < 2:
            continue
        # The spelling the pages name wins, then the one already drawn, then the
        # canon's. Folding onto the canon instead looks tidier in the bible and is
        # wrong here: the plan keeps naming the other spelling, which then resolves
        # to no canon at all — the measured symptom — and the surviving row has to
        # be repainted because its portrait belongs to the dropped name.
        keep = max(
            names,
            key=lambda n: (
                n in referenced,
                bool(state.characters[n].portrait_local),
                canon_keys.get(folded) == n,
                -len(n),
                n,
            ),
        )
        for drop in names:
            if drop == keep:
                continue
            _fold_character_into(state, drop, keep)
            renamed[drop] = keep
            logger.warning("character %r folded into %r: the names differ only by case", drop, keep)

    if bible is not None:
        for drop, keep in renamed.items():
            canon = bible.characters.pop(drop, None)
            if canon is None:
                continue
            merged = canon.model_copy(update={"canonical_name": keep})
            existing = bible.characters.get(keep)
            bible.characters[keep] = (
                _upsert_canon(existing, merged) if existing is not None else merged
            )
        bible.content_hash = ""
        state.visual_bible = refresh_bible_hash(bible)

    _rewrite_folded_references(state, renamed)
    _fold_case_variant_stage_rows(state, renamed)
    state.needs_review = [
        s for s in state.needs_review if s.new_name.casefold() != s.candidate.casefold()
    ]
    return True


def _fold_case_variant_stage_rows(state: ProjectState, renamed: dict[str, str]) -> None:
    """Fold ``Name@stage`` rows whose base name is spelled with the wrong case.

    The base row and the stage row are separate keys, so folding only the base
    leaves a stage portrait nobody references: measured after the first pass, the
    project still carried ``著名小说家R@adult`` beside ``著名小说家r``, one paid
    image of the same face.

    The base it belongs to is looked up fresh rather than read from ``renamed``:
    the two rows can be folded by *different* runs. A base folded last time leaves
    its stage row behind with no rename to trigger on, which is exactly how the
    leftover survived a run that otherwise reported success.
    """
    stage_renames: dict[str, str] = {}
    base_rows = {name.casefold(): name for name in state.characters if "@" not in name}
    for name in list(state.characters):
        base, stage = parse_stage_ref(name)
        if stage == "default":
            continue
        keep_base = renamed.get(base) or base_rows.get(base.casefold())
        if keep_base is None:
            continue
        target = f"{keep_base}@{stage}"
        if target == name:
            continue
        if target in state.characters:
            _fold_character_into(state, name, target)
        else:
            asset = state.characters.pop(name)
            state.characters[target] = asset.model_copy(update={"name": target})
            portrait = state.generated.portraits.pop(name, None)
            if portrait is not None:
                state.generated.portraits[target] = portrait
        stage_renames[name] = target
        logger.warning("stage row %r folded into %r: its base name was folded", name, target)

    if stage_renames:
        _rewrite_folded_references(state, stage_renames)


def _fold_character_into(state: ProjectState, drop: str, keep: str) -> None:
    """Move ``drop`` into ``keep``, filling only fields ``keep`` lacks."""
    asset = state.characters[drop]
    target = state.characters[keep]
    for field in (
        "hair",
        "eyewear",
        "outfit_top",
        "outfit_bottom",
        "shoes",
        "body_type",
        "distinguishing",
    ):
        if not (getattr(target.appearance, field) or "").strip():
            setattr(target.appearance, field, getattr(asset.appearance, field))
    if not (target.role or "").strip() and (asset.role or "").strip():
        target.role = asset.role
    if not (target.l1_prompt or "").strip() and (asset.l1_prompt or "").strip():
        target.l1_prompt = asset.l1_prompt
    if not (target.portrait_prompt or "").strip() and (asset.portrait_prompt or "").strip():
        target.portrait_prompt = asset.portrait_prompt
    if not target.portrait_local and asset.portrait_local:
        target.portrait_local = asset.portrait_local
        state.generated.portraits[keep] = asset.portrait_local
    if drop not in target.aliases:
        target.aliases.append(drop)
    for alias in asset.aliases:
        if alias != keep and alias not in target.aliases:
            target.aliases.append(alias)
    del state.characters[drop]
    state.generated.portraits.pop(drop, None)


def _rewrite_folded_references(state: ProjectState, renamed: dict[str, str]) -> None:
    """Point cached page plans at the surviving spelling of a folded name.

    A fold renames rows, not references. Without this the plan keeps naming the
    dropped spelling, which now resolves to no canon — exactly the symptom the
    measured run showed as ``panel names with no canon: ['著名小说家r']``.
    """
    if not renamed:
        return
    for cache_key, pageset in list(state.page_cache.items()):
        updated = pageset.model_copy(deep=True)
        changed = False
        for plan in updated.pages:
            remapped = _remap_names(plan.reference_characters, renamed)
            if remapped != plan.reference_characters:
                plan.reference_characters = remapped
                changed = True
            for panel in plan.panels:
                remapped = _remap_names(panel.characters, renamed)
                if remapped != panel.characters:
                    panel.characters = remapped
                    changed = True
        if changed:
            state.page_cache[cache_key] = updated


def _remap_names(names: list[str], mapping: dict[str, str]) -> list[str]:
    out: list[str] = []
    for name in names:
        mapped = mapping.get(name, name)
        if mapped not in out:
            out.append(mapped)
    return out


def _casefold_row_key(state: ProjectState, name: str) -> str:
    """Return the ``state.characters`` key that spells ``name`` apart only by case.

    A canon and the extraction that fed it can disagree about the case of a Latin
    letter — the excerpt writes ``r·``, the bible reconciled ``R`` — and an exact
    ``dict.get`` then misses the very row the pages name. The row already on disk
    is the identity to keep: it owns the portrait and the panel references, so the
    canon folds onto it instead of minting a second character.

    Only case (and Unicode width, which ``casefold`` normalizes) is ignored. Names
    that differ by any real character stay separate: this must never become the
    fuzzy matcher that ``detect_character_aliases`` is, because a silent merge of
    two genuinely different people is far worse than a duplicate portrait.
    """
    if name in state.characters:
        return name
    folded = name.casefold()
    matches = [key for key in state.characters if key.casefold() == folded]
    if len(matches) == 1:
        return matches[0]
    return name


def sync_characters_from_bible(state: ProjectState) -> None:
    """Sync character L1 prompts from bible canons and rewrite cached page plans."""
    bible = state.visual_bible
    if bible is None:
        return

    mapping = _build_alias_to_canonical_map(bible)

    for key, canon in bible.characters.items():
        canonical = canon.canonical_name or key
        # The extraction decides how the character is spelled in the plan; the
        # canon only supplies the identity. Looking the row up by exact name used
        # to leave a case-different extraction with an empty L1 while the canon
        # paid for a second portrait of the same face.
        row = _casefold_row_key(state, canonical)
        asset = state.characters.get(row)
        if asset is None:
            continue
        l1 = l1_from_canon(canon)
        if l1:
            asset.l1_prompt = l1
            asset.portrait_prompt = l1
        for alias in canon.aliases:
            if alias and alias != row and alias not in asset.aliases:
                asset.aliases.append(alias)

    ensure_stage_portrait_assets(state)

    if not mapping:
        return

    for cache_key, pageset in list(state.page_cache.items()):
        state.page_cache[cache_key] = rewrite_pageset_from_bible(pageset, bible)


def format_color_bible_block(bible: VisualBible) -> str:
    """Format palette and lighting colors for image prompts."""
    color = bible.color
    lines: list[str] = []
    for swatch in color.palette:
        if not swatch.hex:
            continue
        label = swatch.name or swatch.usage or "color"
        detail = f"{label} {swatch.hex}"
        if swatch.usage and swatch.name and swatch.usage != swatch.name:
            detail = f"{swatch.name} {swatch.hex} ({swatch.usage})"
        lines.append(detail)
    if color.lighting:
        lines.append(f"lighting: {color.lighting}")
    if not lines:
        return ""
    # The palette is scenery. A swatch named "scarf and clothing accent" used
    # to be read as every character's clothes, so two different people left
    # the page wearing the same plum scarf.
    return (
        "Color bible (scene and lighting colors; wardrobe follows each locked outfit):\n"
        + "\n".join(f"  {line}" for line in lines)
        + "\n  Each character keeps the exact outfit declared for that locked identity."
    )


def l1_from_canon(canon: CharacterCanon, stage: str = "default") -> str:
    """Build an L1 identity string from canon face lock and stage outfit/hair locks."""
    parts: list[str] = []
    face = (canon.face_lock or "").strip()
    stage_row = next((s for s in canon.stages if s.stage == stage), None)
    if stage_row is None and canon.stages:
        stage_row = canon.stages[0]
    stage_age = (stage_row.age_look or "").strip() if stage_row is not None else ""
    prefix = gender_prefix(canon.gender or "unknown", stage_age)
    # A face_lock frozen with the old hard-coded ``adult man`` lead must not
    # contradict the stage age: strip the stale prefix here and let the
    # age-aware one replace it.
    face = strip_stale_age_prefix(face)
    if prefix and not face.casefold().startswith(prefix.casefold()):
        parts.append(prefix)
    if face:
        parts.append(face)
    if canon.palette_notes:
        parts.append(canon.palette_notes)
    if stage_row is not None:
        if stage_row.age_look:
            parts.append(stage_row.age_look)
        outfit = (stage_row.outfit_lock or "").strip()
        if outfit:
            if _outfit_is_held_prop(outfit):
                outfit = deterministic_outfit_lock(canon.canonical_name, gender=canon.gender or "")
            parts.append(outfit)
        if stage_row.hair_lock:
            parts.append(stage_row.hair_lock)
    body = ", ".join(parts)
    quotes = [(it.quote or "").strip() for it in (canon.appearance_evidence or [])]
    quotes = [q for q in quotes if q]
    if quotes:
        body = (body + "; source: " + "; ".join(f"“{q}”" for q in quotes)).strip()
    return body


def _rewrite_name_list(names: list[str], mapping: dict[str, str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for name in names:
        mapped = mapping.get(name, name)
        if mapped not in seen:
            out.append(mapped)
            seen.add(mapped)
    return out


def _name_in_text(name: str, text: str, known_names: Iterable[str] = ()) -> bool:
    """``name in text`` that does not fire inside a longer known name.

    A bare substring test made an alias that is a substring of another known
    name match the longer name's occurrence: with 方鸿渐 and the alias 鸿渐
    both known, ``鸿渐 in action`` fired on every 方鸿渐 panel and pulled the
    merged-away alias back into the cast, changing the page's reference set
    and repainting an unaffected page on re-run. An occurrence of ``name``
    now counts only when no occurrence of a longer known name covers it;
    CJK needs no word boundaries (沈知意坐 is still a mention).
    """
    needle = (name or "").strip()
    haystack = text or ""
    if not needle:
        return False
    covered: list[tuple[int, int]] = []
    for other in known_names:
        longer = (other or "").strip()
        if len(longer) <= len(needle):
            continue
        scan = 0
        while True:
            idx = haystack.find(longer, scan)
            if idx < 0:
                break
            covered.append((idx, idx + len(longer)))
            scan = idx + 1
    scan = 0
    while True:
        idx = haystack.find(needle, scan)
        if idx < 0:
            return False
        end = idx + len(needle)
        if not any(cs <= idx and end <= ce for cs, ce in covered):
            return True
        scan = idx + 1


def backfill_panel_characters(
    plan: ComicPagePlan,
    known_names: Iterable[str],
) -> ComicPagePlan:
    """Fill empty panel ``characters`` from page refs and action substring matches."""
    known = [name for name in known_names if name]
    updated = plan.model_copy(deep=True)
    for panel in updated.panels:
        if panel.characters:
            continue
        found: list[str] = []
        seen: set[str] = set()
        for name in updated.reference_characters:
            if name not in seen:
                found.append(name)
                seen.add(name)
        action = panel.action or ""
        for name in known:
            if _name_in_text(name, action, known) and name not in seen:
                found.append(name)
                seen.add(name)
        panel.characters = found
    return updated


# English epithets the planner uses to stage a person without naming them:
# "the boy's hands", "the guitar boy", "a second boy", "one young woman".
# Extended with the adjective ("guitar boy", "smirting boy") so the match
# fires on the compound form too. Word-ish boundaries keep "boy" out of
# "boyhood"; a leading determiner keeps "boy" out of "boyfriend" via the
# adjective slot.
_EPITHET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (gender, re.compile(pattern, re.IGNORECASE))
    for gender, pattern in (
        (
            "male",
            r"\b(?:a|an|the|one|another|second|third|other)\s+(?:[a-z-]+\s+){0,2}?boys?\b",
        ),
        (
            "male",
            r"\b(?:a|an|the|one|another|second|third|other)\s+(?:[a-z-]+\s+){0,2}?men\b",
        ),
        (
            "female",
            r"\b(?:a|an|the|one|another|second|third|other)\s+(?:[a-z-]+\s+){0,2}?girls?\b",
        ),
        (
            "female",
            r"\b(?:a|an|the|one|another|second|third|other)\s+(?:[a-z-]+\s+){0,2}?women\b",
        ),
    )
)

_FEMALE_TOKENS = ("女", "妇", "她", "girl", "woman", "female", "lady", "mother", "sister")
_MALE_TOKENS = (
    "男",
    "他",
    "少年",
    "男孩",
    "boy",
    "man",
    "male",
    "gentleman",
    "father",
    "brother",
)

# 'female' contains 'male' as a substring; bare substring matching made a
# "female traveler" read as both genders and defensibly gender nobody.
# English tokens match on word boundaries; CJK has none and stays substring.
_FEMALE_RE = re.compile(r"(女|妇|她)|\b(?:girl|woman|female|lady|mother|sister)\b", re.IGNORECASE)
_MALE_RE = re.compile(
    r"(男|他|少年|男孩)|\b(?:boy|man|male|gentleman|father|brother)\b", re.IGNORECASE
)


def _character_gender(name: str, visual_bible: VisualBible | None) -> str:
    """Best-effort gender for a known character name ('male'/'female'/'').

    The bible canon's gender wins; without a bible the name's own tokens
    decide ("少年" / "沈知意" has none). No gendered token at all returns
    '' — an ungendered character must not claim an epithet, because a
    coin-flip attaches the wrong face to a page that was already fine.
    """
    if visual_bible is not None:
        canon = visual_bible.characters.get(name)
        if canon is not None:
            gender = (canon.gender or "").strip().casefold()
            if gender in ("female", "woman"):
                return "female"
            if gender in ("male", "man"):
                return "male"
    lowered = name or ""
    if _FEMALE_RE.search(lowered):
        return "female"
    if _MALE_RE.search(lowered):
        return "male"
    return ""


def _asset_gender(name: str, characters_by_name: dict | None) -> str:
    """Gender from a CharacterAsset's role + L1 text, '' when ungendered."""
    asset = (characters_by_name or {}).get(name)
    if asset is None:
        return ""
    text = f"{getattr(asset, 'role', '')} {getattr(asset, 'l1_prompt', '')}"
    female = _FEMALE_RE.search(text) is not None
    male = _MALE_RE.search(text) is not None
    if female and not male:
        return "female"
    if male and not female:
        return "male"
    return ""


def _epithet_matches(
    action: str,
    cast: list[str],
    known_names: list[str],
    visual_bible: VisualBible | None = None,
    characters_by_name: dict | None = None,
) -> list[str]:
    """Known characters a gendered epithet in *action* stages but the cast omits.

    Fires only when every epithet gender in the action maps to exactly one
    not-yet-cast candidate; any ambiguity returns additions for nobody.
    A candidate with no determinable gender cannot claim an epithet.
    """
    text = action or ""
    if not text or not known_names:
        return []
    genders_needed: set[str] = set()
    for gender, pattern in _EPITHET_PATTERNS:
        if pattern.search(text):
            genders_needed.add(gender)
    if not genders_needed:
        return []
    cast_set = set(cast)
    additions: list[str] = []
    for gender in sorted(genders_needed):
        seen_names: set[str] = set()
        candidates: list[str] = []
        for name in known_names:
            if name in cast_set:
                continue
            gendered = _character_gender(name, visual_bible)
            if gendered == "":
                gendered = _asset_gender(name, characters_by_name)
            if gendered != gender:
                continue
            # 少年 and 少年@teen are one person: fold candidates to their
            # stage-ref base (works without a bible, which
            # resolve_canonical_name needs) so stage variants don't read as
            # a second boy. The base name is what page plans reference.
            base = parse_stage_ref(name)[0]
            if base in seen_names:
                continue
            seen_names.add(base)
            candidates.append(base)
        if len(candidates) != 1:
            return []
        additions.append(candidates[0])
    return additions


def enforce_page_cast(
    pageset: ComicPagePlanSet,
    known_names: Iterable[str],
    beats: KeyBeatSet | None = None,
    visual_bible: VisualBible | None = None,
    characters_by_name: dict | None = None,
) -> ComicPagePlanSet:
    """Add characters the panels stage but the cast omits (Fix 3).

    A page whose action says "the two of them, one playing, one listening" while
    the cast lists only the boy makes the cast lock and the panel action lie to
    each other: the image model, allowed one reference face, duplicates it into
    the second figure. The planner also drops a beat's characters from the page
    cast. Both are repaired here — any *known* character an action text or a
    covering beat names is added to that panel and to the page references, so
    the cast lock and the staged action agree again. Idempotent.

    Planner prose stages people by epithet, not only by name: "the boy's
    hands", "the guitar boy", "a second boy" (page_plan.c0001 stages the boy
    in eight panels whose casts list only 沈知意 — the Chinese name never
    substring-matches English text). A gendered epithet is matched to a
    character only when exactly one candidate of that gender is known;
    with two or more candidates the epithet is ambiguous and nobody is
    backfilled — a wrong guess attaches the wrong face to a page that was
    already fine.
    """
    known = [name for name in known_names if name]
    beat_characters: dict[str, list[str]] = {}
    if beats is not None:
        for beat in beats.beats:
            beat_characters[beat.beat_id] = [name for name in (beat.characters or []) if name]
    updated = pageset.model_copy(deep=True)
    for plan in updated.pages:
        page_refs = list(plan.reference_characters)
        for panel in plan.panels:
            cast = list(panel.characters)
            action = panel.action or ""
            added = False
            for name in known:
                if name in cast:
                    continue
                if (
                    _name_in_text(name, action, known) if name else False
                ) or name in beat_characters.get(" ".join(panel.beat_ids or []), []):
                    cast.append(name)
                    added = True
            for epithet_name in _epithet_matches(
                action, cast, known, visual_bible, characters_by_name
            ):
                if epithet_name not in cast:
                    cast.append(epithet_name)
                    added = True
            if added:
                panel.characters = cast
            for name in cast:
                if name not in page_refs:
                    page_refs.append(name)
        plan.reference_characters = page_refs
    return updated


def rewrite_page_plan_names(
    plan: ComicPagePlan,
    mapping: dict[str, str],
) -> ComicPagePlan:
    """Rewrite panel and reference character names using ``mapping``."""
    updated = plan.model_copy(deep=True)
    updated.reference_characters = _rewrite_name_list(updated.reference_characters, mapping)
    for panel in updated.panels:
        panel.characters = _rewrite_name_list(panel.characters, mapping)
    return updated


def build_visual_sheet(bible: VisualBible) -> None:
    """Phase B stub — visual sheet generation is deferred to phase C."""
    return None


def _page_character_names(plan: ComicPagePlan) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for name in plan.reference_characters:
        if name not in seen:
            names.append(name)
            seen.add(name)
    for panel in plan.panels:
        for name in panel.characters:
            if name not in seen:
                names.append(name)
                seen.add(name)
    return names


def _portrait_path_for_name(
    name: str,
    characters_by_name: dict,
    bible: VisualBible,
) -> str | None:
    base, stage = parse_stage_ref(name)
    canonical = resolve_canonical_name(base, bible)
    canon = bible.characters.get(canonical)
    if canon is not None:
        stage_row = next((s for s in canon.stages if s.stage == stage), None)
        if stage_row is not None and stage_row.portrait_key:
            key = stage_row.portrait_key
            char = characters_by_name.get(key)
            if char is not None and char.portrait_local:
                return char.portrait_local
    char = resolve_character_asset(name, characters_by_name, bible)
    if char is not None and char.portrait_local:
        return char.portrait_local
    return None


# Markers the reconcile model writes when it could not ground a stage in the
# source text. Such stages cost a portrait each and plant a second (hallucinated)
# face next to the canonical one; the source this project renders has no time
# span, so any child/teen/elder stage here was invented.
_UNSOURCED_AGE_LOOK_RE = re.compile(
    r"(?i)not\s+referenced\s+in\s+source|no\s+source\s+evidence|"
    r"\bnot\s+in\s+source\b|\bungrounded\b"
)

_AGE_STAGE_LITERALS = {"child", "teen", "adult", "elder"}


def _stage_looks_unsourced(stage: CharacterStage) -> bool:
    age_look = (stage.age_look or "").strip()
    if not age_look:
        return False
    return bool(_UNSOURCED_AGE_LOOK_RE.search(age_look))


def prune_unsourced_age_stages(state: ProjectState) -> list[str]:
    """Drop age stages with no source evidence; return the removed portrait keys.

    A stage whose age_look says "not referenced in source" was minted by the
    reconcile model, not by the story. It bills a portrait and introduces a face
    the plan may then reference as ``Name@teen``. The stage, its orphan
    ``Name@stage`` row, and any plan references are rewritten to the canonical
    name. A stage with real evidence or a grounded age_look is kept untouched.
    """
    bible = state.visual_bible
    if bible is None:
        return []
    dropped_keys: list[str] = []
    for key, canon in bible.characters.items():
        canonical = canon.canonical_name or key
        kept: list[CharacterStage] = []
        for stage in canon.stages:
            if stage.stage != "default" and _stage_looks_unsourced(stage):
                portrait_key = (stage.portrait_key or "").strip()
                dropped_keys.append(portrait_key or f"{canonical}@{stage.stage}")
                continue
            kept.append(stage)
        if len(kept) != len(canon.stages):
            canon.stages = kept or [
                CharacterStage(
                    stage="default",
                    outfit_lock="",
                    hair_lock="",
                    portrait_key=canonical,
                )
            ]
    if not dropped_keys:
        return []

    for portrait_key in dropped_keys:
        state.characters.pop(portrait_key, None)
        state.generated.portraits.pop(portrait_key, None)

    rewrite_map = {key: parse_stage_ref(key)[0] for key in dropped_keys}
    for cache_key, pageset in list(state.page_cache.items()):
        updated = pageset.model_copy(deep=True)
        for plan in updated.pages:
            plan.reference_characters = _remap_names(plan.reference_characters, rewrite_map)
            for panel in plan.panels:
                panel.characters = _remap_names(panel.characters, rewrite_map)
        state.page_cache[cache_key] = updated

    state.visual_bible = refresh_bible_hash(bible)
    return dropped_keys


# The L2 reference budget (§4). The priority order itself is not mirrored in a
# constant: it lives in the walk below and is captured by that walk's source
# hash, so a constant here could only ever disagree with it.
L2_REFERENCE_MAX_REFS = 9


def collect_finished_page_refs(
    plan: ComicPagePlan,
    characters_by_name: dict,
    bible: VisualBible,
    *,
    prev_blank: str | None = None,
    max_refs: int = L2_REFERENCE_MAX_REFS,
    reference_paths: dict[str, str] | None = None,
    panel_continuity: bool = True,
) -> list[str]:
    """Collect i2i reference paths: sheet, authoritative references, then blank.

    ``reference_paths`` maps a character name to the ledger's authoritative
    reference image. It takes precedence over a character's ``portrait_local``
    fallback, so a regenerated reference is used even when a stale portrait path
    still exists in the cache.

    ``prev_blank`` is tier 3 of the §4 table: it applies only when
    ``panel_continuity`` is on and tiers 1-2 left budget. With the switch off
    the page is not conditioned on the previous page's bytes at all.
    """
    refs: list[str] = []
    seen: set[str] = set()

    def _add(path: str | None) -> bool:
        if not path or path in seen:
            return False
        refs.append(path)
        seen.add(path)
        return len(refs) >= max_refs

    if bible.sheet_ref_local:
        _add(bible.sheet_ref_local)

    authoritative = reference_paths or {}
    for name in _page_character_names(plan):
        if len(refs) >= max_refs:
            break
        base = name.split("@", 1)[0]
        _add(
            authoritative.get(name)
            or authoritative.get(base)
            or _portrait_path_for_name(name, characters_by_name, bible)
        )

    if panel_continuity and len(refs) < max_refs and prev_blank:
        _add(prev_blank)

    return refs


def finished_page_ref_policy(
    *,
    max_refs: int = L2_REFERENCE_MAX_REFS,
    panel_continuity: bool = True,
) -> str:
    """Digest the L2 reference *selection policy*, never the referenced bytes.

    §4: the selection policy is a key input because changing it changes which
    images reach the provider even when the plan and the prompt are unchanged.
    Two halves enter the digest: the budget, and the declared source of every
    function that decides the outcome — the walk, which names a page pulls in,
    and which path a name resolves to. Editing any of them invalidates a stale
    page instead of silently reusing it.

    There is deliberately no mirrored priority-table constant. A tuple next to
    the walk could only restate the order, so reordering it would move the
    digest without moving a single reference, and a real reorder that forgot to
    update the tuple would move neither. The walk is the single source of truth.

    The continuity switch is tier 3's gate, so it belongs to the selection
    policy: §4 names "L2 enabled" as a policy input. It also rides in the
    render-scope ``h_env`` of the same key, so flipping it misses the page
    either way; recording it here keeps the policy digest self-contained
    instead of deriving part of the answer from a neighbouring field.
    """
    policy = {
        "max_refs": max_refs,
        "panel_continuity": panel_continuity,
        "selector": stage_source_hash(
            collect_finished_page_refs,
            _page_character_names,
            _portrait_path_for_name,
        ),
    }
    canonical = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
