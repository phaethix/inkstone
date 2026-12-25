"""Round 43 stage truth, hands-only review, and uncast-figure fixes.

Round 42 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept a single canonical narrator row, then blocked nine panels for three
structural reasons: ``resolved_cast`` overrode explicit ``@teen`` / ``@child``
plan tags so prompt and review disagreed; genuine hands-only crops were
rejected for unseen stage, age, and hair, while a planned facial reaction
was collapsed to a hands-only envelope; and a one-person cast still had a
second uncast face injected from the peephole or dream beat.
"""

from __future__ import annotations

import asyncio
import re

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

GIRL = "瘦小的女儿"
WIDOW = "会计员的寡妇"
NOVELIST = "著名小说家"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
TEEN_DOOR = "The thin daughter looks toward the opposite door."
TEEN_SOURCE = "我和女同学站在走廊上。瘦小的女儿望着对面的房门。"
DEATH_SOURCE = "我的儿子昨天死了。瘦小的女儿站在走廊上。"
WIDOW_SOURCE = (
    "我的儿子昨天死了。那个寒酸的会计员的寡妇（她总是穿着孝服）和她那尚未长成的瘦小的女儿"
)
WIDOW_ACTION = "The widow and her thin daughter stand by the door."
MEET_ACTION = "The novelist and the thin daughter meet at the door."
HANDS_ACTION = "hands only, no face; his fingers hover over a blank envelope"
FACE_ACTION = (
    "著名小说家@adult lowers the letter one inch; eyes half-lidded, mouth slightly open; "
    "a puff of smoke curls off the cigar in his other hand"
)
PEEPHOLE_ACTION = (
    "Close-up of the girl at the peephole; the face of the famous novelist "
    "appears in the small circular opening."
)
PEEPHOLE_SOURCE = (
    "在我们家的房门上面有一个小小的黄铜窥视孔，透过这个圆形小窗孔一直可以看到你的房门。"
)
DREAM_ACTION = "The thin daughter sits alone; an imagined elderly man with glasses stands nearby."
DREAM_SOURCE = "我梦见的是一个戴眼镜的和蔼可亲的老年人"
GRIEVING_ACTION = "The grieving mother sits beside her dead son's bed."
GRIEVING_SOURCE = "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
NO_SECOND = "no second face or other person visible anywhere in the frame"
STAGE_RE = re.compile(r"stage:\s*(child|teen|adult|elder)")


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


def _letter_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "我的儿子昨天死了。瘦小的女儿站在走廊上。"
            "那个寒酸的会计员的寡妇和她那尚未长成的瘦小的女儿。"
            "我梦见的是一个戴眼镜的和蔼可亲的老年人。"
            "在我们家的房门上面有一个小小的黄铜窥视孔。"
            "然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。"
            "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=GIRL, role="letter writer"),
            CharacterAsset(name=WIDOW, role="widow mother"),
            CharacterAsset(name=NOVELIST, role="famous novelist"),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a thin girl, later a pale adult woman",
                outfit_lock="a dark school dress",
            ),
            WIDOW: BibleCharacter(
                name=WIDOW,
                gender="female",
                role="widow mother",
                narrative_function="parent",
                face_lock="an adult widow in mourning",
                outfit_lock="a dark mourning dress",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a handsome young novelist about 25",
                outfit_lock="a tailored brown tweed jacket",
            ),
        },
    )


def _prompt_stages(prompt: str) -> list[str]:
    return STAGE_RE.findall(prompt.casefold())


def _assert_prompt_review_stage(state, panel, name: str, stage: str) -> None:
    shot = tools.ensure_shot(state, panel)
    person = shot.people[name]
    prompt = tools.panel_prompt(state, panel)
    expected = tools._expected_panel_stage(state, panel, name, person)
    assert person.stage == stage, (name, person.stage, prompt)
    assert expected == stage, (name, expected, person.stage)
    assert f"stage: {stage}" in prompt.casefold()
    if stage in {"child", "teen"}:
        other = "teen" if stage == "child" else "child"
        identity = next(
            part
            for part in prompt.split(". ")
            if part.casefold().startswith("identity:") and f"stage: {stage}" in part.casefold()
        )
        assert f"stage: {other}" not in identity.casefold()


def test_past_teen_plan_is_not_downgraded_to_child_by_daughter_name(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2b",
        action=TEEN_DOOR,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen"),
        },
        source=TEEN_SOURCE,
    )
    _assert_prompt_review_stage(state, panel, GIRL, "teen")
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "child facial proportions" not in prompt
    assert "stage: child" not in prompt


def test_past_teen_plan_is_not_promoted_to_adult_by_letter_death_beat(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2a",
        action="The thin daughter stands in the hallway.",
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen"),
        },
        source=DEATH_SOURCE,
    )
    _assert_prompt_review_stage(state, panel, GIRL, "teen")
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "stage: adult" not in prompt


def test_past_child_daughter_beside_widow_stays_child(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2a",
        action=WIDOW_ACTION,
        characters=[f"{WIDOW}@adult", f"{GIRL}@child"],
        people={
            WIDOW: PanelPerson(timeline="past", label=WIDOW, gender="female", stage="adult"),
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="child"),
        },
        source=WIDOW_SOURCE,
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people[WIDOW].stage == "adult"
    _assert_prompt_review_stage(state, panel, GIRL, "child")
    prompt = tools.panel_prompt(state, panel).casefold()
    assert prompt.count("stage: adult") == 1


