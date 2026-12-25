"""Round 38 stage, cast-dedup, co-present retain, hands-only review, and panel IDs.

Round 37 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
drew Chapter 1 with an intact visual bible, then failed on five surgical bugs:
a stale ``@child`` plan tag outranked a correctly resolved adult or teen stage;
alias spellings exploded three people into six cast slots and bled age 13 onto
``Writer R``; a co-present planned mother or ``R`` vanished from
``resolved_cast``; hands-only letter review demanded a jacket, kept a
self-accepting defect, mangled prompt words, and leaked a remembered garment;
Chapter 2 reused ``p1``..``p4`` on two pages and a pause summary claimed page 1
was fully drawn and accepted while ``p1-2`` was not KEEP.
"""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.chapters import chapter_slice
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    LetteringBox,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NARRATOR = "陌生女人（叙述者）"
WIDOW = "作家的妻子 / 母亲（寡妇）"
NOVELIST = "著名作家 R"
SERVANT = "老约翰（仆人）"
GIRL = "女孩"
WRITER_R = "Writer R"
OLD_JOHN = "old John"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH1 = chapter_slice(BOOK, 0).text
CH2 = chapter_slice(BOOK, 1).text
GRIEVING_MOTHER = "The grieving mother sits beside her dead son's bed."
GRIEVING_CANDLE = "Close-up of the grieving woman with a candle."
THIRTEEN_AND_MOTHER = "the thirteen-year-old stands with her mother in mourning black beside her"
STAIRS_CAST = "The writer stands on the stairs with old John and the girl."
PEEPHOLE = "The girl looks through the peephole."
HE_CLIMBS = "The girl looks toward the stairs as he climbs."
HANDS_LETTER = (
    "hands only, no face, hair, or outfit portrait; visible handwriting on the "
    "opening line of the letter, no address on it and no signature on the pages. "
    "The handwriting is slanted and unfamiliar"
)
MEMORY_SMOCK = "old school smock with a square patch on the left side mentioned in memory"
TEEN_GATE = "The teen girl stands at the gate."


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
        complete=True,
        timeline=timeline,
        action=action,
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
        pages=[ComicPagePlan(page_id="page1", timeline=timeline, panels=[panel])],
    )
    return panel


def _narrator_bible(*, adult_present: bool = True) -> BibleCharacter:
    faces = {
        "teen@past": "a pale teen girl",
        "child@past": "a small girl",
    }
    if adult_present:
        faces["adult@present"] = "about 30, mourning black"
    return BibleCharacter(
        name=NARRATOR,
        gender="female",
        role="letter writer",
        narrative_function="letter_writer",
        face_lock="about 30, mourning black" if adult_present else "a pale teen girl",
        aliases=["narrator", "陌生女人"],
        stage_faces=faces,
        outfit_lock="mourning black dress",
    )


def test_adult_role_outranks_stale_child_plan_tag():
    state = AgentState(
        out_dir="/tmp/round38-adult-stage",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=NARRATOR, role="letter writer")],
        bible={NARRATOR: _narrator_bible()},
    )
    for action, source in (
        (GRIEVING_MOTHER, "我的儿子昨天死了"),
        (GRIEVING_CANDLE, "我坐在那里，守着蜡烛"),
        (
            "The woman writes the letter at the table, about thirty, in mourning black.",
            "我已经三十岁了",
        ),
    ):
        panel = _grounded_panel(
            state,
            panel_id="p2-1",
            action=action,
            characters=[f"{NARRATOR}@child"],
            people={
                NARRATOR: PanelPerson(
                    timeline="past",
                    label=NARRATOR,
                    gender="female",
                    stage="adult",
                    face="about 30, mourning black",
                    outfit="mourning black dress",
                )
            },
            source=source,
        )
        person = panel.shot_decision.people[NARRATOR]
        expected = tools._expected_panel_stage(state, panel, NARRATOR, person)
        assert expected == "adult", action
        adult_view = VisiblePerson(name=NARRATOR, apparent_stage="adult", apparent_age=30)
        assert tools._inventory_confirms_stages(panel.shot_decision, [adult_view], state, panel)


