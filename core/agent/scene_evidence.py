"""Ground a planned shot and its appearance details in source passages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from core.agent.staging import Subject, time_hint
from core.comic.visual_bible import _age_from_text, stage_for_grounded_age
from core.schemas import PagePanelSpec

_SENTENCES = re.compile(r"[^。！？.!?;；\n]+[。！？.!?;；]?")
_WEARING = re.compile(
    r"(?i)\b(?:wears?|wore|wearing|dressed in|clad in)\s+([^,;.?!]+)|"
    r"(?:身穿|穿着|穿了|穿上|披着|身着|戴着)([^，。；！？]+)"
)
_WORN_TAIL = re.compile(r"(?i)\s+\b(?:in|on|at|with|by|beside|near)\b.*$")
# The garment ends where the next posture or action begins. "wore a thin shift
# and lay on the floor" stores the shift, not the lying down. An action glued
# on after the garment ("and she climbs") is the same kind of tail.
_WORN_ACTION = re.compile(
    r"(?i)\s+(?:and\s+)?(?:(?:she|he|they)\s+)?(?:lay|lies|lying|sat|sits|sitting|"
    r"stood|stands|standing|leaned|leans|leaning|waited|waits|waiting|"
    r"knelt|kneels|kneeling|climbs?|climbing|runs?|running|walks?|walking|"
    r"grips?|gripping|holds?|holding)\b.*"
    r"|[躺趴跪蹲].*"
    r"|(?:坐|站|靠)[在着到].*"
    r"|上楼梯.*"
    r"|两级一步.*"
)
_PLACEHOLDER_BIT = re.compile(
    r"(?i)\b(?:n\s*/?\s*a|none|null|nil|unknown|unspecified|not\s+stated)\b"
    r"|留空|未详述|待定|未知|不详|暂无|不适用"
)
_BUILD_WORD = re.compile(r"(?i)\b(?:build|stature|bearing|physique)\b|身材|颀长|体态|身形|体格")
_MOVE_WORD = re.compile(
    r"(?i)\b(?:agile|nimble|unsteady|gasps?|gasping|breathing|movements?)\b|动作|灵巧|气喘"
)
_DEMEANOR_WORD = re.compile(r"(?i)\b(?:manner|demeanor|demeanour)\b|神态|举止|腼腆|妩媚")
_HELD_WORD = re.compile(
    r"(?i)\b(?:hold(?:ing|s)?|grip(?:ping|s|ped)?|lift(?:ing|s|ed)?|"
    r"clutch(?:ing|es|ed)?|carry(?:ing|ies|ied)?)\b"
)
_ACTION_WORD = re.compile(
    r"(?i)\b(?:climbs?|climbing|runs?|running|walks?|walking|grips?|gripping|"
    r"opens?|opened|sits?|sitting|stands?|stood|steps?|stepping)\b"
)
_IMAGINED_WORD = re.compile(r"(?i)\b(?:imagined|imaginary|imagination)\b|以为|假想|并非")
_PROP_WORD = re.compile(
    r"(?i)\b(?:candle|candles|bed|chair|door|lamp|table|stairs?|stairway)\b"
    r"|蜡烛|床铺|椅子|灯|桌子|楼梯"
)
_AGE_CLAUSE = re.compile(
    r"(?i)\b\d{1,3}\s*[- ]?(?:years?\s+old|year-old)\b|\byears?\s+old\b|\d{1,3}\s*岁"
)
_GARMENT_NOUN = re.compile(
    r"(?i)\b(?:shirt|blouse|coat|jacket|trousers|pants|skirt|suit|cardigan|vest|"
    r"tunic|sweater|hoodie|scarf|gown|robe|dress|cloak|cape|smock|shawl|hat|"
    r"boots|shoes|uniform|pinafore|oilskin)\b"
    r"|衬衫|衣裳|衣服|裙子|罩裙|罩衣|制服|外套|大衣|礼服|背心|长袍|短衫|校服|罩衫"
)
_LOOK_SPLIT = re.compile(r"[,;，；]")
_HAIR = re.compile(
    r"(?i)\b(?:hair|braids?|curls?|bun|ponytail|bangs|fringe)\b"
    r"|头发|发丝|短发|长发|卷发|辫子|发髻|鬓"
)
_FACE = re.compile(
    r"(?i)\b(?:face|eyes|freckles|cheeks|jaw|nose|chin|scar)\b|脸|面庞|眼睛|雀斑|下巴|疤"
)
_TIME_PREFIX = re.compile(
    r"(?i)^(?:today|now|back then|years ago)\s+|^(?:当年|当时|如今|现在|那时)"
)
# A comparison ("the same as today") is not this sentence's scene time.
_TIME_COMPARISON = re.compile(
    r"(?:跟|像|如同|仿佛|好像|和|与)[^。！？.!?;；\n]{0,16}(?:今天|现在|如今)"
    r"|(?i:\b(?:like|as|than|same as)\b[^.\n]{0,40}\btoday\b)"
)
_EXTRA_PAST = re.compile(
    r"(?i)\b(?:yesterday|the day before|that day|that night|when I was|I remember)\b"
    r"|昨天|昨日|那天|那晚|那一夜|前日|记得|想起"
)
_STORY_PRESENT = re.compile(
    r"(?i)\b(?:present-day|nowadays|at present|these days|years later|many years later)\b"
    r"|如今|今年|多年后|多年以后|回到现在"
)
_INITIAL_TODAY = re.compile(r"(?i)^[\s\"'“‘]*today\b|^[\s]*今天")
# 此刻, like 现在 / now, means "at that moment". Inside a recollection it
# stays in that recollection. It does not by itself close the frame.
_NARRATIVE_NOW = re.compile(r"(?i)\b(?:now|currently)\b|现在|此刻|当下|(?<!^)today\b|(?<!^)今天")
_CONTRASTIVE_NOW = re.compile(
    r"(?:一直|原来|原先|先前|本来|曾经).{0,80}(?:现在|今天)"
    r"|(?i:(?:had always|had been|used to|formerly|until then).{0,80}\bnow\b)"
)
_SCENE_JUMP = re.compile(
    r"(?i)\b(?:the next day|the following day|the following year|the next year|"
    r"a year later|months later|after that|afterwards)\b"
    r"|第二天|次日|次年|后来|多年(?:以)?后|不久以后|几个月后|一周后"
)
_ELLIPSIS = re.compile(r"(?:\.{2,}|…+)")
_PAREN = re.compile(r"（[^）]*）|\([^)]*\)")
# "like her mother" / "跟母亲一样" names someone else without giving them
# the garment in the main clause.
_COMPARISON_ASIDE = re.compile(
    r"(?i)\b(?:like|unlike|than|compared\s+(?:with|to))\b[^,.;。；]{0,60}"
    r"|(?:跟|像|如同|仿佛|好像|与)[^，。；,.;]{0,40}"
)
_SQUASH_DROP = re.compile(r"(?i)\b(?:a|an|the|my|her|his|its)\b|[的了着过]")


def main_clause(text: str) -> str:
    """Drop asides that do not change who a sentence or a garment is about.

    A parenthetical can say where a garment came from. A comparison can name
    another person. Neither one moves the garment off the person in the main
    clause.
    """
    cleaned = _PAREN.sub(" ", text or "")
    cleaned = _COMPARISON_ASIDE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def timeline_accepts(timeline: str, when: str) -> bool:
    """Whether a sentence's scene time can describe this panel.

    A sentence with no time of its own is not a conflict. A liminal panel is
    the bridge into a memory, so the past or present moment it actually shows
    still belongs to that panel. Clearing that moment would drop the age and
    the clothing stated there.
    """
    if not when or when == timeline:
        return True
    return timeline == "liminal" and when in {"past", "present"}


def _neutral_time(text: str) -> str:
    return _TIME_COMPARISON.sub(" ", text or "")


def _time_cue(sentence: str) -> str:
    """Own cue of one sentence: past, present, narrative_now, or empty.

    ``now`` / ``现在`` / a non-initial ``today`` inside a recollection means
    "at that moment". It is not, by itself, the story's present-day frame.
    A contrastive "had always ... now" is that narrative moment even when no
    earlier cue is still in view. Sentence-initial "today" and words such as
    "nowadays" close the recollection and are the story's present.
    """
    text = _neutral_time(sentence).strip()
    if not text:
        return ""
    if _CONTRASTIVE_NOW.search(text):
        return "past"
    if _EXTRA_PAST.search(text) or time_hint(text) == "past":
        return "past"
    if _STORY_PRESENT.search(text) or _INITIAL_TODAY.search(text):
        return "present"
    if _NARRATIVE_NOW.search(text):
        return "narrative_now"
    return ""


@lru_cache(maxsize=8)
def _indexed_scene_times(source: str) -> tuple[tuple[int, int, str], ...]:
    """Scene time of every sentence, with recollection frames kept open.

    A narrative "now" inherits an open past frame. A paragraph break resets
    an inherited frame so a later scene is not dragged into the recollection,
    unless that paragraph itself continues with a narrative "now".
    """
    frame = ""
    previous_end = 0
    rows: list[tuple[int, int, str]] = []
    for match in _SENTENCES.finditer(source):
        gap = source[previous_end : match.start()]
        cue = _time_cue(match.group(0))
        if "\n" in gap and cue != "narrative_now":
            frame = ""
        if cue == "past":
            frame = "past"
            when = "past"
        elif cue == "present":
            frame = "present"
            when = "present"
        elif cue == "narrative_now":
            when = "past" if frame == "past" else "present"
            if not frame:
                frame = "present"
        else:
            when = frame
        rows.append((match.start(), match.end(), when))
        previous_end = match.end()
    return tuple(rows)


def scene_time_at(source: str, start: int) -> str:
    """When the source places the sentence that contains ``start``."""
    if not source:
        return ""
    for begin, end, when in _indexed_scene_times(source):
        if begin <= start < end or (start == len(source) and end == len(source)):
            return when
    return ""


def narrative_moment(sentence: str) -> bool:
    """True when now/此刻 means this moment in the open frame, not a new episode.

    Sentence-initial "today" and words such as "nowadays" close the frame.
    They are the story's present, not a return to the scene being told.
    """
    text = _neutral_time(sentence).strip()
    if not text or _STORY_PRESENT.search(text) or _INITIAL_TODAY.search(text):
        return False
    return bool(_NARRATIVE_NOW.search(text) or _CONTRASTIVE_NOW.search(text))


def scene_jump_between(source: str, left: int, right: int) -> bool:
    """True when a new scene, not a flashback marker, sits between two offsets.

    The jump often opens the later sentence ("the next year she ..."), so it is
    not in the gap between the two starts. A flashback word such as "years ago"
    is not a scene jump: the story can return to the same present scene.
    """
    if not source or left == right:
        return False
    lo, hi = sorted((max(left, 0), max(right, 0)))
    if _SCENE_JUMP.search(source[lo:hi]):
        return True
    later = source[hi : hi + 48]
    earlier = source[lo : lo + 48]
    return bool(_SCENE_JUMP.search(later)) and not bool(_SCENE_JUMP.search(earlier))


def _squash(text: str) -> str:
    """Drop parentheticals, ellipses, articles and particles for a loose match."""
    flattened = _PAREN.sub("", text or "")
    flattened = _ELLIPSIS.sub("", flattened)
    flattened = _SQUASH_DROP.sub("", flattened)
    return re.sub(r"[\s\W_]+", "", flattened, flags=re.UNICODE).casefold()


def quote_in_text(quote: str, text: str) -> bool:
    """True when an abbreviated, paraphrased, or ellipsis quote lands in ``text``.

    Evidence quotes often drop words, insert an ellipsis, or leave out a
    parenthetical. The fragments that remain still have to occur in order.
    """
    raw = (quote or "").strip().strip("\"'“”‘’ 。.，,;；")
    if len(raw) < 3 or not text:
        return False
    if raw.casefold() in text.casefold():
        return True
    parts = [part.strip(" ,，。;；") for part in _ELLIPSIS.split(raw)]
    parts = [part for part in parts if len(_squash(part)) >= 2]
    squashed = _squash(text)
    if len(parts) >= 2:
        cursor = 0
        for part in parts:
            piece = _squash(part)
            if len(piece) < 2:
                continue
            found = squashed.find(piece, cursor)
            if found < 0:
                return False
            cursor = found + len(piece)
        return True
    piece = _squash(raw)
    return len(piece) >= 4 and piece in squashed


def possessed_by_other(sentence: str, quote: str, gender: str) -> bool:
    """True when the quote's noun is possessed by someone of the other gender.

    "his white shirt" is not her clothing, even when the quote itself is only
    the garment words and the sentence also mentions her.
    """
    if gender not in {"male", "female"} or not sentence or not quote:
        return False
    # A possessive inside a parenthetical or a comparison is not the owner of
    # the garment in the main clause.
    if quote_in_text(quote, main_clause(sentence)):
        sentence = main_clause(sentence)
    parts = [part.strip(" ,，。;；") for part in _ELLIPSIS.split(quote or "")]
    parts = [part for part in parts if len(part) >= 2] or [quote.strip()]
    index = -1
    for part in parts:
        found = sentence.casefold().find(part.casefold())
        if found < 0 and len(part) >= 2:
            found = sentence.casefold().find(part.casefold()[:2])
        if found >= 0:
            index = found
            break
    if index < 0:
        return False
    before = sentence[max(0, index - 16) : index]
    if gender == "female" and re.search(r"(?:他的?|\bhis\s*)$", before, re.I):
        return True
    if gender == "male" and re.search(r"(?:她的?|\bher\s*)$", before, re.I):
        return True
    return False


def _sentence_at(source: str, index: int) -> str:
    """The source sentence that contains ``index``."""
    for match in _SENTENCES.finditer(source or ""):
        if match.start() <= index < match.end():
            return match.group(0)
    return ""


def scene_start(source: str, origin: int) -> int:
    """Where the scene that contains ``origin`` opens.

    A scene jump closes the previous scene. Character distance does not.
    """
    if not source or origin <= 0:
        return 0
    start = 0
    for jump in _SCENE_JUMP.finditer(source[:origin]):
        start = jump.end()
    return start


def source_beat(source: str, spec: PagePanelSpec) -> str:
    """The panel's own source span, when the plan already names one.

    A verbatim beat is that span. A caption or a line of dialogue that is one
    source sentence is that sentence. Shared words between the planned action
    and the book do not choose a sentence.
    """
    stored = (spec.source_beat or "").strip()
    if stored and stored in (source or ""):
        at = source.find(stored)
        # The sentence's own time word can reject it. An inherited frame
        # cannot: the plan named this span, and a following sentence does not
        # become another time only because an earlier sentence was.
        own = _time_cue(_sentence_at(source, at))
        when = own if own in {"past", "present"} else ""
        if timeline_accepts(spec.timeline, when):
            return stored
    for line in (spec.caption, spec.dialogue):
        text = (line or "").strip()
        if not text or not source:
            continue
        for match in _SENTENCES.finditer(source):
            sentence = match.group(0).strip()
            if text != sentence and text not in sentence:
                continue
            if scene_time_at(source, match.start()) not in {"", spec.timeline}:
                continue
            return sentence
    return ""


@dataclass
class SceneLook:
    age: int | None = None
    face: str = ""
    hair: str = ""
    outfit: str = ""


def _placeholder_clause(text: str) -> bool:
    """A placeholder counts even when other words are joined to it."""
    return bool(_PLACEHOLDER_BIT.search(text or ""))


def _other_persons_garment(text: str, gender: str) -> bool:
    """``his coat`` is not her outfit, and ``her coat`` is not his."""
    if gender == "female" and re.search(r"(?i)\bhis\b|他的", text or ""):
        return True
    if gender == "male" and re.search(r"(?i)\bher\b|她的", text or ""):
        return True
    return False


def _outfit_only_action(text: str) -> bool:
    """An action with no garment noun is not clothing."""
    if not text or worn_phrase(text) or _GARMENT_NOUN.search(text):
        return False
    if _HELD_WORD.search(text) or _ACTION_WORD.search(text):
        return True
    return bool(re.search(r"上楼梯|两级一步|走进|推开|拿着|提着", text))


def _outfit_statement(clause: str, gender: str) -> str:
    """The garment this clause states, without an action glued to it."""
    if _placeholder_clause(clause) or _other_persons_garment(clause, gender):
        return ""
    if _HELD_WORD.search(clause) and not worn_phrase(clause):
        return ""
    clothing = worn_phrase(clause) or _WORN_ACTION.sub("", clause)
    clothing = clothing.strip(" ,;，；")
    if not clothing or _placeholder_clause(clothing) or _outfit_only_action(clothing):
        return ""
    return clothing


def _face_statement(clause: str) -> str:
    """A face. Build, movement, demeanor, an action, a prop, or a place is not one."""
    if not clause or _placeholder_clause(clause):
        return ""
    facial = bool(_FACE.search(clause))
    if _AGE_CLAUSE.search(clause) and not facial:
        return ""
    if _HELD_WORD.search(clause) and not facial:
        return ""
    if _PROP_WORD.search(clause) and not facial:
        return ""
    if (
        _BUILD_WORD.search(clause) or _MOVE_WORD.search(clause) or _DEMEANOR_WORD.search(clause)
    ) and not facial:
        return ""
    if _ACTION_WORD.search(clause) and not facial:
        return ""
    if _GARMENT_NOUN.search(clause) and not facial:
        return ""
    if _IMAGINED_WORD.search(clause) and not facial:
        return ""
    return clause


def _hair_statement(clause: str, gender: str = "") -> str:
    """Hair. An action, a held object, a prop, or another person's hair is not."""
    if not clause or _placeholder_clause(clause) or not _HAIR.search(clause):
        return ""
    if _other_persons_garment(clause, gender) or _IMAGINED_WORD.search(clause):
        return ""
    if _HELD_WORD.search(clause):
        return ""
    if _ACTION_WORD.search(clause):
        return ""
    return _WORN_ACTION.sub("", clause).strip(" ,;，；")


