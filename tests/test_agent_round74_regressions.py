from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision

_BLANK = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
)


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1900-1910",
        source_text="我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。",
    )
    state.bible = {
        "the letter-writer": BibleCharacter(
            name="the letter-writer",
            role="the widow's grown daughter who lived opposite R as a girl",
            gender="female",
            narrative_function="letter_writer",
            aliases=["narrator", "陌生女人", "the girl"],
            stage_outfits={
                "teen@past": "simple dark school dress",
                "adult@present": "mourning clothes, dark simple dress, high collar",
            },
        ),
        "the dead boy": BibleCharacter(
            name="the dead boy",
            role="the letter-writer's only child",
            gender="male",
            narrative_function="letter_writer",
            aliases=["the boy"],
        ),
        "R": BibleCharacter(
            name="R",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            aliases=["novelist", "writer", "the writer"],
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
    timeline: str = "past",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        source_beat=source,
        timeline=timeline,
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=action,
        setting=setting,
        source_beat=source,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def _prompt(state: AgentState, spec: PagePanelSpec) -> str:
    return tools._grounded_prompt(state, spec, state.style_guide).casefold()


def test_bedside_memory_with_letter_and_eyes_is_not_letter_eyes(tmp_path):
    state = _state(tmp_path)
    action = (
        "An inset memory frame inside the present letter scene shows the woman at the "
        "boy's bedside; she holds his small twitching hands, a cold towel on his forehead, "
        f"and her eyes are shut in exhaustion {_BLANK}"
    )
    spec = _panel(
        state,
        "p2-4",
        action,
        ["the letter-writer@adult", "the dead boy@child"],
        {
            "the letter-writer": PanelPerson(
                timeline="present", label="the letter-writer", gender="female", stage="adult"
            ),
            "the dead boy": PanelPerson(
                timeline="past", label="the dead boy", gender="male", stage="child"
            ),
        },
        setting="bedside",
        shot="close",
        timeline="present",
    )
    prompt = _prompt(state, spec)
    assert not tools._letter_eyes_closeup(spec, spec.shot_decision.action)
    assert "reader's surprised" not in prompt
    assert "opened letter" not in prompt
    assert "blank unruled cream paper" not in prompt
    assert "unruled cream paper" not in prompt
    assert "completely blank" not in prompt


def test_real_letter_eyes_closeup_still_detected(tmp_path):
    state = _state(tmp_path)
    action = "Close-up of the reader's eyes looking down at the opened letter in his hands."
    spec = _panel(
        state,
        "p9-1",
        action,
        ["R@adult"],
        {"R": PanelPerson(timeline="present", label="R", gender="male", stage="adult")},
        shot="close",
        timeline="present",
    )
    assert tools._letter_eyes_closeup(spec, action)


def test_visible_first_line_letter_asks_for_ink_strokes_not_blank_paper(tmp_path):
    state = _state(tmp_path)
    action = (
        "The open letter fills the frame; the first line is visible at the top, and the "
        f"thumb rests near the paper's edge {_BLANK}"
    )
    spec = _panel(
        state,
        "p2-1",
        action,
        ["R@adult"],
        {"R": PanelPerson(timeline="liminal", label="R", gender="male", stage="adult")},
        setting="open letter fills the frame; the first handwritten line is visible at the top",
        shot="extreme_close",
        timeline="liminal",
    )
    prompt = _prompt(state, spec)
    assert tools._written_letter_page_closeup(spec)
    assert "blank unruled cream paper" not in prompt
    assert "completely blank" not in prompt
    assert "zero handwriting" not in prompt
    assert "dense dark handwritten ink lines and strokes" in prompt


def test_explicit_fifteen_overrides_adult_stage_to_teen(tmp_path):
    state = _state(tmp_path)
    action = (
        "Wide shot of the emptied apartment: bare walls, two canvas camp beds and packed "
        "crates; the fifteen-year-old girl in her school uniform kneels on the cold stone "
        "floor, looking out toward the door."
    )
    spec = _panel(
        state,
        "ch2_p2_a",
        action,
        ["the letter-writer@adult"],
        {
            "the letter-writer": PanelPerson(
                timeline="past",
                label="the letter-writer",
                gender="female",
                stage="adult",
                outfit="simple black mourning dress and headscarf",
            )
        },
        shot="high_angle",
    )
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["the letter-writer"].stage == "teen"
    assert "the letter-writer@teen" in spec.characters
    prompt = _prompt(state, spec)
    assert "stage: teen" in prompt


def test_candle_child_bed_vigil_stages_mourner_adult(tmp_path):
    state = _state(tmp_path)
    action = (
        "A dim room at night: a small wooden table holds a five candles , and in the "
        "background a narrow child's bed glows with four tall candles at its corners"
    )
    spec = _panel(
        state,
        "p2-2",
        action,
        ["the letter-writer@child"],
        {
            "the letter-writer": PanelPerson(
                timeline="past",
                label="the letter-writer",
                gender="female",
                stage="child",
                outfit="simple dark school dress or modest girl's clothing",
            )
        },
        setting=(
            "dim room at night; a small wooden table with a five candles in the foreground; "
            "in the background a narrow child's bed with four tall candles at its corners"
        ),
        source="我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。",
        shot="medium",
    )
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["the letter-writer"].stage == "adult"
    assert "the letter-writer@adult" in spec.characters


def test_object_extreme_closeup_excludes_face_and_body(tmp_path):
    state = _state(tmp_path)
    action = (
        "Extreme close-up: the girl's single finger pressing the doorbell; the door stays "
        "shut, cold light under the door, her face half-hidden in shadow in the lower corner."
    )
    spec = _panel(
        state,
        "ch2_p2_c",
        action,
        ["the letter-writer@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            )
        },
        setting="closed door",
        shot="extreme_close",
    )
    prompt = _prompt(state, spec)
    assert tools._extreme_closeup_kind(spec) == "object"
    assert "macro extreme close-up" in prompt
    assert "only with the hand or finger and the object" in prompt
    assert "head-and-shoulders / face framing" not in prompt
    assert "cropped above the waist" not in prompt
    assert "filling the frame with the specified eyes, face, or expression" not in prompt


def test_face_extreme_closeup_is_tight_face_crop(tmp_path):
    state = _state(tmp_path)
    action = (
        "Extreme close-up on the eye and brow, a single warm, slightly lowered gaze "
        "radiating outward; the schoolgirl's small hand is just visible at the door frame "
        "edge in the lower corner."
    )
    spec = _panel(
        state,
        "ch2_p1_d",
        action,
        ["R@adult"],
        {"R": PanelPerson(timeline="past", label="R", gender="male", stage="adult")},
        setting="doorway interior",
        shot="extreme_close",
    )
    prompt = _prompt(state, spec)
    assert tools._extreme_closeup_kind(spec) == "face"
    assert "at least 75% of the frame" in prompt
    assert "no shoulders, no chest, no torso" in prompt
    assert "head-and-shoulders / face framing" not in prompt
    assert "cropped above the waist" not in prompt
