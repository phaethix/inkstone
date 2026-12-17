"""Grounding contracts for a ceramics competition, with no network calls."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState
from core.schemas import PagePanelSpec


class Ceramics:
    def __init__(self, lines, *, moment=1, timeline="present"):
        self.lines = lines
        self.moment = moment
        self.timeline = timeline
        self.context = []
        self.subject = {"name": "Tavi"}
        self.person = {
            "name": "Tavi",
            "seen": moment,
            "life": [citation(moment, timeline=timeline)],
        }
        self.facts = []
        self.checks = []
        self.requests = {}

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        assert name not in self.requests, "each pass should be batched and bounded"
        self.requests[name] = json.loads(messages[1]["content"])["panels"][0]
        if name == "locate_shots":
            row = dict(
                first=self.moment,
                last=self.moment,
                timeline=self.timeline,
                context=self.context,
                binding={"subjects": [self.subject]},
            )
        elif name == "stage_shots":
            row = dict(people=[self.person])
        elif name == "describe_shots":
            row = dict(facts=self.facts)
        else:
            assert name == "verify_looks"
            row = dict(checks=self.checks)
        return {"shots": [dict(panel_id="wheel", **row)]}

    def bind(self, tmp_path, action="Tavi shapes a clay vase."):
        state = AgentState(source_text="\n".join(self.lines), out_dir=str(tmp_path))
        panel = PagePanelSpec(panel_id="wheel", action=action)
        asyncio.run(grounding.ground_shots(state, [panel], self))
        shot = panel.shot_decision
        assert shot.complete and shot.grounded
        return shot, tools.panel_prompt(state, panel)


def citation(at, *, age=None, stage="", timeline="present", period="depicted"):
    return dict(at=at, timeline=timeline, period=period, age=age, stage=stage)


@pytest.mark.parametrize(
    "source,number,stage",
    [
        ("À neuf ans, Tavi façonne un vase.", 9, "child"),
        ("十六歳のTaviがろくろで花瓶を作る。", 16, "teen"),
        ("Tavi, de treinta y cuatro años, modela un jarrón.", 34, "adult"),
    ],
)
def test_stage_only_anchor_recovers_numeric_age_from_its_assertion(tmp_path, source, number, stage):
    chat = Ceramics([source])
    chat.subject.update(age=None, age_at=None, stage="adult", stage_at=1)
    chat.person.update(age=None, age_at=None, stage="adult", explicit_stage_at=1)
    chat.person["life"] = [citation(1, age=number)]
    shot, prompt = chat.bind(tmp_path)
    person = shot.people["Tavi"]
    assert (person.age, person.stage) == (number, stage)
    assert shot.person_evidence["Tavi"]["age"] == source
    assert "stage" not in shot.person_evidence["Tavi"]
    assert f"about {number} years old" in prompt


def test_non_age_number_cannot_supply_age(tmp_path):
    chat = Ceramics(["Tavi shapes a vase in round eight."])
    chat.subject.update(age=8, age_at=1)
    chat.person.update(stage="adult", age=8, age_at=1, life=[citation(1)])
    shot, prompt = chat.bind(tmp_path)
    assert shot.people["Tavi"].age is None
    assert "age" not in shot.person_evidence["Tavi"]
    assert "years old" not in prompt


@pytest.mark.parametrize("timeline", ["past", "present"])
def test_wrong_timeline_binding_cannot_override_the_depicted_period(tmp_path, timeline):
    lines = [
        "Tavi was a young apprentice shaping a vase.",
        "Tavi, now sixty, judges the entries.",
    ]
    past = timeline == "past"
    moment, wrong = (1, 2) if past else (2, 1)
    chat = Ceramics(lines, moment=moment, timeline=timeline)
    chat.context = [wrong]
    chat.subject.update(stage="adult" if past else "child", stage_at=wrong)
    if past:
        chat.subject.update(age=60, age_at=wrong)
    chat.person.update(
        stage="teen" if past else "adult",
        life=[
            citation(1, timeline="past", stage="teen"),
            citation(2, timeline="present", age=60),
        ],
    )
    shot, _ = chat.bind(tmp_path, lines[moment - 1])
    person = shot.people["Tavi"]
    assert (person.age, person.stage) == ((None, "teen") if past else (60, "adult"))
    assert lines[wrong - 1] not in shot.person_evidence["Tavi"].values()
    assert wrong not in shot.context_ids
    assert shot.binding.subjects[0].stage_at != wrong
    assert shot.binding.subjects[0].age_at != wrong


@pytest.mark.parametrize("stage_at", [2, None])
def test_rejected_citation_cannot_reappear_as_an_uncited_stage(tmp_path, stage_at):
    chat = Ceramics(["Tavi shapes a vase.", "Now Tavi is an elder."], timeline="past")
    chat.subject.update(stage="elder", stage_at=2)
    chat.person.update(stage="elder", explicit_stage_at=stage_at)
    chat.person["life"].append(citation(2, stage="elder"))
    shot, _ = chat.bind(tmp_path)
    assert shot.people["Tavi"].stage == ""
    assert shot.person_evidence["Tavi"] == {"seen": chat.lines[0]}


def test_same_timeline_other_age_loses_to_depicted_sentence(tmp_path):
    lines = ["Tavi competed at nine.", "At sixteen Tavi shaped a porcelain vase."]
    chat = Ceramics(lines, moment=2, timeline="past")
    chat.subject.update(stage="child", stage_at=1, age=9, age_at=1)
    chat.person.update(
        stage="child",
        explicit_stage_at=1,
        age=None,
        age_at=None,
        life=[
            citation(1, timeline="past", period="other", age=9, stage="child"),
            citation(2, timeline="past", age=16),
        ],
    )
    shot, _ = chat.bind(tmp_path)
    assert (shot.people["Tavi"].age, shot.people["Tavi"].stage) == (16, "teen")
    assert shot.person_evidence["Tavi"]["age"] == lines[1]
    assert lines[0] not in shot.person_evidence["Tavi"].values()
    assert 1 not in shot.context_ids


def test_later_recollection_can_date_the_depicted_event(tmp_path):
    chat = Ceramics(
        [
            "Tavi shaped a vase for the regional final.",
            "The archive now confirms Tavi was twelve at that final.",
        ],
        timeline="past",
    )
    chat.subject.update(stage_at=2, stage="teen")
    chat.person.update(stage="teen")
    chat.person["life"].append(citation(2, age=12, timeline="past"))
    shot, _ = chat.bind(tmp_path)
    assert (shot.people["Tavi"].age, shot.people["Tavi"].stage) == (12, "child")
    assert shot.person_evidence["Tavi"]["age"] == chat.lines[1]
    assert 2 in shot.context_ids


def test_missed_citation_uses_only_the_one_staging_retry(tmp_path):
    class Missed(Ceramics):
        async def chat_function_call(self, messages, tools, tool_choice):
            if tool_choice["function"]["name"] == "stage_shots" and "stage_shots" in self.requests:
                panel = json.loads(messages[1]["content"])["panels"][0]
                assert "2" in panel["disagreement"]
                self.person["life"].append(citation(2, age=9))
                return {"shots": [dict(panel_id="wheel", people=[self.person])]}
            return await super().chat_function_call(messages, tools, tool_choice)

    chat = Missed(["Tavi shapes a clay vase.", "Tavi is nine at the competition."])
    chat.subject.update(stage_at=2, stage="child")
    shot, _ = chat.bind(tmp_path)
    assert shot.people["Tavi"].age == 9 and shot.person_evidence["Tavi"]["age"] == chat.lines[1]


@pytest.mark.parametrize(
    "source,phrase,span,verdict,expected",
    [
        ("Tavi shapes a vase.", "green overalls", "", "unsupported", ""),
        ("Tavi shapes a vase.", "green overalls", "green overalls", "literal", ""),
        (
            "Tavi in green overalls shapes a vase.",
            "Tavi in green overalls",
            "Tavi in green overalls",
            "unsupported",
            "",
        ),
        ("Tavi holds green overalls.", "green overalls", "green overalls", "unsupported", ""),
        (
            "Tavi wears green overalls.",
            "green overalls",
            "green overalls",
            "literal",
            "green overalls",
        ),
        (
            "Tavi lleva un mono verde.",
            "green overalls",
            "mono verde",
            "translation",
            "green overalls",
        ),
        ("Tavi lleva un mono verde.", "velvet cape", "mono verde", "unsupported", ""),
    ],
)
def test_look_requires_an_atomic_assertion_in_the_cited_sentence(
    tmp_path, source, phrase, span, verdict, expected
):
    chat = Ceramics([source])
    chat.person["support"] = [1]
    chat.facts = [dict(owner="Tavi", at=1, phrase=phrase, field="outfit", category="worn_garment")]
    chat.checks = [dict(index=0, span=span, verdict=verdict)]
    action = "Tavi in green overalls spins the wheel."
    shot, _ = chat.bind(tmp_path, action)
    assert shot.people["Tavi"].outfit == expected
    assert shot.evidence["Tavi"]["outfit"] == (source if expected else "unspecified")
    assert shot.look_spans.get("Tavi", {}).get("outfit") == (span if expected else None)
    for step in ("describe_shots", "verify_looks"):
        assert action not in json.dumps(chat.requests[step])
    assert chat.requests["verify_looks"]["facts"][0]["sentence"] == source


def test_verifier_cannot_borrow_another_sentence_or_another_field(tmp_path):
    chat = Ceramics(["Tavi wears a red apron.", "Tavi trims a rim."])
    chat.context = [2]
    chat.person["support"] = [1, 2]
    chat.person["life"].append(dict(citation(2), same_scene=True))
    chat.facts = [
        dict(owner="Tavi", at=2, phrase="red apron", field="outfit", category="worn_garment"),
        dict(owner="Tavi", at=1, phrase="red apron", field="hair", category="scalp_hair"),
    ]
    chat.checks = [
        dict(index=0, span="red apron", verdict="literal"),
        dict(index=1, span="red apron", verdict="unsupported"),
    ]
    shot, _ = chat.bind(tmp_path)
    assert shot.people["Tavi"].outfit == shot.people["Tavi"].hair == ""
    assert set(shot.evidence["Tavi"].values()) == {"unspecified"}


def test_two_panels_share_one_verification_and_keep_proofs_separate(tmp_path):
    class Batch:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            rows = []
            for panel in json.loads(messages[1]["content"])["panels"]:
                key = panel["panel_id"]
                at = 1 if key == "kiln" else 2
                if name == "locate_shots":
                    row = dict(
                        first=at,
                        last=at,
                        timeline="present",
                        binding=dict(subjects=[dict(name="Tavi")]),
                    )
                elif name == "stage_shots":
                    row = dict(
                        people=[dict(name="Tavi", seen=at, support=[at], life=[citation(at)])]
                    )
                elif name == "describe_shots":
                    row = dict(
                        facts=[
                            dict(
                                owner="Tavi",
                                at=at,
                                field="outfit",
                                category="worn_garment",
                                phrase="heat gloves",
                            )
                        ]
                    )
                else:
                    assert name == "verify_looks"
                    row = dict(checks=[dict(index=0, span="heat gloves", verdict="literal")])
                rows.append(dict(panel_id=key, **row))
            return {"shots": rows[::-1]}

    state = AgentState(
        out_dir=str(tmp_path),
        chat_budget=4,
        source_text="Tavi wears heat gloves at the kiln. Tavi mixes glaze.",
    )
    panels = [
        PagePanelSpec(panel_id="kiln", action="Tavi checks the kiln."),
        PagePanelSpec(panel_id="mix", action="Tavi blends glaze."),
    ]
    asyncio.run(grounding.ground_shots(state, panels, CountingChat(Batch(), state)))
    assert state.chat_calls == 4
    assert [p.shot_decision.people["Tavi"].outfit for p in panels] == ["heat gloves", ""]
