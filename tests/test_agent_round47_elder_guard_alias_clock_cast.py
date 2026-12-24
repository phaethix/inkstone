"""Round 47 elder-stage guard, alias/age isolation, clock numerals, and cast sync.

Round 46 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
regressed four deterministic bugs: elderly wording in a present-day
``face_lock`` overwrote a grounded teen narrator to ``stage: elder``; the
servant alias ``作家仆人`` inherited letter-reader aliases and age 41; station
clock-face numerals were rejected as readable text; a ``narrative_function:
child`` boy stayed ``adult``; and a classmate promoted into ``resolved_cast``
was rejected as ``extra_person`` because review still used ``plan_chars``.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    appearance_conflict,
    inventory_issues,
)
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import _is_literary_identity, occupation_group, stated_present_age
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

NARRATOR = "写信的女人"
SERVANT = "老约翰"
NOVELIST = "著名小说家"
BOY = "死去的男孩"
CLASSMATE = "女同学"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
ELDERLY_FACE = "An elderly European woman in mourning, pale lined face, dark veil"
TEEN_OUTFIT = "grey school uniform with patched pinafore"
TEEN_HAIR = "dark hair in two braids"
TEEN_FACE = "thin teen girl, round cheeks"
SERVANT_FACE = "a small old servant, white hair, weathered lined face"
SOURCE = (
    '著名小说家r回到维也纳。今天是他的生日。"四十一岁了"。'
    "我十三岁，就住在你现在住的那幢房子里。"
    "这个小个子的男仆，神态严肃，头发灰白。"
    "我的儿子昨天死了。这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。"
    "他看了一眼日期，在火车站买了一份报纸。"
)
LETTER_READER_ALIASES = {
    "writer",
    "the writer",
    "Writer R",
    "recipient",
    "letter_reader",
    "letter reader",
}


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
            CharacterAsset(name=NARRATOR, role="the unknown woman / small girl"),
            CharacterAsset(name=SERVANT, role="old servant", aliases=["作家仆人", "John"]),
            CharacterAsset(name=NOVELIST, role="famous novelist", aliases=["r"]),
            CharacterAsset(name=BOY, role="the dead boy"),
            CharacterAsset(name=CLASSMATE, role="classmate", aliases=["同学"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="the unknown woman",
                narrative_function="letter_writer",
                face_lock=ELDERLY_FACE,
                hair_lock="dark hair under a mourning veil",
                outfit_lock="black mourning dress",
                stage_faces={"teen@past": TEEN_FACE, "adult@present": ELDERLY_FACE},
                stage_hair={
                    "teen@past": TEEN_HAIR,
                    "adult@present": "dark hair under a mourning veil",
                },
                stage_outfits={
                    "teen@past": TEEN_OUTFIT,
                    "adult@present": "black mourning dress",
                },
                aliases=["陌生女人"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                narrative_function="servant",
                face_lock=SERVANT_FACE,
                hair_lock="white hair",
                outfit_lock="dark servant clothes",
                aliases=["作家仆人", "John"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man about 41 years old",
                hair_lock="dark hair",
                outfit_lock="a dark wool overcoat over a white shirt",
                aliases=["r"],
            ),
            BOY: BibleCharacter(
                name=BOY,
                gender="male",
                role="the dead boy",
                narrative_function="child",
                face_lock="a small dead boy",
                aliases=["男孩", "儿子"],
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="classmate",
                narrative_function="extra",
                face_lock="a teen classmate",
                aliases=["同学"],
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


def test_grounded_teen_beats_elderly_face_lock_and_keeps_teen_outfit(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p2b",
        action="the teen girl stands in the hallway in her school clothes",
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="我十三岁，就住在你现在住的那幢房子里",
    )
    shot = tools.ensure_shot(state, panel)
    person = shot.people[NARRATOR]
    assert person.stage == "teen"
    assert (panel.resolved_cast or {})[NARRATOR].stage == "teen"
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "stage: teen" in lowered
    assert "stage: elder" not in lowered
    assert "60s-70s" not in lowered
    assert "elderly woman" not in lowered
    assert "school uniform" in lowered or "pinafore" in lowered
    assert "mourning" not in lowered


def test_adult_elderly_servant_keeps_resolved_adult_stage_and_review_accepts_elder(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_b",
        action="the old servant stands in the hallway holding a tray",
        characters=[f"{SERVANT}@adult"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="adult",
                face=SERVANT_FACE,
                hair="white hair",
                outfit="dark servant clothes",
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="这个小个子的男仆，神态严肃，头发灰白",
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people[SERVANT].stage == "adult"
    assert (panel.resolved_cast or {})[SERVANT].stage == "adult"
    prompt = tools.panel_prompt(state, panel)
    identity = prompt.split("identity:", 1)[-1]
    lowered = identity.casefold()
    assert "stage: adult" in lowered
    assert "stage: elder" not in lowered
    elder_65 = VisiblePerson(
        name=SERVANT,
        apparent_stage="elder",
        apparent_age=65,
        face=SERVANT_FACE,
        hair="white hair",
        outfit="dark servant clothes",
    )
    elderly_70 = VisiblePerson(
        name=SERVANT,
        apparent_stage="elderly",
        apparent_age=70,
        face=SERVANT_FACE,
        hair="white hair",
        outfit="dark servant clothes",
    )
    adult_65 = VisiblePerson(
        name=SERVANT,
        apparent_stage="adult",
        apparent_age=65,
        face=SERVANT_FACE,
        hair="white hair",
        outfit="dark servant clothes",
    )
    judged = shot.people[SERVANT]
    assert appearance_conflict(judged, elder_65) == ""
    assert appearance_conflict(judged, elderly_70) == ""
    assert appearance_conflict(judged, adult_65) == ""
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    issues = inventory_issues(shot, [elder_65], panel.action, inspection, state=state)
    joined = " ".join(issues).casefold()
    assert "stage not confirmed" not in joined
    assert "stage_conflict" not in joined
    assert "visible stage contradicts" not in joined


def test_servant_alias_zuojia_puren_does_not_inherit_letter_reader_aliases_or_age_41(tmp_path):
    assert _is_literary_identity("作家仆人", "") is False
    assert _is_literary_identity(SERVANT, "作家仆人") is False
    assert occupation_group("作家仆人") == "servant"
    assert stated_present_age(SOURCE, name=SERVANT, role="作家仆人") is None
    state = _bible_state(tmp_path)
    assert grounding._literary_bible_name(state) == NOVELIST
    tools._stamp_lead_aliases(state)
    servant = state.bible[SERVANT]
    aliases = {alias.casefold() for alias in servant.aliases}
    assert aliases.isdisjoint({item.casefold() for item in LETTER_READER_ALIASES})
    assert "作家" not in servant.aliases
    tools._derive_bible_rows(state, source="reconcile")
    servant = state.bible[SERVANT]
    aliases = {alias.casefold() for alias in servant.aliases}
    assert aliases.isdisjoint({item.casefold() for item in LETTER_READER_ALIASES})
    assert "about 41 years old" not in (servant.face_lock or "").casefold()
    assert tools._source_age(state, SERVANT, servant, None, tools._named_ages(state)) != 41
    novelist = state.bible[NOVELIST]
    assert "about 41 years old" in (novelist.face_lock or "").casefold()


def test_clock_face_numerals_are_not_readable_text_defects(tmp_path):
    state = _bible_state(tmp_path)
    action = "the novelist glances at the station wall clock above the platform"
    panel = _grounded_panel(
        state,
        panel_id="p1a",
        action=action,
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
        setting="a railway station hall with a wall clock",
        source="他看了一眼日期，在火车站买了一份报纸。",
        shot="wide",
        role="establishing",
    )
    tools.ensure_shot(state, panel)
    judge = _Judge(
        people=[
            dict(
                name=NOVELIST,
                apparent_stage="adult",
                apparent_age=41,
                action=action,
                outfit="a dark wool overcoat over a white shirt",
                face="a dark-haired adult man",
                hair="dark hair",
            )
        ],
        review={"visible_action": action, "note": "clock face numbers 12 and 1-11"},
        inspection={
            "readable_text": ["12", "1-11"],
            "defects": ["clock face numbers 12 and 1-11"],
        },
    )
    art = _draw(state, judge, "p1a")
    joined = " ".join(art.issues or []).casefold()
    assert "readable text in unlettered art" not in joined
    assert not art.review_checks.get("readable_text")

    roman = _Judge(
        people=judge.people,
        review={"visible_action": action, "note": "clock numerals I-XII"},
        inspection={
            "readable_text": ["XII"],
            "defects": ["clock face Roman numerals I-XII"],
        },
    )
    roman_art = _draw(state, roman, "p1a")
    roman_joined = " ".join(roman_art.issues or []).casefold()
    assert "readable text in unlettered art" not in roman_joined

    headline_state = _bible_state(tmp_path)
    headline_panel = _grounded_panel(
        headline_state,
        panel_id="p1a",
        action=action,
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
        setting="a railway station hall with a wall clock",
        source="他看了一眼日期，在火车站买了一份报纸。",
        shot="wide",
        role="establishing",
    )
    tools.ensure_shot(headline_state, headline_panel)
    headline = _Judge(
        people=judge.people,
        review={"visible_action": action},
        inspection={"readable_text": ["VIENNA"], "defects": ["readable text VIENNA"]},
    )
    headline_art = _draw(headline_state, headline, "p1a")
    assert "readable text in unlettered art" in " ".join(headline_art.issues or []).casefold()


def test_child_function_clamps_adult_stage_unless_adult_age_evidence(tmp_path):
    state = _bible_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1d",
        action="the dead boy lies on the narrow child's bed in a white shirt",
        characters=[f"{BOY}@adult", f"{NARRATOR}@adult"],
        people={
            BOY: PanelPerson(
                timeline="present",
                label=BOY,
                gender="male",
                stage="adult",
            ),
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
                age=41,
            ),
        },
        timeline="present",
        setting="the narrator's room",
        source="我的儿子昨天死了。这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上",
    )
    shot = tools.ensure_shot(state, panel)
    assert BOY in shot.people
    assert shot.people[BOY].stage == "child"
    assert (panel.resolved_cast or {})[BOY].stage == "child"
    prompt = tools.panel_prompt(state, panel).casefold()
    boy_slice = prompt.split("person b")[-1][:240] if "person b" in prompt else prompt
    assert "stage: child" in prompt
    assert "stage: adult" not in boy_slice or shot.people[NARRATOR].stage == "adult"


def test_promoted_classmate_in_resolved_cast_is_not_extra_person(tmp_path):
    state = _bible_state(tmp_path)
    action = "写信的女人和女同学站在大门口闲聊"
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_c",
        action=action,
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
            )
        },
        timeline="past",
        setting="the apartment gate",
        source="那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。",
    )
    shot = tools.ensure_shot(state, panel)
    assert CLASSMATE in shot.people
    assert CLASSMATE in (panel.resolved_cast or {})
    planned = {(raw or "").split("@", 1)[0] for raw in panel.characters}
    assert CLASSMATE in planned
    prompt = tools.panel_prompt(state, panel)
    assert "person b" in prompt.casefold()
    judge = _Judge(
        people=[
            dict(
                name=NARRATOR,
                apparent_stage="teen",
                apparent_age=13,
                action=action,
                outfit=TEEN_OUTFIT,
                face=TEEN_FACE,
                hair=TEEN_HAIR,
            ),
            dict(
                name=CLASSMATE,
                apparent_stage="teen",
                apparent_age=13,
                action=action,
                outfit="simple period dress",
                face="teen classmate",
                hair="dark hair",
            ),
        ],
        review={
            "visible_action": action,
            "extra_person": True,
            "note": "extra person 女同学 is not in plan_chars",
        },
    )
    art = _draw(state, judge, "ch2_p1_c")
    joined = " ".join(art.issues or []).casefold()
    assert "unconfirmed cast" not in joined
    assert "extra_person" not in joined
    assert art.review_checks.get("extra_person") is not True
