"""Round 90 regression tests for tween shot-action and child-boundary stage compatibility."""

from __future__ import annotations

from core.agent import panel_review, tools
from core.agent.panel_review import PixelInspection, VisiblePerson, appearance_conflict
from core.agent.state import AgentState
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _child_woman() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        stage="child",
        age=None,
        label="Young Woman",
        identity="identity: Young Woman (female)",
        gender="female",
    )


def _adult_mother() -> PanelPerson:
    return PanelPerson(
        timeline="liminal",
        stage="adult",
        age=None,
        label="The Mother",
        identity="identity: The Mother (female)",
        gender="female",
        outfit="a black mourning dress",
    )


def test_action_stated_tween_age_allows_child_and_teen_observations() -> None:
    """When shot action states age 13 for a @child subject with age=None, 13 child/teen pass."""
    girl = _child_woman()
    mother = _adult_mother()
    action = (
        "Young Woman, age 13 and slender, stands at the apartment doorway, "
        "looking across the hallway; The Mother stands just behind her in a black mourning dress."
    )

    obs_child_13 = VisiblePerson(
        name="Young Woman",
        apparent_stage="child",
        apparent_age="13",
        action="standing at the doorway",
    )
    obs_teen_13 = VisiblePerson(
        name="Young Woman",
        apparent_stage="teen",
        apparent_age="13",
        action="standing at the doorway",
    )

    assert appearance_conflict(girl, obs_child_13, peers=[mother], action=action) == ""
    assert appearance_conflict(girl, obs_teen_13, peers=[mother], action=action) == ""
    assert panel_review.tween_stages_compatible(girl, "teen", peers=[mother], action=action)


def test_inventory_issues_and_confirms_stages_accept_action_tween_panel() -> None:
    """End-to-end inventory_issues and _inventory_confirms_stages accept a 13yo @child panel."""
    girl = _child_woman()
    mother = _adult_mother()
    action = (
        "Young Woman, age 13 and slender, stands at the doorway; "
        "The Mother stands just behind her in a black mourning dress."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={"Young Woman": girl, "The Mother": mother},
    )
    spec = PagePanelSpec(
        panel_id="p2c",
        shot="medium",
        action=action,
        characters=["Young Woman@child", "The Mother@adult"],
        timeline="past",
        shot_decision=shot,
    )
    state = AgentState(source_path="book.txt", out_dir="out")
    visible = [
        VisiblePerson(
            name="Young Woman",
            apparent_stage="teen",
            apparent_age="13",
            action="standing at the doorway",
        ),
        VisiblePerson(
            name="The Mother",
            apparent_stage="adult",
            apparent_age="35",
            action="standing behind her",
            outfit="black mourning dress",
        ),
    ]
    inspection = PixelInspection(
        observations_match=True,
        people_match=True,
        cast_supported=True,
        action_matches=True,
        defects=[],
        readable_text=[],
    )

    issues = panel_review.inventory_issues(shot, visible, action, inspection, state=state)
    assert not any("stage" in issue.casefold() for issue in issues), issues
    assert tools._inventory_confirms_stages(shot, visible, state, spec=spec)


def test_unaged_child_boundary_age_13_passes_only_when_reviewer_sees_child() -> None:
    """An un-aged @child with apparent_stage='child' and apparent_age='13' is not a conflict."""
    girl = _child_woman()
    mother = _adult_mother()

    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="child", apparent_age="13"),
            peers=[mother],
        )
        == ""
    )
    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="child", apparent_age="13-14"),
            peers=[mother],
        )
        == ""
    )
    # Without tween cues in the shot action, apparent_stage='teen' is still rejected.
    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="teen", apparent_age="13"),
            peers=[mother],
        )
        == "stage"
    )
    # Older teen or adult ages still conflict even if apparent_stage says child.
    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="child", apparent_age="16"),
            peers=[mother],
        )
        == "stage"
    )
    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="adult", apparent_age="25"),
            peers=[mother],
        )
        == "stage"
    )


def test_grounded_young_child_and_multi_young_peers_do_not_weaken_stage_checks() -> None:
    """Grounded young age=6 and non-tween young peers remain strictly rejected at teen/13."""
    young_child = PanelPerson(
        timeline="past",
        stage="child",
        age=6,
        label="Little Boy",
        identity="identity: Little Boy (male)",
        gender="male",
    )
    assert (
        appearance_conflict(
            young_child,
            VisiblePerson(name="Little Boy", apparent_stage="child", apparent_age="13"),
        )
        == "stage"
    )

    girl = _child_woman()
    boy_unaged = PanelPerson(
        timeline="past",
        stage="child",
        age=None,
        label="Boy",
        identity="identity: Boy (male)",
        gender="male",
    )
    action = "Young Woman, age 13, stands beside 6-year-old Boy in the doorway."
    assert (
        appearance_conflict(
            girl,
            VisiblePerson(name="Young Woman", apparent_stage="teen", apparent_age="13"),
            peers=[boy_unaged],
            action=action,
        )
        == ""
    )
    assert (
        appearance_conflict(
            boy_unaged,
            VisiblePerson(name="Boy", apparent_stage="teen", apparent_age="13"),
            peers=[girl],
            action=action,
        )
        == "stage"
    )
    # Adult cast drawn as child 13 still conflicts.
    assert (
        appearance_conflict(
            _adult_mother(),
            VisiblePerson(name="The Mother", apparent_stage="child", apparent_age="13"),
            action=action,
        )
        == "stage"
    )
