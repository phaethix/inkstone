"""Blocking recovery, empty-cast repair, locate resilience, and replay seals."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, AliasDecision, PanelArt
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
WALK = "Nia walks along the path holding a basket."
PUNCT = "Nia walks along the path, holding a basket."
PARAPHRASE = "walking along the path and holding the basket"
NEAR = "Nia's hands hold a sealed packet, 靠近 the candle."
LEAN = "Nia leans back in the chair and reaches for the sealed packet."


def person(name, seen=1, blocking=None):
    return dict(
        name=name,
        seen=seen,
        life=[dict(at=seen, timeline="present", period="depicted", age=None)],
        blocking=blocking or [],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        self.calls.append(name)
        return self.handler(name, payload, self)


def ground(tmp_path, source, panels, handler, *, characters=None, aliases=None):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters or [CharacterAsset(name=CANON, aliases=[ALIAS])],
        alias_decisions=aliases or [],
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    return state, chat, panels


def locate_row(panel_id, action, binding, first=1, last=1):
    return dict(
        panel_id=panel_id,
        first=first,
        last=last,
        timeline="present",
        visual_action=action,
        binding=binding,
    )


def test_punctuation_normalized_blocking_span_recovers_the_source_slice(tmp_path):
    panels = [PagePanelSpec(panel_id="path", action=WALK, shot="medium", characters=["Nia"])]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [locate_row(key, WALK, {"subjects": [{"name": "Nia"}]}) for key in ids]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person("Nia", blocking=[dict(at=1, span=PUNCT.split("Nia ", 1)[1])])
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(
        tmp_path, WALK, panels, handler, characters=[CharacterAsset(name="Nia")]
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert "walks along the path holding a basket" in shot.action
    assert PUNCT.split("Nia ", 1)[1] not in shot.action


def test_paraphrased_primary_blocking_falls_back_to_the_cited_sentence(tmp_path):
    panels = [PagePanelSpec(panel_id="path", action=WALK, shot="medium", characters=["Nia"])]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [locate_row(key, WALK, {"subjects": [{"name": "Nia"}]}) for key in ids]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [person("Nia", blocking=[dict(at=1, span=PARAPHRASE)])],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(
        tmp_path, WALK, panels, handler, characters=[CharacterAsset(name="Nia")]
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert PARAPHRASE not in shot.action
    assert "walks along the path" in shot.action


def test_empty_binding_and_empty_stage_keep_the_planned_cast(tmp_path):
    panels = [
        PagePanelSpec(panel_id="path", action=WALK, shot="medium", characters=[CANON]),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [locate_row(key, WALK, {"subjects": [], "narrator": ""}) for key in ids]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": key, "people": []} for key in ids]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, _, grounded = ground(tmp_path, WALK, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert shot.binding is not None
    assert [subject.name for subject in shot.binding.subjects] == [CANON]
    assert list(shot.people) == [CANON]
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=grounded)]
    )
    prompt = tools.panel_prompt(state, grounded[0]).casefold()
    assert "scenery only" not in prompt
    assert "no people in the image" not in prompt


def test_locate_shots_wraps_a_single_row_object(tmp_path):
    panels = [PagePanelSpec(panel_id="path", action=WALK, shot="medium", characters=["Nia"])]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {"shots": locate_row(ids[0], WALK, {"subjects": [{"name": "Nia"}]})}
        if name == "stage_shots":
            return {"shots": [{"panel_id": key, "people": [person("Nia")]} for key in ids]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(
        tmp_path, WALK, panels, handler, characters=[CharacterAsset(name="Nia")]
    )
    assert grounded[0].shot_decision.complete
    assert list(grounded[0].shot_decision.people) == ["Nia"]


def test_locate_shots_keeps_the_first_valid_row_and_drops_unknown_ids(tmp_path):
    panels = [PagePanelSpec(panel_id="path", action=WALK, shot="medium", characters=["Nia"])]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            good = locate_row(ids[0], WALK, {"subjects": [{"name": "Nia"}]})
            return {
                "shots": [
                    good,
                    dict(good),
                    locate_row("other", WALK, {"subjects": []}),
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": key, "people": [person("Nia")]} for key in ids]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, chat, grounded = ground(
        tmp_path, WALK, panels, handler, characters=[CharacterAsset(name="Nia")]
    )
    assert grounded[0].shot_decision.complete
    assert chat.calls.count("locate_shots") == 1


def _drawn_rejected(tmp_path, panel_id, *, redraws=0):
    path = tmp_path / f"{panel_id}.png"
    Image.new("RGB", (16, 16), "navy").save(path)
    return PanelArt(
        panel_id=panel_id,
        page_id="leaf",
        path=str(path),
        consistent=False,
        redraw_requested=True,
        redraws=redraws,
        reviewed_shot="seen",
    )


def test_explicit_render_honors_an_eligible_redraw_panel(tmp_path):
    source = "Nia waits by the desk. Nia lifts a blank sheet."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        max_redraws=2,
    )
    panels = []
    for panel_id in ("stall", "desk"):
        panel = PagePanelSpec(panel_id=panel_id, action="Nia waits by the desk.", shot="medium")
        shot = ShotDecision(
            grounded=True,
            complete=True,
            source_ids=[1],
            source_beat=source,
            action=panel.action,
            setting="a desk",
            timeline="present",
            people={"Nia": PanelPerson(timeline="present", label="Nia", stage="adult")},
        )
        shot.inputs = grounding.fingerprint(state, panel, shot)
        panel.shot_decision = shot
        panels.append(panel)
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    state.panels = [
        _drawn_rejected(tmp_path, "stall", redraws=1),
        _drawn_rejected(tmp_path, "desk", redraws=0),
    ]

    class Judge:
        def __init__(self):
            self.prompts = []
            self.keys = []

        async def generate_single_image(self, prompt, **kwargs):
            self.prompts.append(prompt)
            return Image.new("RGB", (16, 16), "blue")

        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "review_panel":
                return dict(
                    consistent=True,
                    visible_people=[dict(name="Nia", apparent_stage="adult")],
                    visible_action="visible",
                    action_consistent=True,
                )
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                readable_text=[],
                defects=[],
            )

    judge = Judge()
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id="desk"),
            CountingChat(judge, state),
            judge,
        )
    )
    assert state.panel("desk").redraws == 1
    assert state.panel("stall").redraws == 1


def test_recovered_grounding_survives_keep_and_prod_replay(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="path",
            action="Nia writes at the table while Mara waits.",
            shot="medium",
            characters=[CANON, "Mara"],
        )
    ]
    source = "Mara waits by the door. I sit at the table and write."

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

    state, _, grounded = ground(
        tmp_path,
        source,
        panels,
        handler,
        characters=[
            CharacterAsset(name=CANON, aliases=[ALIAS]),
            CharacterAsset(name="Mara"),
        ],
        aliases=[AliasDecision(alias=ALIAS, canonical=CANON, decision="merge")],
    )
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=grounded)]
    )
    path = tmp_path / "agent_state.json"
    state.save(path)
    loaded = AgentState.load(path)
    spec = loaded.pages.pages[0].panels[0]
    assert grounding.current(loaded, spec)
    saved = {name: person.model_copy(deep=True) for name, person in spec.resolved_cast.items()}
    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in saved.items()}
    tools._resolve_cast(loaded, spec, verify=True)
    tools.panel_prompt(loaded, spec)
    tools.ensure_shot(loaded, spec)
    assert grounding.current(loaded, spec)
    assert set(spec.shot_decision.people) == {"Mara", CANON}


def test_furniture_noun_does_not_promote_a_detail_crop(tmp_path):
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
    assert not tools._full_posture_action(panel)


def test_lean_back_still_counts_as_full_posture(tmp_path):
    panel = PagePanelSpec(panel_id="seat", action=LEAN, shot="close", role="detail")
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=LEAN,
        action=LEAN,
        timeline="present",
    )
    assert tools._full_posture_action(panel)
