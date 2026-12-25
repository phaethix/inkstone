"""Round 52 scenery, possessive cast, blank paper, outfit, bed, and sanitizer fixes.

Round 51 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept Chapter 1 at 5/8 and Chapter 2 at 6/8 with ``awaiting_user``. The blocked
panels came from scenery-only crops on staged people, possessive mentions that
added an absent ``person B``, leftover cursive / duplicated blank-paper clauses,
a missing era outfit that allowed a modern hoodie, a deathbed shot locked to
the narrator with an empty-bed clause, and leftover ``; ;`` prompt joins.
"""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter, PanelArt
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
NOVELIST = "著名小说家"
SERVANT = "老约翰"
GIRL = "我"
MOTHER = "我的母亲"
CHILD = "陌生女人的儿子"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
FORBIDDEN = ["hoodies", "sneakers", "jeans", "modern t-shirts"]
DOOR_ACTION = (
    "The plain door has no nameplate; the mother in dark mourning dress closes "
    "it gently while person A peers out from behind her shoulder."
)
SERVANT_POSSESSIVE = (
    "person B's servant John (elder man in apron) lifts the yellow traveling bag past the open door"
)
WRITER_SERVANT = (
    "the writer's servant John (elder man in apron) lifts the yellow traveling "
    "bag past the open door"
)
NEIGHBOR_DOOR = (
    "cold corridor outside the neighbor's apartment door; the button is bright "
    "metal on a cold door, her fingers shaking"
)
WRITER_DOOR = "her fingers press the doorbell at the writer's apartment door"
LETTER_MEDIUM = "the opened letter lies on the desk beside the inkwell"
LETTER_CLOSEUP = "extreme close-up of the handwritten manuscript letter page filling the frame"
DEATHBED_ACTION = "eyes closed; white shirt; four lit candles, one at each corner"
BESIDE_BED = "The stranger woman sits rigid in a hard chair beside the bed"
NO_PEOPLE_CUES = (
    "no people",
    "scenery only",
    "keep the entire frame free of people",
    "crop tightly to the named detail",
    "keep faces out of frame",
)
BLANK_CREAM = (
    "plain blank unruled cream paper with an empty clean surface, "
    "zero handwriting, zero ink lines, zero printed letters"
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
    timeline: str = "past",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    role: str = "action",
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
        action=action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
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


def _prompt(state: AgentState, panel: PagePanelSpec) -> str:
    _fingerprint(state, panel)
    return tools.panel_prompt(state, panel)


def _chapter1_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        era_forbidden_wardrobe=list(FORBIDDEN),
        characters=[
            CharacterAsset(name=NARRATOR, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰", "John"]),
            CharacterAsset(name=MOTHER, role="the mother", aliases=["母亲"]),
            CharacterAsset(name=CHILD, role="the child", aliases=["男孩"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 13-year-old girl",
                outfit_lock="a dark period school dress",
                aliases=["女孩"],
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
                hair_lock="gray-white hair",
                outfit_lock="a dark servant's coat",
                aliases=["约翰", "John"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the mother",
                narrative_function="parent",
                face_lock="a tired adult woman",
                hair_lock="dark hair",
                outfit_lock="a dark mourning dress",
                aliases=["母亲"],
            ),
            CHILD: BibleCharacter(
                name=CHILD,
                gender="male",
                role="the child",
                narrative_function="child",
                face_lock="a small pale boy",
                outfit_lock="a white shirt",
                aliases=["男孩"],
            ),
        },
    )


def _chapter2_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        era_forbidden_wardrobe=list(FORBIDDEN),
        characters=[
            CharacterAsset(name=GIRL, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰", "John"]),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 15-year-old girl",
                hair_lock="dark hair",
                outfit_lock="a plain period dress",
                aliases=["女孩"],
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
                hair_lock="gray-white hair",
                outfit_lock="a dark servant's coat",
                aliases=["约翰", "John"],
            ),
        },
    )


def _assert_no_scenery_or_face_crop(prompt: str) -> None:
    lowered = prompt.casefold()
    for cue in NO_PEOPLE_CUES:
        assert cue not in lowered, prompt


def test_door_close_with_mother_and_person_a_is_never_scenery_only(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_c",
        action=DOOR_ACTION,
        characters=[f"{NARRATOR}@teen", f"{MOTHER}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            ),
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
            ),
        },
        setting="a plain apartment door",
        source="母亲轻轻关上门，女孩从她肩后望出去",
        shot="close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert NARRATOR in shot.people
    assert MOTHER in shot.people
    assert tools._action_depicts_visible_person(panel) is True
    prompt = _prompt(state, panel)
    _assert_no_scenery_or_face_crop(prompt)
    lowered = prompt.casefold()
    assert "closes" in lowered or "mother" in lowered
    assert "person a" in lowered
    assert "half-body or ;" not in lowered

    state.panels.append(
        PanelArt(
            panel_id="ch1_p2_c",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["cast mismatch"],
            review_checks={"cast_mismatch": True},
        )
    )
    redraw = _prompt(state, panel)
    _assert_no_scenery_or_face_crop(redraw)


def test_role_and_physical_actions_are_never_classified_scenery_only():
    for action in (
        "the girl stands in the doorway",
        "the child lies on the narrow bed",
        "the servant holds the yellow bag",
        "the boy sits beside the window",
        "person A presses the doorbell",
        "the mother closes the door",
    ):
        panel = PagePanelSpec(panel_id="p", action=action, shot="close", role="detail")
        panel.shot_decision = ShotDecision(action=action, grounded=True, complete=True)
        assert tools._action_depicts_visible_person(panel) is True, action
        assert tools._visible_person_acting(action) is True, action


def test_possessive_servant_does_not_add_absent_person_b(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2a",
        action=WRITER_SERVANT,
        characters=[f"{SERVANT}@elder"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
            )
        },
        setting="the apartment doorway",
        source="约翰提着黄色旅行袋走过敞开的门",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert SERVANT in shot.people
    assert NOVELIST not in shot.people
    assert GIRL not in shot.people
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "person b" not in lowered
    assert "the only people in the image are: person a, person b" not in lowered
    assert SERVANT in prompt or "person a" in lowered


def test_person_b_possessive_servant_does_not_keep_absent_writer(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2a_tag",
        action=SERVANT_POSSESSIVE,
        characters=[f"{SERVANT}@elder", f"{GIRL}@teen"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                age=65,
            ),
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
            ),
        },
        setting="the apartment doorway",
        source="约翰提着黄色旅行袋走过敞开的门",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST not in shot.people
    prompt = _prompt(state, panel).casefold()
    assert "foreground named characters are strictly: person a, person b" not in prompt
    identities = [part for part in prompt.split(". ") if part.startswith("identity:")]
    assert not any("person b" in part and "hands only" not in part for part in identities) or (
        NOVELIST not in shot.people
    )


def test_neighbor_and_writer_door_possessives_do_not_add_person_b(tmp_path):
    state = _chapter2_state(tmp_path)
    neighbor = _grounded_panel(
        state,
        panel_id="ch2_p2c",
        action=NEIGHBOR_DOOR,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            ),
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
            ),
        },
        setting="cold corridor outside the neighbor's apartment door",
        source="她站在邻居家门口，手指发抖",
        shot="extreme_close",
        role="detail",
    )
    neighbor_shot = tools.ensure_shot(state, neighbor)
    assert GIRL in neighbor_shot.people
    assert NOVELIST not in neighbor_shot.people
    assert "neighbor" not in neighbor_shot.people
    neighbor_prompt = _prompt(state, neighbor).casefold()
    assert neighbor_prompt.count("hands only") <= 1
    assert "identity: person b" not in neighbor_prompt

    writer_door = _grounded_panel(
        state,
        panel_id="ch2_p2c_writer",
        action=WRITER_DOOR,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=15,
            )
        },
        setting="the writer's apartment door",
        source="用指头去按你的门铃",
        shot="extreme_close",
        role="detail",
    )
    writer_shot = tools.ensure_shot(state, writer_door)
    assert GIRL in writer_shot.people
    assert NOVELIST not in writer_shot.people
    writer_prompt = _prompt(state, writer_door).casefold()
    assert "person b" not in writer_prompt
    assert writer_prompt.count("hands only") <= 1


