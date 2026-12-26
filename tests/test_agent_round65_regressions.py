from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    action_depicts_unnamed_person,
    allowed_unnamed_people,
    inventory_issues,
)
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _base_state(tmp_path: Path) -> AgentState:
    return AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c.1900-1910",
    )


def test_round65_empty_cast_hallway_girl_allowed_in_prompt_and_review():
    action = (
        "childhood self, a small girl in a plain white blouse and dark skirt, "
        "stands in the narrow hallway between two doors; her back is to us. "
        "No other people are visible."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="The Building Where the Woman's Mother Lived",
        action=action,
        people={},
    )
    assert action_depicts_unnamed_person(action) is True
    assert allowed_unnamed_people(shot, action) == 1

    constraint = tools._people_constraint(shot, {}, action)
    assert "scenery only" not in constraint.casefold()
    assert "no people in the image" not in constraint.casefold()

    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    visible = [
        VisiblePerson(
            name="unknown",
            apparent_stage="child",
            apparent_age="child, roughly 6-8",
            action="standing still, back to the camera, in the hallway between two doors",
        )
    ]
    issues = inventory_issues(shot, visible, action, inspection)
    assert issues == []

    # True scenery-only panel must still stay scenery-only (0 allowed unnamed people)
    scenery_action = "An empty hallway between two unmarked wooden doors. No people are visible."
    scenery_shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Hallway",
        action=scenery_action,
        people={},
    )
    assert action_depicts_unnamed_person(scenery_action) is False
    assert allowed_unnamed_people(scenery_shot, scenery_action) == 0
    assert "scenery only" in tools._people_constraint(scenery_shot, {}, scenery_action).casefold()


def test_round65_no_paper_doorway_panel_ignores_false_positive_handwriting_defect():
    girl = PanelPerson(
        timeline="past",
        label="亲爱的",
        gender="female",
        stage="teen",
        age=13,
        hair="short straight dark bob",
        outfit="white blouse and dark pinafore skirt",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Cold doorway in the apartment hallway",
        action=(
            "The thirteen-year-old girl's face fills the frame, cheeks flushed red, "
            "eyes wide; her hand grips the doorframe wood, knuckles white."
        ),
        people={"亲爱的": girl},
        blank_paper=False,
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=False,
        people_match=True,
        observations_match=False,
        defects=["handwriting: no visible handwriting on paper or stationery"],
        readable_text=[],
    )
    visible = [
        VisiblePerson(
            name="亲爱的",
            apparent_stage="teen",
            apparent_age="13",
            action="crouching on the floor at the doorway, hand gripping the doorframe wood",
            outfit="white blouse, white apron skirt, dark satchel bag",
            face="youthful face with wide eyes, flushed cheeks",
            hair="short straight dark bob",
        )
    ]
    observed_action = (
        "close-up framing of a crouching girl at a doorway; her face fills much of the "
        "frame with wide flushed eyes, while her hand grips the wooden doorframe"
    )
    issues = inventory_issues(shot, visible, observed_action, inspection)
    assert issues == []


def test_round65_solo_watcher_peephole_pov_normalized_to_watcher_side(tmp_path):
    state = _base_state(tmp_path)
    state.bible = {
        "亲爱的": BibleCharacter(
            name="亲爱的",
            role="叙述者；十三岁女孩",
            gender="female",
            narrative_function="narrator",
        ),
        "他": BibleCharacter(
            name="他",
            role="beloved man in opposite apartment",
            gender="male",
        ),
    }
    girl = PanelPerson(
        timeline="past",
        label="亲爱的",
        gender="female",
        stage="teen",
        age=13,
        hair="short straight dark bob",
        outfit="school uniform",
    )
    mixed_action = (
        "Close view through the small round brass peephole: the man stands in his doorway "
        "across the hall, with a book visible on his desk beyond him; the girl's eye and "
        "eyebrow frame the round aperture at the bottom edge."
    )
    spec = PagePanelSpec(
        panel_id="ch02_p1_02",
        shot="close",
        action=mixed_action,
        characters=["亲爱的@teen"],
        setting_ref="Closed apartment door with a small brass peephole",
        timeline="past",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Closed apartment door with a small brass peephole",
        action=mixed_action,
        people={"亲爱的": girl},
    )
    spec.shot_decision = shot
    shot.inputs = grounding.fingerprint(state, spec, shot)

    changed = tools._normalize_solo_peephole_pov(state, spec)
    assert changed is True
    assert "peering intently through the small round brass peephole" in shot.action
    assert "the man stands" not in shot.action.casefold()
    assert "round aperture" not in shot.action.casefold()
    assert "no other person" in shot.action.casefold()


def test_round65_ots_rear_three_quarter_not_rejected_for_rigid_shoulder_occlusion():
    man = PanelPerson(
        timeline="past",
        label="他",
        gender="male",
        stage="adult",
        age=28,
        hair="short, dark, neatly styled",
        outfit="dark tailored suit jacket, white shirt collar",
    )
    girl = PanelPerson(
        timeline="past",
        label="亲爱的",
        gender="female",
        stage="teen",
        age=13,
        hair="short straight dark bob",
        outfit="white blouse with dark pinafore over a pleated skirt",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="At a large entryway, the doorway stands open",
        action=(
            "From behind the man's broad shoulder, the girl reaches out and pushes the "
            "doorway open; he looks down at her, his eyes soft, while her lips part in surprise."
        ),
        people={"他": man, "亲爱的": girl},
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=False,
        people_match=True,
        observations_match=False,
        defects=[
            "The over-the-shoulder framing is not achieved: the man is shown in full "
            "from behind/side rather than the viewer being positioned just behind his "
            "shoulder, so the intended foreground shoulder occlusion and intimate close "
            "framing are missing."
        ],
        readable_text=[],
    )
    visible = [
        VisiblePerson(
            name="他",
            apparent_stage="adult",
            apparent_age="20s-30s",
            action=(
                "standing from behind the shoulder, holding yellow travelling bag, "
                "gazing down at the girl"
            ),
            outfit="dark tailored suit jacket, white shirt collar",
            face="partial side view looking down toward the doorway",
            hair="short, dark, neatly styled",
        ),
        VisiblePerson(
            name="亲爱的",
            apparent_stage="teen",
            apparent_age="13-15",
            action="reaching out with both hands to push the doorway open",
            outfit="white blouse with dark pinafore over a pleated skirt",
            face="small youthful face, eyes wide and lips parted in surprise",
            hair="short straight dark bob",
        ),
    ]
    observed_action = (
        "Over-the-shoulder view from just behind the man's right shoulder; the man stands "
        "in the foreground holding a yellow travelling bag and looking down toward the "
        "doorway, while the girl in the doorway reaches out to push the door open."
    )
    issues = inventory_issues(shot, visible, observed_action, inspection)
    assert issues == []
