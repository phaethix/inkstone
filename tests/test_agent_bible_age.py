"""A present-day numeric age outranks a younger extracted/memory card."""

from __future__ import annotations

from core.agent.state import AgentState, BibleCharacter, ChapterRef
from core.agent.tools import _derive_bible_rows
from core.comic.visual_bible import stated_present_age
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
