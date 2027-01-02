"""One camera view for drawing and inspecting a frozen comic shot."""

from __future__ import annotations

import re
from collections.abc import Callable
from string import ascii_uppercase

from core.agent.gates import is_pronoun_alias
from core.agent.panel_review import _inventory_name, _short_name
from core.agent.state import AgentState
from core.comic.visual_bible import canonical_stage_outfit
from core.schemas import ShotDecision

INSET_LAYOUT = re.compile(
    r"(?i)\b(?:inset|picture[- ]in[- ]picture|sub[- ]?panels?|split[- ](?:screen|panel)|"
    r"comic[- ]page|panel borders?|gutters?|collage|triptych|multi[- ](?:panel|scene))\b"
    r"|嵌格|分格|画格|漫画页|画中画|分屏"
)

# Older plans sometimes name an undifferentiated group as one person. Only
# match whole collective labels, never a singular bystander or named figure.
_COLLECTIVE = re.compile(
    r"(?i)\b(?:(?:a|the|anonymous|unnamed|distant|background|passing|other|"
    r"(?:crowd|group) of)\s+)*(?:crowd|bystanders|passers[- ]?by|onlookers|"
    r"spectators|pedestrians|extras|background (?:people|figures|group))\b"
    r"(?:\s*\((?:background|anonymous|unnamed|crowd)\))?"
    r"|(?:背景|远处|无名|一群)*(?:人群|众人|路人们|围观者们|群众)"
)
_JOIN = re.compile(r"(?i)[,，(（]|\s+[—–]\s+|\s+(?:with|and|plus|amid|among|alongside)\s+")
_LEADING_INSET_LABEL = re.compile(
    r"(?i)^\s*(?:an?\s+)?inset"
    r"(?:\s+(?:memory|flashback|scene|detail|panel|shot|view|tight|extreme|close(?:[- ]?up)?)){0,3}"
    r"\s*[:：-]\s*"
)
_BACKGROUND_EXTRA_GROUP = re.compile(
    r"(?i)^(?:(?:the|some|several|unnamed|anonymous|distant|background|other)\s+)*"
    r"(?:movers|workers|porters|servants|carriers|waiters|passengers|guards|soldiers|staff|crew)$"
    r"|^(?:背景|远处|无名|几名|几个)?(?:搬运夫|搬运工|工人|仆人们|侍者们|乘客们)$"
)
_ROLE_NOUN = re.compile(
    r"(?i)^(?:friends?|companions?|partners?|men|women|man|woman|boys?|girls?|"
    r"persons?|people|teachers?|doctors?|officers?|narrators?)$"
    r"|^(?:朋友|同伴|伙伴|先生|小姐|女士|男人|女人|男孩|女孩|孩子|老师|医生|旁白)$"
)


def _single_scene(text: str, groups: set[str]) -> str:
    """Remove the secondary view, not just its layout keyword."""
    if not INSET_LAYOUT.search(text) and not groups:
        return text
    clauses = [c for c in re.split(r"(?<=[.;。；\n])\s*", text) if c.strip()]
    parts = []
    for clause in clauses:
        labeled = _LEADING_INSET_LABEL.match(clause)
        if labeled:
            # "Inset memory:" is a scene label, not a second view. Keep the
            # visual action that follows it.
            clause = clause[labeled.end() :].strip()
            if not clause:
                continue
        layout = INSET_LAYOUT.search(clause)
        starts = [layout.start()] if layout else []
        if groups:
            for group in groups:
                if (pos := clause.casefold().find(group.casefold())) >= 0:
                    starts.append(pos)
            if crowd := _COLLECTIVE.search(clause):
                starts.append(crowd.start())
        if not starts:
            parts.append(clause)
            continue
        head = clause[: min(starts)]
        joins = list(_JOIN.finditer(head))
        if joins:
            head = head[: joins[-1].start()]
        elif layout and len(clauses) == 1:
            # Leading layout wrapper, e.g. "Inset: <the only action>".
            head = re.sub(r"(?i)^\s*(?:shows?|of|[:：-])\s*", "", clause[layout.end() :])
        else:
            head = ""
        if head.strip(" ,，"):
            parts.append(head.strip(" ,，"))
    return " ".join(parts).strip(" ;；")


def camera_view(shot: ShotDecision) -> ShotDecision:
    """Both inspectors still require every individual and reject extra figures."""
    groups = {
        name
        for name, p in shot.people.items()
        if _COLLECTIVE.fullmatch(name.strip())
        and not (p.focus or p.age is not None or p.face or p.hair or p.outfit)
    }
    bg_groups = {
        name
        for name, p in shot.people.items()
        if _BACKGROUND_EXTRA_GROUP.fullmatch(name.strip())
        and not (p.focus or p.face or p.hair or p.outfit)
    }
    drop_people = groups | bg_groups
    copied = shot.model_copy(deep=True)
    copied.action = _single_scene(copied.action, groups)
    copied.setting = _single_scene(copied.setting, groups)
    if drop_people:
        for field in ("people", "person_evidence", "evidence", "look_spans"):
            setattr(
                copied,
                field,
                {k: v for k, v in getattr(copied, field).items() if k not in drop_people},
            )
    for person in copied.people.values():
        person.outfit = canonical_stage_outfit(
            person.outfit,
            stage=person.stage,
            role=person.depicted_role or person.label,
        )
    return copied