def test_planned_teen_still_outranks_wrongly_resolved_adult_on_youth_action():
    writer = "林小雨"
    spec = PagePanelSpec(
        panel_id="p-teen",
        action=TEEN_GATE,
        shot="medium",
        timeline="past",
        characters=[f"{writer}@teen"],
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        people={
            writer: PanelPerson(
                timeline="present",
                label=writer,
                stage="adult",
                age=50,
                gender="female",
            )
        },
    )
    state = AgentState(
        out_dir="/tmp/round38-teen-hold",
        source_text="林小雨站在门口。",
        bible={
            writer: BibleCharacter(
                name=writer,
                gender="female",
                face_lock="adult woman",
                stage_faces={"teen@past": "teen girl"},
            )
        },
    )
    assert (
        tools._expected_panel_stage(state, spec, writer, spec.shot_decision.people[writer])
        == "teen"
    )


def test_child_and_teen_are_compatible_for_thirteen_year_old_girl():
    state = AgentState(
        out_dir="/tmp/round38-tween",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=GIRL, role="child narrator")],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="child narrator",
                narrative_function="child",
                face_lock="13–15 features, round cheeks, no age lines",
                stage_faces={"child@past": "child", "teen@past": "teen"},
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p1",
        action=PEEPHOLE,
        characters=[f"{GIRL}@child"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
            )
        },
        source="我把眼睛凑到门上的窥视孔。",
    )
    shot = tools.ensure_shot(state, panel)
    person = shot.people[GIRL]
    expected = tools._expected_panel_stage(state, panel, GIRL, person)
    assert expected == "teen"
    teen_view = VisiblePerson(name=GIRL, apparent_stage="teen", apparent_age=13)
    teen_no_age = VisiblePerson(name=GIRL, apparent_stage="teen")
    assert tools._inventory_confirms_stages(shot, [teen_view], state, panel)
    assert tools._inventory_confirms_stages(shot, [teen_no_age], state, panel)
    assert tools._planned_stage_conflict(expected, teen_view) is False


def test_resolved_cast_dedupes_bilingual_and_role_aliases_before_person_tags():
    state = AgentState(
        out_dir="/tmp/round38-dedup",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=SERVANT, role="servant"),
            CharacterAsset(name=NARRATOR, role="letter writer"),
        ],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="adult man",
                aliases=["作家", "R."],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="servant",
                narrative_function="servant",
                face_lock="old butler",
                aliases=["仆人"],
            ),
            NARRATOR: _narrator_bible(),
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p2-4",
        action=STAIRS_CAST,
        characters=[f"{WRITER_R}@adult", f"{OLD_JOHN}@elder", f"{NARRATOR}@teen"],
        people={
            WRITER_R: PanelPerson(
                timeline="past", label=WRITER_R, gender="male", stage="teen", age=13
            ),
            NARRATOR: PanelPerson(
                timeline="past", label=NARRATOR, gender="female", stage="teen", age=13
            ),
            OLD_JOHN: PanelPerson(timeline="past", label=OLD_JOHN, gender="male", stage="elder"),
            NOVELIST: PanelPerson(timeline="past", label=NOVELIST, gender="male", stage="adult"),
            SERVANT: PanelPerson(timeline="past", label=SERVANT, gender="male", stage="elder"),
            "butler": PanelPerson(timeline="past", label="butler", gender="male", stage="elder"),
        },
        source="最后，到第三天，我才看见你。",
        setting="the apartment stairs",
    )
    shot = tools.ensure_shot(state, panel)
    names = list(shot.people)
    assert len(names) == 3, names
    assert set(names) == {NOVELIST, SERVANT, NARRATOR}
    assert list(panel.resolved_cast or {}) == names or set(panel.resolved_cast or {}) == set(names)
    writer = shot.people[NOVELIST]
    assert writer.stage == "adult"
    assert writer.age != 13
    assert writer.stage != "teen"
    prompt = tools.panel_prompt(state, panel)
    assert "person D" not in prompt
    assert "person E" not in prompt
    assert "person F" not in prompt
    assert "the only people in the image are: person A, person B, person C" in prompt


