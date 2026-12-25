"""Round 53 cast, detail-crop, off-panel, reviewer, and blank-paper fixes.

Round 52 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept Chapter 1 at 7/8. The blocked panels came from a medium carpet shot
rewritten as hands-only because the action named an arm, absent or
possessive-only people left in ``sd.people``, an off-panel clause painted as
a third figure, authorized movers treated as extra cast, and blank letter
paper that also asked for faint ink texture.
"""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    action_background_extras,
    authorized_background_defect,
    inventory_issues,
)
from core.agent.state import AgentState, BibleCharacter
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
BLANK_CREAM = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
)
CARPET_ACTION = (
    "drags a heavy patterned carpet through person C's open doorway; "
    "peers past his arm and sees the writing desk with its blue crystal vase "
    "of flowers, books, and pictures inside."
)
ABSENT_ACTION = (
    "the girl stands in the hallway; the closed wooden door is shut tight, "
    "person B does not appear."
)
CJK_ABSENT_ACTION = "女孩站在走廊里；关上的木门紧闭，著名小说家不出镜。"
P1S3_ACTION = (
    "tight close-up of the reader's surprised, softened eyes looking down at "
    "the top edge of the opened letter; person A holds the open letter; the "
    "surface of the page faces the reader while his eyes narrow, a still, "
    "surprised pause"
)
OFF_PANEL_ACTION = (
    "the girl and the servant stand in the doorway; off-panel person C waits in the study"
)
MOVERS_ACTION = (
    "Moving workers place packed boxes and two canvas cots into an empty room. "
    "The girl and her mother watch."
)
MOVERS_DEFECT = (
    "The panel depicts two adult male movers working with boxes, but the "
    "grounded shot and people inventory only name the teen woman and her "
    "mother; the action only authorizes the already-deposited boxes and cots, "
    "not visible offscreen/extra workers."
)
HANDS_ACTION = "hands only, no face; his fingers hover over a blank envelope"
P1S1_ACTION = (
    "extreme close-up of the opened letter on the desk; the reader looks down at the blank page"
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
    caption: str = "",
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
        caption=caption,
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=action,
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


def test_medium_carpet_shot_keeps_faces_and_restores_person_subjects(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p01_pan04",
        action=CARPET_ACTION,
        characters=[f"{GIRL}@teen", f"{SERVANT}@elder", f"{NOVELIST}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
                hair="dark hair",
                outfit="a plain period dress",
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
                hair="gray-white hair",
                outfit="a dark servant's coat",
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair="short dark hair",
                outfit="a tailored dark wool suit",
            ),
        },
        setting="the apartment doorway",
        source="她拖着沉重的花地毯穿过敞开的门，从他臂旁望进去。",
        shot="medium shot",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert GIRL in shot.people
    assert SERVANT in shot.people
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "hands only" not in lowered
    assert "crop tightly to the named detail" not in lowered
    assert "person a drags" in lowered
    assert "person b peers" in lowered
    assert "dark hair" in lowered
    assert "gray-white hair" in lowered
    assert "plain period dress" in lowered
    assert "servant's coat" in lowered or "servant" in lowered


def test_wide_character_action_with_arm_is_not_hands_only(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p01_pan04_wide",
        action=CARPET_ACTION,
        characters=[f"{GIRL}@teen", f"{SERVANT}@elder"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
                hair="dark hair",
                outfit="a plain period dress",
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
                hair="gray-white hair",
                outfit="a dark servant's coat",
            ),
        },
        setting="the apartment doorway",
        shot="wide shot",
        role="action",
    )
    prompt = _prompt(state, panel).casefold()
    assert "hands only" not in prompt
    assert "crop tightly to the named detail" not in prompt
    assert "person a" in prompt
    assert "person b" in prompt


def test_genuine_hands_only_closeup_still_crops_to_hands(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_hands",
        action=HANDS_ACTION,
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
        setting="the writing desk",
        shot="extreme_close",
        role="detail",
    )
    prompt = _prompt(state, panel).casefold()
    assert "hands only" in prompt


