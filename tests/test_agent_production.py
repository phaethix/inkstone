"""tests/test_agent_production.py — production stages, gates, budgets, trace.

No network: the chat provider is scripted and the image provider writes a
small PNG. Each test drives the real loop and the real stage functions.
"""

import asyncio
import base64
import io
import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState, PanelArt
from core.agent.tools import _check_structure
from core.api import ChatProvider, ImageOutput, ToolCall
from core.schemas import ComicPagePlan, ComicPagePlanSet
from tests.agent_responses import shot_response

SOURCE = "第一章\n祥子望着骆驼。\n骆驼祥子笑了。"


def _png_output() -> ImageOutput:
    buf = io.BytesIO()
    Image.new("RGB", (32, 48), (30, 30, 30)).save(buf, format="PNG")
    return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


class FakeImage:
    def __init__(self, fail: bool = False):
        self.calls = 0
        self.prompts: list[str] = []
        self.fail = fail

    async def generate_single_image(self, prompt, reference_image_paths=None, **kwargs):
        self.calls += 1
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("provider rejected the panel")
        return _png_output()


def _page_payload(*, dialogue: str = "骆驼祥子笑了", caption: str = "祥子望着骆驼。") -> dict:
    return {
        "unit_id": "u0000",
        "pages": [
            {
                "page_id": "page1",
                "purpose": "arrival",
                "layout_intent": "environmental_wide",
                "panels": [
                    {
                        "panel_id": "p1",
                        "action": "he looks at the camel",
                        "characters": ["祥子"],
                        "dialogue": dialogue,
                        "caption": caption,
                    }
                ],
            }
        ],
    }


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
    """Answers each forced tool by name; a list per tool lets a stage retry."""

    reports_tool_name = True

    def __init__(self, decisions, *, bible=None, page=None, reviews=None, cast=None):
        self.decisions = list(decisions)
        self.bible = list(bible or [])
        self.page = page or _page_payload()
        self.reviews = list(reviews or [])
        self.cast = cast or [{"name": "祥子", "l1_prompt": "a young rickshaw puller"}]
        self.calls: list[tuple[str, list[dict]]] = []

    async def chat_tool_call(self, messages, tools, **kwargs):
        if not self.decisions:
            raise AssertionError("director asked for a turn the script does not have")
        call = _scripted_call(self.decisions.pop(0))
        self.calls.append((call.name, messages))
        return call

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        self.calls.append((name, messages))
        if name == "decide":
            if not self.decisions:
                raise AssertionError("director asked for a turn the script does not have")
            return self.decisions.pop(0)
        if name == "extract_story_elements":
            return {
                "characters": list(self.cast),
                "settings": [{"name": "村口", "scene_prompt": "a village gate"}],
                "style_guide": "manhua ink",
            }
        if name == "reconcile_visual_bible":
            if self.bible:
                return self.bible.pop(0)
            return {"merges": [], "stages": [], "keeps": [], "style_guide": "", "era": ""}
        if name == "plan_comic_pages":
            return self.page
        if name == "review_panel":
            if not self.reviews:
                # The observation has to name the stored action and outfit.
                # The model's keep flag is not what accepts the picture.
                return {
                    "consistent": True,
                    "note": "祥子 appears as an adult.",
                    "visible_action": "he looks at the camel",
                    "visible_people": [
                        {
                            "name": "祥子",
                            "apparent_stage": "adult",
                            "outfit": "a brown cardigan over a cream shirt with grey trousers",
                            "action": "he looks at the camel",
                        }
                    ],
                }
            return self.reviews.pop(0)
        return shot_response(name, "祥子", sentence=2)


def _run(tmp_path, chat, *, budget=4, max_turns=24, answer=None, **kwargs):
    state = fresh_state(
        kwargs.pop("source", SOURCE),
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=budget,
        max_turns=max_turns,
        **kwargs,
    )
    image = FakeImage()
    result = asyncio.run(
        run_comic_agent(
            state,
            chat,
            image,
            state_path=tmp_path / "agent_state.json",
            answer=answer,
            **({"stop_file": kwargs["stop_file"]} if "stop_file" in kwargs else {}),
        )
    )
    return result, image


