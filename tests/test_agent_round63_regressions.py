"""Round 63 regression tests: layout-page/deathbed guard, solo OTS cleanup, Girl clone collapse."""

from __future__ import annotations

from core.agent.grounding import (
    ActionSubject,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)
from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import (
    _blank_paper_mode,
    _camera_action,
    _collapse_narrator_clone_cast,
    _letter_eyes_closeup,
    _rebind_letter_narrator,
    _sanitize_panel_letter_action,
    _strip_dropped_cast_from_action,
    _strip_uncast_from_action,
    _strip_uncast_ots_framing,
    _strip_uncast_tags_and_absence,
    _unlettered_paper_closeup,
)
from core.schemas import PagePanelSpec


def _narrator_state() -> AgentState:
    return AgentState(
        out_dir="",
        bible={
            "Mysterious Woman": BibleCharacter(
                name="Mysterious Woman",
                role="narrator / sender of the letter",
                gender="female",
                narrative_function="letter_writer",
                stage_outfits={"teen@past": "school uniform with a patch on the left side"},
            ),
            "Famous Novelist": BibleCharacter(
                name="Famous Novelist",
                role="protagonist / recipient of the letter",
                gender="male",
                narrative_function="letter_reader",
                aliases=["novelist", "the writer", "作家"],
            ),
            "Mother": BibleCharacter(
                name="Mother",
                role="mother",
                gender="female",
            ),
            "Female Classmate": BibleCharacter(
                name="Female Classmate",
                role="classmate",
                gender="female",
            ),
        },
    )


def test_deathbed_inset_layout_page_does_not_trigger_blank_paper_or_letter_eyes() -> None:
    """Ch1 P2-2: layout page ref + closed eyes must not trigger blank paper or letter-eyes."""
    action = (
        "An inset framed panel, smaller and set inside the page's left edge: "
        "the narrow child's bed, the boy lying still with closed eyes and folded hands "
        "on the white shirt, four candles burning at the four corners. Solemn, quiet, no one moving"
    )
    shot = ShotDecision(
        grounded=True,
        action=action,
        setting="Child's Bedroom",
        people={
            "Dead Son": PanelPerson(
                label="Dead Son",
                timeline="liminal",
                gender="male",
                stage="child",
                outfit="white shirt",
            )
        },
        source_beat=(
            "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上；他的眼睛刚刚给合上了。"
        ),
    )
    spec = PagePanelSpec(
        panel_id="P2-2",
        role="action",
        shape_hint="inset",
        shot="close",
        action=action,
        setting_ref="Child's Bedroom",
        characters=["Dead Son@child"],
        source_beat=shot.source_beat,
        shot_decision=shot,
    )

    assert _unlettered_paper_closeup(spec) is False
    assert _blank_paper_mode(spec) is False
    assert _letter_eyes_closeup(spec, shot.action) is False
    assert _sanitize_panel_letter_action(spec) is False
    assert "blank unruled cream paper" not in spec.action
    assert "blank unruled cream paper" not in shot.action

    cam = _camera_action(spec, shot)
    assert "reader's surprised, softened eyes" not in cam
    assert "opened letter" not in cam


