"""Liminal timeline locks and parent-beside-child stage guards."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding
from core.agent.panel_review import VisiblePerson, appearance_conflict
from core.agent.state import AgentState, BibleCharacter
from core.schemas import CharacterAsset, PagePanelSpec, PanelPerson

ADA = "Ada"
BEN = "Ben"
ALIAS = "The woman"
FACE_ADULT = "an adult face with a straight brow"
FACE_CHILD = "a round child face"
FACE_TEEN = "a longer teen face"
SCENE = "Ada stands beside the cot. Ben sleeps under the quilt."


class StageChat:
    def __init__(self, timeline: str, stage: str, age: int | None, people: list[str]):
        self.timeline = timeline
        self.stage = stage
        self.age = age
        self.people = people

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        shots = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                shots.append(
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline=self.timeline,
                        visual_action=panel.get("action") or SCENE,
                        binding={"subjects": [{"name": name} for name in self.people]},
                    )
                )
            elif step == "stage_shots":
                shots.append(
                    {
                        "panel_id": key,
                        "people": [
                            {
                                "name": name,
                                "seen": 1,
                                "stage": "child" if name == BEN else self.stage,
                                "age": 8 if name == BEN else self.age,
                                "life": [
                                    {
                                        "at": 1,
                                        "timeline": self.timeline,
                                        "period": "depicted",
                                        "age": 8 if name == BEN else self.age,
                                        "stage": "child" if name == BEN else self.stage,
                                    }
                                ],
                                "blocking": [{"at": 1, "span": "stands beside the cot"}],
                            }
                            for name in self.people
                        ],
                    }
                )
            else:
                shots.append({"panel_id": key, "facts": []})
        return {"shots": shots}


def _state(tmp_path, source: str = SCENE) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=20,
        require_grounding=True,
        characters=[
            CharacterAsset(name=ADA, role="mother", aliases=[ALIAS]),
            CharacterAsset(name=BEN, role="son"),
        ],
        bible={
            ADA: BibleCharacter(
                name=ADA,
                role="mother",
                aliases=[ALIAS],
                face_lock=FACE_ADULT,
                stage_faces={
                    "child@past": FACE_CHILD,
                    "teen@past": FACE_TEEN,
                    "adult@present": FACE_ADULT,
                },
                stage_hair={
                    "child@past": "short braids",
                    "teen@past": "long braids",
                    "adult@present": "dark hair",
                },
                stage_outfits={
                    "child@past": "a school smock",
                    "teen@past": "a school smock",
                    "adult@present": "a plain coat",
                },
            ),
            BEN: BibleCharacter(
                name=BEN,
                role="son",
                face_lock=FACE_CHILD,
                stage_faces={"child@present": FACE_CHILD},
            ),
        },
    )


def _ground(tmp_path, timeline, stage, age, people, characters, source=SCENE):
    state = _state(tmp_path, source)
    panel = PagePanelSpec(
        panel_id="cot",
        action="Ada stands beside the cot.",
        shot="medium",
        timeline=timeline,
        characters=characters,
    )
    asyncio.run(grounding.ground_shots(state, [panel], StageChat(timeline, stage, age, people)))
    people_map = panel.shot_decision.people
    return people_map.get(ADA) or people_map.get(ALIAS)


def test_liminal_panel_locks_to_the_present_adult_stage(tmp_path):
    person = _ground(tmp_path, "liminal", "teen", 14, [ADA], [ADA])
    assert person.stage == "adult"
    assert person.age != 14
    assert person.stage not in {"child", "teen"}


def test_liminal_parent_beside_child_is_not_staged_young(tmp_path):
    person = _ground(tmp_path, "liminal", "teen", 14, [ADA, BEN], [ADA, BEN])
    assert person.stage == "adult"
    assert person.age != 14


def test_past_parent_beside_child_is_not_staged_young(tmp_path):
    person = _ground(tmp_path, "past", "child", 11, [ADA, BEN], [ADA, BEN])
    assert person.stage == "adult"
    assert person.age != 11
    assert person.stage not in {"child", "teen"}


def test_generic_parent_label_beside_child_is_not_staged_young(tmp_path):
    person = _ground(
        tmp_path,
        "liminal",
        "child",
        None,
        [ALIAS, BEN],
        [ALIAS, BEN],
        source="The woman stands beside the cot. Ben sleeps under the quilt.",
    )
    assert person.stage == "adult"
    assert person.stage not in {"child", "teen"}


def test_adult_stage_is_still_rejected_when_drawn_young():
    adult = PanelPerson(timeline="liminal", label=ADA, stage="adult", age=34)
    assert (
        appearance_conflict(adult, VisiblePerson(name=ADA, apparent_stage="child", apparent_age=9))
        == "stage"
    )
    assert (
        appearance_conflict(adult, VisiblePerson(name=ADA, apparent_stage="teen", apparent_age=15))
        == "stage"
    )
