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
    # Glossy hair is on the card, not in the source, so it is not copied in
    # once as the card and again as a lock.
    assert lowered.count("glossy hair") == 0


def test_handwritten_letter_panel_asks_for_blank_unmarked_paper() -> None:
    prompt = panel_prompt(
        _state(),
        _spec("the last handwritten line on the letter", "a desk beside the window"),
    )
    lowered = prompt.lower()

    assert "handwritten line" not in lowered
    assert "blank" in lowered and "unmarked" in lowered
    assert "no speech balloons" in lowered
    assert "no captions" in lowered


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


def _related_state() -> AgentState:
    state = AgentState(out_dir="/tmp/agent-panel-prompt", style_guide="manhua ink")
    state.characters = [
        CharacterAsset(
            name="陌生女人",
            role="信的作者，作家的女邻居，丧子之痛",
            l1_prompt="a woman",
        ),
        CharacterAsset(name="老约翰", role="作家的仆人", l1_prompt="an old servant"),
        CharacterAsset(name="作家", role="小说家", l1_prompt="a man"),
    ]
    state.bible = {
        "陌生女人": BibleCharacter(
            name="陌生女人",
            identity_line="identity: 陌生女人 (female, letter_writer)",
            gender="female",
            face_lock="about 41 years old, a woman with dark hair",
            outfit_lock="a plain grey high-collar shirt with dark trousers",
        ),
        "老约翰": BibleCharacter(
            name="老约翰",
            identity_line="identity: 老约翰 (male, servant)",
            gender="male",
            face_lock="a short grey-haired man",
            outfit_lock="a dark coat",
        ),
        "作家": BibleCharacter(
            name="作家",
            identity_line="identity: 作家 (male, letter_reader)",
            gender="male",
            face_lock="about 41 years old, a man",
            outfit_lock="a brown cardigan",
        ),
    }
    return state


def test_an_inset_with_framed_layout_keeps_only_the_scene_content() -> None:
    prompt = panel_prompt(
        _related_state(),
        PagePanelSpec(
            panel_id="p2_b",
            shape_hint="inset",
            characters=["陌生女人"],
            setting_ref="a bedroom",
            action=(
                "A small framed inset inside the letter page: a woman in black "
                "mourning dress beside a child's bed"
            ),
        ),
    )
    lowered = prompt.lower()

    assert "framed inset" not in lowered
    assert "letter page" not in lowered
    assert "a woman in black mourning dress" in lowered
    assert "one continuous single scene" in lowered
    assert "no panel borders" in lowered


def test_a_child_stage_panel_drops_the_adult_age_and_hashed_outfit() -> None:
    prompt = panel_prompt(
        _related_state(),
        PagePanelSpec(
            panel_id="p4_a",
            characters=["陌生女人"],
            setting_ref="a schoolroom",
            action="the girl in her school dress by the window",
        ),
    )
    lowered = prompt.lower()

    assert "about 41 years old" not in lowered
    assert "stage: child" in lowered
    assert "school dress" in lowered
    assert "grey high-collar shirt" not in lowered


def test_action_clothing_beats_the_hashed_outfit() -> None:
    prompt = panel_prompt(
        _related_state(),
        PagePanelSpec(
            panel_id="p2_b",
            characters=["陌生女人"],
            setting_ref="a bedroom",
            action="a woman in black mourning dress beside the bed",
        ),
    )
    lowered = prompt.lower()

    assert "black mourning dress" in lowered
    assert "grey high-collar shirt" not in lowered


def test_action_servant_is_not_excluded_by_a_single_cast_line() -> None:
    prompt = panel_prompt(
        _related_state(),
        PagePanelSpec(
            panel_id="p1_a",
            characters=["作家"],
            setting_ref="a study",
            action="the seated writer at his desk; a servant in the background places tea",
        ),
    )
    lowered = prompt.lower()

    assert "the only people in the image are" not in lowered
    assert "老约翰" in prompt
    assert "identity: 老约翰" in prompt
    assert "a servant in the background" in lowered


def test_an_old_checkpoint_row_is_corrected_at_prompt_time() -> None:
    state = _related_state()
    state.bible["陌生女人"].gender = "unknown"
    state.bible["陌生女人"].identity_line = "identity: 陌生女人 (unknown, letter_writer)"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2_b",
            characters=["陌生女人"],
            setting_ref="a bedroom",
            action="a woman in black mourning dress beside the bed",
        ),
    )
    lowered = prompt.lower()

    assert "identity: 陌生女人 (female, letter_writer)" in prompt
    assert "about 41 years old" not in lowered
    assert "grey high-collar shirt" not in lowered


