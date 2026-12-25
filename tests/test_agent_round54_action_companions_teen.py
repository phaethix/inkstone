"""Round 54 action sanitizer, companion cast, teen cues, and stray-clause fixes.

Round 53 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
completed Chapter 1 and kept Chapter 2 at 5/8. The blocked or visually wrong
panels came from CJK names stripped out of the action, unnamed classmates and
students treated as illegal extras, a teen drawn as an adult, leftover
``not present`` fragments, and bed/peephole guards copied into unrelated
scenes.
"""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    action_supporting_figures,
    authorized_supporting_defect,
    inventory_issues,
)
from core.agent.panel_scene import drawing_references
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

NARRATOR = "陌生女人"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
GIRL = "我"
MOTHER = "我的母亲"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
TICKET_ACTION = (
    "stops by the ticket window, tilts the open paper toward the light to check the date"
)
TEA_CJK_ACTION = (
    "Over the shoulder of 老约翰 holding the tea tray: 著名小说家's face above the open manuscript"
)
WALK_MIXED_ACTION = "medium, low_angle 著名小说家走进房间"
WALK_ENGLISH_ACTION = "person A walks into the room from the doorway"
PEEPHOLE_COMPANION_ACTION = (
    "Through the peephole, the open doorway reveals a young man in a dark jacket "
    "laughing with two loose-haired university students; the elderly butler John "
    "stands back holding a tray"
)
CLASSMATE_ACTION = (
    "In a street outside the building, a small early-1900s motorcar stops; "
    "person B leaps lightly from the car in one motion, while person A in her "
    "patched school apron stands at the gate with her classmate, both watching "
    "the car approach."
)
TEEN_CORRIDOR_ACTION = (
    "person A in her patched school apron stands in the cold corridor outside a "
    "door —he is not present—"
)
CLASSMATE_DEFECT = (
    "Unrequested foreground focal figure: the classmate at the gate is not named "
    "in the shot's people cast"
)
PEEPHOLE_DEFECT = (
    "visible inventory does not confirm exactly the depicted people; unconfirmed cast in the image"
)
NO_SECOND_PEEPHOLE = (
    "no second face or other person visible anywhere in the frame, doorway, or peephole"
)
TEEN_CUE = (
    "young teenager around 13-15 years old, youthful adolescent facial proportions, "
    "slight teenage build, clearly a school-age teen rather than an adult in their twenties"
)


def _fingerprint(state: AgentState, panel: PagePanelSpec) -> None:
    assert panel.shot_decision is not None
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)


def _grounded_panel(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    timeline: str = "past",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    role: str = "action",
    shot_action: str = "",
) -> PagePanelSpec:
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        role=role,
        timeline=timeline,
        setting_ref=setting,
        source_beat=source or action,
        characters=characters,
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=shot_action or action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
        source_ids=[1],
        binding=ShotBinding(subjects=[ActionSubject(name=name) for name in people]),
        person_evidence={name: {"seen": name} for name in people},
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _prompt(state: AgentState, panel: PagePanelSpec) -> str:
    _fingerprint(state, panel)
    return tools.panel_prompt(state, panel)


def _chapter1_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰", "John"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 13-year-old girl",
                outfit_lock="a dark period school dress",
                aliases=["女孩"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a handsome adult man",
                hair_lock="short dark hair",
                outfit_lock="a tailored dark wool suit",
                aliases=["作家", "writer"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="the old servant",
                narrative_function="servant",
                face_lock="a small old servant, weathered lined face",
                hair_lock="gray-white hair",
                outfit_lock="a dark servant's coat",
                aliases=["约翰", "John"],
            ),
        },
    )


def _chapter2_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=GIRL, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰", "John"]),
            CharacterAsset(name=MOTHER, role="the mother", aliases=["母亲"]),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 15-year-old girl",
                hair_lock="dark hair",
                outfit_lock="a plain period dress",
                aliases=["女孩"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a handsome adult man",
                hair_lock="short dark hair",
                outfit_lock="a tailored dark wool suit",
                aliases=["作家", "writer"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="the old servant",
                narrative_function="servant",
                face_lock="a small old servant, weathered lined face",
                hair_lock="gray-white hair",
                outfit_lock="a dark servant's coat",
                aliases=["约翰", "John"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the mother",
                narrative_function="parent",
                face_lock="a tired adult woman",
                hair_lock="dark hair",
                outfit_lock="a dark mourning dress",
                aliases=["母亲"],
            ),
        },
    )


def _assert_intact_action(prompt: str, *needles: str) -> None:
    lowered = prompt.casefold()
    assert "medium shot; medium" not in lowered
    assert "medium, low_angle walks" not in lowered
    assert "of holding the tea tray: 's face" not in lowered
    assert "of  holding" not in lowered
    for needle in needles:
        assert needle.casefold() in lowered


