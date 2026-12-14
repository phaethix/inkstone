"""core.screenwriter — structured extraction and storyboard planning.

Turns raw novel text into the structured contracts (``StoryElements``,
``Storyboard``) the rest of the pipeline consumes, by driving a ChatProvider's
forced function calling. Also applies light content-safety hygiene: a policy
constraint is injected as the system prompt, and caller text can be sanitized
of banned terms before it is sent so the provider's filter is less likely to
reject the call.
"""

import json
import logging
import re

import requests

from core.api import get_chat_provider
from core.comic.adaptation import assign_panel_beat_ids
from core.comic.lettering_lang import (
    lettering_field_mismatches,
    sanitize_plan_lettering,
    source_lettering_script,
    strip_mismatched_lettering,
)
from core.comic.runs import note_chat_attempt, note_chat_failure
from core.harness.request import ChatRequest
from core.harness.spec import Harness, genre_block, render_stage, system_prompt
from core.harness.tripwire import assert_no_quality_verdicts
from core.schemas import (
    ComicPagePlanSet,
    KeyBeatSet,
    PageScript,
    Storyboard,
    StoryElements,
    VisualBible,
    VisualBibleReconcileResult,
    to_tool_schema,
)

logger = logging.getLogger(__name__)


async def _audited_chat(chat, messages, tools, tool_choice):
    """Issue one forced call and audit it when a run has bound a scope."""
    system_text = "\n".join(
        str(message.get("content", "")) for message in messages if message.get("role") == "system"
    )
    assert_no_quality_verdicts(system_text=system_text, tools=tools)
    note_chat_attempt(json.dumps(messages, ensure_ascii=False))
    try:
        return await chat.chat_function_call(messages, tools, tool_choice)
    except Exception as exc:  # noqa: BLE001 — log the class, then keep the chat error
        note_chat_failure(exc)
        raise


# The invariant system prompt lives in ``core/harness/data/common/system.md``.
# It is read once at import; a prompt edit is a file diff, not a buried string.
SYSTEM_PROMPT = system_prompt()

EXTRACT_TOOL = to_tool_schema(
    StoryElements,
    "extract_story_elements",
    "Extract character and setting assets from a novel excerpt.",
)
STORYBOARD_TOOL = to_tool_schema(
    Storyboard,
    "plan_storyboard",
    "Plan the comic panels for one chunk of text as structured data. "
    "When key beats are provided, set beat_ids on the panels that stage them.",
)
_ART_ONLY_STORYBOARD_TOOL = to_tool_schema(
    Storyboard,
    "plan_storyboard",
    "Plan the comic panels for one chunk of text as edge-to-edge painted "
    "artwork. Stage visible action, gesture, and scenery. "
    "When key beats are provided, set beat_ids on the panels that stage them.",
)
PAGE_PLAN_TOOL = to_tool_schema(
    ComicPagePlanSet,
    "plan_comic_pages",
    "Plan finished comic pages for one text unit: per-page purpose, "
    "dynamic layout_intent, panel specs with source-language lettering, and "
    "lettering_boxes as normalized 0-1 page rectangles. "
    "When key beats are provided, set covers_beats on pages that stage them.",
)
_ART_ONLY_PAGE_PLAN_TOOL = to_tool_schema(
    ComicPagePlanSet,
    "plan_comic_pages",
    "Plan finished comic pages as edge-to-edge painted artwork: per-page "
    "purpose, dynamic layout_intent, and panels that stage visible action, "
    "gesture, and scenery. "
    "When key beats are provided, set covers_beats on pages that stage them.",
)
KEY_BEATS_TOOL = to_tool_schema(
    KeyBeatSet,
    "extract_key_beats",
    "Extract dramatizable turning points (key beats) that must be shown as "
    "drawable comic scenes, not caption-only summaries. Cap at about 12 beats.",
)
RECONCILE_BIBLE_TOOL = to_tool_schema(
    VisualBibleReconcileResult,
    "reconcile_visual_bible",
    "Build or update the project visual bible: merge aliases, attach age stages, "
    "lock style_guide and color palette, emit CharacterCanon entries.",
)

# Optional local scrub list. Empty by default: content policy is enforced by the
# system prompt + upstream provider filters. Callers may pass a non-empty
# ``banned`` list (or replace this tuple) when project policy needs local redaction.
DEFAULT_BANNED_TERMS: tuple[str, ...] = ()

_SOURCE_URL_RE = re.compile(r"(?i)(?:https?://|www\.)\S+")
_SOURCE_DOMAIN_RE = re.compile(
    r"(?i)\b(?:[a-z0-9\uFF21-\uFF3A\uFF41-\uFF5A]+\.)+[a-z\uFF21-\uFF3A\uFF41-\uFF5A]{2,}\b"
)
_SOURCE_LINE_NOISE_RE = re.compile(r"(?i)\b(?:txt|com|net|org|www)\b")


def _tool_choice(name: str) -> dict:
    return {"type": "function", "function": {"name": name}}


