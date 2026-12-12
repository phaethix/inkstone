"""A present-day numeric age outranks a younger extracted/memory card."""

from __future__ import annotations

from core.agent.gates import apply_merge, bible_row, resolve_alias
from core.agent.state import AgentState, AliasCandidate, BibleCharacter, ChapterRef
from core.agent.tools import _derive_bible_rows, panel_prompt
from core.comic.visual_bible import (
    infer_gender,
    infer_narrative_function,
    stated_present_age,
    strip_age_phrases,
)
from core.schemas import CharacterAsset, PagePanelSpec

SOURCE = (
    "第一章\n"
    "著名小说家r·回到维也纳。他看了一眼日期，今天是他的生日。"
    '"四十一岁了"，这个念头很快在他脑子里一闪。\n'
    "第二章\n"
    "她当时觉得，他是一个二十五岁的青年。"
)


def _state(*characters: CharacterAsset) -> AgentState:
    state = AgentState(out_dir="/tmp/agent-bible-age", source_text=SOURCE)
    state.chapters = [ChapterRef(index=0, text=SOURCE, read=True, chars=len(SOURCE))]
    state.characters = list(characters)
    return state


def test_present_age_beats_a_remembered_younger_age() -> None:
    assert stated_present_age(SOURCE, name="作家", role="小说家") == 41
    assert stated_present_age(SOURCE, name="老约翰", role="仆人") is None


def test_bible_face_lock_uses_the_present_age_not_early_twenties() -> None:
    state = _state(
        CharacterAsset(
            name="作家",
            role="小说家",
            l1_prompt=("young handsome man in his early 20s, slim build, lustrous youthful hair"),
        )
    )

    _derive_bible_rows(state)

    row = state.bible["作家"]
    assert "about 41 years old" in row.face_lock
    assert "early 20s" not in row.face_lock
    assert "young" not in row.face_lock.casefold()
    assert row.identity_line == "identity: 作家 (male, protagonist)"


def test_an_old_young_face_lock_is_replaced_by_the_stated_present_age() -> None:
    state = _state(
        CharacterAsset(name="作家", role="小说家", l1_prompt="young man in his early 20s"),
    )
    state.bible = {
        "作家": BibleCharacter(
            name="作家",
            face_lock="young handsome man in his early 20s",
            outfit_lock="a grey coat",
        )
    }

    _derive_bible_rows(state)

    row = state.bible["作家"]
    assert "about 41 years old" in row.face_lock
    assert "early 20s" not in row.face_lock
    assert row.outfit_lock == "a grey coat"


def test_a_bare_present_age_reaches_the_single_novelist() -> None:
    text = "四十一岁了。"
    state = AgentState(out_dir="/tmp/agent-bible-age", source_text=text)
    state.chapters = [ChapterRef(index=0, text=text, read=True, chars=len(text))]
    state.characters = [
        CharacterAsset(name="作家", role="", l1_prompt="young man in his early 20s"),
    ]

    _derive_bible_rows(state)

    assert "about 41 years old" in state.bible["作家"].face_lock


def test_a_pronoun_only_birthday_age_reaches_the_single_novelist() -> None:
    text = '他看了一眼日期，今天是他的生日。"四十一岁了"，他想。'
    state = AgentState(out_dir="/tmp/agent-bible-age", source_text=text)
    state.chapters = [ChapterRef(index=0, text=text, read=True, chars=len(text))]
    state.characters = [
        CharacterAsset(name="作家", role="", l1_prompt="young man in his early 20s"),
    ]

    _derive_bible_rows(state)

    assert "about 41 years old" in state.bible["作家"].face_lock


def test_a_servant_does_not_inherit_the_master_age() -> None:
    state = _state(
        CharacterAsset(name="老约翰", role="仆人", l1_prompt="an old servant with grey hair"),
    )

    _derive_bible_rows(state)

    assert "41" not in state.bible["老约翰"].face_lock


def test_a_related_character_does_not_inherit_gender_or_present_age() -> None:
    state = _state(
        CharacterAsset(
            name="陌生女人",
            role="信的作者，作家的女邻居，丧子之痛",
            l1_prompt="a woman",
        ),
        CharacterAsset(name="老约翰", role="作家的仆人", l1_prompt="an old servant"),
        CharacterAsset(
            name="作家",
            role="著名小说家，信件接收者",
            l1_prompt="young handsome man in his early 20s",
        ),
    )

    _derive_bible_rows(state)

    woman = state.bible["陌生女人"]
    servant = state.bible["老约翰"]
    novelist = state.bible["作家"]
    assert woman.gender == "female"
    assert woman.outfit_lock != "a plain grey high-collar shirt with dark trousers"
    assert "41" not in woman.face_lock
    assert "41" not in servant.face_lock
    assert "about 41 years old" in novelist.face_lock
    assert novelist.identity_line == "identity: 作家 (male, letter_reader)"
    assert woman.identity_line == "identity: 陌生女人 (female, letter_writer)"
    assert servant.identity_line == "identity: 老约翰 (male, servant)"


