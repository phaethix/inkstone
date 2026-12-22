"""Cross-chapter shared Visual Bible merge and canonical name matching."""

from __future__ import annotations

import json
from pathlib import Path

from core.agent import tools
from core.agent.loop import fresh_state
from core.agent.state import AgentState, BibleCharacter
from core.schemas import CharacterAsset

NARRATOR_CH4 = "我（写信人／叙述者）"
ADDRESSEE_CH4 = "你（被信的读者／情郎）"
NARRATOR = "我"
ADDRESSEE = "你"
CHILD = "孩子"
ERA = "a European capital in the 1920s"
STYLE = "ink wash with restrained 1920s wardrobe"
NARRATOR_FACE = "a quiet oval face"
NARRATOR_HAIR = "short black hair"
NARRATOR_OUTFIT = "a dark wool coat over a high-collar blouse"
ADDRESSEE_FACE = "a narrow face with a straight nose"
ADDRESSEE_HAIR = "short dark hair"
ADDRESSEE_OUTFIT = "a charcoal suit with a white shirt"
CHILD_OUTFIT = "a cream blouse with a long charcoal skirt"


def _chapter4(parent: Path) -> AgentState:
    chapter = parent / "chapters" / "chapter_0003"
    chapter.mkdir(parents=True)
    state = AgentState(
        out_dir=str(chapter),
        source_text="第四章\nThe letter waits on the desk.",
        era=ERA,
        style_guide=STYLE,
        bible={
            NARRATOR_CH4: BibleCharacter(
                name=NARRATOR_CH4,
                gender="female",
                face_lock=NARRATOR_FACE,
                hair_lock=NARRATOR_HAIR,
                outfit_lock=NARRATOR_OUTFIT,
                stage_outfits={"adult": NARRATOR_OUTFIT},
            ),
            ADDRESSEE_CH4: BibleCharacter(
                name=ADDRESSEE_CH4,
                gender="male",
                face_lock=ADDRESSEE_FACE,
                hair_lock=ADDRESSEE_HAIR,
                outfit_lock=ADDRESSEE_OUTFIT,
                stage_outfits={"adult": ADDRESSEE_OUTFIT},
            ),
        },
        characters=[CharacterAsset(name=NARRATOR_CH4), CharacterAsset(name=ADDRESSEE_CH4)],
    )
    tools.persist_shared_bible(state, parent)
    return state


def _chapter5(parent: Path) -> AgentState:
    chapter = parent / "chapters" / "chapter_0004"
    chapter.mkdir(parents=True, exist_ok=True)
    return fresh_state(
        "第五章\nThe child waits beside the closed door.",
        source_path="book.txt",
        out_dir=str(chapter),
        image_budget=8,
        max_turns=16,
        chapter_index=4,
        chapter_heading="第五章",
    )


def _shared(parent: Path) -> dict:
    return json.loads((parent / "visual_bible.json").read_text(encoding="utf-8"))


def _row_for(bible: dict, *names: str) -> dict:
    for name in names:
        if name in bible:
            return bible[name]
    for row in bible.values():
        aliases = set(row.get("aliases") or [])
        if any(name in aliases or name == row.get("name") for name in names):
            return row
    raise AssertionError(f"no shared bible row for {names}")


def test_later_chapter_inherits_canonical_locks_from_shared_bible(tmp_path):
    parent = tmp_path / "book-out"
    _chapter4(parent)
    later = _chapter5(parent)
    tools.seed_shared_bible(later, parent)
    later.characters = [
        CharacterAsset(name=NARRATOR, l1_prompt="a woman writing a letter"),
        CharacterAsset(name=ADDRESSEE, l1_prompt="the man who receives the letter"),
        CharacterAsset(name=CHILD, l1_prompt="a child in the hallway"),
    ]
    tools._derive_bible_rows(later)

    narrator = tools.bible_row(later, NARRATOR)
    addressee = tools.bible_row(later, ADDRESSEE)
    assert narrator is not None
    assert addressee is not None
    assert narrator.face_lock == NARRATOR_FACE
    assert narrator.hair_lock == NARRATOR_HAIR
    assert narrator.outfit_lock == NARRATOR_OUTFIT
    assert narrator.gender == "female"
    assert addressee.face_lock == ADDRESSEE_FACE
    assert addressee.hair_lock == ADDRESSEE_HAIR
    assert addressee.outfit_lock == ADDRESSEE_OUTFIT
    assert addressee.gender == "male"
    assert later.style_guide == STYLE
    assert later.era == ERA


def test_persist_shared_bible_merges_without_flipping_locked_identity(tmp_path):
    parent = tmp_path / "book-out"
    _chapter4(parent)
    later = _chapter5(parent)
    tools.seed_shared_bible(later, parent)
    later.characters = [
        CharacterAsset(name=NARRATOR),
        CharacterAsset(name=ADDRESSEE),
        CharacterAsset(name=CHILD),
    ]
    later.style_guide = "a later chapter restyle"
    later.era = "a different decade"
    later.bible = {
        NARRATOR: BibleCharacter(
            name=NARRATOR,
            gender="female",
            face_lock="a different face",
            hair_lock="long hair",
            outfit_lock=CHILD_OUTFIT,
        ),
        ADDRESSEE: BibleCharacter(
            name=ADDRESSEE,
            gender="female",
            face_lock="a softer face",
            hair_lock="wavy hair",
            outfit_lock=CHILD_OUTFIT,
        ),
        CHILD: BibleCharacter(
            name=CHILD,
            gender="unknown",
            face_lock="a small round face",
            hair_lock="short hair",
            outfit_lock="a plain child's coat",
        ),
    }
    tools.persist_shared_bible(later, parent)

    payload = _shared(parent)
    bible = payload["bible"]
    narrator = _row_for(bible, NARRATOR_CH4, NARRATOR)
    addressee = _row_for(bible, ADDRESSEE_CH4, ADDRESSEE)
    child = _row_for(bible, CHILD)
    assert narrator["face_lock"] == NARRATOR_FACE
    assert narrator["hair_lock"] == NARRATOR_HAIR
    assert narrator["outfit_lock"] == NARRATOR_OUTFIT
    assert narrator["gender"] == "female"
    assert addressee["face_lock"] == ADDRESSEE_FACE
    assert addressee["hair_lock"] == ADDRESSEE_HAIR
    assert addressee["outfit_lock"] == ADDRESSEE_OUTFIT
    assert addressee["gender"] == "male"
    assert child["name"] == CHILD
    assert payload["style_guide"] == STYLE
    assert payload["era"] == ERA
