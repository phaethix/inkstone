"""Round 45 kinship alias, cast, era-wardrobe, and extreme-close fixes.

Round 44 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
stopped Chapter 2 at Turn 3 for four deterministic bugs: ``陌生女人`` and
``陌生女人的母亲`` were queued as an ambiguous alias pair; ``p1s2`` staged a
generic servant beside ``老约翰``; ``p2s2`` dropped the planned narrator and
could collapse the action to ``medium shot;``; ``p2s4`` drew a boy whose bed
was out of frame; ``p1s1`` rejected a period outing jacket because the action
said ``light sport coat``; and ``p1s4`` kept a full-body outfit plus a
legible-salutation demand on an extreme close-up of the letter.
"""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.gates import apply_merge, find_alias_candidates
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter
from core.comic.segmentation import detect_character_aliases
from core.comic.visual_bible import outfit_has_modern_tokens, outfit_violates_era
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
MOTHER = "陌生女人的母亲"
SON = "陌生女人的儿子"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
P1S2_ACTION = (
    "The servant stands at the apartment door while r waits nearby, "
    "holding a yellow leather travelling bag."
)
P2S2_ACTION = (
    "The woman's quill moves across the page, ink wet; her face is lit by "
    "candlelight, anguished yet composed, a tear held back; the boy's bed and "
    "four candles visible over her shoulder."
)
P2S4_ACTION = (
    "The woman sits at the desk in candlelight; the boy's bed is out of frame, "
    "leaving only the quiet of the room."
)
P1S1_ACTION = "r stands beside a vintage car in a light sport coat, hat in hand."
P1S4_ACTION = (
    "Extreme close on the top line of the first page of the letter, r's eye "
    "reflected on the paper; the handwritten Chinese salutation is legible; "
    "his reflection in the page shows a stopped, wide-eyed face."
)
PERIOD_SPORT_REWRITE = (
    "period early-1900s tailored light wool outing jacket over a waistcoat, white shirt, and tie"
)
BLANK_CREAM_PAPER = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
)
NOVELIST_OUTFIT = "a dark wool overcoat over a white shirt and a dark cravat"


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
    binding: ShotBinding | None = None,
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
        binding=binding,
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _chapter_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "仆人老约翰。著名小说家。陌生女人。我的儿子昨天死了。一身迷人的运动服, 帽子拿在手里。"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="author of the anonymous letter"),
            CharacterAsset(name=MOTHER, role="the unknown woman's mother"),
            CharacterAsset(name=SON, role="the writer's dead son"),
            CharacterAsset(name=NOVELIST, role="famous novelist", aliases=["r"]),
            CharacterAsset(name=SERVANT, role="old servant", aliases=["John", "仆人"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="author of the anonymous letter",
                narrative_function="letter_writer",
                face_lock="a pale adult woman about 41",
                hair_lock="dark hair",
                outfit_lock="a dark wool dress",
                aliases=["the woman", "the unknown woman"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the unknown woman's mother",
                narrative_function="parent",
                face_lock="an older woman",
                outfit_lock="a dark wool dress",
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the writer's dead son",
                narrative_function="child",
                face_lock="a young boy",
                hair_lock="dark hair",
                outfit_lock="a thin white shirt",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man about 41 years old",
                hair_lock="dark hair",
                outfit_lock=NOVELIST_OUTFIT,
                aliases=["r", "作家", "小说家"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="old butler",
                narrative_function="servant",
                face_lock="elderly man in his 60s-70s",
                hair_lock="gray-white hair",
                outfit_lock="dark servant clothes",
                aliases=["John", "仆人"],
            ),
        },
    )


def test_kinship_possessive_names_are_never_alias_candidates():
    pairs = [
        (NARRATOR, MOTHER),
        (NARRATOR, SON),
        (NARRATOR, "陌生女人的女儿"),
        ("the stranger woman", "the stranger woman's mother"),
        ("r", "r's father"),
    ]
    for left, right in pairs:
        found = find_alias_candidates([left, right])
        assert found == [], (left, right, found)
        suggestions = detect_character_aliases(
            {left: CharacterAsset(name=left)},
            [right],
        )
        assert suggestions == [], (left, right, suggestions)
    contained = find_alias_candidates(["祥子", "骆驼祥子"])
    assert len(contained) == 1
    assert {contained[0].alias, contained[0].canonical} == {"祥子", "骆驼祥子"}


def test_kinship_possessive_pair_is_not_merged(tmp_path):
    state = _chapter_state(tmp_path)
    assert apply_merge(state, NARRATOR, MOTHER) is False
    assert NARRATOR in {character.name for character in state.characters}
    assert MOTHER in {character.name for character in state.characters}
    assert NARRATOR in state.bible
    assert MOTHER in state.bible


def test_named_servant_collapses_generic_servant_role(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1s2",
        action=P1S2_ACTION,
        characters=[f"{SERVANT}@adult", f"{NOVELIST}@adult"],
        people={
            "the servant": PanelPerson(
                timeline="present",
                label="the servant",
                gender="male",
                stage="adult",
            ),
            SERVANT: PanelPerson(
                timeline="present",
                label=SERVANT,
                gender="male",
                stage="adult",
            ),
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
            ),
        },
        source="仆人站在门口。",
    )
    shot = tools.ensure_shot(state, panel)
    names = set(shot.people)
    resolved = set(panel.resolved_cast or {})
    assert "the servant" not in names
    assert "servant" not in names
    assert SERVANT in names
    assert NOVELIST in names
    assert names == resolved
    assert len(names) == 2