def test_an_unstated_outfit_is_not_taken_from_the_card() -> None:
    state = _state()
    prompt = panel_prompt(state, _spec("R waits on the platform", "Vienna train station"))
    lowered = prompt.lower()

    assert "plain grey high-collar shirt" not in lowered  # belongs to the son
    assert "stylish sportswear" not in lowered
    # The grey coat is only the card. This moment does not state it.
    assert "outfit: a grey coat" not in lowered


def test_curly_apostrophe_setting_does_not_make_an_adult_a_child() -> None:
    state = _related_state()
    for apostrophe in ("’", "'"):
        prompt = panel_prompt(
            state,
            PagePanelSpec(
                panel_id="p3b",
                characters=["陌生女人"],
                setting_ref=f"Child{apostrophe}s deathbed scene",
                action=(
                    "Outside the inset, in the margin: the mother's hands grip the "
                    "edge of the table, the pen still in one hand, ink-wet"
                ),
            ),
        )
        lowered = prompt.lower()
        assert "stage: child" not in lowered
        assert "outside the ," not in lowered
        assert "in the margin:" in lowered
        assert "child" in lowered  # the deathbed scene still belongs to the panel


def test_a_redraw_note_cannot_remove_the_child_in_the_bed() -> None:
    prompt = panel_prompt(
        _related_state(),
        PagePanelSpec(
            panel_id="p3b",
            characters=["陌生女人"],
            setting_ref="Child’s deathbed scene",
            action=(
                "the mother's hands grip the edge of the table while the child lies in the bed"
            ),
        ),
        note=(
            "remove the child figure, keep only the adult woman, and use Brown "
            "cardigan over cream dress per bible outfit lock"
        ),
    )
    lowered = prompt.lower()

    assert "remove the child" not in lowered
    assert "keep only the adult woman" not in lowered
    assert "brown cardigan" not in lowered
    assert "child" in lowered


def test_chinese_letter_close_up_does_not_ask_for_legible_english() -> None:
    state = _related_state()
    state.source_text = "你，从来也没有认识过我的你啊！"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2a",
            characters=["陌生女人"],
            setting_ref="a desk",
            action="Close-up of the letter: a legible handwritten line in English",
        ),
    )
    lowered = prompt.lower()

    assert "legible handwritten" not in lowered
    assert "wordless" in lowered and "no text" in lowered
    assert "no text" in lowered
    assert "no speech balloons" in lowered
    assert "no captions" in lowered
    assert "no letters" not in lowered
    assert "cjk-style" not in lowered
    assert "brush strokes" not in lowered


def test_an_unstated_stage_outfit_is_not_taken_from_the_card() -> None:
    state = _related_state()
    woman = state.bible["陌生女人"]
    woman.outfit_lock = "a brown cardigan over a cream dress"
    woman.stage_outfits = {
        "adult": "a plain modest mourning dress",
        "child": "a school dress",
    }
    adult = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p3b",
            characters=["陌生女人"],
            setting_ref="Child’s deathbed scene",
            action="the mother's hands grip the edge of the table",
        ),
    )
    child = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p4a",
            characters=["陌生女人"],
            setting_ref="a schoolroom",
            action="the girl by the window",
        ),
    )

    # Neither stage outfit is in the source. The generic cardigan is not a fallback.
    assert "a plain modest mourning dress" not in adult
    assert "a brown cardigan" not in adult
    assert "a school dress" not in child
    assert "a brown cardigan" not in child


def test_a_split_style_guide_does_not_invite_a_split_panel() -> None:
    state = _related_state()
    state.style_guide = "cinematic panel composition (splash/inset/diagonal)"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p1",
            characters=["陌生女人"],
            setting_ref="a station",
            action="the seated novelist",
        ),
    )
    lowered = prompt.lower()

    assert "diagonal" not in lowered
    assert "split" not in lowered
    assert "splash" not in lowered
    assert "one continuous scene" in lowered


