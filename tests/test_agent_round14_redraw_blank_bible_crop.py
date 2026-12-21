"""Redraw reconcile, blank-paper review, bible locks, and object close crops."""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson, appearance_conflict, has_unplanned_text
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

TAVI = "Tavi"
ALIAS = "the racer"
NIA = "Nia"
BEAT = "Tavi sets a brass key on the desk."
NOTE = "The opening line of the note is written across the blank sheet."
ENVELOPE = "Top-down close-up of a sealed envelope on the table."
FACE = "Nia looks toward the window, eyes wet."
PLACEHOLDER = "no explicit description in source (left empty)"
STYLE_FACE = "cinematic manhua/comic panel composition"


def _pages(panel: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])])


def _grounded(
    tmp_path,
    *,
    action: str,
    source: str,
    shot: str = "medium",
    role: str = "action",
    characters: list[str] | None = None,
    people: dict[str, PanelPerson] | None = None,
    blank: bool = False,
    panel_id: str = "desk",
):
    names = characters or [TAVI]
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        chat_budget=20,
        image_budget=8,
        max_redraws=3,
        characters=[CharacterAsset(name=name) for name in names],
        bible={
            name: BibleCharacter(
                name=name,
                gender="female",
                face_lock="a narrow face",
                hair_lock="short dark hair",
                outfit_lock="a navy jacket over a white shirt",
            )
            for name in names
        },
    )
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        role=role,
        characters=names,
        setting_ref="a quiet desk",
    )
    cast = people or {
        name: PanelPerson(
            timeline="present",
            label=name,
            gender="female",
            stage="adult",
            face="a narrow face",
            hair="short dark hair",
            outfit="a navy jacket over a white shirt",
        )
        for name in names
    }
    decision = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=source,
        action=action,
        setting="a quiet desk",
        timeline="present",
        blank_paper=blank,
        people=cast,
    )
    decision.inputs = grounding.fingerprint(state, panel, decision)
    panel.shot_decision = decision
    state.pages = _pages(panel)
    return state, panel


class _Image:
    async def generate_single_image(self, prompt, **kwargs):
        self.prompt = prompt
        return Image.new("RGB", (16, 20), "white")


def _rejected_art(tmp_path, panel_id: str = "desk") -> PanelArt:
    path = tmp_path / f"{panel_id}.png"
    Image.new("RGB", (16, 20), "gray").save(path)
    return PanelArt(
        panel_id=panel_id,
        page_id="leaf",
        path=str(path),
        consistent=False,
        redraw_requested=True,
        reviewed_shot="prior",
    )


def test_redraw_reconciles_a_changed_complete_shot(tmp_path):
    state, panel = _grounded(tmp_path, action=BEAT, source=BEAT)
    state.panels = [_rejected_art(tmp_path)]
    panel.action = "Tavi slides the brass key across the desk."
    assert not grounding.current(state, panel)
    image = _Image()
    result = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id=panel.panel_id, note="tighter crop"),
            None,
            image,
        )
    )
    assert "ground the changed shot before use" not in result
    assert grounding.current(state, panel)
    assert panel.shot_decision.people[TAVI].stage == "adult"
    assert "drew" in result


def test_redraw_reconciles_after_more_source_text_is_read(tmp_path):
    state, panel = _grounded(tmp_path, action=BEAT, source=BEAT)
    state.panels = [_rejected_art(tmp_path)]
    state.source_text = BEAT + " Later she leaves the room."
    assert not grounding.current(state, panel)
    image = _Image()
    result = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id=panel.panel_id, note="fix the crop"),
            None,
            image,
        )
    )
    assert "ground the changed shot before use" not in result
    assert grounding.current(state, panel)
    assert panel.shot_decision.source_ids == [1]
    assert "drew" in result


def test_grounding_resolves_an_alias_without_keyerror(tmp_path):
    source = "Tavi sets a brass key on the desk."
    panels = [
        PagePanelSpec(
            panel_id="desk",
            action=source,
            shot="medium",
            characters=[TAVI],
        )
    ]

    def handler(name, payload):
        ids = [panel["panel_id"] for panel in payload["panels"]]
        if name == "locate_shots":
            return {
                "shots": [
                    dict(
                        panel_id=key,
                        first=1,
                        last=1,
                        timeline="present",
                        visual_action=source,
                        binding={"subjects": [{"name": TAVI}]},
                    )
                    for key in ids
                ]
            }
        if name == "stage_shots":
            return {
                "shots": [
                    {
                        "panel_id": key,
                        "people": [
                            {
                                "name": ALIAS,
                                "seen": 1,
                                "stage": "adult",
                                "age": None,
                                "life": [
                                    {
                                        "at": 1,
                                        "timeline": "present",
                                        "period": "depicted",
                                        "age": None,
                                        "stage": "adult",
                                    }
                                ],
                                "blocking": [{"at": 1, "span": "sets a brass key on the desk"}],
                            }
                        ],
                    }
                    for key in ids
                ]
            }
        return {"shots": [{"panel_id": key, "facts": []} for key in ids]}

    class Chat:
        async def chat_function_call(self, messages, tools, tool_choice):
            step = tool_choice["function"]["name"]
            payload = json.loads(messages[1]["content"])
            return handler(step, payload)

    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chat_budget=40,
        require_grounding=True,
        characters=[CharacterAsset(name=TAVI, aliases=[ALIAS])],
        bible={TAVI: BibleCharacter(name=TAVI, aliases=[ALIAS], gender="female")},
    )
    asyncio.run(grounding.ground_shots(state, panels, Chat()))
    shot = panels[0].shot_decision
    assert shot is not None
    assert TAVI in shot.people
    assert ALIAS not in shot.people
    cast = grounding.Cast(
        panel_id="desk",
        people=[
            grounding.Depiction(
                name=ALIAS,
                seen=1,
                life=[
                    grounding.LifeCitation(
                        at=1, timeline="present", period="depicted", age=None, stage="adult"
                    )
                ],
                blocking=[grounding.BlockingSpan(at=1, span="sets a brass key on the desk")],
            )
        ],
    )
    panel = {
        "moment_ids": [1],
        "life_candidates": {TAVI: []},
        "source": {1: source},
        "nearby": {},
    }
    assert grounding._missing_citations(panel, cast) == ""
    bound = ShotDecision(
        grounded=True,
        source_ids=[1],
        timeline="present",
        binding=ShotBinding(subjects=[ActionSubject(name=TAVI)]),
    )
    grounding._bind(bound, cast, {1: source}, {TAVI: []}, {})
    assert TAVI in bound.people or ALIAS in bound.people


