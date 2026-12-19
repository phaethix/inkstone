"""General surface, body-part, staged-figure and handwriting-script rules."""

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, VisiblePerson, inspect_panel, inventory_issues
from core.agent.state import AgentState
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

WRITER = "Nia (cartographer)"
WRITTEN = "Tight on the top of a handwritten note with shaky marks; a thumb holds the page corner."
BLANK_AND_MARKS = (
    "Close on the top of a note, the page is blank; a thumb holds the corner, "
    "the page shows only indecipherable handwritten marks."
)
FIGURE = (
    "Close on Nia's face at a round glass pane; "
    "a blurred moving figure is visible through the glass."
)
MANUSCRIPT = "An open handwritten manuscript; Nia's hand hovers above the first line."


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
    blank_paper=False,
    setting="a wooden desk",
    framing="extreme_close",
):
    source = source or action
    state = AgentState(out_dir=str(tmp_path), source_text=source, require_grounding=True)
    panel = PagePanelSpec(panel_id="shot", action=action, shot=framing)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting=setting,
        timeline="present",
        blank_paper=blank_paper,
        people=people or {},
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def owner(**fields):
    payload = dict(timeline="present", label=WRITER, gender="female", stage="adult", focus="hand")
    payload.update(fields)
    return {WRITER: PanelPerson(**payload)}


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
        content = messages[1]["content"][0]["text"]
        if name == "review_panel":
            self.review_input = content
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


def draw(state, judge, panel_id="shot"):
    asyncio.run(
        tools.execute(
            state, tools.Decision(action="render_panel"), CountingChat(judge, state), judge
        )
    )
    return state.panel(panel_id)


def test_handwritten_page_is_not_also_a_required_blank_surface(tmp_path):
    state, panel = grounded(tmp_path, action=BLANK_AND_MARKS, blank_paper=True)
    prompt = tools.panel_prompt(state, panel)
    assert "completely unmarked" not in prompt
    assert "indecipherable marks" in prompt
    assert "blank" not in panel.shot_decision.action or "handwritten" in prompt


def test_blank_chart_still_requires_an_unmarked_surface(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="A paper chart, blank.",
        source="The chart was blank.",
        blank_paper=True,
        framing="medium",
    )
    prompt = tools.panel_prompt(state, panel)
    assert "completely unmarked" in prompt
    assert "indecipherable marks" not in prompt


def test_written_surface_review_does_not_flag_blank_marks(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=BLANK_AND_MARKS,
        blank_paper=True,
        people=owner(),
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", action="thumb holding the page")],
        review={"visible_action": WRITTEN, "latin_handwriting": False},
        inspection={"handwriting": "abstract"},
    )
    art = draw(state, judge)
    assert art.consistent and not art.review_checks.get("blank_surface_marks")
    assert judge.camera["blank_paper"] is False


def test_redraw_of_handwritten_page_does_not_demand_blank_or_empty_frame(tmp_path):
    state, panel = grounded(tmp_path, action=BLANK_AND_MARKS, blank_paper=True)
    judge = Judge(
        review={"visible_action": "a blank sheet with no marks", "visible_people": []},
        inspection={
            "action_matches": False,
            "observations_match": False,
            "handwriting": "abstract",
            "defects": ["required marks and a thumb are missing"],
        },
    )
    art = draw(state, judge)
    assert not art.consistent
    prompt = tools.panel_prompt(state, panel)
    correction = prompt.split("Correction: ")[1]
    assert "completely unmarked" not in correction
    assert "free of people" not in correction
    assert "scenery only" not in prompt


def test_body_part_action_is_not_prompted_as_scenery(tmp_path):
    state, panel = grounded(tmp_path, action=WRITTEN)
    prompt = tools.panel_prompt(state, panel)
    assert "scenery only" not in prompt
    assert "no people in the image" not in prompt
    assert "thumb" in prompt


def test_review_inventories_a_required_body_part_when_cast_was_empty(tmp_path):
    state, panel = grounded(tmp_path, action=WRITTEN)
    judge = Judge(
        people=[],
        review={"visible_action": "a hand holds a blank sheet with no writing or marks"},
        inspection={"handwriting": None, "action_matches": True, "observations_match": True},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_visible_people == []
    joined = " ".join(art.issues).casefold()
    assert "body" in joined or "hand" in joined or "person" in joined


def test_review_accepts_the_required_hand_without_calling_it_an_extra(tmp_path):
    state, panel = grounded(tmp_path, action=WRITTEN)
    judge = Judge(
        people=[
            dict(name="unknown", action="thumb holding the page corner", apparent_stage="adult")
        ],
        review={"visible_action": WRITTEN},
        inspection={"handwriting": "abstract", "people_match": False},
    )
    art = draw(state, judge)
    assert art.consistent
    assert not art.review_checks.get("cast_mismatch")


def ground_note(tmp_path, *, visual_action, blank_paper, subjects, source, action):
    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    binding={"subjects": [{"name": n} for n in subjects]},
                    blank_paper=blank_paper,
                    visual_action=visual_action,
                )
            elif name == "stage_shots":
                row = {
                    "people": [
                        dict(
                            name=n,
                            seen=1,
                            focus="thumb" if "thumb" in visual_action else "",
                            life=[dict(at=1, timeline="present", period="depicted", age=None)],
                        )
                        for n in subjects
                    ]
                }
            else:
                assert name == "describe_shots"
                row = {"facts": []}
            return {"shots": [{"panel_id": "note", **row}]}

    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panel = PagePanelSpec(panel_id="note", action=action, shot="extreme_close")
    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    return panel.shot_decision


