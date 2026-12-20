"""Teen age bands, faceless close-ups, and locomotion stripped from face locks."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    appearance_conflict,
    faceless_detail,
    inventory_issues,
)
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import _stage_for_age, stage_for_grounded_age
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NIA = "Nia"
FACE = "a straight brow and wire-rimmed glasses"
HAIR = "dark hair"
OUTFIT = "a plain work jacket"
HANDS = "Holding the letter in both hands."
HANDS_ZH = "双手捧着一封信。"
CLOSE_HANDS = (
    "close-up shot (tight crop on the subject, background secondary); "
    "tight framing on the face, hands, or named object; "
    "no full-body or wide composition; " + HANDS
)
MEDIUM = "Nia stands at the desk and looks toward the window."


def _inspection() -> PixelInspection:
    return PixelInspection(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )


def _shot(action: str, *, stage: str = "adult", age: int | None = 41) -> ShotDecision:
    return ShotDecision(
        grounded=True,
        complete=True,
        action=action,
        timeline="present",
        people={
            NIA: PanelPerson(
                timeline="present",
                label=NIA,
                gender="female",
                stage=stage,
                age=age,
                face=FACE,
                hair=HAIR,
                outfit=OUTFIT,
            )
        },
    )


def test_teen_stage_accepts_an_observed_thirteen_year_old():
    visible = VisiblePerson(name=NIA, apparent_stage="teen", apparent_age="13")
    for age in (None, 13):
        person = PanelPerson(timeline="present", label=NIA, stage="teen", age=age)
        assert appearance_conflict(person, visible) == ""
    assert _stage_for_age(12) == "child"
    assert _stage_for_age(13) == stage_for_grounded_age(13) == "teen"
    assert _stage_for_age(41) == "adult"
    assert _stage_for_age(60) == "elder"


def test_adult_and_child_stage_conflicts_stay_rejected():
    adult = PanelPerson(timeline="present", label=NIA, stage="adult", age=41)
    child = PanelPerson(timeline="present", label=NIA, stage="child", age=10)
    assert (
        appearance_conflict(adult, VisiblePerson(name=NIA, apparent_stage="child", apparent_age=12))
        == "stage"
    )
    assert (
        appearance_conflict(adult, VisiblePerson(name=NIA, apparent_stage="teen", apparent_age=16))
        == "stage"
    )
    assert (
        appearance_conflict(child, VisiblePerson(name=NIA, apparent_stage="adult", apparent_age=30))
        == "stage"
    )


def test_hands_only_close_up_does_not_require_stage_or_hair():
    for action in (HANDS, HANDS_ZH, CLOSE_HANDS):
        assert faceless_detail(action)
        issues = inventory_issues(
            _shot(action),
            [
                VisiblePerson(
                    name=NIA,
                    apparent_stage="unknown",
                    apparent_age=None,
                    action=action,
                    outfit="dark sleeve with a white cuff",
                )
            ],
            action,
            _inspection(),
        )
        assert f"{NIA}: stage not confirmed" not in issues
        assert f"{NIA}: hair not observed" not in issues
        assert f"{NIA}: face not observed" not in issues


def test_a_visible_face_still_requires_stage_and_hair():
    assert not faceless_detail(MEDIUM)
    issues = inventory_issues(
        _shot(MEDIUM),
        [VisiblePerson(name=NIA, apparent_stage="unknown", action=MEDIUM, outfit=OUTFIT)],
        MEDIUM,
        _inspection(),
    )
    assert f"{NIA}: stage not confirmed" in issues
    assert f"{NIA}: hair not observed" in issues


def test_locomotion_clauses_are_stripped_from_face_locks_and_prompts(tmp_path):
    gait = "light energetic gait"
    stairs = "步伐轻捷活泼, 上楼两步一级, 举止潇洒"
    face = tools.strip_transient_look("face", f"{FACE}; {gait}; {stairs}")
    folded = face.casefold()
    assert "straight brow" in folded and "glasses" in folded
    assert "gait" not in folded
    assert "步伐" not in face and "上楼" not in face and "举止" not in face

    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia sits beside the desk.",
        require_grounding=True,
        characters=[CharacterAsset(name=NIA, role="clerk")],
        bible={
            NIA: BibleCharacter(
                name=NIA,
                role="clerk",
                face_lock=f"{FACE}; {gait}",
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
                stage_faces={"adult@present": f"{FACE}; {stairs}"},
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="desk",
        action="Nia sits beside the desk.",
        shot="close",
        characters=[NIA],
        timeline="present",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        source_ids=[1],
        source_beat=panel.action,
        action=panel.action,
        timeline="present",
        people={
            NIA: PanelPerson(
                timeline="present",
                label=NIA,
                gender="female",
                stage="adult",
                age=41,
            )
        },
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    prompt = tools.panel_prompt(state, panel)
    assert "gait" not in prompt.casefold()
    assert "上楼" not in prompt and "步伐" not in prompt
    assert "straight brow" in prompt

    tools._sanitize_bible_looks(state)
    row = state.bible[NIA]
    assert "gait" not in row.face_lock.casefold()
    assert "straight brow" in row.face_lock
    assert "上楼" not in row.stage_faces["adult@present"]
    assert "straight brow" in row.stage_faces["adult@present"]
