from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path

from core.agent import grounding, tools
from core.agent.state import AgentState
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision

ROUND66_CH1 = Path("/workspace/inkstone-live-run/attach-e2e-round66/ch1_agent_state.json")
ROUND66_CH2 = Path("/workspace/inkstone-live-run/attach-e2e-round66/ch2_agent_state.json")


def _panel(path: Path, panel_id: str):
    state = AgentState.model_validate(json.loads(path.read_text()))
    spec = next(s for pg in state.pages.pages for s in pg.panels if s.panel_id == panel_id)
    return state, spec


def test_teen_girl_action_aligns_adult_shot_stage():
    state, spec = _panel(ROUND66_CH2, "p2_s02")
    assert "teen girl" in (spec.shot_decision.action or "").casefold()
    tools.ensure_shot(state, spec)
    assert spec.shot_decision.people["陌生女人"].stage == "teen"
    prompt = tools.panel_prompt(state, spec)
    assert "stage: teen" in prompt
    assert "stage: adult" not in prompt


def test_translated_widow_stays_in_prompt_cast():
    state, spec = _panel(ROUND66_CH2, "p2_s01")
    assert "寡妇" in spec.shot_decision.people
    drawn = asyncio.run(tools._translate_cjk_for_prompt(None, spec, state=state))
    prompt = tools.panel_prompt(state, drawn)
    assert "寡妇" in drawn.shot_decision.people
    assert "person C" in prompt
    assert "person C sits on a sofa" in prompt
    assert "person A, person B, person C" in prompt


def test_five_candle_count_survives_setting_sanitize_and_prompt():
    state, spec = _panel(ROUND66_CH1, "p2_02")
    tools.ensure_shot(state, spec)
    setting = spec.shot_decision.setting or ""
    assert "five" in setting.casefold()
    drawn = asyncio.run(tools._translate_cjk_for_prompt(None, deepcopy(spec), state=state))
    prompt = tools.panel_prompt(state, drawn)
    assert "five candles" in prompt.casefold()
    assert "draw exactly five lit candles" in prompt.casefold()


def test_fifth_candle_optics_still_drop_reflection_wording(tmp_path):
    state, _ = _panel(ROUND66_CH1, "p2_02")
    action = (
        "the mourning mother leans back in her chair by the bed with a folded "
        "white towel; the fifth candle's out-of-focus reflection flickers on "
        "her cheek"
    )
    spec = PagePanelSpec(
        panel_id="optics",
        action=action,
        characters=["陌生女人@adult"],
        timeline="present",
        setting_ref="the deathbed room",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=action,
        setting="the deathbed room",
        people={
            "陌生女人": PanelPerson(
                timeline="present", label="陌生女人", gender="female", stage="adult"
            )
        },
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    tools._sanitize_unrenderable_micro_details(spec)
    blob = f"{spec.action} {spec.shot_decision.action}".casefold()
    assert "fifth candle" not in blob
    assert "out-of-focus reflection" not in blob