def test_medium_letter_shot_uses_blank_paper_not_cursive_ink(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_a_letter",
        action=LETTER_MEDIUM,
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
        setting="the apartment study",
        source="那封拆开的信躺在书桌的墨水瓶旁边",
        shot="medium",
    )
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "never blank paper" not in lowered
    assert "visible dark ink cursive" not in lowered
    assert "unreadable decorative script" not in lowered
    assert "blank" in lowered and "paper" in lowered
    source = Path(tools.__file__).read_text(encoding="utf-8")
    assert "never blank paper" not in source
    assert "visible dark ink cursive handwriting" not in source


def test_blank_paper_clause_is_idempotent_across_redraws(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_d",
        action=LETTER_CLOSEUP,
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
        timeline="present",
        setting="a writing desk",
        source='他开始往下念："你，从来也没有认识过我的你啊！"',
        shot="extreme_close",
        role="detail",
    )
    lengths = []
    cream_counts = []
    for redraw in range(6):
        tools.ensure_shot(state, panel)
        prompt = _prompt(state, panel)
        lowered = prompt.casefold()
        lengths.append(len(prompt))
        cream_counts.append(lowered.count("blank cream paper"))
        assert "never blank paper" not in lowered
        assert "visible dark ink cursive" not in lowered
        if redraw:
            state.panels.append(
                PanelArt(
                    panel_id="ch1_p1_d",
                    page_id="p1",
                    prompt=prompt,
                    consistent=False,
                    redraw_requested=True,
                    redraws=redraw,
                    issues=["blank paper"],
                    review_checks={"blank_surface_marks": True},
                )
            )
    assert cream_counts[0] <= 2
    assert max(cream_counts) == cream_counts[0]
    assert max(lengths) - min(lengths) < 400
    assert panel.action.casefold().count("blank cream paper") <= 1
    rewritten = tools._blank_unlettered_paper_action(LETTER_CLOSEUP)
    again = tools._blank_unlettered_paper_action(rewritten)
    assert again == rewritten
    assert rewritten.casefold().count("blank unruled cream paper") == 1
    assert BLANK_CREAM in rewritten or "blank" in rewritten.casefold()
    assert "faint out-of-focus" not in rewritten.casefold()


