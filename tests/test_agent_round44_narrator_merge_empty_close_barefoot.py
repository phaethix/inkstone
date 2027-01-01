"""Round 44 narrator merge, empty-room cast, close-up, and barefoot fixes.

Round 43 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
blocked Chapter 1 and Chapter 2 for four deterministic upstream bugs:
``陌生女人`` and ``小女儿`` stayed separate narrator clones tagged ``parent``;
an empty apartment injected the child narrator while a kiosk shot dropped the
planned novelist; extreme close-ups leaked full-body wardrobe and room
inventory into split-screen collages; and a barefoot action kept leather shoes.
"""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import (
    collapse_duplicate_identities,
    infer_narrative_function,
    singleton_narrator_identity,
)
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    ColorBible,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ProjectState,
    ShotDecision,
    VisualBible,
)

NARRATOR = "陌生女人"
GIRL = "小女儿"
WIDOW = "会计员的寡妇"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
NARRATOR_ROLE = "author of the anonymous letter; 41-year-old widow who writes to the novelist"
GIRL_ROLE = (
    "the writer's neighbor; the 13-year-old daughter of the accountant's widow "
    "who lives across the hall"
)
WIDOW_ROLE = "the accountant's widow; mother of the 13-year-old neighbor girl"
NARRATOR_ALIASES = [
    "陌生女人（叙述者）",
    "叙述者",
    "十三岁的我",
    "letter_writer",
    "the woman",
    "the unknown woman",
]
EMPTY_ROOM = (
    "the writer's apartment, candlelight, empty chair, the heavy rug John carried in; "
    "the writer is not yet visible, only the blue crystal vase of flowers on the desk "
    "and a single envelope on the table"
)
KIOSK_ACTION = (
    "A quiet morning at a small newspaper kiosk; the writer stands with a fresh paper "
    "while the servant waits nearby"
)
KIOSK_SOURCE = (
    "著名小说家r·到山里去进行了一次为时三天的郊游之后，这天清晨返回维也纳，在火车站买了一份报纸。"
)
EYES_ACTION = "the writer's eyes, wide and unblinking, reflected in the candle flame"
EYES_SETTING = (
    "the writer's apartment, candlelight, blue crystal vase of flowers, "
    "cabinets, paintings, and books"
)
NOVELIST_OUTFIT = (
    "tailored dark suit with a white shirt and dark trousers, polished leather shoes; "
    "a yellow leather travelling bag kept at the door"
)
LETTER_ACTION = (
    "A tight crop on the first page of the handwritten letter: the opening line, "
    "written in a shaky slanting hand, dominates the paper"
)
LETTER_SETTING = "the writing table, candle, curtained window"
BED_ACTION = "The stranger woman sits rigid in a hard chair beside the bed"
BAREFOOT_ACTION = "the girl stands in the cold hall, bare feet cramped and blue from cold"
UNREADABLE_PAPER = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
)
UNDIVIDED = "single undivided frame, no split-screen, no multi-panel collage"
EMPTY_BED = (
    "no second person lying on the bed or anywhere else in the frame; "
    "the bed is empty or out of view"
)
BAREFOOT_RULE = "barefoot, no shoes or socks"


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
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _clone_bible_state() -> ProjectState:
    return ProjectState(
        project_id="p",
        characters={
            NARRATOR: CharacterAsset(name=NARRATOR, role=NARRATOR_ROLE),
            GIRL: CharacterAsset(name=GIRL, role=GIRL_ROLE),
            WIDOW: CharacterAsset(name=WIDOW, role=WIDOW_ROLE),
        },
        visual_bible=VisualBible(
            version="bible_v3",
            style_guide="x",
            color=ColorBible(palette=[], lighting="", forbidden=[]),
            characters={
                NARRATOR: CharacterCanon(
                    canonical_name=NARRATOR,
                    face_lock="a pale adult woman about 41",
                    role=NARRATOR_ROLE,
                    gender="female",
                    narrative_function="parent",
                    aliases=list(NARRATOR_ALIASES),
                ),
                GIRL: CharacterCanon(
                    canonical_name=GIRL,
                    face_lock="a thin 13-year-old girl",
                    role=GIRL_ROLE,
                    gender="female",
                    narrative_function="parent",
                ),
                WIDOW: CharacterCanon(
                    canonical_name=WIDOW,
                    face_lock="an adult widow in mourning",
                    role=WIDOW_ROLE,
                    gender="female",
                    narrative_function="parent",
                ),
            },
        ),
    )


