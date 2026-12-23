"""General prompt, grounding, script and budget rules for panel production."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import inspect_panel
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SUBJECT = "Nia (cartographer)"
COT = "The child lies on the cot with hands folded; four lamps burn at the corners of the cot."
POSE = "medium; Nia: lies on the cot, hands folded"
STYLE = (
    "ink comic, Period-accurate harbor-town wardrobe: long coats, waistcoats, "
    "bowler hats, wool scarves, no modern clothing"
)


def grounded(
    tmp_path,
    *,
    action,
    source=None,
    people=None,
    setting="a wooden desk",
    framing="medium",
    panel_id="shot",
    style="",
):
    source = source or action
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        style_guide=style,
        chat_budget=40,
        image_budget=8,
        max_redraws=2,
    )
    panel = PagePanelSpec(panel_id=panel_id, action=action, shot=framing)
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


def owner(**fields):
    payload = dict(timeline="present", label=SUBJECT, gender="female", stage="adult")
    payload.update(fields)
    return {SUBJECT: PanelPerson(**payload)}


class Judge:
    def __init__(self, *, people=None, review=None, inspection=None):
        self.people = people if people is not None else []
        self.review = review or {}
        self.inspection = inspection or {}
        self.calls = []
        self.prompts = []
        self.camera = {}
        self.review_input = ""
        self.instructions = ""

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
            state,
            tools.Decision(action="render_panel", panel_id=panel_id),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def test_blocking_keeps_counted_source_props_in_the_grounded_setting(tmp_path):
    source = COT
    people = [
        dict(
            name="Nia",
            seen=1,
            life=[dict(at=1, timeline="present", period="depicted", age=None)],
            blocking=[dict(at=1, span="lies on the cot"), dict(at=1, span="hands folded")],
        )
    ]

    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    visual_action="Nia lies on the cot with hands folded.",
                    setting="a small room",
                    binding={"subjects": [{"name": "Nia"}]},
                )
            elif name == "stage_shots":
                row = {"people": people}
            else:
                assert name == "describe_shots"
                row = {"facts": []}
            return {"shots": [{"panel_id": "drift", **row}]}

    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panel = PagePanelSpec(panel_id="drift", action="Close on the folded hands.", shot="medium")
    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    shot = panel.shot_decision
    framed = f"{shot.action} {shot.setting}"
    prompt = tools.panel_prompt(state, panel)
    assert shot.complete
    assert "four lamps" in framed and "four lamps" in prompt
    assert "corners of the cot" in framed or "corners" in prompt


def test_review_does_not_reject_a_prop_omitted_from_the_grounded_view(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=POSE,
        source=COT,
        setting="a small room",
        people=owner(stage="child"),
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="child", outfit="a pale shirt")],
        review={"visible_action": POSE},
        inspection={
            "action_matches": False,
            "observations_match": False,
            "defects": [
                "The shot requires four lamps at the corners of the cot, "
                "but the image shows a single lamp on a side table."
            ],
        },
    )
    art = draw(state, judge)
    assert "source_beat" not in judge.camera
    assert "four lamps" not in f"{judge.camera.get('action', '')} {judge.camera.get('setting', '')}"
    assert art.consistent
    assert not any("four lamps" in issue for issue in art.issues)


def test_stated_outfit_is_not_overridden_by_a_style_guide_wardrobe_list(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia lies on the cot in a pale shirt.",
        setting="a small bedroom",
        people=owner(outfit="a pale shirt", stage="child"),
        style=STYLE,
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "pale shirt" in prompt
    assert "waistcoat" not in prompt and "bowler" not in prompt
    assert "stated outfit" in prompt or "exactly as written" in prompt


def test_indoor_prompt_does_not_offer_outdoor_hats_from_the_style_guide(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia sits indoors reading a blank sheet.",
        setting="an indoor study",
        people=owner(),
        style=STYLE,
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "bowler" not in prompt and "wardrobe:" not in prompt


def ground_action(tmp_path, source, action, visual_action):
    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    visual_action=visual_action,
                    setting="a desk",
                    binding={"subjects": [{"name": "Nia"}]},
                )
            elif name == "stage_shots":
                row = {
                    "people": [
                        dict(
                            name="Nia",
                            seen=1,
                            life=[dict(at=1, timeline="present", period="depicted", age=None)],
                            blocking=[],
                        )
                    ]
                }
            else:
                row = {"facts": []}
            return {"shots": [{"panel_id": "drift", **row}]}

    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panel = PagePanelSpec(panel_id="drift", action=action, shot="close")
    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    return panel.shot_decision


def test_rewritten_action_cannot_invent_an_ungrounded_mouth_origin(tmp_path):
    source = "Nia撕开纸袋，散页落到掌心。"
    planner = "She tears the packet open; loose sheets spill into her hands."
    rewritten = "她撕开纸袋；散页从口中涌出，落到掌心。"
    shot = ground_action(tmp_path, source, planner, rewritten)
    assert shot.complete
    assert "口中" not in shot.action and "mouth" not in shot.action.casefold()
    assert "掌心" in shot.action or "hands" in shot.action.casefold()


def test_faithful_translated_action_is_kept(tmp_path):
    source = "Nia撕开纸袋，散页落到掌心。"
    planner = "She tears the packet open; loose sheets spill into her hands."
    rewritten = "她撕开纸袋；散页落到掌心。"
    shot = ground_action(tmp_path, source, planner, rewritten)
    assert shot.action == rewritten


def test_indecipherable_cjk_marks_are_not_readable_text_or_latin(tmp_path):
    action = "An open handwritten manuscript; Nia's hand hovers above the first line."
    state, panel = grounded(
        tmp_path,
        action=action,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={
            "visible_action": "manuscript filled with dense indecipherable CJK-style brush marks",
            "latin_handwriting": True,
            "readable_text": ["dense indecipherable marks"],
            "note": "The pages show dense, indecipherable handwriting-style marks.",
        },
        inspection={
            "handwriting": "cjk",
            "readable_text": ["dense indecipherable marks"],
            "defects": [
                "dense, indecipherable handwriting-style marks that read as illegible lettering"
            ],
        },
    )
    art = draw(state, judge)
    assert art.consistent
    assert "readable text in unlettered art" not in art.issues
    assert "wrong handwriting script" not in art.issues
    assert art.review_checks.get("latin_handwriting") is False


def test_readable_latin_words_are_still_rejected(tmp_path):
    action = "An open handwritten manuscript; Nia's hand hovers above the first line."
    state, panel = grounded(
        tmp_path,
        action=action,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        inspection={"handwriting": "abstract", "readable_text": ["ZEPHYR"]},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert "readable text in unlettered art" in art.issues


def test_indecipherable_prose_alone_does_not_clear_latin_handwriting(tmp_path):
    action = "An open handwritten manuscript; Nia's hand hovers above the first line."
    state, panel = grounded(
        tmp_path,
        action=action,
        source="砚台上摊开一册手写稿。",
        people=owner(),
        framing="close",
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult")],
        review={
            "visible_action": "manuscript filled with indecipherable looping marks",
            "latin_handwriting": True,
            "note": "The marks are indecipherable.",
        },
        inspection={},
    )
    art = draw(state, judge)
    assert art.consistent
    assert not art.review_checks.get("handwriting_script")
    assert "wrong handwriting script" not in art.issues


def test_inspect_instructions_ignore_era_when_classifying_script():
    shot = ShotDecision(
        action="An open manuscript.", setting="a harbor interior", blank_paper=False
    )
    captured = {}

    class Vision:
        async def chat_function_call(self, messages, tools, tool_choice):
            captured["prompt"] = messages[0]["content"]
            captured["shot"] = json.loads(messages[1]["content"][0]["text"])["shot"]
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
                handwriting="cjk",
            )

    asyncio.run(inspect_panel(Vision(), "data:image/png;base64,", shot, {"visible_people": []}))
    text = captured["prompt"].casefold()
    assert "source_beat" not in captured["shot"]
    assert "indecipherable" in text and "readable" in text
    assert "era" in text or "period" in text or "setting" in text


def _ready_state(tmp_path, *panel_ids, incomplete=()):
    source = "Nia waits by the desk. Nia lifts a blank sheet."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        max_redraws=2,
        image_calls=0,
        chat_calls=0,
    )
    panels = []
    for panel_id in panel_ids:
        panel = PagePanelSpec(panel_id=panel_id, action="Nia waits by the desk.", shot="medium")
        complete = panel_id not in incomplete
        shot = ShotDecision(
            grounded=True,
            complete=complete,
            source_ids=[1] if complete else [],
            source_beat=source if complete else "",
            action=panel.action,
            setting="a desk",
            timeline="present",
            disagreement="" if complete else "no supported source moment",
        )
        if complete:
            shot.inputs = grounding.fingerprint(state, panel, shot)
        panel.shot_decision = shot
        panels.append(panel)
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=panels)]
    )
    return state


def _drawn(tmp_path, panel_id, *, consistent=None, redraws=0, redraw_requested=False):
    path = tmp_path / f"{panel_id}.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    return PanelArt(
        panel_id=panel_id,
        page_id="leaf",
        path=str(path),
        consistent=consistent,
        redraws=redraws,
        redraw_requested=redraw_requested,
    )


class SilentImage:
    def __init__(self):
        self.calls = 0

    async def generate_single_image(self, prompt, **kwargs):
        self.calls += 1
        return Image.new("RGB", (24, 32), "gray")


def test_first_redraw_waits_until_other_ready_panels_are_drawn_and_reviewed(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [_drawn(tmp_path, "shot", consistent=False, redraw_requested=True)]
    image = SilentImage()
    message = asyncio.run(tools._render(state, image, "shot", "fix the pose", redraw=True))
    assert image.calls == 0
    assert "peer" in message
    assert "before redrawing" in message or "draw ready panels first" in message


def test_redraw_waits_while_another_planned_panel_is_still_incomplete(tmp_path):
    state = _ready_state(tmp_path, "shot", "gap", incomplete=("gap",))
    state.panels = [
        _drawn(tmp_path, "shot", consistent=False, redraw_requested=True),
    ]
    image = SilentImage()
    message = asyncio.run(tools._render(state, image, "shot", "fix the pose", redraw=True))
    assert image.calls == 0
    assert "gap" in message or "incomplete" in message or "review" in message


def test_second_redraw_waits_when_chat_is_needed_for_unreviewed_panels(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.chat_calls = 37
    state.panels = [
        _drawn(tmp_path, "shot", consistent=False, redraws=1, redraw_requested=True),
        _drawn(tmp_path, "peer", consistent=None),
    ]
    image = SilentImage()
    message = asyncio.run(tools._render(state, image, "shot", "fix the pose", redraw=True))
    assert image.calls == 0
    assert "peer" in message or "review" in message or "chat" in message


def test_only_remaining_panel_may_redraw_after_its_initial_review(tmp_path):
    state = _ready_state(tmp_path, "shot")
    state.panels = [_drawn(tmp_path, "shot", consistent=False, redraw_requested=True)]
    image = SilentImage()
    message = asyncio.run(tools._render(state, image, "shot", "fix the pose", redraw=True))
    assert image.calls == 1
    assert state.panel("shot").redraws == 1
    assert "unreviewed" in message
