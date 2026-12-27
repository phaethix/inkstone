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
        source_text="这句话写在顶头。",
    )
    state.bible = {
        "13岁女孩": BibleCharacter(
            name="13岁女孩",
            role="narrator",
            gender="female",
            outfit_lock="patched school smock over a plain dark dress",
        ),
        "r": BibleCharacter(
            name="r",
            role="famous novelist",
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
    shot: str = "extreme_close",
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
        complete=True,
        timeline="past",
        action=action,
        setting=setting,
        source_beat=source,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def _girl() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        label="13岁女孩",
        gender="female",
        stage="teen",
        outfit="patched school smock over a plain dark dress",
    )


def test_written_first_line_strips_blank_paper_clause(tmp_path):
    state = _state(tmp_path)
    action = (
        "His thumb and index finger lift the sealed envelope; the paper is bulky and "
        "blank except for an unfamiliar first line written across the top " + _BLANK
    )
    spec = _panel(
        state,
        "ch1_p1_3",
        action,
        ["r@adult"],
        {"r": PanelPerson(timeline="past", label="r", gender="male", stage="adult")},
        source="这句话写在顶头",
    )
    tools.ensure_shot(state, spec)
    stored = f"{spec.action} {spec.shot_decision.action}".casefold()
    assert "blank unruled cream paper" not in stored
    assert "zero handwriting" not in stored
    assert tools._written_letter_page_closeup(spec)
    assert not tools._blank_paper_mode(spec)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "blank unruled cream paper" not in prompt
    assert "completely blank, unmarked paper" not in prompt
    assert "faint unreadable ink texture" not in prompt
    assert "dense, tightly packed unreadable handwritten ink strokes" in prompt


def test_finger_on_line_of_text_is_written_letter(tmp_path):
    state = _state(tmp_path)
    action = (
        "A hand holds an open letter to the page. The letter's paper is warm under "
        "lamplight; the girl's finger rests on a line of the text. The corridor behind "
        "is dark " + _BLANK
    )
    spec = _panel(state, "p03_panel1", action, ["13岁女孩@teen"], {"13岁女孩": _girl()})
    tools.ensure_shot(state, spec)
    stored = f"{spec.action} {spec.shot_decision.action}".casefold()
    assert "blank unruled cream paper" not in stored
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "zero handwriting" not in prompt
    assert "dense, tightly packed unreadable handwritten ink strokes" in prompt
    assert "delicate young girl's hand" in prompt
    assert "no man's suit jacket sleeve" in prompt
    assert "no man's white dress-shirt cuff" in prompt


def test_letter_read_many_times_is_written(tmp_path):
    state = _state(tmp_path)
    action = (
        "Her hand, thin and cold, holds the letter's edge. The page is slightly "
        "creased from being read many times. Her fingers tremble on the paper " + _BLANK
    )
    spec = _panel(state, "p04_panel3", action, ["13岁女孩@teen"], {"13岁女孩": _girl()})
    tools.ensure_shot(state, spec)
    assert "blank unruled cream paper" not in (spec.action or "").casefold()
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "dense, tightly packed unreadable handwritten ink strokes" in prompt
    assert "faint unreadable ink texture" not in prompt


def test_truly_blank_letter_closeup_stays_blank(tmp_path):
    state = _state(tmp_path)
    action = "An extreme close-up of a blank sheet of letter paper on the desk. " + _BLANK
    spec = _panel(
        state,
        "blank_sheet",
        action,
        ["r@adult"],
        {"r": PanelPerson(timeline="past", label="r", gender="male", stage="adult")},
    )
    tools.ensure_shot(state, spec)
    assert not tools._written_letter_page_closeup(spec)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "blank" in prompt


def test_period_exterior_forbids_modern_vehicles_and_keeps_teen_youth(tmp_path):
    state = _state(tmp_path)
    action = (
        "Early-1900s Viennese apartment building exterior: stone steps, cobblestone "
        "street, a small motorcar parked near the entrance. A 13-year-old schoolgirl "
        "in a patched smock and carrying a school bag stands on the threshold, one "
        "hand on the door frame, waiting."
    )
    spec = _panel(
        state,
        "p01_panel1",
        action,
        ["13岁女孩@teen"],
        {"13岁女孩": _girl()},
        setting="apartment building exterior",
        shot="extreme_wide",
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "no motorcycle" in prompt
    assert "no modern car" in prompt
    assert "no van" in prompt
    assert "no truck" in prompt
    assert "young adolescent of about 13" in prompt
    assert "must not look like a young woman of about 20" in prompt
    assert "distant figure, era-appropriate silhouette" not in prompt


def test_checkpoint_does_not_recommend_redraw_blocked_by_gaps():
    source = Path(tools.__file__).read_text(encoding="utf-8")
    assert "blocked_redraw = bool(blocked) and not _gap_repair_exhausted(state)" in source
    assert "if blocked_redraw:" in source
