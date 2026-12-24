"""Round 40 empty-panel cast, stage bleed, blank envelope, and close-up fixes.

Round 39 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
drew all 8/8 panels in both chapters, then left six surgical bugs: an
``empty of people`` corridor still kept the teen narrator in
``resolved_cast``; ``@elder`` / ``@teen`` (or a panel-level stage fallback)
bled onto a co-present adult; an unmarked blank envelope dropped ``blank``
and injected cursive ink, then a hands-only review demanded a two-handed
lift; a wide deathbed shot mixed in tight ``hands_only`` crop rules; an
extreme close-up of knuckles emitted a full-person identity block; and
``the girl's face goes pale`` bound to the mother instead of the teen girl.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotDecision,
)

NOVELIST = "著名小说家"
SERVANT = "老约翰"
TEEN = "十三岁的我"
MOTHER = "母亲"
NARRATOR = "陌生女人"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
EMPTY_ACTION = (
    "A wide, bare corridor with two doors opposite each other; time compressed, empty of people."
)
EMPTY_GROUNDED = "no people present"
ENVELOPE_ACTION = (
    "His hand lifts the thick, unmarked envelope from the tray; "
    "the envelope is blank on every side, no stamp, no signature."
)
ENVELOPE_SOURCE = (
    "有一封信字迹陌生，摸上去挺厚。无论信封还是信纸都没写上寄信人的地址，甚至连个签名也没有。"
)
WIDE_BED = (
    "A child's narrow bed with white sheets, four lit candles at the corners, "
    "the small body still; a fifth candle's flame is carried toward a desk in the foreground."
)
KNUCKLES = (
    "Extreme close-up of her knuckles on the door, no sound, no answer; "
    "then the cold floor under her chin."
)
PALE_FACE = "The mother looks at the girl; the girl's face goes pale."
INK_RULE = "visible dark ink cursive handwriting lines and strokes across the stationery"
CROP_RULE = "crop tightly to the named detail"
HANDS_ONLY_RULE = "hands only, no face, hair, or outfit portrait"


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
    shot_action: str = "",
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
        action=shot_action or action,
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
        source_text="著名小说家今年四十一岁。仆人老约翰头发灰白。" + ENVELOPE_SOURCE,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=SERVANT, role="old servant"),
        ],
        bible={
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man about 41 years old",
                outfit_lock="tailored brown tweed wool jacket",
                aliases=["作家", "小说家"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old butler",
                narrative_function="servant",
                face_lock="elderly man in his 60s-70s",
                hair_lock="gray-white hair",
                outfit_lock="dark servant clothes",
                aliases=["John", "old John", "butler", "仆人"],
            ),
        },
    )


def _ch2_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text="你在我生活出现的时候，我十三岁。我母亲站在门口。我的脸刷的一下发白了。",
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=TEEN, role="letter writer"),
            CharacterAsset(name=MOTHER, role="mother"),
        ],
        bible={
            TEEN: BibleCharacter(
                name=TEEN,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="13–15 features, round cheeks, no age lines",
                identity_line=f"identity: {TEEN} (female, child)",
                outfit_lock="a navy schoolgirl dress with a white collar",
                aliases=["narrator", "我", "女孩"],
                stage_faces={"teen@past": "13–15 features, round cheeks, no age lines"},
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="mother",
                narrative_function="parent",
                face_lock="an adult woman, pale, reserved",
                outfit_lock="a dark mourning dress",
                aliases=["mother"],
            ),
        },
    )


def test_empty_of_people_panel_clears_resolved_cast(tmp_path):
    state = _ch2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch02_p2_a",
        action=EMPTY_ACTION,
        characters=[f"{TEEN}@teen"],
        people={
            TEEN: PanelPerson(
                timeline="past",
                label=TEEN,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        timeline="past",
        setting="a bare corridor",
        source="走廊里空无一人",
        shot="wide",
        shot_action=EMPTY_GROUNDED,
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are" not in lowered
    assert "person a" not in lowered
    assert TEEN not in prompt
    assert "identity:" not in lowered
    assert "no people" in lowered or "scenery only" in lowered

    for cue in ("no one in the corridor", "empty corridor", "无人", "空无一人"):
        empty = _grounded_panel(
            state,
            panel_id="ch02_p2_a",
            action=f"A wide corridor; {cue}.",
            characters=[f"{TEEN}@teen"],
            people={
                TEEN: PanelPerson(
                    timeline="past",
                    label=TEEN,
                    gender="female",
                    stage="teen",
                    age=13,
                )
            },
            timeline="past",
            setting="a bare corridor",
            source="走廊里空无一人",
            shot="wide",
        )
        tools.ensure_shot(state, empty)
        assert empty.resolved_cast == {}, cue
        drawn = tools.panel_prompt(state, empty).casefold()
        assert "the only people in the image are" not in drawn, cue


def test_co_present_adult_keeps_own_stage_against_elder_or_teen_bleed(tmp_path):
    state = _ch1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1d",
        action="An elderly servant stands beside the novelist in the study.",
        characters=[NOVELIST, f"{SERVANT}@elder"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                face="elderly man in his 60s-70s",
                hair="gray-white hair",
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=68,
                face="elderly man in his 60s-70s",
                hair="gray-white hair",
            ),
        },
        setting="the study",
        source="仆人告诉他，在他离家期间有两位客人来访。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    novelist = shot.people[NOVELIST]
    servant = shot.people[SERVANT]
    assert novelist.stage == "adult"
    assert novelist.age == 41
    assert servant.stage == "elder"
    prompt = tools.panel_prompt(state, panel)
    identities = [part for part in prompt.split(". ") if part.casefold().startswith("identity:")]
    novelist_line = next(part for part in identities if "stage: adult" in part.casefold())
    servant_line = next(part for part in identities if "stage: elder" in part.casefold())
    assert "gray-white hair" not in novelist_line.casefold()
    assert "elderly man in his 60s-70s" not in novelist_line.casefold()
    assert (
        "gray-white hair" in servant_line.casefold() or "white-gray hair" in servant_line.casefold()
    )

    state = _ch2_state(tmp_path)
    mother_panel = _grounded_panel(
        state,
        panel_id="ch02_p2_b",
        action=PALE_FACE,
        characters=[f"{MOTHER}@adult", f"{TEEN}@teen"],
        people={
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
                face="teen facial proportions, round cheeks, no age lines",
            ),
            TEEN: PanelPerson(
                timeline="past",
                label=TEEN,
                gender="female",
                stage="teen",
                age=13,
            ),
        },
        timeline="past",
        setting="the doorway",
        source="我的脸刷的一下发白了",
        shot="medium",
    )
    shot = tools.ensure_shot(state, mother_panel)
    assert shot.people[MOTHER].stage == "adult"
    assert shot.people[TEEN].stage == "teen"
    drawn = tools.panel_prompt(state, mother_panel)
    mother_identity = next(
        part
        for part in drawn.split(". ")
        if part.casefold().startswith("identity:") and "person a" in part.casefold()
    )
    assert "stage: adult" in mother_identity.casefold()
    assert "stage: teen" not in mother_identity.casefold()
    assert "teen facial proportions" not in mother_identity.casefold()


def test_blank_unmarked_envelope_keeps_blank_and_hands_only_review(tmp_path):
    state = _ch1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1b",
        action=ENVELOPE_ACTION,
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
        setting="the study tray",
        source=ENVELOPE_SOURCE,
        shot="extreme_close",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "blank" in lowered
    assert INK_RULE not in lowered
    assert "never blank paper" not in lowered
    assert tools._blank_paper_mode(panel) is True
    assert tools._handwritten_ink_page(panel) is False

    art = _draw(
        state,
        _Judge(
            people=[
                dict(
                    name="unknown",
                    apparent_stage="adult",
                    outfit="white cuff",
                    action="a single right hand with a white cuff lifts an envelope",
                )
            ],
            review={
                "consistent": False,
                "visible_action": "Only a single right hand with a white cuff is shown",
                "missing_named": True,
                "action_consistent": False,
                "note": (
                    "Only a single right hand with a white cuff is shown; "
                    "a two-handed lift is not depicted"
                ),
            },
            inspection={
                "people_match": False,
                "action_matches": False,
                "defects": [
                    "Only a single right hand with a white cuff is shown; "
                    "a two-handed lift is not depicted",
                    "visible inventory does not confirm exactly the depicted people",
                ],
            },
        ),
    )
    issues = " ".join(art.issues).casefold()
    assert "two-handed" not in issues
    assert "missing_named" not in issues
    assert art.review_checks.get("missing_named") is not True
    assert art.consistent is True
    assert not art.redraw_requested


def test_wide_room_shot_does_not_use_hands_only_tight_crop(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
            "我把第五支蜡烛取过来放在这张桌子上"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        characters=[CharacterAsset(name=NARRATOR, role="letter writer")],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale adult woman",
                outfit_lock="a dark wool walking dress",
            )
        },
    )
    panel = _grounded_panel(
        state,
        panel_id="p2b",
        action=WIDE_BED,
        characters=[NARRATOR],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
                age=41,
            )
        },
        setting="the sickroom",
        source="床的四角高高地燃着四支蜡烛。我把第五支蜡烛取过来放在这张桌子上",
        shot="wide",
        role="detail",
        shot_action="hands only, no face; " + WIDE_BED,
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "wide shot" in lowered
    assert CROP_RULE not in lowered
    assert HANDS_ONLY_RULE not in lowered
    assert "hands and prop only, no faces" not in lowered
    assert "do not pull back to a half-body or full-body view" not in lowered


def test_knuckle_extreme_close_up_suppresses_full_person_identity(tmp_path):
    state = _ch2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch02_p2_d",
        action=KNUCKLES,
        characters=[f"{TEEN}@teen"],
        people={
            TEEN: PanelPerson(
                timeline="past",
                label=TEEN,
                gender="female",
                stage="teen",
                age=13,
                outfit="a navy schoolgirl dress with a white collar",
                face="13–15 features, round cheeks, no age lines",
            )
        },
        timeline="past",
        setting="the closed door",
        source="用指头去按你的门铃",
        shot="extreme_close",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "extreme close-up" in lowered
    assert "schoolgirl dress" not in lowered
    assert "outfit:" not in lowered
    assert "13–15 features" not in prompt
    assert "about 13 years old" not in lowered
    assert "no people, no figures in frame" not in lowered
    assert "person a" in lowered
    assert HANDS_ONLY_RULE in lowered or "hands and prop only" in lowered


def test_the_girl_binds_to_teen_person_never_the_mother(tmp_path):
    state = _ch2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch02_p2_b",
        action=PALE_FACE,
        characters=[f"{MOTHER}@adult", f"{TEEN}@teen"],
        people={
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
            ),
            TEEN: PanelPerson(
                timeline="past",
                label=TEEN,
                gender="female",
                stage="teen",
                age=13,
            ),
        },
        timeline="past",
        setting="the doorway",
        source="我的脸刷的一下发白了",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    girl_tag = tools._person_tag_for_label(TEEN, state, shot)
    mother_tag = tools._person_tag_for_label(MOTHER, state, shot)
    assert girl_tag and mother_tag and girl_tag != mother_tag
    for text in (
        "the girl's face goes pale",
        "the girl waits by the door",
        "the teen girl waits by the door",
        "女孩的脸变得苍白",
        "女孩站在门口",
    ):
        neutralized = tools._neutralize_possessive_refs(text, state, shot)
        folded = neutralized.casefold()
        assert girl_tag.casefold() in folded, text
        assert f"{mother_tag.casefold()}'s face" not in folded, text
        assert "the girl" not in folded, text
        assert "the teen girl" not in folded, text
        assert "女孩" not in neutralized, text
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert f"{girl_tag.casefold()}'s face goes pale" in lowered
    assert f"{mother_tag.casefold()}'s face goes pale" not in lowered
    assert "the girl's" not in lowered
