"""ask_user may not stop the run on a budget/panel premise the state denies."""

from __future__ import annotations

import asyncio
import base64
import io

from PIL import Image

from core.agent.loop import run_comic_agent
from core.agent.state import AgentState, PanelArt
from core.agent.tools import Decision, _ask_user
from core.api import ChatProvider, ImageOutput
from core.schemas import ComicPagePlan, ComicPagePlanSet

LIVE_QUESTION = (
    "Budget is low (4 images / 20 chats / 10 turns remaining) and panel p2_b "
    "requires a redraw but already consumed its only image slot in this turn. "
    "Shall I: (a) proceed with remaining 4 panels (p4_a, p5_b) then letter/export "
    "without redrawing p2_b, or (b) stop and let you adjust scope?"
)


def _state() -> AgentState:
    state = AgentState(
        out_dir="/tmp/agent-ask-user",
        image_budget=8,
        image_calls=4,
        chat_budget=40,
        chat_calls=21,
        max_turns=24,
        turns=15,
    )
    state.pages = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="page1",
                panels=[{"panel_id": panel_id} for panel_id in ("p1_a", "p2_b", "p4_a", "p5_b")],
            )
        ],
    )
    state.panels = [
        PanelArt(panel_id="p1_a", page_id="page1", path="/tmp/p1_a.png", consistent=True),
        PanelArt(
            panel_id="p2_b",
            page_id="page1",
            path="/tmp/p2_b.png",
            consistent=False,
            redraw_requested=True,
        ),
        PanelArt(panel_id="p4_a", page_id="page1", path="/tmp/p4_a.png"),
        PanelArt(panel_id="p5_b", page_id="page1", path="/tmp/p5_b.png"),
    ]
    return state


def test_false_budget_and_undrawn_panel_claims_do_not_pause() -> None:
    state = _state()

    observation = _ask_user(state, Decision(action="ask_user", question=LIVE_QUESTION))

    assert state.status == "running"
    assert state.pending_question == ""
    assert "images 4/8" in observation
    assert "chats 19/40" in observation
    assert "turns 9/24" in observation
    assert "p4_a" in observation and "p5_b" in observation
    assert "redraw p2_b" in observation
    assert "review p4_a, p5_b" in observation


def test_an_ordinary_redraw_question_does_not_pause_while_images_remain() -> None:
    state = _state()

    observation = _ask_user(
        state,
        Decision(action="ask_user", question="Should I redraw p2_b or stop?"),
    )

    assert state.status == "running"
    assert "redraw p2_b now" in observation


def test_a_genuine_alias_question_still_pauses() -> None:
    state = _state()

    _ask_user(state, Decision(action="ask_user", question="Merge 陌生女人 and 女邻居?"))

    assert state.status == "awaiting_user"
    assert state.pending_question == "Merge 陌生女人 and 女邻居?"


def test_a_true_image_budget_stop_may_ask_the_user() -> None:
    state = _state()
    state.image_calls = state.image_budget

    _ask_user(
        state,
        Decision(action="ask_user", question="The image budget is spent; stop?"),
    )

    assert state.status == "awaiting_user"


def test_the_loop_continues_after_the_audit_refusal() -> None:
    state = _state()
    state.turns = 0
    state.max_turns = 4

    class Chat(ChatProvider):
        def __init__(self) -> None:
            self.decisions = [
                {"action": "ask_user", "question": LIVE_QUESTION},
                {"action": "ask_user", "question": "Merge 陌生女人 and 女邻居?"},
            ]

        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            return self.decisions.pop(0)

    class FakeImage:
        async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
            buf = io.BytesIO()
            Image.new("RGB", (8, 8), (0, 0, 0)).save(buf, format="PNG")
            return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode())

    result = asyncio.run(
        run_comic_agent(
            state,
            Chat(),
            FakeImage(),
            state_path=None,
        )
    )

    assert result.status == "awaiting_user"
    assert result.turns == 2
    assert any("ask_user refused" in line for line in result.observations)
