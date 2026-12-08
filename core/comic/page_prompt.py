"""Deterministic finished-page image prompts from ComicPagePlan."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from core.comic.consistency import DEFAULT_PANEL_STYLE  # noqa: F401  (finished-page style)
from core.comic.identity import (
    ensure_character_l1,
    harden_human_identity_prompt,
    metaphor_identity_lock_line,
    metaphor_names_on_page,
    strip_held_props,
)
from core.comic.key_beats import covers_beats_prompt_line
from core.comic.layout_diversity import POSITIVE_LAYOUT_VARIETY_LINE
from core.comic.visual_bible import (
    ANTI_MULTI_AGE_COLLAGE_LINE,
    COSTUME_CHANGE_LOCK_LINE,
    HAIR_STABILITY_LINE,
    format_color_bible_block,
    format_identity_line,
    l1_from_canon,
    page_scoped_bible,
    parse_stage_ref,
    resolve_canonical_name,
    resolve_character_asset,
    wardrobe_banline_for_bible,
)
from core.comic.voice import timeline_prompt_lines
from core.schemas import CharacterAsset, ComicPagePlan, PagePanelSpec, Setting, VisualBible

# Agnes i2i silently drops negative_prompt, so this legacy string is no longer
# sent to the model. All constraints now live in positive prompt wording; the
# constant is kept as an audit record of the artifacts those constraints target.
FINISHED_PAGE_NEGATIVE_PROMPT = (
    "speech bubbles, thought bubbles, balloon tails, caption bars, caption boxes, "
    "text boxes, lettering, subtitles, watermark, signature, logo, "
    "any readable text, letters, words, characters, glyphs, numbers, "
    "pseudo-script, fake writing, gibberish text, scribbled letters, "
    "typography, calligraphy, "
    "newspaper headlines, printed columns of text, book pages with writing, "
    "signposts with writing, station signs with writing, shop signs with writing, "
    "posters with writing, labels with writing, screen text, UI text, "
    "monochrome black-and-white character sketch insets, uncolored lineart "
    "figures, rough character doodles, half-finished or unshaded panel art, "
    "character design sheet fragments inside the finished page, character design "
    "sheets, turnarounds, multi-view reference collages, model sheets, "
    "uncolored white-background lineart boxes, small sketch sub-frames, "
    "palette swatches, color charts, hex codes, reference labels, "
    "floating portrait insets, headshot cutouts copied from a design sheet, "
    "open books, sheet music, letters, notebooks, paper props, "
    "extra unnamed people, duplicate copies of a character, crowd of bystanders"
)

_NEGATIVE_PROMPT_STRICT_SUFFIX = ""


def render_finished_page_negative_prompt(
    *,
    strict: bool = False,
    lettering: Literal["deferred", "in_image"] = "deferred",
) -> str:
    """Deprecated: return an empty channel.

    The Agnes i2i workflow discards the server-side negative conditioning node.
    Keeping a non-empty value here would both fail to steer the image and make
    the render cache key depend on a string that never reaches the model.
    """
    return ""


# ``l1_from_canon`` appends the planner's verbatim evidence quotes
# ("source: “倚着栏杆”"). Those quotes exist for the *audit* trail: Qwen's text
# encoder reads Chinese, and a quote in the image prompt letters those glyphs
# onto the art (page_c0000_p0002 rendered a caption bar reading 倚着栏杆).
_SOURCE_QUOTES_RE = re.compile(r";\s*source:\s*.*$", re.IGNORECASE | re.MULTILINE)
_AUDIT_QUOTE_RE = re.compile(r"(?i)\bsource:\s*.*$", re.MULTILINE)
_AUDIT_QUOTE_FRAGMENT_RE = re.compile(r"(?i)[,;]?\s*source:.*?(?=[,;]|$)")
_AUDIT_QUOTED_TEXT_RE = re.compile(r"(?i)[,;]?\s*[“”\"']\s*[^\"“”',;]+?\s*[“”\"']\s*(?=[,;]|$)")
_NEGATIVE_WORD_RE = re.compile(
    r"(?i)\b(?:no|not|never|avoid|without|unless|forbidden|nothing|do not|does not)\b"
)
_NEGATIVE_CLAUSE_RE = re.compile(
    r"(?i)\b(?:no|not|never|avoid|without|unless|forbidden|nothing|do not|does not)\b|"
    r"\b(?:second copy|look-alike|bystander|younger|older|duplicate|"
    r"age progression|age regression|extra)\b|^no\b"
)
_CHROME_WORD_RE = re.compile(
    r"(?i)\b(?:caption|dialogue|sfx|lettering|speech bubble|thought bubble|"
    r"dialogue[_ -]?grid|spoken line|single spoken line|chrome|design sheet|"
    r"model sheet|turnaround|line art|readable text|glyph|"
    r"pseudo-script|comic panel|text|text box|bubble|subtitle|watermark|"
    r"signature|logo|letters|words|numbers|typography|calligraphy|headline|"
    r"printed column|book page|signpost|station sign|shop sign|poster|label|"
    r"screen text|ui text|sketch|lineart|palette swatch|color chart|hex code|"
    r"reference label|portrait inset|headshot|sheet music|notebook|paper prop|"
    r"diegetic|letterform|gibberish|scribble|unmarked|uncolored|white border|"
    r"white frame|border|overlays?|grid collage|flat labeled)\b"
)
_EXACT_LETTERING_LINE_RE = re.compile(
    r"(?i)^\s*(?:CAPTION|DIALOGUE|SFX)\s*\(exact\)|^\s*lettering:"
)
_ALLOWED_NEGATIVE_CLAUSE_RE = re.compile(r"(?i)the ONLY people in the image")
_POSITIVE_LOCKS = (
    "edge-to-edge fully colored painted artwork",
    "continuous physical staging",
    "locked identity",
    "locked outfit",
    "stable age",
    "fully open eyes",
    "clearly defined pupils and irises",
    "gaze follows the action",
    "pose follows the action",
    "the ONLY people in the image",
)
_SCENERY_POSITIVE_LOCKS = tuple(lock for lock in _POSITIVE_LOCKS if lock != "stable age")


def finalize_image_prompt(text: str, *, locks: tuple[str, ...] = _POSITIVE_LOCKS) -> str:
    """Return the image-model string for ``text``.

    Clauses that name lettering, chrome, or a prohibition are removed. A fixed
    positive lock list is appended. Call this at the return of every image prompt.
    """
    if not text:
        return ""
    cleaned = re.sub(r"(?i)\bsource:\b.*?(?=[,;\n]|$)", "", text)
    cleaned = _AUDIT_QUOTE_FRAGMENT_RE.sub("", cleaned)
    cleaned = _AUDIT_QUOTED_TEXT_RE.sub("", cleaned)
    cleaned = re.sub(r"(?i)\bchrome\b.*?(?=[,;\n]|$)", "", cleaned)
    cleaned = re.sub(r"(?i)\bsfx\b.*?(?=[,;\n]|$)", "", cleaned)
    lines = [
        line.strip()
        for line in cleaned.splitlines()
        if line.strip() and not _EXACT_LETTERING_LINE_RE.search(line)
    ]
    kept_lines: list[str] = []
    for line in lines:
        clauses = re.split(r"(?<=[;])\s+|(?<=[.!?])\s+|\s+—\s+", line)
        kept: list[str] = []
        for clause in clauses:
            cleaned_clause = _AUDIT_QUOTE_RE.sub("", _AUDIT_QUOTE_FRAGMENT_RE.sub("", clause))
            cleaned_clause = _AUDIT_QUOTED_TEXT_RE.sub("", cleaned_clause).strip(" ,;")
            if not cleaned_clause:
                continue
            if _ALLOWED_NEGATIVE_CLAUSE_RE.search(cleaned_clause) or not (
                _CHROME_WORD_RE.search(cleaned_clause)
                or _NEGATIVE_CLAUSE_RE.search(cleaned_clause)
                or _NEGATIVE_WORD_RE.search(cleaned_clause)
            ):
                kept.append(cleaned_clause)
        if kept:
            kept_lines.append(", ".join(kept))
    positive_locks = ", ".join(locks)
    if kept_lines:
        return "\n".join([*kept_lines, positive_locks]).strip()
    return positive_locks


def _positive_image_prompt(text: str, *, locks: tuple[str, ...] = _POSITIVE_LOCKS) -> str:
    return finalize_image_prompt(text, locks=locks)


def strip_source_quotes(text: str) -> str:
    """Drop the trailing ``; source: “…”`` evidence block from an L1 string."""
    if not text:
        return ""
    return _SOURCE_QUOTES_RE.sub("", text).strip(" ,;")


_strip_source_quotes = strip_source_quotes

_PLACEHOLDER_L1_RE = re.compile(r"⚠|unverified evidence|generic placeholder")


def _is_placeholder_l1(text: str) -> bool:
    """True when an L1 string is an audit placeholder, not drawable identity.

    The extractor writes Chinese-only audit notes ("少年, 次要角色，抱旧吉他的
    腼腆少年; ⚠ unverified evidence") when it has no verified appearance. Sent
    as the panel's identity line, the model gets no face, hair, or age and
    invents a different person per panel (the same 少年 drew as a small child
    in one panel and near-grown in the next).
    """
    return bool(_PLACEHOLDER_L1_RE.search(text or ""))


def _resolvable_character_asset(
    name: str, characters_by_name: dict[str, CharacterAsset]
) -> CharacterAsset | None:
    """Resolve *name*, falling back to a stage variant when the base is a stub.

    Stage plans may reference a character by its bare name while only the
    ``@stage`` variant (``少年@teen``) carries the hardened English identity.
    The base asset's Chinese audit placeholder gives the image model nothing to
    hold onto, so the same character ages per panel. Variants of the same
    character share the portrait, so preferring a variant's L1 keeps the locked
    face and pins one age.
    """
    asset = characters_by_name.get(name)
    if asset is None:
        return None
    if not _is_placeholder_l1(asset.l1_prompt or ""):
        return asset
    base, _stage = parse_stage_ref(name)
    best: CharacterAsset | None = None
    for other_name, other in characters_by_name.items():
        other_base, _other_stage = parse_stage_ref(other_name)
        if other_base != base or other is asset:
            continue
        if _is_placeholder_l1(other.l1_prompt or ""):
            continue
        if best is None:
            best = other
    return best or asset


def _age_lock_line(name: str) -> str:
    """One fixed age per character across every panel.

    The model aged the same character differently per panel (child, teen,
    adult variants of one 少年 on consecutive pages) even with a stable L1.
    A short per-character assertion pins the age band to whatever the identity
    line states.
    """
    return (
        f"AGE LOCK {name}: locked identity, stable age, and the same age in "
        "every panel, matching the age described above"
    )


def _character_desc_for_prompt(
    name: str,
    asset: CharacterAsset,
    visual_bible: VisualBible | None,
) -> str:
    if visual_bible is not None:
        base, stage = parse_stage_ref(name)
        canon = visual_bible.characters.get(base)
        if canon is None:
            base = resolve_canonical_name(base, visual_bible)
            canon = visual_bible.characters.get(base)
        if canon is not None:
            canon_desc = l1_from_canon(canon, stage)
            if canon_desc:
                return harden_human_identity_prompt(
                    name, strip_source_quotes(_strip_scene_palette(canon_desc, ""))
                )
    return harden_human_identity_prompt(
        name, strip_source_quotes(_strip_scene_palette(asset.l1_prompt or "", ""))
    )


def _reference_bindings(
    names: list[str],
    characters_by_name: dict[str, CharacterAsset],
    reference_images: list[str] | None,
    visual_bible: VisualBible | None = None,
) -> list[tuple[int, str]]:
    """Pair each sent reference image with the character who owns it.

    The provider receives portraits as an ordered array and does not label
    them. The prompt has to say which array slot is which person, in the same
    order the array is sent, or the model assigns the faces itself. A sent
    path may be a border-trimmed sidecar (``<stem>_trimmed``) of the asset's
    portrait, so match on the de-suffixed stem as well as the raw path.
    """
    if not reference_images:
        return []
    owners: dict[str, str] = {}
    for name in names:
        asset = resolve_character_asset(name, characters_by_name, visual_bible)
        path = getattr(asset, "portrait_local", None) if asset is not None else None
        if path and path not in owners:
            owners[path] = name
    bindings: list[tuple[int, str]] = []
    for index, path in enumerate(reference_images, start=1):
        owner = owners.get(path)
        if owner is None:
            candidate = Path(path)
            while owner is None:
                stem = candidate.stem
                suffix = None
                for known in ("_trimmed", "_neutral"):
                    if stem.endswith(known):
                        suffix = known
                        break
                if suffix is None:
                    break
                candidate = candidate.with_name(stem[: -len(suffix)] + candidate.suffix)
                owner = owners.get(str(candidate))
        if owner:
            bindings.append((index, owner))
    return bindings


def render_finished_page_prompt(
    plan: ComicPagePlan,
    *,
    characters_by_name: dict[str, CharacterAsset],
    settings_by_name: dict[str, Setting],
    style_guide: str = "",
    strict: bool = False,
    lettering: Literal["deferred", "in_image"] = "deferred",
    visual_bible: VisualBible | None = None,
    reference_images: list[str] | None = None,
) -> str:
    # Character locks are page-scoped. Style, era, and color stay; an off-page
    # canon must not enter the prompt or a future key.
    page_names = list(plan.reference_characters)
    for panel in plan.panels:
        page_names.extend(panel.characters)
    visual_bible = page_scoped_bible(visual_bible, page_names)
    lines: list[str] = [
        "Finished manga page, portrait single image,",
        "dynamic panel layout with clean empty gutters and varied cell shapes,",
        "every panel fully colored and shaded the same way, flat colors,",
        "each panel a separate framed composition with a clear empty gutter between",
        "cells: draw each person as a complete figure (whole body when standing),",
        "with each complete figure, hairstyle, and prop contained inside its own cell,",
        "reference portraits are fully colored painted art of one person each, "
        "supplying hair, clothes, facial proportions, and locked identity,",
        "each character keeps the same exact outfit in every panel, and each prop stays",
        "with its named owner: the character the action names holds that prop,",
    ]
    roster = list(plan.reference_characters)
    for panel in plan.panels:
        roster.extend(panel.characters)
    unique_page_names = list(dict.fromkeys(name for name in roster if name))
    reference_bindings = _reference_bindings(
        unique_page_names, characters_by_name, reference_images, visual_bible
    )
    if reference_bindings:
        # An unlabeled list of portraits has no owner. The model then copies
        # the strongest face onto every figure and the page has one person.
        lines.append(
            "Each reference image supplies one specific locked identity, in this order: "
            + "; ".join(
                f"reference image {index} is exactly {name}" for index, name in reference_bindings
            )
            + ". Draw that person with the hair, clothes, facial proportions, and "
            "locked identity of their own numbered reference, with fully open eyes, "
            "clearly defined pupils and irises, gaze following the action, and pose "
            "following the action, keeping each locked identity visually distinct."
        )
    scene_for_page = _page_scene(plan, settings_by_name)
    if scene_for_page:
        lines.append(f"Scene setting for the whole page: {scene_for_page}")
    if lettering == "deferred":
        lines.append(
            "edge-to-edge finished artwork, clean empty panel gutters, "
            "plain physical surfaces and physical objects only,"
        )
        if strict:
            lines.append(
                "STRICT: continuous painted artwork fills every cell, "
                "the cast and scene are the only subjects."
            )
    else:
        lines.append(
            "edge-to-edge finished artwork, clean empty panel gutters, "
            "plain physical surfaces and physical objects only,"
        )
        if strict:
            lines.append(
                "STRICT: continuous painted artwork fills every cell, "
                "the cast and scene are the only subjects."
            )
    effective_style = (
        visual_bible.style_guide
        if visual_bible is not None and visual_bible.style_guide
        else style_guide
    )
    if effective_style:
        lines.append(f"Style: {_strip_lineart_words(effective_style)}")
    if visual_bible is not None:
        color_block = _color_block_for_image(format_color_bible_block(visual_bible))
        if color_block:
            lines.append(color_block)
        lines.append(COSTUME_CHANGE_LOCK_LINE)
        lines.append(
            "Each character wears the exact outfit declared below in every panel: "
            "same garment, same color, locked outfit. Match each locked identity "
            "to the reference image numbered for that character."
        )
        lines.append(wardrobe_banline_for_bible(visual_bible))
        lines.append(ANTI_MULTI_AGE_COLLAGE_LINE)
        lines.append(HAIR_STABILITY_LINE)
        lines.append(_image_safe(POSITIVE_LAYOUT_VARIETY_LINE))
    lines.append(f"Page purpose: {_image_safe(plan.purpose)}")
    lines.append(f"Layout intent: {_image_safe(plan.layout_intent)}")
    beat_line = _image_safe(covers_beats_prompt_line(plan) or "")
    if beat_line:
        lines.append(beat_line)
    for line in timeline_prompt_lines(getattr(plan, "timeline", "") or ""):
        lines.append(_image_safe(line))
    metaphor_names = metaphor_names_on_page(plan, characters_by_name)
    if metaphor_names:
        lines.append(
            "CRITICAL character identity: Chinese nicknames are metaphorical, "
            "and each person is fully human:"
        )
        lines.extend(metaphor_identity_lock_line(name) for name in metaphor_names)
    # Character locks are page-scoped: one declaration per unique character.
    # Emitting the lock inside the per-panel loop repeats the same face for each
    # panel it appears in, which the image model reads as several look-alike
    # people instead of one recurring character.
    for name in unique_page_names:
        asset = resolve_character_asset(name, characters_by_name, visual_bible)
        if asset:
            ensure_character_l1(asset)
            desc = _character_desc_for_prompt(name, asset, visual_bible)
            if desc:
                lines.append(f"  character {name}: {desc}")
            if visual_bible is not None:
                base, _stage = parse_stage_ref(name)
                canon = visual_bible.characters.get(base)
                if canon is None:
                    base = resolve_canonical_name(base, visual_bible)
                    canon = visual_bible.characters.get(base)
                if canon is not None:
                    lines.append(f"  {format_identity_line(name, canon)}")
    if unique_page_names:
        cast = ", ".join(unique_page_names)
        lines.append(
            f"CRITICAL cast lock: the only people on this page are {cast}. "
            "Draw each of them once per panel they appear in, and keep them "
            "visually distinct: the locked gender, face, hairstyle and outfit "
            "declared above. Draw each named character exactly once per panel, "
            "with each locked identity visually distinct and the rest of the "
            "frame filled by scenery."
        )
    for i, panel in enumerate(plan.panels, start=1):
        lines.append(
            f"Panel {i} ({panel.panel_id}): role={panel.role}, shape={panel.shape_hint}, "
            f"shot={panel.shot}, action={_image_safe(panel.action)}"
        )
        panel_tl = getattr(panel, "timeline", "") or ""
        if panel_tl:
            for line in timeline_prompt_lines(panel_tl):
                lines.append(f"  {_image_safe(line)}")
        speaker = getattr(panel, "speaker", "") or ""
        if speaker:
            lines.append(f"  speaker={speaker}")
        if panel.setting_ref:
            setting = settings_by_name.get(panel.setting_ref)
            scene = getattr(setting, "scene_prompt", "") if setting else ""
            scene = _strip_lineart_words(scene)
            scene = _strip_setting_people(scene, list(panel.characters))
            lines.append(f"  setting={panel.setting_ref}: {scene}".rstrip(": "))
    return _positive_image_prompt("\n".join(lines))


# A positive prompt that names comic chrome draws the chrome, even in a
# negation ("no speech bubble", "not holding a letter"). These clauses are
# stripped; a letter the action actually stages ("reads a letter") stays.
_CHROME_CLAUSE_RE = re.compile(
    r"(?ix)\b(?:"
    r"speech bubbles?|thought bubbles?|bubbles?|caption bars?|caption boxes?|"
    r"dialogue[_ -]?grid|spoken line|single spoken line|"
    r"eyes?\s+(?:closed|softening|half-lidded|narrowed|downcast)|"
    r"half-lidded(?:\s+eyes?|\s+gaze)?|squint(?:s|ing|ed)?(?:\s+eyes?|\s+gaze)?|"
    r"closed eyes?|downcast eyes?|"
    r"sfx glyphs?|lettering chrome|lettering|post-processing|placeholders?|"
    r"diegetic|pseudo-script|blank aged paper|letterforms?|glyphs?|"
    r"readable text|readable characters?|"
    r"line of dialogue|dialogue\b|"
    # "she delivers the line", "as the line lands", "the line hangs": *line*
    # standing in for a spoken sentence drew a pseudo-script bubble
    # (page_c0001_p0001 p2-s4/p2-s5). Only the metaphor sense — a line of
    # speech — must go; staging a real line ("holds the fishing line") has no
    # article-free "the line" collocation with these verbs, and "deliver(s)
    # the line" / "the line lands|hangs" are always speech. Verbose mode
    # strips literal spaces from the pattern, so gaps are written as \s+.
    r"delivers?\s+the\s+line|delivering\s+the\s+line|"
    r"the\s+line\s+(?:lands|landed|hangs|hung|drops|dropped)|"
    r"(?:says|speaks|utters|murmurs|whispers|delivers)\b[^,;.]*\b(?:his|her|their|its)?\s*(?:line|lines)\b|"
    r"the\s+(?:lines?)\b(?![^,;.]*\b(?:fishing|wire|rope|power|phone|story|plot|horizon|"
    r"coast|shore|ridg|front|battle|hold|draw|writ|read|ink|finger|bass|guitar|melody|brow)\b)"
    r")\b"
)
_NEGATED_PROP_RE = re.compile(
    r"(?ix)\b(?:no|not|never|without|avoid|unless)\b[^.]*\b(?:"
    r"letters?|books?|newspapers?|sheet music|notebooks?"
    r")\b"
)
_LETTER_USAGE_RE = re.compile(r"(?i)\b(outlines and lettering|lettering)\b")


def _image_safe(text: str) -> str:
    """Drop clauses that name bubbles, eye states, or a forbidden paper prop.

    The planner writes actions such as "a speech bubble carries her line" and
    shared lines such as "not holding a letter". Either phrase puts the object
    on the page. A clause is one comma- or semicolon-separated piece; only the
    pieces that name the object are removed, so the staging around them stays.
    An action that really stages the prop ("reads a letter") is kept. Eye-state
    phrasing is replaced by positive open-eye geometry rather than negated.
    """
    if not text:
        return ""
    kept: list[str] = []
    # A sentence is its own clause: "She smiles. A speech bubble carries her
    # line." must lose the second sentence, not the smile.
    for clause in re.split(r"(?<=[,;])\s+|(?<=[.!?])\s+|\s+—\s+", text):
        if _CHROME_CLAUSE_RE.search(clause) or _NEGATED_PROP_RE.search(clause):
            if re.search(
                r"(?i)eyes?\s+(?:closed|softening|half-lidded|narrowed|downcast)|"
                r"half-lidded|squint(?:s|ing|ed)?|closed eyes?",
                clause,
            ):
                kept.append("fully open eyes, clearly defined pupils and irises")
            continue
        kept.append(clause)
    cleaned = " ".join(kept).strip(" ,;")
    cleaned = re.sub(r"(?i)[,;]?\s*[“\"'][^“\"']+[”\"']\s*(?=[,;]|$)", "", cleaned)
    cleaned = re.sub(r"(?i)\b(?:https?://|www\.)\S+", "", cleaned)
    cleaned = re.sub(
        r"(?i)\b(?:[a-z0-9\uFF21-\uFF3A\uFF41-\uFF5A]+\.)+[a-z\uFF21-\uFF3A\uFF41-\uFF5A]{2,}\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"[,;]?\s*[^,;]*[\uFF00-\uFFEF][^,;]*(?=[,;]|$)", "", cleaned)
    return cleaned.strip(" ,;")


# "Ink line art" and "design sheet" in a positive prompt become an uncolored
# sketch panel. The finished page is fully colored; those phrases are removed
# from style and setting text before it is sent.
_LINEART_PHRASE_RE = re.compile(
    r"(?i)\b(?:clean\s+)?black\s+ink\s+line\s*art\b|\bink\s+line\s*art\b|\bline\s*art\b"
    r"|\bcharacter\s+design\s+sheets?\b|\bdesign\s+sheets?\b|\bmodel\s+sheets?\b"
    r"|\bturnarounds?\b"
)


def _strip_lineart_words(text: str) -> str:
    """Remove the phrases that make a colored page sprout a sketch panel."""
    if not text:
        return ""
    cleaned = _LINEART_PHRASE_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    return re.sub(r"([,;:])\s*[,;:]+", r"\1", cleaned).strip(" ,;")


# A setting description that stages *people* ("one young man sits at the
# counter, one young woman reads nearby") fights the cast lock: the cast may
# name fewer people than the prose asserts, and the model duplicates the one
# reference face it has to satisfy both. Setting prose is scenery authority;
# people are declared by the character lines only. Clauses naming a known cast
# member are kept (they describe that character's staging), the rest of the
# scenery is kept too.
_SETTING_PERSON_RE = re.compile(
    r"(?i)\b(?:one|two|three|a|an|another)\s+"
    r"(?:[a-z-]+\s+){0,2}?"
    r"(?:man|woman|boy|girl|person|figure|male|female|gentleman|lady)s?\b"
    r"[^,;.]*"
)
_SETTING_PEOPLE_PAIR_RE = re.compile(
    r"(?i)\btwo\s+(?:[a-z-]+\s+){0,2}?(?:men|women|people|figures|boys|girls)s?\b[^,;.]*"
)
# Plural-crowd nouns: "passengers leaning on it" drew a sliced ferry-cabin
# strip along the panel edge (page_c0000_p0000-g0001/g0002) — the model
# materialized the crowd as a pasted band. Same treatment as named clauses.
_SETTING_CROWD_RE = re.compile(
    r"(?i)\b(?:passengers?|crowds?|onlookers?|bystanders?|commuters?|travelers?|"
    r"pedestrians?|spectators?)\b[^,;.]*"
)

_PANEL_NO_TEXT_BAN = "clean artwork, ready for text to be placed on top"

# The bible's global style guide mixes craft words ("soft cel shading") with
# chapter scenery ("cool misty river palette with warm lighthouse accents").
# Sent wholesale into every panel prompt it leaked chapter-1 geography into
# chapter-2 interiors: the inn panels grew a lighthouse outside the window
# (page_c0001_p0002-g0000, reproduced 3/3). A style clause that names scenery
# the panel's own scene never mentions is dropped; craft clauses stay.
_PANEL_SCENE_NOUNS = (
    "river",
    "lighthouse",
    "ferry",
    "boat",
    "ship",
    "shore",
    "coast",
    "sea",
    "ocean",
    "lake",
    "mist",
    "fog",
    "mountain",
    "forest",
    "city",
    "street",
    "harbor",
    "harbour",
    "pier",
    "deck",
    "rail",
    "waterfall",
    "valley",
    "canyon",
    "desert",
    "snow",
    "rain",
    "sky",
    "sunset",
    "dawn",
    "dusk",
    "riverlight",
    "water",
)

_SCENE_CLAUSE_SPLIT_RE = re.compile(r"[;]")


def _strip_scene_palette(style: str, scene: str) -> str:
    """Drop style clauses naming scenery absent from the panel's scene.

    Clause = a semicolon/comma piece. A clause is dropped when it mentions a
    scene noun that the panel's scene text does not; "soft cel shading" has
    no scene noun and always survives, and a riverside scene keeps its
    "misty river palette".
    """
    if not style:
        return ""
    scene_lower = (scene or "").lower()
    kept: list[str] = []
    # Split on semicolons and commas, keeping ", and"-style joins readable.
    for clause in re.split(r"[;,]", style):
        token = clause.strip()
        if not token:
            continue
        lowered = token.lower()
        offenders = [
            noun for noun in _PANEL_SCENE_NOUNS if noun in lowered and noun not in scene_lower
        ]
        if offenders and not any(noun in scene_lower for noun in _PANEL_SCENE_NOUNS):
            continue
        kept.append(token)
    cleaned = ", ".join(kept)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;")
    return cleaned


# Style for a single full-bleed panel image. The finished-page style constant
# says "comic panel" and the visual-bible block says "design sheets", and both
# words drew a white border frame around the art (page_c0001_p0000-g0002):
# the workflow's negative node is empty, so a positive "no white borders"
# would only remind the model borders exist. Describe the wanted geometry
# instead: art all the way to every edge.
PANEL_FULL_BLEED_STYLE = (
    "one single full-bleed illustration, edge-to-edge artwork, "
    "soft cel shading, flat colors, cinematic composition"
)


def render_page_panel_prompt(
    plan: ComicPagePlan,
    panel: PagePanelSpec,
    *,
    characters_by_name: dict[str, CharacterAsset],
    settings_by_name: dict[str, Setting],
    style_guide: str,
    visual_bible: VisualBible | None = None,
    reference_images: list[str] | None = None,
    strict: bool = False,
) -> str:
    """Prompt for ONE panel of a page plan, drawn as its own image.

    Identity comes from the character descriptions plus the reference images;
    the cast count is asserted so the model cannot invent extra figures, the
    action is scrubbed of people-assertions the cast does not name, and beat
    bookkeeping never reaches the image prompt.
    """
    scene = _page_scene(plan, settings_by_name)
    cast_names = [parse_stage_ref(name)[0] for name in panel.characters if name]
    labels = _panel_cast_labels(panel, characters_by_name, reference_images, visual_bible)
    descs: list[str] = []
    age_locks: list[str] = []
    for name in panel.characters:
        asset = resolve_character_asset(name, characters_by_name, visual_bible)
        if asset is None or _is_placeholder_l1(asset.l1_prompt or ""):
            fallback = _resolvable_character_asset(name, characters_by_name)
            if fallback is not None:
                asset = fallback
        if asset is not None:
            desc = _character_desc_for_prompt(name, asset, visual_bible)
            desc = _strip_scene_palette(strip_source_quotes(desc), scene)
            # Character descriptions carry the bible's per-character palette
            # notes, written as scenery ("mist tones drawn from the river
            # light") or as props ("worn wood brown on the old guitar"): the
            # scenery leaks chapter 1 into chapter 2, and the prop put the
            # guitar in 少年's hands in every panel. Props belong to the action.
            desc = _drop_nickname_clauses(strip_held_props(desc))
            descs.append(f"{labels[name]}: {_relabel(desc, labels, characters_by_name)}")
            age_locks.append(_age_lock_line(labels[name]))
    cast_labels = [labels[name] for name in panel.characters if name]
    count = len(cast_names)
    if count == 0:
        count_line = "Pure scenery fills the frame; scenery only"
    elif count == 1:
        count_line = (
            f"Exactly 1 character in this panel: {cast_labels[0]} — "
            f"draw {cast_labels[0]} only once as the ONLY people in the image, "
            "with the remaining frame filled by scenery"
        )
    else:
        joined = ", ".join(cast_labels)
        count_line = (
            f"Exactly {count} characters in this panel: {joined} — "
            "each drawn exactly once, each character rendered only once, "
            "the ONLY people in the image, "
            "with the remaining frame filled by scenery"
        )
    action = _image_safe(_strip_setting_people(panel.action or "", cast_names))
    action = _strip_narrative_metaphors(action)
    action = _rewrite_foreground_occlusion(action)
    action = _relabel(action, labels, characters_by_name)
    # The planner writes poetry; the image model paints it literally.
    # c0001 p0 drew a glowing note at the boy's lips from "his lips part
    # between notes" and a waist-high flame from "the lantern flame leans
    # with the note". Metaphor clauses are dropped above, and symbols the
    # models love to materialize are banned with positive geometry wording
    # (the Agnes i2i channel drops negative prompts).
    fidelity_line = (
        "physical objects only, literal visible action of the scene, "
        "continuous painted artwork from edge to edge"
    )
    if strict:
        ban = "clean continuous artwork, the declared cast and scene are the only subjects"
    else:
        ban = "clean continuous artwork, edge-to-edge fully colored painted surface"
    if count == 1:
        # A single-cast close-up drew a small second boy with a guitar
        # (page_c0001_p0002-g0000): the model added a child-sized extra
        # figure although the reference shows one person. Spell out both
        # sizes it invents.
        ban = f"{ban}; {cast_labels[0]} is the only person at any size or age"
    if reference_images:
        bindings = _reference_bindings(
            list(panel.characters), characters_by_name, reference_images, visual_bible
        )
        if bindings:
            # The label already names the image slot; say what the slot gives.
            ban = (
                f"{ban}; each person has exactly the face, hair, and clothes "
                "shown in their own image"
            )
        # The i2i reference pins the pose too: repro 3/3 copied the portrait's
        # scarf-adjusting pose while the action said "chin on palm". State
        # where the pose comes from.
        pose_line = (
            "pose follows the action, gaze follows the action, fully open eyes, "
            "clearly defined pupils and irises, with the reference portrait supplying "
            "hair, clothes, facial proportions, and locked identity"
        )
    else:
        pose_line = ""
    style = f"{style_guide}, {PANEL_FULL_BLEED_STYLE}" if style_guide else PANEL_FULL_BLEED_STYLE
    style = _strip_scene_palette(style, scene) if style_guide else style
    style = ", ".join(
        clause.strip()
        for clause in re.split(r"[,;]", style)
        if clause.strip()
        and not _CHROME_WORD_RE.search(clause)
        and not _NEGATIVE_WORD_RE.search(clause)
    )
    panel_locks = _POSITIVE_LOCKS if count else _SCENERY_POSITIVE_LOCKS
    parts = [
        p
        for p in (
            scene,
            *descs,
            count_line,
            *age_locks,
            action,
            fidelity_line,
            pose_line,
            ban,
            style,
        )
        if p
    ]
    return _positive_image_prompt(_drop_cjk(", ".join(parts)), locks=panel_locks)


# Qwen's text encoder reads Chinese and letters it onto the art: a panel
# prompt naming 少年 drew 少年 in the corner (comic_out c0001-p0000-g0002).
# Every glyph that survives relabeling is dropped before the prompt is sent.
_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]+")


def _drop_cjk(text: str) -> str:
    cleaned = _CJK_RUN_RE.sub("", text or "")
    cleaned = re.sub(r"\s+([,;:.])", r"\1", cleaned)
    cleaned = re.sub(r"([,;])(\s*[,;])+", r"\1", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,;")


def _panel_cast_labels(
    panel: PagePanelSpec,
    characters_by_name: dict[str, CharacterAsset],
    reference_images: list[str] | None,
    visual_bible: VisualBible | None,
) -> dict[str, str]:
    """Neutral, glyph-free label per cast member of one panel.

    A member with a reference image is ``the person in image N`` — Qwen
    Image Edit's own phrasing for multi-image input, so the label is also the
    binding. A member without one is ``person N`` by cast position. ``person``
    carries no gender or age: the identity line states both.
    """
    bound = {
        owner: index
        for index, owner in _reference_bindings(
            list(panel.characters), characters_by_name, reference_images, visual_bible
        )
    }
    labels: dict[str, str] = {}
    for position, name in enumerate(panel.characters, start=1):
        if not name or name in labels:
            continue
        index = bound.get(name)
        labels[name] = f"the person in image {index}" if index else f"person {position}"
    return labels


def _relabel(
    text: str, labels: dict[str, str], characters_by_name: dict[str, CharacterAsset]
) -> str:
    """Replace each cast member's name (base, stage ref, aliases) with its label."""
    if not text:
        return ""
    spellings: dict[str, str] = {}
    for name, label in labels.items():
        base = parse_stage_ref(name)[0]
        asset = characters_by_name.get(name) or characters_by_name.get(base)
        for spelling in (name, base, *(asset.aliases if asset is not None else [])):
            if spelling:
                spellings.setdefault(spelling, label)
    for spelling in sorted(spellings, key=len, reverse=True):
        text = text.replace(spelling, spellings[spelling])
    return text


def _drop_nickname_clauses(desc: str) -> str:
    """Drop the 'X is a metaphorical Chinese nickname' lead.

    With the animal glyph out of the prompt there is nothing to explain away,
    and naming a Chinese nickname only invites lettering. The human-figure
    lock that follows the lead stays.
    """
    return ", ".join(
        clause.strip()
        for clause in re.split(r"[,;]", desc)
        if clause.strip() and "nickname" not in clause.lower()
    )


# pattern removes one clause; what remains is the literal staging.
_METAPHOR_CLAUSE_RE = re.compile(
    r"(?i)[,;]?\s*(?:his|her|its|their)?\s*(?:lips?|mouth|flame|candle|fire|smoke|shadow|reflection"
    r"|light|wind|melody|tune|note[s]?|music)\b[^,;.]*"
    r"(?:\b(?:note[s]?|melody|tune|music|song|hum(?:ming)?|rhythm|breath)\b[^,;.]*|[,(]?\s*"
    r"lean(?:s|ing)?\b[^,;.]*)"
)


def _strip_narrative_metaphors(action: str) -> str:
    """Rewrite planner poetry to literal staging.

    "His lips part between notes, the tune unnamed" put a glowing note at a
    character's mouth; "the lantern flame leans with the note and settles"
    drew a waist-high magical flame. Any clause tying a physical object to a
    sound metaphor (notes, tune, melody, the hum) is dropped; the plain
    action before the semicolon survives. Abstract "the tune unnamed" style
    appositives go too.
    """
    if not action:
        return action
    cleaned = _METAPHOR_CLAUSE_RE.sub("", action)
    # Collapse separators left behind by removed clauses.
    cleaned = re.sub(r"\s+,", ",", cleaned)
    cleaned = re.sub(r",\s*,", ", ", cleaned)
    cleaned = re.sub(r";\s*,", ";", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = cleaned.strip(" ,;")
    return cleaned or action


# Over-the-shoulder / back-to-camera / silhouette staging commands the model
# to paste a partial figure along the panel edge. Given full-body portrait
# references it copies one wholesale: page_c0000_p0000-g0002 grew a sliced
# ferry-cabin strip on the left edge ("Over 沈知意's shoulder (her back ...
# fill the left foreground)") and page_c0001_p0001-g0000 grew a black
# silhouette block on the right ("the near figure is a dark silhouette").
# Both figures are always named cast members, so staging both fully visible
# loses nothing the novel wrote.
_OCCLUSION_SILHOUETTE_RE = re.compile(
    r"(?i)[,;]?\s*(?:the\s+)?near\s+figures?\s+is\s+(?:a|an)\s+\w*\s*silhouette\b[^,;.]*"
    r"|[,;]?\s*\w*\s*silhouettes?\s*\([^)]*\)[^,;.]*"
    r"|[,;]?\s*(?:two|both)?\s*small\s+silhouettes?\b[^,;.]*"
)
# "two small silhouettes (沈知意 in her scarf, the boy with the guitar) lean
# on the rail" — the parenthetical must go but the action after it stays, so
# this pattern is replaced surgically instead of clause-dropped.
_SILHOUETTE_PAREN_RE = re.compile(r"(?i)\b(?:\w+\s+){0,2}silhouettes?\s*\([^)]*\)")
_SILHOUETTE_PAREN_REPLACEMENT = "the two characters lean side by side"


_OCCLUSION_SHOULDER_RE = re.compile(
    r"(?i)^over\s+(?:the\s+)?[a-z\u4e00-\u9fff']+(?:'s)?\s+shoulder\s*:\s*"
    r"|[,;]?\s*over\s+\S+(?:'s)?\s+shoulder\b[^,;.]*"
    r"|[,;]?\s*\(her\s+back\s+and\s+[^)]*\)[^,;.]*"
    r"|[,;]?\s*her\s+back\s+(?:and\s+\S+\s+edge\s+)?(?:fill|fills|filling)\s+the\s+left\s+foreground\b[^,;.]*"
    r"|[,;]?\s*backs?\s+to\s+(?:us|the\s+camera)\b[^,;.]*"
)
_OCCLUSION_REPLACEMENT = (
    "both characters fully visible in the same medium shot, complete "
    "fully visible figures extending through the frame"
)


def _rewrite_foreground_occlusion(action: str) -> str:
    """Replace edge-pasting staging with whole-figure framing.

    The planner writes camera angles ("over his shoulder", "backs to us",
    "the near figure is a dark silhouette") that a full-body-reference i2i
    model renders by pasting a reference image along the panel edge — a
    straight vertical seam splitting the panel into two unrelated scenes.
    Every figure such a clause hides is a named cast member, so the fix is
    deterministic: drop the occlusion clauses and assert both figures are
    fully in frame.
    """
    if not action:
        return action
    cleaned = _SILHOUETTE_PAREN_RE.sub(_SILHOUETTE_PAREN_REPLACEMENT, action)
    cleaned = _OCCLUSION_SILHOUETTE_RE.sub("", cleaned)
    cleaned = _OCCLUSION_SHOULDER_RE.sub("", cleaned)
    if cleaned == action:
        return action
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:")
    if not cleaned:
        return action
    return f"{cleaned}, {_OCCLUSION_REPLACEMENT}"


_CLAUSE_DELIMS = {",": "\x00", ";": "\x01", ".": "\x02"}
_DELIM_RESTORE = {v: k for k, v in _CLAUSE_DELIMS.items()}


def _split_clauses(text: str) -> list[str]:
    """Split *text* on clause delimiters, ignoring separators inside parens.

    Planner actions nest parentheticals ("two small silhouettes (沈知意 in
    her scarf, the boy with the guitar) lean on the rail"); splitting
    blindly on commas orphans the closing fragment, the cast-name check
    loses its anchor, and the whole staging clause is dropped or mangled.
    """
    if not text:
        return []
    protected: list[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if depth and ch in _CLAUSE_DELIMS:
            protected.append(_CLAUSE_DELIMS[ch])
        else:
            protected.append(ch)
    clauses = re.split(r"(?<=[,;.])\s+", "".join(protected))
    for key, char in _DELIM_RESTORE.items():
        clauses = [clause.replace(key, char) for clause in clauses]
    return clauses


def _strip_setting_people(text: str, cast_names: list[str] | None = None) -> str:
    """Drop clauses from *setting* prose that assert extra people."""
    if not text:
        return ""
    cast = [name for name in (cast_names or []) if name]
    kept: list[str] = []
    for clause in _split_clauses(text):
        if (
            _SETTING_PEOPLE_PAIR_RE.search(clause)
            or _SETTING_PERSON_RE.search(clause)
            or _SETTING_CROWD_RE.search(clause)
        ):
            # A clause that names a cast member describes that character's
            # staging, not an extra person: keep it.
            if not any(name and name in clause for name in cast):
                continue
        kept.append(clause)
    cleaned = " ".join(kept).strip(" ,;")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned


def _page_scene(plan: ComicPagePlan, settings_by_name: dict[str, Setting]) -> str:
    """One top-level setting directive for the whole page.

    A chapter's setting used to appear only as a trailing ``setting=`` line on
    each panel, where the global riverside look drowned it out and the second
    chapter still rendered a river. Lifting the distinct scene descriptions to
    the top makes the current chapter's location dominate the inherited look.
    """
    cast_names = list(plan.reference_characters)
    for panel in plan.panels:
        cast_names.extend(panel.characters)
    scenes: list[str] = []
    for panel in plan.panels:
        if not panel.setting_ref:
            continue
        setting = settings_by_name.get(panel.setting_ref)
        scene = getattr(setting, "scene_prompt", "") if setting else ""
        scene = _strip_lineart_words(scene).strip()
        scene = _strip_setting_people(scene, cast_names)
        if scene and scene not in scenes:
            scenes.append(scene)
    return "; ".join(scenes)


def _color_block_for_image(block: str) -> str:
    """A palette swatch labelled "for lettering" makes the page draw a chart."""
    if not block:
        return ""
    lines = []
    for line in block.splitlines():
        cleaned = _LETTER_USAGE_RE.sub("", line)
        cleaned = re.sub(r"\(\s*\)", "", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).rstrip()
        if cleaned.strip():
            lines.append(cleaned)
    return "\n".join(lines)