def test_planned_narrator_survives_dialogue_son_and_keeps_action(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p2s2",
        action=P2S2_ACTION,
        characters=[f"{NARRATOR}@adult"],
        people={
            SON: PanelPerson(
                timeline="present",
                label=SON,
                gender="male",
                stage="adult",
            )
        },
        source="我的儿子昨天死了",
        shot="medium",
        shot_action=f"medium shot; {P2S2_ACTION}",
        binding=ShotBinding(
            narrator=NARRATOR,
            narrator_span="我的儿子昨天死了",
            subjects=[ActionSubject(name=SON)],
        ),
    )
    shot = tools.ensure_shot(state, panel)
    assert NARRATOR in shot.people
    assert shot.people[NARRATOR].stage == "adult"
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "quill" in lowered
    assert "candlelight" in lowered
    assert "medium shot;" in lowered
    action_tail = lowered.split("medium shot;", 1)[-1]
    assert "quill" in action_tail
    stripped = tools._strip_uncast_from_action(state, panel, f"medium shot; {P2S2_ACTION}")
    assert stripped.strip() not in {"", "medium shot;", "medium shot"}
    assert "quill" in stripped.casefold()


def test_out_of_frame_boy_bed_excludes_son_from_cast(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p2s4",
        action=P2S4_ACTION,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
            )
        },
        source="房间里只剩下寂静。",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR]
    assert SON not in (panel.resolved_cast or {})
    prompt = tools.panel_prompt(state, panel).casefold()
    assert SON not in prompt
    assert "young boy" not in prompt


def test_period_sport_coat_rewrites_and_is_not_modern_athleisure(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1s1",
        action=P1S1_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                outfit="a light sport coat",
            )
        },
        source="一身迷人的运动服, 帽子拿在手里",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "sport coat" not in lowered
    assert "运动服" not in prompt
    assert PERIOD_SPORT_REWRITE in lowered
    assert not outfit_has_modern_tokens("a light sport coat")
    assert not outfit_has_modern_tokens("tailored tan wool outing jacket")
    assert not outfit_has_modern_tokens("period suit jacket")
    assert outfit_has_modern_tokens("athleisure hoodie and sneakers")
    assert not outfit_violates_era("a light sport coat", era=ERA, style_guide=STYLE)
    assert not outfit_violates_era("tailored tan wool outing jacket", era=ERA, style_guide=STYLE)
    assert outfit_violates_era("一身迷人的运动服", era=ERA, style_guide=STYLE)
    assert outfit_violates_era("athleisure hoodie and sneakers", era=ERA, style_guide=STYLE)
    shot = tools.ensure_shot(state, panel)
    issues = tools._look_lock_issues(
        state,
        shot,
        [
            VisiblePerson(
                name=NOVELIST,
                apparent_stage="adult",
                outfit="tan wool jacket, waistcoat, tie, and fedora",
                hair="dark hair",
            )
        ],
        panel,
    )
    assert not any("era wardrobe" in issue for issue in issues)


def test_extreme_close_letter_omits_outfit_and_neutralizes_salutation(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p1s4",
        action=P1S4_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                outfit=NOVELIST_OUTFIT,
            )
        },
        source="信的第一页",
        shot="extreme_close",
        role="detail",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "outfit:" not in lowered
    assert "overcoat" not in lowered
    assert "cravat" not in lowered
    assert "salutation" not in lowered
    assert "top line of the first page" not in lowered
    assert "is legible" not in lowered
    assert BLANK_CREAM_PAPER in lowered
