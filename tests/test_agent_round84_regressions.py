"""Round 84 regression tests: possessive-only cast pruning, review cigar sync,
and parent adult-stage protection against teen-age overrides."""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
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
        "F": BibleCharacter(
            name="F",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock="dark tailored suit",
        ),
        "the unknown woman": BibleCharacter(
            name="the unknown woman",
            role="narrator",
            gender="female",
            narrative_function="letter_writer",
        ),
        "the woman's mother": BibleCharacter(
            name="the woman's mother",
            role="the narrator's widowed mother",
            gender="female",
            narrative_function="parent",
            outfit_lock="long black mourning dress",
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
    shot: str = "medium",
    source_beat: str = "",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        source_beat=source_beat,
        characters=characters,
        setting_ref="bare corridor",
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting="bare corridor",
        source_beat=source_beat,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_possessive_only_owner_is_dropped_from_doorbell_and_floor_panels(tmp_path: Path):
    """A character named only in possessives like 'F's closed door' must not be staged."""
    state = _state(tmp_path)
    action = (
        "The girl lies on the bare floor beneath F's closed door, thin clothing visible; "
        "F's yellow bag rests just beyond the door threshold."
    )
    spec = _panel(
        state,
        "ch2-p2-d",
        action,
        ["the unknown woman@teen", "F@adult"],
        {
            "the unknown woman": PanelPerson(
                timeline="past", stage="teen", age=15, label="the unknown woman", gender="female"
            ),
            "F": PanelPerson(timeline="past", stage="adult", label="F", gender="male"),
        },
    )
    shot = tools.ensure_shot(state, spec)
    assert list(shot.people) == ["the unknown woman"]
    assert spec.characters == ["the unknown woman@teen"]


def test_unplanned_cigar_clause_stripped_when_cigar_does_not_belong(tmp_path: Path):
    """When _cigar_belongs is False, stripping unplanned cigar removes it from review text too."""
    state = _state(tmp_path)
    action = (
        "F holds the letter at arm's length; "
        "the room behind him is dark except the cigar's thin smoke."
    )
    spec = _panel(
        state,
        "p1n4",
        action,
        ["F@adult"],
        {"F": PanelPerson(timeline="present", stage="adult", label="F", gender="male")},
        source_beat="He read the first page of the unfamiliar letter in silence.",
    )
    assert tools._cigar_belongs(spec) is False
    cleaned = tools._strip_unplanned_cigar(action, "")
    assert "cigar" not in cleaned.casefold()
    assert "holds the letter" in cleaned.casefold()


def test_parent_role_is_not_overridden_to_teen_when_action_mentions_teen_girl(tmp_path: Path):
    """A parent character stays adult even if the action also mentions a thirteen-year-old."""
    state = _state(tmp_path)
    action = (
        "A slender thirteen-year-old girl stands in the corridor doorway; "
        "the mother in black mourning dress stands a few steps behind."
    )
    spec = _panel(
        state,
        "p2n3",
        action,
        ["the woman's mother@adult"],
        {
            "the woman's mother": PanelPerson(
                timeline="past",
                stage="adult",
                label="the woman's mother",
                gender="female",
                outfit="long black mourning dress",
            )
        },
    )
    shot = tools.ensure_shot(state, spec)
    assert shot.people["the woman's mother"].stage == "adult"
