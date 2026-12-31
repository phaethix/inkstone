"""Round 101 regressions: possessive child role inference & camera_view deep-copy safety."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.panel_scene import camera_view
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import infer_narrative_function
from core.schemas import (
    ActionSubject,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def test_possessive_letter_writer_role_does_not_misclassify_child() -> None:
    """Possessive references to the letter writer in a child's role keep child function."""
    assert infer_narrative_function(name="儿子", role="写信女人的独子，已病亡") == "child"
    assert infer_narrative_function(name="boy", role="the letter writer's dead son") == "child"
    assert infer_narrative_function(name="son", role="dead son of the narrator") == "child"
    # Direct letter-author roles still classify as letter_writer.
    assert infer_narrative_function(name="写信的女人", role="写信的女人") == "letter_writer"
    assert infer_narrative_function(name="陌生女人", role="信的作者") == "letter_writer"
    assert infer_narrative_function(name="陌生女人", role="信件的作者") == "letter_writer"
    assert (
        infer_narrative_function(name="unknown woman", role="author of the anonymous letter")
        == "letter_writer"
    )


def test_child_named_son_not_locked_adult_even_with_bogus_adult_plan_tag() -> None:
    """A child row with possessive role keeps child stage even if plan_pages tags @adult."""
    source = (
        "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上，"
        "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
    )
    son = BibleCharacter(
        name="儿子",
        role="写信女人的独子，已病亡",
        gender="male",
        face_lock="a small frail boy",
        narrative_function=infer_narrative_function(name="儿子", role="写信女人的独子，已病亡"),
        stage_outfits={"child@present": "white shirt"},
    )
    mother = BibleCharacter(
        name="写信的女人",
        role="写信的女人",
        gender="female",
        narrative_function="letter_writer",
    )
    spec = PagePanelSpec(
        panel_id="p2-s1",
        role="reaction",
        shot="medium",
        action=(
            "The woman stands motionless at the bedside; the narrow bed holds the boy in white, "
            "four candles at the corners, her hand resting on his small hand"
        ),
        source_beat=source,
        characters=["写信的女人@child", "儿子@adult"],
        timeline="past",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_beat=source,
        action=spec.action,
        binding=ShotBinding(
            narrator="写信的女人",
            subjects=[
                ActionSubject(name="写信的女人", reference="other", gender="female", stage=""),
                ActionSubject(
                    name="儿子", reference="other", gender="male", stage="child", stage_at=1
                ),
            ],
        ),
        person_evidence={
            "儿子": {"seen": source, "stage": source, "stage_timeline": "past"},
            "写信的女人": {"seen": source},
        },
        people={
            "儿子": PanelPerson(
                timeline="past",
                stage="child",
                label="儿子",
                identity="identity: 儿子 (male)",
                gender="male",
            ),
            "写信的女人": PanelPerson(
                timeline="past",
                stage="adult",
                label="写信的女人",
                identity="identity: 写信的女人 (female)",
                gender="female",
            ),
        },
    )
    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        source_text=source,
        bible={"儿子": son, "写信的女人": mother},
        pages=ComicPagePlanSet(pages=[ComicPagePlan(page_id="p2", panels=[spec])]),
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    spec.shot_decision = shot

    assert grounding._adult_narrator_identity(state, "儿子") is False
    assert grounding._row_is_young(state, "儿子") is True
    assert grounding.adult_stage_locked(state, "儿子", shot.people["儿子"], spec) is False

    resolved = tools.ensure_shot(state, spec)
    assert resolved.people["儿子"].stage == "child"
    assert grounding.current(state, spec) is True


def test_camera_view_deep_copy_preserves_shot_fingerprint_on_extreme_close_outfit_strip() -> None:
    """Mutating camera_view(shot).people must not mutate spec.shot_decision or inputs."""
    source = "我使了大劲儿，挪动抖个不住的胳臂，伸出手去用指头去按你的门铃。"
    spec = PagePanelSpec(
        panel_id="p2n3",
        role="detail",
        shot="extreme_close",
        action="A trembling child's hand presses the doorbell button",
        source_beat=source,
        characters=["写信的女人@child"],
        timeline="past",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_beat=source,
        action=spec.action,
        people={
            "写信的女人": PanelPerson(
                timeline="past",
                stage="child",
                label="写信的女人",
                identity="identity: 写信的女人 (female)",
                gender="female",
                outfit="simple modest plain dress",
                focus="trembling hand pressing the doorbell button",
            )
        },
    )
    state = AgentState(
        source_path="book.txt",
        out_dir="out",
        source_text=source,
        pages=ComicPagePlanSet(pages=[ComicPagePlan(page_id="ch2_p2", panels=[spec])]),
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)
    spec.shot_decision = shot

    assert grounding.current(state, spec) is True
    camera = camera_view(shot)
    assert camera.people["写信的女人"] is not shot.people["写信的女人"]

    # Simulate _compare_art clearing outfit on extreme_close views.
    assert tools._omit_extreme_close_outfit(spec) is True
    for person in camera.people.values():
        person.outfit = ""

    assert spec.shot_decision.people["写信的女人"].outfit == "simple modest plain dress"
    assert grounding.current(state, spec) is True
