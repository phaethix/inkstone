"""Cast, outfit, stage, action, blank-paper, and object-crop prompt locks."""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import deterministic_outfit_lock
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

OREN = "Oren"
LINA = "Lina"
MALE_OUTFIT = "a navy jacket over a white shirt and dark trousers"
FEMALE_OUTFIT = "a cream blouse with a long charcoal skirt"
READ = "Oren sits rigidly reading a folded card."
QUOTE = "I sat beside the cot for a long while and watched the lamp."


def _pages(panel: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])])


def _state(tmp_path, source: str) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=20,
        characters=[
            CharacterAsset(name=OREN, role="clerk"),
            CharacterAsset(name=LINA, role="nurse"),
        ],
        bible={
            OREN: BibleCharacter(
                name=OREN,
                gender="male",
                role="clerk",
                face_lock="a narrow face",
                hair_lock="short dark hair",
                outfit_lock=MALE_OUTFIT,
                stage_outfits={"adult@present": MALE_OUTFIT},
            ),
            LINA: BibleCharacter(
                name=LINA,
                gender="female",
                role="nurse",
                face_lock="a round face",
                hair_lock="dark hair in a knot",
                outfit_lock=FEMALE_OUTFIT,
                stage_outfits={"adult@present": FEMALE_OUTFIT},
            ),
        },
    )


def _grounded_panel(state, panel, people, action, source, *, shot="medium", blank=False):
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting="a quiet room",
        timeline="present",
        blank_paper=blank,
        people=people,
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = _pages(panel)
    return panel


def test_unknown_gender_fallback_is_not_a_feminine_garment():
    outfit = deterministic_outfit_lock("Tavi").casefold()
    assert "skirt" not in outfit and "blouse" not in outfit and "dress" not in outfit


def test_two_person_prompt_keeps_each_outfit_on_its_owner(tmp_path):
    state = _state(tmp_path, "Oren and Lina stand at the desk.")
    panel = PagePanelSpec(
        panel_id="desk",
        action="Oren and Lina stand at the desk.",
        shot="medium",
        characters=[OREN, LINA],
    )
    _grounded_panel(
        state,
        panel,
        {
            OREN: PanelPerson(
                timeline="present",
                label=OREN,
                gender="male",
                stage="adult",
                outfit="a grey pleated skirt with a white blouse",
            ),
            LINA: PanelPerson(
                timeline="present",
                label=LINA,
                gender="female",
                stage="adult",
                outfit=FEMALE_OUTFIT,
            ),
        },
        "Oren and Lina stand at the desk.",
        "Oren and Lina stand at the desk.",
    )
    prompt = tools.panel_prompt(state, panel)
    male = prompt.split("identity: person A;", 1)[1].split("identity:", 1)[0]
    female = prompt.split("identity: person B;", 1)[1].split("the only people", 1)[0]
    assert "gender: male" in male
    assert "skirt" not in male.casefold() and "blouse" not in male.casefold()
    assert "jacket" in male.casefold() or "shirt" in male.casefold()
    assert "skirt" in female.casefold() or "blouse" in female.casefold()
    assert MALE_OUTFIT not in female


class SwapChat:
    def __init__(self, visual_action: str, staged: list[str], source_stage: str, source_age: int):
        self.visual_action = visual_action
        self.staged = staged
        self.source_stage = source_stage
        self.source_age = source_age

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        shots = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                shots.append(
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=self.visual_action,
                        binding={
                            "narrator": LINA,
                            "narrator_at": 1,
                            "narrator_span": "I",
                            "subjects": [
                                {"name": name, "reference": "narrator"} for name in self.staged
                            ],
                        },
                    )
                )
            elif step == "stage_shots":
                shots.append(
                    {
                        "panel_id": key,
                        "people": [
                            {
                                "name": name,
                                "seen": 1,
                                "stage": self.source_stage,
                                "age": self.source_age,
                                "gender": "female" if name == LINA else "male",
                                "life": [
                                    {
                                        "at": 1,
                                        "timeline": "present",
                                        "period": "depicted",
                                        "age": self.source_age,
                                        "stage": self.source_stage,
                                    }
                                ],
                                "blocking": [{"at": 1, "span": self.visual_action}],
                            }
                            for name in self.staged
                        ],
                    }
                )
            else:
                shots.append({"panel_id": key, "facts": []})
        return {"shots": shots}


def test_planned_subject_is_not_replaced_by_another_narrator(tmp_path):
    source = QUOTE + " Oren sits rigidly reading a folded card."
    state = _state(tmp_path, source)
    panel = PagePanelSpec(
        panel_id="card",
        action=READ,
        shot="medium",
        timeline="present",
        characters=[OREN],
    )
    asyncio.run(
        grounding.ground_shots(
            state,
            [panel],
            SwapChat(QUOTE, [LINA], "adult", 29),
        )
    )
    shot = panel.shot_decision
    assert OREN in shot.people
    assert LINA not in shot.people
    assert shot.people[OREN].gender in {"male", "unknown"}
    assert "his hand" not in (shot.action or "").casefold() or OREN in shot.action


def test_other_speakers_quote_is_not_the_readers_visible_action(tmp_path):
    source = QUOTE + " Oren sits rigidly reading a folded card."
    state = _state(tmp_path, source)
    panel = PagePanelSpec(
        panel_id="card",
        action=READ,
        shot="medium",
        timeline="present",
        characters=[OREN],
    )
    asyncio.run(
        grounding.ground_shots(
            state,
            [panel],
            SwapChat(QUOTE, [OREN], "adult", 36),
        )
    )
    action = (panel.shot_decision.action or "").casefold()
    assert "reading" in action or "card" in action
    assert "cot" not in action
    assert "i sat" not in action


