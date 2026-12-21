"""Outfit timeline fallback, adult-stage cues, face-age attribution, and framing."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

LIRA = "Lira"
TESSA = "Tessa"
HALE = "Hale"
RYN = "Ryn"
KEST = "Kest"
STAGE_SHIRT = "a pale linen shirt, simple"
DEFAULT_COAT = "a charcoal wool coat with matching trousers"
CHILD_FACE = "a youthful face with no age lines"
CHILD_HAIR = "short dark hair"
CHILD_OUTFIT = "a short child's tunic"
PLANNED_ROOM = (
    "Cut to the lamp-lit room: the woman leans over a small table, writing; "
    "the empty child's cot is visible in the background."
)
GROUNDED_ROOM = "我就在这张桌子上写信给你"
PARENT_CAPTION = "我的女儿昨天走了"
DIALOGUE_CARE = "My child is still waiting by the stove."
ADULT_NOUN = "The woman stands at the window and folds a letter."
CHILDHOOD_NOUN = "The woman, as a child, stands at the window and folds a letter."
PAST_SHIRT = "Lira sits on the cot in a pale linen shirt."
WIDE_ACTION = "Kest stands on the ridge above the valley."
CLOSE_ACTION = "Kest lies on the cot, eyes half open."
FACE_DETAIL = "a narrow face with a pale scar"
HAIR_DETAIL = "short black hair"


def _pages(panel: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])])


def _grounded(
    tmp_path,
    *,
    name: str,
    action: str,
    source: str,
    shot: str,
    timeline: str,
    stage: str,
    bible: BibleCharacter,
    caption: str = "",
    dialogue: str = "",
    planned_action: str = "",
    gender: str = "female",
) -> tuple[AgentState, PagePanelSpec]:
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        characters=[CharacterAsset(name=name, role="clerk", l1_prompt=bible.face_lock)],
        bible={name: bible},
    )
    spec = PagePanelSpec(
        panel_id="shot",
        action=planned_action or action,
        source_beat=source,
        caption=caption or None,
        dialogue=dialogue or None,
        shot=shot,
        timeline=timeline,
        characters=[f"{name}@{stage}"],
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        source_beat=source,
        action=action,
        caption=caption,
        people={
            name: PanelPerson(
                timeline=timeline,
                label=name,
                stage=stage,
                gender=gender,
            )
        },
    )
    decision.inputs = grounding.fingerprint(state, spec, decision)
    spec.shot_decision = decision
    state.pages = _pages(spec)
    return state, spec


def test_past_shot_uses_the_same_stage_outfit_from_another_timeline(tmp_path):
    bible = BibleCharacter(
        name=LIRA,
        role="clerk",
        gender="female",
        face_lock="a narrow face",
        hair_lock=HAIR_DETAIL,
        outfit_lock=DEFAULT_COAT,
        stage_outfits={"child@present": STAGE_SHIRT},
    )
    state, spec = _grounded(
        tmp_path,
        name=LIRA,
        action=PAST_SHIRT,
        source=PAST_SHIRT,
        shot="medium",
        timeline="past",
        stage="child",
        bible=bible,
    )
    prompt = tools.panel_prompt(state, spec)
    assert STAGE_SHIRT in prompt
    assert DEFAULT_COAT not in prompt


def test_shot_garment_is_not_replaced_by_a_conflicting_default_coat(tmp_path):
    bible = BibleCharacter(
        name=LIRA,
        role="clerk",
        gender="female",
        face_lock="a narrow face",
        hair_lock=HAIR_DETAIL,
        outfit_lock=DEFAULT_COAT,
    )
    state, spec = _grounded(
        tmp_path,
        name=LIRA,
        action=PAST_SHIRT,
        source=PAST_SHIRT,
        shot="medium",
        timeline="past",
        stage="child",
        bible=bible,
    )
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "pale linen shirt" in prompt
    assert "charcoal wool coat" not in prompt


def test_chinese_parent_caption_overrides_a_child_stage_after_grounding(tmp_path):
    bible = BibleCharacter(
        name=TESSA,
        role="courier",
        gender="female",
        face_lock=CHILD_FACE,
        hair_lock=CHILD_HAIR,
        outfit_lock=CHILD_OUTFIT,
        stage_faces={"child@past": CHILD_FACE},
        stage_hair={"child@past": CHILD_HAIR},
        stage_outfits={"child@past": CHILD_OUTFIT},
    )
    state, spec = _grounded(
        tmp_path,
        name=TESSA,
        action=GROUNDED_ROOM,
        source=GROUNDED_ROOM,
        planned_action=PLANNED_ROOM,
        caption=PARENT_CAPTION,
        shot="medium",
        timeline="present",
        stage="child",
        bible=bible,
    )
    shot = spec.shot_decision
    assert (
        grounding.resolve_panel_stage(state, spec, TESSA, shot=shot, person=shot.people[TESSA])
        == "adult"
    )
    prompt = tools.panel_prompt(state, spec)
    assert "stage: adult" in prompt
    assert "stage: child" not in prompt
    assert CHILD_OUTFIT not in prompt


def test_dialogue_parent_cue_overrides_a_child_stage(tmp_path):
    bible = BibleCharacter(
        name=TESSA,
        role="courier",
        gender="female",
        face_lock=CHILD_FACE,
        hair_lock=CHILD_HAIR,
        outfit_lock=CHILD_OUTFIT,
        stage_outfits={"child@past": CHILD_OUTFIT},
    )
    state, spec = _grounded(
        tmp_path,
        name=TESSA,
        action="Tessa waits beside the stove.",
        source="Tessa waits beside the stove.",
        dialogue=DIALOGUE_CARE,
        shot="medium",
        timeline="present",
        stage="child",
        bible=bible,
    )
    shot = spec.shot_decision
    assert (
        grounding.resolve_panel_stage(state, spec, TESSA, shot=shot, person=shot.people[TESSA])
        == "adult"
    )


def test_adult_noun_overrides_a_child_tag_without_a_youth_cue(tmp_path):
    bible = BibleCharacter(
        name=TESSA,
        role="courier",
        gender="female",
        face_lock=CHILD_FACE,
        hair_lock=CHILD_HAIR,
        outfit_lock=CHILD_OUTFIT,
        stage_outfits={"child@past": CHILD_OUTFIT},
    )
    state, spec = _grounded(
        tmp_path,
        name=TESSA,
        action=ADULT_NOUN,
        source=ADULT_NOUN,
        shot="medium",
        timeline="present",
        stage="child",
        bible=bible,
    )
    shot = spec.shot_decision
    assert (
        grounding.resolve_panel_stage(state, spec, TESSA, shot=shot, person=shot.people[TESSA])
        == "adult"
    )


def test_childhood_cue_keeps_the_child_stage_despite_an_adult_noun(tmp_path):
    bible = BibleCharacter(
        name=TESSA,
        role="courier",
        gender="female",
        face_lock=CHILD_FACE,
        hair_lock=CHILD_HAIR,
        outfit_lock=CHILD_OUTFIT,
        stage_outfits={"child@past": CHILD_OUTFIT},
    )
    state, spec = _grounded(
        tmp_path,
        name=TESSA,
        action=CHILDHOOD_NOUN,
        source=CHILDHOOD_NOUN,
        shot="medium",
        timeline="past",
        stage="child",
        bible=bible,
    )
    shot = spec.shot_decision
    assert (
        grounding.resolve_panel_stage(state, spec, TESSA, shot=shot, person=shot.people[TESSA])
        == "child"
    )


def test_face_lock_age_stays_on_the_character_whose_clause_states_it() -> None:
    source = "Hale is 36 years old and waits at the desk. Ryn stands beside the window."
    state = AgentState(
        out_dir="/tmp/round17-age",
        source_text=source,
        characters=[
            CharacterAsset(name=HALE, role="clerk", l1_prompt="a calm face"),
            CharacterAsset(
                name=RYN,
                role="courier",
                l1_prompt="about 36 years old, a narrow face",
            ),
        ],
    )
    tools._derive_bible_rows(state)
    assert "about 36 years old" in state.bible[HALE].face_lock
    assert "36" not in state.bible[RYN].face_lock


def test_an_unnamed_age_is_not_copied_onto_every_literary_identity() -> None:
    source = "今天是他的生日。三十六岁了。她站在窗边。"
    state = AgentState(
        out_dir="/tmp/round17-literary-age",
        source_text=source,
        characters=[
            CharacterAsset(name=HALE, role="novelist", l1_prompt="a calm face"),
            CharacterAsset(name=RYN, role="novelist", l1_prompt="a narrow face"),
        ],
    )
    tools._derive_bible_rows(state)
    assert "36" not in state.bible[HALE].face_lock
    assert "36" not in state.bible[RYN].face_lock


def test_extreme_wide_prompt_front_loads_distance_and_omits_facial_detail(tmp_path):
    bible = BibleCharacter(
        name=KEST,
        role="clerk",
        gender="female",
        face_lock=FACE_DETAIL,
        hair_lock=HAIR_DETAIL,
        outfit_lock="a wool coat",
        stage_outfits={"adult@present": "a wool coat"},
    )
    state, spec = _grounded(
        tmp_path,
        name=KEST,
        action=WIDE_ACTION,
        source=WIDE_ACTION,
        shot="extreme_wide",
        timeline="present",
        stage="adult",
        bible=bible,
    )
    prompt = tools.panel_prompt(state, spec)
    lowered = prompt.casefold()
    identity_at = lowered.find("identity:")
    distance_at = lowered.find("distant small figure")
    assert "extreme wide" in lowered
    assert distance_at != -1
    assert identity_at != -1
    assert distance_at < identity_at
    assert FACE_DETAIL not in prompt
    assert "face:" not in lowered
    assert "small fraction of the frame" in lowered


def test_framing_rejection_redraw_corrects_close_and_extreme_wide(tmp_path):
    bible = BibleCharacter(
        name=KEST,
        role="clerk",
        gender="female",
        face_lock=FACE_DETAIL,
        hair_lock=HAIR_DETAIL,
        outfit_lock="a wool coat",
        stage_outfits={"adult@present": "a wool coat"},
    )
    state, close = _grounded(
        tmp_path,
        name=KEST,
        action=CLOSE_ACTION,
        source=CLOSE_ACTION,
        shot="close",
        timeline="present",
        stage="adult",
        bible=bible,
    )
    state.panels = [
        PanelArt(
            panel_id=close.panel_id,
            page_id="leaf",
            path=str(tmp_path / "close.png"),
            consistent=False,
            redraw_requested=True,
            review_checks={"action_or_framing_mismatch": True},
        )
    ]
    close_prompt = tools.panel_prompt(state, close).casefold()
    assert "subject filling the frame" in close_prompt
    assert "no full-body or full-bed wide view" in close_prompt

    state, wide = _grounded(
        tmp_path,
        name=KEST,
        action=WIDE_ACTION,
        source=WIDE_ACTION,
        shot="extreme_wide",
        timeline="present",
        stage="adult",
        bible=bible,
    )
    state.panels = [
        PanelArt(
            panel_id=wide.panel_id,
            page_id="leaf",
            path=str(tmp_path / "wide.png"),
            consistent=False,
            redraw_requested=True,
            review_checks={"action_or_framing_mismatch": True},
        )
    ]
    wide_prompt = tools.panel_prompt(state, wide).casefold()
    assert "pull the camera far back" in wide_prompt
    assert "tiny" in wide_prompt