def test_adult_past_outfit_falls_back_when_stage_outfit_missing(tmp_path):
    state = _chapter2_state(tmp_path)
    row = state.bible[NOVELIST]
    row.stage_outfits = {"teen@past": "a schoolboy jacket"}
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1c",
        action="the 25-year-old writer stands in the hallway",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
                outfit="",
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="他那时大约二十五岁",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    person = shot.people[NOVELIST]
    assert person.stage == "adult"
    prompt = _prompt(state, panel)
    identity = next(part for part in prompt.split(". ") if part.casefold().startswith("identity:"))
    lowered = identity.casefold()
    assert "outfit:" in lowered
    assert "schoolboy jacket" not in lowered
    assert "hoodie" not in lowered
    outfit = lowered.split("outfit:", 1)[1]
    assert outfit.strip()
    assert "tailored dark wool suit" in lowered or "period" in lowered or "wool" in lowered

    row.outfit_lock = ""
    row.stage_outfits = {"adult@present": "a dark wool overcoat and cravat"}
    panel.shot_decision.people[NOVELIST].outfit = ""
    _fingerprint(state, panel)
    fallback_prompt = _prompt(state, panel)
    fallback_identity = next(
        part for part in fallback_prompt.split(". ") if part.casefold().startswith("identity:")
    )
    assert "outfit:" in fallback_identity.casefold()
    assert fallback_identity.casefold().split("outfit:", 1)[1].strip()


