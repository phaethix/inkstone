"""Staging extras, binding fallback, batch retries, look locks, tween review, close-ups."""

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
    ShotDecision,
)

NIA = "Nia"
LIO = "Lio"
HAIR = "black hair"
FACE = "an adult face with a straight brow"
OUTFIT = "a plain work jacket"
HALL = "Nia crosses the hall. Lio waits near the far wall."
DESK = "Nia is 34 years old. Nia reacts at the desk."
PAIR = "Nia and Lio stand at the desk."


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
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        self.calls.append((name, [panel["panel_id"] for panel in payload.get("panels", [])]))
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


def test_medium_panel_drops_an_unplanned_staging_only_extra(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="hall",
            role="action",
            action="Nia crosses the hall.",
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
                        last=2,
                        timeline="present",
                        visual_action="Nia crosses the hall.",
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
                                LIO,
                                seen=2,
                                blocking=[dict(at=2, span="waits near the far wall")],
                            ),
                            person(
                                NIA,
                                seen=1,
                                blocking=[dict(at=1, span="crosses the hall")],
                            ),
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _state, grounded, _chat = ground(
        tmp_path,
        HALL,
        panels,
        handler,
        [CharacterAsset(name=NIA), CharacterAsset(name=LIO)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert NIA in shot.people
    assert LIO not in shot.people
    assert "staging only" not in (shot.disagreement or "")


def test_unresolved_binding_falls_back_to_the_planned_cast(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action="Nia and Lio stand at the desk.",
            shot="medium",
            characters=[NIA, LIO],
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
                        visual_action="Nia and Lio stand at the desk.",
                        binding=None,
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
                            person(NIA, seen=1, blocking=[dict(at=1, span="stand at the desk")]),
                            person(LIO, seen=1, blocking=[dict(at=1, span="stand at the desk")]),
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _state, grounded, _chat = ground(
        tmp_path,
        PAIR,
        panels,
        handler,
        [CharacterAsset(name=NIA), CharacterAsset(name=LIO)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {NIA, LIO}
    assert shot.disagreement != "unresolved subject binding"


def test_malformed_grounding_retries_only_the_failed_batch(tmp_path):
    source = " ".join(f"Nia waits at mark {index}." for index in range(8))
    panels = [
        PagePanelSpec(
            panel_id=f"p{index}",
            action=f"Nia waits at mark {index}.",
            shot="medium",
            characters=[NIA],
        )
        for index in range(8)
    ]
    locate_calls = []

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            locate_calls.append(tuple(ids))
            if ids == ["p4", "p5", "p6", "p7"] and locate_calls.count(tuple(ids)) <= 2:
                return {"shots": "not-a-list"}
            shots = []
            for key in ids:
                index = int(key[1:])
                shots.append(
                    dict(
                        panel_id=key,
                        first=index + 1,
                        last=index + 1,
                        timeline="present",
                        visual_action=f"Nia waits at mark {index}.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                )
            return {"shots": shots}
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                NIA,
                                seen=int(key[1:]) + 1,
                                blocking=[dict(at=int(key[1:]) + 1, span="waits")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _state, grounded, chat = ground(
        tmp_path,
        source,
        panels,
        handler,
        [CharacterAsset(name=NIA)],
    )
    assert all(panel.shot_decision and panel.shot_decision.complete for panel in grounded)
    first_batch = [call for call in locate_calls if call == ("p0", "p1", "p2", "p3")]
    second_batch = [call for call in locate_calls if call == ("p4", "p5", "p6", "p7")]
    assert len(first_batch) == 1
    assert len(second_batch) >= 2
    assert all(len(ids) == 4 for ids in locate_calls)


def test_failed_grounding_batch_does_not_reground_completed_panels(tmp_path):
    source = " ".join(f"Nia waits at mark {index}." for index in range(8))
    panels = [
        PagePanelSpec(
            panel_id=f"p{index}",
            action=f"Nia waits at mark {index}.",
            shot="medium",
            characters=[NIA],
        )
        for index in range(8)
    ]
    locate_calls = []
    fail_second = {"on": True}

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            locate_calls.append(tuple(ids))
            if fail_second["on"] and ids == ["p4", "p5", "p6", "p7"]:
                return {"shots": "not-a-list"}
            shots = []
            for key in ids:
                index = int(key[1:])
                shots.append(
                    dict(
                        panel_id=key,
                        first=index + 1,
                        last=index + 1,
                        timeline="present",
                        visual_action=f"Nia waits at mark {index}.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                )
            return {"shots": shots}
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                NIA,
                                seen=int(key[1:]) + 1,
                                blocking=[dict(at=int(key[1:]) + 1, span="waits")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA)],
    )
    try:
        asyncio.run(grounding.ground_shots(state, panels, chat))
        raise AssertionError("expected the second batch to fail")
    except grounding.GroundingFailure:
        pass
    assert all(panel.shot_decision and panel.shot_decision.complete for panel in panels[:4])
    fail_second["on"] = False
    locate_calls.clear()
    asyncio.run(grounding.ground_shots(state, panels, chat))
    assert all(panel.shot_decision and panel.shot_decision.complete for panel in panels)
    assert ("p0", "p1", "p2", "p3") not in locate_calls
    assert ("p4", "p5", "p6", "p7") in locate_calls


def _locked_prompt_state(tmp_path, *, hair="grey hair", age=None, stage="adult"):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DESK,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="adult clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="adult clerk",
                face_lock=FACE,
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="desk",
        action="Nia reacts at the desk.",
        shot="close",
        timeline="present",
        characters=[f"{NIA}@adult"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=DESK,
        action="Nia reacts at the desk.",
        timeline="present",
        people={
            NIA: PanelPerson(
                timeline="present",
                label=NIA,
                gender="female",
                stage=stage,
                age=age,
                hair=hair,
                face="",
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def test_draw_prompt_locks_bible_hair_face_and_age(tmp_path):
    state, panel = _locked_prompt_state(tmp_path, hair="grey hair", age=None)
    prompt = tools.panel_prompt(state, panel)
    assert HAIR in prompt
    assert "grey hair" not in prompt
    assert FACE in prompt
    assert "about 34 years old" in prompt


def test_tween_child_and_teen_are_compatible_but_adult_is_not():
    child = PanelPerson(timeline="past", label=NIA, stage="child", age=12)
    teen_view = VisiblePerson(name=NIA, apparent_stage="teen", apparent_age=13)
    adult_view = VisiblePerson(name=NIA, apparent_stage="adult", apparent_age=28)
    assert appearance_conflict(child, teen_view) == ""
    assert appearance_conflict(child, adult_view) == "stage"
    younger = PanelPerson(timeline="past", label=NIA, stage="child", age=8)
    assert appearance_conflict(younger, teen_view) == "stage"


def test_review_prompt_judges_tween_age_by_relative_stature():
    prompt = tools.REVIEW_SYSTEM_PROMPT.casefold()
    assert "relative stature" in prompt
    assert "child" in prompt and "teen" in prompt
    assert "adult" in prompt


def test_close_and_extreme_close_prompts_forbid_wide_full_body_framing(tmp_path):
    state, panel = _locked_prompt_state(tmp_path, hair=HAIR, age=34)
    panel.shot = "close"
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "close-up" in prompt
    assert "no full-body" in prompt or "no full body" in prompt
    panel.shot = "extreme_close"
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    tight = tools.panel_prompt(state, panel).casefold()
    assert "extreme close-up" in tight
    assert "no full-body" in tight or "no full body" in tight
    assert "wide" in tight
