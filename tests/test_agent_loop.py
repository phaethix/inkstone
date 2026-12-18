"""tests/test_agent_loop.py — the comic director chooses tools. No network."""

import asyncio
import base64
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

from core.agent.loop import fresh_state, run_comic_agent
from core.api import ChatProvider, ImageOutput, ToolCall
from tests.agent_responses import shot_response


def _png_output() -> ImageOutput:
    buf = io.BytesIO()
    Image.new("RGB", (32, 48), (30, 30, 30)).save(buf, format="PNG")
    return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


class FakeImage:
    def __init__(self):
        self.calls = 0
        self.prompts: list[str] = []

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
        self.prompts.append(prompt)
        return _png_output()


def _scripted_call(item: dict) -> ToolCall:
    """Accept either an explicit ``tool`` script row or a legacy action row."""
    if "tool" in item:
        return ToolCall(str(item["tool"]), dict(item.get("arguments") or {}))
    name = str(item.get("action") or "")
    if item.get("done"):
        return ToolCall("report_done", {"summary": str(item.get("summary") or "")})
    arguments = {key: value for key, value in item.items() if key not in {"action", "done"}}
    return ToolCall(name, arguments)


class ScriptedChat(ChatProvider):
    """Returns the next director decision, or a fixed stage payload, by tool name."""

    reports_tool_name = True

    def __init__(self, decisions, reviews=None):
        self.decisions = list(decisions)
        self.reviews = list(reviews or [])

    async def chat_tool_call(self, messages, tools, **kwargs):
        if not self.decisions:
            raise AssertionError("director asked for a turn the script does not have")
        return _scripted_call(self.decisions.pop(0))

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        if name == "decide":
            if not self.decisions:
                raise AssertionError("director asked for a turn the script does not have")
            return self.decisions.pop(0)
        if name == "extract_story_elements":
            return {
                "characters": [{"name": "叶文洁", "l1_prompt": "a woman with short black hair"}],
                "settings": [{"name": "雷达峰", "scene_prompt": "a mountain radar station"}],
                "style_guide": "manhua ink",
            }
        if name == "plan_comic_pages":
            return {
                "unit_id": "u0000",
                "pages": [
                    {
                        "page_id": "page1",
                        "purpose": "arrival",
                        "panels": [
                            {
                                "panel_id": "p1",
                                "action": "she looks at the antenna",
                                "characters": ["叶文洁"],
                                "setting_ref": "雷达峰",
                            }
                        ],
                    }
                ],
            }
        if name == "review_panel":
            if not self.reviews:
                return {
                    "consistent": True,
                    "note": "叶文洁 appears as an adult.",
                    "visible_action": "she looks at the antenna",
                    "visible_people": [
                        {
                            "name": "叶文洁",
                            "apparent_stage": "adult",
                            "action": "she looks at the antenna",
                        }
                    ],
                }
            return self.reviews.pop(0)
        return shot_response(name, "叶文洁")


def _run(tmp_path, chat, *, budget=4, max_turns=12, answer=None, source="叶文洁望着天线。"):
    state = fresh_state(
        source,
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=budget,
        max_turns=max_turns,
    )
    image = FakeImage()
    result = asyncio.run(
        run_comic_agent(
            state,
            chat,
            image,
            state_path=tmp_path / "agent_state.json",
            answer=answer,
        )
    )
    return result, image


def test_director_draws_reviews_and_exports(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "export"},
            {"action": "finish", "summary": "one page"},
        ]
    )
    state, image = _run(tmp_path, chat)
    assert state.status == "completed"
    assert image.calls == 1
    assert "person A" in image.prompts[0]
    assert "叶文洁" not in image.prompts[0]
    assert state.panels[0].consistent is True
    assert Path(state.export_path).is_file()
    assert (tmp_path / "agent_state.json").is_file()


def test_redraw_follows_a_failed_review(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "redraw_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "export"},
            {"action": "finish", "summary": "redrawn"},
        ],
        reviews=[
            {"consistent": False, "redraw": True, "issues": ["hair"], "note": "wrong hair"},
            {
                "consistent": True,
                "note": "叶文洁 appears as an adult.",
                "visible_action": "she looks at the antenna",
                "visible_people": [
                    {
                        "name": "叶文洁",
                        "apparent_stage": "adult",
                        "action": "she looks at the antenna",
                    }
                ],
            },
        ],
    )
    state, image = _run(tmp_path, chat)
    assert image.calls == 2
    assert state.panels[0].redraws == 1
    assert state.panels[0].consistent is True
    assert state.status == "completed"


def test_spent_image_budget_does_not_call_the_provider(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "ask_user", "question": "The image budget is spent. Stop here?"},
        ]
    )
    state, image = _run(tmp_path, chat, budget=0)
    assert image.calls == 0
    assert any("image budget" in line for line in state.observations)
    assert state.status == "awaiting_user"


def test_extract_before_read_is_refused_and_the_director_recovers(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "extract_cast"},
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "ask_user", "question": "stop"},
        ]
    )
    state, _image = _run(tmp_path, chat)
    assert any("read a chapter" in line for line in state.observations)
    assert state.chapters[0].read is True
    assert state.status == "awaiting_user"


def test_ask_user_pauses_and_answer_resumes(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "ask_user", "question": "Merge 叶文洁 and 文洁?"},
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "ask_user", "question": "done"},
        ]
    )
    state, _image = _run(tmp_path, chat)
    assert state.status == "awaiting_user"
    assert state.pending_question.startswith("Merge")
    resumed = asyncio.run(
        run_comic_agent(
            state,
            chat,
            FakeImage(),
            state_path=tmp_path / "agent_state.json",
            answer="keep them separate",
        )
    )
    assert resumed.chapters[0].read is True
    assert any(line.startswith("user:") for line in resumed.observations)
    assert resumed.status == "awaiting_user"


def test_agent_command_reads_a_missing_book_as_agent(monkeypatch, capsys, tmp_path):
    from core import cli

    monkeypatch.setattr(
        sys,
        "argv",
        ["inkstone", "agent", "--book", "missing.txt", "--out", str(tmp_path)],
    )
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 1
    assert "book file not found" in capsys.readouterr().err
