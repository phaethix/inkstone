"""Chat-bounded staging, visible-cast grounding, and narrowed review filters."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import stage_claim_defect
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SOURCE = "Nia stands at the stall. A porter sets a crate beside her."
LETTER = "Tomas leans back in the armchair and picks up the sealed letter."
PLANNER = "She tears the packet open; loose sheets spill into her hands."
PACKET = "Nia撕开纸袋，散页落到掌心。"


def person(name, seen=1, blocking=None):
    row = dict(
        name=name,
        seen=seen,
        life=[dict(at=seen, timeline="present", period="depicted", age=None)],
        blocking=blocking or [],
    )
    return row


class StageChat:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.stage_requests = []

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        payload = json.loads(messages[1]["content"])
        self.calls.append(name)
        if name == "stage_shots":
            self.stage_requests.append([panel["panel_id"] for panel in payload["panels"]])
        return self.handler(name, payload, self)


def ground(tmp_path, source, panels, handler):
    chat = StageChat(handler)
    state = AgentState(out_dir=str(tmp_path), source_text=source, chat_budget=40)
    asyncio.run(grounding.ground_shots(state, panels, chat))
    return state, chat, panels


def locate_row(panel_id, subjects, action, first=1, last=1):
    return dict(
        panel_id=panel_id,
        first=first,
        last=last,
        timeline="present",
        visual_action=action,
        setting="an indoor room",
        binding={"subjects": [{"name": name} for name in subjects]},
    )


def test_missing_stage_panel_is_retried_alone_and_kept_partial(tmp_path):
    panels = [
        PagePanelSpec(panel_id="dock", action="Nia stands at the stall.", shot="medium"),
        PagePanelSpec(panel_id="quay", action="A porter sets a crate beside her.", shot="medium"),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    locate_row("dock", ["Nia"], "Nia stands at the stall."),
                    locate_row(
                        "quay",
                        ["porter"],
                        "A porter sets a crate beside her.",
                        first=2,
                        last=2,
                    ),
                ]
            }
        if name == "stage_shots":
            if chat.stage_requests == [["dock", "quay"]]:
                return {"shots": [{"panel_id": "dock", "people": [person("Nia")]}]}
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [person("porter", seen=2) if key == "quay" else person("Nia")],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, chat, grounded = ground(tmp_path, SOURCE, panels, handler)
    assert chat.calls.count("stage_shots") == 2
    assert chat.stage_requests[1] == ["quay"]
    assert grounded[0].shot_decision.complete and grounded[1].shot_decision.complete


def test_unrecovered_stage_panel_does_not_fail_the_whole_batch(tmp_path):
    panels = [
        PagePanelSpec(panel_id="dock", action="Nia stands at the stall.", shot="medium"),
        PagePanelSpec(panel_id="quay", action="A porter sets a crate beside her.", shot="medium"),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    locate_row("dock", ["Nia"], "Nia stands at the stall."),
                    locate_row(
                        "quay",
                        ["porter"],
                        "A porter sets a crate beside her.",
                        first=2,
                        last=2,
                    ),
                ]
            }
        if name == "stage_shots":
            return {"shots": [{"panel_id": "dock", "people": [person("Nia")]}]}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, chat, grounded = ground(tmp_path, SOURCE, panels, handler)
    assert chat.calls.count("stage_shots") == 2
    assert grounded[0].shot_decision.complete
    assert grounded[1].shot_decision.complete
    assert list(grounded[1].shot_decision.people) == ["porter"]


def test_stage_shots_never_spends_four_retries_on_one_gap(tmp_path):
    panels = [PagePanelSpec(panel_id="gap", action="Nia stands at the stall.", shot="medium")]
    replies = [
        {"people": []},
        {"shots": [{"panel_id": "gap", "people": [person("Mara")]}]},
        {"people": []},
        {"shots": [{"panel_id": "gap", "people": [person("Nia")]}]},
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {"shots": [locate_row("gap", ["Nia"], "Nia stands at the stall.")]}
        if name == "stage_shots":
            return replies.pop(0)
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, chat, grounded = ground(tmp_path, SOURCE, panels, handler)
    assert chat.calls.count("stage_shots") <= 3
    shot = grounded[0].shot_decision
    assert not shot.complete or list(shot.people) == ["Nia"]


def test_offscreen_writer_without_a_predicate_is_not_staged(tmp_path):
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
                    locate_row(
                        "letter",
                        ["Tomas", "Mira"],
                        "Tomas leans back in the armchair and picks up the sealed letter.",
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "letter",
                        "people": [
                            person("Tomas", blocking=[dict(at=1, span="leans back")]),
                            person("Mira"),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, LETTER, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert list(shot.people) == ["Tomas"]
    assert "Mira" not in shot.action
    assert not shot.action.rstrip().endswith("Mira")


def test_source_justified_cast_swap_is_kept_and_ungrounded_swap_is_dropped(tmp_path):
    justified = [
        PagePanelSpec(
            panel_id="stall",
            action="Nia stands at the stall.",
            shot="medium",
            characters=["Nia", "Mara"],
        )
    ]

    def justified_handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    locate_row(
                        "stall",
                        ["Nia", "porter"],
                        "Nia stands at the stall. A porter sets a crate beside her.",
                        first=1,
                        last=2,
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "stall",
                        "people": [
                            dict(
                                person("Nia", blocking=[dict(at=1, span="stands at the stall")]),
                                life=[
                                    dict(at=1, timeline="present", period="depicted", age=None),
                                    dict(at=2, timeline="present", period="depicted", age=None),
                                ],
                            ),
                            dict(
                                person(
                                    "porter",
                                    seen=2,
                                    blocking=[dict(at=2, span="sets a crate")],
                                ),
                                life=[
                                    dict(at=1, timeline="present", period="depicted", age=None),
                                    dict(at=2, timeline="present", period="depicted", age=None),
                                ],
                            ),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, SOURCE, justified, justified_handler)
    assert set(grounded[0].shot_decision.people) == {"Nia", "porter"}

    drifted = [
        PagePanelSpec(
            panel_id="stall",
            action="Nia stands at the stall.",
            shot="medium",
            characters=["Nia", "Mara"],
        )
    ]

    def drift_handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {"shots": [locate_row("stall", ["Nia", "Sera"], "Nia stands at the stall.")]}
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": "stall",
                        "people": [
                            person("Nia", blocking=[dict(at=1, span="stands at the stall")]),
                            person("Sera"),
                        ],
                    }
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, "Nia stands at the stall.", drifted, drift_handler)
    assert list(grounded[0].shot_decision.people) == ["Nia"]
    assert "Sera" not in grounded[0].shot_decision.action


def test_redraw_is_refused_when_review_chat_cannot_be_reserved(tmp_path):
    source = "Nia waits by the desk."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=1,
        image_budget=8,
        max_redraws=2,
    )
    panel = PagePanelSpec(panel_id="shot", action=source, shot="medium")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=source,
        setting="a desk",
        timeline="present",
        people={"Nia": PanelPerson(timeline="present", label="Nia", gender="female")},
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    path = tmp_path / "shot.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    art = PanelArt(
        panel_id="shot",
        page_id="leaf",
        path=str(path),
        consistent=False,
        redraw_requested=True,
        reviewed_shot="seen",
    )
    state.panels.append(art)

    class Draw:
        def __init__(self):
            self.calls = 0

        async def generate_single_image(self, prompt, **kwargs):
            self.calls += 1
            return Image.new("RGB", (24, 32), "gray")

        async def chat_function_call(self, messages, tools, tool_choice):
            raise AssertionError("review should not run")

    image = Draw()
    message = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id="shot", note="fix the pose"),
            CountingChat(image, state),
            image,
        )
    )
    assert image.calls == 0
    assert art.redraws == 0
    assert "review" in message.casefold()


def test_stage_claim_filter_keeps_appearance_defects_that_mention_a_woman(tmp_path):
    assert stage_claim_defect("Nia is drawn as an adult instead of a child.")
    assert stage_claim_defect("drawn as a child instead of an adult")
    assert not stage_claim_defect("The woman is missing the stated coat.")
    assert not stage_claim_defect("The child's hands are not folded on the shirt.")
    assert not stage_claim_defect("An extra woman stands beside the desk.")

    source = "Nia stands beside Mara at the doorway."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
    )
    panel = PagePanelSpec(panel_id="shot", action=source, shot="medium")
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=source,
        setting="an apartment corridor",
        timeline="present",
        people={
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="child", age=8
            ),
            "Mara": PanelPerson(timeline="present", label="Mara", gender="female", stage="adult"),
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    path = tmp_path / "shot.png"
    Image.new("RGB", (24, 32), "navy").save(path)
    state.panels.append(PanelArt(panel_id="shot", page_id="leaf", path=str(path)))

    class Judge:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "review_panel":
                return dict(
                    consistent=False,
                    visible_people=[
                        dict(name="Nia", apparent_stage="child", apparent_age=8),
                        dict(name="Mara", apparent_stage="adult"),
                    ],
                    visible_action=source,
                    action_consistent=False,
                    extra_person=False,
                    missing_named=False,
                    issues=["The woman is missing the stated coat."],
                )
            return dict(
                cast_supported=True,
                action_matches=False,
                people_match=True,
                observations_match=False,
                defects=["The woman is missing the stated coat."],
                readable_text=[],
            )

    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="review_panel", panel_id="shot"),
            CountingChat(Judge(), state),
            None,
        )
    )
    art = state.panel("shot")
    assert not art.consistent
    assert any("coat" in issue for issue in art.issues)


def test_faithful_translation_may_mention_eyes_or_hands():
    kept = grounding.faithful_visual_action(
        "她撕开纸袋；散页落到掌心，她抬眼望去。",
        PLANNER,
        PACKET,
    )
    assert "抬眼" in kept and "掌心" in kept
    mouth = grounding.faithful_visual_action(
        "她撕开纸袋；散页从口中涌出，落到掌心。",
        PLANNER,
        PACKET,
    )
    assert mouth == PLANNER
    hands = grounding.faithful_visual_action("她撕开纸袋；散页落到掌心。", PLANNER, PACKET)
    assert "掌心" in hands
