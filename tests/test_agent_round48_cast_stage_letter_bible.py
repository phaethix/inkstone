"""Round 48 grounded cast, bereaved-mother stage, letter ink, and bible placeholders.

Round 47 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept most panels, then blocked four remaining shots: grounded
``person_evidence`` people were dropped from ``resolved_cast``; a bereaved
mother stayed ``我@teen`` with a girl ``face_lock``; a written-letter redraw
demanded blank paper; and review hard-failed bitten-nail / fifth-candle
minutiae. A merchant bible row also kept dangling ``as above`` look locks.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import keep_review_defect, micro_detail_review_noise
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import is_placeholder_visual_text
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
MOTHER = "母亲"
SON = "儿子"
MERCHANT = "因斯布鲁克商人"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
GIRL_FACE = (
    "a timid, introverted European girl (early 20th century, Vienna outskirts) small thin build"
)
ADULT_FACE = "a composed adult European woman, mature facial proportions"
TEEN_OUTFIT = "grey school uniform with patched pinafore"
SOURCE = (
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "我的儿子昨天死了。"
    "我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。"
    "可是我妈自己倒显得非常忸怩，她温柔地吻了我一两下，"
    "把我拉到沙发上坐到她的身边，说道，她的亲戚是个死了妻子的单身汉，"
    "现在向她求婚。"
)
CH1_BEAT = (
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "我的儿子昨天死了。"
    "我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。"
)
CH2_BEAT = (
    "可是我妈自己倒显得非常忸怩，她温柔地吻了我一两下，"
    "把我拉到沙发上坐到她的身边，说道，她的亲戚是个死了妻子的单身汉，"
    "现在向她求婚。"
)
CH1_ACTION = (
    "the boy lies still in a white shirt on the narrow child's bed. "
    "The mother sits at the table, shoulder hunched, hand flat on the page"
)
CH2_ACTION = (
    "The mother, a dignified middle-aged widow in a dark somber dress, "
    "sits with her hand gently on the girl's forearm; the girl is seen "
    "from behind in profile"
)
LETTER_ACTION = (
    "she holds the written letter at the table; the candle-glow makes "
    "the ink of the letter look almost black"
)
EMPTY_BED = (
    "no second person lying on the bed or anywhere else in the frame; "
    "the bed is empty or out of view"
)
PRINT_RULE = tools._PRINT_RULE
INK_REDRAW = tools._WRITTEN_INK_REDRAW_RULE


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
    person_evidence: dict[str, dict[str, str]] | None = None,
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
        action=action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
        person_evidence=person_evidence or {},
        source_ids=[1],
        binding=ShotBinding(subjects=[ActionSubject(name=name) for name in people]),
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
        source_text=SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=[
            CharacterAsset(
                name=NARRATOR,
                role="the unknown woman / mother / letter writer",
                aliases=["我", "narrator"],
            ),
            CharacterAsset(name=MOTHER, role="the narrator's mother", aliases=["妈妈", "我妈"]),
            CharacterAsset(name=SON, role="the dead son", aliases=["男孩"]),
            CharacterAsset(name=MERCHANT, role="Innsbruck merchant", aliases=["商人"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="the unknown woman / mother",
                narrative_function="letter_writer",
                face_lock=GIRL_FACE,
                hair_lock="dark hair in two braids",
                outfit_lock=TEEN_OUTFIT,
                stage_faces={"teen@past": GIRL_FACE, "adult@present": ADULT_FACE},
                stage_hair={
                    "teen@past": "dark hair in two braids",
                    "adult@present": "dark hair under a mourning veil",
                },
                stage_outfits={
                    "teen@past": TEEN_OUTFIT,
                    "adult@present": "black mourning dress",
                },
                aliases=["我", "narrator"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the narrator's mother",
                narrative_function="parent",
                face_lock="a dignified middle-aged widow",
                hair_lock="dark hair pinned up",
                outfit_lock="a dark somber dress",
                aliases=["妈妈", "我妈"],
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the dead son",
                narrative_function="child",
                face_lock="a small dead boy",
                outfit_lock="white shirt",
                aliases=["男孩"],
            ),
            MERCHANT: BibleCharacter(
                name=MERCHANT,
                gender="male",
                role="Innsbruck merchant, widow's relative",
                narrative_function="extra",
                face_lock="widow's pallor",
                outfit_lock="as above",
                stage_outfits={"adult@present": "as above"},
                aliases=["商人"],
            ),
        },
    )


class _Judge:
    def __init__(self, *, people=None, review=None, inspection=None):
        self.people = people if people is not None else []
        self.review = review or {}
        self.inspection = inspection or {}

    async def generate_single_image(self, prompt, **kwargs):
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            return (
                dict(
                    consistent=True,
                    visible_people=self.people,
                    visible_action="visible",
                    action_consistent=True,
                    extra_person=False,
                    missing_named=False,
                    age_consistent=True,
                    stage_consistent=True,
                    gender_consistent=True,
                    appearance_consistent=True,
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


def _draw(state: AgentState, judge: _Judge, panel_id: str):
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel", panel_id=panel_id),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def test_ch2_sofa_keeps_narrator_and_mother_drops_offscreen_merchant(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p02-a",
        action=CH2_ACTION,
        characters=[f"{NARRATOR}@teen", f"{MERCHANT}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
            )
        },
        timeline="past",
        setting="the family sitting room sofa",
        source=CH2_BEAT,
        person_evidence={
            "我": {"seen": "她温柔地吻了我一两下，把我拉到沙发上坐到她的身边"},
            MOTHER: {"seen": "可是我妈自己倒显得非常忸怩"},
        },
    )
    shot = tools.ensure_shot(state, panel)
    names = set(shot.people)
    assert NARRATOR in names
    assert MOTHER in names
    assert MERCHANT not in names
    assert shot.people[MOTHER].stage == "adult"
    plan = [item.split("@", 1)[0] for item in panel.characters]
    assert NARRATOR in plan
    assert MOTHER in plan
    assert MERCHANT not in plan
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are: person a, person b" in prompt
    assert "no second face" not in prompt


def test_ch1_deathbed_binds_first_person_mother_to_adult_narrator(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="c1_p002_p1",
        action=CH1_ACTION,
        characters=["我@teen", f"{SON}@child"],
        people={
            SON: PanelPerson(
                timeline="past",
                label=SON,
                gender="male",
                stage="child",
            )
        },
        timeline="past",
        setting="the deathbed room",
        source=CH1_BEAT,
        person_evidence={
            SON: {"seen": "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上"},
            MOTHER: {"seen": "我把第五支蜡烛取过来放在这张桌子上，我就在这张桌子上写信给你。"},
        },
    )
    shot = tools.ensure_shot(state, panel)
    assert SON in shot.people
    assert NARRATOR in shot.people
    assert MOTHER not in shot.people
    assert shot.people[NARRATOR].stage == "adult"
    assert shot.people[SON].stage == "child"
    assert (shot.timeline or panel.timeline) == "present"
    plan = panel.characters
    assert any(item.startswith(f"{NARRATOR}@adult") or item == f"{NARRATOR}@adult" for item in plan)
    assert any(SON in item and "child" in item for item in plan)
    assert not any("@teen" in item for item in plan)
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a, person b" in lowered
    assert "no second face" not in lowered
    assert EMPTY_BED not in lowered
    assert "the bed is empty" not in lowered


def test_bereaved_mother_present_beat_never_stages_narrator_teen(tmp_path):
    state = _bible_state(tmp_path)
    for panel_id, action in (
        ("c1_p002_p1", CH1_ACTION),
        (
            "c1_p002_p3",
            "the mother sits at the writing table holding the letter, candlelight on the page",
        ),
    ):
        panel = _grounded_panel(
            state,
            panel_id=panel_id,
            action=action,
            characters=["我@teen", f"{SON}@child"] if panel_id.endswith("p1") else ["我@teen"],
            people={
                NARRATOR: PanelPerson(
                    timeline="past",
                    label=NARRATOR,
                    gender="female",
                    stage="teen",
                    face=GIRL_FACE,
                ),
                **(
                    {
                        SON: PanelPerson(
                            timeline="past",
                            label=SON,
                            gender="male",
                            stage="child",
                        )
                    }
                    if panel_id.endswith("p1")
                    else {}
                ),
            },
            timeline="past",
            setting="the deathbed room",
            source=CH1_BEAT,
            person_evidence={
                "我": {"seen": "我把第五支蜡烛取过来放在这张桌子上"},
                **({SON: {"seen": "躺在他那窄小的儿童床上"}} if panel_id.endswith("p1") else {}),
            },
        )
        shot = tools.ensure_shot(state, panel)
        assert shot.people[NARRATOR].stage == "adult", panel_id
        assert (shot.timeline or "") == "present", panel_id
        assert any(item == f"{NARRATOR}@adult" for item in panel.characters), panel.characters


def test_adult_stage_prompt_sanitizes_girl_face_lock(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="c1_p002_p2",
        action="the mourning mother leans back in her chair by the bed, candles on the table",
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
                face=GIRL_FACE,
            )
        },
        timeline="present",
        setting="the deathbed room",
        source="我的儿子昨天死了。我把第五支蜡烛取过来放在这张桌子上。",
    )
    tools.ensure_shot(state, panel)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "stage: adult" in prompt
    assert "european girl" not in prompt
    assert "timid, introverted european girl" not in prompt
    assert "schoolgirl" not in prompt


def test_written_letter_redraw_keeps_illegible_ink_not_blank_paper(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="c1_p002_p3",
        action=LETTER_ACTION,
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
        setting="the writing table beside the bed",
        source="我就在这张桌子上写信给你。",
    )
    tools.ensure_shot(state, panel)
    assert tools._blank_paper_mode(panel) is False
    prompt = tools.panel_prompt(state, panel)
    assert PRINT_RULE not in prompt
    state.panels.append(
        PanelArt(
            panel_id="c1_p002_p3",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["latin handwriting on the letter"],
            review_checks={
                "latin_handwriting": True,
                "handwriting_script": True,
                "readable_text": True,
            },
        )
    )
    redraw = tools.panel_prompt(state, panel)
    assert PRINT_RULE not in redraw
    assert "completely blank, unmarked paper" not in redraw.casefold()
    assert "zero handwriting, ink lines" not in redraw.casefold()
    assert INK_REDRAW in redraw


def test_micro_detail_review_noise_is_not_a_hard_fail():
    fifth = (
        "前景中缺失'第五支蜡烛'的烛焰及其在她脸颊上的闪烁倒影"
        "（画面里只有桌上的两支蜡烛和床头柜上的两支蜡烛）"
    )
    nail = "No visible bitten nail; the fingers grip the paper with intact, short nails"
    assert micro_detail_review_noise(fifth) is True
    assert micro_detail_review_noise(nail) is True
    checks = {
        "gender_consistent": True,
        "age_consistent": True,
        "stage_consistent": True,
        "missing_named": False,
        "extra_person": False,
        "latin_handwriting": False,
        "action_consistent": False,
        "stage": "adult",
        "age": 41,
    }
    assert keep_review_defect(fifth, checks) is False
    assert keep_review_defect(nail, checks) is False
    assert keep_review_defect("extra person standing in the doorway", checks) is True


def test_planner_action_drops_bitten_nail_and_fifth_candle_optics(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="c1_p002_p2",
        action=(
            "the mourning mother leans back in her chair by the bed with a folded "
            "white towel; the fifth candle's out-of-focus reflection flickers on "
            "her cheek; her bitten fingernail grips the chair"
        ),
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
        source="我的儿子昨天死了。",
    )
    tools.ensure_shot(state, panel)
    blob = f"{panel.action} {panel.shot_decision.action}".casefold()
    assert "bitten nail" not in blob
    assert "bitten fingernail" not in blob
    assert "fifth candle" not in blob
    assert "out-of-focus reflection" not in blob
    assert "candles" in blob or "towel" in blob


def test_micro_detail_review_does_not_block_keep(tmp_path):
    state = _bible_state(tmp_path)
    action = (
        "the mourning mother leans back in her chair by the bed with a folded "
        "white towel and lit candles on the foreground table"
    )
    panel = _grounded_panel(
        state,
        panel_id="c1_p002_p2",
        action=action,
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
        source="我的儿子昨天死了。",
    )
    tools.ensure_shot(state, panel)
    judge = _Judge(
        people=[
            dict(
                name=NARRATOR,
                apparent_stage="adult",
                apparent_age=41,
                action=action,
                outfit="black mourning dress",
                face=ADULT_FACE,
                hair="dark hair under a mourning veil",
            )
        ],
        review={
            "consistent": False,
            "action_consistent": False,
            "visible_action": action,
            "note": "No visible bitten nail; the fingers grip the paper with intact, short nails",
            "issues": [
                "No visible bitten nail; the fingers grip the paper with intact, short nails"
            ],
        },
        inspection={
            "action_matches": False,
            "observations_match": False,
            "defects": [
                "No visible bitten nail; the fingers grip the paper with intact, short nails"
            ],
        },
    )
    art = _draw(state, judge, "c1_p002_p2")
    joined = " ".join(art.issues or []).casefold()
    assert "bitten nail" not in joined
    assert art.consistent is True or not art.redraw_requested


def test_placeholder_visual_text_rejects_dangling_back_references():
    for text in (
        "as above",
        "same as above",
        "see above",
        "ditto",
        "同上",
        "如上",
        "As above.",
    ):
        assert is_placeholder_visual_text(text) is True, text
    assert is_placeholder_visual_text("widow's pallor") is False
    assert is_placeholder_visual_text("a dark wool overcoat") is False


def test_sanitize_bible_looks_strips_as_above_merchant_outfit(tmp_path):
    state = _bible_state(tmp_path)
    tools._sanitize_bible_looks(state)
    merchant = state.bible[MERCHANT]
    assert not (merchant.outfit_lock or "").strip()
    assert (
        "adult@present" not in (merchant.stage_outfits or {})
        or not (merchant.stage_outfits.get("adult@present") or "").strip()
    )
    assert merchant.face_lock == "widow's pallor"


def test_one_person_beside_bed_still_forbids_uncast_occupant(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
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
        setting="the deathbed room",
        source="她坐在床边的椅子上。",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR]
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "beside the bed" in prompt
    assert EMPTY_BED in prompt
