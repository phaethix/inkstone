"""User-accept override, copied --out isolation, printed props, and orphan panels."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import cli
from core.agent import grounding, tools
from core.agent.artifacts import AgentArtifacts
from core.agent.budget import CountingChat
from core.agent.cli import run_agent_command
from core.agent.loop import run_comic_agent
from core.agent.state import AgentState, ChapterRef, PanelArt
from core.api import ChatProvider, ImageOutput
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

CLERK = "Mira"
PLATFORM = "Mira waits on the platform beside a closed kiosk."
NEWSPAPER = "Mira glances at the date on the printed newspaper."
STATION = "a covered train station platform"
LETTER = "Mira reads a handwritten letter on the desk."
CJK_PRINT = "她在车站看了一眼印刷报纸上的日期。"
CJK_LETTER = "她在桌边读一封手写的信。"
ACCEPT = "Accept the current drawn panels as-is and continue to lettering."


def _png(path: Path, color: str = "gray") -> Path:
    Image.new("RGB", (48, 64), color).save(path)
    return path


def _grounded_panel(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    setting: str,
    source: str,
    people: bool = True,
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot="medium",
        characters=[CLERK] if people else [],
        setting_ref=setting,
        source_beat=source,
        caption=source,
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting=setting,
        timeline="present",
        people=(
            {
                CLERK: PanelPerson(
                    timeline="present",
                    label=CLERK,
                    gender="female",
                    stage="adult",
                )
            }
            if people
            else {}
        ),
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    spec.shot_decision = shot
    return spec


def _rejected_run(tmp_path: Path, *, panel_ids: tuple[str, ...] = ("gate", "kiosk")) -> AgentState:
    source = PLATFORM
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=20,
        image_budget=4,
        image_calls=4,
        max_redraws=2,
        characters=[CharacterAsset(name=CLERK)],
        chapters=[ChapterRef(index=0, read=True, text=source)],
    )
    panels = []
    arts = []
    for index, panel_id in enumerate(panel_ids):
        spec = _grounded_panel(
            state,
            panel_id=panel_id,
            action=PLATFORM,
            setting="a quiet platform",
            source=source,
        )
        path = _png(tmp_path / f"{panel_id}.png", "navy" if index else "gray")
        image = tools._png_data_url(path)
        panels.append(spec)
        arts.append(
            PanelArt(
                panel_id=panel_id,
                page_id="hall",
                path=str(path),
                prompt="drawn panel",
                consistent=False,
                redraw_requested=True,
                redraws=state.max_redraws,
                reviewed_shot=tools._review_key(spec.shot_decision, image),
                review_note="rejected art",
            )
        )
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=panels)]
    )
    state.panels = arts
    return state


def _record_answer(state: AgentState, answer: str) -> None:
    state.status = "running"
    state.pending_question = ""
    state.observations.append(f"user: {answer}")


class FinishChat(ChatProvider):
    reports_tool_name = True

    def __init__(self, decisions: list[dict]) -> None:
        self.decisions = list(decisions)

    async def chat_tool_call(self, messages, tools, **kwargs):
        from core.api import ToolCall

        item = self.decisions.pop(0)
        name = str(item.get("action") or item.get("tool") or "")
        arguments = {key: value for key, value in item.items() if key not in {"action", "tool"}}
        return ToolCall(name, arguments)

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        item = self.decisions.pop(0)
        return item


class QuietImage:
    async def generate_single_image(self, prompt, **kwargs):
        import base64
        import io

        buf = io.BytesIO()
        Image.new("RGB", (16, 16), "black").save(buf, format="PNG")
        return ImageOutput("b64", "png", base64.b64encode(buf.getvalue()).decode("ascii"))


def test_lettering_refuses_exhausted_rejected_panels_without_user_approval(tmp_path):
    state = _rejected_run(tmp_path)
    letter = tools._letter_pages(state)
    export = tools._export(state, tools.Decision(action="export"))
    assert letter.startswith("cannot letter:")
    assert "rejected art cannot be accepted" in letter
    assert export.startswith("export refused:")
    assert all(art.redraw_requested and art.consistent is False for art in state.panels)
    assert not any(getattr(art, "user_accepted", False) for art in state.panels)


def test_ambiguous_answer_does_not_accept_rejected_panels(tmp_path):
    state = _rejected_run(tmp_path)
    _record_answer(state, "Continue if you can.")
    letter = tools._letter_pages(state)
    assert letter.startswith("cannot letter:")
    assert all(art.redraw_requested for art in state.panels)


def test_explicit_user_accept_clears_redraw_block_and_allows_lettering(tmp_path):
    state = _rejected_run(tmp_path)
    _record_answer(state, ACCEPT)
    letter = tools._letter_pages(state)
    assert letter.startswith("lettered "), letter
    assert all(art.user_accepted and not art.redraw_requested for art in state.panels)
    structure = tools._check_structure(state)
    assert "panels_consistent" not in structure or "not ok" not in structure
    assert state.structure is not None and state.structure.ok


def test_user_accept_is_logged_in_state_and_decisions(tmp_path):
    state = _rejected_run(tmp_path)
    _record_answer(state, ACCEPT)
    tools._letter_pages(state)
    state.save(tmp_path / "agent_state.json")
    AgentArtifacts(state).finish()
    decisions = (tmp_path / "review" / "decisions.jsonl").read_text(encoding="utf-8")
    assert "user_accept" in decisions
    assert set(state.user_accepted_panels) == {"gate", "kiosk"}
    saved = json.loads((tmp_path / "agent_state.json").read_text(encoding="utf-8"))
    assert set(saved["user_accepted_panels"]) == {"gate", "kiosk"}
    assert saved["user_accept_answer"] == ACCEPT
    assert all(panel["user_accepted"] for panel in saved["panels"])


def test_user_accept_allows_export_after_lettering(tmp_path):
    state = _rejected_run(tmp_path)
    _record_answer(state, ACCEPT)
    assert tools._letter_pages(state).startswith("lettered ")
    tools._check_structure(state)

    def fake_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
        Path(out).write_bytes(b"%PDF-1.4 fake")
        return out

    with patch("core.comic.export.ExportEngine.export_pdf", fake_pdf):
        exported = tools._export(state, tools.Decision(action="export"))
    assert not exported.startswith("export refused:"), exported
    assert state.export_path and Path(state.export_path).is_file()


def test_loop_answer_lets_lettering_and_export_finish(tmp_path):
    state = _rejected_run(tmp_path)
    state.status = "awaiting_user"
    state.pending_question = "Redraw limit reached. Accept the current panels?"
    state.max_turns = 8
    chat = FinishChat(
        [
            {"action": "letter_pages"},
            {"action": "check_structure"},
            {"action": "export", "export_format": "pdf"},
            {"action": "finish", "summary": "exported after user accept"},
        ]
    )

    def fake_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
        Path(out).write_bytes(b"%PDF-1.4 fake")
        return out

    with patch("core.comic.export.ExportEngine.export_pdf", fake_pdf):
        result = asyncio.run(
            run_comic_agent(
                state,
                chat,
                QuietImage(),
                state_path=tmp_path / "agent_state.json",
                answer=ACCEPT,
            )
        )
    assert result.status == "completed", result.observations[-6:]
    assert result.export_path
    assert all(art.user_accepted for art in result.panels)


def test_resume_rebinds_copied_out_dir(tmp_path, monkeypatch):
    original = tmp_path / "original-run"
    copied = tmp_path / "copied-run"
    original.mkdir()
    state = AgentState(
        out_dir=str(original),
        source_text=PLATFORM,
        status="paused",
        stop_reason="turn_limit",
        turns=2,
        max_turns=2,
        chapters=[ChapterRef(index=0, read=True, text=PLATFORM)],
    )
    state.save(original / "agent_state.json")
    (original / "agent_trace.jsonl").write_text('{"kind":"turn","turn":1}\n', encoding="utf-8")
    (original / "runs.jsonl").write_text('{"kind":"chat"}\n', encoding="utf-8")
    review = original / "review"
    review.mkdir()
    (review / "decisions.jsonl").write_text('{"kind":"stop"}\n', encoding="utf-8")
    shutil.copytree(original, copied)
    before_trace = (original / "agent_trace.jsonl").read_text(encoding="utf-8")
    before_runs = (original / "runs.jsonl").read_text(encoding="utf-8")
    before_decisions = (review / "decisions.jsonl").read_text(encoding="utf-8")

    monkeypatch.setattr("core.agent.cli._providers_configured", lambda: True)
    monkeypatch.setattr(
        "core.agent.cli.get_chat_provider",
        lambda: FinishChat([{"action": "ask_user", "question": "Stop here?"}]),
    )
    monkeypatch.setattr("core.agent.cli.get_image_provider", lambda: QuietImage())
    args = cli._build_parser().parse_args(["agent", "--out", str(copied), "--max-turns", "2"])
    assert run_agent_command(args) == 0

    loaded = AgentState.load(copied / "agent_state.json")
    assert Path(loaded.out_dir) == copied
    assert (copied / "agent_trace.jsonl").read_text(encoding="utf-8") != before_trace
    assert (original / "agent_trace.jsonl").read_text(encoding="utf-8") == before_trace
    assert (original / "runs.jsonl").read_text(encoding="utf-8") == before_runs
    assert (review / "decisions.jsonl").read_text(encoding="utf-8") == before_decisions
    copied_trace = (copied / "agent_trace.jsonl").read_text(encoding="utf-8")
    assert copied_trace.count("\n") > before_trace.count("\n")


class PrintJudge:
    def __init__(self, *, review=None, inspection=None, people=None):
        self.review = review or {}
        self.inspection = inspection or {}
        self.people = people if people is not None else [dict(name=CLERK, apparent_stage="adult")]
        self.calls = []
        self.prompts = []
        self.instructions = ""
        self.review_input = ""

    async def generate_single_image(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        self.calls.append(name)
        content = messages[1]["content"][0]["text"]
        if name == "review_panel":
            self.review_input = content
            return (
                dict(
                    consistent=True,
                    visible_people=self.people,
                    visible_action="visible",
                    age_consistent=True,
                    stage_consistent=True,
                    action_consistent=True,
                )
                | self.review
            )
        assert name == "inspect_panel"
        self.instructions = messages[0]["content"]
        return (
            dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                readable_text=[],
                defects=[],
            )
            | self.inspection
        )


def _print_scene(tmp_path, *, action, source, setting, people=True):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        characters=[CharacterAsset(name=CLERK)],
    )
    spec = _grounded_panel(
        state,
        panel_id="glance",
        action=action,
        setting=setting,
        source=source,
        people=people,
    )
    spec.shot = "close"
    spec.role = "detail"
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    state.pages = ComicPagePlanSet(
        unit_id="press", pages=[ComicPagePlan(page_id="platform", panels=[spec])]
    )
    return state, spec


def _draw(state, judge):
    asyncio.run(
        tools.execute(
            state, tools.Decision(action="render_panel"), CountingChat(judge, state), judge
        )
    )
    return state.panel("glance")


def test_printed_newspaper_review_does_not_demand_a_legible_date(tmp_path):
    state, _ = _print_scene(tmp_path, action=NEWSPAPER, source=CJK_PRINT, setting=STATION)
    judge = PrintJudge(
        review={
            "consistent": False,
            "redraw": True,
            "action_consistent": False,
            "note": (
                "The action's focus is a glance at a date on the newspaper, "
                "which is not visible as a legible date in the panel."
            ),
            "issues": ["the date is not visible as a legible date"],
        },
        inspection={
            "action_matches": False,
            "observations_match": False,
            "defects": ["The date on the newspaper is not visible as a legible date."],
        },
    )
    art = _draw(state, judge)
    assert art.consistent, art.issues
    assert "legible date" not in " ".join(art.issues)
    assert "readable text in unlettered art" not in art.issues
    prompt = " ".join((judge.review_input, judge.instructions, tools.REVIEW_SYSTEM_PROMPT))
    assert "legible" in prompt.casefold() or "readable" in prompt.casefold()


def test_printed_prop_does_not_apply_handwriting_script(tmp_path):
    state, panel = _print_scene(tmp_path, action=NEWSPAPER, source=CJK_PRINT, setting=STATION)
    judge = PrintJudge(
        review={"visible_action": NEWSPAPER, "latin_handwriting": True},
        inspection={"handwriting": "latin_cursive"},
    )
    art = _draw(state, judge)
    assert "wrong handwriting script" not in art.issues
    assert not art.review_checks.get("handwriting_script")
    redraw = tools.panel_prompt(state, panel)
    assert STATION in redraw


def test_printed_prop_still_rejects_readable_text(tmp_path):
    state, _ = _print_scene(tmp_path, action=NEWSPAPER, source=CJK_PRINT, setting=STATION)
    art = _draw(state, PrintJudge(inspection={"readable_text": ["12 MAY"]}))
    assert not art.consistent
    assert art.issues == ["readable text in unlettered art"]
    assert "wrong handwriting script" not in art.issues


def test_handwritten_letter_still_rejects_latin_cursive(tmp_path):
    state, _ = _print_scene(tmp_path, action=LETTER, source=CJK_LETTER, setting="a quiet desk")
    art = _draw(
        state,
        PrintJudge(
            review={"visible_action": LETTER, "latin_handwriting": False},
            inspection={"handwriting": "latin_cursive"},
        ),
    )
    assert not art.consistent
    assert "wrong handwriting script" in art.issues


def test_prop_focus_redraw_keeps_the_grounded_setting(tmp_path):
    state, panel = _print_scene(tmp_path, action=NEWSPAPER, source=CJK_PRINT, setting=STATION)
    art = _draw(state, PrintJudge(inspection={"readable_text": ["12 MAY"]}))
    assert not art.consistent
    prompt = tools.panel_prompt(state, panel)
    assert STATION in prompt
    assert "train station" in prompt


READY = "Mira signals the waiting clerk."
READY_SOURCE = "Mira signals the waiting clerk beside the kiosk."
ORPHAN_SOURCE = "Mira waits on the platform beside a closed kiosk. Mira signals the waiting clerk."


class OrphanPlanner:
    def __init__(self, *, recover_orphan=False):
        self.recover_orphan = recover_orphan
        self.locates = 0
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        step = tool_choice["function"]["name"]
        self.calls.append(step)
        if step == "plan_comic_pages":
            return {
                "unit_id": "trip",
                "pages": [
                    {
                        "page_id": "hall",
                        "panels": [
                            {
                                "panel_id": "signal",
                                "action": READY,
                                "source_beat": READY_SOURCE,
                                "characters": [CLERK],
                                "setting_ref": "a quiet platform",
                            },
                            {
                                "panel_id": "inset",
                                "action": "",
                                "source_beat": "",
                                "shape_hint": "inset",
                                "shot": "close",
                                "role": "detail",
                                "setting_ref": "",
                            },
                        ],
                    }
                ],
            }
        if step in {"locate_shots", "stage_shots", "describe_shots"}:
            payload = json.loads(messages[1]["content"])
            rows = []
            if step == "locate_shots":
                self.locates += 1
            for panel in payload["panels"]:
                key = panel["panel_id"]
                orphan = key == "inset" and not (
                    self.recover_orphan and self.locates > 1 and panel.get("source_beat")
                )
                if step == "locate_shots":
                    if orphan or not (panel.get("action") or panel.get("source_beat")):
                        row = dict(first=0, last=0, timeline="present", binding=None)
                    else:
                        row = dict(
                            first=1,
                            last=1,
                            timeline="present",
                            binding={"subjects": [{"name": CLERK}]},
                        )
                elif step == "stage_shots":
                    row = {
                        "people": [
                            dict(
                                name=CLERK,
                                seen=1,
                                stage="adult",
                                life=[dict(at=1, timeline="present", period="depicted", age=None)],
                            )
                        ]
                    }
                else:
                    row = {"facts": []}
                rows.append(dict(panel_id=key, **row))
            return {"shots": rows}
        if step == "review_panel":
            return dict(
                consistent=True,
                visible_action=READY,
                visible_people=[dict(name=CLERK, apparent_stage="adult")],
            )
        if step == "inspect_panel":
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
            )
        raise AssertionError(step)


def _plan_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=ORPHAN_SOURCE,
        require_grounding=True,
        chat_budget=30,
        image_budget=6,
        characters=[CharacterAsset(name=CLERK)],
        chapters=[ChapterRef(index=0, read=True, text=ORPHAN_SOURCE)],
    )


def test_plan_pages_drops_an_ungrounded_orphan_inset(tmp_path, monkeypatch):
    state = _plan_state(tmp_path)
    planner = OrphanPlanner()

    async def plan(*args, **kwargs):
        return ComicPagePlanSet.model_validate(
            await planner.chat_function_call([], [], {"function": {"name": "plan_comic_pages"}})
        )

    monkeypatch.setattr(tools, "plan_comic_pages", plan)
    result = asyncio.run(tools._plan_pages(state, CountingChat(planner, state)))
    ids = state.planned_panel_ids()
    assert "signal" in ids
    assert "inset" not in ids
    assert all(
        spec.shot_decision and spec.shot_decision.complete
        for page in state.pages.pages
        for spec in page.panels
    )
    assert "incomplete" not in result


def test_gap_repair_drops_a_remaining_ungrounded_orphan(tmp_path):
    state = _plan_state(tmp_path)
    ready = _grounded_panel(
        state,
        panel_id="signal",
        action=READY,
        setting="a quiet platform",
        source=READY_SOURCE,
    )
    orphan = PagePanelSpec(
        panel_id="inset",
        action="",
        source_beat="",
        shape_hint="inset",
        shot="close",
        role="detail",
        shot_decision=ShotDecision(
            grounded=True,
            complete=False,
            disagreement="no supported source moment",
        ),
    )
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=[ready, orphan])]
    )
    path = _png(tmp_path / "signal.png")
    image = tools._png_data_url(path)
    state.panels = [
        PanelArt(
            panel_id="signal",
            page_id="hall",
            path=str(path),
            consistent=True,
            reviewed_shot=tools._review_key(ready.shot_decision, image),
        )
    ]
    planner = OrphanPlanner()
    result = asyncio.run(tools._plan_pages(state, CountingChat(planner, state)))
    assert "inset" not in state.planned_panel_ids()
    assert state.panel("signal") is not None
    assert state.panel("signal").consistent is True
    assert "incomplete" not in result


def test_actionful_incomplete_panel_stays_blocked_after_failed_repair(tmp_path):
    state = _plan_state(tmp_path)
    ready = _grounded_panel(
        state,
        panel_id="signal",
        action=READY,
        setting="a quiet platform",
        source=READY_SOURCE,
    )
    gap = PagePanelSpec(
        panel_id="launch",
        action="Mira clips into the overhead rail.",
        source_beat="Mira clips into the overhead rail.",
        shot="close",
        characters=[CLERK],
        shot_decision=ShotDecision(
            grounded=True,
            complete=False,
            source_ids=[],
            disagreement="no supported source moment",
        ),
    )
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=[ready, gap])]
    )
    path = _png(tmp_path / "signal.png")
    image = tools._png_data_url(path)
    state.panels = [
        PanelArt(
            panel_id="signal",
            page_id="hall",
            path=str(path),
            consistent=True,
            reviewed_shot=tools._review_key(ready.shot_decision, image),
        )
    ]

    class FailLocate(OrphanPlanner):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            step = tool_choice["function"]["name"]
            if step == "locate_shots":
                payload = json.loads(messages[1]["content"])
                return {
                    "shots": [
                        dict(
                            panel_id=panel["panel_id"],
                            first=0,
                            last=0,
                            timeline="present",
                            binding=None,
                        )
                        for panel in payload["panels"]
                    ]
                }
            return await super().chat_function_call(messages, tools, tool_choice, **kwargs)

    result = asyncio.run(tools._plan_pages(state, CountingChat(FailLocate(), state)))
    assert "launch" in state.planned_panel_ids()
    assert not state.pages.pages[0].panels[1].shot_decision.complete
    assert "incomplete" in result
