"""Regression tests for Round 60 E2E root-cause fixes."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.grounding import LifeCitation, PanelPerson, ShotDecision
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import is_placeholder_visual_text
from core.schemas import PagePanelSpec


def _make_state() -> AgentState:
    return AgentState(
        out_dir="/tmp/round60-test",
        era="Vienna c.1900–1910",
        style_guide="Manhua / comic art style: clean black ink line art.",
        bible={
            "写信的女人": BibleCharacter(
                name="写信的女人",
                role="narrator",
                gender="female",
                outfit_lock="unknown; source silent",
                stage_outfits={
                    "teen@past": "unknown; source silent",
                    "teen@present": (
                        "old school smock made from mother's household gown "
                        "with a square patch on the left side"
                    ),
                    "adult@present": "a mustard waist over a white blouse and a brown skirt",
                },
                stage_hair={
                    "teen@past": "unknown at time of death; source silent",
                    "teen@present": "brown hair in a neat school braid",
                },
            ),
            "母亲": BibleCharacter(
                name="母亲",
                role="mother",
                gender="female",
                outfit_lock="a charcoal mourning dress with a dark shawl",
            ),
        },
    )


class TestSilentOutfitPlaceholder:
    def test_placeholder_recognizes_source_silent_variants(self):
        assert is_placeholder_visual_text("unknown; source silent")
        assert is_placeholder_visual_text("unknown, source silent")
        assert is_placeholder_visual_text("unknown at time of death; source silent")
        assert is_placeholder_visual_text("source silent")
        assert is_placeholder_visual_text("text is silent")
        assert is_placeholder_visual_text("no new description given")
        assert not is_placeholder_visual_text("dark hair (no new description given)")
        assert not is_placeholder_visual_text("silent expression")
        assert not is_placeholder_visual_text("old school smock with a square patch")

    def test_with_bible_anchors_replaces_silent_outfit_with_same_stage_fallback(self):
        state = _make_state()
        person = PanelPerson(
            timeline="past",
            stage="teen",
            gender="female",
            hair="unknown at time of death; source silent",
            outfit="unknown; source silent",
        )
        anchored = tools._with_bible_anchors(state, "写信的女人", person, sole=True)
        assert "school smock" in anchored.outfit
        assert "unknown" not in anchored.outfit.casefold()
        assert "silent" not in anchored.hair.casefold()

    def test_review_appearance_marks_empty_outfit_as_not_stated(self):
        person = PanelPerson(
            timeline="past",
            stage="teen",
            gender="female",
            outfit="unknown; source silent",
            hair="unknown at time of death; source silent",
        )
        line = tools._appearance(person, reviewing=True, name="写信的女人")
        assert "outfit: not stated (any era-appropriate clothing is acceptable)" in line
        assert "unknown" not in line.casefold()
        assert "silent" not in line.casefold()


class TestAgeZeroGuard:
    def test_life_fact_rejects_zero_and_impossible_ages(self):
        rows = [
            LifeCitation(at=28, timeline="past", period="depicted", age=0),
            LifeCitation(at=30, timeline="past", period="depicted", age=150),
        ]
        assert grounding._life_fact(rows, [28], "age") is None

    def test_life_fact_accepts_valid_positive_age(self):
        rows = [LifeCitation(at=3, timeline="present", period="depicted", age=41)]
        fact = grounding._life_fact(rows, [3], "age")
        assert fact is not None
        assert fact.age == 41

    def test_enforce_age_stage_clears_zero_age_without_setting_child(self):
        person = PanelPerson(timeline="present", stage="adult", gender="female", age=0)
        assert grounding.enforce_age_stage(person) is False
        assert person.age is None
        assert person.stage == "adult"

    def test_appearance_never_emits_about_zero_years_old(self):
        person = PanelPerson(timeline="past", stage="adult", gender="female", age=0)
        line = tools._appearance(person, reviewing=False, name="写信的女人")
        assert "0 years old" not in line


class TestNewspaperMetaReadableText:
    def test_readable_strings_drops_newspaper_meta_descriptions(self):
        assert tools._readable_strings(["small text on the newspaper"]) == []
        assert tools._readable_strings(["faint print on folded newspaper"]) == []
        assert tools._readable_strings(["newspaper headline"]) == []
        assert tools._readable_strings(["printed columns on newspaper"]) == []
        assert tools._readable_strings(["报纸表面模糊印刷文字"]) == []

    def test_readable_strings_keeps_real_transcribed_words_and_blocking_text(self):
        assert tools._readable_strings(["THE TIMES"]) == ["THE TIMES"]
        assert tools._readable_strings(["1905"]) == ["1905"]
        assert tools._readable_strings(["Happy Birthday"]) == ["Happy Birthday"]
        assert tools._readable_strings(['newspaper headline "VIENNA"']) == [
            'newspaper headline "VIENNA"'
        ]
        assert tools._readable_strings(["speech bubble on newspaper"]) == [
            "speech bubble on newspaper"
        ]


class TestUncastOtsFraming:
    def test_strips_uncast_mother_ots_and_between_them(self):
        state = _make_state()
        shot = ShotDecision(
            grounded=True,
            timeline="past",
            action=(
                "Over 母亲's shoulder, 写信的女人@teen turns away toward the door, "
                "lips parted, hands clenched at her sides, the two camp beds visible between them."
            ),
            people={
                "写信的女人": PanelPerson(timeline="past", stage="teen", gender="female"),
            },
        )
        spec = PagePanelSpec(
            panel_id="unit2_p2_panel_2",
            shot="medium",
            action=shot.action,
            characters=["写信的女人@teen"],
            shot_decision=shot,
        )
        changed = tools._prune_unseen_panel_people(state, spec)
        assert changed is True
        assert "母亲" not in shot.action
        assert "between them" not in shot.action
        assert "写信的女人@teen turns away toward the door" in shot.action
        assert "母亲" not in spec.action

    def test_keeps_ots_when_character_is_in_cast(self):
        state = _make_state()
        action = "Over 母亲's shoulder, 写信的女人@teen turns away toward the door."
        cleaned = tools._strip_uncast_ots_framing(action, {"写信的女人", "母亲"}, state)
        assert cleaned == action
