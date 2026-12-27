"""Round 85 regression tests: out-of-frame servants, visible beds, and wide-shot paper clauses."""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import action_supporting_figures
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1900-1910",
    )
    state.bible = {
        "作家": BibleCharacter(
            name="作家",
            role="protagonist; recipient of the letter",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock=(
                "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
            ),
        )
    }
    return state


def _panel(state: AgentState, action: str, setting: str) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id="ch01_p01_panel_01",
        shot="wide",
        role="establishing",
        action=action,
        characters=["作家@adult"],
        setting_ref=setting,
        timeline="present",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=action,
        setting=setting,
        people={
            "作家": PanelPerson(
                timeline="present",
                stage="adult",
                age=41,
                label="作家",
                gender="male",
                hair="neatly combed dark hair with grey at the temples",
                face="silver-rimmed glasses, neatly combed dark hair with grey at temples",
                outfit=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
            )
        },
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_out_of_frame_servant_is_not_an_authorized_supporting_figure():
    action = (
        "The writer stands in the doorway; the servant is just out of frame, "
        "and a narrow bed is visible beyond."
    )
    assert "servants" not in action_supporting_figures(action)
    visible = "The servant stands beside the tray of mail at the entry."
    assert "servants" in action_supporting_figures(visible)


def test_wide_establishing_shot_keeps_visible_bed_and_drops_blank_closeup_clause(tmp_path: Path):
    state = _state(tmp_path)
    action = (
        "The writer stands in the small suburban apartment doorway with a crumpled newspaper "
        "under one arm and a leather briefcase in the other; the worn wooden floor stretches "
        "past a narrow bed and a sparse wooden table; the servant is just out of frame."
    )
    spec = _panel(
        state,
        action,
        "small suburban apartment doorway, worn wooden floor, narrow bed, sparse wooden table",
    )
    prompt = tools.panel_prompt(state, spec)
    lowered = prompt.casefold()
    assert "may appear: servants" not in lowered
    assert "the bed is empty or out of view" not in lowered
    assert "plain blank unruled cream paper" not in lowered
    assert "not white or gray" not in lowered