def test_an_old_inherited_numeric_age_is_not_preserved_for_related_roles() -> None:
    state = _state(
        CharacterAsset(
            name="陌生女人", role="信的作者，作家的女邻居，丧子之痛", l1_prompt="a woman"
        ),
        CharacterAsset(name="老约翰", role="作家的仆人", l1_prompt="an old servant"),
        CharacterAsset(
            name="作家",
            role="著名小说家，信件接收者",
            l1_prompt="young man in his early 20s",
        ),
    )
    state.bible = {
        name: BibleCharacter(name=name, face_lock="about 41 years old")
        for name in ("陌生女人", "老约翰", "作家")
    }

    _derive_bible_rows(state)

    assert "41" not in state.bible["陌生女人"].face_lock
    assert "41" not in state.bible["老约翰"].face_lock
    assert "about 41 years old" in state.bible["作家"].face_lock


def test_related_possessive_roles_do_not_steal_letter_roles() -> None:
    assert infer_gender(name="陌生女人", role="信的作者，作家的女邻居，丧子之痛") == "female"
    assert infer_narrative_function(name="女主的母亲", role="陌生女人的母亲") == "parent"
    assert infer_narrative_function(name="作家", role="著名小说家，信件接收者") == "letter_reader"
    assert (
        infer_narrative_function(name="陌生女人", role="信的作者，作家的女邻居，丧子之痛")
        == "letter_writer"
    )
    assert infer_narrative_function(name="老约翰", role="作家的仆人") == "servant"


def _novelist_state() -> AgentState:
    state = _state(
        CharacterAsset(
            name="F. 著名的小说家",
            role="著名小说家，信件接收者",
            l1_prompt="young handsome man, slim build",
        ),
        CharacterAsset(
            name="继父（因斯布鲁克商人）",
            role="继父，因斯布鲁克的商人",
            l1_prompt="a quiet merchant",
        ),
    )
    state.bible = {
        "F. 著名的小说家": BibleCharacter(
            name="F. 著名的小说家",
            face_lock="young handsome man",
            role="著名小说家，信件接收者",
            aliases=["R"],
        ),
        "继父（因斯布鲁克商人）": BibleCharacter(
            name="继父（因斯布鲁克商人）",
            face_lock="a quiet merchant",
            role="继父，因斯布鲁克的商人",
        ),
    }
    return state


def test_a_merge_keeps_the_novelist_when_the_canonical_is_not_in_the_cast() -> None:
    state = _novelist_state()

    assert apply_merge(state, "F. 著名的小说家", "F.") is True
    assert [character.name for character in state.characters] == [
        "F.",
        "继父（因斯布鲁克商人）",
    ]
    assert "F." in state.bible
    assert "F. 著名的小说家" not in state.bible
    assert "F. 著名的小说家" in state.bible["F."].aliases
    assert "继父（因斯布鲁克商人）" in state.bible
    assert bible_row(state, "r·") is state.bible["F."]

    assert apply_merge(state, "著名小说家r", "F.") is True
    assert "著名小说家r" in state.bible["F."].aliases
    for plan_name in ("r·", "著名小说家r", "F. 著名的小说家"):
        row = bible_row(state, plan_name)
        assert row is not None and row.name == "F.", plan_name


def test_a_present_panel_gets_41_and_a_flashback_does_not() -> None:
    state = _novelist_state()
    apply_merge(state, "F. 著名的小说家", "F.")
    apply_merge(state, "著名小说家r", "F.")

    present = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p1a",
            characters=["r·"],
            timeline="present",
            setting_ref="his apartment",
            action="A slim young man in a sport suit reads the newspaper",
        ),
    )
    flashback = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2a",
            characters=["r·"],
            timeline="past",
            setting_ref="a memory",
            action="A slim young man in a sport suit reads the newspaper",
        ),
    )

    assert "about 41 years old" in present
    assert "young man" not in present.lower()
    assert "about 41 years old" not in flashback
    assert "young man" in flashback.lower()


