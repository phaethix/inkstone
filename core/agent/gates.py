"""Human gates for the director loop.

A gate is a product rule that stops the director from shipping something a
human has not settled. Three gates exist, and each one blocks a concrete
action instead of merely advising the model:

- **alias gate** — two cast names where one contains the other (``祥子`` /
  ``骆驼祥子``) are ambiguous. The bible stage may resolve a high-confidence
  merge; everything else waits for ``resolve_alias``, which a human answers
  through ``ask_user``. Export is refused while a pair is undecided.
- **review gate** — with ``--require-review``, every drawn panel must be
  looked at before export. The vision review is the inspectable evidence; a
  panel that was never reviewed is not known to match the cast.
- **completeness gate** — a planned panel that was never drawn is a hole in
  the book, so export refuses instead of silently skipping it. The fixed
  pipeline can skip policy-rejected pages; the director must say so.

Gates are recomputed from the checkpoint, so a resumed run re-derives the same
verdict instead of trusting a stale flag. The verdict is stored in
``state.gates`` because ``inkstone eval`` and a human reading the run need it.
"""

from __future__ import annotations

import re
import unicodedata

from core.agent.budget import review_coverage
from core.agent.state import AgentState, AliasCandidate, AliasDecision, BibleCharacter, now_iso
from core.comic.identity import kinship_possessive_pair
from core.comic.visual_bible import (
    blocked_bible_alias,
    identities_compatible,
    infer_gender,
    infer_narrative_function,
    is_pronoun_character_alias,
    narrator_variant_name,
    singleton_narrator_identity,
)
from core.schemas import CharacterAsset

_STRIP = re.compile(r"[\s·・‐-—–_,，。.、:：;；'\"“”‘’()（）\[\]【】<>《》/\\|]+")
# Honorifics and role prefixes that do not make a name a different person when
# they are the only difference. ``老福贵`` still contains ``福贵`` and stays a
# candidate; this only removes the prefix before comparison.
_HONORIFIC = re.compile(r"^(老|小|阿|大|二|三|四|五|六|七|八|九|十)")
_CLASSMATE_LABEL = re.compile(r"同学|classmate", re.I)
_NARRATOR_LABEL = re.compile(r"(?i)叙述者|陌生女人|narrator|letter[_\s-]?writer")


def _classmate_label(name: str) -> bool:
    return bool(_CLASSMATE_LABEL.search(name or ""))


def _narrator_label(name: str) -> bool:
    return bool(_NARRATOR_LABEL.search(name or ""))


def _classmate_isolated(alias: str, row_name: str) -> bool:
    """A classmate is never the narrator, and the narrator is never a classmate."""
    alias_classmate = _classmate_label(alias)
    row_classmate = _classmate_label(row_name)
    if alias_classmate and not row_classmate:
        return True
    if alias_classmate and _narrator_label(row_name):
        return True
    if row_classmate and _narrator_label(alias):
        return True
    return False


_PRONOUN_NAMES = {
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


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "")
    return _STRIP.sub("", text).casefold()


def _comparable(name: str) -> str:
    return _HONORIFIC.sub("", normalize_name(name))


def is_pronoun_alias(name: str) -> bool:
    """A pronoun identifies whoever the current clause points at, not a person."""
    return normalize_name(name) in _PRONOUN_NAMES or is_pronoun_character_alias(name)


