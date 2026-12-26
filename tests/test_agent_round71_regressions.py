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
        era="Vienna c. 1885-1905",
        source_text="老约翰拖着地毯。她用指头去按门铃。",
    )
    state.bible = {
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="narrator",
            gender="female",
            narrative_function="letter_writer",
            stage_outfits={
                "adult@past": "a slate-blue blouse and a dark skirt",
                "teen@past": (
                    "old school uniform jumper with a square patch; school shoes; "
                    "bare legs or thin stockings"
                ),
            },
        ),
        "老约翰": BibleCharacter(
            name="老约翰",
            role="servant",
            gender="male",
            narrative_function="servant",
            stage_faces={"elder@present": "white-grey hair; loyal; gentle manner"},
            stage_outfits={"elder@present": "early 1900s butler attire: dark coat"},
        ),
        "作家": BibleCharacter(name="作家", role="novelist", gender="male"),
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


def test_hands_only_closeup_keeps_gender_and_sleeve(tmp_path):
    state = _state(tmp_path)
    action = (
        "close on the woman's hand placing five candles on the table beside the open "
        "manuscript; hands only"
    )
    spec = _panel(
        state,
        "p2-b",
        action,
        ["陌生女人@adult"],
        {
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="adult"
            )
        },
        setting="table with candles",
        shot="extreme_close",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "hands only" in prompt
    assert "gender: female" in prompt
    assert "woman's hands" in prompt
    assert "slate-blue blouse" in prompt
    assert "sleeve" in prompt


def test_elder_named_in_chinese_is_not_kept_as_child_or_teen(tmp_path):
    state = _state(tmp_path)
    for stage in ("child", "teen"):
        action = "In the writer's study, old John strains to pull the heavy carpet."
        spec = _panel(
            state,
            f"p4-{stage}",
            action,
            [f"老约翰@{stage}", "作家@adult"],
            {
                "老约翰": PanelPerson(
                    timeline="past", label="老约翰", gender="unknown", stage=stage
                ),
                "作家": PanelPerson(timeline="past", label="作家", gender="male", stage="adult"),
            },
            setting="writer's study",
        )
        prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
        assert spec.shot_decision.people["老约翰"].stage == "elder"
        assert "stage: child" not in prompt
        assert "stage: teen" not in prompt
        assert "@child" not in prompt and "@teen" not in prompt


def test_close_shot_drops_shoes_and_legs_and_tightens_crop(tmp_path):
    state = _state(tmp_path)
    action = (
        "The young girl leans close to the closed wooden door, peering intently "
        "through the small round brass peephole."
    )
    spec = _panel(
        state,
        "p1",
        action,
        ["陌生女人@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                outfit=(
                    "old school uniform jumper with a square patch; school shoes; "
                    "bare legs or thin stockings"
                ),
            )
        },
        setting="cold hallway",
        shot="close, high_angle",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "school shoes" not in prompt
    assert "stockings" not in prompt
    assert "school uniform jumper" in prompt
    assert "cropped above the waist" in prompt
    assert "no three-quarter or full-body composition" in prompt