FULL_RUN = [
    {"action": "read_chapter", "chapter_index": 0},
    {"action": "extract_cast"},
    {"action": "build_bible"},
    {"action": "plan_pages"},
    {"action": "render_panel", "panel_id": "p1"},
    {"action": "review_panel", "panel_id": "p1"},
    {"action": "letter_pages"},
    {"action": "export", "export_format": "pdf"},
    {"action": "check_structure"},
    {"action": "finish", "summary": "one lettered page"},
]


def test_full_production_run_records_bible_lettering_structure_and_trace(tmp_path):
    bible = {
        "merges": [
            {
                "alias": "骆驼祥子",
                "canonical": "祥子",
                "confidence": "high",
                "reason": "same man, camel trade nickname",
            }
        ],
        "keeps": [],
        "stages": [],
        "style_guide": "manhua ink, warm dust palette",
        "era": "republican",
    }
    cast = [
        {"name": "祥子", "l1_prompt": "a young rickshaw puller"},
        {"name": "骆驼祥子", "l1_prompt": "the same man after the camel trade"},
    ]
    chat = ScriptedChat(FULL_RUN, bible=[bible, bible], cast=cast)
    state, image = _run(tmp_path, chat)

    assert state.status == "completed"
    assert state.schema_version == 6
    assert image.calls == 1
    # The bible stage locked one identity and recorded the merge it applied.
    assert list(state.bible) == ["祥子"]
    assert state.bible["祥子"].face_lock
    assert state.alias_decisions[-1].decision == "merge"
    assert state.era == "republican"
    # Lettering was composed and scored against the source text.
    assert len(state.lettering) == 1
    lettering = state.lettering[0]
    assert lettering.boxes == 2
    assert lettering.valid_spans == 2
    assert lettering.invalid_spans == 0
    assert Path(lettering.lettered_path).is_file()
    # Structure evidence is stored for `inkstone eval`.
    assert state.structure is not None and state.structure.ok is True
    assert Path(state.export_path).is_file()
    assert state.export_format == "pdf"
    assert state.stop_reason == ""
    # The trace has one line per turn and no stop line on a clean finish.
    rows = [
        json.loads(line)
        for line in (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == state.turns
    assert [row["action"] for row in rows] == [turn["action"] for turn in FULL_RUN]
    assert "one lettered page" in state.summary


def test_alias_gate_blocks_export_until_a_human_decision(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "export"},
            {
                "action": "resolve_alias",
                "alias": "祥子",
                "canonical": "骆驼祥子",
                "alias_decision": "keep",
                "note": "different men",
            },
            {"action": "export"},
            {"action": "finish", "summary": "kept separate"},
        ],
        cast=[
            {"name": "祥子", "l1_prompt": "a young rickshaw puller"},
            {"name": "骆驼祥子", "l1_prompt": "the same man after the camel trade"},
        ],
    )
    state, _image = _run(tmp_path, chat)
    assert any("export refused:" in line for line in state.observations)
    assert state.alias_decisions[0].decision == "keep"
    assert state.status == "completed"
    assert Path(state.export_path).is_file()


def test_review_gate_refuses_export_until_every_panel_is_reviewed(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "export"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "export"},
            {"action": "finish", "summary": "reviewed"},
        ],
        # Neither the automatic inventory nor its retry returned a verdict.
        # The explicit review after the refused export can then succeed.
        reviews=[{}, {}],
    )
    state, _image = _run(tmp_path, chat, require_review=True)
    refusals = [line for line in state.observations if "export refused:" in line]
    assert refusals and "review coverage" in refusals[0]
    assert state.gates.export_blocked is False
    assert state.status == "completed"


