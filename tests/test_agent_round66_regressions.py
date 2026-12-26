from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    action_stages_unnamed_companion,
    allowed_unnamed_people,
    inventory_issues,
)
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c.1900-1910",
    )
    state.bible = {
        "The Woman": BibleCharacter(name="The Woman", role="narrator", gender="female"),
        "r": BibleCharacter(name="r", role="novelist", gender="male"),
        "Old John": BibleCharacter(name="Old John", role="servant", gender="male"),
    }
    return state


def test_staged_unnamed_child_beside_named_adult_is_allowed():
    action = (
        "The Woman sits rigid on a hard chair beside a narrow child's bed, "
        "four candles burning at the corners, her eyes closed, her hand resting "
        "on a cold towel above the child's forehead."
    )
    woman = PanelPerson(
        timeline="present",
        label="The Woman",
        gender="female",
        stage="adult",
        outfit="dark mourning dress",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        setting="The Woman's room",
        action=action,
        people={"The Woman": woman},
    )
    assert action_stages_unnamed_companion(action) is True
    assert allowed_unnamed_people(shot, action) >= 1
    constraint = tools._people_constraint(shot, {"The Woman": "person A"}, action)
    assert "unnamed child" in constraint
    assert "no second face" not in constraint

    inspection = PixelInspection(
        cast_supported=False,
        action_matches=False,
        people_match=False,
        observations_match=False,
        defects=[
            "the child lying on the bed is an additional person not authorized by the decision",
            "Candle count/placement conflict: four candles on the side nightstands "
            "rather than at the bed corners.",
        ],
        readable_text=[],
    )
    visible = [
        VisiblePerson(name="The Woman", apparent_stage="adult", action="sitting beside the bed"),
        VisiblePerson(
            name="unknown",
            apparent_stage="child",
            action="lying motionless on the narrow child's bed",
        ),
    ]
    observed = (
        "A grieving adult woman leans over a narrow child's bed beside a sleeping child; "
        "four lit candles burn on the nightstands."
    )
    issues = inventory_issues(shot, visible, observed, inspection)
    joined = " ".join(issues).casefold()
    assert "additional person" not in joined
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert "candle" not in joined


def test_empty_childs_bed_does_not_authorize_an_extra_person():
    action = "The Woman stands alone beside an empty child's bed. No child is visible."
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=action,
        people={
            "The Woman": PanelPerson(
                timeline="past", label="The Woman", gender="female", stage="adult"
            )
        },
    )
    assert action_stages_unnamed_companion(action) is False
    assert allowed_unnamed_people(shot, action) == 0


def test_invisible_position_drops_unseen_cast_and_stage_tag(tmp_path):
    state = _state(tmp_path)
    action = (
        "r descends two stairs at a time in a bright sports jacket, cap held in one hand, "
        "his face turned down toward The Woman@teen's invisible position; "
        "Old John stands rigid and attentive beside him."
    )
    spec = PagePanelSpec(
        panel_id="p02_p4",
        shot="low_angle",
        action=action,
        characters=["r@adult", "Old John@elder", "The Woman@teen"],
        setting_ref="r's Apartment",
        timeline="past",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="r's Apartment",
        action=action,
        people={
            "r": PanelPerson(timeline="past", label="r", gender="male", stage="adult"),
            "Old John": PanelPerson(
                timeline="past", label="Old John", gender="male", stage="elder"
            ),
            "The Woman": PanelPerson(
                timeline="past", label="The Woman", gender="female", stage="teen"
            ),
        },
    )
    spec.shot_decision = shot
    shot.inputs = grounding.fingerprint(state, spec, shot)
    changed = tools._drop_explicitly_invisible_cast(state, spec)
    assert changed is True
    assert "The Woman" not in shot.people
    assert "r" in shot.people and "Old John" in shot.people
    assert "@teen" not in (shot.action or "")
    assert "The Woman" not in (shot.action or "")
    assert "toward a point outside the frame" in (shot.action or "")


def test_bright_sports_jacket_rewrites_to_period_outing_jacket():
    rewritten = tools._rewrite_period_sport_coat(
        "r descends in a bright sports jacket",
        "Vienna c.1900-1910",
    )
    assert "sports jacket" not in rewritten.casefold()
    assert "bright" not in rewritten.casefold()
    assert "outing jacket" in rewritten.casefold()
    jacket = tools._rewrite_period_sport_coat("a light sport jacket", "Vienna c.1900-1910")
    assert "sport jacket" not in jacket.casefold()
