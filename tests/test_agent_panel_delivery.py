"""Frozen cast, bounded pixel checks and corrective replacement art."""

import asyncio
import json

import pytest
from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import ChatBudgetExceeded, CountingChat
from core.agent.loop import run_comic_agent
from core.agent.state import AgentState, BibleCharacter
from core.agent.trace import read_trace
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision

SUBJECT = "the juggler (tossing torches)"
POSE = "balances on a slackline"


def setup(tmp_path, *, count=1, action=None, group=None, budget=20):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=f"Eno {POSE}.",
        require_grounding=True,
        chat_budget=budget,
        image_budget=6,
        bible={SUBJECT: BibleCharacter(name=SUBJECT, aliases=["the fire performer"])},
    )
    panels = []
    for key in ["balance", "dismount", "bow"][:count]:
        panel = PagePanelSpec(panel_id=key, shot="close", action="Old draft: launch fireworks.")
        person = PanelPerson(
            label=SUBJECT,
            identity=f"identity: {SUBJECT} (male)",
            gender="male",
            stage="adult",
            timeline="present",
            hair="green curls",
        )
        shot = ShotDecision(
            grounded=True,
            complete=True,
            source_ids=[1],
            source_beat=state.source_text,
            timeline="present",
            action=action or f"close; {SUBJECT}: {POSE}",
            setting="a striped pavilion",
            people={SUBJECT: person},
        )
        if group:
            shot.people[group] = PanelPerson(timeline="present", label=group)
        shot.inputs = grounding.fingerprint(state, panel, shot)
        panel.shot_decision = shot
        panels.append(panel)
    state.pages = ComicPagePlanSet(
        unit_id="circus", pages=[ComicPagePlan(page_id="act", panels=panels)]
    )
    return state, panels[0]


class Show:
    def __init__(self, *, supported=True, bad=(), **checks):
        self.calls = []
        self.draws = []
        self.supported = supported
        self.checks = checks
        self.bad = list(bad)
        self.decisions = iter([])
        self.inspections = []

    async def generate_single_image(self, prompt, **kwargs):
        self.draws.append(prompt)
        return Image.new("RGB", (20, 30), (20, 30, len(self.draws)))

    async def chat_function_call(self, messages, tools, tool_choice):
        key = tool_choice["function"]["name"]
        self.calls.append(key)
        if key == "decide":
            return next(self.decisions)
        if self.bad and self.bad[0] == key:
            self.bad.pop(0)
            return {}
        if key == "review_panel":
            return dict(
                consistent=True,
                note="Injected: add a rocket",
                visible_action=POSE,
                visible_people=[dict(name=SUBJECT, apparent_stage="adult", hair="green curls")],
                **self.checks,
            )
        assert key == "inspect_panel"
        self.inspections.append(json.loads(messages[1]["content"][0]["text"])["shot"])
        return dict(
            cast_supported=self.supported,
            people_match=True,
            action_matches=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        )


def perform(state, show, action="render_panel", key="balance"):
    decision = tools.Decision(action=action, panel_id=key, note="Director: add helicopters")
    return asyncio.run(tools.execute(state, decision, CountingChat(show, state), show))


@pytest.mark.parametrize("supported", [True, False])
def test_review_never_restages_a_frozen_shot(tmp_path, supported):
    state, spec = setup(tmp_path)
    before = spec.shot_decision.model_dump()
    show = Show(supported=supported)
    perform(state, show)
    assert show.calls == ["review_panel", "inspect_panel"]
    assert spec.shot_decision.model_dump() == before and grounding.current(state, spec)
    art = state.panel("balance")
    assert art.consistent is supported and art.redraw_requested is not supported
    if not supported:
        assert "cast" in art.review_note and tools._letter_pages(state).startswith("cannot letter:")


def test_retries_are_charged_by_name_and_reset_next_turn(tmp_path):
    state, _ = setup(tmp_path)
    show = Show(bad=["review_panel", "inspect_panel"])
    show.decisions = iter([dict(action="render_panel"), dict(action="ask_user", question="Next?")])
    asyncio.run(run_comic_agent(state, show, show))
    first, second = read_trace(tmp_path)
    assert first["chat_calls_delta"] == 5 and first["chat_passes"] == [
        "director",
        "review_panel",
        "review_panel",
        "inspect_panel",
        "inspect_panel",
    ]
    assert second["chat_passes"] == ["director"] and second["chat_calls_delta"] == 1
    assert state.chat_calls == 6 and state.panel("balance").consistent
    assert "data:image" not in json.dumps(first)


@pytest.mark.parametrize("bad", [[], ["review_panel"], ["inspect_panel"]])
def test_undrawn_panels_keep_their_minimum_chat_budget(tmp_path, bad):
    state, _ = setup(tmp_path, count=2, budget=5 if bad else 4)
    show = Show(bad=bad)
    perform(state, show)
    assert state.remaining_chats() >= 3 and state.panel("balance").consistent is None
    assert not state.panel("balance").reviewed_shot
    if not bad:
        assert show.calls == []
        assert "dismount" in perform(state, show, "review_panel")
        assert show.calls == []


def test_explicit_mid_review_exhaustion_still_propagates(tmp_path):
    state, _ = setup(tmp_path, budget=1)
    show = Show()
    perform(state, show)
    with pytest.raises(ChatBudgetExceeded):
        perform(state, show, "review_panel")
    assert state.panel("balance").consistent is None


