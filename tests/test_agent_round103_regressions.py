"""Round 103 regressions: cast rebind, undrawn presence, young outfit, pose locks."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

NOVELIST = "The Novelist"
SERVANT = "Old John"
WRITER = "The Unknown Woman"
ERA = "Vienna c. 1900–1910"
ADULT_OUTFIT = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
BOY_OUTFIT = "simple; unremarkable boy's clothes of the era; details unstated"


def _state() -> AgentState:
    state = AgentState(
        source_path="letter.txt",
        source_text="source",
        out_dir="out",
        era=ERA,
        image_budget=20,
        chat_budget=100,
        max_turns=50,
    )
    rows = [
        BibleCharacter(
            name=NOVELIST,
            role="protagonist, recipient of the letter",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock=ADULT_OUTFIT,
            stage_outfits={
                "adult@present": ADULT_OUTFIT,
                "adult@past": BOY_OUTFIT,
            },
        ),
        BibleCharacter(
            name=SERVANT,
            role="the novelist's elderly male servant",
            gender="male",
            narrative_function="servant",
            outfit_lock="formal male servant's attire — dark coat, vest, waist-coat",
            stage_outfits={
                "elder@present": "formal male servant's attire — dark coat, vest, waist-coat",
            },
        ),
        BibleCharacter(
            name=WRITER,
            role="the letter writer, the deceased narrator",
            gender="female",
            narrative_function="letter_writer",
            outfit_lock="long mourning dress, black",
            stage_outfits={"adult@present": "long mourning dress, black"},
        ),
    ]
    for row in rows:
        state.bible[row.name] = row
        state.characters.append(CharacterAsset(name=row.name, role=row.role))
    return state


def _stamp(state: AgentState, spec: PagePanelSpec) -> PagePanelSpec:
    shot = spec.shot_decision
    assert shot is not None
    shot.complete = True
    shot.inputs = grounding.fingerprint(state, spec, shot)
    return spec


def test_young_look_detects_boys_clothes() -> None:
    """Adult wardrobe must treat boy's/girl's/children's clothes as a young look."""
    state = _state()
    assert tools._young_stage_look(state, NOVELIST, BOY_OUTFIT) is True
    assert tools._young_stage_look(state, NOVELIST, "girl's school clothes") is True
    assert tools._young_stage_look(state, NOVELIST, ADULT_OUTFIT) is False


def test_adult_past_boys_clothes_rejected_for_adult_novelist() -> None:
    """adult@past boy's clothes must not survive onto an adult Novelist panel."""
    state = _state()
    person = PanelPerson(
        label=NOVELIST,
        gender="male",
        stage="adult",
        timeline="past",
        outfit=BOY_OUTFIT,
    )
    resolved = tools._outfit_stage_fallback(
        state,
        NOVELIST,
        person,
        state.bible[NOVELIST].stage_outfits,
        state.bible[NOVELIST].outfit_lock,
    )
    assert "boy" not in resolved.casefold()
    assert (
        "tweed" in resolved.casefold()
        or "jacket" in resolved.casefold()
        or "suit" in resolved.casefold()
    )

    filled = tools._neutral_adult_looks(state, NOVELIST, person)
    assert "boy" not in (filled.outfit or "").casefold()


def test_strip_undrawn_presence_keeps_male_reader_clause() -> None:
    action = (
        "His hand unseals the thick letter and pulls out a sheaf of pages. "
        "The room light feels colder, as if a second, unseen presence leans into the frame. "
        "Her grief presses into the scene without being drawn as a second body."
    )
    cleaned = tools._strip_undrawn_presence_clauses(action)
    assert "his hand" in cleaned.casefold()
    assert "unseen presence" not in cleaned.casefold()
    assert "without being drawn" not in cleaned.casefold()
    assert "her grief" not in cleaned.casefold()


