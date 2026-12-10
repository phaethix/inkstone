"""The agent panel prompt lets the panel action beat a character-card scene."""

from __future__ import annotations

from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import panel_prompt
from core.schemas import CharacterAsset, PagePanelSpec


def _state() -> AgentState:
    state = AgentState(out_dir="/tmp/agent-panel-prompt", style_guide="manhua ink")
    state.characters = [
        CharacterAsset(
            name="R",
            l1_prompt=(
                "R, young man with glossy hair, standing in his Vienna apartment "
                "parlor, stylish sportswear"
            ),
        ),
        CharacterAsset(
            name="son",
            l1_prompt="the deceased son, a young man in a white shirt",
        ),
    ]
    state.bible = {
        "R": BibleCharacter(
            name="R",
            identity_line="identity: R (male, protagonist)",
            face_lock="young man with glossy hair, standing in his Vienna apartment parlor",
            hair_lock="young glossy hair",
            outfit_lock="a grey coat",
        ),
        "son": BibleCharacter(
            name="son",
            identity_line="identity: son (male, remembered)",
            face_lock="a young man with a calm face",
            hair_lock="dark hair",
            outfit_lock="plain grey high-collar shirt",
        ),
    }
    return state


def _spec(action: str, setting: str, *characters: str) -> PagePanelSpec:
    return PagePanelSpec(
        panel_id="p1",
        action=action,
        setting_ref=setting,
        characters=list(characters or ("R",)),
    )


def test_station_panel_does_not_also_demand_the_card_parlor() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("R waits on the platform in a coat", "Vienna train station"),
    )
    lowered = prompt.lower()

    assert "Vienna train station" in prompt
    assert "R waits on the platform in a coat" in prompt
    assert "apartment" not in lowered
    assert "parlor" not in lowered
    assert "sportswear" not in lowered
    assert "white shirt" not in lowered
    # The identity card appears once, not once as l1 and once as face lock.
    assert lowered.count("glossy hair") == 1


def test_handwritten_letter_panel_keeps_diegetic_letters() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("the last handwritten line on the letter", "a desk beside the window"),
    )
    lowered = prompt.lower()

    assert "handwritten" in lowered
    assert "no speech balloons" in lowered
    assert "no captions" in lowered
    assert "no letters" not in lowered


def test_ordinary_panel_still_suppresses_letters() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("she looks at the antenna", "a mountain radar station"),
    )
    lowered = prompt.lower()

    assert "no speech balloons" in lowered
    assert "no captions" in lowered
    assert "no letters" in lowered


def test_redraw_note_cannot_restore_the_card_scene_it_replaced() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("R waits on the platform in a coat", "Vienna train station"),
        note="move him back to his Vienna apartment parlor, keep the coat",
    )
    lowered = prompt.lower()

    assert "apartment" not in lowered
    assert "parlor" not in lowered
    assert "keep the coat" in lowered
    assert "Vienna train station" in prompt


def test_inset_panel_is_one_scene_not_a_comic_page_layout() -> None:
    prompt = panel_prompt(
        _state(),
        PagePanelSpec(
            panel_id="p3s2",
            shape_hint="inset",
            action=(
                "A smaller inset in the upper-right holds a close view of her face, "
                "eyes lowered, jaw set, writing"
            ),
            setting_ref="a candlelit room",
            characters=["R"],
        ),
    )
    lowered = prompt.lower()

    assert "one continuous single scene" in lowered
    assert "not a comic page divided into panels" in lowered
    assert "no panel borders" in lowered
    assert "no gutters" in lowered
    assert "upper-right" not in lowered
    assert "inset" not in lowered
    assert "a close view of her face" in lowered
    assert "the only people in the image are: r" in lowered


def test_redraw_note_cannot_hide_a_head_to_avoid_unstated_hair() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("R waits on the platform in a coat", "Vienna train station"),
        note="hide her head under the sheet and in shadow",
    )
    lowered = prompt.lower()

    assert "hide" not in lowered
    assert "shadow" not in lowered
    assert "Vienna train station" in prompt


def test_bible_outfit_wins_over_the_l1_outfit_it_replaced() -> None:
    state = _state()
    prompt = panel_prompt(state, _spec("R waits on the platform", "Vienna train station"))
    lowered = prompt.lower()

    assert "plain grey high-collar shirt" not in lowered  # belongs to the son
    assert "stylish sportswear" not in lowered
    assert "outfit: a grey coat" in lowered
