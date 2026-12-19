"""Partial-cast restore, grounded stage cues, drawable blocking, and faceless crops."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import faceless_detail
from core.agent.state import AgentState
from core.schemas import (
    Appearance,
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    EvidenceQuote,
    PagePanelSpec,
)

AUTHOR = "Nia (the note's author)"
ALIAS = "the note's author"
OTHER = "Lio"
GATE = "Nia stands beside Lio at the gate."
WALK = "Nia walks along the path."
AGE_ONLY = "Nia is forty-one."
HAIR = "gray-white hair"


def person(name, seen=1, blocking=None, stage="", age=None):
    return dict(
        name=name,
        seen=seen,
        stage=stage,
        age=age,
        life=[dict(at=seen, timeline="present", period="depicted", age=age, stage=stage)],
        blocking=blocking or [],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        return self.handler(name, payload)


def ground(tmp_path, source, panels, handler, characters):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters,
    )
    asyncio.run(grounding.ground_shots(state, panels, StageChat(handler)))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    for panel in panels:
        if panel.shot_decision is not None:
            panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    return state, panels


def test_omitted_parenthetical_participant_is_restored_beside_a_staged_person(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="gate",
            action=GATE,
            shot="medium",
            characters=[AUTHOR, OTHER],
        )
    ]

    def handler(name, payload):
        if name == "locate_shots":
            rows = []
            for panel in payload["panels"]:
                subjects = panel.get("staged_subjects") or [ALIAS, OTHER]
                rows.append(
                    dict(
                        panel_id=panel["panel_id"],
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=GATE,
                        binding={"subjects": [{"name": item} for item in subjects]},
                    )
                )
            return {"shots": rows}
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": panel["panel_id"],
                        "people": [
                            person(
                                OTHER,
                                blocking=[dict(at=1, span="stands beside Lio at the gate")],
                            )
                        ],
                    }
                    for panel in payload["panels"]
                ]
            }
        return {
            "shots": [{"panel_id": panel["panel_id"], "facts": []} for panel in payload["panels"]]
        }

    _, grounded = ground(
        tmp_path,
        GATE,
        panels,
        handler,
        [CharacterAsset(name=AUTHOR), CharacterAsset(name=OTHER)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {AUTHOR, OTHER}
    assert AUTHOR in shot.action or ALIAS in shot.action or "Nia" in shot.action


def test_grounded_hair_and_elder_cue_fill_an_unset_stage(tmp_path):
    source = f"Bram waits by the gate. His {HAIR} shows he is older."
    panels = [
        PagePanelSpec(
            panel_id="gate",
            action="Bram waits by the gate.",
            shot="medium",
            characters=["Bram"],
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
                        visual_action="Bram waits by the gate.",
                        binding={"subjects": [{"name": "Bram"}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [person("Bram", blocking=[dict(at=1, span="waits by the gate")])],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded = ground(
        tmp_path,
        source,
        panels,
        handler,
        [
            CharacterAsset(
                name="Bram",
                role="older traveler",
                appearance=Appearance(
                    hair=HAIR,
                    appearance_evidence=[EvidenceQuote(field="hair", quote=HAIR, offset=0)],
                ),
            )
        ],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    person_row = shot.people["Bram"]
    assert person_row.stage == "elder"
    assert HAIR in (person_row.hair or "")
    prompt = tools.panel_prompt(state, grounded[0]).casefold()
    assert "stage: elder" in prompt
    assert HAIR in prompt


def test_age_only_blocking_expands_to_a_visible_action_in_the_beat(tmp_path):
    source = f"{AGE_ONLY} {WALK}"
    panels = [PagePanelSpec(panel_id="path", action=WALK, shot="wide", characters=["Nia"])]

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
                        visual_action=AGE_ONLY,
                        binding={"subjects": [{"name": "Nia"}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [person("Nia", blocking=[dict(at=1, span="is forty-one")])],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded = ground(tmp_path, source, panels, handler, [CharacterAsset(name="Nia")])
    shot = grounded[0].shot_decision
    assert shot.complete
    assert "walks along the path" in shot.action
    assert shot.action.strip() != AGE_ONLY
    assert "forty-one" not in shot.action or "walks" in shot.action


def test_age_only_beat_without_a_visible_action_stays_incomplete(tmp_path):
    panels = [PagePanelSpec(panel_id="age", action=AGE_ONLY, shot="wide", characters=["Nia"])]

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
                        visual_action=AGE_ONLY,
                        binding={"subjects": [{"name": "Nia"}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [person("Nia", blocking=[dict(at=1, span="is forty-one")])],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded = ground(tmp_path, AGE_ONLY, panels, handler, [CharacterAsset(name="Nia")])
    shot = grounded[0].shot_decision
    assert not shot.complete


def test_full_body_extreme_close_is_not_faceless():
    assert not faceless_detail("extreme_close; Nia stands before the door")
    assert not faceless_detail("extreme_close; Nia walks toward the gate")


def test_object_extreme_close_remains_faceless():
    assert faceless_detail("extreme_close; Nia: reaches to touch the sealed packet")
    assert faceless_detail(
        "extreme close-up; keep faces out of frame unless explicitly shown in the action; "
        "Nia reaches to touch the sealed packet"
    )
