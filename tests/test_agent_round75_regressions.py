from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision

_CANDLE_STYLE = (
    "manhua/comic style: clean black ink line art; emotional vignettes with candlelight "
    "and quiet grief; muted earth tones with warm candle highlights"
)


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide=_CANDLE_STYLE,
        era="Vienna c. 1900-1910",
        source_text="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。",
    )
    state.bible = {
        "the letter-writer": BibleCharacter(
            name="the letter-writer",
            role="the widow's grown daughter who lived opposite R as a girl",
            gender="female",
            narrative_function="letter_writer",
            aliases=["narrator", "陌生女人", "the girl"],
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
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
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
    return tools.panel_prompt(state, spec).casefold()


def test_adult_novelist_planned_as_teen_is_restored_to_adult(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "P2-04",
        "He appears at the top of the stairs in sportswear, hat in hand, radiant face lit "
        "by the window, a few steps ahead of the rest of the move.",
        ["R@teen"],
        {"R": PanelPerson(timeline="past", label="R", gender="male", stage="teen")},
        setting="stairway top landing",
        shot="close",
    )
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["R"].stage == "adult"
    assert "R@adult" in spec.characters
    prompt = _prompt(state, spec)
    assert "stage: teen" not in prompt
    assert "young teenager around 13-15" not in prompt
    assert "period sportswear" in prompt


def test_teen_girl_beside_novelist_stays_teen(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p1s2",
        "He and the girl nearly bump together at the doorway; she has the door open, faces "
        "him at a short distance, and he looks down at her with a warm, soft gaze.",
        ["R@teen", "the letter-writer@teen"],
        {
            "R": PanelPerson(timeline="past", label="R", gender="male", stage="teen"),
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            ),
        },
        shot="close",
    )
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["R"].stage == "adult"
    assert spec.shot_decision.people["the letter-writer"].stage == "teen"


def test_dead_boy_is_not_promoted_to_adult(tmp_path):
    state = _state(tmp_path)
    assert not tools._adult_male_novelist(state, "the dead boy")
    assert tools._adult_male_novelist(state, "R")


def test_style_candlelight_does_not_leak_into_scenes_without_candles(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2s1",
        "In a nearly empty apartment, packed boxes and two camp beds are arranged among bare "
        "walls; the girl stands by the open doorway in her school uniform.",
        ["the letter-writer@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            )
        },
        setting="empty apartment with packed boxes and two camp beds",
        shot="wide",
    )
    prompt = _prompt(state, spec)
    assert "candlelight and quiet grief" not in prompt
    assert "warm candle highlights" not in prompt
    assert "no candles, candlesticks" in prompt
    assert "the bed is empty or out of view" not in prompt


def test_candle_scene_keeps_its_candles(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "P2-01",
        "The child lies still in the narrow bed, white shirt and hands folded over the chest, "
        "four candles burning at the bed corners, soft candlelight on the walls.",
        ["the dead boy@child"],
        {
            "the dead boy": PanelPerson(
                timeline="past", label="the dead boy", gender="male", stage="child"
            )
        },
        shot="medium",
    )
    prompt = _prompt(state, spec)
    assert "no candles, candlesticks" not in prompt
    assert "four candles" in prompt


def test_cigar_from_neighbouring_sentence_is_removed(tmp_path):
    state = _state(tmp_path)
    action = (
        "The servant bows at the edge of frame, tray lowered; he reclines in the armchair, "
        "one hand resting on the newspaper, the thick envelope still visible on the side table."
    )
    spec = _panel(
        state,
        "P1-03",
        action,
        ["R@adult"],
        {"R": PanelPerson(timeline="present", label="R", gender="male", stage="adult")},
        setting="suburban apartment parlor, armchair, side table with thick envelope",
        source="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来",
        timeline="present",
    )
    spec.shot_decision.setting = (
        "suburban apartment parlor; 然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来"
    )
    prompt = _prompt(state, spec)
    assert "lights a cigar" not in prompt
    assert "lit cigar" not in prompt
    assert "no cigar, cigarette, or smoking" in prompt
    assert "thick, sealed, stuffed envelope" in prompt


def test_teen_girl_lying_on_floor_is_not_sitting(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2s4",
        "On a cold January night, she lies on the hard floor of the doorway in thin clothes, "
        "arms and legs curled with cold, listening for footsteps; the corridor is dark and empty.",
        ["the letter-writer@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            )
        },
        shot="low_angle",
    )
    prompt = _prompt(state, spec)
    assert "she lies down on the floor" in prompt
    assert "not sitting upright" in prompt


def test_inked_top_line_letter_is_not_blank_paper(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "P1-04",
        "His fingertips pinch the thick letter open; the top line of the first page fills "
        "the frame, ink smudged and urgent.",
        ["R@adult"],
        {"R": PanelPerson(timeline="present", label="R", gender="male", stage="adult")},
        setting="hand and letter page",
        shot="extreme_close",
        timeline="present",
    )
    prompt = _prompt(state, spec)
    assert "blank unruled cream paper" not in prompt
    assert "dense dark handwritten ink lines and strokes" in prompt
