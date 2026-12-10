"""core.pipelines.creative_comic — text-to-comic orchestration.

Default (``panel_compose``) flow for one source text:

    segment -> extract -> merge characters -> (portraits)
    -> plan_comic_pages -> per-panel images -> local page compose -> bind PDF/webtoon

Whole-page fallback (``finished_page``) flow:

    … -> storyboard -> per panel (L1/L2, optional L3) -> LayoutEngine -> export

Billable chat products are cached so resume does not re-pay:
``ProjectState.chunk_cache`` holds extract / storyboard / optional page_script;
``ProjectState.page_cache`` holds finished-page plans (``ComicPagePlanSet``).
Generated page/panel assets resume independently via ``pages_done`` /
``panels_done``.

Providers are injected so the pipeline can be exercised without network.
"""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TypeVar

from PIL import Image
from pydantic import BaseModel

from core.api import get_chat_provider, get_image_provider
from core.comic.adaptation import (
    assign_panel_beat_ids,
    key_beats_for_chunk,
    stamp_page_panel_beats,
    stamp_storyboard_beats,
    sync_adaptation_plans,
)
from core.comic.artifact_projection import record_page_artifact
from core.comic.budget import BudgetPaused, BudgetSession, BudgetSpec
from core.comic.cas import (
    beats_action_key,
    bible_action_key,
    bible_inputs,
    extract_action_key,
    extract_inputs,
    letter_inputs,
    page_plan_action_key,
    page_script_action_key,
    portrait_action_key,
    put_bytes,
    read_manifest_entry,
    render_page_action_key,
    render_page_inputs,
    render_panel_action_key,
    stored_output,
    storyboard_action_key,
)
from core.comic.consistency import (
    DEFAULT_PORTRAIT_STYLE,
    ConsistencyEngine,
    _panel_reference_names,
)
from core.comic.env_snapshot import h_env
from core.comic.export import (
    _pdf_batch_size,
)
from core.comic.fonts import resolve_font
from core.comic.gate import SAMPLE_GATE_SIZE, GatePaused, GateSession
from core.comic.identity import (
    HELD_PROP_CLAUSE_RE,
    apply_recorded_merges,
    elements_with_recorded_merges,
    ensure_character_l1,
    harden_human_identity_prompt,
    merge_settings,
    offer_alias_suggestion,
    page_state_key,
    sanitize_portrait_prompt,
    strip_held_props,
    suggestion_from_alias,
)
from core.comic.key_beats import (
    beat_coverage_retry_note,
    cacheable_beats,
    uncovered_must_draw_beats,
)
from core.comic.layout import PanelImage, _webtoon_max_pixels
from core.comic.layout_diversity import layout_diversity_instructions
from core.comic.ledger import ConsistencyLedger, ContinuityReviewPaused
from core.comic.lettering_lang import (
    lettering_field_mismatches,
    sanitize_lettering_text,
    sanitize_plan_lettering,
    source_lettering_script,
    strip_mismatched_lettering,
    strip_pinyin_glosses,
    truncate_lettering,
)
from core.comic.locks import exclusive_lock
from core.comic.page_compose import compose_page_panels
from core.comic.page_lettering import (
    LETTERING_VERSION,
    _avoid_overlap,
    _clamp_box,
    _clamp_pixel_box,
    _clamp_pixel_to_band,
    _heuristic_box,
    _luma,
    _overlap_area,
    _safe_anchor,
    _shift_off_faces,
    blend_fill_with_art,
    detect_page_faces,
    fit_lettering_box,
    letter_finished_page,
    pick_lettering_region,
    resolve_lettering_jobs,
    text_ink_for_fill,
)
from core.comic.page_prompt import (
    render_finished_page_negative_prompt,
    render_finished_page_prompt,
    render_page_panel_prompt,
    strip_source_quotes,
)
from core.comic.panel_size import panel_size_for_shape
from core.comic.review_packet import ReviewPacket
from core.comic.runs import bind_audit, clear_audit, image_failure, image_intent, image_result
from core.comic.segmentation import (
    detect_character_aliases,
    merge_characters,
    segment_text,
    source_units,
)
from core.comic.stage_contract import (
    RECENT_LAYOUT_LIMIT,
    historical_identity,
    stage_source_hash,
)
from core.comic.vision_layout import vision_placement_boxes
from core.comic.visual_bible import (
    apply_reconcile,
    canonical_portrait_ref,
    collect_finished_page_refs,
    finished_page_ref_policy,
    fold_case_variant_characters,
    format_color_bible_block,
    l1_from_canon,
    parse_stage_ref,
    portrait_gender_era_suffix,
    prune_unsourced_age_stages,
    refresh_bible_hash,
    resolve_canonical_name,
    resolve_character_asset,
    rewrite_pageset_from_bible,
    sanitize_visual_bible_state,
    sync_characters_from_bible,
)
from core.comic.voice import voice_timeline_plan_instructions
from core.config import (
    ImageConfig,
    finished_page_size,
    harness_enabled,
    l3_enabled,
    lessons_enabled,
    lettering_enabled,
    page_script_enabled,
    panel_size,
    review_packet_enabled,
)
from core.config import (
    data_dir as config_data_dir,
)
from core.config import (
    genre as config_genre,
)
from core.config import harness_dir as config_harness_dir
from core.config import render_mode as config_render_mode
from core.density import PANELS_PER_CHUNK_B, DensityTier, clips_plan, get_density_plan
from core.harness.spec import (
    HarnessError,
    builtin_harness,
    harness_from_dir,
    validate_or_raise,
)
from core.lessons import LessonStore, format_craft_notes
from core.perf import PerfCollector
from core.pipelines.cancel import check_cancel
from core.pipelines.export_stages import (  # noqa: F401  (the four constants are read by migrate)
    _CBZ_STAGE_SRC,
    _DRAW_SOURCES,
    _EXPORT_STAGE_SRC,
    _LAYOUT_STAGE_SRC,
    _WEBTOON_STAGE_SRC,
    export_cbz_with_manifest,
    export_pdf_with_manifest,
    export_webtoon_with_manifest,
    layout_pages_with_manifest,
    prepare_finished_page_export,
)
from core.pipelines.plan_graph import (
    _append_page_render_nodes,
    _append_panel_render_nodes,
    _build_plan_graph,
    _expand_page_render_nodes,
    _expand_panel_render_nodes,
    _panel_state_key,
)
from core.pipelines.progress import estimate_progress, page_progress_counts, panel_progress_counts
from core.pipelines.reconcile import (
    is_unsupported_image_size_error,
)
from core.pipelines.reconcile import (
    is_within as _is_within,
)
from core.pipelines.reconcile import (
    reconcile_state as _reconcile_state,
)
from core.pipelines.reconcile import (
    soft_invalidate_render as _soft_invalidate_render,
)
from core.pipelines.resume import drop_pages_outside_plan as _drop_pages_outside_plan
from core.pipelines.resume import letter_key as _letter_key
from core.pipelines.resume import letter_resume_status as _letter_resume_status
from core.pipelines.resume import page_asset_path as _page_asset_path
from core.pipelines.resume import page_chunk_complete as _page_chunk_complete
from core.pipelines.resume import page_needs_generation as _page_needs_generation
from core.pipelines.resume import page_panel_state_key as _page_panel_state_key
from core.pipelines.resume import panel_needs_generation as _panel_needs_generation
from core.pipelines.resume import panel_page_chunk_complete as _panel_page_chunk_complete
from core.pipelines.resume import panel_page_compose_key as _panel_page_compose_key
from core.pipelines.resume import plan_json as _plan_json
from core.pipelines.resume import plan_ready_to_letter as _plan_ready_to_letter
from core.pipelines.resume import scrub_chunk_lettering as _scrub_chunk_lettering
from core.pipelines.resume import stamp_action_key as _stamp_action_key
from core.pipelines.stage_registry import validate_stage_registry
from core.pipelines.stage_runner import record, run_stage
from core.pipelines.stage_scheduler import PipelinePhase, StageGraph, WorkKind, WorkNode
from core.schemas import (
    ChunkCache,
    ComicPagePlan,
    ComicPagePlanSet,
    GeneratedPage,
    GeneratedPanel,
    KeyBeatSet,
    ModelSnapshot,
    PagePanelSpec,
    PageScript,
    ProjectState,
    Setting,
    Storyboard,
    StoryElements,
    Tombstone,
    VisualBibleReconcileResult,
)
from core.screenwriter import (
    _budget_sentence,
    _clip_page_plan,
    build_beats_request,
    build_bible_request,
    build_extract_request,
    build_page_plan_request,
    build_page_script_request,
    build_storyboard_request,
    extract_key_beats,
    extract_story_elements,
    is_content_policy_rejection,
    plan_comic_pages,
    plan_page_script,
    plan_storyboard,
    reconcile_visual_bible,
    sanitize_text,
)

logger = logging.getLogger(__name__)


@dataclass
class ComicProject:
    """Result of a comic generation run."""

    project_id: str
    state: ProjectState
    pages: list[str] = field(default_factory=list)
    pdf: str | None = None
    webtoon: str | None = None
    cbz: str | None = None


T = TypeVar("T", bound=BaseModel)