# Each builder is the single place a stage's messages, tools, and forced tool
# choice are assembled. The pipeline builds the request once, sends it, and
# uses ``request.digest()`` as the stage's cache identity — so a prompt or
# schema edit can never hit a stale plan.
def build_extract_request(
    text: str,
    *,
    harness: Harness | None = None,
    model: str = "",
) -> ChatRequest:
    """The extract request for one chunk."""
    values = {"source_chunk": sanitize_text(text)}
    user = (
        harness.render_stage("extract", values)
        if harness is not None
        else render_stage("extract", values)
    )
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        tools=[EXTRACT_TOOL],
        tool_choice=_tool_choice("extract_story_elements"),
    )


BEATS_PER_1000_CHARS_LOW = 1.5
BEATS_PER_1000_CHARS_HIGH = 3.0
# A very long chunk is not sliced into clause-sized beats: past this the band
# stops widening, because "one beat per sentence" is a summary, not a beat list.
BEAT_BAND_CEILING = (8, 18)
# Below this a chunk is too short to carry a full band, so it asks for one beat
# rather than the floor of a normal chapter. Ten characters does not contain four
# turning points, and saying so taught the extractor to pad.
_TINY_EXCERPT_CHARS = 200


def _beat_band(excerpt_chars: int) -> tuple[int, int]:
    """The beat-count band for a chunk of ``excerpt_chars`` characters.

    ``Prefer 4–12 beats`` was one sentence for a 200-character excerpt and a
    4,594-character one, and measurement on the latter returned 15, 7 and 7 beats
    across three runs of the same input. Fifteen satisfied "prefer" while sitting
    outside the stated range, and the panels that followed were 31, 15 and 10 —
    2.07, 2.14 and 1.43 panels per beat. The beat count is what the panel budget
    scales from, so a band that does not move with the input hands that variance
    downstream.

    The band is derived from length at the rate a chapter reads at: 1.5 to 3
    beats per 1,000 characters, so a 4,594-character chunk is asked for 7–14 and
    a 1,055-character one for 2–3, rather than both being asked for 4–12.

    Two ends need care. A very short excerpt is not asked for the floor of a
    chapter — it gets a band of one, because padding a two-line scene into three
    turning points is worse than staging it in one panel. A very long chunk stops
    widening at the ceiling, because a beat finer than a scene is a clause.
    """
    chars = max(0, int(excerpt_chars))
    if chars < _TINY_EXCERPT_CHARS:
        return 1, 2
    low = max(2, round(chars / 1000 * BEATS_PER_1000_CHARS_LOW))
    high = max(low + 1, round(chars / 1000 * BEATS_PER_1000_CHARS_HIGH))
    low = min(low, BEAT_BAND_CEILING[0])
    high = min(high, BEAT_BAND_CEILING[1])
    if high <= low:
        high = low + 1
    return low, high


def _beat_band_sentence(excerpt_chars: int) -> str:
    """The beat-count sentence, with the length it scales from named inline."""
    low, high = _beat_band(excerpt_chars)
    return f"This excerpt is about {excerpt_chars} characters long, so aim for {low}–{high} beats. "


def build_beats_request(
    text: str,
    elements: StoryElements,
    *,
    harness: Harness | None = None,
    model: str = "",
) -> ChatRequest:
    """The key-beats request for one text unit."""
    text = sanitize_text(text)
    values = {
        "source_chunk": text,
        "elements_json": elements.model_dump_json(),
        "beat_band": _beat_band_sentence(len(text)),
    }
    user = (
        harness.render_stage("beats", values)
        if harness is not None
        else render_stage("beats", values)
    )
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        tools=[KEY_BEATS_TOOL],
        tool_choice=_tool_choice("extract_key_beats"),
    )


def build_storyboard_request(
    text: str,
    elements: StoryElements,
    *,
    key_beats: KeyBeatSet | None = None,
    panel_budget: int | None = None,
    enforce_budget: bool = False,
    tier: str | None = None,
    genre: str | None = None,
    harness: Harness | None = None,
    model: str = "",
    lettering: bool = True,
) -> ChatRequest:
    """The storyboard request for one chunk.

    ``tier`` reaches the budget sentence so B and C ask for different things;
    without it the two tiers send the same words and differ only by a number.
    """
    from core.config import genre as config_genre

    name = genre if genre is not None else config_genre()
    domain = harness.genre_block(name) if harness is not None else genre_block(name)
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT
    beats_blob = ""
    if key_beats is not None and key_beats.beats:
        beats_blob = (
            "Key beats to stage (set beat_ids on the panels that show them):\n"
            f"{key_beats.model_dump_json()}\n\n"
        )
    values = {
        "source_chunk": sanitize_text(text),
        "elements_json": elements.model_dump_json(),
        "beats_blob": beats_blob,
        "budget_sentence": _budget_sentence(
            panel_budget,
            enforce=enforce_budget,
            tier=tier,
            excerpt_chars=len(sanitize_text(text)),
            beat_count=_beats_for_prompt(key_beats),
        ),
        "domain": domain,
    }
    context = (
        harness.render_stage("storyboard", values)
        if harness is not None
        else render_stage("storyboard", values)
    )
    if not lettering:
        context = context.replace(
            "Reminder: caption / dialogue / sfx must match the source language "
            "(if the excerpt is Chinese, lettering must be Chinese — never English translation). "
            "Split narration into caption, speech into dialogue, and onomatopoeia into sfx.",
            "The finished page is purely painted artwork. Keep caption, dialogue, "
            "and sfx null and let staging, gesture, and scenery carry the beat.",
        )
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": context},
        ],
        tools=[STORYBOARD_TOOL if lettering else _ART_ONLY_STORYBOARD_TOOL],
        tool_choice=_tool_choice("plan_storyboard"),
    )


