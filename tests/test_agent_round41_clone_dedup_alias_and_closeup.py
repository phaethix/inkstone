"""Round 41 clone dedup, alias pollution, close-up, stage, and outfit fixes.

Round 40 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
drew all 8/8 panels in both chapters, then left seven blocked panels. Six of
those came from one structural bug: the narrator and the singular grieving
mother were emitted as duplicate people in ``visual_bible`` and
``resolved_cast``. The remaining failures were alias pollution, a medium-shot
prefix overriding an extreme close-up, a dropped vase plus a past ``@teen``
stage rewritten to adult, and a pedantic outfit-mismatch rejection.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.gates import alias_is_blocked, prune_blocked_aliases
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import collapse_duplicate_identities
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
GIRL = "瘦小的女儿"
TEEN = "十三岁的我"
CLASSMATE = "叙述者的女同学"
MOTHER = "母亲"
WIDOW_MOTHER = "寡妇母亲"
SON = "陌生女人的儿子"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
P1A_ACTION = (
    "Two schoolgirls stand in the corridor; the thin daughter looks toward the opposite door."
)
P1C_ACTION = "The thin daughter and her classmate wait by the stair rail."
P2B_ACTION = "The thin daughter's hand, still cold and trembling, rests near the blue crystal vase."
P2B_REWRITTEN = "person A's hand, still cold and trembling, rests near it"
P2B_SOURCE = "桌上供了一个蓝色的水晶花瓶"
P2C_STATED = "school uniform, patched old pinafore skirt"
P2C_OBSERVED = (
    "dark long-sleeve school-style top with white collar and a grey patched pinafore skirt"
)
CH1_CANDLE = "The mother lifts a fifth candle toward the desk."
CH1_LETTER = (
    "An extreme close-up of the letter's opening line on the table; "
    "the mother's face is not visible."
)
CH1_BED = (
    "The boy lies still in a white shirt, his eyes closed; "
    "the mother opens her eyes and reaches for the child's small cold hand."
)
CROP_RULE = "crop tightly to the named detail"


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


class _Judge:
    def __init__(self, *, people=None, review=None, inspection=None):
        self.people = people or []
        self.review = review or {}
        self.inspection = inspection or {}

    async def generate_single_image(self, prompt, **kwargs):
        del prompt, kwargs
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        del messages, tools
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            return (
                dict(
                    consistent=True,
                    visible_people=self.people,
                    visible_action="visible",
                    age_consistent=True,
                    stage_consistent=True,
                    action_consistent=True,
                    gender_consistent=True,
                    extra_person=False,
                    missing_named=False,
                )
                | self.review
            )
        assert name == "inspect_panel"
        return (
            dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                readable_text=[],
                defects=[],
            )
            | self.inspection
        )


def _draw(state, judge):
    panel_id = state.pages.pages[0].panels[0].panel_id
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel"),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def _narrator_clone_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text="我十三岁。我和女同学站在走廊上。桌上供了一个蓝色的水晶花瓶。",
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=GIRL, role="letter writer"),
            CharacterAsset(name=CLASSMATE, role="classmate"),
            CharacterAsset(name=MOTHER, role="mother"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale adult woman about 30",
                outfit_lock="a dark wool walking dress",
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a thin girl",
                outfit_lock=P2C_STATED,
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="classmate",
                narrative_function="child",
                face_lock="a schoolgirl with braided hair",
                outfit_lock="a dark school dress",
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="mother",
                narrative_function="parent",
                face_lock="an adult widow in mourning",
                outfit_lock="a dark mourning dress",
            ),
        },
    )


def _ch1_clone_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
            "我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=MOTHER, role="mother"),
            CharacterAsset(name=WIDOW_MOTHER, role="widow mother"),
            CharacterAsset(name=SON, role="the dead son"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale adult woman about 30",
                outfit_lock="a dark wool walking dress",
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="mother",
                narrative_function="parent",
                face_lock="a grieving adult mother",
                outfit_lock="a dark mourning dress",
            ),
            WIDOW_MOTHER: BibleCharacter(
                name=WIDOW_MOTHER,
                gender="female",
                role="widow mother",
                narrative_function="parent",
                face_lock="a grieving adult widow",
                outfit_lock="a dark mourning dress",
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the dead son",
                narrative_function="child",
                face_lock="a still boy in a white shirt",
                outfit_lock="a white shirt",
            ),
        },
    )


def test_visual_bible_merges_same_role_narrator_clones():
    state = ProjectState(
        project_id="p",
        characters={
            NARRATOR: CharacterAsset(name=NARRATOR, role="letter writer"),
            GIRL: CharacterAsset(name=GIRL, role="letter writer"),
            TEEN: CharacterAsset(name=TEEN, role="letter writer"),
        },
        visual_bible=VisualBible(
            version="bible_v3",
            style_guide="x",
            color=ColorBible(palette=[], lighting="", forbidden=[]),
            characters={
                NARRATOR: CharacterCanon(
                    canonical_name=NARRATOR,
                    face_lock="a pale adult woman",
                    role="letter writer",
                    gender="female",
                    narrative_function="letter_writer",
                ),
                GIRL: CharacterCanon(
                    canonical_name=GIRL,
                    face_lock="a thin girl",
                    role="letter writer",
                    gender="female",
                    narrative_function="letter_writer",
                ),
                TEEN: CharacterCanon(
                    canonical_name=TEEN,
                    face_lock="a 13-year-old girl",
                    role="letter writer",
                    gender="female",
                    narrative_function="letter_writer",
                ),
            },
        ),
    )
    assert collapse_duplicate_identities(state) is True
    assert list(state.visual_bible.characters) == [NARRATOR]
    keep = state.visual_bible.characters[NARRATOR]
    assert GIRL in keep.aliases
    assert TEEN in keep.aliases
    assert keep.narrative_function == "letter_writer"


def test_agent_bible_merges_narrator_variant_rows(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    assert GIRL not in state.bible
    assert NARRATOR in state.bible
    assert GIRL in state.bible[NARRATOR].aliases
    assert CLASSMATE in state.bible
    assert MOTHER in state.bible
    assert grounding._canonical_name(GIRL, grounding._name_index(state)) == NARRATOR
    assert grounding._canonical_name(CLASSMATE, grounding._name_index(state)) == CLASSMATE


def test_resolved_cast_emits_one_narrator_beside_classmate(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    for panel_id, action in (("P1A", P1A_ACTION), ("P1C", P1C_ACTION)):
        panel = _grounded_panel(
            state,
            panel_id=panel_id,
            action=action,
            characters=[f"{GIRL}@teen", f"{CLASSMATE}@teen"],
            people={
                NARRATOR: PanelPerson(
                    timeline="past", label=NARRATOR, gender="female", stage="teen", age=13
                ),
                GIRL: PanelPerson(
                    timeline="past", label=GIRL, gender="female", stage="teen", age=13
                ),
                CLASSMATE: PanelPerson(
                    timeline="past", label=CLASSMATE, gender="female", stage="teen", age=13
                ),
            },
            timeline="past",
            setting="the corridor",
            source="我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。",
            shot="medium",
        )
        shot = tools.ensure_shot(state, panel)
        names = list(shot.people)
        assert GIRL not in names, names
        assert NARRATOR in names, names
        assert CLASSMATE in names, names
        assert len(names) == 2, names
        prompt = tools.panel_prompt(state, panel)
        assert "person C" not in prompt
        assert "person A" in prompt and "person B" in prompt


def test_present_singular_mother_collapses_clones_and_keeps_bed_child(tmp_path):
    state = _ch1_clone_state(tmp_path)
    candle = _grounded_panel(
        state,
        panel_id="ch1_p2_c",
        action=CH1_CANDLE,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present", label=NARRATOR, gender="female", stage="teen"
            ),
            MOTHER: PanelPerson(timeline="present", label=MOTHER, gender="female", stage="adult"),
            WIDOW_MOTHER: PanelPerson(
                timeline="present", label=WIDOW_MOTHER, gender="female", stage="adult"
            ),
        },
        setting="the deathbed room",
        source="我把第五支蜡烛取过来放在这张桌子上",
        shot="medium",
    )
    shot = tools.ensure_shot(state, candle)
    names = list(shot.people)
    assert names == [NARRATOR], names
    assert shot.people[NARRATOR].stage == "adult"
    prompt = tools.panel_prompt(state, candle)
    assert "person B" not in prompt
    assert "person C" not in prompt

    bed = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action=CH1_BED,
        characters=[f"{NARRATOR}@adult"],
        people={
            MOTHER: PanelPerson(timeline="present", label=MOTHER, gender="female", stage="teen"),
            WIDOW_MOTHER: PanelPerson(
                timeline="present", label=WIDOW_MOTHER, gender="female", stage="teen"
            ),
            NARRATOR: PanelPerson(
                timeline="present", label=NARRATOR, gender="female", stage="teen"
            ),
        },
        setting="the child's bed",
        source="他的双手也给合拢来，搁在他的白衬衫上面",
        shot="medium",
    )
    shot = tools.ensure_shot(state, bed)
    names = set(shot.people)
    assert NARRATOR in names, names
    assert MOTHER not in names
    assert WIDOW_MOTHER not in names
    child_names = [
        name
        for name, person in shot.people.items()
        if person.stage == "child" or name in {SON, "boy", "child", "儿子", "男孩"}
    ]
    assert child_names, list(shot.people)
    assert shot.people[NARRATOR].stage == "adult"
    assert all(shot.people[name].stage == "child" for name in child_names)
    prompt = tools.panel_prompt(state, bed)
    assert "person C" not in prompt


def test_past_flashback_keeps_narrator_and_mother_distinct(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="ch2_mother",
        action="The mother looks at the girl; the girl's face goes pale.",
        characters=[f"{MOTHER}@adult", f"{GIRL}@teen"],
        people={
            MOTHER: PanelPerson(timeline="past", label=MOTHER, gender="female", stage="adult"),
            NARRATOR: PanelPerson(
                timeline="past", label=NARRATOR, gender="female", stage="teen", age=13
            ),
        },
        timeline="past",
        setting="the doorway",
        source="我的脸刷的一下发白了",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    names = set(shot.people)
    assert NARRATOR in names
    assert MOTHER in names
    assert len(names) == 2, names


def test_pronoun_and_occupational_aliases_are_blocked(tmp_path):
    novelist = BibleCharacter(
        name=NOVELIST,
        gender="male",
        role="novelist",
        narrative_function="letter_reader",
        aliases=["作家", "歌剧院经理", "他"],
    )
    servant = BibleCharacter(
        name=SERVANT,
        gender="male",
        role="old servant",
        narrative_function="servant",
        aliases=["John", "搬工人"],
    )
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="有一次歌剧院经理来了。搬运工人正在包装家俱。",
        era=ERA,
        bible={NOVELIST: novelist, SERVANT: servant},
        characters=[
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=SERVANT, role="old servant"),
        ],
    )
    assert alias_is_blocked(state, "他", novelist) is True
    assert alias_is_blocked(state, "她", novelist) is True
    assert alias_is_blocked(state, "he", novelist) is True
    assert alias_is_blocked(state, "歌剧院经理", novelist) is True
    assert alias_is_blocked(state, "搬工人", servant) is True
    assert alias_is_blocked(state, "商人", novelist) is True
    assert alias_is_blocked(state, "医生", servant) is True
    prune_blocked_aliases(state)
    assert "他" not in state.bible[NOVELIST].aliases
    assert "歌剧院经理" not in state.bible[NOVELIST].aliases
    assert "搬工人" not in state.bible[SERVANT].aliases
    tools._merge_bible_character(
        state.bible[NOVELIST],
        BibleCharacter(
            name=NOVELIST,
            gender="male",
            role="novelist",
            aliases=["歌剧院经理", "他", "作家"],
        ),
    )
    merged = tools._merge_bible_character(
        novelist,
        BibleCharacter(name=NOVELIST, aliases=["歌剧院经理", "他", "作家"]),
    )
    assert "歌剧院经理" not in merged.aliases
    assert "他" not in merged.aliases


def test_extreme_close_up_overrides_medium_shot_prefix(tmp_path):
    state = _ch1_clone_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_d",
        action=CH1_LETTER,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
                outfit="a dark wool walking dress",
            )
        },
        setting="the writing table",
        source="我就在这张桌子上写信给你",
        shot="medium",
        role="detail",
        shot_action=CH1_LETTER,
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "extreme close-up" in lowered
    assert not lowered.startswith("medium shot")
    assert "medium shot;" not in lowered
    assert CROP_RULE in lowered or "hands only" in lowered or "hands and prop only" in lowered
    tokens = tools._effective_camera_tokens(panel)
    assert "extreme_close" in tokens
    assert "medium" not in tokens


def test_past_teen_plan_stage_and_named_vase_survive_rewrite(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="P2B",
        action=P2B_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="adult",
                age=30,
            )
        },
        timeline="past",
        setting="the study",
        source=P2B_SOURCE,
        shot="close",
        shot_action=P2B_REWRITTEN,
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR], list(shot.people)
    person = shot.people[NARRATOR]
    assert person.stage == "teen", person.stage
    action = (shot.action or "").casefold()
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "vase" in action or "花瓶" in (shot.action or "")
    assert "near it" not in action or "vase" in action
    assert "vase" in prompt or "花瓶" in prompt
    pages = state.pages
    tools._stamp_plan_stages(state, pages)
    assert any(item.endswith("@teen") for item in panel.characters), panel.characters


def test_school_uniform_pinafore_observation_is_not_an_outfit_mismatch(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="P2C",
        action="The thin daughter stands in the school uniform with the patched pinafore skirt.",
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                outfit=P2C_STATED,
                face="13–15 features, round cheeks, no age lines",
            )
        },
        timeline="past",
        setting="the stairwell",
        source="我那条旧的校服罩裙（是我母亲穿的一件家常便服改的）的左侧打了个四四方方的补钉",
        shot="medium",
    )
    tools.ensure_shot(state, panel)
    person = panel.shot_decision.people[NARRATOR]
    person.outfit = P2C_STATED
    assert tools._observation_matches_outfit(
        P2C_OBSERVED, person
    ) or tools._outfit_semantically_matches(P2C_STATED, P2C_OBSERVED)
    assert tools._observation_shows_other_garment(P2C_OBSERVED, person) is False
    art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NARRATOR,
                    apparent_stage="teen",
                    apparent_age=13,
                    outfit=P2C_OBSERVED,
                    face="13–15 features, round cheeks, no age lines",
                    hair="dark hair",
                    action="a teen girl in a school-style top and patched pinafore skirt",
                )
            ],
            review={
                "consistent": False,
                "visible_action": "a teen girl stands in a school-style top and patched pinafore",
                "note": f"{GIRL}: visible outfit contradicts the stated outfit",
                "issues": [f"{GIRL}: visible outfit contradicts the stated outfit"],
            },
            inspection={
                "people_match": True,
                "observations_match": True,
                "defects": [f"{GIRL}: visible outfit contradicts the stated outfit"],
            },
        ),
    )
    issues = " ".join(art.issues).casefold()
    assert "visible outfit contradicts" not in issues
    assert art.consistent is True
    assert not art.redraw_requested


def test_genuine_outfit_conflict_still_rejects(tmp_path):
    state = _narrator_clone_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="P2C-hoodie",
        action="The thin daughter stands in the school uniform with the patched pinafore skirt.",
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                outfit=P2C_STATED,
            )
        },
        timeline="past",
        setting="the stairwell",
        source="校服罩裙",
        shot="medium",
    )
    tools.ensure_shot(state, panel)
    person = panel.shot_decision.people[NARRATOR]
    person.outfit = P2C_STATED
    observed = "a modern grey hoodie and blue jeans"
    assert tools._outfit_semantically_matches(P2C_STATED, observed) is False
    art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NARRATOR,
                    apparent_stage="teen",
                    apparent_age=13,
                    outfit=observed,
                    face="13–15 features, round cheeks, no age lines",
                    hair="dark hair",
                    action="a teen girl in a hoodie and jeans",
                )
            ],
            review={
                "consistent": False,
                "visible_action": "a teen girl in a hoodie and jeans",
                "note": f"{NARRATOR}: visible outfit contradicts the stated outfit",
            },
            inspection={
                "people_match": False,
                "defects": [f"{NARRATOR}: visible outfit contradicts the stated outfit"],
            },
        ),
    )
    issues = " ".join([*art.issues, art.review_note or ""]).casefold()
    assert "outfit" in issues or art.consistent is False or art.redraw_requested
