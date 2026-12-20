"""Kept panels stay frozen during gap repair, and numeric age sets the stage."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import VisiblePerson, appearance_conflict
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
)

MIRA = "Mira"
NIA = "Nia"
FACE_ADULT = "an adult face with a straight brow"
FACE_TEEN = "a longer teen face"
FACE_CHILD = "a round child face"
FACE_ELDER = "an older face with a soft jaw"
OUTFIT = "a plain work jacket"
KEPT = "The lamp stays lit beside the desk."
GAP = "Mira clips the strap beside the crate."
SOURCE = f"{KEPT} {GAP}"


class RepairChat:
    def __init__(self):
        self.batches = []
        self.plans = 0
        self.gap_ready = False

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        if step == "plan_comic_pages":
            self.plans += 1
            return {
                "unit_id": "folio",
                "pages": [
                    {
                        "page_id": "leaf",
                        "panels": [
                            {"panel_id": "lamp", "action": KEPT},
                            {"panel_id": "crate", "action": GAP},
                        ],
                    }
                ],
            }
        panels = json.loads(messages[1]["content"])["panels"]
        ids = [panel["panel_id"] for panel in panels]
        self.batches.append((step, ids))
        rows = []
        for key in ids:
            if step == "locate_shots":
                if key == "lamp":
                    rows.append(
                        dict(
                            panel_id=key,
                            first=1,
                            last=1,
                            timeline="present",
                            visual_action=KEPT,
                            binding={"subjects": []},
                        )
                    )
                elif not self.gap_ready:
                    rows.append(
                        dict(
                            panel_id=key,
                            first=0,
                            last=0,
                            timeline="present",
                            visual_action=None,
                            binding=None,
                        )
                    )
                else:
                    rows.append(
                        dict(
                            panel_id=key,
                            first=2,
                            last=2,
                            timeline="present",
                            visual_action=GAP,
                            binding={"subjects": [{"name": MIRA}]},
                        )
                    )
            elif step == "stage_shots":
                if key == "lamp":
                    rows.append({"panel_id": key, "people": []})
                else:
                    rows.append(
                        {
                            "panel_id": key,
                            "people": [
                                {
                                    "name": MIRA,
                                    "seen": 2,
                                    "stage": "",
                                    "age": None,
                                    "life": [
                                        {
                                            "at": 2,
                                            "timeline": "present",
                                            "period": "depicted",
                                            "age": None,
                                            "stage": None,
                                        }
                                    ],
                                    "blocking": [{"at": 2, "span": "clips the strap"}],
                                }
                            ],
                        }
                    )
            else:
                rows.append({"panel_id": key, "facts": []})
        return {"shots": rows}


def test_gap_repair_leaves_a_kept_complete_panel_untouched(tmp_path):
    chat = RepairChat()
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SOURCE,
        chapters=[ChapterRef(index=0, read=True, text=SOURCE)],
        chat_budget=40,
        image_budget=5,
        require_grounding=True,
        characters=[CharacterAsset(name=MIRA, role="clerk")],
        bible={
            MIRA: BibleCharacter(
                name=MIRA,
                role="clerk",
                face_lock=FACE_ADULT,
                outfit_lock=OUTFIT,
            )
        },
    )
    panels = [
        PagePanelSpec(panel_id="lamp", action=KEPT, shot="wide"),
        PagePanelSpec(panel_id="crate", action=GAP, shot="medium", characters=[MIRA]),
    ]
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    kept = panels[0]
    gap = panels[1]
    assert kept.shot_decision.complete
    state.panels = [
        PanelArt(
            panel_id="lamp",
            page_id="leaf",
            path="lamp.png",
            consistent=True,
            reviewed_shot="kept",
        )
    ]
    assert not gap.shot_decision.complete
    kept.shot_decision.inputs = "stale"
    chat.gap_ready = True
    shot_before = kept.shot_decision.model_dump()
    cast_before = (
        None
        if kept.resolved_cast is None
        else {name: person.model_dump() for name, person in kept.resolved_cast.items()}
    )
    art_before = state.panel("lamp").model_dump()
    chat.batches.clear()
    asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))
    frozen = state.pages.pages[0].panels[0]
    assert frozen.shot_decision.model_dump() == shot_before
    assert (
        None
        if frozen.resolved_cast is None
        else {name: person.model_dump() for name, person in frozen.resolved_cast.items()}
    ) == cast_before
    assert state.panel("lamp").model_dump() == art_before
    assert chat.plans == 0
    assert chat.batches
    assert all(ids == ["crate"] for _, ids in chat.batches)
    assert gap.panel_id == "crate"


def _age_source(age: int) -> str:
    return f"{NIA} is {age} years old and waits beside the window."


class AgeChat:
    def __init__(self, age: int, stage: str):
        self.age = age
        self.stage = stage

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        ids = [panel["panel_id"] for panel in panels]
        rows = []
        for key in ids:
            if step == "locate_shots":
                rows.append(
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=f"{NIA} waits beside the window.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                )
            elif step == "stage_shots":
                rows.append(
                    {
                        "panel_id": key,
                        "people": [
                            {
                                "name": NIA,
                                "seen": 1,
                                "stage": self.stage,
                                "age": self.age,
                                "life": [
                                    {
                                        "at": 1,
                                        "timeline": "present",
                                        "period": "depicted",
                                        "age": self.age,
                                        "stage": self.stage,
                                    }
                                ],
                                "blocking": [{"at": 1, "span": "waits beside the window"}],
                            }
                        ],
                    }
                )
            else:
                rows.append({"panel_id": key, "facts": []})
        return {"shots": rows}


@pytest.mark.parametrize(
    "age, wrong_stage, expected",
    [
        (10, "teen", "child"),
        (16, "child", "teen"),
        (41, "teen", "adult"),
        (68, "adult", "elder"),
    ],
)
def test_grounded_age_overrides_a_contradictory_stage(tmp_path, age, wrong_stage, expected):
    source = _age_source(age)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=20,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                face_lock=FACE_ADULT,
                outfit_lock=OUTFIT,
                stage_faces={
                    "child@present": FACE_CHILD,
                    "teen@present": FACE_TEEN,
                    "adult@present": FACE_ADULT,
                    "elder@present": FACE_ELDER,
                },
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="window",
        action=f"{NIA} waits beside the window.",
        shot="medium",
        timeline="present",
        characters=[f"{NIA}@{wrong_stage}"],
    )
    asyncio.run(grounding.ground_shots(state, [panel], AgeChat(age, wrong_stage)))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    prompt = tools.panel_prompt(state, panel)
    person = panel.shot_decision.people[NIA]
    assert person.age == age
    assert person.stage == expected
    assert panel.resolved_cast[NIA].age == age
    assert panel.resolved_cast[NIA].stage == expected
    assert f"stage: {expected}" in prompt
    assert f"stage: {wrong_stage}" not in prompt
    if expected != "teen":
        assert "teen facial proportions" not in prompt
    if age == 41:
        assert "about 41 years old" in prompt
        assert "teen facial proportions" not in prompt


def test_adult_stage_is_still_rejected_when_drawn_as_a_child():
    adult = PanelPerson(timeline="present", label=NIA, stage="adult", age=41)
    child_view = VisiblePerson(name=NIA, apparent_stage="child", apparent_age=12)
    assert appearance_conflict(adult, child_view) == "stage"
