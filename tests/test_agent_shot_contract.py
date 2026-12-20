"""Source binding, visual inspection and the director's actual chat ledger."""

import asyncio
import json
from collections import Counter
from pathlib import Path

import pytest
from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec
from tests.agent_responses import shot_response


class Relay:
    """Two underwater surveyors exchanging acoustic signals."""

    def __init__(self, *, reverse=False, age=12, mismatches=0):
        self.name = "Orin" if reverse else "Pax"
        self.other = "Pax" if reverse else "Orin"
        self.gender = "male" if reverse else "female"
        self.reverse = reverse
        self.age = age
        self.life = [
            dict(at=7, timeline="present", period="depicted", age=None),
            dict(at=2, timeline="present", period="depicted", age=age),
            dict(at=6, timeline="present", period="depicted", age=None, same_scene=True),
        ]
        self.mismatches = mismatches
        self.calls = []
        self.staging = []
        self.review_prompts = []
        self.answers = {}
        self.lines = [
            "Orin, aquí Pax, transmitiendo desde el arrecife.",
            f"Al comenzar el sondeo, {self.name} tenía {age} años.",
            "El sonar estaba en modo pasivo.",
            "Los bancos de peces se separaron.",
            "La marea cambió.",
            f"{self.name} llevaba un traje térmico y tenía ojos color ámbar y trenzas azules.",
            "Te vi encender la baliza." if reverse else "Activé el sonar para guiarte.",
            f"A los cuarenta años {self.name} dejó de bucear.",
        ]
        self.action = (
            "A male diver activates a beacon." if reverse else "A female diver scans the reef."
        )

    async def chat_function_call(self, messages, tools, tool_choice):
        key = tool_choice["function"]["name"]
        self.calls.append(key)
        if key in {"review_panel", "inspect_panel"}:
            self.review_prompts.append(messages[0]["content"])
        if self.answers.get(key):
            answer = self.answers[key].pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if key == "locate_shots":
            subject = dict(
                name=self.name,
                gender=self.gender,
                reference="addressee" if self.reverse else "narrator",
                age=self.age,
                age_at=2,
            )
            binding = dict(
                narrator="Pax",
                narrator_at=1,
                narrator_span="vi" if self.reverse else "Activé",
                addressee="Orin",
                addressee_at=1,
                addressee_span="Te" if self.reverse else "guiarte",
                subjects=[subject],
            )
            row = dict(first=7, last=7, timeline="present", context=[6], binding=binding)
        elif key == "stage_shots":
            self.staging.append(json.loads(messages[1]["content"])["panels"][0])
            wrong = len(self.staging) <= self.mismatches
            row = {
                "voice": "mixed",
                "people": [
                    dict(
                        name=self.other if wrong else self.name,
                        seen=7,
                        support=[6],
                        gender="male" if wrong else self.gender,
                        stage="teen",
                        life=[] if wrong else self.life,
                    )
                ],
            }
        elif key == "describe_shots":
            row = {
                "facts": [
                    dict(owner=self.name, field=field, category=category, phrase=value, at=6)
                    for field, category, value in [
                        ("hair", "eyes", "amber irises"),
                        ("hair", "expression", "startled gaze"),
                        ("hair", "scalp_hair", "blue braids"),
                        ("face", "held_object", "sonar transducer"),
                        ("outfit", "worn_garment", "thermal suit"),
                    ]
                ]
            }
        elif key == "verify_looks":
            row = {
                "checks": [
                    dict(index=0, verdict="translation", span="trenzas azules"),
                    dict(index=1, verdict="translation", span="traje térmico"),
                ]
            }
        elif key == "review_panel":
            return dict(
                consistent=True,
                visible_action=self.action,
                visible_people=[
                    dict(
                        name=self.name,
                        apparent_stage="child",
                        apparent_age=self.age,
                        hair="blue braids",
                        outfit="thermal suit",
                    )
                ],
            )
        else:
            return shot_response(key, self.name)
        return {"shots": [dict(panel_id="reef", **row)]}


def bind(tmp_path, provider):
    state = AgentState(out_dir=str(tmp_path), source_text=" ".join(provider.lines))
    panel = PagePanelSpec(
        panel_id="reef",
        action=provider.action,
        caption=provider.lines[6],
        characters=[provider.other],
    )
    state.pages = ComicPagePlanSet(
        unit_id="u", pages=[ComicPagePlan(page_id="sea", panels=[panel])]
    )
    asyncio.run(grounding.ground_shots(state, [panel], provider))
    return state, panel


