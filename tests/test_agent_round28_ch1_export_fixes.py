"""Round 28 Chapter 1 export blockers from the live 2-chapter E2E.

``p1_04`` still asked for blank unmarked paper on scrawled envelope pages,
``p1_02`` mixed a hands-only crop with an upper-torso face crop, and
``p2_01`` bound ``the woman`` to an unstaged 13-year-old girl while a travel
bag leaked into the butler's ``stage_faces``.
"""

from __future__ import annotations

import asyncio
import json

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import faceless_detail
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

NOVELIST = "作家"
BUTLER = "仆人"
WRITER = "陌生女人"
GIRL = "13-year-old girl"
SON = "儿子"
SCRAWLED = "Close-up of scrawled pages sticking out of an open envelope."
SCRAWLED_SOURCE = "He opened the envelope and saw the scrawled pages."
HANDS = "hands only, no face, passing a letter on a tray"
DEAD_SON = "The woman sits rigidly beside the child's bed."
DEAD_SON_SOURCE = "The woman sits rigidly beside the bed. The child lies still."
BAG_FACE = "yellow travel bag belonging to the writer; sturdy"


def _letter_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=SCRAWLED_SOURCE,
        characters=[],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )


def test_scrawled_envelope_pages_ask_for_visible_ink_not_blank_paper(tmp_path):
    state = _letter_state(tmp_path)
    panel = PagePanelSpec(
        panel_id="ch1_p1_04",
        action=SCRAWLED,
        shot="extreme_close",
        setting_ref="a writing desk",
        source_beat=SCRAWLED_SOURCE,
        characters=[],
        role="detail",
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=SCRAWLED,
        setting=panel.setting_ref,
        source_beat=SCRAWLED_SOURCE,
        blank_paper=True,
    )
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert tools._blank_paper_mode(panel) is True
    assert tools._handwritten_ink_page(panel) is False
    assert "blank" in lowered and "paper" in lowered
    assert "zero handwriting" in lowered or "no handwriting" in lowered
    assert "never blank paper" not in lowered
    assert "visible dark ink cursive" not in lowered


def test_hands_only_close_up_does_not_ask_for_an_upper_torso_face_crop(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="仆人把收集起来的邮件交给他。",
        characters=[],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            ),
            BUTLER: BibleCharacter(
                name=BUTLER,
                gender="male",
                face_lock="an elderly grey-haired butler",
            ),
        },
    )
    panel = PagePanelSpec(
        panel_id="ch1_p1_02",
        action=HANDS,
        shot="close",
        setting_ref="the writer's apartment",
        source_beat="仆人把收集起来的邮件交给他。",
        characters=[NOVELIST, BUTLER],
        role="detail",
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=HANDS,
        setting=panel.setting_ref,
        source_beat=panel.source_beat,
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                face="a dark-haired adult man",
            ),
            BUTLER: PanelPerson(
                timeline="present",
                label=BUTLER,
                gender="male",
                stage="elder",
                age=60,
                face="an elderly grey-haired butler",
            ),
        },
        binding=ShotBinding(subjects=[ActionSubject(name=NOVELIST), ActionSubject(name=BUTLER)]),
    )
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    state.panels = [
        PanelArt(
            panel_id=panel.panel_id,
            page_id="p1",
            path="x.png",
            consistent=False,
            redraw_requested=True,
            redraws=1,
            review_checks={
                "action_or_framing_mismatch": True,
                "action_consistent": False,
                "gender_conflict": True,
            },
        )
    ]
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "hands only, no face" in lowered
    assert "tight crop on the upper torso and face" not in lowered
    assert "hands and prop only, no faces" in lowered
    assert faceless_detail(HANDS) is True
    assert "match the grounded gender" not in lowered


