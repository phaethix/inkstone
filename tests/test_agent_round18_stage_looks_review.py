"""Single-stage locks, held-prop sanitizing, drawable fallback, and peer-tween review."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict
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
MIRA = "Mira"
LIO = "Lio"
FACE = "an adult face with a straight brow"
HAIR = "black hair"
OUTFIT = "a plain work jacket"
YARD = "Years earlier Mira stands with her 12-year-old child Nia in the yard."
YARD_ACTION = "Mira stands beside the 12-year-old Nia."
DESK = "Nia waits at the desk."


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


def _single_stage_bible():
    return {
        MIRA: BibleCharacter(
            name=MIRA,
            role="adult parent",
            face_lock=FACE,
            hair_lock=HAIR,
            outfit_lock=OUTFIT,
            stage_faces={"adult@present": FACE},
            stage_hair={"adult@present": HAIR},
            stage_outfits={"adult@present": OUTFIT},
        ),
        NIA: BibleCharacter(
            name=NIA,
            role="child",
            face_lock="a round child face",
            hair_lock="short dark hair",
            outfit_lock="a plain school smock",
            stage_faces={"child@past": "a round child face"},
            stage_hair={"child@past": "short dark hair"},
            stage_outfits={"child@past": "a plain school smock"},
        ),
    }


def test_single_stage_adult_keeps_adult_beside_a_young_peer(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="yard",
            action=YARD_ACTION,
            source_beat=YARD,
            shot="medium",
            timeline="past",
            characters=[MIRA, NIA],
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
                        timeline="past",
                        visual_action=YARD_ACTION,
                        binding={"subjects": [{"name": MIRA}, {"name": NIA}]},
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
                                stage="adult",
                                life=[
                                    dict(
                                        at=1,
                                        timeline="past",
                                        period="depicted",
                                        age=None,
                                        stage="adult",
                                    )
                                ],
                                blocking=[dict(at=1, span="stands with her 12-year-old child")],
                            ),
                            person(
                                NIA,
                                seen=1,
                                stage="child",
                                age=12,
                                life=[
                                    dict(
                                        at=1,
                                        timeline="past",
                                        period="depicted",
                                        age=12,
                                        stage="child",
                                    )
                                ],
                                blocking=[dict(at=1, span="stands with her 12-year-old child")],
                            ),
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded, _chat = ground(
        tmp_path,
        YARD,
        panels,
        handler,
        [CharacterAsset(name=MIRA, role="adult parent"), CharacterAsset(name=NIA, role="child")],
        bible=_single_stage_bible(),
    )
    people = grounded[0].shot_decision.people
    assert people[MIRA].stage == "adult"
    assert people[NIA].stage == "child"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: adult" in prompt
    assert prompt.count("stage: child") == 1
    assert (
        grounding.resolve_panel_stage(state, grounded[0], MIRA, shot=grounded[0].shot_decision)
        == "adult"
    )


def test_stamp_plan_stages_keeps_a_single_stage_adult():
    state = AgentState(
        out_dir="/tmp/round18-stamp",
        source_text=YARD,
        bible=_single_stage_bible(),
        characters=[CharacterAsset(name=MIRA), CharacterAsset(name=NIA)],
    )
    pages = ComicPagePlanSet(
        unit_id="folio",
        pages=[
            ComicPagePlan(
                page_id="leaf",
                timeline="past",
                panels=[
                    PagePanelSpec(
                        panel_id="yard",
                        action=YARD_ACTION,
                        timeline="past",
                        characters=[MIRA, NIA],
                    )
                ],
            )
        ],
    )
    tools._stamp_plan_stages(state, pages)
    chars = pages.pages[0].panels[0].characters
    assert f"{MIRA}@adult" in chars
    assert f"{MIRA}@child" not in chars


def test_face_and_hair_locks_drop_held_props_and_scene_actions():
    face = tools.strip_transient_look(
        "face",
        "calm eyes and a straight brow; holds an object in hand; carries an object",
    )
    hair = tools.strip_transient_look("hair", "black hair; holding an object")
    assert "calm eyes" in face
    assert "holds" not in face.casefold()
    assert "carries" not in face.casefold()
    assert "in hand" not in face.casefold()
    assert hair == "black hair"
    prompt = Path("core/harness/data/stages/bible.md").read_text(encoding="utf-8").casefold()
    assert "face" in prompt and "hair" in prompt
    assert "held" in prompt or "holds" in prompt
    assert "permanent" in prompt


def test_draw_prompt_strips_held_props_from_bible_face(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DESK,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="adult clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="adult clerk",
                face_lock=(
                    "an adult face with a straight brow; holds an object in hand; carries an object"
                ),
                hair_lock="black hair; carrying an object",
                outfit_lock=OUTFIT,
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="desk",
        action=DESK,
        shot="close",
        timeline="present",
        characters=[f"{NIA}@adult"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=DESK,
        action=DESK,
        timeline="present",
        people={
            NIA: PanelPerson(
                timeline="present",
                label=NIA,
                gender="female",
                stage="adult",
                age=34,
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
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "straight brow" in prompt
    assert "black hair" in prompt
    assert "holds an object" not in prompt
    assert "carries an object" not in prompt
    assert "carrying an object" not in prompt


def test_bound_panel_falls_back_to_planned_action_when_undrawable(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action=DESK,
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
                        visual_action="",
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
                                blocking=[dict(at=1, span="waits at the desk")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _state, grounded, _chat = ground(
        tmp_path,
        DESK,
        panels,
        handler,
        [CharacterAsset(name=NIA)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert shot.action
    assert shot.disagreement != "no drawable action"
    assert NIA in shot.people


def test_peer_tween_child_without_age_accepts_teen_stage():
    child = PanelPerson(timeline="present", label=NIA, stage="child", age=None)
    peer = PanelPerson(timeline="present", label=LIO, stage="child", age=12)
    teen_view = VisiblePerson(name=NIA, apparent_stage="teen", apparent_age=13)
    adult_view = VisiblePerson(name=NIA, apparent_stage="adult", apparent_age=28)
    peers = [peer]
    assert appearance_conflict(child, teen_view, peers=peers) == ""
    assert appearance_conflict(child, adult_view, peers=peers) == "stage"
    assert appearance_conflict(child, teen_view) == "stage"


def test_adult_stage_is_still_rejected_when_drawn_as_a_child():
    adult = PanelPerson(timeline="past", label=MIRA, stage="adult", age=None)
    peer = PanelPerson(timeline="past", label=NIA, stage="child", age=12)
    child_view = VisiblePerson(name=MIRA, apparent_stage="child", apparent_age=12)
    assert appearance_conflict(adult, child_view, peers=[peer]) == "stage"
