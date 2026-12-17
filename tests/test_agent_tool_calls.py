"""Tool-name selection, role-limited tools, and recoverable invalid calls.

No network: the chat provider is scripted and the image provider writes a small
PNG. Each test drives the real director/worker loop and the real stage
functions. The ``decide`` path is exercised with a provider that only
implements ``chat_function_call``.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path

from PIL import Image

from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState
from core.api import ChatProvider, ImageOutput, ToolCall
from tests.agent_responses import shot_response

SOURCE = "第一章\n叶文洁望着天线。"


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


def _stage_payload(name: str) -> dict:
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
        # This panel stores no outfit. The observation still has to show the
        # decided person, the adult stage, and the stored action.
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
    if name == "reconcile_visual_bible":
        return {"merges": [], "stages": [], "keeps": [], "style_guide": "", "era": ""}
    return shot_response(name, "叶文洁", sentence=2)


class ToolChat(ChatProvider):
    """A provider that reports the selected function name."""

    reports_tool_name = True

    def __init__(self, script):
        self.script = list(script)
        self.offered: list[list[str]] = []
        self.tool_calls: list[str] = []
        self.stage_calls: list[str] = []

    async def chat_tool_call(self, messages, tools, **kwargs):
        self.offered.append([tool["function"]["name"] for tool in tools])
        if not self.script:
            raise AssertionError("director asked for a turn the script does not have")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        self.tool_calls.append(item.name)
        return item

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        self.stage_calls.append(name)
        return _stage_payload(name)


class DecideChat(ChatProvider):
    """A legacy provider that can only force the single ``decide`` function."""

    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.offered: list[str] = []
        self.decide_calls = 0
        self.stage_calls: list[str] = []

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        self.offered.append(name)
        if name == "decide":
            self.decide_calls += 1
            if not self.decisions:
                raise AssertionError("director asked for a turn the script does not have")
            item = self.decisions.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        self.stage_calls.append(name)
        return _stage_payload(name)


class DecideTeamChat(DecideChat):
    """Legacy supervisor + worker scripts over the forced ``decide`` tool."""

    def __init__(self, supervisor, workers):
        super().__init__(supervisor)
        self.workers = list(workers)

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        system = messages[0]["content"] if messages else ""
        if tool_choice["function"]["name"] == "decide" and "specialist worker" in system:
            self.offered.append("decide")
            self.decide_calls += 1
            if not self.workers:
                raise AssertionError("worker asked for a turn the script does not have")
            return self.workers.pop(0)
        return await super().chat_function_call(messages, tools, tool_choice, **kwargs)


class TeamToolChat(ChatProvider):
    """Supervisor and worker tool scripts keyed by the system prompt."""

    reports_tool_name = True

    def __init__(self, supervisor, workers):
        self.supervisor = list(supervisor)
        self.workers = list(workers)
        self.supervisor_tools: list[list[str]] = []
        self.worker_tools: list[list[str]] = []

    async def chat_tool_call(self, messages, tools, **kwargs):
        names = [tool["function"]["name"] for tool in tools]
        system = messages[0]["content"] if messages else ""
        if "specialist worker" in system:
            self.worker_tools.append(names)
            if not self.workers:
                raise AssertionError("worker asked for a turn the script does not have")
            return self.workers.pop(0)
        self.supervisor_tools.append(names)
        if not self.supervisor:
            raise AssertionError("supervisor asked for a turn the script does not have")
        return self.supervisor.pop(0)

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        return _stage_payload(tool_choice["function"]["name"])


def _run(tmp_path, chat, *, team=False, max_turns=16, max_worker_turns=4):
    state = fresh_state(
        SOURCE,
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=4,
        max_turns=max_turns,
        team_enabled=team,
        max_worker_turns=max_worker_turns,
    )
    image = FakeImage()
    result = asyncio.run(
        run_comic_agent(
            state,
            chat,
            image,
            state_path=tmp_path / "agent_state.json",
        )
    )
    return result, image


def _trace(tmp_path) -> list[dict]:
    return [
        json.loads(line)
        for line in (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_each_action_has_one_closed_schema_with_only_its_arguments():
    from core.agent.toolset import PRODUCTION_TOOL_SPECS

    expected = {
        "read_chapter": {"chapter_index"},
        "extract_cast": set(),
        "build_bible": set(),
        "plan_pages": {"replan"},
        "render_panel": {"panel_id", "note"},
        "review_panel": {"panel_id"},
        "redraw_panel": {"panel_id", "note"},
        "resolve_alias": {"alias", "canonical", "alias_decision", "note"},
        "letter_pages": set(),
        "check_structure": set(),
        "retrieve_knowledge": {
            "knowledge_query",
            "knowledge_kind",
            "knowledge_max_rounds",
        },
        "ask_user": {"question"},
        "export": {"export_format"},
        "finish": {"summary"},
        "delegate": {"worker_role", "task"},
    }
    assert {spec.name for spec in PRODUCTION_TOOL_SPECS} == set(expected)
    for spec in PRODUCTION_TOOL_SPECS:
        schema = spec.schema()
        properties = schema["function"]["parameters"]["properties"]
        assert set(properties) == expected[spec.name], spec.name
        assert "action" not in properties


def test_every_role_action_is_a_closed_production_action():
    from core.agent.roles import ROLE_SPECS
    from core.agent.toolset import TOOL_SPECS

    for role in ROLE_SPECS.values():
        assert set(role.actions) <= set(TOOL_SPECS), role.name


def test_director_selects_two_production_tools_and_runs_the_real_stages(tmp_path):
    chat = ToolChat(
        [
            ToolCall("read_chapter", {"chapter_index": 0}),
            ToolCall("extract_cast", {}),
            ToolCall("plan_pages", {}),
            ToolCall("render_panel", {"panel_id": "p1"}),
            ToolCall("review_panel", {"panel_id": "p1"}),
            ToolCall("export", {"export_format": "pdf"}),
            ToolCall("finish", {"summary": "two tools"}),
        ]
    )
    state, image = _run(tmp_path, chat)

    assert state.status == "completed"
    assert state.chapters[0].read is True
    assert [character.name for character in state.characters] == ["叶文洁"]
    assert state.panels[0].panel_id == "p1"
    assert Path(state.panels[0].path).is_file()
    assert state.summary == "two tools"
    assert image.calls == 1
    # Two different production tools ran the existing stage implementations.
    assert "read_chapter" in chat.tool_calls
    assert "render_panel" in chat.tool_calls
    assert "extract_story_elements" in chat.stage_calls
    assert "plan_comic_pages" in chat.stage_calls
    # The director was offered the closed production set, never a "decide" tool.
    assert chat.offered
    assert "decide" not in chat.offered[0]
    assert {"read_chapter", "render_panel", "export", "finish"} <= set(chat.offered[0])
    assert len(chat.offered[0]) == 15

    rows = _trace(tmp_path)
    assert [row["action"] for row in rows] == [
        "read_chapter",
        "extract_cast",
        "plan_pages",
        "render_panel",
        "review_panel",
        "export",
        "finish",
    ]
    assert all(row.get("refused") is None for row in rows)
    # Root runs keep their evidence at the run directory.
    assert (tmp_path / "agent_state.json").is_file()
    assert (tmp_path / "review" / "manifest.json").is_file()


def test_legacy_forced_decide_path_still_runs(tmp_path):
    chat = DecideChat(
        [
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "extract_cast"},
            {"action": "ask_user", "question": "stop"},
        ]
    )
    state, _image = _run(tmp_path, chat)

    assert state.status == "awaiting_user"
    assert state.chapters[0].read is True
    assert state.characters
    assert chat.decide_calls == 3
    assert "extract_story_elements" in chat.offered
    assert [row["action"] for row in _trace(tmp_path)] == [
        "read_chapter",
        "extract_cast",
        "ask_user",
    ]


def test_legacy_worker_forced_decide_path_still_runs(tmp_path):
    chat = DecideTeamChat(
        supervisor=[
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "delegate", "worker_role": "screenwriter", "task": "read one chapter"},
            {"action": "ask_user", "question": "stop"},
        ],
        workers=[
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "read_chapter", "done": True, "summary": "chapter already read"},
        ],
    )
    state, _image = _run(tmp_path, chat, team=True)

    assert state.status == "awaiting_user"
    assert state.chapters[0].read is True
    handoff = state.handoffs[0]
    assert handoff.role == "screenwriter"
    assert handoff.status == "completed"
    assert handoff.reason == ""
    assert handoff.actions == ["read_chapter"]
    assert handoff.turns == 1


def test_chat_function_call_callers_outside_the_loop_still_get_a_dict():
    from core.schemas import StoryElements
    from core.screenwriter import extract_story_elements

    result = asyncio.run(extract_story_elements(SOURCE, chat=DecideChat([])))

    assert isinstance(result, StoryElements)
    assert result.characters[0].name == "叶文洁"


def test_worker_is_offered_only_its_role_tools(tmp_path):
    chat = TeamToolChat(
        supervisor=[
            ToolCall("read_chapter", {"chapter_index": 0}),
            ToolCall("extract_cast", {}),
            ToolCall(
                "delegate",
                {"worker_role": "screenwriter", "task": "try to ship the comic"},
            ),
            ToolCall("ask_user", {"question": "stop"}),
        ],
        workers=[
            ToolCall("export", {"export_format": "pdf"}),
            ToolCall("report_done", {"summary": "refused"}),
        ],
    )
    state, _image = _run(tmp_path, chat, team=True)

    assert chat.worker_tools
    expected = {
        "read_chapter",
        "extract_cast",
        "build_bible",
        "plan_pages",
        "retrieve_knowledge",
        "report_done",
    }
    assert set(chat.worker_tools[0]) == expected
    assert {
        "export",
        "finish",
        "ask_user",
        "resolve_alias",
        "delegate",
        "render_panel",
    }.isdisjoint(chat.worker_tools[0])

    # The disallowed tool was an observation, not an execution.
    assert state.export_path == ""
    assert "screenwriter cannot use export" in " ".join(state.handoffs[0].observations)
    assert state.handoffs[0].status == "completed"
    refused = [turn for turn in state.recent_turns if turn.refused]
    assert refused and refused[0].tool == "export"
    # The supervisor still owns the full surface.
    assert len(chat.supervisor_tools[0]) == 15
    assert state.status == "awaiting_user"


def test_unknown_tool_and_invalid_arguments_are_observations_not_run_errors(tmp_path):
    chat = ToolChat(
        [
            ToolCall("plot_twist", {"twist": "the antenna is a person"}),
            ToolCall("read_chapter", {"chapter_index": "zero"}),
            ToolCall("read_chapter", {"chapter_index": 0}),
            ToolCall("ask_user", {"question": "stop"}),
        ]
    )
    state, _image = _run(tmp_path, chat)

    assert state.status == "awaiting_user"
    assert state.stop_reason == ""
    assert state.error == ""
    assert state.turns == 4
    assert any("unknown tool" in line for line in state.observations)
    assert any("invalid arguments for read_chapter" in line for line in state.observations)
    assert state.chapters[0].read is True

    history = state.recent_turns
    assert [turn.refused for turn in history] == [True, True, False, False]
    assert history[0].tool == "plot_twist" and history[0].arguments["twist"]
    assert history[1].tool == "read_chapter"
    assert history[1].arguments == {"chapter_index": "zero"}

    rows = _trace(tmp_path)
    assert [row["action"] for row in rows] == [
        "plot_twist",
        "read_chapter",
        "read_chapter",
        "ask_user",
    ]
    assert rows[0].get("refused") is True
    assert rows[1].get("refused") is True
    assert "refused" not in rows[2]

    # The checkpoint was persisted on each turn, with the additive history.
    saved = AgentState.load(tmp_path / "agent_state.json")
    assert saved.schema_version == 6
    assert [turn.tool for turn in saved.recent_turns] == [
        "plot_twist",
        "read_chapter",
        "read_chapter",
        "ask_user",
    ]


def test_legacy_invalid_decide_payload_is_also_recoverable(tmp_path):
    chat = DecideChat(
        [
            {"action": "plot_twist"},
            {"action": "read_chapter", "chapter_index": 0},
            {"action": "ask_user", "question": "stop"},
        ]
    )
    state, _image = _run(tmp_path, chat)

    assert state.status == "awaiting_user"
    assert state.stop_reason == ""
    assert state.error == ""
    assert any("invalid arguments for decide" in line for line in state.observations)
    assert state.chapters[0].read is True
    assert [turn.refused for turn in state.recent_turns] == [True, False, False]


def test_transport_failure_still_stops_the_run_as_error(tmp_path):
    chat = ToolChat([RuntimeError("upstream down")])
    state, _image = _run(tmp_path, chat)

    assert state.status == "error"
    assert state.stop_reason == "error"
    assert "upstream down" in state.error
    rows = _trace(tmp_path)
    assert rows[-1]["kind"] == "stop" and rows[-1]["stop_reason"] == "error"


def test_a_checkpoint_without_history_still_loads(tmp_path):
    state, _image = _run(
        tmp_path,
        DecideChat([{"action": "ask_user", "question": "stop"}]),
    )
    path = tmp_path / "agent_state.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    del raw["recent_turns"]
    path.write_text(json.dumps(raw), encoding="utf-8")

    loaded = AgentState.load(path)
    assert loaded.schema_version == 6
    assert loaded.recent_turns == []
    assert loaded.status == "awaiting_user"
    assert "recent_turns" in json.loads(loaded.prompt_view())


def test_recent_turn_history_stays_bounded(tmp_path):
    script = [ToolCall("read_chapter", {"chapter_index": 0}) for _ in range(10)]
    script.append(ToolCall("ask_user", {"question": "stop"}))
    state, _image = _run(tmp_path, ToolChat(script))

    assert len(state.recent_turns) == 8
    assert all(len(turn.observation) <= 601 for turn in state.recent_turns)
    prompt = json.loads(state.prompt_view())
    assert len(prompt["recent_turns"]) == 8
    assert prompt["recent_turns"][-1]["tool"] == "ask_user"
    assert all(turn["tool"] != "decide" for turn in prompt["recent_turns"])


def test_a_function_prefixed_tool_name_is_accepted() -> None:
    from core.agent.toolset import normalize_tool_call

    decision = normalize_tool_call("function=read_chapter", {})
    assert decision.action == "read_chapter"

    try:
        normalize_tool_call("function=not_a_real_tool", {})
    except Exception as exc:  # noqa: BLE001 — the message is the contract
        assert "unknown tool" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("an unknown prefixed tool must not be accepted")
