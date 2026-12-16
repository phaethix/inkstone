"""Multi-agent director mode: bounded specialist handoffs over one comic state."""

from __future__ import annotations

import asyncio
import base64
import io
import json

from PIL import Image

from core.agent.loop import fresh_state, run_comic_agent
from core.api import ChatProvider, ImageOutput, ToolCall
from tests.agent_responses import shot_response


def _png_output() -> ImageOutput:
    buf = io.BytesIO()
    Image.new("RGB", (24, 36), (40, 40, 40)).save(buf, format="PNG")
    return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


class FakeImage:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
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


class TeamChat(ChatProvider):
    """Supervisor and worker scripts keyed by the system prompt."""

    reports_tool_name = True

    def __init__(self, supervisor, workers):
        self.supervisor = list(supervisor)
        self.workers = list(workers)

    async def chat_tool_call(self, messages, tools, **kwargs):
        system = messages[0]["content"] if messages else ""
        if "specialist worker" in system:
            if not self.workers:
                raise AssertionError("worker asked for a turn the script does not have")
            return _scripted_call(self.workers.pop(0))
        if not self.supervisor:
            raise AssertionError("supervisor asked for a turn the script does not have")
        return _scripted_call(self.supervisor.pop(0))

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        system = messages[0]["content"] if messages else ""
        if name == "decide":
            if "specialist worker" in system:
                if not self.workers:
                    raise AssertionError("worker asked for a turn the script does not have")
                return self.workers.pop(0)
            if not self.supervisor:
                raise AssertionError("supervisor asked for a turn the script does not have")
            return self.supervisor.pop(0)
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
        return shot_response(name, "叶文洁")


def _run(tmp_path, chat, *, team=True, max_worker_turns=4, max_delegations=6):
    state = fresh_state(
        "叶文洁望着天线。",
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=4,
        max_turns=12,
        team_enabled=team,
        max_worker_turns=max_worker_turns,
        max_delegations=max_delegations,
    )
    out = asyncio.run(
        run_comic_agent(
            state,
            chat,
            FakeImage(),
            state_path=tmp_path / "agent_state.json",
        )
    )
    return out


def test_screenwriter_and_painter_handoffs_share_the_same_state(tmp_path):
    chat = TeamChat(
        supervisor=[
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "extract_cast"},
            {
                "action": "delegate",
                "worker_role": "screenwriter",
                "task": "plan one page from the read source",
            },
            {
                "action": "delegate",
                "worker_role": "painter",
                "task": "draw and review the planned panel",
            },
            {"action": "export", "export_format": "pdf"},
            {"action": "finish", "summary": "two handoffs"},
        ],
        workers=[
            {"action": "plan_pages"},
            {"action": "plan_pages", "done": True, "summary": "page planned"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "plan_pages", "done": True, "summary": "panel drawn and reviewed"},
        ],
    )
    state = _run(tmp_path, chat)

    assert state.status == "completed"
    assert state.team_enabled is True
    assert [handoff.role for handoff in state.handoffs] == ["screenwriter", "painter"]
    assert [handoff.status for handoff in state.handoffs] == ["completed", "completed"]
    assert state.handoffs[0].actions == ["plan_pages"]
    assert state.handoffs[1].actions == ["render_panel", "review_panel"]
    assert state.handoffs[1].artifacts, "the painter handoff must cite its CAS artifact"
    assert state.panels[0].consistent is True
    assert state.export_path

    trace = [
        json.loads(line)
        for line in (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    handoffs = [row for row in trace if row["kind"] == "handoff"]
    assert [(row["role"], row["status"]) for row in handoffs] == [
        ("screenwriter", "completed"),
        ("painter", "completed"),
    ]
    assert any(row["kind"] == "worker_turn" for row in trace)

    manifest = json.loads((tmp_path / "review" / "manifest.json").read_text(encoding="utf-8"))
    team = manifest["agent"]["team"]
    assert team["enabled"] is True
    assert [row["role"] for row in team["handoffs"]] == ["screenwriter", "painter"]


def test_delegate_is_refused_when_team_mode_is_off(tmp_path):
    chat = TeamChat(
        supervisor=[
            {"action": "delegate", "worker_role": "screenwriter", "task": "plan"},
            {"action": "ask_user", "question": "stop"},
        ],
        workers=[],
    )
    state = _run(tmp_path, chat, team=False)

    assert state.handoffs == []
    assert state.status == "awaiting_user"
    assert any("multi-agent mode is off" in line for line in state.observations)


def test_a_worker_cannot_export_even_when_it_asks(tmp_path):
    chat = TeamChat(
        supervisor=[
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "extract_cast"},
            {
                "action": "delegate",
                "worker_role": "screenwriter",
                "task": "try to ship",
            },
            {"action": "ask_user", "question": "stop"},
        ],
        workers=[
            {"action": "export", "export_format": "pdf"},
            {"action": "plan_pages", "done": True, "summary": "export was refused"},
        ],
    )
    state = _run(tmp_path, chat)

    assert state.export_path == ""
    assert state.handoffs[0].status == "completed"
    assert "screenwriter cannot use export" in " ".join(state.handoffs[0].observations)
    assert state.status == "awaiting_user"


def test_a_worker_turn_limit_is_not_a_run_stop(tmp_path):
    chat = TeamChat(
        supervisor=[
            {
                "action": "delegate",
                "worker_role": "screenwriter",
                "task": "keep reading",
            },
            {"action": "ask_user", "question": "worker stopped; continue?"},
        ],
        workers=[
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "read_chapter", "chapter_index": 0},
        ],
    )
    state = _run(tmp_path, chat, max_worker_turns=2)

    handoff = state.handoffs[0]
    assert handoff.status == "stopped"
    assert "worker turn limit" in handoff.reason
    assert state.status == "awaiting_user"
    assert state.stop_reason == ""


def test_team_flags_are_opt_in_and_validated():
    from core import cli

    args = cli._build_parser().parse_args(
        [
            "agent",
            "--book",
            "story.txt",
            "--team",
            "--max-delegations",
            "2",
            "--max-worker-turns",
            "3",
        ]
    )
    assert args.team is True
    assert args.no_team is False
    assert args.max_delegations == 2
    assert args.max_worker_turns == 3

    default = cli._build_parser().parse_args(["agent", "--book", "story.txt"])
    assert default.team is False
    assert default.max_delegations is None
    assert default.max_worker_turns is None
