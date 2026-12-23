"""Round 29 stage, prompt, and cast fixes from the live 2-chapter E2E.

``ch1-001-p2-2`` restaged a planned ``@child`` as a present adult, Chapter 2
prompts pasted raw Chinese blocking and blank-paper boilerplate, ``作家``
duplicated or dropped the novelist ``R``, and unprofiled ``女同学`` had no
gender or youth cues.
"""

from __future__ import annotations

import re

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

SON = "写信女人的儿子"
GIRL = "十三岁的女孩"
NOVELIST = "R"
WRITER_ALIAS = "作家"
CLASSMATE = "女同学"
DEAD_SON = "The boy lies still on the child's bed in a white shirt."
DEAD_SON_SOURCE = (
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "他的双手也给合拢来，搁在他的白衬衫上面。"
)
DOOR_ACTION = "The girl opens the door as the writer steps down from the car."
DOOR_SOURCE = "你下了车想走进门去，我情不自禁地给你把门打开，这样我就挡了你的道。"
WALK_SETTING = "我跟一个女同学去散了一会儿步"
WALK_SOURCE = "那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。"
SPEAK_ACTION = (
    "The writer speaks to the girl; a few indecipherable dark marks floating near his mouth."
)
CJK_RE = re.compile(r"[\u3400-\u9fff]")


def _son_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=DEAD_SON_SOURCE,
        require_grounding=True,
        characters=[CharacterAsset(name=SON, role="the writer's son")],
        bible={
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the writer's son",
                narrative_function="child",
                face_lock="a small boy",
                outfit_lock="a brown child's coat with dark shorts",
                stage_faces={"child@past": "a small boy's face"},
                stage_hair={"child@past": "short dark hair"},
                stage_outfits={"child@past": "white shirt"},
            )
        },
    )


def _grounded_panel(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    timeline: str,
    setting: str = "",
    source: str = "",
    blank_paper: bool = False,
) -> PagePanelSpec:
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot="medium",
        timeline=timeline,
        setting_ref=setting,
        source_beat=source or action,
        characters=characters,
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=action,
        setting=setting,
        source_beat=panel.source_beat,
        blank_paper=blank_paper,
        people=people,
    )
    shot.inputs = grounding.fingerprint(state, panel, shot)
    panel.shot_decision = shot
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p", timeline=timeline, panels=[panel])],
    )
    return panel


def test_present_child_tag_stays_child_and_uses_stage_outfit(tmp_path):
    state = _son_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1-001-p2-2",
        action=DEAD_SON,
        characters=[f"{SON}@child"],
        timeline="present",
        setting="a dim bedroom with a child's bed",
        source=DEAD_SON_SOURCE,
        people={
            SON: PanelPerson(
                timeline="present",
                label=SON,
                gender="male",
                stage="adult",
                age=25,
                outfit="",
            )
        },
    )
    tools.ensure_shot(state, panel)
    person = panel.shot_decision.people[SON]
    assert person.stage == "child"
    assert person.age is None or person.age < 13
    prompt = tools.panel_prompt(state, panel)
    assert "stage: child" in prompt
    assert "stage: adult" not in prompt
    assert "white shirt" in prompt
    assert "brown child's coat" not in prompt
    review = tools._review_person(state, SON, person, panel.shot_decision)
    assert review.outfit == "white shirt"
    issues = tools._look_lock_issues(
        state,
        panel.shot_decision,
        [VisiblePerson(name=SON, outfit="white shirt", hair="short dark hair")],
    )
    assert issues == []
    resolved = panel.resolved_cast or panel.shot_decision.people
    assert resolved[SON].stage == "child"


def _novelist_state(tmp_path, source: str) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        characters=[
            CharacterAsset(name=GIRL, role="13-year-old narrator"),
            CharacterAsset(name=NOVELIST, role="novelist"),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="13-year-old narrator",
                narrative_function="child",
                face_lock="a dark-haired teen girl",
                stage_faces={"teen@past": "a dark-haired teen girl"},
                stage_outfits={"teen@past": "a school dress"},
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="about 41 years old, a dark-haired man",
                stage_faces={
                    "adult@present": "about 41 years old, a dark-haired man",
                    "adult@past": "a young dark-haired man",
                },
                stage_outfits={"adult@past": "a tailored suit", "adult@present": "a dark suit"},
            ),
        },
    )