def test_copresent_planned_mother_and_novelist_stay_in_resolved_cast():
    mother_state = AgentState(
        out_dir="/tmp/round38-mother",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=WIDOW, role="寡妇"),
        ],
        bible={
            NARRATOR: _narrator_bible(),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="寡妇",
                narrative_function="parent",
                aliases=[],
                outfit_lock="mourning black",
            ),
        },
    )
    panel = _grounded_panel(
        mother_state,
        panel_id="p2-3",
        action=THIRTEEN_AND_MOTHER,
        characters=[f"{NARRATOR}@child", f"{WIDOW}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        source="那个寒酸的会计员的寡妇（她总是穿着孝服）和她那尚未长成的瘦小的女儿",
    )
    shot = tools.ensure_shot(mother_state, panel)
    names = set(shot.people)
    assert NARRATOR in names
    assert WIDOW in names
    assert "mother" not in names
    assert len(shot.people) == 2, list(shot.people)
    narrator = shot.people[NARRATOR]
    assert narrator.stage in {"child", "teen"}
    prompt = tools.panel_prompt(mother_state, panel)
    assert "person B" in prompt
    assert "the only people in the image are: person A." not in prompt

    ch2_state = AgentState(
        out_dir="/tmp/round38-r",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=GIRL, role="child"),
            CharacterAsset(name="R", role="novelist"),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="child",
                narrative_function="child",
            ),
            "R": BibleCharacter(
                name="R",
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                aliases=["novelist"],
            ),
        },
    )
    for panel_id, action in (
        ("p1-3", HE_CLIMBS),
        ("p1-4", "She watches from the doorway as he climbs the stairs."),
    ):
        panel = _grounded_panel(
            ch2_state,
            panel_id=panel_id,
            action=action,
            characters=[f"{GIRL}@teen", "R@adult"],
            people={
                GIRL: PanelPerson(
                    timeline="past", label=GIRL, gender="female", stage="teen", age=13
                )
            },
            source="最后，到第三天，我才看见你。",
        )
        shot = tools.ensure_shot(ch2_state, panel)
        assert GIRL in shot.people, action
        assert "R" in shot.people, (action, list(shot.people))
        prompt = tools.panel_prompt(ch2_state, panel)
        assert "person B" in prompt


def test_hands_only_letter_review_prompt_cleanup_and_memory_outfit():
    state = AgentState(
        out_dir="/tmp/round38-hands",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=NOVELIST, role="novelist")],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                outfit_lock="tweed jacket",
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p1-2",
        action=HANDS_LETTER,
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                outfit="tweed jacket",
            )
        },
        timeline="present",
        setting="the study desk",
        source="无论信封还是信纸都没写上寄信人的地址，甚至连个签名也没有。",
        shot="extreme_close",
    )
    prompt = tools.panel_prompt(state, panel)
    assert "hands only, no face, hair, or outfit portrait" in prompt
    assert "blank" in prompt.casefold() and "paper" in prompt.casefold()
    assert "zero handwriting" in prompt.casefold() or "no handwriting" in prompt.casefold()
    assert "The is slanted" not in prompt
    assert "on the of the letter" not in prompt
    assert "no address it" not in prompt
    assert "no signature the pages" not in prompt
    assert "no address on it" in prompt
    assert "no signature on the pages" in prompt
    cleaned = tools._blank_paper_review_text(HANDS_LETTER)
    assert "The is slanted" not in cleaned
    assert "on the of the letter" not in cleaned
    assert "no address it" not in cleaned
    assert "no signature the pages" not in cleaned
    assert "no address on it" in cleaned
    assert "no signature on the pages" in cleaned

    assert tools._hands_only_review_noise("missing tweed jacket sleeve")
    assert tools._hands_only_review_noise("the tweed jacket sleeve is not visible")
    shot = tools.ensure_shot(state, panel)
    issues = inventory_issues(
        shot,
        [
            VisiblePerson(
                name=NOVELIST, apparent_stage="adult", action="hands holding a thick letter"
            )
        ],
        HANDS_LETTER,
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=["the flap outline is slightly ambiguous, which matches the thick envelope"],
            readable_text=[],
        ),
        state=state,
    )
    assert issues == []

    girl_state = AgentState(
        out_dir="/tmp/round38-memory",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=GIRL, role="child narrator")],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="child narrator",
                narrative_function="child",
                outfit_lock=MEMORY_SMOCK,
            )
        },
    )
    girl_panel = _grounded_panel(
        girl_state,
        panel_id="p1-1",
        action=PEEPHOLE,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit=MEMORY_SMOCK,
            )
        },
        source="我把眼睛凑到门上的窥视孔。",
    )
    girl_prompt = tools.panel_prompt(girl_state, girl_panel)
    assert "mentioned in memory" not in girl_prompt.casefold()
    assert "recalled in memory" not in girl_prompt.casefold()