def test_invented_lettering_is_dropped_rather_than_drawn(tmp_path):
    payload = _page_payload(dialogue="这句台词并不在原文里", caption="祥子望着骆驼。")
    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "render_panel", "panel_id": "p1"},
            {"action": "review_panel", "panel_id": "p1"},
            {"action": "letter_pages"},
            {"action": "check_structure"},
            {"action": "ask_user", "question": "lettering drifted from the source; stop?"},
        ],
        page=payload,
    )
    state, _image = _run(tmp_path, chat)
    # The invented dialogue is not a source span, so it is dropped before
    # drawing; the true caption remains the only lettering.
    assert state.pages.pages[0].panels[0].dialogue is None
    assert state.lettering[0].boxes == 1
    assert state.lettering[0].valid_spans == 1
    assert state.lettering[0].invalid_spans == 0
    assert state.structure is not None and state.structure.ok is True


def test_chat_budget_stops_the_run_with_a_reason(tmp_path):
    chat = ScriptedChat([{"action": "read_chapter"}])
    state, _image = _run(tmp_path, chat, chat_budget=1)
    assert state.status == "paused"
    assert state.stop_reason == "chat_budget"
    assert state.chat_calls == 1
    trace = (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8")
    assert '"stop_reason":"chat_budget"' in trace
    audit = (tmp_path / "runs.jsonl").read_text(encoding="utf-8")
    assert '"source":"agent"' in audit and '"reason":"chat_budget"' in audit


def test_deadline_stops_before_the_first_turn(tmp_path):
    state = fresh_state(
        SOURCE,
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=4,
        max_turns=8,
        deadline_minutes=1,
    )
    state.started_at = "2020-01-01T00:00:00+00:00"
    chat = ScriptedChat([{"action": "read_chapter"}])
    result = asyncio.run(
        run_comic_agent(state, chat, FakeImage(), state_path=tmp_path / "agent_state.json")
    )
    assert result.status == "paused"
    assert result.stop_reason == "deadline"
    assert result.chat_calls == 0
    assert result.turns == 0


def test_operator_stop_file_stops_without_a_model_call(tmp_path):
    stop = tmp_path / "STOP"
    stop.write_text("stop", encoding="utf-8")
    state = fresh_state(
        SOURCE,
        source_path="story.txt",
        out_dir=str(tmp_path),
        image_budget=4,
        max_turns=8,
        stop_file=str(stop),
    )
    chat = ScriptedChat([])
    result = asyncio.run(
        run_comic_agent(state, chat, FakeImage(), state_path=tmp_path / "agent_state.json")
    )
    assert result.status == "paused"
    assert result.stop_reason == "operator_stop"
    assert result.chat_calls == 0


def test_structure_is_not_ok_when_a_drawn_panel_was_rejected(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="A letter arrives.")
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[{"panel_id": "p1", "action": "a letter arrives"}],
            )
        ],
    )
    art = tmp_path / "p1.png"
    Image.new("RGB", (20, 30), (20, 20, 20)).save(art)
    state.panels = [
        PanelArt(
            panel_id="p1",
            page_id="page",
            path=str(art),
            consistent=False,
            redraw_requested=True,
        )
    ]

    message = _check_structure(state)

    assert state.structure is not None and state.structure.ok is False
    assert "not ok" in message
    assert any(
        check.name == "panels_consistent" and check.status == "fail"
        for check in state.structure.checks
    )


