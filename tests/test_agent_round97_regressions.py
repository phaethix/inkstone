"""Round 97 regressions: placeholders, bed-child, camera we-see, role tokens, non-defect."""

from __future__ import annotations

from core.agent import grounding
from core.agent.panel_review import VisiblePerson, micro_detail_review_noise
from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import (
    _drop_ungrounded_undepicted_cast,
    _is_non_defect,
    _look_lock_issues,
    _with_bible_anchors,
)
from core.comic.visual_bible import is_placeholder_visual_text
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(era: str = "Vienna c. 1900-1910") -> AgentState:
    return AgentState(
        source_path="book.txt",
        out_dir="out",
        era=era,
    )


def test_round97_placeholder_visual_text_recognizes_field_sentinels_without_false_positives() -> (
    None
):
    placeholders = [
        "no outfit stated",
        "no stated wardrobe details",
        "hair not stated",
        "outfit not stated",
        "wardrobe not stated",
        "no stated hair details",
        "no clothing stated",
        "no stated outfit",
        "unknown — ' ' describes the dead son; not the mother",
    ]
    for text in placeholders:
        assert is_placeholder_visual_text(text) is True, text

    real_descriptions = [
        "no facial hair",
        "plain 1900s schoolgirl dress, no stated specifics",
        "dark hair (no new description given)",
        "a brown child's pinafore over a cream dress",
        "pale face; tired eyes; thin features of a 45-55-year-old woman",
        "silent expression",
    ]
    for text in real_descriptions:
        assert is_placeholder_visual_text(text) is False, text


def test_round97_with_bible_anchors_replaces_no_outfit_stated_and_skips_contradiction() -> None:
    state = _state()
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        gender="female",
        role="letter_writer / narrator (voice of the letter)",
        narrative_function="letter_writer",
        face_lock="pale face; tired eyes; thin features of a 45-55-year-old woman",
        outfit_lock="no outfit stated",
        stage_outfits={"adult@present": "no outfit stated"},
        stage_hair={"adult@present": "hair not stated"},
        stage_faces={"adult@present": "unknown — ' ' describes the dead son; not the mother"},
    )
    person = PanelPerson(
        label="陌生女人",
        gender="female",
        stage="adult",
        timeline="liminal",
        outfit="no outfit stated",
        hair="hair not stated",
    )
    anchored = _with_bible_anchors(state, "陌生女人", person, sole=True)
    assert anchored.outfit and not is_placeholder_visual_text(anchored.outfit)
    assert not is_placeholder_visual_text(anchored.face)
    assert "describes the dead son" not in anchored.face
    assert anchored.hair == ""

    shot = ShotDecision(
        grounded=True,
        action=(
            "Close-up of a dim room: the woman sits at a low table beside a candle and blank paper."
        ),
        people={"陌生女人": person},
    )
    spec = PagePanelSpec(
        panel_id="ch1_p02_s03",
        shot="close",
        action=shot.action,
        characters=["陌生女人@adult"],
        shot_decision=shot,
    )
    observed = [
        VisiblePerson(
            name="陌生女人",
            apparent_stage="adult",
            outfit="Dark buttoned front jacket or dress with a high white lace collar",
            action="Sitting at a low table with one hand on a blank sheet of paper",
        )
    ]
    issues = _look_lock_issues(state, shot, observed, spec)
    assert not any("visible outfit contradicts the stated outfit" in item for item in issues), (
        issues
    )


def test_round97_drop_ungrounded_cast_keeps_bed_child_for_small_body_beneath_linen() -> None:
    state = _state()
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        gender="female",
        role="letter_writer",
        narrative_function="letter_writer",
    )
    state.bible["儿子"] = BibleCharacter(
        name="儿子",
        gender="male",
        role="dead child / son",
        narrative_function="child",
    )
    action = (
        "A small, dim room: a narrow child's bed with a small body beneath white linen, "
        "four lit candles at the corners; a woman sits at a low table "
        "with a candle and a thick manuscript"
    )
    shot = ShotDecision(
        grounded=True,
        action=action,
        people={
            "陌生女人": PanelPerson(
                label="陌生女人", gender="female", stage="adult", timeline="liminal"
            ),
            "儿子": PanelPerson(label="儿子", gender="male", stage="child", timeline="liminal"),
        },
        person_evidence={"陌生女人": {"seen": "a woman sits at a low table"}},
    )
    spec = PagePanelSpec(
        panel_id="ch1_p02_s01",
        shot="wide",
        action=action,
        characters=["陌生女人@adult", "儿子@child"],
        shot_decision=shot,
    )
    _drop_ungrounded_undepicted_cast(state, spec)
    assert "儿子" in shot.people
    assert "陌生女人" in shot.people


def test_round97_we_see_camera_pov_and_letter_writer_role_do_not_keep_unmentioned_cast() -> None:
    action = (
        "Over the girl's shoulder we see the writer pausing in the doorway, half-smiling; "
        "his gaze lands on her, warm and soft; the girl's hand is flat on the door, "
        "caught in the block between them."
    )
    assert grounding._joint_presence(action) is False
    assert grounding._joint_presence("We walk home together through the courtyard.") is True

    state = _state()
    state.bible["十三岁的女孩"] = BibleCharacter(
        name="十三岁的女孩",
        gender="female",
        role="first-person narrator at age 13",
        narrative_function="child",
    )
    state.bible["著名小说家"] = BibleCharacter(
        name="著名小说家",
        gender="male",
        role="letter_reader / protagonist",
        narrative_function="letter_reader",
        aliases=["writer", "the writer", "novelist"],
    )
    state.bible["女同学"] = BibleCharacter(
        name="女同学",
        gender="female",
        role="adolescent schoolgirl classmate",
        narrative_function="extra",
    )
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        gender="female",
        role="letter_writer / narrator (voice of the letter)",
        narrative_function="letter_writer",
    )
    shot = ShotDecision(
        grounded=True,
        action=action,
        people={
            "十三岁的女孩": PanelPerson(
                label="十三岁的女孩", gender="female", stage="teen", timeline="past"
            ),
            "著名小说家": PanelPerson(
                label="著名小说家", gender="male", stage="adult", timeline="past"
            ),
            "女同学": PanelPerson(label="女同学", gender="female", stage="teen", timeline="past"),
            "陌生女人": PanelPerson(
                label="陌生女人", gender="female", stage="adult", timeline="present"
            ),
        },
        person_evidence={
            "十三岁的女孩": {"seen": "我情不自禁地给你把门打开"},
            "著名小说家": {"seen": "你看了我一眼，冲着我一笑"},
        },
    )
    spec = PagePanelSpec(
        panel_id="p1-c",
        shot="over_shoulder",
        action=action,
        characters=["著名小说家@adult", "十三岁的女孩@teen", "女同学@teen", "陌生女人@adult"],
        shot_decision=shot,
    )
    changed = _drop_ungrounded_undepicted_cast(state, spec)
    assert changed is True
    assert set(shot.people) == {"十三岁的女孩", "著名小说家"}


def test_round97_single_continuous_scene_affirmation_is_not_a_defect() -> None:
    note = "Image is a single continuous scene with no split panels."
    assert micro_detail_review_noise(note) is True
    assert _is_non_defect(note) is True
