"""Round 33 stage, cast, and review fixes from the live 2-chapter E2E.

Round 32 live E2E kept grounded teen/child ages on the binding, then overwrote
``shot_decision.people`` back to adult, dropped action-staged secondary people
from the only-people lock, and blocked indistinct newspaper print, mixed
pose outfits, extreme-wide wardrobe, and dict-shaped inspection defects.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NARRATOR = "陌生女人"
SON = "陌生女人的儿子"
WIDOW = "会计员的寡妇"
SERVANT = "老约翰"
NOVELIST = "R."
STEPMOTHER_FACE = "about 41 years old, gaunt, pallid face"
TEEN_SOURCE = "那时我十三岁，站在楼梯上看着他。"
DEAD_SON_SOURCE = (
    "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
    "他的双手也给合拢来，搁在他的白衬衫上面。"
)
SERVANT_SOURCE = "然后有一张托盘把收集起来的邮件交给他。"
WIDOW_SOURCE = "那个寒酸的会计员的寡妇（她总是穿着孝服）和她那尚未长成的瘦小的女儿"
STEPMOTHER_SOURCE = "有个上了年纪的男人，一位因斯布鲁克地方的商人"
MOTHER_HAND_SOURCE = "我的母亲把我叫回去了。"
NEWSPAPER_SOURCE = "在火车站买了一份报纸。他看了一眼日期。"
STATION_SOURCE = "这天清晨返回维也纳，在火车站买了一份报纸。"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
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


def _narrator_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=TEEN_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[
            CharacterAsset(name=NARRATOR, role="letter writer"),
            CharacterAsset(name=SON, role="son"),
            CharacterAsset(name=WIDOW, role="accountant widow"),
            CharacterAsset(name=SERVANT, role="old servant"),
            CharacterAsset(name=NOVELIST, role="novelist"),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock=STEPMOTHER_FACE,
                outfit_lock="a dark wool walking dress with a high collar",
                stage_faces={
                    "teen@past": "a pale teen girl",
                    "adult@present": STEPMOTHER_FACE,
                },
                stage_outfits={
                    "teen@past": "a navy schoolgirl dress with a white collar",
                    "adult@present": "a dark wool walking dress with a high collar",
                },
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="son",
                narrative_function="child",
                face_lock="a small boy",
                outfit_lock="white shirt",
                stage_outfits={"child@present": "white shirt"},
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="accountant widow and mother",
                narrative_function="parent",
                face_lock="a mourning widow",
                outfit_lock="a black mourning dress",
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old servant",
                narrative_function="servant",
                face_lock="an elderly wrinkled servant",
                outfit_lock="dark servant clothes",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
            ),
        },
    )


def test_grounded_teen_stage_is_never_overwritten_to_adult(tmp_path):
    state = _narrator_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_s3",
        action="The thirteen-year-old girl watches from the stairs.",
        setting="the apartment stairwell",
        source=TEEN_SOURCE,
        timeline="present",
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                face=STEPMOTHER_FACE,
            )
        },
    )
    shot = tools.ensure_shot(state, panel)
    person = shot.people[NARRATOR]
    assert person.stage == "teen"
    assert person.stage != "adult"
    assert person.age == 13
    resolved = panel.resolved_cast or shot.people
    assert resolved[NARRATOR].stage == "teen"
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "stage: teen" in lowered
    assert "stage: adult" not in lowered
    assert "about 41 years old" not in lowered
    assert "41-year-old" not in lowered
    assert "gaunt" not in lowered
    assert "pallid" not in lowered
    assert "middle-aged" not in lowered
    review = tools._review_person(state, NARRATOR, person, shot)
    assert review.stage == "teen"
    review_face = (review.face or "").casefold()
    assert "about 41 years old" not in review_face
    assert "gaunt" not in review_face
    assert "pallid" not in review_face

    child = _grounded_panel(
        state,
        panel_id="ch2_p2s4",
        action="The girl stands in the doorway.",
        setting="apartment doorway",
        source=TEEN_SOURCE,
        timeline="present",
        characters=[f"{NARRATOR}@child"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="child",
                age=13,
                face=STEPMOTHER_FACE,
            )
        },
    )
    child_shot = tools.ensure_shot(state, child)
    assert child_shot.people[NARRATOR].stage in {"child", "teen"}
    assert child_shot.people[NARRATOR].stage != "adult"
    child_prompt = tools.panel_prompt(state, child).casefold()
    assert "stage: adult" not in child_prompt
    assert "about 41 years old" not in child_prompt
    assert "gaunt" not in child_prompt


def test_planned_and_action_secondary_people_stay_in_resolved_cast(tmp_path):
    state = _narrator_state(tmp_path)
    deathbed = _grounded_panel(
        state,
        panel_id="ch1_p2_s1",
        action="陌生女人 watches the boy lying still in the narrow child's bed.",
        setting="a dim child's bedroom",
        source=DEAD_SON_SOURCE,
        characters=[f"{SON}@child", f"{NARRATOR}@adult"],
        people={
            SON: PanelPerson(
                timeline="present",
                label=SON,
                gender="male",
                stage="child",
                outfit="white shirt",
            )
        },
    )
    deathbed_shot = tools.ensure_shot(state, deathbed)
    assert SON in deathbed_shot.people
    assert NARRATOR in deathbed_shot.people
    deathbed_prompt = tools.panel_prompt(state, deathbed).casefold()
    assert "the only people in the image are: person a." not in deathbed_prompt
    assert "person a, person b" in deathbed_prompt

    servant = _grounded_panel(
        state,
        panel_id="ch1_p1_s2",
        action="A servant holds a tray of letters toward R.",
        setting="the apartment hall",
        source=SERVANT_SOURCE,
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
    servant_shot = tools.ensure_shot(state, servant)
    assert NOVELIST in servant_shot.people
    assert SERVANT in servant_shot.people
    servant_prompt = tools.panel_prompt(state, servant).casefold()
    assert "the only people in the image are: person a." not in servant_prompt
    servant_art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NOVELIST,
                    apparent_stage="adult",
                    apparent_age=41,
                    outfit="navy jacket, white shirt, and dark tie",
                    face="a dark-haired adult man",
                ),
                dict(
                    name=SERVANT,
                    apparent_stage="elder",
                    apparent_age=68,
                    outfit="dark servant clothes",
                    face="an elderly wrinkled servant",
                ),
            ],
            review={"visible_action": "a man receives a tray of letters from a servant"},
        ),
    )
    joined = " ".join(servant_art.issues).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in joined
    assert (
        "the only people in the image are: person a." not in (servant_art.prompt or "").casefold()
    )

    widow = _grounded_panel(
        state,
        panel_id="ch1_p2_s3",
        action="The girl stands with the old servant and the widow.",
        setting="the apartment hallway",
        source=WIDOW_SOURCE,
        timeline="past",
        characters=[NARRATOR, SERVANT, WIDOW],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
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
    )
    widow_shot = tools.ensure_shot(state, widow)
    assert {NARRATOR, SERVANT, WIDOW} <= set(widow_shot.people)
    widow_prompt = tools.panel_prompt(state, widow).casefold()
    assert "person a, person b, person c" in widow_prompt

    stepfather = _grounded_panel(
        state,
        panel_id="ch2_p2s3",
        action="The girl looks toward the older man in the doorway.",
        setting="apartment doorway",
        source=STEPMOTHER_SOURCE,
        timeline="past",
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
    )
    stepfather_shot = tools.ensure_shot(state, stepfather)
    assert NARRATOR in stepfather_shot.people
    assert len(stepfather_shot.people) >= 2
    stepfather_prompt = tools.panel_prompt(state, stepfather).casefold()
    assert "the only people in the image are: person a." not in stepfather_prompt
    stepfather_art = _draw(
        state,
        _Judge(
            people=[
                dict(name=NARRATOR, apparent_stage="teen", apparent_age=13),
                dict(name="older man", apparent_stage="adult", apparent_age=50),
            ],
            review={"visible_action": "a girl looks toward an older man in the doorway"},
            inspection={
                "cast_supported": True,
                "people_match": True,
                "defects": [],
            },
        ),
    )
    stepfather_joined = " ".join(stepfather_art.issues).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in stepfather_joined

    hand = _grounded_panel(
        state,
        panel_id="ch2_p2s4",
        action="The mother's hand reaches toward her from the door.",
        setting="apartment doorway",
        source=MOTHER_HAND_SOURCE,
        timeline="past",
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
    )
    hand_shot = tools.ensure_shot(state, hand)
    prompt = tools.panel_prompt(state, hand).casefold()
    bound_mother = WIDOW in hand_shot.people or any(
        "mother" in name.casefold() or "寡妇" in name for name in hand_shot.people
    )
    if bound_mother:
        assert "the only people in the image are: person a." not in prompt
    hand_art = _draw(
        state,
        _Judge(
            people=[
                dict(name=NARRATOR, apparent_stage="teen", apparent_age=13),
                dict(
                    name="unknown",
                    apparent_stage="adult",
                    action="a mother's hand reaches from the door",
                    outfit="",
                ),
            ],
            review={"visible_action": "a mother's hand reaches toward the girl from the door"},
            inspection={
                "people_match": False,
                "defects": ["visible inventory does not confirm exactly the depicted people"],
            },
        ),
    )
    hand_joined = " ".join(hand_art.issues).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in hand_joined
    issues = inventory_issues(
        hand_shot,
        [
            VisiblePerson(name=NARRATOR, apparent_stage="teen", apparent_age=13),
            VisiblePerson(
                name="unknown",
                apparent_stage="adult",
                action="a mother's hand reaches from the door",
            ),
        ],
        "The mother's hand reaches toward her from the door.",
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        ),
        state=state,
    )
    assert "visible inventory does not confirm exactly the depicted people" not in issues


def test_newspaper_outfit_extreme_wide_and_defects_parser(tmp_path):
    cleaned = tools.strip_transient_look("outfit", "white shirt, lying in narrow child's bed")
    assert cleaned == "white shirt"
    assert "lying" not in cleaned.casefold()
    sitting = tools.strip_transient_look("outfit", "navy schoolgirl dress, sitting on the stairs")
    assert "sitting" not in sitting.casefold()
    standing = tools.strip_transient_look("outfit", "dark wool dress, standing by the door")
    assert "standing" not in standing.casefold()

    parsed = PixelInspection.model_validate(
        dict(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=[{"description": "girl's age is stated as thirteen"}, {"message": "cast gap"}],
            readable_text=[],
        )
    )
    assert parsed.defects == ["girl's age is stated as thirteen", "cast gap"]
    joined = PixelInspection.model_validate(
        dict(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=[{"kind": "outfit", "detail": "navy jacket"}],
            readable_text=[],
        )
    )
    assert joined.defects
    assert all(isinstance(item, str) for item in joined.defects)

    state = AgentState(
        out_dir=str(tmp_path),
        source_text=NEWSPAPER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
            )
        },
    )
    paper = _grounded_panel(
        state,
        panel_id="ch1_p1_s2",
        action="R. glances at the newspaper on the tray.",
        setting="the apartment study with a newspaper",
        source=NEWSPAPER_SOURCE,
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                outfit="navy jacket, white shirt, and dark tie",
            )
        },
    )
    prompt = tools.panel_prompt(state, paper)
    assert "indistinct gray print columns on the newspaper" in prompt.casefold()
    paper_art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name=NOVELIST,
                    apparent_stage="adult",
                    apparent_age=41,
                    outfit="navy jacket, white shirt, and dark tie",
                )
            ],
            review={
                "visible_action": "a man looking at a newspaper",
                "readable_text": True,
                "note": "indistinct gray print columns on the newspaper",
            },
            inspection={
                "readable_text": ["indistinct gray print columns on the newspaper"],
                "defects": ["readable text in unlettered art"],
            },
        ),
    )
    assert paper_art.consistent
    assert not paper_art.redraw_requested
    assert "readable_text" not in paper_art.review_checks

    bubble_state = AgentState(
        out_dir=str(tmp_path / "bubble"),
        source_text=NEWSPAPER_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
            )
        },
    )
    _grounded_panel(
        bubble_state,
        panel_id="ch1_p1_s2_bubble",
        action="R. glances at the newspaper on the tray.",
        setting="the apartment study with a newspaper",
        source=NEWSPAPER_SOURCE,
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
    blocked = _draw(
        bubble_state,
        _Judge(
            people=[
                dict(
                    name=NOVELIST,
                    apparent_stage="adult",
                    apparent_age=41,
                    outfit="navy jacket, white shirt, and dark tie",
                )
            ],
            review={
                "visible_action": "newspaper beside a speech bubble",
                "readable_text": ["speech bubble: HELLO"],
                "note": "speech bubble with readable words",
            },
            inspection={"readable_text": ["speech bubble: HELLO"]},
        ),
    )
    assert blocked.redraw_requested or not blocked.consistent
    assert blocked.review_checks.get("readable_text")

    station = AgentState(
        out_dir=str(tmp_path / "station"),
        source_text=STATION_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                face_lock="a dark-haired adult man",
                outfit_lock="navy jacket, white shirt, and dark tie",
            )
        },
    )
    wide = _grounded_panel(
        station,
        panel_id="ch1_p1_s1",
        action="R. stands small in the station concourse buying a newspaper.",
        setting="Vienna train station concourse",
        source=STATION_SOURCE,
        characters=[NOVELIST],
        shot="extreme_wide",
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                outfit="navy jacket, white shirt, and dark tie",
            )
        },
    )
    tools.ensure_shot(station, wide)
    tolerant = tools._look_lock_issues(
        station,
        wide.shot_decision,
        [VisiblePerson(name=NOVELIST, outfit="dark coat", apparent_stage="adult")],
    )
    assert not any("visible outfit contradicts" in issue for issue in tolerant)
    blatant = tools._look_lock_issues(
        station,
        wide.shot_decision,
        [VisiblePerson(name=NOVELIST, outfit="bright red evening gown", apparent_stage="adult")],
    )
    assert any("visible outfit contradicts" in issue for issue in blatant)
    wide_art = _draw(
        station,
        _Judge(
            people=[
                dict(
                    name=NOVELIST,
                    apparent_stage="adult",
                    apparent_age=41,
                    outfit="navy jacket, white shirt, and dark tie",
                )
            ],
            review={
                "visible_action": "a small distant man in a navy jacket at the station",
                "appearance_consistent": False,
                "note": "visible outfit contradicts the stated outfit",
            },
            inspection={"defects": [{"description": "visible outfit contradicts"}]},
        ),
    )
    wide_joined = " ".join(wide_art.issues).casefold()
    assert "visible outfit contradicts" not in wide_joined
    assert wide_art.consistent
