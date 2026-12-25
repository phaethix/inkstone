"""Round 55 regression tests: name mapping, bubble stripping, bed framing, and action guard."""

from __future__ import annotations

import asyncio
import inspect

from core.agent.panel_scene import drawing_references
from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import (
    _dedupe_doubled_words,
    _finalize_t2i_prompt,
    _grounded_prompt,
    _observed_action_contradicts_shot,
    _plan_pages,
    _scene_forbids_hands_only_crop,
    _strip_speech_bubble_clauses,
    _translate_cjk_for_prompt,
)
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _ch2_state() -> AgentState:
    state = AgentState(out_dir="/tmp/r55-unit", chapter_text="x", style_guide="clean ink")
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人", role="narrator", gender="female", aliases=["女孩", "我"]
    )
    state.bible["母亲"] = BibleCharacter(
        name="母亲", role="mother", gender="female", aliases=["妈妈"]
    )
    return state


def test_round55_name_mapping_preserves_order_and_staged_tokens_ch2_p2_2():
    """ch2_p2_2: person A = 陌生女人@teen, person B = 母亲 must not swap or drop 陌生女人@teen."""
    state = _ch2_state()
    action = (
        "母亲 looks down with a tender, embarrassed expression; "
        "陌生女人@teen stares at her, stunned, body going rigid."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting="living room",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                hair="brown",
                outfit="school dress",
            ),
            "母亲": PanelPerson(
                timeline="past",
                label="母亲",
                gender="female",
                stage="adult",
                hair="dark",
                outfit="dark dress",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p2_2",
        shot="medium",
        timeline="past",
        characters=["陌生女人@teen", "母亲"],
        action=action,
        setting_ref="living room",
        shot_decision=shot,
    )

    translated = asyncio.run(_translate_cjk_for_prompt(None, spec, state=state))
    prompt = _grounded_prompt(state, translated, "clean ink")
    assert "person B looks down with a tender, embarrassed expression" in prompt
    assert "person A stares at her, stunned, body going rigid" in prompt
    assert "person A looks down" not in prompt
    assert "@teen" not in prompt


def test_round55_name_mapping_ch2_p2_1_drawing_beside_her():
    """ch2_p2_1: 母亲 sits on a sofa, drawing 陌生女人@teen beside her -> person B ... person A."""
    state = _ch2_state()
    action = "母亲 sits on a sofa, drawing 陌生女人@teen beside her, speaking gently."
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting="living room",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                hair="brown",
                outfit="school dress",
            ),
            "母亲": PanelPerson(
                timeline="past",
                label="母亲",
                gender="female",
                stage="adult",
                hair="dark",
                outfit="dark dress",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p2_1",
        shot="medium",
        timeline="past",
        characters=["陌生女人@teen", "母亲"],
        action=action,
        setting_ref="living room",
        shot_decision=shot,
    )

    translated = asyncio.run(_translate_cjk_for_prompt(None, spec, state=state))
    prompt = _grounded_prompt(state, translated, "clean ink")
    assert "person B sits on a sofa, drawing person A beside her" in prompt
    assert "person A sits on a sofa" not in prompt


def test_round55_drawing_references_handles_ascii_and_cjk_staged_tokens():
    """drawing_references maps R@adult, 老约翰@elder, and 陌生女人@teen to exact person tags."""
    state = AgentState(out_dir="/tmp/r55-unit", chapter_text="x", style_guide="clean ink")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action="R@adult hands the letter to 老约翰@elder while 陌生女人@teen watches.",
        setting="study",
        people={
            "R": PanelPerson(timeline="present", label="R", gender="male", stage="adult"),
            "老约翰": PanelPerson(timeline="present", label="老约翰", gender="male", stage="elder"),
            "陌生女人@teen": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen"
            ),
        },
    )
    tags, neutral = drawing_references(state, shot)
    assert tags["R"] == "person A"
    assert tags["老约翰"] == "person B"
    assert tags["陌生女人@teen"] == "person C"
    out = neutral(shot.action)
    assert out == "person A hands the letter to person B while person C watches."


