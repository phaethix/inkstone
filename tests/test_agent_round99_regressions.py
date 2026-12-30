"""Round 99 regression tests for 4-corner-candle framing, ajar-door interior,
mature parent differentiation, and generic parent role alias deduplication.
"""

from __future__ import annotations

from core.agent import grounding
from core.agent import tools as T
from core.agent.state import AgentState, BibleCharacter
from core.schemas import ActionSubject, PagePanelSpec, PanelPerson, ShotBinding, ShotDecision


def _stamp(state: AgentState, spec: PagePanelSpec) -> PagePanelSpec:
    shot = spec.shot_decision
    assert shot is not None
    shot.complete = True
    shot.inputs = grounding.fingerprint(state, spec, shot)
    return spec


def _base_state() -> AgentState:
    return AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna c. 1912–1913 (Austrian fin-de-siècle)",
        style_guide="Manhua/comic art style: clean black ink line art, soft cel shading.",
        bible={
            "陌生女人": BibleCharacter(
                name="陌生女人",
                identity_line="identity: 陌生女人 (female, letter_writer)",
                role="secret admirer and letter writer",
                gender="female",
                narrative_function="letter_writer",
                outfit_lock="simple dark mourning-adjacent long dress",
                stage_outfits={
                    "adult@present": "simple dark mourning-adjacent long dress",
                    "teen@past": "dark girls' school dress of the 1910s Viennese provincial school",
                },
                stage_hair={
                    "teen@past": "dark hair, soft waves, slightly unruly",
                    "adult@present": "dark hair, soft waves, worn loose during grief",
                },
            ),
        },
    )


def test_four_corner_candles_promotes_medium_to_wide_and_adds_full_bed_framing():
    """Four corner candles must promote medium framing to wide and require all four corners."""
    state = _base_state()
    action = (
        "In a dim 1910s Viennese room, a grieving woman kneels beside a narrow child's bed "
        "where four candles burn at each corner."
    )
    spec = PagePanelSpec(
        panel_id="p2-p1",
        shot="medium",
        action=action,
        characters=["陌生女人@adult"],
        timeline="past",
        shot_decision=ShotDecision(
            grounded=True,
            action=action,
            setting="narrow child's bed; four candles burning at the bed corners; dim room",
            timeline="past",
            people={
                "陌生女人": PanelPerson(
                    timeline="past",
                    stage="adult",
                    label="陌生女人",
                    gender="female",
                )
            },
        ),
    )

    _stamp(state, spec)
    assert T._effective_camera_tokens(spec) == ["wide"]
    prompt = T._grounded_prompt(state, spec, state.style_guide)
    assert "draw exactly four lit candles, all visible in the frame" in prompt
    assert "frame the entire bed with all four corners" in prompt
    assert "without blocking any of the four corner candles" in prompt


def test_ajar_door_showing_room_adds_visible_interior_cue():
    """An ajar door showing a room must require visible interior details, not a dark void."""
    state = _base_state()
    action = (
        "Wide high-angle view of the modest apartment hallway: two opposite doors, "
        "one slightly ajar showing the dim girl's room; a teen girl stands in her doorway."
    )
    spec = PagePanelSpec(
        panel_id="p2-p3",
        shot="high_angle",
        action=action,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=ShotDecision(
            grounded=True,
            action=action,
            setting="a modest apartment hallway on the same floor, with two opposite doors",
            timeline="past",
            people={
                "陌生女人": PanelPerson(
                    timeline="past",
                    stage="teen",
                    label="陌生女人",
                    gender="female",
                )
            },
        ),
    )

    _stamp(state, spec)
    prompt = T._grounded_prompt(state, spec, state.style_guide)
    assert "open the ajar door wide enough to clearly reveal the dimly lit room interior" in prompt
    assert "rather than a narrow black slit or dark void" in prompt


