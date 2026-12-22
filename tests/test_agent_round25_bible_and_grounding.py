"""Round 25 Visual Bible merge, wardrobe, and timeline-grounding guards.

Live 2-chapter E2E on ``letter-from-an-unknown-woman`` absorbed the male
novelist into the age-13 girl, stamped the child row with the adult age of 41,
left a vague ``sport outfit`` lock that drew modern hoodies, and stalled Ch2
``p1n3`` on a missing-life then different-timeline citation.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.chapters import chapter_slice
from core.agent.gates import apply_merge, bible_row
from core.agent.state import AgentState, AliasCandidate, BibleCharacter, ChapterRef, PanelArt
from core.comic.visual_bible import (
    classify_era,
    outfit_has_modern_tokens,
    outfit_violates_era,
    repair_outfit_lock,
)
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    CharacterStage,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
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
NOVELIST = "Famous novelist"
NARRATOR = "Narrating unknown woman"
GIRL = "Narrating unknown woman (age 13)"
CH2_NOVELIST = "Novelist (the beloved)"
CH2_GIRL = "Narrating girl (letter-writer)"
SPORT_OUTFIT = "charming sport outfit, casual early-1910s Vienna clothing"
MALE_STAGE_OUTFIT = "well-kept tailored jacket with trousers, necktie (multiple neckties noted)"
GIRL_FACE = "shy, timid girl standing behind moving books"
NOVELIST_FACE = "about 41 years old, a dark-haired adult man"
CHILD_BLEED_FACE = "about 41 years old, shy timid girl"
DOOR = "你下了车想走进门去，我情不自禁地给你把门打开，这样我就挡了你的道，我俩差点撞在一起。"
GIRL_SPAN = "我情不自禁地给你把门打开"
MAN_SPAN = "你下了车想走进门去"
MODERN_TRIGGERS = (
    "sport outfit",
    "sportswear",
    "athletic",
    "casual clothing",
    "casual outfit",
    "casual early",
    "hoodie",
    "sweatpant",
    "athleisure",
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
)


def _chapter2() -> str:
    return chapter_slice(BOOK.read_text(encoding="utf-8"), 1).text


def _shared(parent: Path) -> dict:
    return json.loads((parent / "visual_bible.json").read_text(encoding="utf-8"))


def _row_for(bible: dict, *names: str) -> dict:
    for name in names:
        if name in bible:
            return bible[name]
        for row in bible.values():
            aliases = row.get("aliases") or []
            if name == row.get("name") or name in aliases:
                return row
    raise AssertionError(f"no bible row for {names}")


def _ch1_bible() -> dict[str, BibleCharacter]:
    return {
        NOVELIST: BibleCharacter(
            name=NOVELIST,
            gender="male",
            role="letter reader",
            narrative_function="letter_reader",
            aliases=["r·"],
            face_lock=NOVELIST_FACE,
            outfit_lock="a tailored wool three-piece suit with a waistcoat",
            identity_line=f"identity: {NOVELIST} (male, letter_reader)",
        ),
        NARRATOR: BibleCharacter(
            name=NARRATOR,
            gender="female",
            role="letter writer",
            narrative_function="letter_writer",
            face_lock="a quiet adult woman writing a long letter",
            outfit_lock="a modest long dark period dress",
            identity_line=f"identity: {NARRATOR} (female, letter_writer)",
        ),
        GIRL: BibleCharacter(
            name=GIRL,
            gender="female",
            role="child narrator",
            narrative_function="child",
            aliases=["the thin small daughter"],
            face_lock=GIRL_FACE,
            outfit_lock="plain modest early-1910s children's clothing",
            identity_line=f"identity: {GIRL} (female, child)",
        ),
    }


def _ch2_state(parent: Path) -> AgentState:
    chapter = parent / "chapters" / "chapter_0001"
    chapter.mkdir(parents=True, exist_ok=True)
    source = _chapter2()
    state = AgentState(
        out_dir=str(chapter),
        source_text=source,
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible=_ch1_bible(),
        characters=[
            CharacterAsset(name=NOVELIST, role="letter reader"),
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=GIRL, role="child narrator"),
        ],
        established_bible_names=[NOVELIST, NARRATOR, GIRL],
    )
    tools.persist_shared_bible(state, parent)
    later = AgentState(
        out_dir=str(chapter),
        source_text=source,
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
    )
    tools.seed_shared_bible(later, parent)
    if GIRL not in later.bible:
        later.bible.update(_ch1_bible())
    later.characters = [
        CharacterAsset(name=CH2_NOVELIST, role="Distinct male love interest"),
        CharacterAsset(name=CH2_GIRL, role="letter-writer as a girl"),
        CharacterAsset(name=GIRL, role="child narrator"),
    ]
    return later


def test_novelist_must_not_merge_into_the_age_13_girl(tmp_path):
    parent = tmp_path / "book-out"
    state = _ch2_state(parent)
    girl = state.bible[GIRL]
    girl_function = girl.narrative_function
    girl_outfits = dict(girl.stage_outfits)

    unknown = state.model_copy(deep=True)
    unknown.characters = [card for card in unknown.characters if card.name != CH2_NOVELIST]
    assert apply_merge(unknown, CH2_NOVELIST, GIRL) is False
    assert CH2_NOVELIST not in unknown.bible[GIRL].aliases

    assert apply_merge(state, CH2_NOVELIST, GIRL) is False
    girl = state.bible[GIRL]
    assert CH2_NOVELIST not in girl.aliases
    assert girl.gender == "female"
    assert girl.narrative_function == girl_function == "child"
    assert girl.stage_outfits == girl_outfits

    state.alias_candidates.append(
        AliasCandidate(
            alias=CH2_NOVELIST,
            canonical=GIRL,
            reason="Distinct male love interest; never merge with letter_writer or mother.",
            decision="keep",
        )
    )
    assert apply_merge(state, CH2_NOVELIST, GIRL) is False

    resolved = bible_row(state, CH2_NOVELIST)
    assert resolved is None or resolved.name != GIRL
    if resolved is not None:
        assert resolved.gender == "male"
        assert resolved.narrative_function in {"letter_reader", "love_interest", "protagonist"}

    canon = CharacterCanon(
        canonical_name=CH2_NOVELIST,
        aliases=[CH2_NOVELIST],
        role="Distinct male love interest; never merge with letter_writer or mother.",
        gender="male",
        narrative_function="love_interest",
        face_lock="a young adult man with a lively face",
        stages=[
            CharacterStage(
                stage="adult",
                timeline="present",
                outfit_lock=MALE_STAGE_OUTFIT,
            )
        ],
    )
    tools._apply_recon_stages(state, [canon])
    girl = state.bible[GIRL]
    assert girl.narrative_function == "child"
    assert girl.gender == "female"
    assert CH2_NOVELIST not in girl.aliases
    assert MALE_STAGE_OUTFIT not in girl.stage_outfits.values()
    assert (
        "adult@present" not in girl.stage_outfits
        or girl.stage_outfits.get("adult@present") != MALE_STAGE_OUTFIT
    )

    tools.persist_shared_bible(state, parent)
    shared = _shared(parent)["bible"]
    girl_row = _row_for(shared, GIRL)
    assert girl_row["narrative_function"] == "child"
    assert girl_row["gender"] == "female"
    assert CH2_NOVELIST not in (girl_row.get("aliases") or [])
    assert MALE_STAGE_OUTFIT not in (girl_row.get("stage_outfits") or {}).values()
    novelist_row = _row_for(shared, NOVELIST, CH2_NOVELIST)
    assert novelist_row["gender"] == "male"
    assert novelist_row["name"] != GIRL


def test_ch2_novelist_matches_the_male_novelist_row_not_a_female_row(tmp_path):
    parent = tmp_path / "book-out"
    state = _ch2_state(parent)
    tools._reuse_established_cast(state)
    names = {character.name for character in state.characters}
    assert GIRL in names or CH2_GIRL in names
    novelist = next(
        character
        for character in state.characters
        if character.name in {NOVELIST, CH2_NOVELIST}
        or "novelist" in character.name.casefold()
        or "love interest" in (character.role or "").casefold()
    )
    assert novelist.name != GIRL
    match = tools._matching_bible_character(
        state.bible,
        CH2_NOVELIST,
        role="Distinct male love interest",
        gender="male",
        narrative_function="love_interest",
    )
    assert match is not None
    assert match.name == NOVELIST
    assert match.gender == "male"


def test_age_13_child_row_must_not_keep_an_adult_age_in_face_lock(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=_chapter2(),
        era=ERA,
        style_guide=STYLE,
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="child narrator",
                narrative_function="child",
                aliases=["the thin small daughter"],
                face_lock=CHILD_BLEED_FACE,
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                face_lock=NOVELIST_FACE,
            ),
        },
        characters=[
            CharacterAsset(name=GIRL, role="child narrator", l1_prompt=CHILD_BLEED_FACE),
            CharacterAsset(name=NOVELIST, role="letter reader", l1_prompt=NOVELIST_FACE),
        ],
    )
    tools._sanitize_bible_looks(state)
    child = state.bible[GIRL]
    assert "41" not in child.face_lock
    assert "years old" not in child.face_lock.casefold()
    assert "shy" in child.face_lock.casefold() or "girl" in child.face_lock.casefold()
    assert "41" in state.bible[NOVELIST].face_lock

    tools._derive_bible_rows(state)
    child = state.bible[GIRL]
    assert child.narrative_function == "child"
    assert "41" not in child.face_lock
    assert "about 41 years old" not in child.face_lock.casefold()


def test_historical_sport_outfit_is_rewritten_to_concrete_period_garments():
    assert classify_era(ERA, STYLE) == "historical"
    assert outfit_has_modern_tokens(SPORT_OUTFIT) or outfit_violates_era(
        SPORT_OUTFIT, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN
    )
    repaired = repair_outfit_lock(
        SPORT_OUTFIT,
        era=ERA,
        style_guide=STYLE,
        canonical_name=NOVELIST,
        gender="male",
    )
    lowered = repaired.casefold()
    assert repaired != SPORT_OUTFIT
    assert all(trigger not in lowered for trigger in MODERN_TRIGGERS)
    assert any(garment in lowered for garment in PERIOD_GARMENTS)
    assert not outfit_violates_era(repaired, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN)

    state = AgentState(
        out_dir="/tmp/round25-wardrobe",
        source_text="维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                face_lock=NOVELIST_FACE,
                outfit_lock=SPORT_OUTFIT,
            )
        },
    )
    tools._sanitize_bible_looks(state)
    locked = state.bible[NOVELIST].outfit_lock.casefold()
    assert all(trigger not in locked for trigger in MODERN_TRIGGERS)
    assert any(garment in locked for garment in PERIOD_GARMENTS)


def test_established_era_forbidden_wardrobe_does_not_drift(tmp_path):
    parent = tmp_path / "book-out"
    chapter = parent / "chapters" / "chapter_0000"
    chapter.mkdir(parents=True)
    first = AgentState(
        out_dir=str(chapter),
        source_text="第一章\n维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible=_ch1_bible(),
        characters=[CharacterAsset(name=NOVELIST, role="letter reader")],
    )
    tools.persist_shared_bible(first, parent)
    later = AgentState(
        out_dir=str(parent / "chapters" / "chapter_0001"),
        source_text=_chapter2(),
        era="contemporary casual 2020s streetwear",
        style_guide="modern athleisure",
        era_forbidden_wardrobe=["sneakers optional"],
    )
    tools.seed_shared_bible(later, parent)
    tools._keep_established_book_locks(later)
    assert later.era == ERA
    for item in FORBIDDEN:
        assert item in later.era_forbidden_wardrobe
    tools.persist_shared_bible(
        AgentState(
            out_dir=str(parent / "chapters" / "chapter_0001"),
            source_text=_chapter2(),
            era=later.era,
            style_guide=later.style_guide,
            era_forbidden_wardrobe=list(later.era_forbidden_wardrobe),
            bible=later.bible or _ch1_bible(),
        ),
        parent,
    )
    shared = _shared(parent)
    assert shared["era"] == ERA
    for item in FORBIDDEN:
        assert item in shared["era_forbidden_wardrobe"]


def _door_state(tmp_path) -> AgentState:
    source = _chapter2()
    state = AgentState(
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
                aliases=[CH2_GIRL, "the thin small daughter"],
                face_lock=GIRL_FACE,
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                aliases=[CH2_NOVELIST, "r·"],
                face_lock=NOVELIST_FACE,
            ),
        },
        characters=[
            CharacterAsset(name=GIRL, role="child narrator", aliases=[CH2_GIRL]),
            CharacterAsset(name=NOVELIST, role="letter reader", aliases=[CH2_NOVELIST]),
        ],
        chapters=[ChapterRef(index=1, heading="第二章", text=source, read=True, chars=len(source))],
    )
    return state


def _p1n3() -> PagePanelSpec:
    return PagePanelSpec(
        panel_id="p1n3",
        action="The girl opens the building door and nearly collides with the man.",
        shot="medium",
        characters=[f"{GIRL}@teen", f"{NOVELIST}@adult"],
    )


class DoorCast:
    """Stage the Ch2 door beat with the live missing-life then timeline tags."""

    def __init__(self, *, first_life: str, repair_life: str):
        self.first_life = first_life
        self.repair_life = repair_life
        self.locates = 0
        self.stages = 0
        self.repairing = False

    def _life_mode(self) -> str:
        return self.repair_life if self.repairing else self.first_life

    def _life_rows(self, at: int, age: int | None, stage: str) -> list[dict]:
        mode = self._life_mode()
        if mode == "missing":
            return []
        timeline = "present" if mode == "present" else "past"
        period = "other" if mode == "other" else "depicted"
        return [dict(at=at, timeline=timeline, period=period, age=age, stage=stage)]

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        if step == "locate_shots":
            self.locates += 1
        if step == "stage_shots":
            self.stages += 1
        rows = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                row = dict(
                    first=11,
                    last=11,
                    timeline="past",
                    binding={
                        "subjects": [
                            {"name": CH2_GIRL},
                            {"name": CH2_NOVELIST},
                        ]
                    },
                )
            elif step == "stage_shots":
                at = panel["moment_ids"][0]
                split = (not self.repairing) and self.first_life == "split"
                if split:
                    people = [
                        dict(
                            name=CH2_GIRL,
                            seen=at,
                            life=[],
                            blocking=[dict(at=at, span=GIRL_SPAN)],
                        ),
                        dict(
                            name=GIRL,
                            seen=at,
                            life=self._life_rows(at, 13, "teen")
                            or [
                                dict(
                                    at=at,
                                    timeline="past",
                                    period="depicted",
                                    age=13,
                                    stage="teen",
                                )
                            ],
                            blocking=[dict(at=at, span=GIRL_SPAN)],
                        ),
                        dict(
                            name=CH2_NOVELIST,
                            seen=at,
                            life=[
                                dict(
                                    at=at,
                                    timeline="past",
                                    period="depicted",
                                    age=None,
                                    stage="adult",
                                )
                            ],
                            blocking=[dict(at=at, span=MAN_SPAN)],
                        ),
                    ]
                else:
                    people = [
                        dict(
                            name=CH2_GIRL,
                            seen=at,
                            life=self._life_rows(at, 13, "teen"),
                            blocking=[dict(at=at, span=GIRL_SPAN)],
                        ),
                        dict(
                            name=CH2_NOVELIST,
                            seen=at,
                            life=self._life_rows(at, None, "adult"),
                            blocking=[dict(at=at, span=MAN_SPAN)],
                        ),
                    ]
                row = {"people": people}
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


def test_p1n3_alias_life_rows_are_not_dropped_when_stages_collapse(tmp_path):
    state = _door_state(tmp_path)
    panel = _p1n3()
    reader = DoorCast(first_life="split", repair_life="past")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and shot.complete
    assert shot.source_ids == [11]
    girl = shot.people.get(GIRL) or shot.people.get(CH2_GIRL)
    assert girl is not None
    assert girl.age == 13
    man = shot.people.get(NOVELIST) or shot.people.get(CH2_NOVELIST)
    assert man is not None


def test_p1n3_missing_life_then_timeline_repair_resolves_cleanly(tmp_path):
    state = _door_state(tmp_path)
    panel = _p1n3()
    reader = DoorCast(first_life="missing", repair_life="present")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None
    if shot.complete:
        # A same-pass restage may fill the omitted life rows. The live stall
        # was the later repair, so force the incomplete missing-life handoff.
        shot.complete = False
        shot.people = {}
        shot.disagreement = (
            f"{CH2_GIRL}: missing life entries for [11]; {GIRL}: missing life entries for [11]"
        )
    else:
        assert "missing life entries" in (shot.disagreement or "")
    _publish(state, panel)
    reader.repairing = True
    result = asyncio.run(
        tools.execute(state, tools.Decision(action="plan_pages"), CountingChat(reader, state), None)
    )
    repaired = next(
        item.shot_decision for item in state.pages.pages[0].panels if item.panel_id == "p1n3"
    )
    assert repaired is not None and repaired.complete, result
    assert repaired.source_ids == [11]
    assert "different timeline" not in (repaired.disagreement or "")
    assert "missing life entries" not in (repaired.disagreement or "")
    assert "repair exhausted" not in result
    girl = repaired.people.get(GIRL) or repaired.people.get(CH2_GIRL)
    man = repaired.people.get(NOVELIST) or repaired.people.get(CH2_NOVELIST)
    assert girl is not None and man is not None


def test_p1n3_first_pass_timeline_conflict_still_vetoes_blocking(tmp_path):
    state = _door_state(tmp_path)
    panel = _p1n3()
    reader = DoorCast(first_life="present", repair_life="present")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and not shot.complete
    assert "different timeline" in (shot.disagreement or "")
    assert not shot.people


def test_p1n3_period_other_still_blocks_repair(tmp_path):
    state = _door_state(tmp_path)
    panel = _p1n3()
    reader = DoorCast(first_life="other", repair_life="other")
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and not shot.complete
    _publish(state, panel)
    reader.repairing = True
    asyncio.run(
        tools.execute(state, tools.Decision(action="plan_pages"), CountingChat(reader, state), None)
    )
    repaired = next(
        item.shot_decision for item in state.pages.pages[0].panels if item.panel_id == "p1n3"
    )
    assert repaired is not None and not repaired.complete
    assert "another period" in (repaired.disagreement or "")
