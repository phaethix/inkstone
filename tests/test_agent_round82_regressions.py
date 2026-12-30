"""Round 82 regression tests: sportswear review outfit sync, letter-eyes closeup
posture/cigar guard, and panel-scoped newspaper detection."""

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
        "F. K.": BibleCharacter(
            name="F. K.",
            role="famous novelist",
            gender="male",
            outfit_lock=(
                "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
            ),
        )
    }
    return state


def _panel(
    state: AgentState,
    panel_id: str,
    action: str,
    *,
    shot: str = "close",
    source_beat: str = "",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        source_beat=source_beat,
        characters=["F. K.@adult"],
        setting_ref="Vienna apartment",
        timeline="present",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=action,
        setting="Vienna apartment",
        source_beat=source_beat,
        people={
            "F. K.": PanelPerson(
                timeline="present",
                stage="adult",
                age=41,
                label="F. K.",
                gender="male",
                outfit=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
            )
        },
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_sync_sportswear_outfit_aligns_review_camera_with_draw_prompt(tmp_path: Path):
    """When action specifies sportswear, review camera outfit must sync to period sportswear."""
    state = _state(tmp_path)
    action = "F. K. in a refined sportswear outfit steps through the apartment doorway."
    spec = _panel(state, "p1-a", action, shot="wide")
    camera = spec.shot_decision.model_copy(deep=True)
    tools._sync_sportswear_outfit(spec, camera)
    assert camera.people["F. K."].outfit == "period sportswear, a light sporting jacket"


def test_letter_eyes_closeup_does_not_hijack_leaning_back_cigar_panel(tmp_path: Path):
    """A close-up of leaning back with a letter at chest height and a cigar is not eyes-only."""
    state = _state(tmp_path)
    action = (
        "F. K. leans back, the thick letter held at chest height; "
        "his face is still, then his eyes narrow; "
        "the cigar smolders forgotten between his fingers."
    )
    spec = _panel(state, "p2-a", action, shot="close")
    assert tools._letter_eyes_closeup(spec, action) is False
    prompt = tools.panel_prompt(state, spec)
    assert tools._LETTER_EYES_CLOSEUP_RULE not in prompt


def test_newspaper_mentioned_ignores_stale_newspaper_in_source_beat(tmp_path: Path):
    """A newspaper only in source_beat must not inject newspaper rules into a letter-only panel."""
    state = _state(tmp_path)
    action = "F. K. leans back, the thick letter held at chest height; the cigar smolders."
    source_beat = "He bought a newspaper at the station earlier, then opened the thick letter."
    spec = _panel(state, "p2-a", action, shot="close", source_beat=source_beat)
    assert tools._newspaper_mentioned(spec) is False
    prompt = tools.panel_prompt(state, spec)
    assert tools._NEWSPAPER_MASTHEAD_RULE not in prompt
    assert tools._NEWSPAPER_RULE not in prompt
