"""Round 39 watermark, youth-face, classmate, review, alias, and gender fixes.

Round 38 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
drew Chapter 1 to 6/8 KEEP and Chapter 2 to 4/8 KEEP, then left six surgical
bugs: a pirated-text watermark plus reflective ``source_ids`` exhausted gap
repair and left ``p2s4`` undrawn; an adult grief ``face_lock`` leaked onto the
13-year-old and a distant mover was rejected as offscreen cast; ``P1-P1``
dropped the co-present classmate and appended blank-paper boilerplate to a
door scene; review compared a grounded child against the adult present-day
narrator bio; over-the-shoulder person letters mixed the girl with her mother
and ``叙述者`` / ``陌生女人`` occupied two cast slots; ``因斯布鲁克的商人``
was saved as ``gender: female``.
"""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.chapters import chapter_slice
from core.agent.gates import bible_row
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    atmosphere_defect,
    inventory_issues,
    stage_claim_defect,
)
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import infer_gender
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NARRATOR = "陌生女人"
NARRATOR_GLOSS = "陌生女人（叙述者）"
CLASSMATE = "叙述者的女同学"
MOTHER = "叙述者的母亲"
MERCHANT = "因斯布鲁克的商人"
WRITER = "作家"
GIRL = "女孩"
NARRATOR_ALIAS = "叙述者"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH1 = chapter_slice(BOOK, 0).text
CH2 = chapter_slice(BOOK, 1).text
WATERMARK = "ＷＷw.xiＡosＨuotxt.ＣＯＭ"
ADULT_GRIEF_FACE = (
    "A woman to in a Vienna apartment, pale, haggard from grief and fever, "
    "expression anguished, manhua panel"
)
YOUTH_FACE = "13–15 features, round cheeks, no age lines"
P2S3_ACTION = (
    "A moving van is parked; small items are being carried up the stairs. "
    "The thirteen-year-old girl watches from the courtyard."
)
P2S4_DISAGREEMENT = (
    "people[0].blocking[0] at 86: life marks this sentence as a different timeline; "
    "陌生女人: missing life entries for [86]; blocking is not a visible action; "
    "作家: missing life entries for [86, 87]"
)
SCHOOLGIRL_DOOR = (
    "Two schoolgirls in dark early-1900s uniforms stand chatting at the open front door"
)
NAMED_SCHOOLGIRLS = "Two schoolgirls stand chatting; 陌生女人 is at the open front door"
ADULT_BIO_DEFECT = (
    "陌生女人: 设定为成年陌生女性，画面却画成一名学龄期女孩（低个头、儿童脸型和身形）"
)
OTS_ACTION = "Over the girl's hunched near-foreground shoulder, her mother kneels on a field cot."
BLANK_PAPER = "completely blank, unmarked paper"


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
    complete: bool = True,
    disagreement: str = "",
    source_ids: list[int] | None = None,
    blank_paper: bool = False,
    person_evidence: dict[str, dict[str, str]] | None = None,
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
        source_ids=source_ids or [1],
        disagreement=disagreement,
        blank_paper=blank_paper,
        person_evidence=person_evidence or {},
    )
    panel.shot_decision = decision
    if people:
        panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="page1", timeline=timeline, panels=[panel])],
    )
    return panel


def _inspection(**overrides) -> PixelInspection:
    payload = dict(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    payload.update(overrides)
    return PixelInspection(**payload)


def test_watermark_lines_are_not_grounding_sentences():
    sentences = grounding._sentences(CH1)
    texts = [CH1[start:end] for start, end in sentences.values()]
    assert WATERMARK not in CH1 or all(WATERMARK not in text for text in texts)
    assert all("xiaoshuotxt" not in text.casefold() for text in texts)
    assert all("www." not in text.casefold() or "ＣＯＭ" not in text for text in texts)


def test_reflective_watermark_gap_recovers_planned_cast():
    state = AgentState(
        out_dir="/tmp/round39-gap",
        source_text=CH1,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=WRITER, role="novelist"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
            ),
            WRITER: BibleCharacter(
                name=WRITER,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
            ),
        },
    )
    action = "The girl watches the writer climb the stairs."
    panel = _grounded_panel(
        state,
        panel_id="p2s4",
        action=action,
        characters=[f"{NARRATOR}@child", f"{WRITER}@adult"],
        people={},
        setting="the stairs",
        source="最后，到第三天，我才看见你。",
        complete=False,
        disagreement=P2S4_DISAGREEMENT,
        source_ids=[86, 87],
    )
    assert grounding.repair_incomplete_bound_shot(state, panel)
    shot = panel.shot_decision
    assert shot is not None and shot.complete
    assert panel.resolved_cast
    assert NARRATOR in shot.people
    assert WRITER in shot.people
    drawn = tools.ensure_shot(state, panel)
    assert drawn.people
    assert panel.resolved_cast


