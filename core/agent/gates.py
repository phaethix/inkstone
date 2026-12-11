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

_STRIP = re.compile(r"[\s·・‐-—–_,，。.、:：;；'\"“”‘’()（）\[\]【】<>《》/\\|]+")
# Honorifics and role prefixes that do not make a name a different person when
# they are the only difference. ``老福贵`` still contains ``福贵`` and stays a
# candidate; this only removes the prefix before comparison.
_HONORIFIC = re.compile(r"^(老|小|阿|大|二|三|四|五|六|七|八|九|十)")


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "")
    return _STRIP.sub("", text).casefold()


def _comparable(name: str) -> str:
    return _HONORIFIC.sub("", normalize_name(name))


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
    refresh_gates(state)
    return f"kept {match.alias} and {match.canonical} separate"


def apply_merge(state: AgentState, alias: str, canonical: str) -> bool:
    """Merge one alias into its canonical character, keeping the plan coherent.

    Returns ``False`` when the alias was not an extracted character (the bible
    stage may name a form the cast never had); the caller then only records the
    decision.
    """
    alias_key = normalize_name(alias)
    if not any(normalize_name(character.name) == alias_key for character in state.characters):
        return False
    _merge_character(state, alias, canonical)
    _rewrite_plan_names(state, alias, canonical)
    return True


def _merge_character(state: AgentState, alias: str, canonical: str) -> None:
    alias_key = normalize_name(alias)
    state.characters = [
        character for character in state.characters if normalize_name(character.name) != alias_key
    ]
    for name, row in list(state.bible.items()):
        if normalize_name(name) == alias_key:
            state.bible.pop(name, None)
            continue
        if normalize_name(name) == normalize_name(canonical):
            if alias not in row.aliases:
                row.aliases.append(alias)
    merged_pair = {alias_key, normalize_name(canonical)}
    for candidate in state.alias_candidates:
        if candidate.decision:
            continue
        if {normalize_name(candidate.alias), normalize_name(candidate.canonical)} == merged_pair:
            candidate.decision = "merge"


def _rewrite_plan_names(state: AgentState, alias: str, canonical: str) -> None:
    alias_key = normalize_name(alias)
    if state.pages is None:
        return
    for page in state.pages.pages:
        for spec in page.panels:
            spec.characters = [
                canonical if normalize_name(name) == alias_key else name for name in spec.characters
            ]


def bible_row(state: AgentState, name: str) -> BibleCharacter | None:
    # A staged plan reference (``陌生女人@child``) uses the same identity row
    # as the base character; the stage is applied by the panel prompt.
    lookup = (name or "").split("@", 1)[0]
    for key, row in state.bible.items():
        if normalize_name(key) == normalize_name(lookup):
            return row
        if any(normalize_name(alias) == normalize_name(lookup) for alias in row.aliases):
            return row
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
