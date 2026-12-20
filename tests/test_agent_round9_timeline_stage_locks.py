"""Timeline stage keys, present-age locks, and face-lock hygiene."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import apply_stated_age_to_face_lock
from core.schemas import CharacterAsset, PagePanelSpec, PanelPerson

NIA = "Nia"
MIRA = "Mira"
LIO = "Lio"
FACE_ADULT = "an adult face with a straight brow"
FACE_CHILD = "a round child face"
FACE_TEEN = "a longer teen face"
OUTFIT = "a plain work jacket"
PRESENT = "Mira stands beside the bed."
PARENT_SCENE = "Mira stands beside the bed. Lio sleeps under the blanket."


def test_elder_stage_keys_remap_to_the_grounded_adult_age():
    state = AgentState(
        out_dir="/tmp/round9",
        source_text=f"{NIA} is 41 years old and waits beside the desk.",
        characters=[CharacterAsset(name=NIA, role="clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                face_lock="about 41 years old, a calm face",
                stage_faces={"elder@present": "grey hair and a lined face"},
                stage_hair={"elder@present": "grey hair"},
                stage_outfits={"elder@present": "a dark coat"},
                stage_evidence={"face": {"elder@present": "lined face"}},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    row = state.bible[NIA]
    assert "elder@present" not in row.stage_faces
    assert "elder@present" not in row.stage_hair
    assert "elder@present" not in row.stage_outfits
    assert "elder@present" not in row.stage_evidence.get("face", {})
    assert row.stage_faces["adult@present"] == "grey hair and a lined face"
    assert row.stage_hair["adult@present"] == "grey hair"
    assert row.stage_outfits["adult@present"] == "a dark coat"
    assert row.stage_evidence["face"]["adult@present"] == "lined face"
    assert "child@past" not in row.stage_faces


class PresentChat:
    def __init__(self, stage: str, age: int | None, action: str):
        self.stage = stage
        self.age = age
        self.action = action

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
                        timeline="present",
                        visual_action=self.action,
                        binding={"subjects": [{"name": MIRA}]},
                    )
                )
            elif step == "stage_shots":
                shots.append(
                    {
                        "panel_id": key,
                        "people": [
                            {
                                "name": MIRA,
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
                                "blocking": [{"at": 1, "span": "stands beside the bed"}],
                            }
                        ],
                    }
                )
            else:
                shots.append({"panel_id": key, "facts": []})
        return {"shots": shots}


def _present_state(tmp_path, source: str) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=20,
        require_grounding=True,
        characters=[
            CharacterAsset(name=MIRA, role="mother"),
            CharacterAsset(name=LIO, role="son"),
        ],
        bible={
            MIRA: BibleCharacter(
                name=MIRA,
                role="mother",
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
                    "child@past": "a school uniform",
                    "teen@past": "a school uniform",
                    "adult@present": "a plain dress",
                },
            )
        },
    )


def _ground_present(tmp_path, source, action, stage, age, characters):
    state = _present_state(tmp_path, source)
    panel = PagePanelSpec(
        panel_id="bed",
        action=action,
        shot="medium",
        timeline="present",
        characters=characters,
    )
    asyncio.run(grounding.ground_shots(state, [panel], PresentChat(stage, age, action)))
    return panel.shot_decision.people[MIRA]


def test_present_panel_keeps_the_adult_timeline_stage(tmp_path):
    teen = _ground_present(tmp_path, PRESENT, PRESENT, "teen", 13, [MIRA])
    assert teen.stage == "adult"
    assert teen.age != 13
    child = _ground_present(tmp_path, PRESENT, PRESENT, "child", None, [f"{MIRA}@child"])
    assert child.stage == "adult"
    assert child.stage not in {"child", "teen"}


def test_a_present_parent_beside_their_child_is_not_staged_young(tmp_path):
    person = _ground_present(
        tmp_path,
        PARENT_SCENE,
        "Mira stands beside the bed.",
        "child",
        13,
        [MIRA, LIO],
    )
    assert person.stage == "adult"
    assert person.age != 13


def test_face_lock_does_not_gain_a_second_age_or_keep_scenery():
    face = apply_stated_age_to_face_lock("A woman of about fifty, a calm face", 41)
    assert face.casefold().count("about") <= 1
    assert "about 41 years old" not in face or "fifty" not in face.casefold()
    assert "a calm face" in face.casefold()

    state = AgentState(
        out_dir="/tmp/round9",
        bible={
            NIA: BibleCharacter(
                name=NIA,
                face_lock="four candles burn at the corners of the bed",
                stage_faces={"adult@present": FACE_ADULT},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    assert state.bible[NIA].face_lock != "four candles burn at the corners of the bed"
    assert "candles" not in state.bible[NIA].face_lock.casefold()


def test_adult_stage_is_still_rejected_when_drawn_young():
    adult = PanelPerson(timeline="present", label=NIA, stage="adult", age=41)
    assert (
        appearance_conflict(adult, VisiblePerson(name=NIA, apparent_stage="child", apparent_age=12))
        == "stage"
    )
    assert (
        appearance_conflict(adult, VisiblePerson(name=NIA, apparent_stage="teen", apparent_age=16))
        == "stage"
    )
