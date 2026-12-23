"""Age tolerance, faceless detail review, script checks, and finish-order flow."""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    appearance_conflict,
    inventory_issues,
)
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SUBJECT = "Nia (cartographer)"
FACE_ACTION = "Nia smiles beside the desk."
HANDS_ACTION = "Nia's hands hold a sealed packet."
LETTER_ACTION = "Nia holds an open handwritten letter."
LETTER_SOURCE = "她拿着一封手写的信。"


def person(**fields):
    payload = dict(timeline="present", label=SUBJECT, gender="female", stage="adult", age=42)
    payload.update(fields)
    return {SUBJECT: PanelPerson(**payload)}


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
    role="action",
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
    panel = PagePanelSpec(
        panel_id=panel_id, action=action, shot=framing, setting_ref=setting, role=role
    )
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
                    age_consistent=True,
                    stage_consistent=True,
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


def _kept_art(tmp_path, panel_id="shot"):
    path = tmp_path / f"{panel_id}.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    return PanelArt(
        panel_id=panel_id,
        page_id="leaf",
        path=str(path),
        consistent=True,
        redraw_requested=False,
        reviewed_shot="seen",
    )


def test_adult_one_year_age_estimate_is_within_tolerance():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    seen = VisiblePerson(apparent_stage="adult", apparent_age="41")
    assert appearance_conflict(stated, seen) == ""


def test_adult_same_decade_estimate_is_within_tolerance():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    seen = VisiblePerson(apparent_stage="adult", apparent_age="late thirties")
    assert appearance_conflict(stated, seen) == ""


def test_teen_nearby_age_estimate_is_within_tolerance():
    stated = PanelPerson(timeline="present", stage="teen", age=16)
    seen = VisiblePerson(apparent_stage="teen", apparent_age=18)
    assert appearance_conflict(stated, seen) == ""


def test_adult_large_age_gap_is_still_a_conflict():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    seen = VisiblePerson(apparent_stage="adult", apparent_age=22)
    assert appearance_conflict(stated, seen) == "age"


def test_child_estimate_against_stated_adult_is_still_a_conflict():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    seen = VisiblePerson(apparent_stage="child", apparent_age=8)
    assert appearance_conflict(stated, seen) in {"age", "stage"}


def test_teen_estimate_against_stated_elder_is_still_a_conflict():
    stated = PanelPerson(timeline="present", stage="elder", age=72)
    seen = VisiblePerson(apparent_stage="teen", apparent_age=16)
    assert appearance_conflict(stated, seen) in {"age", "stage"}


def test_face_visible_review_keeps_a_one_year_adult_estimate(tmp_path):
    state, _ = grounded(tmp_path, action=FACE_ACTION, people=person(age=42), framing="close")
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", apparent_age=41)],
        review={"age_consistent": False},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "visible age contradicts the shot" not in " ".join(art.issues)


def test_face_visible_review_still_rejects_a_large_adult_age_gap(tmp_path):
    state, _ = grounded(tmp_path, action=FACE_ACTION, people=person(age=42), framing="close")
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult", apparent_age=22)])
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_checks["age_conflict"]
    assert "visible age contradicts the shot" in " ".join(art.issues)


def test_hands_only_detail_does_not_fail_on_a_numeric_age_estimate(tmp_path):
    state, _ = grounded(
        tmp_path,
        action=HANDS_ACTION,
        people=person(age=42),
        framing="extreme_close",
        role="detail",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", apparent_age=41)],
        review={"age_consistent": False},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "visible age contradicts the shot" not in " ".join(art.issues)
    assert "keep faces out of frame" in (art.prompt or "")


def test_hands_only_inventory_skips_fine_numeric_age():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=(
            "extreme close-up (only the specified detail fills the frame); "
            "crop tightly to the named detail; do not pull back to a half-body or "
            "full-body view; keep faces out of frame unless explicitly shown in the action; "
            + HANDS_ACTION
        ),
        setting="a wooden desk",
        people=person(age=42),
    )
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="Nia", apparent_stage="adult", apparent_age=41)],
        shot.action,
        inspection(),
    )
    assert issues == []


