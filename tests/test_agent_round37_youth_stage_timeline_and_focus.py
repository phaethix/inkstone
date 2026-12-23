"""Round 37 youth stage, timeline recovery, offscreen, and focus fixes.

Round 36 live 2-chapter E2E forced the 13–15-year-old ``女孩`` to
``stage: adult`` after a bible merge wiped her identity, mapped ``女同学``
onto the adult narrator, left two flashback panels undrawn after a
timeline/blocking citation failure, kept ``R`` in a ``not yet visible``
shot, staged a woman's inset hand as a child, contradicted an eyes
close-up with ``hands and prop only, no faces``, and stripped possessives
into ``the the knee`` / ``the the face``.
"""

from __future__ import annotations

import re
from pathlib import Path

from core.agent import grounding, tools
from core.agent.gates import bible_row
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import CharacterCanon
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

GIRL = "女孩"
CLASSMATE = "女同学"
NARRATOR = "陌生女人"
NARRATOR_ALIAS = "叙述者"
NOVELIST = "R."
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CJK_RE = re.compile(r"[\u3400-\u9fff]")
GIRL_IDENTITY = f"identity: {GIRL} (female, child)"
GIRL_ROLE = "child narrator"
CH2_GIRL_ROLE = "旁白/十三至十五岁的邻家女孩，后写信者"
YOUTH_FACE = "13–15 features, round cheeks, no age lines"
NARRATOR_FACE = "hollow tired eyes, thin cheeks, a few fine age lines"
EYES_ACTION = "Close-up of R.'s eyes over the handwritten letter"
HAND_ACTION = "In the bottom-right inset, a woman's hand holds a fifth candle"
NOT_YET_VISIBLE = "R. is not yet visible; the girl waits in the hall"
POSSESSIVE_ACTION = "Close on the girl's face as she looks at the young novelist's knee"
CLASSMATE_ACTION = "She looks toward the stairs"
CLASSMATE_SOURCE = "我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。"
TIMELINE_FAIL = "people[0].blocking[0] at 26: life marks this sentence as a different timeline"
BLOCKING_FAIL = "people[0].blocking[0] at 86: blocking is not a visible action"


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
    timeline: str = "present",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    complete: bool = True,
    binding: ShotBinding | None = None,
    disagreement: str = "",
) -> PagePanelSpec:
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        timeline=timeline,
        setting_ref=setting,
        source_beat=source or action,
        characters=characters,
    )
    decision = ShotDecision(
        grounded=True,
        complete=complete,
        timeline=timeline,
        action=action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
        binding=binding,
        disagreement=disagreement,
        source_ids=[1],
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _girl_row(**overrides) -> BibleCharacter:
    payload = dict(
        name=GIRL,
        gender="female",
        role=GIRL_ROLE,
        narrative_function="child",
        face_lock=YOUTH_FACE,
        identity_line=GIRL_IDENTITY,
        outfit_lock="a navy schoolgirl dress with a white collar",
        stage_faces={"teen@past": YOUTH_FACE, "child@past": YOUTH_FACE},
    )
    payload.update(overrides)
    return BibleCharacter(**payload)


def _narrator_row(name: str = NARRATOR) -> BibleCharacter:
    return BibleCharacter(
        name=name,
        gender="female",
        role="letter writer",
        narrative_function="letter_writer",
        face_lock=NARRATOR_FACE,
        identity_line=f"identity: {name} (female, letter_writer)",
        outfit_lock="a dark wool walking dress",
        aliases=["narrator", "我"],
        stage_faces={
            "teen@past": "a pale teen girl",
            "adult@present": NARRATOR_FACE,
            "child@past": "a small girl",
        },
    )


def _classmate_row() -> BibleCharacter:
    return BibleCharacter(
        name=CLASSMATE,
        gender="female",
        role="classmate",
        narrative_function="child",
        face_lock="a 13-year-old schoolgirl with braids",
        identity_line=f"identity: {CLASSMATE} (female, child)",
        outfit_lock="a school pinafore",
    )


def _ch2_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        established_bible_names=[GIRL, NARRATOR, CLASSMATE, NOVELIST],
        characters=[
            CharacterAsset(name=GIRL, role=GIRL_ROLE),
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=CLASSMATE, role="classmate"),
            CharacterAsset(name=NOVELIST, role="novelist"),
        ],
        bible={
            GIRL: _girl_row(),
            NARRATOR: _narrator_row(),
            CLASSMATE: _classmate_row(),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
                identity_line=f"identity: {NOVELIST} (male, letter_reader)",
                aliases=["novelist", "young novelist"],
            ),
        },
    )


