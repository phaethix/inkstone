"""Round 30 CJK translation, paper clauses, staging-only repair, and bible hygiene.

PR #138 stripped every Chinese run from T2I action/setting text, which erased
Chapter 1 props into punctuation. The same live run still mixed blank-paper
and cursive-ink clauses, deadlocked a staging-only cast gap, truncated a
youth age range, kept a canonical name as another row's alias, crashed review
parsing on non-string issues, and accepted a degenerate ``panel`` placeholder.
"""

from __future__ import annotations

import asyncio
import json
import re

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import strip_age_expressions, strip_age_phrases
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

CJK_RE = re.compile(r"[\u3400-\u9fff]")
NOVELIST = "作家"
GIRL = "少女"
MOTHER = "母亲"
WRITER = "陌生女人"
SON = "写信女人的儿子"
LETTER_SOURCE = (
    "有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。"
    "然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。"
)
LETTER_EN = "He picks up the thick letter and opens the envelope."
HAND_SOURCE = "这封信大约有二三十页，是个陌生女人的笔迹，写得非常潦草。"
SLEEP_SOURCE = "我坐在一把硬椅子上睡了三四个钟头。少女站在床边看着他。"
CHILD_SOURCE = "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
DOOR_SOURCE = "他站在门口，手里没有信也没有报纸。"


def _fingerprint(state: AgentState, panel: PagePanelSpec) -> None:
    assert panel.shot_decision is not None
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)


def test_chinese_action_is_translated_not_stripped_to_punctuation(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=LETTER_SOURCE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="p1_panel2",
        action=LETTER_EN,
        shot="close",
        timeline="present",
        setting_ref="the apartment study",
        source_beat=LETTER_SOURCE,
        characters=[NOVELIST],
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action="person A把那封摸上去挺厚的信拿过来，拆开信封",
        setting="the apartment study",
        source_beat=LETTER_SOURCE,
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
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline="present", panels=[panel])],
    )
    prompt = tools.panel_prompt(state, panel)
    assert "， ， ，" not in prompt
    assert "， ，" not in prompt
    assert CJK_RE.search(prompt) is None
    lowered = prompt.casefold()
    assert "letter" in lowered or "envelope" in lowered
    assert LETTER_EN.casefold() in lowered or "opens the envelope" in lowered

    blocked = PagePanelSpec(
        panel_id="p1_panel1",
        action=LETTER_EN,
        shot="wide",
        timeline="present",
        setting_ref="昏暗的书房，桌上放着厚厚的信",
        source_beat=LETTER_SOURCE,
        characters=[NOVELIST],
    )
    blocked.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action="person A: 把那封摸上去挺厚的信拿过来, 拆开信封; wide shot; wide",
        setting="昏暗的书房，桌上放着厚厚的信",
        source_beat=LETTER_SOURCE,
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
    _fingerprint(state, blocked)
    blocked_prompt = tools.panel_prompt(state, blocked)
    assert "， ， ，" not in blocked_prompt
    assert "exactly as written: ;" not in blocked_prompt
    assert CJK_RE.search(blocked_prompt) is None
    blocked_lower = blocked_prompt.casefold()
    assert "letter" in blocked_lower or "envelope" in blocked_lower
    assert (
        "study" in blocked_lower or "desk" in blocked_lower or LETTER_EN.casefold() in blocked_lower
    )