def test_cjk_character_names_become_person_tags_not_empty_holes(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2s2",
        action=TEA_CJK_ACTION,
        characters=[f"{NOVELIST}@adult", f"{SERVANT}@elder"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair="short dark hair",
                outfit="a tailored dark wool suit",
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
                hair="gray-white hair",
                outfit="a dark servant's coat",
            ),
        },
        timeline="present",
        setting="the writer's apartment",
        source="这时仆人端上茶来",
        shot="over_shoulder",
    )
    prompt = _prompt(state, panel)
    _assert_intact_action(prompt, "tea tray", "manuscript")
    lowered = prompt.casefold()
    assert "person a" in lowered and "person b" in lowered
    assert "over the shoulder of person" in lowered
    assert ": 's face" not in lowered
    assert "of holding" not in lowered
    _tags, neutral = drawing_references(state, panel.shot_decision)
    neutralized = tools._drawable_scene_text(neutral(TEA_CJK_ACTION), neutral(TEA_CJK_ACTION))
    assert "person a" in neutralized.casefold()
    assert "person b" in neutralized.casefold()
    assert ": 's face" not in neutralized
    assert "of holding" not in neutralized.casefold()


def test_ticket_window_action_survives_prompt_and_redraw_correction(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1s2",
        action=TICKET_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair="short dark hair",
                outfit="a tailored dark wool suit",
            )
        },
        timeline="present",
        setting="a train station ticket window",
        source="在火车站买了一份报纸。他看了一眼日期",
        shot="medium",
    )
    prompt = _prompt(state, panel)
    _assert_intact_action(prompt, "ticket window", "open paper", "date")
    state.panels.append(
        PanelArt(
            panel_id="ch1_p1s2",
            page_id="p1",
            prompt=prompt,
            path="p1s2.png",
            consistent=False,
            redraw_requested=True,
            redraws=2,
            review_checks={
                "action_or_framing_mismatch": True,
                "action_consistent": False,
                "observation_mismatch": True,
            },
        )
    )
    redraw = _prompt(state, panel)
    _assert_intact_action(redraw, "ticket window", "open paper")
    assert "match this framing and visible action precisely" in redraw.casefold()
    correction = redraw.split("Correction:", 1)[1]
    assert "ticket window" in correction.casefold()
    assert "medium shot; medium" not in correction.casefold()


def test_camera_tokens_do_not_replace_walk_action_prose(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2s4",
        action=WALK_ENGLISH_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
        timeline="present",
        setting="the apartment doorway",
        source="他走进房间",
        shot="medium, low_angle",
        shot_action=WALK_MIXED_ACTION,
    )
    prompt = _prompt(state, panel)
    _assert_intact_action(prompt, "walks into the room")
    collapsed = tools._preserve_action_clause("medium, low_angle walks.", WALK_ENGLISH_ACTION)
    assert "walks into the room" in collapsed.casefold()
    assert collapsed.casefold().strip() != "medium, low_angle walks."
    camera_only = tools._preserve_action_clause("medium shot; medium", TICKET_ACTION)
    assert "ticket window" in camera_only.casefold()


def test_sanitizer_guard_keeps_nonempty_action_prose():
    kept = tools._preserve_action_clause("medium", TICKET_ACTION)
    assert kept.strip()
    assert "ticket window" in kept.casefold()
    assert not tools._collapsed_action_prose(TICKET_ACTION)
    assert tools._collapsed_action_prose("medium")
    assert tools._collapsed_action_prose("medium shot; medium")
    assert tools._collapsed_action_prose("medium, low_angle walks.")


def test_peephole_action_allows_unnamed_students_in_prompt_and_review(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_pan2",
        action=PEEPHOLE_COMPANION_ACTION,
        characters=[f"{SERVANT}@elder"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
                hair="gray-white hair",
                outfit="a dark servant's coat",
            )
        },
        setting="the apartment doorway seen through a peephole",
        source="有时来了一帮年轻人，是你的同学，一批不修边幅的大学生",
        shot="medium",
    )
    prompt = _prompt(state, panel).casefold()
    extras = action_supporting_figures(PEEPHOLE_COMPANION_ACTION)
    assert "student" in extras or "university" in extras
    assert "young man" in extras
    assert "the only people in the image are: person a" not in prompt
    assert NO_SECOND_PEEPHOLE not in prompt
    assert "unnamed supporting" in prompt or "described in the action may appear" in prompt
    shot = tools.ensure_shot(state, panel)
    inspection = PixelInspection(
        cast_supported=False,
        action_matches=True,
        people_match=False,
        observations_match=False,
        defects=[PEEPHOLE_DEFECT],
        readable_text=[],
    )
    visible = [
        VisiblePerson(name=SERVANT, apparent_stage="elder", action="holds a tray"),
        VisiblePerson(
            name="unknown",
            apparent_stage="adult",
            action="young man laughing with university students",
        ),
        VisiblePerson(name="student", apparent_stage="teen", action="laughs in the doorway"),
    ]
    issues = inventory_issues(shot, visible, PEEPHOLE_COMPANION_ACTION, inspection)
    joined = " ".join(issues).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert "unconfirmed cast" not in joined
    assert authorized_supporting_defect(PEEPHOLE_DEFECT, PEEPHOLE_COMPANION_ACTION)