def test_ch2_bible_merge_keeps_girl_identity_english_role_and_child_function(tmp_path):
    state = _ch2_state(tmp_path)
    state.characters = [
        CharacterAsset(name=NARRATOR, role="letter writer"),
        CharacterAsset(name=CLASSMATE, role="classmate"),
        CharacterAsset(name=NOVELIST, role="novelist"),
    ]
    tools._derive_bible_rows(state)
    assert GIRL in state.bible
    girl = state.bible[GIRL]
    assert girl.identity_line == GIRL_IDENTITY
    assert girl.role == GIRL_ROLE
    assert girl.narrative_function == "child"
    assert not CJK_RE.search(girl.role)

    state.characters = [
        CharacterAsset(name=GIRL, role=CH2_GIRL_ROLE, l1_prompt=YOUTH_FACE),
        CharacterAsset(name=NARRATOR, role="letter writer"),
    ]
    tools._derive_bible_rows(state)
    girl = state.bible[GIRL]
    assert girl.identity_line.strip()
    assert girl.identity_line == GIRL_IDENTITY
    assert girl.role == GIRL_ROLE
    assert girl.narrative_function == "child"
    assert not CJK_RE.search(girl.role)

    tools._apply_recon_stages(
        state,
        [
            CharacterCanon(
                canonical_name=GIRL,
                role=CH2_GIRL_ROLE,
                gender="female",
                narrative_function="protagonist",
                face_lock=YOUTH_FACE,
            )
        ],
    )
    girl = state.bible[GIRL]
    assert girl.identity_line.strip()
    assert girl.identity_line != ""
    assert girl.role == GIRL_ROLE
    assert girl.narrative_function == "child"
    assert not CJK_RE.search(girl.role)

    merged = tools._merge_bible_character(
        _girl_row(),
        BibleCharacter(
            name=GIRL,
            gender="female",
            role=CH2_GIRL_ROLE,
            narrative_function="protagonist",
            identity_line="",
        ),
    )
    assert merged.identity_line == GIRL_IDENTITY
    assert merged.role == GIRL_ROLE
    assert merged.narrative_function == "child"


def test_youth_cues_never_emit_adult_stage_beside_teen_features(tmp_path):
    state = _ch2_state(tmp_path)
    state.bible[GIRL] = _girl_row(
        role=CH2_GIRL_ROLE,
        narrative_function="protagonist",
        identity_line="",
        stage_faces={"teen@past": YOUTH_FACE, "adult@present": "adult facial proportions"},
    )
    assert grounding.adult_only_character(state, GIRL) is False

    past = _grounded_panel(
        state,
        panel_id="ch2-p1s3",
        action="The girl stands at the door.",
        setting="the apartment hallway",
        source="那时我十三岁，就住在你现在住的那幢房子里。",
        timeline="past",
        characters=[f"{GIRL}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="adult",
                face=YOUTH_FACE,
            )
        },
    )
    shot = tools.ensure_shot(state, past)
    person = shot.people[GIRL]
    assert person.stage in {"teen", "child"}
    prompt = tools.panel_prompt(state, past)
    assert "stage: adult" not in prompt
    assert "13–15 features" in prompt or "13-15 features" in prompt
    assert re.search(r"stage: (teen|child)", prompt)

    present = _grounded_panel(
        state,
        panel_id="ch2-p1s4",
        action="Close on the girl's face.",
        setting="the apartment hallway",
        source="那时我十三岁。",
        timeline="present",
        shot="close",
        characters=[GIRL],
        people={
            GIRL: PanelPerson(
                timeline="present",
                label=GIRL,
                gender="female",
                stage="teen",
                face=YOUTH_FACE,
            )
        },
    )
    shot = tools.ensure_shot(state, present)
    assert shot.people[GIRL].stage in {"teen", "child"}
    present_prompt = tools.panel_prompt(state, present)
    assert "stage: adult" not in present_prompt


