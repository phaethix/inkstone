"""Unit tests for core.agent.render_contract (Phase 1 PanelContract refactor)."""

from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_review import (
    VisiblePerson,
    action_supporting_figures,
    authorized_supporting_defect,
    is_action_supporting_figure,
)
from core.agent.panel_scene import camera_view
from core.agent.render_contract import (
    WRITTEN_UNREADABLE_INK_RULE,
    PanelContract,
    build_panel_contract,
    validate_prompt_consistency,
)
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _make_state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "story.txt"),
        source_text="Vienna apartment story.",
        out_dir=str(tmp_path),
        style_guide="clean black ink line art",
        era="Vienna c. 1900–1910",
    )
    state.bible["F. 到"] = BibleCharacter(
        name="F. 到",
        gender="male",
        face_lock="handsome man, expressive face",
        hair_lock="dark brown glossy hair",
        outfit_lock="charcoal morning coat over white shirt and dark trousers",
    )
    state.bible["酒鬼"] = BibleCharacter(
        name="酒鬼",
        gender="male",
        face_lock="rough stocky man",
        hair_lock="disheveled dark hair",
        outfit_lock="worn coarse clothing",
    )
    state.bible["母亲"] = BibleCharacter(
        name="母亲",
        gender="female",
        face_lock="pale tired woman",
        hair_lock="dark hair pinned back",
        outfit_lock="plain dark dress",
    )
    return state


def test_panel_contract_is_frozen_and_mutually_exclusive():
    contract = PanelContract(
        paper_surface="written_unreadable",
        bed_state="none",
        solo_corridor=False,
        has_action_supporting_figures=False,
        action_supporting_roles=(),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=True,
    )
    assert contract.is_written_paper is True
    assert contract.is_blank_paper is False
    assert contract.is_newspaper is False

    blank = PanelContract(
        paper_surface="blank",
        bed_state="none",
        solo_corridor=False,
        has_action_supporting_figures=False,
        action_supporting_roles=(),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=False,
    )
    assert blank.is_blank_paper is True
    assert blank.is_written_paper is False
    assert blank.is_newspaper is False