def look_statement(field: str, text: str, gender: str = "") -> str:
    """The part of ``text`` that is this field for one person.

    Appearance is a statement about the face, the hair, or the clothing.
    Build, movement, demeanor, an action, a held object, a prop, a place,
    another person's garment, and a placeholder joined to other words are not
    that statement. A cue word is not what keeps a clause.
    """
    kept: list[str] = []
    seen: set[str] = set()
    for clause in _LOOK_SPLIT.split(text or ""):
        clause = clause.strip(" ,;，；")
        if not clause:
            continue
        if field == "outfit":
            piece = _outfit_statement(clause, gender)
        elif field == "hair":
            piece = _hair_statement(clause, gender)
        else:
            piece = _face_statement(clause)
        key = re.sub(r"\s+", " ", piece).casefold()
        if piece and key not in seen:
            seen.add(key)
            kept.append(piece)
    return ", ".join(kept)


def worn_phrase(text: str) -> str:
    """The clothing a sentence says someone wears, without a trailing place.

    A parenthetical closes at its own parenthesis. The words after that close
    belong to the next clause, not to the garment.
    """
    match = _WEARING.search(text or "")
    if match is None:
        return ""
    phrase = (match.group(1) or match.group(2) or "").strip()
    phrase = re.split(r"[)）]", phrase, maxsplit=1)[0]
    phrase = re.split(r"(?:--|——|—)", phrase, maxsplit=1)[0]
    phrase = _WORN_ACTION.sub("", phrase)
    return _WORN_TAIL.sub("", phrase).strip(" （(，,;；")