def build_page_plan_request(
    text: str,
    elements: StoryElements,
    *,
    recent_layouts: list[str] | None = None,
    visual_bible=None,
    key_beats: KeyBeatSet | None = None,
    extra_user_note: str = "",
    panel_budget: int | None = None,
    enforce_budget: bool = False,
    tier: str | None = None,
    genre: str | None = None,
    craft_notes: str = "",
    scene_notes: str = "",
    harness: Harness | None = None,
    model: str = "",
    lettering: bool = True,
) -> ChatRequest:
    """The finished-page plan request for one chunk.

    ``harness`` selects a candidate tree for an A/B probe. ``None`` means the
    builtin tree, preserving the normal pipeline and its module-level
    ``SYSTEM_PROMPT`` override used by tests.
    """
    from core.comic.layout_diversity import layout_diversity_instructions
    from core.comic.voice import voice_timeline_plan_instructions
    from core.config import genre as config_genre

    name = genre if genre is not None else config_genre()
    domain = harness.genre_block(name) if harness is not None else genre_block(name)
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT

    lang_reminder = (
        "Reminder: caption / dialogue / sfx must match the source language "
        "(if the excerpt is Chinese, lettering must be Chinese — never English translation). "
        "Do NOT add pinyin, romanization, or latin glosses in parentheses. "
        "Keep each caption/dialogue short (one breath). "
        "Place lettering_boxes near panel edges — never covering faces; keep boxes fully "
        "inside the page (0.05–0.95). "
        "Also emit lettering_boxes: normalized 0-1 page rectangles "
        "(kind, panel_id, x, y, w, h) for every non-null lettering field."
        if lettering
        else "The finished page is purely painted artwork. Keep caption, dialogue, "
        "sfx, and lettering_boxes empty and let staging, gesture, and scenery carry "
        "the beat."
    )
    diversity = layout_diversity_instructions(recent_layouts)
    voice = voice_timeline_plan_instructions(visual_bible)
    beats_blob = ""
    if key_beats is not None and key_beats.beats:
        beats_blob = (
            "Key beats to cover (set covers_beats on staging pages):\n"
            f"{key_beats.model_dump_json()}\n\n"
        )
    note = f"\n\n{extra_user_note}" if extra_user_note else ""
    craft_block = f"{craft_notes.strip()}\n\n" if craft_notes.strip() else ""
    scene_block = f"{scene_notes.strip()}\n\n" if scene_notes.strip() else ""
    values = {
        "source_chunk": sanitize_text(text),
        "elements_json": elements.model_dump_json(),
        "beats_blob": beats_blob,
        "budget_sentence": _budget_sentence(
            panel_budget,
            enforce=enforce_budget,
            tier=tier,
            excerpt_chars=len(sanitize_text(text)),
            beat_count=_beats_for_prompt(key_beats),
        ),
        "diversity": diversity,
        "voice": voice,
        "lang_reminder": lang_reminder,
        "note": note,
        "domain": domain,
        "craft_notes": craft_block,
        "scene_notes": scene_block,
    }
    user = (
        harness.render_stage("page_plan", values)
        if harness is not None
        else render_stage("page_plan", values)
    )
    if not lettering:
        user = re.sub(
            r"Each page needs purpose, layout_intent, panels, and lettering_boxes\.",
            "Each page needs purpose, layout_intent, and panels.",
            user,
        )
        user = re.sub(
            r"## Lettering.*?(?=\n## Rhythm across the excerpt)",
            "## Pure artwork\n\nKeep caption, dialogue, sfx, and lettering_boxes "
            "empty. Let staging, gesture, and scenery carry every beat.\n\n",
            user,
            flags=re.DOTALL,
        )
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        tools=[PAGE_PLAN_TOOL if lettering else _ART_ONLY_PAGE_PLAN_TOOL],
        tool_choice=_tool_choice("plan_comic_pages"),
    )