def _restore_stage_body(
    root: Path,
    key: str,
    stage: str,
    model: type[T],
) -> T | None:
    """Read and parse a verified manifest body, or return None on any miss."""
    raw = stored_output(root, key, stage=stage)
    if raw is None:
        return None
    try:
        return model.model_validate_json(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        logger.warning("corrupt manifest body for %s (%s): %s", key, stage, exc)
        return None


def _record_stage_body(
    root: Path,
    stage: str,
    key: str,
    body: BaseModel,
    *,
    stage_src: str,
    env: str,
    inputs: list[str],
) -> None:
    """Store a planning stage's parsed body under its registry manifest stage.

    The output keeps the ``<stage>.json`` name every existing project already
    has recorded, so this is a change of who writes the manifest, not of what
    the manifest says.
    """
    record(
        root,
        stage,
        key,
        [(f"{stage}.json", body.model_dump_json(indent=2).encode("utf-8"))],
        stage_src=stage_src,
        env=env,
        inputs=inputs,
    )


def _provider_label(provider, model: str) -> str:
    """Return a non-secret provider/model identity suitable for cache invalidation."""
    provider_type = f"{type(provider).__module__}.{type(provider).__qualname__}"
    base_url = getattr(provider, "base_url", "")
    return f"{provider_type}|{base_url}|{model}"


def _model_snapshot(chat, image) -> ModelSnapshot:
    return ModelSnapshot(
        chat=_provider_label(chat, getattr(chat, "model", "")),
        t2i=_provider_label(image, getattr(image, "model", "")),
        i2i=_provider_label(image, getattr(image, "i2i_model", "")),
    )


def _require_density(density: str | None) -> DensityTier:
    if density is None or density == "B":
        return "B"
    if density == "A":
        return "A"
    if density == "C":
        return "C"
    raise ValueError(f"density must be A, B, or C, got {density!r}")


def _canonicalize_source(source_txt: str) -> str:
    normalized = source_txt.replace("\r\n", "\n").replace("\r", "\n")
    return sanitize_text(normalized)


def _structure_fingerprint(
    source_txt: str,
    *,
    density: str = "B",
    panels_per_chunk: int = PANELS_PER_CHUNK_B,
) -> str:
    canonical = _canonicalize_source(source_txt)
    body: dict[str, object] = {"source": canonical}
    # Tier B at the historical panel count stays out of the hash, so a project
    # planned before density was stored still resumes.
    if density != "B" or panels_per_chunk != PANELS_PER_CHUNK_B:
        body["density"] = density
        body["panels_per_chunk"] = panels_per_chunk
    payload = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _bible_fingerprint_kwargs(visual_bible) -> tuple[str | None, str | None]:
    if visual_bible is None or not visual_bible.content_hash:
        return None, None
    return visual_bible.version, visual_bible.content_hash


def _chunk_sort_key(cache_key: str) -> tuple[int, int, str]:
    """Order ``page_cache`` keys by resolved chunk index, then lexicographically.

    Keys are ``str(chunk_index)``, so plain ``sorted()`` is lexicographic and
    ranks ``"10"`` before ``"2"``. Past ten chunks the "last 8 layout intents"
    window would read the wrong chunks, which is a §9 phase 0e defect: the
    anti-templating window silently becomes the whole book. Non-numeric keys
    (only reachable if a caller writes one) sort last instead of crashing.
    """
    try:
        return (0, int(cache_key), "")
    except ValueError:
        return (1, 0, cache_key)


def _recent_layout_intents(state: ProjectState, *, limit: int = RECENT_LAYOUT_LIMIT) -> list[str]:
    """Collect recent page layout_intent strings from cached page plans.

    The returned strings are a planner hint. They are not a key input: the
    declared input is the window size plus the summarizer source hash
    (``stage_contract.historical_identity``). Putting the strings in a key
    would re-plan every later chunk when one early layout changed.
    """
    intents: list[str] = []
    for cache_key in sorted(state.page_cache.keys(), key=_chunk_sort_key):
        pageset = state.page_cache.get(cache_key)
        if pageset is None:
            continue
        for plan in pageset.pages:
            intent = (plan.layout_intent or "").strip()
            if intent:
                intents.append(intent)
    return intents[-limit:]


def _render_fingerprint(
    style_guide: str | None,
    *,
    snapshot: ModelSnapshot,
    panel_continuity: bool,
    l3_enabled: bool,
    render_mode: str = "panel_compose",
    page_size: str = "1024x1536",
    bible_version: str | None = None,
    bible_hash: str | None = None,
) -> str:
    fp_payload: dict[str, object] = {
        "style_guide": style_guide or "",
        "model_snapshot": snapshot.model_dump(),
        "panel_continuity": panel_continuity,
        "l3_enabled": l3_enabled,
        "render_mode": render_mode,
        "page_size": page_size,
    }
    if bible_version is not None:
        fp_payload["visual_bible"] = bible_version
    if bible_hash is not None:
        fp_payload["bible_hash"] = bible_hash
    payload = json.dumps(
        fp_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _portrait_content_id(output_dir: Path, path: str) -> str | None:
    """Store a portrait that lives inside the project and return its content id."""
    file = Path(path)
    if not file.is_absolute():
        file = output_dir / file
    if file.is_file() and _is_within(file, output_dir):
        return put_bytes(output_dir, file.read_bytes())
    return None


def _record_portrait_reference(
    ledger: ConsistencyLedger, output_dir: Path, name: str, path: str
) -> None:
    """Copy a portrait into ``cas/`` and record that hash on the ledger.

    The path stays the file the rest of the pipeline reads. The hash is what
    ``gc`` keeps, so the authoritative reference survives after the age threshold.
    """
    ledger.record_reference(name, path, content_hash=_portrait_content_id(output_dir, path))


def _bind_missing_portrait_hashes(ledger: ConsistencyLedger, output_dir: Path) -> bool:
    """Fill ``content_hash`` for references written before portraits entered ``cas/``.

    The version and the pending pages stay as they are. A missing file, or a
    path outside the project, is left unset.
    """
    changed = False
    for entry in ledger.characters.values():
        ref = entry.reference
        if ref.content_hash or not ref.path:
            continue
        content_hash = _portrait_content_id(output_dir, ref.path)
        if content_hash is None:
            continue
        ref.content_hash = content_hash
        changed = True
    return changed


def _stored_panel_key(state: ProjectState, chunk_index: int, panel_index: int) -> str:
    """Return the pipeline-owned identity for a current-version storyboard panel."""
    return _panel_state_key(chunk_index, panel_index)


_LETTER_SOURCES = (
    *_DRAW_SOURCES,
    _avoid_overlap,
    _clamp_box,
    _clamp_pixel_box,
    _clamp_pixel_to_band,
    _heuristic_box,
    _luma,
    _overlap_area,
    _safe_anchor,
    _shift_off_faces,
    blend_fill_with_art,
    detect_page_faces,
    fit_lettering_box,
    letter_finished_page,
    pick_lettering_region,
    resolve_lettering_jobs,
    sanitize_lettering_text,
    source_lettering_script,
    strip_pinyin_glosses,
    text_ink_for_fill,
    truncate_lettering,
)
# These are called by a hashed stage and left out on purpose. Batch size and the
# webtoon pixel cap do not change a file that was produced. The font file's
# bytes already enter ``h_env``, so the resolver's source does not.
_STAGE_SOURCE_EXCLUDED = (
    _pdf_batch_size,
    _webtoon_max_pixels,
    resolve_font,
)
# Lettering keeps its own sources here: the export module owns the bind keys, but
# this stage is executed by ``_letter_page_from_blank`` in this file.
_LETTER_STAGE_SRC = stage_source_hash(*_LETTER_SOURCES)


def _placement_stage_src(
    placement_boxes: list[tuple[int, int, int, int]] | None,
    *,
    lettering: bool = True,
) -> str:
    """Fold vision coordinates (and the lettering toggle) into the stage identity.

    The letter cache keys on blank + plan + stage_src. Vision boxes are a new
    overlay input that is NOT in the plan, so without this a changed AI layout
    would silently reuse the previous cached overlay. ``lettering=False`` adds
    a marker so toggling the flag only invalidates letter keys, never blanks.
    """
    base = _LETTER_STAGE_SRC
    if not placement_boxes:
        return base if lettering else f"{base}:nl-1"
    canonical = json.dumps([list(b) for b in placement_boxes], separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"{base}:vp-{digest}" if lettering else f"{base}:vp-{digest}:nl-1"


# A reusable identity portrait must lock FACE / HAIR / OUTFIT only. Held props
# belong to a panel's action, not to the character. The clause stripper lives
# in ``core.comic.identity`` so panel identity lines share it.
_PROP_CLAUSE_RE = HELD_PROP_CLAUSE_RE
_strip_portrait_props = strip_held_props

# Bumped when the model-facing portrait text changes shape. The portrait anchor
# deliberately ignores prompt text (see ``_portrait_anchor_key``), so without a
# revision a portrait drawn with an old, wrong prompt is reused forever.
_PORTRAIT_PROMPT_REVISION = "portrait_prompt_v3_no_source_quotes"


def _portrait_identity_text(prompt: str) -> str:
    """The model-facing portrait identity: no audit quotes, no held props.

    ``l1_from_canon`` appends ``; source: “…”`` for the audit trail. The image
    model reads Chinese, so those bytes become lettering on the portrait and
    then, through i2i, on every panel. Portraits are the reference image for
    the whole book: strip the quotes before the prompt leaves the process.
    """
    return _strip_portrait_props(strip_source_quotes(prompt))


# Lead for a portrait redrawn i2i on its own previous image. Verified on
# comic_out (2026-12-01): without it the redraw kept 少年's guitar and strap;
# with it the same face, hair, and sweater came back with empty hands.
SELF_REDRAW_PORTRAIT_LEAD = (
    "the same person as the reference image with the identical face, hairstyle, "
    "and clothes, now standing alone facing forward, both arms relaxed at the "
    "sides with both empty open hands visible, the whole front of the clothes "
    "plain and fully visible from shoulders to waist"
)


def _page_portrait_refs(plan, characters_by_name, *, max_refs: int = 3) -> list[str]:
    """Portrait reference paths for one finished page (visual_bible-empty path).

    One page, one small set of distinct faces. A repeated name or a long cast
    used to hand the i2i model many copies of the same portrait, which it read
    as 'draw another copy of this person' and produced look-alike duplicates
    across the panels. De-duplicate by path and cap the budget hard.
    """
    refs: list[str] = []
    seen: set[str] = set()
    for name in _page_reference_names(plan):
        asset = characters_by_name.get(name)
        loc = getattr(asset, "portrait_local", None) if asset is not None else None
        if not loc or loc in seen:
            continue
        seen.add(loc)
        refs.append(loc)
        if len(refs) >= max_refs:
            break
    return refs


def _art_plan_json(plan) -> str:
    """Plan identity for the painted page, without the lettering overlay.

    Caption, dialogue, and sound effects are drawn after the blank exists.
    Scrubbing one of them must re-letter the page, not send it back to the
    image model.
    """
    payload = json.loads(_plan_json(plan))
    for panel in payload.get("panels") or []:
        for lettering_field in ("caption", "dialogue", "sfx", "lettering_notes"):
            panel.pop(lettering_field, None)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _art_panel_json(spec) -> str:
    """Panel identity for the painted panel, without text drawn on top.

    Same rule as ``_art_plan_json`` for one panel: dialogue/caption/sfx are
    overlaid locally, and beat ids only steer which panels exist — neither
    belongs in the image key. Scrubbed text must re-letter the page, not
    repaint the panel.
    """
    payload = json.loads(spec.model_dump_json())
    for key in ("caption", "dialogue", "sfx", "lettering_notes", "beat_ids"):
        payload.pop(key, None)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# Pages painted before reference images were numbered carry "". A page painted
# by this code records the version, so a later resume can tell the two apart
# without repainting on a font change.
_REFERENCE_BINDING = "labeled-v1"


def _portrait_key_material(name: str, asset, style: str) -> str:
    """Stable portrait identity. A per-chunk source warning is not part of it.

    Key on the prop-stripped prompt that is actually sent, so a portrait baked
    with a held instrument is invalidated once props become panel-only.
    """
    portrait = sanitize_portrait_prompt(
        _portrait_identity_text(asset.portrait_prompt or ""), name=name
    )
    l1 = sanitize_portrait_prompt(_portrait_identity_text(asset.l1_prompt or ""), name=name)
    return "\n".join([name, portrait, l1, style or "", DEFAULT_PORTRAIT_STYLE])


def _portrait_anchor_key(name: str, image_model: str) -> str:
    """What a drawn portrait's identity depends on: who, and which image model.

    All prompt text is deliberately absent — ``l1_prompt`` / ``portrait_prompt``
    and the style alike. The bible rewrites the identity text chunk after
    chunk, and with an empty bible style the portrait style is each chunk's
    extract wording. Keying the portrait on any of it redrew the cast four
    times in one comic_out run, each a new face. Only a different image model
    redraws a portrait, and that redraw is i2i on the old face.
    """
    material = "\n".join([name, image_model or "", _PORTRAIT_PROMPT_REVISION])
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def _portrait_is_anchored(state: ProjectState, name: str, anchor: str) -> bool:
    """True when ``name``'s on-disk portrait is still this character's face.

    A portrait drawn before anchors existed has no stamp and is adopted.
    """
    recorded = state.portrait_anchors.get(name, "")
    return not recorded or recorded == anchor


def _portrait_state_current(state: ProjectState, image_model: str) -> bool:
    """True when every portrait exists and is anchored to this image model."""
    for name, asset in state.characters.items():
        path = asset.portrait_local
        if not path or not Path(path).is_file():
            return False
        if not _portrait_is_anchored(state, name, _portrait_anchor_key(name, image_model)):
            return False
    return True


def _reference_hashes(reference_images: list[str]) -> dict[str, str]:
    """Map each i2i reference path to its content hash for resume checks."""
    hashes: dict[str, str] = {}
    for path in reference_images:
        if not Path(path).is_file():
            continue
        hashes[path] = "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return hashes


def _reference_hash_inputs(reference_images: list[str]) -> list[str]:
    """Ordered content ids for the exact reference images sent to i2i."""
    hashes = _reference_hashes(reference_images)
    return [f"{path}:{digest}" for path, digest in sorted(hashes.items())]


def _panel_key_material(panel) -> str:
    """Panel identity. The previous panel and portrait files are not part of it."""
    names = ",".join(panel.characters_present or [])
    return "\n".join([panel.action or "", panel.setting_ref or "", names, panel.size or ""])


def _trimmed_reference_path(loc: str) -> str:
    """Return ``loc`` with any white border cropped off, as a sidecar copy.

    Character reference portraits are often drawn on a pure-white canvas. Sent
    unmodified, the i2i model treats the white canvas and its border as part of
    the desired art style and repaints them around the panel (every bordered
    panel traced back to the white-canvas portrait). The trim is written to a
    sidecar next to the asset — the original file stays untouched, and a clean
    reference keeps its own path so nothing is rewritten needlessly.
    """
    from PIL import Image, ImageChops

    if not loc:
        return ""
    src = Path(loc)
    diff_box = None
    try:
        with Image.open(src) as img:
            rgb = img.convert("RGB")
            # Background = the corner color; diff against it, crop the envelope.
            bg = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
            diff_box = ImageChops.difference(rgb, bg).getbbox()
    except OSError:
        return loc
    if diff_box is None or diff_box == (0, 0, rgb.width, rgb.height):
        return loc
    sidecar = src.with_name(f"{src.stem}_trimmed{src.suffix}")
    with Image.open(src) as img:
        img.convert("RGB").crop(diff_box).save(sidecar)
    return str(sidecar)


# A reference backdrop is "neutral" when its border band is a flat light
# studio tone AND that tone occupies a large share of the frame. Scene
# backdrops (misty river, lighthouse, railing) bleed into every i2i panel —
# chapter 2's indoor inn rendered open river views because the portraits
# carried the chapter-1 world inside their frames.
_NEUTRAL_MAX_CHROMA = 18.0
_NEUTRAL_MIN_LUMA = 200.0
_NEUTRAL_MIN_BG_SHARE = 0.30


def _reference_border_is_neutral(rgb) -> bool:
    """True when a flat light studio backdrop dominates the frame."""
    import numpy as np

    arr = np.asarray(rgb, dtype=float)
    h, w = arr.shape[:2]
    band = max(2, min(h, w) // 20)
    border = np.concatenate(
        [
            arr[:band].reshape(-1, 3),
            arr[-band:].reshape(-1, 3),
            arr[:, :band].reshape(-1, 3),
            arr[:, -band:].reshape(-1, 3),
        ]
    )
    chroma = (border.max(axis=1) - border.min(axis=1)).mean()
    luma = border.mean()
    if chroma > _NEUTRAL_MAX_CHROMA or luma < _NEUTRAL_MIN_LUMA:
        return False
    bg = np.median(border, axis=0)
    matches = (np.abs(np.asarray(rgb, dtype=float) - bg).sum(axis=2) < 24).mean()
    return matches >= _NEUTRAL_MIN_BG_SHARE


def _erase_reference_bubble(rgb):
    """Inpaint speech-bubble chrome inside the kept subject region, in place.

    Portrait models sometimes self-paint a speech bubble (the boy's reference
    carried a "你...你来了" bubble that no prompt ever asked for). Sent as an
    i2i reference the bubble is traced verbatim into every panel. Detection is
    deterministic: inside the central subject ellipse, a connected bright blob
    with dark strokes inside is a bubble — erase it by replacing its pixels
    with a blurred sample of the blob's surround (skin/hair tone), which
    leaves no white scar. Returns the (possibly new) image.
    """
    import numpy as np
    from PIL import Image, ImageFilter

    w, h = rgb.size
    arr = np.asarray(rgb).astype(float)
    yy, xx = np.mgrid[0:h, 0:w]
    # Same ellipse as the neutral composite: only inside it can a bubble sit
    # on the subject; outside already fades to studio gray.
    nx = (xx - w / 2) / (w * 0.42)
    ny = (yy - h / 2) / (h * 0.55)
    r = np.sqrt(nx * nx + ny * ny)
    inside = r <= 1.0

    luma = arr.mean(axis=2)
    bright = inside & (luma > 215)
    if not bright.any():
        return rgb

    # Connected components over the bright mask (4-neighbour flood via BFS).
    labels = np.zeros((h, w), dtype=np.int32)
    current = 0
    components: list[tuple[np.ndarray, np.ndarray]] = []
    ys, xs = np.nonzero(bright)
    for y0, x0 in zip(ys, xs, strict=True):
        if labels[y0, x0]:
            continue
        current += 1
        queue = [(int(y0), int(x0))]
        labels[y0, x0] = current
        mask_pts = []
        while queue:
            cy, cx = queue.pop()
            mask_pts.append((cy, cx))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny_, nx_ = cy + dy, cx + dx
                if 0 <= ny_ < h and 0 <= nx_ < w and bright[ny_, nx_] and not labels[ny_, nx_]:
                    labels[ny_, nx_] = current
                    queue.append((ny_, nx_))
        pm = np.zeros((h, w), dtype=bool)
        for py, px in mask_pts:
            pm[py, px] = True
        # Solidify: the plate's interior holes hold the dark strokes, and a
        # hole-hugging stroke is chrome even though it is not bright itself.
        solid = _fill_holes(pm)
        components.append((solid, arr[pm]))

    for blob_mask, blob_px in components:
        if len(blob_px) < 12:
            continue  # noise / specular highlight
        # A bubble is a bright plate with dark strokes inside it. Fill ratio
        # guards against erasing genuine pale artwork (white hair, pale cloth):
        # those blobs have no dark strokes enclosed.
        min_r, min_c = np.nonzero(blob_mask)[0].min(), np.nonzero(blob_mask)[1].min()
        max_r, max_c = np.nonzero(blob_mask)[0].max(), np.nonzero(blob_mask)[1].max()
        box_h, box_w = max_r - min_r + 1, max_c - min_c + 1
        fill = len(blob_px) / max(1.0, float(box_h * box_w))
        if fill < 0.45:
            continue
        ring = _dilate_mask(blob_mask, 6) & ~blob_mask & inside
        if not ring.any():
            continue
        # Strokes live in the holes of the bright plate: dark-to-mid pixels
        # hugging the blob. Real bubble outlines carry anti-aliasing and a
        # pointer tail that stays within ~12px of the plate (the boy's traced
        # bubble: stroke luma ~130, gray halos to ~180, tail 176 dark px all
        # inside a 12px band). The chrome threshold sits below the bright
        # plate but well above pale artwork (white shirt pixels stay >= 215).
        near = _dilate_mask(blob_mask, 12) & ~blob_mask
        dark_near = (arr.max(axis=2) < 205) & near
        strokes = int(dark_near.sum())
        if strokes < 3 and fill > 0.9:
            continue  # solid bright patch with no chrome (e.g. white shirt)
        # Erase plate + every chrome pixel in the 12px band (strokes, halos,
        # tail tip). The band is inside the subject ellipse, so at worst it
        # touches backdrop wash — never the face on the other side of the
        # plate center.
        erase_mask = blob_mask | dark_near
        # Tone from a ring just outside the erase area: the bubble's own
        # surround (scene wash), so the patch inherits the local backdrop.
        ring = _dilate_mask(erase_mask, 18) & ~erase_mask & inside
        if not ring.any():
            ring = _dilate_mask(erase_mask, 6) & ~erase_mask & inside
        if not ring.any():
            continue
        ys_r, xs_r = np.nonzero(ring)
        tone = arr[ys_r, xs_r].mean(axis=0)
        painted = arr.copy()
        painted[erase_mask] = tone
        # Blur just the painted area so the patch blends into its surround.
        out_img = Image.fromarray(painted.astype("uint8"), "RGB")
        blurred = out_img.filter(ImageFilter.GaussianBlur(radius=3))
        blur_arr = np.asarray(blurred).astype(float)
        blend = _dilate_mask(erase_mask, 2) & erase_mask
        arr[blend] = blur_arr[blend]
    return Image.fromarray(arr.astype("uint8"), "RGB")


def _reference_eyes_are_symmetric(rgb) -> bool:
    """Return True when both eye windows carry comparable dark pupil/iris ink.

    A reference without a detectable face has no eye geometry to judge. Synthetic
    test fixtures and non-portrait art therefore pass through; only a face whose
    two detected eye windows disagree is rejected.

    Agnes i2i copies the eye geometry from the neutral reference even when the
    page prompt asks for open eyes with defined pupils. A generated portrait
    can leave one eye as a pale blank: its eye window then has much less dark
    ink than the other side. Rejecting that reference keeps the bad geometry
    out of the render input; the portrait itself is regenerated from the
    positive two-eye lock.
    """
    import numpy as np

    arr = np.asarray(rgb).astype(float)
    height, width = arr.shape[:2]
    top = int(height * 0.185)
    bottom = int(height * 0.255)
    center = width // 2
    inner = int(width * 0.035)
    half_width = int(width * 0.105)
    left_box = (center - inner - half_width, top, center - inner, bottom)
    right_box = (center + inner, top, center + inner + half_width, bottom)

    def ink_density(box: tuple[int, int, int, int]) -> float:
        x0, y0, x1, y1 = box
        patch = arr[y0:y1, x0:x1]
        if patch.size == 0:
            return 0.0
        dark = patch.max(axis=2) < 90
        ink = patch.max(axis=2) < 55
        return float(dark.mean() + ink.mean())

    left_density = ink_density(left_box)
    right_density = ink_density(right_box)
    if max(left_density, right_density) <= 0.01:
        return not (arr.mean(axis=2) < 90).any()
    ratio = min(left_density, right_density) / max(left_density, right_density)
    return ratio >= 0.74


def _fill_holes(mask):
    """Fill interior holes of a boolean mask (flood the outside, invert)."""
    import numpy as np

    h, w = mask.shape
    outside = np.zeros((h + 2, w + 2), dtype=bool)
    seeds = [(0, 0)]
    outside[0, 0] = True
    free = ~np.pad(mask, 1)
    while seeds:
        cy, cx = seeds.pop()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny_, nx_ = cy + dy, cx + dx
            if 0 <= ny_ < h + 2 and 0 <= nx_ < w + 2 and free[ny_, nx_] and not outside[ny_, nx_]:
                outside[ny_, nx_] = True
                seeds.append((ny_, nx_))
    return ~outside[1:-1, 1:-1]


def _dilate_mask(mask, radius: int):
    """Boolean dilation via a shifted-max stack (small radii only)."""
    h, w = mask.shape
    out = mask.copy()
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dy * dy + dx * dx > radius * radius:
                continue
            sy0, sy1 = max(0, dy), min(h, h + dy)
            ty0, ty1 = max(0, -dy), min(h, h - dy)
            sx0, sx1 = max(0, dx), min(w, w + dx)
            tx0, tx1 = max(0, -dx), min(w, w - dx)
            if sy1 <= sy0 or sx1 <= sx0:
                continue
            out[ty0:ty1, tx0:tx1] |= mask[sy0:sy1, sx0:sx1]
    return out


def _warn_if_eyes_flagged(rgb, loc: str) -> None:
    """Log a reference the eye heuristic flags; the reference is still sent."""
    if not _reference_eyes_are_symmetric(rgb):
        logger.warning(
            "eye heuristic flagged reference %s; keeping it as the identity reference",
            loc,
        )


def _neutral_reference_path(loc: str) -> str:
    """Scene-free, chrome-free portrait path; ``loc`` if already neutral.

    Portrait generation asked for a "plain background" but the model painted
    a full scene (both current portraits carry the misty river, lighthouse
    and railing inside the frame). As an i2i reference that scenery is
    stronger style signal than the panel prompt, so each panel inherits the
    wrong place. Segmentation is unreliable here — chapter 1's mist matches
    the border palette — so the composite is deterministic: the central
    subject ellipse (face, hair, outfit) is kept pixel-exact and everything
    outside fades smoothly to a flat studio gray, erasing the edge scenery
    vocabulary. Inside the ellipse a self-painted speech bubble is inpainted
    away first (``_erase_reference_bubble``) so no chrome reaches the panels.
    The file is a sidecar; the original portrait stays untouched.

    The eye heuristic is advisory only. It samples a fixed band of the frame
    and cannot locate a face, so on comic_out it flagged 3 of 4 portraits whose
    two eyes are clearly open (the 少年 eyes sit at 36% height, the band holds
    his bangs). Dropping the reference removed the character's identity from
    every panel, and i2i drew a different person each time — far worse than
    any eye defect it could carry. A flagged reference is logged and kept.
    """
    import numpy as np
    from PIL import Image

    src = Path(loc)
    try:
        with Image.open(src) as img:
            rgb = img.convert("RGB")
            if _reference_border_is_neutral(rgb):
                _warn_if_eyes_flagged(rgb, loc)
                return loc
            rgb = _erase_reference_bubble(rgb)
            _warn_if_eyes_flagged(rgb, loc)
            w, h = rgb.size
            arr = np.asarray(rgb).astype(float)
            yy, xx = np.mgrid[0:h, 0:w]
            # Ellipse centered on the frame; a portrait subject always sits
            # inside. Fade starts at 40% of the radius and completes at 80%.
            nx = (xx - w / 2) / (w * 0.42)
            ny = (yy - h / 2) / (h * 0.55)
            r = np.sqrt(nx * nx + ny * ny)
            fade = np.clip((r - 0.4) / 0.4, 0.0, 1.0)[..., None]
            gray = np.array([238.0, 238.0, 238.0])
            comp = arr * (1 - fade) + gray * fade
            canvas = Image.fromarray(comp.astype("uint8"), "RGB")
    except OSError:
        return loc
    sidecar = src.with_name(f"{src.stem}_neutral{src.suffix}")
    canvas.save(sidecar)
    return str(sidecar)


def _ledger_reference_paths(state: ProjectState, ledger: ConsistencyLedger) -> dict[str, str]:
    """Authoritative on-disk reference per character (panel_compose fallback)."""
    if state.visual_bible is None:
        return {}
    return {
        name: entry.reference.path
        for name, entry in ledger.characters.items()
        if entry.reference.path and Path(entry.reference.path).is_file()
    }


def _page_panel_reference_paths(
    panel,
    characters_by_name: dict,
    visual_bible,
    ledger_refs: dict[str, str],
    output_dir: Path,
) -> list[str]:
    """Portrait paths for ONE page-plan panel: its cast only, deduped, on disk.

    panel_compose sends each panel only the portraits of the characters that
    panel names, so the model cannot borrow a face the cast lock does not
    declare. Paths outside ``output_dir`` or missing on disk are dropped —
    a stale state entry must not resurrect a deleted file. A cast member left
    without any reference is logged: i2i then has no identity for that person
    and draws a stranger.
    """
    paths: list[str] = []
    seen: set[str] = set()
    for name in panel.characters:
        asset = resolve_character_asset(name, characters_by_name, visual_bible)
        loc = getattr(asset, "portrait_local", None) if asset is not None else None
        if not loc and ledger_refs:
            base = parse_stage_ref(name)[0]
            if visual_bible is not None:
                base = resolve_canonical_name(base, visual_bible)
            loc = ledger_refs.get(base) or ledger_refs.get(name)
        if loc and loc in seen:
            continue
        if loc and _is_within(loc, output_dir) and Path(loc).is_file():
            seen.add(loc)
            neutral = _neutral_reference_path(loc)
            trimmed = _trimmed_reference_path(neutral)
            if trimmed and Path(trimmed).is_file():
                paths.append(trimmed)
                continue
        logger.warning("panel cast member %s has no identity reference image", name)
    return paths


def _panel_render_key(panel, style: str, state_key: str, image_model: str) -> str:
    return render_panel_action_key(
        panel_json=_panel_key_material(panel),
        style=style,
        page_key=state_key,
        env=image_model,
        stage_src=_RENDER_PANEL_STAGE_SRC,
    )


def _sync_stored_panel_key(
    state: ProjectState, state_key: str, panel, style: str, image_model: str
) -> None:
    """Stamp a legacy panel, or drop it from the done set when its key misses.

    A missing file still has to be painted. A stale panel is left for the
    existing stale check.
    """
    existing = state.generated.panels.get(state_key)
    if existing is None or not Path(existing.local).is_file():
        return
    if state_key in state.stale_panels:
        return
    key = _panel_render_key(panel, style, state_key, image_model)
    if not existing.render_action_key:
        existing.render_action_key = key
        return
    if existing.render_action_key != key and state_key in state.panels_done:
        state.panels_done.remove(state_key)


def _page_panel_asset_path(output_dir: Path, panel_key: str) -> Path:
    """Position-stable file for one page-panel: ``panels/<panel_key>.png``.

    Position-derived (not a content hash) so regenerating a stale/missing
    panel always rewrites the same file, mirroring the page naming rule.
    """
    target = (output_dir / "panels" / f"{panel_key}.png").resolve()
    if not _is_within(target, output_dir):
        raise ValueError(f"unsafe panel asset path for key {panel_key!r}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _sync_page_panel_key(state: ProjectState, panel_key: str, render_key: str) -> None:
    """Stamp a page-panel, or drop it from the done set when its key misses.

    A missing file still has to be painted. A stale panel is left for the
    existing stale check.
    """
    existing = state.generated.panels.get(panel_key)
    if existing is None or not Path(existing.local).is_file():
        return
    if panel_key in state.stale_panels:
        return
    if not existing.render_action_key:
        existing.render_action_key = render_key
        return
    if existing.render_action_key != render_key and panel_key in state.panels_done:
        state.panels_done.remove(panel_key)


_EXTRACT_STAGE_SRC = stage_source_hash(build_extract_request, extract_story_elements)
_BEATS_STAGE_SRC = stage_source_hash(build_beats_request, extract_key_beats)
_BIBLE_STAGE_SRC = stage_source_hash(build_bible_request, reconcile_visual_bible)
_PAGE_PLAN_STAGE_SRC = stage_source_hash(
    build_page_plan_request,
    plan_comic_pages,
    _clip_page_plan,
    _budget_sentence,
    source_lettering_script,
    lettering_field_mismatches,
    strip_mismatched_lettering,
    sanitize_plan_lettering,
    layout_diversity_instructions,
    voice_timeline_plan_instructions,
)
_STORYBOARD_STAGE_SRC = stage_source_hash(
    build_storyboard_request, plan_storyboard, assign_panel_beat_ids
)
_PAGE_SCRIPT_STAGE_SRC = stage_source_hash(build_page_script_request, plan_page_script)
_PORTRAIT_STAGE_SRC = stage_source_hash(_portrait_key_material)
_RENDER_PANEL_STAGE_SRC = stage_source_hash(_panel_key_material)
_RENDER_PAGE_STAGE_SRC = stage_source_hash(
    render_finished_page_prompt, render_finished_page_negative_prompt
)
_RENDER_PAGE_PANEL_STAGE_SRC = stage_source_hash(
    render_page_panel_prompt, render_finished_page_negative_prompt
)


def _beats_payload(beats) -> str:
    """Canonical beats for a page-plan key. The stored action key is not an input."""
    if beats is None:
        return ""
    payload = beats.model_dump(mode="json")
    payload.pop("action_key", None)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _model_payload(model) -> str:
    """Canonical JSON for a key input. ``None`` is an empty payload."""
    if model is None:
        return ""
    payload = model.model_dump(mode="json")
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _page_script_elements(elements) -> str:
    """Plan-facing extract: the cast and settings, plus nothing that gets rewritten.

    Only stable identifiers are key material. ``portrait_prompt`` and ``role``
    live on the *same* ``CharacterAsset`` objects the extraction handed back —
    ``merge_characters`` stores them by reference, then ``ensure_character_l1``
    and ``sync_characters_from_bible`` rewrite them in place as the run goes on.
    Hashing those fields made the key a function of how far the run had
    progressed rather than of the chunk: measured, chunk 0 was planned under
    ``sha256:7bbd…`` while the extract body recorded in the manifest still read
    ``portrait`` where the live object read ``adult man, a young man's face``.
    With ``cache.json`` gone the resume restored the body, recomputed
    ``sha256:c15b…``, missed its own manifest, and paid for the script twice.

    A page script describes panels, not faces — ``build_page_script_request``
    gets the full elements and the request digest covers the prompt. The key
    covers who is in the chunk and where.
    """
    if elements is None:
        return ""
    payload = {
        "characters": [character.name for character in elements.characters],
        "settings": [setting.name for setting in elements.settings],
        "style_guide": elements.style_guide,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _page_script_plan(
    cache: ChunkCache | None,
    chunk: str,
    chat_model: str,
    *,
    harness=None,
    output_dir: Path | None = None,
) -> tuple[bool, str]:
    """Return whether a page script is missing, and the key for the one to store.

    An empty key is stamped. A mismatched key drops the stored script.
    """
    if not _page_script_enabled():
        return False, ""
    elements = cache.elements if cache is not None else None
    board = cache.storyboard if cache is not None else None
    key_request = (
        build_page_script_request(board, StoryElements(), chunk, harness=harness, model=chat_model)
        if board is not None
        else None
    )
    script_key = page_script_action_key(
        chunk=chunk,
        storyboard_json=_model_payload(board),
        elements_json=_page_script_elements(elements),
        env=chat_model,
        stage_src=_PAGE_SCRIPT_STAGE_SRC,
        request_digest=key_request.digest() if key_request is not None else None,
    )
    if cache is not None and cache.page_script is not None:
        stored = cache.page_script_action_key
        if stored and stored != script_key:
            cache.page_script = None
        elif not stored:
            cache.page_script_action_key = script_key
    missing = cache is None or cache.page_script is None
    if missing and cache is not None and output_dir is not None:
        restored = _restore_stage_body(output_dir, script_key, "page_script", PageScript)
        if restored is not None:
            cache.page_script = restored
            cache.page_script_action_key = script_key
            missing = False
    return missing, script_key


def _store_page_script(cache: ChunkCache, script: PageScript, action_key: str) -> None:
    cache.page_script = script
    cache.page_script_action_key = action_key


def _page_plan_key(
    chunk: str,
    beats,
    chat_model: str,
    beats_key: str,
    request_digest: str | None = None,
) -> str:
    return page_plan_action_key(
        chunk=chunk,
        beats_json=_beats_payload(beats),
        beats_key=beats_key,
        history=historical_identity("page_plan"),
        env=chat_model,
        stage_src=_PAGE_PLAN_STAGE_SRC,
        request_digest=request_digest,
    )


def _letter_page_from_blank(
    blank_path: Path,
    local_path: Path,
    plan: ComicPagePlan,
    *,
    source_text: str = "",
    output_dir: Path | None = None,
    resolved_size: str | None = None,
    placement_boxes: list[tuple[int, int, int, int]] | None = None,
    lettering: bool | None = None,
) -> None:
    """Render deferred lettering from a persisted blank page.

    When ``output_dir`` is set, an ``ok`` manifest for the same blank, plan,
    and environment is copied into place. A non-ok manifest is a hit too, so
    the page is not lettered again until ``rebuild`` releases it. A miss stores
    the new bytes. ``placement_boxes`` are optional AI-chosen positions; they
    fold into the stage identity so a changed layout re-letters the page.
    When ``lettering`` is False the blank is copied to ``local_path`` verbatim:
    art-only publishing with no caption, dialogue, or SFX overlay. ``None``
    reads INKSTONE_LETTERING.
    """
    if lettering is None:
        lettering = lettering_enabled()
    root = Path(output_dir) if output_dir is not None else None
    stage_src = _placement_stage_src(placement_boxes, lettering=lettering)
    key = ""
    env = ""
    plan_json = ""
    if root is not None:
        key, env, plan_json = _letter_key(
            blank_path.read_bytes(),
            plan,
            source_text,
            resolved_size=resolved_size,
            stage_src=stage_src,
        )

    def _letter() -> list[tuple[str, bytes]]:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        if lettering:
            with Image.open(blank_path) as blank:
                lettered = letter_finished_page(
                    blank, plan, source_text=source_text, placement_boxes=placement_boxes
                )
            lettered.save(local_path)
        else:
            shutil.copyfile(blank_path, local_path)
        return [(local_path.name, local_path.read_bytes())]

    if root is None:
        _letter()
        return
    run = run_stage(
        root,
        "letter",
        key,
        _letter,
        stage_src=stage_src,
        env=env,
        inputs=letter_inputs(blank_path.read_bytes(), plan_json),
    )
    if run.tombstoned or not run.files:
        return
    if run.replayed:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(run.files[0][1])


def _asset_path(root: Path, directory: str, identifier: str) -> Path:
    """Map any model-facing identifier to a portable, collision-safe asset path."""
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    target = (root / directory / f"id-{digest}.png").resolve()
    if not _is_within(target, root):  # defense in depth against future path changes
        raise ValueError(f"unsafe generated asset path for identifier {identifier!r}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


@contextmanager
def _project_lock(output_dir: Path):
    """Ensure one process mutates a project's state and assets at a time."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(
        output_dir / ".inkstone.lock",
        blocking=False,
        busy_message=f"project is already running: {output_dir}",
    ):
        yield


def _setting_of(elements: StoryElements, ref: str | None):
    if not ref:
        return None
    for s in elements.settings:
        if s.name == ref:
            return s
    return None


def _resolve_setting(
    state: ProjectState,
    elements: StoryElements | None,
    ref: str | None,
) -> Setting | None:
    """Prefer the project-level settings registry, then the current chunk."""
    if not ref:
        return None
    if ref in state.settings:
        return state.settings[ref]
    if elements is not None:
        return _setting_of(elements, ref)
    return None


def _mark_panel_done(state: ProjectState, state_key: str) -> None:
    if state_key in state.stale_panels:
        state.stale_panels = [k for k in state.stale_panels if k != state_key]
    if state_key not in state.panels_done:
        state.panels_done.append(state_key)


def _mark_chunk_done_if_complete(
    state: ProjectState,
    key: str,
    board: Storyboard,
    chunk_index: int,
) -> None:
    """Record chunks_done only after every panel is done or skipped."""
    for panel_index, _panel in enumerate(board.panels):
        state_key = _panel_state_key(chunk_index, panel_index)
        if state_key in state.stale_panels:
            return
        if state_key not in state.panels_done and state_key not in state.skipped:
            return
    if key not in state.chunks_done:
        state.chunks_done.append(key)


def previous_page_blank(
    state: ProjectState,
    pageset: ComicPagePlanSet,
    *,
    chunk_index: int,
    page_index: int,
) -> str | None:
    """Blank-page path for L2 continuity.

    The nearest earlier page in this chunk that has a blank, then the last
    page of an earlier chunk. A skipped page must not jump to the previous
    chunk while an earlier page of this chunk is still on disk.
    """
    for earlier in range(page_index - 1, -1, -1):
        prev_gen = state.generated.pages.get(page_state_key(chunk_index, earlier))
        if prev_gen and prev_gen.blank_local:
            return prev_gen.blank_local
    candidates: list[tuple[int, int, str]] = []
    for gen in state.generated.pages.values():
        if not gen.blank_local:
            continue
        if gen.unit_index < chunk_index:
            candidates.append((gen.unit_index, gen.page_index, gen.blank_local))
    if not candidates:
        return None
    candidates.sort()
    return candidates[-1][2]


def next_page_in_book(
    state: ProjectState,
    pageset: ComicPagePlanSet,
    *,
    chunk_index: int,
    page_index: int,
) -> str | None:
    """The positional key of the page right after this one in reading order.

    ``previous_page_blank`` chains the last page of a chunk to the last page of
    the previous chunk, so a redraw at the end of a chunk does break the
    continuity of the next chunk's first page. This mirrors that rule forward:
    the in-chunk successor first, else the first page of the next planned chunk.
    """
    if page_index + 1 < len(pageset.pages):
        return page_state_key(chunk_index, page_index + 1)
    for later in sorted(state.page_cache, key=lambda c: int(c) if c.isdigit() else 0):
        try:
            later_index = int(later)
        except (TypeError, ValueError):
            continue
        if later_index <= chunk_index or not state.page_cache[later].pages:
            continue
        return page_state_key(later_index, 0)
    return None


def successor_breaks_continuity(
    *,
    page_is_stale: bool,
    successor: str | None,
    successor_generated: bool,
) -> bool:
    """Whether the next page must be flagged after this page's blank changed.

    A redraw of a stale page breaks the successor even when that successor has
    not been painted yet. A page first painted into a hole breaks a successor
    that was already generated against an older blank.
    """
    if successor is None:
        return False
    if page_is_stale:
        return True
    return successor_generated


def _page_reference_names(plan: ComicPagePlan) -> list[str]:
    """Ordered unique character names for a page's portrait refs (L2 only; no L3 here)."""
    names: list[str] = []
    seen: set[str] = set()
    candidates = list(plan.reference_characters) + [
        name for panel in plan.panels for name in panel.characters
    ]
    for name in candidates:
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def _mark_page_chunk_done_if_complete(
    state: ProjectState,
    key: str,
    pageset: ComicPagePlanSet,
    chunk_index: int,
    output_dir: Path,
    *,
    render_mode: str = "panel_compose",
) -> None:
    """Record chunks_done only after every planned page is done or skipped."""
    for page_index in range(len(pageset.pages)):
        state_key = page_state_key(chunk_index, page_index)
        if state_key in state.stale_pages:
            return
        if state_key not in state.pages_done and state_key not in state.skipped_pages:
            return
    if render_mode == "panel_compose" and not _panel_page_chunk_complete(
        state, pageset, output_dir, chunk_index
    ):
        return
    if key not in state.chunks_done:
        state.chunks_done.append(key)


def clear_stale_bible_stamps(state: ProjectState) -> bool:
    """Drop ``bible_action_keys`` when the bible body they described is gone.

    A stamp is a claim: "this chunk was reconciled against exactly this key, and
    here is the body that came out". With ``visual_bible`` missing the second
    half is false, so the stamp is a leftover that outlives its subject.

    The rule is not what makes a lost bible recover. ``needs_bible`` already
    includes ``state.visual_bible is None``, so the stage re-fetches either way.
    What the rule prevents is the *stamp* being read as evidence in a later run:
    the stage consults ``bible_action_keys`` before it consults any manifest, so
    a stale entry is the one path by which a body that no longer exists is
    treated as already reconciled.

    Returns whether anything was cleared, so a caller can decide to save.
    """
    if state.visual_bible is not None or not state.bible_action_keys:
        return False
    state.bible_action_keys = {}
    return True


_FALLBACK_PAGE_SIZE = "1024x1024"


def _clear_rendered_pages(output_dir: Path) -> None:
    """Drop lettered pages and blanks after a structure reset.

    A new checkpoint does not name the old page files. Export and the reader
    would otherwise bind whatever ``page_*.png`` the previous manuscript left.
    """
    pages_dir = output_dir / "pages"
    for directory in (pages_dir, pages_dir / "blank"):
        if not directory.is_dir():
            continue
        for path in directory.glob("page_*.png"):
            try:
                path.unlink()
            except OSError:
                logger.warning("could not remove stale page %s", path)


def _chunk_complete(
    state: ProjectState, board: Storyboard, output_dir: Path, chunk_index: int
) -> bool:
    """True when every planned panel is generated or policy-skipped."""
    for panel_index, _panel in enumerate(board.panels):
        state_key = _stored_panel_key(state, chunk_index, panel_index)
        if state_key in state.stale_panels:
            return False
        if state_key in state.skipped:
            continue
        rec = state.generated.panels.get(state_key)
        if (
            rec is None
            or state_key not in state.panels_done
            or not _is_within(rec.local, output_dir)
            or not Path(rec.local).exists()
        ):
            return False
    return True


def _ordered_generated_panels(state: ProjectState) -> list[tuple[str, GeneratedPanel]]:
    """Recover canonical panel metadata from cached storyboards, including old state files."""
    ordered: list[tuple[str, GeneratedPanel]] = []
    seen: set[str] = set()
    digit_keys = sorted(
        (k for k in state.chunk_cache if str(k).isdigit()),
        key=lambda value: int(value),
    )
    for key in digit_keys:
        chunk_index = int(key)
        board = state.chunk_cache[key].storyboard
        if board is None:
            continue
        for panel_index, panel in enumerate(board.panels):
            state_key = _stored_panel_key(state, chunk_index, panel_index)
            generated = state.generated.panels.get(state_key)
            if generated is None:
                continue
            generated.chunk_index = chunk_index
            generated.panel_index = panel_index
            generated.source_panel_id = panel.panel_id
            generated.dialogue = panel.dialogue
            generated.caption = panel.caption
            generated.sfx = panel.sfx
            ordered.append((state_key, generated))
            seen.add(state_key)
    extras = [item for item in state.generated.panels.items() if item[0] not in seen]
    ordered.extend(sorted(extras, key=lambda item: (item[1].chunk_index, item[1].panel_index)))
    return ordered


@dataclass(frozen=True)
class ComicRunOptions:
    """One run's inputs, written once instead of three times.

    ``creative_comic``, ``_creative_comic`` and ``run_until_complete`` each
    carried the same eighteen-parameter list, so adding a knob meant editing
    three signatures in three files and hoping they stayed aligned. The field
    list here is the single definition; ``_creative_comic`` unpacks it into the
    local names the body already used, so no stage code had to change.

    ``chat`` / ``image`` are duck-typed providers rather than ABCs: the tests and
    the merge-cost probe pass fakes that only implement the two methods the
    pipeline calls.
    """

    source_txt: str
    output_dir: str
    project_id: str | None = None
    chat: object | None = None
    image: object | None = None
    style_guide: str | None = None
    output_format: str = "page"
    progress_callback: Callable[[str, float | None], None] | None = None
    panel_keys: list[str] | None = None
    cancel_check: Callable[[], bool] | None = None
    render_mode: str | None = None
    budget: BudgetSpec | None = None
    data_dir: str | Path | None = None
    budget_day: str | None = None
    gate_yes: bool = False
    sample_gate_size: int | None = None
    density: str | None = None
    harness_dir: str | Path | None = None
    export_mode: str = "art_only"
    lettering_enabled: bool = False
    acquire_lock: bool = True


async def creative_comic(
    source_txt: str,
    *,
    output_dir: str,
    project_id: str | None = None,
    chat=None,
    image=None,
    style_guide: str | None = None,
    output_format: str = "page",
    progress_callback: Callable[[str, float | None], None] | None = None,
    panel_keys: list[str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    render_mode: str | None = None,
    budget: BudgetSpec | None = None,
    data_dir: str | Path | None = None,
    budget_day: str | None = None,
    gate_yes: bool = False,
    sample_gate_size: int | None = None,
    density: str | None = None,
    harness_dir: str | Path | None = None,
    export_mode: str = "art_only",
    lettering_enabled_override: bool = False,
    acquire_lock: bool = True,
) -> ComicProject:
    """Generate a project while holding its process-level mutation lock.

    The keyword signature is kept as the public contract: every caller (CLI,
    Web UI, supervisor, probe, examples) passes these names, and a run record is
    easier to read as a call than as a positional tuple.
    """
    options = ComicRunOptions(
        source_txt=source_txt,
        output_dir=output_dir,
        project_id=project_id,
        chat=chat,
        image=image,
        style_guide=style_guide,
        output_format=output_format,
        progress_callback=progress_callback,
        panel_keys=panel_keys,
        cancel_check=cancel_check,
        render_mode=render_mode,
        budget=budget,
        data_dir=data_dir,
        budget_day=budget_day,
        gate_yes=gate_yes,
        sample_gate_size=sample_gate_size,
        density=density,
        harness_dir=harness_dir,
        export_mode=export_mode,
        lettering_enabled=lettering_enabled_override,
        acquire_lock=acquire_lock,
    )
    lock = _project_lock(Path(output_dir)) if acquire_lock else nullcontext()
    with lock:
        return await _creative_comic(options)


def _required_budget_stages(mode: str, page_script: bool) -> set[str]:
    """Stages this render mode can actually charge.

    A custom BudgetSpec that omits one of these would otherwise look like
    exhaustion at the first call for that stage. Keep this in sync with every
    ``_charge`` site.
    """
    required = {"extract", "bible", "portrait", "render"}
    if mode == "storyboard":
        required.add("storyboard")
        if page_script:
            required.add("page_script")
    else:
        required.update({"beats", "page_plan"})
    return required


def _page_script_enabled() -> bool:
    return page_script_enabled()


async def _creative_comic(options: ComicRunOptions) -> ComicProject:
    """Generate a comic from ``source_txt`` into ``output_dir``.

    Args:
        source_txt: the full novel/scene text.
        output_dir: directory for panels, assets, pages, PDF, and state.json.
        project_id: identifier stored in state (defaults to the dir name).
        chat / image: provider instances (defaults from the factories).
        style_guide: optional global style appended to every panel prompt.
        output_format: ``"page"`` for a flip-page PDF (default), ``"cbz"`` for a
            zip of those pages, or ``"webtoon"`` for a single vertical strip PNG.
        progress_callback: optional ``callback(stage, percent)`` invoked during
            generation. ``percent`` is ``None`` when the stage has no reliable
            completion percentage; otherwise it ranges from 0.0 to 1.0.
        panel_keys: when set, only these panel state keys are (re)generated;
            layout/export still run over the full project. Ignored in
            ``finished_page`` mode.
        cancel_check: optional callable polled at chunk/panel checkpoints;
            raises ``PipelineCancelled`` when it returns true.
        render_mode: ``"panel_compose"`` (default, per-panel images composed
            locally) or ``"finished_page"`` (one prompt/image per page, no
            LayoutEngine collage). Falls back to ``core.config.render_mode()``
            when unset.
        budget: when set, each billable call is charged against this
            reservation and a shortfall raises ``BudgetPaused`` before the
            call (§12). ``None`` preserves the unbounded run. Budget never
            enters a fingerprint.
        data_dir: shared directory for ``quota.jsonl`` and ``budget.json``.
            Defaults to ``core.config.data_dir()`` when ``budget`` is set.
        budget_day: calendar day (``YYYY-MM-DD``, UTC) the account uses.
            Tests pass this; production uses today.
        gate_yes: render past the sample gate. Audited once into
            ``runs.jsonl``. The gate never enters a fingerprint.
        sample_gate_size: pages confirmed before the remainder is released.
            ``None`` uses the default of 30, which a test holds below a
            whole book.
        density: planning tier ``A`` / ``B`` / ``C``. ``None`` is ``B``, the
            tier stored before this field existed. A different tier changes the
            structure fingerprint and the panel budget passed to planning.
        harness_dir: optional harness tree for the chat stages. ``None`` uses
            ``INKSTONE_HARNESS_DIR`` when set, otherwise the builtin tree. The
            tree is validated before the first billable call; it does not change
            the image renderer.

    Returns:
        A ``ComicProject`` with the final state, produced page paths, and PDF.
    """
    # Unpacked into the local names the body already used. Assigning 18 locals is
    # cheaper than rewriting 1,800 lines, and it keeps the closures below
    # (``_render_page_node`` and friends) closing over the same bindings.
    source_txt = _canonicalize_source(options.source_txt)
    output_dir = options.output_dir
    project_id = options.project_id
    chat = options.chat
    image = options.image
    style_guide = options.style_guide
    output_format = options.output_format
    progress_callback = options.progress_callback
    panel_keys = options.panel_keys
    cancel_check = options.cancel_check
    render_mode = options.render_mode
    budget = options.budget
    data_dir = options.data_dir
    budget_day = options.budget_day
    gate_yes = options.gate_yes
    sample_gate_size = options.sample_gate_size
    density = options.density
    harness_dir = options.harness_dir
    export_mode = options.export_mode
    lettering = bool(options.lettering_enabled)

    output_dir = Path(output_dir)
    clear_audit()
    (output_dir / "panels").mkdir(parents=True, exist_ok=True)
    (output_dir / "assets" / "portraits").mkdir(parents=True, exist_ok=True)
    pages_dir = output_dir / "pages"
    panel_key_filter = set(panel_keys) if panel_keys is not None else None
    mode = render_mode or config_render_mode()
    page_size = finished_page_size()
    registry_problems = validate_stage_registry()
    if registry_problems:
        raise ValueError("invalid stage registry: " + "; ".join(registry_problems))
    if budget is not None:
        required = _required_budget_stages(mode, _page_script_enabled())
        missing = budget.missing_stages(required)
        if missing:
            raise ValueError(f"budget does not fund required stages: {', '.join(sorted(missing))}")
    # Fail before the first billable call when the harness or its genre is
    # malformed. A broken component is a startup error, not a mid-book pause.
    harness_fallback = not harness_enabled()
    selected_harness_dir = (
        None
        if harness_fallback
        else (Path(harness_dir) if harness_dir is not None else config_harness_dir())
    )
    if harness_fallback:
        logger.warning(
            "INKSTONE_HARNESS=0: using the builtin harness and general genre; "
            "custom harness, genre, and craft lessons are disabled"
        )
    if selected_harness_dir is not None:
        try:
            run_harness = harness_from_dir(selected_harness_dir)
        except HarnessError as exc:
            raise ValueError(f"invalid harness: {exc}") from exc
        problems = run_harness.validate()
        if problems:
            raise ValueError("invalid harness: " + " | ".join(problems))
    else:
        validate_or_raise()
        run_harness = builtin_harness()
    run_genre = "general" if harness_fallback else config_genre()
    run_harness.genre_block(run_genre)

    perf = PerfCollector()

    def _progress_label(stage: str) -> str:
        if stage in ("panel", "panels"):
            done, planned = panel_progress_counts(state, total_chunks)
            return f"panels {done}/{planned}"
        if stage in ("page_plan", "page", "pages"):
            done, planned = page_progress_counts(state, total_chunks)
            return f"pages {done}/{planned}"
        return stage

    def _report(stage: str, percent: float | None = None) -> None:
        if progress_callback is not None:
            progress_callback(_progress_label(stage), percent)

    project_id = project_id or output_dir.name or "comic"
    session: BudgetSession | None = None
    if budget is not None:
        session = BudgetSession.open(
            data_dir=Path(data_dir) if data_dir is not None else config_data_dir(),
            project_id=project_id,
            output_dir=output_dir,
            spec=budget,
            today=budget_day,
        )

    def _charge(stage: str, item_key: str) -> None:
        # No-op when the caller did not pass a budget. A charge either commits
        # one call or raises BudgetPaused before the provider is touched.
        if session is not None:
            session.charge(stage, item_key)
        # Chat records itself from this binding. Image stages clear it so a
        # portrait or a page is not attributed to the chat item before it.
        # BudgetPaused above leaves the previous binding untouched.
        if stage in {"extract", "bible", "beats", "page_plan", "storyboard", "page_script"}:
            bind_audit(output_dir, stage, item_key)
        else:
            clear_audit()

    # The sample is decided as pages are reached: total_chunks exists only
    # after segmentation, and allow() is called from the render loops.
    gate = GateSession.open(
        data_dir=Path(data_dir) if data_dir is not None else None,
        output_dir=output_dir,
        project_id=project_id,
        yes=gate_yes,
        sample_size=SAMPLE_GATE_SIZE if sample_gate_size is None else sample_gate_size,
    )

    _report("init", 0.0)
    state_path = output_dir / "state.json"
    # Persist source so Web/CLI regen can resume without re-uploading text.
    # A different manuscript is written only after the fingerprint decision,
    # so a compare that rebuilds the checkpoint is not preceded by a silent
    # overwrite of the file a crash would leave behind.
    canonical_source = _canonicalize_source(source_txt)
    source_path = output_dir / "source.txt"
    style_path = output_dir / "style.txt"
    incoming_style = style_guide or ""
    stored_source = (
        _canonicalize_source(source_path.read_text(encoding="utf-8"))
        if source_path.is_file()
        else None
    )
    source_matches = stored_source is None or stored_source == canonical_source

    def _commit_inputs() -> None:
        source_path.write_text(canonical_source, encoding="utf-8")
        style_path.write_text(incoming_style, encoding="utf-8")

    if source_matches:
        _commit_inputs()
    image_config = ImageConfig()
    chat = chat or get_chat_provider()
    image = image or get_image_provider()
    snapshot = _model_snapshot(chat, image)
    l3_on = l3_enabled()
    # An omitted tier inherits the one the project was planned with. The flag
    # used to default to "B" all the way from argparse, which made "the caller
    # did not say" indistinguishable from "the caller asked for B": resuming a
    # tier C project without repeating --density read as a deliberate switch,
    # the structure fingerprint stopped matching, and every paid page was
    # redrawn. Only a fresh project falls back to B.
    if density is None and state_path.exists():
        try:
            density = ProjectState.load(state_path).density
        except Exception:  # noqa: BLE001 — a corrupt checkpoint is handled below
            logger.warning("could not read the stored tier from %s", state_path)
    density_plan = get_density_plan(_require_density(density))
    struct = _structure_fingerprint(
        source_txt,
        density=density_plan.tier,
        panels_per_chunk=density_plan.panels_per_chunk,
    )

    def _render_for_bible(visual_bible=None) -> str:
        bible_version, bible_hash = _bible_fingerprint_kwargs(visual_bible)
        return _render_fingerprint(
            style_guide,
            snapshot=snapshot,
            panel_continuity=image_config.panel_continuity,
            l3_enabled=l3_on,
            render_mode=mode,
            page_size=page_size,
            bible_version=bible_version,
            bible_hash=bible_hash,
        )

    def _fresh_state(*, carried: ProjectState | None = None) -> ProjectState:
        # Derived caches are rebuilt from the new source. The alias queue is a
        # human decision (§8 invariant 6) and is not among those caches.
        # Tombstones stay behind: they name pages of the discarded projection.
        fresh = ProjectState(
            project_id=project_id,
            source_file=str(output_dir / "source.txt"),
            source_fingerprint=struct,
            structure_fingerprint=struct,
            render_fingerprint=_render_for_bible(),
            model_snapshot=snapshot,
        )
        if carried is not None:
            fresh.needs_review = list(carried.needs_review)
            fresh.dismissed_aliases = list(carried.dismissed_aliases)
            fresh.merged_aliases = list(carried.merged_aliases)
        return fresh

    soft_invalidated_this_run = False
    if state_path.exists():
        persisted = ProjectState.load(state_path)
        expected_render = _render_for_bible(persisted.visual_bible)
        if not persisted.structure_fingerprint:
            # Pre-split states carry no structure fingerprint. The legacy
            # combined fingerprint that used to adopt them in place is gone
            # (resolved item 21): they take the accepted one-time recompute,
            # and `carried` keeps the recorded human decisions.
            _clear_rendered_pages(output_dir)
            state = _fresh_state(carried=persisted)
        elif persisted.structure_fingerprint != struct:
            _clear_rendered_pages(output_dir)
            state = _fresh_state(carried=persisted)
        elif persisted.visual_bible is None:
            # ``cache.json`` is a hot copy, and the bible body lives in it. With
            # the file deleted the body is None, so a fingerprint recomputed from
            # it cannot match the recorded one — the comparison would read a lost
            # cache as a style change and repaint every page and portrait.
            #
            # The bible stage owns this decision instead, because only it knows
            # whether a manifest restore succeeded: see ``restored`` and the
            # ``prev_hash is None and had_render_assets`` guard below, which
            # invalidates exactly when the body could not be restored. A project
            # that genuinely has no bible has no render assets to protect.
            state = persisted
        elif persisted.render_fingerprint != expected_render:
            state = persisted
            _soft_invalidate_render(state)
            soft_invalidated_this_run = True
            state.render_fingerprint = expected_render
            state.model_snapshot = snapshot
        else:
            state = persisted
    else:
        state = _fresh_state()
    if not source_matches:
        _commit_inputs()
    # A stamp describes a bible body. If the body is gone, the stamps are
    # leftovers from the run that wrote it; clear them before the bible stage
    # reads them. §Task 2 step 3.
    if clear_stale_bible_stamps(state):
        state.save(state_path)
    state.density = density_plan.tier
    state.panels_per_chunk = density_plan.panels_per_chunk
    state.source_units = source_units(source_txt)
    if soft_invalidated_this_run and panel_key_filter is not None:
        logger.info("render fingerprint changed: ignoring panel_keys filter, redrawing all panels")
        panel_key_filter = None
    state.project_id = project_id
    state.render_mode = mode
    # Phase 0d: the consistency ledger is loaded (or rebuilt from page_cache)
    # once per run and kept in sync below. It enters no key or fingerprint.
    ledger_path = output_dir / "consistency.json"
    ledger = ConsistencyLedger.load_or_rebuild(ledger_path, state)
    if _bind_missing_portrait_hashes(ledger, output_dir):
        ledger.save(ledger_path)

    image_semaphore = asyncio.Semaphore(image_config.image_concurrency)
    engine = ConsistencyEngine()

    _reconcile_state(state, state_path, output_dir)

    # Identity repair runs from the load path, not from inside the chunk loop.
    # A chunk that short-circuits as complete never reaches sanitize or sync, so a
    # project that forked one person into two spellings kept both rows (and both
    # portraits) across every resume: measured, a finished project went from
    # ``0.1s`` start to ``0.1s`` finish and never shed the duplicate.
    if fold_case_variant_characters(state):
        state.render_fingerprint = _render_for_bible(state.visual_bible)
        state.save(state_path)

    if sanitize_visual_bible_state(state):
        _soft_invalidate_render(state)
        state.render_fingerprint = _render_for_bible(state.visual_bible)
        state.save(state_path)

    if not _portrait_state_current(state, snapshot.t2i):
        _soft_invalidate_render(state)
        state.chunks_done = []
        state.render_fingerprint = _render_for_bible(state.visual_bible)
        state.save(state_path)
        if panel_key_filter is not None:
            logger.info("portrait stamps changed: ignoring panel_keys filter, redrawing all panels")
            panel_key_filter = None

    if prune_unsourced_age_stages(state):
        _soft_invalidate_render(state)
        state.render_fingerprint = _render_for_bible(state.visual_bible)
        state.save(state_path)

    with perf.measure("segment"):
        chunks = segment_text(source_txt)
    sync_adaptation_plans(state, chunks)
    total_chunks = len(chunks) or 1

    review = ReviewPacket(
        output_dir,
        project_id=project_id,
        enabled=review_packet_enabled(),
    )
    review.start(
        source=source_txt,
        state=state,
        genre=run_genre,
        harness_digest=run_harness.digest(),
        render_mode=mode,
        density=density_plan.tier,
        harness_fallback=harness_fallback,
    )
    lesson_store = LessonStore(config_data_dir()) if lessons_enabled() else None

    def _pct() -> float:
        return estimate_progress(state, total_chunks)

    # Resume: jump the bar to checkpointed completion instead of restarting at 0.
    _report("resume" if (state.panels_done or state.chunk_cache) else "segment", _pct())
    prev_panel_local: str | None = None

    plan_graph = _build_plan_graph(len(chunks))
    plan_graph.validate()

    def _plan_work_items():
        completed: set[str] = set()
        while ready := plan_graph.ready(completed, PipelinePhase.PLAN):
            node = ready[0]
            assert node.unit_index is not None
            yield node
            # Reaching this point means the chunk executor returned or took an
            # intentional skip path. Propagated operational errors bypass it.
            completed.add(node.node_id)

    # Plan every chunk before drawing, then expand render work from the plans.
    # The page count and the panel layout are known only after the plan pass;
    # the graph and its node ids are ephemeral and never become persisted keys.
    render_graph = StageGraph()
    render_nodes_by_chunk: dict[int, tuple[WorkNode, ...]] = {}
    batch_panel_keys: dict[str, tuple[str, ...]] = {}
    completed_render_nodes: set[str] = set()

    def _require_render_node(node: WorkNode) -> None:
        if node not in render_graph.ready(completed_render_nodes, PipelinePhase.RENDER):
            raise RuntimeError(f"render node {node.node_id} is not ready for dispatch")

    def _complete_render_chunk_nodes(chunk_index: int) -> None:
        """Advance ordered render nodes when the existing chunk path skips them."""
        for node in render_nodes_by_chunk.get(chunk_index, ()):
            _require_render_node(node)
            completed_render_nodes.add(node.node_id)

    def _schedule_export(node_id: str, *, dependencies: tuple[str, ...] = ()) -> WorkNode:
        """Add one finalization step behind completed render work.

        The export graph node is ephemeral and exists only for this run; the
        helper raises instead of silently skipping finalization when any
        render node is still incomplete.
        """
        node = WorkNode(
            node_id=node_id,
            phase=PipelinePhase.EXPORT,
            kind=WorkKind.EXPORT,
            unit_index=None,
            item_index=None,
            dependencies=dependencies,
        )
        render_graph.add(node)
        render_graph.validate()
        if node not in render_graph.ready(completed_render_nodes, PipelinePhase.EXPORT):
            raise RuntimeError(f"export node {node_id} is not ready for dispatch")
        return node

    # A page plan made from an empty beat answer is kept for this run's draw
    # and export, then dropped. It is not recorded as a manifest, and the next
    # run extracts again instead of treating that answer as final.
    ephemeral_page_plans: set[str] = set()

    for phase in ("plan", "render"):
        prev_panel_local = None
        if phase == "plan":
            work_items = ((node.unit_index, chunks[node.unit_index]) for node in _plan_work_items())
        else:
            # §12 invariant 11 (phase 5b): before any render work is expanded
            # or dispatched, a character whose pending pages exceed the
            # escalation threshold holds the batch for a human confirmation.
            # Below the threshold the flag stays quiet — the ledger and the
            # aggregated UI panel only, no stop, no pause.
            if ledger.rebuild_from_state(state):
                ledger.save(ledger_path)
            escalated = ledger.escalated()
            if escalated:
                ledger.record_escalation_stop(output_dir)
                state.save(state_path)
                raise ContinuityReviewPaused(escalated)
            if mode in ("finished_page", "panel_compose"):
                render_nodes_by_chunk = _expand_page_render_nodes(render_graph, state, len(chunks))
            else:
                render_nodes_by_chunk, batch_panel_keys = _expand_panel_render_nodes(
                    render_graph,
                    state,
                    len(chunks),
                    continuity=image_config.panel_continuity,
                )
            render_graph.validate()
            work_items = enumerate(chunks)
        for ci, chunk in work_items:
            assert ci is not None
            check_cancel(cancel_check)
            key = str(ci)
            if key in state.skipped_chunks:
                logger.info("chunk %s skipped: previously rejected by content filter", key)
                _complete_render_chunk_nodes(ci)
                _report("skip", _pct())
                continue
            cached = state.chunk_cache.get(key)
            board = cached.storyboard if cached else None
            elements = cached.elements if cached else None
            extract_request = build_extract_request(chunk, harness=run_harness, model=snapshot.chat)
            review.record("extract", ci, extract_request)
            extract_key = extract_action_key(
                chunk=chunk,
                env=snapshot.chat,
                stage_src=_EXTRACT_STAGE_SRC,
                request_digest=extract_request.digest(),
            )
            if elements is not None and cached is not None:
                if cached.extract_action_key and cached.extract_action_key != extract_key:
                    elements = None
                elif not cached.extract_action_key:
                    cached.extract_action_key = extract_key
            pageset = state.page_cache.get(key)
            if mode in ("finished_page", "panel_compose") and pageset is not None:
                for page_index, _page in enumerate(pageset.pages):
                    page_key = page_state_key(ci, page_index)
                    generated = state.generated.pages.get(page_key)
                    if (
                        generated is not None
                        and generated.reference_binding != _REFERENCE_BINDING
                        and page_key not in state.stale_pages
                        and page_key not in state.skipped_pages
                    ):
                        # Before the chunk-complete check. A page painted
                        # without a labeled reference binding is not done.
                        state.stale_pages.append(page_key)
            if _scrub_chunk_lettering(state, key, chunk):
                state.save(state_path)
            known_beats = key_beats_for_chunk(state, key, chunks)
            if board is not None and known_beats is not None:
                if stamp_storyboard_beats(board, known_beats):
                    state.save(state_path)
            if mode in ("finished_page", "panel_compose") and pageset is not None:
                cached_beats = state.beat_cache.get(key)
                if cached_beats is not None and cached_beats.beats:
                    if stamp_page_panel_beats(pageset, cached_beats):
                        state.save(state_path)
            # An empty beat answer is not a plan. A saved page plan and a
            # chunk-complete short-circuit would make that empty answer
            # permanent, so drop both and extract again. A plan made earlier
            # in this same run is still what the render pass draws.
            if (
                mode in ("finished_page", "panel_compose")
                and cacheable_beats(state.beat_cache.get(key)) is None
                and key not in ephemeral_page_plans
            ):
                state.beat_cache.pop(key, None)
                if pageset is not None:
                    pageset = None
                    state.page_cache.pop(key, None)

            # Fully planned chunk: cached, marked done, every panel/page present on
            # disk. Re-running reuses the cache so the billable chat API is never
            # re-called.
            #
            # ``elements`` is part of the test, not just the pages. A key move
            # clears it above, and the pages on disk were built from the
            # extraction it used to hold: skipping on the pages alone would keep
            # a chunk committed to a character table this build would no longer
            # produce, which is how a project with no characters stayed that way
            # across every resume.
            if mode in ("finished_page", "panel_compose"):
                if mode == "panel_compose":
                    shortcut_ledger_refs = _ledger_reference_paths(state, ledger)
                    # The style the render pass would use for this chunk. It is
                    # derived here, before the shortcut, because the panel render
                    # key includes the prompt and the prompt includes the style.
                    shortcut_style = (
                        state.visual_bible.style_guide
                        if state.visual_bible is not None and state.visual_bible.style_guide
                        else (style_guide or (elements.style_guide if elements is not None else ""))
                    )

                    def _current_panel_refs(
                        spec, _refs=shortcut_ledger_refs, _state: ProjectState = state
                    ) -> list[str]:
                        return _page_panel_reference_paths(
                            spec, _state.characters, _state.visual_bible, _refs, output_dir
                        )

                    def _current_panel_key(
                        plan: ComicPagePlan,
                        spec: PagePanelSpec,
                        _refs=shortcut_ledger_refs,
                        _state: ProjectState = state,
                        _style: str = shortcut_style,
                        _pageset: ComicPagePlanSet = pageset,
                        _ci: int = ci,
                    ) -> str:
                        """The key this build would store for the panel right now.

                        Mirrors the render pass: prompt (style included), reference
                        hashes, accepted size. A prompt or size change misses, so
                        a recorded panel cannot keep a stale image behind the
                        chunk-complete shortcut (issue #99).
                        """
                        refs = _page_panel_reference_paths(
                            spec, _state.characters, _state.visual_bible, _refs, output_dir
                        )
                        prompt = render_page_panel_prompt(
                            plan,
                            spec,
                            characters_by_name=_state.characters,
                            settings_by_name=_state.settings,
                            style_guide=_style,
                            visual_bible=_state.visual_bible,
                            reference_images=refs,
                        )
                        active_size = panel_size_for_shape(spec.shape_hint, default=panel_size())
                        if active_size == _state.rejected_panel_size:
                            active_size = _FALLBACK_PAGE_SIZE
                        env = h_env(text=prompt, resolved_size=active_size, scope="render")
                        page_index = next(
                            (
                                index
                                for index, page in enumerate(_pageset.pages)
                                if page.page_id == plan.page_id
                            ),
                            0,
                        )
                        panel_index = next(
                            (
                                index
                                for index, candidate in enumerate(plan.panels)
                                if candidate is spec
                            ),
                            0,
                        )
                        return render_page_action_key(
                            plan_json=_art_panel_json(spec),
                            prompt=prompt,
                            resolved_size=active_size,
                            page_key=_page_panel_state_key(_ci, page_index, panel_index),
                            ref_policy="panel_page",
                            env=env,
                            stage_src=_RENDER_PAGE_PANEL_STAGE_SRC,
                            negative_prompt=render_finished_page_negative_prompt(),
                            reference_image_hashes=_reference_hash_inputs(refs),
                        )

                    chunk_complete = (
                        pageset is not None
                        and elements is not None
                        and cacheable_beats(state.beat_cache.get(key)) is not None
                        and key in set(state.chunks_done)
                        and _panel_page_chunk_complete(
                            state,
                            pageset,
                            output_dir,
                            ci,
                            panel_refs=_current_panel_refs,
                            panel_key=_current_panel_key,
                            lettering=bool(lettering),
                        )
                        and panel_key_filter is None
                    )
                else:
                    chunk_complete = (
                        pageset is not None
                        and elements is not None
                        and cacheable_beats(state.beat_cache.get(key)) is not None
                        and key in set(state.chunks_done)
                        and _page_chunk_complete(
                            state,
                            pageset,
                            output_dir,
                            ci,
                            chunk,
                            stage_src=_placement_stage_src(None, lettering=lettering),
                        )
                        and panel_key_filter is None
                    )
                if chunk_complete:
                    # The panel branch below does not require a visual bible,
                    # and a finished page does not read one: both resume paths
                    # must short-circuit on the same evidence.
                    _complete_render_chunk_nodes(ci)
                    _report("resume", _pct())
                    continue
            elif (
                board is not None
                and key in set(state.chunks_done)
                and _chunk_complete(state, board, output_dir, ci)
                and panel_key_filter is None
            ):
                script_missing, _script_key = _page_script_plan(
                    cached, chunk, snapshot.chat, harness=run_harness
                )
                if not script_missing:
                    if image_config.panel_continuity and board.panels:
                        last_index = len(board.panels) - 1
                        state_key = _stored_panel_key(state, ci, last_index)
                        prev_panel_local = state.generated.panels[state_key].local
                    _complete_render_chunk_nodes(ci)
                    _report("resume", _pct())
                    continue

            # extraction (only when not cached)
            fresh_extract = False
            if elements is None:
                elements = _restore_stage_body(output_dir, extract_key, "extract", StoryElements)
                if elements is None:
                    fresh_extract = True
                    state.stage = "extract"
                    _charge("extract", f"c{ci:04d}")
                    try:
                        with perf.measure("extract"):
                            elements = await extract_story_elements(
                                chunk, chat=chat, request=extract_request
                            )
                    except Exception as exc:  # noqa: BLE001 — content rejections must not abort the run
                        if is_content_policy_rejection(exc):
                            logger.warning(
                                "chunk %s skipped: content filter rejected extraction (%s)", ci, exc
                            )
                            if key not in state.skipped_chunks:
                                state.skipped_chunks.append(key)
                            state.save(state_path)
                            _report("skip", _pct())
                            continue
                        raise
                    _record_stage_body(
                        output_dir,
                        "extract",
                        extract_key,
                        elements,
                        stage_src=_EXTRACT_STAGE_SRC,
                        env=snapshot.chat,
                        inputs=extract_inputs(chunk),
                    )
                # Cache so a later resume does not re-pay for extraction.
                state.chunk_cache.setdefault(key, ChunkCache()).elements = elements
                state.chunk_cache[key].extract_action_key = extract_key
                state.save(state_path)
                _report("extract", _pct())

            # Merge characters; generate a portrait only for first-seen names.
            state.characters, new_names = merge_characters(state.characters, elements.characters)
            apply_recorded_merges(state, ledger)
            # A name folded by a recorded merge is not a new character, so it does
            # not pay for another portrait or another bible reconcile.
            new_names = [name for name in new_names if name in state.characters]
            planned_elements = elements_with_recorded_merges(elements, state)
            for name in new_names:
                if name not in state.characters:
                    continue
                ensure_character_l1(state.characters[name], source_text=chunk)
            state.settings = merge_settings(state.settings, elements.settings)

            # Surface likely alias variants for human review (never auto-merged).
            hints = list(detect_character_aliases(state.characters, new_names))
            for name, cand, reason in hints:
                offer_alias_suggestion(state, suggestion_from_alias(name, cand, reason))
            # The character table, the bible prose, and the project style are
            # deliberately pinned out of the key request: a recorded merge or a
            # style change must not make every earlier chunk reconcile again.
            # The digest still covers the system prompt, stage instructions,
            # tool schema, and chunk.
            bible_key_request = build_bible_request(
                chunk,
                {},
                None,
                alias_hints=(),
                # preferred_style is not a declared hard input for bible: a
                # project style change must not re-reconcile every chunk.
                preferred_style="",
                harness=run_harness,
                model=snapshot.chat,
            )
            bible_key = bible_action_key(
                chunk=chunk,
                history=historical_identity("bible"),
                env=snapshot.chat,
                stage_src=_BIBLE_STAGE_SRC,
                request_digest=bible_key_request.digest(),
            )
            stored_bible_key = state.bible_action_keys.get(key, "")
            needs_bible = state.visual_bible is None or fresh_extract or bool(new_names)
            recon: VisualBibleReconcileResult | None = None
            restored = False
            if not needs_bible:
                if stored_bible_key == bible_key:
                    pass
                elif stored_bible_key and stored_bible_key != bible_key:
                    needs_bible = True
                else:
                    recon = _restore_stage_body(
                        output_dir, bible_key, "bible", VisualBibleReconcileResult
                    )
                    if recon is not None:
                        restored = True
                    else:
                        state.bible_action_keys[key] = bible_key
            if needs_bible:
                recon = _restore_stage_body(
                    output_dir, bible_key, "bible", VisualBibleReconcileResult
                )
                if recon is not None:
                    restored = True
                else:
                    _charge("bible", f"c{ci:04d}")
                    try:
                        bible_request = build_bible_request(
                            chunk,
                            state.characters,
                            state.visual_bible,
                            alias_hints=hints,
                            preferred_style=style_guide or elements.style_guide,
                            harness=run_harness,
                            model=snapshot.chat,
                        )
                        review.record("bible", ci, bible_request)
                        recon = await reconcile_visual_bible(
                            chunk,
                            state.characters,
                            state.visual_bible,
                            alias_hints=hints,
                            preferred_style=style_guide or elements.style_guide,
                            chat=chat,
                            request=bible_request,
                        )
                    except Exception as exc:  # noqa: BLE001 — reconcile is best-effort
                        logger.warning("visual bible reconcile failed (%s); continuing", exc)
                        recon = None
                    if recon is not None:
                        _record_stage_body(
                            output_dir,
                            "bible",
                            bible_key,
                            recon,
                            stage_src=_BIBLE_STAGE_SRC,
                            env=snapshot.chat,
                            inputs=bible_inputs(chunk),
                        )
            if recon is not None:
                prev_hash = state.visual_bible.content_hash if state.visual_bible else None
                had_render_assets = bool(
                    state.generated.pages
                    or state.generated.portraits
                    or state.pages_done
                    or state.panels_done
                )
                state = apply_reconcile(state, recon)
                sync_characters_from_bible(state)
                sanitized = sanitize_visual_bible_state(state)
                # A restored body is the reconcile result the original run
                # recorded, so it carries that run's pre-sanitize shape and
                # sanitize mutates it again — filling locks, inferring the era,
                # bumping to v3. That is a replay, not drift: the assets on disk
                # were already drawn from the sanitized version of this exact
                # body. Invalidation would repaint the book for a normalisation
                # that already happened once.
                if sanitized and not restored:
                    _soft_invalidate_render(state)
                elif state.visual_bible:
                    state.visual_bible = refresh_bible_hash(state.visual_bible)
                    if prev_hash and state.visual_bible.content_hash != prev_hash:
                        _soft_invalidate_render(state)
                    elif not restored and prev_hash is None and had_render_assets:
                        _soft_invalidate_render(state)
                if state.visual_bible:
                    new_render = _render_for_bible(state.visual_bible)
                    if state.render_fingerprint != new_render:
                        state.render_fingerprint = new_render
                state.bible_action_keys[key] = bible_key
            if state.visual_bible and state.visual_bible.style_guide:
                effective_style = state.visual_bible.style_guide
            else:
                effective_style = style_guide or elements.style_guide
            portrait_style = effective_style

            def _portrait_sent_prompt(
                name: str,
                *,
                style: str = portrait_style,
                _state: ProjectState = state,
                _chunk: str = chunk,
            ) -> str:
                """The exact prompt that would be sent for one portrait row.

                Shared by the renderer and the dedup grouping so the bytes we
                group on are the bytes the model actually sees. Everything here
                is derived from the canon + stage + bible, never from the row's
                own mutable prompt, so a ``Name@default`` variant lands on the
                same string as its base row.
                """
                asset = resolve_character_asset(name, _state.characters, _state.visual_bible)
                if asset is None:
                    asset = _state.characters[name]
                ensure_character_l1(asset, source_text=_chunk)
                prompt = asset.portrait_prompt or asset.l1_prompt
                prompt = _portrait_identity_text(prompt)
                if _state.visual_bible is not None:
                    base, stage = parse_stage_ref(name)
                    canon = _state.visual_bible.characters.get(base)
                    if canon is None:
                        base = resolve_canonical_name(base, _state.visual_bible)
                        canon = _state.visual_bible.characters.get(base)
                    if canon is not None:
                        canon_prompt = l1_from_canon(canon, stage)
                        if canon_prompt:
                            prompt = _portrait_identity_text(canon_prompt)
                        suffix = portrait_gender_era_suffix(_state.visual_bible, canon)
                        prompt = f"{prompt}, {suffix}"
                prompt = _portrait_identity_text(harden_human_identity_prompt(name, prompt))
                if _state.visual_bible is not None:
                    color_block = format_color_bible_block(_state.visual_bible)
                    if color_block:
                        prompt = f"{prompt}, {color_block}"
                prompt = sanitize_portrait_prompt(prompt, name=name)
                comic_style = (
                    f"{style}, {DEFAULT_PORTRAIT_STYLE}" if style else DEFAULT_PORTRAIT_STYLE
                )
                return f"{prompt}, {comic_style}"

            async def _render_portrait(
                name: str,
                *,
                style: str = portrait_style,
                _state: ProjectState = state,
                _chunk: str = chunk,
            ) -> tuple[str, str]:
                asset = resolve_character_asset(name, _state.characters, _state.visual_bible)
                if asset is None:
                    asset = _state.characters[name]
                ensure_character_l1(asset, source_text=_chunk)
                sent = _portrait_sent_prompt(name, style=style, _state=_state, _chunk=_chunk)
                refs: list[str] = []
                base_ref = canonical_portrait_ref(name, _state.characters, _state.visual_bible)
                own = _state.characters[name].portrait_local if name in _state.characters else None
                if base_ref and _is_within(base_ref, output_dir) and Path(base_ref).is_file():
                    refs = [base_ref]
                elif own and _is_within(own, output_dir) and Path(own).is_file():
                    # A requested redraw or an image-model change redraws on the
                    # old face, never a new t2i face. i2i copies the whole
                    # reference, held prop included (少年's guitar survived a
                    # plain redraw), so the prompt reads as an edit: same person,
                    # new prop-free pose, in positive wording only.
                    refs = [own]
                    sent = f"{SELF_REDRAW_PORTRAIT_LEAD}, {sent}"
                async with image_semaphore:
                    _charge("portrait", name)
                    image_intent(
                        output_dir,
                        stage="portrait",
                        key=name,
                        prompt=sent,
                        size="1024x1024",
                    )
                    t0 = time.monotonic()
                    try:
                        with perf.measure("portrait"):
                            out = await image.generate_single_image(
                                sent,
                                reference_image_paths=refs,
                                size="1024x1024",
                            )
                    except Exception as exc:  # noqa: BLE001 — log the class, then keep the portrait error
                        image_result(
                            output_dir,
                            stage="portrait",
                            key=name,
                            duration_ms=round((time.monotonic() - t0) * 1000),
                            status="error",
                        )
                        image_failure(output_dir, stage="portrait", key=name, error=exc)
                        raise
                    else:
                        image_result(
                            output_dir,
                            stage="portrait",
                            key=name,
                            duration_ms=round((time.monotonic() - t0) * 1000),
                            status="ok",
                        )
                path = _asset_path(output_dir, "assets/portraits", name)
                await asyncio.to_thread(out.save, str(path))
                asset.portrait_action_key = portrait_action_key(
                    name=name,
                    material=_portrait_key_material(name, asset, style),
                    env=snapshot.t2i,
                    stage_src=_PORTRAIT_STAGE_SRC,
                )
                return name, str(path)

            def _portrait_file_ok(asset) -> bool:
                return bool(
                    asset.portrait_local
                    and _is_within(asset.portrait_local, output_dir)
                    and Path(asset.portrait_local).is_file()
                )

            portrait_names = []
            portrait_keys: dict[str, str] = {}
            portrait_anchors: dict[str, str] = {}
            for name, asset in state.characters.items():
                # The key must be computed from the same material ``_render_portrait``
                # will stamp, and that function normalises the prompt first
                # (``ensure_character_l1`` appends the evidence markers). Skipping it
                # here compares an unmarked prompt against a marked stamp: a restored
                # bible rewrites ``l1_prompt`` from the canon, so the check would miss
                # on every resume and repaint a portrait whose bytes already match.
                ensure_character_l1(asset, source_text=chunk)
                material = _portrait_key_material(name, asset, portrait_style)
                key_for_portrait = portrait_action_key(
                    name=name,
                    material=material,
                    env=snapshot.t2i,
                    stage_src=_PORTRAIT_STAGE_SRC,
                )
                portrait_keys[name] = key_for_portrait
                anchor = _portrait_anchor_key(name, snapshot.t2i)
                portrait_anchors[name] = anchor
                # A drawn portrait is the character's identity anchor: prompt
                # and style drift restamp it instead of painting a new face.
                # Only an image-model change redraws it, on the old face (i2i).
                if _portrait_file_ok(asset) and _portrait_is_anchored(state, name, anchor):
                    asset.portrait_action_key = key_for_portrait
                    state.portrait_anchors[name] = anchor
                    continue
                portrait_names.append(name)

            # One face, one billable call. ``portrait_action_key`` includes the
            # row name, so ``Name`` and ``Name@default`` (identical sent prompt)
            # never share a key and would each pay for an image. Group by the
            # exact bytes the renderer would send and draw only the
            # representative; a genuine stage variant (different sent prompt)
            # keeps its own image. Reuse rows still get a valid portrait path
            # and a stable per-name action key so resume and prune stay correct.
            # One face, one billable call. ``portrait_action_key`` includes the
            # row name, so ``Name`` and ``Name@default`` (identical sent prompt)
            # never share a key and would each pay for an image. Group *within
            # one base character* by the exact bytes the renderer would send:
            # two unrelated characters that happen to share a prompt (the
            # alias-merge probe builds exactly that pair) must stay distinct.
            # A genuine stage variant (different sent prompt) keeps its own
            # image. Base rows are drawn first, in their own batch, so a stage
            # variant can use the base portrait as its i2i reference
            # (canonical_portrait_ref) once that file is on disk.
            by_sent: dict[tuple[str, str], str] = {}
            reuse_of: dict[str, list[str]] = {}
            ordered = [n for n in portrait_names if "@" not in n] + [
                n for n in portrait_names if "@" in n
            ]
            for name in ordered:
                sent = _portrait_sent_prompt(name)
                base, _stage = parse_stage_ref(name)
                representative = by_sent.get((base, sent))
                if representative is None:
                    by_sent[(base, sent)] = name
                    reuse_of[name] = []
                else:
                    reuse_of[representative].append(name)
            representatives = list(by_sent.values())
            draw_batches = [
                [n for n in representatives if "@" not in n],
                [n for n in representatives if "@" in n],
            ]

            portrait_results: list = []
            assigned_names: list[str] = []
            for group in draw_batches:
                group_results = await asyncio.gather(
                    *(_render_portrait(name) for name in group),
                    return_exceptions=True,
                )
                for name, result in zip(group, group_results, strict=True):
                    assigned_names.append(name)
                    portrait_results.append(result)
                    if isinstance(result, BudgetPaused):
                        state.save(state_path)
                        raise result
                    if isinstance(result, Exception):
                        continue
                    _, path = result
                    for member in (name, *reuse_of.get(name, [])):
                        state.characters[member].portrait_local = path
                        state.generated.portraits[member] = path
                        # Each row keeps its own name-derived action key. A
                        # reuse row borrowing the representative's key would
                        # fail the resume check on the next chunk (its own key
                        # computes differently) and get drawn a second time.
                        state.characters[member].portrait_action_key = portrait_keys[member]
                        state.portrait_anchors[member] = portrait_anchors[member]
                    # Phase 0d (§12 consequence 1): record the authoritative
                    # reference. A first-ever portrait establishes the version
                    # without flagging pages we cannot yet enumerate; a
                    # regeneration bumps the version so rebuild marks the
                    # character's pages pending for review.
                    ledger_name = name.split("@", 1)[0]
                    if not ledger.pages_for(ledger_name):
                        _record_portrait_reference(ledger, output_dir, ledger_name, path)
                        ledger.characters[ledger_name].reviewed_version = ledger.characters[
                            ledger_name
                        ].reference.version
                    else:
                        _record_portrait_reference(ledger, output_dir, ledger_name, path)
                    _report("portrait", _pct())

            policy_rejection: Exception | None = None
            operational_error: Exception | None = None
            for _name, result in zip(assigned_names, portrait_results, strict=True):
                if isinstance(result, Exception):
                    if is_content_policy_rejection(result):
                        policy_rejection = result
                    elif operational_error is None:
                        operational_error = result
                    continue

            if operational_error is not None:
                state.save(state_path)
                raise operational_error
            if policy_rejection is not None:
                logger.warning(
                    "chunk %s skipped: content filter rejected portrait (%s)", ci, policy_rejection
                )
                if key not in state.skipped_chunks:
                    state.skipped_chunks.append(key)
                state.save(state_path)
                _report("skip", _pct())
                continue
            state.save(state_path)
            _report("portrait", _pct())

            if mode in ("finished_page", "panel_compose"):
                if pageset is not None and state.visual_bible is not None:
                    pageset = rewrite_pageset_from_bible(pageset, state.visual_bible)
                beats_request = build_beats_request(
                    chunk, elements, harness=run_harness, model=snapshot.chat
                )
                review.record("beats", ci, beats_request)
                beats_key_request = build_beats_request(
                    chunk, StoryElements(), harness=run_harness, model=snapshot.chat
                )
                beats_key = beats_action_key(
                    chunk=chunk,
                    extract_key=extract_key,
                    env=snapshot.chat,
                    stage_src=_BEATS_STAGE_SRC,
                    request_digest=beats_key_request.digest(),
                )
                cached_beats = state.beat_cache.get(key)
                if cached_beats is None:
                    restored_beats = _restore_stage_body(output_dir, beats_key, "beats", KeyBeatSet)
                    # An empty set on disk is evidence that one extraction
                    # answered with nothing, not that this chunk has no beats.
                    # Older runs recorded it as a stage body, so restoring it
                    # would make that answer permanent for the project. Leaving
                    # it out re-extracts, which is what the stage would do on a
                    # miss.
                    if cacheable_beats(restored_beats) is not None:
                        restored_beats.action_key = beats_key
                        state.beat_cache[key] = restored_beats
                        cached_beats = restored_beats
                if cached_beats is not None:
                    if cached_beats.action_key and cached_beats.action_key != beats_key:
                        state.beat_cache.pop(key, None)
                        pageset = None
                    else:
                        _stamp_action_key(state, state_path, cached_beats, beats_key)
                # The recent layout strings and the bible body are accumulated
                # context: they must not cascade a key through the rest of the
                # book. The key request pins them out; the sent request keeps them.
                plan_key_request = build_page_plan_request(
                    chunk,
                    StoryElements(),
                    recent_layouts=[],
                    visual_bible=None,
                    key_beats=state.beat_cache.get(key),
                    panel_budget=density_plan.panels_per_chunk,
                    enforce_budget=clips_plan(density_plan.tier),
                    tier=density_plan.tier,
                    genre=run_genre,
                    harness=run_harness,
                    model=snapshot.chat,
                    lettering=lettering,
                )
                plan_key = _page_plan_key(
                    chunk,
                    state.beat_cache.get(key),
                    snapshot.chat,
                    beats_key,
                    request_digest=plan_key_request.digest(),
                )
                if pageset is not None:
                    if pageset.action_key and pageset.action_key != plan_key:
                        pageset = None
                    else:
                        _stamp_action_key(state, state_path, pageset, plan_key)
                if pageset is None and cacheable_beats(state.beat_cache.get(key)) is not None:
                    restored_plan = _restore_stage_body(
                        output_dir, plan_key, "page_plan", ComicPagePlanSet
                    )
                    if restored_plan is not None:
                        restored_plan.action_key = plan_key
                        state.page_cache[key] = restored_plan
                        pageset = restored_plan
                if pageset is None:
                    state.stage = "page_plan"
                    try:
                        with perf.measure("page_plan"):
                            beats = state.beat_cache.get(key)
                            if beats is None:
                                _charge("beats", f"c{ci:04d}")
                                try:
                                    beats = await extract_key_beats(
                                        chunk,
                                        elements,
                                        chat=chat,
                                        request=beats_request,
                                    )
                                    beats.action_key = beats_key
                                    # An empty set is not this chunk's beats.
                                    # Caching it would make one bad answer the
                                    # chunk's permanent truth: reused for the rest
                                    # of the run and restored by every later run.
                                    # Keeping it out of the cache leaves the stage
                                    # retryable, which is what it was before.
                                    if cacheable_beats(beats) is None:
                                        logger.warning(
                                            "chunk %s key-beat extract returned no beats; "
                                            "not caching, so the stage can be retried",
                                            ci,
                                        )
                                    else:
                                        state.beat_cache[key] = beats
                                        sync_adaptation_plans(state, chunks)
                                        _record_stage_body(
                                            output_dir,
                                            "beats",
                                            beats_key,
                                            beats,
                                            stage_src=_BEATS_STAGE_SRC,
                                            env=snapshot.chat,
                                            inputs=[extract_key],
                                        )
                                except Exception as beat_exc:  # noqa: BLE001
                                    logger.warning(
                                        "chunk %s key-beat extract failed (%s); continuing",
                                        ci,
                                        beat_exc,
                                    )
                                    beats = None
                            _charge("page_plan", f"c{ci:04d}")
                            craft_notes = ""
                            if lesson_store is not None:
                                query = chunk
                                if beats is not None and beats.beats:
                                    query += "\n" + "\n".join(
                                        beat.summary for beat in beats.beats if beat.summary
                                    )
                                craft_notes = format_craft_notes(
                                    lesson_store.retrieve(
                                        genre=run_genre,
                                        query=query,
                                        applies_to="page_plan",
                                    )
                                )
                            plan_request = build_page_plan_request(
                                chunk,
                                planned_elements,
                                recent_layouts=_recent_layout_intents(state),
                                visual_bible=state.visual_bible,
                                key_beats=beats,
                                panel_budget=density_plan.panels_per_chunk,
                                enforce_budget=clips_plan(density_plan.tier),
                                tier=density_plan.tier,
                                genre=run_genre,
                                craft_notes=craft_notes,
                                harness=run_harness,
                                model=snapshot.chat,
                                lettering=lettering,
                            )
                            review.record("page_plan", ci, plan_request)
                            pageset = await plan_comic_pages(
                                chunk,
                                planned_elements,
                                chat=chat,
                                recent_layouts=_recent_layout_intents(state),
                                visual_bible=state.visual_bible,
                                key_beats=beats,
                                panel_budget=density_plan.panels_per_chunk,
                                enforce_budget=clips_plan(density_plan.tier),
                                tier=density_plan.tier,
                                request=plan_request,
                            )
                            if beats is not None:
                                missing = uncovered_must_draw_beats(beats, pageset)
                                if missing:
                                    logger.warning(
                                        "chunk %s uncovered must_draw beats; "
                                        "retrying page plan once",
                                        ci,
                                    )
                                    _charge("page_plan", f"c{ci:04d}")
                                    pageset = await plan_comic_pages(
                                        chunk,
                                        planned_elements,
                                        chat=chat,
                                        recent_layouts=_recent_layout_intents(state),
                                        visual_bible=state.visual_bible,
                                        key_beats=beats,
                                        extra_user_note=beat_coverage_retry_note(missing),
                                        panel_budget=density_plan.panels_per_chunk,
                                        enforce_budget=clips_plan(density_plan.tier),
                                        tier=density_plan.tier,
                                    )
                    except Exception as exc:  # noqa: BLE001 — content rejections must not abort the run
                        if is_content_policy_rejection(exc):
                            logger.warning(
                                "chunk %s skipped: content filter rejected page plan (%s)", ci, exc
                            )
                            if key not in state.skipped_chunks:
                                state.skipped_chunks.append(key)
                            state.save(state_path)
                            _report("skip", _pct())
                            continue
                        raise
                    if state.visual_bible is not None:
                        pageset = rewrite_pageset_from_bible(pageset, state.visual_bible)
                    stored_plan_key_request = build_page_plan_request(
                        chunk,
                        StoryElements(),
                        recent_layouts=[],
                        visual_bible=None,
                        key_beats=state.beat_cache.get(key),
                        panel_budget=density_plan.panels_per_chunk,
                        enforce_budget=clips_plan(density_plan.tier),
                        tier=density_plan.tier,
                        genre=run_genre,
                        harness=run_harness,
                        model=snapshot.chat,
                        lettering=lettering,
                    )
                    pageset.action_key = _page_plan_key(
                        chunk,
                        state.beat_cache.get(key),
                        snapshot.chat,
                        beats_key,
                        request_digest=stored_plan_key_request.digest(),
                    )
                    _drop_pages_outside_plan(
                        state,
                        chunk_index=ci,
                        page_count=len(pageset.pages),
                        pages_dir=pages_dir,
                    )
                    if cacheable_beats(state.beat_cache.get(key)) is None:
                        ephemeral_page_plans.add(key)
                        state.page_cache.pop(key, None)
                        state.save(state_path)
                        state.page_cache[key] = pageset
                    else:
                        ephemeral_page_plans.discard(key)
                        state.page_cache[key] = pageset
                        _record_stage_body(
                            output_dir,
                            "page_plan",
                            pageset.action_key,
                            pageset,
                            stage_src=_PAGE_PLAN_STAGE_SRC,
                            env=snapshot.chat,
                            inputs=[beats_key],
                        )
                        state.save(state_path)
                    _report("page_plan", _pct())
                if pageset is not None:
                    review.record_plan("page_plan", ci, pageset.model_dump(mode="json"))

                cached_beats = state.beat_cache.get(key)
                if pageset is not None and cached_beats is not None and cached_beats.beats:
                    stamp_page_panel_beats(pageset, cached_beats)

                # Model-structured output sometimes reuses page_id across chunks.
                # State keys are the raw page_id, so remint duplicates rather than
                # silently overwriting an earlier page's generated record.
                seen_page_ids: set[str] = set()
                for plan in pageset.pages:
                    if plan.page_id in seen_page_ids:
                        original = plan.page_id
                        n = 2
                        while f"{original}__{n}" in seen_page_ids:
                            n += 1
                        plan.page_id = f"{original}__{n}"
                        logger.warning(
                            "duplicate page_id %r in page plan chunk %s; remapped to %r",
                            original,
                            ci,
                            plan.page_id,
                        )
                    seen_page_ids.add(plan.page_id)

                if phase == "plan":
                    continue

                state.stage = "pages"
                check_cancel(cancel_check)

                async def _render_page_panels_node(
                    plan: ComicPagePlan,
                    *,
                    page_index: int,
                    state_key: str,
                    _state: ProjectState = state,
                    _chunk_index: int = ci,
                    _style: str = effective_style,
                ) -> None:
                    """panel_compose: each panel is its own image; compose locally."""
                    page_is_stale = state_key in _state.stale_pages
                    if page_is_stale:
                        for panel_index in range(len(plan.panels)):
                            p_key = _page_panel_state_key(_chunk_index, page_index, panel_index)
                            if p_key in _state.panels_done:
                                _state.panels_done.remove(p_key)
                    if not gate.allow(state_key, _chunk_index, total_chunks=total_chunks):
                        return
                    negative_prompt = render_finished_page_negative_prompt()
                    panel_images: list[Image.Image] = []
                    # The size the provider actually accepted for this page.
                    # A square fallback must be recorded, not the configured
                    # string, or the next key claims a canvas that never ran.
                    page_resolved_size = panel_size()
                    ledger_refs = _ledger_reference_paths(_state, ledger)
                    for panel_index, spec in enumerate(plan.panels):
                        p_key = _page_panel_state_key(_chunk_index, page_index, panel_index)
                        if p_key in _state.skipped:
                            continue
                        refs = _page_panel_reference_paths(
                            spec, _state.characters, _state.visual_bible, ledger_refs, output_dir
                        )
                        prompt = render_page_panel_prompt(
                            plan,
                            spec,
                            characters_by_name=_state.characters,
                            settings_by_name=_state.settings,
                            style_guide=_style,
                            visual_bible=_state.visual_bible,
                            reference_images=refs,
                        )
                        active_size = panel_size_for_shape(spec.shape_hint, default=panel_size())
                        if active_size == _state.rejected_panel_size:
                            # The provider already refused this canvas; a later
                            # panel must not spend another rejected call on it.
                            active_size = _FALLBACK_PAGE_SIZE
                        render_env = h_env(text=prompt, resolved_size=active_size, scope="render")
                        ref_hash_inputs = _reference_hash_inputs(refs)
                        render_key = render_page_action_key(
                            plan_json=_art_panel_json(spec),
                            prompt=prompt,
                            resolved_size=active_size,
                            page_key=p_key,
                            ref_policy="panel_page",
                            env=render_env,
                            stage_src=_RENDER_PAGE_PANEL_STAGE_SRC,
                            negative_prompt=negative_prompt,
                            reference_image_hashes=ref_hash_inputs,
                        )
                        _sync_page_panel_key(_state, p_key, render_key)
                        if not _panel_needs_generation(_state, p_key):
                            gen = _state.generated.panels.get(p_key)
                            if gen is not None and Path(gen.local).is_file():
                                panel_images.append(Image.open(gen.local))
                                continue
                        recorded = read_manifest_entry(
                            output_dir, render_key, stage="render.page_panel"
                        )
                        if recorded is not None and recorded.outcome != "ok":
                            continue
                        if p_key not in _state.stale_panels:
                            cached = stored_output(
                                output_dir, render_key, stage="render.page_panel"
                            )
                            if cached is not None:
                                local = _page_panel_asset_path(output_dir, p_key)
                                local.write_bytes(cached)
                                panel_images.append(Image.open(local))
                                _mark_panel_done(_state, p_key)
                                continue
                        check_cancel(cancel_check)
                        stricter_attempted = False
                        size_fallback_attempted = False
                        skip_charge = False
                        while True:
                            if not skip_charge:
                                _charge("render", p_key)
                            skip_charge = False
                            image_intent(
                                output_dir,
                                stage="render",
                                key=p_key,
                                prompt=prompt,
                                size=active_size,
                            )
                            t0 = time.monotonic()
                            try:
                                async with image_semaphore:
                                    with perf.measure("panel"):
                                        out = await image.generate_single_image(
                                            prompt,
                                            reference_image_paths=refs,
                                            size=active_size,
                                            negative_prompt=negative_prompt,
                                        )
                            except Exception as exc:  # noqa: BLE001 — preserve policy skip behavior
                                image_result(
                                    output_dir,
                                    stage="render",
                                    key=p_key,
                                    duration_ms=round((time.monotonic() - t0) * 1000),
                                    status="error",
                                )
                                image_failure(output_dir, stage="render", key=p_key, error=exc)
                                if is_content_policy_rejection(exc):
                                    logger.warning(
                                        "panel %s skipped: content filter rejected it (%s)",
                                        p_key,
                                        exc,
                                    )
                                    _state.tombstones[p_key] = Tombstone(
                                        outcome="rejected",
                                        reason="content_policy",
                                        stage="render.page_panel",
                                    )
                                    if p_key in _state.panels_done:
                                        _state.panels_done.remove(p_key)
                                    if p_key not in _state.skipped:
                                        _state.skipped.append(p_key)
                                    if state_key not in _state.skipped_pages:
                                        _state.skipped_pages.append(state_key)
                                    _state.save(state_path, caches=False)
                                    return
                                if (
                                    not size_fallback_attempted
                                    and active_size != _FALLBACK_PAGE_SIZE
                                    and is_unsupported_image_size_error(exc)
                                ):
                                    size_fallback_attempted = True
                                    logger.warning(
                                        "panel %s size %s rejected (%s); falling back to %s",
                                        p_key,
                                        active_size,
                                        exc,
                                        _FALLBACK_PAGE_SIZE,
                                    )
                                    _state.rejected_panel_size = active_size
                                    _state.save(state_path, caches=False)
                                    active_size = _FALLBACK_PAGE_SIZE
                                    page_resolved_size = _FALLBACK_PAGE_SIZE
                                    render_env = h_env(
                                        text=prompt, resolved_size=active_size, scope="render"
                                    )
                                    render_key = render_page_action_key(
                                        plan_json=_art_panel_json(spec),
                                        prompt=prompt,
                                        resolved_size=active_size,
                                        page_key=p_key,
                                        ref_policy="panel_page",
                                        env=render_env,
                                        stage_src=_RENDER_PAGE_PANEL_STAGE_SRC,
                                        negative_prompt=negative_prompt,
                                        reference_image_hashes=ref_hash_inputs,
                                    )
                                    _sync_page_panel_key(_state, p_key, render_key)
                                    # The rejected attempt was billable; the
                                    # fallback is the same logical image.
                                    skip_charge = True
                                    continue
                                if not stricter_attempted:
                                    stricter_attempted = True
                                    prompt = render_page_panel_prompt(
                                        plan,
                                        spec,
                                        characters_by_name=_state.characters,
                                        settings_by_name=_state.settings,
                                        style_guide=_style,
                                        visual_bible=_state.visual_bible,
                                        reference_images=refs,
                                        strict=True,
                                    )
                                    negative_prompt = render_finished_page_negative_prompt(
                                        strict=True
                                    )
                                    logger.warning(
                                        "panel %s image failed (%s); retrying once stricter",
                                        p_key,
                                        exc,
                                    )
                                    continue
                                raise
                            else:
                                image_result(
                                    output_dir,
                                    stage="render",
                                    key=p_key,
                                    duration_ms=round((time.monotonic() - t0) * 1000),
                                    status="ok",
                                )
                                break
                        local = _page_panel_asset_path(output_dir, p_key)
                        await asyncio.to_thread(out.save, str(local))
                        record(
                            output_dir,
                            "render.page_panel",
                            render_key,
                            [(local.name, local.read_bytes())],
                            stage_src=_RENDER_PAGE_PANEL_STAGE_SRC,
                            env=render_env,
                            inputs=render_page_inputs(
                                _art_panel_json(spec), prompt, negative_prompt, ref_hash_inputs
                            ),
                        )
                        _state.generated.panels[p_key] = GeneratedPanel(
                            local=str(local),
                            chunk_index=_chunk_index,
                            panel_index=panel_index,
                            page_index=page_index,
                            source_panel_id=spec.panel_id,
                            reference_hashes=_reference_hashes(refs),
                            render_action_key=render_key,
                        )
                        _mark_panel_done(_state, p_key)
                        _state.save(state_path, caches=False)
                        if p_key in _state.stale_panels:
                            _state.stale_panels = [k for k in _state.stale_panels if k != p_key]
                        panel_images.append(Image.open(local))
                    if len(panel_images) != len(plan.panels):
                        return
                    pages_dir.mkdir(parents=True, exist_ok=True)
                    blank_dir = pages_dir / "blank"
                    blank_dir.mkdir(parents=True, exist_ok=True)
                    blank_path = _page_asset_path(blank_dir, _chunk_index, page_index)
                    local = _page_asset_path(pages_dir, _chunk_index, page_index)
                    await asyncio.to_thread(
                        compose_page_panels,
                        plan,
                        panel_images,
                        blank_path,
                        local,
                        lettering=lettering,
                    )
                    panel_bytes: list[bytes] = []
                    for panel_index in range(len(plan.panels)):
                        panel_key = _page_panel_state_key(_chunk_index, page_index, panel_index)
                        recorded_panel = _state.generated.panels.get(panel_key)
                        if recorded_panel is not None and Path(recorded_panel.local).is_file():
                            panel_bytes.append(Path(recorded_panel.local).read_bytes())
                    compose_key = _panel_page_compose_key(
                        plan,
                        panel_bytes,
                        resolved_size=page_resolved_size,
                        lettering=lettering,
                    )
                    record_page_artifact(
                        _state,
                        state_key,
                        GeneratedPage(
                            local=str(local),
                            blank_local=str(blank_path),
                            lettering_version=LETTERING_VERSION,
                            resolved_size=page_resolved_size,
                            render_action_key=compose_key,
                            prompt_inputs=[_plan_json(plan)],
                            reference_hashes=_reference_hashes(refs),
                            reference_binding=_REFERENCE_BINDING,
                            page_id=plan.page_id,
                            unit_index=_chunk_index,
                            page_index=page_index,
                            mode="finished_lettered" if lettering else "finished",
                        ),
                    )
                    if state_key in _state.stale_pages:
                        _state.stale_pages = [k for k in _state.stale_pages if k != state_key]
                    if state_key not in _state.pages_done:
                        _state.pages_done.append(state_key)
                    if ledger.rebuild_from_state(_state):
                        ledger.save(ledger_path)
                    _state.save(state_path, caches=False)
                    _report("pages", _pct())

                async def _render_page_node(
                    page_index: int,
                    plan: ComicPagePlan,
                    *,
                    _state: ProjectState = state,
                    _chunk: str = chunk,
                    _pageset: ComicPagePlanSet = pageset,
                    _chunk_index: int = ci,
                    _style: str = effective_style,
                ) -> None:
                    plan = _plan_ready_to_letter(_state, plan)
                    page_id = plan.page_id
                    state_key = page_state_key(_chunk_index, page_index)
                    if mode == "panel_compose":
                        await _render_page_panels_node(
                            plan, page_index=page_index, state_key=state_key
                        )
                        return
                    existing = _state.generated.pages.get(state_key)
                    blank_ok = bool(
                        existing
                        and existing.blank_local
                        and _is_within(existing.blank_local, output_dir)
                        and Path(existing.blank_local).is_file()
                    )
                    # A stale page was invalidated for a *content* reason (e.g. an
                    # alias merge changed the character's identity), so its cached
                    # blank art is wrong and must be repainted. A font or lettering
                    # change reuses that blank: the letter key misses, and only the
                    # overlay is drawn again.
                    page_is_stale = state_key in _state.stale_pages
                    if (
                        blank_ok
                        and existing is not None
                        and existing.render_action_key
                        and not page_is_stale
                    ):
                        # Recompute the render key before the lettering shortcut.
                        # ``pages_done`` would otherwise keep a page whose prompt
                        # now names each reference portrait. The negative prompt
                        # is part of that key, so it is fixed before the call.
                        early_negative = render_finished_page_negative_prompt()
                        if _state.visual_bible is not None:
                            early_ledger_refs = {
                                name: entry.reference.path
                                for name, entry in ledger.characters.items()
                                if entry.reference.path and Path(entry.reference.path).is_file()
                            }
                            early_refs = collect_finished_page_refs(
                                plan,
                                _state.characters,
                                _state.visual_bible,
                                reference_paths=early_ledger_refs,
                                panel_continuity=False,
                            )
                        else:
                            early_refs = _page_portrait_refs(plan, _state.characters)
                        early_refs = [
                            ref
                            for ref in early_refs
                            if _is_within(ref, output_dir) and Path(ref).is_file()
                        ]
                        early_prompt = render_finished_page_prompt(
                            plan,
                            characters_by_name=_state.characters,
                            settings_by_name=_state.settings,
                            style_guide=_style,
                            visual_bible=_state.visual_bible,
                            reference_images=early_refs,
                        )
                        early_inputs = render_page_inputs(
                            _art_plan_json(plan),
                            early_prompt,
                            early_negative,
                            _reference_hash_inputs(early_refs),
                        )
                        # An unlabeled page was painted before each reference
                        # image was bound to one character. A recorded binding
                        # only repaints when the art plan or the prompt changed,
                        # so a font change still reuses the blank.
                        identity_changed = existing.reference_binding != _REFERENCE_BINDING or (
                            bool(existing.prompt_inputs) and existing.prompt_inputs != early_inputs
                        )
                        if identity_changed:
                            if state_key not in _state.stale_pages:
                                _state.stale_pages.append(state_key)
                            page_is_stale = True
                    if blank_ok and existing is not None and not page_is_stale:
                        local = _page_asset_path(pages_dir, _chunk_index, page_index)
                        # Multimodal placement: look at the finished (blank)
                        # page and let the vision model choose lettering
                        # positions. Cached by image+texts+model+prompt, so a
                        # resume does not spend another model call. Any failure
                        # yields None -> deterministic fallback in the overlay.
                        placement_boxes: list[tuple[int, int, int, int]] | None = None
                        if lettering and os.environ.get("INKSTONE_VISION_PLACEMENT", "1") != "0":
                            try:
                                with Image.open(existing.blank_local) as _blank_img:
                                    placement_boxes = await vision_placement_boxes(
                                        _blank_img.convert("RGB"),
                                        plan,
                                        _chunk,
                                        output_dir / "vision_placement",
                                    )
                            except Exception:  # noqa: BLE001 — fall back, never block lettering
                                placement_boxes = None
                        placement_stage_src = _placement_stage_src(
                            placement_boxes, lettering=lettering
                        )
                        status = _letter_resume_status(
                            Path(existing.blank_local),
                            local,
                            plan,
                            _chunk,
                            output_dir,
                            resolved_size=existing.resolved_size or None,
                            stage_src=placement_stage_src,
                        )
                        if status == "tombstone":
                            return
                        if status != "current" or existing.lettering_version != LETTERING_VERSION:
                            pages_dir.mkdir(parents=True, exist_ok=True)
                            await asyncio.to_thread(
                                partial(
                                    _letter_page_from_blank,
                                    Path(existing.blank_local),
                                    local,
                                    plan,
                                    source_text=_chunk,
                                    output_dir=output_dir,
                                    resolved_size=existing.resolved_size or None,
                                    placement_boxes=placement_boxes,
                                    lettering=lettering,
                                )
                            )
                            existing.local = str(local)
                            existing.mode = "finished_lettered" if lettering else "finished"
                            existing.lettering_version = LETTERING_VERSION
                            record_page_artifact(_state, state_key, existing)
                            # Projection-only: no heavy cache changed since the
                            # last full save, so this stays off cache.json.
                            _state.save(state_path, caches=False)
                            _report("pages", _pct())
                        return
                    if not _page_needs_generation(_state, state_key):
                        return
                    check_cancel(cancel_check)
                    # A finished page is its own composition. Conditioning it on
                    # the previous page's full image copies that page's cast,
                    # poses, and setting forward — an extra figure invented on one
                    # page then appears on every page after it. Identity stays
                    # with the character portraits. The panel_compose path still
                    # honors INKSTONE_PANEL_CONTINUITY; this call site does not.
                    negative_prompt = render_finished_page_negative_prompt()
                    if _state.visual_bible is not None:
                        ledger_refs = {
                            name: entry.reference.path
                            for name, entry in ledger.characters.items()
                            if entry.reference.path and Path(entry.reference.path).is_file()
                        }
                        refs = collect_finished_page_refs(
                            plan,
                            _state.characters,
                            _state.visual_bible,
                            reference_paths=ledger_refs,
                            panel_continuity=False,
                        )
                    else:
                        refs = _page_portrait_refs(plan, _state.characters)
                    refs = [
                        ref for ref in refs if _is_within(ref, output_dir) and Path(ref).is_file()
                    ]
                    prompt = render_finished_page_prompt(
                        plan,
                        characters_by_name=_state.characters,
                        settings_by_name=_state.settings,
                        style_guide=_style,
                        visual_bible=_state.visual_bible,
                        reference_images=refs,
                    )
                    ref_policy = finished_page_ref_policy(panel_continuity=False)
                    active_size = page_size
                    if page_size != _FALLBACK_PAGE_SIZE and _state.rejected_page_size == page_size:
                        active_size = _FALLBACK_PAGE_SIZE
                    render_env = h_env(text=prompt, resolved_size=active_size, scope="render")
                    ref_hash_inputs = _reference_hash_inputs(refs)
                    render_key = render_page_action_key(
                        plan_json=_plan_json(plan),
                        prompt=prompt,
                        resolved_size=active_size,
                        page_key=state_key,
                        ref_policy=ref_policy,
                        env=render_env,
                        stage_src=_RENDER_PAGE_STAGE_SRC,
                        negative_prompt=negative_prompt,
                        reference_image_hashes=ref_hash_inputs,
                    )
                    recorded_render = read_manifest_entry(
                        output_dir, render_key, stage="render.page"
                    )
                    if recorded_render is not None and recorded_render.outcome != "ok":
                        return
                    if state_key not in _state.stale_pages:
                        cached_blank = stored_output(output_dir, render_key, stage="render.page")
                        if cached_blank is not None:
                            pages_dir.mkdir(parents=True, exist_ok=True)
                            blank_dir = pages_dir / "blank"
                            blank_dir.mkdir(parents=True, exist_ok=True)
                            blank_path = _page_asset_path(blank_dir, _chunk_index, page_index)
                            blank_path.write_bytes(cached_blank)
                            local = _page_asset_path(pages_dir, _chunk_index, page_index)
                            if (
                                _letter_resume_status(
                                    blank_path,
                                    local,
                                    plan,
                                    _chunk,
                                    output_dir,
                                    resolved_size=active_size,
                                    stage_src=_placement_stage_src(None, lettering=lettering),
                                )
                                == "tombstone"
                            ):
                                return
                            await asyncio.to_thread(
                                partial(
                                    _letter_page_from_blank,
                                    blank_path,
                                    local,
                                    plan,
                                    source_text=_chunk,
                                    output_dir=output_dir,
                                    resolved_size=active_size,
                                    lettering=lettering,
                                )
                            )
                            record_page_artifact(
                                _state,
                                state_key,
                                GeneratedPage(
                                    local=str(local),
                                    blank_local=str(blank_path),
                                    lettering_version=LETTERING_VERSION,
                                    resolved_size=active_size,
                                    render_action_key=render_key,
                                    prompt_inputs=render_page_inputs(
                                        _art_plan_json(plan),
                                        prompt,
                                        negative_prompt,
                                        ref_hash_inputs,
                                    ),
                                    reference_hashes=_reference_hashes(refs),
                                    reference_binding=_REFERENCE_BINDING,
                                    page_id=page_id,
                                    unit_index=_chunk_index,
                                    page_index=page_index,
                                    mode="finished_lettered" if lettering else "finished",
                                ),
                            )
                            _state.save(state_path, caches=False)
                            _report("pages", _pct())
                            return
                    # Hold past the sample without raising, so a later chunk can
                    # still take the reserved seat. The pause is raised once,
                    # after the sample has been exported.
                    if not gate.allow(state_key, _chunk_index, total_chunks=total_chunks):
                        return
                    stricter_attempted = False
                    size_fallback_attempted = False
                    skip_charge = False
                    while True:
                        if not skip_charge:
                            _charge("render", state_key)
                        skip_charge = False
                        image_intent(
                            output_dir,
                            stage="render",
                            key=state_key,
                            prompt=prompt,
                            size=active_size,
                        )
                        t0 = time.monotonic()
                        try:
                            async with image_semaphore:
                                with perf.measure("page"):
                                    out = await image.generate_single_image(
                                        prompt,
                                        reference_image_paths=refs,
                                        size=active_size,
                                        negative_prompt=negative_prompt,
                                    )
                        except Exception as exc:  # noqa: BLE001 — preserve policy skip behavior
                            image_result(
                                output_dir,
                                stage="render",
                                key=state_key,
                                duration_ms=round((time.monotonic() - t0) * 1000),
                                status="error",
                            )
                            image_failure(output_dir, stage="render", key=state_key, error=exc)
                            if is_content_policy_rejection(exc):
                                logger.warning(
                                    "page %s skipped: content filter rejected it (%s)", page_id, exc
                                )
                                if state_key not in _state.skipped_pages:
                                    _state.skipped_pages.append(state_key)
                                # §6: record outcome/reason so the rejection is a hit on
                                # resume rather than an eternal retry that burns quota.
                                _state.tombstones[state_key] = Tombstone(
                                    outcome="rejected",
                                    reason="content_policy",
                                    stage="render.page",
                                )
                                if state_key in _state.stale_pages:
                                    _state.stale_pages = [
                                        k for k in _state.stale_pages if k != state_key
                                    ]
                                _state.save(state_path, caches=False)
                                out = None
                                break
                            if (
                                not size_fallback_attempted
                                and active_size != _FALLBACK_PAGE_SIZE
                                and is_unsupported_image_size_error(exc)
                            ):
                                size_fallback_attempted = True
                                logger.warning(
                                    "page %s size %s rejected (%s); falling back to %s",
                                    page_id,
                                    active_size,
                                    exc,
                                    _FALLBACK_PAGE_SIZE,
                                )
                                _state.rejected_page_size = page_size
                                _state.save(state_path, caches=False)
                                active_size = _FALLBACK_PAGE_SIZE
                                skip_charge = True
                                continue
                            if not stricter_attempted:
                                stricter_attempted = True
                                prompt = render_finished_page_prompt(
                                    plan,
                                    characters_by_name=_state.characters,
                                    settings_by_name=_state.settings,
                                    style_guide=_style,
                                    strict=True,
                                    visual_bible=_state.visual_bible,
                                    reference_images=refs,
                                )
                                negative_prompt = render_finished_page_negative_prompt(strict=True)
                                logger.warning(
                                    "page %s image failed (%s); retrying once with stricter prompt",
                                    page_id,
                                    exc,
                                )
                                continue
                            raise
                        else:
                            image_result(
                                output_dir,
                                stage="render",
                                key=state_key,
                                duration_ms=round((time.monotonic() - t0) * 1000),
                                status="ok",
                            )
                            break
                    if out is None:
                        return
                    pages_dir.mkdir(parents=True, exist_ok=True)
                    blank_dir = pages_dir / "blank"
                    blank_dir.mkdir(parents=True, exist_ok=True)
                    blank_path = _page_asset_path(blank_dir, _chunk_index, page_index)
                    await asyncio.to_thread(out.save, str(blank_path))
                    stored_render_env = h_env(
                        text=prompt, resolved_size=active_size, scope="render"
                    )
                    stored_render_inputs = render_page_inputs(
                        _art_plan_json(plan), prompt, negative_prompt, ref_hash_inputs
                    )
                    stored_render_key = render_page_action_key(
                        plan_json=_plan_json(plan),
                        prompt=prompt,
                        resolved_size=active_size,
                        page_key=state_key,
                        ref_policy=ref_policy,
                        env=stored_render_env,
                        stage_src=_RENDER_PAGE_STAGE_SRC,
                        negative_prompt=negative_prompt,
                        reference_image_hashes=ref_hash_inputs,
                    )
                    record(
                        output_dir,
                        "render.page",
                        stored_render_key,
                        [("blank.png", blank_path.read_bytes())],
                        stage_src=_RENDER_PAGE_STAGE_SRC,
                        env=stored_render_env,
                        inputs=stored_render_inputs,
                    )
                    local = _page_asset_path(pages_dir, _chunk_index, page_index)
                    if (
                        _letter_resume_status(
                            blank_path,
                            local,
                            plan,
                            _chunk,
                            output_dir,
                            resolved_size=active_size,
                            stage_src=_placement_stage_src(None, lettering=lettering),
                        )
                        == "tombstone"
                    ):
                        return
                    await asyncio.to_thread(
                        partial(
                            _letter_page_from_blank,
                            blank_path,
                            local,
                            plan,
                            source_text=_chunk,
                            output_dir=output_dir,
                            resolved_size=active_size,
                            lettering=lettering,
                        )
                    )
                    record_page_artifact(
                        _state,
                        state_key,
                        GeneratedPage(
                            local=str(local),
                            blank_local=str(blank_path),
                            lettering_version=LETTERING_VERSION,
                            resolved_size=active_size,
                            render_action_key=stored_render_key,
                            prompt_inputs=list(stored_render_inputs),
                            reference_hashes=_reference_hashes(refs),
                            reference_binding=_REFERENCE_BINDING,
                            page_id=page_id,
                            unit_index=_chunk_index,
                            page_index=page_index,
                            mode="finished_lettered" if lettering else "finished",
                        ),
                    )
                    if ledger.rebuild_from_state(_state):
                        ledger.save(ledger_path)
                    # §4: a replaced blank makes the page that consumed the old
                    # one inconsistent. A first paint into a hole does the same
                    # when that successor was already generated. Quiet below
                    # the threshold.
                    successor = next_page_in_book(
                        _state,
                        _pageset,
                        chunk_index=_chunk_index,
                        page_index=page_index,
                    )
                    if successor_breaks_continuity(
                        page_is_stale=page_is_stale,
                        successor=successor,
                        successor_generated=bool(successor and successor in _state.generated.pages),
                    ) and ledger.mark_continuity_pending(successor):
                        ledger.save(ledger_path)
                    _state.save(state_path, caches=False)
                    _report("pages", _pct())

                if _append_page_render_nodes(render_graph, state, ci, render_nodes_by_chunk):
                    render_graph.validate()
                for page_node in render_nodes_by_chunk.get(ci, ()):
                    _require_render_node(page_node)
                    assert page_node.item_index is not None
                    await _render_page_node(
                        page_node.item_index, pageset.pages[page_node.item_index]
                    )
                    completed_render_nodes.add(page_node.node_id)

                _mark_page_chunk_done_if_complete(
                    state, key, pageset, ci, output_dir, render_mode=mode
                )
                ledger.rebuild_from_state(state)
                ledger.save(ledger_path)
                state.save(state_path, caches=False)
                _report("pages", _pct())
                continue

            # storyboard (only when not cached)
            storyboard_cast = "\n".join(
                sorted(character.name for character in planned_elements.characters)
            )
            storyboard_beats = key_beats_for_chunk(state, key, chunks)
            storyboard_request = build_storyboard_request(
                chunk,
                planned_elements,
                key_beats=storyboard_beats,
                panel_budget=density_plan.panels_per_chunk,
                enforce_budget=clips_plan(density_plan.tier),
                tier=density_plan.tier,
                genre=run_genre,
                harness=run_harness,
                model=snapshot.chat,
                lettering=lettering,
            )
            review.record("storyboard", ci, storyboard_request)
            storyboard_key_request = build_storyboard_request(
                chunk,
                StoryElements(),
                key_beats=storyboard_beats,
                panel_budget=density_plan.panels_per_chunk,
                enforce_budget=clips_plan(density_plan.tier),
                tier=density_plan.tier,
                genre=run_genre,
                harness=run_harness,
                model=snapshot.chat,
                lettering=lettering,
            )
            storyboard_key = storyboard_action_key(
                chunk=chunk,
                cast=storyboard_cast,
                env=snapshot.chat,
                stage_src=_STORYBOARD_STAGE_SRC,
                request_digest=storyboard_key_request.digest(),
            )
            cached_chunk = state.chunk_cache.get(key)
            if board is None:
                restored_board = _restore_stage_body(
                    output_dir, storyboard_key, "storyboard", Storyboard
                )
                if restored_board is not None:
                    board = restored_board
                    cached_chunk = state.chunk_cache.setdefault(key, ChunkCache())
                    cached_chunk.storyboard = board
                    cached_chunk.storyboard_action_key = storyboard_key
            if board is not None and cached_chunk is not None:
                if (
                    cached_chunk.storyboard_action_key
                    and cached_chunk.storyboard_action_key != storyboard_key
                ):
                    board = None
                elif not cached_chunk.storyboard_action_key:
                    cached_chunk.storyboard_action_key = storyboard_key
                    # A stamp-only change is still a heavy-cache mutation;
                    # persist it before any render save can run projection-only.
                    state.save(state_path)
            if board is None:
                state.stage = "storyboard"
                _charge("storyboard", f"c{ci:04d}")
                try:
                    with perf.measure("storyboard"):
                        board = await plan_storyboard(
                            chunk,
                            planned_elements,
                            chat=chat,
                            panel_budget=density_plan.panels_per_chunk,
                            enforce_budget=clips_plan(density_plan.tier),
                            tier=density_plan.tier,
                            key_beats=storyboard_beats,
                            lettering=lettering,
                            request=storyboard_request,
                        )
                except Exception as exc:  # noqa: BLE001 — content rejections must not abort the run
                    if is_content_policy_rejection(exc):
                        logger.warning(
                            "chunk %s skipped: content filter rejected storyboard (%s)", ci, exc
                        )
                        if key not in state.skipped_chunks:
                            state.skipped_chunks.append(key)
                        state.save(state_path)
                        _report("skip", _pct())
                        continue
                    raise
                cached_board = state.chunk_cache.setdefault(key, ChunkCache())
                cached_board.storyboard = board
                cached_board.storyboard_action_key = storyboard_key
                _record_stage_body(
                    output_dir,
                    "storyboard",
                    storyboard_key,
                    board,
                    stage_src=_STORYBOARD_STAGE_SRC,
                    env=snapshot.chat,
                    inputs=[],
                )
                state.save(state_path)
                _report("storyboard", _pct())
            if board is not None:
                review.record_plan("storyboard", ci, board.model_dump(mode="json"))

            known_beats = key_beats_for_chunk(state, key, chunks)
            if board is not None and known_beats is not None:
                assign_panel_beat_ids(board.panels, known_beats.beats)

            script_missing, script_key = _page_script_plan(
                state.chunk_cache.get(key),
                chunk,
                snapshot.chat,
                harness=run_harness,
                output_dir=output_dir,
            )
            # page-script
            # Optional legacy PageScript metadata (NOT a quality gate). Off by default.
            if _page_script_enabled() and script_missing:
                page_script_request = build_page_script_request(
                    board,
                    planned_elements,
                    chunk,
                    harness=run_harness,
                    model=snapshot.chat,
                )
                review.record("page_script", ci, page_script_request)
                _charge("page_script", f"c{ci:04d}")
                try:
                    with perf.measure("page_script"):
                        ps = await plan_page_script(
                            board,
                            planned_elements,
                            chunk,
                            chat=chat,
                            request=page_script_request,
                        )
                except Exception as exc:  # noqa: BLE001
                    if is_content_policy_rejection(exc):
                        logger.warning(
                            "chunk %s page_script rejected by policy; recording empty script",
                            ci,
                        )
                        ps = PageScript(
                            chapter_id=board.chapter_id,
                            pages=[],
                            skipped_pages=list(range((len(board.panels) + 3) // 4)),
                        )
                    else:
                        raise
                _store_page_script(state.chunk_cache[key], ps, script_key)
                _record_stage_body(
                    output_dir,
                    "page_script",
                    script_key,
                    ps,
                    stage_src=_PAGE_SCRIPT_STAGE_SRC,
                    env=snapshot.chat,
                    inputs=[],
                )
                state.save(state_path)
                _report("page_script", _pct())

            # panels
            if phase == "plan":
                continue
            _report("panels", _pct())
            seen_ids: set[str] = set()
            pending: list[tuple[str, int, object]] = []
            for panel_index, panel in enumerate(board.panels):
                # Model-structured output sometimes reuses panel_id. State keys are
                # index-based, so remint a unique source id instead of aborting the run.
                if panel.panel_id in seen_ids:
                    original = panel.panel_id
                    n = 2
                    while f"{original}__{n}" in seen_ids:
                        n += 1
                    panel.panel_id = f"{original}__{n}"
                    logger.warning(
                        "duplicate panel_id %r in storyboard chunk %s; remapped to %r",
                        original,
                        ci,
                        panel.panel_id,
                    )
                seen_ids.add(panel.panel_id)
                state_key = _stored_panel_key(state, ci, panel_index)
                if panel_key_filter is not None and state_key not in panel_key_filter:
                    continue
                _sync_stored_panel_key(state, state_key, panel, effective_style, snapshot.t2i)
                if _panel_needs_generation(state, state_key):
                    pending.append((state_key, panel_index, panel))

            panel_elements = elements
            panel_style = effective_style
            panel_chunk_index = ci

            async def _render_panel(
                state_key: str,
                panel_index: int,
                panel,
                previous: str | None,
                *,
                elements_for_panel: StoryElements = panel_elements,
                style_for_panel: str = panel_style,
                chunk_index: int = panel_chunk_index,
                _state: ProjectState = state,
            ) -> GeneratedPanel:
                # Same name set for L1 prompt subjects and L2/L3 refs so a model that
                # fills only one of characters_present / reference_characters cannot
                # silently desync text conditioning from portrait conditioning.
                panel_names = _panel_reference_names(panel)
                chars = [_state.characters[n] for n in panel_names if n in _state.characters]
                prompt = engine.build_panel_prompt(
                    characters=chars,
                    setting=_resolve_setting(_state, elements_for_panel, panel.setting_ref),
                    action=panel.action,
                    style_guide=style_for_panel,
                )
                refs = engine.collect_reference_images(
                    panel=panel,
                    characters_by_name=_state.characters,
                    prev_panel_local=previous,
                )
                refs = [ref for ref in refs if _is_within(ref, output_dir) and Path(ref).is_file()]
                async with image_semaphore:
                    _charge("render", state_key)
                    image_intent(
                        output_dir, stage="render", key=state_key, prompt=prompt, size=panel.size
                    )
                    t0 = time.monotonic()
                    try:
                        with perf.measure("panel"):
                            out = await image.generate_single_image(
                                prompt, reference_image_paths=refs, size=panel.size
                            )
                    except Exception as exc:  # noqa: BLE001 — log the class, then keep the panel error
                        image_result(
                            output_dir,
                            stage="render",
                            key=state_key,
                            duration_ms=round((time.monotonic() - t0) * 1000),
                            status="error",
                        )
                        image_failure(output_dir, stage="render", key=state_key, error=exc)
                        raise
                    else:
                        image_result(
                            output_dir,
                            stage="render",
                            key=state_key,
                            duration_ms=round((time.monotonic() - t0) * 1000),
                            status="ok",
                        )
                local = _asset_path(output_dir, "panels", state_key)
                await asyncio.to_thread(out.save, str(local))

                portrait_ref = next(
                    (
                        _state.characters[n].portrait_local
                        for n in _panel_reference_names(panel)
                        if n in _state.characters and _state.characters[n].portrait_local
                    ),
                    None,
                )
                if (
                    portrait_ref
                    and _is_within(portrait_ref, output_dir)
                    and Path(portrait_ref).is_file()
                ):
                    composited = await asyncio.to_thread(engine.apply_l3, str(local), portrait_ref)
                    await asyncio.to_thread(composited.save, str(local))
                return GeneratedPanel(
                    local=str(local),
                    chunk_index=chunk_index,
                    panel_index=panel_index,
                    source_panel_id=panel.panel_id,
                    dialogue=panel.dialogue,
                    caption=panel.caption,
                    sfx=panel.sfx,
                    render_action_key=_panel_render_key(
                        panel, style_for_panel, state_key, snapshot.t2i
                    ),
                )

            state.stage = "panels"
            check_cancel(cancel_check)

            async def _render_continuity_panel_node(
                panel_index: int,
                panel,
                *,
                _state: ProjectState = state,
                _chunk_index: int = ci,
                _render=_render_panel,
            ) -> None:
                nonlocal prev_panel_local
                state_key = _stored_panel_key(_state, _chunk_index, panel_index)
                if panel_key_filter is not None and state_key not in panel_key_filter:
                    if state_key in _state.panels_done and state_key in _state.generated.panels:
                        prev_panel_local = _state.generated.panels[state_key].local
                    return
                if not _panel_needs_generation(_state, state_key):
                    if state_key in _state.panels_done and state_key in _state.generated.panels:
                        prev_panel_local = _state.generated.panels[state_key].local
                    return
                if not gate.allow(state_key, _chunk_index, total_chunks=total_chunks):
                    return
                check_cancel(cancel_check)
                try:
                    generated = await _render(state_key, panel_index, panel, prev_panel_local)
                except Exception as exc:  # noqa: BLE001 — preserve policy skip behavior
                    if not is_content_policy_rejection(exc):
                        raise
                    logger.warning(
                        "panel %s skipped: content filter rejected it (%s)", panel.panel_id, exc
                    )
                    if state_key not in _state.skipped:
                        _state.skipped.append(state_key)
                    if state_key in _state.stale_panels:
                        _state.stale_panels = [k for k in _state.stale_panels if k != state_key]
                    _state.save(state_path, caches=False)
                    return
                _state.generated.panels[state_key] = generated
                _mark_panel_done(_state, state_key)
                prev_panel_local = generated.local
                _state.save(state_path, caches=False)
                _report("panel", _pct())

            if _append_panel_render_nodes(
                render_graph,
                state,
                ci,
                render_nodes_by_chunk,
                batch_panel_keys,
                continuity=image_config.panel_continuity,
            ):
                render_graph.validate()
            if image_config.panel_continuity:
                for panel_node in render_nodes_by_chunk.get(ci, ()):
                    _require_render_node(panel_node)
                    assert panel_node.item_index is not None
                    await _render_continuity_panel_node(
                        panel_node.item_index, board.panels[panel_node.item_index]
                    )
                    completed_render_nodes.add(panel_node.node_id)
            else:
                for panel_node in render_nodes_by_chunk.get(ci, ()):
                    _require_render_node(panel_node)
                    # Membership is scheduler-only metadata: it pins the batch to
                    # the positions planned above and never enters state.json.
                    recorded_keys = batch_panel_keys.get(panel_node.node_id)
                    positional_keys = tuple(
                        _stored_panel_key(state, ci, index) for index in range(len(board.panels))
                    )
                    if recorded_keys != positional_keys:
                        raise RuntimeError(f"panel batch {panel_node.node_id} membership drifted")
                    renderable = [
                        item
                        for item in pending
                        if gate.allow(item[0], ci, total_chunks=total_chunks)
                    ]
                    tasks = (
                        _render_panel(state_key, panel_index, panel, None)
                        for state_key, panel_index, panel in renderable
                    )
                    rendered = await asyncio.gather(*tasks, return_exceptions=True)
                    operational_error = None
                    for (state_key, _panel_index, panel), result in zip(
                        renderable, rendered, strict=True
                    ):
                        if isinstance(result, Exception):
                            if not is_content_policy_rejection(result):
                                operational_error = operational_error or result
                                continue
                            logger.warning(
                                "panel %s skipped: content filter rejected it (%s)",
                                panel.panel_id,
                                result,
                            )
                            if state_key not in state.skipped:
                                state.skipped.append(state_key)
                            if state_key in state.stale_panels:
                                state.stale_panels = [
                                    k for k in state.stale_panels if k != state_key
                                ]
                            continue
                        state.generated.panels[state_key] = result
                        _mark_panel_done(state, state_key)
                        _report("panel", _pct())
                    state.save(state_path, caches=False)
                    if operational_error is not None:
                        raise operational_error
                    completed_render_nodes.add(panel_node.node_id)

            _mark_chunk_done_if_complete(state, key, board, ci)
            state.save(state_path, caches=False)
            _report("panels", _pct())

    outstanding = sorted(
        node.node_id
        for nodes in render_nodes_by_chunk.values()
        for node in nodes
        if node.node_id not in completed_render_nodes
    )
    if outstanding:
        raise RuntimeError("render work incomplete before export: " + ", ".join(outstanding))

    pdf: str | None = None
    webtoon: str | None = None
    cbz: str | None = None
    pages: list[str] = []

    if mode in ("finished_page", "panel_compose"):
        # No LayoutEngine collage for page mode: each page image was already
        # saved directly by the loop above. panel_compose composed its pages
        # locally from panel images the same way. Webtoon mode stacks those
        # finished pages into a single vertical strip.
        state.stage = "export"
        _report("export", max(0.90, _pct()))
        page_files = (
            prepare_finished_page_export(pages_dir, state, export_mode=export_mode)
            if pages_dir.exists()
            else []
        )
        if page_files:
            if output_format == "webtoon":
                node = _schedule_export("export.webtoon")
                panel_imgs = [PanelImage(Image.open(p)) for p in page_files]
                with perf.measure("layout"):
                    webtoon_paths = export_webtoon_with_manifest(panel_imgs, pages_dir, output_dir)
                webtoon = webtoon_paths[0] if webtoon_paths else None
                pages = webtoon_paths
            elif output_format == "cbz":
                node = _schedule_export("export.cbz")
                with perf.measure("export"):
                    cbz = export_cbz_with_manifest(pages_dir, output_dir, files=page_files)
                pages = [str(p) for p in page_files]
            else:
                node = _schedule_export("export.pdf")
                with perf.measure("export"):
                    pdf = export_pdf_with_manifest(pages_dir, output_dir, files=page_files)
                pages = [str(p) for p in page_files]
            completed_render_nodes.add(node.node_id)
    else:
        state.stage = "layout"
        _report("layout", max(0.90, _pct()))
        items = _ordered_generated_panels(state)
        panel_imgs = []
        panel_lettering = bool(lettering)
        for panel_id, generated in items:
            if not _is_within(generated.local, output_dir) or not Path(generated.local).exists():
                logger.warning("layout: panel %s missing or outside project; omitting", panel_id)
                continue
            panel_imgs.append(
                PanelImage(
                    Image.open(generated.local),
                    dialogue=generated.dialogue if panel_lettering else None,
                    caption=generated.caption if panel_lettering else None,
                    sfx=generated.sfx if panel_lettering else None,
                )
            )

        if panel_imgs:
            if output_format == "webtoon":
                node = _schedule_export("export.webtoon")
                with perf.measure("layout"):
                    pages = export_webtoon_with_manifest(panel_imgs, pages_dir, output_dir)
                completed_render_nodes.add(node.node_id)
                state.stage = "export"
                _report("export", 0.95)
                webtoon = pages[0] if pages else None
            else:
                layout_node = _schedule_export("export.layout")
                with perf.measure("layout"):
                    laid_out = layout_pages_with_manifest(panel_imgs, pages_dir, output_dir)
                    pages = [] if laid_out is None else laid_out
                completed_render_nodes.add(layout_node.node_id)
                state.stage = "export"
                _report("export", 0.95)
                if output_format == "cbz" and pages:
                    bind_node = _schedule_export("export.cbz", dependencies=("export.layout",))
                    with perf.measure("export"):
                        cbz = export_cbz_with_manifest(
                            pages_dir, output_dir, files=[Path(path) for path in pages]
                        )
                    completed_render_nodes.add(bind_node.node_id)
                elif pages:
                    bind_node = _schedule_export("export.pdf", dependencies=("export.layout",))
                    with perf.measure("export"):
                        pdf = export_pdf_with_manifest(
                            pages_dir, output_dir, files=[Path(path) for path in pages]
                        )
                    completed_render_nodes.add(bind_node.node_id)

    for plan_key in ephemeral_page_plans:
        state.page_cache.pop(plan_key, None)
    state.save(state_path)
    if gate.awaiting and gate.project.paused_key is not None:
        review.finish(state=state, source=source_txt, pages=pages)
        raise GatePaused(gate.project.paused_key)
    review.finish(state=state, source=source_txt, pages=pages)
    _report("done", 1.0)
    perf.log_summary()
    return ComicProject(
        project_id=project_id, state=state, pages=pages, pdf=pdf, webtoon=webtoon, cbz=cbz
    )
