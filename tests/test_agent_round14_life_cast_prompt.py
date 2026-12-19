"""Beat life fill, omitted planned cast, CJK person tags, and single-scene plans."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_scene import drawing_references
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
    StoryElements,
)
from core.screenwriter import build_page_plan_request

OWNER = "Nia"
OTHER = "Lio"
THIRD = "Mira"
GATE = "Nia stands at the gate. The thirteen-year-old girl waits beside him."
BEAT = "Nia leans back in the chair. Lio sets a cup on the desk. Nia reaches for the envelope."
CJK_POSE = "她母亲在她身后做出遮挡姿势。"
SPLIT = "Split: Nia smiling on the top step, Lio small in the lower corner."


def person(name, seen=1, blocking=None, life=None, stage="adult", age=None):
    rows = life
    if rows is None:
        rows = [dict(at=seen, timeline="present", period="depicted", age=age, stage=stage)]
    return dict(
        name=name,
        seen=seen,
        stage=stage,
        age=age,
        life=rows,
        blocking=blocking or [],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.stages = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        if name == "stage_shots":
            self.stages.append(payload["panels"])
        return self.handler(name, payload)


def ground(tmp_path, source, panels, handler, characters):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters,
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    for panel in panels:
        if panel.shot_decision is not None:
            panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    return state, panels, chat


def test_missing_beat_life_rows_are_filled_from_the_same_beat(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action="Nia leans back, then reaches for the envelope.",
            shot="medium",
            characters=[OWNER, OTHER],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=3,
                        timeline="present",
                        visual_action="Nia leans back, then reaches for the envelope.",
                        binding={"subjects": [{"name": OWNER}, {"name": OTHER}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                OWNER,
                                seen=1,
                                life=[
                                    dict(
                                        at=1,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage="adult",
                                    )
                                ],
                                blocking=[
                                    dict(at=1, span="leans back in the chair"),
                                    dict(at=3, span="reaches for the envelope"),
                                ],
                            ),
                            person(
                                OTHER,
                                seen=2,
                                life=[
                                    dict(
                                        at=2,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage="adult",
                                    )
                                ],
                                blocking=[dict(at=2, span="sets a cup on the desk")],
                            ),
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded, chat = ground(
        tmp_path,
        BEAT,
        panels,
        handler,
        [CharacterAsset(name=OWNER), CharacterAsset(name=OTHER)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {OWNER, OTHER}
    assert "missing life entries" not in (shot.disagreement or "")
    assert len(chat.stages) == 1


def test_omitted_planned_participant_is_restored_from_an_age_descriptor(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="gate",
            role="dialogue",
            action="Nia stands at the gate; the girl waits beside him.",
            shot="medium",
            characters=[OWNER, OTHER],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=2,
                        timeline="present",
                        visual_action="Nia stands at the gate; the girl waits beside him.",
                        binding={"subjects": [{"name": OWNER}, {"name": OTHER}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                OWNER,
                                blocking=[dict(at=1, span="stands at the gate")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded, _chat = ground(
        tmp_path,
        GATE,
        panels,
        handler,
        [CharacterAsset(name=OWNER), CharacterAsset(name=OTHER)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {OWNER, OTHER}
    assert OTHER in shot.action or "girl" in shot.action


def test_cjk_possessive_role_becomes_a_spaced_person_tag(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=CJK_POSE,
        bible={
            OWNER: BibleCharacter(name=OWNER),
            OTHER: BibleCharacter(name=OTHER),
            THIRD: BibleCharacter(name=THIRD, aliases=["母亲"]),
        },
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        people={
            OWNER: PanelPerson(timeline="present", label=OWNER, gender="female", stage="adult"),
            OTHER: PanelPerson(timeline="present", label=OTHER, gender="male", stage="adult"),
            THIRD: PanelPerson(timeline="present", label=THIRD, gender="female", stage="adult"),
        },
        action=CJK_POSE,
        setting="a doorway",
    )
    _tags, neutral = drawing_references(state, shot)
    rewritten = neutral(shot.action)
    assert "她person" not in rewritten
    assert "person C" in rewritten
    assert "母亲" not in rewritten


def test_page_plan_and_prompt_keep_each_panel_one_continuous_scene(tmp_path):
    request = build_page_plan_request("Nia waits.", StoryElements(), model="m")
    plan_text = request.messages[-1]["content"].casefold()
    assert "single continuous" in plan_text or "one continuous" in plan_text
    assert "split" in plan_text

    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia waits on the steps. Lio stands below.",
        require_grounding=True,
        characters=[CharacterAsset(name=OWNER), CharacterAsset(name=OTHER)],
    )
    panel = PagePanelSpec(
        panel_id="steps",
        action=SPLIT,
        shot="wide",
        setting_ref="front steps",
        characters=[OWNER, OTHER],
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat="Nia waits on the steps. Lio stands below.",
        action=SPLIT,
        setting="front steps",
        timeline="present",
        people={
            OWNER: PanelPerson(timeline="present", label=OWNER, gender="female", stage="adult"),
            OTHER: PanelPerson(timeline="present", label=OTHER, gender="male", stage="adult"),
        },
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    prompt = tools.panel_prompt(state, panel)
    assert "Split:" not in prompt
    assert "single continuous comic scene" in prompt
