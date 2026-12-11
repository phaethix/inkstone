"""A present-day numeric age outranks a younger extracted/memory card."""

from __future__ import annotations

from core.agent.state import AgentState, BibleCharacter, ChapterRef
from core.agent.tools import _derive_bible_rows
from core.comic.visual_bible import (
    infer_gender,
    infer_narrative_function,
    stated_present_age,
)
from core.schemas import CharacterAsset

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