def find_alias_candidates(names: list[str]) -> list[AliasCandidate]:
    """Name pairs where one comparable form contains the other.

    This is deliberately conservative: a single-character name is never a
    candidate (``R`` appears in half the alphabet), and a pair that is only an
    honorific apart is skipped. The result is advisory until resolved — the
    point is to surface the ambiguity, not to guess.
    """
    cleaned = [name.strip() for name in names if name and name.strip()]
    found: list[AliasCandidate] = []
    seen: set[tuple[str, str]] = set()
    for index, left in enumerate(cleaned):
        for right in cleaned[index + 1 :]:
            if is_pronoun_alias(left) or is_pronoun_alias(right):
                continue
            if kinship_possessive_pair(left, right):
                continue
            key = tuple(sorted((normalize_name(left), normalize_name(right))))
            if not all(key) or key in seen:
                continue
            left_key, right_key = _comparable(left), _comparable(right)
            if not left_key or not right_key or left_key == right_key:
                continue
            short_name, long_name = (
                (left, right) if len(left_key) < len(right_key) else (right, left)
            )
            short_key, long_key = _comparable(short_name), _comparable(long_name)
            if len(short_key) < 2 or short_key not in long_key:
                continue
            seen.add(key)
            found.append(
                AliasCandidate(
                    alias=short_name,
                    canonical=long_name,
                    reason=f"{short_name!r} is contained in {long_name!r}",
                    confidence="human",
                )
            )
    return found


def merge_alias_candidates(
    existing: list[AliasCandidate],
    fresh: list[AliasCandidate],
) -> list[AliasCandidate]:
    """Keep decisions, add new undecided pairs, and never duplicate a pair."""
    decided = {
        (normalize_name(item.alias), normalize_name(item.canonical)): item for item in existing
    }
    out = list(existing)
    seen = set(decided)
    for candidate in fresh:
        key = (normalize_name(candidate.alias), normalize_name(candidate.canonical))
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    return out


def resolve_alias(
    state: AgentState,
    *,
    alias: str,
    canonical: str,
    decision: str,
    reason: str = "",
) -> str:
    """Apply one alias decision to the checkpoint and return an observation."""
    if decision not in {"merge", "keep"}:
        return "resolve_alias decision must be 'merge' or 'keep'"
    pair = {normalize_name(alias), normalize_name(canonical)}
    match = None
    for candidate in state.pending_alias_candidates():
        if {normalize_name(candidate.alias), normalize_name(candidate.canonical)} == pair:
            match = candidate
            break
    if match is None:
        pending = ", ".join(
            f"{item.alias}/{item.canonical}" for item in state.pending_alias_candidates()
        )
        if not pending:
            return "no alias pair is waiting for a decision"
        return f"unknown alias pair {alias}/{canonical}; pending: {pending}"

    match.decision = decision  # type: ignore[assignment]
    state.alias_decisions.append(
        AliasDecision(
            alias=match.alias,
            canonical=match.canonical,
            decision=decision,  # type: ignore[arg-type]
            reason=reason.strip(),
            at=now_iso(),
        )
    )
    if decision == "merge":
        # Merge in the candidate's own orientation: that is the pair the plan
        # and the prompts already refer to.
        apply_merge(state, match.alias, match.canonical)
        refresh_gates(state)
        return f"merged {match.alias} into {match.canonical}"
    prune_blocked_aliases(state)
    refresh_gates(state)
    return f"kept {match.alias} and {match.canonical} separate"


def _character_index(state: AgentState, name: str) -> int | None:
    key = normalize_name(name)
    for index, character in enumerate(state.characters):
        if normalize_name(character.name) == key:
            return index
    return None


def _row_key(state: AgentState, name: str) -> str | None:
    key = normalize_name(name)
    for row_key in state.bible:
        if normalize_name(row_key) == key:
            return row_key
    return None


def _add_aliases(row: BibleCharacter, *names: str) -> None:
    for name in names:
        cleaned = (name or "").strip()
        if not cleaned or cleaned in row.aliases:
            continue
        if blocked_bible_alias(
            cleaned,
            owner_name=row.name,
            owner_role=row.role,
            owner_function=row.narrative_function,
            owner_aliases=row.aliases,
        ):
            continue
        row.aliases.append(cleaned)


def _row_from_character(character, canonical: str, alias: str) -> BibleCharacter:
    return BibleCharacter(
        name=canonical,
        face_lock=character.l1_prompt.strip(),
        role=character.role,
        aliases=list(dict.fromkeys([alias, character.name])),
    )


