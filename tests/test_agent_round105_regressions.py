"""Round 105 regressions: planned bed child kept, adult narrator stage, blank-paper sheet."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

NARRATOR = "陌生女人"
BED_SOURCE = "我坐在一把硬椅子上睡了三四个钟头，就在这时候，死神把他夺走了。"
BED_ACTION = (
    "In the remembered scene, a woman sits slumped in a hard wooden chair beside a small "
    "child's bed; her head rests against the headboard, eyes closed, one hand still holding "
    "the child's small clenched hand."
)
EN_SETTING = "Beside a small child's bed in a dimly lit room."


def _narrator_state() -> AgentState:
    state = AgentState(
        source_path="letter.txt",
        source_text=BED_SOURCE,
        out_dir="out",
        era="Vienna c. 1890–1905",
        style_guide="manhua/comic style: clean black ink line art",
        image_budget=20,
        chat_budget=100,
        max_turns=50,
    )
    row = BibleCharacter(
        name=NARRATOR,
        role="anonymous letter-writer; the narrator of the letter",
        gender="female",
        narrative_function="letter_writer",
        aliases=["narrator", "叙述者"],
        outfit_lock="a slate-blue blouse with a long dark skirt",
        stage_faces={"child@past": "生性腼腆、胆怯羞涩的女孩子"},
    )
    state.bible[row.name] = row
    state.characters.append(CharacterAsset(name=row.name, role=row.role))
    return state


def _bed_panel(setting: str) -> PagePanelSpec:
    woman = PanelPerson(timeline="past", stage="adult", label=NARRATOR, gender="female")
    boy = PanelPerson(timeline="past", stage="child", label="boy", gender="male")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_beat=BED_SOURCE,
        action=BED_ACTION,
        setting=setting,
        people={NARRATOR: woman, "boy": boy},
        person_evidence={NARRATOR: {"seen": BED_SOURCE}, "孩子": {"seen": BED_SOURCE}},
        binding=ShotBinding(
            narrator=NARRATOR,
            subjects=[
                ActionSubject(name=NARRATOR, reference="narrator", gender="female"),
                ActionSubject(name="boy", reference="other"),
            ],
        ),
    )
    spec = PagePanelSpec(
        panel_id="bed-vigil",
        role="action",
        shot="wide",
        action=BED_ACTION,
        source_beat=BED_SOURCE,
        setting_ref=setting,
        characters=[f"{NARRATOR}@adult", "boy@child"],
        timeline="past",
        shot_decision=shot,
        resolved_cast={NARRATOR: woman.model_copy(deep=True), "boy": boy.model_copy(deep=True)},
    )
    return spec


def _ground(state: AgentState, spec: PagePanelSpec) -> None:
    assert spec.shot_decision is not None
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)


def test_english_child_bed_keeps_planned_boy_and_adult_narrator() -> None:
    """Translated 儿童床 ('child's bed') must not drop the planned boy or juvenilize the mother."""
    state = _narrator_state()
    spec = _bed_panel(EN_SETTING)
    _ground(state, spec)
    prompt = tools.panel_prompt(state, spec)
    shot = spec.shot_decision
    assert shot is not None
    assert "boy" in shot.people
    assert shot.people[NARRATOR].stage == "adult"
    assert "person B" in prompt
    assert "the only people in the image are: person A, person B" in prompt
    assert "stage: child; outfit: a slate-blue blouse" not in prompt
    assert "the bed stays empty" not in prompt
    assert "no second person lying on the bed" not in prompt


def test_chinese_child_bed_setting_still_keeps_planned_boy() -> None:
    state = _narrator_state()
    spec = _bed_panel("儿童床边; " + BED_SOURCE)
    _ground(state, spec)
    prompt = tools.panel_prompt(state, spec)
    shot = spec.shot_decision
    assert shot is not None
    assert set(shot.people) == {NARRATOR, "boy"}
    assert shot.people[NARRATOR].stage == "adult"
    assert "person B" in prompt


def test_small_childs_bed_is_not_an_explicit_child_stage_cue() -> None:
    assert tools._EXPLICIT_CHILD_ACTION.search("beside a small child's bed") is None
    assert tools._EXPLICIT_CHILD_ACTION.search("a small child sleeps") is not None


def test_english_possessive_child_cue_matches_bed_and_hand_only() -> None:
    cue = tools._EN_CHILD_POSSESSIVE_STAGE
    assert cue.search("beside a small child's bed")
    assert cue.search("holding the child's small clenched hand")
    assert cue.search("a narrow child's bed")
    assert not cue.search("a child walks in the street")


def _paper_panel(action: str, shot_kind: str = "close") -> PagePanelSpec:
    person = PanelPerson(timeline="present", stage="adult", label=NARRATOR, gender="female")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=action,
        setting="Candlelit interior at night, a bed visible in the background.",
        source_beat="我知道，我知道，我的儿子昨天死了",
        people={NARRATOR: person},
    )
    return PagePanelSpec(
        panel_id="paper-close",
        role="dialogue",
        shot=shot_kind,
        action=action,
        setting_ref=shot.setting,
        source_beat=shot.source_beat,
        characters=[f"{NARRATOR}@adult"],
        timeline="present",
        shot_decision=shot,
        resolved_cast={NARRATOR: person.model_copy(deep=True)},
    )


def test_blank_paper_prompt_does_not_request_grain_creases_or_shadow_lines() -> None:
    state = _narrator_state()
    spec = _paper_panel(
        "A woman's face is half-lit by candlelight; she averts her gaze away from the bed; "
        "Her lips part slightly, silently mouthing; In the foreground: a plain, blank, unruled "
        "sheet of cream paper with a clean, empty surface, no handwriting, no ink lines, "
        "no printed letters."
    )
    _ground(state, spec)
    prompt = tools.panel_prompt(state, spec)
    assert tools._blank_paper_mode(spec)
    assert "subtle paper grain" not in prompt
    assert "faint creases" not in prompt
    assert "soft shadow along at least one edge" not in prompt
    assert "no grain lines, no creases, no hatching and no shadow lines" in prompt
    assert "zero handwriting, zero ink lines, zero printed letters" in prompt


def test_negated_handwriting_mentions_do_not_leave_dangling_no() -> None:
    text = (
        "In the foreground: a plain, blank, unruled sheet of cream paper with a clean, empty "
        "surface, no handwriting, no ink lines, no printed letters."
    )
    reviewed = tools._blank_paper_review_text(text)
    assert "no handwriting, no ink lines, no printed letters" in reviewed
    assert "no ," not in reviewed
    rewritten = tools._blank_unlettered_paper_action(text)
    assert "no ," not in rewritten
    # Positive handwriting demands are still stripped.
    assert "handwriting" not in tools._blank_paper_review_text("the page shows handwriting")
