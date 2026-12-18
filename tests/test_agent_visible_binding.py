"""Resolve only corroborated framing disagreements at the selected instant."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec

SOURCE = (
    "Vela scratches a route into the ice and calls, “Bex, follow the flags!” "
    "Vela and Bex climb the ridge."
)
PAIR = ["Vela", "Bex"]


def moment(names, at=1, timeline="past"):
    return dict(
        first=at,
        last=at,
        timeline=timeline,
        binding={"subjects": [{"name": name} for name in names]},
    )


def person(name="Vela", at=1):
    return dict(
        name=name, seen=at, life=[dict(at=at, timeline="past", period="depicted", age=None)]
    )


class Ridge:
    def __init__(self):
        self.locates = []
        self.stages = []
        self.recheck = {"carving": moment([]), "grip": moment(["Vela"]), "climb": moment(PAIR, 2)}

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        if step == "locate_shots":
            self.locates.append(panels)
        if step == "stage_shots":
            self.stages.append(panels)
        rows = []
        for panel in panels:
            key = panel["panel_id"]
            at = 2 if key == "climb" else 1
            if step == "locate_shots":
                if len(self.locates) > 1:
                    row = self.recheck[key]
                else:
                    row = moment(["Vela"] if key == "solo" else PAIR, at)
            elif step == "stage_shots":
                row = dict(people=[] if key == "carving" else [person(at=at)])
            else:
                assert step == "describe_shots"
                row = dict(facts=[])
            rows.append(dict(panel_id=key, **row))
        return {"shots": rows}


def scene(tmp_path, reader, *keys, budget=40):
    state = AgentState(out_dir=str(tmp_path), source_text=SOURCE, chat_budget=budget)
    actions = {
        "carving": "Only the etched trail in the ice.",
        "grip": "Vela's fingers carve route marks in the ice.",
        "climb": "Vela and Bex climb together.",
        "solo": "Vela scratches a route.",
    }
    panels = [
        PagePanelSpec(
            panel_id=k, shot="wide" if k == "climb" else "extreme_close", action=actions[k]
        )
        for k in keys
    ]
    asyncio.run(grounding.ground_shots(state, panels, CountingChat(reader, state)))
    state.pages = ComicPagePlanSet(
        unit_id="snow", pages=[ComicPagePlan(page_id="pass", panels=panels)]
    )
    return state, [panel.shot_decision for panel in panels]


def test_one_visibility_recheck_only_for_overlisted_subjects(tmp_path):
    reader = Ridge()
    state, (prop, grip, solo) = scene(tmp_path, reader, "carving", "grip", "solo")
    assert prop.complete and prop.binding.subjects == [] and not prop.people
    assert grip.complete and list(grip.people) == ["Vela"]
    assert [s.name for s in grip.binding.subjects] == ["Vela"]
    assert solo.complete and state.chat_calls == 5
    assert len(reader.stages) == len(reader.locates) == 2
    assert [p["panel_id"] for p in reader.locates[-1]] == ["carving", "grip"]
    assert [p["staged_subjects"] for p in reader.locates[-1]] == [[], ["Vela"]]
    retry = reader.stages[1][1]
    assert retry["binding"] == reader.stages[0][1]["binding"]
    assert "binding only" in retry["disagreement"] and "Bex" in retry["disagreement"]
    assert all(p["shot"] == "extreme_close" and p["disagreement"] for p in reader.locates[-1])


def test_visible_omission_stays_blocked_and_feedback_survives_resume(tmp_path):
    reader = Ridge()
    state, (climb, solo) = scene(tmp_path, reader, "climb", "solo")
    assert not climb.complete and not climb.people and solo.complete
    assert len(reader.locates) == 2
    path = tmp_path / "saved.json"
    state.save(path)
    state = AgentState.load(path)
    asyncio.run(tools._plan_pages(state, CountingChat(reader, state)))
    repair = reader.locates[2]
    assert len(repair) == 1 and repair[0]["panel_id"] == "climb"
    assert "staged subjects" in repair[0]["disagreement"] and "Bex" in repair[0]["disagreement"]
    assert state.partial_repair_used and not state.pages.pages[0].panels[0].shot_decision.complete


@pytest.mark.parametrize(
    "answer",
    [
        moment(["Vela"], 2),
        moment(["Vela"], timeline="present"),
        moment(["Bex"]),
        moment(["Vela", "Vela"]),
        moment([]),
    ],
)
def test_recheck_cannot_move_the_instant_or_swap_or_duplicate_a_subject(tmp_path, answer):
    reader = Ridge()
    reader.recheck["grip"] = answer
    _, (shot,) = scene(tmp_path, reader, "grip")
    assert len(reader.locates) == 2 and not shot.complete
    assert shot.timeline == "past" and shot.source_ids == [1] and not shot.people
    assert [s.name for s in shot.binding.subjects] == PAIR


def test_no_extra_calls_for_agreement_or_exhausted_budget(tmp_path):
    reader = Ridge()
    state, (shot,) = scene(tmp_path, reader, "solo")
    assert shot.complete and state.chat_calls == 3 and len(reader.locates) == 1
    reader = Ridge()
    state, (shot,) = scene(tmp_path, reader, "carving", budget=3)
    assert not shot.complete and state.chat_calls == 3 and len(reader.locates) == 1


def test_malformed_recheck_is_single_and_atomic(tmp_path):
    reader = Ridge()
    reader.recheck["grip"] = {}
    panels = [
        PagePanelSpec(panel_id=key, action="Vela traces the route.") for key in ("solo", "grip")
    ]
    state = AgentState(out_dir=str(tmp_path), source_text=SOURCE)
    with pytest.raises(grounding.GroundingFailure) as raised:
        asyncio.run(grounding.ground_shots(state, panels, reader))
    assert raised.value.malformed and len(reader.locates) == 2
    assert all(p.shot_decision is None and p.resolved_cast is None for p in panels)


def test_recheck_can_remove_names_but_not_introduce_new_facts(tmp_path):
    reader = Ridge()
    checked = reader.recheck["grip"]
    checked.update(visual_action="Vela jumps.", setting="volcanic rim")
    checked["binding"]["subjects"][0].update(age=27, age_at=1, stage="adult")
    _, (shot,) = scene(tmp_path, reader, "grip")
    assert shot.complete and shot.people["Vela"].age is None and not shot.people["Vela"].stage
    assert "jumps" not in shot.action and not shot.setting


class Pose(Ridge):
    def __init__(self, life, at):
        super().__init__()
        self.life = life
        self.at = at

    async def chat_function_call(self, messages, tools, tool_choice):
        answer = await super().chat_function_call(messages, tools, tool_choice)
        if tool_choice["function"]["name"] == "stage_shots":
            answer["shots"][0]["people"][0].update(
                life=self.life, blocking=[dict(at=self.at, span="scratches a route")], support=[1]
            )
        return answer


def life(timeline="past", period="depicted"):
    return dict(at=1, timeline=timeline, period=period, age=27, stage="adult")


@pytest.mark.parametrize("rows", [[], [life("unknown")], [life(period="unknown")]])
def test_moment_predicate_needs_no_second_life_echo_but_cannot_supply_looks(tmp_path, rows):
    reader = Pose(rows, 1)
    _, (shot,) = scene(tmp_path, reader, "solo")
    assert shot.complete and "Vela: scratches a route" in shot.action
    owner = shot.people["Vela"]
    assert owner.age is None and not owner.stage and not owner.outfit
    assert set(shot.person_evidence["Vela"]) == {"seen"}
    if not rows:
        assert "missing life entries" in reader.stages[1][0]["disagreement"]


@pytest.mark.parametrize(
    "rows, at, reason",
    [
        ([life("present")], 1, "different timeline"),
        ([dict(life("present"), age="invalid")], 1, "different timeline"),
        ([dict(life(period="other"), age="invalid")], 1, "another period"),
        ([life("unknown", "other")], 1, "another period"),
        ([life(), life("liminal")], 1, "different timeline"),
        ([life(period="other"), life()], 1, "another period"),
        ([life()], 2, "outside the depicted moment"),
    ],
)
def test_explicit_life_conflicts_always_veto_blocking(tmp_path, rows, at, reason):
    reader = Pose(rows, at)
    _, (shot,) = scene(tmp_path, reader, "solo")
    assert not shot.complete and not shot.people
    assert reason in reader.stages[1][0]["disagreement"] and len(reader.locates) == 1