def _chapter_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "我十三岁。那个寒酸的会计员的寡妇和她那尚未长成的瘦小的女儿。"
            "著名小说家今年四十一岁。仆人老约翰。"
            + KIOSK_SOURCE
            + "桌上供了一个蓝色的水晶花瓶。她坐在床边的椅子上。"
            "我的赤脚冻得发青。"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role=NARRATOR_ROLE, aliases=list(NARRATOR_ALIASES)),
            CharacterAsset(name=GIRL, role=GIRL_ROLE),
            CharacterAsset(name=WIDOW, role=WIDOW_ROLE),
            CharacterAsset(name=NOVELIST, role="famous novelist"),
            CharacterAsset(name=SERVANT, role="old servant"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role=NARRATOR_ROLE,
                narrative_function="parent",
                face_lock="a pale adult woman about 41",
                hair_lock="dark hair",
                outfit_lock="a dark wool dress and flat leather shoes",
                aliases=list(NARRATOR_ALIASES),
                stage_outfits={
                    "adult@present": "a dark wool dress and flat leather shoes",
                    "teen@past": "a school dress and flat leather shoes",
                    "child@past": "a school dress and flat leather shoes",
                },
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role=GIRL_ROLE,
                narrative_function="parent",
                face_lock="a thin 13-year-old girl",
                hair_lock="dark braids",
                outfit_lock="a school dress and flat leather shoes",
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role=WIDOW_ROLE,
                narrative_function="parent",
                face_lock="an adult widow in mourning",
                outfit_lock="a dark mourning dress",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man about 41 years old",
                hair_lock="dark hair",
                outfit_lock=NOVELIST_OUTFIT,
                aliases=["作家", "小说家", "the writer"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old butler",
                narrative_function="servant",
                face_lock="elderly man in his 60s-70s",
                hair_lock="gray-white hair",
                outfit_lock="dark servant clothes",
                aliases=["John", "仆人"],
            ),
        },
    )


def test_letter_author_and_youth_clone_are_narrator_not_parent():
    assert (
        infer_narrative_function(
            name=NARRATOR,
            role=NARRATOR_ROLE,
            explicit="parent",
            aliases=NARRATOR_ALIASES,
        )
        == "letter_writer"
    )
    assert infer_narrative_function(name=GIRL, role=GIRL_ROLE, explicit="parent") == "letter_writer"
    assert infer_narrative_function(name=WIDOW, role=WIDOW_ROLE, explicit="parent") == "parent"
    assert singleton_narrator_identity(
        name=NARRATOR,
        role=NARRATOR_ROLE,
        narrative_function="parent",
        aliases=NARRATOR_ALIASES,
    )
    assert singleton_narrator_identity(
        name=GIRL, role=GIRL_ROLE, narrative_function="parent", aliases=[]
    )
    assert not singleton_narrator_identity(
        name=WIDOW, role=WIDOW_ROLE, narrative_function="parent", aliases=[]
    )


def test_visual_bible_merges_youth_narrator_clone_and_keeps_widow():
    state = _clone_bible_state()
    assert collapse_duplicate_identities(state) is True
    names = list(state.visual_bible.characters)
    assert WIDOW in names
    narrator_rows = [name for name in names if name != WIDOW]
    assert len(narrator_rows) == 1, names
    keep = state.visual_bible.characters[narrator_rows[0]]
    aliases = {narrator_rows[0], *keep.aliases}
    assert NARRATOR in aliases
    assert GIRL in aliases
    assert keep.narrative_function == "letter_writer"
    assert state.visual_bible.characters[WIDOW].narrative_function == "parent"


def test_agent_bible_merges_round43_parent_tagged_narrator_clones(tmp_path):
    state = _chapter_state(tmp_path)
    tools._sanitize_bible_looks(state)
    assert GIRL not in state.bible
    assert NARRATOR in state.bible
    assert GIRL in state.bible[NARRATOR].aliases
    assert state.bible[NARRATOR].narrative_function == "letter_writer"
    assert WIDOW in state.bible
    assert state.bible[WIDOW].narrative_function == "parent"
    assert grounding._canonical_name(GIRL, grounding._name_index(state)) == NARRATOR
    assert grounding._canonical_name(WIDOW, grounding._name_index(state)) == WIDOW