def test_field_requires_a_compatible_semantic_category(tmp_path):
    state, panel = bind(tmp_path, Relay())
    person = panel.shot_decision.people["Pax"]
    assert person.hair == "blue braids"
    assert person.face == "" and panel.shot_decision.evidence["Pax"]["face"] == "unspecified"
    assert person.outfit == "thermal suit"
    assert "amber" not in tools.panel_prompt(state, panel)


def test_eye_fact_alone_does_not_supply_hair_or_hair_evidence(tmp_path):
    provider = Relay()
    fact = dict(owner="Pax", field="hair", category="eyes", at=6, phrase="iris ambarino")
    provider.answers["describe_shots"] = [{"shots": [dict(panel_id="reef", facts=[fact])]}]
    state, panel = bind(tmp_path, provider)
    shot = panel.shot_decision
    assert shot.people["Pax"].hair == "" and shot.evidence["Pax"]["hair"] == "unspecified"
    assert "iris ambarino" not in tools.panel_prompt(state, panel)


@pytest.mark.parametrize("reverse", [True, False])
def test_speaker_and_listener_are_not_interchangeable(tmp_path, reverse):
    provider = Relay(reverse=reverse)
    state, panel = bind(tmp_path, provider)
    stage = provider.staging[0]
    assert stage["caption"] == provider.lines[6] and stage["action"] == provider.action
    assert stage["binding"]["narrator"] == "Pax" and stage["binding"]["addressee"] == "Orin"
    assert stage["source"]["1"] == provider.lines[0]
    assert stage["source"]["2"] == provider.lines[1] and "8" not in stage["source"]
    assert list(panel.shot_decision.people) == [provider.name]
    assert provider.other not in tools.panel_prompt(state, panel)


@pytest.mark.parametrize("age", range(10, 28))
def test_age_outside_immediate_context_beats_an_uncited_stage(tmp_path, age):
    provider = Relay(age=age)
    _, panel = bind(tmp_path, provider)
    shot = panel.shot_decision
    person = shot.people["Pax"]
    assert person.age == age
    assert person.stage == ("child" if age <= 12 else "teen" if age <= 19 else "adult")
    assert shot.person_evidence["Pax"]["age"] == provider.lines[1]


def test_source_stage_without_a_number_beats_uncited_guess(tmp_path):
    provider = Relay()
    provider.lines[1] = "Pax era adulta al comenzar el sondeo."
    provider.life[1].update(age=None, stage="adult")
    subject = dict(name="Pax", stage="adult", stage_at=2)
    provider.answers["locate_shots"] = [
        {
            "shots": [
                dict(
                    panel_id="reef",
                    first=7,
                    last=7,
                    timeline="present",
                    context=[6],
                    binding=dict(subjects=[subject]),
                )
            ]
        }
    ]
    _, panel = bind(tmp_path, provider)
    shot = panel.shot_decision
    assert shot.people["Pax"].age is None and shot.people["Pax"].stage == "adult"
    assert shot.person_evidence["Pax"]["stage"] == provider.lines[1]


def test_staged_age_citation_is_not_an_appearance_support_id(tmp_path):
    provider = Relay()
    subject = dict(name="Pax")
    provider.answers["locate_shots"] = [
        {
            "shots": [
                dict(
                    panel_id="reef",
                    first=7,
                    last=7,
                    timeline="present",
                    context=[2, 6],
                    binding=dict(subjects=[subject]),
                )
            ]
        }
    ]
    person = dict(
        name="Pax", seen=7, stage="teen", age=12, age_at=2, support=[6], life=provider.life
    )
    provider.answers["stage_shots"] = [{"shots": [dict(panel_id="reef", people=[person])]}]
    _, panel = bind(tmp_path, provider)
    pax = panel.shot_decision.people["Pax"]
    assert (pax.age, pax.stage) == (12, "child")