def test_young_stage_never_inherits_adult_grief_face():
    state = AgentState(
        out_dir="/tmp/round39-youth-face",
        source_text="我十三岁",
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=NARRATOR, role="letter writer")],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=ADULT_GRIEF_FACE,
                stage_faces={"adult@present": ADULT_GRIEF_FACE},
                outfit_lock="school uniform",
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p2s3",
        action=P2S3_ACTION,
        characters=[f"{NARRATOR}@child"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                face=ADULT_GRIEF_FACE,
            )
        },
        setting="the courtyard",
        source="有一天下午，我放学回家，看见搬运车停在楼前",
        shot="wide",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "haggard from grief" not in lowered
    assert "a woman to in a vienna apartment" not in lowered
    assert "anguished" not in lowered
    assert "manhua panel" not in lowered
    face = (panel.shot_decision.people[NARRATOR].face or "").casefold()
    assert "haggard from grief" not in face
    assert "a woman to" not in face


def test_wide_moving_van_allows_distant_anonymous_mover():
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=f"wide shot; {P2S3_ACTION}",
        setting="the courtyard",
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
    )
    mover = VisiblePerson(
        name="offscreen woman",
        apparent_stage="adult",
        action="tiny distant mover at the back of the van",
        outfit="gray dress",
    )
    issues = inventory_issues(
        shot,
        [
            VisiblePerson(name=NARRATOR, apparent_stage="teen", apparent_age=13),
            mover,
        ],
        shot.action,
        _inspection(
            people_match=False,
            cast_supported=False,
            defects=[
                "Cast includes an offscreen woman in gray dress at the back of "
                "the van who is not part of the shot's people"
            ],
        ),
    )
    assert issues == []
    assert (
        atmosphere_defect(
            "Cast includes an offscreen woman in gray dress at the back of the van "
            "who is not part of the shot's people"
        )
        or not issues
    )


def test_planned_classmate_stays_when_two_schoolgirls_are_staged():
    state = AgentState(
        out_dir="/tmp/round39-classmate",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=CLASSMATE, role="classmate"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                aliases=[NARRATOR_ALIAS, GIRL],
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="classmate",
                narrative_function="child",
            ),
        },
    )
    for action in (SCHOOLGIRL_DOOR, NAMED_SCHOOLGIRLS):
        panel = _grounded_panel(
            state,
            panel_id="P1-P1",
            action=action,
            characters=[f"{NARRATOR}@child", f"{CLASSMATE}@teen"],
            people={
                NARRATOR: PanelPerson(
                    timeline="past",
                    label=NARRATOR,
                    gender="female",
                    stage="child",
                    age=13,
                )
            },
            setting="the apartment front door",
            source="那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。",
            person_evidence={
                NARRATOR: {"seen": "1"},
                CLASSMATE: {"seen": "1"},
            },
        )
        shot = tools.ensure_shot(state, panel)
        assert CLASSMATE in shot.people, action
        assert NARRATOR in shot.people, action
        assert panel.resolved_cast is not None
        assert CLASSMATE in panel.resolved_cast, action
        prompt = tools.panel_prompt(state, panel)
        assert "person B" in prompt, action


def test_door_scene_without_paper_never_appends_blank_paper_rule():
    state = AgentState(
        out_dir="/tmp/round39-blank",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=CLASSMATE, role="classmate"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="classmate",
                narrative_function="child",
            ),
        },
    )
    people = {
        NARRATOR: PanelPerson(
            timeline="past",
            label=NARRATOR,
            gender="female",
            stage="child",
            age=13,
        ),
        CLASSMATE: PanelPerson(
            timeline="past",
            label=CLASSMATE,
            gender="female",
            stage="teen",
            age=13,
        ),
    }
    for setting in ("the apartment front door", "the letter writer's front door"):
        panel = _grounded_panel(
            state,
            panel_id="P1-P1",
            action=SCHOOLGIRL_DOOR,
            characters=[f"{NARRATOR}@child", f"{CLASSMATE}@teen"],
            people=people,
            setting=setting,
            source=CH2[:200],
            blank_paper=True,
        )
        prompt = tools.panel_prompt(state, panel)
        assert BLANK_PAPER not in prompt, setting
        assert tools._blank_paper_mode(panel) is False, setting
        assert tools._shot_has_paper_prop(panel) is False, setting


def test_child_review_uses_youth_identity_not_adult_narrator_bio():
    state = AgentState(
        out_dir="/tmp/round39-review",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=NARRATOR, role="成年陌生女性，信件叙述者")],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="成年陌生女性，信件叙述者",
                narrative_function="letter_writer",
                face_lock="about 30, adult woman",
                identity_line="identity: 陌生女人 (female, 成年陌生女性)",
                stage_faces={"adult@present": "about 30, adult woman"},
            )
        },
    )
    action = "The writer smiles down at the young girl."
    panel = _grounded_panel(
        state,
        panel_id="P1-P4",
        action=action,
        characters=[f"{NARRATOR}@child"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="child",
                age=13,
            )
        },
        setting="the doorway",
        source="你冲着我一笑",
    )
    shot = tools.ensure_shot(state, panel)
    row = bible_row(state, NARRATOR)
    reviewed = tools._appearance(
        tools._review_person(state, NARRATOR, shot.people[NARRATOR], shot),
        reviewing=True,
        name=NARRATOR,
        role=row.role if row else "",
    )
    blob = f"{reviewed} {row.role if row else ''} {row.identity_line if row else ''}"
    assert "stage: child" in reviewed or "stage: teen" in reviewed
    assert "adult woman" not in reviewed.casefold()
    assert "about 30" not in reviewed
    assert "成年陌生女性" not in tools._review_appearance_line(
        state, NARRATOR, shot.people[NARRATOR], shot
    )
    assert "成年" not in reviewed
    prompt = tools.panel_prompt(state, panel)
    assert "adult woman" not in prompt.casefold()
    assert stage_claim_defect(ADULT_BIO_DEFECT)
    assert blob  # role may still exist on the bible row; review must not present it


