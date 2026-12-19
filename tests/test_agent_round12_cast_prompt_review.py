"""Cast lock, wordless prompt framing, matched-stage age, and shot normalization."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

WRITER = "Nia (the writer)"
COURIER = "Lio (the courier)"
ACTION = "The writer leans back in a chair; Mara stands nearby holding a tray."


def grounded(tmp_path, *, action, shot, people, characters, source=None):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source or action,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=characters,
    )
    panel = PagePanelSpec(
        panel_id="room",
        action=action,
        shot=shot,
        setting_ref="an indoor sitting room",
        characters=[card.name for card in characters],
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source or action,
        action=action,
        setting="an indoor sitting room",
        timeline="present",
        people=people,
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


def test_action_named_planned_character_is_kept_in_the_cast_lock(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=ACTION,
        shot="medium",
        people={
            WRITER: PanelPerson(
                timeline="present", label=WRITER, gender="female", stage="adult", age=41
            )
        },
        characters=[
            CharacterAsset(name=WRITER, role="writer"),
            CharacterAsset(name=COURIER, role="courier", aliases=["Mara"]),
        ],
    )
    prompt = tools.panel_prompt(state, panel)
    people = panel.shot_decision.people
    assert COURIER in people
    lowered = prompt.casefold()
    assert "the only people in the image are: person a." not in lowered
    assert "person a, person b" in lowered
    assert "stands nearby holding a tray" in lowered


def test_default_prompt_uses_positive_wordless_framing(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia sits at the desk.",
        shot="medium",
        people={
            "Nia": PanelPerson(timeline="present", label="Nia", gender="female", stage="adult")
        },
        characters=[CharacterAsset(name="Nia")],
        source="她坐在书桌前。",
    )
    state.era = "清末民初"
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "wordless" in prompt
    assert "plain unadorned walls" in prompt
    assert "wordless" in prompt and "no text" in prompt
    for banned in (
        "door plaques",
        "cjk-style",
        "brush strokes",
        "headlines",
        "architectural fixtures",
    ):
        assert banned not in prompt


def test_matched_stage_does_not_reject_a_missing_numeric_age():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="Nia sits at the desk.",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="adult", age=41
            )
        },
    )
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="Nia", apparent_stage="adult", apparent_age=None)],
        shot.action,
        inspection(),
    )
    assert "Nia: age not observed" not in issues
    assert "Nia: stage not confirmed" not in issues


def test_contradictory_observed_age_is_still_rejected():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="Nia sits at the desk.",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="adult", age=41
            )
        },
    )
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="Nia", apparent_stage="child", apparent_age=8)],
        shot.action,
        inspection(),
    )
    assert any("contradicts" in issue or "stage" in issue for issue in issues)

    same_stage = inventory_issues(
        shot,
        [VisiblePerson(name="Nia", apparent_stage="adult", apparent_age=8)],
        shot.action,
        inspection(),
    )
    assert any("contradicts" in issue or "age" in issue for issue in same_stage)


def test_role_noun_and_unlisted_romanized_actor_stay_in_the_cast(tmp_path):
    writer = "Rin"
    courier = "Pell"
    action = "The writer leans back in a chair; Mara stands nearby holding a tray."
    state, panel = grounded(
        tmp_path,
        action=action,
        shot="medium",
        people={
            writer: PanelPerson(
                timeline="present", label=writer, gender="female", stage="adult", age=41
            )
        },
        characters=[
            CharacterAsset(name=writer, role="novelist"),
            CharacterAsset(name=courier, role="courier"),
        ],
    )
    prompt = tools.panel_prompt(state, panel)
    assert courier in panel.shot_decision.people
    lowered = prompt.casefold()
    assert "person a, person b" in lowered
    assert "stands nearby holding a tray" in lowered
    assert "the only people in the image are: person a." not in lowered


def test_compound_shot_emits_one_primary_framing(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia sits at the desk.",
        shot="close,close",
        people={
            "Nia": PanelPerson(timeline="present", label="Nia", gender="female", stage="adult")
        },
        characters=[CharacterAsset(name="Nia")],
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert prompt.count("close-up shot (tight crop on the subject, background secondary)") == 1

    state, panel = grounded(
        tmp_path,
        action="Nia sits at the desk.",
        shot="extreme_wide, wide",
        people={
            "Nia": PanelPerson(timeline="present", label="Nia", gender="female", stage="adult")
        },
        characters=[CharacterAsset(name="Nia")],
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "extreme wide shot" in prompt
    assert prompt.count("wide shot") == 1

    state, panel = grounded(
        tmp_path,
        action="Nia sits at the desk.",
        shot="close, over_shoulder",
        people={
            "Nia": PanelPerson(timeline="present", label="Nia", gender="female", stage="adult")
        },
        characters=[CharacterAsset(name="Nia")],
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert prompt.count("close-up shot (tight crop on the subject, background secondary)") == 1
    assert prompt.count("over-the-shoulder shot") == 1
