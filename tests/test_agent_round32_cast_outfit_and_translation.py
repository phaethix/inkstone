"""Round 32 cast placeholders, sport-outfit rewrite, cursive review, and translation.

Round 31 live E2E created placeholder bible rows, staged the novelist as a
child, dressed the 13-year-old girl in male trousers, looped on a ``sport
suit`` outfit mismatch, blocked decorative letter cursive as readable text,
injected a stale held-letter setting, and left partial CJK plus full-width
brackets in T2I prompts.
"""

from __future__ import annotations

import asyncio
import json
import re

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, BibleCharacter
from core.comic.visual_bible import is_placeholder_character_name, repair_outfit_lock
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

CJK_RE = re.compile(r"[\u3400-\u9fff]")
NOVELIST = "R."
NARRATOR = "陌生女人"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition. Period-accurate early-1910s "
    "Viennese wardrobe."
)
SPORT_TWEED = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
MALE_TROUSERS = "a charcoal high-collar shirt with dark wool trousers"
LETTER_SOURCE = (
    "有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。"
    "这封信大约有二三十页，是个陌生女人的笔迹，写得非常潦草。"
)
ARMCHAIR_SOURCE = "他靠在扶手椅上喝茶，旁边放着邮件盘和报纸。"
TEEN_SOURCE = "那时我十三岁，站在楼梯上看着他。"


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
        complete=True,
        timeline=timeline,
        action=action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
    )
    panel.shot_decision = decision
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


def _draw(state, judge):
    asyncio.run(
        tools.execute(
            state, tools.Decision(action="render_panel"), CountingChat(judge, state), judge
        )
    )
    return state.panel(state.pages.pages[0].panels[0].panel_id)


def _cast_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=TEEN_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=NARRATOR, role="letter writer"),
        ],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
                outfit_lock="a tailored wool three-piece suit with a waistcoat",
            ),
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale young woman",
                outfit_lock="a dark wool walking dress with a high collar",
                stage_outfits={"teen@past": "a navy schoolgirl dress with a white collar"},
            ),
        },
    )


def test_placeholder_rows_are_never_persisted_and_aliases_resolve(tmp_path):
    for label in ("unnamed", "unknown", "addressee", "narrator", "person", "character", "figure"):
        assert is_placeholder_character_name(label)

    state = _cast_state(tmp_path)
    state.characters.extend(
        [
            CharacterAsset(name="unnamed", role="unknown"),
            CharacterAsset(name="addressee", role="recipient"),
        ]
    )
    state.bible["unnamed"] = BibleCharacter(
        name="unnamed",
        gender="unknown",
        face_lock="",
    )
    state.bible["addressee"] = BibleCharacter(
        name="addressee",
        gender="male",
        face_lock="a man",
    )
    tools._merge_cast(
        state,
        tools.StoryElements(
            characters=[
                CharacterAsset(name="unnamed", role="unknown"),
                CharacterAsset(name="narrator", role="letter writer"),
            ]
        ),
    )
    tools._derive_bible_rows(state)
    tools._sanitize_bible_looks(state)
    assert "unnamed" not in state.bible
    assert "addressee" not in state.bible
    assert "narrator" not in state.bible
    assert all(not is_placeholder_character_name(name) for name in state.bible)
    assert all(not is_placeholder_character_name(card.name) for card in state.characters)

    tools.persist_shared_bible(state)
    shared = json.loads((tmp_path / "visual_bible.json").read_text(encoding="utf-8"))
    assert "unnamed" not in shared["bible"]
    assert "addressee" not in shared["bible"]
    assert NOVELIST in shared["bible"]
    assert NARRATOR in shared["bible"]

    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_s4",
        action="The man sits in the foreground.",
        setting="an apartment parlor",
        source=ARMCHAIR_SOURCE,
        characters=["addressee"],
        people={
            "addressee": PanelPerson(
                timeline="present",
                label="addressee",
                gender="male",
                stage="child",
            )
        },
    )
    grounding.dedupe_panel_identities(state, panel)
    _fingerprint(state, panel)
    shot = tools.ensure_shot(state, panel)
    assert "addressee" not in shot.people
    assert "unnamed" not in shot.people
    novelist = shot.people.get(NOVELIST) or shot.people.get("R")
    assert novelist is not None
    assert novelist.stage != "child"
    assert novelist.stage in {"adult", "elder", ""}
    assert all(not is_placeholder_character_name(name) for name in shot.people)

    teen = _grounded_panel(
        state,
        panel_id="ch2_p2_s4",
        action="The thirteen-year-old girl watches from the stairs.",
        setting="the apartment stairwell",
        source=TEEN_SOURCE,
        timeline="past",
        characters=["陌生女人@十三岁"],
        people={
            "unnamed": PanelPerson(
                timeline="past",
                label="unnamed",
                gender="female",
                stage="adult",
            )
        },
    )
    tools._stamp_plan_stages(state, state.pages)
    grounding.dedupe_panel_identities(state, teen)
    _fingerprint(state, teen)
    teen_shot = tools.ensure_shot(state, teen)
    assert "unnamed" not in teen_shot.people
    narrator = teen_shot.people.get(NARRATOR)
    assert narrator is not None
    assert narrator.stage == "teen"
    assert narrator.stage != "adult"
    assert any(item.startswith(NARRATOR) for item in teen.characters)
    assert all("unnamed" not in item for item in teen.characters)


