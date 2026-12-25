from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    has_unplanned_text,
)
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import (
    PanelReview,
    _cast_name_is_narrator_clone,
    _collapse_narrator_clone_cast,
    _compare_art,
    _shot_garment,
    _unsubstantiated_readable_text_defect,
)
from core.comic.visual_bible import youth_narrator_clone_identity
from core.schemas import (
    ActionSubject,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def _en_state(tmp_path: Path) -> AgentState:
    return AgentState(
        run_id="r58-test",
        chapter_index=1,
        source_path=str(tmp_path / "book.txt"),
        out_dir=str(tmp_path),
        era="Vienna c.1900–1910",
        style_guide="manhua/comic style: clean black ink line art, soft cel shading, flat colors",
        bible={
            "Famous novelist": BibleCharacter(
                name="Famous novelist",
                identity_line="identity: Famous novelist (male, letter_reader)",
                role="protagonist / recipient of the letter",
                gender="male",
                narrative_function="letter_reader",
            ),
            "The unknown woman": BibleCharacter(
                name="The unknown woman",
                identity_line="identity: The unknown woman (female, letter_writer)",
                role="letter writer / deceased narrator",
                gender="female",
                narrative_function="letter_writer",
                aliases=["narrator", "letter writer", "the woman"],
            ),
            "The little girl": BibleCharacter(
                name="The little girl",
                identity_line="identity: The little girl (female, child)",
                role="flashback character / thirteen-year-old version of the writer",
                gender="female",
                narrative_function="child",
                stage_hair={"child@past": "Short black hair, simple and unadorned"},
                stage_outfits={"child@past": "Plain dark school dress, modest and unremarkable"},
            ),
        },
    )


def test_english_youth_narrator_clone_identity_and_collapse(tmp_path: Path) -> None:
    assert youth_narrator_clone_identity(
        name="The little girl",
        role="flashback character / thirteen-year-old version of the writer",
        gender="female",
    )
    assert not youth_narrator_clone_identity(
        name="The female schoolmate",
        role="the girl's school classmate in flashback",
        gender="female",
    )
    assert not youth_narrator_clone_identity(
        name="Mother",
        role="flashback supporting character",
        gender="female",
    )

    state = _en_state(tmp_path)
    assert _cast_name_is_narrator_clone(state, "The little girl")

    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Building front doorway",
        action="The novelist smiles gently toward the small girl at the doorway.",
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="Famous novelist"),
                ActionSubject(name="The unknown woman"),
                ActionSubject(name="The little girl"),
            ]
        ),
        people={
            "Famous novelist": PanelPerson(
                timeline="past",
                stage="adult",
                label="Famous novelist",
                identity="identity: Famous novelist (male)",
                gender="male",
            ),
            "The unknown woman": PanelPerson(
                timeline="past",
                stage="child",
                label="The unknown woman",
                identity="identity: The unknown woman (female)",
                gender="female",
                outfit="Plain dark school dress, modest and unremarkable",
            ),
            "The little girl": PanelPerson(
                timeline="past",
                stage="child",
                label="The little girl",
                identity="identity: The little girl (female)",
                gender="female",
                hair="Short black hair, simple and unadorned",
                outfit="Plain dark school dress, modest and unremarkable",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1d",
        shot="medium",
        action=shot.action,
        characters=["Famous novelist@adult", "The unknown woman@child", "The little girl@child"],
        shot_decision=shot,
    )

    assert _collapse_narrator_clone_cast(state, spec)
    assert set(shot.people) == {"Famous novelist", "The unknown woman"}
    assert shot.people["The unknown woman"].stage == "child"
    assert shot.people["The unknown woman"].hair == "Short black hair, simple and unadorned"
    assert spec.characters == ["Famous novelist@adult", "The unknown woman@child"]


def test_shot_garment_does_not_capture_location_prepositional_prefix() -> None:
    moment = (
        "The novelist steps off the platform in his sports jacket, "
        "holds a newspaper under one arm, and glances at the date line."
    )
    assert _shot_garment("Famous novelist", moment, sole=True) == "a sports jacket"
    assert (
        _shot_garment("Lira", "Lira walks down the hallway in a pale linen shirt.", sole=True)
        == "a pale linen shirt"
    )
    assert (
        _shot_garment("Woman", "She stands by the door in her dark wool coat.", sole=True)
        == "a dark wool coat"
    )


def test_vague_readable_text_without_transcribed_words_does_not_trigger_redraw(
    tmp_path: Path,
) -> None:
    vague = "Readable text/characters appear in the upper-left corner"
    assert _unsubstantiated_readable_text_defect(vague)
    assert not has_unplanned_text(vague, [], set())

    # Real readable text or speech bubbles / captions must still trigger.
    assert has_unplanned_text('The sign text reads "VIENNA".', [], set())
    assert has_unplanned_text("Readable text appears in the corner.", ["VIENNA"], set())
    assert has_unplanned_text("A readable speech bubble appears at the top left.", [], set())
    assert not _unsubstantiated_readable_text_defect('Readable text "HELLO" appears on the wall')
    assert not _unsubstantiated_readable_text_defect("A speech bubble with readable text appears")

    state = _en_state(tmp_path)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Building front doorway",
        action="Medium shot at the doorway; the novelist smiles gently toward the child.",
        people={
            "Famous novelist": PanelPerson(
                timeline="past",
                stage="adult",
                label="Famous novelist",
                identity="identity: Famous novelist (male)",
                gender="male",
                outfit="dark early-1900s wool overcoat",
                hair="short dark hair",
            ),
            "The unknown woman": PanelPerson(
                timeline="past",
                stage="child",
                label="The unknown woman",
                identity="identity: The unknown woman (female)",
                gender="female",
                outfit="Plain dark school dress",
                hair="Short black hair",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1d",
        shot="medium",
        action=shot.action,
        characters=["Famous novelist@adult", "The unknown woman@child"],
        shot_decision=shot,
    )
    art = PanelArt(panel_id="p1d", page_id="p1", prompt="wordless comic art, no text")
    report = PanelReview(
        consistent=True,
        gender_consistent=True,
        age_consistent=True,
        stage_consistent=True,
        appearance_consistent=True,
        missing_named=False,
        extra_person=False,
        action_consistent=True,
        readable_text=[],
        visible_people=[
            VisiblePerson(
                name="Famous novelist",
                apparent_stage="adult",
                apparent_age="32",
                action="smiling gently toward the girl",
                outfit="dark early-1900s wool overcoat",
                face="gentle warm smile",
                hair="short dark hair",
            ),
            VisiblePerson(
                name="The unknown woman",
                apparent_stage="child",
                apparent_age="9",
                action="standing frozen at the doorway",
                outfit="Plain dark school dress",
                face="timid wide-eyed child",
                hair="Short black hair",
            ),
        ],
        visible_action="Medium shot at the doorway; the novelist smiles gently toward the child.",
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=False,
        readable_text=[],
        defects=[vague],
    )
    with (
        patch("core.agent.tools.ensure_shot", return_value=shot),
        patch("core.agent.tools._sync_shot_framing"),
        patch("core.agent.tools._review_image", new=AsyncMock(return_value=report)),
        patch("core.agent.tools.inspect_panel", new=AsyncMock(return_value=inspection)),
    ):
        review = asyncio.run(_compare_art(state, object(), spec, art, "fake.png"))

    assert review.consistent is True
    assert "readable text in unlettered art" not in review.issues
    assert vague not in review.issues