def alias_is_blocked(state: AgentState, alias: str, row: BibleCharacter) -> bool:
    """A kept/pending alias, or another person's name, is not this row's alias."""
    alias_key = normalize_name(alias)
    row_key = normalize_name(row.name)
    if not alias_key:
        return True
    if alias_key == row_key:
        return False
    if blocked_bible_alias(
        alias,
        owner_name=row.name,
        owner_role=row.role,
        owner_function=row.narrative_function,
        owner_aliases=row.aliases,
    ):
        return True
    if is_pronoun_alias(alias) and normalize_name(alias) not in {
        normalize_name(row.name),
        normalize_name(row.name.split("（", 1)[0].split("(", 1)[0]),
    }:
        return True
    if narrator_variant_name(alias) and singleton_narrator_identity(
        name=row.name,
        role=row.role,
        narrative_function=row.narrative_function,
        aliases=row.aliases,
    ):
        return False
    if _classmate_isolated(alias, row.name):
        return True
    role_a, gender_a, function_a, face_a = _person_merge_fields(state, alias)
    if not identities_compatible(
        gender_a=gender_a,
        gender_b=row.gender
        if row.gender in {"male", "female"}
        else infer_gender(name=row.name, role=row.role, face_lock=row.face_lock),
        function_a=function_a,
        function_b=row.narrative_function or infer_narrative_function(name=row.name, role=row.role),
        role_a=role_a,
        role_b=row.role,
        name_a=alias,
        name_b=row.name,
        face_a=face_a,
        face_b=row.face_lock,
    ):
        return True
    if _keep_blocks_merge(state, alias, row.name):
        return True
    for key in state.bible:
        if normalize_name(key) == alias_key and normalize_name(key) != row_key:
            return True
    for character in state.characters:
        if (
            normalize_name(character.name) == alias_key
            and normalize_name(character.name) != row_key
        ):
            return True
    for candidate in state.alias_candidates:
        alias_key_pair = normalize_name(candidate.alias)
        canonical_key = normalize_name(candidate.canonical)
        if alias_key not in {alias_key_pair, canonical_key}:
            continue
        other_key = canonical_key if alias_key == alias_key_pair else alias_key_pair
        if row_key != other_key:
            continue
        if candidate.decision != "merge":
            return True
    return False


def prune_blocked_aliases(state: AgentState) -> None:
    """Remove kept/pending aliases that were copied onto the wrong row."""
    for row in state.bible.values():
        row.aliases = [alias for alias in row.aliases if not alias_is_blocked(state, alias, row)]


def _person_merge_fields(state: AgentState, name: str) -> tuple[str, str, str, str]:
    row_key = _row_key(state, name)
    row = state.bible.get(row_key) if row_key is not None else None
    index = _character_index(state, name)
    character = state.characters[index] if index is not None else None
    role = (row.role if row is not None else "") or (
        character.role if character is not None else ""
    )
    face = (row.face_lock if row is not None else "") or (
        character.l1_prompt if character is not None else ""
    )
    gender = (
        row.gender
        if row is not None and row.gender in {"male", "female"}
        else infer_gender(name=name, role=role, face_lock=face)
    )
    function = (row.narrative_function if row is not None else "") or infer_narrative_function(
        name=name, role=role
    )
    return role, gender, function, face


def _keep_blocks_merge(state: AgentState, alias: str, canonical: str) -> bool:
    """A keep decision forbids folding the kept name into a different person."""
    alias_key = normalize_name(alias)
    canonical_key = normalize_name(canonical)
    if not alias_key or not canonical_key or alias_key == canonical_key:
        return False
    kept_names: set[str] = set()
    for candidate in state.alias_candidates:
        if candidate.decision != "keep":
            continue
        pair = {normalize_name(candidate.alias), normalize_name(candidate.canonical)}
        pair.discard("")
        if pair == {alias_key, canonical_key}:
            return True
        kept_names.update(pair)
    if alias_key not in kept_names and canonical_key not in kept_names:
        return False
    role_a, gender_a, function_a, face_a = _person_merge_fields(state, alias)
    role_b, gender_b, function_b, face_b = _person_merge_fields(state, canonical)
    if not identities_compatible(
        gender_a=gender_a,
        gender_b=gender_b,
        function_a=function_a,
        function_b=function_b,
        role_a=role_a,
        role_b=role_b,
        name_a=alias,
        name_b=canonical,
        face_a=face_a,
        face_b=face_b,
    ):
        return True
    blocked_functions = {"child", "letter_writer", "parent"}
    return function_a in blocked_functions or function_b in blocked_functions