def test_classmate_at_the_gate_is_authorized_foreground_support(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_pan3",
        action=CLASSMATE_ACTION,
        characters=[f"{GIRL}@teen", f"{NOVELIST}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                hair="dark hair",
                outfit="a plain period dress",
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
                hair="short dark hair",
                outfit="a tailored dark wool suit",
            ),
        },
        setting="a street outside the building",
        source="我跟一个女同学站在大门口闲聊。这时驰来一辆小汽车",
        shot="wide",
    )
    prompt = _prompt(state, panel).casefold()
    extras = action_supporting_figures(CLASSMATE_ACTION)
    assert "classmate" in extras
    assert "no other foreground or focal people" not in prompt
    assert "classmate" in prompt
    shot = tools.ensure_shot(state, panel)
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=False,
        observations_match=False,
        defects=[CLASSMATE_DEFECT],
        readable_text=[],
    )
    visible = [
        VisiblePerson(name=GIRL, apparent_stage="teen", action="stands at the gate"),
        VisiblePerson(name=NOVELIST, apparent_stage="adult", action="leaps from the car"),
        VisiblePerson(
            name="classmate",
            apparent_stage="teen",
            action="stands at the gate watching the car",
            outfit="school clothes",
        ),
    ]
    issues = inventory_issues(shot, visible, CLASSMATE_ACTION, inspection)
    joined = " ".join(issues).casefold()
    assert "unrequested foreground" not in joined
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert authorized_supporting_defect(CLASSMATE_DEFECT, CLASSMATE_ACTION)


def test_teen_stage_gets_explicit_age_cue_and_keeps_school_apron(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_pan2",
        action=TEEN_CORRIDOR_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                face="innocent but resolute expression",
                outfit="simple modest house dress",
            )
        },
        setting="a cold corridor outside a door",
        source="我站在门外冷气彻骨的走廊里，身上穿着校服罩裙",
        shot="medium",
    )
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "stage: teen" in lowered
    assert TEEN_CUE.casefold() in lowered
    assert "school apron" in lowered
    identity = lowered.split("identity:", 1)[1].split("the only people", 1)[0]
    assert "school apron" in identity
    assert "house dress" not in identity


def test_negation_fragments_and_unrelated_bed_peephole_clauses_are_removed(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_pan2_clean",
        action=TEEN_CORRIDOR_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
                face="innocent but resolute expression",
                outfit="simple modest house dress",
            )
        },
        setting="a cold corridor outside a door",
        source="我站在门外冷气彻骨的走廊里",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert "not present" not in (shot.action or "").casefold()
    assert "—" not in (shot.action or "")
    prompt = _prompt(state, panel).casefold()
    assert "not present" not in prompt
    assert "he is not present" not in prompt
    assert "the bed is empty or out of view" not in prompt
    assert "no second person lying on the bed" not in prompt
    stripped = tools._strip_negation_fragments(
        "person A waits by the door (not present) —she does not appear—"
    )
    assert "not present" not in stripped.casefold()
    assert "does not appear" not in stripped.casefold()
    assert "person a waits by the door" in stripped.casefold()

    ticket_state = _chapter1_state(tmp_path)
    ticket = _grounded_panel(
        ticket_state,
        panel_id="ch1_p1s2_guard",
        action=TICKET_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
        timeline="present",
        setting="a train station ticket window",
        shot="medium",
    )
    ticket_prompt = _prompt(ticket_state, ticket).casefold()
    assert "doorway, or peephole" not in ticket_prompt
    assert "no second face or other person visible anywhere in the frame" in ticket_prompt

    bed_state = _chapter1_state(tmp_path)
    bed = _grounded_panel(
        bed_state,
        panel_id="ch1_bed_guard",
        action="The stranger woman sits rigid in a hard chair beside the bed",
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
            )
        },
        timeline="present",
        setting="the deathbed room",
        shot="medium",
    )
    bed_prompt = _prompt(bed_state, bed).casefold()
    assert "the bed is empty or out of view" in bed_prompt