def test_female_teen_never_inherits_male_trousers_outfit(tmp_path):
    state = _cast_state(tmp_path)
    person = PanelPerson(
        timeline="past",
        label=NARRATOR,
        gender="female",
        stage="teen",
        outfit=MALE_TROUSERS,
    )
    outfit = tools._gendered_outfit(state, NARRATOR, person)
    lowered = outfit.casefold()
    assert "trousers" not in lowered
    assert "suit" not in lowered
    assert "dress" in lowered or "pinafore" in lowered

    unnamed = PanelPerson(
        timeline="past",
        label="unnamed",
        gender="female",
        stage="teen",
        outfit=MALE_TROUSERS,
    )
    fallback = tools._gendered_outfit(state, NARRATOR, unnamed)
    assert "trousers" not in fallback.casefold()
    assert "dress" in fallback.casefold() or "pinafore" in fallback.casefold()

    state.bible[NARRATOR].outfit_lock = MALE_TROUSERS
    state.bible[NARRATOR].stage_outfits = {"teen@past": MALE_TROUSERS}
    tools._sanitize_bible_looks(state)
    repaired = state.bible[NARRATOR]
    assert "trousers" not in repaired.outfit_lock.casefold()
    teen_lock = repaired.stage_outfits.get("teen@past") or repaired.outfit_lock
    assert "trousers" not in teen_lock.casefold()
    assert "dress" in teen_lock.casefold() or "pinafore" in teen_lock.casefold()


def test_sport_suit_rewrites_to_unambiguous_tweed_jacket():
    for outfit in (
        "一身迷人的运动服, 帽子拿在手里",
        "sport outfit",
        "sport suit",
        "dashing casual sport suit",
    ):
        repaired = repair_outfit_lock(
            outfit,
            era=ERA,
            style_guide=STYLE,
            canonical_name=NOVELIST,
            gender="male",
        )
        assert repaired == SPORT_TWEED
        assert "sport" not in repaired.casefold()

    rules = tools.REVIEW_SYSTEM_PROMPT.casefold()
    assert "tweed" in rules or "wool jacket" in rules
    assert "sport suit" in rules
    assert "too formal" in rules


