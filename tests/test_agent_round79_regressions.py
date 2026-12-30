from __future__ import annotations

from pathlib import Path

from core.agent import grounding, panel_review, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1890-1910",
        source_text="我站起身来，身上穿着校服，走到对面去找你。",
    )
    state.bible = {
        "作家": BibleCharacter(
            name="作家",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
        ),
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="narrator",
            gender="female",
            narrative_function="letter_writer",
            outfit_lock="white collared blouse under a dark pinafore school dress",
        ),
    }
    return state


def _panel(
    state: AgentState,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    *,
    setting: str = "",
    shot: str = "medium",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting=setting,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_single_person_over_shoulder_does_not_invite_second_character(tmp_path):
    state = _state(tmp_path)
    action = (
        "A closed letter fills most of the frame; beyond it the corridor is lit by a "
        "small warm light. At the far right edge a young girl's head is barely visible, "
        "her face lowered toward the letter."
    )
    spec = _panel(
        state,
        "p1a",
        action,
        ["陌生女人@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                outfit="white collared blouse under a dark pinafore school dress",
            )
        },
        setting="cold corridor",
        shot="over_shoulder",
    )
    assert panel_review.shot_accounts_for_staged_child(spec.shot_decision)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "looking toward the facing character" not in prompt
    assert "only one person in frame" in prompt
    assert "unnamed child or person" not in prompt


def test_extreme_close_hand_focus_teen_girl_uses_hands_only_and_forbids_boy(tmp_path):
    state = _state(tmp_path)
    action = (
        "Extreme close-up on the novelist's lower face and shoulder as he passes; "
        "the girl's hand on the door handle is visible in the lower corner of the frame."
    )
    spec = _panel(
        state,
        "p1d",
        action,
        ["作家@adult", "陌生女人@teen"],
        {
            "作家": PanelPerson(
                timeline="past",
                label="作家",
                gender="male",
                stage="adult",
                focus="lower face and shoulder",
            ),
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                focus="hand on the door handle",
                outfit="white collared blouse under a dark pinafore school dress",
            ),
        },
        setting="building door",
        shot="extreme_close",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "unnamed child or person" not in prompt
    assert "do not draw a boy, male child, or second face" in prompt
    assert "fair light european skin tone" in prompt


def test_closeup_arm_reaching_across_floor_skips_full_skirt_rule_and_keeps_tight_crop(tmp_path):
    state = _state(tmp_path)
    action = (
        "The girl's thin arm in her school pinafore stretches across the freezing "
        "corridor floor toward the door; her fingertip touches the brass button, "
        "the door behind still closed."
    )
    spec = _panel(
        state,
        "p2d",
        action,
        ["陌生女人@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                outfit="white collared blouse under a dark pinafore school dress",
            )
        },
        setting="corridor",
        shot="close",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "modest period clothing" not in prompt
    assert "cropped above the waist" in prompt


def test_hands_only_envelope_closeup_keeps_consistent_european_skin_tone(tmp_path):
    state = _state(tmp_path)
    action = "Hands only: he pinches a thick envelope between two fingers on the desk."
    spec = _panel(
        state,
        "u1-p1-b",
        action,
        ["作家@adult"],
        {
            "作家": PanelPerson(
                timeline="present",
                label="作家",
                gender="male",
                stage="adult",
                outfit="tailored brown tweed wool jacket over a collared shirt",
            )
        },
        setting="study desk",
        shot="close",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "hands only" in prompt
    assert "fair light european skin tone" in prompt
