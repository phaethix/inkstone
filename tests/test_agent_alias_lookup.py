"""A kept or low-confidence alias must not turn another person into the novelist."""

from __future__ import annotations

import asyncio

from core.agent.gates import bible_row, is_pronoun_alias, resolve_alias
from core.agent.state import AgentState, AliasCandidate, BibleCharacter, ChapterRef
from core.agent.tools import _apply_recon_stages, _build_bible, _derive_bible_rows
from core.schemas import CharacterAsset, CharacterCanon

NOVELIST = "famous novelist r"


def _state() -> AgentState:
    state = AgentState(out_dir="/tmp/x", source_text="他一言不发。")
    state.characters = [
        CharacterAsset(name=NOVELIST, role="novelist", l1_prompt="a man"),
        CharacterAsset(name="old john", role="servant", l1_prompt="an old servant"),
    ]
    state.bible = {
        NOVELIST: BibleCharacter(
            name=NOVELIST,
            role="novelist",
            face_lock="a man",
            aliases=["old john", "famous novelist r", "R", "F.", "作家", "著名的小说家"],
        ),
        "old john": BibleCharacter(name="old john", role="servant", face_lock="an old servant"),
    }
    return state


def test_a_kept_alias_is_removed_from_the_novelist_row() -> None:
    state = _state()
    state.alias_candidates = [AliasCandidate(alias="old john", canonical=NOVELIST, decision="")]

    observation = resolve_alias(
        state,
        alias="old john",
        canonical=NOVELIST,
        decision="keep",
    )

    assert "kept" in observation
    assert "old john" not in state.bible[NOVELIST].aliases
    assert bible_row(state, "old john").name == "old john"


def test_a_low_confidence_alias_is_not_copied_onto_the_canonical_row() -> None:
    state = _state()
    state.characters = [CharacterAsset(name=NOVELIST, role="novelist", l1_prompt="a man")]
    state.bible = {
        NOVELIST: BibleCharacter(
            name=NOVELIST,
            role="novelist",
            face_lock="a man",
            aliases=["old john", "R"],
        )
    }
    state.alias_candidates = [AliasCandidate(alias="old john", canonical=NOVELIST, decision="")]

    _derive_bible_rows(state)

    assert "old john" not in state.bible[NOVELIST].aliases
    assert bible_row(state, "old john") is None


def test_recon_aliases_do_not_reintroduce_a_kept_name() -> None:
    state = _state()
    state.alias_candidates = [AliasCandidate(alias="old john", canonical=NOVELIST, decision="keep")]
    canon = CharacterCanon(
        canonical_name=NOVELIST,
        aliases=["old john", "R", "著名的小说家"],
        role="novelist",
        gender="male",
    )

    _apply_recon_stages(state, [canon])

    assert "old john" not in state.bible[NOVELIST].aliases
    assert "R" in state.bible[NOVELIST].aliases


def test_a_pronoun_is_not_a_stable_alias() -> None:
    assert is_pronoun_alias("她")
    assert is_pronoun_alias("him")
    assert not is_pronoun_alias("Mira")


def test_bible_does_not_record_a_pronoun_merge(tmp_path) -> None:
    class BibleChat:
        async def chat_function_call(self, messages, tools, choice, **kwargs):
            return {
                "merges": [
                    {
                        "alias": "她",
                        "canonical": "Mira",
                        "confidence": "low",
                        "reason": "same person",
                    }
                ],
                "keeps": [],
                "canons": [{"canonical_name": "Mira", "role": "clerk", "gender": "female"}],
                "style_guide": "",
                "era": "",
            }

    state = AgentState(out_dir=str(tmp_path), source_text="她站在门口。")
    state.chapters = [
        ChapterRef(index=0, text="她站在门口。", read=True, chars=len("她站在门口。"))
    ]
    state.characters = [CharacterAsset(name="Mira", role="clerk", l1_prompt="a clerk")]

    asyncio.run(_build_bible(state, BibleChat()))

    assert state.alias_candidates == []
    assert "她" not in (state.bible.get("Mira").aliases if state.bible.get("Mira") else [])


def test_short_names_do_not_fall_back_to_the_novelist() -> None:
    state = _state()
    state.characters = [CharacterAsset(name=NOVELIST, role="novelist", l1_prompt="a man")]
    state.bible = {
        NOVELIST: BibleCharacter(
            name=NOVELIST,
            role="novelist",
            face_lock="a man",
            aliases=["R", "F.", "作家", "著名的小说家"],
        )
    }

    for name in ("old john", "约翰", "仆人", "母亲", "儿子", "她", "他"):
        row = bible_row(state, name)
        assert row is None or row.name != NOVELIST, name

    assert bible_row(state, "r").name == NOVELIST
    assert bible_row(state, "r·").name == NOVELIST
    assert bible_row(state, "R").name == NOVELIST
    assert bible_row(state, "F.").name == NOVELIST
    assert bible_row(state, NOVELIST).name == NOVELIST