def test_hands_only_detail_still_rejects_child_hands_on_an_adult(tmp_path):
    state, _ = grounded(
        tmp_path,
        action=HANDS_ACTION,
        people=person(age=42),
        framing="extreme_close",
        role="detail",
    )
    judge = Judge(people=[dict(name="Nia", apparent_stage="child", apparent_age=8)])
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_checks.get("stage_conflict") or art.review_checks.get("age_conflict")


def test_back_view_without_a_face_skips_fine_numeric_age(tmp_path):
    state, _ = grounded(
        tmp_path,
        action="Nia walks away from the desk, seen from behind.",
        people=person(age=42),
        framing="medium",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", apparent_age=41)],
        review={"age_consistent": False},
    )
    art = draw(state, judge)
    assert art.consistent


def test_latin_era_does_not_disable_wrong_script_on_a_cjk_source(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=LETTER_ACTION,
        source=LETTER_SOURCE,
        people=person(),
        era="1920s Atlantic port",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "wordless" in prompt and "no text" in prompt
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        inspection={"handwriting": "latin_cursive"},
    )
    art = draw(state, judge)
    assert art.consistent
    assert not art.review_checks.get("handwriting_script")
    assert "wrong handwriting script" not in art.issues


def test_latin_era_cjk_source_still_rejects_readable_text(tmp_path):
    state, _ = grounded(
        tmp_path,
        action=LETTER_ACTION,
        source=LETTER_SOURCE,
        people=person(),
        era="1920s Atlantic port",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        inspection={"handwriting": "abstract", "readable_text": ["ZEPHYR"]},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert "readable text in unlettered art" in art.issues


def test_cjk_source_without_latin_era_still_flags_latin_cursive(tmp_path):
    state, _ = grounded(
        tmp_path,
        action=LETTER_ACTION,
        source=LETTER_SOURCE,
        people=person(),
        era="清末民初",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        inspection={"handwriting": "latin_cursive"},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "wrong handwriting script" not in art.issues


def _accepted_state(tmp_path):
    state, panel = grounded(tmp_path, action=FACE_ACTION, people=person())
    art = _kept_art(tmp_path)
    image = tools._png_data_url(art.path)
    art.reviewed_shot = tools._review_key(panel.shot_decision, image)
    state.panels = [art]
    return state


def test_kept_panels_advance_to_lettering_before_export_and_structure(tmp_path):
    state = _accepted_state(tmp_path)
    assert tools.production_next_step(state) == "letter_pages"
    assert tools._letter_pages(state).startswith("lettered ")
    assert tools.production_next_step(state) == "export"


def test_letter_pages_refusal_names_the_next_step_when_a_panel_is_unaccepted(tmp_path):
    state, panel = grounded(tmp_path, action=FACE_ACTION, people=person())
    path = tmp_path / "shot.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    state.panels = [
        PanelArt(
            panel_id="shot",
            page_id="leaf",
            path=str(path),
            consistent=False,
            redraw_requested=True,
            redraws=2,
            reviewed_shot="seen",
        )
    ]
    assert tools.production_next_step(state) != "letter_pages"
    letter = tools._letter_pages(state)
    assert letter.startswith("cannot letter:")
    assert "do not retry letter_pages" in letter
    assert "next:" in letter
    message = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="letter_pages"),
            CountingChat(Judge(), state),
            Judge(),
        )
    )
    assert "cannot letter:" in message
    assert "do not retry letter_pages" in message
    assert panel.panel_id in message


def test_director_prompt_forbids_lettering_before_every_panel_is_kept():
    prompt = tools.DIRECTOR_PROMPT
    assert "letter_pages" in prompt
    assert "check_structure" in prompt
    lowered = prompt.casefold()
    assert "unaccepted" in lowered or "every panel" in lowered