def _description(clause: str, subject: Subject) -> str:
    for name in sorted(subject.names, key=len, reverse=True):
        if name and re.match(rf"^{re.escape(name)}(?:['’]s)?(?:\s+|的)", clause, re.I):
            clause = re.sub(rf"^{re.escape(name)}(?:['’]s)?(?:\s+|的)", "", clause, flags=re.I)
            break
    return re.sub(r"(?i)^(?:he |she |they )?(?:had|has|with)\s+", "", clause).strip()


def scene_passages(source: str, spec: PagePanelSpec, known: dict[str, Subject]):
    """Scope a description to its named owner, stopping at changes of subject or time."""
    passages = []
    for match in _SENTENCES.finditer(source):
        sentence = match[0].strip(" .。;；!?！？")
        if not sentence:
            continue
        beat = bool(
            spec.source_beat and (sentence in spec.source_beat or spec.source_beat in sentence)
        )
        when = spec.timeline if beat else ""
        owner = None
        sentence_when = scene_time_at(source, match.start())
        for clause in re.split(r"[,，]|\s+(?:and|while|but)\s+", sentence, flags=re.I):
            clause = clause.strip()
            hint = time_hint(clause)
            # A narrative "now" inside a recollection is not the story's present.
            if hint == "present" and sentence_when == "past":
                hint = ""
            when = hint or when
            if when != spec.timeline:
                continue
            mentioned = [
                name for name, person in known.items() if person.mentioned(main_clause(clause))
            ]
            if mentioned:
                owner = mentioned[0] if len(mentioned) == 1 else None
            if len(mentioned) <= 1:
                passages.append((owner, clause, beat))
    return passages


