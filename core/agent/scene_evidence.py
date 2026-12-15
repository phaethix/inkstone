"""Ground a planned shot and its appearance details in source passages."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.agent.staging import BODY, Subject, time_hint, young_role
from core.comic.visual_bible import _age_from_text, _stage_for_age
from core.schemas import PagePanelSpec

_SENTENCES = re.compile(r"[^。！？.!?;；\n]+[。！？.!?;；]?")
_WORD = re.compile(r"[a-z]{4,}|[\u3400-\u9fff]{2}", re.I)
_WEARING = re.compile(
    r"(?i)\b(?:wears?|wore|wearing|dressed in|clad in)\s+([^,;.?!]+)|"
    r"(?:身穿|穿着|穿了|穿上|披着|身着|戴着)([^，。；！？]+)"
)
_WORN_TAIL = re.compile(r"(?i)\s+\b(?:in|on|at|with|by|beside|near)\b.*$")
_HAIR = re.compile(r"(?i)\bhair\b|头发|发丝|短发|长发|卷发|辫子|发髻")
_FACE = re.compile(
    r"(?i)\b(?:face|eyes|freckles|cheeks|jaw|nose|chin|scar)\b|脸|面庞|眼睛|雀斑|下巴|疤"
)
_TIME_PREFIX = re.compile(
    r"(?i)^(?:today|now|back then|years ago)\s+|^(?:当年|当时|如今|现在|那时)"
)


def source_beat(source: str, spec: PagePanelSpec) -> str:
    if (
        spec.source_beat.strip()
        and spec.source_beat in source
        and time_hint(spec.source_beat) in {"", spec.timeline}
    ):
        return spec.source_beat
    words = set(_WORD.findall(spec.action.lower())) - {"with", "from", "into", "that", "this"}
    body = BODY.search(spec.action)
    scored = []
    for match in _SENTENCES.finditer(source):
        sentence = match[0].strip()
        if time_hint(sentence) not in {"", spec.timeline}:
            continue
        if any(line and line.strip() in sentence for line in (spec.caption, spec.dialogue)):
            return sentence
        score = len(words.intersection(_WORD.findall(sentence.lower())))
        if body and BODY.search(sentence) and young_role(sentence):
            if young_role(spec.action) or young_role(spec.lettering_notes):
                score += 2
            elif score:
                score += 1
        if score >= 2:
            scored.append((score, sentence))
    if not scored:
        return ""
    scored.sort(reverse=True)
    return scored[0][1] if len(scored) == 1 or scored[0][0] > scored[1][0] else ""


@dataclass
class SceneLook:
    age: int | None = None
    face: str = ""
    hair: str = ""
    outfit: str = ""


def worn_phrase(text: str) -> str:
    """The clothing a sentence says someone wears, without a trailing place."""
    match = _WEARING.search(text or "")
    if match is None:
        return ""
    return _WORN_TAIL.sub("", (match.group(1) or match.group(2) or "")).strip()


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
        for clause in re.split(r"[,，]|\s+(?:and|while|but)\s+", sentence, flags=re.I):
            clause = clause.strip()
            when = time_hint(clause) or when
            if when != spec.timeline:
                continue
            mentioned = [name for name, person in known.items() if person.mentioned(clause)]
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
        age = _age_from_text(clause)
        if age is not None and stage and _stage_for_age(age) != stage:
            continue
        priority = 3 if beat else 1
        for field, entries in evidence.items():
            for key, quote in entries.items():
                if key.split("@")[0] not in {stage, "default"} or quote.strip(".。") not in clause:
                    continue
                if locks[field].get(key) and priority + 1 > ranked.get(field, 0):
                    setattr(look, field, locks[field][key])
                    ranked[field] = priority + 1
        if owner != name:
            continue
        if age is not None and (beat or look.age is None):
            look.age = age
        clause = _TIME_PREFIX.sub("", clause)
        clothing = _WEARING.search(clause)
        if clothing:
            field, detail = "outfit", clothing[1] or clothing[2]
        elif _HAIR.search(clause):
            field, detail = "hair", _description(clause, subject)
        elif _FACE.search(clause) and re.search(r"(?i)\b(?:had|has|with|was|is)\b|有", clause):
            field, detail = "face", _description(clause, subject)
        else:
            continue
        if priority > ranked.get(field, 0):
            ranked[field] = priority
            setattr(look, field, detail.strip())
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
    while the character's face, hair or clothing was stated a paragraph earlier
    in the same continuous scene. A 2,000-character local window is still that
    scene; an explicit time word in the quote's sentence still vetoes it.
    """
    look = SceneLook()
    beat = (spec.source_beat or "").strip()
    if not source or not beat:
        return look
    position = source.find(beat)
    if position < 0:
        return look
    window = source[max(0, position - 2000) : position + len(beat)]
    for field, entries in evidence.items():
        for key, quote in entries.items():
            if key.split("@")[0] not in {stage, "default"}:
                continue
            needle = (quote or "").strip(".。;；,，")
            if not needle:
                continue
            at = window.casefold().find(needle.casefold())
            if at < 0:
                continue
            sentence = ""
            for match in _SENTENCES.finditer(window):
                if match.start() <= at <= match.end():
                    sentence = match.group(0)
                    break
            hint = time_hint(sentence)
            if hint and hint != spec.timeline:
                continue
            value = (locks.get(field) or {}).get(key, "")
            if value:
                setattr(look, field, value)
    return look
