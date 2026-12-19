"""Degenerate blocking, planned-cast swaps, written-prop prompts, and color lock."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.state import AgentState
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

OWNER = "Nia"
OTHER = "Lio"
LEAN = "Nia leans back in the chair, turns a page, and reaches for the envelope."
STATION = "Nia waits at the station and buys a paper."
CJK_LEAN = "Nia靠在椅上，翻开报纸，伸手拿起信封。"
CJK_STATION = "Nia在车站等候。"
REACTION = "Nia stares, eyes wide. Lio smiles by the window."


def person(name, seen=1, blocking=None, stage="adult", age=None):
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


def locate(payload, *, first, last, action, subjects):
    return {
        "shots": [
            dict(
                panel_id=panel["panel_id"],
                first=first,
                last=last,
                timeline="present",
                visual_action=action,
                binding={"subjects": [{"name": name} for name in subjects]},
            )
            for panel in payload["panels"]
        ]
    }


def grounded_prompt(tmp_path, *, action, source, blank_paper=False, style=""):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        style_guide=style,
        characters=[CharacterAsset(name=OWNER)],
    )
    panel = PagePanelSpec(
        panel_id="desk",
        action=action,
        shot="medium",
        setting_ref="an indoor desk",
        characters=[OWNER],
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting="an indoor desk",
        timeline="present",
        blank_paper=blank_paper,
        people={
            OWNER: PanelPerson(timeline="present", label=OWNER, gender="female", stage="adult")
        },
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return tools.panel_prompt(state, panel)


def test_fragment_and_location_blocking_expand_to_the_enclosing_clause(tmp_path):
    panels = [
        PagePanelSpec(panel_id="chair", action=LEAN, shot="medium", characters=[OWNER]),
        PagePanelSpec(panel_id="stop", action=STATION, shot="wide", characters=[OWNER]),
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            rows = []
            for panel in payload["panels"]:
                action = LEAN if panel["panel_id"] == "chair" else STATION
                rows.append(
                    dict(
                        panel_id=panel["panel_id"],
                        first=1 if panel["panel_id"] == "chair" else 2,
                        last=1 if panel["panel_id"] == "chair" else 2,
                        timeline="present",
                        visual_action=action,
                        binding={"subjects": [{"name": OWNER}]},
                    )
                )
            return {"shots": rows}
        if name == "stage_shots":
            shots = []
            for key in ids:
                if key == "chair":
                    shots.append(
                        {
                            "panel_id": key,
                            "people": [
                                person(
                                    OWNER,
                                    blocking=[
                                        dict(at=1, span="turns"),
                                        dict(at=1, span="reaches"),
                                    ],
                                )
                            ],
                        }
                    )
                else:
                    shots.append(
                        {
                            "panel_id": key,
                            "people": [
                                person(OWNER, seen=2, blocking=[dict(at=2, span="at the station")])
                            ],
                        }
                    )
            return {"shots": shots}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded = ground(
        tmp_path,
        f"{LEAN} {STATION}",
        panels,
        handler,
        [CharacterAsset(name=OWNER)],
    )
    chair, stop = (panel.shot_decision for panel in grounded)
    assert chair.complete and stop.complete
    assert "turns a page" in chair.action
    assert "reaches for the envelope" in chair.action
    assert chair.action.strip() not in {"turns", "reaches"}
    assert "waits at the station" in stop.action or "buys a paper" in stop.action
    assert "at the station" != stop.action.split(";", 1)[-1].strip()


def test_cjk_fragment_blocking_expands_past_a_bare_verb(tmp_path):
    panels = [
        PagePanelSpec(panel_id="chair", action=CJK_LEAN, shot="medium", characters=[OWNER]),
        PagePanelSpec(panel_id="stop", action=CJK_STATION, shot="wide", characters=[OWNER]),
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            rows = []
            for panel in payload["panels"]:
                action = CJK_LEAN if panel["panel_id"] == "chair" else CJK_STATION
                rows.append(
                    dict(
                        panel_id=panel["panel_id"],
                        first=1 if panel["panel_id"] == "chair" else 2,
                        last=1 if panel["panel_id"] == "chair" else 2,
                        timeline="present",
                        visual_action=action,
                        binding={"subjects": [{"name": OWNER}]},
                    )
                )
            return {"shots": rows}
        if name == "stage_shots":
            shots = []
            for key in ids:
                if key == "chair":
                    shots.append(
                        {
                            "panel_id": key,
                            "people": [
                                person(
                                    OWNER,
                                    blocking=[
                                        dict(at=1, span="翻"),
                                        dict(at=1, span="伸手"),
                                        dict(at=1, span="你"),
                                    ],
                                )
                            ],
                        }
                    )
                else:
                    shots.append(
                        {
                            "panel_id": key,
                            "people": [person(OWNER, seen=2, blocking=[dict(at=2, span="在车站")])],
                        }
                    )
            return {"shots": shots}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, grounded = ground(
        tmp_path,
        f"{CJK_LEAN}{CJK_STATION}",
        panels,
        handler,
        [CharacterAsset(name=OWNER)],
    )
    chair, stop = (panel.shot_decision for panel in grounded)
    assert chair.complete and stop.complete
    assert "翻开报纸" in chair.action
    assert "伸手拿起信封" in chair.action
    assert "翻," not in chair.action and not chair.action.endswith("翻")
    assert "在车站等候" in stop.action
    assert not stop.action.endswith("在车站")


def test_location_phrase_with_a_verb_stays_drawable():
    assert not grounding.drawable_blocking_span("at the station")
    assert grounding.drawable_blocking_span("waits at the station")
    assert not grounding.drawable_blocking_span("在车站")
    assert grounding.drawable_blocking_span("在车站等候")


def test_planned_single_character_cast_is_not_replaced(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="face",
            action="Nia stares, eyes wide.",
            shot="close",
            characters=[OWNER],
        )
    ]

    def handler(name, payload):
        if name == "locate_shots":
            return locate(
                payload,
                first=1,
                last=2,
                action="Lio smiles by the window.",
                subjects=[OTHER],
            )
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": panel["panel_id"],
                        "people": [
                            person(
                                OTHER, seen=2, blocking=[dict(at=2, span="smiles by the window")]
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
        REACTION,
        panels,
        handler,
        [CharacterAsset(name=OWNER), CharacterAsset(name=OTHER)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert OWNER in shot.people
    assert OTHER not in shot.people


def test_planned_reaction_cast_is_not_replaced_by_another_character(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="face",
            role="reaction",
            action="Nia stares, eyes wide.",
            shot="close",
            characters=[OWNER],
        )
    ]

    def handler(name, payload):
        if name == "locate_shots":
            return locate(
                payload,
                first=1,
                last=2,
                action="Lio smiles by the window.",
                subjects=[OTHER],
            )
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": panel["panel_id"],
                        "people": [
                            person(
                                OTHER, seen=2, blocking=[dict(at=2, span="smiles by the window")]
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
        REACTION,
        panels,
        handler,
        [CharacterAsset(name=OWNER), CharacterAsset(name=OTHER)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert OWNER in shot.people
    assert OTHER not in shot.people
    assert "stares" in shot.action or "eyes wide" in shot.action


def test_written_prop_prompt_does_not_ask_for_a_blank_easel(tmp_path):
    prompt = grounded_prompt(
        tmp_path,
        action="Nia holds a folded envelope.",
        source="Nia holds a folded envelope.",
        blank_paper=True,
    ).casefold()
    assert "completely unmarked" not in prompt
    assert "blank surface" not in prompt
    assert "faint unreadable texture" in prompt
    assert "wordless" in prompt
    assert "no text" in prompt


def test_default_prompt_locks_full_color_unless_monochrome(tmp_path):
    color = grounded_prompt(
        tmp_path,
        action="Nia sits at the desk.",
        source="Nia sits at the desk.",
    ).casefold()
    assert "full-color" in color
    mono = grounded_prompt(
        tmp_path,
        action="Nia sits at the desk.",
        source="Nia sits at the desk.",
        style="black and white ink comic",
    ).casefold()
    assert "full-color" not in mono
    assert "black and white" in mono