def scene_look(
    passages: list[tuple[str | None, str, bool]],
    name: str,
    subject: Subject,
    stage: str,
    evidence: dict[str, dict[str, str]],
    locks: dict[str, dict[str, str]],
) -> SceneLook:
    """A translated lock follows its verbatim evidence, irrespective of its bible key."""
    look = SceneLook()
    ranked = {}
    for owner, clause, beat in passages:
        if owner and owner != name:
            continue
        age = _age_from_text(main_clause(clause))
        if age is not None and stage and stage_for_grounded_age(age) != stage:
            continue
        priority = 3 if beat else 1
        for field, entries in evidence.items():
            for key, quote in entries.items():
                if key.split("@")[0] not in {stage, "default"} or not quote_in_text(quote, clause):
                    continue
                stated = look_statement(field, locks[field].get(key) or "", subject.gender)
                if stated and priority + 1 > ranked.get(field, 0):
                    setattr(look, field, stated)
                    ranked[field] = priority + 1
        if owner != name:
            continue
        if age is not None and (beat or look.age is None):
            look.age = age
        clause = _TIME_PREFIX.sub("", clause)
        clothing = _WEARING.search(clause)
        if clothing:
            field, detail = "outfit", worn_phrase(clause) or clothing[1] or clothing[2]
        elif _HAIR.search(clause):
            field, detail = "hair", _description(clause, subject)
        elif _FACE.search(clause) and re.search(r"(?i)\b(?:had|has|with|was|is)\b|有", clause):
            field, detail = "face", _description(clause, subject)
        else:
            continue
        detail = look_statement(field, detail.strip(), subject.gender)
        if not detail:
            continue
        if priority > ranked.get(field, 0):
            ranked[field] = priority
            setattr(look, field, detail)
    return look


