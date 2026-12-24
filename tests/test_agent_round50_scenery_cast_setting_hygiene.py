"""Round 50 scenery cast, depicted-cast truth, setting bleed, and prompt hygiene.

Round 49 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept Chapter 1 at 6/8 and Chapter 2 at 6/8. The remaining blocked panels came
from four deterministic bugs: scenery / no-people shots kept leftover cast;
prompt and reviewer disagreed on who was depicted; a solo close-up setting
described an off-cast classmate; and hair was stored as an outfit. Prompt
assembly also glued sign and blank-paper clauses together.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, inventory_issues
from core.agent.panel_scene import camera_view
from core.agent.state import AgentState, BibleCharacter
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

NARRATOR = "陌生女人"
CLASSMATE = "女同学"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
BUILDING_ACTION = "building exterior shot, empty frame with no people"
PEEPHOLE_ACTION = "brass peephole close-up; neither person is shown"
NEWSPAPER_SOURCE = "他随意地翻阅一下沙沙作响的报纸的篇页"
NEWSPAPER_RULE = (
    "folded newspaper with abstract gray column lines only, "
    "zero masthead title or readable headlines"
)
CLASSMATE_SETTING = (
    "The female classmate glares with mischievous, mocking superiority. "
    "The hallway outside the apartment."
)
SOLO_FACE_ACTION = "solo close-up of the 13-year-old girl's blushing face"
HAIR_AS_OUTFIT = "gray-white hair"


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
    timeline: str = "past",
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
            CharacterAsset(name=NARRATOR, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(name=CLASSMATE, role="female classmate", aliases=["同学"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 13-year-old girl",
                hair_lock="dark hair",
                outfit_lock="a dark period school dress",
                aliases=["女孩"],
            ),
            CLASSMATE: BibleCharacter(
                name=CLASSMATE,
                gender="female",
                role="female classmate",
                narrative_function="extra",
                face_lock="a smirking schoolgirl",
                hair_lock="dark hair",
                outfit_lock="a school dress",
                aliases=["同学"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a handsome adult man",
                hair_lock="short dark hair",
                outfit_lock="a tailored dark wool suit",
                aliases=["作家", "writer"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="the old servant",
                narrative_function="servant",
                face_lock="a small old servant, weathered lined face",
                hair_lock=HAIR_AS_OUTFIT,
                outfit_lock=HAIR_AS_OUTFIT,
                stage_outfits={"elder@past": HAIR_AS_OUTFIT, "elder@present": HAIR_AS_OUTFIT},
                aliases=["约翰"],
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


def test_building_exterior_clears_leftover_narrator_cast(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action=BUILDING_ACTION,
        characters=[],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting="the apartment building exterior",
        source="我站在门口，惊奇地望着一切",
        shot="wide",
        role="establishing",
        person_evidence={},
    )
    panel.characters = [f"{NARRATOR}@teen"]
    _fingerprint(state, panel)
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    assert panel.characters == []
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "named people in the image: person a" not in lowered
    assert "the only people in the image are: person a" not in lowered
    assert "no people" in lowered or "scenery only" in lowered
    assert NARRATOR not in prompt


def test_empty_frame_building_without_no_people_phrase_still_clears_cast(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action="building exterior shot, empty frame",
        characters=[],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting="the apartment building exterior",
        source="我站在门口，惊奇地望着一切",
        shot="wide",
        role="establishing",
        person_evidence={},
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    assert panel.characters == []
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "person a" not in prompt
    assert "no people" in prompt or "scenery only" in prompt


def test_peephole_prop_shot_clears_cast_so_review_accepts_empty_frame(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2a",
        action=PEEPHOLE_ACTION,
        characters=[f"{NARRATOR}@teen", f"{CLASSMATE}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past", label=NARRATOR, gender="female", stage="teen", age=13
            ),
            CLASSMATE: PanelPerson(timeline="past", label=CLASSMATE, gender="female", stage="teen"),
        },
        setting="the apartment door",
        source="在我们家的房门上面有一个小小的黄铜窥视孔",
        shot="extreme_close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    assert panel.characters == []
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "no people, no figures in frame; scenery only" in lowered
    issues = inventory_issues(
        camera_view(shot),
        [],
        PEEPHOLE_ACTION,
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        ),
    )
    assert "visible inventory does not confirm exactly the depicted people" not in " ".join(issues)
    art = _draw(
        state,
        _Judge(
            people=[],
            review={
                "consistent": False,
                "visible_action": "a brass peephole filling the frame",
                "note": "visible inventory does not confirm exactly the depicted people",
            },
            inspection={
                "people_match": False,
                "defects": ["visible inventory does not confirm exactly the depicted people"],
            },
        ),
        "ch2_p2a",
    )
    joined = " ".join(art.issues or []).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert not (art.review_checks or {}).get("cast_mismatch")
    assert art.consistent is True or not art.redraw_requested


def test_prompt_and_review_share_depicted_cast_without_unevidenced_servant(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_b",
        action="the writer sits reading the newspaper",
        characters=[f"{NOVELIST}@adult", f"{SERVANT}@elder"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="elder",
            ),
        },
        timeline="present",
        setting="the study, newspaper on the table",
        source=NEWSPAPER_SOURCE,
        shot="medium",
        person_evidence={NOVELIST: {"seen": NEWSPAPER_SOURCE}},
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST in shot.people
    assert SERVANT not in shot.people
    assert SERVANT not in (panel.resolved_cast or {})
    plan = [item.split("@", 1)[0] for item in panel.characters]
    assert NOVELIST in plan
    assert SERVANT not in plan
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a" in lowered
    assert "person b" not in lowered
    camera = camera_view(shot)
    assert list(camera.people) == [NOVELIST]
    issues = inventory_issues(
        camera,
        [],
        panel.action,
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=False,
            observations_match=True,
            defects=[f"{SERVANT} is included in the shot's people but is not depicted"],
            readable_text=[],
        ),
    )
    joined = " ".join(issues).casefold()
    assert SERVANT.casefold() not in joined or SERVANT not in camera.people


def test_single_undepicted_extra_drops_even_without_person_evidence(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_b",
        action="the writer sits reading",
        characters=[f"{NOVELIST}@adult", f"{SERVANT}@elder"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="elder",
            ),
        },
        timeline="present",
        setting="the study",
        source=NEWSPAPER_SOURCE,
        shot="medium",
        person_evidence={},
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NOVELIST]
    assert SERVANT not in (panel.resolved_cast or {})
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "the only people in the image are: person a" in prompt
    assert "person b" not in prompt


def test_newspaper_first_pass_prompt_forbids_masthead(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_b",
        action="the writer sits reading the newspaper",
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
        setting="the study",
        source=NEWSPAPER_SOURCE,
        shot="medium",
        person_evidence={NOVELIST: {"seen": NEWSPAPER_SOURCE}},
    )
    tools.ensure_shot(state, panel)
    prompt = tools.panel_prompt(state, panel)
    assert NEWSPAPER_RULE in prompt.casefold()
    assert "THE DAILY POST" not in prompt


def test_solo_closeup_setting_drops_off_cast_classmate_glare(tmp_path):
    state = _book_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1d",
        action=SOLO_FACE_ACTION,
        characters=[f"{NARRATOR}@teen"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting=CLASSMATE_SETTING,
        source=(
            "那他看你一眼，你干吗脸涨得通红啊！"
            "我的女同学以一个好管闲事的女孩子的阴坏的神气，连嘲带讽地说道。"
        ),
        shot="extreme_close",
        role="reaction",
        person_evidence={NARRATOR: {"seen": "血就更往我的脸颊上涌"}},
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR]
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "female classmate" not in lowered
    assert "glares" not in lowered
    assert "mocking superiority" not in lowered
    assert "hallway" in lowered
    setting = (shot.setting or panel.setting_ref or "").casefold()
    assert "classmate" not in setting
    assert "glares" not in setting


def test_hair_description_is_not_stored_as_outfit_lock(tmp_path):
    state = _book_state(tmp_path)
    tools._sanitize_bible_looks(state)
    row = state.bible[SERVANT]
    assert "hair" not in (row.outfit_lock or "").casefold()
    for value in (row.stage_outfits or {}).values():
        assert "hair" not in (value or "").casefold()
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_d",
        action="the old servant stands in the hallway",
        characters=[f"{SERVANT}@elder"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                hair=HAIR_AS_OUTFIT,
                outfit=HAIR_AS_OUTFIT,
            )
        },
        setting="the hallway",
        source="头发灰白",
        shot="medium",
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "outfit: gray-white hair" not in prompt
    assert "outfit: grey-white hair" not in prompt


def test_prompt_assembly_keeps_sign_and_page_clause_spacing(tmp_path):
    state = _book_state(tmp_path)
    sign = _grounded_panel(
        state,
        panel_id="sign",
        action="a small sign hanging on the door",
        characters=[],
        people={},
        setting="the doorway",
        shot="close",
        role="detail",
    )
    tools.ensure_shot(state, sign)
    sign_prompt = tools.panel_prompt(state, sign)
    assert "a small a blank unmarked" not in sign_prompt.casefold()
    assert "wordshanging" not in sign_prompt.casefold()
    lowered_sign = sign_prompt.casefold()
    assert "words hanging" in lowered_sign or "hanging on the door" in lowered_sign

    page = _grounded_panel(
        state,
        panel_id="page",
        action="visible handwriting of the page fills the frame",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
            )
        },
        timeline="present",
        setting="the study",
        source="他开始往下念",
        shot="extreme_close",
        role="detail",
    )
    tools.ensure_shot(state, page)
    page_prompt = tools.panel_prompt(state, page)
    assert "; of the page fills the frame" not in page_prompt.casefold()
    assert "the page fills the frame" in page_prompt.casefold()
