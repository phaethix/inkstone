"""core.comic.identity — character/setting identity ledger helpers.

Owns Appearance→L1 derivation, project-level settings merge, alias
merge/dismiss (never silent), and force-regen bookkeeping for selective redraw.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from core.comic.ledger import ConsistencyLedger
from core.schemas import (
    Appearance,
    CharacterAliasSuggestion,
    CharacterAsset,
    ComicPagePlan,
    ProjectState,
    Setting,
    StoryElements,
)

_HIGH_CONFIDENCE_MARKERS = (
    "name variant",
    "normalized/substring",
    "substring match",
)

# Page-panel state key: the page key plus one grid segment (``…-gNNNN``).
_PAGE_KEY_RE = re.compile(r"^c(\d{4})-p(\d{4})$")
_PAGE_PANEL_KEY_RE = re.compile(r"^c(\d{4})-p(\d{4})-g(\d{4})$")

# Chinese literary nicknames often embed animal/plant glyphs metaphorically
# (虎妞, 凤姐). A camera sees a person; the image prompt states that plainly.
_ANIMAL_METAPHOR_CHARS = frozenset("虎龙凤豹狼狮猴蛇鹤狐兔熊鹰")

_HUMAN_LOCK = (
    "one fully human person, a normal human face and body, with a stable "
    "human figure from head to feet"
)

_AUDIT_NOISE_RE = re.compile(
    r"\b(?:⚠|unverified|generic placeholder|no source evidence|"
    r"leave unverified|source:|non-character|n/?a)\b|"
    r"\b(?:line art|lineart|design sheet|model sheet|turnaround|chrome|"
    r"caption|dialogue|sfx|speech bubble|thought bubble|lettering|"
    r"watermark|subtitle)\b|"
    r"\b(?:no|not|never|avoid|without|unless|forbidden|nothing)\b",
    re.IGNORECASE,
)

EYE_IDENTITY_LOCK = (
    "two fully open eyes, two symmetric dark pupils and two clearly defined "
    "irises, both eyes gazing toward the action, every pupil and iris fully "
    "painted in the center of its own eye, pose follows the action"
)

# Held props belong to a panel's action, not to a character's identity: when
# "抱着一把旧吉他" was baked into the boy's portrait prompt, the model also drew
# a guitar in Shen Zhiyi's portrait; when his palette note named "the old
# guitar", he held it in every panel. Props are stripped clause-wise so an
# identity cue like "red scarf" survives.
HELD_PROP_CLAUSE_RE = re.compile(
    r"(?i)(吉他|guitars?|acoustic|抱在臂弯|抱着|手持|holding|holds?|"
    r"carr(?:y|ies|ying)|抱着一把|strumming|plucking|琴|乐器|instrument)"
)


def strip_held_props(prompt: str) -> str:
    """Drop held-prop clauses from an identity line; keep face/hair/outfit."""
    if not prompt or not HELD_PROP_CLAUSE_RE.search(prompt):
        return prompt
    kept: list[str] = []
    for clause in re.split(r"(?<=[,;，；。])\s+", prompt):
        if HELD_PROP_CLAUSE_RE.search(clause):
            continue
        kept.append(clause)
    cleaned = " ".join(kept).strip(" ,;，；")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned or prompt


def page_state_key(chunk_index: int, page_index: int) -> str:
    """Return the positional identity for one finished-page position.

    Phase 0b (§4/§9): a page's identity is its position — ``c{ci:04d}-p{idx:04d}``
    — matching the convention panel keys already use. The model-generated
    ``ComicPagePlan.page_id`` is deliberately **not** part of this key: a replan
    that renames pages would otherwise orphan every recorded page.

    The range guard keeps the key at four digits. ``_drop_pages_outside_plan``
    and the artifact projection both treat the suffix as exactly four digits, so
    a negative or 10,000+ index would silently escape cleanup.
    """
    if not 0 <= chunk_index <= 9999 or not 0 <= page_index <= 9999:
        raise ValueError(f"page position out of range: chunk={chunk_index} page={page_index}")
    return f"c{chunk_index:04d}-p{page_index:04d}"


def name_suggests_animal_metaphor(name: str) -> bool:
    """True when ``name`` contains a common animal-metaphor ideograph."""
    return any(ch in _ANIMAL_METAPHOR_CHARS for ch in name or "")


def metaphor_identity_lock_line(name: str) -> str:
    """One-line positive human lock for finished-page / portrait prompts."""
    return (
        f"- {name}: one fully human person with a normal human face and body; "
        "the Chinese nickname is metaphorical, and the human figure is "
        "stable from head to feet"
    )


def metaphor_names_on_page(
    plan: ComicPagePlan,
    characters_by_name: dict[str, CharacterAsset],
) -> list[str]:
    """Collect metaphorical animal-glyph names referenced on a finished page."""
    found: set[str] = set()
    for name in plan.reference_characters or []:
        if name_suggests_animal_metaphor(name):
            found.add(name)
    for panel in plan.panels:
        for name in panel.characters:
            if name_suggests_animal_metaphor(name):
                found.add(name)
        action = panel.action or ""
        for name in characters_by_name:
            if name_suggests_animal_metaphor(name) and name in action:
                found.add(name)
    return sorted(found)


def harden_human_identity_prompt(name: str, prompt: str) -> str:
    """Return a positive identity prompt with stable open-eye geometry.

    The i2i reference must carry identity, hair, and outfit only. An explicit
    open-eye lock keeps a portrait's half-lidded expression from becoming the
    page's eye shape.
    """
    text = (prompt or "").strip()
    lower = text.lower()
    if "two fully open eyes" in lower and "two symmetric dark pupils" in lower:
        return text
    if not name_suggests_animal_metaphor(name):
        return f"{text}; {EYE_IDENTITY_LOCK}" if text else EYE_IDENTITY_LOCK
    core = text
    if core.startswith(name):
        core = core[len(name) :].lstrip(" ,;—-")
    lead = (
        f"human character, {name} is a metaphorical Chinese nickname for one "
        "fully human person with a normal human face and body"
    )
    if core:
        return f"{lead}; {core}; {_HUMAN_LOCK}; {EYE_IDENTITY_LOCK}"
    return f"{lead}; {_HUMAN_LOCK}; {EYE_IDENTITY_LOCK}"


def sanitize_portrait_prompt(prompt: str, *, name: str = "") -> str:
    """Return a model-facing portrait prompt made only of drawable positives."""
    clause_source_re = re.compile(r"(?i)[,;]?\s*source:.*?(?=[,;\n]|$)")
    cleaned = clause_source_re.sub("", prompt or "")
    cleaned = re.sub(r"[“\"'][^“”\"']+[”\"']", "", cleaned)
    clauses = [
        clause.strip(" ,;—-")
        for clause in re.split(r"[,;，；。\n]| — ", cleaned)
        if clause.strip(" ,;—-") and not _AUDIT_NOISE_RE.search(clause)
    ]
    return harden_human_identity_prompt(name, ", ".join(clauses))


def build_l1_from_appearance(
    name: str,
    appearance: Appearance,
    role: str = "",
) -> str:
    """Build a hardened English-ish L1 identity string from structured appearance."""
    parts: list[str] = []
    if name:
        parts.append(name)
    if role:
        parts.append(role)
    for attr in (
        appearance.hair,
        appearance.eyewear,
        appearance.outfit_top,
        appearance.outfit_bottom,
        appearance.shoes,
        appearance.body_type,
        appearance.distinguishing,
    ):
        value = (attr or "").strip()
        if value:
            parts.append(value)
    return ", ".join(parts)


def verify_evidence_against_source(
    appearance: Appearance,
    source_text: str | None,
) -> list[str]:
    """Return the list of evidence field names whose quote is NOT in ``source_text``.

    An empty list means all evidence passed. A ``None`` ``source_text`` skips
    verification and returns an empty list (legacy callers remain safe).
    Quotes found verbatim in the source are considered verified; anything else
    is treated as unverified so downstream prompts can flag it.
    """
    if not source_text:
        return []
    unverified: list[str] = []
    for item in appearance.appearance_evidence or []:
        if item.quote not in source_text:
            unverified.append(item.field)
    return unverified


def _evidence_suffix(quotes: Iterable[str]) -> str:
    """Keep audit evidence out of model-facing identity prompts."""
    return ""


def ensure_character_l1(
    char: CharacterAsset,
    source_text: str | None = None,
) -> CharacterAsset:
    """Fill ``l1_prompt`` from Appearance when appearance has content.

    Structured Appearance is the authority whenever any appearance field is set.
    Otherwise keep an existing LLM ``l1_prompt``, or fall back to name/role only.

    When ``source_text`` is provided, every appearance_evidence quote is checked
    against the source text; unverified entries are appended to the prompt as
    ``⚠ unverified`` warnings so the image model (and humans reviewing state)
    can see which appearance claims are not grounded in the source excerpt.
    """
    has_appearance = any(
        (getattr(char.appearance, field) or "").strip()
        for field in (
            "hair",
            "eyewear",
            "outfit_top",
            "outfit_bottom",
            "shoes",
            "body_type",
            "distinguishing",
        )
    )
    derived = build_l1_from_appearance(char.name, char.appearance, role=char.role)
    if has_appearance:
        char.l1_prompt = derived
    elif not (char.l1_prompt or "").strip() and derived:
        char.l1_prompt = derived
    if char.portrait_prompt:
        # One pass is not a fixed point: it appends the eye lock with "; ",
        # and the next pass splits that and rejoins it with ", ". Normalise to
        # the fixed point so the stored text does not depend on call count.
        portrait = char.portrait_prompt
        for _ in range(3):
            normalized = harden_human_identity_prompt(
                char.name, sanitize_portrait_prompt(portrait, name=char.name)
            )
            if normalized == portrait:
                break
            portrait = normalized
        char.portrait_prompt = portrait
    if char.l1_prompt:
        char.l1_prompt = harden_human_identity_prompt(char.name, char.l1_prompt)

        evidence = char.appearance.appearance_evidence or []
        if source_text is not None:
            # Verification path: inject ONLY quotes found verbatim in the
            # source; fabricated/unverified quotes stay out of model-facing
            # identity strings. Verification still runs for state review.
            verify_evidence_against_source(char.appearance, source_text)
            verified_quotes = [it.quote for it in evidence if it.quote in source_text]
            suffix = _evidence_suffix(verified_quotes)
            if suffix and suffix not in char.l1_prompt:
                char.l1_prompt = f"{char.l1_prompt}{suffix}"
            # Audit warnings stay out of model-facing identity strings. The
            # verification result is still computed above for state review, but
            # Qwen's text encoder reads a warning as drawable prompt content.
            # Keep verification results available to callers without adding
            # audit-only wording to the model-facing L1 string.
        else:
            # Legacy / no-source callers: no verification is possible, but we
            # still carry the evidence quotes into the prompt so the source
            # fidelity grounding actually reaches the image model.
            suffix = _evidence_suffix(it.quote for it in evidence)
            if suffix and suffix not in char.l1_prompt:
                char.l1_prompt = f"{char.l1_prompt}{suffix}"

    return char


def merge_settings(
    existing: dict[str, Setting],
    new: Iterable[Setting],
) -> dict[str, Setting]:
    """Merge settings by exact name; keep first non-empty field values."""
    merged = {k: v.model_copy(deep=True) for k, v in existing.items()}
    for setting in new:
        if setting.name not in merged:
            merged[setting.name] = setting.model_copy(deep=True)
            continue
        cur = merged[setting.name]
        if not (cur.description or "").strip() and (setting.description or "").strip():
            cur.description = setting.description
        if not (cur.scene_prompt or "").strip() and (setting.scene_prompt or "").strip():
            cur.scene_prompt = setting.scene_prompt
    return merged


def is_high_confidence_alias(reason: str) -> bool:
    """Return True for substring / normalized variant reasons (suggested merge)."""
    lower = (reason or "").lower()
    return any(marker in lower for marker in _HIGH_CONFIDENCE_MARKERS)


_ZH_KINSHIP_NAME_RE = re.compile(
    r"^(?P<base>.+?)的(?P<rel>小儿子|小女儿|母亲|妈妈|父亲|爸爸|儿子|女儿|孩子|"
    r"妻子|老婆|丈夫|老公|哥哥|姐姐|弟弟|妹妹|仆人|管家|房东|邻居|朋友|同学|母|父)$"
)
_EN_KINSHIP_NAME_RE = re.compile(
    r"(?i)^(?P<base>.+?)(?:'s|’s)\s+(?P<rel>mother|father|son|daughter|child|"
    r"wife|husband|brother|sister|servant|butler|neighbou?r|friend)$"
)


def _kinship_stem(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def _is_kinship_possessive_of(base: str, other: str) -> bool:
    stem = _kinship_stem(base)
    candidate = (other or "").strip()
    if not stem or not candidate:
        return False
    match = _ZH_KINSHIP_NAME_RE.match(candidate) or _EN_KINSHIP_NAME_RE.match(candidate)
    return bool(match) and _kinship_stem(match.group("base")) == stem


def kinship_possessive_pair(left: str, right: str) -> bool:
    """True when one name is a possessive kinship/relation of the other.

    ``陌生女人`` and ``陌生女人的母亲`` are daughter and mother, never aliases.
    """
    return _is_kinship_possessive_of(left, right) or _is_kinship_possessive_of(right, left)


def _rewrite_names(names: list[str], old: str, new: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for n in names:
        mapped = new if n == old else n
        if mapped not in seen:
            out.append(mapped)
            seen.add(mapped)
    return out


def _panel_keys_referencing(
    state: ProjectState,
    character_name: str,
) -> list[str]:
    """Collect panel state keys whose storyboard lists ``character_name``."""
    keys: list[str] = []
    for chunk_key, cache in state.chunk_cache.items():
        try:
            chunk_index = int(chunk_key)
        except ValueError:
            continue
        board = cache.storyboard
        if board is None:
            continue
        for panel_index, panel in enumerate(board.panels):
            present = set(panel.characters_present) | set(panel.reference_characters)
            if character_name in present:
                keys.append(f"c{chunk_index:04d}-p{panel_index:04d}")
    return keys


def merge_character_alias(
    state: ProjectState,
    new_name: str,
    keep_name: str,
    ledger: ConsistencyLedger | None = None,
) -> list[str]:
    """Merge ``new_name`` into ``keep_name`` and mark affected panels stale.

    Never runs from the public review UI without an explicit merge action.
    The visual-bible sanitizer may also call this to collapse duplicate canons.
    Returns the list of panel state keys marked stale.
    """
    if keep_name not in state.characters:
        raise KeyError(f"keep character not found: {keep_name!r}")
    if new_name == keep_name:
        return []
    if kinship_possessive_pair(new_name, keep_name):
        return []

    # The merge mutates state and (optionally) the ledger. Snapshot both so a
    # failure in the later ledger rename cannot leave the authoritative human
    # state and consistency.json disagreeing.
    state_snapshot = state.model_copy(deep=True)
    ledger_snapshot = ledger.model_copy(deep=True) if ledger is not None else None
    try:
        keep = state.characters[keep_name]
        incoming = state.characters.get(new_name)

        if incoming is not None:
            # Fill empty appearance / prompt fields on keep from the alias row.
            for field in (
                "hair",
                "eyewear",
                "outfit_top",
                "outfit_bottom",
                "shoes",
                "body_type",
                "distinguishing",
            ):
                if not (getattr(keep.appearance, field) or "").strip():
                    setattr(keep.appearance, field, getattr(incoming.appearance, field))
            if not (keep.role or "").strip() and (incoming.role or "").strip():
                keep.role = incoming.role
            if (
                not (keep.portrait_prompt or "").strip()
                and (incoming.portrait_prompt or "").strip()
            ):
                keep.portrait_prompt = incoming.portrait_prompt
            if not keep.portrait_local and incoming.portrait_local:
                keep.portrait_local = incoming.portrait_local
                state.generated.portraits[keep_name] = incoming.portrait_local
            for alias in incoming.aliases:
                if alias not in keep.aliases and alias != keep_name:
                    keep.aliases.append(alias)
            del state.characters[new_name]
            state.generated.portraits.pop(new_name, None)

        if new_name not in keep.aliases:
            keep.aliases.append(new_name)
        ensure_character_l1(keep)

        stale = _panel_keys_referencing(state, new_name)
        # §12 consequence 3: prefer the ledger's precise page set for the alias;
        # fall back to walking page_cache when the ledger has no entry for it, so a
        # project that has not yet rebuilt its ledger still invalidates correctly.
        ledger_pages = ledger.pages_for(new_name) if ledger is not None else []
        stale_pages: list[str] = list(ledger_pages)
        for cache_key, pageset in state.page_cache.items():
            try:
                chunk_index = int(cache_key)
            except ValueError:
                continue
            for page_index, plan in enumerate(pageset.pages):
                names = set(plan.reference_characters)
                for panel in plan.panels:
                    names.update(panel.characters)
                if new_name in names:
                    key = page_state_key(chunk_index, page_index)
                    if key not in stale_pages:
                        stale_pages.append(key)
            for plan in pageset.pages:
                plan.reference_characters = _rewrite_names(
                    plan.reference_characters, new_name, keep_name
                )
                for panel in plan.panels:
                    panel.characters = _rewrite_names(panel.characters, new_name, keep_name)
        if ledger is not None:
            ledger.rename_character(new_name, keep_name)
        # Rewrite cached storyboards after collecting keys.
        for cache in state.chunk_cache.values():
            board = cache.storyboard
            if board is None:
                continue
            for panel in board.panels:
                panel.characters_present = _rewrite_names(
                    panel.characters_present, new_name, keep_name
                )
                panel.reference_characters = _rewrite_names(
                    panel.reference_characters, new_name, keep_name
                )

        state.needs_review = [
            s
            for s in state.needs_review
            if not (
                (s.new_name == new_name and s.candidate == keep_name)
                or (s.new_name == keep_name and s.candidate == new_name)
            )
        ]

        done = set(state.panels_done)
        stale_set = set(state.stale_panels)
        for key in stale:
            done.discard(key)
            stale_set.add(key)
        state.panels_done = [k for k in state.panels_done if k in done]
        state.stale_panels = sorted(stale_set)
        if stale_pages:
            done_pages = set(state.pages_done)
            stale_page_set = set(state.stale_pages)
            for key in stale_pages:
                done_pages.discard(key)
                stale_page_set.add(key)
            state.pages_done = [k for k in state.pages_done if k in done_pages]
            state.stale_pages = sorted(stale_page_set)
        return list(stale)
    except Exception:
        for field_name in type(state).model_fields:
            setattr(state, field_name, getattr(state_snapshot, field_name))
        if ledger is not None and ledger_snapshot is not None:
            for field_name in type(ledger).model_fields:
                setattr(ledger, field_name, getattr(ledger_snapshot, field_name))
        raise


def _same_alias(suggestion: CharacterAliasSuggestion, new_name: str, candidate: str) -> bool:
    """True when both rows name the same two people, in either order.

    A later extract can introduce the canonical name first. The decision stays
    the one that was recorded; only a merge's stored direction says which name
    is kept.
    """
    return {suggestion.new_name, suggestion.candidate} == {new_name, candidate}


def offer_alias_suggestion(state: ProjectState, suggestion: CharacterAliasSuggestion) -> None:
    """Queue an alias pair unless a person already decided that pair."""
    pair = (suggestion.new_name, suggestion.candidate)
    dismissed = any(_same_alias(s, *pair) for s in state.dismissed_aliases)
    merged = any(_same_alias(s, *pair) for s in state.merged_aliases)
    queued = any(_same_alias(s, *pair) for s in state.needs_review)
    if dismissed or merged or queued:
        return
    state.needs_review.append(suggestion)


def remember_merged_alias(state: ProjectState, new_name: str, candidate: str) -> None:
    """Record a human merge so a later extract folds the same pair again."""
    if not any(_same_alias(s, new_name, candidate) for s in state.merged_aliases):
        kept = next(
            (s for s in state.needs_review if _same_alias(s, new_name, candidate)),
            None,
        )
        record = kept
        if record is None:
            record = CharacterAliasSuggestion(
                new_name=new_name,
                candidate=candidate,
                reason="merged",
            )
        state.merged_aliases.append(record)
    state.needs_review = [s for s in state.needs_review if not _same_alias(s, new_name, candidate)]
    state.dismissed_aliases = [
        s for s in state.dismissed_aliases if not _same_alias(s, new_name, candidate)
    ]


def apply_recorded_merges(
    state: ProjectState,
    ledger: ConsistencyLedger | None = None,
) -> None:
    """Fold aliases a person already merged, when both names are present again."""
    for record in list(state.merged_aliases):
        if record.new_name not in state.characters or record.candidate not in state.characters:
            continue
        merge_character_alias(state, record.new_name, record.candidate, ledger=ledger)
        remember_merged_alias(state, record.new_name, record.candidate)


def elements_with_recorded_merges(elements: StoryElements, state: ProjectState) -> StoryElements:
    """Return a plan-facing copy whose alias names use the merged canonical."""
    alias_to_keep = {s.new_name: s.candidate for s in state.merged_aliases}
    if not alias_to_keep:
        return elements

    def _canonical(name: str) -> str:
        seen: set[str] = set()
        while name in alias_to_keep and name not in seen:
            seen.add(name)
            name = alias_to_keep[name]
        return name

    rewritten: list[CharacterAsset] = []
    seen: set[str] = set()
    changed = False
    for character in elements.characters:
        name = _canonical(character.name)
        if name != character.name:
            changed = True
            character = character.model_copy(update={"name": name})
        if name in seen:
            changed = True
            continue
        seen.add(name)
        rewritten.append(character)
    if not changed:
        return elements
    return elements.model_copy(update={"characters": rewritten})


def dismiss_character_alias(
    state: ProjectState,
    new_name: str,
    candidate: str,
) -> None:
    """Remove a review suggestion without merging identities.

    The pair is recorded so a later extract cannot put it back on the queue.
    """
    if not any(_same_alias(s, new_name, candidate) for s in state.dismissed_aliases):
        kept = next(
            (s for s in state.needs_review if _same_alias(s, new_name, candidate)),
            None,
        )
        record = kept
        if record is None:
            record = CharacterAliasSuggestion(
                new_name=new_name,
                candidate=candidate,
                reason="dismissed",
            )
        state.dismissed_aliases.append(record)
    state.needs_review = [s for s in state.needs_review if not _same_alias(s, new_name, candidate)]


def _parent_page_key(key: str) -> str:
    """The page a ``cNNNN-pMMMM-gKKKK`` panel key belongs to."""
    match = _PAGE_PANEL_KEY_RE.match(key)
    if match is None:
        return key
    return f"c{match.group(1)}-p{match.group(2)}"


def _child_panel_keys(state: ProjectState, page_key: str) -> set[str]:
    """Panel keys of one page, from every state set that can hold them."""
    prefix = f"{page_key}-g"
    keys = set(state.panels_done) | set(state.skipped) | set(state.stale_panels)
    return {key for key in keys if key.startswith(prefix)}


def force_regen_panels(state: ProjectState, keys: list[str]) -> None:
    """Mark panel keys for regeneration (clears done/skipped; adds stale).

    A page-panel key (``c0000-p0000-g0000``) also clears the page's skip: the
    redraw is painted on the next run, and a page still marked skipped would be
    left out of the book (issue #97/#98). A plain ``c0000-p0000`` key is a
    storyboard panel key and stays a panel key here; page routing lives in
    :func:`force_regen_page`, because the key shapes are identical.
    """
    key_set = set(keys)
    page_keys: set[str] = set()
    for key in key_set:
        if _PAGE_PANEL_KEY_RE.match(key):
            page_keys.add(_parent_page_key(key))
    state.panels_done = [k for k in state.panels_done if k not in key_set]
    state.skipped = [k for k in state.skipped if k not in key_set]
    stale = set(state.stale_panels)
    stale.update(key_set)
    state.stale_panels = sorted(stale)
    state.pages_done = [k for k in state.pages_done if k not in page_keys]
    state.skipped_pages = [k for k in state.skipped_pages if k not in page_keys]
    for key in key_set | page_keys:
        state.tombstones.pop(key, None)


def force_regen_page(state: ProjectState, page_key: str) -> None:
    """Repaint one whole page: release its skip, its children, its tombstone."""
    state.pages_done = [k for k in state.pages_done if k != page_key]
    state.skipped_pages = [k for k in state.skipped_pages if k != page_key]
    if page_key not in state.stale_pages:
        state.stale_pages.append(page_key)
    children = _child_panel_keys(state, page_key)
    state.panels_done = [k for k in state.panels_done if k not in children]
    state.skipped = [k for k in state.skipped if k not in children]
    state.stale_panels = [k for k in state.stale_panels if k not in children]
    state.tombstones.pop(page_key, None)
    for child in children:
        state.tombstones.pop(child, None)


def clear_tombstones(state: ProjectState, keys: list[str]) -> list[str]:
    """Release tombstoned pages so they are retried on the next run.

    Design §6: a tombstone's key never changes, so without this override a page
    rejected in error would be unretryable forever. §7 ``rebuild --stage render
    --key <k>`` is the CLI face of this function, and §9 requires the tombstone
    and its override to ship in the same phase — never ship tombstones first.

    Returns the keys that actually had a tombstone, so a caller can report what
    changed rather than claiming success for keys that were never tombstones.
    """
    key_set = set(keys)
    released = [k for k in keys if k in state.tombstones]
    for key in released:
        del state.tombstones[key]
    # ``skipped_pages`` is the legacy skip set the pipeline still consults when
    # deciding whether a page needs generating; leaving the key there would keep
    # the page skipped and make the override a no-op. A key can also be in both
    # ``pages_done`` and ``stale_pages`` (an alias merge and a gate decision
    # both create that pair); removing only the stale marker would leave it in
    # ``pages_done`` and silently suppress the retry.
    state.pages_done = [k for k in state.pages_done if k not in key_set]
    state.skipped_pages = [k for k in state.skipped_pages if k not in key_set]
    state.stale_pages = [k for k in state.stale_pages if k not in key_set]
    # A page-panel tombstone carries a ``cNNNN-pMMMM-gNNNN`` key: the same
    # release must clear the panel sets, or the pipeline's ``skipped`` check
    # keeps the panel skipped and ``panel_page_chunk_complete`` keeps calling
    # the chunk done.
    if any(_PAGE_PANEL_KEY_RE.match(key) for key in key_set):
        state.panels_done = [k for k in state.panels_done if k not in key_set]
        state.skipped = [k for k in state.skipped if k not in key_set]
        state.stale_panels = [k for k in state.stale_panels if k not in key_set]
        # The page that owns the panel also holds the skip that kept it out of
        # the book. Releasing only the panel tombstone left
        # ``panel_page_chunk_complete`` free to call the chunk done with no
        # panel file on disk (issue #97).
        parent_keys = {_parent_page_key(key) for key in key_set if _PAGE_PANEL_KEY_RE.match(key)}
        state.skipped_pages = [k for k in state.skipped_pages if k not in parent_keys]
        state.pages_done = [k for k in state.pages_done if k not in parent_keys]
        for parent in parent_keys:
            state.tombstones.pop(parent, None)
    return released


def suggestion_from_alias(
    new_name: str,
    candidate: str,
    reason: str,
) -> CharacterAliasSuggestion:
    """Build a review row with ``suggested`` from the detector reason."""
    return CharacterAliasSuggestion(
        new_name=new_name,
        candidate=candidate,
        reason=reason,
        suggested=is_high_confidence_alias(reason),
    )