def local_scene_look(
    source: str,
    spec: PagePanelSpec,
    stage: str,
    evidence: dict[str, dict[str, str]],
    locks: dict[str, dict[str, str]],
) -> SceneLook:
    """Evidence stated near the panel's beat, even outside that one sentence.

    A panel beat is often only the action sentence ("she waits at the door"),
    while the character's face, hair or clothing was stated earlier or later
    in the same continuous scene. Text on either side counts until a scene
    jump. Distance in characters is not that boundary. An explicit time word
    in the quote's sentence still vetoes it.
    """
    look = SceneLook()
    beat = (spec.source_beat or "").strip()
    if not source or not beat:
        return look
    position = source.find(beat)
    if position < 0:
        return look
    end = position + len(beat)
    head = source[:position]
    previous = None
    for jump in _SCENE_JUMP.finditer(head):
        previous = jump.end()
    start = previous or 0
    tail = source[end:]
    jump = _SCENE_JUMP.search(tail)
    if jump:
        tail = tail[: jump.start()]
    window = source[start:end] + tail
    for field, entries in evidence.items():
        for key, quote in entries.items():
            if key.split("@")[0] not in {stage, "default"}:
                continue
            needle = (quote or "").strip(".。;；,，")
            if not needle or not quote_in_text(needle, window):
                continue
            sentence_at = -1
            for match in _SENTENCES.finditer(window):
                if quote_in_text(needle, match.group(0)):
                    sentence_at = match.start()
                    break
            if sentence_at < 0:
                continue
            hint = scene_time_at(source, start + sentence_at)
            if not timeline_accepts(spec.timeline, hint):
                continue
            value = look_statement(field, (locks.get(field) or {}).get(key, ""))
            if value:
                setattr(look, field, value)
    return look
