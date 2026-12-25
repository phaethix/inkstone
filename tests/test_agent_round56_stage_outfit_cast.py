"""Round 56 regression tests: adult past stage, outfit sanitization, cast synonyms, action guard."""

from __future__ import annotations

from core.agent.grounding import resolve_panel_stage
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    _inventory_name,
    inventory_issues,
    is_action_supporting_figure,
)
from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import (
    _appearance,
    _apply_recon_stages,
    _observation_affirms_action,
    _outfit_stage_fallback,
    _sanitize_bible_looks,
    _strip_closeup_outfit,
    strip_transient_look,
)
from core.schemas import (
    CharacterCanon,
    CharacterStage,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)


def test_round56_adult_writer_not_downgraded_to_child_in_past_and_keeps_outfit():
    """ch1 p02-03 / ch2 p1s3-p1s4: adult novelist F. must stay adult@past and keep tweed jacket."""
    state = AgentState(
        out_dir="/tmp/r56-unit",
        chapter_text="x",
        style_guide="clean ink",
        era="Vienna c.1910-1915",
    )
    canon = CharacterCanon(
        canonical_name="F.",
        aliases=["r"],
        face_lock="young handsome man, expressive face",
        role="protagonist / letter recipient",
        gender="male",
        narrative_function="letter_reader",
        stages=[
            CharacterStage(
                stage="adult",
                timeline="present",
                appearance=dict(
                    hair="lustrous, young hair",
                    outfit_top=(
                        "tailored brown tweed wool jacket over a collared shirt "
                        "and dark wool trousers"
                    ),
                    body_type="tall, slender",
                ),
                outfit_lock=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
                hair_lock="lustrous, young hair",
                age_look="forty-one years old on his birthday",
            ),
            CharacterStage(
                stage="child",
                timeline="past",
                appearance=dict(
                    hair="lustrous, young hair",
                    outfit_top=(
                        "tailored brown tweed wool jacket over a collared shirt "
                        "and dark wool trousers"
                    ),
                    body_type="tall, slender",
                ),
                outfit_lock=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
                hair_lock="lustrous, young hair",
                age_look="thirteen-year-old girl's first memory of him — same adult man",
            ),
        ],
    )
    _apply_recon_stages(state, [canon])
    row = state.bible["F."]
    assert "child@past" not in row.stage_outfits
    assert "adult@past" in row.stage_outfits
    assert "tweed wool jacket" in row.stage_outfits["adult@past"]

    # Even if an existing visual_bible.json already had child@past, _sanitize_bible_looks fixes it.
    row.stage_outfits["child@past"] = row.stage_outfits.pop("adult@past")
    row.stage_hair["child@past"] = row.stage_hair.pop("adult@past")
    _sanitize_bible_looks(state)
    assert "child@past" not in row.stage_outfits
    assert "adult@past" in row.stage_outfits

    # resolve_panel_stage must not downgrade F.@child on a past page.
    spec = PagePanelSpec(
        panel_id="p1s4",
        shot="close",
        timeline="past",
        characters=["F.@child", "The Unnamed Woman@teen"],
        action="F. (the twenty-five-year-old writer) looks at The Unnamed Woman with a warm smile.",
        setting_ref="writers' doorway",
    )
    assert resolve_panel_stage(state, spec, "F.") == "adult"

    # Close-up outfit stripping must preserve upper-body jacket when trousers are joined with "and".
    closeup = _strip_closeup_outfit(
        "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
    )
    assert "tailored brown tweed wool jacket" in closeup
    assert "trousers" not in closeup.casefold()

    # Fallback when stage_outfits has no exact match for adult@past falls back to adult@present.
    person = PanelPerson(timeline="past", stage="adult", gender="male", label="F.")
    fb = _outfit_stage_fallback(
        state,
        "F.",
        person,
        {"adult@present": "tailored brown tweed wool jacket over a collared shirt"},
        "",
    )
    assert "tweed wool jacket" in fb


def test_round56_old_john_grey_hair_preserved_on_distant_wide_shot():
    """ch1 p02-01: distant wide-shot identity block must still emit grounded grey hair."""
    john = PanelPerson(
        timeline="past",
        stage="adult",
        gender="male",
        label="Old John",
        hair="grey hair, short and neat",
        outfit="formal butler's livery; feather duster at hand",
    )
    text = _appearance(john, distant=True, name="Old John", role="butler")
    assert "hair: grey hair, short and neat" in text
    assert "formal butler's livery" in text
    assert "feather duster at hand" not in text.casefold()