def test_present_grieving_narrator_stays_adult(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1",
        action=GRIEVING_ACTION,
        characters=[f"{GIRL}@adult"],
        people={
            GIRL: PanelPerson(timeline="present", label=GIRL, gender="female", stage="adult"),
        },
        timeline="present",
        source=GRIEVING_SOURCE,
    )
    shot = tools.ensure_shot(state, panel)
    woman = shot.people[GIRL]
    assert woman.stage == "adult"
    prompt = tools.panel_prompt(state, panel)
    expected = tools._expected_panel_stage(state, panel, GIRL, woman)
    assert expected == "adult"
    assert "stage: adult" in prompt.casefold()


def test_novelist_and_teen_daughter_keep_planned_stages(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1d",
        action=MEET_ACTION,
        characters=[f"{NOVELIST}@adult", f"{GIRL}@teen"],
        people={
            NOVELIST: PanelPerson(timeline="past", label=NOVELIST, gender="male", stage="child"),
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen"),
        },
        source="你下了车想走进门去。瘦小的女儿站在门口。",
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people[NOVELIST].stage == "adult"
    _assert_prompt_review_stage(state, panel, GIRL, "teen")
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "stage: adult" in prompt
    assert "stage: teen" in prompt
    assert "stage: child" not in prompt


def test_hands_only_review_does_not_require_stage_age_or_hair(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1b",
        action=HANDS_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
                hair="dark hair",
                face="handsome",
            )
        },
        timeline="present",
        shot="extreme_close",
        role="detail",
        source="有一封信字迹陌生，摸上去挺厚，他就先把它搁在一边。",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "hands only, no face, hair, or outfit portrait" in lowered
    shot = tools.ensure_shot(state, panel)
    issues = inventory_issues(
        shot,
        [
            VisiblePerson(
                name=NOVELIST,
                apparent_stage="unknown",
                apparent_age=None,
                action="hands resting on the desk",
                outfit="",
                hair="",
                face="",
            )
        ],
        "hands resting on the desk",
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            readable_text=[],
            defects=[],
        ),
        state=state,
    )
    joined = " ".join(issues).casefold()
    assert "stage not confirmed" not in joined
    assert "age not observed" not in joined
    assert "hair not observed" not in joined

    kept = _draw(
        state,
        _Judge(
            people=[
                {
                    "name": NOVELIST,
                    "apparent_stage": "unknown",
                    "apparent_age": None,
                    "action": "hands resting on the desk",
                    "outfit": "",
                    "hair": "",
                    "face": "",
                }
            ],
            review={
                "visible_action": "hands resting on the desk",
                "issues": [
                    f"{NOVELIST}: stage not confirmed",
                    f"{NOVELIST}: age not observed",
                    f"{NOVELIST}: hair not observed",
                ],
                "note": (
                    f"{NOVELIST}: stage not confirmed; {NOVELIST}: age not observed; "
                    f"{NOVELIST}: hair not observed"
                ),
            },
            inspection={
                "defects": [
                    f"{NOVELIST}: stage not confirmed",
                    f"{NOVELIST}: age not observed",
                    f"{NOVELIST}: hair not observed",
                ]
            },
        ),
    )
    kept_issues = " ".join(kept.issues).casefold()
    assert "stage not confirmed" not in kept_issues
    assert "age not observed" not in kept_issues
    assert "hair not observed" not in kept_issues
    assert kept.consistent is True


def test_planned_facial_reaction_is_not_collapsed_to_hands_only(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1d",
        action=FACE_ACTION,
        shot_action="hands only, no face; envelope and letter on the desk",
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
        shot="close",
        role="reaction",
        source="他不胜惊讶地停了下来",
    )
    shot = tools.ensure_shot(state, panel)
    assert tools._hands_only_panel(panel, shot.action, panel.action) is False
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "eyes half-lidded" in lowered
    assert "mouth slightly open" in lowered
    assert "hands only, no face" not in lowered
    assert "keep faces out of frame" not in lowered
    assert "hands only, no face, hair, or outfit portrait" not in lowered


def test_one_person_peephole_does_not_inject_uncast_novelist_face(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1b",
        action=PEEPHOLE_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen"),
        },
        shot="extreme_close",
        source=PEEPHOLE_SOURCE,
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [GIRL]
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a" in lowered
    assert "face of the famous novelist" not in lowered
    assert "famous novelist" not in lowered
    assert NO_SECOND in lowered
    assert "peephole" in lowered
    _assert_prompt_review_stage(state, panel, GIRL, "teen")


def test_one_person_dream_does_not_inject_imagined_elderly_man(tmp_path):
    state = _letter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2d",
        action=DREAM_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(timeline="past", label=GIRL, gender="female", stage="teen"),
        },
        source=DREAM_SOURCE,
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [GIRL]
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a" in lowered
    assert "elderly man" not in lowered
    assert "imagined elderly" not in lowered
    assert NO_SECOND in lowered
    assert "doorway, or peephole" not in lowered
    _assert_prompt_review_stage(state, panel, GIRL, "teen")
