"""Round 81 regression tests: blank-paper missing-handwriting defect suppression,
cast-filtered supporting figures, modest floor outfit fidelity, and floor-level
lying close-up framing."""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, panel_review, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _base_state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "book.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1900-1910",
    )
    state.bible = {
        "R": BibleCharacter(
            name="R",
            role="famous novelist",
            gender="male",
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
        ),
        "Girl": BibleCharacter(
            name="Girl",
            role="narrator",
            gender="female",
            outfit_lock="thin plain cotton shift/dress",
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
    timeline: str = "past",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        timeline=timeline,
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=action,
        setting=setting,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_blank_paper_review_suppresses_drawn_completely_blank_letter_complaint():
    """When blank_paper=True is enforced, blank-letter complaints are suppressed."""
    shot = ShotDecision(
        action=(
            "The thick letter's first page lies open on the table; "
            "the rest of the page a scrawl of tight lines."
        ),
        setting="table with the open letter",
        blank_paper=True,
        people={
            "R": PanelPerson(
                timeline="present",
                stage="adult",
                age=41,
                label="R",
                gender="male",
                focus="hands",
            )
        },
    )
    inspection = panel_review.PixelInspection(
        cast_supported=True,
        action_matches=False,
        people_match=True,
        observations_match=False,
        defects=[
            "The letter page is drawn completely blank, while the grounded action "
            "states the open first page shows a scrawl of tight handwritten lines."
        ],
        readable_text=[],
    )
    visible = [
        panel_review.VisiblePerson(
            name="R",
            apparent_stage="adult",
            action="holding the open letter with both hands",
        )
    ]
    issues = panel_review.inventory_issues(
        shot,
        visible,
        "hands holding an open letter page on a wooden table",
        inspection,
    )
    assert issues == []
    assert inspection.action_matches is True
    assert inspection.observations_match is True


def test_singular_young_man_filtered_when_staged_male_adult_present():
    """Singular 'young man' refers to a staged male young adult, not an extra unnamed figure."""
    shot = ShotDecision(
        action="A young man in a formal suit steps lightly out of the carriage.",
        people={
            "R": PanelPerson(
                timeline="past",
                stage="adult",
                age=25,
                label="R",
                gender="male",
            ),
            "Girl": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="Girl",
                gender="female",
            ),
        },
    )
    assert tools._cast_filtered_supporting_figures(shot, shot.action) == ""
    group_action = "A group of young men and university students laugh in the hallway."
    assert "university students" in tools._cast_filtered_supporting_figures(shot, group_action)


def test_modest_floor_rule_preserves_stated_dress_instead_of_forcing_skirt(tmp_path: Path):
    """Floor-pose modesty rule must not contradict a character's stated dress/shift outfit."""
    state = _base_state(tmp_path)
    action = "In a dark cold hallway, Girl kneels low on the hard floor near a closed door."
    spec = _panel(
        state,
        "p2-2",
        action,
        ["Girl@teen"],
        {
            "Girl": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="Girl",
                gender="female",
                outfit="thin plain cotton shift/dress",
            )
        },
        setting="dark cold hallway",
        shot="medium",
    )
    prompt = tools.panel_prompt(state, spec)
    assert tools._MODEST_FLOOR_RULE in prompt
    assert "her stated dress or school skirt" in prompt.lower()
    assert "do not replace her stated dress with a separate blouse and skirt" in prompt.lower()


def test_floor_level_lying_closeup_uses_prone_framing_not_upright_head_and_shoulders(
    tmp_path: Path,
):
    """Floor-level lying close-ups must use prone framing, not upright head-and-shoulders."""
    state = _base_state(tmp_path)
    action = (
        "Floor-level close-up of Girl lying down, head turned toward the dark doorway, "
        "eyes open, hair pressed flat."
    )
    spec = _panel(
        state,
        "p2-3",
        action,
        ["Girl@teen"],
        {
            "Girl": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="Girl",
                gender="female",
                outfit="modest faded school-style dress",
            )
        },
        setting="dark cold hallway",
        shot="close",
    )
    prompt = tools.panel_prompt(state, spec)
    assert tools._LYING_FLOOR_CLOSEUP_RULE in prompt
    assert "tight head-and-shoulders / face framing" not in prompt.lower()
