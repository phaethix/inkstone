"""Round 102 regressions: blank-paper pose, candle framing, narrator alias, tween age."""

from __future__ import annotations

from core.agent import grounding, panel_review, tools
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    ActionSubject,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def _state_with_bible(*rows: BibleCharacter, source: str = "") -> AgentState:
    state = AgentState(
        source_path="letter.txt",
        source_text=source or "source",
        out_dir="out",
        image_budget=20,
        chat_budget=100,
        max_turns=50,
    )
    for row in rows:
        state.bible[row.name] = row
        state.characters.append(row)
    return state


def test_hyphenated_written_letter_is_not_handwriting_cue() -> None:
    """A stranger-written letter prop must not match the handwriting cue."""
    assert tools._HANDWRITING_CUE.search("stranger-written letter") is None
    assert tools._HANDWRITING_CUE.search("thick stranger-written letter on the desk") is None
    assert tools._HANDWRITING_CUE.search("written text") is not None
    assert tools._HANDWRITING_CUE.search("visible letter") is not None


def test_blank_paper_wording_keeps_lean_back_pose_with_letter_prop() -> None:
    """Blank-paper wording must not delete a seated/lean-back clause that names a letter."""
    text = (
        "r leans back into a high-backed chair, one hand resting on the thick "
        "stranger-written letter on the desk, his face still and unreadable; "
        "window light falls across his short glossy hair and sports jacket."
    )
    cleaned = tools._blank_paper_wording(text)
    assert "leans back" in cleaned.lower()
    assert "high-backed chair" in cleaned.lower()
    assert "window light" in cleaned.lower()


def test_setting_action_drift_ignores_window_light() -> None:
    """Ambient 'window light' must not block stripping a cigar next-beat from setting."""
    assert tools._SETTING_ACTION_DRIFT_RE.search("window light falls across his hair") is None
    assert tools._SETTING_ACTION_DRIFT_RE.search("lights a cigar") is not None
    chinese = "然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来"
    stripped = tools._strip_setting_action_drift(
        chinese,
        "r leans back into a high-backed chair; window light falls across his hair",
    )
    assert stripped == ""


def test_retain_counted_props_skips_cigar_next_beat() -> None:
    """Counted-prop retention must not dump a later cigar/letter beat into setting."""
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="r leans back into a high-backed chair with one hand on the letter",
        setting="a dim study",
        source_beat=(
            "他就舒舒服服地往靠背椅上一靠；然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。"
        ),
        people={
            "r": PanelPerson(timeline="present", label="r", gender="male", stage="adult"),
        },
    )
    grounding.retain_counted_props(shot)
    assert "雪茄" not in (shot.setting or "")
    assert "点上" not in (shot.setting or "")
    assert "dim study" in (shot.setting or "")


