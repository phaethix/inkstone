"""Offline recovery through the comic planner, grounding and image tools."""

import asyncio
import json
from collections import Counter

import pytest
from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import ChatBudgetExceeded, CountingChat
from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState, ChapterRef
from core.agent.toolset import normalize_tool_call
from core.api import ToolArgumentsError
from core.schemas import CharacterAsset, PagePanelSpec

SOURCE = "At eleven Nori calibrates a turbine in a copper vest. Nori starts the rotor."
LIMIT = "max retries (3) exceeded, last status 429"


class WindFarm:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.calls = Counter()
        self.prompts = {}
        self.changes = {}
        self.limit = None

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        name = tool_choice["function"]["name"]
        self.calls[name] += 1
        self.prompts.setdefault(name, []).append(messages[0]["content"])
        if self.limit == name:
            raise RuntimeError(LIMIT)
        if name == "decide":
            step = next(self.steps)
            return (
                dict(action=step, panel_id="spin")
                if step != "ask_user"
                else dict(action=step, question="Continue the survey?")
            )
        if name == "plan_comic_pages":
            return dict(
                unit_id="wind",
                pages=[
                    dict(
                        page_id="test",
                        panels=[dict(panel_id="spin", action="Nori tests a turbine.")],
                    )
                ],
            )
        if name == "review_panel":
            return dict(
                consistent=True,
                visible_action="testing the turbine",
                visible_people=[
                    dict(name="Nori", apparent_age=11, apparent_stage="child", outfit="copper vest")
                ],
            )
        if name == "inspect_panel":
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
            )
        panels = json.loads(messages[1]["content"])["panels"]
        rows = []
        for panel in panels:
            if name == "locate_shots":
                row = dict(
                    first=1, last=1, timeline="present", binding=dict(subjects=[dict(name="Nori")])
                )
            elif name == "stage_shots":
                life = [dict(at=1, timeline="present", period="depicted", age=11)]
                row = dict(people=[dict(name="Nori", seen=1, life=life, support=[1])])
            elif name == "describe_shots":
                row = dict(
                    facts=[
                        dict(
                            owner="Nori",
                            at=1,
                            category="worn_garment",
                            field="outfit",
                            phrase="copper vest",
                        )
                    ]
                )
            else:
                assert name == "verify_looks"
                row = dict(checks=[dict(index=0, verdict="literal", span="copper vest")])
            rows.append(dict(panel_id=panel["panel_id"], **row))
        if name in self.changes:
            return self.changes[name](rows, self.calls[name])
        return dict(shots=rows)

    async def generate_single_image(self, prompt, **kwargs):
        self.calls["image"] += 1
        if self.limit == "image":
            raise RuntimeError(LIMIT)
        return Image.new("RGB", (48, 48), "cyan")


def run_state(tmp_path, budget=40):
    state = fresh_state(
        SOURCE,
        source_path="rotors.txt",
        out_dir=str(tmp_path),
        image_budget=8,
        chat_budget=budget,
        max_turns=24,
    )
    state.chapters = [ChapterRef(index=0, read=True, text=SOURCE)]
    state.characters = [CharacterAsset(name="Nori", l1_prompt="engineer")]
    return state


def ground(state, chat, *panels):
    asyncio.run(grounding.ground_shots(state, list(panels), CountingChat(chat, state)))


def spec(key="spin"):
    return PagePanelSpec(panel_id=key, action="Nori checks the turbine.")


def test_nested_json_containers_and_invalid_secondary_labels_cost_no_retry(tmp_path):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def locate(rows, attempt):
        binding = rows[0]["binding"]
        binding["subjects"] = json.dumps([dict(name="Nori", stage="not-a-stage")])
        rows[0]["binding"] = json.dumps(binding)
        return json.dumps(dict(shots=rows))

    def stage(rows, attempt):
        person = rows[0]["people"][0]
        person.update(
            gender="no-label",
            stage="unspecified-label",
            life=json.dumps(person["life"]),
            support="[1]",
        )
        rows[0]["people"] = json.dumps([json.dumps(person)])
        return dict(shots=json.dumps(rows))

    chat.changes.update(locate_shots=locate, stage_shots=stage)
    ground(state, chat, panel)
    shot = panel.shot_decision
    assert shot.complete and state.chat_calls == 4
    assert shot.binding.subjects[0].stage == ""
    assert (shot.people["Nori"].stage, shot.people["Nori"].gender) == ("child", "unknown")
    assert shot.look_spans["Nori"]["outfit"] == "copper vest"


