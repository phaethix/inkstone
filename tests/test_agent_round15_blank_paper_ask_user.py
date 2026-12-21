"""Unified blank-paper mode and post-redraw ask_user pauses."""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict, has_unplanned_text
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

TAVI = "Tavi"
NIA = "Nia"
OREN = "Oren"
HEADING = "The card's top page fills the frame: the scrawled heading in uneven handwriting."
HELD = "The page held by the woman shows a visible letter."
SOURCE = "She opened the card and saw the scrawled heading."
PRINT = "The sign with the top line visible."


def _state(tmp_path, source: str) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=20,
        image_budget=8,
        max_redraws=2,
        characters=[CharacterAsset(name=TAVI)],
        bible={
            TAVI: BibleCharacter(
                name=TAVI,
                gender="female",
                face_lock="a narrow face",
                hair_lock="short dark hair",
                outfit_lock="a navy jacket over a white shirt",
            )
        },
    )


def _grounded(state: AgentState, *, action: str, source: str, panel_id: str = "desk"):
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot="extreme_close",
        role="detail",
        characters=[TAVI],
        setting_ref="a quiet desk",
        source_beat=source,
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting="a quiet desk",
        timeline="present",
        blank_paper=False,
        people={
            TAVI: PanelPerson(
                timeline="present",
                label=TAVI,
                gender="female",
                stage="adult",
                face="a narrow face",
                hair="short dark hair",
                outfit="a navy jacket over a white shirt",
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return panel


class _ReviewChat:
    def __init__(self):
        self.review_input = ""
        self.inspect_shot = {}

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            self.review_input = messages[1]["content"][0]["text"]
            return dict(
                consistent=True,
                visible_people=[],
                visible_action="a blank sheet",
                age_consistent=True,
                stage_consistent=True,
                action_consistent=True,
                readable_text=[],
            )
        self.inspect_shot = json_shot(messages)
        return dict(
            cast_supported=True,
            people_match=True,
            action_matches=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        )


def json_shot(messages):
    import json

    return json.loads(messages[1]["content"][0]["text"])["shot"]


def test_prompt_and_review_share_blank_paper_mode_for_handwritten_page(tmp_path):
    state = _state(tmp_path, SOURCE)
    panel = _grounded(state, action=HEADING, source=SOURCE)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert tools._PRINT_RULE in tools.panel_prompt(state, panel)
    assert "scrawled heading" not in prompt
    assert "uneven handwriting" not in prompt
    path = tmp_path / "desk.png"
    Image.new("RGB", (16, 20), "white").save(path)
    art = PanelArt(panel_id="desk", page_id="leaf", path=str(path))
    state.panels = [art]
    chat = _ReviewChat()
    asyncio.run(tools._compare_art(state, chat, panel, art, "data:image/png;base64,xx"))
    review = chat.review_input.casefold()
    assert "scrawled heading" not in review
    assert "uneven handwriting" not in review
    assert "blank" in review and "unmarked" in review
    assert "missing handwriting" in review or "not to reject" in review or "do not reject" in review
    assert chat.inspect_shot.get("blank_paper") is True
    inspected = (chat.inspect_shot.get("action") or "").casefold()
    assert "scrawled heading" not in inspected
    assert "uneven handwriting" not in inspected


def test_held_page_review_does_not_demand_visible_written_text(tmp_path):
    state = _state(tmp_path, "Nia holds the page.")
    panel = _grounded(state, action=HELD, source="Nia holds the page.", panel_id="held")
    prompt = tools.panel_prompt(state, panel)
    assert tools._PRINT_RULE in prompt
    assert "visible letter" not in prompt.casefold()
    path = tmp_path / "held.png"
    Image.new("RGB", (16, 20), "white").save(path)
    art = PanelArt(panel_id="held", page_id="leaf", path=str(path))
    state.panels = [art]
    chat = _ReviewChat()
    asyncio.run(tools._compare_art(state, chat, panel, art, "data:image/png;base64,xx"))
    review = chat.review_input.casefold()
    assert "visible letter" not in review
    assert chat.inspect_shot.get("blank_paper") is True


def test_print_sign_keeps_top_line_wording(tmp_path):
    state = _state(tmp_path, PRINT)
    panel = _grounded(state, action="Three spools rest beneath the launch ramp.", source=PRINT)
    panel.setting_ref = PRINT
    panel.shot_decision.setting = PRINT
    panel.shot_decision.source_beat = PRINT
    state.source_text = PRINT
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    prompt = tools.panel_prompt(state, panel)
    assert "top line visible" in prompt


def test_blank_paper_review_still_rejects_readable_text():
    assert has_unplanned_text("the page shows readable words", ["hello"], set())


def test_adult_review_still_rejects_a_child_drawing():
    adult = PanelPerson(timeline="present", label=TAVI, stage="adult", age=36)
    assert (
        appearance_conflict(adult, VisiblePerson(name=TAVI, apparent_stage="child", apparent_age=9))
        == "stage"
    )


def _exhausted_state(tmp_path) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        target_pages=2,
        status="running",
        image_budget=20,
        image_calls=9,
        chat_budget=100,
        chat_calls=40,
        max_turns=50,
        turns=30,
        max_redraws=2,
    )
    panels = [
        PagePanelSpec(panel_id="desk", action="Tavi sets a brass key on the desk."),
        PagePanelSpec(panel_id="shelf", action="Nia waits by the shelf."),
        PagePanelSpec(panel_id="gate", action="Oren stands at the gate."),
    ]
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    state.panels = [
        PanelArt(
            panel_id=panel_id,
            page_id="leaf",
            path=str(tmp_path / f"{panel_id}.png"),
            consistent=False,
            redraw_requested=True,
            redraws=2,
        )
        for panel_id in ("desk", "shelf", "gate")
    ]
    return state


def test_ask_user_pauses_after_redraws_are_exhausted(tmp_path):
    state = _exhausted_state(tmp_path)
    question = "Should I redraw the rejected panels or stop?"
    result = tools._ask_user(state, tools.Decision(action="ask_user", question=question))
    assert "ask_user refused" not in result
    assert state.status == "awaiting_user"
    assert state.pending_question == question


def test_ask_user_still_refuses_a_redraw_question_while_redraws_remain(tmp_path):
    state = _exhausted_state(tmp_path)
    state.panels[0].redraws = 0
    question = "Should I redraw the rejected panels or stop?"
    result = tools._ask_user(state, tools.Decision(action="ask_user", question=question))
    assert state.status == "running"
    assert "ask_user refused" in result


def test_premature_scope_ask_is_still_refused_before_planning(tmp_path):
    state = AgentState(out_dir=str(tmp_path), target_pages=2, status="running")
    result = tools._ask_user(
        state,
        tools.Decision(
            action="ask_user",
            question=(
                "Should I adapt only the chapters already read, or read the remaining "
                "chapters and make a full-book comic?"
            ),
        ),
    )
    assert state.status == "running"
    assert "ask_user refused" in result