def test_ask_user_answer_resumes_and_is_traced(tmp_path):
    chat = ScriptedChat(
        [
            {"action": "ask_user", "question": "Merge 祥子 and 骆驼祥子?"},
            {"action": "read_chapter", "chapter_index": 0},
        ]
    )
    state, _image = _run(tmp_path, chat, max_turns=2)
    assert state.status == "awaiting_user"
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
    assert resumed.status == "paused"
    assert resumed.stop_reason == "turn_limit"
    trace = (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8")
    assert '"kind":"answer"' in trace


def test_retrieved_scene_knowledge_is_injected_into_the_plan_request(tmp_path, monkeypatch):
    class Doc:
        def __init__(self):
            self.id = "wuxia-ink"
            self.title = "Wuxia ink style"
            self.kind = "style"

    class Hit:
        def __init__(self):
            self.doc = Doc()
            self.score = 0.83
            self.matched = ("ink",)
            self.retrieval = "keyword"

    class Store:
        def search(self, query, **kwargs):
            return [Hit()]

    from core.knowledge.agentic import AgenticRetriever as RealAgenticRetriever

    fake = types.ModuleType("core.knowledge")
    fake.AgenticRetriever = RealAgenticRetriever
    fake.default_store = lambda path=None: Store()
    fake.format_scene_notes = lambda hits: (
        "Scene knowledge (comic craft reference; apply only when relevant):\n- ink"
    )
    monkeypatch.setitem(sys.modules, "core.knowledge", fake)

    chat = ScriptedChat(
        [
            {"action": "read_chapter"},
            {"action": "retrieve_knowledge", "knowledge_query": "ink wash wuxia"},
            {"action": "extract_cast"},
            {"action": "plan_pages"},
            {"action": "ask_user", "question": "stop"},
        ]
    )
    state, _image = _run(tmp_path, chat)
    assert [ref.doc_id for ref in state.knowledge_refs] == ["wuxia-ink"]
    plan_messages = [messages for name, messages in chat.calls if name == "plan_comic_pages"]
    assert plan_messages
    assert "Scene knowledge (comic craft reference" in json.dumps(
        plan_messages[0], ensure_ascii=False
    )


def test_export_formats_cbz_and_png(tmp_path):
    for fmt in ("cbz", "png"):
        run_dir = tmp_path / fmt
        run_dir.mkdir()
        chat = ScriptedChat(
            [
                {"action": "read_chapter"},
                {"action": "extract_cast"},
                {"action": "plan_pages"},
                {"action": "render_panel", "panel_id": "p1"},
                {"action": "review_panel", "panel_id": "p1"},
                {"action": "export", "export_format": fmt},
                {"action": "finish", "summary": fmt},
            ]
        )
        state, _image = _run(run_dir, chat)
        target = Path(state.export_path)
        assert state.export_format == fmt
        assert target.exists()
        if fmt == "cbz":
            assert target.is_file() and target.suffix == ".cbz"
        else:
            assert target.is_dir() and list(target.glob("page_*.png"))


def test_agent_status_reads_the_checkpoint_without_a_model_call(tmp_path, capsys, monkeypatch):
    from core import cli

    chat = ScriptedChat([{"action": "ask_user", "question": "which style?"}])
    state, _image = _run(tmp_path, chat)
    assert state.status == "awaiting_user"
    saved = tmp_path / "agent_state.json"
    assert saved.is_file()

    saved_state = AgentState.load(saved)
    assert saved_state.pending_question == "which style?"

    from core.agent.loop import status_text

    assert "status: awaiting_user" in status_text(saved_state)

    monkeypatch.setattr(sys, "argv", ["inkstone", "agent", "--out", str(tmp_path), "--status"])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 0
    out = capsys.readouterr().out
    assert "status: awaiting_user" in out
    assert "pending question: which style?" in out


def test_agent_rejects_negative_budgets(monkeypatch, capsys, tmp_path):
    from core import cli

    for flags in (
        ["--chat-budget", "-1"],
        ["--deadline-minutes", "-5"],
        ["--image-budget", "-2"],
    ):
        monkeypatch.setattr(sys, "argv", ["inkstone", "agent", "--out", str(tmp_path), *flags])
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == 2
        assert capsys.readouterr().err.strip()


def test_resume_flags_override_stored_caps_only_when_passed(tmp_path):
    from types import SimpleNamespace

    from core.agent.cli import _apply_cli_policy

    def args(**overrides):
        base = {
            "require_review": False,
            "no_require_review": False,
            "min_review_coverage": None,
            "knowledge": True,
            "chat_budget": None,
            "deadline_minutes": None,
            "image_budget": None,
            "max_turns": None,
            "max_redraws": 2,
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    state = AgentState(out_dir=str(tmp_path), image_budget=2, max_turns=4, chat_budget=3)
    _apply_cli_policy(state, args())
    # A resume with no cap flags keeps the stored caps; it must not reset them
    # to the parser defaults.
    assert (state.image_budget, state.max_turns, state.chat_budget) == (2, 4, 3)
    _apply_cli_policy(state, args(image_budget=8, max_turns=20, chat_budget=9))
    assert (state.image_budget, state.max_turns, state.chat_budget) == (8, 20, 9)
