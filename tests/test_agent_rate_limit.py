"""A provider 429 pauses the director run instead of poisoning the checkpoint."""

from __future__ import annotations

import base64
import io
import json

from PIL import Image

from core import cli
from core.agent.cli import run_agent_command
from core.agent.state import AgentState
from core.api import ChatProvider, ImageOutput
from tests.agent_responses import shot_response

SOURCE = "第一章\n叶文洁望着天线。"


def _png_output() -> ImageOutput:
    buf = io.BytesIO()
    Image.new("RGB", (24, 36), (30, 30, 30)).save(buf, format="PNG")
    return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


class FakeImage:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
        return _png_output()


class RateLimitChat(ChatProvider):
    """Legacy decide scripts plus the stage payloads needed before the 429."""

    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.decide_calls = 0

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        if name == "decide":
            self.decide_calls += 1
            item = self.decisions.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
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
            return {
                "consistent": True,
                "visible_action": "looking at the antenna",
                "visible_people": [{"name": "叶文洁", "apparent_stage": "adult"}],
            }
        return shot_response(name, "叶文洁", sentence=2)


def _args(tmp_path):
    book = tmp_path / "story.txt"
    book.write_text(SOURCE, encoding="utf-8")
    return cli._build_parser().parse_args(
        [
            "agent",
            "--book",
            str(book),
            "--out",
            str(tmp_path / "run"),
            "--max-turns",
            "12",
        ]
    )


def _patch_providers(monkeypatch, chat, image):
    monkeypatch.setattr("core.agent.cli._providers_configured", lambda: True)
    monkeypatch.setattr("core.agent.cli.get_chat_provider", lambda: chat)
    monkeypatch.setattr("core.agent.cli.get_image_provider", lambda: image)


def test_rate_limit_pauses_and_a_plain_cli_rerun_resumes(tmp_path, monkeypatch):
    chat = RateLimitChat(
        [
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            RuntimeError("[AgnesChat] max retries (3) exceeded, last status 429"),
        ]
    )
    image = FakeImage()
    _patch_providers(monkeypatch, chat, image)
    args = _args(tmp_path)

    assert run_agent_command(args) == 0
    path = tmp_path / "run" / "agent_state.json"
    paused = AgentState.load(path)
    assert paused.status == "paused"
    assert paused.stop_reason == "rate_limit"
    assert paused.error == ""
    assert paused.pages is not None
    assert paused.panels[0].path
    assert paused.panels[0].reviewed_shot
    assert image.calls == 1

    trace = [
        json.loads(line)
        for line in (tmp_path / "run" / "agent_trace.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert any(
        row.get("kind") == "stop" and row.get("stop_reason") == "rate_limit" for row in trace
    )

    # The next plain run continues from the same checkpoint without --fresh.
    chat.decisions.extend(
        [
            {"action": "letter_pages"},
            {"action": "export", "export_format": "pdf"},
            {"action": "check_structure"},
            {"action": "finish", "summary": "resumed after rate limit"},
        ]
    )
    assert run_agent_command(args) == 0
    resumed = AgentState.load(path)
    assert resumed.status == "completed"
    assert resumed.panels[0].path == paused.panels[0].path
    assert resumed.stop_reason == ""


def test_a_non_rate_limit_runtime_error_stays_an_error(tmp_path, monkeypatch):
    chat = RateLimitChat(
        [
            {"action": "read_chapter", "chapter_index": 0},
            RuntimeError("director state is corrupt"),
        ]
    )
    _patch_providers(monkeypatch, chat, FakeImage())
    args = _args(tmp_path)

    assert run_agent_command(args) == 1
    state = AgentState.load(tmp_path / "run" / "agent_state.json")
    assert state.status == "error"
    assert state.stop_reason == "error"
    assert "director state is corrupt" in state.error


def test_rate_limit_predicate_is_narrow():
    from core.agent.loop import _is_rate_limit_error

    assert _is_rate_limit_error(
        RuntimeError("[AgnesChat] max retries (3) exceeded, last status 429")
    )
    assert not _is_rate_limit_error(RuntimeError("[AgnesChat] max retries (3) exceeded"))
    assert not _is_rate_limit_error(RuntimeError("[OpenAICompat] max retries (3) exceeded"))


def test_rate_limit_pause_keeps_the_loop_from_retrying_forever(tmp_path, monkeypatch):
    """One decision failure pauses; it must not spin the turn loop."""
    chat = RateLimitChat(
        [
            RuntimeError("[AgnesChat] max retries (3) exceeded, last status 429"),
        ]
    )
    _patch_providers(monkeypatch, chat, FakeImage())
    args = _args(tmp_path)

    assert run_agent_command(args) == 0
    state = AgentState.load(tmp_path / "run" / "agent_state.json")
    assert state.status == "paused"
    assert state.stop_reason == "rate_limit"
    assert state.turns == 0
    assert chat.decide_calls == 1
