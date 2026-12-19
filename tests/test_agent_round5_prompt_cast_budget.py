"""Outdoor prompts, public-crowd review, joint cast, framing and chat headroom."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.panel_scene import drawing_references
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SUBJECT = "Nia (cartographer)"
PEER = "Oren (courier)"
PLATFORM = "an outdoor railway platform"
DINING = "We eat together at a small eatery."
DINING_ZH = "我们一起吃饭。"
LETTER_BEAT = "Nia leans back in the armchair and picks up the sealed letter."


def person(name, seen=1, blocking=None):
    return dict(
        name=name,
        seen=seen,
        life=[dict(at=seen, timeline="present", period="depicted", age=None)],
        blocking=blocking or [],
    )


def owner(name=SUBJECT, **fields):
    payload = dict(timeline="present", label=name, gender="female", stage="adult")
    payload.update(fields)
    return {name: PanelPerson(**payload)}


def pair():
    return {
        SUBJECT: PanelPerson(timeline="present", label=SUBJECT, gender="female", stage="adult"),
        PEER: PanelPerson(timeline="present", label=PEER, gender="male", stage="adult"),
    }


def grounded(
    tmp_path,
    *,
    action,
    source=None,
    people=None,
    setting="a wooden desk",
    framing="medium",
    panel_id="shot",
    era="",
):
    source = source or action
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        max_redraws=2,
        era=era,
    )
    panel = PagePanelSpec(panel_id=panel_id, action=action, shot=framing, setting_ref=setting)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting=setting,
        timeline="present",
        people=people or {},
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def inspection(**overrides):
    payload = dict(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    payload.update(overrides)
    return PixelInspection(**payload)


class Judge:
    def __init__(self, *, people=None, review=None, inspection=None):
        self.people = people if people is not None else []
        self.review = review or {}
        self.inspection = inspection or {}
        self.calls = []
        self.prompts = []

    async def generate_single_image(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        self.calls.append(name)
        if name == "review_panel":
            return (
                dict(
                    consistent=True,
                    visible_people=self.people,
                    visible_action="visible",
                    action_consistent=True,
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


def draw(state, judge, panel_id="shot"):
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id=panel_id),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def test_outdoor_platform_prompt_is_not_labeled_indoor(tmp_path):
    source = "She read the letter in the bedroom. Later she waits on the platform."
    state, panel = grounded(
        tmp_path,
        action="wide shot; Nia waits on the platform",
        source=source,
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "indoor scene" not in prompt
    assert "outdoor hats" not in prompt


def test_semi_outdoor_public_settings_are_never_indoor(tmp_path):
    for setting in (
        "a station platform",
        "a narrow alley",
        "a courtyard",
        "a stone bridge",
        "月台",
        "小巷",
        "庭院",
        "桥上",
    ):
        state, panel = grounded(
            tmp_path,
            action="Nia walks through the public space.",
            source="She slept in the bedroom, then walked outside.",
            setting=setting,
            people=owner(),
        )
        prompt = tools.panel_prompt(state, panel).casefold()
        assert "indoor scene" not in prompt, setting


def test_indoor_study_prompt_still_blocks_outdoor_layers(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia sits indoors reading a blank sheet.",
        setting="an indoor study",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "indoor scene" in prompt


def test_wide_public_review_keeps_unnamed_background_passersby(tmp_path):
    action = "wide shot; Nia waits on the platform"
    state, panel = grounded(
        tmp_path,
        action=action,
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    judge = Judge(
        people=[
            dict(name="Nia", apparent_stage="adult", action="waits on the platform"),
            dict(name="unnamed", action="five unnamed men standing on the platform"),
        ],
        review={"extra_person": True, "note": "Extra offscreen persons on the platform."},
        inspection={
            "cast_supported": False,
            "people_match": False,
            "defects": ["Extra offscreen persons: five unnamed men standing on the platform"],
        },
    )
    art = draw(state, judge)
    assert art.consistent
    assert not art.redraw_requested
    assert "cast_mismatch" not in art.review_checks


def test_wide_public_review_still_rejects_a_foreground_extra(tmp_path):
    action = "wide shot; Nia waits on the platform"
    state, panel = grounded(
        tmp_path,
        action=action,
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    judge = Judge(
        people=[
            dict(name="Nia", apparent_stage="adult"),
            dict(name="unknown", action="a stranger standing beside Nia in the foreground"),
        ],
        review={"extra_person": True},
        inspection={
            "cast_supported": False,
            "people_match": False,
            "defects": ["A foreground stranger stands beside the named subject."],
        },
    )
    art = draw(state, judge)
    assert not art.consistent
    assert art.redraw_requested


def test_public_inventory_accepts_unnamed_background_when_cast_flag_is_false():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="wide shot; Nia waits on the platform",
        setting=PLATFORM,
        people=owner(),
    )
    issues = inventory_issues(
        shot,
        [
            VisiblePerson(name="Nia", apparent_stage="adult", action="waits on the platform"),
            VisiblePerson(name="unnamed", action="five unnamed men standing on the platform"),
        ],
        shot.action,
        inspection(cast_supported=False, people_match=False),
    )
    assert issues == []


def test_public_infrastructure_prompt_keeps_signs_blank(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="wide shot; Nia waits beside a timetable board",
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "unadorned" in prompt or "no text" in prompt
    assert "sign" in prompt or "timetable" in prompt or "plaque" in prompt
    assert "readable" in prompt


def test_non_cjk_era_held_sheet_uses_horizontal_illegible_lines(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia holds an open handwritten letter.",
        source="她拿着一封手写的信。",
        setting="a writing desk",
        people=owner(),
        era="1920s Atlantic port",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "wordless" in prompt and "no text" in prompt
    assert "cjk-style" not in prompt
    assert "brush strokes" not in prompt


def test_cjk_era_held_sheet_keeps_cjk_stroke_rule(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia holds an open handwritten letter.",
        source="她拿着一封手写的信。",
        setting="a writing desk",
        people=owner(),
        era="清末民初",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "wordless" in prompt and "no text" in prompt
    assert "cjk-style" not in prompt
    assert "brush strokes" not in prompt


def test_blurry_sign_texture_is_not_readable_text(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="wide shot; Nia waits beside a weathered sign",
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={"readable_text": ["blurry gibberish sign texture"]},
        inspection={"readable_text": ["unreadable weathered plaque marks"]},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "readable_text" not in art.review_checks


def test_real_readable_sign_text_is_still_rejected(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="wide shot; Nia waits beside a sign",
        setting=PLATFORM,
        framing="wide",
        people=owner(),
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        inspection={"readable_text": ["PLATFORM 4"]},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_checks.get("readable_text")


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        self.calls.append(name)
        return self.handler(name, payload, self)


def ground(tmp_path, source, panels, handler):
    chat = StageChat(handler)
    state = AgentState(out_dir=str(tmp_path), source_text=source, chat_budget=40)
    asyncio.run(grounding.ground_shots(state, panels, chat))
    return state, chat, panels


def test_joint_dining_beat_keeps_both_planned_people(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="meal",
            action="Two people eat together at a small eatery.",
            shot="medium",
            characters=["Nia", "Oren"],
        )
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id="meal",
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action="Two people eat together at a small eatery.",
                        setting="a small eatery",
                        binding={
                            "subjects": [{"name": "Nia"}, {"name": "Oren"}],
                            "narrator": "Nia",
                            "narrator_at": 1,
                            "narrator_span": "我们",
                        },
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "meal",
                        "people": [person("Nia"), person("Oren")],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded_panels = ground(tmp_path, DINING_ZH, panels, handler)
    shot = grounded_panels[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {"Nia", "Oren"}


def test_joint_english_presence_keeps_both_planned_people(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="meal",
            action="Two people eat together at a small eatery.",
            shot="medium",
            characters=["Nia", "Oren"],
        )
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id="meal",
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action="Two people eat together at a small eatery.",
                        setting="a small eatery",
                        binding={"subjects": [{"name": "Nia"}, {"name": "Oren"}]},
                    )
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": "meal", "people": [person("Nia"), person("Oren")]}]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded_panels = ground(tmp_path, DINING, panels, handler)
    shot = grounded_panels[0].shot_decision
    assert set(shot.people) == {"Nia", "Oren"}


def test_offscreen_writer_is_still_dropped_on_a_letter_beat(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="letter",
            action="Close on the open letter; the writer's voice narrates.",
            shot="close",
            characters=["Mira"],
        )
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id="letter",
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=LETTER_BEAT,
                        setting="an indoor room",
                        binding={"subjects": [{"name": "Nia"}, {"name": "Mira"}]},
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "letter",
                        "people": [
                            person("Nia", blocking=[dict(at=1, span="leans back")]),
                            person("Mira"),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded_panels = ground(tmp_path, LETTER_BEAT, panels, handler)
    shot = grounded_panels[0].shot_decision
    assert list(shot.people) == ["Nia"]
    assert "Mira" not in shot.action


def test_multi_person_full_action_is_not_extreme_close(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Two people eat together at a small eatery.",
        source=DINING,
        setting="a small eatery",
        framing="extreme_close",
        people=pair(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "extreme close-up" not in prompt
    assert "keep faces out of frame" not in prompt
    assert "person a" in prompt and "person b" in prompt


def test_redraw_face_and_shoulders_note_updates_extreme_close(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia looks up from the table.",
        setting="a small eatery",
        framing="extreme_close",
        people=owner(),
    )
    path = tmp_path / "shot.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    state.panels = [
        PanelArt(
            panel_id="shot",
            page_id="leaf",
            path=str(path),
            consistent=False,
            redraw_requested=True,
            redraws=0,
            reviewed_shot="seen",
        )
    ]
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(
                action="redraw_panel",
                panel_id="shot",
                note="show face and shoulders",
            ),
            CountingChat(judge, state),
            judge,
        )
    )
    prompt = (state.panel("shot").prompt or "").casefold()
    assert "extreme close-up" not in prompt
    assert "keep faces out of frame" not in prompt
    assert "close" in panel.shot or panel.shot == "close"


def test_role_alias_does_not_rewrite_quoted_narrative_prose(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia waits.",
        bible={SUBJECT: BibleCharacter(name=SUBJECT, aliases=["friend", "朋友"])},
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        people=owner(),
        action="「你的朋友既不离开，也不走近」 Nia stands at the door.",
        setting="a doorway",
    )
    _tags, neutral = drawing_references(state, shot)
    rewritten = neutral(shot.action)
    assert "你的朋友既不离开" in rewritten
    assert "person A既不" not in rewritten
    assert "person A stands" in rewritten or "person A" in rewritten


def test_distinctive_name_is_still_replaced_in_action_prose(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="Nia waits.")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        people=owner(),
        action="Nia stands at the door.",
        setting="a doorway",
    )
    _tags, neutral = drawing_references(state, shot)
    assert "Nia" not in neutral(shot.action)
    assert "person A" in neutral(shot.action)


def _ready_state(tmp_path, *panel_ids):
    source = "Nia waits by the desk. Nia lifts a blank sheet."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        max_redraws=2,
    )
    panels = []
    for panel_id in panel_ids:
        panel = PagePanelSpec(panel_id=panel_id, action="Nia waits by the desk.", shot="medium")
        shot = ShotDecision(
            grounded=True,
            complete=True,
            source_ids=[1],
            source_beat=source,
            action=panel.action,
            setting="a desk",
            timeline="present",
            people=owner(),
        )
        shot.inputs = grounding.fingerprint(state, panel, shot)
        panel.shot_decision = shot
        panels.append(panel)
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    return state


def test_unknown_panel_id_draws_the_pending_panel(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    message = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id="ZZ"),
            CountingChat(judge, state),
            judge,
        )
    )
    assert "unknown panel" not in message
    assert state.panel("shot") and state.panel("shot").path


def test_clean_first_draws_chain_without_an_extra_director_review(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id="shot"),
            CountingChat(judge, state),
            judge,
        )
    )
    assert state.panel("shot") and state.panel("shot").consistent
    assert state.panel("peer") and state.panel("peer").path
    assert state.panel("peer").consistent
    assert judge.calls == ["review_panel", "inspect_panel", "review_panel", "inspect_panel"]
    assert state.chat_calls == 4


def test_already_reviewed_clean_panel_does_not_spend_another_review(tmp_path):
    state = _ready_state(tmp_path, "shot")
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    draw(state, judge)
    before = list(judge.calls)
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="review_panel", panel_id="shot"),
            CountingChat(judge, state),
            judge,
        )
    )
    assert judge.calls == before