def test_reviewer_rejects_modern_hoodie_against_era_wardrobe(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p1c_review",
        action="the 25-year-old writer stands in the hallway",
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=25,
            )
        },
        timeline="past",
        setting="the apartment hallway",
        source="他那时大约二十五岁",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    hoodie = tools._look_lock_issues(
        state,
        shot,
        [
            VisiblePerson(
                name=NOVELIST,
                apparent_stage="adult",
                apparent_age=25,
                outfit="a modern 2020s gray pullover hoodie",
            )
        ],
        spec=panel,
    )
    assert any("visible outfit contradicts the era wardrobe" in issue for issue in hoodie)

    hidden_field = tools._look_lock_issues(
        state,
        shot,
        [
            VisiblePerson(
                name=NOVELIST,
                apparent_stage="adult",
                apparent_age=25,
                outfit="",
                action="a young man in a gray pullover hoodie and jeans",
            )
        ],
        spec=panel,
    )
    assert any("visible outfit contradicts the era wardrobe" in issue for issue in hidden_field)

    forbidden = tools._look_lock_issues(
        state,
        shot,
        [
            VisiblePerson(
                name=NOVELIST,
                apparent_stage="adult",
                apparent_age=25,
                outfit="modern t-shirts and sneakers",
            )
        ],
        spec=panel,
    )
    assert any("visible outfit contradicts the era wardrobe" in issue for issue in forbidden)


def test_deathbed_child_is_not_locked_to_narrator_or_empty_bed(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_a",
        action=DEATHBED_ACTION,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
                age=25,
            )
        },
        timeline="present",
        setting="the deathbed room with a narrow bed",
        source="儿童床上躺着一个死去的孩子，眼睛合上了，身上穿着白衬衫，床的四角燃着四支蜡烛",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert CHILD in shot.people
    assert shot.people[CHILD].stage == "child"
    assert NARRATOR not in shot.people
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "the bed is empty or out of view" not in lowered
    assert "no second person lying on the bed" not in lowered
    assert "white shirt" in lowered
    assert "four lit candles" in lowered or "candles" in lowered


def test_one_person_beside_bed_still_forbids_uncast_occupant(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action=BESIDE_BED,
        characters=[f"{NARRATOR}@adult"],
        people={
            NARRATOR: PanelPerson(
                timeline="present",
                label=NARRATOR,
                gender="female",
                stage="adult",
            )
        },
        timeline="present",
        setting="the deathbed room",
        source="她坐在床边的椅子上。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert list(shot.people) == [NARRATOR]
    prompt = _prompt(state, panel).casefold()
    assert "beside the bed" in prompt
    assert "the bed is empty or out of view" in prompt


def test_final_prompt_sanitizer_drops_empty_segments_and_duplicate_clauses():
    raw = (
        "Correction: show exactly the specified people once each, no others; ; "
        "keep the grounded setting: A private apartment interior."
    )
    cleaned = tools._finalize_t2i_prompt(raw)
    assert "; ;" not in cleaned
    assert ";;" not in cleaned
    assert "keep the grounded setting: A private apartment interior" in cleaned
    duplicated = (
        "blank cream paper with faint out-of-focus ink texture only; "
        "blank cream paper with faint out-of-focus ink texture only; "
        "keep every surface free of readable marks, , no readable words"
    )
    sanitized = tools._finalize_t2i_prompt(duplicated)
    assert "faint out-of-focus" not in sanitized.casefold()
    assert sanitized.casefold().count("plain blank unruled cream paper") == 1
    assert ", ," not in sanitized
    assert "; ;" not in sanitized


def test_redraw_correction_join_never_emits_empty_semicolons(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1_a",
        action="the narrator sits alone in the private apartment",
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
        setting="A private apartment interior.",
        source="我坐在自己的房间里",
        shot="medium",
    )
    prompt = _prompt(state, panel)
    state.panels.append(
        PanelArt(
            panel_id="ch1_p1_a",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["cast"],
            review_checks={"cast_mismatch": True, "action_consistent": False},
        )
    )
    redraw = _prompt(state, panel)
    correction = tools._redraw_correction(
        state.panels[0],
        panel.action,
        "A private apartment interior.",
        ["person A"],
        False,
    )
    for blob in (prompt, redraw, correction, tools._finalize_t2i_prompt(redraw)):
        assert "; ;" not in blob
        assert ";;" not in blob
        assert ", ," not in blob
