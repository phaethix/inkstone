"""Round 26 export blockers from the live 2-chapter E2E.

Chinese vague sport/casual wardrobe bypassed historical sanitization, Ch2
``p02a`` stalled on ``period == "other"`` during gap repair, and the age-13
girl was rejected when the reviewer labelled the same tween as child vs teen.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.chapters import chapter_slice
from core.agent.panel_review import VisiblePerson, appearance_conflict, subject_issues
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.comic.visual_bible import (
    classify_era,
    outfit_has_modern_tokens,
    outfit_has_vague_historical_tokens,
    outfit_violates_era,
    repair_outfit_lock,
)
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

BOOK = Path("examples/letter-from-an-unknown-woman.txt")
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition. Period-accurate early-1910s "
    "Viennese wardrobe."
)
FORBIDDEN = [
    "modern sportswear or athleisure (no sneakers, hoodies, or tracksuits)",
    "any post-1920s garment",
    "Chinese or East-Asian costume (era is strictly Central European)",
]
WRITER = "作家"
SPORT_CN = "一身迷人的运动服, 帽子拿在手里"
CASUAL_CN = "休闲装"
HOODIE_CN = "卫衣"
PERIOD_CN = "黑色燕尾服与马甲"
CHINESE_MODERN = (
    "运动服",
    "运动装",
    "休闲服",
    "休闲装",
    "卫衣",
    "连帽衫",
    "运动裤",
    "牛仔裤",
    "T恤",
    "球鞋",
    "运动鞋",
)
PERIOD_GARMENTS = (
    "jacket",
    "waistcoat",
    "shirt",
    "trousers",
    "coat",
    "tweed",
    "wool",
    "suit",
    "tie",
    "cravat",
    "dress",
    "gown",
    "燕尾服",
    "马甲",
    "西装",
    "大衣",
    "礼服",
)
GIRL = "十三岁少女"
NARRATOR = "陌生女人"
WIDOW_DAUGHTER = "会计员寡妇之女"
NOVELIST = "作家"
DOOR = "你下了车想走进门去，我情不自禁地给你把门打开，这样我就挡了你的道，我俩差点撞在一起。"
GIRL_SPAN = "我情不自禁地给你把门打开"
MAN_SPAN = "你下了车想走进门去"


def _chapter2() -> str:
    return chapter_slice(BOOK.read_text(encoding="utf-8"), 1).text


def test_historical_chinese_sport_and_casual_wardrobe_is_rewritten():
    assert classify_era(ERA, STYLE) == "historical"
    for outfit in (SPORT_CN, CASUAL_CN, HOODIE_CN, "休闲服", "运动装", "连帽衫", "牛仔裤"):
        assert outfit_has_modern_tokens(outfit) or outfit_has_vague_historical_tokens(outfit)
        assert outfit_violates_era(outfit, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN)
        repaired = repair_outfit_lock(
            outfit,
            era=ERA,
            style_guide=STYLE,
            canonical_name=WRITER,
            gender="male",
        )
        assert repaired != outfit
        lowered = repaired.casefold()
        assert all(token not in repaired for token in CHINESE_MODERN)
        assert any(garment in lowered or garment in repaired for garment in PERIOD_GARMENTS)
        assert not outfit_violates_era(repaired, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN)

    untouched = repair_outfit_lock(
        PERIOD_CN,
        era=ERA,
        style_guide=STYLE,
        canonical_name=WRITER,
        gender="male",
    )
    assert untouched == PERIOD_CN
    assert not outfit_has_modern_tokens(PERIOD_CN)
    assert not outfit_has_vague_historical_tokens(PERIOD_CN)
    assert not outfit_violates_era(PERIOD_CN, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN)

    state = AgentState(
        out_dir="/tmp/round26-wardrobe",
        source_text="维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                face_lock="about 41 years old, a dark-haired adult man",
                outfit_lock=SPORT_CN,
                stage_outfits={"adult@present": SPORT_CN},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    locked = state.bible[WRITER].outfit_lock
    staged = state.bible[WRITER].stage_outfits["adult@present"]
    for value in (locked, staged):
        assert all(token not in value for token in CHINESE_MODERN)
        assert any(garment in value.casefold() or garment in value for garment in PERIOD_GARMENTS)


def _door_state(tmp_path) -> AgentState:
    source = _chapter2()
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        era=ERA,
        style_guide=STYLE,
        chat_budget=40,
        image_budget=8,
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="child narrator",
                narrative_function="child",
                face_lock="a dark-haired 13-year-old girl",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                face_lock="about 41 years old, a dark-haired adult man",
            ),
        },
        characters=[
            CharacterAsset(name=GIRL, role="child narrator"),
            CharacterAsset(name=NOVELIST, role="letter reader"),
        ],
        chapters=[ChapterRef(index=1, heading="第二章", text=source, read=True, chars=len(source))],
    )


def _p02a() -> PagePanelSpec:
    return PagePanelSpec(
        panel_id="p02a",
        action="The girl opens the building door and nearly collides with the man.",
        shot="medium",
        characters=[f"{GIRL}@teen", f"{NOVELIST}@adult"],
    )


class PeriodCast:
    """Stage the Ch2 door beat with a period-other life tag."""

    def __init__(self, *, first_life: str, repair_life: str):
        self.first_life = first_life
        self.repair_life = repair_life
        self.repairing = False

    def _life_mode(self) -> str:
        return self.repair_life if self.repairing else self.first_life

    def _life_rows(self, at: int, age: int | None, stage: str) -> list[dict]:
        mode = self._life_mode()
        timeline = "past"
        period = "other" if mode == "other" else "depicted"
        return [dict(at=at, timeline=timeline, period=period, age=age, stage=stage)]

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        rows = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                row = dict(
                    first=11,
                    last=11,
                    timeline="past",
                    binding={"subjects": [{"name": GIRL}, {"name": NOVELIST}]},
                )
            elif step == "stage_shots":
                at = panel["moment_ids"][0]
                row = {
                    "people": [
                        dict(
                            name=GIRL,
                            seen=at,
                            life=self._life_rows(at, 13, "teen"),
                            blocking=[dict(at=at, span=GIRL_SPAN)],
                        ),
                        dict(
                            name=NOVELIST,
                            seen=at,
                            life=self._life_rows(at, None, "adult"),
                            blocking=[dict(at=at, span=MAN_SPAN)],
                        ),
                    ]
                }
            else:
                assert step == "describe_shots"
                row = {"facts": []}
            rows.append(dict(panel_id=key, **row))
        return {"shots": rows}


def _publish(state: AgentState, panel: PagePanelSpec) -> None:
    ready = PagePanelSpec(
        panel_id="p1n1",
        action="The girl watches the doorway.",
        shot="wide",
        characters=[GIRL],
    )
    ready.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_ids=[9],
        action=ready.action,
        source_beat="那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。",
    )
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", panels=[ready, panel])],
    )
    state.panels = [
        PanelArt(
            panel_id="p1n1",
            page_id="p1",
            path="p1n1.png",
            consistent=True,
            reviewed_shot="kept",
        )
    ]


def test_p02a_first_pass_period_other_still_blocks(tmp_path):
    state = _door_state(tmp_path)
    panel = _p02a()
    reader = PeriodCast(first_life="other", repair_life="depicted")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and not shot.complete
    assert "another period" in (shot.disagreement or "")
    assert not shot.people


def test_p02a_gap_repair_recovers_period_other_and_keeps_staged_subjects(tmp_path):
    state = _door_state(tmp_path)
    panel = _p02a()
    reader = PeriodCast(first_life="other", repair_life="other")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and not shot.complete
    assert "another period" in (shot.disagreement or "")
    _publish(state, panel)
    reader.repairing = True
    result = asyncio.run(
        tools.execute(state, tools.Decision(action="plan_pages"), CountingChat(reader, state), None)
    )
    repaired = next(
        item.shot_decision for item in state.pages.pages[0].panels if item.panel_id == "p02a"
    )
    assert repaired is not None and repaired.complete, result
    assert "another period" not in (repaired.disagreement or "")
    assert "repair exhausted" not in result
    girl = repaired.people.get(GIRL)
    man = repaired.people.get(NOVELIST)
    assert girl is not None and man is not None
    staged = {subject.name for subject in (repaired.binding.subjects if repaired.binding else [])}
    assert GIRL in staged and NOVELIST in staged


def _tween_person(*, stage: str, age: int | None, label: str = GIRL) -> PanelPerson:
    return PanelPerson(timeline="past", label=label, stage=stage, age=age, gender="female")


def test_age_13_child_and_teen_labels_do_not_contradict_the_shot():
    child_view = VisiblePerson(name=GIRL, apparent_stage="child", apparent_age=13)
    teen_view = VisiblePerson(name=GIRL, apparent_stage="teen", apparent_age=13)
    adult_view = VisiblePerson(name=GIRL, apparent_stage="adult", apparent_age=28)
    elder_view = VisiblePerson(name=GIRL, apparent_stage="elder", apparent_age=70)

    for stage in ("child", "teen"):
        person = _tween_person(stage=stage, age=13)
        assert appearance_conflict(person, child_view) == ""
        assert appearance_conflict(person, teen_view) == ""
        assert appearance_conflict(person, adult_view) == "stage"
        assert appearance_conflict(person, elder_view) == "stage"

        named = _tween_person(stage=stage, age=None, label="十三岁少女")
        assert appearance_conflict(named, child_view) == ""
        assert appearance_conflict(named, teen_view) == ""
        assert appearance_conflict(named, adult_view) == "stage"

        english = _tween_person(stage=stage, age=None, label="the thirteen-year-old girl")
        assert appearance_conflict(english, child_view) == ""
        assert appearance_conflict(english, teen_view) == ""

        issues, _missing = subject_issues(
            "十三岁少女 looks like a teen girl in a dark school dress",
            [teen_view if stage == "child" else child_view],
            {GIRL: person},
            {GIRL.casefold(): GIRL},
            "The 13-year-old girl stands in the doorway, face visible.",
            [],
        )
        assert not any("visible stage contradicts" in issue for issue in issues)

    adult = PanelPerson(timeline="present", label=NARRATOR, stage="adult", age=41)
    assert appearance_conflict(adult, child_view) == "stage"
    child = PanelPerson(timeline="past", label="a small child", stage="child", age=8)
    adult_for_child = VisiblePerson(name="a small child", apparent_stage="adult", apparent_age=30)
    assert appearance_conflict(child, adult_for_child) == "stage"


def test_stage_faces_drop_clothing_and_alias_rows_do_not_duplicate(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=_chapter2(),
        era=ERA,
        style_guide=STYLE,
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                aliases=[GIRL],
                face_lock="a quiet adult woman writing a long letter",
                stage_faces={"teen@past": "dark-haired girl, square patch on a dark school dress"},
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="13-year-old narrator",
                narrative_function="child",
                face_lock="a dark-haired girl",
                stage_faces={"teen@past": "dark-haired girl with a white collar"},
            ),
            WIDOW_DAUGHTER: BibleCharacter(
                name=WIDOW_DAUGHTER,
                gender="female",
                role="the widow's daughter",
                narrative_function="child",
                face_lock="a thin girl",
            ),
        },
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer", aliases=[GIRL]),
            CharacterAsset(name=GIRL, role="13-year-old narrator"),
            CharacterAsset(name=WIDOW_DAUGHTER, role="the widow's daughter"),
        ],
    )
    tools._sanitize_bible_looks(state)

    narrator = state.bible[NARRATOR]
    girl = state.bible.get(GIRL)
    # Adult narrator and the age-13 girl stay distinct rows, without a shared alias.
    assert girl is not None
    assert GIRL not in narrator.aliases
    face_blob = " ".join(
        [*(narrator.stage_faces or {}).values(), *(girl.stage_faces or {}).values()]
    ).casefold()
    assert "square patch" not in face_blob
    assert "dress" not in face_blob
    assert "collar" not in face_blob
    assert "dark-haired" in face_blob
    assert WIDOW_DAUGHTER in state.bible
    assert WIDOW_DAUGHTER not in narrator.aliases
