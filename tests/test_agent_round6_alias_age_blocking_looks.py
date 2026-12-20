"""Alias identity, timeline-scoped age, blocking recovery, and look cleanup."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
)

KAY = "k"
KAY_PLAN = "K."
MIRA = "Mira"
FACE_ADULT = "an adult face with a straight brow"
FACE_CHILD = "a round child face"
OUTFIT = "a plain work jacket"
ROOM = "The clerk waits beside the desk. Later Mira stands in the quiet room."
PAST = "Years ago Mira was 13 and waited by the gate."
PRESENT = "Mira waits beside the window."
BEAT = "Mira kneels beside the crate. Mira lifts the lid."


def person(name, seen=1, blocking=None, life=None, stage="", age=None):
    rows = life
    if rows is None:
        rows = [dict(at=seen, timeline="present", period="depicted", age=age, stage=stage or None)]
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

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        return self.handler(name, payload)


def ground(tmp_path, source, panels, handler, characters, bible=None):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters,
        bible=bible or {},
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    for panel in panels:
        if panel.shot_decision is not None:
            panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    return state, panels, chat


def test_punctuation_alias_is_one_drawn_person(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action="The clerk waits beside the desk.",
            shot="medium",
            characters=[f"{KAY_PLAN}@adult", f"{KAY}@adult"],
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
                        last=1,
                        timeline="present",
                        visual_action="The clerk waits beside the desk.",
                        binding={"subjects": [{"name": KAY}]},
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
                                KAY,
                                seen=1,
                                blocking=[dict(at=1, span="waits beside the desk")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded, _chat = ground(
        tmp_path,
        ROOM,
        panels,
        handler,
        [CharacterAsset(name=KAY, aliases=[KAY_PLAN])],
        bible={
            KAY: BibleCharacter(
                name=KAY,
                role="clerk",
                aliases=[KAY_PLAN],
                face_lock=FACE_ADULT,
                outfit_lock=OUTFIT,
            )
        },
    )
    panel = grounded[0]
    shot = panel.shot_decision
    assert shot.complete
    assert len(shot.people) == 1
    assert len(panel.resolved_cast) == 1
    assert shot.binding is not None
    assert len(shot.binding.subjects) == 1
    prompt = tools.panel_prompt(state, panel)
    assert prompt.count("person A") >= 1
    assert "person B" not in prompt
    assert len(panel.shot_decision.people) == 1
    assert len(panel.resolved_cast) == 1
    assert len({name.split("@", 1)[0] for name in panel.characters}) == 1


def _mira_bible():
    return {
        MIRA: BibleCharacter(
            name=MIRA,
            role="clerk",
            face_lock=FACE_ADULT,
            outfit_lock=OUTFIT,
            stage_faces={"child@past": FACE_CHILD, "adult@present": FACE_ADULT},
            stage_outfits={"adult@present": OUTFIT},
        )
    }


def test_present_panel_does_not_inherit_a_past_age(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="gate",
            action="Mira waits by the gate.",
            shot="medium",
            timeline="past",
            characters=[f"{MIRA}@child"],
        ),
        PagePanelSpec(
            panel_id="window",
            action=PRESENT,
            shot="medium",
            timeline="present",
            characters=[MIRA],
        ),
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        shots = []
        for key in ids:
            past = key == "gate"
            at = 1 if past else 2
            if name == "locate_shots":
                shots.append(
                    dict(
                        panel_id=key,
                        first=at,
                        last=at,
                        timeline="past" if past else "present",
                        visual_action="Mira waits by the gate." if past else PRESENT,
                        binding={"subjects": [{"name": MIRA}]},
                    )
                )
            elif name == "stage_shots":
                shots.append(
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                MIRA,
                                seen=at,
                                age=13,
                                stage="child" if past else "",
                                life=[
                                    dict(
                                        at=1,
                                        timeline="past",
                                        period="depicted",
                                        age=13,
                                        stage="child",
                                    )
                                ]
                                if past
                                else [
                                    dict(
                                        at=1,
                                        timeline="past",
                                        period="depicted",
                                        age=13,
                                        stage="child",
                                    )
                                ],
                                blocking=[
                                    dict(
                                        at=at,
                                        span=(
                                            "waited by the gate"
                                            if past
                                            else "waits beside the window"
                                        ),
                                    )
                                ],
                            )
                        ],
                    }
                )
            else:
                shots.append({"panel_id": key, "facts": []})
        return {"shots": shots}

    source = f"{PAST} {PRESENT}"
    state, grounded, _chat = ground(
        tmp_path,
        source,
        panels,
        handler,
        [CharacterAsset(name=MIRA, role="clerk")],
        bible=_mira_bible(),
    )
    past = grounded[0].shot_decision.people[MIRA]
    present = grounded[1].shot_decision
    person_now = present.people[MIRA]
    assert past.age == 13
    assert present.timeline == "present"
    assert present.binding is not None
    assert present.binding.subjects[0].age is None
    assert person_now.age is None
    assert person_now.stage == "adult"
    tools.panel_prompt(state, grounded[1])
    assert grounded[1].shot_decision.people[MIRA].age is None
    assert grounded[1].shot_decision.people[MIRA].stage == "adult"


def test_adult_stage_is_still_rejected_when_drawn_as_a_child():
    adult = PanelPerson(timeline="present", label=MIRA, stage="adult", age=None)
    child_view = VisiblePerson(name=MIRA, apparent_stage="child", apparent_age=12)
    assert appearance_conflict(adult, child_view) == "stage"


def test_repeated_timeline_blocking_does_not_deadlock_a_bound_panel(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="crate",
            action="Mira kneels beside the crate.",
            shot="medium",
            timeline="past",
            characters=[MIRA],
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
                        timeline="past",
                        visual_action="Mira kneels beside the crate.",
                        binding={"subjects": [{"name": MIRA}]},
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
                                MIRA,
                                seen=1,
                                life=[
                                    dict(
                                        at=1,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage=None,
                                    )
                                ],
                                blocking=[dict(at=1, span="kneels beside the crate")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded, _chat = ground(
        tmp_path,
        BEAT,
        panels,
        handler,
        [CharacterAsset(name=MIRA)],
    )
    first = grounded[0].shot_decision
    assert not first.complete
    assert "different timeline" in (first.disagreement or "")
    asyncio.run(grounding.ground_shots(state, panels, StageChat(handler)))
    shot = panels[0].shot_decision
    assert shot.complete
    assert shot.source_ids == [1, 2]
    assert MIRA in shot.people
    assert "different timeline" not in (shot.disagreement or "")


def test_face_and_outfit_sanitizer_drops_action_and_held_prop_clauses():
    face = tools.strip_transient_look(
        "face",
        f"{FACE_ADULT}; writing a short note; wearing a dark coat; "
        "hands clasped; looking across the room; 笔迹工整",
    )
    outfit = tools.strip_transient_look("outfit", f"{OUTFIT}; 手里拿着一封信; 拿在手中")
    folded = face.casefold()
    assert "straight brow" in folded
    assert "writing" not in folded
    assert "wearing" not in folded
    assert "clasped" not in folded
    assert "looking" not in folded
    assert "笔迹" not in face
    assert OUTFIT in outfit
    assert "手里拿着" not in outfit
    assert "拿在手中" not in outfit
