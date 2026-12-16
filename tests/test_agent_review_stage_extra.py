"""Review catches a wrong stage, an extra person and Latin cursive on a Chinese letter."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import _review
from core.api import ChatProvider
from core.schemas import CharacterAsset, ComicPagePlan, ComicPagePlanSet


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 36), (30, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


class ReviewChat(ChatProvider):
    def __init__(self, **payload):
        self.payload = payload

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return {
            "consistent": True,
            "redraw": False,
            "issues": [],
            "note": "matches",
            **self.payload,
        }


def _state(tmp_path: Path, action: str, characters: list[str]) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        style_guide="ink",
        source_text="你，从来也没有认识过我的你啊！",
    )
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
            outfit_lock="a patched grey pinafore",
            stage_outfits={"child": "a patched grey pinafore"},
        ),
    }
    state.pages = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="p1",
                panels=[
                    {
                        "panel_id": "p1",
                        "action": action,
                        "characters": characters,
                        "setting_ref": "street",
                        "timeline": "past",
                    }
                ],
            )
        ],
    )
    state.panels = []
    return state


def _art(tmp_path: Path) -> PanelArt:
    path = tmp_path / "p.png"
    path.write_bytes(_png_bytes())
    return PanelArt(panel_id="p1", page_id="p1", path=str(path), prompt="a refined man")


def test_an_adult_writer_drawn_as_a_boy_is_redrawn(tmp_path):
    state = _state(
        tmp_path,
        "A small car stops; the writer leaps out and the girl opens the door.",
        ["作家", "女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]
    chat = ReviewChat(note="The boy has a refined appearance and is leaping from the car.")

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("child/teen stage" in issue for issue in art.issues)


def test_a_wrong_stage_flag_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "A small car stops; the writer leaps out and the girl opens the door.",
        ["作家", "女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]

    asyncio.run(_review(state, ReviewChat(stage_consistent=False), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("child/teen stage" in issue for issue in art.issues)


def test_an_extra_person_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "The 13-year-old girl stands at the doorway while a grey-haired butler dusts.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]

    asyncio.run(_review(state, ReviewChat(extra_person=True), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("outside the planned cast" in issue for issue in art.issues)


def test_an_extra_child_note_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "The 13-year-old girl stands at the doorway while a grey-haired butler dusts.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]

    asyncio.run(_review(state, ReviewChat(note="There is an extra child in an apron."), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("outside the planned cast" in issue for issue in art.issues)


def test_latin_cursive_on_a_chinese_letter_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "Close-up of the letter, Chinese handwriting.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    art.prompt = "visible handwriting is decorative and must not be readable as English"
    state.panels = [art]

    asyncio.run(_review(state, ReviewChat(latin_handwriting=True), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("Latin cursive" in issue for issue in art.issues)


def test_a_western_cursive_note_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "Close-up of the letter, Chinese handwriting.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]

    asyncio.run(_review(state, ReviewChat(note="The letter is in western cursive."), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("Latin cursive" in issue for issue in art.issues)


def test_a_named_character_reported_missing_forces_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "Close on the girl's flushed face.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]
    chat = ReviewChat(note="The 女写信人 is not visible; the image shows 女同学 instead.")

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("missing or replaced" in issue for issue in art.issues)


def test_an_adult_staged_as_a_child_forces_a_redraw_from_a_note(tmp_path):
    state = _state(
        tmp_path,
        "The mother stands in the doorway beside the bed.",
        ["她的儿子"],
    )
    art = _art(tmp_path)
    state.panels = [art]
    chat = ReviewChat(
        note=(
            "The mother is visible in the doorway, but she is drawn as a young "
            "girl in a grey pleated skirt."
        )
    )

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("child/teen stage" in issue for issue in art.issues)


def test_negated_extra_and_missing_notes_do_not_force_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "The 13-year-old girl stands at the doorway while a grey-haired butler dusts.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]
    chat = ReviewChat(
        visible_action=(
            "The 13-year-old girl stands at the doorway while a grey-haired butler dusts."
        ),
        visible_people=[
            {
                "name": "女写信人",
                "apparent_stage": "child",
                "outfit": "a patched grey pinafore",
                "action": "stands at the doorway",
            },
            {
                "name": "约翰",
                "apparent_stage": "elder",
                "outfit": "a butler coat",
                "action": "dusts",
            },
        ],
        note=(
            "No extra person, no missing cast, no Latin-handwriting issue. "
            "No extra or missing persons."
        ),
    )

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False


def test_negated_latin_note_does_not_force_a_redraw(tmp_path):
    state = _state(
        tmp_path,
        "Close-up of the letter, Chinese handwriting.",
        ["女写信人"],
    )
    art = _art(tmp_path)
    state.panels = [art]
    chat = ReviewChat(
        visible_action="Close-up of the letter, Chinese handwriting.",
        visible_people=[
            {
                "name": "女写信人",
                "apparent_stage": "child",
                "outfit": "a patched grey pinafore",
                "action": "Close-up of the letter, Chinese handwriting.",
            }
        ],
        note="The visible handwriting shows Chinese-style strokes, not Latin cursive.",
    )

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False
