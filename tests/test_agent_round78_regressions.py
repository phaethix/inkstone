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
        source_text="然后点上一支雪茄。",
    )
    state.bible = {
        "the unknown woman": BibleCharacter(
            name="the unknown woman",
            role="narrator, author of the anonymous letter",
            gender="female",
            narrative_function="letter_writer",
        ),
        "the mother": BibleCharacter(
            name="the mother",
            role="the narrator's widowed mother",
            gender="female",
            narrative_function="parent",
        ),
        "John (the old servant)": BibleCharacter(
            name="John (the old servant)",
            role="the novelist's loyal, elderly servant",
            gender="male",
            narrative_function="servant",
        ),
        "the famous novelist": BibleCharacter(
            name="the famous novelist",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
        ),
        "famous novelist": BibleCharacter(
            name="famous novelist",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
        ),
        "the child": BibleCharacter(
            name="the child",
            role="the dead boy",
            gender="male",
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
    source: str = "",
    shot: str = "medium",
    complete: bool = True,
    disagreement: str = "",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        source_beat=source,
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=complete,
        timeline="past",
        action=action,
        setting=setting,
        source_beat=source,
        people=people,
        disagreement=disagreement,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_non_verbatim_blocking_does_not_leave_planned_panel_incomplete(tmp_path):
    state = _state(tmp_path)
    action = (
        "In the dim bedroom the mother sits on the worn sofa with the girl beside her, "
        "one hand gently on the girl's shoulder."
    )
    spec = _panel(
        state,
        "ch02_p2_03",
        action,
        ["the unknown woman@teen", "the mother@adult"],
        {},
        setting="The Mother's Room",
        source="她说的别的话我都没有听见。我突然眼前一黑。",
        complete=False,
        disagreement="people[1].blocking[0] at 84: not verbatim in the unquoted source",
    )
    spec.shot_decision.source_ids = [84]
    spec.shot_decision.binding = grounding.ShotBinding(
        narrator="the unknown woman",
        subjects=[
            grounding.ActionSubject(name="the unknown woman"),
            grounding.ActionSubject(name="the mother"),
        ],
    )
    assert grounding.repair_incomplete_bound_shot(state, spec)
    assert spec.shot_decision.complete
    assert "the unknown woman" in spec.shot_decision.people
    assert "the mother" in spec.shot_decision.people


def test_framed_memory_of_girl_is_not_staged_as_male_child(tmp_path):
    state = _state(tmp_path)
    action = (
        "a small framed memory of the child standing at a doorway, a young girl in a "
        "plain dress, the adult's hand resting on the doorframe, both still inside the "
        "remembered candlelit room"
    )
    spec = _panel(
        state,
        "p002d",
        action,
        ["the child@teen"],
        {
            "the child": PanelPerson(
                timeline="past", label="the child", gender="male", stage="teen", age=13
            )
        },
        setting="the woman's room",
        shot="wide",
    )
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["the child"].gender == "female"
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "gender: female" in prompt
    assert "framed memory picture" in prompt
    assert "do not draw a boy" in prompt
    assert "no motorcycle" not in prompt


def test_planned_cigar_smoke_keeps_the_cigar_visible(tmp_path):
    state = _state(tmp_path)
    action = (
        "he leans back slightly in the high-backed chair, eyes narrowed toward the letter, "
        "cigar smoke rising between his face and the page"
    )
    spec = _panel(
        state,
        "p001d",
        action,
        ["famous novelist@adult"],
        {
            "famous novelist": PanelPerson(
                timeline="present", label="famous novelist", gender="male", stage="adult"
            )
        },
        source="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。",
        shot="close",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "lit cigar is visible" in prompt
    assert "no floating smoke without a cigar" in prompt


def test_off_frame_girl_is_not_drawn_behind_novelist(tmp_path):
    state = _state(tmp_path)
    action = (
        "Close on the face: a soft, tender, slightly amused smile, eyes warm and deep, "
        "directed down toward the girl (off-frame); his hand is barely raised in a "
        "courteous half-bow."
    )
    spec = _panel(
        state,
        "ch02_p1_03",
        action,
        ["the famous novelist@adult", "the unknown woman@teen"],
        {
            "the famous novelist": PanelPerson(
                timeline="past", label="the famous novelist", gender="male", stage="adult"
            ),
            "the unknown woman": PanelPerson(
                timeline="past",
                label="the unknown woman",
                gender="female",
                stage="teen",
                outfit="dark plain dress, writing with a quill/pen",
            ),
        },
        setting="The Apartment's Front Entrance / Street",
        shot="close",
    )
    tools.ensure_shot(state, spec)
    assert "the unknown woman" not in spec.shot_decision.people
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "identity: person b" not in prompt
    assert "quill" not in prompt


def test_rug_doorway_keeps_girl_and_valet(tmp_path):
    state = _state(tmp_path)
    action = (
        "At the open doorway the elderly valet in dark livery strains, dragging the heavy "
        "rug; the small girl grips the other edge of the carpet, leaning in, her wide "
        "reverent face turned into the apartment."
    )
    spec = _panel(
        state,
        "ch02_p2_02",
        action,
        ["the unknown woman@child"],
        {
            "the unknown woman": PanelPerson(
                timeline="past", label="the unknown woman", gender="female", stage="child"
            )
        },
        setting="The Novelist's Apartment Interior",
    )
    tools.ensure_shot(state, spec)
    people = spec.shot_decision.people
    assert "the unknown woman" in people
    assert "John (the old servant)" in people
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "identity: person b" in prompt
    assert "not a tiny toddler" in prompt
