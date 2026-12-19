"""Planned stage locks, establishing reconcile, null review flags, and multi-page scale."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from core import cli
from core.agent import grounding, tools
from core.agent.cli import _apply_cli_policy
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NIA = "Nia"
LIO = "Lio"
MIRA = "Mira"
WINDOW = (
    "Nia waits by the window. A child named Lio stands in the doorway. Nia turns toward the hall."
)
HALL = "Nia crosses the hall. Lio waits near the far wall."
DESK = "Nia reacts at the desk."
HAIR = "short dark hair"
FACE = "an adult face with a straight brow"
OUTFIT = "a plain work jacket"


def person(name, seen=1, blocking=None, life=None, stage="adult", age=None):
    rows = life
    if rows is None:
        rows = [dict(at=seen, timeline="present", period="depicted", age=age, stage=stage)]
    return dict(
        name=name,
        seen=seen,
        stage=stage,
        age=age,
        life=rows,
        blocking=blocking or [],
    )


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.stages = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        if name == "stage_shots":
            self.stages.append(payload["panels"])
        return self.handler(name, payload)


def ground(tmp_path, source, panels, handler, characters, bible=None):
    chat = StageChat(handler)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=characters,
        bible=bible or {},
    )
    asyncio.run(grounding.ground_shots(state, panels, chat))
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    for panel in panels:
        if panel.shot_decision is not None:
            panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    return state, panels, chat


def test_planned_adult_stage_is_not_overwritten_by_a_nearby_child_cue(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="window",
            action="Nia turns toward the hall.",
            shot="medium",
            characters=[f"{NIA}@adult"],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=3,
                        timeline="present",
                        visual_action="Nia turns toward the hall.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                NIA,
                                seen=3,
                                stage="child",
                                life=[
                                    dict(
                                        at=2,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage="child",
                                    )
                                ],
                                blocking=[dict(at=3, span="turns toward the hall")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded, _chat = ground(
        tmp_path,
        WINDOW,
        panels,
        handler,
        [CharacterAsset(name=NIA, role="adult clerk"), CharacterAsset(name=LIO, role="child")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="adult clerk",
                stage_faces={"adult": FACE},
                hair_lock=HAIR,
            ),
            LIO: BibleCharacter(name=LIO, role="child"),
        },
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert shot.people[NIA].stage == "adult"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: adult" in prompt
    assert "stage: child" not in prompt


def test_establishing_panel_reconciles_a_staging_only_background_figure(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="hall",
            role="establishing",
            action="Nia crosses the hall.",
            shot="wide",
            characters=[NIA],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=2,
                        timeline="present",
                        visual_action="Nia crosses the hall.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                LIO,
                                seen=2,
                                blocking=[dict(at=2, span="waits near the far wall")],
                            ),
                            person(
                                NIA,
                                seen=1,
                                blocking=[dict(at=1, span="crosses the hall")],
                            ),
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _state, grounded, _chat = ground(
        tmp_path,
        HALL,
        panels,
        handler,
        [CharacterAsset(name=NIA), CharacterAsset(name=LIO)],
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert NIA in shot.people
    assert "staging only" not in (shot.disagreement or "")


def test_page_plan_normalizes_split_seam_layout(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["budget"] = kwargs.get("panel_budget")
        return ComicPagePlanSet(
            unit_id="folio",
            pages=[
                ComicPagePlan(
                    page_id="leaf",
                    purpose="open the hall",
                    layout_intent=("split_timeline: the room is divided by a vertical dark seam"),
                    panels=[
                        PagePanelSpec(
                            panel_id="hall",
                            role="establishing",
                            action="Nia crosses the hall.",
                            shot="wide",
                            characters=[NIA],
                        )
                    ],
                )
            ],
        )

    async def fake_ground(state, specs, chat):
        for spec in specs:
            spec.shot_decision = ShotDecision(
                grounded=True,
                complete=True,
                source_ids=[1],
                source_beat=HALL,
                action=spec.action,
                people={NIA: PanelPerson(timeline="present", label=NIA, stage="adult")},
            )

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=HALL,
        characters=[CharacterAsset(name=NIA)],
        chapters=[ChapterRef(index=0, heading="", chars=len(HALL), read=True, text=HALL)],
    )
    asyncio.run(tools._plan_pages(state, chat=None))
    layout = state.pages.pages[0].layout_intent.casefold()
    assert "split_timeline" not in layout
    assert "seam" not in layout
    assert "split" not in layout


def test_empty_grounded_stage_inherits_planned_and_bible_anchors(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            role="reaction",
            action="Nia reacts at the desk.",
            shot="close",
            characters=[f"{NIA}@adult"],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action="Nia reacts at the desk.",
                        binding={"subjects": [{"name": NIA}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                NIA,
                                seen=1,
                                stage="",
                                age=None,
                                life=[
                                    dict(
                                        at=1,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage="",
                                    )
                                ],
                                blocking=[dict(at=1, span="reacts at the desk")],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    state, grounded, _chat = ground(
        tmp_path,
        DESK,
        panels,
        handler,
        [CharacterAsset(name=NIA, role="clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                face_lock=FACE,
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
                stage_faces={"adult": FACE},
                stage_hair={"adult": HAIR},
                stage_outfits={"adult": OUTFIT},
            )
        },
    )
    person_row = grounded[0].shot_decision.people[NIA]
    assert person_row.stage == "adult"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: adult" in prompt
    assert HAIR in prompt
    assert OUTFIT in prompt


def _grounded_review_state(tmp_path, *, stage="adult", age=None, action="Nia reacts at the desk."):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DESK,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=[CharacterAsset(name=NIA, role="adult clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                hair_lock=HAIR,
                stage_faces={"adult": FACE},
                stage_hair={"adult": HAIR},
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="desk",
        role="reaction",
        action=action,
        shot="close",
        setting_ref="a wooden desk",
        characters=[f"{NIA}@adult"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=DESK,
        action=action,
        setting="a wooden desk",
        timeline="present",
        people={
            NIA: PanelPerson(
                timeline="present",
                label=NIA,
                gender="female",
                stage=stage,
                age=age,
                hair=HAIR,
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    path = tmp_path / "desk.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    state.panels = [PanelArt(panel_id="desk", page_id="leaf", path=str(path))]
    return state


class NullFlagJudge:
    def __init__(self, *, people, review=None, inspection=None):
        self.people = people
        self.review = review or {}
        self.inspection = inspection or {}

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            return (
                dict(
                    consistent=True,
                    redraw=False,
                    issues=[],
                    note="kept",
                    visible_people=self.people,
                    visible_action="Nia reacts at the desk.",
                    action_consistent=None,
                    age_consistent=None,
                    stage_consistent=None,
                    extra_person=False,
                    missing_named=False,
                )
                | self.review
            )
        assert name == "inspect_panel"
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


def test_null_age_flag_does_not_pass_a_younger_drawing(tmp_path):
    state = _grounded_review_state(tmp_path, stage="")
    judge = NullFlagJudge(
        people=[
            dict(
                name=NIA,
                apparent_stage="child",
                hair=HAIR,
                action="Nia reacts at the desk.",
            )
        ]
    )
    asyncio.run(tools._review(state, judge, "desk"))
    art = state.panel("desk")
    assert art.consistent is False
    assert art.redraw_requested is True


def test_null_action_flag_does_not_pass_when_the_action_is_unconfirmed(tmp_path):
    state = _grounded_review_state(tmp_path, stage="adult")
    judge = NullFlagJudge(
        people=[
            dict(
                name=NIA,
                apparent_stage="adult",
                hair=HAIR,
                action="Nia stands still.",
            )
        ],
        review={"visible_action": ""},
        inspection={"action_matches": True},
    )
    asyncio.run(tools._review(state, judge, "desk"))
    art = state.panel("desk")
    assert art.consistent is False
    assert art.redraw_requested is True


def test_default_read_and_plan_keep_the_small_budget_caps(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["budget"] = kwargs.get("panel_budget")
        captured["text"] = text
        return ComicPagePlanSet(
            unit_id="folio",
            pages=[
                ComicPagePlan(
                    page_id="leaf",
                    panels=[
                        PagePanelSpec(
                            panel_id=f"p{index}",
                            action="Nia waits.",
                            characters=[NIA],
                        )
                        for index in range(4)
                    ],
                )
            ],
        )

    async def fake_ground(state, specs, chat):
        for spec in specs:
            spec.shot_decision = ShotDecision(grounded=True, complete=True, action=spec.action)

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    chapter = ("Nia waits in the hall. " * 120).strip() + " UNIQUE_TAIL_MARKER"
    assert len(chapter) > 2000
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=chapter,
        image_budget=8,
        characters=[CharacterAsset(name=NIA)],
        chapters=[ChapterRef(index=0, heading="", chars=len(chapter), read=False, text="")],
    )
    excerpt = tools._read_chapter(state, 0)
    assert "UNIQUE_TAIL_MARKER" not in excerpt
    asyncio.run(tools._plan_pages(state, chat=None))
    assert captured["budget"] == 4
    args = cli._build_parser().parse_args(
        ["agent", "--book", "story.txt", "--out", str(tmp_path), "--image-budget", "8"]
    )
    assert getattr(args, "pages", None) in (None, 0)
    assert getattr(args, "panels", None) in (None, 0)


def test_pages_flag_scales_panel_budget_and_reads_past_the_excerpt(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["budget"] = kwargs.get("panel_budget")
        captured["text"] = text
        pages = []
        for page_index in range(3):
            pages.append(
                ComicPagePlan(
                    page_id=f"leaf{page_index}",
                    panels=[
                        PagePanelSpec(
                            panel_id=f"p{page_index}-{panel_index}",
                            action="Nia waits.",
                            characters=[NIA],
                        )
                        for panel_index in range(4)
                    ],
                )
            )
        return ComicPagePlanSet(unit_id="folio", pages=pages)

    async def fake_ground(state, specs, chat):
        captured["grounded"] = len(specs)
        for spec in specs:
            spec.shot_decision = ShotDecision(grounded=True, complete=True, action=spec.action)

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    chapter = ("Nia waits in the hall. " * 160).strip() + " UNIQUE_TAIL_MARKER"
    marker = "UNIQUE_TAIL_MARKER"
    assert marker
    args = cli._build_parser().parse_args(
        [
            "agent",
            "--book",
            "story.txt",
            "--out",
            str(tmp_path),
            "--pages",
            "3",
            "--image-budget",
            "24",
        ]
    )
    assert args.pages == 3
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=chapter,
        image_budget=24,
        characters=[CharacterAsset(name=NIA)],
        chapters=[ChapterRef(index=0, heading="", chars=len(chapter), read=False, text="")],
    )
    _apply_cli_policy(state, args)
    excerpt = tools._read_chapter(state, 0)
    assert marker in excerpt
    asyncio.run(tools._plan_pages(state, chat=None))
    assert captured["budget"] == 12
    assert captured["grounded"] == 12
    assert len(state.pages.pages) == 3


def test_cli_help_documents_pages_and_panels():
    parser = cli._build_parser()
    agent = parser._subparsers._group_actions[0].choices["agent"]
    help_text = agent.format_help()
    assert "--pages" in help_text
    assert "--panels" in help_text
    args = parser.parse_args(
        ["agent", "--out", "comic_out/agent", "--panels", "16", "--target-pages", "4"]
    )
    assert args.panels == 16
    assert args.pages == 4


def test_three_page_letter_structure_and_export(tmp_path):
    pages = []
    panels_art = []
    source_parts = []
    for page_index in range(3):
        specs = []
        for panel_index in range(4):
            panel_id = f"p{page_index}-{panel_index}"
            action = f"Nia waits at mark {page_index}{panel_index}."
            source_parts.append(action)
            spec = PagePanelSpec(
                panel_id=panel_id,
                action=action,
                caption=action,
                characters=[NIA],
                shot="medium",
            )
            shot = ShotDecision(
                grounded=True,
                complete=True,
                source_ids=[page_index * 4 + panel_index + 1],
                source_beat=action,
                action=action,
                people={NIA: PanelPerson(timeline="present", label=NIA, stage="adult")},
            )
            spec.shot_decision = shot
            specs.append(spec)
            path = tmp_path / f"{panel_id}.png"
            Image.new("RGB", (32, 48), "white").save(path)
            panels_art.append(
                PanelArt(
                    panel_id=panel_id,
                    page_id=f"leaf{page_index}",
                    path=str(path),
                    consistent=True,
                )
            )
        pages.append(ComicPagePlan(page_id=f"leaf{page_index}", panels=specs))
    source = " ".join(source_parts)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        characters=[CharacterAsset(name=NIA)],
        pages=ComicPagePlanSet(unit_id="folio", pages=pages),
        panels=panels_art,
        chapters=[ChapterRef(index=0, heading="", chars=len(source), read=True, text=source)],
    )
    for page in state.pages.pages:
        for spec in page.panels:
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
            art = state.panel(spec.panel_id)
            image = tools._png_data_url(art.path)
            art.reviewed_shot = tools._review_key(spec.shot_decision, image)
    lettered = tools._letter_pages(state)
    assert lettered.startswith("lettered 3 page(s)")
    for page in state.pages.pages:
        for spec in page.panels:
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
            art = state.panel(spec.panel_id)
            image = tools._png_data_url(art.path)
            art.reviewed_shot = tools._review_key(spec.shot_decision, image)
    structure = tools._check_structure(state)
    assert "structure: ok" in structure
    exported = tools._export(state, tools.Decision(action="export", export_format="png"))
    assert "export refused" not in exported
    assert state.export_path
    assert len(list(Path(state.export_path).glob("page_*.png"))) == 3


def test_resume_keeps_stored_page_target_unless_the_flag_is_passed(tmp_path):
    state = AgentState(out_dir=str(tmp_path), image_budget=8, max_turns=8)
    state.panel_budget = 12
    state.target_pages = 3
    args = SimpleNamespace(
        require_review=False,
        no_require_review=False,
        min_review_coverage=None,
        knowledge=True,
        chat_budget=None,
        deadline_minutes=None,
        image_budget=None,
        max_turns=None,
        max_redraws=2,
        pages=None,
        panels=None,
        target_pages=None,
        full_chapter=False,
    )
    _apply_cli_policy(state, args)
    assert state.panel_budget == 12
    assert state.target_pages == 3
    args.pages = 4
    _apply_cli_policy(state, args)
    assert state.target_pages == 4
    assert state.panel_budget == 16