class _ReviewChat:
    def __init__(self):
        self.review_input = ""
        self.inspect_shot = {}

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            self.review_input = messages[1]["content"][0]["text"]
            return dict(
                consistent=True,
                visible_people=[],
                visible_action="a blank sheet",
                age_consistent=True,
                stage_consistent=True,
                action_consistent=True,
                readable_text=[],
            )
        self.inspect_shot = json.loads(messages[1]["content"][0]["text"])["shot"]
        return dict(
            cast_supported=True,
            people_match=True,
            action_matches=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        )


def test_blank_paper_review_expects_unmarked_paper_not_visible_writing(tmp_path):
    state, panel = _grounded(
        tmp_path,
        action=NOTE,
        source="The sheet is blank.",
        shot="extreme_close",
        role="detail",
        blank=True,
        panel_id="sheet",
    )
    path = tmp_path / "sheet.png"
    Image.new("RGB", (16, 20), "white").save(path)
    art = PanelArt(panel_id="sheet", page_id="leaf", path=str(path))
    state.panels = [art]
    chat = _ReviewChat()
    asyncio.run(tools._compare_art(state, chat, panel, art, "data:image/png;base64,xx"))
    review = chat.review_input.casefold()
    assert "opening line" not in review
    assert "written across" not in review
    assert "blank" in review and "unmarked" in review
    inspected = (chat.inspect_shot.get("action") or "").casefold()
    assert "opening line" not in inspected
    assert chat.inspect_shot.get("blank_paper") is True


def test_blank_paper_review_still_rejects_readable_text():
    assert has_unplanned_text("the page shows readable words", ["hello"], set())


def test_adult_review_still_rejects_a_child_drawing():
    adult = PanelPerson(timeline="present", label=TAVI, stage="adult", age=36)
    assert (
        appearance_conflict(adult, VisiblePerson(name=TAVI, apparent_stage="child", apparent_age=9))
        == "stage"
    )


def test_bible_placeholders_and_style_boilerplate_are_stripped(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=BEAT,
        characters=[CharacterAsset(name=TAVI)],
        bible={
            TAVI: BibleCharacter(
                name=TAVI,
                gender="female",
                face_lock=STYLE_FACE,
                hair_lock=PLACEHOLDER,
                outfit_lock=PLACEHOLDER,
                stage_faces={"adult@present": STYLE_FACE},
                stage_hair={"adult@present": PLACEHOLDER},
                stage_outfits={"adult@present": "not specified"},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    row = state.bible[TAVI]
    blob = " ".join(
        [
            row.face_lock,
            row.hair_lock,
            row.outfit_lock,
            *row.stage_faces.values(),
            *row.stage_hair.values(),
            *row.stage_outfits.values(),
        ]
    ).casefold()
    assert "no explicit description" not in blob
    assert "left empty" not in blob
    assert "not specified" not in blob
    assert "cinematic" not in blob
    assert "manhua" not in blob
    assert "panel composition" not in blob
    assert row.hair_lock == ""
    assert row.outfit_lock == ""


def test_object_close_shot_omits_the_character_portrait(tmp_path):
    state, panel = _grounded(
        tmp_path,
        action=ENVELOPE,
        source="The sealed envelope lay on the table.",
        shot="close",
        role="action",
        characters=[NIA],
        panel_id="prop",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "face: a narrow face" not in prompt
    assert "hair: short dark hair" not in prompt
    assert "outfit:" not in prompt
    assert "the only people in the image are" not in prompt


def test_character_close_shot_holding_a_prop_keeps_the_portrait(tmp_path):
    state, panel = _grounded(
        tmp_path,
        action="Nia holds a sealed envelope toward the window.",
        source="Nia holds a sealed envelope toward the window.",
        shot="close",
        role="action",
        characters=[NIA],
        panel_id="hold",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "face: a narrow face" in prompt
    assert "hair: short dark hair" in prompt


def test_face_close_shot_keeps_the_character_portrait(tmp_path):
    state, panel = _grounded(
        tmp_path,
        action=FACE,
        source=FACE,
        shot="close",
        role="reaction",
        characters=[NIA],
        panel_id="face",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "face: a narrow face" in prompt
    assert "hair: short dark hair" in prompt
