"""Repair a mislocated comic beat or hand an exhausted gap to the user."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec

SOURCE = "The relay hums. Sol trains at altitude. Sol clips into the zipline."


class Relay:
    def __init__(self, failure="timeline", relocation=3):
        self.failure = failure
        self.relocation = relocation
        self.locates = []
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        self.calls.append((step, [p["panel_id"] for p in panels]))
        if step == "locate_shots":
            self.locates.append((messages[0]["content"], panels))
        rows = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                at = 1 if key == "signal" else (2 if len(self.locates) == 1 else self.relocation)
                subjects = [] if key == "signal" else [{"name": "Sol"}]
                row = dict(
                    first=at,
                    last=at,
                    timeline="present" if at == 3 else "past",
                    binding={"subjects": subjects} if at else None,
                )
            elif step == "stage_shots":
                at = panel["moment_ids"][0]
                if key == "signal":
                    row = {"people": []}
                else:
                    failure = self.failure if at == 2 else ""
                    life = dict(
                        at=at,
                        timeline="present" if failure == "timeline" else panel["timeline"],
                        period="other" if failure == "period" else "depicted",
                        age=None,
                    )
                    span = "trains at altitude" if at == 2 else "clips into the zipline"
                    row = {
                        "people": [
                            dict(
                                name="Uma" if failure == "cast" else "Sol",
                                seen=at,
                                life=[life],
                                blocking=[
                                    dict(
                                        at=1 if failure == "outside" else at,
                                        span="takes off" if failure == "verbatim" else span,
                                    )
                                ],
                            )
                        ]
                    }
            else:
                assert step == "describe_shots"
                row = {"facts": []}
            rows.append(dict(panel_id=key, **row))
        return {"shots": rows}


def mixed(tmp_path, reader):
    state = AgentState(out_dir=str(tmp_path), source_text=SOURCE, chat_budget=30, image_budget=5)
    panels = [
        PagePanelSpec(panel_id="launch", action="Sol clips into the zipline.", shot="close"),
        PagePanelSpec(panel_id="signal", action="The relay hums.", shot="wide"),
    ]
    asyncio.run(grounding.ground_shots(state, panels, CountingChat(reader, state)))
    state.pages = ComicPagePlanSet(
        unit_id="sprint", pages=[ComicPagePlan(page_id="run", panels=panels)]
    )
    state.panels = [
        PanelArt(
            panel_id="signal",
            page_id="run",
            path="signal.png",
            consistent=True,
            reviewed_shot="kept",
        )
    ]
    assert not panels[0].shot_decision.complete and panels[1].shot_decision.complete
    assert len(reader.locates) == 1
    return state, panels[0]


def execute(state, action, reader=None, **kwargs):
    chat = CountingChat(reader, state) if reader else None
    return asyncio.run(tools.execute(state, tools.Decision(action=action, **kwargs), chat, None))


@pytest.mark.parametrize("failure", ["timeline", "period", "outside", "verbatim"])
def test_citation_gap_relocates_only_the_failed_moment(tmp_path, failure):
    reader = Relay(failure)
    state, gap = mixed(tmp_path, reader)
    original = gap.shot_decision.disagreement
    kept = state.panel("signal").model_dump()
    execute(state, "plan_pages", reader)
    instructions, plans = reader.locates[1]
    assert len(plans) == 1 and plans[0]["panel_id"] == "launch"
    assert plans[0]["previous_moment"] == {"first": 2, "last": 2, "timeline": "past"}
    assert plans[0]["disagreement"] == original
    assert "relocate" in instructions.lower() and "0,0" in instructions
    assert plans[0]["action"] == gap.action
    shot = gap.shot_decision
    assert shot.complete and shot.source_ids == [3] and shot.timeline == "present"
    assert shot.person_evidence["Sol"]["seen"] == "Sol clips into the zipline."
    assert state.partial_repair_used and state.panel("signal").model_dump() == kept
    assert state.chat_calls == 6 and len(reader.locates) == 2


def test_visibility_disagreement_keeps_the_visibility_repair(tmp_path):
    reader = Relay("cast")
    state, _ = mixed(tmp_path, reader)
    execute(state, "plan_pages", reader)
    instructions, plans = reader.locates[-1]
    assert "physical visibility" in instructions and "local voice" in instructions
    assert "staged subjects" in plans[0]["disagreement"]
    assert "previous_moment" not in plans[0] and "relocate" not in instructions.lower()


@pytest.mark.parametrize("failure", ["timeline", "period"])
@pytest.mark.parametrize("relocation", [0, 2])
def test_unsupported_or_contradicted_relocation_never_commits_a_cast(tmp_path, failure, relocation):
    reader = Relay(failure, relocation)
    state, gap = mixed(tmp_path, reader)
    original = gap.shot_decision.disagreement
    assert ("different timeline" if failure == "timeline" else "another period") in original
    execute(state, "plan_pages", reader)
    shot = gap.shot_decision
    assert state.partial_repair_used and len(reader.locates) == 2
    assert grounding.current(state, gap)
    if failure == "timeline":
        assert shot.complete and shot.people and "Sol" in shot.people
        assert shot.source_ids == [2]
        assert "different timeline" not in (shot.disagreement or "")
        return
    assert not shot.complete and not shot.people and original in shot.disagreement
    # An empty repair search may restore the last bound citation; a scene
    # that still contradicts the planned action must not commit the cast.
    assert shot.source_ids in ([], [2])
    if relocation:
        assert shot.source_ids == [2]
    assert all(step != "describe_shots" for step, _ in reader.calls)


@pytest.mark.parametrize(
    "question",
    [
        "Should we skip panel launch or revise the route?",
        "I cannot draw launch because its shot is blocked. Should we skip the panel?",
    ],
)
def test_exhausted_gap_is_a_real_human_decision_before_budget_exhaustion(tmp_path, question):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    execute(state, "ask_user", question=question)
    assert state.status == "awaiting_user" and state.pending_question == question
    assert state.remaining_images() and state.remaining_chats() and state.remaining_turns()


@pytest.mark.parametrize(
    "work, expected",
    [
        ("undrawn", "draw signal"),
        ("unreviewed", "review signal"),
        ("redraw", "redraw signal"),
        ("repair", "plan_pages"),
    ],
)
def test_early_questions_point_only_at_productive_work(tmp_path, work, expected):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = work != "repair"
    if work == "undrawn":
        state.panels.clear()
    elif work == "unreviewed":
        state.panels[0].consistent = None
    elif work == "redraw":
        state.panels[0].consistent = False
        state.panels[0].redraw_requested = True
    result = execute(state, "ask_user", question="Should we skip panel launch?")
    assert state.status == "running" and "ask_user refused" in result
    next_step = result.split("next: ")[1].split(".")[0]
    assert expected in next_step and "draw launch" not in next_step


def test_false_budget_claim_still_refused_without_suggesting_an_impossible_draw(tmp_path):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    result = execute(state, "ask_user", question="No images left. Skip panel launch?")
    assert state.status == "running" and "ask_user refused" in result
    assert "ask_user" in result.split("next: ")[1] and "draw launch" not in result


def test_handoff_exception_does_not_allow_an_unrelated_production_question(tmp_path):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    result = execute(state, "ask_user", question="Should I redraw signal now?")
    assert state.status == "running" and "ask_user refused" in result
    assert "next: ask_user" in result and "repair exhausted" in result


def test_blocked_panel_question_waits_for_ready_art(tmp_path):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    state.panels.clear()
    result = execute(state, "ask_user", question="What should we do about the blocked panel?")
    assert state.status == "running" and "next: draw signal" in result


@pytest.mark.parametrize("action", ["render_panel", "redraw_panel"])
def test_blocked_draw_refuses_with_specific_reason_and_no_spend(tmp_path, action):
    state, gap = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    before = state.chat_calls
    result = execute(state, action, panel_id="launch")
    assert "launch" in result and "incomplete" in result and "cannot be drawn" in result
    assert gap.shot_decision.disagreement in result and "ask_user" in result
    assert not state.image_calls and state.chat_calls == before and not state.panel("launch")


@pytest.mark.parametrize("replan", [False, True])
def test_repeated_repair_explicitly_protects_completed_art(tmp_path, replan):
    state, _ = mixed(tmp_path, Relay())
    state.partial_repair_used = True
    before = state.model_dump()
    result = execute(state, "plan_pages", replan=replan)
    assert "repair exhausted" in result and "nothing changed" in result
    assert "replan" in result and "ask_user" in result and "launch" in result
    assert state.model_dump() == before
