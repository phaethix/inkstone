"""Round 61 regression tests: movers group, prop/micro-pose review, and inset garment guard."""

from __future__ import annotations

from core.agent import grounding
from core.agent.grounding import PanelPerson, ShotDecision
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    _inanimate_prop_cast_defect,
    _micro_pose_pressure_defect,
    inventory_issues,
    is_inanimate_prop,
)
from core.agent.panel_scene import camera_view, drawing_references
from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import _grounded_prompt, ensure_shot
from core.schemas import PagePanelSpec


def _base_state() -> AgentState:
    return AgentState(
        source_path="novel.txt",
        source_text="测试原文",
        out_dir="/tmp/inkstone-r61-test",
        era="Vienna c. 1900–1910",
        era_forbidden_wardrobe=["hoodies", "sneakers", "jeans", "T-shirts"],
        style_guide="manhua/comic style: clean black ink line art",
        bible={
            "the young girl": BibleCharacter(
                name="the young girl",
                gender="female",
                role="narrator",
                aliases=["girl", "narrator"],
            ),
            "the writer's unnamed housekeeper / butler": BibleCharacter(
                name="the writer's unnamed housekeeper / butler",
                gender="male",
                role="servant",
                aliases=["butler"],
            ),
        },
    )


def test_camera_view_drops_plural_background_movers_but_keeps_action_text() -> None:
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="the stairwell of the suburban apartment building",
        action=(
            "The thirteen-year-old girl stands barefoot on the corridor landing watching "
            "the old gray-haired butler guide movers carrying a Buddha statue up the stairwell."
        ),
        people={
            "movers": PanelPerson(
                label="movers",
                identity="identity: movers (unknown)",
                stage="teen",
                age=13,
                timeline="liminal",
            ),
            "the young girl": PanelPerson(
                label="the young girl",
                identity="identity: the young girl (female)",
                gender="female",
                stage="teen",
                age=13,
                outfit="a slate-blue blouse with a long dark skirt",
                timeline="liminal",
            ),
            "the writer's unnamed housekeeper / butler": PanelPerson(
                label="the writer's unnamed housekeeper / butler",
                identity="identity: butler (male)",
                gender="male",
                stage="elder",
                outfit="formal butler attire",
                timeline="liminal",
            ),
        },
    )
    view = camera_view(shot)
    assert "movers" not in view.people
    assert list(view.people.keys()) == [
        "the young girl",
        "the writer's unnamed housekeeper / butler",
    ]
    assert "guide movers carrying a Buddha statue" in view.action
    tags, neutral = drawing_references(_base_state(), view)
    assert tags["the young girl"] == "person A"
    assert "guide movers carrying a Buddha statue" in neutral(view.action)


def test_inanimate_prop_and_micro_pose_pressure_filtered_in_review() -> None:
    statue = VisiblePerson(
        name="small doll/figurine in the crate",
        action="sitting inside a wooden moving crate",
    )
    assert is_inanimate_prop(statue)
    assert _inanimate_prop_cast_defect(
        "Cast includes a small doll/figurine in the crate that is not part of the stated cast"
    )
    assert _micro_pose_pressure_defect(
        "Butler's hand does not rest lightly on a moving crate as described; "
        "it grips the crate firmly"
    )
    assert not _micro_pose_pressure_defect(
        "Girl is not barefoot as required by the action; she is wearing sneakers"
    )

    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="the stairwell",
        action=(
            "The girl watches the butler rest his hand lightly on a moving crate "
            "while movers carry a Buddha statue."
        ),
        people={
            "the young girl": PanelPerson(
                label="the young girl",
                gender="female",
                timeline="liminal",
                stage="teen",
                age=13,
                outfit="a slate-blue blouse with a long dark skirt",
            ),
            "the writer's unnamed housekeeper / butler": PanelPerson(
                label="the writer's unnamed housekeeper / butler",
                gender="male",
                timeline="liminal",
                stage="elder",
                outfit="formal butler attire",
            ),
        },
    )
    visible = [
        VisiblePerson(
            name="the young girl",
            apparent_stage="teen",
            apparent_age="13",
            outfit="slate-blue blouse with long dark skirt",
            action="standing barefoot watching",
        ),
        VisiblePerson(
            name="the writer's unnamed housekeeper / butler",
            apparent_stage="elder",
            apparent_age="65",
            outfit="formal butler attire",
            action="hand firmly on moving crate",
        ),
        statue,
    ]
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=False,
        readable_text=False,
        defects=[
            "Cast includes a small doll/figurine in the crate that is not part of the stated cast",
            (
                "Butler's hand does not rest lightly on a moving crate as described; "
                "it grips the crate firmly"
            ),
        ],
    )
    issues = inventory_issues(shot, visible, shot.action, inspection, state=_base_state())
    assert issues == []


def test_inset_barefoot_body_detail_preserves_clause_outfit_and_avoids_contradictory_framing() -> (
    None
):
    state = _base_state()
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="the girl's home doorway / cold floor",
        source_beat="躺在那里浑身都疼，我的两脚抽筋，蜷缩起来，我的两臂索索只抖。",
        action=(
            "Inset close-up: girl's bare feet drawn up, legs trembling, her thin arm pressed "
            "against her own chest; the square patch on her jumper visible at the top of "
            "the frame; cold floor texture below."
        ),
        people={
            "the young girl": PanelPerson(
                label="the young girl",
                identity="identity: the young girl (female)",
                gender="female",
                timeline="past",
                stage="teen",
                age=15,
                outfit="穿着thin plain cotton shift/dress",
            )
        },
        evidence={
            "the young girl": {
                "face": "unspecified",
                "hair": "unspecified",
                "outfit": "我穿着单薄的衣裳躺在冰冷的硬地板上",
            }
        },
    )
    spec = PagePanelSpec(
        panel_id="p3_d",
        role="detail",
        shape_hint="inset",
        shot="close",
        timeline="past",
        setting_ref="the writer's apartment (Vienna)",
        source_beat=shot.source_beat,
        action=shot.action,
        characters=["the young girl@teen"],
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    ensured = ensure_shot(state, spec)
    assert ensured.people["the young girl"].outfit == "thin plain cotton shift/dress"
    assert "jumper" not in ensured.action.casefold()

    prompt = _grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "bare feet drawn up" in lowered
    assert "outfit: thin plain cotton shift/dress" in lowered
    assert "穿着" not in prompt
    assert "square patch on her jumper" not in lowered
    assert "hands only, no face, hair, or outfit portrait" not in lowered
    assert "tight head-and-shoulders / face framing" not in lowered
    assert "ribbed-cuff knit jumpers" in lowered
