"""Round 35 offscreen cast, handwriting review, staging, and outfit fixes.

Round 34 live 2-chapter E2E added possessive/offscreen people to the cast,
blocked decorative stationery cursive as the wrong handwriting script, leaked
deathbed constraints onto a letter close-up, left a movers panel undrawn,
staged the butler as a child and the girl as an adult, kept Chinese outfit
metadata, and filed a youth flashback as ``teen@present``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.chapters import chapter_slice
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
NOVELIST = "F."
CLASSMATE = "女同学"
SERVANT = "老约翰"
MOVERS = "搬运夫"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH1_SOURCE = chapter_slice(BOOK, 0).text
CH2_SOURCE = chapter_slice(BOOK, 1).text
CJK_RE = re.compile(r"[\u3400-\u9fff]")
DOORWAY_ACTION = "the girl stands frozen between her empty doorway and F.'s closed door"
NOT_VISIBLE_ACTION = "F. is not visible, only the dark wood of his door"
FEET_ACTION = (
    "A thin stream of blue light falls across the hall; her bare feet curl up in the draft"
)
OFF_PANEL_ACTION = "F.'s door still closed; the girl waits in the hall; F. remains off-panel"
ENVELOPE_ACTION = "F. holds a handwritten envelope with decorative unreadable cursive ink strokes."
LETTER_PAGE_ACTION = (
    "Extreme close-up of the open letter with candles, decorative unreadable cursive "
    "handwriting lines across the stationery."
)
DEATHBED_QUOTE = (
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "他的眼睛，他那双聪明的黑眼睛，刚刚给合上了，"
    "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
)
DEAD_SON_ACTION = "The dead boy lies still in the narrow child's bed."
BUTLER_GIRL_ACTION = "The girl watches the butler"
MOVERS_ACTION = "The old butler directs the movers / men as they carry furniture up the stairs."
ABSENCE_RE = re.compile(
    r"(?i)\b(?:is not visible|not visible|remains off-panel|off-panel|offscreen|"
    r"not in frame|out of frame)\b"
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


def _ch2_state(tmp_path) -> AgentState:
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
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale teen girl",
                outfit_lock="a navy schoolgirl dress with a white collar",
                aliases=["narrator", "我", "the girl"],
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
                aliases=["the female classmate"],
            ),
        },
    )


def _ch1_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=CH1_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=SERVANT, role="old servant"),
            CharacterAsset(name=MOVERS, role="movers"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="about 41 years old, a reserved woman",
                outfit_lock="校服",
                aliases=["narrator", "我", "the unknown woman"],
                stage_faces={
                    "teen@past": "a pale teen girl",
                    "adult@present": "about 41 years old, a reserved woman",
                },
                stage_outfits={
                    "teen@past": "校服",
                    "adult@present": "a dark wool walking dress",
                },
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
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old butler",
                narrative_function="servant",
                face_lock="old butler in formal livery, grey hair",
                outfit_lock="dark servant clothes",
                aliases=["John"],
            ),
            MOVERS: BibleCharacter(
                name=MOVERS,
                gender="male",
                role="movers",
                face_lock="adult workmen",
                outfit_lock="work clothes",
            ),
        },
    )


def _girl() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        label=NARRATOR,
        gender="female",
        stage="teen",
        age=13,
    )


def _novelist() -> PanelPerson:
    return PanelPerson(
        timeline="past",
        label=NOVELIST,
        gender="male",
        stage="adult",
        age=25,
    )


def _assert_only_people_matches_cast(prompt: str, count: int) -> None:
    lowered = prompt.casefold()
    match = re.search(r"the only people in the image are: ([^.]+)", lowered)
    assert match, prompt
    named = [part.strip() for part in match.group(1).split(",") if part.strip()]
    assert len(named) == count
    if ABSENCE_RE.search(lowered):
        for tag in named:
            assert f"{tag} is not visible" not in lowered
            assert f"{tag} remains off-panel" not in lowered


def test_possessive_and_offscreen_people_stay_out_of_cast_and_prompt(tmp_path):
    state = _ch2_state(tmp_path)
    doorway = _grounded_panel(
        state,
        panel_id="ch2-p1-p2",
        action=DOORWAY_ACTION,
        setting="the apartment hallway",
        source=DOORWAY_ACTION,
        timeline="past",
        characters=[NARRATOR, NOVELIST],
        people={NARRATOR: _girl(), NOVELIST: _novelist()},
        binding=ShotBinding(subjects=[ActionSubject(name=NARRATOR), ActionSubject(name=NOVELIST)]),
    )
    doorway_shot = tools.ensure_shot(state, doorway)
    assert NARRATOR in doorway_shot.people
    assert NOVELIST not in doorway_shot.people
    assert NOVELIST not in (doorway.resolved_cast or {})
    doorway_prompt = tools.panel_prompt(state, doorway)
    _assert_only_people_matches_cast(doorway_prompt, 1)
    assert "person b" not in doorway_prompt.casefold()

    hidden = _grounded_panel(
        state,
        panel_id="ch2-p1-p4",
        action=NOT_VISIBLE_ACTION,
        setting="the apartment hallway",
        source=NOT_VISIBLE_ACTION,
        timeline="past",
        characters=[NARRATOR, NOVELIST],
        people={NARRATOR: _girl(), NOVELIST: _novelist()},
    )
    hidden_shot = tools.ensure_shot(state, hidden)
    assert NOVELIST not in hidden_shot.people
    hidden_prompt = tools.panel_prompt(state, hidden)
    hidden_lower = hidden_prompt.casefold()
    assert "person b" not in hidden_lower
    assert not (
        "the only people in the image are: person a, person b" in hidden_lower
        and "not visible" in hidden_lower
    )
    _assert_only_people_matches_cast(hidden_prompt, 1)

    feet = _grounded_panel(
        state,
        panel_id="ch2-p2-p2",
        action=FEET_ACTION,
        setting="the apartment hallway",
        source="我穿着单薄的衣裳躺在冰冷的硬地板上，我的两脚抽筋，蜷缩起来。",
        timeline="past",
        characters=[NARRATOR, NOVELIST],
        people={NARRATOR: _girl(), NOVELIST: _novelist()},
    )
    feet_shot = tools.ensure_shot(state, feet)
    assert NARRATOR in feet_shot.people
    assert NOVELIST not in feet_shot.people
    feet_prompt = tools.panel_prompt(state, feet).casefold()
    assert "person b" not in feet_prompt
    _assert_only_people_matches_cast(tools.panel_prompt(state, feet), 1)

    closed = _grounded_panel(
        state,
        panel_id="ch2-p2-p4",
        action=OFF_PANEL_ACTION,
        setting="the apartment hallway",
        source=OFF_PANEL_ACTION,
        timeline="past",
        characters=[NARRATOR, NOVELIST, CLASSMATE, "the female classmate"],
        people={
            NARRATOR: _girl(),
            NOVELIST: _novelist(),
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="female",
                stage="teen",
                age=13,
            ),
        },
    )
    closed_shot = tools.ensure_shot(state, closed)
    assert NARRATOR in closed_shot.people
    assert NOVELIST not in closed_shot.people
    assert CLASSMATE not in closed_shot.people
    closed_prompt = tools.panel_prompt(state, closed)
    closed_lower = closed_prompt.casefold()
    assert "person b" not in closed_lower
    assert "person c" not in closed_lower
    assert "remains off-panel" not in closed_lower
    _assert_only_people_matches_cast(closed_prompt, 1)

    assert grounding.depicted_role(NOVELIST, DOORWAY_ACTION) == "offscreen"
    assert grounding.depicted_role(NOVELIST, NOT_VISIBLE_ACTION) == "offscreen"
    assert grounding.depicted_role(NOVELIST, OFF_PANEL_ACTION) == "offscreen"
    assert grounding.depicted_role(NOVELIST, "F. stands in the doorway.") == "subject"
    assert grounding.depicted_role(NOVELIST, "F.'s face fills the frame.") == "subject"


def test_decorative_cursive_is_not_wrong_script_and_deathbed_stays_on_action(tmp_path):
    state = _ch1_state(tmp_path)
    envelope = _grounded_panel(
        state,
        panel_id="P1-03",
        action=ENVELOPE_ACTION,
        setting="the novelist's study",
        source="有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。",
        shot="close",
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
    )
    envelope_prompt = tools.panel_prompt(state, envelope).casefold()
    assert "cursive" in envelope_prompt or "unreadable" in envelope_prompt
    envelope_art = _draw(
        state,
        _Judge(
            people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
            review={
                "consistent": False,
                "visible_action": "a man holding an envelope with decorative cursive strokes",
                "readable_text": ["readable text in unlettered art"],
                "note": "readable text in unlettered art; wrong handwriting script",
                "latin_handwriting": True,
            },
            inspection={
                "readable_text": ["readable text in unlettered art"],
                "defects": ["readable text in unlettered art", "wrong handwriting script"],
                "handwriting": "latin_cursive",
            },
        ),
    )
    envelope_issues = " ".join(envelope_art.issues).casefold()
    assert "readable text in unlettered art" not in envelope_issues
    assert "wrong handwriting script" not in envelope_issues
    assert envelope_art.consistent is True
    assert not envelope_art.redraw_requested

    letter = _grounded_panel(
        state,
        panel_id="P1-04",
        action=LETTER_PAGE_ACTION,
        setting="the novelist's study desk",
        source=DEATHBED_QUOTE,
        shot="extreme_close",
        characters=[],
        people={},
    )
    letter_shot = tools.ensure_shot(state, letter)
    assert not letter_shot.people
    letter_prompt = tools.panel_prompt(state, letter)
    letter_lower = letter_prompt.casefold()
    assert "eyes closed" not in letter_lower
    assert "white shirt" not in letter_lower
    assert "four lit candles, one at each corner" not in letter_lower
    letter_art = _draw(
        state,
        _Judge(
            people=[],
            review={
                "consistent": False,
                "visible_action": "open letter with decorative cursive handwriting lines",
                "readable_text": ["readable text in unlettered art"],
                "note": "readable text in unlettered art; wrong handwriting script",
                "latin_handwriting": True,
            },
            inspection={
                "readable_text": ["readable text in unlettered art"],
                "defects": ["readable text in unlettered art", "wrong handwriting script"],
                "handwriting": "latin_cursive",
            },
        ),
    )
    letter_issues = " ".join(letter_art.issues).casefold()
    assert "readable text in unlettered art" not in letter_issues
    assert "wrong handwriting script" not in letter_issues
    correction = letter_prompt.casefold()
    assert "eyes closed; white shirt; four lit candles, one at each corner" not in correction

    bubble = _grounded_panel(
        state,
        panel_id="P1-03-bubble",
        action=ENVELOPE_ACTION,
        setting="the novelist's study",
        source="有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。",
        shot="close",
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
    )
    blocked = _draw(
        state,
        _Judge(
            people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
            review={
                "visible_action": "open envelope with a speech bubble",
                "readable_text": ["speech bubble: HELLO"],
                "note": "speech bubble with readable words",
            },
            inspection={"readable_text": ["speech bubble: HELLO"]},
        ),
    )
    assert blocked.redraw_requested or not blocked.consistent
    assert blocked.review_checks.get("readable_text")
    del bubble

    deathbed = _grounded_panel(
        state,
        panel_id="ch1-deathbed",
        action=DEAD_SON_ACTION,
        setting="a dim child's bedroom",
        source=DEATHBED_QUOTE,
        characters=["陌生女人的儿子"],
        people={
            "陌生女人的儿子": PanelPerson(
                timeline="present",
                label="陌生女人的儿子",
                gender="male",
                stage="child",
                outfit="white shirt",
            )
        },
    )
    state.bible["陌生女人的儿子"] = BibleCharacter(
        name="陌生女人的儿子",
        gender="male",
        role="son",
        narrative_function="child",
        face_lock="a small boy",
        outfit_lock="white shirt",
    )
    deathbed_prompt = tools.panel_prompt(state, deathbed).casefold()
    assert "eyes closed" in deathbed_prompt
    assert "white shirt" in deathbed_prompt
    assert "four lit candles, one at each corner" in deathbed_prompt


def test_butler_aliases_girl_stage_and_movers_are_bound(tmp_path):
    state = _ch1_state(tmp_path)
    index = grounding._name_index(state)
    assert grounding._canonical_name("the old butler", index) == SERVANT
    assert grounding._canonical_name("butler", index) == SERVANT
    assert grounding._canonical_name("old servant", index) == SERVANT
    assert grounding._canonical_name("John", index) == SERVANT
    assert grounding._canonical_name("the movers / men", index) == MOVERS

    movers = _grounded_panel(
        state,
        panel_id="P2-02",
        action=MOVERS_ACTION,
        setting="the apartment stairwell",
        source="大部分家俱，凡是笨重的大件，搬运夫早已把它们抬上楼去了",
        timeline="past",
        characters=["the old butler", "the movers / men"],
        people={},
        complete=False,
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="the old butler"),
                ActionSubject(name="the movers / men"),
            ]
        ),
        disagreement=(
            "Action subjects: ['the old butler', 'the movers / men']; "
            "staged subjects: ['the old butler']; binding only: ['the movers / men']"
        ),
    )
    movers.resolved_cast = {}
    movers_shot = tools.ensure_shot(state, movers)
    assert movers_shot.complete is True
    assert SERVANT in movers_shot.people
    assert MOVERS in movers_shot.people
    assert movers_shot.people[SERVANT].stage == "elder"
    assert movers_shot.people[MOVERS].stage == "adult"
    assert movers.resolved_cast
    movers_prompt = tools.panel_prompt(state, movers)
    assert movers_prompt

    state.bible[NARRATOR].stage_faces = {
        "adult@present": "about 41 years old, a reserved woman",
    }
    state.bible[NARRATOR].stage_outfits = {
        "adult@present": "a dark wool walking dress",
    }
    girl = _grounded_panel(
        state,
        panel_id="P2-03",
        action=BUTLER_GIRL_ACTION,
        setting="the apartment hallway",
        source="这个小个子的男仆，神态严肃，头发灰白",
        timeline="past",
        characters=[NARRATOR, SERVANT],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="adult",
                age=41,
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="child",
                face="old butler in formal livery, grey hair",
            ),
        },
    )
    girl_shot = tools.ensure_shot(state, girl)
    assert girl_shot.people[SERVANT].stage == "elder"
    assert girl_shot.people[SERVANT].stage != "child"
    assert girl_shot.people[NARRATOR].stage in {"teen", "child"}
    assert girl_shot.people[NARRATOR].stage != "adult"
    girl_prompt = tools.panel_prompt(state, girl).casefold()
    assert "stage: elder" in girl_prompt
    assert "stage: child" not in girl_prompt.split("person b")[-1][:240]
    narrator_slice = girl_prompt.split("person a")[-1][:240]
    assert "stage: adult" not in narrator_slice


def test_chinese_outfits_translate_and_youth_stage_is_not_filed_as_present(tmp_path):
    assert "校服" not in tools._english_identity_look("校服")
    assert tools._english_identity_look("校服")
    assert "school" in tools._english_identity_look("校服").casefold()
    thin = tools._english_identity_look("单薄的衣裳").casefold()
    assert thin
    assert "thin" in thin or "cotton" in thin or "shift" in thin or "dress" in thin
    worn = tools._english_identity_look("身上穿着校服").casefold()
    assert worn
    assert "school" in worn
    assert CJK_RE.search(tools._clean_bible_lock("outfit", "校服")) is None
    assert CJK_RE.search(tools._clean_bible_lock("outfit", "单薄的衣裳")) is None

    state = _ch1_state(tmp_path)
    tools._sanitize_bible_looks(state)
    narrator = state.bible[NARRATOR]
    stored = " ".join(
        [
            narrator.outfit_lock,
            *narrator.stage_outfits.values(),
        ]
    )
    assert CJK_RE.search(stored) is None
    assert "teen@present" not in narrator.stage_outfits
    assert "teen@present" not in narrator.stage_faces
    assert any(key.startswith("teen@past") or key == "teen" for key in narrator.stage_outfits)

    remapped = tools._remap_stage_keys(
        {"teen@past": "校服", "adult@present": "a dark wool walking dress"},
        16,
    )
    assert "teen@present" not in remapped
    assert "adult@present" in remapped or "adult" in remapped

    panel = _grounded_panel(
        state,
        panel_id="outfit-panel",
        action="The girl stands in the hallway in her school dress.",
        setting="the apartment hallway",
        source="我那条旧的校服罩裙",
        timeline="past",
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                outfit="身上穿着校服",
            )
        },
    )
    shot = tools.ensure_shot(state, panel)
    outfit = shot.people[NARRATOR].outfit
    assert outfit
    assert CJK_RE.search(outfit) is None
    prompt = tools.panel_prompt(state, panel)
    assert CJK_RE.search(prompt) is None