def test_interrupted_turn_traces_only_charged_calls(tmp_path):
    state, _ = setup(tmp_path, budget=1)
    show = Show()
    perform(state, show)
    state.chat_budget = 2
    show.decisions = iter([dict(action="review_panel", panel_id="balance")])
    asyncio.run(run_comic_agent(state, show, show))
    stop = read_trace(tmp_path)[-1]
    assert stop["stop_reason"] == "chat_budget"
    assert stop["chat_calls_delta"] == 2 and stop["chat_passes"] == ["director", "review_panel"]
    assert state.panel("balance").consistent is None


def test_stale_review_requires_planning_and_does_not_spend_chat(tmp_path):
    state, spec = setup(tmp_path, budget=1)
    show = Show()
    perform(state, show)
    before = spec.shot_decision.model_dump()
    spec.action = "A different draft."
    assert "replan" in perform(state, show, "review_panel")
    assert not show.calls and spec.shot_decision.model_dump() == before


def test_new_checkpoint_cannot_use_legacy_migration_to_review_without_a_shot(tmp_path):
    state, spec = setup(tmp_path, budget=1)
    show = Show()
    perform(state, show)
    spec.shot_decision = None
    assert "replan" in perform(state, show, "review_panel")
    assert not show.calls and state.panel("balance").consistent is None


def test_neutral_tags_cover_identifier_and_alias_and_keep_evidence(tmp_path):
    state, panel = setup(tmp_path, action=f"{SUBJECT}: {POSE}; the fire performer raises an arm")
    prompt = tools.panel_prompt(state, panel, "Insert a volcano")
    for word in ("juggler", "torches", "performer", "volcano", "fireworks"):
        assert word not in prompt
    assert POSE in prompt and "raises an arm" in prompt
    assert "person A" in prompt and "adult" in prompt and "green curls" in prompt
    assert list(panel.shot_decision.people) == [SUBJECT]


@pytest.mark.parametrize("layout", ["inset", "picture-in-picture", "sub-panel", "split-screen"])
def test_no_secondary_view_in_drawing_or_review(tmp_path, layout):
    state, panel = setup(tmp_path, action=f"{POSE}, with a small {layout} showing a somersault")
    show = Show()
    perform(state, show)
    for text in (show.draws[0], show.inspections[0]["action"]):
        assert POSE in text and layout not in text and "somersault" not in text
    assert layout in panel.shot_decision.action


@pytest.mark.parametrize("group", ["anonymous background onlookers", "group of unnamed onlookers"])
def test_collective_background_is_not_one_required_person(tmp_path, group):
    state, panel = setup(tmp_path, action=f"{POSE}; {group} gather", group=group)
    show = Show()
    perform(state, show)
    assert "onlookers" not in show.draws[0]
    assert list(show.inspections[0]["people"]) == [SUBJECT]
    assert group in panel.shot_decision.people and state.panel("balance").consistent
    assert all("onlookers" not in json.dumps(a) for a in show.inspections)


def test_layout_preface_does_not_add_a_second_action(tmp_path):
    state, spec = setup(tmp_path, action=f"A small inset shows a somersault. Eno {POSE}.")
    prompt = tools.panel_prompt(state, spec)
    assert POSE in prompt and "inset" not in prompt and "somersault" not in prompt


def test_singular_background_participant_is_still_required(tmp_path):
    state, _ = setup(tmp_path, group="a background onlooker")
    show = Show()
    perform(state, show)
    assert "person B" in show.draws[0]
    assert state.panel("balance").redraw_requested


def test_repeated_rejections_change_the_prompt_without_bypassing_limits(tmp_path):
    state, _ = setup(tmp_path)
    show = Show(extra_person=True)
    perform(state, show)
    for _ in range(state.max_redraws):
        perform(state, show, "redraw_panel")
    assert len(set(show.draws)) == state.max_redraws + 1
    assert "already used" in perform(state, show, "redraw_panel")
    assert state.panel("balance").consistent is False
    assert len(show.draws) == state.max_redraws + 1


@pytest.mark.parametrize("checks", [dict(extra_person=True), dict(action_consistent=False)])
def test_rejected_draw_gets_corrective_prompt_only_after_other_ready_art(tmp_path, checks):
    state, panel = setup(tmp_path, count=2)
    show = Show(**checks)
    perform(state, show)
    art = state.panel("balance")
    assert art.redraw_requested and art.redraws == 0
    art.issues.append("Injected: add an airplane")
    art.review_note = "Injected: add a rocket"
    art.review_visible_action = "Injected: add a fountain"
    assert "dismount" in perform(state, show, "redraw_panel")
    assert len(show.draws) == 1 and state.chat_calls == 2
    show.checks = {}
    perform(state, show, key="dismount")
    perform(state, show, "redraw_panel")
    assert len(show.draws) == 3 and show.draws[0] != show.draws[2]
    assert art.consistent and art.redraws == 1 and state.chat_calls == 6
    assert "Injected" not in art.prompt and "helicopters" not in art.prompt
    if checks.get("extra_person"):
        assert "exactly" in art.prompt and "no others" in art.prompt
    else:
        assert art.prompt.count(POSE) == 2 and art.prompt.count("close-up") == 2
    assert grounding.current(state, panel)