def test_narrator_aliases_collapse_and_ots_maps_girl_not_mother():
    state = AgentState(
        out_dir="/tmp/round39-ots",
        source_text=CH2,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=MOTHER, role="mother"),
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=MERCHANT, role="merchant"),
        ],
        bible={
            MOTHER: BibleCharacter(
                name=MOTHER, gender="female", role="mother", narrative_function="parent"
            ),
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
            ),
            MERCHANT: BibleCharacter(name=MERCHANT, gender="male", role="merchant"),
        },
    )
    index = grounding._name_index(state)
    for alias in (NARRATOR_ALIAS, NARRATOR, NARRATOR_GLOSS, GIRL):
        mapped = grounding._canonical_name(alias, index)
        assert mapped == NARRATOR, alias

    dup = _grounded_panel(
        state,
        panel_id="P2-P4",
        action="The girl waits in the hallway.",
        characters=[f"{NARRATOR}@child"],
        people={
            NARRATOR_ALIAS: PanelPerson(
                timeline="past",
                label=NARRATOR_ALIAS,
                gender="female",
                stage="teen",
                age=15,
            ),
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="child",
                age=13,
            ),
        },
        setting="hallway",
    )
    shot = tools.ensure_shot(state, dup)
    names = set(shot.people) | set(dup.resolved_cast or {})
    assert NARRATOR_ALIAS not in names or NARRATOR not in names
    assert len(shot.people) == 1
    prompt = tools.panel_prompt(state, dup)
    assert "person B" not in prompt

    ots = _grounded_panel(
        state,
        panel_id="P2-P1",
        action=OTS_ACTION,
        characters=[f"{MOTHER}@adult", f"{NARRATOR}@child", f"{MERCHANT}@adult"],
        people={
            MOTHER: PanelPerson(timeline="past", label=MOTHER, gender="female", stage="adult"),
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="child",
                age=13,
            ),
            MERCHANT: PanelPerson(timeline="past", label=MERCHANT, gender="male", stage="adult"),
        },
        setting="the sickroom",
        shot="over_shoulder",
    )
    drawn = tools.panel_prompt(state, ots)
    neutralized = tools._neutralize_possessive_refs(OTS_ACTION, state, ots.shot_decision)
    girl_tag = None
    for name in ots.shot_decision.people:
        if name == NARRATOR:
            girl_tag = tools._person_tag_for_label(name, state, ots.shot_decision)
    assert girl_tag
    assert f"{girl_tag}'s" in neutralized
    mother_tag = tools._person_tag_for_label(MOTHER, state, ots.shot_decision)
    assert f"Over {mother_tag}'s hunched" not in neutralized
    assert f"Over {mother_tag}'s hunched" not in drawn
    assert "the girl's" not in drawn.casefold()


def test_merchant_fiance_aliases_are_never_female():
    assert infer_gender(name=MERCHANT, role="Mother's fiancé") == "male"
    assert infer_gender(name=MERCHANT, role="母亲的未婚夫") == "male"
    assert infer_gender(name=MERCHANT, role="母亲的未婚夫", aliases=["斐迪南"]) == "male"
    assert infer_gender(name="斐迪南", role="businessman") == "male"
    assert infer_gender(name="Ferdinand", role="gentleman") == "male"
    assert infer_gender(name=MERCHANT, role="Mother's fiancé", face_lock="adult woman") == "male"
    assert infer_gender(name="约翰", role="") == "unknown"

    state = AgentState(
        out_dir="/tmp/round39-gender",
        source_text="有个上了年纪的男人，一位因斯布鲁克地方的商人和我母亲沾点远亲",
        era=ERA,
        characters=[
            CharacterAsset(
                name=MERCHANT,
                role="Mother's fiancé",
                l1_prompt="adult woman, pale",
                aliases=["斐迪南", "Ferdinand"],
            )
        ],
    )
    tools._derive_bible_rows(state)
    row = state.bible[MERCHANT]
    assert row.gender == "male"
    state.bible[MERCHANT].gender = "female"
    tools._derive_bible_rows(state, aliases={MERCHANT: ["斐迪南", "Ferdinand"]})
    assert state.bible[MERCHANT].gender == "male"