def test_grounding_does_not_mark_handwritten_source_as_blank(tmp_path):
    source = "The handwritten note shook across the page while a thumb held the corner."
    shot = ground_note(
        tmp_path,
        source=source,
        action="Tight on the handwritten note.",
        visual_action=BLANK_AND_MARKS,
        blank_paper=True,
        subjects=["Nia"],
    )
    assert shot.complete
    assert shot.blank_paper is False
    assert "blank" not in shot.action.casefold() or "handwritten" in shot.action.casefold()


def test_grounding_rejects_scenery_binding_when_a_thumb_is_in_frame(tmp_path):
    source = "A thumb held the corner of the handwritten note."
    shot = ground_note(
        tmp_path,
        source=source,
        action=WRITTEN,
        visual_action=WRITTEN,
        blank_paper=False,
        subjects=[],
    )
    assert not shot.complete
    assert shot.disagreement


def test_prompt_does_not_forbid_an_action_staged_figure(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=FIGURE,
        people=owner(focus=""),
        framing="close",
        setting="a doorway",
    )
    prompt = tools.panel_prompt(state, panel)
    assert "the only people in the image are: person A" not in prompt
    assert "person A" in prompt
    lowered = prompt.casefold()
    assert "figure" in lowered or "stages" in lowered


def test_redraw_allows_the_action_staged_figure(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=FIGURE,
        people=owner(focus=""),
        framing="close",
    )
    judge = Judge(
        people=[
            dict(name="Nia", apparent_stage="adult"),
            dict(name="unknown", action="blurred figure through the glass"),
        ],
        inspection={"people_match": False},
    )
    art = draw(state, judge)
    prompt = tools.panel_prompt(state, panel)
    if art.redraw_requested:
        correction = prompt.split("Correction: ")[1]
        assert "no others" not in correction or "stages" in correction
    assert "show exactly the specified people once each, no others" not in prompt or (
        "figure" in prompt.casefold()
    )


def named_shot():
    return ShotDecision(
        grounded=True,
        complete=True,
        action=FIGURE,
        people=owner(focus=""),
    )


def test_inventory_allows_action_staged_figure_and_ignores_reflection():
    shot = named_shot()
    people = [
        VisiblePerson(name="Nia", apparent_stage="adult", action="face at the glass"),
        VisiblePerson(name="unknown", action="blurred moving figure through the glass"),
        VisiblePerson(name="unknown", action="faint reflection on the circular glass"),
    ]
    issues = inventory_issues(
        shot,
        people,
        FIGURE,
        inspection(people_match=False),
    )
    assert issues == []


def test_inventory_still_rejects_a_missing_named_person():
    shot = named_shot()
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="unknown", action="blurred moving figure through the glass")],
        FIGURE,
        inspection(),
    )
    assert any("inventory" in issue or "depicted" in issue for issue in issues)


def test_inventory_still_rejects_an_unrequested_extra_person():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="Close on Nia's face at the glass.",
        people=owner(focus=""),
    )
    issues = inventory_issues(
        shot,
        [
            VisiblePerson(name="Nia", apparent_stage="adult"),
            VisiblePerson(name="unknown", action="a second fully visible stranger"),
        ],
        "Close on Nia's face at the glass.",
        inspection(people_match=False),
    )
    assert issues


def test_cjk_inspection_overrides_a_latin_first_pass(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=MANUSCRIPT,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", action="hand above the manuscript")],
        review={
            "visible_action": "open manuscript with dense CJK-style brush marks",
            "latin_handwriting": True,
        },
        inspection={"handwriting": "cjk"},
    )
    art = draw(state, judge)
    assert art.consistent
    assert art.review_checks.get("latin_handwriting") is False
    assert "wrong handwriting script" not in art.issues


def test_abstract_inspection_overrides_a_latin_first_pass(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=MANUSCRIPT,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={"visible_action": MANUSCRIPT, "latin_handwriting": True},
        inspection={"handwriting": "abstract"},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "wrong handwriting script" not in art.issues


def test_uncertain_inspection_does_not_keep_latin_when_marks_are_cjk(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=MANUSCRIPT,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={
            "visible_action": "manuscript filled with CJK-style brush strokes, not Latin cursive",
            "latin_handwriting": True,
            "note": "The marks are Chinese-style strokes.",
        },
        inspection={},
    )
    art = draw(state, judge)
    assert art.consistent
    assert "wrong handwriting script" not in " ".join(art.issues)


def test_recognizable_latin_cursive_is_still_rejected(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=MANUSCRIPT,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={"visible_action": MANUSCRIPT, "latin_handwriting": False},
        inspection={"handwriting": "latin_cursive"},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_checks["handwriting_script"]
    assert "wrong handwriting script" in art.issues


def test_inspect_instructions_classify_cjk_without_using_era():
    shot = ShotDecision(action=MANUSCRIPT, setting="Vienna interior", blank_paper=False)
    captured = {}

    class Vision:
        async def chat_function_call(self, messages, tools, tool_choice):
            captured["prompt"] = messages[0]["content"]
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
                handwriting="cjk",
            )

    result = asyncio.run(
        inspect_panel(Vision(), "data:image/png;base64,", shot, {"visible_people": []})
    )
    text = captured["prompt"].casefold()
    assert result.handwriting == "cjk"
    assert "cjk" in text and "latin_cursive" in text
    assert "era" in text or "setting" in text or "period" in text
    assert "reflection" in text