def test_invalid_fact_does_not_replace_a_valid_sibling_or_get_reclassified(tmp_path):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def describe(rows, attempt):
        rows[0]["facts"][:0] = [
            dict(owner="Nori", at=1, category="eyes", field="eyes", phrase="violet irises"),
            dict(owner="Nori", at=1, category="invalid", field="hair", phrase="ringlets"),
        ]
        return dict(shots=rows)

    chat.changes["describe_shots"] = describe
    ground(state, chat, panel)
    person = panel.shot_decision.people["Nori"]
    assert state.chat_calls == 4 and chat.calls["verify_looks"] == 1
    assert person.face == person.hair == ""
    assert person.outfit == "copper vest"


@pytest.mark.parametrize("bad", [dict(timeline="other"), dict(period="invalid"), dict(age="61")])
def test_malformed_life_row_contributes_no_information(tmp_path, bad):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()
    chat.changes["locate_shots"] = lambda rows, _: dict(shots=[dict(rows[0], context=[2])])

    def stage(rows, attempt):
        person = rows[0]["people"][0]
        invalid = dict(at=2, timeline="present", period="depicted", age=61, stage="elder")
        person["life"].append({**invalid, **bad})
        person.update(age=61, age_at=2, explicit_stage_at=2, stage="elder", support=[1, 2])
        return dict(shots=rows)

    chat.changes["stage_shots"] = stage
    ground(state, chat, panel)
    shot = panel.shot_decision
    assert state.chat_calls == 4 and 2 not in shot.context_ids
    assert (shot.people["Nori"].age, shot.people["Nori"].stage) == (11, "child")
    assert "stage" not in shot.person_evidence["Nori"]


@pytest.mark.parametrize("step", ["describe_shots", "verify_looks"])
def test_missing_optional_row_means_no_look(tmp_path, step):
    state, chat = run_state(tmp_path), WindFarm()
    left, right = spec(), spec("coast")
    chat.changes[step] = lambda rows, _: dict(shots=rows[:1])
    ground(state, chat, left, right)
    assert state.chat_calls == 4 and right.shot_decision.complete
    assert left.resolved_cast["Nori"].outfit == "copper vest"
    assert right.resolved_cast["Nori"].outfit == ""
    assert right.shot_decision.evidence["Nori"]["outfit"] == "unspecified"


@pytest.mark.parametrize("step", ["locate_shots", "stage_shots", "describe_shots", "verify_looks"])
@pytest.mark.parametrize("problem", ["duplicate", "unknown", "malformed"])
def test_invalid_batch_retries_only_the_failed_pass(tmp_path, step, problem):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def change(rows, attempt):
        if attempt == 1:
            if problem == "duplicate":
                rows.append(rows[0])
            elif problem == "unknown":
                rows[0]["panel_id"] = "private-value"
            else:
                return dict(shots="private-value")
        return dict(shots=rows)

    chat.changes[step] = change
    ground(state, chat, panel)
    assert panel.shot_decision.complete
    if step == "locate_shots" and problem == "duplicate":
        assert chat.calls[step] == 1
        assert state.chat_calls == 4
        return
    assert state.chat_calls == 5
    assert chat.calls[step] == 2
    retry = chat.prompts[step][1]
    assert "shots" in retry and "private-value" not in retry
    if problem == "malformed":
        assert "list_type" in retry


def test_missing_required_row_fails_atomically(tmp_path):
    state, chat = run_state(tmp_path), WindFarm()
    left, right = spec(), spec("coast")
    chat.changes["locate_shots"] = lambda rows, _: dict(shots=rows[:1])
    with pytest.raises(grounding.GroundingFailure, match="locate_shots"):
        ground(state, chat, left, right)
    assert chat.calls["locate_shots"] == 4 and chat.calls["describe_shots"] == 0
    for panel in (left, right):
        assert panel.shot_decision is panel.resolved_cast is None
        with pytest.raises(ValueError, match="ground"):
            tools.ensure_shot(state, panel)


