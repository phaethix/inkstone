"""General wide-shot, blocking, inventory, script and chat-order rules."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SUBJECT = "Nia (cartographer)"
WIDE_ACTION = "extreme wide shot; Nia reads a folded paper in the concourse"
WIDE_SETTING = "a public railway concourse"
POSE = "Nia stands at the doorway holding a folded paper."
TRAIT_SOURCE = (
    "Nia is not yet grown and slight while her guardian always wears mourning clothes; "
    "Nia stands at the doorway holding a folded paper."
)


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


def wide_shot():
    return ShotDecision(
        grounded=True,
        complete=True,
        action=WIDE_ACTION,
        setting=WIDE_SETTING,
        people=owner(),
    )


def test_wide_public_prompt_allows_distant_atmosphere_without_losing_named_cast(tmp_path):
    state, panel = grounded(
        tmp_path,
        action=WIDE_ACTION,
        setting=WIDE_SETTING,
        framing="extreme_wide",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "person a" in prompt
    assert "the only people in the image are" not in prompt
    assert "distant" in prompt and "background" in prompt
    assert "foreground" in prompt or "focal" in prompt


def test_indoor_medium_prompt_still_limits_the_named_cast(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia sits at the desk.",
        setting="an indoor study",
        framing="medium",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are" in prompt


def test_wide_public_inventory_ignores_distant_anonymous_atmosphere():
    issues = inventory_issues(
        wide_shot(),
        [
            VisiblePerson(name="Nia", apparent_stage="adult", action="reads a folded paper"),
            VisiblePerson(
                name="unknown",
                action="small distant background figures crossing the concourse",
            ),
        ],
        WIDE_ACTION,
        inspection(people_match=False),
    )
    assert issues == []


def test_wide_public_inventory_still_rejects_a_foreground_extra():
    issues = inventory_issues(
        wide_shot(),
        [
            VisiblePerson(name="Nia", apparent_stage="adult"),
            VisiblePerson(
                name="unknown",
                action="a stranger standing beside Nia in the foreground",
            ),
        ],
        WIDE_ACTION,
        inspection(people_match=False),
    )
    assert any("inventory" in issue or "depicted" in issue for issue in issues)


def test_close_shot_inventory_still_rejects_an_unnamed_extra():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="Close on Nia's face at the glass.",
        setting="an indoor study",
        people=owner(),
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


def ground_blocking(tmp_path, source, action, blocking):
    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    visual_action=action,
                    setting="an apartment doorway",
                    binding={"subjects": [{"name": "Nia"}, {"name": "Mara"}]},
                )
            elif name == "stage_shots":
                row = {
                    "people": [
                        dict(
                            name="Nia",
                            seen=1,
                            life=[dict(at=1, timeline="present", period="depicted", age=None)],
                            blocking=blocking.get("Nia", []),
                        ),
                        dict(
                            name="Mara",
                            seen=1,
                            life=[dict(at=1, timeline="present", period="depicted", age=None)],
                            blocking=blocking.get("Mara", []),
                        ),
                    ]
                }
            else:
                row = {"facts": []}
            return {"shots": [{"panel_id": "drift", **row}]}

    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panel = PagePanelSpec(panel_id="drift", action=action, shot="medium")
    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    return panel.shot_decision


def test_blocking_does_not_replace_a_drawable_beat_with_trait_phrases(tmp_path):
    shot = ground_blocking(
        tmp_path,
        TRAIT_SOURCE + " " + POSE,
        POSE,
        {
            "Nia": [dict(at=1, span="not yet grown and slight")],
            "Mara": [dict(at=1, span="always wears mourning clothes")],
        },
    )
    assert shot.complete
    assert "stands at the doorway" in shot.action
    assert "holding a folded paper" in shot.action
    assert "not yet grown" not in shot.action
    assert "mourning clothes" not in shot.action


def test_drawable_blocking_still_replaces_a_disputed_action(tmp_path):
    source = "Nia stands at the doorway holding a folded paper and Mara waits beside her."
    shot = ground_blocking(
        tmp_path,
        source,
        "Nia looks thoughtful near the door.",
        {
            "Nia": [
                dict(at=1, span="stands at the doorway"),
                dict(at=1, span="holding a folded paper"),
            ],
            "Mara": [dict(at=1, span="waits beside her")],
        },
    )
    assert shot.complete
    assert "stands at the doorway" in shot.action
    assert "waits beside her" in shot.action


def test_stage_phrase_is_not_stored_as_a_face_look():
    shot = ShotDecision(people={"Nia": PanelPerson(timeline="present", stage="child")})
    sentence = "Nia is not yet grown and slight."
    facts = [
        dict(
            owner="Nia",
            field="face",
            phrase="not yet grown and slight",
            sentence=sentence,
            category="facial_feature",
        )
    ]
    checks = [grounding.LookCheck(index=0, verdict="literal", span="not yet grown and slight")]
    grounding._describe(shot, facts, checks)
    assert not shot.people["Nia"].face


def test_review_does_not_reject_a_child_inventory_by_claiming_an_adult(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia stands beside Mara at the doorway.",
        setting="an apartment corridor",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="child", age=8
            ),
            "Mara": PanelPerson(timeline="present", label="Mara", gender="female", stage="adult"),
        },
    )
    judge = Judge(
        people=[
            dict(name="Nia", apparent_stage="child", apparent_age=8, action="stands at the door"),
            dict(name="Mara", apparent_stage="adult", action="stands beside Nia"),
        ],
        review={"visible_action": "Nia stands beside Mara at the doorway."},
        inspection={
            "cast_supported": False,
            "people_match": False,
            "observations_match": False,
            "defects": [
                "Nia is drawn as an adult woman instead of an immature girl.",
            ],
        },
    )
    art = draw(state, judge)
    assert art.consistent
    assert not any("adult woman" in issue for issue in art.issues)


def test_review_still_rejects_an_adult_inventory_for_a_child_subject(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia stands at the doorway.",
        setting="an apartment corridor",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="child", age=8
            )
        },
    )
    judge = Judge(
        people=[dict(name="Nia", apparent_stage="adult", apparent_age=30)],
        review={"visible_action": "Nia stands at the doorway."},
        inspection={
            "cast_supported": False,
            "people_match": False,
            "defects": ["Nia is drawn as an adult woman instead of a child."],
        },
    )
    art = draw(state, judge)
    assert not art.consistent


def test_unlettered_prompt_forbids_text_on_plaques_signs_and_fixtures(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Nia stands at a closed door with a round plaque.",
        setting="an apartment corridor",
        people=owner(),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "plaque" in prompt or "fixture" in prompt
    assert "sign" in prompt or "label" in prompt
    assert "readable" in prompt


def test_era_guides_culturally_dependent_garments_in_prompt_and_review(tmp_path):
    state, panel = grounded(
        tmp_path,
        action="Mara stands in the corridor.",
        setting="an apartment corridor",
        people=owner(outfit="mourning clothes"),
        era="a northern harbor city, early industrial period",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "mourning clothes" in prompt
    assert "stated era" in prompt or "era and place" in prompt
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
            )

    from core.agent.panel_review import inspect_panel

    asyncio.run(
        inspect_panel(
            Vision(),
            "data:image/png;base64,",
            panel.shot_decision,
            {"visible_people": []},
        )
    )
    text = captured["prompt"].casefold()
    assert "era" in text or "period" in text
    assert "culturally" in text or "era and place" in text or "stated era" in text


def test_rewritten_action_cannot_invent_an_ungrounded_body_part(tmp_path):
    source = "Nia撕开纸袋，散页落到掌心。"
    planner = "She tears the packet open; loose sheets spill into her hands."
    rewritten = "她撕开纸袋；散页落到掌心，她抬眼望去。"
    shot = grounding.faithful_visual_action(rewritten, planner, source)
    assert shot == rewritten
    kept = grounding.faithful_visual_action("她撕开纸袋；散页落到掌心。", planner, source)
    assert "掌心" in kept
    mouth = grounding.faithful_visual_action(
        "她撕开纸袋；散页从口中涌出，落到掌心。", planner, source
    )
    assert mouth == planner


def test_explicit_latin_cursive_pixels_are_not_overridden_by_prose(tmp_path):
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
            "visible_action": "manuscript filled with CJK-style abstract marks",
            "latin_handwriting": False,
            "note": "The marks look abstract and CJK-like.",
        },
        inspection={"handwriting": "latin_cursive"},
    )
    art = draw(state, judge)
    assert not art.consistent
    assert art.review_checks.get("handwriting_script")
    assert "wrong handwriting script" in art.issues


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
        reviewed_shot="seen" if consistent is not None else "",
    )


class SilentImage:
    def __init__(self):
        self.calls = 0

    async def generate_single_image(self, prompt, **kwargs):
        self.calls += 1
        return Image.new("RGB", (24, 32), "gray")


def test_letter_pages_with_pending_redraw_redraws_instead_of_wasting_the_turn(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [
        _drawn(tmp_path, "shot", consistent=False, redraw_requested=True),
        _drawn(tmp_path, "peer", consistent=True),
    ]
    image = SilentImage()
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    message = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="letter_pages"),
            CountingChat(judge, state),
            image,
        )
    )
    assert image.calls == 1
    assert state.panel("shot").redraws == 1
    assert "cannot letter" not in message


def test_render_of_an_already_drawn_panel_draws_the_next_ready_panel(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [_drawn(tmp_path, "shot", consistent=True)]
    image = SilentImage()
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id="shot"),
            CountingChat(judge, state),
            image,
        )
    )
    assert image.calls == 1
    assert state.panel("peer") and state.panel("peer").path


def test_empty_review_draws_the_next_ready_panel(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [_drawn(tmp_path, "shot", consistent=True)]
    image = SilentImage()
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="review_panel"),
            CountingChat(judge, state),
            image,
        )
    )
    assert image.calls == 1
    assert state.panel("peer") and state.panel("peer").path


def test_premature_redraw_draws_the_remaining_ready_panel(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [_drawn(tmp_path, "shot", consistent=False, redraw_requested=True)]
    image = SilentImage()
    judge = Judge(people=[dict(name="Nia", apparent_stage="adult")])
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id="shot", note="fix the pose"),
            CountingChat(judge, state),
            image,
        )
    )
    assert image.calls == 1
    assert state.panel("peer") and state.panel("peer").path
    assert state.panel("shot").redraws == 0


def test_prompt_view_names_the_next_production_step(tmp_path):
    state = _ready_state(tmp_path, "shot", "peer")
    state.panels = [_drawn(tmp_path, "shot", consistent=True)]
    view = json.loads(state.prompt_view())
    assert "peer" in view.get("next_step", "")
    assert "render_panel" in view.get("next_step", "")