def test_real_letter_eyes_closeup_still_triggers() -> None:
    """Genuine close-up of the reader's surprised eyes over an opened letter still matches."""
    action = "Close-up of the reader's surprised eyes looking down at the opened letter page."
    shot = ShotDecision(
        grounded=True,
        action=action,
        setting="Study",
        people={
            "Famous Novelist": PanelPerson(
                label="Famous Novelist", timeline="present", gender="male", stage="adult"
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="P1-4",
        role="reaction",
        shot="close",
        action=action,
        setting_ref="Study",
        characters=["Famous Novelist@adult"],
        shot_decision=shot,
    )
    assert _letter_eyes_closeup(spec, shot.action) is True
    assert "reader's surprised, softened eyes" in _camera_action(spec, shot)


def test_solo_uncast_strip_removes_the_the_and_orphaned_ots_collision() -> None:
    """Ch2 ch02_p1_b: stripping uncast novelist leaves no 'the the' or collision prose."""
    state = _narrator_state()
    raw_action = (
        "From behind the Famous Novelist's shoulder, the young girl has pushed the front door open "
        "and now stands directly in the doorway path; "
        "the Famous Novelist's forward stride is broken, "
        "their torsos near-colliding, her hand still on the door handle."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=raw_action,
        setting="The Front Door",
        people={
            "Mysterious Woman": PanelPerson(
                label="Mysterious Woman", timeline="past", gender="female", stage="teen"
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch02_p1_b",
        role="action",
        shot="medium, over_shoulder",
        action=raw_action,
        setting_ref="The Front Door",
        characters=["Mysterious Woman@teen"],
        shot_decision=shot,
    )

    ots_cleaned = _strip_uncast_ots_framing(raw_action, {"Mysterious Woman"}, state)
    assert "the the" not in ots_cleaned.casefold()
    assert "shoulder" not in ots_cleaned.casefold()
    assert "near-colliding" not in ots_cleaned.casefold()
    assert "pushed the front door open" in ots_cleaned

    tag_cleaned = _strip_uncast_tags_and_absence(raw_action, ["Famous Novelist"], shot)
    assert "the the" not in tag_cleaned.casefold()
    assert "from behind the shoulder" not in tag_cleaned.casefold()
    assert "near-colliding" not in tag_cleaned.casefold()
    assert "forward stride is broken" not in tag_cleaned.casefold()
    assert "door handle" in tag_cleaned

    drop_cleaned = _strip_dropped_cast_from_action(raw_action, ["Famous Novelist"])
    assert "the the" not in drop_cleaned.casefold()

    solo_cleaned = _strip_uncast_from_action(
        state,
        spec,
        "From behind the the shoulder, the young girl has pushed the front door open; "
        "the the forward stride is broken, their torsos near-colliding, "
        "her hand still on the door handle.",
    )
    assert "the the" not in solo_cleaned.casefold()
    assert "shoulder" not in solo_cleaned.casefold()
    assert "near-colliding" not in solo_cleaned.casefold()
    assert "door handle" in solo_cleaned

    # Verify over_shoulder is dropped when _strip_uncast_ots_framing cleans a solo shot
    from core.agent.tools import _prune_unseen_panel_people

    assert _prune_unseen_panel_people(state, spec) is True
    assert "over_shoulder" not in spec.shot
    cam = _camera_action(spec, shot)
    assert "over-the-shoulder" not in cam.casefold()
    assert "medium shot" in cam.casefold()


def test_uncatalogued_girl_clone_collapses_into_narrator_and_preserves_outfit() -> None:
    """Ch2 ch02_p2_d: uncatalogued 'Girl' + 'Mysterious Woman' collapses to one teen narrator."""
    state = _narrator_state()
    action = (
        "Low angle from the doorway: the girl lies on the cold floor of the hallway, arms spread, "
        "waiting; her mother's figure sleeps on a camp bed behind her."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        setting="The Girl's Empty Apartment",
        people={
            "Girl": PanelPerson(
                label="Girl",
                timeline="past",
                gender="female",
                stage="teen",
                outfit="thin plain cotton shift/dress",
            ),
            "Mysterious Woman": PanelPerson(
                label="Mysterious Woman",
                timeline="past",
                gender="female",
                stage="teen",
                outfit="school uniform with a patch on the left side",
            ),
            "Mother": PanelPerson(
                label="Mother",
                timeline="past",
                gender="female",
                stage="adult",
                outfit="dark early-1900s dress",
            ),
        },
        person_evidence={
            "Girl": dict(
                seen="我穿着单薄的衣裳躺在冰冷的使人浑身作疼的硬地板上",
            ),
            "Mother": dict(
                seen="我妈刚躺下睡着",
            ),
        },
        binding=ShotBinding(
            narrator="Mysterious Woman",
            subjects=[
                ActionSubject(name="Girl"),
                ActionSubject(name="Mysterious Woman"),
                ActionSubject(name="Mother"),
            ],
        ),
    )
    spec = PagePanelSpec(
        panel_id="ch02_p2_d",
        role="action",
        shot="wide, low_angle",
        action=action,
        setting_ref="The Girl's Empty Apartment",
        characters=["Mysterious Woman@teen", "Girl@teen", "Mother@adult"],
        source_beat="我妈刚躺下睡着，我就轻手轻脚地溜到门道里，我穿着单薄的衣裳躺在冰冷的硬地板上。",
        timeline="past",
        shot_decision=shot,
    )

    changed = _collapse_narrator_clone_cast(state, spec)
    assert changed is True
    assert set(shot.people) == {"Mysterious Woman", "Mother"}
    assert "Girl" not in shot.people
    assert shot.people["Mysterious Woman"].outfit == "thin plain cotton shift/dress"
    assert "Mysterious Woman" in shot.person_evidence
    assert spec.characters == ["Mysterious Woman@teen", "Mother@adult"]


def test_rebind_letter_narrator_renames_uncatalogued_girl_instead_of_duplicating() -> None:
    """When only 'Girl' (with first-person evidence) is staged, rebind renames it to narrator."""
    state = _narrator_state()
    action = "The girl lies on the cold hallway floor waiting while her mother sleeps."
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        setting="Apartment",
        people={
            "Girl": PanelPerson(
                label="Girl",
                timeline="past",
                gender="female",
                stage="teen",
                outfit="thin plain cotton shift/dress",
            ),
            "Mother": PanelPerson(label="Mother", timeline="past", gender="female", stage="adult"),
        },
        person_evidence={
            "Girl": dict(seen="我穿着单薄的衣裳躺在冰冷的硬地板上"),
            "Mother": dict(seen="我妈刚躺下睡着"),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch02_p2_d",
        role="action",
        shot="wide",
        action=action,
        setting_ref="Apartment",
        characters=["Mysterious Woman@teen", "Mother@adult"],
        source_beat="我妈刚躺下睡着，我穿着单薄的衣裳躺在冰冷的硬地板上。",
        timeline="past",
        shot_decision=shot,
    )

    changed = _rebind_letter_narrator(state, spec)
    assert changed is True
    assert set(shot.people) == {"Mysterious Woman", "Mother"}
    assert shot.people["Mysterious Woman"].outfit == "thin plain cotton shift/dress"


def test_two_girl_classmate_scene_is_not_collapsed() -> None:
    """A genuine two-girl scene with Female Classmate must keep both girls."""
    state = _narrator_state()
    action = "Both girls walk home together along the street, whispering."
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        setting="Street",
        people={
            "Mysterious Woman": PanelPerson(
                label="Mysterious Woman", timeline="past", gender="female", stage="teen"
            ),
            "Female Classmate": PanelPerson(
                label="Female Classmate", timeline="past", gender="female", stage="teen"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch02_p1_c",
        role="action",
        shot="medium",
        action=action,
        setting_ref="Street",
        characters=["Mysterious Woman@teen", "Female Classmate@teen"],
        timeline="past",
        shot_decision=shot,
    )

    assert _collapse_narrator_clone_cast(state, spec) is False
    assert set(shot.people) == {"Mysterious Woman", "Female Classmate"}