def build_bible_request(
    text: str,
    state_characters: dict,
    bible: VisualBible | None,
    *,
    alias_hints: list[tuple[str, str, str]] = (),
    preferred_style: str = "",
    harness: Harness | None = None,
    model: str = "",
) -> ChatRequest:
    """The visual-bible reconcile request for one chunk."""
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT
    char_blob = json.dumps(
        {k: v.model_dump() for k, v in state_characters.items()},
        ensure_ascii=False,
    )
    hints_blob = (
        "\n".join(f"- {alias} → {canonical} ({reason})" for alias, canonical, reason in alias_hints)
        or "(none)"
    )
    if bible is None:
        style_hint = (
            f" Use preferred_style={preferred_style!r} for style_guide when non-empty."
            if preferred_style
            else ""
        )
        bible_note = (
            "No visual bible yet. Fill style_guide, color (4–6 palette swatches), "
            "and full canons for every canonical character. Separate stages by timeline. "
            "For each stage put verbatim source-language quotes in appearance.appearance_evidence "
            "with the field (face, hair or outfit), quote and offset for each stated detail. "
            f"Do not reuse a detail from a different scene.{style_hint}"
        )
        bible_blob = ""
    else:
        bible_note = (
            "Existing visual bible below. Keep the existing color palette unless "
            "color_patches are clearly justified. Still return merges/stages/keeps "
            "for any new names."
        )
        bible_blob = bible.model_dump_json()
    current_bible_block = f"Current visual bible:\n{bible_blob}\n\n" if bible_blob else ""
    values = {
        "source_chunk": sanitize_text(text),
        "characters_json": char_blob,
        "current_bible_block": current_bible_block,
        "bible_note": bible_note,
        "alias_hints": hints_blob,
    }
    user = (
        harness.render_stage("bible", values)
        if harness is not None
        else render_stage("bible", values)
    )
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        tools=[RECONCILE_BIBLE_TOOL],
        tool_choice=_tool_choice("reconcile_visual_bible"),
    )


def build_page_script_request(
    board: Storyboard,
    elements: StoryElements,
    chunk: str,
    *,
    harness: Harness | None = None,
    model: str = "",
) -> ChatRequest:
    """The optional legacy PageScript request for one chunk."""
    values = {
        "source_chunk": sanitize_text(chunk),
        "elements_json": elements.model_dump_json(),
        "chapter_id": board.chapter_id,
        "board_json": board.model_dump_json(),
    }
    context = (
        harness.render_stage("page_script", values)
        if harness is not None
        else render_stage("page_script", values)
    )
    system = harness.system_prompt() if harness is not None else SYSTEM_PROMPT
    return ChatRequest(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": context},
        ],
        tools=[PAGE_SCRIPT_TOOL],
        tool_choice=_tool_choice("plan_page_script"),
    )


def sanitize_text(
    text: str,
    banned: "list[str] | tuple[str, ...]" = DEFAULT_BANNED_TERMS,
) -> str:
    """Remove source-host watermarks and replace each banned term.

    Site watermarks are often rendered with mixed full-width characters that
    survive a literal banned-term match. NFKC normalization plus a compact
    domain/URL check drops those lines before they reach a chat or image prompt.
    Pass terms explicitly (or set ``DEFAULT_BANNED_TERMS``) for project policy
    redaction; the system prompt and upstream provider remain the primary
    content-policy controls.
    """
    import unicodedata

    cleaned = text
    kept_lines: list[str] = []
    for line in cleaned.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        normalized = unicodedata.normalize("NFKC", line).casefold()
        compact = re.sub(r"[^a-z0-9]", "", normalized)
        if len(line.strip()) <= 80 and (
            _SOURCE_URL_RE.search(normalized)
            or _SOURCE_DOMAIN_RE.search(normalized)
            or ("xiaoshuotxt" in compact and _SOURCE_LINE_NOISE_RE.search(normalized))
        ):
            continue
        kept_lines.append(line)
    cleaned = "\n".join(kept_lines)
    for term in banned:
        if term:
            cleaned = cleaned.replace(term, "■")
    return cleaned


def is_content_policy_rejection(exc: Exception) -> bool:
    """Return True only when a provider supplies explicit policy evidence.

    HTTP 400 is intentionally insufficient: providers also use it for invalid
    request parameters, unsupported tool schemas, and malformed payloads. Those
    operational failures must remain visible and retryable rather than being
    persisted as permanently skipped content.
    """
    evidence = [str(exc)]
    if isinstance(exc, requests.HTTPError):
        response = getattr(exc, "response", None)
        if response is not None:
            evidence.append(getattr(response, "text", "") or "")
    text = " ".join(evidence).lower()
    return any(k in text for k in ("content_policy", "content policy", "policy_violation"))


async def extract_story_elements(
    text: str,
    *,
    chat=None,
    request: ChatRequest | None = None,
) -> StoryElements:
    """Extract characters / settings / style from ``text`` via forced call.

    A shape-valid answer with no characters is asked about once more, the same
    rule ``extract_key_beats`` already applies to beats. Measured on the real
    API, three of four consecutive runs on an excerpt that names four people
    returned ``{"characters": [], "settings": []}``: the model answered in the
    right shape while ignoring the excerpt, and the pipeline cached that as the
    chunk's extraction and painted a page with no reference image at all.

    The retry is bounded to one extra call, and an empty second answer is
    returned rather than raised: a chunk that is genuinely scenery has no
    characters, so what an empty list means is the caller's decision.
    """
    chat = chat or get_chat_provider()
    request = request or build_extract_request(text, model=getattr(chat, "model", ""))
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    elements = StoryElements.model_validate(args)
    if elements.characters:
        return elements
    logger.warning("character extract returned no characters; asking once more")
    retry = request.with_user_suffix(
        "\n\nCRITICAL: the previous answer contained no characters. Name every "
        "person the excerpt mentions, with the appearance evidence the text "
        "supports. 上一次回答没有提取到任何人物，请重新提取本段出现的全部人物。"
    )
    args = await _audited_chat(chat, retry.messages, retry.tools, retry.tool_choice)
    return StoryElements.model_validate(args)


