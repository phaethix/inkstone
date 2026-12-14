"""Detect source lettering script and validate ComicPagePlan lettering fields."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from core.comic.fonts import text_requires_cjk
from core.schemas import ComicPagePlan, PagePanelSpec

Script = Literal["cjk", "latin", "mixed", "unknown"]

_LETTER_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")

# Parenthetical glosses that are mostly latin / pinyin (incl. tone marks + curly quotes).
_PINYIN_PAREN_RE = re.compile(
    r"[（(][^）)]*[A-Za-zĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙÜǖǘǚǜāáǎàēéěèīíǐìōóǒòūúǔùüǖǘǚǜ][^）)]*[）)]"
)

_MAX_CAPTION_CHARS = 48
_MAX_DIALOGUE_CHARS = 36
_MAX_SFX_CHARS = 16


def source_lettering_script(text: str) -> Script:
    letters = _LETTER_RE.findall(text or "")
    if not letters:
        return "unknown"
    cjk = sum(1 for ch in letters if text_requires_cjk(ch))
    latin = len(letters) - cjk
    if cjk and not latin:
        return "cjk"
    if latin and not cjk:
        return "latin"
    ratio = cjk / len(letters)
    if ratio >= 0.15:
        return "cjk"
    if ratio <= 0.05:
        return "latin"
    return "mixed"


def strip_pinyin_glosses(text: str) -> str:
    """Remove parenthetical pinyin / latin pronunciation glosses."""
    cleaned = _PINYIN_PAREN_RE.sub("", text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip(" \t,;；、")


def truncate_lettering(text: str, *, kind: str) -> str:
    """Keep lettering short enough for overlay chrome.

    The cut is a prefix of the text. An added ellipsis would no longer be a
    contiguous span of the source.
    """
    limits = {
        "caption": _MAX_CAPTION_CHARS,
        "dialogue": _MAX_DIALOGUE_CHARS,
        "sfx": _MAX_SFX_CHARS,
    }
    limit = limits.get(kind, _MAX_DIALOGUE_CHARS)
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip("，,、;； ")


_OUTER_QUOTES = "\"'“”‘’「」『』"
_TRAILING_STOPS = ".。!！?？,，;；、"


def _compact_lettering(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def _is_source_span(text: str, source: str) -> bool:
    if not text:
        return False
    if text in source:
        return True
    compact = _compact_lettering(text)
    return bool(compact) and compact in _compact_lettering(source)


def normalize_lettering_to_source(
    text: str | None, source: str, *, kind: str = "caption"
) -> str | None:
    """Return a source-faithful spelling of one lettering line, or None.

    Only mechanical differences are repaired: surrounding quotation marks and
    a final stop where the source has a comma or no stop. A paraphrase is not
    a source span and is dropped; the fidelity check itself is not loosened.
    """
    if not text or not str(text).strip() or not source:
        return None
    cleaned = str(text).strip()
    variants: list[str] = []

    def add(value: str) -> None:
        value = value.strip()
        if value and value not in variants:
            variants.append(value)

    add(cleaned)
    unquoted = cleaned.strip(_OUTER_QUOTES)
    add(unquoted)
    for base in list(variants):
        trimmed = base
        for _ in range(2):
            if not trimmed or trimmed[-1] not in _TRAILING_STOPS:
                break
            trimmed = trimmed[:-1].rstrip()
            add(trimmed)
    for variant in variants:
        if _is_source_span(variant, source):
            if kind == "caption":
                variant = _complete_caption_span(variant, source)
            return variant
    # Recover a source sentence when the paraphrase's opening, or a long
    # shared phrase, uniquely identifies it; otherwise drop the invented
    # wording rather than pretending it is faithful.
    compact = _compact_lettering(cleaned)
    if len(compact) < 4:
        return None
    prefix = compact[:4]
    if source.count(prefix) == 1:
        recovered = _source_sentence(source, source.find(prefix))
        if recovered:
            return _complete_caption_span(recovered, source) if kind == "caption" else recovered
    caption = _compact_lettering(cleaned.rstrip(_TRAILING_STOPS))
    minimum = max(6, len(caption) // 3)
    for size in range(len(caption), minimum - 1, -1):
        for offset in range(0, len(caption) - size + 1):
            phrase = caption[offset : offset + size]
            if source.count(phrase) != 1:
                continue
            recovered = _source_sentence(source, source.find(phrase))
            if recovered:
                return _complete_caption_span(recovered, source) if kind == "caption" else recovered
    return None


def _complete_caption_span(text: str, source: str) -> str:
    """Expand both ends of a caption that stops inside a source clause."""
    text = _complete_caption_start(text, source)
    return _complete_caption_end(text, source)


def _complete_caption_start(text: str, source: str) -> str:
    """Expand a span that starts inside a phrase back to the clause opening."""
    index = source.find(text)
    if index <= 0:
        return text
    if source[index - 1] in "。！？!?；;\n，,":
        return text
    start = index
    while start > 0 and source[start - 1] not in "。！？!?；;\n":
        start -= 1
    candidate = source[start : index + len(text)].strip()
    return candidate if _is_source_span(candidate, source) else text


def _complete_caption_end(text: str, source: str) -> str:
    """Extend a caption that ends at a comma into the rest of its sentence.

    A caption is not a complete clause when the source sentence continues
    after a comma. The extension is still a contiguous source span and does
    not invent words; if the source has no sentence stop, the span runs to the
    end of the source.
    """
    if not text or text[-1] not in "，,、;；":
        return text
    index = source.find(text)
    if index < 0:
        return text
    end = index + len(text)
    while end < len(source) and source[end] not in "。！？!?\n":
        end += 1
    if end < len(source) and source[end] in "。！？!?":
        end += 1
    candidate = source[index:end].strip()
    return candidate if candidate and _is_source_span(candidate, source) else text


def _source_sentence(source: str, index: int) -> str | None:
    if not source or index < 0 or index >= len(source):
        return None
    start = index
    while start < len(source) and source[start] in " \t\n":
        start += 1
    end = start
    while end < len(source) and source[end] not in "，,；;。！？!?":
        end += 1
    if end < len(source):
        end += 1
    recovered = source[start:end].strip()
    return recovered if _is_source_span(recovered, source) else None


def retain_source_lettering(text: str | None, source: str) -> str | None:
    """Keep a lettering string only when it is a contiguous span of ``source``.

    A trailing ellipsis is removed when the text before it is still in the
    source. Invented text is dropped.
    """
    if not text or not str(text).strip():
        return None
    cleaned = str(text).strip()
    if cleaned in source:
        return cleaned
    if cleaned.endswith("…"):
        stem = cleaned[:-1].rstrip("，,、;； ")
        if stem and stem in source:
            return stem
    return None


def scrub_lettering_panel(panel, source: str) -> bool:
    """Drop lettering that is not a contiguous span of ``source``."""
    changed = False
    for field in ("caption", "dialogue", "sfx"):
        current = getattr(panel, field, None)
        if not isinstance(current, str) or not current.strip():
            continue
        kept = retain_source_lettering(current, source)
        if kept != current:
            setattr(panel, field, kept)
            changed = True
    return changed


def sanitize_lettering_text(text: str | None, *, kind: str, script: Script) -> str | None:
    """Clean one lettering field for overlay / storage."""
    if not text or not str(text).strip():
        return None
    cleaned = str(text).strip()
    if script == "cjk":
        cleaned = strip_pinyin_glosses(cleaned)
        # Drop leftover latin-only tails after CJK (e.g. broken gloss remnants).
        if text_requires_cjk(cleaned):
            cleaned = re.sub(r"[A-Za-zĀ-žā-ž][A-Za-zĀ-žā-ž\s,.\-']{2,}$", "", cleaned).strip()
    cleaned = truncate_lettering(cleaned, kind=kind)
    return cleaned or None


def sanitize_plan_lettering(plan: ComicPagePlan, script: Script) -> ComicPagePlan:
    """Sanitize all caption/dialogue/sfx on a page plan."""
    panels: list[PagePanelSpec] = []
    for panel in plan.panels:
        data = panel.model_dump()
        for kind in ("caption", "dialogue", "sfx"):
            data[kind] = sanitize_lettering_text(getattr(panel, kind), kind=kind, script=script)
        panels.append(PagePanelSpec.model_validate(data))
    kept_kinds = {
        (p.panel_id, kind)
        for p in panels
        for kind in ("caption", "dialogue", "sfx")
        if getattr(p, kind)
    }
    boxes = [b for b in plan.lettering_boxes if (b.panel_id, b.kind) in kept_kinds]
    return plan.model_copy(update={"panels": panels, "lettering_boxes": boxes})


def _field_mismatch(text: str | None, script: Script) -> bool:
    if not text or not _LETTER_RE.search(text):
        return False
    has_cjk = text_requires_cjk(text)
    if script == "cjk":
        # Pure latin, or mostly latin gloss without enough CJK, is a mismatch.
        if not has_cjk:
            return True
        # Chinese + heavy pinyin still counts as polluted for mismatch retry.
        latin = sum(
            1
            for ch in text
            if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("\u00c0" <= ch <= "\u024f")
        )
        cjk = sum(1 for ch in text if text_requires_cjk(ch))
        return latin >= max(8, cjk // 2) and _PINYIN_PAREN_RE.search(text) is not None
    if script == "latin":
        return has_cjk and sum(1 for ch in text if text_requires_cjk(ch)) >= max(
            1, len(_LETTER_RE.findall(text)) // 2
        )
    return False


def lettering_field_mismatches(plan: ComicPagePlan, script: Script) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    if script not in ("cjk", "latin"):
        return out
    for panel in plan.panels:
        for kind in ("caption", "dialogue", "sfx"):
            val = getattr(panel, kind)
            if _field_mismatch(val, script):
                out.append((panel.panel_id, kind, val or ""))
    return out


def strip_mismatched_lettering(plan: ComicPagePlan, script: Script) -> ComicPagePlan:
    bad = {(p, k) for p, k, _ in lettering_field_mismatches(plan, script)}
    panels: list[PagePanelSpec] = []
    for panel in plan.panels:
        data = panel.model_dump()
        for kind in ("caption", "dialogue", "sfx"):
            if (panel.panel_id, kind) in bad:
                data[kind] = None
        panels.append(PagePanelSpec.model_validate(data))
    boxes = [b for b in plan.lettering_boxes if (b.panel_id, b.kind) not in bad]
    return plan.model_copy(update={"panels": panels, "lettering_boxes": boxes})
