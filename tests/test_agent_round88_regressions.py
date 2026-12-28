"""Round 88 regressions: named novelist retention, grounded youth girl promotion, peephole ECU."""

from __future__ import annotations

from core.agent import tools
from core.agent.grounding import ActionSubject, PanelPerson, ShotBinding, ShotDecision
from core.agent.state import AgentState, BibleCharacter
from core.schemas import CharacterAsset, PagePanelSpec


def _make_two_cast_state() -> AgentState:
    return AgentState(
        out_dir="out",
        characters=[
            CharacterAsset(name="R", role="被倾诉对象，著名作家"),
            CharacterAsset(name="陌生女人", role="来信者，母亲，已死"),
            CharacterAsset(name="十三岁女孩", role="陌生人的女儿，回忆视角"),
        ],
        bible={
            "R": BibleCharacter(
                name="R",
                role="被倾诉对象，著名作家",
                gender="male",
                narrative_function="letter_reader",
                aliases=["作家", "the writer", "novelist", "R"],
            ),
            "陌生女人": BibleCharacter(
                name="陌生女人",
                role="来信者，母亲，已死",
                gender="female",
                narrative_function="letter_writer",
                aliases=["narrator", "写信者", "陌生女人"],
            ),
            "十三岁女孩": BibleCharacter(
                name="十三岁女孩",
                role="陌生人的女儿，回忆视角",
                gender="female",
                narrative_function="child",
                aliases=["女儿", "小女孩", "十三岁女孩"],
                stage_outfits={"teen@past": "modest school dress"},
            ),
        },
    )


def test_drop_undepicted_male_novelist_keeps_named_novelist_in_action():
    state = _make_two_cast_state()
    action = (
        "On the suburban stairwell, R ascends two steps at a time in a crisp sport coat, "
        "cap in hand, his face lit and animated; the girl watches from the landing, "
        "mouth slightly open, struck by his youth and ease."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="suburban stairwell",
        source_beat="你穿着一身迷人的运动服，上楼的时候总是两级一步。",
        action=action,
        binding=ShotBinding(
            narrator="陌生女人",
            addressee="R",
            subjects=[ActionSubject(name="陌生女人"), ActionSubject(name="R")],
        ),
        people={
            "陌生女人": PanelPerson(
                timeline="past", stage="adult", label="陌生女人", gender="female"
            ),
            "R": PanelPerson(timeline="past", stage="adult", label="R", gender="male"),
        },
    )
    spec = PagePanelSpec(
        panel_id="p2-d",
        shot="medium",
        action=action,
        source_beat=shot.source_beat,
        characters=["陌生女人@adult", "R@adult"],
        timeline="past",
        shot_decision=shot,
    )

    dropped = tools._drop_undepicted_male_novelist(state, spec)
    assert dropped is False
    assert "R" in spec.shot_decision.people
    assert "陌生女人" in spec.shot_decision.people


def test_drop_undepicted_male_novelist_still_drops_absent_novelist():
    state = _make_two_cast_state()
    action = "The girl walks home from school along the quiet street, whispering to her classmate."
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="quiet street",
        source_beat="我和女同学一起放学回家。",
        action=action,
        people={
            "陌生女人": PanelPerson(
                timeline="past", stage="adult", label="陌生女人", gender="female"
            ),
            "R": PanelPerson(timeline="past", stage="adult", label="R", gender="male"),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1-x",
        shot="medium",
        action=action,
        source_beat=shot.source_beat,
        characters=["陌生女人@adult", "R@adult"],
        timeline="past",
        shot_decision=shot,
    )

    dropped = tools._drop_undepicted_male_novelist(state, spec)
    assert dropped is True
    assert "R" not in spec.shot_decision.people


def test_promote_grounded_person_evidence_replaces_ungrounded_narrator_with_teen_girl():
    state = _make_two_cast_state()
    action = (
        "At the building's front entrance, the writer jumps briskly from a small "
        "early-20th-century car; the teenage girl stands at the open door and steps "
        "forward, their paths almost colliding."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="front entrance",
        source_beat="你下了车想走进门去，我情不自禁地给你把门打开，我俩差点撞在一起。",
        action=action,
        person_evidence={
            "R": {"seen": "车刚停下，你就从车上一跃而下。"},
            "十三岁女孩": {"seen": "我情不自禁地给你把门打开，这样我就挡了你的道。"},
        },
        people={
            "R": PanelPerson(timeline="past", stage="adult", label="R", gender="male"),
            "陌生女人": PanelPerson(
                timeline="past", stage="adult", label="陌生女人", gender="female"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1b",
        shot="medium",
        action=action,
        source_beat=shot.source_beat,
        characters=["R@adult", "陌生女人@adult"],
        timeline="past",
        shot_decision=shot,
    )

    changed = tools._promote_grounded_person_evidence(state, spec)
    assert changed is True
    assert "十三岁女孩" in spec.shot_decision.people
    assert "陌生女人" not in spec.shot_decision.people
    assert "R" in spec.shot_decision.people
    assert spec.shot_decision.people["十三岁女孩"].stage == "teen"
    assert "十三岁女孩@teen" in spec.characters
    assert all(not c.startswith("陌生女人") for c in spec.characters)


def test_promote_grounded_person_evidence_keeps_mother_when_action_stages_mother():
    state = _make_two_cast_state()
    action = "The mother sits at the table speaking softly while the girl listens by the doorway."
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="dining room",
        source_beat="母亲在桌边轻声对我说话。",
        action=action,
        person_evidence={
            "十三岁女孩": {"seen": "我站在门边静静地听着。"},
        },
        people={
            "陌生女人": PanelPerson(
                timeline="past", stage="adult", label="陌生女人", gender="female"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p2m",
        shot="medium",
        action=action,
        source_beat=shot.source_beat,
        characters=["陌生女人@adult"],
        timeline="past",
        shot_decision=shot,
    )

    tools._promote_grounded_person_evidence(state, spec)
    assert "十三岁女孩" in spec.shot_decision.people
    assert "陌生女人" in spec.shot_decision.people


def test_extreme_closeup_peephole_eye_uses_peephole_rule_instead_of_face_portrait():
    action = (
        "The brass peephole as a small circular window; through it, the girl's eye "
        "pressed close, watching the door."
    )
    spec = PagePanelSpec(
        panel_id="p1d",
        shot="extreme_close",
        action=action,
        source_beat="在我们家的房门上面有一个小小的黄铜窥视孔。",
        characters=["十三岁女孩@teen"],
        timeline="past",
    )

    assert tools._extreme_closeup_kind(spec) == "peephole"
    prompt = (
        "tight close-up filling the frame with the specified eyes, face, "
        "or expression; keep the face in frame; no full-body person or portrait; "
        "do not pull back to a portrait crop. " + action
    )
    enforced = tools._enforce_extreme_closeup_prompt(prompt, spec)
    assert tools._ECU_PEEPHOLE_EYE_RULE in enforced
    assert tools._ECU_FACE_RULE not in enforced


def test_extreme_closeup_non_peephole_eye_still_uses_face_rule():
    action = "Her eyes widen in quiet shock as she reads the opening line."
    spec = PagePanelSpec(
        panel_id="p1e",
        shot="extreme_close",
        action=action,
        source_beat="她睁大眼睛读着信。",
        characters=["陌生女人@adult"],
        timeline="present",
    )

    assert tools._extreme_closeup_kind(spec) == "face"
    enforced = tools._enforce_extreme_closeup_prompt(action, spec)
    assert tools._ECU_FACE_RULE in enforced