def _beats_for_prompt(key_beats: KeyBeatSet | None) -> int:
    """How many beats the prompt is actually asking the planner to stage.

    Derived from the same object whose JSON goes into the prompt, so the count in
    the budget sentence cannot contradict the beat list next to it.
    """
    return len(key_beats.beats) if key_beats is not None and key_beats.beats else 0


def _budget_sentence(
    panel_budget: int | None,
    *,
    enforce: bool,
    tier: str | None = None,
    excerpt_chars: int | None = None,
    beat_count: int | None = None,
) -> str:
    """The panel budget sentence, worded to match what the tier promises.

    ``enforce`` decides whether the number is a ceiling. A clips the plan, so
    its sentence can forbid going over and mean it. B and C keep what the
    planner wrote, so "do not exceed" there would state a rule nothing applies
    and teach the planner that its instructions are advisory.

    ``tier`` is what makes B and C say different things. Both are uncapped, so
    before this the two sentences differed only by ``8`` versus ``14``, and a
    planner had no reason to treat the excerpts differently: it could return the
    same panel list for both and satisfy each sentence. B promises 章级完整, so
    it asks for the chapter's beats. C promises 近原著, so it also asks for the
    connective tissue between those beats — the transitions, reactions, and
    beats of business a summary drops. ``None`` keeps the tier-neutral wording,
    for callers that have no tier (a raw reproduction or a unit test).

    ``enforce`` comes from :func:`core.density.clips_plan` and the tier from
    :func:`core.density.get_density_plan`, so the sentence and the pipeline
    cannot disagree about what the tier will do.

    ``excerpt_chars`` gives the number a denominator. Without it the planner
    reads "about 8 panels" with no idea whether the excerpt is 600 or 4,600
    characters, and measurement showed it did not behave proportionally: the
    same tier on four lengths from 1,055 to 4,594 characters wrote 28, 15, 25
    and 24 panels, which is not a length response. Saying how long the excerpt
    is makes the budget a ratio rather than a bare count. ``None`` keeps the old
    wording for callers that have no excerpt.

    ``beat_count`` gives the *other* half of that denominator, and it is the half
    the sentence was missing while telling the planner to follow it. B's wording
    is "cover the chapter's beats and let them decide when it needs more" — an
    instruction to scale against a quantity the sentence never stated, sitting
    next to an excerpt length that it did state. C never issued that open
    instruction, and the two tiers' repeatability differed along that line:
    on one identical 4,594-character chunk, three B runs wrote 16/19/29 panels
    (1.8x spread) while three C runs wrote 39/30/26 (1.5x spread). The beat set
    already reaches the planner as JSON, so this adds no new constraint — only
    the count behind an instruction the tier already gave. ``None`` omits it, for
    callers that pass no beat set.
    """
    if panel_budget is None:
        return ""
    scale = f"This excerpt is about {excerpt_chars} characters long. " if excerpt_chars else ""
    beats = ""
    if beat_count:
        noun = "key beat" if beat_count == 1 else "key beats"
        beats = f"It stages {beat_count} {noun}. "
    if enforce:
        head = f"Panel budget for this excerpt: about {panel_budget} panels. "
        return (
            scale + beats + head + "This is a main-thread overview: keep the beats that carry the "
            "main thread and the turn, and do not exceed this budget. "
        )
    head = f"Panel budget for this excerpt: about {panel_budget} panels. "
    if tier == "C":
        return (
            scale
            + beats
            + head
            + "This is a near-original adaptation: cover every beat the excerpt "
            "actually stages, including the connective tissue between them — the "
            "transitions, reactions, and beats of business that a summary would "
            "drop. Use fewer only when the excerpt is genuinely thin; this number "
            "is a target, not a cap. "
        )
    if tier == "B":
        return (
            scale
            + beats
            + head
            + "This is a chapter-complete plan: cover the chapter's beats and let "
            "them decide when it needs more; this number is a target, not a cap. "
        )
    # No tier: say only what is true for every uncapped tier rather than claiming
    # to be the chapter-complete one.
    return (
        scale
        + beats
        + head
        + "Use fewer when the excerpt is thin, and let the chapter's beats decide "
        "when it needs more; this number is a target, not a cap. "
    )