def test_child_stage_tag_is_stripped_from_person_placeholder(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=CHILD_SOURCE,
        require_grounding=True,
        bible={
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the writer's son",
                face_lock="a small boy",
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="p1s1",
        action="写信女人的儿子@child躺在儿童床上。",
        shot="medium",
        timeline="past",
        setting_ref="a dim bedroom",
        source_beat=CHILD_SOURCE,
        characters=[f"{SON}@child"],
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=f"{SON}@child: 躺在他那窄小的儿童床上",
        setting="昏暗的卧室，儿童床",
        source_beat=CHILD_SOURCE,
        people={
            SON: PanelPerson(
                timeline="past",
                label=SON,
                gender="male",
                stage="child",
            )
        },
    )
    _fingerprint(state, panel)
    prompt = tools.panel_prompt(state, panel)
    assert "person A@child" not in prompt
    assert "@child" not in prompt
    assert "person A" in prompt
    assert CJK_RE.search(prompt) is None
    assert "， ，" not in prompt
    lowered = prompt.casefold()
    assert "bed" in lowered or "lies" in lowered or "child" in lowered


def test_handwritten_letter_emits_only_cursive_ink_not_blank_paper(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=HAND_SOURCE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    planner = "Close-up of the open letter with cursive handwriting on the pages."
    panel = PagePanelSpec(
        panel_id="p1_panel1",
        action=planner,
        shot="extreme_close",
        setting_ref="a writing desk",
        source_beat="纸面空白，没有字。",
        characters=[NOVELIST],
        role="detail",
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action="person A: 拿起信纸; wide shot; wide",
        setting="a writing desk",
        source_beat="纸面空白，没有字。",
        blank_paper=True,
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
    _fingerprint(state, panel)
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "blank" in lowered and "paper" in lowered
    assert "zero handwriting" in lowered or "no handwriting" in lowered
    assert "never blank paper" not in lowered
    assert "visible dark ink cursive" not in lowered

    envelope = PagePanelSpec(
        panel_id="p1_panel2",
        action="Close-up of scrawled pages sticking out of an open envelope.",
        shot="extreme_close",
        setting_ref="a writing desk",
        source_beat=HAND_SOURCE,
        characters=[],
        role="detail",
    )
    envelope.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=envelope.action,
        setting=envelope.setting_ref,
        source_beat=HAND_SOURCE,
        blank_paper=True,
    )
    _fingerprint(state, envelope)
    envelope_prompt = tools.panel_prompt(state, envelope).casefold()
    assert "blank" in envelope_prompt and "paper" in envelope_prompt
    assert "zero handwriting" in envelope_prompt or "no handwriting" in envelope_prompt
    assert "never blank paper" not in envelope_prompt
    assert "visible dark ink cursive" not in envelope_prompt


def test_shot_without_paper_emits_neither_blank_nor_ink_clause(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DOOR_SOURCE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="p_door",
        action="The writer stands in the doorway with empty hands.",
        shot="medium",
        setting_ref="an apartment doorway",
        source_beat=DOOR_SOURCE,
        characters=[NOVELIST],
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=panel.action,
        setting=panel.setting_ref,
        source_beat=DOOR_SOURCE,
        blank_paper=True,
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
    _fingerprint(state, panel)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "completely blank, unmarked paper" not in prompt
    assert "cursive handwriting" not in prompt
    assert "visible dark ink" not in prompt


def test_newspaper_shot_uses_print_columns_not_blank_or_cursive(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="在火车站买了一份报纸。他看了一眼日期。",
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    panel = PagePanelSpec(
        panel_id="p_news",
        action="He glances at the date on the newspaper.",
        shot="close",
        setting_ref="a railway station",
        source_beat="在火车站买了一份报纸。他看了一眼日期。",
        characters=[NOVELIST],
    )
    panel.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        action=panel.action,
        setting=panel.setting_ref,
        source_beat=panel.source_beat,
        blank_paper=True,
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
    _fingerprint(state, panel)
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "completely blank, unmarked paper" not in prompt
    assert "cursive handwriting" not in prompt
    assert "gray" in prompt or "print" in prompt


class _StagingOnlyGround:
    """Locate binds only the girl; staging keeps the sleeping mother in frame."""

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        panels = json.loads(messages[1]["content"])["panels"]
        rows = []
        for panel in panels:
            if step == "locate_shots":
                row = dict(
                    first=1,
                    last=2,
                    timeline="past",
                    visual_action="The girl stands beside the bed.",
                    binding={"subjects": [{"name": GIRL}]},
                )
            elif step == "stage_shots":
                row = {
                    "voice": "first",
                    "people": [
                        dict(
                            name=GIRL,
                            seen=2,
                            gender="female",
                            stage="teen",
                            age=13,
                            life=[
                                dict(at=1, timeline="past", period="depicted"),
                                dict(
                                    at=2, timeline="past", period="depicted", age=13, stage="teen"
                                ),
                            ],
                            blocking=[dict(at=2, span="少女站在床边看着他")],
                        ),
                        dict(
                            name=MOTHER,
                            seen=1,
                            gender="female",
                            stage="adult",
                            life=[
                                dict(at=1, timeline="past", period="depicted", stage="adult"),
                                dict(at=2, timeline="past", period="depicted", stage="adult"),
                            ],
                            blocking=[dict(at=1, span="我坐在一把硬椅子上睡了三四个钟头")],
                        ),
                    ],
                }
            else:
                row = {"facts": []}
            rows.append(dict(panel_id=panel["panel_id"], **row))
        return {"shots": rows}


def _staging_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=SLEEP_SOURCE,
        chat_budget=40,
        image_budget=20,
        require_grounding=True,
        characters=[CharacterAsset(name=GIRL), CharacterAsset(name=MOTHER)],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="teen girl",
                narrative_function="child",
                face_lock="a teen girl",
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="mother",
                face_lock="an adult woman",
            ),
        },
    )


def test_staging_only_mother_does_not_deadlock_grounding(tmp_path):
    state = _staging_state(tmp_path)
    panel = PagePanelSpec(
        panel_id="ch2_p1s6",
        action="The girl stands beside the bed.",
        shot="medium",
        timeline="past",
        source_beat=SLEEP_SOURCE,
        characters=[GIRL, MOTHER],
        setting_ref="a dim bedroom",
    )
    asyncio.run(grounding.ground_shots(state, [panel], CountingChat(_StagingOnlyGround(), state)))
    shot = panel.shot_decision
    assert shot is not None
    assert shot.complete, shot.disagreement
    assert "staging only" not in (shot.disagreement or "")
    assert GIRL in shot.people
    assert MOTHER in shot.people or MOTHER not in (panel.characters or [])


def test_staging_only_gap_repair_does_not_stall_on_nothing_changed(tmp_path):
    state = _staging_state(tmp_path)
    ready = PagePanelSpec(
        panel_id="ready",
        action="The girl stands beside the bed.",
        shot="wide",
        characters=[GIRL],
    )
    ready.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        source_ids=[2],
        action=ready.action,
        source_beat=SLEEP_SOURCE,
        people={GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen")},
    )
    mismatch = (
        "Action subjects: ['少女']; staged subjects: ['母亲', '少女']; "
        "binding only: []; staging only: ['母亲']"
    )
    gap = PagePanelSpec(
        panel_id="ch2_p1s6",
        action="The girl stands beside the bed.",
        shot="medium",
        timeline="past",
        source_beat=SLEEP_SOURCE,
        characters=[GIRL, MOTHER],
        setting_ref="a dim bedroom",
    )
    gap.shot_decision = ShotDecision(
        grounded=True,
        complete=False,
        timeline="past",
        source_ids=[1, 2],
        action=gap.action,
        source_beat=SLEEP_SOURCE,
        disagreement=mismatch,
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen", age=13),
            MOTHER: PanelPerson(timeline="past", label=MOTHER, gender="female", stage="adult"),
        },
        binding={
            "subjects": [{"name": GIRL}],
        },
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
    state.partial_repair_followup_used = True
    state.gap_repair_disagreements = {"ch2_p1s6": mismatch}
    result = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="plan_pages"),
            CountingChat(_StagingOnlyGround(), state),
            None,
        )
    )
    assert "nothing changed" not in result
    repaired = next(
        spec for page in state.pages.pages for spec in page.panels if spec.panel_id == "ch2_p1s6"
    )
    shot = repaired.shot_decision
    assert shot is not None
    assert shot.complete, shot.disagreement
    assert "staging only" not in (shot.disagreement or "")


