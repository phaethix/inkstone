"""Bind action phrases to cast members before rendering a panel."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.comic.visual_bible import _age_from_text, infer_stage_from_text, stage_for_grounded_age

YOUNG = {"child", "teen"}
_NOUN = (
    r"\b(?:schoolgirl|schoolboy|girl|boy|child|kid|son|daughter|teen(?:ager|age)?|adolescent|"
    r"adult|woman|man|mother|father|elderly)\b|女孩|男孩|儿子|女儿|儿童|孩子|少女|少年|成人|成年|女人|男人|母亲|父亲"
)
_AGE = (
    r"\b\d{1,3}(?:[ -]years?[ -]old|\s*y/?o)\b|\baged?\s+\d{1,3}\b|"
    r"\b(?:is|was|turns|turned|at age)\s+\d{1,3}\b(?=\s*[,.;:!?)]|$)|"
    r"(?:\d{1,3}|[一二三四五六七八九十]{1,3})\s*岁"
)
_AGE_LABEL = re.compile(
    r"(?i)\b(?:about\s+)?\d{1,3}[-\s]?(?:year|yr)s?[-\s]?old\b"
    r"|\b\d{1,3}\s*(?:y/o|yo)\b"
    r"|\d{1,3}\s*岁|[一二三四五六七八九十]{1,3}\s*岁"
)
_CUE = re.compile(rf"(?P<age>{_AGE})(?:\s*的?\s*(?P<who>{_NOUN}))?|{_NOUN}", re.I)
_FEMALE = re.compile(r"girl|daughter|woman|mother|女|母", re.I)
_MALE = re.compile(r"boy|son|man|father|男|少年|儿子|父", re.I)
_ADULT_ROLE = re.compile(r"\b(?:mother|father|parent|widow|widower)\b|母亲|父亲|寡妇", re.I)
_PAST = re.compile(
    r"\b(?:flashback|years (?:ago|earlier)|back then|in the past|as a child|formerly|"
    r"in childhood|at (?:their|our|the) first meeting|when (?:they|we) first met)\b"
    r"|闪回|回忆|年前|当年|那时|当时|从前|初见|初次见|第一次见|小时候",
    re.I,
)
_PRESENT = re.compile(r"\b(?:present(?:-day)?|now|today|currently)\b|现在|如今|今天|当下", re.I)
BODY = re.compile(
    r"(?i)\b(?:face|head|cheeks?|eyes?|lips?|hands?|knuckles?|fingers?|thumbs?|palms?|"
    r"arms?|feet|profile)\b"
    r"|(?<!half-)(?<!full-)\bbody\b"
    r"|脸庞?|面孔|双眼|眼睛|手指|指关节|手掌|小手|双手|拇指|手部|身体|身躯"
)


def body_part_visible(text: str) -> bool:
    """True when the framed action itself shows a body or body part."""
    return bool(BODY.search(text or ""))


_ROLE = re.compile(
    r"(?i)\b(?:schoolgirl|schoolboy|girl|boy|child|kid|son|daughter|teen(?:ager)?|adolescent)\b"
    r"|小?女孩|小?男孩|儿子|女儿|儿童|孩子|少女|少年"
)
_ROLES = {
    "孩子": "child",
    "儿童": "child",
    "kid": "child",
    "男孩": "boy",
    "女孩": "girl",
    "儿子": "son",
    "女儿": "daughter",
    "schoolboy": "boy",
    "schoolgirl": "girl",
    "少年": "teen",
    "少女": "teen",
    "teenager": "teen",
    "adolescent": "teen",
}


def young_role(text: str) -> str:
    match = _ROLE.search(text)
    if not match:
        return ""
    token = match[0].lower().lstrip("小")
    return _ROLES.get(token, token)


def visual_name(name: str) -> str:
    """A stable display label without a scene-specific age written into it.

    Source-unnamed people are often labelled by an age in the first scene
    ("13-year-old girl"). That label must not keep describing them as 13 in a
    later panel. The explicit stage/timeline fields carry the current age.
    """
    cleaned = _AGE_LABEL.sub(" ", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_·,，。;；")
    return cleaned or (name or "").strip()


def mentions(text: str, name: str) -> bool:
    if not name:
        return False
    if name.isascii():
        return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I))
    return name.casefold() in text.casefold()


@dataclass
class Subject:
    names: list[str]
    gender: str
    role: str
    stages: set[str]
    explicit: str
    default: str

    def mentioned(self, text: str) -> bool:
        return any(mentions(text, name) for name in self.names)


def _body_owner(text: str, token: str) -> str:
    for match in BODY.finditer(text):
        before, after = text[: match.start()], text[match.end() :]
        if re.match(r"\s+(?:is\s+)?(?:not shown|hidden|off.screen)", after, re.I):
            continue
        if re.search(rf"{re.escape(token)}(?:['’]s|的)\s*[^,.;，。；'’的]{{0,28}}$", before, re.I):
            return match[0]
        if re.match(rf"\s+of\s+(?:the\s+|a\s+)?{re.escape(token)}\b", after, re.I):
            return match[0]
    return ""


_PRONOUN_POSSESSIVE = re.compile(r"(?i)\b(her|hers|his|their)\s+(?:[a-z][a-z'-]*\s+){0,3}$")
_ZH_PRONOUN_POSSESSIVE = re.compile(r"(?<!其)(她|他)的?[^\s，。；,.;:：]{0,8}$")
_BARE_PRONOUN = re.compile(
    r"(?i)\b(she|he|her|him|his|hers|they|them|their)\b|(?<!其)(她|他)(?!们)"
)


def _possessive_pronoun(before: str) -> str | None:
    """Gender of a pronoun that owns the body word after ``before``, or '' for their.

    ``None`` means no possessive pronoun. A role word such as "child's fingers"
    is not a pronoun and stays with that role.
    """
    match = _PRONOUN_POSSESSIVE.search(before or "")
    if match:
        word = match.group(1).lower()
        if word in {"her", "hers"}:
            return "female"
        if word == "his":
            return "male"
        return ""
    zh = _ZH_PRONOUN_POSSESSIVE.search(before or "")
    if zh:
        return "female" if zh.group(1) == "她" else "male"
    return None


def _pronoun_body(text: str) -> tuple[str, str] | None:
    """The first visible body part a pronoun possesses in the shot, with its gender."""
    for match in BODY.finditer(text or ""):
        after = text[match.end() :]
        if re.match(r"\s+(?:is\s+)?(?:not shown|hidden|off.screen)", after, re.I):
            continue
        gender = _possessive_pronoun(text[: match.start()])
        if gender is None:
            continue
        return gender, match.group(0)
    return None


def _listed_for_pronoun(known: dict[str, Subject], listed: set[str], gender: str) -> str:
    """The one listed person a pronoun can name. Ambiguous pronouns name nobody."""
    exact: list[str] = []
    unknown: list[str] = []
    for name in listed:
        subject = known.get(name)
        if subject is None:
            continue
        if not gender:
            exact.append(name)
            continue
        if subject.gender == gender:
            exact.append(name)
        elif subject.gender in {"", "unknown"}:
            unknown.append(name)
    if len(exact) == 1:
        return exact[0]
    if not exact and len(unknown) == 1:
        return unknown[0]
    return ""


def pronoun_refers_to(action: str, name: str, known: dict[str, Subject], listed: set[str]) -> bool:
    """True when ``action`` refers to this listed person by an unambiguous pronoun.

    The shot may be written in another language than the character's name. "her"
    still names the one listed woman; it does not have to repeat her name.
    """
    if name not in listed or name not in known:
        return False
    for match in _BARE_PRONOUN.finditer(action or ""):
        token = (match.group(1) or match.group(2) or "").lower()
        if token in {"she", "her", "hers"} or token == "她":
            gender = "female"
        elif token in {"he", "him", "his"} or token == "他":
            gender = "male"
        else:
            gender = ""
        if _listed_for_pronoun(known, listed, gender) == name:
            return True
    return False


def depicted_subjects(
    action: str, notes: str, beat: str, listed: set[str], known: dict[str, Subject]
) -> dict[str, tuple[str, str]]:
    """Match body owners before assigning ages. A role without an owner remains a person.

    A body part possessed by someone else is that person's detail. It does not
    replace the person the shot is about, including a listed person the action
    only calls "her" or "his".
    """
    depicted = {}
    body = BODY.search(action)
    for name, subject in known.items():
        for alias in [*subject.names, subject.role]:
            if alias and mentions(action, alias) and (focus := _body_owner(action, alias)):
                depicted[name] = ("", focus)
                break
    cues = []
    for text in (action, notes, beat):
        if text != action and (
            not body
            or any(focus for _, focus in depicted.values())
            or any(focus for _, focus in cues)
        ):
            break
        for match in _ROLE.finditer(text):
            token = match[0]
            focus = _body_owner(text, token)
            if (
                text == action
                and not focus
                and re.search(
                    r"(?i)\b(?:portrait|close[- ]?up|focus)(?: of| on)? (?:a |the )?$",
                    text[: match.start()],
                )
            ):
                focus = "portrait"
            if text != action and not focus and not (text == beat and body and BODY.search(beat)):
                continue
            if text == beat and body and not focus:
                focus = body[0]
            if not focus and re.match(r"['’]s\b|的", text[match.end() :]):
                continue
            adjacent = [
                name
                for name, subject in known.items()
                if _adjacent(subject, text[: match.start()], text[match.end() :])
            ]
            if len(adjacent) == 1:
                depicted[adjacent[0]] = (young_role(token), focus)
                continue
            cues.append((young_role(token), focus))
    for role, focus in dict.fromkeys(cues):
        gender = (
            "female" if role in {"girl", "daughter"} else "male" if role in {"boy", "son"} else ""
        )
        candidates = {}
        for name, subject in known.items():
            own = young_role(subject.role) or young_role(name)
            if name in depicted and depicted[name][0] == "" and depicted[name][1] and not own:
                continue
            if gender and subject.gender not in {gender, "unknown"}:
                continue
            if _ADULT_ROLE.search(subject.role) and not _body_owner(beat, name):
                continue
            if own and role in {"daughter", "son"} and own in {"daughter", "son"} and role != own:
                continue
            named = subject.mentioned(beat)
            supported = (
                subject.default in YOUNG or subject.stages & YOUNG or subject.explicit in YOUNG
            )
            if not (
                own
                or supported
                or _body_owner(beat, name)
                or (name in listed and not subject.stages and not focus)
            ):
                continue
            candidates[name] = (
                bool(_body_owner(beat, name)),
                bool(named and (own or supported or _body_owner(beat, name))),
                bool(focus and own and own in {"son", "daughter", "child"}),
                bool(name in listed and supported),
                own == role,
                bool(own),
                bool(supported),
                named,
                name in listed,
            )
        highest = max(candidates.values(), default=None)
        best = [key for key, rank in candidates.items() if rank == highest]
        owner = best[0] if len(best) == 1 else role
        depicted[owner] = (role, focus or depicted.get(owner, ("", ""))[1])
    # A pronoun-owned body part is the listed person's shot. Resolve it after
    # role cues so "the girl's face ... her eyes" stays that girl, while
    # "her face ... the child's fingers" still keeps both people.
    owned = _pronoun_body(action)
    if owned and (owner := _listed_for_pronoun(known, listed, owned[0])):
        role, previous = depicted.get(owner, ("", ""))
        if not previous:
            depicted[owner] = (role, owned[1])
    if body and not depicted:
        for text in (notes, beat):
            for name, subject in known.items():
                if any(_body_owner(text, alias) for alias in subject.names if alias):
                    depicted[name] = ("", body[0])
            if depicted:
                break
    return depicted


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
    subjects: dict[str, Subject],
    noun: str,
    stage: str,
    before: str,
    after: str,
    *,
    age_stated: bool = False,
) -> list[str]:
    named = [key for key, person in subjects.items() if _adjacent(person, before, after)]
    if named:
        return named
    gender = "female" if _FEMALE.search(noun) else "male" if _MALE.search(noun) else ""
    matching = {
        key: person
        for key, person in subjects.items()
        if (not gender or person.gender in {gender, "unknown"})
        # A plan label does not outrank an age this moment states. A bare
        # role noun still must not pull an explicitly labeled person off
        # that label.
        and (age_stated or not person.explicit or person.explicit == stage)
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
    action: str, subjects: dict[str, Subject], depicted: dict[str, tuple[str, str]] | None = None
) -> dict[str, tuple[str | None, int | None]]:
    """Resolve all subjects together. A tie suppresses conflicting shared locks."""
    assigned: dict[str, tuple[str | None, int | None]] = {}
    uncertain: set[str] = set()
    for match in _CUE.finditer(action):
        before, after = action[: match.start()], action[match.end() :]
        if not match["age"] and re.match(r"['’]s\b|的", after) and not BODY.search(after[:32]):
            continue
        noun = (match["who"] or ("" if match["age"] else match[0])).casefold()
        age = _cue_age(match["age"] or "")
        stage = stage_for_grounded_age(age) if age is not None else infer_stage_from_text(noun)
        if not stage:
            if noun == "teenage":
                stage = "teen"
            else:
                stage = "child" if young_role(noun) else "adult"
        role = young_role(noun)
        owners = [name for name, (token, _) in (depicted or {}).items() if role and token == role]
        candidates = owners or _candidates(
            subjects, noun, stage, before, after, age_stated=age is not None
        )
        if len(candidates) != 1:
            if stage in YOUNG:
                uncertain.update(candidates)
            continue
        key = candidates[0]
        explicit = subjects[key].explicit
        if explicit and explicit != stage and age is None:
            continue
        if key not in assigned or age is not None:
            assigned[key] = (stage, age)
    for key, person in subjects.items():
        fallback = None if key in uncertain else person.default
        assigned.setdefault(key, (person.explicit or fallback, None))
    return assigned
