"""Generalized agent behavior: tool-call recovery, stage/timeline, era wardrobe."""

from __future__ import annotations

import asyncio
from pathlib import Path

from PIL import Image

from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import _review, panel_prompt
from core.api import ChatProvider
from core.api.chat_provider import ToolCall, ToolCallMissing, recover_tool_call_from_content
from core.schemas import CharacterAsset, ComicPagePlan, ComicPagePlanSet, PagePanelSpec


def _panel(action: str, cast: list[str], timeline: str = "present") -> PagePanelSpec:
    return PagePanelSpec(
        panel_id="p1",
        action=action,
        setting_ref="a room",
        characters=cast,
        timeline=timeline,
    )


def _state(tmp_path: Path = Path("/tmp/x")) -> AgentState:
    return AgentState(out_dir=str(tmp_path), source_text="今天他四十一岁。")


def test_a_complete_call_in_content_is_recovered_but_fragments_and_prose_are_not():
    tools = [{"type": "function", "function": {"name": "render_panel"}}]
    call = recover_tool_call_from_content(
        "<tool_call><function=render_panel><parameter=panel_id>p1a</parameter>"
        "</function></tool_call>",
        tools,
    )
    assert call == ToolCall("render_panel", {"panel_id": "p1a"})

    fragment = "<parameter=panel_id>\np1a\n</parameter>\n</function>\n</tool_call>"
    assert recover_tool_call_from_content(fragment, tools) is None
    assert recover_tool_call_from_content("I will draw p1a next.", tools) is None
    assert (
        recover_tool_call_from_content(
            "<tool_call><function=not_a_tool><parameter=x>1</parameter></function></tool_call>",
            tools,
        )
        is None
    )


class _MissingToolChat(ChatProvider):
    reports_tool_name = True

    def __init__(self) -> None:
        self.calls = 0

    async def chat_tool_call(self, messages, tools, **kwargs):
        self.calls += 1
        raise ToolCallMissing(
            "fragment without a function name",
            content="<parameter=panel_id>\np1a\n</parameter>\n</function></tool_call>",
        )

    async def chat_function_call(self, *args, **kwargs):  # pragma: no cover - direct path only
        raise AssertionError("the director should use chat_tool_call")


def test_an_unusable_tool_reply_pauses_instead_of_poisoning_the_checkpoint(tmp_path: Path):
    state = fresh_state(
        "第一章\n文。",
        source_path="book.txt",
        out_dir=str(tmp_path),
        image_budget=0,
        max_turns=4,
        chat_budget=8,
    )
    chat = _MissingToolChat()

    result = asyncio.run(
        run_comic_agent(state, chat, None, state_path=tmp_path / "agent_state.json")
    )

    assert result.status == "paused"
    assert result.stop_reason == "tool_call_missing"
    assert result.error == ""
    assert chat.calls == 2
    assert (tmp_path / "agent_state.json").is_file()
    saved = AgentState.load(tmp_path / "agent_state.json")
    assert saved.status == "paused"
    assert saved.stop_reason == "tool_call_missing"


def test_placeholder_stage_does_not_turn_a_mother_into_a_child():
    state = _state()
    state.characters = [CharacterAsset(name="母亲", role="mother", l1_prompt="a woman")]
    state.bible = {
        "母亲": BibleCharacter(
            name="母亲",
            role="mother",
            gender="female",
            face_lock="a woman",
            hair_lock="dark hair",
            outfit_lock="a dress",
            stage_outfits={"child": "N/A"},
            stage_hair={"child": "N/A"},
        )
    }
    prompt = panel_prompt(
        state,
        _panel("the girl opens the door while the mother waits", ["母亲"]),
    ).lower()
    assert "stage: adult" in prompt.split("identity: girl")[0]
    assert "stage: child" in prompt.split("identity: girl")[1]
    assert "n/a" not in prompt
    # The card's hair is not in the source, so it is not this moment's look.
    assert "hair: dark hair" not in prompt