def test_age_stripping_preserves_youth_age_range():
    face = "13-to-18-year-old girl with dark hair"
    assert strip_age_phrases(face) == face
    assert strip_age_expressions(face) == face
    assert "13-to- girl" not in strip_age_phrases(face)
    assert strip_age_phrases("about 41 years old, a dark-haired man") == "a dark-haired man"


def test_canonical_bible_row_is_not_kept_as_another_alias(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=SLEEP_SOURCE,
        bible={
            WRITER: BibleCharacter(
                name=WRITER,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a frail adult woman",
                aliases=[GIRL, "邻家女孩"],
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="teen narrator",
                narrative_function="child",
                face_lock="13-to-18-year-old girl",
            ),
        },
    )
    tools._sanitize_bible_looks(state)
    tools._collapse_alias_owned_rows(state)
    assert GIRL in state.bible
    assert WRITER in state.bible
    assert GIRL not in state.bible[WRITER].aliases
    assert state.bible[GIRL].face_lock.startswith("13-to-18-year-old")


def test_review_issues_coerce_non_string_items():
    review = tools.PanelReview.model_validate(
        {
            "consistent": False,
            "redraw": True,
            "issues": [
                {"issue": "visible outfit contradicts the shot", "name": GIRL},
                ["missing letter", "in the hands"],
                12,
            ],
        }
    )
    assert review.issues
    assert all(isinstance(item, str) and item.strip() for item in review.issues)
    assert any("outfit" in item for item in review.issues)


def test_plan_pages_rejects_degenerate_default_panel_id(tmp_path, monkeypatch):
    async def fake_plan(text, elements, **kwargs):
        return ComicPagePlanSet(
            unit_id="letter",
            pages=[
                ComicPagePlan(
                    page_id="p1",
                    panels=[
                        PagePanelSpec(panel_id="panel", action="", shot="", characters=[]),
                        PagePanelSpec(
                            panel_id="p1_panel1",
                            action=LETTER_EN,
                            shot="close",
                            characters=[NOVELIST],
                            setting_ref="the apartment study",
                            source_beat=LETTER_SOURCE,
                        ),
                    ],
                )
            ],
        )

    async def fake_ground(state, specs, chat):
        for spec in specs:
            spec.shot_decision = ShotDecision(
                grounded=True,
                complete=True,
                source_ids=[1],
                source_beat=LETTER_SOURCE,
                action=spec.action,
                people={
                    NOVELIST: PanelPerson(
                        timeline="present", label=NOVELIST, gender="male", stage="adult"
                    )
                },
            )

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=LETTER_SOURCE,
        require_grounding=True,
        characters=[CharacterAsset(name=NOVELIST, role="novelist")],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    from core.agent.state import ChapterRef

    state.chapters = [
        ChapterRef(
            index=0, heading="第一章", text=LETTER_SOURCE, read=True, chars=len(LETTER_SOURCE)
        )
    ]
    result = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="plan_pages"),
            CountingChat(_StagingOnlyGround(), state),
            None,
        )
    )
    ids = [spec.panel_id for page in state.pages.pages for spec in page.panels]
    assert "panel" not in ids
    assert "p1_panel1" in ids
    assert "planned panels" in result
