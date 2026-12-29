"""Round 95 regression tests for extras, truncated actions, solo contact, and hands-only."""

from core.agent import grounding, panel_review, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    ActionSubject,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def _base_state(tmp_path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "book.txt"),
        source_text="Sample Vienna story text.",
        out_dir=str(tmp_path / "out"),
        era="Vienna c. 1890-1910",
    )
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        role="Letter writer / narrator of the letter",
        gender="female",
        narrative_function="letter_writer",
        identity_line="identity: 陌生女人 (female, letter_writer)",
        outfit_lock="a slate-blue blouse with a long dark skirt",
    )
    state.bible["会计员的寡妇"] = BibleCharacter(
        name="会计员的寡妇",
        role="The unknown woman's mother / minor supporting character",
        gender="female",
        narrative_function="parent",
        identity_line="identity: 会计员的寡妇 (female, parent)",
        outfit_lock="a simple, modest, small-bourgeois widow's dress",
    )
    return state


def test_background_laborers_and_moving_van_authorized_in_prompt_and_review(tmp_path):
    state = _base_state(tmp_path)
    action = (
        "a thin thirteen-year-old girl in a simple dark dress, school satchel over one shoulder, "
        "standing in the apartment hallway and looking out the open front door; "
        "a moving van and two laborers visible in the daylight beyond the doorway; "
        "her mouth slightly open, eyes wide."
    )
    assert "movers" in panel_review.action_background_extras(action)
    assert "workers" in panel_review.action_background_extras(action)

    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="apartment hallway",
        action=action,
        source_beat="有一天下午，我放学回家，看见搬运车停在楼前，我站在门口惊奇地望着一切。",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="陌生女人",
                gender="female",
                outfit="a simple dark dress",
            )
        },
        binding=ShotBinding(
            narrator="陌生女人",
            subjects=[
                ActionSubject(
                    name="陌生女人", reference="narrator", gender="female", age=13, stage="teen"
                )
            ],
        ),
    )
    spec = PagePanelSpec(
        panel_id="p02b",
        role="establishing",
        shot="medium",
        action=action,
        source_beat=shot.source_beat,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "distant unnamed background" in prompt
    assert "she is alone in the corridor" not in prompt
    assert "no second face or other person visible anywhere in the frame" not in prompt

    visible_people = [
        panel_review.VisiblePerson(
            name="陌生女人",
            apparent_stage="teen",
            apparent_age="13-15",
            outfit="simple dark dress with white collar, brown satchel strap",
            face="teen proportions, wide eyes, small open mouth",
            hair="brown, short wavy hair",
        ),
        panel_review.VisiblePerson(
            name="unknown",
            apparent_stage="adult",
            outfit="dark coat and trousers, flat cap",
            face="visible in profile",
        ),
        panel_review.VisiblePerson(
            name="unknown",
            apparent_stage="adult",
            outfit="tan jacket, dark trousers, flat cap",
            face="facing forward",
        ),
    ]
    visible_action = (
        "A thin teenage girl in a dark dress stands in the apartment hallway looking out the "
        "open front door; beyond the doorway, two laborers stand near a wheeled cart."
    )
    inspection = panel_review.PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=False,
        observations_match=True,
        readable_text=False,
        defects=[],
    )
    categories: set[str] = set()
    issues = panel_review.inventory_issues(
        shot, visible_people, visible_action, inspection, state=state, categories=categories
    )
    assert "cast_mismatch" not in categories
    assert not any("visible inventory does not confirm" in item for item in issues)


def test_truncated_subject_clause_restored_and_solo_shoulder_contact_stripped(tmp_path):
    state = _base_state(tmp_path)
    full_action = (
        "At the front door, the girl in school uniform opens the door and blocks the entrance; "
        "their shoulders nearly touch and she stands frozen."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="front door of the apartment building",
        action="their shoulders nearly touch and she stands frozen.",
        source_beat="你下了车想走进门去，我情不自禁地给你把门打开，这样我就挡了你的道，我俩差点撞在一起。",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                gender="female",
            )
        },
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="陌生女人", reference="other", gender="female", stage="teen")
            ]
        ),
    )
    spec = PagePanelSpec(
        panel_id="panel_01b",
        role="action",
        shot="medium",
        action=full_action,
        source_beat=shot.source_beat,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )

    shot.inputs = grounding.fingerprint(state, spec, shot)
    tools.ensure_shot(state, spec)
    cleaned = (spec.shot_decision.action or "").casefold()
    assert "opens the door and blocks the entrance" in cleaned
    assert "she stands frozen" in cleaned
    assert "their shoulders nearly touch" not in cleaned