def test_four_corner_candles_promote_extreme_close_to_wide() -> None:
    """Four bed-corner candles need a wide frame even when the action says extreme close."""
    source = "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=(
            "Extreme close on the child's closed eyes and folded hands over the white shirt; "
            "陌生女人's hand stays trembling at the frame edge"
        ),
        setting=source,
        source_beat=source,
        people={
            "陌生女人": PanelPerson(
                timeline="liminal", label="陌生女人", gender="female", stage="adult"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p2-p3",
        role="detail",
        shot="extreme_close",
        action=shot.action,
        source_beat=source,
        characters=["陌生女人@adult"],
        timeline="liminal",
        shot_decision=shot,
    )
    tokens = tools._effective_camera_tokens(spec)
    assert "wide" in tokens
    assert "extreme_close" not in tokens


def test_bed_child_survives_unmentioned_cast_drop() -> None:
    """A synthetic bed-child cast member must survive possessive/unmentioned pruning."""
    source = (
        "这个温柔的可怜的孩子此刻就躺在那儿，他的双手也给合拢来，搁在他的白衬衫上面，"
        "床的四角高高地燃着四支蜡烛。"
    )
    mother = BibleCharacter(
        name="陌生女人",
        role="the widow/narrator who writes the letter",
        gender="female",
        narrative_function="letter_writer",
    )
    state = _state_with_bible(mother, source=source)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=(
            "Extreme close on the child's closed eyes and folded hands over the white shirt; "
            "candlelight on the still face, while 陌生女人's hand stays trembling at the frame edge"
        ),
        setting=source,
        source_beat=source,
        people={
            "陌生女人": PanelPerson(
                timeline="liminal", label="陌生女人", gender="female", stage="adult"
            ),
        },
        binding=ShotBinding(subjects=[ActionSubject(name="陌生女人")]),
    )
    spec = PagePanelSpec(
        panel_id="p2-p3",
        role="detail",
        shot="extreme_close",
        action=shot.action,
        source_beat=source,
        characters=["陌生女人@adult"],
        timeline="liminal",
        shot_decision=shot,
        resolved_cast={
            "陌生女人": PanelPerson(
                timeline="liminal", label="陌生女人", gender="female", stage="adult"
            ),
        },
    )
    assert tools._retain_depicted_bed_child(state, spec) is True
    assert any(name == "boy" or "儿子" in name or "child" in name.lower() for name in shot.people)
    tools._drop_absent_possessive_unmentioned_cast(state, spec)
    assert any(name == "boy" or "儿子" in name or "child" in name.lower() for name in shot.people)


def test_co_cast_thirteen_year_old_girl_collapses_onto_narrator() -> None:
    """「十三岁的小女孩」 co-cast with 陌生女人 must collapse to one narrator identity."""
    narrator = BibleCharacter(
        name="陌生女人",
        role="the widow/narrator who writes the letter",
        gender="female",
        narrative_function="letter_writer",
        aliases=["写信的女人"],
    )
    girl = BibleCharacter(
        name="十三岁的小女孩",
        role="the girl when she first met the novelist, at the entrance",
        gender="female",
        narrative_function="child",
    )
    novelist = BibleCharacter(
        name="r",
        role="famous novelist; recipient of the letter",
        gender="male",
        narrative_function="love_interest",
    )
    state = _state_with_bible(narrator, girl, novelist)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=(
            "From over the girl's shoulder, r gives a faint warm smile and speaks gently; "
            "her back and school bag form a small dark shape in the foreground"
        ),
        setting="doorway of Viennese apartment building",
        source_beat='你冲着我一笑，用一种非常轻柔的声音对我说："多谢，小姐。"',
        people={
            "r": PanelPerson(timeline="past", label="r", gender="male", stage="adult"),
            "十三岁的小女孩": PanelPerson(
                timeline="past",
                label="十三岁的小女孩",
                gender="female",
                stage="teen",
                age=13,
            ),
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen"
            ),
        },
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="r"),
                ActionSubject(name="十三岁的小女孩"),
                ActionSubject(name="陌生女人"),
            ]
        ),
    )
    spec = PagePanelSpec(
        panel_id="p1-p3",
        role="dialogue",
        shot="over_shoulder",
        action=shot.action,
        characters=["r@adult", "十三岁的小女孩@teen", "陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
        resolved_cast={k: v.model_copy(deep=True) for k, v in shot.people.items()},
    )
    assert tools._is_co_cast_young_narrator_row(state, "十三岁的小女孩", "陌生女人") is True
    assert tools._collapse_narrator_clone_cast(state, spec) is True
    people = set(shot.people)
    assert not ({"十三岁的小女孩", "陌生女人"} <= people)
    assert "r" in people
    assert "陌生女人" in people or "十三岁的小女孩" in people


def test_tween_age_accepts_adult_label_for_fifteen_year_old() -> None:
    """A teen with age 15 must not stage-conflict when the reviewer labels them adult ~15."""
    person = PanelPerson(
        timeline="past",
        stage="teen",
        age=15,
        label="十三岁的小女孩",
        gender="female",
    )
    visible = VisiblePerson(
        name="十三岁的小女孩",
        apparent_stage="adult",
        apparent_age="around 15",
    )
    assert panel_review.appearance_conflict(person, visible) == ""
