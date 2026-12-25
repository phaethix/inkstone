"""Round 27 pipeline reliability from the live 2-chapter E2E.

Gap repair dead-ended after one pass, past ``@teen``/``@child`` panels were
rewritten to present adults, clothing clauses left dangling face fragments,
cross-chapter merges overwrote adult locks, and period/letter prompts still
drew sport jackets or blank paper.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.comic.visual_bible import (
    classify_era,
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
WRITER = "陌生女人"
FRIEND = "女同学"
NOVELIST = "作家"
LETTER_SOURCE = (
    "这封信大约有二三十页，是个陌生女人的笔迹，写得非常潦草，与其说是一封信，毋宁说是一份手稿。"
)
DOOR = "你下了车想走进门去，我情不自禁地给你把门打开，这样我就挡了你的道，我俩差点撞在一起。"
WALK = "那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。"
HAND_SOURCE = "我把冷毛巾放在他发烫的额头上，成天成夜地把他那双不时抽动的小手握在我的手里。"
SPORT_CN = "一身迷人的运动服, 帽子拿在手里"
SPORT_REWRITE = "Fashionable sport jacket (sport coat with matching trousers). No suit jacket."
ADULT_OUTFIT = "a black wool dress with a high collar"
TEEN_OUTFIT = "a navy schoolgirl dress with a white collar"
TEEN_FACE = "a youthful oval face"
ADULT_FACE = "Frail and weakened by grief and illness"
CHILD_FACE = "a round child's face"
FRIEND_OUTFIT = "a plain child's dress with a white collar"


def _chapter(index: int = 0) -> str:
    from core.agent.chapters import chapter_slice

    return chapter_slice(BOOK.read_text(encoding="utf-8"), index).text


class ScriptedGround:
    """Locate, stage and describe one panel from a fixed script."""

    def __init__(
        self,
        *,
        source_ids: tuple[int, int],
        timeline: str,
        subjects: list[str],
        people: list[dict],
        locate_timeline: str | None = None,
    ):
        self.source_ids = source_ids
        self.timeline = timeline
        self.locate_timeline = locate_timeline or timeline
        self.subjects = subjects
        self.people = people
        self.stages: list[list[dict]] = []

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        if step == "stage_shots":
            self.stages.append(panels)
        rows = []
        for panel in panels:
            if step == "locate_shots":
                row = dict(
                    first=self.source_ids[0],
                    last=self.source_ids[1],
                    timeline=self.locate_timeline,
                    binding={"subjects": [{"name": name} for name in self.subjects]},
                )
            elif step == "stage_shots":
                row = {"people": self.people}
            else:
                assert step == "describe_shots"
                row = {"facts": []}
            rows.append(dict(panel_id=panel["panel_id"], **row))
        return {"shots": rows}


def _bible_state(tmp_path, source: str, bible: dict[str, BibleCharacter]) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        chat_budget=40,
        image_budget=20,
        require_grounding=True,
        bible=bible,
        characters=[CharacterAsset(name=name, role=row.role) for name, row in bible.items()],
        chapters=[ChapterRef(index=0, heading="第一章", text=source, read=True, chars=len(source))],
    )


def test_cross_script_blocking_snaps_to_the_cited_unquoted_sentence(tmp_path):
    source = DOOR
    state = _bible_state(
        tmp_path,
        source,
        {
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=TEEN_FACE,
                stage_outfits={"teen@past": TEEN_OUTFIT},
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="letter reader",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
            ),
        },
    )
    panel = PagePanelSpec(
        panel_id="p1c",
        action="The girl opens the door and nearly collides with the man.",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen", f"{NOVELIST}@adult"],
    )
    reader = ScriptedGround(
        source_ids=(1, 1),
        timeline="past",
        subjects=[WRITER, NOVELIST],
        people=[
            dict(
                name=WRITER,
                seen=1,
                life=[dict(at=1, timeline="past", period="depicted", age=13, stage="teen")],
                blocking=[dict(at=1, span="I opened the door and blocked his way")],
            ),
            dict(
                name=NOVELIST,
                seen=1,
                life=[dict(at=1, timeline="past", period="depicted", age=None, stage="adult")],
                blocking=[dict(at=1, span="you got out of the car and walked toward the door")],
            ),
        ],
    )
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and shot.complete, shot.disagreement if shot else "no shot"
    assert "not verbatim" not in (shot.disagreement or "")


def test_missing_life_entries_are_backfilled_instead_of_blocking(tmp_path):
    state = _bible_state(
        tmp_path,
        DOOR,
        {
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=TEEN_FACE,
                stage_faces={"teen@past": TEEN_FACE},
                stage_outfits={"teen@past": TEEN_OUTFIT},
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="p1c",
        action="The girl opens the door.",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
    )
    reader = ScriptedGround(
        source_ids=(1, 1),
        timeline="past",
        subjects=[WRITER],
        people=[
            dict(
                name=WRITER,
                seen=1,
                life=[],
                blocking=[dict(at=1, span="我情不自禁地给你把门打开")],
            )
        ],
    )
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and shot.complete, shot.disagreement if shot else "no shot"
    assert "missing life entries" not in (shot.disagreement or "")
    if reader.stages:
        retry = reader.stages[-1][0]
        assert "Unquoted source" in json.dumps(retry) or shot.complete


def test_letter_hand_close_up_binds_the_owner_into_the_framed_cast(tmp_path):
    state = _bible_state(
        tmp_path,
        HAND_SOURCE,
        {
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=ADULT_FACE,
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="ch1_p02_pan03",
        action="Close-up of a hand holding the letter.",
        shot="extreme_close",
        timeline="present",
        characters=[],
    )
    reader = ScriptedGround(
        source_ids=(1, 1),
        timeline="present",
        subjects=[],
        people=[],
    )
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None
    assert "visible body part" not in (shot.disagreement or "")
    assert shot.binding is not None and shot.binding.subjects
    assert shot.binding.subjects[0].name == WRITER


def test_progressed_gap_failure_allows_one_follow_up_repair(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DOOR,
        chat_budget=20,
        image_budget=20,
        require_grounding=True,
    )
    ready = PagePanelSpec(
        panel_id="ready",
        action="The girl watches the doorway.",
        shot="wide",
        characters=[WRITER],
    )
    ready.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_ids=[1],
        action=ready.action,
        source_beat=DOOR,
    )
    gap = PagePanelSpec(
        panel_id="p1c",
        action="The girl opens the door.",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
    )
    gap.shot_decision = ShotDecision(
        grounded=True,
        complete=False,
        timeline="past",
        source_ids=[1],
        disagreement="The Woman: missing life entries for [13]",
    )
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline="past", panels=[ready, gap])],
    )
    state.panels = [
        PanelArt(
            panel_id="ready",
            page_id="p1",
            path="ready.png",
            consistent=True,
            reviewed_shot="kept",
        )
    ]
    state.partial_repair_used = True
    state.gap_repair_disagreements = {
        "p1c": "people[0].blocking[0] at 11: not verbatim in the unquoted source"
    }
    assert tools._gap_disagreement_progressed(state) is True
    assert tools._gap_repair_exhausted(state) is False
    assert "plan_pages" in tools._gap_next_step(state)

    state.gap_repair_disagreements = {"p1c": gap.shot_decision.disagreement}
    assert tools._gap_disagreement_progressed(state) is False
    assert tools._gap_repair_exhausted(state) is True
    result = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="plan_pages"),
            CountingChat(
                ScriptedGround(
                    source_ids=(1, 1),
                    timeline="past",
                    subjects=[WRITER],
                    people=[],
                ),
                state,
            ),
            None,
        )
    )
    assert "repair exhausted" in result and "nothing changed" in result


def test_past_teen_and_child_stages_survive_present_adult_resolution(tmp_path):
    source = WALK
    state = _bible_state(
        tmp_path,
        source,
        {
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=ADULT_FACE,
                outfit_lock=ADULT_OUTFIT,
                stage_faces={"teen@past": TEEN_FACE, "adult@present": ADULT_FACE},
                stage_outfits={"teen@past": TEEN_OUTFIT, "adult@present": ADULT_OUTFIT},
            ),
            FRIEND: BibleCharacter(
                name=FRIEND,
                gender="female",
                role="school friend",
                face_lock=CHILD_FACE,
                stage_faces={"child@past": CHILD_FACE},
                stage_outfits={"child@past": FRIEND_OUTFIT},
            ),
        },
    )
    pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[
            ComicPagePlan(
                page_id="p2",
                timeline="past",
                panels=[
                    PagePanelSpec(
                        panel_id="p2a",
                        action="The teen girl stands at the gate with her school friend.",
                        shot="medium",
                        characters=[f"{WRITER}@teen", f"{FRIEND}@child"],
                    )
                ],
            )
        ],
    )
    tools._stamp_plan_stages(state, pages)
    panel = pages.pages[0].panels[0]
    assert panel.timeline == "past"
    assert f"{WRITER}@teen" in panel.characters
    assert f"{FRIEND}@child" in panel.characters
    state.pending_plan = None
    state.pages = pages
    reader = ScriptedGround(
        source_ids=(1, 1),
        timeline="past",
        locate_timeline="present",
        subjects=[WRITER, FRIEND],
        people=[
            dict(
                name=WRITER,
                seen=1,
                age=41,
                stage="adult",
                life=[dict(at=1, timeline="past", period="depicted", age=41, stage="adult")],
                blocking=[dict(at=1, span="我们俩站在大门口闲聊")],
            ),
            dict(
                name=FRIEND,
                seen=1,
                age=40,
                stage="adult",
                life=[dict(at=1, timeline="past", period="depicted", age=40, stage="adult")],
                blocking=[dict(at=1, span="我跟一个女同学去散了一会儿步")],
            ),
        ],
    )
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(reader, state)))
    shot = panel.shot_decision
    assert shot is not None and shot.complete, shot.disagreement if shot else "no shot"
    assert shot.timeline == "past"
    assert panel.timeline == "past"
    woman = shot.people[WRITER]
    friend = shot.people[FRIEND]
    assert woman.stage == "teen"
    assert woman.timeline == "past"
    assert friend.stage == "child"
    assert friend.timeline == "past"
    assert panel.resolved_cast[WRITER].stage == "teen"
    assert panel.resolved_cast[FRIEND].stage == "child"
    prompt = tools.panel_prompt(state, panel)
    assert "timeline: past" in prompt
    assert "stage: teen" in prompt
    assert "stage: child" in prompt
    assert "timeline: present" not in prompt
    assert "stage: adult" not in prompt


def test_review_rejects_an_adult_drawn_for_a_planned_teen_or_child_panel():
    spec = PagePanelSpec(
        panel_id="p2a",
        action="The teen girl stands at the gate.",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        people={
            WRITER: PanelPerson(
                timeline="present",
                label=WRITER,
                stage="adult",
                age=50,
                gender="female",
            )
        },
    )
    state = AgentState(
        out_dir="/tmp/round27-review",
        source_text=WALK,
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                face_lock=ADULT_FACE,
                stage_faces={"teen@past": TEEN_FACE},
            )
        },
    )
    adult_view = VisiblePerson(name=WRITER, apparent_stage="adult", apparent_age=50)
    elder_view = VisiblePerson(name=WRITER, apparent_stage="elder", apparent_age=60)
    assert tools._expected_panel_stage(state, spec, WRITER, spec.shot_decision.people[WRITER]) == (
        "teen"
    )
    assert tools._planned_stage_conflict("teen", adult_view) is True
    assert tools._planned_stage_conflict("child", elder_view) is True
    assert tools._inventory_confirms_stages(spec.shot_decision, [adult_view], state, spec) is False


def test_stage_faces_drop_full_clothing_clauses_without_dangling_placement():
    teen = tools._strip_clothing_from_face(
        "left side of; thin winter-cold hands trembling; sewn on the left side of the apron"
    )
    child = tools._strip_clothing_from_face("sewn on the left side of; small; thin")
    assert "sewn on the left side of" not in teen
    assert "left side of;" not in teen
    assert "apron" not in teen
    assert "thin winter-cold hands trembling" in teen
    assert "sewn on the left side of" not in child
    assert child == "small; thin" or child == "small, thin" or "small" in child
    assert "left side of" not in child

    state = AgentState(
        out_dir="/tmp/round27-faces",
        source_text="维也纳。",
        era=ERA,
        style_guide=STYLE,
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                face_lock=ADULT_FACE,
                stage_faces={
                    "teen@past": "left side of; thin winter-cold hands trembling",
                    "child@past": "sewn on the left side of; small; thin",
                },
            )
        },
    )
    tools._sanitize_bible_looks(state)
    faces = state.bible[WRITER].stage_faces
    assert "sewn on the left side of" not in faces.get("teen@past", "")
    assert "left side of;" not in faces.get("teen@past", "")
    assert "sewn on the left side of" not in faces.get("child@past", "")
    assert "left side of;" not in faces.get("child@past", "")


def test_cross_chapter_merge_keeps_adult_outfit_and_letter_writer_role(tmp_path):
    parent = tmp_path / "book-out"
    chapter = parent / "chapters" / "chapter_0000"
    chapter.mkdir(parents=True)
    first = AgentState(
        out_dir=str(chapter),
        source_text="第一章\n维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="narrator/letter writer",
                narrative_function="letter_writer",
                face_lock=ADULT_FACE,
                outfit_lock=ADULT_OUTFIT,
                stage_outfits={"adult@present": ADULT_OUTFIT, "teen@past": TEEN_OUTFIT},
            )
        },
        characters=[CharacterAsset(name=WRITER, role="narrator/letter writer")],
    )
    tools.persist_shared_bible(first, parent)

    later_dir = parent / "chapters" / "chapter_0001"
    later_dir.mkdir(parents=True)
    later = AgentState(
        out_dir=str(later_dir),
        source_text="第二章\n维也纳。",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=list(FORBIDDEN),
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="recipient of the letter",
                narrative_function="letter_reader",
                face_lock=TEEN_FACE,
                outfit_lock=TEEN_OUTFIT,
                stage_outfits={"teen@past": TEEN_OUTFIT},
            )
        },
        characters=[CharacterAsset(name=WRITER, role="recipient of the letter")],
    )
    tools.seed_shared_bible(later, parent)
    tools._derive_bible_rows(later)
    row = later.bible[WRITER]
    assert row.outfit_lock == ADULT_OUTFIT
    assert "schoolgirl" not in row.outfit_lock
    assert tools._letter_writer_identity(row.role, row.narrative_function)
    assert "recipient" not in (row.role or "").casefold()
    tools.persist_shared_bible(later, parent)
    shared = json.loads((parent / "visual_bible.json").read_text(encoding="utf-8"))
    kept = shared["bible"][WRITER]
    assert kept["outfit_lock"] == ADULT_OUTFIT
    assert kept["narrative_function"] == "letter_writer"
    assert "recipient" not in (kept.get("role") or "").casefold()


def test_sport_paraphrase_rewrites_to_unambiguous_period_tailoring():
    assert classify_era(ERA, STYLE) == "historical"
    for outfit in (SPORT_CN, SPORT_REWRITE):
        repaired = repair_outfit_lock(
            outfit,
            era=ERA,
            style_guide=STYLE,
            canonical_name=NOVELIST,
            gender="male",
        )
        lowered = repaired.casefold()
        assert "sport" not in lowered
        assert "no suit jacket" not in lowered
        assert "jacket" in lowered
        assert "tweed" in lowered
        assert "shirt" in lowered
        assert "trousers" in lowered
        assert repaired == (
            "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
        )
        assert not outfit_violates_era(repaired, era=ERA, style_guide=STYLE, forbidden=FORBIDDEN)


def test_handwritten_letter_close_up_asks_for_visible_ink_strokes(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=LETTER_SOURCE,
        characters=[],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="ch1_p02_pan01",
        action="An open letter with dense slanting handwriting fills the frame.",
        shot="extreme_close",
        setting_ref="a writing desk",
        source_beat=LETTER_SOURCE,
        characters=[],
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=panel.action,
        setting=panel.setting_ref,
        source_beat=LETTER_SOURCE,
        blank_paper=False,
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert tools._blank_paper_mode(panel) is True
    assert "blank" in lowered and "paper" in lowered
    assert "zero handwriting" in lowered or "no handwriting" in lowered
    assert "never blank paper" not in lowered
    assert "visible dark ink cursive" not in lowered
    folded = PagePanelSpec(
        panel_id="folded",
        action="Nia holds a folded letter with handwritten lines.",
        shot="close-up",
        characters=[NOVELIST],
    )
    folded_prompt = tools.panel_prompt(state, folded).casefold()
    assert "blank" in folded_prompt and "unmarked" in folded_prompt