def test_resolved_cast_never_co_stages_narrator_clones(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_p4",
        action="The thin daughter and the stranger woman stand in the corridor.",
        characters=[f"{GIRL}@teen", f"{NARRATOR}@teen"],
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen", age=13),
            NARRATOR: PanelPerson(
                timeline="past", label=NARRATOR, gender="female", stage="teen", age=13
            ),
        },
        timeline="past",
        setting="the corridor",
        source="我和女同学站在走廊上。瘦小的女儿望着对面的房门。",
    )
    shot = tools.ensure_shot(state, panel)
    names = list(shot.people)
    narrator_hits = [name for name in names if name in {NARRATOR, GIRL}]
    assert len(narrator_hits) == 1, names
    assert GIRL not in names or NARRATOR not in names
    assert WIDOW not in names
    prompt = tools.panel_prompt(state, panel)
    assert "person B" not in prompt
    assert "person C" not in prompt


def test_empty_room_clears_cast_and_does_not_inject_narrator(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p3_p1",
        action=EMPTY_ROOM,
        characters=[f"{NOVELIST}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="past", label=NARRATOR, gender="female", stage="child", age=13
            )
        },
        timeline="past",
        setting="the writer's apartment",
        source="我记得他的房间里点着蜡烛，桌上供着花瓶。",
        shot="medium",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "no people" in lowered or "scenery only" in lowered
    assert NARRATOR not in prompt
    assert GIRL not in prompt
    assert "the only people in the image are" not in lowered


def test_kiosk_keeps_planned_novelist_instead_of_only_the_servant(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_a",
        action=KIOSK_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="unknown",
                stage="elder",
            )
        },
        timeline="present",
        setting="a small newspaper kiosk",
        source=KIOSK_SOURCE,
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST in shot.people, list(shot.people)
    novelist = shot.people[NOVELIST]
    assert novelist.gender == "male"
    assert novelist.stage == "adult"
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    male_identities = [
        part
        for part in prompt.split(". ")
        if part.casefold().startswith("identity:") and "gender: male" in part.casefold()
    ]
    assert male_identities
    assert "hoodie" not in lowered
    assert any(
        "stage: adult" in part.casefold()
        and ("suit" in part.casefold() or "tweed" in part.casefold())
        for part in male_identities
    )
    assert SERVANT in shot.people or "servant" in lowered


def test_extreme_close_eyes_strip_full_body_and_room_inventory(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p3_p4",
        action=EYES_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                outfit=NOVELIST_OUTFIT,
            )
        },
        setting=EYES_SETTING,
        source="他的眼睛睁得很大。",
        shot="extreme_close",
        role="detail",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert UNDIVIDED in lowered
    assert "eyes" in lowered
    assert "polished leather shoes" not in lowered
    assert "dark trousers" not in lowered
    assert "travelling bag" not in lowered
    assert "cabinets" not in lowered
    assert "paintings" not in lowered
    assert "books" not in lowered


def test_letter_closeup_neutralizes_handwriting_and_distant_background(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_d",
        action=LETTER_ACTION,
        characters=[],
        people={},
        setting=LETTER_SETTING,
        source="信的第一页",
        shot="extreme_close",
        role="detail",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert UNDIVIDED in lowered
    assert "opening line" not in lowered
    assert "shaky slanting hand" not in lowered
    assert "dense, tightly packed unreadable handwritten ink strokes" in lowered
    assert UNREADABLE_PAPER not in lowered
    assert "curtained window" not in lowered
    assert "fresh paper" not in lowered


def test_one_person_beside_bed_forbids_uncast_bed_occupant(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action=BED_ACTION,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
            )
        },
        setting="the deathbed room",
        source="她坐在床边的椅子上。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR]
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "beside the bed" in lowered
    assert EMPTY_BED in lowered


def test_barefoot_action_strips_shoes_from_outfit_prompt(tmp_path):
    state = _chapter_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_p6",
        action=BAREFOOT_ACTION,
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                outfit="a school dress and flat leather shoes",
            )
        },
        timeline="past",
        setting="the cold hall",
        source="我的赤脚冻得发青。",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    identity = next(part for part in prompt.split(". ") if part.casefold().startswith("identity:"))
    assert "flat leather shoes" not in identity.casefold()
    assert "shoes" not in identity.casefold()
    assert "socks" not in identity.casefold()
    assert BAREFOOT_RULE in lowered
    assert "bare feet" in lowered