def test_resolve_alias_merge_uses_the_same_missing_canonical_repair() -> None:
    state = _novelist_state()
    state.alias_candidates = [
        AliasCandidate(
            alias="F. 著名的小说家",
            canonical="F.",
            reason="reconcile",
            confidence="low",
        )
    ]

    observation = resolve_alias(
        state,
        alias="F. 著名的小说家",
        canonical="F.",
        decision="merge",
        reason="same novelist",
    )

    assert "merged" in observation
    assert [character.name for character in state.characters] == [
        "F.",
        "继父（因斯布鲁克商人）",
    ]
    assert "F." in state.bible


def test_reconciled_stage_outfits_are_copied_to_the_row() -> None:
    from core.agent.tools import _apply_recon_stages
    from core.schemas import CharacterCanon, CharacterStage

    state = _novelist_state()
    apply_merge(state, "F. 著名的小说家", "F.")
    apply_merge(state, "著名小说家r", "F.")
    state.bible["F."].face_lock = "about 41 years old, a man"
    canon = CharacterCanon(
        canonical_name="F.",
        aliases=["F. 著名的小说家", "著名小说家r"],
        role="著名小说家，信件接收者",
        gender="male",
        narrative_function="letter_reader",
        stages=[
            CharacterStage(
                stage="adult",
                outfit_lock="a dark present-day suit",
                hair_lock="Glossy youthful hair, held back lightly",
            ),
            CharacterStage(stage="default", outfit_lock="a grey suit"),
        ],
    )

    _apply_recon_stages(state, [canon])

    row = state.bible["F."]
    assert row.stage_outfits["adult"] == "a dark present-day suit"
    assert row.outfit_lock == "a dark present-day suit"
    assert row.narrative_function == "letter_reader"
    assert "youthful" not in row.hair_lock.lower()
    assert "youthful" not in row.stage_hair["adult"].lower()


def test_present_age_removes_a_mid_to_late_twenties_range_and_youthful_hair() -> None:
    from core.comic.visual_bible import apply_stated_age_to_face_lock

    face = apply_stated_age_to_face_lock(
        "Young man in his mid-to-late twenties, slim and tall, "
        "agile, bright and expressive face, charming playful youth, "
        "glossy youthful hair",
        41,
    )
    hair = strip_age_phrases("Glossy youthful hair, held back lightly, no white, no beard")

    assert "mid-to-" not in face
    assert "mid-to-late" not in face
    assert "youthful" not in face.lower()
    assert "youth" not in face.lower().replace("young", "")
    assert "about 41 years old" in face
    assert "youthful" not in hair.lower()


def test_a_present_prompt_drops_a_mid_to_late_range_and_youthful_hair() -> None:
    state = _novelist_state()
    state.bible["F. 著名的小说家"].face_lock = (
        "Young man in his mid-to-late twenties, slim and tall, "
        "agile, bright and expressive face, charming playful youth"
    )
    state.bible[
        "F. 著名的小说家"
    ].hair_lock = "Glossy youthful hair, held back lightly, no white, no beard"
    prompt = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p1a",
            characters=["R"],
            timeline="present",
            setting_ref="Vienna station",
            action="Young man in his mid-to-late twenties holding a hat",
        ),
    )
    lowered = prompt.lower()

    assert "about 41 years old" in lowered
    assert "mid-to-" not in lowered
    assert "mid-to-late" not in lowered
    assert "youthful" not in lowered
    assert "playful youth" not in lowered


def test_present_face_drops_style_boyish_and_shiny_hair_and_restores_silver_temples() -> None:
    state = AgentState(
        out_dir="/tmp/x",
        source_text="今天是他生日。四十一岁了。",
        style_guide="manhua ink",
    )
    state.characters = [
        CharacterAsset(
            name="r",
            role="novelist",
            l1_prompt=(
                "about 41 years old, manhua/comic style: clean black ink line art, "
                "soft cel shading, flat colors, cinematic panel composition, "
                "elegant writer, tall, shiny hair, playful boyish charm"
            ),
        )
    ]
    state.bible = {
        "r": BibleCharacter(
            name="r",
            role="novelist",
            face_lock=state.characters[0].l1_prompt,
            hair_lock="",
            outfit_lock="a suit",
        )
    }

    _derive_bible_rows(state)
    present = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p1",
            characters=["r"],
            timeline="present",
            setting_ref="station",
            action="r at the station",
        ),
    )
    flashback = panel_prompt(
        state,
        PagePanelSpec(
            panel_id="p2",
            characters=["r"],
            timeline="past",
            setting_ref="memory",
            action="young r",
        ),
    )

    assert "about 41 years old" in present
    assert "dark hair with first silver strands at temples" in present
    for word in ("playful boyish charm", "boyish", "shiny hair", "cinematic panel composition"):
        assert word not in present.lower()
    assert "dark hair with first silver strands" not in flashback
    assert "about 41" not in flashback
