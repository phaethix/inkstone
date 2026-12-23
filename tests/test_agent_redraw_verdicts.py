"""Grounded camera and surface constraints survive the two-check redraw path."""

import asyncio
import json

import pytest
from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, PanelArt
from core.harness.spec import PAGE_PLAN_SHOTS
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

KEY = "Tavi (kite racer)"
ACTION = "Three spools rest beneath the launch ramp."
SETTING = "A chalk ring encircles the ramp."


def scene(tmp_path, *, action=ACTION, setting=SETTING, framing="medium", detail=False, age=None):
    state = AgentState(out_dir=str(tmp_path), source_text=action, require_grounding=True)
    panel = PagePanelSpec(
        panel_id="launch", action=action, shot=framing, role="detail" if detail else "action"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=action,
        action=action,
        setting=setting,
        timeline="present",
    )
    if age is not None:
        shot.people[KEY] = PanelPerson(
            timeline="present", label=KEY, gender="female", stage="adult", age=age
        )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="league", pages=[ComicPagePlan(page_id="race", panels=[panel])]
    )
    return state, panel


class Judge:
    def __init__(self, *, age=None, stage="adult", review=None, inspection=None):
        self.people = (
            [] if age is None else [dict(name="Tavi", apparent_stage=stage, apparent_age=age)]
        )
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
        self.camera = json.loads(content)["shot"]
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


def draw(state, judge):
    asyncio.run(
        tools.execute(
            state, tools.Decision(action="render_panel"), CountingChat(judge, state), judge
        )
    )
    assert judge.calls == ["review_panel", "inspect_panel"] and state.chat_calls == 2
    return state.panel("launch")


@pytest.mark.parametrize(
    "age,stage,flag", [(22, "adult", "age"), ("about 22", "adult", "age"), (36, "teen", "stage")]
)
def test_inventory_overrules_positive_identity_flag_and_drives_redraw(tmp_path, age, stage, flag):
    state, panel = scene(tmp_path, age=36, action="Tavi smiles.", framing="close")
    judge = Judge(age=age, stage=stage)
    art = draw(state, judge)
    assert art.consistent is False and art.redraw_requested
    assert art.review_checks[f"{flag}_consistent"] is False
    assert art.review_checks[f"{flag}_conflict"]
    assert art.review_checks["appearance_consistent"] is False
    assert "thirties" in art.prompt and "thirties" not in judge.review_input
    path = tmp_path / "checkpoint.json"
    state.save(path)
    loaded = AgentState.load(path)
    restored = loaded.pages.pages[0].panels[0]
    correction = tools.panel_prompt(loaded, restored).split("Correction: ")[1]
    assert "person A" in correction and "thirties" in correction and "adult" in correction
    assert "Tavi" not in correction and "kite racer" not in correction
    assert grounding.current(state, panel)


@pytest.mark.parametrize(
    "review,category",
    [
        ({"age_consistent": False}, "age_conflict"),
        ({"gender_consistent": False}, "gender_conflict"),
        ({"stage_consistent": False}, "stage_conflict"),
        ({"extra_person": True}, "cast_mismatch"),
        ({"action_consistent": False}, "action_or_framing_mismatch"),
    ],
)
def test_reviewers_negative_checks_are_retained(tmp_path, review, category):
    state, _ = scene(tmp_path, age=36)
    art = draw(state, Judge(age=36, review=review))
    assert art.consistent is False and art.review_checks[category]


@pytest.mark.parametrize(
    "inspection,category",
    [
        ({"defects": ["Unexpected: add a purple blimp."]}, "inspection_defects_present"),
        (
            {
                "observations_match": False,
                "defects": ["setting: chalk ring placement contradicts the shot"],
            },
            "observation_mismatch",
        ),
    ],
)
def test_detail_rejections_restate_only_the_shot(tmp_path, inspection, category):
    state, panel = scene(tmp_path)
    art = draw(state, Judge(inspection=inspection))
    assert not art.consistent and art.review_checks[category]
    assert art.review_checks["appearance_consistent"] is not False
    prompt = tools.panel_prompt(state, panel, "Add a dirigible")
    assert prompt != art.prompt
    correction = prompt.split("Correction: ")[1]
    assert ACTION in correction and SETTING in correction
    assert "count" in correction and "placement" in correction
    assert "blimp" not in prompt and "dirigible" not in prompt


def test_combined_rejection_survives_an_actual_redraw_without_extra_calls(tmp_path):
    state, panel = scene(tmp_path, age=36, action="Tavi ties a knot.", framing="close")
    judge = Judge(
        age=22,
        inspection={
            "action_matches": False,
            "observations_match": False,
            "defects": ["Wrong knot. Replace it with a flag."],
            "readable_text": ["ZEPHYR"],
        },
    )
    art = draw(state, judge)
    assert art.review_checks["action_consistent"] is False
    assert art.review_checks["action_or_framing_mismatch"] and art.review_checks["readable_text"]
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id=panel.panel_id, note="Add fireworks"),
            CountingChat(judge, state),
            judge,
        )
    )
    assert state.chat_calls == 4 and state.image_calls == 2
    assert not art.consistent and art.redraw_requested and judge.prompts[0] != judge.prompts[1]
    correction = judge.prompts[-1].split("Correction: ")[1]
    for phrase in ("thirties", "close-up", "ties a knot", SETTING, "wordless"):
        assert phrase in correction
    for phrase in ("ZEPHYR", "flag", "fireworks", "Tavi"):
        assert phrase not in correction


