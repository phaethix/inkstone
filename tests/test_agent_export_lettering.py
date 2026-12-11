"""Export must not finish an unlettered plan as art-only."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, ChapterRef, PanelArt
from core.agent.tools import Decision, _export, _finish
from core.schemas import ComicPagePlan, ComicPagePlanSet

SOURCE = "这天清晨返回维也纳。"
CAPTION = "这天清晨，他返回维也纳。"


def _state(tmp_path: Path, *, source: str = SOURCE, caption: str = CAPTION) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        image_budget=8,
        chat_budget=40,
        max_turns=24,
        image_calls=5,
        chat_calls=29,
        turns=20,
    )
    state.chapters = [ChapterRef(index=0, text=source, read=True, chars=len(source))]
    state.gates.require_review = False
    state.pages = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="page1",
                panels=[{"panel_id": "p1", "caption": caption}],
            )
        ],
    )
    path = tmp_path / "p1.png"
    Image.new("RGB", (100, 100), (50, 50, 50)).save(path)
    state.panels = [PanelArt(panel_id="p1", page_id="page1", path=str(path))]
    return state


def test_export_letters_the_plan_before_writing_the_pdf(tmp_path):
    state = _state(tmp_path)

    observation = _export(state, Decision(action="export"))

    assert "exported" in observation
    assert "art-only" not in observation
    assert state.export_path and Path(state.export_path).is_file()
    assert state.lettering and state.lettering[0].boxes == 1
    assert state.lettering[0].valid_spans == 1
    assert state.pages.pages[0].panels[0].caption == "这天清晨返回维也纳。"


def test_export_refuses_when_lettering_cannot_run(tmp_path):
    state = _state(tmp_path, source="", caption=CAPTION)

    observation = _export(state, Decision(action="export"))

    assert observation.startswith("export refused:")
    assert "letter_pages" in observation
    assert state.export_path == ""
    assert state.lettering == []


def test_finish_rewrites_a_false_budget_stop_summary(tmp_path):
    state = _state(tmp_path)
    _export(state, Decision(action="export"))

    summary = _finish(
        state,
        Decision(
            action="finish",
            summary="Exported 2 art-only pages ... 0 pages lettered, stopped by budget/rate limit.",
        ),
    )

    assert state.status == "completed"
    assert "budget" not in summary.lower()
    assert "rate limit" not in summary.lower()
    assert state.lettering[0].boxes == 1


def test_finish_does_not_accept_a_false_stop_without_lettering_text(tmp_path):
    state = _state(tmp_path, caption="")
    _export(state, Decision(action="export"))

    summary = _finish(
        state,
        Decision(action="finish", summary="Stopped by budget/rate limit."),
    )

    assert state.status == "completed"
    assert "stopped by budget" not in summary.lower()