def test_mature_parent_cue_and_cross_generation_distinctness_prevent_twin_cloning():
    """Adult mother + teen girl must get mature-age/hair cues and anti-cloning guidance."""
    state = _base_state()
    mother = PanelPerson(timeline="past", stage="adult", label="母亲", gender="female")
    teen = PanelPerson(timeline="past", stage="teen", label="陌生女人", gender="female")

    # Non-reviewing appearance for adult mother adds mature-age and neat bun cues.
    mother_draw = T._appearance(mother, reviewing=False, name="母亲", role="")
    assert "38-45 years old" in mother_draw
    assert "neat pinned bun or chignon" in mother_draw

    # Reviewing mode does not inject ungrounded age/hair locks.
    mother_review = T._appearance(mother, reviewing=True, name="母亲", role="")
    assert "38-45 years old" not in mother_review
    assert "neat pinned bun" not in mother_review

    # Narrator in adult stage does not receive the parent cue.
    narrator_adult = PanelPerson(
        timeline="present", stage="adult", label="陌生女人", gender="female"
    )
    narrator_draw = T._appearance(
        narrator_adult, reviewing=False, name="陌生女人", role="secret admirer and letter writer"
    )
    assert "38-45 years old" not in narrator_draw

    # Grounded prompt for mother + teen girl includes cross-generation anti-cloning cue.
    action = (
        "The mother's face softens into an embarrassed, tearful explanation. "
        "The girl's face shows sudden panic and disbelief."
    )
    spec = PagePanelSpec(
        panel_id="ch2_p2_panel_2",
        shot="close",
        action=action,
        characters=["陌生女人@teen", "母亲@adult"],
        timeline="past",
        shot_decision=ShotDecision(
            grounded=True,
            action=action,
            setting="A warm, lived-in mother's bedroom with a sofa",
            timeline="past",
            people={"陌生女人": teen, "母亲": mother},
        ),
    )
    _stamp(state, spec)
    prompt = T._grounded_prompt(state, spec, state.style_guide)
    assert "38-45 years old" in prompt
    assert "never look like twins or duplicates" in prompt


def test_action_extra_people_skips_generic_father_when_stepfather_already_listed():
    """When 继父 is listed, 'father figure' in action must not add a duplicate 'father'."""
    state = _base_state()
    listed = ["陌生女人@teen", "母亲@adult", "继父@adult"]
    action = (
        "The mother's face softens into embarrassed, tearful explanation. "
        "The father figure, an older widowed man, stands slightly behind her. "
        "The girl's face shows sudden panic and disbelief."
    )
    extra_names, extra_tokens = T._action_extra_people(state, listed, action, "")
    assert "father" not in extra_tokens
    assert "mother" not in extra_tokens
    assert "older man" not in extra_tokens
    assert extra_names == []


def test_collapse_role_extras_dedupes_generic_father_when_stepfather_staged():
    """If both 继父 and generic father are staged, drop the duplicate generic father."""
    state = _base_state()
    spec = PagePanelSpec(
        panel_id="ch2_p2_panel_2",
        shot="close",
        action="The mother speaks while the older widowed father figure stands behind her.",
        characters=["陌生女人@teen", "母亲@adult", "继父@adult", "father@adult"],
        timeline="past",
        shot_decision=ShotDecision(
            grounded=True,
            action="The mother speaks while the older widowed father figure stands behind her.",
            setting="mother's bedroom",
            timeline="past",
            binding=ShotBinding(
                subjects=[
                    ActionSubject(name="陌生女人"),
                    ActionSubject(name="母亲"),
                    ActionSubject(name="继父"),
                    ActionSubject(name="father"),
                ]
            ),
            people={
                "陌生女人": PanelPerson(
                    timeline="past", stage="teen", label="陌生女人", gender="female"
                ),
                "母亲": PanelPerson(timeline="past", stage="adult", label="母亲", gender="female"),
                "继父": PanelPerson(timeline="past", stage="adult", label="继父", gender="male"),
                "father": PanelPerson(
                    timeline="past", stage="adult", label="father", gender="male"
                ),
            },
        ),
    )

    changed = T._collapse_role_extras_onto_planned(state, spec)
    assert changed is True
    assert list(spec.shot_decision.people.keys()) == ["陌生女人", "母亲", "继父"]
    assert all(not raw.startswith("father@") for raw in spec.characters)
    assert [s.name for s in spec.shot_decision.binding.subjects] == ["陌生女人", "母亲", "继父"]