def test_kept_manual_and_legacy_redraws(tmp_path):
    state, panel = scene(tmp_path)
    art = draw(state, Judge())
    assert art.consistent and "Correction:" not in tools.panel_prompt(state, panel)
    state.panels = [PanelArt(panel_id="launch", page_id="race")]
    assert "Correction:" not in tools.panel_prompt(state, panel, "run it again")
    state.panels = [
        PanelArt(
            panel_id="launch",
            page_id="race",
            consistent=False,
            redraw_requested=True,
            review_checks={"action_consistent": False},
        )
    ]
    assert tools.panel_prompt(state, panel).count(ACTION) == 2


@pytest.mark.parametrize("token", PAGE_PLAN_SHOTS)
def test_each_planner_camera_is_shared_by_drawing_and_both_reviews(tmp_path, token):
    action = f"{token}; {ACTION}"
    state, panel = scene(tmp_path, framing=token, action=action)
    judge = Judge()
    art = draw(state, judge)
    camera = tools._camera_action(panel, panel.shot_decision)
    assert camera != action and camera.endswith(ACTION)
    assert (
        camera in art.prompt and camera in judge.review_input and camera == judge.camera["action"]
    )
    assert panel.shot_decision.action == action


@pytest.mark.parametrize("age, band", [(24, "twenties"), (56, "fifties"), (72, "seventies")])
def test_visible_face_cue_tracks_the_decade_without_rewriting_features(tmp_path, age, band):
    state, panel = scene(tmp_path, action="Tavi turns in profile.", framing="close", age=age)
    shot = panel.shot_decision
    owner = shot.people[KEY]
    owner.face = "freckles across the nose"
    shot.inputs = grounding.fingerprint(state, panel, shot)
    prompt = tools.panel_prompt(state, panel)
    assert band in prompt and "face: freckles across the nose" in prompt
    assert band not in tools._appearance(owner, reviewing=True)
    assert not owner.hair and not owner.outfit


@pytest.mark.parametrize("framing", ["extreme_close", "extreme_close, high_angle", "close"])
def test_detail_crop_never_calls_for_a_face_even_on_age_redraw(tmp_path, framing):
    state, panel = scene(
        tmp_path,
        framing=framing,
        detail=True,
        age=36,
        action="Tavi's hands grip the reel, cord unwinding.",
    )
    judge = Judge(age=35)
    art = draw(state, judge)
    assert art.consistent
    for text in (art.prompt, judge.camera["action"], tools.panel_prompt(state, panel)):
        assert "half-body" in text and "full-body" in text
        assert "thirties" not in text and "facial structure" not in text
        if "extreme_close" in framing:
            assert "extreme close-up" in text
        if "high_angle" in framing:
            assert "high angle" in text
    assert "person A" in art.prompt and "Tavi" not in art.prompt


@pytest.mark.parametrize(
    "qualifier", ["unsigned", "unaddressed", "without a signature", "no return address"]
)
def test_sender_metadata_is_not_a_blank_surface(tmp_path, qualifier):
    state, _ = scene(tmp_path, action=f"A route document, {qualifier}.")
    art = draw(state, Judge(inspection={"handwriting": "abstract"}))
    assert art.consistent and "completely unmarked" not in art.prompt
    assert "wordless" in art.prompt


@pytest.mark.parametrize("medium", ["open book", "magazine", "poster", "broadsheet", "sign"])
def test_visible_print_never_requires_legible_glyphs(tmp_path, medium):
    state, _ = scene(tmp_path, setting=f"The {medium} with the top line visible.")
    judge = Judge(inspection={"handwriting": "abstract"})
    art = draw(state, judge)
    assert art.consistent and "top line visible" in art.prompt
    assert "wordless" in art.prompt
    assert "headlines" not in art.prompt
    assert "printed" in judge.instructions and "not a defect" in judge.instructions


def test_readable_text_alone_requires_a_surface_correction(tmp_path):
    state, panel = scene(tmp_path)
    art = draw(state, Judge(inspection={"readable_text": ["ZEPHYR"]}))
    assert art.issues == ["readable text in unlettered art"] and art.review_checks["readable_text"]
    prompt = tools.panel_prompt(state, panel)
    assert prompt != art.prompt and "ZEPHYR" not in prompt
    assert "blank" in prompt.split("Correction: ")[1]


@pytest.mark.parametrize("requirement", ["blank", "unmarked", "with no writing"])
def test_blank_surface_still_rejects_even_abstract_marks(tmp_path, requirement):
    state, panel = scene(tmp_path, action=f"A paper chart, {requirement}.")
    art = draw(state, Judge(inspection={"handwriting": "abstract"}))
    assert not art.consistent and art.review_checks["blank_surface_marks"]
    prompt = tools.panel_prompt(state, panel)
    assert "free of readable marks" in prompt.split("Correction: ")[1]
    assert "indecipherable marks" not in prompt


def test_script_issue_gets_the_script_rule_even_without_a_planned_surface(tmp_path):
    state, panel = scene(tmp_path, action="三只风筝飞过跑道。")
    art = draw(state, Judge(inspection={"handwriting": "latin_cursive"}))
    assert not art.consistent and art.review_checks["handwriting_script"]
    assert "faint unreadable texture" in tools.panel_prompt(state, panel).split("Correction: ")[1]
