"""Issue #96 — evidence quotes never reach a portrait or finished-page prompt.

``l1_from_canon`` keeps ``; source: “…”`` for the audit trail. The image model
reads Chinese, so a quote that survives into a prompt is lettered onto the art.
Per-panel prompts were fixed first; portraits and the ``finished_page`` fallback
are the remaining call sites.
"""

from __future__ import annotations

from core.comic.page_prompt import (
    render_finished_page_prompt,
    render_page_panel_prompt,
    strip_source_quotes,
)
from core.comic.visual_bible import l1_from_canon
from core.pipelines import creative_comic as cc
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    CharacterStage,
    ComicPagePlan,
    EvidenceQuote,
    PagePanelSpec,
    VisualBible,
)


def _canon() -> CharacterCanon:
    return CharacterCanon(
        canonical_name="沈知意",
        face_lock="young Chinese woman, thin face",
        stages=[CharacterStage(stage="default", outfit_lock="grey coat")],
        appearance_evidence=[
            EvidenceQuote(field="pose", quote="倚着栏杆", offset=0),
            EvidenceQuote(field="prop", quote="撑着一把伞", offset=12),
        ],
    )


def _plan() -> ComicPagePlan:
    return ComicPagePlan(
        page_id="c0000-p0000",
        purpose="waiting at the rail",
        reference_characters=["沈知意"],
        panels=[
            PagePanelSpec(
                panel_id="c0000-p0000-g0000",
                characters=["沈知意"],
                action="waits at the rail",
            )
        ],
    )


def test_l1_from_canon_still_keeps_evidence_for_the_audit():
    """The fix belongs at the prompt boundary, not in the stored identity."""
    text = l1_from_canon(_canon())
    assert "倚着栏杆" in text
    assert "source:" in text


def test_strip_source_quotes_drops_the_whole_evidence_block():
    assert strip_source_quotes("grey coat; source: “倚着栏杆”; “撑着一把伞”") == "grey coat"


def test_portrait_identity_text_has_no_evidence_quote():
    """The portrait is the i2i reference for every panel, so it is the worst
    place to leave a quote: the glyphs are copied onto panel art."""
    cleaned = cc._portrait_identity_text(l1_from_canon(_canon()))
    assert "倚着栏杆" not in cleaned
    assert "撑着一把伞" not in cleaned
    assert "grey coat" in cleaned


def test_portrait_renderer_uses_the_quote_free_helper():
    """Guard the call site, not just the helper: the renderer must send the
    stripped text. The nested function is not callable without a whole run."""
    source = open(cc.__file__, encoding="utf-8").read()
    marker = source.index("def _portrait_sent_prompt")
    body = source[marker : source.index("async def _render_portrait", marker)]
    assert "_portrait_identity_text" in body
    assert "l1_from_canon(canon, stage)" in body


def test_portrait_anchor_revision_invalidates_a_quoted_portrait():
    """An anchor ignores prompt text on purpose; the revision string is the
    only way a portrait drawn with the old quoted prompt is redrawn."""
    assert "no_source_quotes" in cc._PORTRAIT_PROMPT_REVISION
    old = cc._portrait_anchor_key("沈知意", "agnes-image")
    assert old != cc._portrait_anchor_key("沈知意", "other-model")


def test_finished_page_prompt_has_no_evidence_quote():
    bible = VisualBible(characters={"沈知意": _canon()})
    canonical = l1_from_canon(_canon())
    asset = CharacterAsset(name="沈知意", l1_prompt=canonical, portrait_prompt=canonical)
    prompt = render_finished_page_prompt(
        _plan(),
        characters_by_name={"沈知意": asset},
        settings_by_name={},
        visual_bible=bible,
    )
    assert "倚着栏杆" not in prompt
    assert "撑着一把伞" not in prompt


def test_panel_prompt_has_no_evidence_quote():
    bible = VisualBible(characters={"沈知意": _canon()})
    canonical = l1_from_canon(_canon())
    asset = CharacterAsset(name="沈知意", l1_prompt=canonical, portrait_prompt=canonical)
    plan = _plan()
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name={"沈知意": asset},
        settings_by_name={},
        style_guide="manhua",
        visual_bible=bible,
    )
    assert "倚着栏杆" not in prompt
    assert "撑着一把伞" not in prompt
