"""Round 59 regression tests: scenery paraphrase, panel IDs, readable text, indoor vehicles."""

from __future__ import annotations

from core.agent.grounding import _restore_scenery_action
from core.agent.tools import (
    _drawn_surface,
    _readable_strings,
    _sanitize_indoor_vehicle_action,
    _uniquify_panel_ids,
    _unsubstantiated_readable_text_defect,
)
from core.schemas import (
    ComicPagePlan,
    ComicPagePlanSet,
    LetteringBox,
    PagePanelSpec,
    ShotBinding,
    ShotDecision,
)


def test_restore_scenery_action_handles_cross_language_paraphrase_for_zero_cast():
    spec = PagePanelSpec(
        panel_id="p2-01",
        role="establishing",
        shot="wide",
        characters=[],
        action=(
            "A small child's bed with white sheets lies at rest, four tall candles burning "
            "at its corners; a small table beside holds a fifth candle and a long manuscript, "
            "the room otherwise empty and still."
        ),
        source_beat=(
            "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上，就和人死去的时候一样；"
            "他的眼睛，他那双聪明的黑眼睛，刚刚给合上了，他的双手也给合拢来，搁在他的白衬衫上面，"
            "床的四角高高地燃着四支蜡烛。"
        ),
    )
    shot = ShotDecision(
        grounded=True,
        source_ids=[23],
        binding=ShotBinding(subjects=[]),
        source_beat=spec.source_beat,
        action=(
            "A narrow child's bed lies still with white sheets; the dead child's eyes are closed "
            "and his hands rest folded on his white shirt. Four tall candles burn at the four "
            "corners of the bed."
        ),
    )
    assert _restore_scenery_action(spec, shot) is True
    assert "eyes" not in shot.action.lower()
    assert "hands" not in shot.action.lower()
    assert "four tall candles" in shot.action.lower()


def test_restore_scenery_action_keeps_cast_guard_when_planned_action_has_body_part():
    spec = PagePanelSpec(
        panel_id="p2-01",
        role="detail",
        shot="extreme_close",
        characters=[],
        action="Extreme close-up of a hand holding the sealed envelope.",
        source_beat="他的双手也给合拢来，搁在他的白衬衫上面。",
    )
    shot = ShotDecision(
        grounded=True,
        source_ids=[23],
        binding=ShotBinding(subjects=[]),
        source_beat=spec.source_beat,
        action="Close-up of folded hands on a white shirt.",
    )
    assert _restore_scenery_action(spec, shot) is False


def test_uniquify_panel_ids_normalizes_generic_panel_id_without_collisions():
    pages = ComicPagePlanSet(
        pages=[
            ComicPagePlan(
                page_id="p1",
                panels=[
                    PagePanelSpec(panel_id="p1-01", shot="wide", action="street arrival"),
                    PagePanelSpec(panel_id="panel", shot="medium", action="reading newspaper"),
                    PagePanelSpec(panel_id="p1-02", shot="medium", action="sitting in armchair"),
                    PagePanelSpec(panel_id="p1-03", shot="extreme_close", action="envelope"),
                ],
                lettering_boxes=[
                    LetteringBox(panel_id="panel", kind="caption", text="Morning in Vienna."),
                ],
            )
        ]
    )
    assert _uniquify_panel_ids(pages) is True
    ids = [p.panel_id for p in pages.pages[0].panels]
    assert ids == ["p1-01", "p1-04", "p1-02", "p1-03"]
    assert pages.pages[0].lettering_boxes[0].panel_id == "p1-04"


def test_readable_strings_and_unsubstantiated_defect_drop_meta_complaints_keep_real_text():
    en_claim = "Newspapers on the side table have readable printed text on their pages"
    zh_claim = "报纸表面出现可读的标题/文字/数字纹理，属于可读字符瑕疵"
    zh_claim_short = "报纸表面出现可读的标题/文字/数字纹理"

    assert _unsubstantiated_readable_text_defect(en_claim) is True
    assert _unsubstantiated_readable_text_defect(zh_claim) is True
    assert _unsubstantiated_readable_text_defect(zh_claim_short) is True
    assert _readable_strings([en_claim, zh_claim, zh_claim_short]) == []

    # Real transcribed words, quoted text, all-caps lettering, and speech bubbles MUST remain kept.
    assert _unsubstantiated_readable_text_defect("Newspaper headline reads 'Vienna Daily'") is False
    assert _unsubstantiated_readable_text_defect("Speech bubble with readable text") is False
    assert _unsubstantiated_readable_text_defect("Sign with readable EXIT letters") is False
    assert _readable_strings(["THE TIMES", "维也纳日报", "Chapter 1", "sign reads 'OPEN'"]) == [
        "THE TIMES",
        "维也纳日报",
        "Chapter 1",
        "sign reads 'OPEN'",
    ]


def test_sanitize_indoor_vehicle_action_strips_moving_van_in_apartment_corridor():
    action = (
        "A thirteen-year-old girl in a plain modest dress stands at the apartment doorway, "
        "peering curiously across the corridor toward a moving van and a tall stack of books "
        "at the opposite door."
    )
    cleaned = _sanitize_indoor_vehicle_action(action, "apartment corridor")
    assert "moving van" not in cleaned.lower()
    assert "a tall stack of books" in cleaned.lower()

    standalone = _sanitize_indoor_vehicle_action(
        "She looks down the hallway toward a moving van.", "apartment hallway"
    )
    assert "moving van" not in standalone.lower()
    assert "stacked moving crates and furniture" in standalone.lower()

    # Outdoor / street / through-window views remain untouched.
    outdoor = _sanitize_indoor_vehicle_action(
        "She looks through the window at a moving van parked on the street below.",
        "apartment corridor",
    )
    assert "moving van" in outdoor.lower()

    spec = PagePanelSpec(panel_id="p2-02", shot="medium", action=action)
    shot = ShotDecision(grounded=True, action=action, setting="apartment corridor")
    drawn_action, drawn_setting, _ = _drawn_surface(spec, shot)
    assert "moving van" not in drawn_action.lower()
    assert drawn_setting == "apartment corridor"
