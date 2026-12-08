import asyncio
import hashlib
import json
from unittest.mock import patch

import pytest

from core.comic.identity import dismiss_character_alias, remember_merged_alias
from core.pipelines.creative_comic import (
    _render_fingerprint,
    _soft_invalidate_render,
    _structure_fingerprint,
    creative_comic,
)
from core.schemas import (
    CharacterAliasSuggestion,
    CharacterAsset,
    ChunkCache,
    ModelSnapshot,
    ProjectState,
    Tombstone,
)
from tests.test_creative_comic import FakeChat, FakeImage, _fake_export_pdf
from tests.test_finished_page_pipeline import FakeChat as FinishedChat


@pytest.fixture(autouse=True)
def _storyboard_contract(storyboard_mode):
    """The doubles here implement the storyboard contract; opt in explicitly."""


_SNAPSHOT = ModelSnapshot(chat="chat|url|m", t2i="t2i|url|m", i2i="i2i|url|m")


def test_structure_fingerprint_stable_for_same_source():
    source = "chapter one\npanel two"
    assert _structure_fingerprint(source) == _structure_fingerprint(source)


def test_structure_fingerprint_normalizes_line_endings():
    assert _structure_fingerprint("a\r\nb") == _structure_fingerprint("a\nb")


def test_structure_fingerprint_is_the_normalized_source():
    source = "第一章\r\n甲"
    payload = json.dumps(
        {"source": "第一章\n甲"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert _structure_fingerprint(source) == digest


def test_structure_fingerprint_changes_when_source_changes():
    assert _structure_fingerprint("alpha") != _structure_fingerprint("beta")


def test_style_change_same_structure_different_render():
    source = "same source text"
    struct_a = _structure_fingerprint(source)
    struct_b = _structure_fingerprint(source)
    render_a = _render_fingerprint(
        "watercolor",
        snapshot=_SNAPSHOT,
        panel_continuity=True,
        l3_enabled=False,
    )
    render_b = _render_fingerprint(
        "ink sketch",
        snapshot=_SNAPSHOT,
        panel_continuity=True,
        l3_enabled=False,
    )
    assert struct_a == struct_b
    assert render_a != render_b


def test_render_fingerprint_none_style_matches_empty_string():
    with_empty = _render_fingerprint(
        "",
        snapshot=_SNAPSHOT,
        panel_continuity=False,
        l3_enabled=False,
    )
    with_none = _render_fingerprint(
        None,
        snapshot=_SNAPSHOT,
        panel_continuity=False,
        l3_enabled=False,
    )
    assert with_empty == with_none


def test_project_state_roundtrip_dual_fingerprints(tmp_path):
    state = ProjectState(
        project_id="p1",
        source_fingerprint="legacy",
        structure_fingerprint="struct",
        render_fingerprint="render",
    )
    path = tmp_path / "state.json"
    state.save(path)
    loaded = ProjectState.load(path)
    assert loaded.structure_fingerprint == "struct"
    assert loaded.render_fingerprint == "render"
    assert loaded.source_fingerprint == "legacy"


def test_project_state_missing_dual_fields_loads():
    raw = '{"project_id":"p1","source_fingerprint":"only-old"}'
    loaded = ProjectState.model_validate_json(raw)
    assert loaded.structure_fingerprint == ""
    assert loaded.render_fingerprint == ""
    assert loaded.source_fingerprint == "only-old"


def test_soft_invalidate_render_clears_panels_keeps_chunk_cache():
    state = ProjectState(
        project_id="p1",
        panels_done=["c0000-p0000"],
        stale_panels=["c0000-p0001"],
        skipped=["c0000-p0002"],
        chunks_done=["0"],
        chunk_cache={"0": ChunkCache()},
        characters={"方鸿渐": CharacterAsset(name="方鸿渐", portrait_local="/tmp/portrait.png")},
    )
    from core.schemas import GeneratedPanel

    state.generated.panels["c0000-p0000"] = GeneratedPanel(
        local="/tmp/panel.png", source_panel_id="ch01_p01"
    )
    state.generated.portraits["方鸿渐"] = "/tmp/portrait.png"
    _soft_invalidate_render(state)
    assert state.panels_done == []
    assert state.stale_panels == []
    # Content-policy skips must survive render invalidation (style/model change).
    assert state.skipped == ["c0000-p0002"]
    assert state.generated.panels == {}
    # Portraits are identity anchors, not render output (test_portrait_anchor.py).
    assert state.generated.portraits == {"方鸿渐": "/tmp/portrait.png"}
    assert state.characters["方鸿渐"].portrait_local == "/tmp/portrait.png"
    assert state.chunks_done == ["0"]
    assert "0" in state.chunk_cache


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_style_change_reuses_chunk_cache_and_redraws_panels(tmp_path):
    src = "第一章\n方鸿渐在甲板上。\n第二章\n方鸿渐在读书。"
    chat, img = FakeChat(), FakeImage()
    asyncio.run(
        creative_comic(
            src,
            output_dir=str(tmp_path),
            chat=chat,
            image=img,
            style_guide="watercolor",
        )
    )
    assert chat.calls > 0
    assert img.calls > 0
    state = ProjectState.load(tmp_path / "state.json")
    assert state.chunk_cache
    assert state.panels_done
    cache_keys = set(state.chunk_cache)

    chat2, img2 = FakeChat(), FakeImage()
    asyncio.run(
        creative_comic(
            src,
            output_dir=str(tmp_path),
            chat=chat2,
            image=img2,
            style_guide="ink sketch",
        )
    )
    assert chat2.calls == 0
    assert img2.calls > 0
    state2 = ProjectState.load(tmp_path / "state.json")
    assert set(state2.chunk_cache) == cache_keys
    assert set(state2.panels_done) == {"c0000-p0000", "c0001-p0000"}


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_source_change_drops_chunk_cache(tmp_path):
    src_a = "第一章\n方鸿渐在甲板上。\n第二章\n方鸿渐在读书。"
    chat, img = FakeChat(), FakeImage()
    asyncio.run(creative_comic(src_a, output_dir=str(tmp_path), chat=chat, image=img))
    assert chat.calls > 0
    state = ProjectState.load(tmp_path / "state.json")
    assert state.chunk_cache

    src_b = "第一章\n方鸿渐改在图书馆读书。\n第二章\n方鸿渐在读书。"
    chat2, img2 = FakeChat(), FakeImage()
    asyncio.run(creative_comic(src_b, output_dir=str(tmp_path), chat=chat2, image=img2))
    assert chat2.calls > 0
    state2 = ProjectState.load(tmp_path / "state.json")
    assert state2.structure_fingerprint == _structure_fingerprint(src_b)


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_source_change_keeps_the_alias_review_queue(tmp_path):
    """§8 invariant 6: discarding the projection must not drop human decisions."""
    src_a = "第一章\n方鸿渐在甲板上。"
    asyncio.run(creative_comic(src_a, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    suggestion = CharacterAliasSuggestion(
        new_name="鸿渐",
        candidate="方鸿渐",
        reason="kept by a person",
        suggested=True,
    )
    state = ProjectState.load(tmp_path / "state.json")
    state.needs_review = [suggestion]
    state.tombstones["c0000-p0000"] = Tombstone(reason="content_policy", stage="render.page")
    state.save(tmp_path / "state.json")

    src_b = "第一章\n方鸿渐改在图书馆读书。"
    asyncio.run(creative_comic(src_b, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    loaded = ProjectState.load(tmp_path / "state.json")
    assert loaded.needs_review == [suggestion]
    assert loaded.tombstones == {}
    assert loaded.structure_fingerprint == _structure_fingerprint(src_b)


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_source_change_keeps_a_dismissed_alias(tmp_path):
    """A dismiss is a human decision, so a rebuilt projection must not reopen it."""
    src_a = "第一章\n方鸿渐在甲板上。"
    asyncio.run(creative_comic(src_a, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    state = ProjectState.load(tmp_path / "state.json")
    state.needs_review = [
        CharacterAliasSuggestion(new_name="鸿渐", candidate="方鸿渐", reason="x"),
    ]
    dismiss_character_alias(state, "鸿渐", "方鸿渐")
    state.save(tmp_path / "state.json")

    src_b = "第一章\n方鸿渐改在图书馆读书。"
    asyncio.run(creative_comic(src_b, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    loaded = ProjectState.load(tmp_path / "state.json")
    assert [(s.new_name, s.candidate) for s in loaded.dismissed_aliases] == [("鸿渐", "方鸿渐")]
    assert loaded.needs_review == []


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_source_change_keeps_a_merged_alias(tmp_path):
    """A merge is a human decision, so a rebuilt projection must fold the alias again."""
    src_a = "第一章\n方鸿渐在甲板上。"
    asyncio.run(creative_comic(src_a, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    state = ProjectState.load(tmp_path / "state.json")
    state.characters["鸿渐"] = state.characters["方鸿渐"].model_copy(update={"name": "鸿渐"})
    state.needs_review = [
        CharacterAliasSuggestion(new_name="鸿渐", candidate="方鸿渐", reason="x"),
    ]
    remember_merged_alias(state, "鸿渐", "方鸿渐")
    state.save(tmp_path / "state.json")

    src_b = "第一章\n方鸿渐改在图书馆读书。"
    asyncio.run(creative_comic(src_b, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    loaded = ProjectState.load(tmp_path / "state.json")
    assert [(s.new_name, s.candidate) for s in loaded.merged_aliases] == [("鸿渐", "方鸿渐")]
    assert loaded.needs_review == []


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_style_change_ignores_panel_keys_filter(tmp_path):
    src = "第一章\n方鸿渐在甲板上。\n第二章\n方鸿渐在读书。"
    asyncio.run(
        creative_comic(
            src,
            output_dir=str(tmp_path),
            chat=FakeChat(),
            image=FakeImage(),
            style_guide="watercolor",
        )
    )
    state = ProjectState.load(tmp_path / "state.json")
    assert len(state.panels_done) == 2

    chat2, img2 = FakeChat(), FakeImage()
    asyncio.run(
        creative_comic(
            src,
            output_dir=str(tmp_path),
            chat=chat2,
            image=img2,
            style_guide="ink sketch",
            panel_keys=["c0000-p0000"],
        )
    )
    state2 = ProjectState.load(tmp_path / "state.json")
    assert set(state2.panels_done) == {"c0000-p0000", "c0001-p0000"}
    # A style change soft-invalidates panels, not portraits: a drawn portrait is
    # an identity anchor keyed by who + image model, so only the two panels repaint.
    assert img2.calls == 2


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_pre_split_state_takes_the_one_time_recompute(tmp_path):
    """A stored project without split fingerprints recomputes once and keeps its
    recorded human decisions (the accepted one-time invalidation)."""
    src = "第一章\n方鸿渐在甲板上。"
    asyncio.run(creative_comic(src, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    state = ProjectState.load(tmp_path / "state.json")
    suggestion = CharacterAliasSuggestion(
        new_name="鸿渐",
        candidate="方鸿渐",
        reason="kept by a person",
        suggested=True,
    )
    state.needs_review = [suggestion]
    state.tombstones["c0000-p0000"] = Tombstone(reason="content_policy", stage="render.page")
    state.structure_fingerprint = ""
    state.render_fingerprint = ""
    state.source_fingerprint = "pre-split-combined"
    state.save(tmp_path / "state.json")

    asyncio.run(creative_comic(src, output_dir=str(tmp_path), chat=FakeChat(), image=FakeImage()))
    loaded = ProjectState.load(tmp_path / "state.json")
    assert loaded.structure_fingerprint == _structure_fingerprint(src)
    assert loaded.render_fingerprint
    assert loaded.source_fingerprint == loaded.structure_fingerprint
    # The projection was rebuilt, so a pre-split tombstone does not silence it.
    assert loaded.tombstones == {}
    # Human decisions ride through `carried`.
    assert loaded.needs_review == [suggestion]


class _StoryboardChat(FinishedChat):
    """Finished-page chat, plus a storyboard for the mode switch."""

    def __init__(self):
        super().__init__()
        self.storyboards = 0

    async def chat_function_call(self, messages, tools, tool_choice, **kw):
        name = tool_choice["function"]["name"]
        if name != "plan_storyboard":
            return await super().chat_function_call(messages, tools, tool_choice, **kw)
        self.calls += 1
        self.storyboards += 1
        return {
            "chapter_id": "ch01",
            "panels": [
                {
                    "panel_id": "ch01_p01",
                    "characters_present": ["福贵"],
                    "setting_ref": "村口",
                    "action": "walks through the village entrance",
                    "reference_characters": ["福贵"],
                    "size": "1024x1024",
                }
            ],
        }


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_panel_compose_does_not_reuse_a_finished_page_completion(tmp_path, monkeypatch):
    """§5: a missing storyboard is a miss, not a hit on the finished-page cache."""
    src = "第一章\n福贵在村口。"
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    monkeypatch.setenv("INKSTONE_PAGE_SCRIPT", "0")
    asyncio.run(
        creative_comic(src, output_dir=str(tmp_path), chat=FinishedChat(), image=FakeImage())
    )
    saved = ProjectState.load(tmp_path / "state.json")
    assert saved.chunk_cache
    assert all(cached.storyboard is None for cached in saved.chunk_cache.values())

    monkeypatch.setenv("INKSTONE_RENDER_MODE", "storyboard")
    chat = _StoryboardChat()
    proj = asyncio.run(creative_comic(src, output_dir=str(tmp_path), chat=chat, image=FakeImage()))

    assert chat.storyboards == 1
    assert proj.state.chunk_cache["0"].storyboard is not None
    assert proj.state.panels_done
