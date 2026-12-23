"""Round 36 hands-only review, stationery script, cast, and coverage fixes.

Round 35 live 2-chapter E2E still blocked hands-only letter panels for outfit
and unknown-identity mismatches, treated decorative stationery cursive as the
wrong handwriting script, printed ``forty-one 10`` from a date-reading action,
rejected period vest/tie tailoring, pulled the butler and teen narrator into
present scenes from surrounding context, and planned only four Chapter 2
panels for ``--pages 2 --full-chapter``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.chapters import chapter_slice
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, BibleCharacter, ChapterRef
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    Setting,
    ShotDecision,
)

NARRATOR = "陌生女人"
NOVELIST = "著名小说家r"
SERVANT = "老约翰"
TEEN_ALIAS = "十三岁的'我'"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
CH1_SOURCE = chapter_slice(BOOK, 0).text
CH2_SOURCE = chapter_slice(BOOK, 1).text
HANDS_ENVELOPE = (
    "hands only, no face, hair, or outfit portrait; hands reaching for a blank envelope"
)
HANDS_LETTER = "hands only, no face; hands holding a thick cursive letter and an empty envelope"
HANDS_PAGE = "hands only, no face; an open letter page with dense cursive strokes"
DATE_ACTION = "Close on his face as he reads the date and the number forty-one"
STATION_ACTION = "The novelist stands on the train station platform holding a newspaper."
STATION_SOURCE = (
    "著名小说家r·到山里去进行了一次为时三天的郊游之后，这天清晨返回维也纳，"
    "在火车站买了一份报纸。他看了一眼日期，突然想起，今天是他的生日。"
    "仆人告诉他，在他离家期间有两位客人来访。"
)
APARTMENT_ACTION = (
    "The novelist sits in his present-day apartment while the butler brings the mail."
)
APARTMENT_SOURCE = (
    "然后有一张托盘把收集起来的邮件交给他。有一封信字迹陌生，摸上去挺厚。"
    "你在我生活出现的时候，我十三岁，就住在你现在住的那幢房子里。"
)
SPORT_JACKET = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
CJK_RE = re.compile(r"[\u3400-\u9fff]")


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
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="about 41 years old, a reserved woman",
                outfit_lock="a dark wool walking dress",
                aliases=["narrator", "我", "the unknown woman", TEEN_ALIAS, "陌生女人@teen"],
                stage_faces={
                    "teen@past": "a pale teen girl",
                    "adult@present": "about 41 years old, a reserved woman",
                },
                stage_outfits={
                    "teen@past": "a navy schoolgirl dress with a white collar",
                    "adult@present": "a dark wool walking dress",
                },
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
                outfit_lock=SPORT_JACKET,
                aliases=["作家", "小说家", "R.", "F."],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old butler",
                narrative_function="servant",
                face_lock="old butler in formal livery, grey hair",
                outfit_lock="dark servant clothes",
                aliases=["John", "butler", "仆人"],
            ),
        },
    )


def _novelist(*, timeline: str = "present") -> PanelPerson:
    return PanelPerson(
        timeline=timeline,
        label=NOVELIST,
        gender="male",
        stage="adult",
        age=41,
        outfit=SPORT_JACKET,
    )


def _servant() -> PanelPerson:
    return PanelPerson(
        timeline="present",
        label=SERVANT,
        gender="male",
        stage="elder",
        age=68,
        outfit="dark servant clothes",
    )


def test_hands_only_shots_ignore_outfit_and_unknown_identity(tmp_path):
    state = _ch1_state(tmp_path)
    envelope = _grounded_panel(
        state,
        panel_id="p01n04",
        action=HANDS_ENVELOPE,
        setting="the novelist's study desk",
        source="这时仆人端上茶来……这才伸手去把那封搁在一边的信拿过来。",
        shot="extreme_close",
        characters=[NOVELIST],
        people={NOVELIST: _novelist()},
    )
    envelope_art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name="unknown",
                    apparent_stage="adult",
                    outfit="dark/black jacket with white dress shirt",
                    action="hands reaching for a blank envelope",
                )
            ],
            review={
                "consistent": False,
                "visible_action": "hands only reaching for a blank envelope",
                "note": (
                    "outfit conflict: image shows a dark/black jacket with white dress shirt; "
                    "readable text in unlettered art"
                ),
                "readable_text": ["readable text in unlettered art"],
            },
            inspection={
                "people_match": False,
                "readable_text": ["readable text in unlettered art"],
                "defects": [
                    "outfit conflict: image shows a dark/black jacket with white dress shirt",
                    "readable text in unlettered art",
                    "visible inventory does not confirm exactly the depicted people",
                ],
            },
        ),
    )
    envelope_issues = " ".join(envelope_art.issues).casefold()
    assert "outfit conflict" not in envelope_issues
    assert "visible outfit contradicts" not in envelope_issues
    assert "visible inventory does not confirm" not in envelope_issues
    assert "readable text in unlettered art" not in envelope_issues
    assert envelope_art.consistent is True
    assert not envelope_art.redraw_requested

    letter = _grounded_panel(
        state,
        panel_id="p02n01",
        action=HANDS_LETTER,
        setting="the novelist's study",
        source="有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。",
        shot="close",
        characters=[NOVELIST],
        people={NOVELIST: _novelist()},
    )
    letter_art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name="unknown",
                    apparent_stage="unknown",
                    action="hands holding a thick cursive letter and an empty envelope",
                )
            ],
            review={
                "consistent": False,
                "visible_action": "hands holding a letter with decorative cursive strokes",
                "readable_text": ["readable text in unlettered art"],
                "note": (
                    "visible inventory does not confirm exactly the depicted people; "
                    "readable text in unlettered art; wrong handwriting script"
                ),
                "latin_handwriting": True,
            },
            inspection={
                "people_match": False,
                "readable_text": ["readable text in unlettered art"],
                "defects": [
                    "visible inventory does not confirm exactly the depicted people",
                    "readable text in unlettered art",
                    "wrong handwriting script",
                ],
                "handwriting": "latin_cursive",
            },
        ),
    )
    letter_issues = " ".join(letter_art.issues).casefold()
    assert "visible inventory does not confirm" not in letter_issues
    assert "readable text in unlettered art" not in letter_issues
    assert "wrong handwriting script" not in letter_issues
    assert letter_art.consistent is True

    page = _grounded_panel(
        state,
        panel_id="p02n03",
        action=HANDS_PAGE,
        setting="the novelist's study desk",
        source="你，从来也没有认识过我的你啊！",
        shot="extreme_close",
        characters=[],
        people={},
    )
    page_art = _draw(
        state,
        _Judge(
            people=[],
            review={
                "consistent": False,
                "visible_action": "open letter page with dense slanted Western-style cursive",
                "note": (
                    "Grounded opening line is Chinese, but the letter's visible script is "
                    "dense, slanted Western-style cursive; wrong handwriting script"
                ),
                "latin_handwriting": True,
            },
            inspection={
                "defects": [
                    "Grounded opening line is Chinese, but the letter's visible script is "
                    "dense, slanted Western-style cursive",
                    "wrong handwriting script",
                ],
                "handwriting": "latin_cursive",
            },
        ),
    )
    page_issues = " ".join(page_art.issues).casefold()
    assert "wrong handwriting script" not in page_issues
    assert "western-style cursive" not in page_issues
    assert "grounded opening line" not in page_issues
    assert page_art.consistent is True

    blocked = _grounded_panel(
        state,
        panel_id="p02n03-digits",
        action=HANDS_PAGE,
        setting="the novelist's study desk",
        source="你，从来也没有认识过我的你啊！",
        shot="extreme_close",
        characters=[],
        people={},
    )
    digits = _draw(
        state,
        _Judge(
            people=[],
            review={
                "visible_action": "open letter page with the words forty-one 10",
                "readable_text": ["forty-one 10"],
                "note": "legible words forty-one 10 on the letter",
            },
            inspection={"readable_text": ["forty-one 10"]},
        ),
    )
    assert digits.redraw_requested or not digits.consistent
    assert digits.review_checks.get("readable_text")
    del blocked, envelope, letter

    shot = tools.ensure_shot(state, page)
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="unknown", apparent_stage="unknown", action="hands only")],
        HANDS_PAGE,
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=False,
            observations_match=True,
            defects=["visible inventory does not confirm exactly the depicted people"],
            readable_text=[],
        ),
        state=state,
    )
    assert "visible inventory does not confirm exactly the depicted people" not in issues


def test_date_reading_scrubs_print_and_period_vest_tie_is_kept(tmp_path):
    state = _ch1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p01n02",
        action=DATE_ACTION,
        setting="the train station platform",
        source=STATION_SOURCE,
        shot="close",
        characters=[NOVELIST],
        people={NOVELIST: _novelist()},
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    action_line = (
        lowered.split("close on his face")[-1] if "close on his face" in lowered else lowered
    )
    assert "forty-one" not in action_line
    assert "blurred indistinct gray print texture only" in lowered
    assert "no legible numbers" in lowered
    assert "no digits" in lowered
    assert "no words on the paper" in lowered

    portrait = _grounded_panel(
        state,
        panel_id="p01n01",
        action=STATION_ACTION,
        setting="the train station platform",
        source=STATION_SOURCE,
        shot="medium",
        characters=[NOVELIST],
        people={NOVELIST: _novelist()},
    )
    kept = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NOVELIST,
                    apparent_stage="adult",
                    apparent_age=41,
                    outfit="dark vest and dark tie under a tailored brown tweed wool jacket",
                    face="a dark-haired adult man",
                )
            ],
            review={
                "visible_action": "a man in a tweed jacket, vest, and tie reads a newspaper",
                "note": (
                    "outfit includes a dark vest and dark tie not stated in the grounded outfit"
                ),
            },
            inspection={
                "defects": [
                    "outfit includes a dark vest and dark tie not stated in the grounded outfit"
                ]
            },
        ),
    )
    joined = " ".join(kept.issues).casefold()
    assert "visible outfit contradicts" not in joined
    assert "dark vest and dark tie" not in joined
    assert kept.consistent is True
    del panel, portrait


def test_context_cast_does_not_pollute_present_scenes(tmp_path):
    state = _ch1_state(tmp_path)
    station = _grounded_panel(
        state,
        panel_id="p01n01",
        action=STATION_ACTION,
        setting="the train station platform",
        source=STATION_SOURCE,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: _novelist(),
            SERVANT: _servant(),
        },
    )
    station_shot = tools.ensure_shot(state, station)
    assert NOVELIST in station_shot.people
    assert SERVANT not in station_shot.people
    station_prompt = tools.panel_prompt(state, station).casefold()
    assert "person b" not in station_prompt
    assert SERVANT.casefold() not in station_prompt

    apartment = _grounded_panel(
        state,
        panel_id="p01n03",
        action=APARTMENT_ACTION,
        setting="the novelist's present-day apartment",
        source=APARTMENT_SOURCE,
        timeline="present",
        characters=[NOVELIST, SERVANT],
        people={
            NOVELIST: _novelist(),
            SERVANT: _servant(),
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            ),
            TEEN_ALIAS: PanelPerson(
                timeline="past",
                label=TEEN_ALIAS,
                gender="female",
                stage="teen",
                age=13,
            ),
        },
    )
    apartment_shot = tools.ensure_shot(state, apartment)
    assert NOVELIST in apartment_shot.people
    assert SERVANT in apartment_shot.people
    assert NARRATOR not in apartment_shot.people
    assert TEEN_ALIAS not in apartment_shot.people
    assert "陌生女人@teen" not in apartment_shot.people
    apartment_prompt = tools.panel_prompt(state, apartment).casefold()
    assert "person c" not in apartment_prompt
    assert "teen" not in apartment_prompt
    assert CJK_RE.search(tools.panel_prompt(state, apartment)) is None


def test_full_chapter_pages_keep_panel_floor_and_clean_settings(tmp_path, monkeypatch):
    captured = {"calls": 0, "budget": 0, "note": ""}

    async def fake_plan(text, elements, **kwargs):
        del text, elements
        captured["calls"] += 1
        captured["budget"] = kwargs.get("panel_budget")
        captured["note"] = kwargs.get("extra_user_note") or ""
        count = 4 if captured["calls"] == 1 else 8
        panels = [
            PagePanelSpec(
                panel_id=f"ch2-p{index}",
                action="The girl watches the doorway.",
                characters=[NARRATOR],
                setting_ref="()" if index == 0 else "stands",
                source_beat=CH2_SOURCE[:80],
                timeline="past",
            )
            for index in range(count)
        ]
        mid = max(1, count // 2)
        return ComicPagePlanSet(
            unit_id="letter-ch2",
            pages=[
                ComicPagePlan(page_id="page1", timeline="past", panels=panels[:mid]),
                ComicPagePlan(page_id="page2", timeline="past", panels=panels[mid:]),
            ],
        )

    async def fake_ground(state, specs, chat):
        del chat
        for spec in specs:
            spec.shot_decision = ShotDecision(
                grounded=True,
                complete=True,
                action=spec.action,
                setting=spec.setting_ref,
                source_beat=spec.source_beat,
                timeline=spec.timeline or "past",
                people={
                    NARRATOR: PanelPerson(
                        timeline="past",
                        label=NARRATOR,
                        gender="female",
                        stage="teen",
                        age=13,
                    )
                },
                source_ids=[1],
            )
            spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
            spec.resolved_cast = {
                key: value.model_copy(deep=True) for key, value in spec.shot_decision.people.items()
            }

    monkeypatch.setattr(tools, "plan_comic_pages", fake_plan)
    monkeypatch.setattr(grounding, "ground_shots", fake_ground)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=CH2_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        target_pages=2,
        panel_budget=4,
        full_chapter=True,
        excerpt_chars=0,
        image_budget=16,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=NOVELIST, role="novelist"),
        ],
        chapters=[
            ChapterRef(
                index=1,
                heading="第二章",
                chars=len(CH2_SOURCE),
                read=True,
                text=CH2_SOURCE,
            )
        ],
        settings=[Setting(name="the apartment hallway", description="a dim hallway")],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                face_lock="a pale teen girl",
                outfit_lock="a navy schoolgirl dress with a white collar",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                face_lock="a dark-haired adult man",
                outfit_lock=SPORT_JACKET,
            ),
        },
    )
    assert tools._panel_budget(state) >= 8
    asyncio.run(tools._plan_pages(state, chat=None))
    planned = [spec for page in state.pages.pages for spec in page.panels]
    assert captured["budget"] >= 8
    assert len(planned) >= 6
    assert len(state.pages.pages) == 2
    assert (
        "full chapter" in captured["note"].casefold()
        or "opening scene" in captured["note"].casefold()
    )

    cleaned_empty = tools._drawable_scene_text("()", "the apartment hallway", setting=True)
    cleaned_verb = tools._drawable_scene_text("stands", "the apartment hallway", setting=True)
    assert cleaned_empty == "the apartment hallway"
    assert cleaned_verb == "the apartment hallway"
    panel = planned[0]
    if panel.shot_decision is not None:
        panel.shot_decision.setting = "()"
        panel.setting_ref = "stands"
        panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)
    prompt = tools.panel_prompt(state, panel)
    assert "()" not in prompt
    assert not re.search(r"(?i)(?:^|[. ])stands(?:[. ]|$)", prompt.split("identity:")[0])
