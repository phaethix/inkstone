"""Round 100 regressions: adult/elder role floor, stale blank-paper parity,
pre-1935 moving truck normalization & distant elder cues, non-garment outfit locks,
and close-up street-vehicle rule gating."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import outfit_is_non_garment_text, repair_outfit_lock
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _stamp(state: AgentState, spec: PagePanelSpec) -> PagePanelSpec:
    shot = spec.shot_decision
    assert shot is not None
    shot.complete = True
    shot.inputs = grounding.fingerprint(state, spec, shot)
    return spec


def test_adult_or_elder_role_floor_blocks_child_tag_on_older_servant() -> None:
    """An explicitly older servant must never be resolved or inherited as @child."""
    servant_name = "the writer's older servant — unnamed in text, only '仆人'"
    assert tools._adult_or_elder_role_floor(servant_name, "supporting") == "elder"
    assert tools._adult_or_elder_role_floor("the writer's daughter", "supporting") == ""
    assert tools._adult_or_elder_role_floor("the widow", "mother") == "adult"

    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna c. 1900–1910",
        bible={
            servant_name: BibleCharacter(
                name=servant_name,
                role="supporting",
                gender="male",
                hair_lock="grey hair",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1s1",
        shot="wide",
        timeline="present",
        characters=[f"{servant_name}@child"],
        action="The servant places a small tray of mail on the desk.",
        setting_ref="the study",
        shot_decision=ShotDecision(
            grounded=True,
            timeline="present",
            action="The servant places a small tray of mail on the desk.",
            setting="the study",
            people={
                servant_name: PanelPerson(
                    label=servant_name,
                    gender="male",
                    stage="child",
                    face="child facial proportions, round cheeks, no age lines",
                    hair="grey hair",
                    timeline="present",
                )
            },
        ),
    )
    changed = tools._inherit_panel_marks(state, spec, spec.shot_decision)
    assert changed is True
    person = spec.shot_decision.people[servant_name]
    assert person.stage == "elder"
    assert "child facial proportions" not in (person.face or "").casefold()


def test_non_garment_action_outfit_lock_rejected_and_falls_back() -> None:
    """Action/motion phrases like 'stepping out of a small car' are not outfit locks."""
    bad = "stepping out of a small car, quick nimble motion"
    good = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
    assert outfit_is_non_garment_text(bad) is True
    assert outfit_is_non_garment_text(good) is False

    repaired = repair_outfit_lock(
        bad,
        era="Vienna c. 1900–1910",
        canonical_name="F.",
        gender="male",
    )
    assert "stepping out" not in repaired.casefold()

    row = BibleCharacter(
        name="F.",
        gender="male",
        outfit_lock=good,
        stage_outfits={
            "adult@present": good,
            "adult@past": bad,
        },
    )
    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna c. 1900–1910",
        bible={"F.": row},
    )
    person = PanelPerson(
        label="F.",
        gender="male",
        stage="adult",
        timeline="past",
        outfit=bad,
    )
    resolved = tools._outfit_stage_fallback(
        state,
        "F.",
        person,
        row.stage_outfits,
        row.outfit_lock,
    )
    assert resolved == good
    gendered = tools._gendered_outfit(state, "F.", person)
    assert gendered == good


def test_stale_blank_paper_clause_stripped_from_spec_and_shot_action() -> None:
    """When blank-paper mode is off, stale blank-paper clauses are removed from spec & shot too."""
    stale_action = (
        "The girl's hand holds a candle; her other hand grips the pen, knuckles tight, "
        "eyes staring forward plain blank unruled cream paper with an empty clean surface, "
        "zero handwriting, zero ink lines, zero printed letters"
    )
    spec = PagePanelSpec(
        panel_id="p2s2",
        shot="close",
        timeline="past",
        action=stale_action,
        setting_ref="the apartment",
        shot_decision=ShotDecision(
            grounded=True,
            timeline="past",
            action=stale_action,
            setting="the apartment",
            people={
                "the girl": PanelPerson(
                    label="the girl",
                    gender="female",
                    stage="teen",
                    timeline="past",
                )
            },
        ),
    )
    assert tools._stale_blank_paper_clause(spec) is True
    changed = tools._sanitize_panel_letter_action(spec)
    assert changed is True
    assert "plain blank unruled cream paper" not in (spec.action or "").casefold()
    assert "plain blank unruled cream paper" not in (spec.shot_decision.action or "").casefold()
    assert "holds a candle" in (spec.action or "")


def test_pre1935_moving_truck_normalized_and_distant_elder_keeps_elder_cues() -> None:
    """Pre-1935 moving truck normalizes to period furniture wagon on spec & shot,
    and extreme_wide elder prompts keep explicit elderly cues instead of generic silhouette."""
    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna c. 1900–1910",
        style_guide="Manhua/comic art style: clean black ink line art.",
        bible={
            "the writer's older servant": BibleCharacter(
                name="the writer's older servant",
                role="servant",
                gender="male",
                hair_lock="white-gray hair",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2s3",
        shot="extreme_wide",
        timeline="past",
        action="A moving truck is parked at the entrance; the older servant dusts books.",
        setting_ref="building exterior",
        shot_decision=ShotDecision(
            grounded=True,
            timeline="past",
            action="A moving truck is parked at the entrance; the older servant dusts books.",
            setting="building exterior",
            people={
                "the writer's older servant": PanelPerson(
                    label="the writer's older servant",
                    gender="male",
                    stage="elder",
                    timeline="past",
                )
            },
        ),
    )
    changed = tools._normalize_period_moving_vehicle_action(state, spec)
    assert changed is True
    assert "moving truck" not in (spec.action or "").casefold()
    assert "period furniture wagon" in (spec.action or "").casefold()
    assert "period furniture wagon" in (spec.shot_decision.action or "").casefold()

    _stamp(state, spec)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "elderly figure in their 60s-70s" in prompt.casefold()
    assert "not an ornate upholstered passenger carriage" in prompt.casefold()


def test_closeup_at_building_entrance_skips_street_vehicle_rule() -> None:
    """A tight close-up at a building entrance must not inject street-vehicle rules."""
    outfit = "tailored brown tweed wool jacket over a collared shirt"
    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna c. 1900–1910",
        style_guide="Manhua/comic art style: clean black ink line art.",
        bible={
            "F.": BibleCharacter(
                name="F.",
                gender="male",
                outfit_lock=outfit,
            ),
            "the girl": BibleCharacter(
                name="the girl",
                gender="female",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_p4",
        shot="close",
        timeline="past",
        action="F. stops just inches away, looking down at the girl with a warm, tender smile.",
        setting_ref="Building entrance / street",
        shot_decision=ShotDecision(
            grounded=True,
            timeline="past",
            action="F. stops just inches away, looking down at the girl with a warm, tender smile.",
            setting="Building entrance / street",
            people={
                "F.": PanelPerson(
                    label="F.",
                    gender="male",
                    stage="adult",
                    timeline="past",
                    outfit=outfit,
                ),
                "the girl": PanelPerson(
                    label="the girl",
                    gender="female",
                    stage="teen",
                    timeline="past",
                    outfit="thin school uniform",
                ),
            },
        ),
    )
    _stamp(state, spec)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "period early-1900s street only" not in prompt.casefold()
