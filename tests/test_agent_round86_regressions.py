"""Round 86: keep the male novelist distinct and off panels that do not depict him."""

from __future__ import annotations

import json
from pathlib import Path

from core.agent import grounding, tools
from core.agent.state import AgentState
from core.comic.visual_bible import narrator_variant_name
from core.schemas import PagePanelSpec

CH1 = Path("/workspace/inkstone-live-run/out/e2e-round85/chapters/chapter_0000")
CH2 = Path("/workspace/inkstone-live-run/out/e2e-round85/chapters/chapter_0001")


def test_possessive_dead_child_is_not_a_narrator_variant():
    assert narrator_variant_name("叙述者的亡儿") is False
    assert narrator_variant_name("叙述者") is True


def test_distinct_male_narrator_row_is_not_collapsed_into_female_writer():
    if not (CH1 / "agent_state.json").exists():
        return
    state = AgentState.model_validate(json.loads((CH1 / "agent_state.json").read_text()))
    index = grounding._name_index(state)
    assert grounding._canonical_name("叙述者", index) == "叙述者"
    assert grounding._canonical_name("叙述者的亡儿", index) == "叙述者的亡儿"
    assert grounding._canonical_name("我", index) == "叙述者（女性，写信人）"


def _plan_panel(chapter: Path, panel_id: str) -> tuple[AgentState, PagePanelSpec]:
    state = AgentState.model_validate(json.loads((chapter / "agent_state.json").read_text()))
    plan_path = chapter / "review" / "plans" / "page_plan.json"
    plan = json.loads(plan_path.read_text()) if plan_path.exists() else state.pages.model_dump()
    for page in plan["pages"]:
        for panel in page["panels"]:
            if panel["panel_id"] == panel_id:
                return state, PagePanelSpec.model_validate(panel)
    raise AssertionError(panel_id)


def test_male_reader_panels_do_not_bind_the_female_writer():
    if not (CH1 / "review" / "plans" / "page_plan.json").exists():
        return
    for panel_id in ("p1_panel_a", "p1_panel_d", "p2_panel_b"):
        state, spec = _plan_panel(CH1, panel_id)
        shot = tools.ensure_shot(state, spec)
        assert "叙述者" in shot.people
        assert "叙述者（女性，写信人）" not in shot.people
        if panel_id == "p1_panel_a":
            assert "老约翰" in shot.people
        if panel_id == "p2_panel_b":
            assert shot.people["叙述者"].stage == "adult"


def test_deathbed_prompt_does_not_demand_a_fifth_candle():
    if not (CH1 / "review" / "plans" / "page_plan.json").exists():
        return
    state, spec = _plan_panel(CH1, "p1_panel_b")
    shot = tools.ensure_shot(state, spec)
    prompt = tools.panel_prompt(state, spec)
    assert "five candles" not in (shot.action or "")
    assert "five lit candles" not in prompt
    assert "fifth candle" not in prompt
    assert "叙述者的亡儿" in shot.people


def test_chapter2_waiting_panels_drop_undepicted_novelist():
    if not (CH2 / "agent_state.json").exists():
        return
    state = AgentState.model_validate(json.loads((CH2 / "agent_state.json").read_text()))
    for page in state.pages.pages:
        for spec in page.panels:
            if spec.panel_id not in {"ch2_p01_p4", "ch2_p02_p1", "ch2_p02_p3", "ch2_p02_p4"}:
                continue
            shot = tools.ensure_shot(state, spec.model_copy(deep=True))
            assert "叙述者" not in shot.people
            if spec.panel_id == "ch2_p01_p4":
                assert "女同学" in shot.people
