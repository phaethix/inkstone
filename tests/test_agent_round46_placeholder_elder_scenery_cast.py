"""Round 46 placeholder, elder-stage, scenery, and cast/action fixes.

Round 45 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
blocked panels for four deterministic bugs: reconcile stored
``untouched, no explicit source description`` as a real outfit/hair lock;
an elderly butler grounded as ``adult`` was rejected at apparent age 65;
an empty-cast scenery panel still demanded background workers and painted a
readable ``For Rent`` sign; and planned action beats lost bible characters
or drifted onto an earlier source sentence.
"""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.panel_review import PixelInspection, VisiblePerson, appearance_conflict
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
DRUNK = "酒鬼"
WIFE = "酒鬼的妻子"
MOTHER = "陌生女人的母亲"
SERVANT = "老约翰"
NOVELIST = "著名小说家"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
PLACEHOLDER = "untouched, no explicit source description"
VISIBLE_TEEN_OUTFIT = (
    "grey tailored jacket over a light collared blouse, long grey skirt, "
    "dark stockings and dark lace-up shoes"
)
ELDER_FACE = "a small old servant, white hair, weathered lined face"
P01_S2_ACTION = "the old servant stands in the hallway holding a tray"
P02_S3_ACTION = "painters and workers move around; a for-rent sign hangs at the main entrance"
P02_S3_SOURCE = (
    "招租的条子在大门上贴了几天。几天以后，油漆匠、粉刷匠、清洁工、裱糊匠就来打扫收拾屋子"
)
P02_S2_ACTION = (
    "the drunk beats his wife while the small girl watches; mother's hand pulls the girl back"
)
P02_S2_SOURCE = (
    "这家的丈夫是个酒鬼，老是揍老婆；我母亲从一开始就避免和这家人有任何来往，"
    "禁止我和这家的孩子一块儿玩"
)
P01_S3_PLANNED = (
    "his hand holds open a thick stack of manuscript pages, the top page bearing "
    "a single handwritten line; the empty envelope rests on the chair arm"
)
P01_S3_DRIFT = "he lights a cigar, then reaches over to pick up the letter"
P01_S3_SOURCE = (
    "然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。"
    "这封信大约有二三十页，是个陌生女人的笔迹，写得非常潦草，与其说是一封信，毋宁说是一份手稿。"
    "可是信封是空的。"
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
    timeline: str = "present",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    role: str = "action",
    shot_action: str = "",
    binding: ShotBinding | None = None,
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
        binding=binding,
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _bible_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=P02_S2_SOURCE + P01_S3_SOURCE + P02_S3_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="the unknown woman / small girl"),
            CharacterAsset(name=DRUNK, role="the drunk neighbor"),
            CharacterAsset(name=WIFE, role="the drunk's wife"),
            CharacterAsset(name=MOTHER, role="the unknown woman's mother"),
            CharacterAsset(name=SERVANT, role="old servant", aliases=["John", "仆人"]),
            CharacterAsset(name=NOVELIST, role="famous novelist", aliases=["r"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="the small girl",
                narrative_function="letter_writer",
                face_lock="a thin teen girl",
                hair_lock="dark hair",
                outfit_lock="a patched school pinafore",
                aliases=["the small girl", "the girl"],
            ),
            DRUNK: BibleCharacter(
                name=DRUNK,
                gender="male",
                role="the drunk husband",
                outfit_lock=PLACEHOLDER,
                hair_lock=PLACEHOLDER,
                aliases=["the drunk"],
            ),
            WIFE: BibleCharacter(
                name=WIFE,
                gender="female",
                role="his wife",
                outfit_lock="a worn dark housedress",
                aliases=["his wife", "妻子", "老婆", "the wife"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="mother",
                outfit_lock="a dark wool dress",
                aliases=["mother", "母亲", "my mother"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                narrative_function="servant",
                face_lock=ELDER_FACE,
                hair_lock="white hair",
                outfit_lock="dark servant clothes",
                aliases=["John", "仆人"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                face_lock="a dark-haired adult man about 41 years old",
                hair_lock="dark hair",
                outfit_lock="a dark wool overcoat over a white shirt",
                aliases=["r"],
            ),
        },
    )


def test_placeholder_visual_text_detects_round45_sentinels():
    detect = tools.is_placeholder_visual_text
    for text in (
        PLACEHOLDER,
        "Untouched, no explicit source description",
        "untouched",
        "no explicit source description",
        "not specified",
        "unspecified",
        "unknown",
        "none",
        "n/a",
        "same as above",
        "no explicit description in source (left empty)",
    ):
        assert detect(text) is True, text
    assert detect("grey tailored jacket over a light collared blouse") is False
    assert detect("white-gray hair") is False
    assert detect("a small old servant, white hair") is False


def test_reconcile_sanitize_drops_placeholder_bible_locks(tmp_path):
    state = _bible_state(tmp_path)
    narrator = state.bible[NARRATOR]
    narrator.stage_outfits = {"teen@past": PLACEHOLDER}
    narrator.stage_hair = {"teen@past": PLACEHOLDER}
    narrator.outfit_lock = PLACEHOLDER
    narrator.hair_lock = PLACEHOLDER
    narrator.face_lock = PLACEHOLDER
    drunk = state.bible[DRUNK]
    drunk.outfit_lock = PLACEHOLDER
    drunk.stage_outfits = {"adult@past": PLACEHOLDER}
    tools._sanitize_bible_looks(state)
    blob = " ".join(
        [
            narrator.face_lock,
            narrator.hair_lock,
            narrator.outfit_lock,
            *narrator.stage_faces.values(),
            *narrator.stage_hair.values(),
            *narrator.stage_outfits.values(),
            drunk.outfit_lock,
            *drunk.stage_outfits.values(),
        ]
    ).casefold()
    assert "untouched" not in blob
    assert "no explicit source description" not in blob
    assert narrator.stage_outfits.get("teen@past", "") == ""
    assert narrator.stage_hair.get("teen@past", "") == ""
    assert drunk.outfit_lock == ""


def test_placeholder_locks_never_enter_prompt_or_outfit_review(tmp_path):
    state = _bible_state(tmp_path)
    narrator = state.bible[NARRATOR]
    narrator.stage_outfits = {"teen@past": PLACEHOLDER}
    narrator.stage_hair = {"teen@past": PLACEHOLDER}
    narrator.hair_lock = PLACEHOLDER
    narrator.outfit_lock = PLACEHOLDER
    panel = _grounded_panel(
        state,
        panel_id="ch2_p01_b",
        action="the teen girl stands in the hallway in her school clothes",
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                hair=PLACEHOLDER,
                outfit=PLACEHOLDER,
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="我十三岁，就住在你现在住的那幢房子里",
        binding=ShotBinding(subjects=[ActionSubject(name=NARRATOR)]),
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "untouched" not in prompt
    assert "no explicit source description" not in prompt
    assert "hair: untouched" not in prompt
    assert "outfit: untouched" not in prompt
    issues = tools._look_lock_issues(
        state,
        panel.shot_decision,
        [
            VisiblePerson(
                name=NARRATOR,
                apparent_stage="teen",
                outfit=VISIBLE_TEEN_OUTFIT,
            )
        ],
        spec=panel,
    )
    assert not any("visible outfit contradicts the stated outfit" in issue for issue in issues)

    hoodie = tools._look_lock_issues(
        state,
        panel.shot_decision,
        [
            VisiblePerson(
                name=NARRATOR,
                apparent_stage="teen",
                outfit="a modern hoodie, sneakers, and jeans",
            )
        ],
        spec=panel,
    )
    assert any("visible outfit contradicts the era wardrobe" in issue for issue in hoodie)


def test_elderly_adult_stage_does_not_conflict_with_age_65():
    person = PanelPerson(
        timeline="past",
        label=SERVANT,
        gender="male",
        stage="adult",
        face=ELDER_FACE,
        hair="white hair",
    )
    adult_65 = VisiblePerson(name=SERVANT, apparent_stage="adult", apparent_age=65)
    elder_65 = VisiblePerson(name=SERVANT, apparent_stage="elder", apparent_age="65")
    elderly_70 = VisiblePerson(name=SERVANT, apparent_stage="elderly", apparent_age=70)
    assert appearance_conflict(person, adult_65) == ""
    assert appearance_conflict(person, elder_65) == ""
    assert appearance_conflict(person, elderly_70) == ""
    child = VisiblePerson(name=SERVANT, apparent_stage="child", apparent_age=9)
    assert appearance_conflict(person, child) == "stage"


def test_elderly_prompt_does_not_emit_contradictory_adult_stage(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p01_s2",
        action=P01_S2_ACTION,
        characters=[f"{SERVANT}@adult"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="adult",
                face=ELDER_FACE,
                hair="white hair",
                outfit="dark servant clothes",
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="这个小个子的男仆，神态严肃，头发灰白",
        binding=ShotBinding(subjects=[ActionSubject(name=SERVANT)]),
    )
    prompt = tools.panel_prompt(state, panel)
    identity = prompt.split("identity:", 1)[-1].split("the apartment hallway", 1)[0]
    lowered = identity.casefold()
    assert "elderly" in lowered or "60s-70s" in lowered
    assert "stage: adult" in lowered
    assert "stage: elder" not in lowered
    shot = tools.ensure_shot(state, panel)
    issues = []
    visible = VisiblePerson(name=SERVANT, apparent_stage="adult", apparent_age=65)
    conflict = appearance_conflict(shot.people[SERVANT], visible)
    if conflict:
        issues.append(f"{SERVANT}: visible {conflict} contradicts the shot")
    look = tools._look_lock_issues(state, shot, [visible], spec=panel)
    joined = " ".join([*issues, *look]).casefold()
    assert "visible stage contradicts the shot" not in joined
    assert "stage_conflict" not in joined


def test_empty_cast_scenery_scrubs_workers_and_rewrites_sign(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p02_s3",
        action=P02_S3_ACTION,
        characters=[],
        people={},
        timeline="past",
        setting="the apartment building entrance",
        source=P02_S3_SOURCE,
        shot="wide",
        role="establishing",
        binding=ShotBinding(subjects=[]),
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "no people" in lowered or "scenery only" in lowered
    assert "painters and workers move around" not in lowered
    assert "for-rent" not in lowered
    assert "for rent" not in lowered
    assert "blank" in lowered or "unmarked" in lowered
    assert "wooden sign" in lowered or "unmarked" in lowered
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=False,
        people_match=True,
        observations_match=False,
        defects=["painters and workers missing", "Readable text 'For Rent'"],
        readable_text=["For Rent"],
    )
    issues = tools._scenery_review_issues(
        shot,
        [],
        prompt,
        inspection,
        ["painters and workers missing", "Readable text 'For Rent'"],
    )
    joined = " ".join(issues).casefold()
    assert "painters and workers missing" not in joined
    assert "workers missing" not in joined


def test_action_named_bible_cast_includes_wife_and_mother(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p02_s2",
        action=P02_S2_ACTION,
        characters=[f"{NARRATOR}@teen", f"{DRUNK}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
            ),
            DRUNK: PanelPerson(
                timeline="past",
                label=DRUNK,
                gender="male",
                stage="adult",
            ),
        },
        timeline="past",
        setting="the neighboring apartment",
        source=P02_S2_SOURCE,
        binding=ShotBinding(subjects=[ActionSubject(name=NARRATOR), ActionSubject(name=DRUNK)]),
    )
    shot = tools.ensure_shot(state, panel)
    names = set(shot.people)
    assert NARRATOR in names
    assert DRUNK in names
    assert WIFE in names
    assert MOTHER in names
    assert names == set(panel.resolved_cast or {})
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "person d" in prompt
    assert "the only people in the image are: person a, person b, person c, person d" in prompt


def test_grounded_action_stays_on_planned_manuscript_beat(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p01_s3",
        action=P01_S3_PLANNED,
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
        setting="the novelist's sitting room",
        source=P01_S3_SOURCE,
        shot_action=P01_S3_DRIFT,
        binding=ShotBinding(subjects=[ActionSubject(name=NOVELIST)]),
    )
    shot = tools.ensure_shot(state, panel)
    drawn = (shot.action or "").casefold()
    assert "manuscript" in drawn or "pages" in drawn
    assert "lights a cigar" not in drawn
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "manuscript" in prompt or "pages" in prompt
    assert "lights a cigar" not in prompt
    locate = grounding._LOCATE.casefold()
    assert "planned action" in locate
    assert "different" in locate or "do not substitute" in locate
    restored = grounding.faithful_visual_action(P01_S3_DRIFT, P01_S3_PLANNED, P01_S3_SOURCE)
    assert "manuscript" in restored.casefold() or "pages" in restored.casefold()
    assert "lights a cigar" not in restored.casefold()
