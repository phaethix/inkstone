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
    _extreme_wide_minor_outfit_defect,
    _indecipherable_mark_defect,
    _look_lock_issues,
    _with_color_lock,
    panel_prompt,
)
from core.schemas import (
    ActionSubject,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def _base_state(tmp_path: Path) -> AgentState:
    return AgentState(
        run_id="r57-test",
        chapter_index=0,
        source_path=str(tmp_path / "book.txt"),
        out_dir=str(tmp_path),
        era="Vienna c.1900–1910",
        style_guide="manhua/comic style: clean black ink line art, soft cel shading, flat colors",
        bible={
            "陌生女人": BibleCharacter(
                name="陌生女人",
                identity_line="identity: 陌生女人 (female, letter_writer)",
                face_lock="sorrowful face",
                outfit_lock="Simple dark mourning dress",
                role="letter writer / narrator of the secret letter",
                gender="female",
                narrative_function="letter_writer",
                aliases=["narrator", "叙述者"],
            ),
            "母亲的寡妇": BibleCharacter(
                name="母亲的寡妇",
                identity_line="identity: 母亲的寡妇 (female, parent)",
                face_lock="stern widow",
                outfit_lock="full-length dark mourning dress",
                role="the girl's mother / accountant's widow",
                gender="female",
                narrative_function="parent",
            ),
        },
    )


def test_collapse_narrator_clone_cast_merges_young_narrator_girl_and_preserves_youth_stage(
    tmp_path: Path,
) -> None:
    state = _base_state(tmp_path)
    state.bible["女孩"] = BibleCharacter(
        name="女孩",
        identity_line="identity: 女孩 (female, child)",
        role="young narrator / thirteen-year-old girl",
        gender="female",
        narrative_function="child",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="liminal",
        setting="suburban apartment hallway",
        action=(
            "High-angle view of two opposite doors; "
            "the mother in mourning stands with her thin young daughter."
        ),
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="陌生女人"),
                ActionSubject(name="女孩"),
                ActionSubject(name="母亲的寡妇"),
            ]
        ),
        people={
            "陌生女人": PanelPerson(
                timeline="liminal",
                stage="adult",
                label="陌生女人",
                identity="identity: 陌生女人 (female)",
                gender="female",
            ),
            "女孩": PanelPerson(
                timeline="liminal",
                stage="teen",
                label="女孩",
                identity="identity: 女孩 (female)",
                gender="female",
                outfit="a plain dark child's dress with a white collar",
            ),
            "母亲的寡妇": PanelPerson(
                timeline="liminal",
                stage="adult",
                label="母亲的寡妇",
                identity="identity: 母亲的寡妇 (female)",
                gender="female",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p2d",
        shot="high_angle",
        action=shot.action,
        characters=["女孩@child", "母亲的寡妇@adult"],
        timeline="liminal",
        shot_decision=shot,
    )
    assert _collapse_narrator_clone_cast(state, spec)
    assert list(shot.people.keys()) == ["陌生女人", "母亲的寡妇"]
    assert shot.people["陌生女人"].stage == "teen"
    assert shot.people["陌生女人"].outfit == "a plain dark child's dress with a white collar"
    assert spec.characters == ["陌生女人@child", "母亲的寡妇@adult"]


def test_unrelated_girl_row_stays_distinct(tmp_path: Path) -> None:
    state = _base_state(tmp_path)
    state.bible["女孩"] = BibleCharacter(
        name="女孩",
        identity_line="identity: 女孩 (female, child)",
        role="baker's daughter down the street",
        gender="female",
        narrative_function="child",
    )
    assert not _cast_name_is_narrator_clone(state, "女孩")


def test_unknown_adult_movers_do_not_trigger_stage_or_look_conflict_on_sole_teen(
    tmp_path: Path,
) -> None:
    state = _base_state(tmp_path)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="empty apartment interior",
        action=(
            "The girl's apartment is bare: packed boxes, two canvas field beds on a bare floor, "
            "movers carry out furniture through the doorway; the girl stands small in the middle."
        ),
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="陌生女人",
                identity="identity: 陌生女人 (female)",
                gender="female",
                hair="dark practical schoolgirl hair",
                outfit="school uniform with homemade patched skirt",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2-s2",
        shot="extreme_wide",
        action=shot.action,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )
    state.pages = ComicPagePlanSet(pages=[ComicPagePlan(page_number=2, panels=[spec])])
    art = PanelArt(
        panel_id="p2-s2", page_id="p2", prompt="test prompt", path=str(tmp_path / "p2-s2.png")
    )

    visible = [
        VisiblePerson(
            name="陌生女人",
            apparent_stage="teen",
            apparent_age="14",
            action="standing in the middle of the emptied room",
            outfit="white blouse and patched skirt",
            hair="dark short hair",
        ),
        VisiblePerson(
            name="unknown",
            apparent_stage="adult",
            action="mover carrying furniture toward the doorway",
            outfit="grayish work jacket and dark pants",
            hair="blonde short hair",
        ),
        VisiblePerson(
            name="unknown",
            apparent_stage="adult",
            action="mover standing in doorway",
            outfit="gray work jacket and pants",
            hair="blonde short hair",
        ),
    ]
    assert _look_lock_issues(state, shot, visible, spec=spec) == []

    report = PanelReview(
        consistent=True,
        gender_consistent=True,
        age_consistent=True,
        stage_consistent=True,
        appearance_consistent=True,
        missing_named=False,
        extra_person=False,
        action_consistent=True,
        visible_people=visible,
        visible_action=(
            "Extreme wide interior; a teenage girl stands in the center "
            "while two movers carry furniture."
        ),
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=True,
        readable_text=[],
        defects=[],
    )
    with (
        patch("core.agent.tools.ensure_shot", return_value=shot),
        patch("core.agent.tools._sync_shot_framing"),
        patch("core.agent.tools._review_image", new=AsyncMock(return_value=report)),
        patch("core.agent.tools.inspect_panel", new=AsyncMock(return_value=inspection)),
    ):
        review = asyncio.run(_compare_art(state, object(), spec, art, "fake.png"))

    assert review.consistent is True
    assert not any("visible stage contradicts" in issue for issue in review.issues)
    assert "reported stage conflict" not in review.issues


