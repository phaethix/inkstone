"""Round 92 regression tests: CJK translation, blank-paper parity, cast parity, deathbed shirt."""

from __future__ import annotations

import asyncio
from typing import Any

from core.agent import panel_review, tools
from core.agent.state import AgentState, CharacterAsset
from core.schemas import (
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)


class _StubTranslatorChat:
    """Minimal chat stub that records calls to english_visual_scene."""

    def __init__(self, action: str, setting: str = "") -> None:
        self.action = action
        self.setting = setting
        self.calls: list[dict[str, Any]] = []

    async def chat_function_call(self, messages, tools_schema, tool_choice):  # noqa: ANN001
        self.calls.append({"tool_choice": tool_choice, "messages": messages})
        return {"action": self.action, "setting": self.setting}


def test_translate_cjk_for_prompt_calls_model_instead_of_keeping_lossy_stub() -> None:
    """Rich CJK action invokes english_visual_scene instead of collapsing to a keyword stub."""
    state = AgentState(
        source_path="story.txt",
        out_dir="out",
        characters=[CharacterAsset(name="旅行者", role="protagonist")],
    )
    cjk_action = "清晨薄雾中的火车站月台，旅行者站在报亭旁接过一份报纸，远处列车消失在雾里"
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        action=f"extreme_wide; 旅行者: {cjk_action}",
        people={
            "旅行者": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="旅行者",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_1",
        shot="extreme_wide",
        action=cjk_action,
        characters=["旅行者@adult"],
        timeline="present",
        shot_decision=shot,
    )
    expected = (
        "Misty dawn railway platform; person A stands by a newsstand taking a newspaper "
        "as a distant train vanishes into white mist."
    )
    chat = _StubTranslatorChat(action=expected)

    drawn = asyncio.run(tools._translate_cjk_for_prompt(chat, spec, state=state))

    assert len(chat.calls) == 1
    assert drawn.action == expected
    assert drawn.shot_decision is not None
    assert drawn.shot_decision.action == expected


def test_translate_cjk_for_prompt_skips_model_when_planned_action_is_clean_english() -> None:
    """If planned_action is already clean English, no model call is needed for CJK shot.action."""
    state = AgentState(source_path="story.txt", out_dir="out")
    clean_en = "Person A steps onto the misty platform and buys a morning newspaper."
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        action="旅行者在清晨薄雾中的月台买了一份报纸",
        people={
            "旅行者": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="旅行者",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_2",
        shot="wide",
        action=clean_en,
        characters=["旅行者@adult"],
        timeline="present",
        shot_decision=shot,
    )
    chat = _StubTranslatorChat(action="should not be used")

    drawn = asyncio.run(tools._translate_cjk_for_prompt(chat, spec, state=state))

    assert chat.calls == []
    assert drawn.action == clean_en


def test_unlettered_paper_closeup_keeps_blank_paper_true_and_suppresses_cjk_defect() -> None:
    """Unlettered letter close-ups keep blank_paper=True and suppress bilingual defects."""
    spec = PagePanelSpec(
        panel_id="p2_1",
        shot="extreme_close",
        action="Extreme close-up of folded letter paper and an envelope held in hand.",
        characters=["寄信人@adult"],
        timeline="past",
        shot_decision=ShotDecision(
            grounded=True,
            timeline="past",
            blank_paper=False,
            action="Extreme close-up of folded letter paper and an envelope held in hand.",
            people={
                "寄信人": PanelPerson(
                    timeline="past",
                    stage="adult",
                    gender="female",
                    label="寄信人",
                )
            },
        ),
    )
    assert tools._unlettered_paper_closeup(spec) is True
    assert tools._blank_paper_mode(spec) is True

    shot = ShotDecision(
        grounded=True,
        timeline="past",
        blank_paper=True,
        action="extreme_close; letter paper; fingertip at the edge",
        people={
            "寄信人": PanelPerson(
                timeline="past",
                stage="adult",
                gender="female",
                label="寄信人",
                focus="hand",
            )
        },
    )
    inspection = panel_review.PixelInspection(
        cast_supported=True,
        people_match=True,
        action_matches=False,
        observations_match=False,
        defects=["信纸是空白的，未呈现要求的潦草字迹"],
        readable_text=[],
    )
    visible = [
        panel_review.VisiblePerson(
            name="寄信人",
            apparent_stage="adult",
            action="fingertip resting on the edge of a blank sheet of paper",
        )
    ]
    issues = panel_review.inventory_issues(
        shot,
        visible,
        "Extreme close-up of a hand resting at the edge of a blank sheet of paper.",
        inspection,
    )
    assert issues == []
    assert inspection.action_matches is True


def test_footman_recognized_as_servant_role_synonym() -> None:
    """Translated 'footman' stays recognized as a servant role noun."""
    assert "footman" in tools._FUNCTION_ROLE_NOUNS["servant"]
    assert "footman" in tools._ADULT_ROLE_EXTRAS
    found = tools._role_synonyms("A footman holds a silver tray in the dim doorway.")
    assert "servant" in found


def test_deathbed_visible_constraints_omits_white_shirt_for_mourning_caregiver() -> None:
    """Do not emit bare 'white shirt' from setting when caregiver wears mourning attire."""
    setting = (
        "Children's bedroom with narrow child's bed; 搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛"
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        setting=setting,
        action="寡妇坐在儿童床边，闭眼低头，双手合握，小女孩的轮廓只露出被褥一角",
        people={
            "寡妇": PanelPerson(
                timeline="past",
                stage="adult",
                gender="female",
                label="寡妇",
                outfit="Always in mourning clothes",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2_2",
        shot="medium",
        action=shot.action,
        characters=["寡妇@adult"],
        timeline="past",
        shot_decision=shot,
    )
    constraints = tools._deathbed_visible_constraints(spec, shot)
    assert "white shirt" not in constraints.casefold()
    assert "four lit candles" in constraints.casefold()


def test_deathbed_visible_constraints_scopes_white_shirt_when_staged_in_action() -> None:
    """When the action explicitly stages a white shirt, scope it to the child in the bed."""
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        setting="Narrow child's bed with four candles at the corners.",
        action="The still child lies on the child's bed in a white shirt, eyes closed.",
        people={
            "母亲": PanelPerson(
                timeline="present",
                stage="adult",
                gender="female",
                label="母亲",
                outfit="dark mourning dress",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2_3",
        shot="medium",
        action=shot.action,
        characters=["母亲@adult"],
        timeline="present",
        shot_decision=shot,
    )
    constraints = tools._deathbed_visible_constraints(spec, shot)
    assert "the child lying in the bed wears a white shirt" in constraints