def test_chinese_blocking_and_blank_paper_stay_out_of_door_prompt(tmp_path):
    state = _novelist_state(tmp_path, DOOR_SOURCE)
    action = f"person A: 给你把门打开, 挡了你的道; {NOVELIST}: 下了车, 想走进门去"
    panel = _grounded_panel(
        state,
        panel_id="p01_n03",
        action=action,
        characters=[f"{GIRL}@teen", NOVELIST],
        timeline="past",
        setting="apartment doorway and street",
        source=DOOR_SOURCE,
        blank_paper=True,
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
                outfit="a tailored suit",
            ),
        },
    )
    prompt = tools.panel_prompt(state, panel)
    assert "给你把门打开" not in prompt
    assert "挡了你的道" not in prompt
    assert "下了车" not in prompt
    assert "想走进门去" not in prompt
    assert CJK_RE.search(prompt) is None
    assert "completely blank, unmarked paper" not in prompt
    assert tools._blank_paper_mode(panel) is False


def test_chinese_setting_does_not_embed_person_tags(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=WALK_SOURCE,
        require_grounding=True,
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="narrator",
                face_lock="a teen girl",
                stage_outfits={"teen@past": "a school dress"},
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p02_n01",
        action="The girl walks with a classmate.",
        characters=[f"{GIRL}@teen", CLASSMATE],
        timeline="past",
        setting=WALK_SETTING,
        source=WALK_SOURCE,
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            ),
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="unknown",
                stage="teen",
            ),
        },
    )
    prompt = tools.panel_prompt(state, panel)
    assert "我跟一个person" not in prompt
    assert "person B去散" not in prompt
    assert CJK_RE.search(prompt) is None


def test_novelist_alias_dedupes_and_stays_in_younger_past_cast(tmp_path):
    state = _novelist_state(tmp_path, DOOR_SOURCE)
    duplicate = _grounded_panel(
        state,
        panel_id="p01_n02",
        action="The writer stands in a suit. The girl watches.",
        characters=[NOVELIST, WRITER_ALIAS, f"{GIRL}@teen"],
        timeline="past",
        setting="doorway",
        source=DOOR_SOURCE,
        people={
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
                face="about 41 years old, a dark-haired man",
                outfit="a tailored suit",
            ),
            WRITER_ALIAS: PanelPerson(
                timeline="past",
                label=WRITER_ALIAS,
                gender="male",
                stage="adult",
                age=25,
                face="about 41 years old, a dark-haired man",
                outfit="a tailored suit",
            ),
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            ),
        },
    )
    tools.ensure_shot(state, duplicate)
    names = list((duplicate.resolved_cast or duplicate.shot_decision.people).keys())
    assert names.count(NOVELIST) == 1
    assert WRITER_ALIAS not in names
    prompt = tools.panel_prompt(state, duplicate)
    assert prompt.casefold().count("identity:") == 2
    assert "about 41 years old" not in prompt

    dropped = _grounded_panel(
        state,
        panel_id="p01_n04",
        action=SPEAK_ACTION,
        characters=[f"{GIRL}@13", f"{WRITER_ALIAS}@25"],
        timeline="past",
        setting="hallway",
        source=DOOR_SOURCE,
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            )
        },
    )
    tools.ensure_shot(state, dropped)
    cast = dropped.resolved_cast or dropped.shot_decision.people
    assert NOVELIST in cast or WRITER_ALIAS in cast
    writer = cast.get(NOVELIST) or cast.get(WRITER_ALIAS)
    assert writer is not None
    assert writer.age in {None, 25} or writer.age < 30
    prompt = tools.panel_prompt(state, dropped)
    assert "the only people in the image are: person A." not in prompt
    assert "person A, person B" in prompt
    assert "indecipherable dark marks" not in prompt.casefold()
    assert "about 41 years old" not in prompt
    assert "about 25 years old" in prompt or "stage: adult" in prompt


def test_unprofiled_classmate_gets_gender_and_youth_cues(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=WALK_SOURCE,
        require_grounding=True,
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="narrator",
                face_lock="a teen girl",
                stage_outfits={"teen@past": "a school dress"},
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p02_n01",
        action="Two teen girls stand at the gate.",
        characters=[f"{GIRL}@teen", CLASSMATE],
        timeline="past",
        setting="the apartment gate",
        source=WALK_SOURCE,
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            ),
            CLASSMATE: PanelPerson(
                timeline="past",
                label=CLASSMATE,
                gender="unknown",
                stage="teen",
            ),
        },
    )
    tools.ensure_shot(state, panel)
    classmate = (panel.resolved_cast or panel.shot_decision.people)[CLASSMATE]
    assert classmate.gender == "female"
    prompt = tools.panel_prompt(state, panel)
    identity = next(line for line in prompt.split(". ") if line.startswith("identity: person B"))
    lowered = identity.casefold()
    assert "gender: female" in lowered
    assert "stage: teen" in lowered
    assert any(token in lowered for token in ("schoolgirl", "13-year-old", "youth", "petite"))