def test_a_real_child_stage_on_an_adult_parent_does_not_own_a_girl_cue():
    state = _state()
    state.characters = [CharacterAsset(name="母亲", role="mother", l1_prompt="a woman")]
    state.bible = {
        "母亲": BibleCharacter(
            name="母亲",
            role="mother",
            gender="female",
            face_lock="a woman",
            hair_lock="dark hair",
            outfit_lock="a plain dress",
            stage_outfits={"child": "a girl's school dress", "adult": "a plain dress"},
            stage_hair={"child": "braids", "adult": "dark hair"},
        )
    }
    prompt = panel_prompt(
        state,
        _panel("the girl opens the door while the mother waits", ["母亲"]),
    ).lower()
    assert "stage: adult" in prompt.split("identity: girl")[0]
    assert "stage: child" in prompt.split("identity: girl")[1]
    assert "a girl's school dress" not in prompt
    assert "braids" not in prompt
    assert "stage: adult" in prompt


def test_a_child_stage_does_not_use_the_later_life_face_or_hair():
    state = _state()
    state.source_text = "Years ago W wore a school dress."
    state.characters = [CharacterAsset(name="W", role="writer", l1_prompt="a woman")]
    state.bible = {
        "W": BibleCharacter(
            name="W",
            role="writer",
            gender="female",
            face_lock="gaunt, sick-looking, pale strained face, dark eye sockets",
            hair_lock="silver hair",
            outfit_lock="a present dress",
            stage_outfits={"child": "a school dress", "adult": "a present dress"},
            stage_hair={"child": "braids", "adult": "silver hair"},
        )
    }
    prompt = panel_prompt(state, _panel("the girl by the window", ["W"], timeline="past"))
    assert "stage: child" in prompt
    # The dress is in the source. The braids are only on the card.
    assert "braids" not in prompt
    assert "a school dress" in prompt
    assert "gaunt" not in prompt
    assert "sick-looking" not in prompt
    assert "silver hair" not in prompt


def test_an_earlier_only_stage_lock_is_not_borrowed_for_a_later_scene():
    state = _state()
    state.bible = {
        "W": BibleCharacter(
            name="W",
            role="writer",
            gender="female",
            face_lock="a woman",
            hair_lock="glossy youthful hair",
            outfit_lock="a present dress",
            stage_hair={"child": "braids"},
            stage_outfits={"child": "a school dress"},
        )
    }
    prompt = panel_prompt(state, _panel("the woman at the desk", ["W"]))
    assert "glossy youthful hair" not in prompt.lower()
    assert "braids" not in prompt.lower()
    assert "a school dress" not in prompt.lower()
    assert "outfit:" not in prompt.lower()


def test_past_age_wording_is_removed_without_removing_a_young_look():
    state = _state()
    state.bible = {
        "M": BibleCharacter(
            name="M",
            gender="male",
            face_lock="a distinguished man in his early 41s, a young man of about 41 years old",
            hair_lock="short hair",
            outfit_lock="a suit",
        )
    }
    prompt = panel_prompt(state, _panel("the man waits", ["M"], timeline="past"))
    assert "41" not in prompt
    assert "for" not in prompt.lower().replace("before", "")
    # The source does not state this face, so the age-laden lock is not stored.
    assert "young man" not in prompt.lower()


def test_a_missing_hair_lock_is_not_replaced_with_silver_temples():
    state = _state()
    state.bible = {
        "M": BibleCharacter(
            name="M",
            gender="male",
            face_lock="about 41 years old, a man",
            hair_lock="",
            outfit_lock="a suit",
        )
    }
    prompt = panel_prompt(state, _panel("the man waits", ["M"]))
    assert "silver" not in prompt.lower()
    assert "grey hair" not in prompt.lower()