def _alias_merge_allowed(state: AgentState, alias: str, canonical: str) -> bool:
    """Refuse a merge that would fold two incompatible people into one row."""
    if is_pronoun_alias(alias):
        stem = (canonical or "").split("（", 1)[0].split("(", 1)[0].strip()
        if normalize_name(alias) not in {normalize_name(canonical), normalize_name(stem)}:
            return False
    row_key = _row_key(state, canonical)
    row = state.bible.get(row_key) if row_key is not None else None
    if row is not None and blocked_bible_alias(
        alias,
        owner_name=row.name,
        owner_role=row.role,
        owner_function=row.narrative_function,
        owner_aliases=row.aliases,
    ):
        return False
    if _keep_blocks_merge(state, alias, canonical):
        return False
    role_a, gender_a, function_a, face_a = _person_merge_fields(state, alias)
    role_b, gender_b, function_b, face_b = _person_merge_fields(state, canonical)
    return identities_compatible(
        gender_a=gender_a,
        gender_b=gender_b,
        function_a=function_a,
        function_b=function_b,
        role_a=role_a,
        role_b=role_b,
        name_a=alias,
        name_b=canonical,
        face_a=face_a,
        face_b=face_b,
    )


def apply_merge(state: AgentState, alias: str, canonical: str) -> bool:
    """Merge one alias into its canonical character, keeping the person alive.

    A reconcile merge can name a canonical form the cast never extracted
    (``F. 著名的小说家 -> F.``). The old code removed the alias character and
    row, then had nowhere to write the canonical identity. Now the surviving
    character/row is renamed to the canonical name and keeps the alias, so the
    person remains in ``state.characters`` and ``state.bible``.
    """
    alias = (alias or "").strip()
    canonical = (canonical or "").strip()
    alias_key = normalize_name(alias)
    canonical_key = normalize_name(canonical)
    if not alias_key or not canonical_key or alias_key == canonical_key:
        return False
    if is_pronoun_alias(alias):
        return False
    if kinship_possessive_pair(alias, canonical):
        return False
    alias_index = _character_index(state, alias)
    canonical_index = _character_index(state, canonical)
    alias_row_key = _row_key(state, alias)
    canonical_row_key = _row_key(state, canonical)
    if not _alias_merge_allowed(state, alias, canonical):
        return False
    if alias_index is None and alias_row_key is None:
        # The alias was only a reconcile spelling. If its canonical row is
        # already present, record the alias so plan names can resolve to it.
        if canonical_row_key is not None:
            row = state.bible[canonical_row_key]
            _add_aliases(row, alias)
            if _character_index(state, canonical) is None:
                state.characters.append(
                    CharacterAsset(name=canonical, role=row.role, l1_prompt=row.face_lock)
                )
            return True
        return False

    if canonical_index is None and canonical_row_key is None:
        # Promote the alias: rename the surviving character and row rather than
        # deleting both and losing the novelist.
        alias_character = state.characters[alias_index] if alias_index is not None else None
        if alias_character is not None:
            alias_character.name = canonical
        if alias_row_key is not None:
            row = state.bible.pop(alias_row_key)
        elif alias_character is not None:
            row = _row_from_character(alias_character, canonical, alias)
        else:
            return False
        if alias_character is None:
            state.characters.append(
                CharacterAsset(name=canonical, role=row.role, l1_prompt=row.face_lock)
            )
        row.name = canonical
        _add_aliases(row, alias)
        state.bible[canonical] = row
    else:
        # Canonical exists in the cast and/or bible; fold the alias into it.
        if canonical_index is None and alias_index is not None:
            state.characters[alias_index].name = canonical
        elif canonical_index is None and alias_index is None and alias_row_key is not None:
            alias_row = state.bible.get(alias_row_key)
            state.characters.append(
                CharacterAsset(
                    name=canonical,
                    role=alias_row.role if alias_row is not None else "",
                    l1_prompt=alias_row.face_lock if alias_row is not None else "",
                )
            )
        elif alias_index is not None and alias_index != canonical_index:
            alias_character = state.characters.pop(alias_index)
            if canonical_index is not None and canonical_index > alias_index:
                canonical_index -= 1
            if canonical_index is not None:
                target = state.characters[canonical_index]
                if not target.l1_prompt.strip() and alias_character.l1_prompt.strip():
                    target.l1_prompt = alias_character.l1_prompt
        alias_row = state.bible.get(alias_row_key) if alias_row_key is not None else None
        if canonical_row_key is None and alias_row_key is not None:
            row = state.bible.pop(alias_row_key)
            row.name = canonical
            state.bible[canonical] = row
            canonical_row_key = canonical
        elif alias_row_key is not None and alias_row_key != canonical_row_key:
            state.bible.pop(alias_row_key, None)
        row = state.bible.get(canonical_row_key or "") or state.bible.get(canonical)
        if row is not None and alias_row is not None and alias_row is not row:
            if not row.face_lock.strip():
                row.face_lock = alias_row.face_lock
            if not row.hair_lock.strip():
                row.hair_lock = alias_row.hair_lock
            if not row.outfit_lock.strip():
                row.outfit_lock = alias_row.outfit_lock
            if not row.role.strip():
                row.role = alias_row.role
            if row.gender not in {"male", "female"} and alias_row.gender in {"male", "female"}:
                row.gender = alias_row.gender
            row.stage_outfits = {**alias_row.stage_outfits, **row.stage_outfits}
            row.stage_hair = {**alias_row.stage_hair, **row.stage_hair}
            row.stage_faces = {**alias_row.stage_faces, **row.stage_faces}
            for field, quotes in alias_row.stage_evidence.items():
                row.stage_evidence[field] = {**quotes, **row.stage_evidence.get(field, {})}
            _add_aliases(row, alias_row.name)
        if row is None and canonical_index is not None:
            row = _row_from_character(state.characters[canonical_index], canonical, alias)
            state.bible[canonical] = row
        if row is not None:
            _add_aliases(row, alias)

    if _character_index(state, canonical) is None:
        row = next(
            (
                candidate
                for candidate in state.bible.values()
                if normalize_name(candidate.name) == canonical_key
                or canonical in candidate.aliases
                or any(normalize_name(alias) == canonical_key for alias in candidate.aliases)
            ),
            None,
        )
        if row is not None and not any(
            normalize_name(character.name) == normalize_name(row.name)
            or any(normalize_name(character.name) == normalize_name(alias) for alias in row.aliases)
            for character in state.characters
        ):
            state.characters.append(
                CharacterAsset(name=canonical, role=row.role, l1_prompt=row.face_lock)
            )

    merged_pair = {alias_key, canonical_key}
    for candidate in state.alias_candidates:
        if candidate.decision:
            continue
        if {normalize_name(candidate.alias), normalize_name(candidate.canonical)} == merged_pair:
            candidate.decision = "merge"
    _rewrite_plan_names(state, alias, canonical)
    return True


