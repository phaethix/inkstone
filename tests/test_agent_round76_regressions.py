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
        source_text="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。",
    )
    state.bible = {
        "the letter-writer": BibleCharacter(
            name="the letter-writer",
            role="narrator",
            gender="female",
            narrative_function="letter_writer",
        ),
        "the writer": BibleCharacter(
            name="the writer",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            aliases=["novelist", "R"],
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
        ),
        "the servant John": BibleCharacter(
            name="the servant John",
            role="elderly butler",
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


def test_light_sports_outfit_requests_period_sportswear(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p002_pan02",
        "The writer climbs the stairs two steps at a time in a light sports outfit, hat held "
        "in one hand; John follows behind, guiding the move with a calm expression.",
        ["the writer@adult", "the servant John@adult"],
        {
            "the writer": PanelPerson(
                timeline="past",
                label="the writer",
                gender="male",
                stage="adult",
                outfit="tailored brown tweed wool jacket over a collared shirt",
            ),
            "the servant John": PanelPerson(
                timeline="past", label="the servant John", gender="male", stage="elder"
            ),
        },
        shot="low_angle",
    )
    prompt = _prompt(state, spec)
    assert "period sportswear" in prompt
    assert "not a formal tweed suit" in prompt


def test_cigar_kept_when_source_and_action_include_it(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p001_pan01",
        "In the study, the writer sits back in a high-backed armchair; a small tray of mail "
        "rests on the desk beside a cup of tea and a lit cigar; a thick envelope is set apart.",
        ["the writer@adult"],
        {
            "the writer": PanelPerson(
                timeline="present", label="the writer", gender="male", stage="adult"
            )
        },
        source="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。",
        timeline="present",
    )
    prompt = _prompt(state, spec)
    assert "lit cigar" in prompt
    assert "no cigar, cigarette, or smoking" not in prompt


def test_cigar_removed_when_source_moment_has_no_cigar(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p001_pan03",
        "The writer stands, holds the letter pages up with one hand, and lifts a cigar to his "
        "lips with the other; the pages are loose and slightly fanned.",
        ["the writer@adult"],
        {
            "the writer": PanelPerson(
                timeline="present",
                label="the writer",
                gender="male",
                stage="adult",
                face="a lit cigar in one hand; tall and slender",
            )
        },
        source='他心想："真怪"，又把信拿到手里来看。',
        timeline="present",
    )
    prompt = _prompt(state, spec)
    assert "lifts a cigar" not in prompt
    assert "cigar in one hand" not in prompt
    assert "holds the letter pages" in prompt
    assert "no cigar, cigarette, or smoking" in prompt


def test_moving_scene_uses_period_wagon_and_distinct_movers(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p002_pan01",
        "A small moving van is stopped outside the modest suburban building; two movers carry "
        "a heavy trunk up the stair, and John stands calmly at the doorway.",
        ["the writer@adult", "the servant John@adult"],
        {
            "the writer": PanelPerson(
                timeline="past", label="the writer", gender="male", stage="adult"
            ),
            "the servant John": PanelPerson(
                timeline="past", label="the servant John", gender="male", stage="elder"
            ),
        },
        shot="wide",
    )
    prompt = _prompt(state, spec)
    assert "moving van" not in prompt
    assert "period furniture wagon" in prompt
    assert "not a modern van" in prompt
    assert "not a second copy of the elderly gray-haired servant" in prompt


def test_novelist_hair_stays_dark_brown(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p002_pan03",
        "The writer pauses on the landing, cap held at his side, bright young hair catching "
        "the light; his face is animated and clean, not old or serious.",
        ["the writer@adult"],
        {
            "the writer": PanelPerson(
                timeline="past", label="the writer", gender="male", stage="adult"
            )
        },
        shot="close",
    )
    prompt = _prompt(state, spec)
    assert "his hair is dark brown" in prompt
    assert "not blond" in prompt


def test_book_spine_closeup_keeps_books_closed(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p002_pan04",
        "The teen son's hand hovers near a stack of books at the doorway but does not touch "
        "them; only the spines are visible, some with foreign titles.",
        ["the letter-writer@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            )
        },
        shot="extreme_close",
    )
    prompt = _prompt(state, spec)
    assert "closed and stacked" in prompt
    assert "teen son's hand" not in prompt
    assert "his hair is dark brown" not in prompt
