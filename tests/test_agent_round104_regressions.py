"""Round 104 regressions: planned action restore, halo strip, dusting cast, invented hair."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.panel_scene import drawing_references
from core.agent.state import AgentState, BibleCharacter
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

NOVELIST = "他"
SERVANT = "老约翰"
WRITER = "她"
ADULT_OUTFIT = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
BUTLER_OUTFIT = "dark formal butler uniform, white gloves, period 1900s Vienna"


def _state() -> AgentState:
    state = AgentState(
        source_path="letter.txt",
        source_text=(
            "著名小说家R清晨返回维也纳。小个子的男仆老约翰在行李架旁等候。"
            "你的身边就出现了一个光圈，一种富有、奇特、神秘的氛围。"
            "仆人用掸子把书上的灰尘掸掉。"
            "我那时才十三岁。"
        ),
        out_dir="out",
        era="1900s",
        style_guide="manhua/comic style: clean black ink line art",
        image_budget=20,
        chat_budget=100,
        max_turns=50,
    )
    rows = [
        BibleCharacter(
            name=NOVELIST,
            role="the young novelist",
            gender="male",
            narrative_function="letter_reader",
            outfit_lock=ADULT_OUTFIT,
            hair_lock="short, glossy, dark hair",
            stage_outfits={"adult@present": ADULT_OUTFIT},
        ),
        BibleCharacter(
            name=SERVANT,
            role="the novelist's elderly male servant",
            gender="male",
            narrative_function="servant",
            outfit_lock=BUTLER_OUTFIT,
            hair_lock="short grey hair, neatly combed",
            stage_outfits={"elder@present": BUTLER_OUTFIT},
            aliases=["约翰", "小个子的男仆"],
        ),
        BibleCharacter(
            name=WRITER,
            role="13-year-old girl narrator",
            gender="female",
            narrative_function="letter_writer",
            outfit_lock="modest dark dress, period-appropriate 1900s Vienna child's clothing",
            stage_outfits={
                "teen@past": "modest dark dress, period-appropriate 1900s Vienna child's clothing"
            },
        ),
    ]
    for row in rows:
        state.bible[row.name] = row
        state.characters.append(CharacterAsset(name=row.name, role=row.role))
    return state


def _stamp(state: AgentState, spec: PagePanelSpec) -> PagePanelSpec:
    shot = spec.shot_decision
    assert shot is not None
    shot.complete = True
    shot.inputs = grounding.fingerprint(state, spec, shot)
    return spec


def test_cjk_label_shot_action_restores_planned_english_beat() -> None:
    """Camera+CJK label dumps must not displace a planned English platform beat."""
    planned = (
        f"{NOVELIST} exits the platform with a folded newspaper in one hand, "
        f"coat collar raised; old约翰 stands near the luggage rack waiting quietly."
    )
    current = "wide; 老约翰: 在火车站买了一份报纸"
    assert grounding.planned_action_displaced(planned, current) is True

    state = _state()
    spec = PagePanelSpec(
        panel_id="p1_1",
        shot="wide",
        timeline="present",
        characters=[f"{SERVANT}@elder", f"{NOVELIST}@adult"],
        action=planned,
        setting_ref="train station platform, tiled floor, early morning light",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action=current,
            setting="train station platform, tiled floor, early morning light",
            people={
                SERVANT: PanelPerson(
                    label=SERVANT,
                    gender="male",
                    stage="elder",
                    timeline="present",
                    hair="头发灰白",
                    outfit=BUTLER_OUTFIT,
                ),
                NOVELIST: PanelPerson(
                    label=NOVELIST,
                    gender="male",
                    stage="adult",
                    timeline="present",
                    age=41,
                    outfit=ADULT_OUTFIT,
                ),
            },
            binding=ShotBinding(
                subjects=[
                    ActionSubject(name=SERVANT),
                    ActionSubject(name=NOVELIST),
                ]
            ),
        ),
    )
    _stamp(state, spec)
    shot = tools.ensure_shot(state, spec)
    assert "exits the platform" in shot.action
    assert "luggage rack" in shot.action
    tags, neutral = drawing_references(state, shot)
    assert tags[NOVELIST] == "person B"
    assert tags[SERVANT] == "person A"
    rewritten = neutral(planned)
    assert "person B exits" in rewritten
    assert "person A stands" in rewritten
    assert "old约翰" not in rewritten
    prompt = tools.panel_prompt(state, spec)
    assert "tweed" in prompt.casefold()
    assert "butler uniform" in prompt.casefold()
    assert "named John" not in prompt
    assert "exits the platform" in prompt


def test_strip_figurative_halo_from_setting() -> None:
    """Literary 光圈 / glowing halo metaphors must not become literal light FX."""
    chinese = (
        "apartment doorway and hallway; 你自己还没有进入我的生活，你的身边就出现了一个光圈，"
        "一种富有、奇特、神秘的氛围--我们住在这幢郊区房子里的人一直非常好奇"
    )
    cleaned = tools._strip_figurative_atmosphere(chinese)
    assert "光圈" not in cleaned
    assert "神秘的氛围" not in cleaned
    assert "doorway" in cleaned.casefold() or "hallway" in cleaned.casefold()

    english = (
        "A narrow apartment doorway and hallway. A faint glowing halo surrounds "
        "the stranger, casting a rich, exotic, and mysterious aura."
    )
    cleaned_en = tools._strip_figurative_atmosphere(english)
    assert "halo" not in cleaned_en.casefold()
    assert "aura" not in cleaned_en.casefold()
    assert "doorway" in cleaned_en.casefold() or "hallway" in cleaned_en.casefold()


def test_dusting_older_figure_binds_servant_and_locks_crouch() -> None:
    """An older figure dusting books binds the servant and injects a crouch pose lock."""
    state = _state()
    action = (
        "The thirteen-year-old girl stands in her doorway, one hand flat on the wooden frame, "
        "her eyes following a pile of strange books being dusted by an older the cloth; "
        "the hallway floorboards creak beneath her small shoes."
    )
    repaired = tools._repair_truncated_older_cloth(action)
    assert "dusted by an older figure holding a cloth" in repaired
    assert "an older the cloth" not in repaired

    setting = (
        "apartment doorway and hallway; 你自己还没有进入我的生活，你的身边就出现了一个光圈，"
        "一种富有、奇特、神秘的氛围"
    )
    spec = PagePanelSpec(
        panel_id="p2_3",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
        action=action,
        setting_ref="",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="past",
            action=action,
            setting=setting,
            people={
                WRITER: PanelPerson(
                    label=WRITER,
                    gender="female",
                    stage="teen",
                    timeline="past",
                    age=13,
                    outfit="modest dark dress, period-appropriate 1900s Vienna child's clothing",
                )
            },
            binding=ShotBinding(subjects=[ActionSubject(name=WRITER)]),
        ),
    )
    _stamp(state, spec)
    shot = tools.ensure_shot(state, spec)
    assert SERVANT in shot.people, list(shot.people)
    assert shot.people[SERVANT].gender == "male"
    assert "dusted by an older figure holding a cloth" in shot.action
    prompt = tools.panel_prompt(state, spec)
    assert "person B" in prompt or SERVANT in str(shot.people)
    assert "crouch" in prompt.casefold() or "kneel" in prompt.casefold()
    assert "faint glowing halo" not in prompt.casefold()
    assert "the only people in the image are: person A" not in prompt


def test_invented_schoolgirl_hair_hedge_stripped() -> None:
    """Unevidenced 'short dark hair (typical for a 1900s schoolgirl)' must not reach prompts."""
    invented = "short dark hair (typical for a 1900s schoolgirl)"
    assert tools._strip_invented_hair_hedge(invented) == ""
    assert tools._strip_invented_hair_hedge("long brown hair") == "long brown hair"

    state = _state()
    action = (
        "In the cold hallway, the girl reaches a trembling fingertip toward the doorbell, "
        "her face pale and eyes wide with fear and hope; the hallway light is dim."
    )
    spec = PagePanelSpec(
        panel_id="P7",
        shot="medium",
        timeline="past",
        characters=[f"{WRITER}@teen"],
        action=action,
        setting_ref="cold hallway, dim light",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="past",
            action=action,
            setting="cold hallway, dim light",
            people={
                WRITER: PanelPerson(
                    label=WRITER,
                    gender="female",
                    stage="teen",
                    timeline="past",
                    age=15,
                    hair=invented,
                    outfit="modest dark dress, period-appropriate 1900s Vienna child's clothing",
                )
            },
            binding=ShotBinding(subjects=[ActionSubject(name=WRITER)]),
        ),
    )
    _stamp(state, spec)
    prompt = tools.panel_prompt(state, spec)
    assert "short dark hair" not in prompt.casefold()
    assert "typical for" not in prompt.casefold()