def test_round55_strip_speech_bubble_clauses_and_planner_prompt():
    """ch1_p1_panel_3: strip speech bubble / word balloon / caption box clauses from action."""
    raw = (
        "R leans forward over the desk in surprise, "
        "a small speech bubble from his mouth gives his immediate reaction."
    )
    cleaned = _strip_speech_bubble_clauses(raw)
    assert "speech bubble" not in cleaned.casefold()
    assert "R leans forward over the desk in surprise" in cleaned

    # Negative wordless rules must never be stripped.
    rule = "wordless comic art, plain unadorned walls, no speech bubbles, no text"
    assert _strip_speech_bubble_clauses(rule) == rule

    # Chinese bubble/caption terms are also stripped.
    cjk_raw = "人物惊讶地抬头，嘴边出现一个对话气泡表达惊叹。"
    assert "气泡" not in _strip_speech_bubble_clauses(cjk_raw)

    # Shot-planner prompt explicitly forbids speech bubbles in action.
    planner_src = inspect.getsource(_plan_pages).casefold()
    assert "never mention speech bubbles" in planner_src
    assert "word balloons" in planner_src
    assert "caption boxes" in planner_src


def test_round55_bed_candles_eyes_setting_forbids_hands_only_crop():
    """ch1_p2_panel_2: closed eyes + four-corner bed must not inject hands-only."""
    state = AgentState(out_dir="/tmp/r55-unit", chapter_text="x", style_guide="clean ink")
    setting = (
        "bedroom by candlelight, his eyes, those clever black eyes of his, have just been closed, "
        "his hands too folded together, resting on his white shirt, "
        "four candles burning high at the four corners of the bed"
    )
    action = (
        "Close on the child's bed: four candles burning at the four corners, the narrow bed, "
        "the child's closed hands on a white shirt; the widow's hand enters from the side, "
        "motionless, not reaching."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=action,
        setting=setting,
        people={
            "孩子": PanelPerson(
                timeline="present",
                label="child",
                gender="male",
                stage="child",
                hair="dark",
                outfit="white shirt",
            ),
            "陌生女人": PanelPerson(
                timeline="present",
                label="widow",
                gender="female",
                stage="adult",
                hair="brown",
                outfit="black dress",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p2_panel_2",
        shot="extreme_close",
        role="detail",
        timeline="present",
        characters=["孩子", "陌生女人"],
        action=action,
        setting_ref=setting,
        shot_decision=shot,
    )

    assert _scene_forbids_hands_only_crop(spec, shot) is True
    prompt = _grounded_prompt(state, spec, "clean ink")
    assert "hands only, no face, hair, or outfit portrait" not in prompt.casefold()
    assert "keep faces out of frame" not in prompt.casefold()


def test_round55_reviewer_action_contradiction_guard_and_doubled_words():
    """Flag clear action contradictions (e.g. ch2_p1_2 peephole) and dedupe doubled words."""
    # ch2_p1_2 peephole contradiction: two hands gripping rim instead of trembling hand against wall
    req = (
        "Extreme close-up of her trembling hand pressed against the corridor wall "
        "as she peers through the peephole with the opposite doorway visible through it."
    )
    obs = "Close-up of two hands gripping the peephole rim closely with no doorway visible."
    reason = _observed_action_contradicts_shot(req, obs, cast_count=1)
    assert reason
    assert "contradicts" in reason.casefold()

    # Minor phrasing difference must NOT trigger false contradiction.
    ok_obs = (
        "Her trembling hand rests on the corridor wall "
        "while she peeks through the peephole toward the doorway."
    )
    assert _observed_action_contradicts_shot(req, ok_obs, cast_count=1) == ""

    # Deduplicate doubled words in prompt sanitizer.
    assert (
        _dedupe_doubled_words("at the the open door with a a candle")
        == "at the open door with a candle"
    )
    assert "the the" not in _finalize_t2i_prompt("person A stands at the the door with a a lamp.")