def test_faint_door_plate_does_not_trigger_readable_text_defect() -> None:
    d1 = "There is a small door plate/label with readable-looking lettering near the door handle."
    d2 = "A faint readable-looking label or plate appears on the door edge/handle area."
    assert _indecipherable_mark_defect(d1)
    assert _indecipherable_mark_defect(d2)
    assert not has_unplanned_text(f"{d1}; {d2}", [], set())

    # Actual legible words must still be rejected.
    real = 'The door plate has legible text reads "APARTMENT 4B".'
    assert not _indecipherable_mark_defect(real)
    assert has_unplanned_text(real, [], set())


def test_extreme_wide_minor_outer_layer_nitpick_is_filtered(tmp_path: Path) -> None:
    nitpick = (
        "The 陌生女人 is drawn wearing a blue jacket over a white top with a grey patched skirt, "
        "which conflicts with the stated outfit of a school uniform with homemade patched skirt, "
        "likely by adding a non-uniform outer jacket layer."
    )
    assert _extreme_wide_minor_outfit_defect(nitpick)
    assert not _extreme_wide_minor_outfit_defect(
        "The character is wearing a modern hoodie and denim jeans, "
        "which conflicts with the stated outfit."
    )

    state = _base_state(tmp_path)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="Vienna street outside apartment building",
        action="Extreme wide street scene: two teenage girls chat by the doorway.",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                identity="identity: 陌生女人 (female)",
                gender="female",
                outfit="school uniform with homemade patched skirt",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1-s1",
        shot="extreme_wide",
        action=shot.action,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )
    state.pages = ComicPagePlanSet(pages=[ComicPagePlan(page_number=1, panels=[spec])])
    art = PanelArt(
        panel_id="p1-s1", page_id="p1", prompt="test prompt", path=str(tmp_path / "p1-s1.png")
    )
    report = PanelReview(
        consistent=True,
        gender_consistent=True,
        age_consistent=True,
        stage_consistent=True,
        appearance_consistent=True,
        missing_named=False,
        extra_person=False,
        action_consistent=True,
        visible_people=[
            VisiblePerson(
                name="陌生女人",
                apparent_stage="teen",
                apparent_age="14",
                action="standing at doorway",
                outfit="blue school jacket over white top and grey patched skirt",
            )
        ],
        visible_action="Extreme wide street scene; teenage girl stands at the doorway.",
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=False,
        readable_text=[],
        defects=[nitpick],
    )
    with (
        patch("core.agent.tools.ensure_shot", return_value=shot),
        patch("core.agent.tools._sync_shot_framing"),
        patch("core.agent.tools._review_image", new=AsyncMock(return_value=report)),
        patch("core.agent.tools.inspect_panel", new=AsyncMock(return_value=inspection)),
    ):
        review = asyncio.run(_compare_art(state, object(), spec, art, "fake.png"))

    assert review.consistent is True
    assert review.issues == []


def test_cold_winter_night_scene_overrides_warm_color_palette(tmp_path: Path) -> None:
    warm = _with_color_lock("clean black ink line art", scene="sunlit Viennese street")
    assert "consistent warm color palette" in warm

    cold = _with_color_lock(
        "clean black ink line art",
        scene="cold, hard corridor floor on a freezing January night",
    )
    assert "consistent warm color palette" not in cold
    assert "cold dim dark winter-night lighting" in cold

    state = _base_state(tmp_path)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="cold, hard corridor floor on a freezing January night",
        action="In the frozen January hallway, the girl lies flat on the cold hard floor.",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                identity="identity: 陌生女人 (female)",
                gender="female",
                outfit="thin plain cotton shift/dress",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2-s3",
        shot="low_angle",
        action=shot.action,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )
    prompt = panel_prompt(state, spec)
    assert "consistent warm color palette" not in prompt
    assert "cold dim dark winter-night lighting" in prompt
