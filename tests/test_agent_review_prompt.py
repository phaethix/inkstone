"""Review sees the panel spec and only redraws on stated contradictions."""

from __future__ import annotations

import asyncio
import base64
import io
import re
from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import _render, _review, _review_image
from core.api import ChatProvider, ImageOutput
from core.schemas import CharacterAsset, ComicPagePlan, ComicPagePlanSet


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 36), (30, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _png_output() -> ImageOutput:
    return ImageOutput("b64", "png", base64.b64encode(_png_bytes()).decode("ascii"))


class FakeImage:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
        return _png_output()


class ReviewChat(ChatProvider):
    def __init__(self) -> None:
        self.messages = None

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        self.messages = messages
        return {"consistent": True, "redraw": False, "issues": [], "note": "matches"}


def _page_set(*panel_ids: str) -> ComicPagePlanSet:
    panels = [
        {
            "panel_id": panel_id,
            "action": f"action for {panel_id}",
            "characters": ["R"],
            "setting_ref": "desk",
        }
        for panel_id in panel_ids
    ]
    return ComicPagePlanSet(
        unit_id="u1",
        pages=[ComicPagePlan(page_id="page1", purpose="test", panels=panels)],
    )


def _state(tmp_path: Path, *panel_ids: str) -> AgentState:
    # The source states the present age for this person; the panel/review code
    # must not borrow a number from a stored card or from another scene.
    state = AgentState(
        out_dir=str(tmp_path),
        style_guide="manhua ink",
        source_text="小说家R今天四十一岁。",
    )
    state.characters = [
        CharacterAsset(
            name="R",
            role="小说家",
            l1_prompt="R, a woman of about 41 years old with glossy hair",
        ),
    ]
    state.bible = {
        "R": BibleCharacter(
            name="R",
            identity_line="identity: R (female, letter_reader)",
            role="小说家",
            gender="female",
            face_lock=(
                "a woman of about 41 years old with glossy hair, "
                "standing in her Vienna apartment parlor"
            ),
            hair_lock="",  # explicitly no color stated
            outfit_lock="a grey coat",
        )
    }
    state.pages = _page_set(*panel_ids)
    return state


def test_review_prompt_uses_the_panels_own_time_and_each_persons_stage(tmp_path):
    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = ReviewChat()

    asyncio.run(_review_image(chat, state, art))

    system = re.sub(r"\s+", " ", chat.messages[0]["content"]).lower()
    assert "panel's own time" in system
    assert "each person's own stage" in system
    assert "do not apply this check to a child/teen or to a past scene" in system
    for book_word in ("41", "silver", "mother", "writer", "butler", "dead son"):
        assert book_word not in system


def test_a_child_stage_review_does_not_apply_the_adult_age(tmp_path):
    state = _state(tmp_path, "p1")
    state.pages.pages[0].panels[0].action = "the girl in her school dress"
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = ReviewChat()

    asyncio.run(_review_image(chat, state, art))

    user = re.sub(r"\s+", " ", chat.messages[1]["content"][0]["text"]).lower()
    assert "stage: child" in user
    assert "about 41" not in user
    assert "age: about" not in user


def test_review_prompt_does_not_invent_an_unspecified_hair_color(tmp_path):
    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = ReviewChat()

    review = asyncio.run(_review_image(chat, state, art))

    assert review.consistent is True
    assert chat.messages is not None
    system = re.sub(r"\s+", " ", chat.messages[0]["content"]).lower()
    user = re.sub(r"\s+", " ", chat.messages[1]["content"][0]["text"]).lower()
    assert "does not state a hair color" in system
    assert "blond hair or dark hair is not a contradiction" in system
    assert "action: action for p1" in user
    assert "setting: desk" in user
    assert "hair: not stated (do not infer a color)" in user
    assert "gender: female (locked)" in user
    assert "age: about 41 (present-day)" in user
    assert "stated appearance" in user
    # The card's old scene is not a stated appearance fact for this panel.
    assert "parlor" not in user
    assert "apartment" not in user


class HairRedrawChat(ChatProvider):
    def __init__(self) -> None:
        self.calls = 0

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        self.calls += 1
        return {
            "consistent": False,
            "redraw": True,
            "issues": ["the hair is light blond"],
            "note": "hair color mismatch",
            "visible_action": "action for p1",
            "visible_people": [
                {
                    "name": "R",
                    "apparent_stage": "adult",
                    "outfit": "a grey coat",
                    "action": "action for p1",
                }
            ],
        }


def test_unstated_hair_color_does_not_request_a_redraw(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    message = asyncio.run(_review(state, HairRedrawChat(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False
    assert "unstated hair color is not a defect" in art.review_note
    assert "not a defect" in message


def test_a_stated_hair_color_can_still_be_a_redraw_reason(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    # The color is stated by this moment's source, not by the card alone.
    state.source_text += " R has dark hair."
    state.bible["R"].hair_lock = "dark hair"
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, HairRedrawChat(), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True


class GenderAgeReviewChat(ChatProvider):
    def __init__(self, *, gender_consistent=None, age_consistent=None):
        self.gender_consistent = gender_consistent
        self.age_consistent = age_consistent

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return {
            "consistent": True,
            "redraw": False,
            "issues": [],
            "note": "The named character matches.",
            "visible_action": "action for p1",
            "visible_people": [
                {
                    "name": "R",
                    "apparent_stage": "adult",
                    "outfit": "a grey coat",
                    "action": "action for p1",
                }
            ],
            "gender_consistent": self.gender_consistent,
            "age_consistent": self.age_consistent,
        }


def test_a_locked_gender_mismatch_forces_a_redraw_despite_the_name(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    message = asyncio.run(_review(state, GenderAgeReviewChat(gender_consistent=False), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("locked gender" in issue for issue in art.issues)
    assert "redraw" in message


def test_a_locked_present_age_mismatch_forces_a_redraw(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, GenderAgeReviewChat(age_consistent=False), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("present-day age" in issue for issue in art.issues)


class HairPlusNonDefectChat(ChatProvider):
    def __init__(self, issues):
        self.issues = issues

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return {
            "consistent": False,
            "redraw": True,
            "issues": self.issues,
            "note": "otherwise the pose is consistent",
            "visible_action": "action for p1",
            "visible_people": [
                {
                    "name": "R",
                    "apparent_stage": "adult",
                    "outfit": "a grey coat",
                    "action": "action for p1",
                }
            ],
        }


def test_hair_only_complaints_do_not_keep_a_redraw_when_other_text_is_positive(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = HairPlusNonDefectChat(
        [
            "the image invents a specific hair color/texture the cast does not state",
            "the child under the sheet is consistent",
            "the light sash is a minor detail",
        ]
    )

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False
    assert art.issues == []
    assert "unstated hair color is not a defect" in art.review_note


def test_a_real_defect_keeps_the_redraw_alive_next_to_a_hair_complaint(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = HairPlusNonDefectChat(
        [
            "the image invents a hair color the cast does not state",
            "the named character is missing from the panel",
        ]
    )

    asyncio.run(_review(state, chat, "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("missing" in issue for issue in art.issues)


def test_a_failed_review_is_not_a_reviewed_verdict(tmp_path):
    class FailingReviewChat(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            raise RuntimeError("review endpoint returned no usable verdict")

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    message = asyncio.run(_review(state, FailingReviewChat(), "p1"))

    assert art.consistent is None
    assert art.redraw_requested is False
    assert art.review_failed is True
    assert state.reviewed_panel_ids() == []
    assert "review failed" in message


def test_the_review_inventory_is_stored_with_the_panel(tmp_path):
    class InventoryChat(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            return {
                "consistent": True,
                "redraw": False,
                "issues": [],
                "note": "the named adult waits at the desk",
                "visible_people": [
                    {
                        "name": "R",
                        "apparent_stage": "adult",
                        "apparent_age": "late thirties",
                        "action": "sitting at the desk",
                    }
                ],
                "visible_action": "sitting at the desk",
                "action_consistent": True,
            }

    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, InventoryChat(), "p1"))

    assert art.review_visible_people == [
        {
            "name": "R",
            "apparent_stage": "adult",
            "apparent_age": "late thirties",
            "action": "sitting at the desk",
            "outfit": "",
        }
    ]
    assert art.review_visible_action == "sitting at the desk"
    assert art.review_checks["action_consistent"] is True


def test_the_review_action_resolves_a_style_prohibition_before_looking(tmp_path):
    state = _state(tmp_path, "p1")
    state.style_guide = "manhua ink; no smoking depiction"
    state.pages.pages[0].panels[
        0
    ].action = "R sits at the desk, a thin cigarette smoke rising, holding a letter."
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = ReviewChat()

    asyncio.run(_review_image(chat, state, art))

    user = re.sub(r"\s+", " ", chat.messages[1]["content"][0]["text"]).lower()
    assert "cigarette" not in user
    assert "holding a letter" in user


def test_redraw_refuses_while_other_drawn_panels_are_unreviewed(tmp_path):
    state = _state(tmp_path, "p1", "p2")
    first = tmp_path / "p1.png"
    second = tmp_path / "p2.png"
    first.write_bytes(_png_bytes())
    second.write_bytes(_png_bytes())
    state.panels = [
        PanelArt(
            panel_id="p1",
            page_id="page1",
            path=str(first),
            consistent=True,
            redraw_requested=True,
            redraws=1,
        ),
        PanelArt(panel_id="p2", page_id="page1", path=str(second), consistent=None),
    ]
    image = FakeImage()

    message = asyncio.run(_render(state, image, "p1", "fix the coat", redraw=True))

    assert "finish or review the other planned panel" in message
    assert "p2" in message
    assert image.calls == 0
    assert state.panels[0].consistent is True


def test_redraw_marks_the_panel_unreviewed(tmp_path):
    state = _state(tmp_path, "p1")
    first = tmp_path / "p1.png"
    first.write_bytes(_png_bytes())
    state.panels = [
        PanelArt(
            panel_id="p1",
            page_id="page1",
            path=str(first),
            consistent=True,
            redraw_requested=True,
        ),
    ]
    image = FakeImage()

    message = asyncio.run(_render(state, image, "p1", "fix the coat", redraw=True))

    assert image.calls == 1
    assert state.panels[0].redraws == 1
    assert state.panels[0].consistent is None
    assert "unreviewed until review_panel" in message


def test_a_prompt_without_the_stated_age_is_not_itself_a_redraw(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="a woman at a desk, single comic panel",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, GenderAgeReviewChat(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False


def test_a_prompt_that_carries_41_is_not_forced_for_that_reason(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="a woman of about 41 years old at a desk",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, GenderAgeReviewChat(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False


def test_possessive_child_setting_does_not_tag_the_adult_as_child(tmp_path):
    state = _state(tmp_path, "p1")
    state.pages.pages[0].panels[0].setting_ref = "Child’s deathbed scene"
    state.pages.pages[0].panels[
        0
    ].action = "Outside the inset, in the margin: the mother's hands grip the table"
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]
    chat = ReviewChat()

    asyncio.run(_review_image(chat, state, art))

    user = re.sub(r"\s+", " ", chat.messages[1]["content"][0]["text"]).lower()
    assert "stage: child" not in user
    assert "mother's hands" in user


def test_youthful_prompt_words_force_a_present_age_redraw(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="about 41 years old, glossy youthful hair, playful youth",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, GenderAgeReviewChat(age_consistent=True), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("younger face" in issue for issue in art.issues)


def test_the_review_prompt_does_not_require_a_specific_age_look(tmp_path):
    state = _state(tmp_path, "p1")
    art = PanelArt(panel_id="p1", page_id="page1", path=str(tmp_path / "p1.png"))
    Path(art.path).write_bytes(_png_bytes())
    chat = ReviewChat()

    asyncio.run(_review_image(chat, state, art))

    system = re.sub(r"\s+", " ", chat.messages[0]["content"]).lower()
    assert "specific number" in system
    assert "unless the stated appearance gives it" in system
    assert "late-twenties" not in system
    assert "silver" not in system


def test_a_flashback_panel_does_not_get_the_adult_age_check(tmp_path):
    from core.agent.tools import _review

    state = _state(tmp_path, "p1")
    state.pages.pages[0].panels[0].timeline = "past"
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="a young man of about 41",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, GenderAgeReviewChat(age_consistent=False), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False


def test_a_keep_note_about_a_stated_age_is_not_second_guessed_by_book_words(tmp_path):
    from core.agent.tools import _review

    class AgeKeepChat(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            return {
                "consistent": True,
                "redraw": False,
                "issues": [],
                "note": "The visible adult face matches the stated age.",
                "visible_action": "action for p1",
                "visible_people": [
                    {
                        "name": "R",
                        "apparent_stage": "adult",
                        "outfit": "a grey coat",
                        "action": "action for p1",
                    }
                ],
                "gender_consistent": True,
                "age_consistent": True,
            }

    state = _state(tmp_path, "p1")
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="about 41 years old, a woman",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, AgeKeepChat(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False


def test_absent_silver_temples_are_not_required_unless_the_source_states_them(tmp_path):
    from core.agent.tools import _review

    class NoSilverChat(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            return {
                "consistent": True,
                "redraw": False,
                "issues": [],
                "note": "matches",
                "visible_silver_temples": False,
                "visible_action": "action for p1",
                "visible_people": [
                    {
                        "name": "R",
                        "apparent_stage": "adult",
                        "outfit": "a grey coat",
                        "action": "action for p1",
                    }
                ],
            }

    state = _state(tmp_path, "p1")
    art = PanelArt(
        panel_id="p1",
        page_id="page1",
        path=str(tmp_path / "p1.png"),
        prompt="about 41 years old, a woman",
    )
    Path(art.path).write_bytes(_png_bytes())
    state.panels = [art]

    asyncio.run(_review(state, NoSilverChat(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False
    assert not any("silver" in issue for issue in art.issues)