def _rewrite_plan_names(state: AgentState, alias: str, canonical: str) -> None:
    alias_key = normalize_name(alias)
    if state.pages is None:
        return
    for page in state.pages.pages:
        for spec in page.panels:
            for index, ref in enumerate(spec.characters):
                name, separator, stage = ref.partition("@")
                if normalize_name(name) == alias_key:
                    spec.characters[index] = canonical + separator + stage
                    spec.resolved_cast = None
                    spec.shot_decision = None


_ROLE_LOOKUP_MARKERS: dict[str, tuple[str, ...]] = {
    "仆人": ("仆", "servant", "butler", "maid"),
    "servant": ("仆", "servant", "butler", "maid"),
    "女仆": ("仆", "servant", "maid"),
    "男仆": ("仆", "servant", "butler"),
    "管家": ("仆", "servant", "butler"),
}


def bible_row(state: AgentState, name: str) -> BibleCharacter | None:
    # A staged plan reference (``name@child``) uses the same identity row
    # as the base character; the stage is applied by the panel prompt.
    lookup = (name or "").split("@", 1)[0]
    lookup_key = normalize_name(lookup)
    for key, row in state.bible.items():
        if normalize_name(key) == lookup_key or normalize_name(row.name) == lookup_key:
            return row
    for _key, row in state.bible.items():
        if _classmate_isolated(lookup, row.name):
            continue
        if any(normalize_name(alias) == lookup_key for alias in row.aliases):
            role, gender, function, face = _person_merge_fields(state, lookup)
            if identities_compatible(
                gender_a=gender,
                gender_b=row.gender
                if row.gender in {"male", "female"}
                else infer_gender(name=row.name, role=row.role, face_lock=row.face_lock),
                function_a=function,
                function_b=row.narrative_function
                or infer_narrative_function(name=row.name, role=row.role),
                role_a=role,
                role_b=row.role,
                name_a=lookup,
                name_b=row.name,
                face_a=face,
                face_b=row.face_lock,
            ):
                return row
            continue
    role_markers = _ROLE_LOOKUP_MARKERS.get(lookup_key)
    if role_markers:
        role_rows = [
            row
            for row in state.bible.values()
            if any(
                marker.casefold() in f"{row.role} {row.identity_line}".casefold()
                for marker in role_markers
            )
        ]
        if len(role_rows) == 1:
            return role_rows[0]
    # A descriptive "novelist" spelling can resolve to the only literary
    # protagonist; a bare short name must be an actual name/alias.
    literary_markers = ("小说家", "作家", "novelist", "author")
    named_literary = any(marker in lookup_key.casefold() for marker in literary_markers)
    if named_literary:
        literary_rows = [
            row
            for row in state.bible.values()
            if any(
                marker
                in f"{row.name} {row.role} {row.identity_line} {row.narrative_function} "
                f"{' '.join(row.aliases)}".casefold()
                for marker in literary_markers
            )
        ]
        role, gender, function, face = _person_merge_fields(state, lookup)
        literary_rows = [
            row
            for row in literary_rows
            if identities_compatible(
                gender_a=gender,
                gender_b=row.gender
                if row.gender in {"male", "female"}
                else infer_gender(name=row.name, role=row.role, face_lock=row.face_lock),
                function_a=function,
                function_b=row.narrative_function
                or infer_narrative_function(name=row.name, role=row.role),
                role_a=role,
                role_b=row.role,
                name_a=lookup,
                name_b=row.name,
                face_a=face,
                face_b=row.face_lock,
            )
        ]
        if len(literary_rows) == 1:
            return literary_rows[0]
    return None


def refresh_gates(
    state: AgentState,
    *,
    require_review: bool | None = None,
    min_review_coverage: float | None = None,
) -> str:
    """Recompute every gate from the checkpoint; return the export block reason."""
    if require_review is not None:
        state.gates.require_review = require_review
    if min_review_coverage is not None:
        state.gates.min_review_coverage = min(1.0, max(0.0, min_review_coverage))
    state.gates.review_coverage = review_coverage(state)
    state.gates.alias_pending = len(state.pending_alias_candidates())
    reason = state.gate_blocks_export()
    state.gates.export_blocked = bool(reason)
    state.gates.blocked_reason = reason
    return reason