class _DeadSonGround:
    """Locate the dead-son panel with a generic or wrong-age subject."""

    def __init__(self, subjects: list[str]):
        self.subjects = subjects

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        people = [
            dict(
                name=WRITER,
                seen=1,
                gender="female",
                life=[dict(at=1, timeline="present", period="depicted", age=28, stage="adult")],
                blocking=[dict(at=1, span="The woman sits rigidly beside the bed")],
            ),
            dict(
                name=SON,
                seen=2,
                gender="male",
                life=[dict(at=2, timeline="present", period="depicted", age=8, stage="child")],
                blocking=[dict(at=2, span="The child lies still")],
            ),
        ]
        rows = []
        for panel in panels:
            if step == "locate_shots":
                row = dict(
                    first=1,
                    last=2,
                    timeline="present",
                    visual_action=DEAD_SON,
                    binding={"subjects": [{"name": name} for name in self.subjects]},
                )
            elif step == "stage_shots":
                row = {"people": people}
            else:
                row = {"facts": []}
            rows.append(dict(panel_id=panel["panel_id"], **row))
        return {"shots": rows}


def _dead_son_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=DEAD_SON_SOURCE,
        chat_budget=40,
        require_grounding=True,
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a frail adult woman",
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="13-year-old narrator",
                narrative_function="child",
                face_lock="a dark-haired 13-year-old girl",
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the writer's son",
                narrative_function="child",
                face_lock="a small boy",
            ),
        },
        characters=[
            CharacterAsset(name=WRITER, role="letter writer"),
            CharacterAsset(name=GIRL, role="13-year-old narrator"),
            CharacterAsset(name=SON, role="the writer's son"),
        ],
    )


def test_the_woman_binds_to_the_staged_adult_not_the_unstaged_girl(tmp_path):
    for subjects in (["the woman", SON], [GIRL, SON]):
        state = _dead_son_state(tmp_path)
        panel = PagePanelSpec(
            panel_id="ch1_p2_01",
            action=DEAD_SON,
            shot="medium",
            timeline="present",
            characters=[WRITER, SON],
            source_beat=DEAD_SON_SOURCE,
        )
        asyncio.run(
            grounding.ground_shots(state, [panel], CountingChat(_DeadSonGround(subjects), state))
        )
        shot = panel.shot_decision
        assert shot is not None and shot.complete, shot.disagreement if shot else "no shot"
        assert shot.binding is not None
        assert [subject.name for subject in shot.binding.subjects] == [WRITER, SON]
        assert GIRL not in shot.people
        assert WRITER in shot.people


def test_travel_bag_clause_is_stripped_from_stage_faces(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="维也纳。",
        bible={
            BUTLER: BibleCharacter(
                name=BUTLER,
                gender="male",
                face_lock="an elderly butler",
                stage_faces={"adult@present": f"{BAG_FACE}; broad-shouldered"},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    face = state.bible[BUTLER].stage_faces["adult@present"].casefold()
    assert "travel bag" not in face
    assert "belonging to the writer" not in face
    assert "sturdy" not in face
    assert "broad-shouldered" in face
    assert tools._strip_clothing_from_face(BAG_FACE) == ""


def test_remaining_subject_mismatch_allows_follow_up_gap_repair(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DEAD_SON_SOURCE,
        chat_budget=20,
        image_budget=20,
        require_grounding=True,
    )
    ready = PagePanelSpec(
        panel_id="ready",
        action="The writer watches the doorway.",
        shot="wide",
        characters=[WRITER],
    )
    ready.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        source_ids=[1],
        action=ready.action,
        source_beat=DEAD_SON_SOURCE,
    )
    gap = PagePanelSpec(
        panel_id="ch1_p2_01",
        action=DEAD_SON,
        shot="medium",
        timeline="present",
        characters=[WRITER, SON],
    )
    mismatch = (
        "Action subjects: ['13-year-old girl', '儿子']; "
        "staged subjects: ['陌生女人', '儿子']; "
        "binding only: ['13-year-old girl']; staging only: ['陌生女人']"
    )
    gap.shot_decision = ShotDecision(
        grounded=True,
        complete=False,
        timeline="present",
        source_ids=[1, 2],
        disagreement=mismatch,
    )
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p2", timeline="present", panels=[ready, gap])],
    )
    state.panels = [
        PanelArt(
            panel_id="ready",
            page_id="p2",
            path="ready.png",
            consistent=True,
            reviewed_shot="kept",
        )
    ]
    state.partial_repair_used = True
    state.gap_repair_disagreements = {"ch1_p2_01": mismatch}
    assert tools._gap_disagreement_progressed(state) is True
    assert tools._gap_repair_exhausted(state) is False
    assert "plan_pages" in tools._gap_next_step(state)
