"""core.comic.segmentation — source-text chunking and character merging.

Two pure helpers used by the comic pipeline:

- ``segment_text`` splits a long novel into processable chunks. It prefers
  chapter/volume boundaries, then falls back to a token budget applied at
  paragraph granularity, returning exact source slices for traceability.
- ``merge_characters`` folds freshly extracted characters into the project's
  running character table by exact name, reporting which names are new (so the
  pipeline knows which portraits to generate).
"""

import re
from collections.abc import Iterable

from core.comic.identity import kinship_possessive_pair
from core.schemas import CharacterAsset, SourceUnit

# Chapter / volume headings at the start of a line.
_ENGLISH_NUMBERS = (
    "one|two|three|four|five|six|seven|eight|nine|ten"
    "|eleven|twelve|thirteen|fourteen|fifteen|sixteen"
    "|seventeen|eighteen|nineteen|twenty"
)
_HEADING_RE = re.compile(
    r"^\s*(?:"
    r"第\s*[0-9一二三四五六七八九十百千]+\s*[章节卷]"
    r"|(?:序章|楔子|尾声|番外|终章)(?:[0-9一二三四五六七八九十百千]+|\s+[^\n]+)?"
    r"|chapter\s+(?:[0-9]+|" + _ENGLISH_NUMBERS + r")"
    r"|volume\s+[0-9]+"
    r"|(?:part|section)\s+[0-9]+"
    r")",
    re.IGNORECASE | re.MULTILINE,
)


def _estimate_tokens(text: str) -> int:
    """Rough token count without a tokenizer dependency.

    CJK characters are counted ~1 token each; other text ~0.25 token per char.
    Overestimating is safe here — it only makes chunks a bit smaller.
    """
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    return cjk + max(0, (len(text) - cjk)) // 4


def _chapter_blocks(text: str) -> list[str]:
    """Split text into chapter/volume blocks, keeping each heading with its body."""
    matches = list(_HEADING_RE.finditer(text))
    if not matches:
        stripped = text.strip()
        return [stripped] if stripped else []
    starts = [0] + [m.start() for m in matches]
    ends = [m.start() for m in matches] + [len(text)]
    blocks = [text[s:e].strip() for s, e in zip(starts, ends, strict=False)]
    return [b for b in blocks if b]


def source_units(text: str) -> list[SourceUnit]:
    """Split the normalized source into non-overlapping, addressable slices.

    Chapter headings start a new unit. A headingless text is one unit. The
    slices concatenate back to the normalized source, so an offset is a global
    address rather than a position inside an overlapping pipeline chunk.
    """
    canonical = text.replace("\r\n", "\n").replace("\r", "\n")
    if not canonical:
        return []
    cuts = [0]
    cuts.extend(m.start() for m in _HEADING_RE.finditer(canonical) if m.start() > 0)
    cuts.append(len(canonical))
    spans = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1) if cuts[i] < cuts[i + 1]]
    if len(spans) > 1 and not canonical[spans[0][0] : spans[0][1]].strip():
        spans = [(spans[0][0], spans[1][1]), *spans[2:]]
    units: list[SourceUnit] = []
    for index, (start, end) in enumerate(spans):
        piece = canonical[start:end]
        heading = ""
        for line in piece.split("\n"):
            stripped = line.strip()
            if not stripped:
                continue
            if _HEADING_RE.match(stripped):
                heading = stripped
            break
        units.append(
            SourceUnit(
                unit_id=f"u{index:04d}",
                start=start,
                end=end,
                heading=heading,
                text=piece,
            )
        )
    return units


def _lines(block: str) -> list[str]:
    return [ln.strip() for ln in block.split("\n") if ln.strip()]


