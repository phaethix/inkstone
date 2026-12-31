"""Round 94 regressions: open-letter envelope rule, cigar parity, stage hair."""

from __future__ import annotations

from core.agent import tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _novelist_state(*, stage_hair: str = "") -> AgentState:
    row = BibleCharacter(
        name="著名的小说家",
        gender="male",
        role="维也纳作家",
        narrative_function="letter_reader",
        hair_lock="",
        stage_hair={"adult@present": stage_hair} if stage_hair else {},
        aliases=["作家", "the writer"],
    )
    return AgentState(
        source_path="story.txt",
        out_dir="out",
        bible={"著名的小说家": row},
        era="Vienna, circa 1890s–1900s",
    )


def test_strip_unplanned_cigar_removes_chinese_smoking_subclause_and_keeps_action() -> None:
    """Chinese smoking sub-clauses are stripped while keeping the hand-to-letter beat."""
    action = (
        "宽敞公寓内，男人靠在沙发椅上，膝盖摊开一封厚信；"
        "他停下阅读，一只手朝信纸伸出，另一只手夹着烟；暖黄灯光圈住小间。"
    )
    cleaned = tools._strip_unplanned_cigar(action, "")
    assert "夹着烟" not in cleaned
    assert "他停下阅读，一只手朝信纸伸出" in cleaned
    assert "膝盖摊开一封厚信" in cleaned


def test_strip_unplanned_cigar_removes_english_holding_a_smoke_and_keeps_action() -> None:
    """English 'the other holding a smoke' is stripped while keeping the reaching hand."""
    action = (
        "The writer in his armchair, a thick envelope open in his lap; "
        "he stops reading, one hand raised toward the letter, the other holding a smoke; "
        "the apartment is warm and small."
    )
    cleaned = tools._strip_unplanned_cigar(action, "")
    assert "smoke" not in cleaned.casefold()
    assert "he stops reading, one hand raised toward the letter" in cleaned
    assert "a thick envelope open in his lap" in cleaned


def test_cigar_clause_re_matches_chinese_smoke_but_not_candle_smoke() -> None:
    """Tobacco smoke phrases match while unrelated candle/chimney smoke does not."""
    assert tools._CIGAR_CLAUSE_RE.search("另一只手夹着烟")
    assert tools._CIGAR_CLAUSE_RE.search("他正抽烟看信")
    assert tools._CIGAR_CLAUSE_RE.search("the other holding a smoke")
    assert not tools._CIGAR_CLAUSE_RE.search("一缕烛烟袅袅升起")
    assert not tools._CIGAR_CLAUSE_RE.search("chimney smoke over the rooftops")


def test_round75_prompt_fixes_skips_sealed_thick_envelope_rule_when_open_in_lap() -> None:
    """An open thick envelope/letter in his lap must not get the sealed-envelope-on-table rule."""
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        source_beat="他不胜惊讶地停了下来。",
        action="男人靠在沙发椅上，膝盖摊开一封厚信；他停下阅读，一只手朝信纸伸出。",
        people={
            "著名的小说家": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="著名的小说家",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1s4",
        shot="wide",
        action=(
            "The writer in his armchair, a thick envelope open in his lap; "
            "he stops reading, one hand raised toward the letter."
        ),
        source_beat=shot.source_beat,
        characters=["著名的小说家@adult"],
        timeline="present",
        shot_decision=shot,
    )

    fixed = tools._round75_prompt_fixes(
        "The apartment. wide shot; person A in his armchair, a thick envelope open in his lap.",
        spec,
    )
    assert tools._THICK_ENVELOPE_RULE not in fixed


def test_round75_prompt_fixes_keeps_sealed_thick_envelope_rule_for_unopened_table_envelope() -> (
    None
):
    """An unopened thick envelope on a table still receives the sealed-envelope rule."""
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        source_beat="桌上放着一封厚厚的陌生来信。",
        action="男人坐在扶手椅里，目光落在茶几上一封厚厚的信封上。",
        people={
            "著名的小说家": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="著名的小说家",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1s1",
        shot="medium",
        action="The writer glances at a thick envelope resting on the side table.",
        source_beat=shot.source_beat,
        characters=["著名的小说家@adult"],
        timeline="present",
        shot_decision=shot,
    )

    fixed = tools._round75_prompt_fixes(
        "The apartment. medium shot; person A glances at a thick envelope on the side table.",
        spec,
    )
    assert tools._THICK_ENVELOPE_RULE in fixed


def test_round76_prompt_fixes_respects_stage_hair_and_prompt_light_hair() -> None:
    """Dark-hair rule is not appended when stage_hair or solo prompt hair specifies light hair."""
    state = _novelist_state(stage_hair="Glossy short light-colored hair, neatly styled")
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        source_beat="他不胜惊讶地停了下来。",
        action="男人坐在扶手椅里看信。",
        people={
            "著名的小说家": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="著名的小说家",
                hair="",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1s4",
        shot="wide",
        action="The writer sits in his armchair with the open letter.",
        source_beat=shot.source_beat,
        characters=["著名的小说家@adult"],
        timeline="present",
        shot_decision=shot,
    )

    fixed = tools._round76_prompt_fixes(
        "identity: person A; hair: Glossy short light-colored hair, neatly styled.",
        spec,
        state,
    )
    assert tools._DARK_HAIR_RULE not in fixed


def test_round76_prompt_fixes_still_applies_dark_hair_rule_with_grey_haired_companion() -> None:
    """A companion's grey hair does not disable the dark-hair lock for the novelist."""
    state = _novelist_state(stage_hair="")
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        source_beat="老仆人把信递给作家。",
        action="老仆人和作家站在门口。",
        people={
            "著名的小说家": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="著名的小说家",
                hair="",
            ),
            "老约翰": PanelPerson(
                timeline="present",
                stage="elder",
                gender="male",
                label="老约翰",
                hair="Short grey-white hair",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1s2",
        shot="medium",
        action="The elderly servant hands the letter to the writer with glossy young hair.",
        source_beat=shot.source_beat,
        characters=["著名的小说家@adult", "老约翰@elder"],
        timeline="present",
        shot_decision=shot,
    )

    fixed = tools._round76_prompt_fixes(
        "identity: person A; hair: glossy hair. identity: person B; hair: Short grey-white hair.",
        spec,
        state,
    )
    assert tools._DARK_HAIR_RULE in fixed