def test_r105_ch1_p1_panel_4_written_ots_no_blank_paper_no_person_b(tmp_path: Path):
    """Round 105 ch1_p1_panel_4: solo OTS written letter never emits blank paper or person B."""
    state = _make_state(tmp_path)
    action = (
        "Seen from behind F. 到's left shoulder, he holds the open letter at eye level; "
        "the first line of the script faces the viewer, his face lit by a table lamp, "
        "expression still"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="寓所",
        timeline="present",
        blank_paper=False,
        action=action,
        source_beat="他把信拿到手里来看。你，从来也没有认识过我的你啊！这句话写在顶头。",
        people={
            "F. 到": PanelPerson(
                timeline="present",
                stage="adult",
                age=41,
                label="F. 到",
                identity="identity: F. 到 (male)",
                gender="male",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p1_panel_4",
        role="story",
        shot="over_shoulder",
        characters=["F. 到@adult"],
        action=action,
        setting_ref="寓所",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )

    draw_contract = tools._panel_contract(state, spec, shot)
    review_contract = tools._panel_contract(state, spec, camera_view(shot))
    assert draw_contract == review_contract
    assert draw_contract.paper_surface == "written_unreadable"
    assert draw_contract.is_blank_paper is False
    assert draw_contract.is_written_paper is True
    assert draw_contract.cast_count == 1
    assert draw_contract.over_shoulder_solo is True

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "plain blank unruled cream paper" not in lowered
    assert "zero ink lines" not in lowered
    assert "zero handwriting" not in lowered
    assert "identity: person b" not in lowered
    assert "looking toward the facing character" not in lowered
    assert WRITTEN_UNREADABLE_INK_RULE in prompt
    assert validate_prompt_consistency(draw_contract, prompt) == []


def test_r105_ch1_p2_panel_2_police_arrest_not_solo_corridor(tmp_path: Path):
    """Round 105 ch1_p2_panel_2: police hauling drunk away is NOT a solo corridor shot."""
    state = _make_state(tmp_path)
    action = (
        "The drunk is being hauled away by two uniformed police through the open doorway "
        "of his apartment; his face is twisted, one hand clutching his collar; "
        "the hallway floor is empty"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="公寓走廊，酒鬼家门口",
        timeline="past",
        blank_paper=False,
        action=action,
        source_beat="那个男人偷东西给抓了起来。",
        people={
            "酒鬼": PanelPerson(
                timeline="past",
                stage="adult",
                label="酒鬼",
                identity="identity: 酒鬼 (male, extra)",
                gender="male",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p2_panel_2",
        role="story",
        shot="medium",
        characters=["酒鬼@adult"],
        action=action,
        setting_ref="公寓走廊，酒鬼家门口",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )

    assert "police" in action_supporting_figures(action)
    assert is_action_supporting_figure(
        VisiblePerson(name="uniformed police officer", action="hauling the drunk away"),
        action,
    )
    assert authorized_supporting_defect("extra uniformed police officer in hallway", action)

    draw_contract = tools._panel_contract(state, spec, shot)
    review_contract = tools._panel_contract(state, spec, camera_view(shot))
    assert draw_contract == review_contract
    assert draw_contract.solo_corridor is False
    assert draw_contract.has_action_supporting_figures is True
    assert "police" in draw_contract.action_supporting_roles
    assert tools._solo_corridor_shot(spec, shot) is False

    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "alone in the corridor" not in lowered
    assert "no second face or other person" not in lowered
    assert "the only people in the image are:" not in lowered
    assert "unnamed supporting figures described in the action may appear: police" in lowered
    assert validate_prompt_consistency(draw_contract, prompt) == []


def test_newspaper_prop_in_action_beats_source_beat_letter(tmp_path: Path):
    """A panel lifting a newspaper from mail must resolve to newspaper, not blank/written letter."""
    state = _make_state(tmp_path)
    action = (
        "F. 到 stands at the doorway of his suburban apartment, "
        "one hand lifting a newspaper from a stack of mail on a silver tray"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="suburban apartment doorway",
        timeline="present",
        blank_paper=False,
        action=action,
        source_beat="仆人递上托盘，上面有报纸和一封陌生的厚信。",
        people={
            "F. 到": PanelPerson(
                timeline="present", stage="adult", age=41, label="F. 到", gender="male"
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch1_p1_panel_1",
        role="story",
        shot="medium",
        characters=["F. 到@adult"],
        action=action,
        setting_ref="suburban apartment doorway",
        source_beat=shot.source_beat,
        shot_decision=shot,
    )
    contract = tools._panel_contract(state, spec, shot)
    assert contract.paper_surface == "newspaper"
    shot.inputs = grounding.fingerprint(state, spec, shot)
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "plain blank unruled cream paper" not in prompt.casefold()
    assert validate_prompt_consistency(contract, prompt) == []


def test_bed_state_occupied_vs_empty_mutual_exclusion(tmp_path: Path):
    """Occupied child's bed resolves to 'occupied' and never emits empty-bed rules."""
    state = _make_state(tmp_path)
    occupied_action = (
        "The mother sleeps beside the child's bed where the 8-year-old boy lies asleep"
    )
    occupied_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="dim bedroom with a child's bed",
        timeline="past",
        action=occupied_action,
        people={
            "母亲": PanelPerson(timeline="past", stage="adult", label="母亲", gender="female"),
            "男孩": PanelPerson(timeline="past", stage="child", age=8, label="男孩", gender="male"),
        },
    )
    occupied_spec = PagePanelSpec(
        panel_id="ch1_bed_occ",
        role="story",
        shot="medium",
        characters=["母亲@adult", "男孩@child"],
        action=occupied_action,
        setting_ref="dim bedroom with a child's bed",
        shot_decision=occupied_shot,
    )
    occ_contract = build_panel_contract(state, occupied_spec, occupied_shot)
    assert occ_contract.bed_state == "occupied"

    empty_action = "The mother stands alone in the bedroom looking toward the window"
    empty_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="small bedroom with a wooden bed",
        timeline="past",
        action=empty_action,
        people={
            "母亲": PanelPerson(timeline="past", stage="adult", label="母亲", gender="female"),
        },
    )
    empty_spec = PagePanelSpec(
        panel_id="ch1_bed_empty",
        role="story",
        shot="wide",
        characters=["母亲@adult"],
        action=empty_action,
        setting_ref="small bedroom with a wooden bed",
        shot_decision=empty_shot,
    )
    empty_contract = build_panel_contract(state, empty_spec, empty_shot, wide_or_establishing=True)
    assert empty_contract.bed_state == "empty_visible"


def test_validate_prompt_consistency_catches_all_contradiction_classes():
    """validate_prompt_consistency catches blank+written, solo+extras, bed, and cast conflicts."""
    written_ots = PanelContract(
        paper_surface="written_unreadable",
        bed_state="occupied",
        solo_corridor=False,
        has_action_supporting_figures=True,
        action_supporting_roles=("police",),
        action_background_roles=(),
        cast_count=1,
        cast_names=("F. 到",),
        over_shoulder_solo=True,
    )
    bad_prompt = (
        "identity: person A; male. identity: person B; female. "
        "the only people in the image are: person A. "
        "no second face or other person visible anywhere in the frame. "
        "looking toward the facing character. "
        "she is alone in the corridor. "
        "the bed is empty or out of view. "
        "plain blank unruled cream paper with an empty clean surface, zero ink lines."
    )
    violations = validate_prompt_consistency(written_ots, bad_prompt)
    assert len(violations) == 7
    assert any("paper_surface='written_unreadable'" in v for v in violations)
    assert any("solo_corridor=False" in v for v in violations)
    assert any("no second face or other person" in v for v in violations)
    assert any("the only people in the image are" in v for v in violations)
    assert any("bed_state='occupied'" in v for v in violations)
    assert any("cast_count=1" in v for v in violations)
    assert any("over_shoulder_solo=True" in v for v in violations)


def test_canonical_setting_overrides_contradicting_setting_ref_and_keeps_cast_parity(tmp_path):
    """Ch2 p2a regression: grounded shot.setting wins over contradicting spec.setting_ref,
    and CJK translation never clobbers planned action or expands cast to 2 identities."""
    import asyncio
    import re

    from core.agent.render_contract import resolve_canonical_setting

    state = _make_state(tmp_path)
    state.bible["老约翰"] = BibleCharacter(
        name="老约翰",
        role="R's servant",
        narrative_function="servant",
        gender="male",
        face_lock="weathered face",
        hair_lock="grey thinning hair",
        outfit_lock="dark servant's livery",
    )
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        role="narrator of the letter",
        narrative_function="letter_writer",
        gender="female",
        face_lock="pale gaunt face",
        hair_lock="dark hair",
        outfit_lock="plain dark dress",
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting=(
            "R's apartment interior; 他很惊讶，可还是让我帮了他一把，"
            "我看见了你的书桌，桌上供了一个蓝色的水晶花瓶，你的柜子，你的画，你的书"
        ),
        timeline="past",
        action="a blue crystal vase of fresh flowers sits on the desk in the background.",
        people={
            "老约翰": PanelPerson(
                timeline="past",
                stage="elder",
                label="老约翰",
                identity="identity: 老约翰 (male)",
                gender="male",
                outfit="dark servant's livery",
            )
        },
        person_evidence={
            "老约翰": {"seen": "你的仆人把笨重地毯从敞开着的房门拖进屋去。"},
            "陌生女人": {"seen": "我不晓得从哪儿来的一股勇气，便走了过去，问他要不要我帮他的忙。"},
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p2a",
        role="action",
        shot="wide",
        characters=["老约翰@elder"],
        action=(
            "Old John drags a heavy dark rug through the open doorway of R's apartment "
            "into the study; a blue crystal vase of fresh flowers sits on the desk "
            "in the background."
        ),
        setting_ref="Empty apartment with two cots",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    assert resolve_canonical_setting(spec, shot) == "R's apartment interior"
    contract = tools._panel_contract(state, spec, shot)
    assert contract.canonical_setting == "R's apartment interior"
    assert contract.bed_state == "none"

    prompt_spec = asyncio.run(tools._translate_cjk_for_prompt(None, spec, state=state))
    prompt = tools.panel_prompt(state, prompt_spec, "")
    assert "two cots" not in prompt.casefold()
    assert "apartment interior" in prompt.casefold()
    identities = re.findall(r"(?i)identity:\s*person\s+[A-Z0-9]+", prompt)
    assert len(identities) == 1
    assert validate_prompt_consistency(contract, prompt) == []


def test_reading_opened_letter_strips_stale_blank_boilerplate_and_stays_written(tmp_path):
    """Ch1 p2s1 regression: reading an opened letter at reading distance is never polluted
    with blank-paper boilerplate, and written_unreadable wins over stale blank clauses."""
    state = _make_state(tmp_path)
    polluted_action = (
        "R holds the open letter at reading distance; his eyes move across the top line, "
        "one hand still gripping the paper's edge plain blank unruled cream paper with an "
        "empty clean surface, zero handwriting, zero ink lines, zero printed letters"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="Viennese apartment",
        timeline="liminal",
        blank_paper=False,
        action=polluted_action,
        people={
            "R": PanelPerson(
                timeline="liminal",
                stage="adult",
                label="R",
                identity="identity: R (male)",
                gender="male",
                outfit="a tailored wool suit",
            )
        },
        person_evidence={"R": {"seen": "他又把信拿到手里来看。"}},
    )
    spec = PagePanelSpec(
        panel_id="ch1_p2s1",
        role="action",
        shot="close",
        characters=["R@adult"],
        action=polluted_action,
        setting_ref="Viennese apartment",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    tools.ensure_shot(state, spec)
    assert "plain blank unruled cream paper" not in spec.action.casefold()
    assert "plain blank unruled cream paper" not in (spec.shot_decision.action or "").casefold()

    contract = tools._panel_contract(state, spec, spec.shot_decision)
    assert contract.paper_surface == "written_unreadable"
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "plain blank unruled cream paper" not in prompt.casefold()
    assert "completely blank, unmarked paper" not in prompt.casefold()
    assert validate_prompt_consistency(contract, prompt) == []


def test_teen_girl_in_person_evidence_and_action_retained_in_cast_and_not_solo_corridor(tmp_path):
    """Ch2 p1a regression: narrator depicted as 'the teen girl' in both person_evidence and
    action is retained in shot.people and never gets 'alone in the corridor'."""
    state = _make_state(tmp_path)
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        role="narrator of the letter",
        narrative_function="letter_writer",
        gender="female",
        face_lock="thin pale face",
        hair_lock="dark braids",
        outfit_lock="modest dark dress",
    )
    action = (
        "R steps quickly out of a small early-20th-century motorcar parked in the wet lane, "
        "landing on the cobblestones; the teen girl stands at the open apartment door, "
        "blocking his path."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="the lane in front of R's apartment entrance",
        timeline="past",
        action=action,
        people={
            "R": PanelPerson(
                timeline="past",
                stage="adult",
                label="R",
                identity="identity: R (male)",
                gender="male",
                outfit="dark tailored waistcoat over white shirt",
            )
        },
        person_evidence={
            "R": {"seen": "车刚停下，你就从车上一跃而下。"},
            "陌生女人": {"seen": "我情不自禁地给你把门打开，这样我就挡了你的道。"},
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1a",
        role="action",
        shot="medium",
        characters=["R@adult"],
        action=action,
        setting_ref="R's apartment entrance",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    resolved = tools.ensure_shot(state, spec)
    assert set(resolved.people.keys()) == {"R", "陌生女人"}
    contract = tools._panel_contract(state, spec, resolved)
    assert contract.cast_count == 2
    assert contract.solo_corridor is False
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "alone in the corridor" not in prompt.casefold()
    assert validate_prompt_consistency(contract, prompt) == []


def test_supporting_figures_scoped_to_action_not_background_setting_prose(tmp_path):
    """Ch1 p1s2 regression: background source prose in shot.setting mentioning servants/guests
    must not leak into has_action_supporting_figures when the action only stages R alone."""
    state = _make_state(tmp_path)
    action = (
        "In the apartment, R leans back on the arm of a chair, glancing lazily at a tray of "
        "mail stacked on a table; his thumb rests on one envelope."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="Viennese apartment; 仆人告诉他，在他离家期间有两位客人来访，然后把邮件交给他",
        timeline="present",
        action=action,
        people={
            "R": PanelPerson(
                timeline="present",
                stage="adult",
                label="R",
                identity="identity: R (male)",
                gender="male",
                outfit="a tailored wool suit",
            )
        },
        person_evidence={"R": {"seen": "他懒洋洋地看了一眼托盘上的邮件。"}},
    )
    spec = PagePanelSpec(
        panel_id="ch1_p1s2",
        role="action",
        shot="medium",
        characters=["R@adult"],
        action=action,
        setting_ref="Viennese apartment",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    contract = tools._panel_contract(state, spec, shot)
    assert contract.has_action_supporting_figures is False
    assert contract.action_supporting_roles == ()
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert validate_prompt_consistency(contract, prompt) == []


def test_placeholder_outfit_normalized_in_bible_camera_view_draw_and_review(tmp_path):
    """Phase 3 Bug 1: placeholder meta-notes like 'no distinct outfit given for age-13 scene'
    must normalize to '' in camera_view, never leak into draw prompts, and never trigger
    'visible outfit contradicts the stated outfit' in review."""
    from core.agent.render_contract import canonical_outfit, is_placeholder_outfit
    from core.comic.visual_bible import is_placeholder_visual_text

    placeholders = [
        "",
        "no distinct outfit given for age-13 scene",
        "not described for adult stage",
        "no specific outfit described",
        "no outfit given for this panel",
        "no clothing specified in source",
        "outfit not given",
        "outfit not described for child stage",
        "not specified for childhood scene",
        "unspecified",
        "none specified",
        "no particular clothing for this scene",
        "未描述服装",
        "未指定服装",
        "无明确服装",
        "没有具体服装",
    ]
    for raw in placeholders:
        assert is_placeholder_outfit(raw) is True, raw
        assert canonical_outfit(raw) == "", raw

    real_outfits = [
        "grey school smock over plain clothes; square patch on the left side",
        "always in mourning clothes",
        "dark wool coat for winter scene",
    ]
    for real in real_outfits:
        assert is_placeholder_outfit(real) is False, real
        assert canonical_outfit(real) == real, real

    # Real look with trailing meta note must NOT be treated as a pure placeholder
    assert (
        is_placeholder_visual_text("dark hair, simple style, not further described in source")
        is False
    )

    state = _make_state(tmp_path)
    state.bible["我"] = BibleCharacter(
        name="我",
        gender="female",
        face_lock="shy girl",
        hair_lock="",
        outfit_lock="not described for adult stage",
        stage_outfits={
            "child@past": "no distinct outfit given for age-13 scene",
            "adult@present": "not described for adult stage",
            "teen@past": "grey school smock over plain clothes; square patch on the left side",
        },
    )
    action = "我 lies flat on the bare corridor floor under the small round brass peephole."
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="bare corridor floor outside the apartment door",
        timeline="past",
        action=action,
        people={
            "我": PanelPerson(
                timeline="past",
                stage="child",
                label="我",
                identity="identity: 我 (female)",
                gender="female",
                outfit="no distinct outfit given for age-13 scene",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p02_p4",
        role="story",
        shot="medium",
        characters=["我@child"],
        action=action,
        setting_ref="bare corridor floor",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    view = camera_view(shot)
    assert view.people["我"].outfit == ""

    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert "no distinct outfit given" not in prompt.casefold()
    assert "not described for adult stage" not in prompt.casefold()

    # Review must NOT flag 'visible outfit contradicts the stated outfit' for placeholder stage
    issues = tools._look_lock_issues(
        state,
        view,
        [VisiblePerson(name="我", outfit="plain dark early-1900s dress")],
        spec=spec,
    )
    assert not any("contradicts the stated outfit" in item for item in issues), issues

    # Sanity check: a stage WITH a real stated outfit is still strictly checked
    teen_shot = shot.model_copy(deep=True)
    teen_shot.people["我"].stage = "teen"
    teen_shot.people["我"].outfit = "grey school smock over plain clothes"
    teen_issues = tools._look_lock_issues(
        state,
        camera_view(teen_shot),
        [VisiblePerson(name="我", outfit="tailored three-piece wool suit and trousers")],
        spec=spec,
    )
    assert any("contradicts the stated outfit" in item for item in teen_issues), teen_issues


def test_off_frame_cast_excluded_from_contract_and_draw_identities(tmp_path):
    """Phase 3 Bug 2 (Ch2 ch2_p02_p1): off-frame characters ('waits just outside the frame',
    action_only, depicted_role='offscreen') are excluded from both PanelContract.cast_count
    and rendered draw prompt identities."""
    from core.agent.render_contract import (
        _PROMPT_IDENTITY_RE,
        depicted_cast_names,
        is_person_off_frame,
    )

    state = _make_state(tmp_path)
    state.bible["我"] = BibleCharacter(
        name="我",
        gender="female",
        face_lock="thin teenage girl",
        hair_lock="dark hair loosely tied",
        outfit_lock="grey school smock over plain clothes",
    )
    state.bible["因斯布鲁克商人"] = BibleCharacter(
        name="因斯布鲁克商人",
        gender="male",
        face_lock="well-groomed beard",
        hair_lock="neat short hair",
        outfit_lock="formal dark early-1900s business suit",
    )
    spec_action = (
        "The apartment is bare: two canvas field cots sit against the wall, and movers' shadows "
        "cross the floor. 我 sits small on a cot, hugging her knees; 母亲 stands near the door, "
        "and 因斯布鲁克商人 waits just outside the frame."
    )
    shot_action = (
        "A wide high-angle view of a bare apartment: two canvas field cots sit against the wall; "
        "The girl sits small on one cot, hugging her knees; Her mother stands near the door; "
        "Movers' shadows cross the floor."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="bare apartment with packed boxes",
        timeline="past",
        action=shot_action,
        people={
            "我": PanelPerson(
                timeline="past",
                stage="teen",
                label="我",
                gender="female",
                outfit="grey school smock over plain clothes",
            ),
            "母亲": PanelPerson(
                timeline="past",
                stage="adult",
                label="母亲",
                gender="female",
                outfit="always in mourning clothes",
            ),
            "因斯布鲁克商人": PanelPerson(
                timeline="past",
                stage="adult",
                label="因斯布鲁克商人",
                gender="male",
                outfit="formal dark early-1900s business suit",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p02_p1",
        role="story",
        shot="wide",
        characters=["我@teen", "母亲@adult", "因斯布鲁克商人@adult"],
        action=spec_action,
        setting_ref="bare apartment",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    assert is_person_off_frame("母亲", spec_action, state=state) is False
    assert is_person_off_frame("因斯布鲁克商人", spec_action, state=state) is True
    assert depicted_cast_names(spec, shot, state=state) == ("我", "母亲")

    contract = tools._panel_contract(state, spec, shot)
    assert contract.cast_names == ("我", "母亲")
    assert contract.cast_count == 2

    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert len(_PROMPT_IDENTITY_RE.findall(prompt)) == 2
    assert validate_prompt_consistency(contract, prompt) == []

    # Also verify action_only and depicted_role='offscreen' exclusions
    shot_flags = shot.model_copy(deep=True)
    shot_flags.people["母亲"].action_only = True
    shot_flags.people["因斯布鲁克商人"].depicted_role = "offscreen"
    assert depicted_cast_names(spec, shot_flags, state=state) == ("我",)


def test_supporting_figures_prefer_grounded_action_and_dedupe_cast_roles(tmp_path):
    """Phase 3 Bug 3: (a) Ch1 p2-d drops stale 'the receding figure' from spec.action when
    grounded shot.action dropped it; (b) Ch2 ch2_p01_p2 does not double-count cast member
    女同学 as an unnamed supporting figure."""
    state = _make_state(tmp_path)
    state.bible["我"] = BibleCharacter(
        name="我",
        gender="female",
        face_lock="shy teenage girl",
        hair_lock="dark hair",
        outfit_lock="grey school smock",
    )
    state.bible["女同学"] = BibleCharacter(
        name="女同学",
        gender="female",
        face_lock="gossipy schoolgirl",
        hair_lock="braided hair",
        outfit_lock="plain early-1900s school dress",
    )

    # (a) Ch1 p2-d: spec.action has 'the receding figure', grounded shot.action dropped it
    p2d_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="bright staircase landing",
        timeline="past",
        action=(
            "The girl's wide-eyed face fills the frame, lips parted in a small gasp, "
            "hair falling forward slightly"
        ),
        people={
            "我": PanelPerson(
                timeline="past",
                stage="teen",
                age=13,
                label="我",
                gender="female",
                outfit="grey school smock",
            )
        },
    )
    p2d_spec = PagePanelSpec(
        panel_id="p2-d",
        role="story",
        shot="extreme_close",
        characters=["我@teen"],
        action=(
            "我’s face fills the frame: wide-eyed, lips parted in a small gasp; "
            "behind her, out of focus, the bright staircase and the receding figure "
            "are suggested by blurred light."
        ),
        setting_ref="bright staircase landing",
        shot_decision=p2d_shot,
    )
    p2d_shot.inputs = grounding.fingerprint(state, p2d_spec, p2d_shot)

    p2d_contract = tools._panel_contract(state, p2d_spec, p2d_shot)
    assert p2d_contract.has_action_supporting_figures is False
    assert p2d_contract.action_supporting_roles == ()
    p2d_prompt = tools._grounded_prompt(state, p2d_spec, state.style_guide)
    assert validate_prompt_consistency(p2d_contract, p2d_prompt) == []

    # (b) Ch2 ch2_p01_p2: 女同学 is already in cast_names -> not an unnamed supporting figure
    p12_action = (
        "我 and 女同学 stand talking by the building entrance; the girl's school braid "
        "shifts and her expression turns gossipy while 我 looks toward the approaching street."
    )
    p12_shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="building entrance on a Viennese street",
        timeline="past",
        action=p12_action,
        people={
            "我": PanelPerson(
                timeline="past",
                stage="teen",
                label="我",
                gender="female",
                outfit="grey school smock",
            ),
            "女同学": PanelPerson(
                timeline="past",
                stage="teen",
                label="女同学",
                gender="female",
                outfit="plain early-1900s school dress",
            ),
        },
    )
    p12_spec = PagePanelSpec(
        panel_id="ch2_p01_p2",
        role="story",
        shot="medium",
        characters=["我@teen", "女同学@teen"],
        action=p12_action,
        setting_ref="building entrance",
        shot_decision=p12_shot,
    )
    p12_shot.inputs = grounding.fingerprint(state, p12_spec, p12_shot)

    p12_contract = tools._panel_contract(state, p12_spec, p12_shot)
    assert p12_contract.cast_names == ("我", "女同学")
    assert p12_contract.action_supporting_roles == ()
    assert p12_contract.has_action_supporting_figures is False
    p12_prompt = tools._grounded_prompt(state, p12_spec, state.style_guide)
    assert validate_prompt_consistency(p12_contract, p12_prompt) == []

    # (c) Uncast supporting role alongside cast member 女同学 is still preserved
    p12_extra_shot = p12_shot.model_copy(
        update={"action": p12_action + " Distant movers carry boxes past the doorway."}
    )
    p12_extra_contract = build_panel_contract(state, p12_spec, p12_extra_shot)
    assert p12_extra_contract.action_supporting_roles == ("movers",)
    assert p12_extra_contract.has_action_supporting_figures is True


def test_phase4_adult_elder_school_attire_guard_and_ch2_p1_p4_outfit(tmp_path: Path):
    """Phase 4 target 1: adult/elder non-students never inherit school attire."""
    from core.agent.render_contract import canonical_stage_outfit, stage_incompatible_outfit

    assert stage_incompatible_outfit("school attire, modest", stage="adult", role="famous novelist")
    assert stage_incompatible_outfit("early-1900s school uniform", stage="elder", role="butler")
    assert stage_incompatible_outfit("旧的校服罩裙", stage="adult@past", role="writer")
    assert not stage_incompatible_outfit(
        "school attire, modest", stage="teen", role="letter writer"
    )
    assert not stage_incompatible_outfit("school uniform", stage="adult", role="university student")
    assert canonical_stage_outfit("school attire, modest", stage="adult", role="novelist") == ""
    assert (
        canonical_stage_outfit("tailored tweed jacket", stage="adult", role="novelist")
        == "tailored tweed jacket"
    )
    assert (
        tools.sanitize_stage_look("adult@past", "outfit", "school attire, modest", role="novelist")
        == "modest"
    )

    state = _make_state(tmp_path)
    state.bible["r"] = BibleCharacter(
        name="r",
        role="protagonist, famous novelist",
        gender="male",
        face_lock="slender expressive face",
        hair_lock="young, glossy black hair",
        outfit_lock="tailored brown tweed wool jacket over a collared shirt and dark wool trousers",
        stage_outfits={
            "adult@present": (
                "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
            ),
            "adult@past": "school attire, modest",
        },
    )
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        role="letter writer",
        gender="female",
        stage_hair={
            "teen@past": (
                "dark hair; simple early-1900s Viennese schoolgirl style; "
                "likely tied back or in a practical ponytail"
            )
        },
        stage_outfits={
            "teen@past": (
                "early-1900s Viennese young-woman street wear: modest long dress, "
                "high neck, long sleeves"
            )
        },
    )
    action = (
        "The man's face turns toward the girl, his gaze warm, soft, and deep; "
        "his lips curve into a gentle smile; the girl's cheeks flush and she steps aside, "
        "holding the door open."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="",
        timeline="past",
        action=action,
        people={
            "r": PanelPerson(
                timeline="past",
                stage="adult",
                label="r",
                gender="male",
                outfit="school attire, modest",
            ),
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                gender="female",
                outfit=(
                    "early-1900s Viennese young-woman street wear: modest long dress, "
                    "high neck, long sleeves"
                ),
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1_P4",
        role="reaction",
        shot="close",
        characters=["r@adult", "陌生女人@teen"],
        action=action,
        setting_ref="",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    # Both camera_view and _resolve_shot_appearance drop school attire on adult r
    cam = camera_view(shot)
    assert cam.people["r"].outfit == ""
    resolved = tools._resolve_shot_appearance(state, cam, spec)
    assert resolved is not None
    assert "tweed" in resolved.people["r"].outfit.casefold()
    assert "school attire" not in resolved.people["r"].outfit.casefold()

    # Draw prompt uses r's tweed jacket (trousers stripped for close-up) and no braids conflict
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "school attire" not in lowered
    assert "tweed wool jacket" in lowered
    assert "two dark braids" not in lowered
    assert "long dress" not in lowered
    contract = tools._panel_contract(state, spec, shot)
    assert contract.tight_closeup is True
    assert validate_prompt_consistency(contract, prompt) == []


def test_phase4_review_note_critique_never_pollutes_supporting_roles(tmp_path: Path):
    """Phase 4 target 2: review/redraw critique prose must not inject supporting roles."""
    state = _make_state(tmp_path)
    action = (
        "The man's face turns toward the girl, his gaze warm, soft, and deep; "
        "the girl's cheeks flush and she steps aside, holding the door open."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="apartment doorway",
        timeline="past",
        action=action,
        people={
            "F. 到": PanelPerson(timeline="past", stage="adult", label="F. 到", gender="male"),
            "母亲": PanelPerson(timeline="past", stage="teen", label="母亲", gender="female"),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1_P4",
        role="reaction",
        shot="close",
        characters=["F. 到@adult", "母亲@teen"],
        action=action,
        setting_ref="apartment doorway",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    critique_note = (
        "The boy is shown as a close companion standing beside the girl and sharing the frame, "
        "but he is not an action-authorized foreground figure; movers or maids are absent."
    )
    c_no_note = tools._panel_contract(state, spec, shot)
    c_with_note = tools._panel_contract(state, spec, shot, note=critique_note)
    assert c_no_note.action_supporting_roles == ()
    assert c_with_note.action_supporting_roles == ()
    assert c_with_note.action_background_roles == ()
    assert c_with_note.has_action_supporting_figures is False

    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert validate_prompt_consistency(c_no_note, prompt) == []
    assert validate_prompt_consistency(c_with_note, prompt) == []


def test_phase4_closeup_strips_lower_body_skirt_and_frames_held_prop(tmp_path: Path):
    """Phase 4 target 3: tight close-up drops patched skirt and frames face + hand on prop."""
    state = _make_state(tmp_path)
    state.bible["陌生女人"] = BibleCharacter(
        name="陌生女人",
        role="letter writer",
        gender="female",
        stage_hair={"teen@past": "dark hair tied back in a practical ponytail"},
        stage_outfits={
            "teen@past": (
                "early-1900s Viennese school uniform: dark pinafore/ over a simple blouse; "
                "the old patched skirt with a square patch on the left side; "
                "thin single layer for cold nights"
            )
        },
    )
    action = (
        "the girl's eyes are wide with reverence, her hand still holding the corner of the carpet, "
        "beside the blue crystal vase"
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="cozy personal study with a wooden desk and a blue crystal vase",
        timeline="past",
        action=action,
        people={
            "陌生女人": PanelPerson(
                timeline="past",
                stage="teen",
                label="陌生女人",
                gender="female",
                outfit=(
                    "early-1900s Viennese school uniform: dark pinafore/ over a simple blouse; "
                    "the old patched skirt with a square patch on the left side; "
                    "thin single layer for cold nights"
                ),
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p2_P2",
        role="detail",
        shot="close",
        characters=["陌生女人@teen"],
        action=action,
        setting_ref="personal study",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    contract = tools._panel_contract(state, spec, shot)
    assert contract.tight_closeup is True
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    lowered = prompt.casefold()
    assert "patched skirt" not in lowered
    assert "dark pinafore" in lowered
    assert "hand holding the named prop" in lowered
    assert validate_prompt_consistency(contract, prompt) == []

    # Deliberate contradiction: tight close-up cropped above waist + skirt in identity outfit
    bad_prompt = (
        "identity: person A; gender: female; stage: teen; outfit: dark pinafore; "
        "the old patched skirt with a square patch. "
        "tight crop: the subject fills most of the frame and is cropped above the waist."
    )
    violations = validate_prompt_consistency(contract, bad_prompt)
    assert any("lower-body garment" in v for v in violations)


def _make_multistage_lore(state) -> None:
    """Populate a multi-stage Lore bible entry matching the Phase 4 E2E failure."""
    state.bible["Lore"] = BibleCharacter(
        name="Lore",
        identity_line="identity: Lore (female, parent)",
        role=(
            "the grieving widow of the child, now an old woman who is also sick; "
            "the narrator of the letter; as a 13-year-old she is the narrator's young self"
        ),
        gender="female",
        narrative_function="parent",
        face_lock="a young, thin, quiet girl of about 13, shy and reserved",
        stage_faces={
            "elder@present": "swollen; tired eyes; pale; fever-flushed cheeks",
            "adult@past": "quiet and reserved; observed from a doorway",
            "teen@past": "flushed cheeks; wide longing eyes; slight; small",
        },
        stage_hair={
            "elder@present": "thin; grey-streaked hair; pulled back loosely",
            "adult@past": "plain; shoulder-length dark hair; unadorned",
            "teen@past": "dark brown hair in a simple practical cut",
        },
        stage_outfits={
            "elder@present": "a simple worn house dress in faded dark grey",
            "adult@past": "a faded modest drab dress in muted dark tones",
            "teen@past": "dark school uniform blouse; old school smock skirt",
        },
    )


def test_phase4_multistage_lore_teen_not_overridden_to_elder_or_adult(tmp_path: Path):
    """Multi-stage Lore@teen must stay teen, never overridden to elder or adult."""
    state = _make_state(tmp_path)
    _make_multistage_lore(state)
    state.bible["老约翰"] = BibleCharacter(
        name="老约翰",
        role="the writer's faithful and dignified valet",
        gender="male",
        narrative_function="servant",
        face_lock="a short, serious-looking elderly male servant with gray hair",
        stage_hair={"adult@present": "short; neat; grey-white hair"},
    )

    assert tools._own_elder_identity(state, "Lore") is False
    assert tools._elder_role_identity(state, "Lore") is False
    assert tools._parent_role_name(state, "Lore") is False
    # Permanently elderly servant still keeps elder identity.
    assert tools._own_elder_identity(state, "老约翰") is True
    assert tools._elder_role_identity(state, "老约翰") is True

    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="narrow dim apartment corridor outside the writer's door",
        timeline="past",
        action="Lore crouches quietly near the doorway watching the hallway",
        people={
            "Lore": PanelPerson(
                timeline="past",
                stage="elder",
                label="Lore",
                gender="female",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_b",
        role="setup",
        shot="medium",
        timeline="past",
        characters=["Lore@teen"],
        action="Lore crouches quietly near the doorway watching the hallway",
        setting_ref="apartment corridor",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert spec.shot_decision.people["Lore"].stage == "teen"
    assert spec.shot_decision.people["Lore"].gender == "female"
    lowered = prompt.casefold()
    assert "stage: teen" in lowered
    assert "stage: elder" not in lowered
    assert "elderly woman" not in lowered
    assert "white-gray hair" not in lowered
    assert "grey-streaked hair" not in lowered

    contract = tools._panel_contract(state, spec, spec.shot_decision)
    assert validate_prompt_consistency(contract, prompt) == []


def test_phase4_multistage_lore_adult_no_elderly_man_and_restores_gender(tmp_path: Path):
    """Lore@adult with gender='unknown' restores female and never emits 'elderly man'."""
    state = _make_state(tmp_path)
    _make_multistage_lore(state)

    # Unknown gender on _elderly_face_cue must never default to male.
    unknown_elder = PanelPerson(
        timeline="present", stage="elder", label="stranger", gender="unknown"
    )
    assert "elderly man" not in tools._elderly_face_cue(unknown_elder).casefold()
    assert "elderly person" in tools._elderly_face_cue(unknown_elder).casefold()

    shot = ShotDecision(
        grounded=True,
        complete=True,
        setting="Child's bedroom / deathbed",
        timeline="past",
        action=(
            "Medium on the woman's face and upper body seated in a hard wooden chair; "
            "her eyes are wet, she gazes forward into the dark."
        ),
        people={
            "Lore": PanelPerson(
                timeline="past",
                stage="adult",
                label="Lore",
                gender="unknown",
                outfit="a faded modest drab dress in muted dark tones",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2_3",
        role="dialogue",
        shot="medium",
        timeline="past",
        characters=["Lore@adult"],
        action=shot.action,
        setting_ref="The Child's Deathbed",
        shot_decision=shot,
    )
    shot.inputs = grounding.fingerprint(state, spec, shot)

    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert spec.shot_decision.people["Lore"].stage == "adult"
    assert spec.shot_decision.people["Lore"].gender == "female"
    lowered = prompt.casefold()
    assert "gender: female" in lowered
    assert "stage: adult" in lowered
    assert "elderly man" not in lowered
    assert "elderly woman" not in lowered
    assert "60s-70s" not in lowered

    contract = tools._panel_contract(state, spec, spec.shot_decision)
    assert validate_prompt_consistency(contract, prompt) == []


def test_phase4_validate_prompt_consistency_catches_stage_and_gender_contradictions(tmp_path: Path):
    """validate_prompt_consistency flags @teen/@adult vs elder cues and gender mismatches."""
    state = _make_state(tmp_path)
    _make_multistage_lore(state)

    shot_teen = ShotDecision(
        grounded=True,
        complete=True,
        setting="dim hallway",
        timeline="past",
        action="Lore stands in the hallway",
        people={"Lore": PanelPerson(timeline="past", stage="teen", label="Lore", gender="female")},
    )
    spec_teen = PagePanelSpec(
        panel_id="p1_d",
        role="action",
        shot="medium",
        timeline="past",
        characters=["Lore@teen"],
        action="Lore stands in the hallway",
        setting_ref="dim hallway",
        shot_decision=shot_teen,
    )
    contract_teen = tools._panel_contract(state, spec_teen, shot_teen)
    bad_teen_prompt = (
        "identity: person A; gender: female; timeline: past; stage: elder; "
        "elderly woman in her 60s-70s, weathered lined wrinkled face, white-gray hair. "
        "named people in the image: person A."
    )
    v_teen = validate_prompt_consistency(contract_teen, bad_teen_prompt)
    assert any("planned stage='teen'" in v and "elder" in v for v in v_teen)

    shot_adult = ShotDecision(
        grounded=True,
        complete=True,
        setting="bedroom",
        timeline="past",
        action="Lore sits in a chair",
        people={"Lore": PanelPerson(timeline="past", stage="adult", label="Lore", gender="female")},
    )
    spec_adult = PagePanelSpec(
        panel_id="p2_3",
        role="dialogue",
        shot="medium",
        timeline="past",
        characters=["Lore@adult"],
        action="Lore sits in a chair",
        setting_ref="bedroom",
        shot_decision=shot_adult,
    )
    contract_adult = tools._panel_contract(state, spec_adult, shot_adult)
    bad_adult_prompt = (
        "identity: person A; timeline: past; stage: adult; "
        "elderly man in his 60s-70s, weathered lined wrinkled face, white-gray hair. "
        "named people in the image: person A."
    )
    v_adult = validate_prompt_consistency(contract_adult, bad_adult_prompt)
    assert any("planned stage='adult'" in v and "60s-70s" in v for v in v_adult)
    assert any("expected gender='female'" in v and "male" in v for v in v_adult)