def _evenly_spaced(count: int, budget: int) -> list[int]:
    """Indices of ``count`` items to keep when only ``budget`` may survive.

    The first and last are always kept: a chapter without its opening or its
    close is a different chapter, not a sparser one. The rest are spread across
    the middle so every stretch of the chapter is represented rather than the
    front half alone.

    A budget of one cannot keep both ends. The close is what survives, because
    a missing ending is the failure this spread exists to prevent.
    """
    if budget <= 0 or count <= 0:
        return []
    if budget >= count:
        return list(range(count))
    if budget == 1:
        return [count - 1]
    step = (count - 1) / (budget - 1)
    picked = [int(round(index * step)) for index in range(budget)]
    # Rounding can collide on short chapters; walk forward to keep the order and
    # the count exact.
    deduped: list[int] = []
    for index in picked:
        index = min(index, count - 1)
        while index in deduped and index < count - 1:
            index += 1
        if index not in deduped:
            deduped.append(index)
    while len(deduped) < budget:
        for index in range(count):
            if index not in deduped:
                deduped.append(index)
                break
        else:
            break
    return sorted(deduped)


def _clip_page_plan(
    pageset: ComicPagePlanSet,
    panel_budget: int | None,
    *,
    enforce: bool,
) -> ComicPagePlanSet:
    """Thin the plan to ``panel_budget`` panels without losing either end.

    Only tier A clips, and it is the one tier whose budget is a ceiling: the
    overview it promises is the plan thinned to the main thread. B and C keep
    what the planner wrote, and ``enforce`` is False for them, so this returns
    the plan untouched.

    Dropping the extra panels from the front kept the setup and threw away the
    turn and the close, so an overview tier delivered the opening of a story
    with no ending. The panels are spread instead, and the first and last always
    survive.

    Spreading alone can leave a page holding one panel. A page is a unit of
    reading time whose eye enters top-left and leaves bottom-right, so a lone
    panel has no path to travel and is not a page. Measured on a
    4,594-character chunk, A's nine panels over three pages clipped to three
    one-panel pages. Survivors from a thinned page are merged into a neighbour
    instead, which keeps the count and restores a readable page.
    """
    if panel_budget is None or not enforce:
        return pageset
    total = sum(len(page.panels) for page in pageset.pages)
    if total <= panel_budget:
        return pageset
    keep = set(_evenly_spaced(total, panel_budget))
    kept = []
    seen = 0
    for page in pageset.pages:
        panels = []
        for panel in page.panels:
            if seen in keep:
                panels.append(panel)
            seen += 1
        if not panels:
            continue
        ids = {panel.panel_id for panel in panels}
        boxes = [box for box in page.lettering_boxes if box.panel_id in ids]
        kept.append(page.model_copy(update={"panels": panels, "lettering_boxes": boxes}))
    if not kept:
        return pageset
    return pageset.model_copy(update={"pages": _merge_thin_pages(kept)})


def _merge_thin_pages(pages: list) -> list:
    """Fold pages holding a single panel into a neighbour.

    A one-panel page has no reading path, so it is not a page. Merging keeps
    every surviving panel, so the budget still holds; only the sheet count drops.
    When the merge would itself create a single-panel page, the panels move to
    the other side instead.
    """
    if len(pages) < 2:
        return pages
    merged = list(pages)
    index = 0
    while index < len(merged):
        if len(merged[index].panels) >= 2:
            index += 1
            continue
        if index + 1 < len(merged):
            target, source = index + 1, index
        elif index > 0:
            target, source = index - 1, index
        else:
            break
        donor = merged[target]
        merged[target] = donor.model_copy(
            update={
                "panels": merged[source].panels + donor.panels,
                "lettering_boxes": merged[source].lettering_boxes + donor.lettering_boxes,
            }
        )
        merged.pop(source)
        index = max(0, index - 1)
    return merged


async def plan_storyboard(
    text: str,
    elements: StoryElements,
    *,
    chat=None,
    panel_budget: int | None = None,
    enforce_budget: bool = False,
    tier: str | None = None,
    key_beats: KeyBeatSet | None = None,
    lettering: bool = True,
    request: ChatRequest | None = None,
) -> Storyboard:
    """Plan the panels for ``text`` given already-extracted ``elements``."""
    chat = chat or get_chat_provider()
    request = request or build_storyboard_request(
        text,
        elements,
        key_beats=key_beats,
        panel_budget=panel_budget,
        enforce_budget=enforce_budget,
        tier=tier,
        lettering=lettering,
        model=getattr(chat, "model", ""),
    )
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    board = Storyboard.model_validate(args)
    if not lettering:
        board = board.model_copy(
            update={
                "panels": [
                    panel.model_copy(update={"dialogue": None, "caption": None, "sfx": None})
                    for panel in board.panels
                ]
            }
        )
    if panel_budget is not None and enforce_budget:
        # Spread the kept panels instead of taking the front: clipping by
        # position kept the opening and dropped the turn and the close.
        keep = set(_evenly_spaced(len(board.panels), panel_budget))
        board = board.model_copy(
            update={"panels": [p for i, p in enumerate(board.panels) if i in keep]}
        )
    elif panel_budget is not None and len(board.panels) > panel_budget:
        # Tier B keeps whatever came back on purpose, but the size of the overrun
        # is the one number that says the budget is un-calibrated. Log it.
        logger.warning(
            "storyboard planned %d panels against a budget of %d; keeping them",
            len(board.panels),
            panel_budget,
        )
    if key_beats is not None and key_beats.beats:
        assign_panel_beat_ids(board.panels, key_beats.beats)
    else:
        for panel in board.panels:
            panel.beat_ids = []
    return board