def test_classmate_stays_separate_from_narrator(tmp_path):
    state = _ch2_state(tmp_path)
    state.bible[NARRATOR].aliases.append(CLASSMATE)
    assert grounding._canonical_name(CLASSMATE, grounding._name_index(state)) == CLASSMATE
    row = bible_row(state, CLASSMATE)
    assert row is not None
    assert row.name == CLASSMATE
    match = tools._matching_bible_character(
        state.bible,
        CLASSMATE,
        role="她的同学；好奇、爱讽刺的女孩",
        gender="female",
        narrative_function="child",
    )
    assert match is not None
    assert match.name == CLASSMATE

    panel = _grounded_panel(
        state,
        panel_id="ch2-p2s1",
        action=CLASSMATE_ACTION,
        setting="the building entrance",
        source=CLASSMATE_SOURCE,
        timeline="past",
        characters=[f"{GIRL}@teen", f"{CLASSMATE}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                face=YOUTH_FACE,
            ),
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="female",
                stage="teen",
                face="a 13-year-old schoolgirl with braids",
            ),
        },
        binding=ShotBinding(subjects=[ActionSubject(name=GIRL), ActionSubject(name=CLASSMATE)]),
    )
    shot = tools.ensure_shot(state, panel)
    assert CLASSMATE in shot.people
    assert shot.people[CLASSMATE].stage in {"teen", "child"}
    classmate_face = (shot.people[CLASSMATE].face or "").casefold()
    assert "hollow tired eyes" not in classmate_face
    assert "age lines" not in classmate_face
    narrator_row = bible_row(state, CLASSMATE)
    assert narrator_row is not None and narrator_row.name != NARRATOR
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "hollow tired eyes" not in prompt


def test_timeline_and_invisible_blocking_recover_planned_cast(tmp_path):
    state = _ch2_state(tmp_path)
    timeline_panel = _grounded_panel(
        state,
        panel_id="ch2-p2s2",
        action="The classmate stands at the gate.",
        setting="the building entrance",
        source=CLASSMATE_SOURCE,
        timeline="past",
        characters=[f"{CLASSMATE}@teen"],
        people={},
        complete=False,
        disagreement=TIMELINE_FAIL,
        binding=ShotBinding(subjects=[ActionSubject(name=CLASSMATE)]),
    )
    assert grounding.repair_incomplete_bound_shot(state, timeline_panel)
    shot = timeline_panel.shot_decision
    assert shot is not None and shot.complete
    assert CLASSMATE in shot.people
    assert timeline_panel.resolved_cast
    assert CLASSMATE in timeline_panel.resolved_cast
    assert shot.people[CLASSMATE].timeline == "past"
    assert shot.people[CLASSMATE].stage in {"teen", "child"}
    assert shot.action

    blocking_panel = _grounded_panel(
        state,
        panel_id="ch1-p2s3",
        action="The girl waits while R. reads the letter.",
        setting="the study",
        source="他拆开信封看看，然后开始往下念。",
        timeline="past",
        characters=[f"{NOVELIST}@young", GIRL],
        people={},
        complete=False,
        disagreement=BLOCKING_FAIL,
        binding=ShotBinding(subjects=[ActionSubject(name=NOVELIST), ActionSubject(name=GIRL)]),
    )
    state.bible[NOVELIST].stage_faces = {"adult@past": "a young adult man"}
    assert grounding.repair_incomplete_bound_shot(state, blocking_panel)
    shot = blocking_panel.shot_decision
    assert shot is not None and shot.complete
    assert blocking_panel.resolved_cast
    assert GIRL in shot.people
    assert shot.people[GIRL].timeline == "past"
    assert shot.action