def segment_text(
    text: str,
    *,
    max_tokens: int = 8000,
    overlap_chars: int = 600,
) -> list[str]:
    """Split ``text`` into ordered chunks for per-chunk processing.

    Strategy:
    1. Break at chapter/volume headings (each heading stays with its body).
    2. Within a block, accumulate lines until the estimated token count would
       exceed ``max_tokens``, then start a new chunk. A single line longer than
       the budget is kept whole (lines are not split mid-sentence).
    3. Return exact, non-overlapping source slices. Chapter headings are hard
       boundaries; ``overlap_chars`` is retained for signature compatibility
       but is no longer used because injected overlap is not a source span.

    Args:
        text: the full source novel/scene text.
        max_tokens: per-chunk token budget (approximate).
        overlap_chars: retained for call compatibility; chunks no longer inject
            text that is absent from the source.

    Returns:
        A list of non-empty text chunks in source order.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = _chapter_blocks(text)
    body_spans: list[tuple[int, int]] = []
    cursor = 0
    for block in blocks:
        start = text.find(block, cursor)
        if start < 0:
            start = cursor
        end = start + len(block)
        body_spans.append((start, end))
        cursor = end
    chunks: list[str] = []
    for block_index, _block in enumerate(blocks):
        block_start, block_end = body_spans[block_index]
        source_block = text[block_start:block_end]
        lines = _lines(source_block)
        line_spans: list[tuple[int, int]] = []
        cursor = 0
        for line in lines:
            start = source_block.find(line, cursor)
            if start < 0:
                start = cursor
            line_spans.append((start, start + len(line)))
            cursor = start + len(line)
        cur = ""
        cur_start = block_start
        for line_index, line in enumerate(lines):
            line_start, line_end = line_spans[line_index]
            candidate = f"{cur}\n\n{line}" if cur else line
            if cur and _estimate_tokens(candidate) > max_tokens:
                chunks.append(text[cur_start : line_start + block_start].rstrip())
                cur = line
                cur_start = line_start + block_start
            else:
                cur = candidate
        if cur:
            chunks.append(text[cur_start:block_end])
    return chunks


def _mint_unnamed(merged: dict[str, CharacterAsset]) -> str:
    """Allocate a unique fallback name for nameless extracts."""
    if "unnamed" not in merged:
        return "unnamed"
    index = 2
    while f"unnamed_{index}" in merged:
        index += 1
    return f"unnamed_{index}"


def _fill_empty_appearance(target: CharacterAsset, source: CharacterAsset) -> None:
    """Copy non-empty role/appearance fields from ``source`` into empty slots on ``target``."""
    if not (target.role or "").strip() and (source.role or "").strip():
        target.role = source.role
    for field in (
        "hair",
        "eyewear",
        "outfit_top",
        "outfit_bottom",
        "shoes",
        "body_type",
        "distinguishing",
    ):
        cur = getattr(target.appearance, field) or ""
        nxt = getattr(source.appearance, field) or ""
        if not str(cur).strip() and str(nxt).strip():
            setattr(target.appearance, field, nxt)


def merge_characters(
    existing: dict[str, CharacterAsset],
    new: "Iterable[CharacterAsset]",
) -> tuple[dict[str, CharacterAsset], list[str]]:
    """Merge extracted characters into the running character table by name.

    Characters already present (exact name match) are kept and reused so the
    same portrait is not regenerated; empty appearance/role fields are filled
    from later extractions. Multiple nameless extracts become ``unnamed``,
    ``unnamed_2``, … so they do not share one identity.

    Args:
        existing: the project's current ``name -> CharacterAsset`` table.
        new: characters extracted from the current chunk.

    Returns:
        A tuple of (updated table, list of newly added character names).
    """
    merged = dict(existing)
    created: list[str] = []
    for char in new:
        name = char.name
        if name == "unnamed" and name in merged:
            name = _mint_unnamed(merged)
            char = char.model_copy(update={"name": name})
        if name not in merged:
            merged[name] = char
            created.append(name)
        else:
            _fill_empty_appearance(merged[name], char)
    return merged, created


def _normalize_name(name: str) -> str:
    """Lowercase and drop whitespace + common CJK honorifics for fuzzy compare."""
    s = name.strip().lower()
    for suf in (
        "先生",
        "小姐",
        "女士",
        "太太",
        "哥",
        "姐",
        "弟",
        "妹",
        "叔",
        "姨",
        "舅",
        "公",
        "婆",
    ):
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
    return s


def detect_character_aliases(
    existing: dict[str, CharacterAsset],
    new_names: list[str],
    *,
    threshold: float = 0.8,
) -> list[tuple[str, str, str]]:
    """Flag new character names that likely refer to an existing character.

    Uses a cheap, deterministic heuristic (substring on normalized names, or
    ``difflib`` similarity) so the same person referred to by a variant name
    (e.g. ``方鸿渐`` vs ``鸿渐``) is surfaced for human review instead of being
    silently forked into a distinct character — which would spawn a duplicate
    portrait and fracture cross-chapter consistency. Nothing is auto-merged;
    callers record the suggestions in ``state.needs_review`` and let a human
    decide.

    Args:
        existing: the project's current character table.
        new_names: names freshly added this chunk (not yet in ``existing``).
        threshold: ``difflib`` similarity at/above which a name is flagged.

    Returns:
        A list of ``(new_name, candidate, reason)`` tuples, one per suggestion.
    """
    from difflib import SequenceMatcher

    suggestions: list[tuple[str, str, str]] = []
    existing_norm = {n: _normalize_name(n) for n in existing}
    for name in new_names:
        norm = _normalize_name(name)
        if not norm:
            continue
        for exn, exnorm in existing_norm.items():
            if not exnorm or exn == name:
                continue
            if kinship_possessive_pair(name, exn):
                continue
            if norm == exnorm or norm in exnorm or exnorm in norm:
                suggestions.append((name, exn, "name variant (normalized/substring match)"))
                break
            if SequenceMatcher(None, norm, exnorm).ratio() >= threshold:
                suggestions.append((name, exn, "similar name (difflib match)"))
                break
    return suggestions
