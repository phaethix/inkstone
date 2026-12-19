"""Zero-people review, present-stage locks, blocking recovery, and look fallbacks."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NIA = "Nia"
FACE_ADULT = "an adult face with a straight brow"
FACE_CHILD = "a round child face"
FACE_TEEN = "a longer teen face"
HAIR_ADULT = "dark brown hair"
OUTFIT = "a plain work jacket"
INSERT = "A closed envelope rests beside a lamp."
DESK = "Nia rests a hand on the desk."
PRESENT = "Nia waits at the window."
ROOM = "Nia stands in the quiet room. Later Nia waits beside the door."


def inspection(**overrides):
    payload = dict(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    payload.update(overrides)
    return PixelInspection(**payload)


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


def _multi_stage_bible():
    return {
        NIA: BibleCharacter(
            name=NIA,
            role="clerk",
            face_lock=FACE_ADULT,
            hair_lock="",
            outfit_lock=OUTFIT,
            stage_faces={
                "child@past": FACE_CHILD,
                "teen@past": FACE_TEEN,
                "adult@present": FACE_ADULT,
            },
            stage_hair={"adult@present": HAIR_ADULT},
            stage_outfits={"adult@present": OUTFIT},
        )
    }


def test_zero_people_insert_accepts_an_empty_inventory():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=INSERT,
        setting="a quiet interior",
        people={},
    )
    camera_action = (
        "close-up shot (tight crop on the subject, background secondary); "
        "tight framing on the face, hands, or named object; "
        f"{INSERT}"
    )
    issues = inventory_issues(
        shot.model_copy(update={"action": camera_action}),
        [],
        INSERT,
        inspection(people_match=False),
    )
    joined = "; ".join(issues)
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert "visible body part required by the shot is missing" not in joined


def test_zero_people_insert_still_rejects_an_unexpected_person():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=INSERT,
        setting="a quiet interior",
        people={},
    )
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="unknown", action="a stranger standing in the frame")],
        INSERT,
        inspection(people_match=False),
    )
    assert any("inventory" in issue or "depicted" in issue for issue in issues)


def test_present_panel_prefers_bible_present_stage_over_stale_child_tag():
    state = AgentState(
        out_dir="/tmp/round4-stage",
        source_text=PRESENT,
        bible=_multi_stage_bible(),
        characters=[CharacterAsset(name=NIA, role="clerk")],
    )
    spec = PagePanelSpec(
        panel_id="window",
        action=PRESENT,
        source_beat=PRESENT,
        shot="close",
        timeline="present",
        characters=[f"{NIA}@child"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        source_beat=PRESENT,
        action=PRESENT,
        people={NIA: PanelPerson(timeline="present", label=NIA, stage="", age=None)},
    )
    assert grounding.resolve_panel_stage(state, spec, NIA, shot=shot, person=shot.people[NIA]) == (
        "adult"
    )


def test_present_panel_keeps_child_when_source_states_a_child_age():
    source = "Nia is 12 years old and waits at the window."
    state = AgentState(
        out_dir="/tmp/round4-stage-age",
        source_text=source,
        bible=_multi_stage_bible(),
        characters=[CharacterAsset(name=NIA, role="clerk")],
    )
    spec = PagePanelSpec(
        panel_id="window",
        action=source,
        source_beat=source,
        shot="close",
        timeline="present",
        characters=[f"{NIA}@child"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        source_beat=source,
        action=source,
        people={NIA: PanelPerson(timeline="present", label=NIA, stage="child", age=12)},
    )
    assert grounding.resolve_panel_stage(state, spec, NIA, shot=shot, person=shot.people[NIA]) == (
        "child"
    )


def test_adult_stage_is_still_rejected_when_drawn_as_a_child():
    from core.agent.panel_review import appearance_conflict

    adult = PanelPerson(timeline="present", label=NIA, stage="adult", age=None)
    child_view = VisiblePerson(name=NIA, apparent_stage="child", apparent_age=12)
    assert appearance_conflict(adult, child_view) == "stage"


def test_out_of_moment_blocking_does_not_deadlock_a_bound_panel(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="room",
            action="Nia stands in the quiet room.",
            shot="medium",
            characters=[NIA],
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
                        visual_action="Nia stands in the quiet room.",
                        binding={"subjects": [{"name": NIA}]},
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
                                NIA,
                                seen=1,
                                blocking=[dict(at=2, span="waits beside the door")],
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
        [CharacterAsset(name=NIA)],
    )
    first = grounded[0].shot_decision
    assert not first.complete
    assert "outside the depicted moment" in (first.disagreement or "")
    asyncio.run(grounding.ground_shots(state, panels, StageChat(handler)))
    shot = panels[0].shot_decision
    assert shot.complete
    assert shot.source_ids == [1]
    assert NIA in shot.people
    assert "outside the depicted moment" not in (shot.disagreement or "")


def test_failed_relocation_restores_the_bound_moment_after_outside_blocking(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="room",
            action="Nia stands in the quiet room.",
            shot="medium",
            characters=[NIA],
        )
    ]
    locates = {"count": 0}

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            locates["count"] += 1
            first = 1 if locates["count"] == 1 else 0
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=first,
                        last=first,
                        timeline="present",
                        visual_action="Nia stands in the quiet room." if first else None,
                        binding={"subjects": [{"name": NIA}]} if first else None,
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
                                NIA,
                                seen=1,
                                blocking=[dict(at=2, span="waits beside the door")],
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
        [CharacterAsset(name=NIA)],
    )
    first = grounded[0].shot_decision
    assert not first.complete and first.source_ids == [1]
    asyncio.run(grounding.ground_shots(state, panels, StageChat(handler)))
    shot = panels[0].shot_decision
    assert shot.complete
    assert shot.source_ids == [1]
    assert NIA in shot.people
    assert "outside the depicted moment" not in (shot.disagreement or "")


def test_past_adult_panel_keeps_present_face_and_hair_locks(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DESK,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="clerk")],
        bible=_multi_stage_bible(),
    )
    panel = PagePanelSpec(
        panel_id="desk",
        action=DESK,
        shot="close",
        timeline="past",
        characters=[f"{NIA}@adult"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=DESK,
        action=DESK,
        timeline="past",
        people={
            NIA: PanelPerson(
                timeline="past",
                label=NIA,
                stage="adult",
                age=None,
                face="",
                hair="",
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    prompt = tools.panel_prompt(state, panel)
    assert FACE_ADULT in prompt
    assert HAIR_ADULT in prompt


def test_face_sanitizer_drops_passive_props_and_scene_setting_clauses():
    face = tools.strip_transient_look(
        "face",
        "a straight brow; a small bag held over one side; sitting at a small table; "
        "an interior with lamplight",
    )
    folded = face.casefold()
    assert "straight brow" in folded
    assert "held" not in folded
    assert "sitting" not in folded
    assert "lamplight" not in folded
    assert "interior" not in folded
