"""Chapter startup order, leftover ungrounded panels, final structure, and look locks."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.loop import fresh_state
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

HERO = "Nia"
LEAD = "Oren"
SOURCE = "Nia waits beside the closed kiosk. Oren signals from the platform."
ERA = "a European capital around 1900"
HAIR = "short black hair"
OUTFIT = "a dark wool coat"
STARTUP_ASK = (
    "The state says next_step is plan_pages, but there is no cast, no Visual Bible, "
    "and the selected chapter is still unread. Do you want me to read that chapter "
    "first, then extract the cast, build the Visual Bible, and plan the pages?"
)


def _png(path: Path, color: str = "gray") -> Path:
    Image.new("RGB", (48, 64), color).save(path)
    return path


def _fresh_chapter(tmp_path: Path) -> AgentState:
    state = fresh_state(
        "Chapter 4\n" + SOURCE,
        source_path="book.txt",
        out_dir=str(tmp_path),
        image_budget=6,
        max_turns=16,
        chapter_index=3,
        chapter_heading="Chapter 4",
    )
    state.target_pages = 2
    state.full_chapter = True
    return state


def test_fresh_chapter_next_step_starts_with_read_extract_bible_then_plan(tmp_path):
    state = _fresh_chapter(tmp_path)
    assert not any(chapter.read for chapter in state.chapters)
    assert not state.characters and not state.bible and state.pages is None
    assert tools.production_next_step(state) == "read_chapter"
    view = json.loads(state.prompt_view())
    assert view["next_step"] == "read_chapter"

    state.chapters[0].read = True
    state.chapters[0].text = state.source_text
    assert tools.production_next_step(state) == "extract_cast"

    state.characters = [CharacterAsset(name=HERO)]
    assert tools.production_next_step(state) == "build_bible"

    state.bible = {HERO: BibleCharacter(name=HERO, hair_lock=HAIR, outfit_lock=OUTFIT)}
    assert tools.production_next_step(state) == "plan_pages"


def test_ask_user_refuses_mandatory_startup_questions(tmp_path):
    state = _fresh_chapter(tmp_path)
    result = tools._ask_user(state, tools.Decision(action="ask_user", question=STARTUP_ASK))
    assert result.startswith("ask_user refused")
    assert state.status == "running"
    assert "read_chapter" in result


def _grounded(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    source: str,
    page_id: str = "hall",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot="medium",
        characters=[HERO],
        setting_ref="a quiet platform",
        source_beat=source,
        caption=source,
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting="a quiet platform",
        timeline="present",
        people={
            HERO: PanelPerson(
                timeline="present",
                label=HERO,
                gender="female",
                stage="adult",
                hair=HAIR,
                outfit=OUTFIT,
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    spec.shot_decision = shot
    return spec


class GapPlanner:
    def __init__(self) -> None:
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        step = tool_choice["function"]["name"]
        self.calls.append(step)
        payload = json.loads(messages[1]["content"])
        rows = []
        for panel in payload["panels"]:
            key = panel["panel_id"]
            if step == "locate_shots":
                if key in {"close", "rail"}:
                    row = dict(first=0, last=0, timeline="present", binding=None)
                else:
                    row = dict(
                        first=1,
                        last=1,
                        timeline="present",
                        binding={"subjects": [{"name": HERO}]},
                    )
            elif step == "stage_shots":
                row = {
                    "people": [
                        dict(
                            name=HERO,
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


def test_gap_repair_drops_remaining_ungrounded_action_panels(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SOURCE,
        require_grounding=True,
        chat_budget=30,
        image_budget=8,
        characters=[CharacterAsset(name=HERO)],
        chapters=[ChapterRef(index=0, read=True, text=SOURCE)],
    )
    ready = _grounded(state, panel_id="signal", action=SOURCE.split(".")[0] + ".", source=SOURCE)
    blocked = PagePanelSpec(
        panel_id="rail",
        action="Nia clips into the overhead rail.",
        source_beat="Nia clips into the overhead rail.",
        shot="close",
        characters=[HERO],
        shot_decision=ShotDecision(
            grounded=True,
            complete=False,
            source_ids=[],
            disagreement="no supported source moment",
        ),
    )
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=[ready, blocked])]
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
    result = asyncio.run(tools._plan_pages(state, CountingChat(GapPlanner(), state)))
    assert "rail" not in state.planned_panel_ids()
    assert state.planned_panel_ids() == ["signal"]
    assert all(
        spec.shot_decision and spec.shot_decision.complete
        for page in state.pages.pages
        for spec in page.panels
    )
    assert "incomplete" not in result
    letter_block, _ = tools._blocked_redraws(state)
    assert "rail" not in letter_block


def _accepted_export_state(tmp_path: Path) -> AgentState:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SOURCE,
        require_grounding=True,
        characters=[CharacterAsset(name=HERO)],
        chapters=[ChapterRef(index=0, read=True, text=SOURCE)],
    )
    spec = _grounded(state, panel_id="signal", action=SOURCE, source=SOURCE)
    path = _png(tmp_path / "signal.png")
    image = tools._png_data_url(path)
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=[spec])]
    )
    state.panels = [
        PanelArt(
            panel_id="signal",
            page_id="hall",
            path=str(path),
            prompt="drawn panel",
            consistent=True,
            reviewed_shot=tools._review_key(spec.shot_decision, image),
        )
    ]
    return state


def test_final_structure_runs_after_lettering_and_export(tmp_path):
    state = _accepted_export_state(tmp_path)
    assert tools.production_next_step(state) == "letter_pages"
    assert tools._letter_pages(state).startswith("lettered ")
    assert tools.production_next_step(state) == "export"

    def fake_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
        Path(out).write_bytes(b"%PDF-1.4 fake")
        return out

    with patch("core.comic.export.ExportEngine.export_pdf", fake_pdf):
        exported = tools._export(state, tools.Decision(action="export"))
    assert exported.startswith("exported ") or "exported " in exported
    assert state.export_path
    assert tools.production_next_step(state) == "check_structure"
    report = tools._check_structure(state)
    assert report.startswith("structure: ok")
    assert state.structure is not None
    assert len(state.structure.checks) == 7
    assert all(check.status == "pass" for check in state.structure.checks)
    tools._finish(state, tools.Decision(action="finish", summary="exported"))
    from core.agent.artifacts import AgentArtifacts

    AgentArtifacts(state).finish()
    report_path = tmp_path / "review" / "structure_report.json"
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert len(payload["checks"]) == 7
    assert all(check["status"] == "pass" for check in payload["checks"])


class LookJudge:
    def __init__(self, *, hair: str, outfit: str):
        self.hair = hair
        self.outfit = outfit
        self.prompts = []

    async def generate_single_image(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return Image.new("RGB", (24, 32), "navy")

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            return dict(
                consistent=True,
                visible_people=[
                    dict(
                        name=HERO,
                        apparent_stage="adult",
                        hair=self.hair,
                        outfit=self.outfit,
                    )
                ],
                visible_action="Nia waits beside the closed kiosk.",
                age_consistent=True,
                stage_consistent=True,
                action_consistent=True,
            )
        assert name == "inspect_panel"
        return dict(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            readable_text=[],
            defects=[],
        )


def _look_state(tmp_path: Path) -> tuple[AgentState, PagePanelSpec]:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SOURCE,
        require_grounding=True,
        era=ERA,
        characters=[CharacterAsset(name=HERO)],
        bible={
            HERO: BibleCharacter(
                name=HERO,
                gender="female",
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
                face_lock="a narrow face",
            )
        },
        chapters=[ChapterRef(index=0, read=True, text=SOURCE)],
    )
    spec = _grounded(
        state,
        panel_id="wait",
        action="Nia waits beside the closed kiosk.",
        source=SOURCE,
    )
    state.pages = ComicPagePlanSet(
        unit_id="trip", pages=[ComicPagePlan(page_id="hall", panels=[spec])]
    )
    return state, spec


def test_panel_prompt_locks_era_wardrobe_and_bible_hair(tmp_path):
    state, spec = _look_state(tmp_path)
    prompt = tools.panel_prompt(state, spec)
    assert ERA in prompt
    assert HAIR in prompt
    assert OUTFIT in prompt
    assert "era-appropriate" in prompt or "stated era" in prompt
    assert "modern" in prompt.casefold() or "streetwear" in prompt.casefold()


def test_review_rejects_wrong_hair_color_and_anachronistic_wardrobe(tmp_path):
    state, spec = _look_state(tmp_path)
    judge = LookJudge(hair="light brown hair", outfit="a modern striped athletic track jacket")
    asyncio.run(
        tools.execute(
            state, tools.Decision(action="render_panel"), CountingChat(judge, state), judge
        )
    )
    art = state.panel("wait")
    assert art is not None and not art.consistent
    joined = " ".join(art.issues).casefold()
    assert "hair" in joined
    assert "outfit" in joined or "wardrobe" in joined or "era" in joined


def test_later_chapter_seeds_shared_visual_bible(tmp_path):
    parent = tmp_path / "book-out"
    first = parent / "chapters" / "chapter_0000"
    first.mkdir(parents=True)
    earlier = AgentState(
        out_dir=str(first),
        source_text=SOURCE,
        era=ERA,
        era_forbidden_wardrobe=["athletic track jacket"],
        style_guide="ink comic",
        bible={
            HERO: BibleCharacter(
                name=HERO,
                face_lock="a narrow face",
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
            ),
            LEAD: BibleCharacter(
                name=LEAD,
                face_lock="a square face",
                hair_lock="short dark hair",
                outfit_lock="a wool overcoat",
            ),
        },
        characters=[CharacterAsset(name=HERO), CharacterAsset(name=LEAD)],
    )
    tools.persist_shared_bible(earlier, parent)
    later = fresh_state(
        "Chapter 2\n" + SOURCE,
        source_path="book.txt",
        out_dir=str(parent / "chapters" / "chapter_0001"),
        image_budget=4,
        max_turns=12,
        chapter_index=1,
        chapter_heading="Chapter 2",
    )
    tools.seed_shared_bible(later, parent)
    assert later.era == ERA
    assert later.bible[HERO].hair_lock == HAIR
    assert later.bible[HERO].outfit_lock == OUTFIT
    assert later.bible[LEAD].outfit_lock == "a wool overcoat"
    assert "athletic track jacket" in later.era_forbidden_wardrobe