def test_round56_strip_pose_furniture_location_from_outfit():
    """ch1 p02-01: strip pose/furniture/location clauses from outfit locks and rendering."""
    raw = "simple dark indoor dress; seated at a small writing table"
    cleaned = strip_transient_look("outfit", raw)
    assert cleaned == "simple dark indoor dress"
    assert "writing table" not in cleaned.casefold()
    assert "seated" not in cleaned.casefold()

    # Sitting/standing/lying/at-desk/at-hand clauses stripped; wearable satchel stays.
    raw2 = "plain wool dress; standing by the doorway; carrying a satchel; holding a candle"
    cleaned2 = strip_transient_look("outfit", raw2)
    assert "plain wool dress" in cleaned2
    assert "carrying a satchel" in cleaned2
    assert "doorway" not in cleaned2.casefold()
    assert "candle" not in cleaned2.casefold()

    # Rendering _appearance also sanitizes any uncleaned PanelPerson.outfit.
    woman = PanelPerson(
        timeline="past",
        stage="teen",
        gender="female",
        label="The Unnamed Woman",
        outfit="simple dark indoor dress; seated at a small writing table",
    )
    rendered = _appearance(woman, distant=False, name="The Unnamed Woman")
    assert "outfit: simple dark indoor dress" in rendered
    assert "writing table" not in rendered.casefold()


def test_round56_cast_inventory_article_and_supporting_synonyms_ch2_p1s1():
    """ch2 p1s1: 'Unnamed Woman' matches 'The Unnamed Woman' and 'schoolmate' matches 'friends'."""
    state = AgentState(out_dir="/tmp/r56-unit", chapter_text="x", style_guide="clean ink")
    state.bible["The Unnamed Woman"] = BibleCharacter(
        name="The Unnamed Woman", role="narrator", gender="female"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=(
            "The Unnamed Woman stands chatting by the open door, "
            "turning from her friend toward the arriving car."
        ),
        setting="quiet Viennese street",
        people={
            "The Unnamed Woman": PanelPerson(
                timeline="past",
                stage="teen",
                gender="female",
                label="The Unnamed Woman",
                outfit="school smock and satchel",
            )
        },
    )
    assert _inventory_name("Unnamed Woman", shot, state) == "The Unnamed Woman"

    schoolmate = VisiblePerson(
        name="schoolmate",
        apparent_stage="teen",
        apparent_age="13-15",
        action="standing and facing the Unnamed Woman, chatting",
        outfit="dark olive long dress",
    )
    assert is_action_supporting_figure(schoolmate, shot.action) is True

    visible = [
        VisiblePerson(
            name="Unnamed Woman",
            apparent_stage="teen",
            apparent_age="13-15",
            action="turning from her friend toward the arriving car",
            outfit="school smock and satchel",
        ),
        schoolmate,
    ]
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    issues = inventory_issues(shot, visible, shot.action, inspection, state=state)
    assert not any("visible inventory does not confirm" in i for i in issues)


def test_round56_action_affirmation_does_not_false_reject_p02_02():
    """ch1 p02-02: accurate dusting observation in visible_people must affirm the shot action."""
    required = (
        "Close on Old John carefully dusting a neat stack of colorful books "
        "with a feather duster; his posture is straight and respectful."
    )
    observed = (
        "High-angle view of a black-liveried butler's torso and hands; "
        "right hand holds a feather duster resting on a stack of four colorful books; "
        "left hand hangs at side; face and head cropped out of frame; front door behind."
    )
    visible_people = [
        VisiblePerson(
            name="Old John",
            apparent_stage="adult",
            action=(
                "dusting a neat stack of colorful books with a feather duster; "
                "posture upright and respectful"
            ),
        )
    ]
    assert _observation_affirms_action(required, observed, visible_people) is True

    # Genuine contradiction must NOT be affirmed.
    contradicted = (
        "Old John stands empty-handed instead of holding a feather duster; no books visible."
    )
    assert _observation_affirms_action(required, contradicted, []) is False