def test_duplicate_panel_ids_are_page_qualified_and_pause_summary_stays_honest():
    pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[
            ComicPagePlan(
                page_id="page1",
                panels=[
                    PagePanelSpec(panel_id="p1", action="a", characters=[GIRL]),
                    PagePanelSpec(panel_id="p2", action="b", characters=[GIRL]),
                    PagePanelSpec(panel_id="p3", action="c", characters=[GIRL]),
                    PagePanelSpec(panel_id="p4", action="d", characters=[GIRL]),
                ],
                lettering_boxes=[LetteringBox(kind="caption", panel_id="p1")],
            ),
            ComicPagePlan(
                page_id="page2",
                panels=[
                    PagePanelSpec(panel_id="p1", action="e", characters=[GIRL]),
                    PagePanelSpec(panel_id="p2", action="f", characters=[GIRL]),
                    PagePanelSpec(panel_id="p3", action="g", characters=[GIRL]),
                    PagePanelSpec(panel_id="p4", action="h", characters=[GIRL]),
                ],
                lettering_boxes=[LetteringBox(kind="caption", panel_id="p3")],
            ),
        ],
    )
    tools._uniquify_panel_ids(pages)
    ids = [spec.panel_id for page in pages.pages for spec in page.panels]
    assert len(ids) == len(set(ids)), ids
    assert ids[0] != "p1" or ids[4] != "p1"
    assert pages.pages[0].lettering_boxes[0].panel_id == pages.pages[0].panels[0].panel_id
    assert pages.pages[1].lettering_boxes[0].panel_id == pages.pages[1].panels[2].panel_id
    status_state = AgentState(
        out_dir="/tmp/round38-ids",
        source_text=CH2,
        pages=pages,
    )
    status = tools._plan_status(
        status_state, [spec for page in pages.pages for spec in page.panels]
    )
    planned = status.split("planned panels: ", 1)[1].split(";", 1)[0]
    listed = [item.strip() for item in planned.split(",")]
    assert len(listed) == len(set(listed)), status

    pause_state = AgentState(
        out_dir="/tmp/round38-pause",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        pages=ComicPagePlanSet(
            unit_id="letter",
            pages=[
                ComicPagePlan(
                    page_id="page1",
                    panels=[
                        PagePanelSpec(panel_id="p1-1", action="a", characters=[NARRATOR]),
                        PagePanelSpec(panel_id="p1-2", action="b", characters=[NARRATOR]),
                    ],
                )
            ],
        ),
        panels=[
            PanelArt(panel_id="p1-1", page_id="page1", path="a.png", consistent=True),
            PanelArt(
                panel_id="p1-2",
                page_id="page1",
                path="b.png",
                consistent=False,
                redraw_requested=True,
            ),
        ],
    )
    question = "Page 1 was fully drawn and accepted. Please confirm we can continue."
    audit = tools._ask_user_audit(pause_state, question)
    assert audit is not None
    result = tools._ask_user(pause_state, tools.Decision(action="ask_user", question=question))
    assert pause_state.status != "awaiting_user"
    assert "fully drawn and accepted" not in (pause_state.pending_question or "")
    assert "refused" in result.casefold() or "not" in result.casefold()