def test_absent_person_b_drops_from_cast_and_visual_prompt(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p02_pan04",
        action=ABSENT_ACTION,
        characters=[f"{GIRL}@teen", f"{NOVELIST}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
        },
        setting="the hallway",
        source="关上的木门紧闭，著名小说家不出镜。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [GIRL]
    prompt = _prompt(state, panel).casefold()
    assert "person b" not in prompt
    assert "does not appear" not in prompt
    assert "the only people in the image are: person a" in prompt
    assert "person a, person b" not in prompt


def test_cjk_absence_drops_novelist_from_cast(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p02_pan04_cjk",
        action=CJK_ABSENT_ACTION,
        characters=[f"{GIRL}@teen", f"{NOVELIST}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
        },
        setting="the hallway",
        source=CJK_ABSENT_ACTION,
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST not in shot.people
    assert GIRL in shot.people
    prompt = _prompt(state, panel)
    assert "不出镜" not in prompt
    assert NOVELIST not in prompt


def test_possessive_doorway_drops_absent_person_c(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p01_pan04_door",
        action=CARPET_ACTION,
        characters=[f"{GIRL}@teen", f"{SERVANT}@elder", f"{NOVELIST}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
        },
        setting="the apartment doorway",
        shot="medium shot",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST not in shot.people
    prompt = _prompt(state, panel).casefold()
    assert "person c" not in prompt
    assert "person c's" not in prompt
    assert "open doorway" in prompt


def test_solo_letter_closeup_drops_unmentioned_narrator(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1s3",
        action=P1S3_ACTION,
        characters=[f"{NOVELIST}@adult", f"{NARRATOR}@teen"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair="short dark hair",
            ),
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            ),
        },
        timeline="present",
        setting="the writing desk",
        source="他低头看着拆开的信。",
        shot="extreme_close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NOVELIST]
    prompt = _prompt(state, panel).casefold()
    assert "person b" not in prompt
    assert "person a, person b" not in prompt
    assert "the only people in the image are: person a" in prompt


def test_off_panel_clause_is_stripped_from_image_prompt_not_caption(tmp_path):
    state = _chapter2_state(tmp_path)
    caption = "她说：请进。"
    panel = _grounded_panel(
        state,
        panel_id="ch2_p01_pan03",
        action=OFF_PANEL_ACTION,
        characters=[f"{GIRL}@teen", f"{SERVANT}@elder"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
            ),
        },
        setting="the doorway",
        shot="medium",
        caption=caption,
    )
    shot = tools.ensure_shot(state, panel)
    assert "off-panel" not in (shot.action or "").casefold()
    prompt = _prompt(state, panel).casefold()
    assert "off-panel" not in prompt
    assert "off-screen" not in prompt
    assert panel.caption == caption


def test_reviewer_allows_action_authorized_background_movers():
    extras = action_background_extras(MOVERS_ACTION)
    assert "workers" in extras or "movers" in extras
    assert authorized_background_defect(MOVERS_DEFECT, MOVERS_ACTION)
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=MOVERS_ACTION,
        setting="an empty room",
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
            ),
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
            ),
        },
    )
    inspection = PixelInspection(
        cast_supported=False,
        action_matches=True,
        people_match=False,
        observations_match=False,
        defects=[MOVERS_DEFECT],
        readable_text=[],
    )
    visible = [
        VisiblePerson(name=GIRL, apparent_stage="teen", action="watches"),
        VisiblePerson(name=MOTHER, apparent_stage="adult", action="watches"),
        VisiblePerson(name="unknown", apparent_stage="adult", action="moving workers place boxes"),
        VisiblePerson(name="unknown", apparent_stage="adult", action="mover carrying a cot"),
    ]
    issues = inventory_issues(shot, visible, MOVERS_ACTION, inspection)
    joined = " ".join(issues).casefold()
    assert "movers" not in joined
    assert "extra workers" not in joined
    assert inspection.cast_supported is True
    assert inspection.people_match is True
    assert inspection.defects == []


def test_movers_prompt_authorizes_unnamed_background_workers(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p02_pan02",
        action=MOVERS_ACTION,
        characters=[f"{GIRL}@teen", f"{MOTHER}@adult"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
                age=40,
            ),
        },
        setting="an empty room",
        source="母亲和女孩看着搬运工人把打包的箱子和两张帆布床搬进空房间。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert GIRL in shot.people
    assert MOTHER in shot.people
    prompt = _prompt(state, panel).casefold()
    assert "foreground named characters are strictly: person a, person b" in prompt
    assert "unnamed background" in prompt
    assert "workers" in prompt or "movers" in prompt


def test_blank_letter_closeups_use_one_clean_paper_constraint(tmp_path):
    state = _chapter1_state(tmp_path)
    for panel_id, action, shot_name in (
        ("ch1_p1s1", P1S1_ACTION, "extreme_close"),
        ("ch1_p1s3", P1S3_ACTION, "extreme_close"),
    ):
        panel = _grounded_panel(
            state,
            panel_id=panel_id,
            action=action,
            characters=[f"{NOVELIST}@adult"],
            people={
                NOVELIST: PanelPerson(
                    timeline="present",
                    label=NOVELIST,
                    gender="male",
                    stage="adult",
                    age=41,
                    hair="short dark hair",
                    focus="信纸",
                )
            },
            timeline="present",
            setting="a writing desk",
            shot=shot_name,
            role="detail",
        )
        prompt = _prompt(state, panel)
        lowered = prompt.casefold()
        assert BLANK_CREAM in lowered
        assert "faint out-of-focus ink texture" not in lowered
        assert "faint unreadable ink texture" not in lowered
        assert "faint unreadable texture" not in lowered
        assert "plain plain blank" not in lowered
        assert lowered.count("plain blank unruled cream paper") == 1
