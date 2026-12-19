"""Flashback stage resolution, exact page targets, and appearance sanitizing."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.cli import _apply_cli_policy
from core.agent.state import AgentState, BibleCharacter, ChapterRef
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NIA = "Nia"
FACE_ADULT = "an adult face with a straight brow"
FACE_CHILD = "a round child face with a small chin"
HAIR_ADULT = "short dark hair"
HAIR_CHILD = "short dark hair with a side clip"
OUTFIT_ADULT = "a plain work jacket"
OUTFIT_CHILD = "a plain school smock"
CASUAL = "casual athletic clothes"
ERA = "a historical period setting"
YARD = "Years earlier I was 12 years old and stood in the schoolyard."
YARD_ACTION = "The young girl stands in the schoolyard."
DESK = "Nia reacts at the desk."
NARRATED_FACE = "I remembered how my face burned when I stood in the yard."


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


def _multi_stage_bible():
    return {
        NIA: BibleCharacter(
            name=NIA,
            role="adult clerk",
            face_lock=FACE_ADULT,
            hair_lock=HAIR_ADULT,
            outfit_lock=OUTFIT_ADULT,
            stage_faces={"child@past": FACE_CHILD, "adult@present": FACE_ADULT},
            stage_hair={"child@past": HAIR_CHILD, "adult@present": HAIR_ADULT},
            stage_outfits={"child@past": OUTFIT_CHILD, "adult@present": OUTFIT_ADULT},
        )
    }


def _flashback_handler(stage="adult", action=YARD_ACTION, span="stood in the schoolyard"):
    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="past",
                        visual_action=action,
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
                                stage=stage,
                                age=None,
                                life=[
                                    dict(
                                        at=1,
                                        timeline="past",
                                        period="depicted",
                                        age=None,
                                        stage=stage,
                                    )
                                ],
                                blocking=[dict(at=1, span=span)],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    return handler


def test_flashback_without_stage_suffix_keeps_the_young_past_stage(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="yard",
            action=YARD_ACTION,
            source_beat=YARD,
            shot="medium",
            timeline="past",
            characters=[NIA],
        )
    ]
    state, grounded, _chat = ground(
        tmp_path,
        YARD,
        panels,
        _flashback_handler("adult"),
        [CharacterAsset(name=NIA, role="adult clerk")],
        bible=_multi_stage_bible(),
    )
    shot = grounded[0].shot_decision
    assert shot.complete
    assert shot.people[NIA].stage == "child"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: child" in prompt
    assert "stage: adult" not in prompt


def test_past_timeline_selects_the_bible_past_stage_without_an_age_cue(tmp_path):
    source = "Nia stands in the schoolyard."
    panels = [
        PagePanelSpec(
            panel_id="yard",
            action="Nia stands in the schoolyard.",
            source_beat=source,
            shot="medium",
            timeline="past",
            characters=[NIA],
        )
    ]
    state, grounded, _chat = ground(
        tmp_path,
        source,
        panels,
        _flashback_handler(
            "adult",
            action="Nia stands in the schoolyard.",
            span="stands in the schoolyard",
        ),
        [CharacterAsset(name=NIA, role="adult clerk")],
        bible=_multi_stage_bible(),
    )
    assert grounded[0].shot_decision.people[NIA].stage == "child"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: child" in prompt


def test_explicit_adult_stage_still_wins_on_a_present_panel(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action="Nia reacts at the desk.",
            source_beat=DESK,
            shot="close",
            timeline="present",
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
                                stage="child",
                                life=[
                                    dict(
                                        at=1,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        stage="child",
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
        [CharacterAsset(name=NIA, role="adult clerk")],
        bible=_multi_stage_bible(),
    )
    assert grounded[0].shot_decision.people[NIA].stage == "adult"
    prompt = tools.panel_prompt(state, grounded[0])
    assert "stage: adult" in prompt
    assert "stage: child" not in prompt


def test_plan_stamps_stage_suffix_on_a_multi_stage_flashback(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["note"] = kwargs.get("extra_user_note") or ""
        return ComicPagePlanSet(
            unit_id="folio",
            pages=[
                ComicPagePlan(
                    page_id="leaf",
                    timeline="past",
                    panels=[
                        PagePanelSpec(
                            panel_id="yard",
                            action=YARD_ACTION,
                            source_beat=YARD,
                            shot="medium",
                            timeline="past",
                            characters=[NIA],
                        )
                    ],
                )
            ],
        )

    async def fake_ground(state, specs, chat):
        captured["characters"] = list(specs[0].characters)
        for spec in specs:
            spec.shot_decision = ShotDecision(
                grounded=True,
                complete=True,
                source_ids=[1],
                source_beat=YARD,
                action=spec.action,
                timeline="past",
                people={NIA: PanelPerson(timeline="past", label=NIA, stage="child")},
            )

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=YARD,
        characters=[CharacterAsset(name=NIA, role="adult clerk")],
        bible=_multi_stage_bible(),
        chapters=[ChapterRef(index=0, heading="", chars=len(YARD), read=True, text=YARD)],
    )
    asyncio.run(tools._plan_pages(state, chat=None))
    assert captured["characters"] == [f"{NIA}@child"]
    assert state.pages.pages[0].panels[0].characters == [f"{NIA}@child"]
    assert "Name@stage" in captured["note"]


def test_pages_flag_repacks_planner_overflow_to_the_target_page_count(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["note"] = kwargs.get("extra_user_note") or ""
        captured["budget"] = kwargs.get("panel_budget")
        pages = []
        counts = (3, 3, 2, 2, 2)
        index = 0
        for page_index, count in enumerate(counts):
            panels = []
            for _panel_index in range(count):
                panels.append(
                    PagePanelSpec(
                        panel_id=f"p{index}",
                        action=f"Nia waits at mark {index}.",
                        characters=[NIA],
                    )
                )
                index += 1
            pages.append(ComicPagePlan(page_id=f"leaf{page_index}", panels=panels))
        return ComicPagePlanSet(unit_id="folio", pages=pages)

    async def fake_ground(state, specs, chat):
        captured["grounded"] = [spec.panel_id for spec in specs]
        for spec in specs:
            spec.shot_decision = ShotDecision(grounded=True, complete=True, action=spec.action)

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    chapter = " ".join(f"Nia waits at mark {index}." for index in range(12))
    args = type(
        "Args",
        (),
        {
            "require_review": False,
            "no_require_review": False,
            "min_review_coverage": None,
            "knowledge": True,
            "chat_budget": None,
            "deadline_minutes": None,
            "image_budget": 24,
            "max_turns": None,
            "max_redraws": 2,
            "pages": 3,
            "panels": None,
            "target_pages": None,
            "full_chapter": False,
        },
    )()
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=chapter,
        image_budget=24,
        characters=[CharacterAsset(name=NIA)],
        chapters=[ChapterRef(index=0, heading="", chars=len(chapter), read=True, text=chapter)],
    )
    _apply_cli_policy(state, args)
    asyncio.run(tools._plan_pages(state, chat=None))
    assert captured["budget"] == 12
    assert "exactly 3 pages" in captured["note"]
    assert "4 panels per page" in captured["note"]
    assert len(state.pages.pages) == 3
    ordered = [spec.panel_id for page in state.pages.pages for spec in page.panels]
    assert ordered == [f"p{index}" for index in range(12)]
    assert [len(page.panels) for page in state.pages.pages] == [4, 4, 4]
    assert captured["grounded"] == ordered


def test_default_plan_does_not_force_an_exact_page_count(tmp_path, monkeypatch):
    captured = {}

    async def fake_plan(text, elements, **kwargs):
        captured["note"] = kwargs.get("extra_user_note") or ""
        return ComicPagePlanSet(
            unit_id="folio",
            pages=[
                ComicPagePlan(
                    page_id="leaf",
                    panels=[
                        PagePanelSpec(panel_id="desk", action="Nia waits.", characters=[NIA]),
                    ],
                )
            ],
        )

    async def fake_ground(state, specs, chat):
        for spec in specs:
            spec.shot_decision = ShotDecision(grounded=True, complete=True, action=spec.action)

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DESK,
        characters=[CharacterAsset(name=NIA)],
        chapters=[ChapterRef(index=0, heading="", chars=len(DESK), read=True, text=DESK)],
    )
    asyncio.run(tools._plan_pages(state, chat=None))
    assert "exactly" not in captured["note"]
    assert len(state.pages.pages) == 1


def _prompt_state(tmp_path, *, face="", outfit="", era="", stage="adult", timeline="present"):
    source = DESK if timeline == "present" else YARD
    action = "Nia reacts at the desk." if timeline == "present" else YARD_ACTION
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        era=era,
        characters=[CharacterAsset(name=NIA, role="adult clerk")],
        bible=_multi_stage_bible(),
    )
    panel = PagePanelSpec(
        panel_id="shot",
        action=action,
        source_beat=source,
        shot="close",
        timeline=timeline,
        characters=[f"{NIA}@{stage}"],
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        timeline=timeline,
        people={
            NIA: PanelPerson(
                timeline=timeline,
                label=NIA,
                gender="female",
                stage=stage,
                face=face,
                hair=HAIR_ADULT if stage == "adult" else HAIR_CHILD,
                outfit=outfit,
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def test_narrated_face_falls_back_to_the_bible_appearance_anchor(tmp_path):
    state, panel = _prompt_state(tmp_path, face=NARRATED_FACE, stage="adult")
    prompt = tools.panel_prompt(state, panel)
    assert NARRATED_FACE not in prompt
    assert "I remembered" not in prompt
    assert FACE_ADULT in prompt


def test_casual_outfit_prompt_stays_era_appropriate(tmp_path):
    state, panel = _prompt_state(
        tmp_path,
        outfit=CASUAL,
        era=ERA,
        stage="child",
        timeline="past",
    )
    prompt = tools.panel_prompt(state, panel)
    assert CASUAL in prompt
    assert ERA in prompt
    lowered = prompt.casefold()
    assert "casual or athletic clothing stays era-appropriate" in lowered
    assert "modern streetwear" in lowered
