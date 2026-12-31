"""Unit tests for core.agent.render_contract (Phase 1 PanelContract refactor)."""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    VisiblePerson,
    action_supporting_figures,
    authorized_supporting_defect,
    is_action_supporting_figure,
)
from core.agent.panel_scene import camera_view
from core.agent.render_contract import (
    WRITTEN_UNREADABLE_INK_RULE,
    PanelContract,
    build_panel_contract,
    validate_prompt_consistency,
)
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _make_state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "story.txt"),
        source_text="Vienna apartment story.",
        out_dir=str(tmp_path),
        style_guide="clean black ink line art",
        era="Vienna c. 1900–1910",
    )
    state.bible["F. 到"] = BibleCharacter(
        name="F. 到",
        gender="male",
        face_lock="handsome man, expressive face",
        hair_lock="dark brown glossy hair",
        outfit_lock="charcoal morning coat over white shirt and dark trousers",
    )
    state.bible["酒鬼"] = BibleCharacter(
        name="酒鬼",
        gender="male",
        face_lock="rough stocky man",
        hair_lock="disheveled dark hair",
        outfit_lock="worn coarse clothing",
    )
    state.bible["母亲"] = BibleCharacter(
        name="母亲",
        gender="female",
        face_lock="pale tired woman",
        hair_lock="dark hair pinned back",
        outfit_lock="plain dark dress",
    )
    return state


def test_panel_contract_is_frozen_and_mutually_exclusive():
    contract = PanelContract(
        paper_surface="written_unreadable",
        bed_state="none",
        solo_corridor=False,
        has_action_supporting_figures=False,
        action_supporting_roles=(),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=True,
    )
    assert contract.is_written_paper is True
    assert contract.is_blank_paper is False
    assert contract.is_newspaper is False

    blank = PanelContract(
        paper_surface="blank",
        bed_state="none",
        solo_corridor=False,
        has_action_supporting_figures=False,
        action_supporting_roles=(),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=False,
    )
    assert blank.is_blank_paper is True
    assert blank.is_written_paper is False
    assert blank.is_newspaper is False


