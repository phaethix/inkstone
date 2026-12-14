"""Bind action phrases to cast members before rendering a panel."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.comic.visual_bible import _age_from_text, _stage_for_age, infer_stage_from_text

YOUNG = {"child", "teen"}
_NOUN = (
    r"\b(?:schoolgirl|schoolboy|girl|boy|child|kid|teen(?:ager|age)?|adolescent|"
    r"adult|woman|man|mother|father|elderly)\b|女孩|男孩|儿童|孩子|少女|少年|成人|成年|女人|男人|母亲|父亲"
)
_AGE = (
    r"\b\d{1,3}(?:[ -]years?[ -]old|\s*y/?o)\b|\baged?\s+\d{1,3}\b|"
    r"\b(?:is|was|turns|turned|at age)\s+\d{1,3}\b(?=\s*[,.;:!?)]|$)|"
    r"(?:\d{1,3}|[一二三四五六七八九十]{1,3})\s*岁"
)
_CUE = re.compile(rf"(?P<age>{_AGE})(?:\s*的?\s*(?P<who>{_NOUN}))?|{_NOUN}", re.I)
_FEMALE = re.compile(r"girl|woman|mother|女|母", re.I)
_MALE = re.compile(r"boy|man|father|男|少年|父", re.I)
_ADULT_ROLE = re.compile(r"\b(?:mother|father|parent|widow|widower)\b|母亲|父亲|寡妇", re.I)
_PAST = re.compile(
    r"\b(?:flashback|years ago|back then|in the past|as a child|formerly|in childhood)\b"
    r"|闪回|回忆|多年前|当年|那时|从前",
    re.I,
)
_PRESENT = re.compile(r"\b(?:present(?:-day)?|now|today|currently)\b|现在|如今|今天|当下", re.I)


@dataclass
class Subject:
    names: list[str]
    gender: str
    role: str
    stages: set[str]
    explicit: str
    default: str


def time_hint(text: str) -> str:
    if _PAST.search(text):
        return "past"
    return "present" if _PRESENT.search(text) else ""


def _adjacent(subject: Subject, before: str, after: str) -> bool:
    for name in subject.names:
        if not name:
            continue
        token = re.escape(name)
        if name.isascii():
            token = rf"(?<!\w){token}(?!\w)"
        if re.search(
            rf"{token}\s*[,，(（:]?\s*(?:(?:is|was|as|at|now|still|then|a|an|the)\s+|是|才)*$",
            before,
            re.I,
        ) or re.match(rf"^\s*[:的]?\s*{token}", after, re.I):
            return True
    return False


def _candidates(
    subjects: dict[str, Subject], noun: str, stage: str, before: str, after: str
) -> list[str]:
    named = [key for key, person in subjects.items() if _adjacent(person, before, after)]
    if named:
        return named
    gender = "female" if _FEMALE.search(noun) else "male" if _MALE.search(noun) else ""
    matching = {
        key: person
        for key, person in subjects.items()
        if (not gender or person.gender in {gender, "unknown"})
        and (not person.explicit or person.explicit == stage)
        and not (stage in YOUNG and _ADULT_ROLE.search(person.role))
    }
    roles = [key for key, person in matching.items() if noun and noun in person.role.casefold()]
    if roles:
        return roles
    supported = [
        key for key, person in matching.items() if stage in person.stages or stage == person.default
    ]
    if supported:
        return supported
    if stage in YOUNG:
        young = [key for key, person in matching.items() if person.stages & YOUNG]
        if young:
            return young
    return list(matching)


def _cue_age(phrase: str) -> int | None:
    if not phrase:
        return None
    age = _age_from_text(phrase)
    if age is None and (number := re.search(r"\d+", phrase)):
        age = int(number[0])
    return age


def named_ages(source: str, names: dict[str, list[str]]) -> dict[str, int]:
    """Prefer the subject of an age statement to bystanders in its context window."""
    ages = {}
    for sentence in re.split(r"[.!?;。！？；\n]", source):
        if time_hint(sentence) == "past":
            continue
        for match in re.finditer(_AGE, sentence, re.I):
            age = _cue_age(match[0])
            if age is None:
                continue
            before, after = sentence[: match.start()], sentence[match.end() :]
            owners = []
            for key, aliases in names.items():
                for name in aliases:
                    if not name or (len(name) == 1 and name.isascii()):
                        continue
                    token = re.escape(name)
                    if name.isascii():
                        token = rf"\b{token}\b"
                    if re.search(
                        rf"{token}[,， ]*(?:(?:is|now|today|turns|aged|about)\s+|今年|今天|现在)*$",
                        before,
                        re.I,
                    ) or re.match(rf"^\s*的?{token}", after, re.I):
                        owners.append(key)
                        break
            if len(owners) == 1:
                ages[owners[0]] = age
    return ages


def bind_stages(
    action: str, subjects: dict[str, Subject]
) -> dict[str, tuple[str | None, int | None]]:
    """Resolve all subjects together. A tie suppresses conflicting shared locks."""
    assigned: dict[str, tuple[str | None, int | None]] = {}
    uncertain: set[str] = set()
    for match in _CUE.finditer(action):
        before, after = action[: match.start()], action[match.end() :]
        if not match["age"] and re.match(r"['’]s\b|的", after):
            continue
        noun = (match["who"] or ("" if match["age"] else match[0])).casefold()
        age = _cue_age(match["age"] or "")
        stage = _stage_for_age(age) if age is not None else infer_stage_from_text(noun)
        if not stage:
            if noun == "teenage":
                stage = "teen"
            else:
                stage = "child" if noun in {"女孩", "男孩", "孩子", "kid"} else "adult"
        candidates = _candidates(subjects, noun, stage, before, after)
        if len(candidates) != 1:
            if stage in YOUNG:
                uncertain.update(candidates)
            continue
        key = candidates[0]
        explicit = subjects[key].explicit
        if explicit and explicit != stage:
            continue
        if key not in assigned or age is not None:
            assigned[key] = (stage, age)
    for key, person in subjects.items():
        fallback = None if key in uncertain else person.default
        assigned.setdefault(key, (person.explicit or fallback, None))
    return assigned
