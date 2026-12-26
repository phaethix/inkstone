"""Round 34 narrator binding, letter-page action, and review fixes.

Round 33 live 2-chapter E2E dropped the narrator and novelist from the
chapter-2 bible, bound first-person 我 to 女同学, overwrote a letter-page
close-up with quoted deathbed narration, restored reported-speech extras,
left a two-girl shot with one person, skipped a bound panel, mixed
extreme-close framing with a torso crop, and missed deathbed constraints.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.chapters import chapter_slice
from core.agent.loop import fresh_state
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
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
NOVELIST = "R."
CLASSMATE = "女同学"
SON = "陌生女人的儿子"
SERVANT = "老约翰"
WIDOW = "会计员的寡妇"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH2_SOURCE = chapter_slice(BOOK, 1).text
LETTER_PAGE_ACTION = (
    "The page of the letter fills the frame, the first line visible as decorative ink."
)
DEATHBED_QUOTE = "close; 小说家: 我在他的床边足足坐了四十个小时"
DOORWAY_ACTION = "The novelist stands in the study doorway, holding a newspaper."
DOORWAY_SOURCE = "仆人告诉他，在他离家期间有两位客人来访，有几个人打来电话。"
TWO_GIRLS_ACTION = "Two 13-year-old schoolgirls stand chatting at the building entrance."
TWO_GIRLS_SOURCE = "我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。"
FIRST_PERSON_SOURCE = "那时我十三岁，站在楼梯上看着他。"
DEAD_SON_SOURCE = (
    "他拆开信封看看，然后开始往下念。"
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "他的眼睛，他那双聪明的黑眼睛，刚刚给合上了，"
    "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
)
FULL_BLURT = "She blurts the question, already half-turning toward the stairs as she speaks."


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
    source_ids: list[int] | None = None,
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
        source_ids=source_ids or [1],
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
        self.calls = []

    async def generate_single_image(self, prompt, **kwargs):
        del prompt, kwargs
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        del messages, tools
        name = tool_choice["function"]["name"]
        self.calls.append(name)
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


def _draw(state, judge, *, redraw: bool = False):
    panel_id = state.pages.pages[0].panels[0].panel_id
    action = "redraw_panel" if redraw else "render_panel"
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action=action, panel_id=panel_id if redraw else ""),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def _book_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=CH2_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=CLASSMATE, role="classmate"),
            CharacterAsset(name=SON, role="son"),
            CharacterAsset(name=SERVANT, role="old servant"),
            CharacterAsset(name=WIDOW, role="accountant widow"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale teen girl",
                outfit_lock="a navy schoolgirl dress with a white collar",
                aliases=["narrator", "我"],
                stage_faces={"teen@past": "a pale teen girl"},
                stage_outfits={"teen@past": "a navy schoolgirl dress with a white collar"},
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
                aliases=["作家", "小说家"],
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="classmate",
                face_lock="a 13-year-old schoolgirl with braids and a pinafore",
                outfit_lock="a school pinafore",
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="son",
                narrative_function="child",
                face_lock="a small boy",
                outfit_lock="white shirt",
                stage_outfits={"child@present": "white shirt"},
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                narrative_function="servant",
                face_lock="an elderly wrinkled servant",
                outfit_lock="dark servant clothes",
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="accountant widow and mother",
                narrative_function="parent",
                face_lock="a mourning widow",
                outfit_lock="a black mourning dress",
            ),
        },
    )


class _ExtractChat:
    reports_tool_name = True

    def __init__(self, characters: list[dict]) -> None:
        self.characters = characters

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        del messages, tools, tool_choice, kwargs
        return {"characters": self.characters, "settings": [], "style_guide": STYLE}


def test_later_chapter_keeps_narrator_and_novelist_and_binds_first_person(tmp_path):
    parent = tmp_path / "book-out"
    chapter1 = parent / "chapters" / "chapter_0000"
    chapter1.mkdir(parents=True)
    first = AgentState(
        out_dir=str(chapter1),
        source_text="第一章\n著名小说家回到维也纳。",
        era=ERA,
        style_guide=STYLE,
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="about 41 years old, a reserved woman",
                outfit_lock="a dark wool walking dress",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="about 41 years old, a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
                aliases=["作家", "小说家"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                face_lock="an elderly servant",
                outfit_lock="dark servant clothes",
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="accountant widow",
                face_lock="a mourning widow",
                outfit_lock="a black mourning dress",
            ),
        },
        characters=[
            CharacterAsset(name=NARRATOR),
            CharacterAsset(name=NOVELIST),
            CharacterAsset(name=SERVANT),
            CharacterAsset(name=WIDOW),
        ],
    )
    tools.persist_shared_bible(first, parent)

    later_dir = parent / "chapters" / "chapter_0001"
    later_dir.mkdir(parents=True, exist_ok=True)
    later = fresh_state(
        CH2_SOURCE,
        source_path="letter-from-an-unknown-woman.txt",
        out_dir=str(later_dir),
        image_budget=20,
        max_turns=50,
        chapter_index=1,
        chapter_heading="第二章",
    )
    later.chapters = [ChapterRef(index=0, heading="第二章", text=CH2_SOURCE, read=True)]
    tools.seed_shared_bible(later, parent)
    chat = _ExtractChat(
        [
            {"name": CLASSMATE, "role": "她的同学", "l1_prompt": "A thirteen-year-old schoolgirl"},
            {"name": "寡妇母亲", "role": "她的母亲", "l1_prompt": "A mourning widow"},
            {"name": "斐迪南", "role": "母亲的求婚者", "l1_prompt": "An older merchant"},
            {"name": "女仆约翰", "role": "作家的仆人", "l1_prompt": "An elderly servant"},
        ]
    )
    asyncio.run(tools._extract_cast(later, chat))
    tools._derive_bible_rows(later)

    names = [character.name for character in later.characters]
    assert NARRATOR in names
    assert NOVELIST in names
    assert NARRATOR in later.bible
    assert NOVELIST in later.bible
    assert grounding._canonical_name("年轻男作家", grounding._name_index(later)) == NOVELIST
    assert grounding._canonical_name("作家", grounding._name_index(later)) == NOVELIST
    assert grounding._canonical_name("年轻小说家", grounding._name_index(later)) == NOVELIST
    assert grounding._canonical_name("我", grounding._name_index(later)) == NARRATOR

    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_c",
        action="The 13-year-old narrator stands on the stairs watching him.",
        setting="the apartment stairwell",
        source=FIRST_PERSON_SOURCE,
        timeline="past",
        characters=[f"{CLASSMATE}@teen"],
        people={
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="female",
                stage="teen",
                age=13,
                face="a 13-year-old schoolgirl with braids and a pinafore",
            )
        },
        binding=ShotBinding(subjects=[ActionSubject(name=CLASSMATE)]),
    )
    shot = tools.ensure_shot(state, panel)
    assert NARRATOR in shot.people
    assert CLASSMATE not in shot.people
    prompt = tools.panel_prompt(state, panel)
    assert NARRATOR in prompt or "person a" in prompt.casefold()
    assert "braids" not in prompt.casefold()
    assert "pinafore" not in prompt.casefold()
    assert "mischievous" not in prompt.casefold()

    novelist_panel = _grounded_panel(
        state,
        panel_id="ch2_p1_b",
        action="The young novelist stands in the hallway.",
        setting="the apartment hallway",
        source="原来你的模样跟你今天的样子完全相似",
        timeline="past",
        characters=["年轻男作家"],
        people={
            "年轻男作家": PanelPerson(
                timeline="past",
                label="年轻男作家",
                gender="male",
                stage="adult",
            )
        },
        binding=ShotBinding(subjects=[ActionSubject(name="年轻男作家")]),
    )
    novelist_shot = tools.ensure_shot(state, novelist_panel)
    assert NOVELIST in novelist_shot.people
    assert "年轻男作家" not in novelist_shot.people


def test_letter_page_action_is_not_replaced_by_quoted_deathbed_narration(tmp_path):
    state = _book_state(tmp_path)
    state.source_text = (
        "他开始往下念：我在他的床边足足坐了四十个小时。我坐在一把硬椅子上睡了三四个钟头。"
    )
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1d",
        action=LETTER_PAGE_ACTION,
        setting="the novelist's study desk",
        source="他开始往下念：你，从来也没有认识过我的你啊！",
        shot="close",
        characters=[],
        people={},
    )
    panel.shot_decision.action = DEATHBED_QUOTE
    _fingerprint(state, panel)
    shot = tools.ensure_shot(state, panel)
    assert "床边" not in (shot.action or "")
    assert "letter" in (shot.action or "").casefold() or "page" in (shot.action or "").casefold()
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "beside the bed" not in lowered
    assert "hard chair" not in lowered
    assert "sleeps" not in lowered
    scenery = "no people, no figures in frame; scenery only" in lowered
    person_action = "sits on a hard chair" in lowered or "sleeps beside the bed" in lowered
    assert not (scenery and person_action)
    assert "letter" in lowered or "page" in lowered
    # Round 74: "the first line visible" asks for dense unreadable ink strokes.
    assert "blank unruled cream paper" not in lowered
    assert "zero handwriting" not in lowered
    assert "dense dark handwritten ink lines and strokes" in lowered
    assert "no readable text or glyphs" in lowered


def test_reported_speech_extras_stay_out_and_elderly_servant_is_elder(tmp_path):
    state = _book_state(tmp_path)
    state.source_text = DOORWAY_SOURCE
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1a",
        action=DOORWAY_ACTION,
        setting="the study doorway",
        source=DOORWAY_SOURCE,
        characters=[NOVELIST, "仆人", "客人"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
            "仆人": PanelPerson(
                timeline="present",
                label="仆人",
                gender="male",
                stage="adult",
                face="elderly man in his 60s-70s",
            ),
            "客人": PanelPerson(
                timeline="present",
                label="客人",
                gender="",
                stage="",
            ),
        },
        binding=ShotBinding(
            subjects=[
                ActionSubject(name=NOVELIST),
                ActionSubject(name="仆人"),
                ActionSubject(name="客人"),
            ]
        ),
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST in shot.people
    assert "仆人" not in shot.people
    assert SERVANT not in shot.people
    assert "客人" not in shot.people
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are: person a" in prompt

    servant = _grounded_panel(
        state,
        panel_id="ch1_p1_s2",
        action="A servant holds a tray of letters toward R.",
        setting="the apartment hall",
        source="然后有一张托盘把收集起来的邮件交给他。",
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="adult",
                face="elderly man in his 60s-70s, white-gray hair",
            ),
        },
    )
    servant_shot = tools.ensure_shot(state, servant)
    assert SERVANT in servant_shot.people
    assert servant_shot.people[SERVANT].stage == "adult"
    servant_prompt = tools.panel_prompt(state, servant).casefold()
    assert servant_prompt.count("stage: adult") >= 2
    assert "stage: elder" not in servant_prompt


def test_two_schoolgirls_keep_both_people_and_empty_bound_cast_is_repaired(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_a",
        action=TWO_GIRLS_ACTION,
        setting="the building entrance",
        source=TWO_GIRLS_SOURCE,
        timeline="past",
        characters=[f"{CLASSMATE}@teen"],
        people={
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        binding=ShotBinding(subjects=[ActionSubject(name=CLASSMATE)]),
    )
    shot = tools.ensure_shot(state, panel)
    assert CLASSMATE in shot.people
    assert NARRATOR in shot.people
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are: person a." not in prompt
    assert "person a, person b" in prompt

    empty = _grounded_panel(
        state,
        panel_id="ch2_p2_b",
        action="She blurts the question and turns toward the stairs.",
        setting="the building entrance",
        source=TWO_GIRLS_SOURCE,
        timeline="past",
        characters=[f"{CLASSMATE}@teen"],
        people={},
        complete=False,
        binding=ShotBinding(subjects=[ActionSubject(name=CLASSMATE)]),
        disagreement="people[0].blocking[1] at 31: outside the depicted moment",
        source_ids=[1],
    )
    empty.resolved_cast = {}
    repaired = tools.ensure_shot(state, empty)
    assert repaired.complete is True
    assert repaired.people
    assert empty.resolved_cast
    assert tools._pending_panel_id(state) == "ch2_p2_b"
    drawn_prompt = tools.panel_prompt(state, empty)
    assert drawn_prompt


def test_extreme_close_framing_full_correction_and_affirmed_review(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_d",
        action="Her hands clutch the patched school pinafore at the stair rail.",
        setting="the apartment stairwell",
        source=FIRST_PERSON_SOURCE,
        timeline="past",
        shot="extreme_close",
        characters=[NARRATOR],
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
    state.panels = [
        PanelArt(
            panel_id=panel.panel_id,
            page_id="p1",
            prompt="previous",
            path=str(tmp_path / "p.png"),
            consistent=False,
            redraw_requested=True,
            redraws=1,
            review_checks={
                "action_consistent": False,
                "action_or_framing_mismatch": True,
            },
        )
    ]
    Image.new("RGB", (24, 32), "blue").save(tmp_path / "p.png")
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "extreme close-up (only the specified detail fills the frame)" in prompt
    assert "tight crop on the upper torso and face" not in prompt

    blurt = _grounded_panel(
        state,
        panel_id="ch2_p2_a",
        action=FULL_BLURT,
        setting="the building entrance",
        source='"这人是谁阿？"我结结巴巴笨嘴拙腮地说道。',
        timeline="past",
        characters=[NARRATOR],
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
    blurt.shot_decision.action = "She blurts"
    _fingerprint(state, blurt)
    restored = tools.ensure_shot(state, blurt)
    assert restored.action == FULL_BLURT
    state.panels = [
        PanelArt(
            panel_id=blurt.panel_id,
            page_id="p1",
            prompt="previous",
            path=str(tmp_path / "b.png"),
            consistent=False,
            redraw_requested=True,
            redraws=1,
            review_checks={"action_consistent": False, "action_or_framing_mismatch": True},
        )
    ]
    Image.new("RGB", (24, 32), "gray").save(tmp_path / "b.png")
    correction = tools.panel_prompt(state, blurt)
    assert "She blurts the question" in correction
    assert "half-turning toward the stairs" in correction
    assert correction.strip().endswith("She blurts") is False

    affirmed = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NARRATOR,
                    apparent_stage="teen",
                    apparent_age=13,
                    outfit="a navy schoolgirl dress with a white collar",
                    face="a pale teen girl",
                )
            ],
            review={
                "consistent": False,
                "action_consistent": False,
                "visible_action": ("she is already half-turning toward the stairs as she speaks"),
                "note": (
                    "visible_action states she is half-turning toward the stairs "
                    "not supported by her frontal orientation"
                ),
            },
            inspection={"action_matches": False, "observations_match": False},
        ),
        redraw=True,
    )
    joined = " ".join(affirmed.issues).casefold()
    assert "the observed action contradicts the shot" not in joined
    assert affirmed.consistent is True


def test_deathbed_constraints_white_shirt_and_unreadable_texture(tmp_path):
    state = _book_state(tmp_path)
    state.source_text = DEAD_SON_SOURCE
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2b",
        action="The dead boy lies still in the narrow child's bed.",
        setting="a dim child's bedroom",
        source=DEAD_SON_SOURCE,
        characters=[f"{SON}@child"],
        people={
            SON: PanelPerson(
                timeline="present",
                label=SON,
                gender="male",
                stage="child",
                outfit="a brown child's coat",
            )
        },
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people[SON].stage == "child"
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "eyes closed" in lowered
    assert "white shirt" in lowered
    assert "four lit candles, one at each corner" in lowered
    assert "brown child's coat" not in lowered
    assert "stage: child" in lowered

    texture_art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=SON,
                    apparent_stage="child",
                    outfit="white shirt",
                    face="a small boy",
                )
            ],
            review={
                "visible_action": "a dead boy with closed eyes in a white shirt",
                "note": "readable text in unlettered art",
            },
            inspection={
                "readable_text": ["readable text in unlettered art"],
                "defects": ["readable text in unlettered art"],
            },
        ),
    )
    texture_joined = " ".join(texture_art.issues).casefold()
    assert "readable text in unlettered art" not in texture_joined

    open_eyes = _grounded_panel(
        state,
        panel_id="ch1_p2b_open",
        action="The dead boy lies still in the narrow child's bed.",
        setting="a dim child's bedroom",
        source=DEAD_SON_SOURCE,
        characters=[f"{SON}@child"],
        people={
            SON: PanelPerson(
                timeline="present",
                label=SON,
                gender="male",
                stage="child",
                outfit="white shirt",
            )
        },
    )
    state.pages.pages[0].panels = [open_eyes]
    rejected = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=SON,
                    apparent_stage="child",
                    outfit="white shirt",
                    face="a small boy",
                )
            ],
            review={
                "consistent": False,
                "action_consistent": False,
                "visible_action": "the boy's eyes are open and his head is raised",
                "note": "eyes are open on the corpse; only three candles are visible",
            },
            inspection={
                "action_matches": False,
                "observations_match": False,
                "defects": ["eyes are open on the corpse"],
            },
        ),
    )
    rejected_joined = " ".join(rejected.issues).casefold()
    assert rejected.consistent is False
    assert (
        "the observed action contradicts the shot" in rejected_joined
        or "eyes are open" in rejected_joined
        or rejected.redraw_requested
    )
