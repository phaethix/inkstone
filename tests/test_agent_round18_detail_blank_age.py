"""Object close-ups, blank-paper sync, empty-cast pruning, and face-age attribution."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import stated_present_age
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NIA = "Nia"
HALE = "Hale"
RYN = "Ryn"
BRAM = "Bram"
MAIL = (
    "A stack of parcels on the tray is seen from directly above; "
    "one thick packet stands out by its depth, slightly apart from the others."
)
MAIL_SOURCE = "Nia looks at the tray and does not open the packet."
PAPER = (
    "A sheet of paper lies on a wooden table beside a lamp; "
    "the top line of handwriting is large and unsteady."
)
PAPER_SOURCE = "The page waited on the wooden table beside the lamp."
FLAMES = (
    "Close-up of the lamp flames at the cot corners; a thin shadow sweeps across the still cloth."
)
FLAMES_SOURCE = "I do not look toward the cot."
FACE = "a calm face"
HAIR = "short dark hair"
OUTFIT = "a wool coat"
AGE_SOURCE = (
    "Hale is the resident novelist. Today is his birthday. He is 36 years old. "
    "Ryn waits by the window. Bram stands at the door."
)


def _pages(panel: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])])


def _state(tmp_path, source: str, *, people: list[str] | None = None) -> AgentState:
    names = people or [NIA]
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        characters=[CharacterAsset(name=name, role="clerk", l1_prompt=FACE) for name in names],
        bible={
            name: BibleCharacter(
                name=name,
                role="clerk",
                gender="female",
                face_lock=FACE,
                hair_lock=HAIR,
                outfit_lock=OUTFIT,
            )
            for name in names
        },
    )


def _panel(
    state: AgentState,
    *,
    action: str,
    source: str,
    characters: list[str],
    people: list[str],
    role: str = "detail",
    shot: str = "extreme_close",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id="shot",
        action=action,
        source_beat=source,
        shot=shot,
        role=role,
        timeline="present",
        characters=characters,
        setting_ref="a quiet room",
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        source_beat=source,
        action=action,
        setting="a quiet room",
        people={
            name: PanelPerson(
                timeline="present",
                label=name,
                stage="adult",
                gender="female",
                face=FACE,
                hair=HAIR,
                outfit=OUTFIT,
            )
            for name in people
        },
    )
    decision.inputs = grounding.fingerprint(state, spec, decision)
    spec.shot_decision = decision
    state.pages = _pages(spec)
    return spec


def _reject(state: AgentState, panel_id: str, tmp_path) -> None:
    state.panels = [
        PanelArt(
            panel_id=panel_id,
            page_id="leaf",
            path=str(tmp_path / f"{panel_id}.png"),
            consistent=False,
            redraw_requested=True,
            review_checks={"action_or_framing_mismatch": True},
        )
    ]


def test_object_detail_prompt_omits_portraits_and_face_redraw_wording(tmp_path):
    state = _state(tmp_path, MAIL_SOURCE)
    panel = _panel(
        state,
        action=MAIL,
        source=MAIL_SOURCE,
        characters=[f"{NIA}@adult"],
        people=[NIA],
    )
    _reject(state, panel.panel_id, tmp_path)
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "identity:" not in lowered
    assert "upper torso and face" not in lowered
    assert "no people" in lowered
    assert "tight" in lowered and ("object" in lowered or "detail" in lowered)
    assert "parcels" in lowered
    assert panel.shot == "extreme_close" or "extreme close-up" in lowered


def test_empty_planned_cast_does_not_draw_a_backfilled_narrator(tmp_path):
    state = _state(tmp_path, FLAMES_SOURCE)
    panel = _panel(
        state,
        action=FLAMES,
        source=FLAMES_SOURCE,
        characters=[],
        people=[NIA],
    )
    _reject(state, panel.panel_id, tmp_path)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "identity:" not in prompt
    assert "upper torso and face" not in prompt
    assert "no people" in prompt
    assert "lamp flames" in prompt
    assert list(panel.shot_decision.people) == []


def test_empty_cast_binding_does_not_borrow_a_neighbor_or_narrator():
    spec = PagePanelSpec(
        panel_id="flames",
        action=FLAMES,
        source_beat=FLAMES_SOURCE,
        shot="extreme_close",
        role="detail",
        characters=[],
    )
    neighbor = PagePanelSpec(
        panel_id="door",
        action="Nia waits at the door.",
        shot="medium",
        characters=[NIA],
    )
    shot = ShotDecision(
        grounded=True,
        complete=False,
        source_ids=[1],
        source_beat=FLAMES_SOURCE,
        action=FLAMES,
    )
    recovered = grounding._recover_binding(spec, shot, {1: FLAMES_SOURCE}, {}, [neighbor])
    assert recovered is None


def test_sheet_with_top_line_handwriting_uses_blank_paper_mode(tmp_path):
    state = _state(tmp_path, PAPER_SOURCE, people=[])
    panel = _panel(
        state,
        action=PAPER,
        source=PAPER_SOURCE,
        characters=[],
        people=[],
    )
    assert tools._blank_paper_mode(panel) is True
    prompt = tools.panel_prompt(state, panel)
    assert tools._PRINT_RULE in prompt
    assert "top line of handwriting" not in prompt.casefold()
    assert "faint unreadable texture" not in prompt.casefold()
    assert PAPER_SOURCE.casefold() not in prompt.casefold()
    review = tools._blank_paper_review_text(PAPER)
    assert "handwriting" not in review.casefold()
    assert "top line" not in review.casefold()


def test_letter_author_and_relatives_do_not_inherit_the_novelist_age() -> None:
    assert stated_present_age(AGE_SOURCE, name=HALE, role="novelist") == 36
    assert stated_present_age(AGE_SOURCE, name=RYN, role="author of the letter") is None
    assert stated_present_age(AGE_SOURCE, name=RYN, role="the author's daughter") is None
    assert stated_present_age(AGE_SOURCE, name=BRAM, role="the author's servant") is None

    state = AgentState(
        out_dir="/tmp/round18-age",
        source_text=AGE_SOURCE,
        characters=[
            CharacterAsset(name=HALE, role="novelist", l1_prompt="a calm face"),
            CharacterAsset(name=RYN, role="author of the letter", l1_prompt="a narrow face"),
            CharacterAsset(name=BRAM, role="the author's servant", l1_prompt="an old face"),
        ],
    )
    tools._derive_bible_rows(state)
    assert "about 36 years old" in state.bible[HALE].face_lock
    assert "36" not in state.bible[RYN].face_lock
    assert "36" not in state.bible[BRAM].face_lock