def test_missing_stage_row_retries_only_the_absent_panel(tmp_path):
    state, chat = run_state(tmp_path), WindFarm()
    left, right = spec(), spec("coast")
    chat.changes["stage_shots"] = lambda rows, _: dict(
        shots=[row for row in rows if row["panel_id"] != "coast"]
    )
    ground(state, chat, left, right)
    assert chat.calls["stage_shots"] == 2
    assert left.shot_decision.complete
    assert right.shot_decision.complete
    assert list(right.shot_decision.people) == ["Nori"]


@pytest.mark.parametrize("bad", ["not-json", "{}", "null", "42"])
def test_wrong_container_twice_is_not_an_empty_cast(tmp_path, bad):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()
    chat.changes["stage_shots"] = lambda rows, _: dict(shots=bad)
    with pytest.raises(grounding.GroundingFailure, match="list_type"):
        ground(state, chat, panel)
    assert state.chat_calls == 6 and panel.shot_decision is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("binding", None),
        ("binding", "[]"),
        ("last", 100),
        ("first", False),
        ("timeline", "other"),
        ("name", " "),
        ("seen", 0),
        ("seen", 500),
    ],
)
def test_required_identity_and_ranges_are_not_repaired(tmp_path, field, value):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()
    step = "stage_shots" if field in {"name", "seen"} else "locate_shots"

    def broken(rows, attempt):
        target = rows[0]["people"][0] if step == "stage_shots" else rows[0]
        target[field] = value
        return dict(shots=rows)

    chat.changes[step] = broken
    if field == "binding" and value is None:
        ground(state, chat, panel)
        assert panel.shot_decision is not None
        assert not panel.shot_decision.complete
        assert panel.shot_decision.disagreement == "unresolved subject binding"
        return
    with pytest.raises(grounding.GroundingFailure, match=field):
        ground(state, chat, panel)
    assert chat.calls[step] == 4 and panel.shot_decision is None


def test_invalid_life_address_is_not_promoted_to_a_stage_or_look(tmp_path):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def stage(rows, attempt):
        person = rows[0]["people"][0]
        person["life"][0].update(timeline="other", stage="elder")
        person["stage"] = "elder"
        return dict(shots=rows)

    chat.changes["stage_shots"] = stage
    ground(state, chat, panel)
    shot = panel.shot_decision
    assert shot.people["Nori"].age is None and not shot.people["Nori"].stage
    assert set(shot.person_evidence["Nori"]) == {"seen"}
    assert not shot.people["Nori"].outfit and not chat.calls["verify_looks"]


def test_non_malformed_provider_failure_is_not_retried(tmp_path):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def unavailable(rows, attempt):
        raise RuntimeError("provider HTTP 503: private-value")

    chat.changes["locate_shots"] = unavailable
    with pytest.raises(grounding.GroundingFailure, match="503") as error:
        ground(state, chat, panel)
    assert "private-value" not in str(error.value) and state.chat_calls == 1


def test_malformed_arguments_retry_and_budget_exhaustion(tmp_path):
    def broken(rows, attempt):
        raise ToolArgumentsError("invalid JSON: private-value", tool="describe_shots")

    for budget, calls in [(3, 3), (4, 4)]:
        state, chat, panel = run_state(tmp_path, budget), WindFarm(), spec()
        chat.changes["describe_shots"] = broken
        with pytest.raises(grounding.GroundingFailure) as error:
            ground(state, chat, panel)
        assert "private-value" not in str(error.value)
        assert state.chat_calls == calls and chat.calls["stage_shots"] == 1
        assert panel.shot_decision is None
    with pytest.raises(ChatBudgetExceeded):
        ground(state, chat, panel)