def test_scene_age_does_not_restage_the_other_character(tmp_path):
    source = "Lina, fifteen, waits by the window. Oren stands beside the desk."
    state = _state(tmp_path, source)
    state.bible[LINA].stage_faces = {
        "teen@present": "a younger face",
        "adult@present": "a round face",
    }
    panel = PagePanelSpec(
        panel_id="window",
        action="Oren stands beside the desk while Lina waits by the window.",
        shot="medium",
        timeline="present",
        characters=[OREN, LINA],
    )

    class AgeChat(SwapChat):
        async def chat_function_call(self, messages, tools, tool_choice):
            step = tool_choice["function"]["name"]
            panels = json.loads(messages[1]["content"])["panels"]
            shots = []
            for item in panels:
                key = item["panel_id"]
                if step == "locate_shots":
                    shots.append(
                        dict(
                            panel_id=key,
                            first=1,
                            last=2,
                            timeline="present",
                            visual_action=item.get("action"),
                            binding={"subjects": [{"name": OREN}, {"name": LINA}]},
                        )
                    )
                elif step == "stage_shots":
                    shots.append(
                        {
                            "panel_id": key,
                            "people": [
                                {
                                    "name": OREN,
                                    "seen": 2,
                                    "stage": "teen",
                                    "age": 15,
                                    "gender": "male",
                                    "life": [
                                        {
                                            "at": 1,
                                            "timeline": "present",
                                            "period": "depicted",
                                            "age": 15,
                                            "stage": "teen",
                                        }
                                    ],
                                    "blocking": [{"at": 2, "span": "stands beside the desk"}],
                                },
                                {
                                    "name": LINA,
                                    "seen": 1,
                                    "stage": "teen",
                                    "age": 15,
                                    "gender": "female",
                                    "life": [
                                        {
                                            "at": 1,
                                            "timeline": "present",
                                            "period": "depicted",
                                            "age": 15,
                                            "stage": "teen",
                                        }
                                    ],
                                    "blocking": [{"at": 1, "span": "waits by the window"}],
                                },
                            ],
                        }
                    )
                else:
                    shots.append({"panel_id": key, "facts": []})
            return {"shots": shots}

    asyncio.run(grounding.ground_shots(state, [panel], AgeChat("", [], "teen", 15)))
    people = panel.shot_decision.people
    assert people[LINA].stage == "teen"
    assert people[OREN].stage != "teen"
    assert people[OREN].age != 15


def test_blank_paper_prompt_drops_handwriting_clauses(tmp_path):
    state = _state(tmp_path, "The sheet is blank.")
    action = (
        "A line of small unsteady handwritten characters across the top of the sheet. "
        "纸页上方有一行歪斜的手写字。"
    )
    panel = PagePanelSpec(
        panel_id="sheet",
        action=action,
        shot="extreme_close",
        role="detail",
        characters=[OREN],
    )
    _grounded_panel(
        state,
        panel,
        {
            OREN: PanelPerson(
                timeline="present",
                label=OREN,
                gender="male",
                stage="adult",
                face="a narrow face",
                hair="short dark hair",
                outfit=MALE_OUTFIT,
            )
        },
        action,
        "The sheet is blank.",
        shot="extreme_close",
        blank=True,
    )
    state.panels = [
        PanelArt(
            panel_id="sheet",
            page_id="leaf",
            redraw_requested=True,
            consistent=False,
            review_checks={"inspection_defects_present": True, "readable_text": True},
        )
    ]
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "completely blank" in prompt and "unmarked paper" in prompt
    assert "handwritten characters" not in prompt
    assert "手写" not in prompt
    if "correction:" in prompt:
        correction = prompt.split("correction:", 1)[1]
        assert "handwritten characters" not in correction
        assert "手写" not in correction


def test_object_extreme_close_omits_the_character_portrait(tmp_path):
    state = _state(tmp_path, "The folded card lay on the desk.")
    panel = PagePanelSpec(
        panel_id="card",
        action="Extreme close-up of a folded card on the desk.",
        shot="extreme_close",
        role="detail",
        characters=[OREN],
    )
    _grounded_panel(
        state,
        panel,
        {
            OREN: PanelPerson(
                timeline="present",
                label=OREN,
                gender="male",
                stage="adult",
                face="a narrow face",
                hair="short dark hair",
                outfit=MALE_OUTFIT,
            )
        },
        "Extreme close-up of a folded card on the desk.",
        "The folded card lay on the desk.",
        shot="extreme_close",
        blank=True,
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "extreme close-up" in prompt
    assert "face: a narrow face" not in prompt
    assert "hair: short dark hair" not in prompt
    assert "outfit:" not in prompt
    assert "the only people in the image are" not in prompt


def test_adult_review_still_rejects_a_child_or_teen_drawing():
    adult = PanelPerson(timeline="present", label=OREN, stage="adult", age=36)
    assert (
        appearance_conflict(adult, VisiblePerson(name=OREN, apparent_stage="child", apparent_age=9))
        == "stage"
    )
    assert (
        appearance_conflict(adult, VisiblePerson(name=OREN, apparent_stage="teen", apparent_age=15))
        == "stage"
    )