def test_not_yet_visible_stays_offscreen_and_woman_hand_is_adult_hands_only(tmp_path):
    state = _ch2_state(tmp_path)
    for phrase in (
        "R. is not yet visible",
        "R. has not yet appeared",
        "R. is yet to appear",
        "R. has not yet arrived",
        "R. is still unseen",
    ):
        assert grounding.depicted_role(NOVELIST, phrase) == "offscreen"
        assert grounding._explicitly_absent(NOVELIST, phrase)

    hidden = _grounded_panel(
        state,
        panel_id="ch1-p2s2",
        action=NOT_YET_VISIBLE,
        setting="the apartment hallway",
        source=NOT_YET_VISIBLE,
        timeline="past",
        characters=[NOVELIST, GIRL],
        people={
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="elder",
                hair="gray-white hair",
                face="a dark-haired adult man",
            ),
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                face=YOUTH_FACE,
            ),
        },
    )
    shot = tools.ensure_shot(state, hidden)
    assert NOVELIST not in shot.people
    assert NOVELIST not in (hidden.resolved_cast or {})
    assert GIRL in shot.people

    hand = _grounded_panel(
        state,
        panel_id="ch1-p2s1",
        action=HAND_ACTION,
        setting="a candlelit bedroom",
        source="床的四角高高地燃着四支蜡烛。",
        timeline="past",
        shot="close",
        characters=[f"{NARRATOR}@child"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="child",
                face="a small girl",
            )
        },
    )
    shot = tools.ensure_shot(state, hand)
    person = shot.people[NARRATOR]
    assert person.stage == "adult"
    prompt = tools.panel_prompt(state, hand).casefold()
    assert "stage: child" not in prompt
    assert "hands only" in prompt or "hands and prop only" in prompt
    assert "pinafore" not in prompt
    assert "child's" not in prompt


def test_eyes_focus_is_not_a_hands_only_crop_and_possessives_stay_grammatical(tmp_path):
    state = _ch2_state(tmp_path)
    eyes = _grounded_panel(
        state,
        panel_id="ch1-p1s4",
        action=EYES_ACTION,
        setting="the novelist's study",
        source="他拆开信封看看，然后开始往下念。",
        timeline="present",
        shot="extreme_close",
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                focus="eyes",
                face="a dark-haired adult man",
            )
        },
    )
    state.panels = [
        PanelArt(
            panel_id=eyes.panel_id,
            page_id="p1",
            path="x.png",
            consistent=False,
            redraw_requested=True,
            redraws=1,
            review_checks={
                "action_or_framing_mismatch": True,
                "action_consistent": False,
            },
        )
    ]
    prompt = tools.panel_prompt(state, eyes)
    lowered = prompt.casefold()
    assert "shot focuses on this person's eyes" in lowered
    assert "hands and prop only, no faces" not in lowered

    faces = _grounded_panel(
        state,
        panel_id="ch2-p1s3",
        action=POSSESSIVE_ACTION,
        setting="the apartment hallway",
        source="那时我十三岁。",
        timeline="past",
        characters=[GIRL, "young novelist"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                face=YOUTH_FACE,
            ),
            "young novelist": PanelPerson(
                timeline="past",
                label="young novelist",
                gender="male",
                stage="adult",
                face="a dark-haired adult man",
            ),
        },
    )
    state.bible["young novelist"] = state.bible[NOVELIST].model_copy(
        update={"name": "young novelist", "aliases": ["novelist", NOVELIST]}
    )
    prompt = tools.panel_prompt(state, faces)
    lowered = prompt.casefold()
    assert "the the " not in lowered
    assert "person a's" in lowered or "person b's" in lowered
    neutralized = tools._neutralize_possessive_refs(
        POSSESSIVE_ACTION, state, faces.shot_decision
    ).casefold()
    assert "the the " not in neutralized
    assert "person a's" in neutralized or "person b's" in neutralized
