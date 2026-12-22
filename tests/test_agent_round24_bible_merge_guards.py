"""Round 24 Visual Bible merge guards and outfit fallbacks.

Live 2-chapter E2E on ``letter-from-an-unknown-woman`` merged the heroine into
the dead son because ``of the narrator`` was read as the narrator slot, folded
Ferdinand onto the widow, and stamped unrelated men with the same brown
cardigan fallback.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.agent import tools
from core.agent.gates import apply_merge
from core.agent.loop import fresh_state
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import (
    deterministic_outfit_lock,
    identities_compatible,
    infer_narrative_function,
    is_generic_fallback_outfit,
    strip_possessive_mentions,
)
from core.schemas import CharacterAsset

HEROINE = "陌生女人"
DEAD_SON = "死去的孩子"
WIDOW = "寡妇"
FERDINAND = "斐迪南"
NOVELIST = "著名小说家"
DRUNK = "酒鬼丈夫"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition. Period-accurate early-1910s "
    "Viennese wardrobe."
)
FORBIDDEN = [
    "modern sportswear or athleisure (no sneakers, hoodies, or tracksuits)",
    "any post-1920s garment",
    "Chinese or East-Asian costume (era is strictly Central European)",
]
BROWN_CARDIGAN_MALE = "a brown cardigan over a cream shirt with grey trousers"
BROWN_CARDIGAN_FEMALE = "a brown cardigan over a cream dress"


def _shared(parent: Path) -> dict:
    return json.loads((parent / "visual_bible.json").read_text(encoding="utf-8"))


def _chapter_state(parent: Path, index: int, source: str) -> AgentState:
    chapter = parent / "chapters" / f"chapter_{index:04d}"
    chapter.mkdir(parents=True, exist_ok=True)
    state = AgentState(
        out_dir=str(chapter),
        source_text=source,
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
    )
    return state


def test_possessive_roles_keep_the_head_noun_not_the_related_person():
    assert "narrator" not in strip_possessive_mentions("The dead son of the narrator").casefold()
    assert "narrator" not in strip_possessive_mentions("narrator's son").casefold()
    assert strip_possessive_mentions("叙述者的儿子") == "儿子"
    assert "protagonist" not in strip_possessive_mentions("mother of the protagonist").casefold()
    assert "writer" not in strip_possessive_mentions("butler of the writer").casefold()
    assert infer_narrative_function(name=DEAD_SON, role="The dead son of the narrator") == "child"
    assert infer_narrative_function(name=FERDINAND, role="the widow's suitor") == "extra"
    assert tools._cast_identity_slot(DEAD_SON, "The dead son of the narrator", [], "child") == ""
    heroine_slot = tools._cast_identity_slot(
        HEROINE, "narrator/letter writer", ["十三岁的女孩"], "letter_writer"
    )
    assert heroine_slot == "narrator"
    assert tools._cast_identity_slot(FERDINAND, "the widow's suitor", [], "extra") == ""
    widow_slot = tools._cast_identity_slot(
        WIDOW, "The mother of the thirteen-year-old girl", [], "parent"
    )
    assert widow_slot == "parent"


def test_dead_son_of_the_narrator_never_merges_with_the_heroine(tmp_path):
    parent = tmp_path / "book-out"
    chapter = _chapter_state(parent, 0, "第一章\n我的儿子昨天死了。")
    chapter.bible = {
        DEAD_SON: BibleCharacter(
            name=DEAD_SON,
            gender="male",
            role="The dead son of the narrator",
            narrative_function="child",
            aliases=["我的儿子"],
            face_lock="eyes closed, hands folded on his chest",
            outfit_lock="a white child's shirt",
            stage_faces={
                "child@past": "smart black eyes that have been closed",
            },
        ),
        HEROINE: BibleCharacter(
            name=HEROINE,
            gender="female",
            role="narrator/letter writer",
            narrative_function="letter_writer",
            aliases=["十三岁的女孩", "unnamed"],
            face_lock="shy; timid; quiet; daughter of a poor accountant's widow",
            outfit_lock="plain modest early-1910s children's clothing",
            stage_faces={
                "teen@past": "shy; timid; quiet; daughter of a poor accountant's widow",
                "adult@present": "wrote a scraggy twenty-to-thirty-page letter",
            },
        ),
    }
    chapter.characters = [
        CharacterAsset(name=DEAD_SON, role="The dead son of the narrator"),
        CharacterAsset(name=HEROINE, role="narrator/letter writer"),
    ]
    tools.persist_shared_bible(chapter, parent)

    bible = _shared(parent)["bible"]
    assert DEAD_SON in bible
    assert HEROINE in bible
    son = bible[DEAD_SON]
    heroine = bible[HEROINE]
    assert son["gender"] == "male"
    assert heroine["gender"] == "female"
    assert HEROINE not in son.get("aliases", [])
    assert "十三岁的女孩" not in son.get("aliases", [])
    assert "unnamed" not in son.get("aliases", [])
    assert "teen@past" not in (son.get("stage_faces") or {})
    assert "adult@present" not in (son.get("stage_faces") or {})
    assert "shy; timid" not in (son.get("face_lock") or "")

    later = fresh_state(
        "第二章\n我十三岁。",
        source_path="letter-from-an-unknown-woman.txt",
        out_dir=str(parent / "chapters" / "chapter_0001"),
        image_budget=8,
        max_turns=16,
        chapter_index=1,
        chapter_heading="第二章",
    )
    tools.seed_shared_bible(later, parent)
    later.characters = [
        CharacterAsset(name="十三岁的女孩", role="叙述者；十三岁的邻居女孩"),
        CharacterAsset(name=DEAD_SON, role="叙述者的儿子"),
    ]
    tools._reuse_established_cast(later)
    names = [character.name for character in later.characters]
    assert HEROINE in names
    assert DEAD_SON in names
    girl = tools.bible_row(later, "十三岁的女孩") or tools.bible_row(later, HEROINE)
    son_row = tools.bible_row(later, DEAD_SON)
    assert girl is not None and girl.name == HEROINE
    assert son_row is not None and son_row.name == DEAD_SON
    assert girl.gender == "female"
    assert son_row.gender == "male"


def test_cross_gender_and_incompatible_function_merges_are_blocked(tmp_path):
    assert not identities_compatible(
        gender_a="male",
        gender_b="female",
        function_a="child",
        function_b="letter_writer",
        role_a="The dead son of the narrator",
        role_b="narrator/letter writer",
    )
    assert not identities_compatible(
        gender_a="female",
        gender_b="male",
        function_a="parent",
        function_b="extra",
        role_a="The mother of the thirteen-year-old girl",
        role_b="the widow's suitor",
    )
    assert not identities_compatible(
        gender_a="male",
        gender_b="male",
        function_a="servant",
        function_b="protagonist",
        role_a="butler",
        role_b="famous novelist",
    )

    parent = tmp_path / "book-out"
    chapter = _chapter_state(parent, 0, "第一章\n寡妇和她的女儿。")
    chapter.bible = {
        WIDOW: BibleCharacter(
            name=WIDOW,
            gender="female",
            role="The mother of the thirteen-year-old girl",
            narrative_function="parent",
            aliases=["寒酸的会计员的寡妇", "母亲"],
            face_lock="a reserved widow in mourning",
            outfit_lock="a long dark high-necked mourning gown",
        ),
        HEROINE: BibleCharacter(
            name=HEROINE,
            gender="female",
            role="narrator/letter writer",
            narrative_function="letter_writer",
            aliases=["十三岁的女孩"],
            outfit_lock="plain modest early-1910s children's clothing",
        ),
    }
    chapter.characters = [
        CharacterAsset(name=WIDOW, role="The mother of the thirteen-year-old girl"),
        CharacterAsset(name=HEROINE, role="narrator/letter writer"),
    ]
    tools.persist_shared_bible(chapter, parent)

    later_dir = parent / "chapters" / "chapter_0001"
    later_dir.mkdir(parents=True, exist_ok=True)
    later = AgentState(
        out_dir=str(later_dir),
        source_text="第二章\n斐迪南向母亲求婚。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
    )
    tools.seed_shared_bible(later, parent)
    later.characters = [
        CharacterAsset(name=WIDOW, role="The mother of the thirteen-year-old girl"),
        CharacterAsset(name=FERDINAND, role="the widow's suitor"),
        CharacterAsset(name="十三岁的女孩", role="叙述者女孩"),
    ]
    later.bible[FERDINAND] = BibleCharacter(
        name=FERDINAND,
        gender="male",
        role="the widow's suitor",
        narrative_function="extra",
        face_lock="an older merchant from Innsbruck",
        outfit_lock="a dark wool travelling coat",
    )
    tools._reuse_established_cast(later)
    tools.persist_shared_bible(later, parent)

    bible = _shared(parent)["bible"]
    widow = bible[WIDOW]
    assert FERDINAND not in widow.get("aliases", [])
    assert FERDINAND in bible
    assert bible[FERDINAND]["gender"] == "male"
    names = [character.name for character in later.characters]
    assert FERDINAND in names
    assert WIDOW in names

    merge_state = AgentState(
        out_dir=str(tmp_path / "merge"),
        source_text="斐迪南向寡妇求婚。",
        characters=[
            CharacterAsset(name=WIDOW, role="The mother of the thirteen-year-old girl"),
            CharacterAsset(
                name=FERDINAND, role="the widow's suitor", l1_prompt="an older merchant"
            ),
        ],
        bible={
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="The mother of the thirteen-year-old girl",
                narrative_function="parent",
            ),
            FERDINAND: BibleCharacter(
                name=FERDINAND,
                gender="male",
                role="the widow's suitor",
                narrative_function="extra",
            ),
        },
    )
    assert apply_merge(merge_state, FERDINAND, WIDOW) is False
    assert FERDINAND in merge_state.bible
    assert FERDINAND not in merge_state.bible[WIDOW].aliases


def test_generic_brown_cardigan_fallback_does_not_stamp_unrelated_characters(tmp_path):
    parent = tmp_path / "book-out"
    state = _chapter_state(parent, 0, "第一章\n著名小说家回到维也纳。")
    state.characters = [
        CharacterAsset(
            name=NOVELIST,
            role="famous novelist, letter reader",
            l1_prompt="a dark-haired adult man",
        ),
        CharacterAsset(
            name=DRUNK,
            role="the drunken neighbour husband",
            l1_prompt="a coarse adult man",
        ),
        CharacterAsset(
            name=DEAD_SON,
            role="The dead son of the narrator",
            l1_prompt="eyes closed, hands folded on his chest",
        ),
        CharacterAsset(
            name=WIDOW,
            role="The mother of the thirteen-year-old girl",
            l1_prompt="a reserved widow in mourning",
        ),
        CharacterAsset(
            name=HEROINE,
            role="narrator/letter writer",
            l1_prompt="a quiet woman writing a letter",
        ),
    ]
    tools._derive_bible_rows(state)
    tools.persist_shared_bible(state, parent)

    outfits = {name: row.outfit_lock for name, row in state.bible.items()}
    assert outfits[NOVELIST] != outfits[DRUNK]
    assert outfits[NOVELIST] != outfits[DEAD_SON]
    assert outfits[DRUNK] != outfits[DEAD_SON]
    assert outfits[WIDOW] != outfits[HEROINE]
    for outfit in outfits.values():
        assert outfit != BROWN_CARDIGAN_MALE
        assert outfit != BROWN_CARDIGAN_FEMALE
    child_outfit = outfits[DEAD_SON].casefold()
    assert "grey trousers" not in child_outfit
    assert "cardigan" not in child_outfit
    assert any(token in child_outfit for token in ("child", "sailor", "shorts", "knee"))
    widow_outfit = outfits[WIDOW].casefold()
    assert "cardigan" not in widow_outfit
    novelist_outfit = outfits[NOVELIST].casefold()
    assert "cardigan" not in novelist_outfit

    bible = _shared(parent)["bible"]
    persisted = [row["outfit_lock"] for row in bible.values()]
    assert len(persisted) == len(set(persisted))
    assert BROWN_CARDIGAN_MALE not in persisted
    assert BROWN_CARDIGAN_FEMALE not in persisted

    hashed = {
        deterministic_outfit_lock(
            name,
            state.bible[name].gender,
            era=ERA,
            style_guide=STYLE,
            forbidden=FORBIDDEN,
            role=state.bible[name].role,
            narrative_function=state.bible[name].narrative_function,
        )
        for name in (NOVELIST, DRUNK, DEAD_SON)
    }
    assert BROWN_CARDIGAN_MALE not in hashed
    assert is_generic_fallback_outfit(BROWN_CARDIGAN_MALE)
