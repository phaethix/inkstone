"""A failed grounding call must not replace ready art or exhaust a plan indefinitely."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.budget import ChatBudgetExceeded, CountingChat
from core.agent.state import AgentState, PanelArt
from core.api import ToolArgumentsError, ToolCallMissing
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec


class Glacier:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.unsupported = True

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        ids = [p["panel_id"] for p in panels]
        self.calls.append((step, ids, messages[0]["content"]))
        rows = []
        for key in ids:
            if step == "locate_shots":
                at = 1 if key == "ice" else 0 if self.unsupported else 2
                row = dict(
                    first=at, last=at, timeline="present", binding={"subjects": []} if at else None
                )
            else:
                assert step == "stage_shots"
                if isinstance(self.fail, Exception):
                    raise self.fail
                if self.fail is not None:
                    return self.fail
                row = {"people": []}
            rows.append(dict(panel_id=key, **row))
        return {"shots": rows}


def mixed_plan(tmp_path):
    chat = Glacier()
    state = AgentState(out_dir=str(tmp_path), source_text="Ice fractures. A plume erupts.")
    panels = [
        PagePanelSpec(panel_id="ice", action="Ice fractures."),
        PagePanelSpec(panel_id="steam", action="A plume erupts."),
    ]
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="polar", pages=[ComicPagePlan(page_id="rift", panels=panels)]
    )
    state.panels = [
        PanelArt(
            panel_id="ice", page_id="rift", path="ice.png", consistent=True, reviewed_shot="kept"
        )
    ]
    chat.calls.clear()
    chat.unsupported = False
    return state, chat


def repair(state, chat):
    return asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))


@pytest.mark.parametrize("recover", [True, False])
def test_missing_shots_leaves_one_retry_across_resume(tmp_path, recover):
    state, chat = mixed_plan(tmp_path)
    plan, art = state.pages.model_dump(), state.panels[0].model_dump()
    chat.fail = {"people": []}
    result = repair(state, chat)
    assert "stage_shots: shots: missing" in result and "no repair was applied" in result
    assert "plan_pages" in result and "repair exhausted" not in result
    assert not state.partial_repair_used and state.pages.model_dump() == plan
    assert [step for step, _, _ in chat.calls] == [
        "locate_shots",
        "stage_shots",
        "stage_shots",
        "locate_shots",
        "stage_shots",
        "stage_shots",
    ]
    assert "top-level" in chat.calls[-1][2] and "array" in chat.calls[-1][2]
    path = tmp_path / "resume.json"
    state.save(path)
    state = AgentState.load(path)
    if recover:
        chat.fail = None
    result = repair(state, chat)
    assert state.partial_repair_used
    panels = state.pages.pages[0].panels
    assert panels[0].model_dump() == plan["pages"][0]["panels"][0]
    assert state.panels[0].model_dump() == art
    assert all(ids == ["steam"] for _, ids, _ in chat.calls)
    if recover:
        assert panels[1].shot_decision.complete
    else:
        assert [panel.panel_id for panel in panels] == ["ice"]
        assert "incomplete" not in result
        spent = state.chat_calls
        repair(state, chat)
        assert state.chat_calls == spent
        tools._keep_existing_plans(state, state.pages)
        assert repair(state, chat) == "planned panels: ice"


@pytest.mark.parametrize(
    "error",
    [
        ToolArgumentsError("bad JSON"),
        ToolCallMissing("no call"),
        json.JSONDecodeError("bad", "{", 0),
        {"panels": []},
        {"panel_id": "steam", "people": []},
    ],
)
def test_invalid_tool_payload_is_not_a_committed_repair(tmp_path, error):
    state, chat = mixed_plan(tmp_path)
    chat.fail = error
    assert "no repair was applied" in repair(state, chat)
    assert not state.partial_repair_used


@pytest.mark.parametrize("error", [ChatBudgetExceeded(), RuntimeError("last status 429")])
def test_stop_signals_escape_without_spending_a_repair(tmp_path, error):
    state, chat = mixed_plan(tmp_path)
    chat.fail = error
    with pytest.raises(type(error)) as raised:
        repair(state, chat)
    assert raised.value is error and len(chat.calls) == 2
    assert not state.partial_repair_used


@pytest.mark.parametrize("failure", [None, RuntimeError("provider HTTP 503")])
def test_normal_unresolved_or_transport_failure_still_exhausts_repair(tmp_path, failure):
    state, chat = mixed_plan(tmp_path)
    chat.unsupported = failure is None
    chat.fail = failure
    result = repair(state, chat)
    assert state.partial_repair_used
    assert [panel.panel_id for panel in state.pages.pages[0].panels] == ["ice"]
    assert "incomplete" not in result


def test_only_an_unambiguous_row_array_is_normalized(tmp_path):
    state, chat = mixed_plan(tmp_path)
    chat.fail = [{"panel_id": "steam", "people": []}]
    repair(state, chat)
    assert state.pages.pages[0].panels[1].shot_decision.complete
    assert len(chat.calls) == 2
    state, chat = mixed_plan(tmp_path)
    chat.fail = [{"panel_id": "ice", "people": []}]
    assert "unknown_or_duplicate" in repair(state, chat)
    assert not state.pages.pages[0].panels[1].shot_decision.complete