def test_truncated_peephole_subject_clause_restored_and_not_scenery_only(tmp_path):
    state = _base_state(tmp_path)
    full_action = (
        "The girl crouches by the family's front door with a book, watching through the small "
        "brass peephole toward the door; a the yellow traveling bag is visible down the hall."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="the family's front door, cold hallway",
        action="a the yellow traveling bag is visible down the hall.",
        source_beat="我手里拿着一本书，坐在小窗孔跟前，坐在冰冷的门道里守候着你。",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                gender="female",
            )
        },
        binding=ShotBinding(
            narrator="陌生女人",
            subjects=[
                ActionSubject(name="陌生女人", reference="other", gender="female", stage="teen")
            ],
        ),
    )
    spec = PagePanelSpec(
        panel_id="panel_01d",
        role="action",
        shot="close",
        action=full_action,
        source_beat=shot.source_beat,
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=shot,
    )

    shot.inputs = grounding.fingerprint(state, spec, shot)
    tools.ensure_shot(state, spec)
    assert "crouches by the family's front door" in (spec.shot_decision.action or "")
    assert "a the yellow traveling bag" not in (spec.shot_decision.action or "")
    assert "the yellow traveling bag" in (spec.shot_decision.action or "")

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "no people, no figures in frame; scenery only" not in prompt
    assert "identity: person a" in prompt


def test_suggested_off_frame_clause_stripped_and_speaking_posture_not_hands_only(tmp_path):
    state = _base_state(tmp_path)
    shot_action = (
        "Close shot: the mother's hands rest on the sofa arm as she speaks; "
        "the visiting man sits nearby, his hand or body suggested off-frame; "
        "the mother's posture is downward and awkward, speaking softly and hesitantly."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        setting="sofa arm, family drawing room",
        action=shot_action,
        source_beat="我妈把我拉到沙发上坐到她的身边，然后吞吞吐吐、羞羞答答地开始说道。",
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="adult",
                label="陌生女人",
                gender="female",
            ),
            "会计员的寡妇": PanelPerson(
                timeline="past",
                stage="adult",
                label="会计员的寡妇",
                gender="female",
            ),
        },
        binding=ShotBinding(
            subjects=[
                ActionSubject(
                    name="陌生女人", reference="narrator", gender="female", stage="adult"
                ),
                ActionSubject(
                    name="会计员的寡妇", reference="other", gender="female", stage="adult"
                ),
            ]
        ),
    )
    spec = PagePanelSpec(
        panel_id="panel_02c",
        role="transition",
        shot="close",
        action="The mother's hands rest on the sofa arm as she speaks.",
        source_beat=shot.source_beat,
        characters=["会计员的寡妇@adult", "陌生女人@adult"],
        timeline="past",
        shot_decision=shot,
    )

    assert not tools._inset_hand_only(shot_action)
    assert tools._inset_hand_only("the mother's hands grip the edge of the table")
    assert tools._inset_hand_only(
        "Outside the inset, in the margin: the mother's hands grip the table"
    )

    shot.inputs = grounding.fingerprint(state, spec, shot)
    tools.ensure_shot(state, spec)
    cleaned = (spec.shot_decision.action or "").casefold()
    assert "visiting man" not in cleaned
    assert "suggested off-frame" not in cleaned
    assert spec.shot_decision.people["会计员的寡妇"].depicted_role != "hands_only"
    assert spec.shot_decision.people["陌生女人"].depicted_role != "hands_only"

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools.panel_prompt(state, spec).casefold()
    assert "only the sleeve and cuff are visible" not in prompt
    assert "stage: adult" in prompt