def test_r105_ch1_p1_panel_4_written_ots_no_blank_paper_no_person_b(tmp_path: Path):
    """Round 105 ch1_p1_panel_4: solo OTS written letter never emits blank paper or person B."""
    state = _make_state(tmp_path)
    action = (
        "Seen from behind F. 到's left shoulder, he holds the open letter at eye level; "
        "the first line of the script faces the viewer, his face lit by a table lamp, "
        "expression still"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="寓所",
        timeline="present",
        blank_paper=False,
        action=action,
        source_beat="他把信拿到手里来看。你，从来也没有认识过我的你啊！这句话写在顶头。",
        people={
            "F. 到": PanelPerson(
                timeline="present",
                stage="adult",
                age=41,
                label="F. 到",
                identity="identity: F. 到 (male)",
                gender="male",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p1_panel_4",
        role="story",
        shot="over_shoulder",
        characters=["F. 到@adult"],
        action=action,
        setting_ref="寓所",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )

    draw_contract = tools._panel_contract(state, spec, shot)
    review_contract = tools._panel_contract(state, spec, camera_view(shot))
    assert draw_contract == review_contract
    assert draw_contract.paper_surface == "written_unreadable"
    assert draw_contract.is_blank_paper is False
    assert draw_contract.is_written_paper is True
    assert draw_contract.cast_count == 1
    assert draw_contract.over_shoulder_solo is True

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "plain blank unruled cream paper" not in lowered
    assert "zero ink lines" not in lowered
    assert "zero handwriting" not in lowered
    assert "identity: person b" not in lowered
    assert "looking toward the facing character" not in lowered
    assert WRITTEN_UNREADABLE_INK_RULE in prompt
    assert validate_prompt_consistency(draw_contract, prompt) == []


def test_r105_ch1_p2_panel_2_police_arrest_not_solo_corridor(tmp_path: Path):
    """Round 105 ch1_p2_panel_2: police hauling drunk away is NOT a solo corridor shot."""
    state = _make_state(tmp_path)
    action = (
        "The drunk is being hauled away by two uniformed police through the open doorway "
        "of his apartment; his face is twisted, one hand clutching his collar; "
        "the hallway floor is empty"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="公寓走廊，酒鬼家门口",
        timeline="past",
        blank_paper=False,
        action=action,
        source_beat="那个男人偷东西给抓了起来。",
        people={
            "酒鬼": PanelPerson(
                timeline="past",
                stage="adult",
                label="酒鬼",
                identity="identity: 酒鬼 (male, extra)",
                gender="male",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p2_panel_2",
        role="story",
        shot="medium",
        characters=["酒鬼@adult"],
        action=action,
        setting_ref="公寓走廊，酒鬼家门口",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )

    assert "police" in action_supporting_figures(action)
    assert is_action_supporting_figure(
        VisiblePerson(name="uniformed police officer", action="hauling the drunk away"),
        action,
    )
    assert authorized_supporting_defect("extra uniformed police officer in hallway", action)

    draw_contract = tools._panel_contract(state, spec, shot)
    review_contract = tools._panel_contract(state, spec, camera_view(shot))
    assert draw_contract == review_contract
    assert draw_contract.solo_corridor is False
    assert draw_contract.has_action_supporting_figures is True
    assert "police" in draw_contract.action_supporting_roles
    assert tools._solo_corridor_shot(spec, shot) is False

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "alone in the corridor" not in lowered
    assert "no second face or other person" not in lowered
    assert "the only people in the image are:" not in lowered
    assert "unnamed supporting figures described in the action may appear: police" in lowered
    assert validate_prompt_consistency(draw_contract, prompt) == []


def test_newspaper_prop_in_action_beats_source_beat_letter(tmp_path: Path):
    """A panel lifting a newspaper from mail must resolve to newspaper, not blank/written letter."""
    state = _make_state(tmp_path)
    action = (
        "F. 到 stands at the doorway of his suburban apartment, "
        "one hand lifting a newspaper from a stack of mail on a silver tray"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="suburban apartment doorway",
        timeline="present",
        blank_paper=False,
        action=action,
        source_beat="仆人递上托盘，上面有报纸和一封陌生的厚信。",
        people={
            "F. 到": PanelPerson(
                timeline="present", stage="adult", age=41, label="F. 到", gender="male"
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p1_panel_1",
        role="story",
        shot="medium",
        characters=["F. 到@adult"],
        action=action,
        setting_ref="suburban apartment doorway",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )
    contract = tools._panel_contract(state, spec, shot)
    assert contract.paper_surface == "newspaper"
    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "plain blank unruled cream paper" not in prompt.casefold()
    assert validate_prompt_consistency(contract, prompt) == []


def test_bed_state_occupied_vs_empty_mutual_exclusion(tmp_path: Path):
    """Occupied child's bed resolves to 'occupied' and never emits empty-bed rules."""
    state = _make_state(tmp_path)
    occupied_action = (
        "The mother sleeps beside the child's bed where the 8-year-old boy lies asleep"
    )
    occupied_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="dim bedroom with a child's bed",
        timeline="past",
        action=occupied_action,
        people={
            "母亲": PanelPerson(timeline="past", stage="adult", label="母亲", gender="female"),
            "男孩": PanelPerson(timeline="past", stage="child", age=8, label="男孩", gender="male"),
        },
    )
    occupied_spec = PagePanelSpec(
        panel_id="ch1_bed_occ",
        role="story",
        shot="medium",
        characters=["母亲@adult", "男孩@child"],
        action=occupied_action,
        setting_ref="dim bedroom with a child's bed",
        shot_decision=occupied_shot,
    )
    occ_contract = build_panel_contract(state, occupied_spec, occupied_shot)
    assert occ_contract.bed_state == "occupied"

    empty_action = "The mother stands alone in the bedroom looking toward the window"
    empty_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="small bedroom with a wooden bed",
        timeline="past",
        action=empty_action,
        people={
            "母亲": PanelPerson(timeline="past", stage="adult", label="母亲", gender="female"),
        },
    )
    empty_spec = PagePanelSpec(
        panel_id="ch1_bed_empty",
        role="story",
        shot="wide",
        characters=["母亲@adult"],
        action=empty_action,
        setting_ref="small bedroom with a wooden bed",
        shot_decision=empty_shot,
    )
    empty_contract = build_panel_contract(state, empty_spec, empty_shot, wide_or_establishing=True)
    assert empty_contract.bed_state == "empty_visible"


def test_validate_prompt_consistency_catches_all_contradiction_classes():
    """validate_prompt_consistency catches blank+written, solo+extras, bed, and cast conflicts."""
    written_ots = PanelContract(
        paper_surface="written_unreadable",
        bed_state="occupied",
        solo_corridor=False,
        has_action_supporting_figures=True,
        action_supporting_roles=("police",),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=True,
    )
    bad_prompt = (
        "identity: person A; male. identity: person B; female. "
        "the only people in the image are: person A. "
        "no second face or other person visible anywhere in the frame. "
        "looking toward the facing character. "
        "she is alone in the corridor. "
        "the bed is empty or out of view. "
        "plain blank unruled cream paper with an empty clean surface, zero ink lines."
    )
    violations = validate_prompt_consistency(written_ots, bad_prompt)
    assert len(violations) == 7
    assert any("paper_surface='written_unreadable'" in v for v in violations)
    assert any("solo_corridor=False" in v for v in violations)
    assert any("no second face or other person" in v for v in violations)
    assert any("the only people in the image are" in v for v in violations)
    assert any("bed_state='occupied'" in v for v in violations)
    assert any("cast_count=1" in v for v in violations)
    assert any("over_shoulder_solo=True" in v for v in violations)
