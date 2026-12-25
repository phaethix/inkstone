"""Round 31 bible English, reviewer alignment, and background-extra fixes.

Round 30 translated CJK action/setting text, but Visual Bible identity fields
still leaked Chinese into T2I prompts, elderly servants lacked English facial
cues, decorative letter cursive contradicted the reviewer, possessive door
labels became nameplates, a bare observation_mismatch forced a redraw, and
action-staged movers were banned by the only-people cast lock.
"""

from __future__ import annotations

import asyncio
import json
import re

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import inspect_panel
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

CJK_RE = re.compile(r"[\u3400-\u9fff]")
SERVANT = "老约翰"
NOVELIST = "R"
GIRL = "十三岁的女孩"
LETTER_SOURCE = (
    "有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。"
    "这封信大约有二三十页，是个陌生女人的笔迹，写得非常潦草。"
)
STATION_SOURCE = "在火车站买了一份报纸。他看了一眼日期。"
DOOR_SOURCE = "我和你住在同一层楼，正好门对着门。"
MOVE_SOURCE = "看见搬运车停在楼前。搬运夫早已把它们抬上楼去了。"
ELDER_SOURCE = "这个善良的老约翰，头发灰白，小个子的男仆。"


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
        self.review_input = ""
        self.inspect_input = ""

    async def generate_single_image(self, prompt, **kwargs):
        del prompt, kwargs
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        del tools
        name = tool_choice["function"]["name"]
        self.calls.append(name)
        content = messages[1]["content"][0]["text"]
        if name == "review_panel":
            self.review_input = content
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
        self.inspect_input = messages[0]["content"]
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


def test_bible_identity_fields_never_emit_cjk_and_elders_get_english_face_cues(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=ELDER_SOURCE,
        require_grounding=True,
        characters=[CharacterAsset(name=SERVANT, role="old servant")],
        bible={
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                identity_line="identity: 老约翰 (male, 老仆)",
                face_lock="小个子",
                hair_lock="gray hair, neatly combed (头发灰白)",
                outfit_lock="白衬衫",
                stage_faces={"elder": "小个子"},
                stage_hair={"elder": "头发灰白"},
                stage_outfits={"elder": "白衬衫"},
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_03",
        action="The old servant stands in the hallway.",
        setting="an apartment hallway",
        source=ELDER_SOURCE,
        characters=[SERVANT],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                face="小个子",
                hair="gray hair, neatly combed (头发灰白)",
                outfit="白衬衫",
            )
        },
        timeline="past",
    )
    prompt = tools.panel_prompt(state, panel)
    assert CJK_RE.search(prompt) is None
    lowered = prompt.casefold()
    assert "小个子" not in prompt
    assert "头发灰白" not in prompt
    assert "白衬衫" not in prompt
    assert "wrinkled" in lowered
    assert "elderly" in lowered
    assert "60s" in lowered or "70s" in lowered

    adult_named = AgentState(
        out_dir=str(tmp_path / "adult"),
        source_text=ELDER_SOURCE,
        require_grounding=True,
        bible={
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="老仆",
                face_lock="小个子",
                hair_lock="头发灰白",
                outfit_lock="白衬衫",
            )
        },
    )
    adult_panel = _grounded_panel(
        adult_named,
        panel_id="ch2_p1_n3",
        action="The old servant watches the girl in the hall.",
        setting="an apartment hallway",
        source=ELDER_SOURCE,
        characters=[SERVANT],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="adult",
                face="小个子",
            )
        },
        timeline="past",
    )
    adult_prompt = tools.panel_prompt(adult_named, adult_panel)
    assert CJK_RE.search(adult_prompt) is None
    adult_lower = adult_prompt.casefold()
    assert "wrinkled" in adult_lower
    assert "elderly" in adult_lower
    assert "60s" in adult_lower or "70s" in adult_lower


def test_reviewer_allows_decorative_cursive_and_calendar_shots_hide_numbers(tmp_path):
    rules = tools.REVIEW_SYSTEM_PROMPT.casefold()
    assert "decorative" in rules or "illegible" in rules or "unreadable" in rules
    assert "cursive" in rules
    assert "readable_text" in rules
    assert "must not" in rules or "do not" in rules or "never" in rules

    captured = {}

    class _Capture:
        async def chat_function_call(self, messages, tools, tool_choice):
            del tools, tool_choice
            captured["instructions"] = messages[0]["content"]
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
            )

    shot = ShotDecision(
        grounded=True,
        complete=True,
        action="Close-up of the open letter with dark ink cursive strokes.",
        setting="a writing desk",
        people={
            NOVELIST: PanelPerson(
                timeline="present", label=NOVELIST, gender="male", stage="adult", age=41
            )
        },
    )
    asyncio.run(
        inspect_panel(
            _Capture(),
            "data:image/png;base64,aaa",
            shot,
            {"visible_people": [], "visible_action": "letter"},
        )
    )
    inspect_rules = captured["instructions"].casefold()
    assert "cursive" in inspect_rules
    assert "readable_text" in inspect_rules
    assert "decorative" in inspect_rules or "illegible" in inspect_rules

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
    letter = _grounded_panel(
        state,
        panel_id="ch1_p1_03",
        action=(
            "Close-up of the mail tray and open letter with visible dark ink "
            "cursive handwriting lines and strokes across the stationery."
        ),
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
        shot="extreme_close",
    )
    letter_prompt = tools.panel_prompt(state, letter).casefold()
    assert (
        "cursive" in letter_prompt
        or "visible dark ink" in letter_prompt
        or "blank unruled cream paper" in letter_prompt
        or "zero ink lines" in letter_prompt
        or "unmarked paper" in letter_prompt
        or "zero handwriting" in letter_prompt
    )
    judge = _Judge(
        people=[dict(name=NOVELIST, apparent_stage="adult", apparent_age=41)],
        review={
            "visible_action": "open letter with decorative cursive ink strokes",
            "readable_text": ["clear cursive handwriting"],
            "note": "clear cursive handwriting",
        },
        inspection={"readable_text": ["clear cursive handwriting"]},
    )
    art = _draw(state, judge)
    assert art.consistent
    assert not art.redraw_requested
    assert "readable_text" not in art.review_checks

    calendar_state = AgentState(
        out_dir=str(tmp_path / "calendar"),
        source_text=STATION_SOURCE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
            )
        },
    )
    calendar = _grounded_panel(
        calendar_state,
        panel_id="ch1_p1_01",
        action="The novelist glances at the station calendar and the wall clock.",
        setting="a railway station hall with a wall calendar, clock, and date block",
        source=STATION_SOURCE,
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
        shot="wide",
    )
    calendar_prompt = tools.panel_prompt(calendar_state, calendar).casefold()
    assert "no readable numbers" in calendar_prompt
    assert "abstract" in calendar_prompt
    assert "grid" in calendar_prompt or "tick" in calendar_prompt


