"""Binding recovery, alias canonicalization, and omitted stage-row fallback."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.state import AgentState, AliasDecision, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

CANON = "Nia (narrator / traveler)"
ALIAS = "traveler"
HAND = "Close on a hand gripping a pen beside a candle."
LETTER = "I take the candle and write at this table."
WAIT = "Mara waits by the door. I sit at the table and write."
NEAR = "Nia's hands hold a sealed packet, 靠近 the candle."


def person(name, seen=1, age=None, stage=""):
    return dict(
        name=name,
        seen=seen,
        stage=stage,
        age=age,
        life=[dict(at=seen, timeline="present", period="depicted", age=age, stage=stage)],
        blocking=[],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.stage_ids = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        self.calls.append(name)
        if name == "stage_shots":
            self.stage_ids.append([panel["panel_id"] for panel in payload["panels"]])
        return self.handler(name, payload, self)


def ground(tmp_path, source, panels, handler, *, characters=None, aliases=None, bible=None):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        characters=characters or [CharacterAsset(name=CANON, aliases=[ALIAS])],
        alias_decisions=aliases or [],
        bible=bible or {},
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    return state, chat, panels


def test_null_binding_recovers_the_sole_planned_character(tmp_path):
    panels = [
        PagePanelSpec(panel_id="hand", action=HAND, shot="close", characters=[CANON]),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=HAND,
                        binding=None,
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": key, "people": [person(CANON)]} for key in ids]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, LETTER, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert shot.binding is not None
    assert [subject.name for subject in shot.binding.subjects] == [CANON]
    assert list(shot.people) == [CANON]


def test_first_person_null_binding_marks_the_narrator_span(tmp_path):
    panels = [
        PagePanelSpec(panel_id="hand", action=HAND, shot="close", characters=[CANON]),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=HAND,
                        binding=None,
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {"panel_id": key, "voice": "first", "people": [person(CANON)]} for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, LETTER, panels, handler)
    binding = grounded[0].shot_decision.binding
    assert binding is not None
    assert binding.narrator == CANON
    assert binding.narrator_span == "I"
    assert binding.subjects[0].reference == "narrator"


def test_glossed_alias_canonicalizes_and_dedupes_binding(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="letter",
            action="Nia writes at the table while Mara waits.",
            shot="medium",
            characters=[CANON, "Mara"],
        )
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=2,
                        timeline="present",
                        visual_action="Nia writes at the table while Mara waits.",
                        binding={
                            "narrator": CANON,
                            "narrator_at": 2,
                            "narrator_span": "I",
                            "subjects": [
                                {"name": "Mara"},
                                {"name": "traveler (the letter writer)"},
                                {"name": CANON},
                            ],
                        },
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "voice": "first",
                        "people": [person("Mara", seen=1), person(CANON, seen=2)],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(
        tmp_path,
        WAIT,
        panels,
        handler,
        characters=[
            CharacterAsset(name=CANON, aliases=[ALIAS]),
            CharacterAsset(name="Mara"),
        ],
        aliases=[AliasDecision(alias=ALIAS, canonical=CANON, decision="merge")],
    )
    shot = grounded[0].shot_decision
    names = [subject.name for subject in shot.binding.subjects]
    assert shot.complete
    assert names == ["Mara", CANON]
    assert "traveler (the letter writer)" not in names
    assert set(shot.people) == {"Mara", CANON}


def test_omitted_stage_panel_falls_back_to_the_bound_cast(tmp_path):
    panels = [
        PagePanelSpec(panel_id="stall", action="Nia stands at the stall.", shot="medium"),
        PagePanelSpec(panel_id="desk", action="Nia writes at the table.", shot="medium"),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            rows = []
            for key in ids:
                first = 1 if key == "stall" else 2
                action = (
                    "Nia stands at the stall." if key == "stall" else "Nia writes at the table."
                )
                rows.append(
                    dict(
                        panel_id=key,
                        first=first,
                        last=first,
                        timeline="present",
                        visual_action=action,
                        binding={"subjects": [{"name": CANON}]},
                    )
                )
            return {"shots": rows}
        if name == "stage_shots":
            return {
                "shots": [
                    {"panel_id": key, "people": [person(CANON, seen=1)]}
                    for key in ids
                    if key != "desk"
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, chat, grounded = ground(
        tmp_path,
        "Nia stands at the stall. Nia writes at the table.",
        panels,
        handler,
    )
    assert grounded[0].shot_decision.complete
    assert grounded[1].shot_decision.complete
    assert list(grounded[1].shot_decision.people) == [CANON]
    assert chat.stage_ids[0] == ["stall", "desk"]
    assert chat.stage_ids[-1] == ["desk"]


def test_single_panel_stage_retry_accepts_a_normalized_panel_id(tmp_path):
    panels = [PagePanelSpec(panel_id="Desk", action="Nia writes at the table.", shot="medium")]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action="Nia writes at the table.",
                        binding={"subjects": [{"name": CANON}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": "desk.", "people": [person(CANON)]}]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, "Nia writes at the table.", panels, handler)
    assert grounded[0].shot_decision.complete
    assert list(grounded[0].shot_decision.people) == [CANON]


def test_backfill_copies_known_age_and_stage(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="stall",
            action="Nia stands at the stall beside a porter.",
            shot="medium",
        )
    ]
    prior = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat="A porter sets a crate beside her.",
        action="A porter sets a crate beside her.",
        timeline="present",
        people={"porter": PanelPerson(timeline="present", label="porter", stage="adult", age=50)},
    )

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=2,
                        timeline="present",
                        visual_action="Nia stands at the stall beside a porter.",
                        binding={"subjects": [{"name": "Nia"}, {"name": "porter"}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": key, "people": [person("Nia", seen=1)]} for key in ids]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia stands at the stall. A porter sets a crate beside her.",
        chat_budget=40,
        characters=[CharacterAsset(name="Nia"), CharacterAsset(name="porter")],
        bible={"porter": BibleCharacter(name="porter")},
    )
    state.pages = ComicPagePlanSet(
        unit_id="folio",
        pages=[
            ComicPagePlan(
                page_id="leaf",
                panels=[
                    PagePanelSpec(
                        panel_id="crate",
                        action="A porter sets a crate beside her.",
                        shot_decision=prior,
                    )
                ],
            )
        ],
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    shot = panels[0].shot_decision
    assert shot.complete
    assert shot.people["porter"].age == 50
    assert shot.people["porter"].stage == "adult"


def test_near_phrase_does_not_strip_a_detail_crop(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=NEAR,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
    )
    panel = PagePanelSpec(
        panel_id="hands",
        action=NEAR,
        shot="extreme_close",
        role="detail",
        setting_ref="a reading room",
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=NEAR,
        action=NEAR,
        setting="a reading room",
        timeline="present",
        people={"Nia": PanelPerson(timeline="present", label="Nia", stage="adult", age=42)},
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "keep faces out of frame" in prompt
    assert "extreme close-up" in prompt