def test_consistent_name_does_not_excuse_wrong_action_gender(tmp_path):
    provider = Relay()
    person = dict(name="Pax", seen=7, gender="male", life=[])
    provider.answers["stage_shots"] = [{"shots": [dict(panel_id="reef", people=[person])]}] * 2
    state, panel = bind(tmp_path, provider)
    assert provider.calls.count("stage_shots") == 2
    assert not panel.shot_decision.complete and not panel.resolved_cast
    with pytest.raises(ValueError, match="replan"):
        tools.panel_prompt(state, panel)


@pytest.mark.parametrize("wrong", [1, 2])
def test_disputed_subject_is_retried_once_before_description(tmp_path, wrong):
    provider = Relay(mismatches=wrong)
    state, panel = bind(tmp_path, provider)
    assert len(provider.staging) == 2 and provider.staging[1]["disagreement"]
    assert provider.calls.count("locate_shots") == 1
    if wrong == 1:
        assert list(panel.shot_decision.people) == ["Pax"]
        assert provider.action in tools.panel_prompt(state, panel)
    else:
        assert not panel.shot_decision.complete and "describe_shots" not in provider.calls
        with pytest.raises(ValueError, match="replan"):
            tools.panel_prompt(state, panel)


def test_only_disputed_shots_spend_a_second_staging_call(tmp_path):
    class Survey(Relay):
        async def chat_function_call(self, messages, tools, tool_choice):
            key = tool_choice["function"]["name"]
            panels = json.loads(messages[1]["content"])["panels"]
            self.calls.append((key, [p["panel_id"] for p in panels]))
            rows = []
            for panel in panels:
                panel_id = panel["panel_id"]
                person = "Pax" if panel_id == "reef" else "Orin"
                if key == "stage_shots" and len(self.calls) == 2:
                    person = "Pax"
                row = shot_response(key, person, panel_id=panel_id, sentence=7)
                rows.extend(row["shots"])
            return {"shots": rows}

    provider = Survey()
    provider.lines[6] = "Pax activó el sonar y Orin captó la señal."
    state = AgentState(out_dir=str(tmp_path), source_text=" ".join(provider.lines))
    panels = [
        PagePanelSpec(panel_id="reef", action=provider.action),
        PagePanelSpec(panel_id="receiver", action="The other diver receives the signal."),
    ]
    asyncio.run(grounding.ground_shots(state, panels, provider))
    assert provider.calls == [
        ("locate_shots", ["reef", "receiver"]),
        ("stage_shots", ["reef", "receiver"]),
        ("stage_shots", ["receiver"]),
        ("describe_shots", ["reef", "receiver"]),
    ]
    assert [list(s.shot_decision.people) for s in panels] == [["Pax"], ["Orin"]]


def rendered(tmp_path, provider, budget=10):
    state, panel = bind(tmp_path, provider)
    state.chat_budget = budget
    path = tmp_path / "sea.png"
    Image.new("RGB", (48, 64), "cyan").save(path)
    art = PanelArt(panel_id=panel.panel_id, page_id="sea", path=str(path), redraws=1)
    state.panels.append(art)
    return state, art, CountingChat(provider, state)


@pytest.mark.parametrize(
    "step,field", [("review_panel", "consistent"), ("inspect_panel", "people_match")]
)
@pytest.mark.parametrize("failures", [1, 2])
def test_malformed_review_retries_only_the_failed_step(tmp_path, step, field, failures):
    provider = Relay()
    state, art, chat = rendered(tmp_path, provider)
    bad = {"consistent": True} if step == "review_panel" else shot_response(step, "Pax")
    bad[field] = "private-invalid-input"
    provider.answers[step] = [bad] * failures
    asyncio.run(tools._review(state, chat, "reef"))
    assert provider.calls.count(step) == 2
    retry = provider.review_prompts[1 if step == "review_panel" else 2]
    assert field in retry and "private-invalid-input" not in retry
    if failures == 1:
        assert art.consistent and art.reviewed_shot and not art.review_failed
        assert state.chat_calls == 3
    else:
        assert art.consistent is None and art.review_failed and not art.reviewed_shot
        assert "ValidationError" in art.review_note and field in art.review_note
        assert "private-invalid-input" not in art.review_note
        assert state.reviewed_panel_ids() == []
        assert tools._letter_pages(state).startswith("cannot letter:")
        assert tools._export(state, tools.Decision(action="export")).startswith("export refused:")


