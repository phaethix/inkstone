"""Round 91 regression tests: inset extras, dream-setting cleanup, and sole-cast prose."""

from __future__ import annotations

from core.agent import tools
from core.agent.state import AgentState, CharacterAsset
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _girl_person() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        stage="teen",
        age=13,
        label="十三岁的女孩",
        identity="identity: 十三岁的女孩 (female)",
        gender="female",
    )


def _writer_person() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        stage="adult",
        age=None,
        label="著名小说家",
        identity="identity: 著名小说家 (male)",
        gender="male",
    )


def _elder_person() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        stage="elder",
        age=None,
        label="老约翰",
        identity="identity: 老约翰 (male)",
        gender="male",
    )


def _state_with_cast() -> AgentState:
    return AgentState(
        source_path="book.txt",
        out_dir="out",
        characters=[
            CharacterAsset(name="著名小说家", role="protagonist, recipient of the letter"),
            CharacterAsset(name="十三岁的女孩", role="sender of the letter, the narrator"),
            CharacterAsset(name="老约翰", role="servant of the writer"),
        ],
    )


def test_bind_action_extras_ignores_people_inside_discarded_dream_inset() -> None:
    """An old man mentioned only inside a stripped dream-inset clause must not join shot.people."""
    state = _state_with_cast()
    action = (
        "The girl's face in close-up, eyes wide, a small dream-inset in the corner "
        "showing the imagined old man with glasses and a white beard, "
        "now crossed out by the real sight."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={"十三岁的女孩": _girl_person()},
    )
    spec = PagePanelSpec(
        panel_id="p4_p3",
        shot="close",
        action=action,
        characters=["十三岁的女孩@teen"],
        timeline="past",
        shot_decision=shot,
    )

    changed = tools._bind_action_extras(state, spec)
    assert not changed
    assert list(shot.people) == ["十三岁的女孩"]


def test_bind_action_extras_still_binds_non_inset_main_scene_extra() -> None:
    """A person staged directly in the main single-scene action is still bound."""
    state = _state_with_cast()
    action = "The girl stands in the doorway while an old man steps past her into the hall."
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={"十三岁的女孩": _girl_person()},
    )
    spec = PagePanelSpec(
        panel_id="p_main",
        shot="medium",
        action=action,
        characters=["十三岁的女孩@teen"],
        timeline="past",
        shot_decision=shot,
    )

    changed = tools._bind_action_extras(state, spec)
    assert changed
    assert "old man" in shot.people


def test_strip_off_cast_setting_drops_dream_vision_and_uncast_elder() -> None:
    """Meta directives and off-cast imagined elders are stripped from setting."""
    state = _state_with_cast()
    cjk_setting = (
        "我梦见的是一个戴眼镜的和蔼可亲的老年人，可你一出现，"
        "--原来你的模样跟你今天的样子完全相似，原来你这个人始终没有变化，"
        "尽管岁月在你身上缓缓地流逝！"
    )
    en_setting = (
        "A dream-vision panel where a kind old man wearing glasses and a white beard is imagined, "
        "then the imagined image is struck through, revealing the real, unchanged person behind it."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action="The girl's face in close-up, eyes wide.",
        setting=cjk_setting,
        people={"十三岁的女孩": _girl_person()},
    )
    spec = PagePanelSpec(
        panel_id="p4_p3",
        shot="close",
        action=shot.action,
        characters=["十三岁的女孩@teen"],
        timeline="past",
        shot_decision=shot,
    )

    assert tools._strip_off_cast_setting(state, spec)
    assert shot.setting == ""
    assert tools._strip_off_cast_scene_text(state, spec, en_setting) == ""
    room = "Dim early-1900s Vienna apartment hallway with wood paneling and warm brass wall lamps."
    assert tools._strip_off_cast_scene_text(state, spec, room) == room


def test_strip_off_cast_setting_keeps_elder_when_elder_is_in_cast() -> None:
    """Do not strip an elder mention from setting when an elder is actually in shot.people."""
    state = _state_with_cast()
    setting = "Warm parlor where an elderly man wearing glasses rests near the bookshelves."
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action="The servant dusts a pile of books.",
        setting=setting,
        people={"老约翰": _elder_person()},
    )
    spec = PagePanelSpec(
        panel_id="p_elder",
        shot="medium",
        action=shot.action,
        characters=["老约翰@elder"],
        timeline="past",
        shot_decision=shot,
    )

    assert tools._strip_off_cast_scene_text(state, spec, setting) == setting


def test_strip_uncast_sole_cast_action_drops_opposite_gender_staged_clause() -> None:
    """In a sole-male shot, a clause staging the sleeping girl's form is stripped cleanly."""
    state = _state_with_cast()
    action = (
        "the face, soft and dreamlike, floats in a dim room; "
        "the girl's sleeping form is a small silhouette on a narrow bed in the foreground."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={"著名小说家": _writer_person()},
    )
    spec = PagePanelSpec(
        panel_id="p4_p6",
        shot="wide",
        action=action,
        characters=["著名小说家@adult"],
        timeline="past",
        shot_decision=shot,
    )

    changed = tools._strip_uncast_sole_cast_action(state, spec)
    assert changed
    assert "girl" not in shot.action.casefold()
    assert "narrow bed" not in shot.action.casefold()
    assert "floats in a dim room" in shot.action


def test_strip_uncast_sole_cast_action_preserves_prop_possessives_negations_and_bg_groups() -> None:
    """Prop/place possessives, negated mentions, and background groups are not stripped."""
    state = _state_with_cast()
    action_prop = (
        "The girl stands outside the writer's door; "
        "she holds the writer's letter with no man nearby."
    )
    shot_prop = ShotDecision(
        grounded=True,
        timeline="past",
        action=action_prop,
        people={"十三岁的女孩": _girl_person()},
    )
    spec_prop = PagePanelSpec(
        panel_id="p_prop",
        shot="medium",
        action=action_prop,
        characters=["十三岁的女孩@teen"],
        timeline="past",
        shot_decision=shot_prop,
    )
    assert not tools._strip_uncast_sole_cast_action(state, spec_prop)
    assert shot_prop.action == action_prop

    action_bg = (
        "A short diagonal step from the street into the emptied apartment: "
        "movers stand around paper-wrapped furniture and two folded camp cots, "
        "while 十三岁的女孩 looks down into the bare room from the doorway."
    )
    shot_bg = ShotDecision(
        grounded=True,
        timeline="past",
        action=action_bg,
        people={"十三岁的女孩": _girl_person()},
    )
    spec_bg = PagePanelSpec(
        panel_id="ch2_p02_b",
        shot="wide",
        action=action_bg,
        characters=["十三岁的女孩@teen"],
        timeline="past",
        shot_decision=shot_bg,
    )
    assert not tools._strip_uncast_sole_cast_action(state, spec_bg)
    assert shot_bg.action == action_bg