def test_rebind_male_reader_ignores_undrawn_female_presence() -> None:
    """OTS letter-opening with undrawn grief must rebind to the male novelist."""
    state = _state()
    action = (
        "His hand unseals the thick letter and pulls out a sheaf of pages. "
        "The room light feels colder, as if a second, unseen presence leans into the frame. "
        "Her grief presses into the scene without being drawn as a second body."
    )
    spec = PagePanelSpec(
        panel_id="P01-04",
        shot="close, over_shoulder",
        timeline="present",
        characters=[f"{WRITER}@adult"],
        action=action,
        setting_ref="Vienna apartment",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action=action,
            setting="Vienna apartment",
            people={
                WRITER: PanelPerson(
                    label=WRITER,
                    gender="female",
                    stage="adult",
                    timeline="present",
                    outfit="long mourning dress, black",
                )
            },
            binding=ShotBinding(subjects=[ActionSubject(name=WRITER)]),
        ),
    )
    _stamp(state, spec)
    shot = tools.ensure_shot(state, spec)
    assert NOVELIST in shot.people, list(shot.people)
    assert WRITER not in shot.people
    assert shot.people[NOVELIST].stage == "adult"
    assert shot.people[NOVELIST].gender == "male"


def test_ensure_protagonist_when_servant_only_on_entering_shot() -> None:
    """Establishing entry with newspaper must not leave only the servant in cast."""
    state = _state()
    action = (
        "A lean, elegant man in a dark sports jacket enters a sunlit Vienna apartment, "
        "newspaper loosely in one hand, his gaze dropping to the date line. "
        "A servant stands respectfully near the door with a tray of mail."
    )
    spec = PagePanelSpec(
        panel_id="P01-01",
        shot="wide",
        timeline="present",
        characters=[f"{SERVANT}@elder"],
        action=action,
        setting_ref="Vienna apartment",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action=action,
            setting="Vienna apartment",
            people={
                SERVANT: PanelPerson(
                    label=SERVANT,
                    gender="male",
                    stage="elder",
                    timeline="present",
                )
            },
            binding=ShotBinding(subjects=[ActionSubject(name=SERVANT)]),
        ),
    )
    _stamp(state, spec)
    shot = tools.ensure_shot(state, spec)
    assert NOVELIST in shot.people, list(shot.people)
    assert shot.people[NOVELIST].stage == "adult"
    assert SERVANT in shot.people


def test_collapse_and_lying_pose_rules_in_prompt() -> None:
    """Collapse mid-motion and lying-on-floor actions must inject explicit pose locks."""
    state = _state()
    collapse_action = (
        "The girl, her face white, suddenly throws her head back and arms out, "
        "collapsing onto the floor beside the sofa; her body goes limp like a lead weight."
    )
    collapse = PagePanelSpec(
        panel_id="ch2_p0002_panel2",
        shot="medium, low_angle",
        timeline="past",
        characters=[f"{WRITER}@teen"],
        action=collapse_action,
        setting_ref="the parlor",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="past",
            action=collapse_action,
            setting="the parlor",
            people={
                WRITER: PanelPerson(
                    label=WRITER,
                    gender="female",
                    stage="teen",
                    timeline="past",
                    age=13,
                )
            },
        ),
    )
    _stamp(state, collapse)
    tools.ensure_shot(state, collapse)
    prompt = tools.panel_prompt(state, collapse)
    assert "mid-collapse" in prompt.casefold() or "head thrown" in prompt.casefold()

    lying_action = (
        "The teen lies on the cold hard floor with thin clothing, no blanket, "
        "arms curled in, eyes wide open in the dark."
    )
    lying = PagePanelSpec(
        panel_id="ch2_p0002_panel4",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
        action=lying_action,
        setting_ref="dark corridor",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="past",
            action=lying_action,
            setting="dark corridor",
            people={
                WRITER: PanelPerson(
                    label=WRITER,
                    gender="female",
                    stage="teen",
                    timeline="past",
                    age=13,
                )
            },
        ),
    )
    _stamp(state, lying)
    tools.ensure_shot(state, lying)
    lying_prompt = tools.panel_prompt(state, lying)
    lowered = lying_prompt.casefold()
    assert "lies flat" in lowered or "cold hard floor" in lowered
    assert "not standing" in lowered