def test_era_forbidden_wardrobe_is_used_but_scene_stated_clothing_stays():
    state = _state()
    state.era = "Vienna c.1900"
    state.era_forbidden_wardrobe = ["hoodie", "sneakers"]
    state.bible = {
        "M": BibleCharacter(
            name="M",
            gender="male",
            face_lock="a man",
            hair_lock="dark hair",
            outfit_lock="a suit",
        )
    }
    plain = panel_prompt(state, _panel("the man waits", ["M"]))
    assert "Vienna c.1900" in plain
    assert "hoodie" in plain and "sneakers" in plain

    stated = panel_prompt(state, _panel("the man wears his sneakers after the game", ["M"]))
    assert "sneakers after the game" in stated
    assert "must not add: hoodie" in stated
    assert "must not add: hoodie, sneakers" not in stated


def test_an_unsourced_outfit_the_era_forbids_is_not_put_on_the_person():
    state = _state()
    state.era = "Vienna c.1900"
    state.era_forbidden_wardrobe = ["hoodie"]
    state.bible = {
        "M": BibleCharacter(
            name="M",
            gender="male",
            face_lock="a man",
            hair_lock="dark hair",
            outfit_lock="a hoodie",
        )
    }
    prompt = panel_prompt(state, _panel("the man waits", ["M"]))
    assert "outfit: a hoodie" not in prompt.lower()
    assert "must not add: hoodie" in prompt


class _ConsistentReview(ChatProvider):
    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return {"consistent": True, "redraw": False, "issues": [], "note": "matches"}


def test_review_rejects_a_later_life_face_on_a_child_panel(tmp_path: Path):
    state = _state(tmp_path)
    state.bible = {
        "C": BibleCharacter(
            name="C",
            role="girl",
            gender="female",
            face_lock="a girl with braids",
            hair_lock="braids",
            outfit_lock="a school dress",
        )
    }
    spec = _panel("the girl by the window", ["C"], timeline="past")
    state.pages = ComicPagePlanSet(
        unit_id="u", pages=[ComicPagePlan(page_id="p1", purpose="test", panels=[spec])]
    )
    path = tmp_path / "p1.png"
    Image.new("RGB", (8, 8), (10, 10, 10)).save(path)
    art = PanelArt(
        panel_id="p1",
        page_id="p1",
        path=str(path),
        prompt="gaunt, sick-looking, pale strained face, dark eye sockets",
    )
    state.panels = [art]

    asyncio.run(_review(state, _ConsistentReview(), "p1"))

    assert art.consistent is False
    assert art.redraw_requested is True
    assert any("later-life face" in issue for issue in art.issues)


class _PastAgeReview(ChatProvider):
    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return {
            "consistent": True,
            "redraw": False,
            "issues": [],
            "note": "matches",
            "age_consistent": False,
            "visible_action": "the young man waits",
            "visible_people": [
                {
                    "name": "M",
                    "apparent_stage": "adult",
                    "outfit": "a suit",
                    "action": "the young man waits",
                }
            ],
        }


def test_review_ignores_age_and_stage_flags_where_the_panel_has_no_adult_present_age(
    tmp_path: Path,
):
    state = _state(tmp_path)
    state.bible = {
        "M": BibleCharacter(
            name="M",
            gender="male",
            face_lock="a young man",
            hair_lock="dark hair",
            outfit_lock="a suit",
        )
    }
    spec = _panel("the young man waits", ["M"], timeline="past")
    state.pages = ComicPagePlanSet(
        unit_id="u", pages=[ComicPagePlan(page_id="p1", purpose="test", panels=[spec])]
    )
    path = tmp_path / "p1.png"
    Image.new("RGB", (8, 8), (10, 10, 10)).save(path)
    art = PanelArt(panel_id="p1", page_id="p1", path=str(path), prompt="a young man")
    state.panels = [art]

    asyncio.run(_review(state, _PastAgeReview(), "p1"))

    assert art.consistent is True
    assert art.redraw_requested is False