def test_review_does_not_retry_without_enough_budget(tmp_path):
    provider = Relay()
    state, art, chat = rendered(tmp_path, provider, budget=2)
    provider.answers["inspect_panel"] = [{}]
    asyncio.run(tools._review(state, chat, "reef"))
    assert state.chat_calls == 2 and provider.calls.count("inspect_panel") == 1
    assert art.review_failed and "cast_supported" in art.review_note


def test_provider_diagnostic_never_echoes_the_payload(tmp_path):
    provider = Relay()
    state, art, chat = rendered(tmp_path, provider)
    error = RuntimeError("Agnes chat: no choices returned; Authorization: Bearer private-value")
    provider.answers["review_panel"] = [error, error]
    asyncio.run(tools._review(state, chat, "reef"))
    assert art.review_failed and art.consistent is None
    assert "RuntimeError" in art.review_note and "no choices" in art.review_note
    assert "private-value" not in art.review_note


def test_duplicate_review_reads_the_pixel_binding_not_just_the_verdict(tmp_path):
    provider = Relay()
    state, art, chat = rendered(tmp_path, provider)
    asyncio.run(tools._review(state, chat, "reef"))
    asyncio.run(tools._review(state, chat, "reef"))
    assert art.consistent and state.chat_calls == 2
    Image.new("RGB", (48, 64), "green").save(art.path)
    asyncio.run(tools._review(state, chat, "reef"))
    assert state.chat_calls == 4


class Festival:
    actions = ["Vela tunes the synth.", "Vela loops a chord.", "Vela taps a pad.", "Vela bows."]

    def __init__(self, replacements):
        self.replacements = replacements
        self.calls = Counter()
        self.steps = iter(
            [{"action": a} for a in ("read_chapter", "extract_cast", "build_bible", "plan_pages")]
            + [dict(action="render_panel", panel_id=f"set{i}") for i in range(4)]
            + [dict(action="redraw_panel", panel_id=f"set{i}") for i in range(replacements)]
            + [{"action": a} for a in ("letter_pages", "check_structure", "export", "finish")]
        )

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        key = tool_choice["function"]["name"]
        self.calls[key] += 1
        if key == "decide":
            return next(self.steps)
        if key == "extract_story_elements":
            return {"characters": [{"name": "Vela", "l1_prompt": "synth soloist"}]}
        if key == "reconcile_visual_bible":
            return {"canons": [{"canonical_name": "Vela"}]}
        if key == "plan_comic_pages":
            panels = [
                dict(panel_id=f"set{i}", action=a, caption=a) for i, a in enumerate(self.actions)
            ]
            return dict(unit_id="music", pages=[dict(page_id="encore", panels=panels)])
        if key in {"locate_shots", "stage_shots", "describe_shots"}:
            return {
                "shots": [
                    shot_response(key, "Vela", panel_id=f"set{i}", sentence=i + 1)["shots"][0]
                    for i in range(4)
                ]
            }
        if key == "review_panel":
            i = (self.calls[key] - 1) % 4
            return dict(
                consistent=True,
                visible_action=self.actions[i],
                visible_people=[dict(name="Vela", apparent_stage="adult")],
            )
        result = shot_response(key, "Vela")
        if self.calls[key] <= self.replacements:
            result["defects"] = ["cropped incorrectly"]
        return result

    async def generate_single_image(self, prompt, **kwargs):
        self.calls["image"] += 1
        return Image.new("RGB", (48, 64), (42, 24, self.calls["image"]))


@pytest.mark.parametrize("replacements, turns, calls", [(1, 13, 29), (2, 14, 32), (4, 16, 38)])
def test_four_panels_and_replacements_fit_the_director_budget(tmp_path, replacements, turns, calls):
    provider = Festival(replacements)
    state = fresh_state(
        " ".join(provider.actions),
        source_path="encore.txt",
        out_dir=str(tmp_path),
        image_budget=8,
        chat_budget=40,
        max_turns=24,
        require_review=True,
    )
    asyncio.run(run_comic_agent(state, provider, provider))
    assert state.status == "completed", state.observations
    assert provider.calls["review_panel"] == provider.calls["inspect_panel"] == state.image_calls
    assert state.image_calls == 4 + replacements
    assert provider.calls["decide"] == state.turns == turns
    assert state.chat_calls == calls
    assert all(art.consistent and art.reviewed_shot for art in state.panels)
    assert state.structure.ok and state.lettering and Path(state.export_path).is_file()