_STAGE_SUFFIX = re.compile(r"@(?:child|teen|adult|elder|\d+)$", re.I)


def _bare_name(label: str) -> str:
    return _STAGE_SUFFIX.sub("", (label or "").strip()).strip()


def drawing_references(
    state: AgentState | None, shot: ShotDecision
) -> tuple[dict[str, str], Callable[[str], str]]:
    """Keep matching keys in review; translate identifiers only at the image boundary."""
    tags = {
        name: f"person {ascii_uppercase[i] if i < len(ascii_uppercase) else i + 1}"
        for i, name in enumerate(shot.people)
    }
    labels: set[str] = set()
    canonical: set[str] = set()
    for name, person in shot.people.items():
        bare = _bare_name(name)
        for item in (name, bare, _short_name(name), _short_name(bare)):
            if item:
                labels.add(item)
                canonical.add(item.casefold())
        if person.label:
            bare_lbl = _bare_name(person.label)
            for item in (person.label, bare_lbl):
                if item:
                    labels.add(item)
                    canonical.add(item.casefold())
    if state is not None:
        for row in [*state.characters, *state.bible.values()]:
            if _inventory_name(row.name, shot, state):
                labels.add(row.name)
                labels.update(row.aliases)
    refs: dict[str, str] = {}
    for label in labels:
        if not label:
            continue
        # Pronouns are skipped unless this panel's cast uses the pronoun as the
        # character's canonical name (e.g. the novelist catalogued as 他).
        if (
            is_pronoun_alias(label)
            and label not in shot.people
            and _bare_name(label) not in shot.people
        ):
            continue
        key = label.strip()
        if len(key) < 2 and key.casefold() not in canonical and key not in shot.people:
            continue
        if (
            len(key) == 1
            and not key.isascii()
            and key not in shot.people
            and key.casefold() not in canonical
        ):
            continue
        # Role nouns in narrative prose are not identifiers; replacing them
        # garbles quoted sentences. Distinctive names still become person tags.
        if _ROLE_NOUN.fullmatch(key) and key.casefold() not in canonical:
            continue
        if name := _inventory_name(label, shot, state):
            refs[key.casefold()] = tags[name]
            bare_key = _bare_name(key)
            if bare_key and bare_key.casefold() != key.casefold():
                refs.setdefault(bare_key.casefold(), tags[name])
            if key.isascii() and len(key) <= 2:
                refs[f"{key.casefold()}."] = tags[name]

    # One substitution pass: a short alias cannot overwrite a longer key
    # or turn the tag just emitted for another subject into its own.
    # Match optional @stage suffixes directly so Name@teen becomes person X
    # in one step rather than losing the name or leaving a dangling stage tag.
    stage_opt = r"(?:@(?:child|teen|adult|elder|\d+))?"
    patterns = [
        rf"(?<!\w){re.escape(label)}{stage_opt}(?!\w)"
        if label.isascii()
        else rf"{re.escape(label)}{stage_opt}"
        for label in sorted(refs, key=len, reverse=True)
    ]
    identifiers = re.compile("|".join(patterns), re.I) if patterns else None

    possessive = re.compile(r"(?:她的|他的|她|他)$")

    def neutral(text: str) -> str:
        blob = text or ""
        # English "old约翰" / "old 约翰" is a planner spelling of 老约翰.
        for name in tags:
            if name.startswith("老") and len(name) > 1:
                given = name[1:]
                if given:
                    blob = re.sub(rf"(?i)\bold\s*{re.escape(given)}", name, blob)
        if not identifiers:
            rewritten = blob
            rewritten = re.sub(
                r"(person [A-Z])@(?:child|teen|adult|elder|\d+)\b",
                r"\1",
                rewritten,
                flags=re.I,
            )
            return re.sub(r"@(?:child|teen|adult|elder)\b", "", rewritten, flags=re.I)
        pieces = []
        last = 0
        for match in identifiers.finditer(blob):
            start = match.start()
            prefix = blob[last:start]
            matched = match.group(0)
            base_matched = _bare_name(matched)
            tag = refs.get(matched.casefold()) or refs.get(base_matched.casefold()) or matched
            if not base_matched.isascii():
                held = possessive.search(prefix)
                if held:
                    prefix = prefix[: held.start()]
                    if prefix and not prefix[-1].isspace():
                        tag = f" {tag}"
                    end = match.end()
                    trailing = blob[end] if end < len(blob) else ""
                    if trailing and not trailing.isspace() and trailing not in "。．，,;；":
                        tag = f"{tag} "
            pieces.append(prefix)
            pieces.append(tag)
            last = match.end()
        pieces.append(blob[last:])
        rewritten = "".join(pieces)
        rewritten = re.sub(
            r"(person [A-Z])@(?:child|teen|adult|elder|\d+)\b",
            r"\1",
            rewritten,
            flags=re.I,
        )
        return re.sub(r"@(?:child|teen|adult|elder)\b", "", rewritten, flags=re.I)

    return tags, neutral
