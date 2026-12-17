"""A postponed or still-pending redraw must not be skipped by production."""

from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, PanelArt
from core.agent.tools import Decision, _export, _finish, _letter_pages, _render, execute
from core.api import ChatProvider, ImageOutput
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec
from tests.agent_responses import shot_response


class FakeImage:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
        buf = io.BytesIO()
        Image.new("RGB", (24, 36), (30, 30, 30)).save(buf, format="PNG")
        return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


def _state(tmp_path: Path, *, redraws: int = 0, image_calls: int = 5) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="这天清晨返回维也纳。",
        image_budget=8,
        chat_budget=40,
        max_turns=24,
        image_calls=image_calls,
        chat_calls=29,
        turns=20,
        max_redraws=2,
    )
    state.gates.require_review = False
    state.pages = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="page1",
                panels=[{"panel_id": "p1", "action": "the man at the station"}],
            )
        ],
    )
    path = tmp_path / "p1.png"
    Image.new("RGB", (100, 100), (50, 50, 50)).save(path)
    state.panels = [
        PanelArt(
            panel_id="p1",
            page_id="page1",
            path=str(path),
            consistent=False,
            redraw_requested=True,
            redraws=redraws,
        )
    ]
    return state


def test_a_second_redraw_is_allowed_after_the_other_panel_is_reviewed(tmp_path):
    state = _state(tmp_path, redraws=1)
    second_path = tmp_path / "p2.png"
    Image.new("RGB", (100, 100), (60, 60, 60)).save(second_path)
    state.pages.pages[0].panels.append(PagePanelSpec(panel_id="p2", action="other"))
    state.panels.append(
        PanelArt(
            panel_id="p2",
            page_id="page1",
            path=str(second_path),
            consistent=True,
        )
    )
    image = FakeImage()

    message = asyncio.run(_render(state, image, "p1", "fix the age", redraw=True))

    assert image.calls == 1
    assert state.panels[0].redraws == 2
    assert "unreviewed" in message


def test_lettering_export_and_finish_wait_for_a_pending_redraw(tmp_path):
    state = _state(tmp_path)
    state.export_path = str(tmp_path / "comic.pdf")

    letter = _letter_pages(state)
    export = _export(state, Decision(action="export"))
    finish = _finish(state, Decision(action="finish", summary="finished"))

    assert letter.startswith("cannot letter:")
    assert "p1" in letter
    assert export.startswith("export refused:")
    assert finish.startswith("cannot finish:")


def test_a_redrawn_panel_must_be_reviewed_before_the_next_image_or_export(tmp_path):
    state = _state(tmp_path, redraws=1)
    state.panels[0].consistent = None
    state.panels[0].redraw_requested = False
    state.pages.pages[0].panels.append(PagePanelSpec(panel_id="p2", action="other"))
    state.export_path = str(tmp_path / "comic.pdf")

    draw = asyncio.run(_render(state, FakeImage(), "p2", "", redraw=False))
    letter = _letter_pages(state)
    export = _export(state, Decision(action="export"))

    assert "review p1 after its redraw" in draw
    assert letter.startswith("cannot letter:")
    assert export.startswith("export refused:")


def test_finish_allows_a_pending_redraw_only_when_images_are_exhausted(tmp_path):
    state = _state(tmp_path, image_calls=8)
    state.export_path = str(tmp_path / "comic.pdf")

    summary = _finish(
        state,
        Decision(action="finish", summary="4/4 panels reviewed and accepted."),
    )

    assert state.status == "completed"
    assert "pending redraw: p1" in summary
    assert "accepted" not in summary.lower()


def test_finish_allows_a_pending_redraw_when_max_redraws_is_used(tmp_path):
    state = _state(tmp_path, redraws=2)
    state.export_path = str(tmp_path / "comic.pdf")

    summary = _finish(
        state,
        Decision(action="finish", summary="4/4 panels reviewed and accepted."),
    )

    assert state.status == "completed"
    assert "pending redraw: p1" in summary
    assert "accepted" not in summary.lower()


class _ReviewChat(ChatProvider):
    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        tool = tool_choice["function"]["name"]
        if tool == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key, first=1, last=1, timeline="present", binding={"subjects": []}
                    )
                    for key in ("p1", "p2")
                ]
            }
        if tool == "stage_shots":
            return {"shots": [{"panel_id": key, "people": []} for key in ("p1", "p2")]}
        if tool == "inspect_panel":
            return shot_response(tool, "")
        if "Panel: p1\n" in messages[1]["content"][0]["text"]:
            return {"consistent": False, "visible_action": "", "action_consistent": False}
        return {
            "consistent": True,
            "redraw": False,
            "issues": [],
            "note": "kept",
            "visible_action": "other",
        }


def test_execute_reviews_postponing_panels_then_redraws_in_the_same_turn(tmp_path):
    state = _state(tmp_path, redraws=1)
    second_path = tmp_path / "p2.png"
    Image.new("RGB", (100, 100), (60, 60, 60)).save(second_path)
    state.pages.pages[0].panels.append(PagePanelSpec(panel_id="p2", action="other"))
    state.panels.append(
        PanelArt(panel_id="p2", page_id="page1", path=str(second_path), consistent=None)
    )
    image = FakeImage()

    observation = asyncio.run(
        execute(
            state,
            Decision(action="redraw_panel", panel_id="p1", note="fix the age"),
            _ReviewChat(),
            image,
        )
    )

    assert state.panel("p2").consistent is True
    assert state.panels[0].redraws == 2
    assert image.calls == 1
    assert "reviewed postponed panels first" in observation


def test_the_stop_summary_names_a_pending_redraw(tmp_path):
    from core.agent.trace import summarize

    state = _state(tmp_path)

    assert "pending redraw: p1" in summarize(state)
