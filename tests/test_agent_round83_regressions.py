"""Round 83 regression tests: unstaged watcher clauses and servant hair locks."""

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
        "老约翰": BibleCharacter(
            name="老约翰",
            role="the writer's butler; old, dignified, kind",
            gender="male",
            narrative_function="servant",
            outfit_lock="formal dark livery with a wing collar",
        ),
        "作家": BibleCharacter(
            name="作家",
            role="protagonist; recipient of the letter",
            gender="male",
            narrative_function="letter_reader",
            aliases=["novelist", "writer"],
        ),
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="narrator of the letter",
            gender="female",
            narrative_function="letter_writer",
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
    shot: str = "close",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref="the doorway landing inside a suburban apartment building",
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting=spec.setting_ref,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_unstaged_watching_girl_is_removed_from_solo_butler_prompt(tmp_path: Path):
    state = _state(tmp_path)
    action = (
        "A thin thirteen-year-old girl in a plain dress stands in the doorway landing, "
        "watching a grey-haired butler carefully dust a tall stack of hardcover books "
        "beside an Indian Buddha statue and an Italian marble bust."
    )
    spec = _panel(
        state,
        "p2c",
        action,
        ["老约翰@elder"],
        {
            "老约翰": PanelPerson(
                timeline="past",
                stage="elder",
                label="老约翰",
                gender="male",
                face="a short butler with grey hair",
            )
        },
    )
    prompt = tools.panel_prompt(state, spec)
    lowered = prompt.casefold()
    assert "thirteen-year-old girl" not in lowered
    assert "watching a grey-haired butler" not in lowered
    assert "outfit: a plain dress" not in lowered
    assert "butler" in lowered
    assert "dust" in lowered
    assert tools._DARK_HAIR_RULE not in prompt
    assert not tools._adult_male_novelist(state, "老约翰")
    assert tools._adult_male_novelist(state, "作家")


def test_staged_girl_watcher_clause_is_kept():
    action = (
        "A thin thirteen-year-old girl in a plain dress stands in the doorway landing, "
        "watching a grey-haired butler carefully dust a tall stack of hardcover books."
    )
    spec = PagePanelSpec(
        panel_id="p2c-girl",
        shot="close",
        action=action,
        characters=["陌生女人@teen"],
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                gender="female",
            )
        },
    )
    kept = tools._strip_unstaged_watcher(action, spec)
    assert "thirteen-year-old girl" in kept
    assert "watching" in kept
