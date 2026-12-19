"""Director tool-call retries, locomotion look clauses, and scenery grounding."""

from __future__ import annotations

import asyncio
from pathlib import Path

from core.agent import grounding, loop, tools
from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState, BibleCharacter
from core.api import ChatProvider, ToolCall
from core.api.chat_provider import ToolCallMissing
from core.schemas import CharacterAsset, PagePanelSpec

NIA = "Nia"
FACE = "a straight brow"
HALL = "An empty hall with a closed door and a bench."
SOURCE = (
    "Her eyes followed the empty hall while her hands rested out of sight. "
    "The quiet hall stayed empty."
)
HAND = "Tight on a thumb holding the page corner."


class _ProseThenCall(ChatProvider):
    reports_tool_name = True

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0
        self.messages: list[list[dict]] = []
        self.kwargs: list[dict] = []

    async def chat_tool_call(self, messages, tools, **kwargs):
        self.calls += 1
        self.messages.append(messages)
        self.kwargs.append(kwargs)
        if self.calls <= self.failures:
            raise ToolCallMissing(
                "prose without a tool call",
                content="Let me look at the state carefully:\n\n**Image calls remaining: 20**",
            )
        return ToolCall("read_chapter", {"chapter_index": 0})

    async def chat_function_call(self, *args, **kwargs):  # pragma: no cover
        raise AssertionError("the director should use chat_tool_call")


def test_director_retries_prose_until_a_tool_call_arrives(tmp_path: Path):
    state = fresh_state(
        "Chapter 1\nA quiet hall.",
        source_path="book.txt",
        out_dir=str(tmp_path),
        image_budget=0,
        max_turns=2,
        chat_budget=8,
    )
    chat = _ProseThenCall(failures=2)
    turn = asyncio.run(loop._decide_with_recovery(chat, state))
    assert turn.tool == "read_chapter"
    assert chat.calls == 3
    retry = chat.messages[1][-1]["content"]
    assert "no tool call" in retry.casefold()
    assert "tool call" in retry.casefold()
    assert "plan_pages" in retry or "read_chapter" in retry
    assert chat.kwargs[1].get("tool_choice") == "required"


def test_director_pauses_after_three_unusable_tool_replies(tmp_path: Path):
    state = fresh_state(
        "Chapter 1\nA quiet hall.",
        source_path="book.txt",
        out_dir=str(tmp_path),
        image_budget=0,
        max_turns=4,
        chat_budget=8,
    )
    chat = _ProseThenCall(failures=3)
    result = asyncio.run(
        run_comic_agent(state, chat, None, state_path=tmp_path / "agent_state.json")
    )
    assert result.status == "paused"
    assert result.stop_reason == "tool_call_missing"
    assert chat.calls == 3


def test_face_sanitizer_drops_locomotion_and_temporal_clauses():
    face = tools.strip_transient_look(
        "face",
        f"{FACE}; quick two-steps-at-a-time climb up the stairs; "
        "covered by a satchel when she climbs the stairs",
    )
    folded = face.casefold()
    assert "straight brow" in folded
    assert "climb" not in folded
    assert "stairs" not in folded
    assert "covered by" not in folded
    assert "when she" not in folded


def test_draw_prompt_omits_locomotion_left_in_a_face_lock(tmp_path: Path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia waits in the quiet room.",
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                face_lock=f"{FACE}; quick climb up the stairs",
                hair_lock="dark hair",
                outfit_lock="a plain jacket",
                stage_faces={"adult": f"{FACE}; walking down the stairs"},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    panel = PagePanelSpec(
        panel_id="room",
        action="Nia waits in the quiet room.",
        shot="medium",
        characters=[NIA],
    )
    from core.schemas import ComicPagePlan, ComicPagePlanSet, PanelPerson, ShotDecision

    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat="Nia waits in the quiet room.",
        action="Nia waits in the quiet room.",
        timeline="present",
        people={NIA: PanelPerson(timeline="present", label=NIA, stage="adult")},
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "straight brow" in prompt
    assert "stairs" not in prompt
    assert "climb" not in prompt
    assert "walking" not in prompt


class _SceneryReader:
    def __init__(self, visual_action: str, subjects: list[str] | None = None) -> None:
        self.visual_action = visual_action
        self.subjects = subjects or []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "locate_shots":
            row = dict(
                first=1,
                last=1,
                timeline="present",
                binding={"subjects": [{"name": item} for item in self.subjects]},
                visual_action=self.visual_action,
                setting="an empty hall",
            )
        elif name == "stage_shots":
            row = {"people": []}
        else:
            row = {"facts": []}
        return {"shots": [{"panel_id": "hall", **row}]}


def test_scenery_shot_ignores_body_parts_named_only_in_the_source_beat(tmp_path: Path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SOURCE,
        require_grounding=True,
        chat_budget=20,
    )
    panel = PagePanelSpec(
        panel_id="hall",
        action=HALL,
        shot="wide",
        role="establishing",
        characters=[],
    )
    asyncio.run(grounding.ground_shots(state, [panel], _SceneryReader(SOURCE.split(".")[0] + ".")))
    shot = panel.shot_decision
    assert shot.complete
    assert shot.binding is not None and shot.binding.subjects == []
    assert "eyes" not in shot.action.casefold()
    assert "hands" not in shot.action.casefold()
    assert "visible body part" not in (shot.disagreement or "")


def test_empty_cast_still_rejects_a_depicted_hand_close_up(tmp_path: Path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="A thumb held the corner of the page.",
        require_grounding=True,
        chat_budget=20,
    )
    panel = PagePanelSpec(
        panel_id="hall",
        action=HAND,
        shot="extreme_close",
        characters=[],
    )
    asyncio.run(grounding.ground_shots(state, [panel], _SceneryReader(HAND)))
    shot = panel.shot_decision
    assert not shot.complete
    assert "visible body part" in (shot.disagreement or "")
