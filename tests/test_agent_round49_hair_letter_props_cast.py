"""Round 49 hair source of truth, letter close-ups, redraw props, and extra cast.

Round 48 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept Chapter 1 at 5/8 and Chapter 2 at 6/8. The remaining blocked panels came
from four deterministic bugs: prompt and reviewer used different hair strings;
an extreme-close letter shot mixed scenery-only, blank-paper, and ink rules;
a redraw correction dropped the lit cigar; and an unevidenced widow stayed in
a daughter-only close-up. Bible look sanitizing also left broken grammar.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_scene import camera_view
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import is_placeholder_visual_text, strip_age_phrases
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

NOVELIST = "著名小说家"
WIDOW = "会计员的寡妇"
DAUGHTER = "会计员的寡妇的女儿"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
SHORT_HAIR = "neatly groomed short dark hair"
LONG_HAIR = "long, glossy youthful hair"
HAIR_SOURCE = (
    "你把帽子拿在手里，所以我一眼就看见了你的容光焕发、表情生动的脸，长了一头光泽年轻的头发"
)
LETTER_ACTION = (
    "two hands holding an opened letter and envelope; the first line legible: "
    '"你，从来也没有认识过我的你啊！"'
)
LETTER_SOURCE = '他开始往下念："你，从来也没有认识过我的你啊！"'
CIGAR_ACTION = "a lit cigar in one hand, the letter held open in the other"
CIGAR_SOURCE = "然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。"
DAUGHTER_ACTION = "the daughter sits alone staring at the candle"
BROKEN_FACE_FRAGMENTS = (
    "-to-",
    "He is,",
    "He is a,",
    "in a with, and",
    ", and .",
    "depicted, and",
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
    role: str = "action",
    person_evidence: dict[str, dict[str, str]] | None = None,
    shot_action: str | None = None,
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
        action=shot_action if shot_action is not None else action,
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


def _book_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=[
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=WIDOW, role="the accountant's widow", aliases=["寡妇"]),
            CharacterAsset(name=DAUGHTER, role="the widow's daughter", aliases=["女儿"]),
        ],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock=(
                    "A handsome young-to-middle-aged man. He is a young, playful man. "
                    "He is depicted in a dark suit wearing mourning clothes, and calm eyes"
                ),
                hair_lock=SHORT_HAIR,
                outfit_lock="a tailored dark wool suit",
                stage_hair={"adult@present": LONG_HAIR},
                stage_faces={"adult@present": "A handsome young-to-middle-aged man"},
                stage_outfits={"adult@present": "a tailored dark wool suit"},
                aliases=["作家", "writer"],
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="the accountant's widow",
                narrative_function="parent",
                face_lock=(
                    "a pale widow of an accountant, wearing mourning clothes, and tired eyes"
                ),
                hair_lock="dark hair pinned up",
                outfit_lock="mourning clothes",
                aliases=["寡妇"],
            ),
            DAUGHTER: BibleCharacter(
                name=DAUGHTER,
                gender="female",
                role="the widow's daughter",
                narrative_function="child",
                face_lock="a thin girl",
                hair_lock="dark hair",
                outfit_lock="a simple period dress",
                aliases=["女儿"],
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


def _hair_clause(text: str) -> str:
    match = re.search(r"hair:\s*([^;.\n]+)", text or "", re.I)
    return (match.group(1).strip() if match else "").casefold()


def _assert_clean_look(text: str) -> None:
    blob = text or ""
    for fragment in BROKEN_FACE_FRAGMENTS:
        assert fragment not in blob, blob
    assert not re.search(r"(?i)\b(?:in|with|and|a|an|the)\s*[,.]", blob), blob
    assert "  " not in blob


def test_prompt_review_and_inspect_share_resolved_hair(tmp_path):
    state = _book_state(tmp_path)
    tools._sanitize_bible_looks(state)
    panel = _grounded_panel(
        state,
        panel_id="ch02_p2",
        action="the writer sits reading the letter, face visible",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair=SHORT_HAIR,
                outfit="a tailored dark wool suit",
                face="a handsome adult man",
            )
        },
        source=HAIR_SOURCE,
        shot="medium",
        person_evidence={NOVELIST: {"seen": HAIR_SOURCE}},
    )
    shot = tools.ensure_shot(state, panel)
    prompt = tools.panel_prompt(state, panel)
    review = tools._review_appearance_line(state, NOVELIST, shot.people[NOVELIST], shot)
    inspect = tools._resolve_shot_appearance(state, camera_view(shot), panel)
    resolved = (inspect.people[NOVELIST].hair or "").strip()
    assert resolved
    assert _hair_clause(prompt) == resolved.casefold()
    assert _hair_clause(review) == resolved.casefold()
    assert "long" not in resolved.casefold()
    assert "short" in resolved.casefold()
    assert "long" not in _hair_clause(prompt)
    assert "short" in _hair_clause(prompt)


def test_stage_hair_sync_drops_long_short_contradiction(tmp_path):
    state = _book_state(tmp_path)
    tools._sanitize_bible_looks(state)
    row = state.bible[NOVELIST]
    hair_blob = " ".join(
        part for part in (row.hair_lock, *(row.stage_hair or {}).values()) if part
    ).casefold()
    assert "long" not in hair_blob
    assert "short" in (row.hair_lock or "").casefold()
    stage = (row.stage_hair or {}).get("adult@present") or row.hair_lock
    assert "long" not in (stage or "").casefold()
    assert "长了一头" in BOOK
    assert "长发" not in HAIR_SOURCE
    assert "长头发" not in HAIR_SOURCE


def test_extreme_close_letter_keeps_hands_and_prop_not_scenery(tmp_path):
    state = _book_state(tmp_path)
    for action in (
        "two hands holding an opened letter and envelope",
        "the opened letter and envelope filling the frame",
    ):
        panel = _grounded_panel(
            state,
            panel_id="ch01_p1_d",
            action=action,
            characters=[f"{NOVELIST}@adult"],
            people={
                NOVELIST: PanelPerson(
                    timeline="present",
                    label=NOVELIST,
                    gender="male",
                    stage="adult",
                    focus="信纸",
                )
            },
            source="他开始往下念",
            shot="extreme_close",
            role="detail",
        )
        shot = tools.ensure_shot(state, panel)
        prompt = tools.panel_prompt(state, panel)
        lowered = prompt.casefold()
        assert NOVELIST in shot.people, action
        assert "no people, no figures in frame; scenery only" not in lowered, prompt
        assert "hands and prop close-up only; no face or full figure required" in lowered, prompt


def test_written_letter_prompt_keeps_illegible_ink_not_blank_or_legible(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch01_p1_d",
        action=LETTER_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                focus="信纸",
            )
        },
        source=LETTER_SOURCE,
        shot="extreme_close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    blob = f"{panel.action} {shot.action}"
    assert "legible" not in blob.casefold()
    assert "从来也没有认识过" not in blob
    assert "unreadable handwritten ink lines" in blob.casefold()
    assert tools._blank_paper_mode(panel) is False
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "blank or faint unreadable ink texture only" not in lowered
    assert "no legible letters, words, or cursive script" not in lowered
    assert "completely blank, unmarked paper" not in lowered
    assert "blank cream paper" not in lowered
    assert (
        "abstract illegible dark ink lines suggesting handwriting; "
        "zero readable letters, words, or recognizable characters"
    ) in lowered
    assert "从来也没有认识过" not in prompt


def test_written_letter_review_keeps_hands_and_ink_marks(tmp_path):
    state = _book_state(tmp_path)
    _grounded_panel(
        state,
        panel_id="ch01_p1_d",
        action=LETTER_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                focus="信纸",
            )
        },
        source=LETTER_SOURCE,
        shot="extreme_close",
        role="detail",
    )
    visible = "two hands holding an opened letter and envelope with dark ink lines"
    judge = _Judge(
        people=[
            dict(
                name=NOVELIST,
                apparent_stage="adult",
                apparent_age=41,
                action=visible,
                outfit="",
                face="",
                hair="",
            )
        ],
        review={
            "consistent": False,
            "missing_named": True,
            "action_consistent": False,
            "visible_action": visible,
            "note": (
                "No person is visible in the frame, but the action places the "
                "named adult person beside the letter."
            ),
            "issues": [
                "No person is visible in the frame, but the action places the "
                "named adult person beside the letter.",
                "readable text in unlettered art",
                "marks on a required blank surface",
            ],
        },
        inspection={
            "cast_supported": False,
            "action_matches": False,
            "people_match": False,
            "observations_match": False,
            "handwriting": "abstract",
            "defects": [
                "No person is visible in the frame, but the action places the "
                "named adult person beside the letter.",
                "depicted cast is not supported by the source and framing",
                "marks on a required blank surface",
            ],
        },
    )
    art = _draw(state, judge, "ch01_p1_d")
    joined = " ".join(art.issues or []).casefold()
    assert "no person is visible" not in joined
    assert "depicted cast is not supported" not in joined
    assert "marks on a required blank surface" not in joined
    assert not (art.review_checks or {}).get("blank_surface_marks")
    assert not (art.review_checks or {}).get("cast_mismatch")
    assert art.consistent is True or not art.redraw_requested


def test_redraw_correction_keeps_lit_cigar_from_action_and_sd_action(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch01_p1_c",
        action="点上一支雪茄，拿起那封信",
        shot_action="点上一支雪茄",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
            )
        },
        source=CIGAR_SOURCE + "他随意地翻阅一下沙沙作响的报纸的篇页。",
        setting="the study, newspaper on the table",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    prompt = tools.panel_prompt(state, panel)
    assert "cigar" in prompt.casefold() or "雪茄" in prompt
    assert "cigar" in (shot.action or "").casefold() or "雪茄" in (shot.action or "")
    state.panels.append(
        PanelArt(
            panel_id="ch01_p1_c",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["雪茄未出现在画面中"],
            review_checks={
                "action_consistent": False,
                "observation_mismatch": True,
                "inspection_defects_present": True,
            },
        )
    )
    redraw = tools.panel_prompt(state, panel)
    correction = redraw.split("Correction:", 1)[-1]
    assert "cigar" in correction.casefold() or "雪茄" in correction
    assert "holds the letter and envelope" not in correction.casefold() or (
        "cigar" in correction.casefold()
    )


def test_english_redraw_keeps_cigar_named_in_planned_action(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch01_p1_c",
        action=CIGAR_ACTION,
        shot_action="点上一支雪茄",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
            )
        },
        source=CIGAR_SOURCE,
        setting="the study",
        shot="medium",
    )
    tools.ensure_shot(state, panel)
    prompt = tools.panel_prompt(state, panel)
    state.panels.append(
        PanelArt(
            panel_id="ch01_p1_c",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["雪茄未出现在画面中"],
            review_checks={
                "action_consistent": False,
                "observation_mismatch": True,
                "inspection_defects_present": True,
            },
        )
    )
    redraw = tools.panel_prompt(state, panel)
    assert "cigar" in redraw.casefold()
    correction = redraw.split("Correction:", 1)[-1].casefold()
    assert "cigar" in correction


def test_daughter_only_closeup_drops_unevidenced_widow(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch01_p2_b",
        action=DAUGHTER_ACTION,
        characters=[f"{DAUGHTER}@child", f"{WIDOW}@adult"],
        people={
            DAUGHTER: PanelPerson(
                timeline="past",
                label=DAUGHTER,
                gender="female",
                stage="child",
            ),
            WIDOW: PanelPerson(
                timeline="past",
                label=WIDOW,
                gender="female",
                stage="adult",
            ),
        },
        timeline="past",
        source="我母亲成天心情压抑，郁郁不乐",
        shot="extreme_close",
        person_evidence={
            DAUGHTER: {"seen": "她那尚未长成的瘦小的女儿"},
        },
    )
    shot = tools.ensure_shot(state, panel)
    assert DAUGHTER in shot.people
    assert WIDOW not in shot.people
    assert WIDOW not in (panel.resolved_cast or {})
    plan = [item.split("@", 1)[0] for item in panel.characters]
    assert DAUGHTER in plan
    assert WIDOW not in plan
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are: person a, person b" not in prompt
    assert "person b" not in prompt


def test_face_lock_sanitizer_keeps_clean_prose(tmp_path):
    assert strip_age_phrases("13-to-18-year-old girl with dark hair") == (
        "13-to-18-year-old girl with dark hair"
    )
    handsome = strip_age_phrases("A handsome young-to-middle-aged man")
    playful = strip_age_phrases("He is a young, playful man")
    _assert_clean_look(handsome)
    _assert_clean_look(playful)
    assert "handsome" in handsome.casefold()
    assert "man" in handsome.casefold()
    assert "playful" in playful.casefold()
    for placeholder in ("as above", "same as above", "untouched"):
        assert is_placeholder_visual_text(placeholder) is True

    state = _book_state(tmp_path)
    tools._sanitize_bible_looks(state)
    novelist = state.bible[NOVELIST]
    widow = state.bible[WIDOW]
    _assert_clean_look(novelist.face_lock)
    _assert_clean_look(widow.face_lock)
    _assert_clean_look((novelist.stage_faces or {}).get("adult@present") or "")
    assert "handsome" in (novelist.face_lock or "").casefold()
    assert "widow" in (widow.face_lock or "").casefold()
    assert "tired eyes" in (widow.face_lock or "").casefold()