async def extract_key_beats(
    text: str,
    elements: StoryElements,
    *,
    chat=None,
    request: ChatRequest | None = None,
) -> KeyBeatSet:
    """Extract must-draw dramatizable beats for a text unit.

    An empty beat set is asked about once more. The prompt in the same request
    states a band derived from the excerpt's length, so an answer with no beats
    in it is a missed instruction rather than a considered result: the model
    returned a shape that validated while ignoring the count the prompt asked
    for. Retrying says what was missing instead of repeating the same sentence,
    which is what produced the empty answer.

    The retry is bounded to one extra call. A caller still gets an answer, and
    the empty set is returned rather than raised: what an empty extraction means
    is a decision for the caller, which is where the beat cache and the call
    budget live. On the pipeline side an empty set is not cached, so a chunk is
    not committed to having no beats for the rest of the run.
    """
    chat = chat or get_chat_provider()
    request = request or build_beats_request(text, elements, model=getattr(chat, "model", ""))
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    beats = KeyBeatSet.model_validate(args)
    if beats.beats:
        return beats
    logger.warning("key-beat extract returned no beats; asking once more")
    retry = request.with_user_suffix(
        "\n\nCRITICAL: the previous answer contained no beats. Stage this excerpt "
        "as key beats now: 本段必须画出至少一个转折点。"
    )
    args = await _audited_chat(chat, retry.messages, retry.tools, retry.tool_choice)
    return KeyBeatSet.model_validate(args)


async def plan_comic_pages(
    text: str,
    elements: StoryElements,
    *,
    chat=None,
    recent_layouts: list[str] | None = None,
    visual_bible=None,
    key_beats: KeyBeatSet | None = None,
    extra_user_note: str = "",
    panel_budget: int | None = None,
    enforce_budget: bool = False,
    tier: str | None = None,
    lettering: bool = True,
    request: ChatRequest | None = None,
) -> ComicPagePlanSet:
    """Plan finished readable pages for ``text`` given ``elements``."""
    chat = chat or get_chat_provider()
    if not lettering:
        args = (
            await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
            if request
            else None
        )
        if args is None:
            request = build_page_plan_request(
                text,
                elements,
                recent_layouts=recent_layouts,
                visual_bible=visual_bible,
                key_beats=key_beats,
                extra_user_note=extra_user_note,
                panel_budget=panel_budget,
                enforce_budget=enforce_budget,
                tier=tier,
                lettering=False,
                model=getattr(chat, "model", ""),
            )
            args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
        pageset = ComicPagePlanSet.model_validate(args)
        cleaned = pageset.model_copy(
            update={
                "pages": [
                    page.model_copy(
                        update={
                            "lettering_boxes": [],
                            "panels": [
                                panel.model_copy(
                                    update={"caption": None, "dialogue": None, "sfx": None}
                                )
                                for panel in page.panels
                            ],
                        }
                    )
                    for page in pageset.pages
                ]
            }
        )
        return _clip_page_plan(cleaned, panel_budget, enforce=enforce_budget)
    script = source_lettering_script(text)
    request = request or build_page_plan_request(
        text,
        elements,
        recent_layouts=recent_layouts,
        visual_bible=visual_bible,
        key_beats=key_beats,
        extra_user_note=extra_user_note,
        panel_budget=panel_budget,
        enforce_budget=enforce_budget,
        tier=tier,
        lettering=lettering,
        model=getattr(chat, "model", ""),
    )
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    pageset = ComicPagePlanSet.model_validate(args)

    def _any_mismatch(plan_set: ComicPagePlanSet) -> bool:
        return any(lettering_field_mismatches(page, script) for page in plan_set.pages)

    if script in ("cjk", "latin") and _any_mismatch(pageset):
        logger.warning(
            "plan_comic_pages language mismatch; retrying once (script=%s)",
            script,
        )
        retry = request.with_user_suffix(
            "\n\nCRITICAL: previous plan mixed languages. Fix lettering now."
        )
        args = await _audited_chat(chat, retry.messages, retry.tools, retry.tool_choice)
        pageset = ComicPagePlanSet.model_validate(args)

    if script in ("cjk", "latin"):
        pageset = pageset.model_copy(
            update={
                "pages": [
                    sanitize_plan_lettering(strip_mismatched_lettering(page, script), script)
                    for page in pageset.pages
                ],
            }
        )
    else:
        pageset = pageset.model_copy(
            update={
                "pages": [sanitize_plan_lettering(page, "cjk") for page in pageset.pages],
            }
        )
    kept = _clip_page_plan(pageset, panel_budget, enforce=enforce_budget)
    if panel_budget is not None and not enforce_budget:
        planned = sum(len(page.panels) for page in kept.pages)
        if planned > panel_budget:
            logger.warning(
                "page plan kept %d panels against a budget of %d; keeping them",
                planned,
                panel_budget,
            )
    return kept