def test_possessive_character_door_labels_are_neutralized(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=DOOR_SOURCE,
        require_grounding=True,
        characters=[CharacterAsset(name=NOVELIST, role="novelist")],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                face_lock="a dark-haired adult man",
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="teen neighbor",
                face_lock="a 13-year-old girl",
            ),
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1_n1",
        action="The girl watches from the hallway on R.'s door across the hall.",
        setting="the apartment hallway outside R's door",
        source=DOOR_SOURCE,
        characters=[GIRL, NOVELIST],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
            ),
        },
        timeline="past",
    )
    prompt = tools.panel_prompt(state, panel)
    assert "R.'s" not in prompt
    assert "R's" not in prompt
    assert "R’s" not in prompt
    lowered = prompt.casefold()
    assert "door" in lowered
    assert "nameplate" in lowered or "plaque" in lowered
    assert "unmarked" in lowered or "no nameplate" in lowered


def test_bare_observation_mismatch_does_not_force_redraw(tmp_path):
    servant = "Johann"
    girl = "Mara"
    source = "Johann talks with Mara in the hallway."
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        require_grounding=True,
        bible={
            servant: BibleCharacter(
                name=servant,
                gender="male",
                role="servant",
                face_lock="a lined adult face",
            ),
            girl: BibleCharacter(
                name=girl,
                gender="female",
                role="teen neighbor",
                face_lock="a 13-year-old girl",
            ),
        },
    )
    _grounded_panel(
        state,
        panel_id="ch2_p1_n3",
        action="Johann talks with Mara in the hallway.",
        setting="an apartment hallway",
        source=source,
        characters=[servant, girl],
        people={
            servant: PanelPerson(
                timeline="present",
                label=servant,
                gender="male",
                stage="adult",
                age=50,
                outfit="a dark servant coat",
            ),
            girl: PanelPerson(
                timeline="present",
                label=girl,
                gender="female",
                stage="teen",
                age=13,
                outfit="a school dress",
            ),
        },
        timeline="present",
    )
    judge = _Judge(
        people=[
            dict(
                name=servant,
                apparent_stage="adult",
                apparent_age=50,
                outfit="a dark servant coat",
                action="talks with Mara",
            ),
            dict(
                name=girl,
                apparent_stage="teen",
                apparent_age=13,
                outfit="a school dress",
                action="listens in the hallway",
            ),
        ],
        review={"visible_action": "Johann talks with Mara in the hallway."},
        inspection={
            "cast_supported": True,
            "action_matches": True,
            "people_match": True,
            "observations_match": False,
            "defects": [],
            "readable_text": [],
        },
    )
    art = _draw(state, judge)
    assert art.consistent
    assert not art.redraw_requested
    assert "observation_mismatch" not in art.review_checks
    joined = " ".join(art.issues).casefold()
    assert "observations disagree with the image or shot" not in joined


def test_action_background_movers_are_not_banned_by_only_people_lock(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=MOVE_SOURCE,
        require_grounding=True,
        bible={
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                face_lock="an elderly man with a lined face",
            ),
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="teen neighbor",
                face_lock="a 13-year-old girl",
            ),
        },
    )
    action = (
        "The girl stands in the doorway watching the moving cart and servants "
        "carry furniture upstairs."
    )
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_03",
        action=action,
        setting="the apartment hallway and landing",
        source=MOVE_SOURCE,
        characters=[GIRL, SERVANT],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
            ),
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
            ),
        },
        timeline="past",
        shot="wide",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are" not in lowered
    assert "foreground named characters are strictly" in lowered
    assert "background" in lowered
    assert "movers" in lowered or "servants" in lowered or "extras" in lowered

    rules = tools.REVIEW_SYSTEM_PROMPT.casefold()
    assert "background" in rules
    assert "unnamed" in rules or "extras" in rules

    captured = {}

    class _Capture:
        async def chat_function_call(self, messages, tool_schemas, tool_choice):
            del tool_schemas, tool_choice
            captured["instructions"] = messages[0]["content"]
            captured["shot"] = json.loads(messages[1]["content"][0]["text"])["shot"]
            return dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                defects=[],
                readable_text=[],
            )

    asyncio.run(
        inspect_panel(
            _Capture(),
            "data:image/png;base64,aaa",
            panel.shot_decision,
            {"visible_people": [], "visible_action": action},
        )
    )
    inspect_rules = captured["instructions"].casefold()
    assert "background" in inspect_rules
    assert "action" in inspect_rules