def test_a_letter_writer_note_does_not_add_the_handwriting_instruction() -> None:
    state = _related_state()
    state.source_text = "你，从来也没有认识过我的你啊！"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p4",
            characters=["陌生女人"],
            setting_ref="a room",
            action="the letter writer's face, crying",
        ),
        note="the letter writer's face",
    )
    lowered = prompt.lower()

    assert "must not be readable as english" not in lowered
    assert "no letters" in lowered
    assert "wordless" in lowered and "no text" in lowered


def test_an_actual_letter_close_up_still_gets_the_handwriting_instruction() -> None:
    state = _related_state()
    state.source_text = "你，从来也没有认识过我的你啊！"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2",
            characters=["陌生女人"],
            setting_ref="a desk",
            action="close-up of the letter, Chinese handwriting",
        ),
    )
    lowered = prompt.lower()

    assert "wordless" in lowered and "no text" in lowered
    assert "no text" in lowered
    assert "cjk-style" not in lowered
    assert "indecipherable marks" not in lowered


def _stage_cast_state() -> AgentState:
    state = AgentState(out_dir="/tmp/x", style_guide="ink")
    state.characters = [
        CharacterAsset(name="作家", role="novelist", l1_prompt="refined man"),
        CharacterAsset(name="约翰", role="butler", l1_prompt="grey-haired butler"),
        CharacterAsset(
            name="女写信人",
            role="girl, the writer of the letter",
            l1_prompt="13-year-old girl with braids",
        ),
    ]
    state.bible = {
        "作家": BibleCharacter(
            name="作家",
            gender="male",
            face_lock="refined man",
            hair_lock="dark hair with first silver strands at temples",
            stage_outfits={"teen": "a jacket", "adult": "a suit", "elder": "a coat"},
        ),
        "约翰": BibleCharacter(
            name="约翰",
            gender="male",
            face_lock="grey-haired butler",
            hair_lock="short grey-white hair",
            stage_outfits={"elder": "a butler coat"},
        ),
        "女写信人": BibleCharacter(
            name="女写信人",
            gender="female",
            face_lock="a girl with braids",
            hair_lock="braids",
            stage_outfits={"child": "a patched grey pinafore"},
        ),
    }
    return state


def test_a_panel_child_cue_does_not_tag_the_adult_writer_or_butler() -> None:
    state = _stage_cast_state()
    p2 = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2_a",
            characters=["女写信人"],
            setting_ref="the stairwell",
            action=(
                "The 13-year-old girl stands at the doorway while a grey-haired "
                "butler dusts each cover."
            ),
            timeline="past",
        ),
    )
    p3 = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p3_a",
            characters=["作家", "女写信人"],
            setting_ref="the street",
            action=(
                "A small car stops; the writer leaps out and the girl opens the building door."
            ),
            timeline="past",
        ),
    )

    assert "identity: 女写信人" in p2 and "stage: teen" in p2
    assert "identity: 约翰" in p2
    assert p2.count("stage: teen") == 1
    assert "stage: child" not in p2
    assert "identity: 作家" in p3
    assert "stage: child" not in p3.split("identity: 女写信人")[0]
    assert "identity: 女写信人" in p3 and "stage: child" in p3
    assert "boy" not in p3.lower()
    assert "about 41" not in p3


def test_the_girl_does_not_add_the_classmate_when_the_letter_writer_is_named() -> None:
    state = AgentState(out_dir="/tmp/x", style_guide="ink")
    state.characters = [
        CharacterAsset(name="陌生女人（写信者）", role="teenage letter writer", l1_prompt="a girl"),
        CharacterAsset(name="女同学", role="schoolgirl classmate", l1_prompt="a girl"),
    ]
    state.bible = {
        "陌生女人（写信者）": BibleCharacter(
            name="陌生女人（写信者）",
            gender="female",
            face_lock="a teen girl",
            stage_outfits={"teen": "a school uniform"},
        ),
        "女同学": BibleCharacter(
            name="女同学",
            gender="female",
            face_lock="a girl",
            stage_outfits={"child": "a school uniform"},
        ),
    }
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p4c",
            characters=["陌生女人（写信者）"],
            setting_ref="classroom",
            action=(
                "Close on the girl's flushed face, eyes wide; r's warm gaze reflected in her eyes."
            ),
        ),
    )

    assert "女同学" not in prompt
    assert "also in the scene" not in prompt
    assert "identity: 陌生女人(写信者)" in prompt or "identity: 陌生女人（写信者）" in prompt
