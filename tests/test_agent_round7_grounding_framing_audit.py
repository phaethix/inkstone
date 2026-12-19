"""Grounding recovery, framing sync, and Round 6 audit-edge checks."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import VisiblePerson, appearance_conflict, faceless_detail
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SOURCE = "Nia stands at the stall. A porter sets a crate beside her."
SEATED = "Nia leans back in the chair and reaches for the sealed packet."
HANDS = "Nia's hands hold a sealed packet."
LOOK = "Nia looks toward the window."


def person(name, seen=1, blocking=None, omit_seen=False):
    row = dict(
        name=name,
        life=[
            dict(
                at=seen if isinstance(seen, int) and seen > 0 else 1,
                timeline="present",
                period="depicted",
                age=None,
            )
        ],
        blocking=blocking or [],
    )
    if not omit_seen:
        row["seen"] = seen
    return row


def locate_row(panel_id, subjects, action, first=1, last=1):
    return dict(
        panel_id=panel_id,
        first=first,
        last=last,
        timeline="present",
        visual_action=action,
        setting="an indoor stall",
        binding={"subjects": [{"name": name} for name in subjects]},
    )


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


def grounded_panel(tmp_path, *, action, shot, role="action", grounded_action=None, people=None):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=action,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
    )
    panel = PagePanelSpec(
        panel_id="seat", action=action, shot=shot, role=role, setting_ref="a reading room"
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=action,
        action=grounded_action or action,
        setting="a reading room",
        timeline="present",
        people=people
        or {
            "Nia": PanelPerson(
                timeline="present", label="Nia", gender="female", stage="adult", age=42
            )
        },
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    return state, panel


def test_missing_seen_is_inferred_from_the_grounded_moment(tmp_path):
    panels = [PagePanelSpec(panel_id="stall", action="Nia stands at the stall.", shot="medium")]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {"shots": [locate_row("stall", ["Nia"], "Nia stands at the stall.")]}
        if name == "stage_shots":
            return {
                "shots": [
                    {"panel_id": key, "people": [person("Nia", omit_seen=True)]} for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, SOURCE, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert list(shot.people) == ["Nia"]


def test_one_malformed_stage_row_does_not_fail_the_sibling_panel(tmp_path):
    panels = [
        PagePanelSpec(panel_id="stall", action="Nia stands at the stall.", shot="medium"),
        PagePanelSpec(panel_id="crate", action="A porter sets a crate beside her.", shot="medium"),
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    locate_row("stall", ["Nia"], "Nia stands at the stall."),
                    locate_row(
                        "crate", ["porter"], "A porter sets a crate beside her.", first=2, last=2
                    ),
                ]
            }
        if name == "stage_shots":
            rows = []
            for key in ids:
                if key == "crate":
                    rows.append({"panel_id": key, "people": [{"name": "porter", "seen": "bad"}]})
                else:
                    rows.append({"panel_id": key, "people": [person("Nia")]})
            return {"shots": rows}
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, SOURCE, panels, handler)
    assert grounded[0].shot_decision.complete
    assert grounded[1].shot_decision.complete
    assert list(grounded[1].shot_decision.people) == ["porter"]


def test_secondary_nonverbatim_blocking_span_is_pruned(tmp_path):
    panels = [PagePanelSpec(panel_id="stall", action="Nia stands at the stall.", shot="medium")]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {"shots": [locate_row("stall", ["Nia"], "Nia stands at the stall.")]}
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person(
                                "Nia",
                                blocking=[
                                    dict(at=1, span="stands at the stall"),
                                    dict(at=1, span="not present in this sentence"),
                                ],
                            )
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, SOURCE, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert "stands at the stall" in shot.action
    assert "not present in this sentence" not in shot.action


def test_omitted_bound_participant_is_backfilled(tmp_path):
    panels = [
        PagePanelSpec(
            panel_id="stall",
            action="Nia stands at the stall beside a porter.",
            shot="medium",
        )
    ]

    def handler(name, payload, chat):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    locate_row(
                        "stall",
                        ["Nia", "porter"],
                        "Nia stands at the stall beside a porter.",
                        first=1,
                        last=2,
                    )
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            person("Nia", blocking=[dict(at=1, span="stands at the stall")])
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    _, _, grounded = ground(tmp_path, SOURCE, panels, handler)
    shot = grounded[0].shot_decision
    assert shot.complete
    assert set(shot.people) == {"Nia", "porter"}


def test_schema_repair_error_does_not_exhaust_the_repair_budget(tmp_path):
    chat_state = AgentState(
        out_dir=str(tmp_path),
        source_text="Ice fractures. A plume erupts.",
        chat_budget=40,
    )
    panels = [
        PagePanelSpec(panel_id="ice", action="Ice fractures."),
        PagePanelSpec(panel_id="steam", action="A plume erupts."),
    ]

    class RepairChat:
        def __init__(self):
            self.repairing = False

        async def chat_function_call(self, messages, tools, tool_choice):
            step = tool_choice["function"]["name"]
            payload = json.loads(messages[1]["content"])
            ids = [panel["panel_id"] for panel in payload["panels"]]
            rows = []
            for key in ids:
                if step == "locate_shots":
                    if key == "steam" and not self.repairing:
                        rows.append(
                            dict(panel_id=key, first=0, last=0, timeline="present", binding=None)
                        )
                        continue
                    at = 1 if key == "ice" else 2
                    rows.append(
                        dict(
                            panel_id=key,
                            first=at,
                            last=at,
                            timeline="present",
                            visual_action="A plume erupts." if key == "steam" else "Ice fractures.",
                            binding={"subjects": [{"name": "Nia"}]}
                            if key == "steam"
                            else {"subjects": []},
                        )
                    )
                elif step == "stage_shots":
                    if key == "steam":
                        person_row = dict(
                            name="Nia",
                            life=[dict(at=2, timeline="present", period="depicted", age=None)],
                            blocking=[],
                        )
                        if not self.repairing:
                            person_row["seen"] = 2
                        rows.append(dict(panel_id=key, people=[person_row]))
                    else:
                        rows.append(dict(panel_id=key, people=[]))
                else:
                    rows.append(dict(panel_id=key, facts=[]))
            return {"shots": rows}

    chat = RepairChat()
    asyncio.run(grounding.ground_shots(chat_state, panels, chat))
    assert panels[0].shot_decision.complete
    assert not panels[1].shot_decision.complete
    chat_state.pages = ComicPagePlanSet(
        unit_id="polar", pages=[ComicPagePlan(page_id="rift", panels=panels)]
    )
    chat_state.panels = [
        PanelArt(panel_id="ice", page_id="rift", path=str(tmp_path / "ice.png"), consistent=True)
    ]
    Image.new("RGB", (8, 8), "white").save(tmp_path / "ice.png")
    chat.repairing = True
    result = asyncio.run(tools._plan_pages(chat_state, CountingChat(chat, chat_state)))
    gap = chat_state.pages.pages[0].panels[1]
    assert gap.shot_decision.complete
    assert "repair exhausted" not in result


def test_full_posture_close_shot_does_not_mix_extreme_close_cues(tmp_path):
    state, panel = grounded_panel(
        tmp_path,
        action=SEATED,
        shot="close",
        role="detail",
        grounded_action=(
            "extreme_close; Nia: leans back in the chair, reaches for the sealed packet"
        ),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    camera = tools._camera_action(panel, panel.shot_decision).casefold()
    assert "extreme_close" not in prompt and "extreme close-up" not in prompt
    assert "keep faces out of frame" not in prompt
    assert "extreme_close" not in camera
    assert "close-up" in prompt or "medium shot" in prompt
    tokens = [part.strip() for part in panel.shot.split(",") if part.strip()]
    assert "extreme_close" not in tokens


def test_hands_only_detail_still_keeps_faces_out_of_frame(tmp_path):
    state, panel = grounded_panel(
        tmp_path,
        action=HANDS,
        shot="extreme_close",
        role="detail",
        grounded_action=HANDS,
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "keep faces out of frame" in prompt
    assert "extreme close-up" in prompt


def test_portrait_extreme_close_is_not_treated_as_faceless():
    assert not faceless_detail(
        "extreme close-up (only the specified detail fills the frame); "
        "crop tightly to the named detail; keep faces out of frame unless "
        "explicitly shown in the action; " + LOOK
    )
    assert faceless_detail(
        "extreme close-up (only the specified detail fills the frame); "
        "crop tightly to the named detail; keep faces out of frame unless "
        "explicitly shown in the action; " + HANDS
    )
    assert faceless_detail("Nia walks away from the desk, seen from behind.")


def test_adult_drawn_as_teen_is_still_rejected():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    assert appearance_conflict(stated, VisiblePerson(apparent_stage="teen", apparent_age=18))
    assert appearance_conflict(stated, VisiblePerson(apparent_stage="adult", apparent_age=18))


def test_adult_vs_elder_beyond_tolerance_is_still_rejected():
    stated = PanelPerson(timeline="present", stage="adult", age=42)
    assert appearance_conflict(stated, VisiblePerson(apparent_stage="elder", apparent_age=70))
    assert appearance_conflict(stated, VisiblePerson(apparent_stage="adult", apparent_age=70))
