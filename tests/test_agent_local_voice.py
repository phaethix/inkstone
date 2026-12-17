"""The grammatical voice and the evidence window belong to a single shot."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.state import AgentState, ChapterRef
from core.schemas import PagePanelSpec

LINES = [
    "Je te retransmets les relevés depuis la station polaire.",
    "À dix-huit ans, Iska pilote le premier drone de la course.",
    "Ses cheveux sont tressés et sa combinaison est jaune.",
    "Iska franchit la dernière balise.",
    "À trente-six ans, Iska portera une tunique violette.",
    "Le menton d’Iska est carré.",
]


class Race:
    def __init__(self):
        self.requests = {}
        self.binding = dict(
            narrator="Fio",
            narrator_at=1,
            narrator_span="Je",
            addressee="Elun",
            addressee_at=1,
            addressee_span="te",
            subjects=[dict(name="Iska", reference="addressee")],
        )
        self.voice = "third"
        self.timeline = "present"
        self.age_period = "depicted"
        self.same_scene = True
        self.span = "combinaison est jaune"

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        panel = json.loads(messages[1]["content"])["panels"][0]
        self.requests[name] = panel
        if name == "locate_shots":
            row = dict(first=4, last=4, timeline=self.timeline, context=[], binding=self.binding)
        elif name == "stage_shots":
            nearby = panel.get("nearby", {})
            life = [dict(at=4, timeline=self.timeline, period="depicted", age=None)]
            for at in (2, 3, 5, 6):
                if str(at) in nearby:
                    life.append(
                        dict(
                            at=at,
                            timeline="present",
                            period=self.age_period if at != 5 else "other",
                            same_scene=self.same_scene,
                            age={2: 18, 5: 36}.get(at),
                        )
                    )
            row = dict(
                voice=self.voice,
                people=[
                    dict(
                        name="Iska",
                        seen=4,
                        life=life,
                        support=[3, 5, 6],
                    )
                ],
            )
        elif name == "describe_shots":
            row = dict(
                facts=[
                    dict(owner="Iska", at=at, field=field, category=category, phrase=phrase)
                    for at, field, category, phrase in (
                        (5, "outfit", "worn_garment", "violet tunic"),
                        (3, "hair", "scalp_hair", "braids"),
                        (3, "outfit", "worn_garment", "yellow flight suit"),
                        (6, "face", "facial_feature", "square chin"),
                    )
                ]
            )
        else:
            assert name == "verify_looks"
            row = dict(
                checks=[
                    dict(index=0, verdict="translation", span="cheveux sont tressés"),
                    dict(index=1, verdict="translation", span=self.span),
                    dict(index=2, verdict="translation", span="menton d’Iska est carré"),
                ]
            )
        return {"shots": [dict(panel_id="race", **row)]}


def resolve(tmp_path, chat):
    chapters = [
        ChapterRef(index=0, read=True, text=" ".join(LINES)),
        ChapterRef(index=1, read=True, text="Iska construit un dirigeable."),
    ]
    state = AgentState(out_dir=str(tmp_path), chapters=chapters)
    panel = PagePanelSpec(panel_id="race", action="Iska crosses the last checkpoint.")
    asyncio.run(grounding.ground_shots(state, [panel], chat))
    return state, panel


def test_chapter_viewpoint_does_not_own_a_third_person_event(tmp_path):
    chat = Race()
    _, panel = resolve(tmp_path, chat)
    shot = panel.shot_decision
    assert shot.complete and list(shot.people) == ["Iska"]
    assert not shot.binding.narrator and not shot.binding.addressee
    assert shot.binding.subjects[0].reference == "other"
    staged = chat.requests["stage_shots"]["binding"]
    assert not staged["narrator"] and not staged["addressee"]
    assert 1 not in shot.context_ids


def test_independent_voice_read_rejects_false_local_speaker_claim(tmp_path):
    chat = Race()
    chat.binding.update(narrator_span="Iska", addressee_span="balise")
    _, panel = resolve(tmp_path, chat)
    shot = panel.shot_decision
    assert shot.complete and shot.binding.subjects[0].reference == "other"
    assert not shot.binding.narrator and not shot.binding.addressee


def test_empty_locator_context_can_recover_local_age_and_verified_looks(tmp_path):
    chat = Race()
    state, panel = resolve(tmp_path, chat)
    shot = panel.shot_decision
    assert shot.complete
    assert "7" not in chat.requests["stage_shots"]["nearby"]
    assert shot.context_ids == [2, 3, 6]
    person = shot.people["Iska"]
    assert (person.age, person.stage) == (18, "teen")
    assert (person.hair, person.outfit, person.face) == (
        "braids",
        "yellow flight suit",
        "square chin",
    )
    assert shot.person_evidence["Iska"]["age"] == LINES[1]
    assert shot.evidence["Iska"]["hair"] == shot.evidence["Iska"]["outfit"] == LINES[2]
    assert shot.look_spans["Iska"]["outfit"] == chat.span
    assert "5" not in chat.requests["describe_shots"]["source"]
    assert "yellow flight suit" in tools.panel_prompt(state, panel)


@pytest.mark.parametrize("reason", ["timeline", "period", "scene"])
def test_proximity_cannot_admit_unrelated_evidence(tmp_path, reason):
    chat = Race()
    if reason == "timeline":
        chat.timeline = "past"
    elif reason == "period":
        chat.age_period = "other"
    else:
        chat.same_scene = False
    _, panel = resolve(tmp_path, chat)
    shot = panel.shot_decision
    assert shot.complete and not shot.context_ids
    person = shot.people["Iska"]
    assert person.age is None and not (person.hair or person.face or person.outfit)
    assert "verify_looks" not in chat.requests


def test_nearby_outfit_still_requires_verbatim_proof(tmp_path):
    chat = Race()
    chat.span = "combinaison de vol dorée"
    _, panel = resolve(tmp_path, chat)
    shot = panel.shot_decision
    assert shot.people["Iska"].hair == "braids"
    assert not shot.people["Iska"].outfit
    assert shot.evidence["Iska"]["outfit"] == "unspecified"


def test_omitted_look_citation_can_be_recovered_by_the_bounded_staging_retry(tmp_path):
    class Omission(Race):
        attempts = 0

        async def chat_function_call(self, messages, tools, tool_choice):
            result = await super().chat_function_call(messages, tools, tool_choice)
            if tool_choice["function"]["name"] == "stage_shots":
                self.attempts += 1
                person = result["shots"][0]["people"][0]
                if self.attempts == 1:
                    person["life"] = [row for row in person["life"] if row["at"] != 3]
            return result

    chat = Omission()
    _, panel = resolve(tmp_path, chat)
    assert chat.attempts == 2
    assert panel.shot_decision.people["Iska"].outfit == "yellow flight suit"