def test_decorative_cursive_is_exempt_but_real_readable_text_still_blocks(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=LETTER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    letter = _grounded_panel(
        state,
        panel_id="ch1_p1n1",
        action=(
            "R. relaxes in his armchair with tea, a mail tray, and a newspaper. "
            "visible dark ink cursive handwriting lines and strokes across the "
            "stationery, unreadable decorative script"
        ),
        setting="the apartment study with an armchair, tea, a mail tray, and a newspaper",
        source=LETTER_SOURCE,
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
    prompt = tools.panel_prompt(state, letter)
    assert "holds the letter and envelope" not in prompt.casefold()
    judge = _Judge(
        people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
        review={
            "visible_action": "a man in an armchair with tea and a newspaper",
            "readable_text": True,
            "note": "readable text in unlettered art",
        },
        inspection={
            "readable_text": True,
            "defects": ["readable text in unlettered art"],
        },
    )
    art = _draw(state, judge)
    assert art.consistent
    assert not art.redraw_requested
    assert "readable_text" not in art.review_checks

    bubble_state = AgentState(
        out_dir=str(tmp_path / "bubble"),
        source_text=LETTER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    _grounded_panel(
        bubble_state,
        panel_id="ch1_p1n1_bubble",
        action=(
            "Close-up of the open letter with visible dark ink cursive "
            "handwriting lines and strokes across the stationery, unreadable "
            "decorative script"
        ),
        setting="a writing desk",
        source=LETTER_SOURCE,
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
        shot="extreme_close",
    )
    blocked = _draw(
        bubble_state,
        _Judge(
            people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
            review={
                "visible_action": "open letter with a speech bubble",
                "readable_text": ["speech bubble: HELLO"],
                "note": "speech bubble with readable words",
            },
            inspection={"readable_text": ["speech bubble: HELLO"]},
        ),
    )
    assert blocked.redraw_requested or not blocked.consistent
    assert blocked.review_checks.get("readable_text")

    plaque_state = AgentState(
        out_dir=str(tmp_path / "plaque"),
        source_text=LETTER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    _grounded_panel(
        plaque_state,
        panel_id="ch1_p1n1_plaque",
        action=(
            "Close-up of the open letter with visible dark ink cursive "
            "handwriting lines and strokes across the stationery"
        ),
        setting="a hallway door with a plaque",
        source=LETTER_SOURCE,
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
    plaque = _draw(
        plaque_state,
        _Judge(
            people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
            review={
                "visible_action": "letter beside a door plaque",
                "readable_text": ["door plaque: 12"],
                "note": "legible numbers on a door plaque",
            },
            inspection={"readable_text": ["door plaque: 12"]},
        ),
    )
    assert plaque.redraw_requested or not plaque.consistent
    assert plaque.review_checks.get("readable_text")


def test_partial_cjk_translation_retries_and_prompt_drops_fullwidth_brackets(tmp_path, monkeypatch):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=LETTER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1n4",
        action="R; 的拇指捏着信稿边缘, as if.",
        setting="the apartment study",
        source=LETTER_SOURCE,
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
    panel.shot_decision.action = "R; 的拇指捏着信稿边缘, as if."
    panel.shot_decision.setting = "dim （ child's bed ）"
    panel.setting_ref = "dim （ child's bed ）"
    real_drawable = tools._drawable_scene_text

    def _partial_local(text, fallback="", *, setting=False):
        if text and CJK_RE.search(text):
            return text
        return real_drawable(text, fallback, setting=setting)

    monkeypatch.setattr(tools, "_drawable_scene_text", _partial_local)

    class _Translator:
        def __init__(self):
            self.calls = 0
            self.instructions = []

        async def chat_function_call(self, messages, tools, tool_choice):
            del tools
            assert tool_choice["function"]["name"] == "english_visual_scene"
            self.calls += 1
            self.instructions.append(messages[0]["content"])
            if self.calls == 1:
                return {
                    "action": "R; 的拇指捏着信稿边缘, as if.",
                    "setting": "dim （ child's bed ）",
                }
            return {
                "action": "R. pinches the manuscript edge with his thumb.",
                "setting": "a dim child's bed",
            }

    translator = _Translator()
    translated = asyncio.run(tools._translate_cjk_for_prompt(translator, panel))
    monkeypatch.undo()
    assert translator.calls == 2
    assert "zero Chinese characters" in translator.instructions[1]
    assert CJK_RE.search(translated.action or "") is None
    assert CJK_RE.search(translated.setting_ref or "") is None
    prompt = tools.panel_prompt(state, translated)
    assert CJK_RE.search(prompt) is None
    assert "（" not in prompt
    assert "）" not in prompt

    leftover = _grounded_panel(
        state,
        panel_id="ch1_p2n1",
        action="近景, 陌生女人斜体潦草的字迹占据画面; 纸上",
        setting="dim （ child's bed ）",
        source=LETTER_SOURCE,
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
        shot="close",
    )
    leftover_prompt = tools.panel_prompt(state, leftover)
    assert CJK_RE.search(leftover_prompt) is None
    assert "（" not in leftover_prompt
    assert "）" not in leftover_prompt