async def reconcile_visual_bible(
    text: str,
    state_characters: dict,
    bible: VisualBible | None,
    *,
    alias_hints: list[tuple[str, str, str]] = (),
    preferred_style: str = "",
    chat=None,
    request: ChatRequest | None = None,
) -> VisualBibleReconcileResult:
    """Build or update the project visual bible from chunk text and known characters.

    Every character in ``state_characters`` is asked for a canon, and the ones the
    answer skips are asked about once more. Measured on a real run: the excerpt
    named four people, extraction found all four, and the reconcile answered with
    canons for two — the two guests then had no face lock, so the bible could not
    keep them consistent across pages while the pipeline reported success.

    The retry is bounded to one extra call and only covers names that are still
    missing; an answer that skips them again is returned as-is, because a canon
    set the model refuses to extend is the caller's decision to surface (the
    pipeline records the gap on the character), not a reason to abort the run.
    """
    chat = chat or get_chat_provider()
    request = request or build_bible_request(
        text,
        state_characters,
        bible,
        alias_hints=alias_hints,
        preferred_style=preferred_style,
        model=getattr(chat, "model", ""),
    )
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    result = VisualBibleReconcileResult.model_validate(args)
    missing = _characters_without_canon(state_characters, result, bible)
    if not missing:
        return result
    logger.warning(
        "visual bible reconcile skipped %s character(s): %s; asking once more",
        len(missing),
        ", ".join(missing[:8]),
    )
    retry = request.with_user_suffix(
        "\n\nCRITICAL: the previous answer had no canon for these characters: "
        f"{', '.join(missing)}. Return one canon per character listed above. "
        "上一次回答漏掉了这些人物，请为上述每一个角色都提供 canon。"
    )
    args = await _audited_chat(chat, retry.messages, retry.tools, retry.tool_choice)
    retried = VisualBibleReconcileResult.model_validate(args)
    retried.era = retried.era.strip() or result.era
    retried.era_forbidden_wardrobe = list(
        dict.fromkeys([*result.era_forbidden_wardrobe, *retried.era_forbidden_wardrobe])
    )
    return retried


def _characters_without_canon(
    state_characters: dict,
    result: VisualBibleReconcileResult,
    bible: VisualBible | None = None,
) -> list[str]:
    """Characters this reconcile was responsible for and did not describe.

    A character counts as described when a canon carries the name as canonical or
    alias, when a ``high`` confidence merge folds it into someone else, or when the
    existing bible already has it. Those are all answers about the person rather
    than skips.

    The existing bible matters for cost, not just accuracy: by the tenth chunk the
    character table holds everyone the book has introduced, and demanding a fresh
    canon for each of them would make every chunk pay for a retry over people the
    bible already describes. Only new names are owed, which is the same rule the
    request text states ("still return merges/stages/keeps for any new names").

    Stage rows (``Name@adult``) are not asked about separately — their base row is
    what a canon is built from.
    """
    covered: set[str] = set()
    for canon in result.canons:
        if canon.canonical_name:
            covered.add(canon.canonical_name.casefold())
        for alias in canon.aliases:
            covered.add(alias.casefold())
    for merge in result.merges:
        if merge.confidence == "high":
            covered.add(merge.alias.casefold())
    if bible is not None:
        for key, canon in bible.characters.items():
            covered.add(key.casefold())
            if canon.canonical_name:
                covered.add(canon.canonical_name.casefold())
            for alias in canon.aliases:
                covered.add(alias.casefold())
    missing: list[str] = []
    for name in state_characters:
        if "@" in name:
            continue
        if name.casefold() in covered:
            continue
        missing.append(name)
    return missing


PAGE_SCRIPT_TOOL = to_tool_schema(
    PageScript,
    "plan_page_script",
    "Fill optional per-page audit fields for one chunk's storyboard "
    "(required information, causal links, source spans). Not a quality gate.",
)


async def plan_page_script(
    board: Storyboard,
    elements: StoryElements,
    chunk: str,
    *,
    chat=None,
    request: ChatRequest | None = None,
) -> PageScript:
    """为 storyboard 后的单个 chunk 生成可选遗留 PageScript 审计元数据（page-script 阶段）。

    复用既有强制函数调用机制：把 ``board`` / ``elements`` / ``chunk`` 组装为上下
    文，强制模型以 ``PageScript`` 工具回传每页的 ``required_information`` /
    ``causal_links`` / ``source_spans``（span 偏移基于同一段 ``chunk`` 文本）。模型
    回传后，``span.text`` 由服务端反推为 ``chunk[start:end]``，保证与切片自洽
    （模型偏移略偏也不破坏一致性）。产物仅供原型审计，不是可读性/质量闸门。
    """
    chat = chat or get_chat_provider()
    request = request or build_page_script_request(
        board, elements, chunk, model=getattr(chat, "model", "")
    )
    args = await _audited_chat(chat, request.messages, request.tools, request.tool_choice)
    ps = PageScript.model_validate(args)
    # 服务端反推 span.text，保证与 chunk 切片自洽（模型偏移略偏也不破坏一致性）。
    for page in ps.pages:
        for sp in page.source_spans:
            sp.text = chunk[sp.start : sp.end] if 0 <= sp.start <= sp.end <= len(chunk) else ""
    return ps
