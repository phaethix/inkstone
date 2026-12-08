"""Issues #97/#98 — a redrawn page must re-enter the book.

A content-policy rejection dropped the whole page from ``panel_compose``. Retry
and ``rebuild`` cleared the panel's skip but left the page key in
``skipped_pages``, and a page that was drawn again stayed skipped, so export and
the reader both omitted a page the user had paid to redraw.
"""

from __future__ import annotations

from pathlib import Path

from core.comic.artifact_projection import record_page_artifact
from core.comic.identity import clear_tombstones, force_regen_page, force_regen_panels
from core.pipelines.resume import finished_plan_files
from core.schemas import (
    ComicPagePlan,
    ComicPagePlanSet,
    GeneratedPage,
    PagePanelSpec,
    ProjectState,
    Tombstone,
)


def _state() -> ProjectState:
    state = ProjectState(project_id="skips")
    state.skipped_pages = ["c0000-p0000"]
    state.pages_done = ["c0000-p0000"]
    state.skipped = ["c0000-p0000-g0000"]
    state.tombstones["c0000-p0000"] = Tombstone(
        outcome="rejected", reason="content_policy", stage="render.page"
    )
    state.tombstones["c0000-p0000-g0000"] = Tombstone(
        outcome="rejected", reason="content_policy", stage="render.page_panel"
    )
    return state


def test_panel_retry_releases_its_page_skip_without_repainting_the_page():
    state = _state()

    force_regen_panels(state, ["c0000-p0000-g0000"])

    assert state.skipped_pages == []
    assert "c0000-p0000" not in state.pages_done
    assert "c0000-p0000-g0000" not in state.skipped
    assert "c0000-p0000-g0000" in state.stale_panels
    # Only the panel is asked to redraw; the sibling panels are reused.
    assert "c0000-p0000" not in state.stale_pages


def test_page_retry_expands_to_every_panel_on_that_page():
    state = _state()
    state.skipped.append("c0000-p0000-g0001")

    force_regen_page(state, "c0000-p0000")

    assert state.skipped_pages == []
    assert state.skipped == []
    assert state.stale_pages == ["c0000-p0000"]
    # A stale page re-renders every panel in the render pass; the child keys
    # must not stay "done" or "skipped" in the checkpoint.
    assert state.panels_done == []
    assert state.tombstones == {}


def test_rebuild_of_a_panel_clears_the_page_skip():
    state = _state()

    released = clear_tombstones(state, ["c0000-p0000-g0000"])

    assert released == ["c0000-p0000-g0000"]
    assert state.skipped_pages == []
    assert "c0000-p0000" not in state.pages_done
    assert "c0000-p0000-g0000" not in state.skipped
    assert state.tombstones == {}


def test_recording_a_page_clears_its_skip(tmp_path: Path):
    state = _state()
    page = tmp_path / "page_c0000_p0000.png"
    page.write_bytes(b"png")

    record_page_artifact(
        state,
        "c0000-p0000",
        GeneratedPage(local=str(page), page_index=0, mode="finished"),
    )

    assert state.skipped_pages == []
    assert "c0000-p0000" in state.pages_done
    assert "c0000-p0000" not in state.tombstones


def test_a_redrawn_page_is_back_in_the_export_list(tmp_path: Path):
    """The regression: the composed file existed but the book still skipped it."""
    state = _state()
    state.page_cache["0"] = ComicPagePlanSet(
        pages=[
            ComicPagePlan(
                page_id="p1",
                panels=[PagePanelSpec(panel_id="1"), PagePanelSpec(panel_id="2")],
            )
        ]
    )
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    page = pages_dir / "page_c0000_p0000.png"
    page.write_bytes(b"png")

    assert finished_plan_files(state, pages_dir) == []

    record_page_artifact(
        state,
        "c0000-p0000",
        GeneratedPage(local=str(page), page_index=0, mode="finished"),
    )

    assert finished_plan_files(state, pages_dir) == [page]
