"""Compare prompt and reviewer observations against a frozen panel cast."""

from __future__ import annotations

import re

from pydantic import BaseModel

from core.agent.staging import YOUNG
from core.comic.visual_bible import _age_from_text, _stage_for_age
from core.schemas import PanelPerson


class VisiblePerson(BaseModel):
    name: str = ""
    apparent_stage: str | None = None
    apparent_age: int | str | None = None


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
            named = [name for name in cast if _mentions(item, name)]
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


def _age_range(text: str) -> tuple[int, int] | None:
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


def appearance_conflict(person: PanelPerson, visible: VisiblePerson) -> str:
    stage = (visible.apparent_stage or "").casefold().strip()
    if stage in {*YOUNG, "adult", "elder"} and person.stage and stage != person.stage:
        return "stage"
    ages = _age_range(str(visible.apparent_age))
    if ages:
        low, high = ages
        if person.age is not None and not low <= person.age <= high:
            return "age"
        if person.stage and person.age is None:
            expected = "adult" if person.stage == "elder" else person.stage
            if not any(_stage_for_age(age) == expected for age in range(low, high + 1)):
                return "stage"
    return ""


def _mentions(text: str, name: str) -> bool:
    if name.isascii():
        return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I))
    return name.casefold() in text.casefold()


def observed_people(text: str, cast: dict[str, PanelPerson]):
    for part in _positive_clauses(text):
        names = [name for name in cast if _mentions(part, name)]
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
    for name, person in cast.items():
        blocks = [
            block for block in identities if re.match(rf"{re.escape(name)}(?=\s|;|$)", block, re.I)
        ]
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


def has_unplanned_text(text: str, readable: list[str], required: set[str]) -> bool:
    lines = list(readable)
    for clause in _positive_clauses(text):
        if re.search(r"(?i)\b(?:unreadable|illegible|indecipherable)\b|不可读", clause):
            continue
        if not re.search(
            r"(?i)\b(?:readable|legible|caption|inscription|sentence|text reads|words read)\b"
            r"|可读|字幕|写着|清晰的文字",
            clause,
        ):
            continue
        quoted = re.findall(r"""["“「']([^"”」']+)["”」']""", clause)
        if not quoted and not readable:
            return True
        lines.extend(quoted)
    return any(line.strip() and line.strip() not in required for line in lines)
