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
        era="Vienna c. 1900-1910",
        source_text="你穿着一身迷人的运动服。",
    )
    state.bible = {
        "r": BibleCharacter(
            name="r",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
        ),
        "我": BibleCharacter(
            name="我",
            role="narrator",
            gender="female",
            narrative_function="letter_writer",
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


def test_moving_verb_does_not_inject_furniture_movers_or_unplanned_hat(tmp_path):
    state = _state(tmp_path)
    action = (
        "r in attractive sportswear appears at the top of the stairs, moving quickly "
        "and gracefully; the young girl at the far end of the corridor stands frozen."
    )
    spec = _panel(
        state,
        "ch1_p02_p4",
        action,
        ["r@adult", "我@child"],
        {
            "r": PanelPerson(timeline="past", label="r", gender="male", stage="adult"),
            "我": PanelPerson(timeline="past", label="我", gender="female", stage="child"),
        },
        setting="corridor / hallway doorway",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "period sportswear" in prompt
    assert "holds his hat in his hand" not in prompt
    assert "furniture wagon" not in prompt
    assert "the movers are ordinary working men" not in prompt


def test_actual_moving_van_still_injects_period_movers_rule(tmp_path):
    state = _state(tmp_path)
    action = "Outside the apartment, movers unload crates from a moving van on the street."
    spec = _panel(
        state,
        "movers_panel",
        action,
        ["我@child"],
        {"我": PanelPerson(timeline="past", label="我", gender="female", stage="child")},
        setting="apartment street",
        shot="wide",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "period horse-drawn furniture wagon" in prompt
    assert "ordinary working men" in prompt


def test_schoolmate_action_authorizes_extra_foreground_defect():
    action = (
        "A small early automobile stops at the curb; the writer steps down from the car. "
        "The girl stands at the gate beside her schoolmate, her hand moving to open the door."
    )
    defect = (
        "An extra foreground boy (brown vest/jacket, brown hair) is present who is not "
        "named or staged in the grounded action or decision; he is not a distant background extra"
    )
    assert panel_review.authorized_supporting_defect(defect, action)
    assert not panel_review.authorized_supporting_defect(
        defect, "The girl stands alone at the gate."
    )
