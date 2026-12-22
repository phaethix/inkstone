"""Cross-chapter Visual Bible reuse and critique/redraw budget convergence."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from PIL import Image

from core.agent import tools
from core.agent.chapters import chapter_slice
from core.agent.loop import fresh_state
from core.agent.panel_review import keep_review_defect
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.comic.visual_bible import stated_present_age
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    StoryElements,
)

WRITER = "F·"
BUTLER = "the writer's butler John"
GIRL = "the girl (young narrator, age 13 in flashback)"
MOTHER = "the woman's mother"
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
WRITER_FACE = "about 41 years old, a dark-haired adult man"
WRITER_HAIR = "dark, neatly styled"
WRITER_OUTFIT = "a tailored wool three-piece suit with a waistcoat"
BUTLER_FACE = "an elderly grey-haired butler"
BUTLER_HAIR = "gray-white hair, neatly combed back"
BUTLER_OUTFIT = "formal early-1910s butler's livery with a wing collar"
GIRL_FACE = "a thirteen-year-old girl with dark hair"
GIRL_OUTFIT = "plain modest early-1910s children's clothing"
MOTHER_FACE = "a reserved widow in mourning"
MOTHER_OUTFIT = "a long dark high-necked mourning gown"
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH2_SOURCE = chapter_slice(BOOK, 1).text
NITPICKS = [
    "Wide, low-angle composition: the camera is not below the subject looking up",
    "Gaze is directed upward/off to the side rather than dropped to the date",
    "Newspaper is open and mostly flat on the lower table rather than half-open",
    "The shot specifies F· in a sports suit, but the image shows a tailored three-piece suit",
]
INVENTORY_NOISE = "visible inventory does not confirm exactly the depicted people"
SEVERE_MISSING = "a named character in the panel spec is missing or replaced"
SEVERE_BLANK = "the panel is blank unreadable art"


def _png(path: Path, color: str = "gray") -> Path:
    Image.new("RGB", (32, 48), color).save(path)
    return path


def _chapter1(parent: Path) -> AgentState:
    chapter = parent / "chapters" / "chapter_0000"
    chapter.mkdir(parents=True)
    state = AgentState(
        out_dir=str(chapter),
        source_text="第一章\n著名小说家回到维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="male",
                role="protagonist, the famous novelist",
                narrative_function="protagonist",
                aliases=["R·"],
                face_lock=WRITER_FACE,
                hair_lock=WRITER_HAIR,
                outfit_lock=WRITER_OUTFIT,
                stage_outfits={"adult@present": WRITER_OUTFIT},
            ),
            BUTLER: BibleCharacter(
                name=BUTLER,
                gender="male",
                role="the writer's old butler",
                narrative_function="servant",
                aliases=["old John"],
                face_lock=BUTLER_FACE,
                hair_lock=BUTLER_HAIR,
                outfit_lock=BUTLER_OUTFIT,
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="young narrator, age 13 in flashback",
                narrative_function="letter_writer",
                aliases=["the girl", "the mysterious woman (letter's author)"],
                face_lock=GIRL_FACE,
                outfit_lock=GIRL_OUTFIT,
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the widow of a poor accountant",
                narrative_function="parent",
                face_lock=MOTHER_FACE,
                outfit_lock=MOTHER_OUTFIT,
            ),
        },
        characters=[
            CharacterAsset(name=WRITER),
            CharacterAsset(name=BUTLER),
            CharacterAsset(name=GIRL),
            CharacterAsset(name=MOTHER),
        ],
    )
    tools.persist_shared_bible(state, parent)
    return state


def _chapter2(parent: Path) -> AgentState:
    chapter = parent / "chapters" / "chapter_0001"
    chapter.mkdir(parents=True, exist_ok=True)
    state = fresh_state(
        CH2_SOURCE,
        source_path="letter-from-an-unknown-woman.txt",
        out_dir=str(chapter),
        image_budget=20,
        max_turns=50,
        chapter_index=1,
        chapter_heading="第二章",
    )
    state.chapters = [ChapterRef(index=0, heading="第二章", text=CH2_SOURCE, read=True)]
    tools.seed_shared_bible(state, parent)
    return state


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


class _ExtractChat:
    reports_tool_name = True

    def __init__(self, characters: list[dict], style_guide: str = "a later restyle") -> None:
        self.characters = characters
        self.style_guide = style_guide
        self.requests: list[list[dict]] = []

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        self.requests.append(messages)
        return {
            "characters": self.characters,
            "settings": [],
            "style_guide": self.style_guide,
        }


def test_later_chapter_reuses_canonical_cast_across_languages(tmp_path):
    parent = tmp_path / "book-out"
    _chapter1(parent)
    later = _chapter2(parent)
    chat = _ExtractChat(
        [
            {
                "name": "作家",
                "role": "楼上邻居；二十五岁的年轻著名作家",
                "l1_prompt": "A handsome twenty-five-year-old man, neat short brown hair",
            },
            {
                "name": "约翰",
                "role": "作家的忠仆；善良的老人",
                "l1_prompt": "An elderly servant in his sixties",
            },
            {
                "name": "她",
                "role": "叙述者；十三岁到十五岁的邻居女孩",
                "l1_prompt": "A thirteen-year-old girl with neat black hair",
            },
            {
                "name": "母亲",
                "role": "她的母亲；靠养老金生活",
                "l1_prompt": "A middle-aged woman in her forties",
            },
            {
                "name": "女同学",
                "role": "她的同学；好奇、爱讽刺的女孩",
                "l1_prompt": "A thirteen-year-old schoolgirl",
            },
        ]
    )

    asyncio.run(tools._extract_cast(later, chat))
    tools._derive_bible_rows(later)

    names = [character.name for character in later.characters]
    assert WRITER in names
    assert BUTLER in names
    assert GIRL in names
    assert MOTHER in names
    assert "作家" not in names
    assert "约翰" not in names
    assert "她" not in names
    assert "母亲" not in names
    writer = tools.bible_row(later, WRITER)
    butler = tools.bible_row(later, BUTLER)
    girl = tools.bible_row(later, GIRL)
    mother = tools.bible_row(later, MOTHER)
    assert writer is not None and writer.face_lock == WRITER_FACE
    assert writer.hair_lock == WRITER_HAIR
    assert writer.outfit_lock == WRITER_OUTFIT
    assert butler is not None and butler.outfit_lock == BUTLER_OUTFIT
    assert girl is not None and girl.face_lock == GIRL_FACE
    assert mother is not None and mother.outfit_lock == MOTHER_OUTFIT
    assert later.style_guide == STYLE
    assert later.era == ERA
    prompt = " ".join(
        str(part.get("content") or "")
        for message in chat.requests[0]
        for part in (message if isinstance(message.get("content"), list) else [message])
    )
    assert WRITER in prompt
    assert BUTLER in prompt


def test_shared_bible_dedupes_translated_and_merged_rows(tmp_path):
    parent = tmp_path / "book-out"
    first = _chapter1(parent)
    first.bible.pop(GIRL)
    first.bible["the mysterious woman (letter's author)"] = BibleCharacter(
        name="the mysterious woman (letter's author)",
        gender="female",
        aliases=["the mysterious woman"],
        face_lock="about 41 years old",
        outfit_lock="a navy jacket over a white blouse and a grey skirt",
    )
    tools.persist_shared_bible(first, parent)
    first.bible[GIRL] = BibleCharacter(
        name=GIRL,
        gender="female",
        aliases=["the girl", "the mysterious woman (letter's author)"],
        face_lock=GIRL_FACE,
        outfit_lock=GIRL_OUTFIT,
    )
    first.bible.pop("the mysterious woman (letter's author)")
    tools.persist_shared_bible(first, parent)

    later = _chapter2(parent)
    later.characters = [
        CharacterAsset(name="作家", role="著名作家"),
        CharacterAsset(name="约翰", role="作家的忠仆"),
        CharacterAsset(name="她", role="叙述者女孩"),
        CharacterAsset(name="母亲", role="她的母亲"),
    ]
    tools._reuse_established_cast(later)
    tools._derive_bible_rows(later)
    tools.persist_shared_bible(later, parent)

    payload = _shared(parent)
    bible = payload["bible"]
    names = set(bible)
    assert "作家" not in names
    assert "约翰" not in names
    assert "她" not in names
    assert "母亲" not in names
    assert "the mysterious woman (letter's author)" not in names
    writer = _row_for(bible, WRITER, "作家")
    butler = _row_for(bible, BUTLER, "约翰")
    girl = _row_for(bible, GIRL, "她")
    assert writer["face_lock"] == WRITER_FACE
    assert writer["outfit_lock"] == WRITER_OUTFIT
    assert butler["outfit_lock"] == BUTLER_OUTFIT
    assert girl["face_lock"] == GIRL_FACE
    assert payload["style_guide"] == STYLE
    assert payload["era"] == ERA
    assert "mandarin-collar" not in json.dumps(bible, ensure_ascii=False)


def test_returning_writer_is_not_locked_as_the_narrators_age():
    state = AgentState(out_dir="/tmp/round23-age", source_text=CH2_SOURCE)
    state.chapters = [ChapterRef(index=0, text=CH2_SOURCE, read=True, chars=len(CH2_SOURCE))]
    state.era = ERA
    state.characters = [
        CharacterAsset(
            name="作家",
            role="楼上邻居；二十五岁的年轻著名作家",
            l1_prompt="A handsome twenty-five-year-old man, neat short brown hair",
        ),
        CharacterAsset(
            name="她",
            role="叙述者；十三岁到十五岁的邻居女孩",
            l1_prompt="A thirteen-year-old girl",
        ),
        CharacterAsset(
            name="女同学",
            role="她的同学；好奇、爱讽刺的女孩",
            l1_prompt="A thirteen-year-old schoolgirl",
        ),
    ]

    tools._derive_bible_rows(state)

    writer = state.bible["作家"]
    classmate = state.bible["女同学"]
    assert "about 13 years old" not in writer.face_lock
    assert "13 years old" not in writer.face_lock
    assert stated_present_age(CH2_SOURCE, name="作家", role="著名作家") != 13
    assert "about 13 years old" not in classmate.face_lock
    ages = [
        token
        for token in (writer.face_lock, classmate.face_lock)
        if "13" in token and "25" in token
    ]
    assert ages == []


def test_european_era_outfit_lock_rejects_mandarin_collar_and_keeps_stage_livery():
    state = AgentState(
        out_dir="/tmp/round23-outfit",
        source_text=CH2_SOURCE,
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
    )
    state.bible = {
        "约翰": BibleCharacter(
            name="约翰",
            gender="male",
            outfit_lock="a slate-blue mandarin-collar tunic with dark trousers",
            stage_outfits={
                "elder@present": (
                    "neat dark servant's jacket with brass buttons; matching dark trousers"
                )
            },
        ),
        "伟大的指挥家": BibleCharacter(
            name="伟大的指挥家",
            gender="male",
            outfit_lock="a slate-blue mandarin-collar tunic with dark trousers",
        ),
    }

    tools._sanitize_bible_looks(state)

    for row in state.bible.values():
        blob = " ".join([row.outfit_lock, *row.stage_outfits.values()]).casefold()
        assert "mandarin-collar" not in blob
        assert "mandarin collar" not in blob
    assert (
        "servant" in state.bible["约翰"].outfit_lock.casefold()
        or "jacket" in state.bible["约翰"].outfit_lock.casefold()
    )


def test_established_style_survives_later_extract_and_bible(tmp_path):
    parent = tmp_path / "book-out"
    _chapter1(parent)
    later = _chapter2(parent)
    tools._merge_cast(
        later,
        StoryElements(
            characters=[CharacterAsset(name="作家", role="著名作家")],
            style_guide="a later chapter restyle with tank tops",
        ),
    )
    later.style_guide = "reconcile invented a new style"
    tools._keep_established_book_locks(later)

    assert later.style_guide == STYLE
    assert later.era == ERA
    assert later.era_forbidden_wardrobe[: len(FORBIDDEN)] == FORBIDDEN


def _review_checks(**overrides) -> dict:
    checks = {
        "gender_consistent": True,
        "age_consistent": True,
        "stage_consistent": True,
        "missing_named": False,
        "extra_person": False,
        "latin_handwriting": False,
        "action_consistent": False,
        "age": 41,
        "stage": "adult",
    }
    checks.update(overrides)
    return checks


def test_critique_drops_camera_and_prop_nitpicks():
    checks = _review_checks()
    for nitpick in NITPICKS:
        assert keep_review_defect(nitpick, checks) is False, nitpick
    assert keep_review_defect(SEVERE_MISSING, checks) is True
    assert keep_review_defect("an extra person stands in the background", checks) is True
    assert keep_review_defect("drawn as an adult rather than a child", checks) is True
    assert keep_review_defect("visible outfit contradicts the era wardrobe", checks) is True
    assert keep_review_defect(SEVERE_BLANK, checks) is True
    assert keep_review_defect(INVENTORY_NOISE, checks) is True


def _eight_panel_state(tmp_path: Path, *, issues: list[str], redraws: int = 2) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=CH2_SOURCE,
        image_budget=20,
        image_calls=20,
        chat_budget=100,
        max_turns=50,
        max_redraws=2,
        target_pages=2,
        panel_budget=8,
        era=ERA,
        style_guide=STYLE,
    )
    panels = []
    arts = []
    for index in range(8):
        panel_id = f"p{index + 1}"
        spec = PagePanelSpec(
            panel_id=panel_id,
            action="the writer reads at the desk",
            characters=[WRITER],
            setting_ref="a quiet study",
            source_beat="the writer reads at the desk",
            caption="the writer reads at the desk",
        )
        path = _png(tmp_path / f"{panel_id}.png", "navy")
        panels.append(spec)
        arts.append(
            PanelArt(
                panel_id=panel_id,
                page_id="page1" if index < 4 else "page2",
                path=str(path),
                prompt="drawn panel",
                consistent=False,
                redraw_requested=True,
                redraws=redraws,
                issues=list(issues),
                review_note="; ".join(issues),
                reviewed_shot="seen",
            )
        )
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[
            ComicPagePlan(page_id="page1", panels=panels[:4]),
            ComicPagePlan(page_id="page2", panels=panels[4:]),
        ],
    )
    state.panels = arts
    state.characters = [CharacterAsset(name=WRITER)]
    state.bible = {
        WRITER: BibleCharacter(
            name=WRITER,
            gender="male",
            face_lock=WRITER_FACE,
            outfit_lock=WRITER_OUTFIT,
        )
    }
    return state


def test_exhausted_nitpick_redraws_accept_best_so_far_and_letter(tmp_path):
    state = _eight_panel_state(tmp_path, issues=NITPICKS)

    tools.accept_best_so_far_panels(state)

    assert all(not art.redraw_requested for art in state.panels)
    assert tools.production_next_step(state) == "letter_pages"
    letter = tools._letter_pages(state)
    assert letter.startswith("lettered "), letter
    assert tools.production_next_step(state) == "export"


def test_exhausted_severe_defects_still_block_lettering_and_ask(tmp_path):
    state = _eight_panel_state(tmp_path, issues=[SEVERE_MISSING, SEVERE_BLANK])
    for art in state.panels:
        art.path = str(tmp_path / "missing.png")

    tools.accept_best_so_far_panels(state)

    assert all(art.redraw_requested for art in state.panels)
    letter = tools._letter_pages(state)
    assert letter.startswith("cannot letter:")
    assert tools.production_next_step(state) == "ask_user how to resolve the blocked panels"
    question = "Should I accept the remaining drawn panels or stop?"
    result = tools._ask_user(state, tools.Decision(action="ask_user", question=question))
    assert "ask_user refused" not in result
    assert state.status == "awaiting_user"


def test_blank_or_missing_panels_are_never_accepted_as_best_so_far(tmp_path):
    state = _eight_panel_state(tmp_path, issues=NITPICKS)
    blank = tmp_path / "blank.png"
    Image.new("RGB", (32, 48), "white").save(blank)
    state.panels[0].path = str(blank)
    state.panels[0].issues = [SEVERE_BLANK]
    state.panels[1].path = str(tmp_path / "gone.png")

    tools.accept_best_so_far_panels(state)

    assert state.panels[0].redraw_requested
    assert state.panels[1].redraw_requested
    assert tools._letter_pages(state).startswith("cannot letter:")