def test_validation_retry_bound_includes_one_semantic_restage(tmp_path):
    state, chat, panel = run_state(tmp_path), WindFarm(), spec()

    def retry_first(rows, attempt):
        if attempt == 1:
            raise ToolArgumentsError("malformed output")
        if attempt == 2 and "people" in rows[0]:
            rows[0]["people"][0]["name"] = "Kelm"
        return dict(shots=rows)

    steps = ("locate_shots", "stage_shots", "describe_shots", "verify_looks")
    chat.changes = dict.fromkeys(steps, retry_first)
    ground(state, chat, panel)
    assert panel.shot_decision.complete and list(panel.resolved_cast) == ["Nori"]
    assert [chat.calls[step] for step in steps] == [2, 3, 2, 2]
    assert state.chat_calls == 9


def test_failed_grounding_keeps_only_a_draft_across_resume(tmp_path):
    state, chat = run_state(tmp_path), WindFarm()
    chat.changes["describe_shots"] = lambda rows, _: dict(shots="private-value")
    failed = asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))
    assert "describe_shots" in failed and "private-value" not in failed
    assert state.pages is None and state.pending_plan is not None
    path = tmp_path / "draft.json"
    state.save(path)
    state = AgentState.load(path)
    with pytest.raises(ValueError, match="ground"):
        tools.ensure_shot(state, state.pending_plan.pages.pages[0].panels[0])
    chat.changes.clear()
    asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))
    assert state.pending_plan is None and state.pages.pages[0].panels[0].shot_decision.complete
    assert chat.calls["plan_comic_pages"] == 1
    before = state.pages.pages[0].panels[0].shot_decision.model_dump()
    asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))
    assert chat.calls["plan_comic_pages"] == 1
    assert state.pages.pages[0].panels[0].shot_decision.model_dump() == before


@pytest.mark.parametrize("explicit", [True, False])
def test_director_can_replace_a_failed_plan_and_changed_inputs_do_not_reuse_it(tmp_path, explicit):
    state, chat = run_state(tmp_path), WindFarm()
    chat.changes["stage_shots"] = lambda rows, _: dict(shots=[])
    asyncio.run(tools._plan_pages(state, CountingChat(chat, state)))
    chat.changes.clear()
    if not explicit:
        state.chapters[0].text += " The rotor stops."
    decision = normalize_tool_call("plan_pages", dict(replan=explicit))
    before = state.pages.pages[0].panels[0].shot_decision.model_dump()
    asyncio.run(tools.execute(state, decision, CountingChat(chat, state), None))
    assert chat.calls["plan_comic_pages"] == 1 and state.pending_plan is None
    assert state.pages.pages[0].panels[0].shot_decision.model_dump() == before


@pytest.mark.parametrize(
    "step",
    [
        "plan_comic_pages",
        "locate_shots",
        "stage_shots",
        "describe_shots",
        "verify_looks",
        "image",
        "review_panel",
        "inspect_panel",
    ],
)
def test_exhausted_429_pauses_inside_the_tool_without_another_turn(tmp_path, step):
    state = run_state(tmp_path)
    chat = WindFarm("plan_pages", "render_panel", "ask_user")
    chat.limit = step
    path = tmp_path / "checkpoint.json"
    asyncio.run(run_comic_agent(state, chat, chat, state_path=path))
    paused = AgentState.load(path)
    assert (paused.status, paused.stop_reason) == ("paused", "rate_limit")
    assert chat.calls[step] == 1 and not paused.error
    assert chat.calls["decide"] == (2 if step in {"image", "review_panel", "inspect_panel"} else 1)
    if step in {"review_panel", "inspect_panel"}:
        art = paused.panel("spin")
        assert art.path and art.consistent is None and not art.reviewed_shot
        assert tools._letter_pages(paused).startswith("cannot letter:")
    if step == "stage_shots":
        assert paused.pages is None and paused.pending_plan is not None
        paused.status = "running"
        paused.stop_reason = ""
        resumed = WindFarm("plan_pages", "ask_user")
        asyncio.run(run_comic_agent(paused, resumed, resumed, state_path=path))
        assert not resumed.calls["plan_comic_pages"]
        assert paused.pages.pages[0].panels[0].shot_decision.complete
