"""Cast follows the visible action subject, and adult cues override a child-only lock."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

PELL = "Pell"
SOREN = "Soren"
WILLA = "Willa"
BRAM = "Bram"
FACE_SUBJECT = (
    "Pell's face stops mid-read, eyes wide, the sheet angled toward the viewer; "
    "a faint overlay of Soren's handwriting trembles across the sheet."
)
HOLDER = "Bram holds a folded note beside the desk."
ADULT_CARE = "Willa, adult now, kneels beside a small child's bed and holds a cloth."
MOURNING = "Willa mourns her son beside the quiet bed."
CHILD_PAST = "Willa, as a child, sits at a low desk."
CHILD_FACE = "a youthful face with no age lines"
CHILD_OUTFIT = "a short child's tunic"
CHILD_HAIR = "short dark hair"


def person(name, seen=1, blocking=None, stage=""):
    return dict(
        name=name,
        seen=seen,
        stage=stage,
        life=[dict(at=seen, timeline="present", period="depicted", age=None, stage=stage)],
        blocking=blocking or [],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        return self.handler(name, payload)


def ground(tmp_path, source, panels, handler, characters=None, bible=None):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters or [],
        bible=bible or {},
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    for panel in panels:
        if panel.shot_decision is not None:
            panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    return state, panels


def test_stripping_a_dropped_name_removes_the_possessive():
    straight = grounding._strip_absent_name("Pell's face stops mid-read.", PELL)
    curly = grounding._strip_absent_name("Pell’s face stops mid-read.", PELL)
    assert "'s face" not in straight
    assert "’s face" not in curly
    assert "face stops mid-read" in straight
    assert "face stops mid-read" in curly


def test_face_subject_stays_and_handwriting_mention_is_not_drawn(tmp_path):
    source = (
        "Soren once filled the sheet by hand. Later the sheet lies open and a face stops mid-read."
    )
    panels = [
        PagePanelSpec(
            panel_id="close",
            action=FACE_SUBJECT,
            shot="close",
            characters=[f"{SOREN}@child", f"{PELL}@adult"],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id="close",
                        first=2,
                        last=2,
                        timeline="present",
                        visual_action=FACE_SUBJECT,
                        setting="a desk",
                        binding={"subjects": [{"name": SOREN}, {"name": PELL}]},
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "close",
                        "people": [
                            person(SOREN, seen=2, stage="child"),
                            person(PELL, seen=2, stage="adult"),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded = ground(
        tmp_path,
        source,
        panels,
        handler,
        [CharacterAsset(name=PELL), CharacterAsset(name=SOREN)],
    )
    shot = grounded[0].shot_decision
    assert list(shot.people) == [PELL]
    assert not shot.action.lstrip().startswith(("'s", "’s"))
    assert (
        "Pell's face stops mid-read" in shot.action or "Pell’s face stops mid-read" in shot.action
    )
    assert SOREN not in shot.action
    prompt = tools.panel_prompt(state, grounded[0])
    assert not prompt.lstrip().startswith(("'s", "’s"))
    assert SOREN not in prompt
    assert "face stops mid-read" in prompt


def test_narration_only_character_does_not_join_the_holder(tmp_path):
    source = "Soren is named in the margin. Bram holds the folded note."
    panels = [
        PagePanelSpec(
            panel_id="hold",
            action=HOLDER,
            shot="medium",
            characters=[BRAM, SOREN],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id="hold",
                        first=1,
                        last=2,
                        timeline="present",
                        visual_action=HOLDER,
                        setting="a desk",
                        binding={"subjects": [{"name": BRAM}, {"name": SOREN}]},
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "hold",
                        "people": [
                            person(
                                BRAM,
                                seen=2,
                                blocking=[dict(at=2, span="holds the folded note")],
                            ),
                            person(SOREN, seen=1),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded = ground(
        tmp_path,
        source,
        panels,
        handler,
        [CharacterAsset(name=BRAM), CharacterAsset(name=SOREN)],
    )
    shot = grounded[0].shot_decision
    assert list(shot.people) == [BRAM]
    prompt = tools.panel_prompt(state, grounded[0])
    assert SOREN not in prompt
    assert "holds" in prompt and "note" in prompt


def _child_only_state(
    tmp_path, action: str, timeline: str = "present"
) -> tuple[AgentState, PagePanelSpec]:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=action,
        require_grounding=True,
        characters=[CharacterAsset(name=WILLA, role="courier", l1_prompt=CHILD_FACE)],
        bible={
            WILLA: BibleCharacter(
                name=WILLA,
                role="courier",
                face_lock=CHILD_FACE,
                hair_lock=CHILD_HAIR,
                outfit_lock=CHILD_OUTFIT,
                stage_faces={"child@past": CHILD_FACE},
                stage_hair={"child@past": CHILD_HAIR},
                stage_outfits={"child@past": CHILD_OUTFIT},
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="bed",
        action=action,
        source_beat=action,
        shot="medium",
        timeline=timeline,
        characters=[f"{WILLA}@child"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        source_beat=action,
        action=action,
        people={
            WILLA: PanelPerson(
                timeline=timeline,
                label=WILLA,
                stage="child",
                face=CHILD_FACE,
                hair=CHILD_HAIR,
                outfit=CHILD_OUTFIT,
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    spec.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[spec])]
    )
    return state, spec


def test_adult_action_overrides_a_child_only_stage_lock(tmp_path):
    state, spec = _child_only_state(tmp_path, ADULT_CARE)
    shot = spec.shot_decision
    assert grounding.resolve_panel_stage(
        state, spec, WILLA, shot=shot, person=shot.people[WILLA]
    ) == ("adult")
    prompt = tools.panel_prompt(state, spec)
    assert "stage: adult" in prompt
    assert "stage: child" not in prompt
    assert CHILD_OUTFIT not in prompt
    assert "no age lines" not in prompt.casefold()
    assert "youthful" not in prompt.casefold()


def test_parent_mourning_is_not_drawn_as_the_child_stage(tmp_path):
    state, spec = _child_only_state(tmp_path, MOURNING)
    shot = spec.shot_decision
    assert grounding.resolve_panel_stage(
        state, spec, WILLA, shot=shot, person=shot.people[WILLA]
    ) == ("adult")
    prompt = tools.panel_prompt(state, spec)
    assert "stage: adult" in prompt
    assert CHILD_OUTFIT not in prompt


def test_flashback_child_keeps_the_child_stage(tmp_path):
    state, spec = _child_only_state(tmp_path, CHILD_PAST, timeline="past")
    shot = spec.shot_decision
    assert grounding.resolve_panel_stage(
        state, spec, WILLA, shot=shot, person=shot.people[WILLA]
    ) == ("child")
    prompt = tools.panel_prompt(state, spec)
    assert "stage: child" in prompt
    assert CHILD_OUTFIT in prompt


def test_stamp_plan_stages_follows_an_adult_action():
    state = AgentState(
        out_dir="/tmp/round16-stamp",
        source_text=ADULT_CARE,
        bible={
            WILLA: BibleCharacter(
                name=WILLA,
                role="courier",
                face_lock=CHILD_FACE,
                stage_outfits={"child@past": CHILD_OUTFIT},
            )
        },
        characters=[CharacterAsset(name=WILLA)],
    )
    pages = ComicPagePlanSet(
        unit_id="folio",
        pages=[
            ComicPagePlan(
                page_id="leaf",
                timeline="present",
                panels=[
                    PagePanelSpec(
                        panel_id="bed",
                        action=ADULT_CARE,
                        timeline="present",
                        characters=[WILLA],
                    )
                ],
            )
        ],
    )
    tools._stamp_plan_stages(state, pages)
    assert pages.pages[0].panels[0].characters == [f"{WILLA}@adult"]
