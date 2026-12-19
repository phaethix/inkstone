"""Face-hidden detail framing, faceless review, and paraphrase overlap."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    appearance_conflict,
    faceless_detail,
    inventory_issues,
)
from core.agent.state import AgentState
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

TOUCH = "Nia reaches to touch the sealed packet."
FACE = "Nia's face and closed lips."
CHILD_FACE = "Nia looks toward the window, eyes wet."
WALK = "Nia walks along the path holding a basket."
PARAPHRASE = "walking along the path and holding the basket"
HALLUCINATED = "strolls down the lane carrying a crate"


def grounded(
    tmp_path,
    *,
    action,
    shot,
    role,
    stage="adult",
    age=42,
    grounded_action=None,
):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=action,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
    )
    panel = PagePanelSpec(
        panel_id="crop",
        action=action,
        shot=shot,
        role=role,
        setting_ref="a quiet desk",
        characters=["Nia"],
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=action,
        action=grounded_action or action,
        setting="a quiet desk",
        timeline="present",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage=stage, age=age
            )
        },
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def inspection():
    return PixelInspection(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )


def test_object_detail_crop_hides_the_face_and_is_faceless(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=TOUCH,
        shot="extreme_close",
        role="detail",
        grounded_action="extreme_close; Nia: reaches to touch the sealed packet",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "keep faces out of frame" in prompt
    assert faceless_detail(panel.shot_decision.action)
    issues = inventory_issues(
        panel.shot_decision,
        [VisiblePerson(name="Nia", action="a hand rests on a sealed packet")],
        panel.shot_decision.action,
        inspection(),
    )
    assert "Nia: stage not confirmed" not in issues
    assert "Nia: age not observed" not in issues


def test_prompt_hide_cue_makes_review_faceless():
    hidden = (
        "extreme close-up (only the specified detail fills the frame); "
        "keep faces out of frame unless explicitly shown in the action; " + TOUCH
    )
    assert faceless_detail(hidden)


def test_faceless_detail_still_rejects_an_observed_stage_conflict():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    seen = VisiblePerson(apparent_stage="child", apparent_age=8)
    assert appearance_conflict(stated, seen, faceless=True) == "stage"


def test_reaction_face_close_up_keeps_the_face_in_frame(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=FACE,
        shot="extreme_close",
        role="reaction",
        stage="child",
        age=11,
        grounded_action="extreme_close; Nia: her face and closed lips",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "keep faces out of frame" not in lowered
    assert "stage: child" in lowered
    assert "child facial proportions" in lowered
    assert not faceless_detail(panel.shot_decision.action)


def test_expression_close_up_is_not_treated_as_faceless(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=CHILD_FACE,
        shot="extreme_close",
        role="reaction",
        stage="teen",
        age=15,
        grounded_action="extreme_close; Nia: looks toward the window, eyes wet",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "keep faces out of frame" not in prompt
    assert "teen facial proportions" in prompt
    assert not faceless_detail(panel.shot_decision.action)


def person(name, seen=1, blocking=None):
    return dict(
        name=name,
        seen=seen,
        life=[dict(at=seen, timeline="present", period="depicted", age=None)],
        blocking=blocking or [],
    )


def locate_row(panel_id, action, binding):
    return dict(
        panel_id=panel_id,
        first=1,
        last=1,
        timeline="present",
        visual_action=action,
        binding=binding,
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        return self.handler(name, payload, self)


def ground(tmp_path, span):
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
                        "people": [person("Nia", blocking=[dict(at=1, span=span)])],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state = AgentState(
        out_dir=str(tmp_path),
        source_text=WALK,
        chat_budget=40,
        require_grounding=True,
        characters=[CharacterAsset(name="Nia")],
    )
    asyncio.run(grounding.ground_shots(state, panels, StageChat(handler)))
    return panels[0].shot_decision


def test_overlapping_paraphrase_still_falls_back_to_the_cited_sentence(tmp_path):
    shot = ground(tmp_path, PARAPHRASE)
    assert shot.complete
    assert PARAPHRASE not in shot.action
    assert "walks along the path" in shot.action


def test_hallucinated_blocking_span_without_overlap_is_rejected(tmp_path):
    shot = ground(tmp_path, HALLUCINATED)
    assert not shot.complete
    assert "not verbatim" in (shot.disagreement or "")
