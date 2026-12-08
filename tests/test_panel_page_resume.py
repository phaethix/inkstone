"""tests/test_panel_page_resume.py — panel_compose resume helpers."""

from pathlib import Path

from PIL import Image

from core.comic.identity import page_state_key
from core.comic.page_lettering import LETTERING_VERSION
from core.pipelines.resume import (
    page_panel_state_key,
    panel_page_chunk_complete,
)
from core.schemas import (
    ComicPagePlan,
    ComicPagePlanSet,
    GeneratedPage,
    GeneratedPanel,
    PagePanelSpec,
    ProjectState,
)


def test_page_panel_state_key_distinct_from_page_key():
    assert page_panel_state_key(0, 0, 0) == "c0000-p0000-g0000"
    assert page_panel_state_key(0, 0, 0) != page_state_key(0, 0)


def _state_with(pageset, tmp_path: Path, *, panels_done: bool, pages_done: bool):
    state = ProjectState(project_id="p")
    state.page_cache["0"] = pageset
    for page_index, plan in enumerate(pageset.pages):
        page_key = page_state_key(0, page_index)
        if pages_done:
            page_path = tmp_path / f"{page_key}.png"
            Image.new("RGB", (4, 4)).save(page_path)
            state.generated.pages[page_key] = GeneratedPage(
                local=str(page_path), lettering_version=LETTERING_VERSION
            )
            state.pages_done.append(page_key)
            for panel_index in range(len(plan.panels)):
                panel_key = page_panel_state_key(0, page_index, panel_index)
                if panels_done:
                    panel_path = tmp_path / f"{panel_key}.png"
                    Image.new("RGB", (4, 4)).save(panel_path)
                    state.generated.panels[panel_key] = GeneratedPanel(
                        local=str(panel_path), chunk_index=0, panel_index=panel_index
                    )
                    state.panels_done.append(panel_key)
    return state


def test_panel_page_chunk_complete_requires_every_panel(tmp_path):
    plan = ComicPagePlan(
        page_id="p1", panels=[PagePanelSpec(panel_id="1"), PagePanelSpec(panel_id="2")]
    )
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    assert panel_page_chunk_complete(state, pageset, tmp_path, 0)
    second = page_panel_state_key(0, 0, 1)
    state.panels_done.remove(second)
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0)


def test_panel_page_chunk_complete_false_when_page_missing(tmp_path):
    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1")])
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=False, pages_done=False)
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0)


def test_panel_page_chunk_complete_false_when_page_stale(tmp_path):
    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1")])
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    assert panel_page_chunk_complete(state, pageset, tmp_path, 0)
    state.stale_pages.append(page_state_key(0, 0))
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0)


def test_panel_page_chunk_complete_false_when_panel_stale(tmp_path):
    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1")])
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    state.stale_panels.append(page_panel_state_key(0, 0, 0))
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0)


def test_panel_page_chunk_complete_false_when_the_reference_set_changed(tmp_path):
    """comic_out c0001: 少年's panels were painted with no reference (the eye
    heuristic dropped his portrait). Once his portrait is sent again, the
    stored panels are stale: their recorded reference set no longer matches
    the set this build would send, even though no recorded file changed."""
    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1", characters=["少年"])])
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    portrait = tmp_path / "boy.png"
    Image.new("RGB", (4, 4)).save(portrait)

    assert panel_page_chunk_complete(state, pageset, tmp_path, 0, panel_refs=lambda spec: [])
    assert not panel_page_chunk_complete(
        state, pageset, tmp_path, 0, panel_refs=lambda spec: [str(portrait)]
    )


def test_panel_page_chunk_complete_false_after_a_lettering_change(tmp_path):
    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1")])
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    page_key = page_state_key(0, 0)
    state.generated.pages[page_key] = state.generated.pages[page_key].model_copy(
        update={"lettering_version": "older"}
    )
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0)


def test_compose_key_changes_with_plan_lettering_and_panel_bytes(tmp_path):
    """Issue #99: a completed panel_compose chunk must miss when the plan,
    lettering mode, font, or panel art changed. The key is what resume reads."""
    from core.pipelines.resume import panel_page_compose_key

    plan = ComicPagePlan(
        page_id="p1",
        panels=[PagePanelSpec(panel_id="1"), PagePanelSpec(panel_id="2")],
    )
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    page = state.generated.pages["c0000-p0000"]
    panel_bytes = [
        Path(state.generated.panels[page_panel_state_key(0, 0, index)].local).read_bytes()
        for index in range(2)
    ]
    key = panel_page_compose_key(plan, panel_bytes, resolved_size="1024x1024", lettering=False)
    page.render_action_key = key

    assert panel_page_chunk_complete(state, pageset, tmp_path, 0, lettering=False)

    # A lettering-mode change recomposes (the font overlay appears or leaves).
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0, lettering=True)

    # A plan change (new layout or new dialogue) recomposes.
    changed = plan.model_copy(deep=True)
    changed.panels[0].dialogue = "new line"
    state.page_cache["0"] = ComicPagePlanSet(pages=[changed])
    assert not panel_page_chunk_complete(state, state.page_cache["0"], tmp_path, 0, lettering=False)


def test_prompt_change_makes_a_recorded_panel_incomplete(tmp_path):
    """The chunk shortcut must not reuse a panel painted from an older prompt."""
    plan = ComicPagePlan(
        page_id="p1",
        panels=[PagePanelSpec(panel_id="1"), PagePanelSpec(panel_id="2")],
    )
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)

    assert panel_page_chunk_complete(state, pageset, tmp_path, 0)
    assert not panel_page_chunk_complete(
        state,
        pageset,
        tmp_path,
        0,
        panel_key=lambda plan, spec: "sha256:different-prompt",
    )


def test_changed_panel_art_recomposes_the_page(tmp_path):
    from core.pipelines.resume import panel_page_compose_key

    plan = ComicPagePlan(
        page_id="p1",
        panels=[PagePanelSpec(panel_id="1"), PagePanelSpec(panel_id="2")],
    )
    pageset = ComicPagePlanSet(pages=[plan])
    state = _state_with(pageset, tmp_path, panels_done=True, pages_done=True)
    page = state.generated.pages["c0000-p0000"]
    paths = [
        Path(state.generated.panels[page_panel_state_key(0, 0, index)].local) for index in range(2)
    ]
    page.render_action_key = panel_page_compose_key(
        plan,
        [path.read_bytes() for path in paths],
        resolved_size="1024x1024",
        lettering=False,
    )
    assert panel_page_chunk_complete(state, pageset, tmp_path, 0, lettering=False)

    Image.new("RGB", (8, 8), (1, 2, 3)).save(paths[0])
    assert not panel_page_chunk_complete(state, pageset, tmp_path, 0, lettering=False)


def test_a_skipped_page_without_a_reason_is_not_complete(tmp_path):
    """Issue #97: a half-cleared retry left `skipped_pages` with no tombstone;
    the chunk shortcut then called a file-less page finished."""
    from core.schemas import Tombstone

    plan = ComicPagePlan(page_id="p1", panels=[PagePanelSpec(panel_id="1")])
    pageset = ComicPagePlanSet(pages=[plan])
    state = ProjectState(project_id="p")
    state.page_cache["0"] = pageset
    state.skipped_pages = ["c0000-p0000"]

    assert panel_page_chunk_complete(state, pageset, tmp_path, 0) is False

    state.tombstones["c0000-p0000"] = Tombstone(
        outcome="rejected", reason="content_policy", stage="render.page"
    )
    assert panel_page_chunk_complete(state, pageset, tmp_path, 0) is True
