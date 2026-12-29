"""Round 96 regression tests for ECU, teen-girl scoping, elder hair, and underlayer noise."""

from __future__ import annotations

import asyncio

from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    appearance_conflict,
)
from core.agent.state import AgentState, PanelArt
from core.agent.tools import (
    _ECU_OBJECT_RULE,
    _ECU_PROP_ONLY_RULE,
    _LETTER_RESTS_APART_RULE,
    _SINGLE_LINE_LETTER_INK_RULE,
    _TEEN_EXTERIOR_YOUTH_GROUP_RULE,
    _WRITTEN_PAGE_INK_RULE,
    PanelReview,
    _cast_filtered_supporting_figures,
    _compare_art,
    _enforce_extreme_closeup_prompt,
    _omit_extreme_close_outfit,
    _round77_prompt_fixes,
    _unstated_underlayer_observation_noise,
)
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(era: str = "Vienna c. 1900-1910") -> AgentState:
    return AgentState(
        source_path="book.txt",
        out_dir="out",
        era=era,
    )


def test_round96_teen_girl_exterior_scopes_silhouette_and_avoids_twin_braids() -> None:
    shot = ShotDecision(
        grounded=True,
        setting="Gate entrance of the building",
        action=(
            "A small early-1900s car pauses at the apartment gate; Writer steps down quickly "
            "from the car. Girl and Female classmate stand at the gate chatting."
        ),
        people={
            "Writer": PanelPerson(label="Writer", gender="male", stage="adult", timeline="past"),
            "Girl": PanelPerson(label="Girl", gender="female", stage="teen", timeline="past"),
            "Female classmate": PanelPerson(
                label="Female classmate",
                gender="female",
                stage="teen",
                timeline="past",
                hair="two neat side braids",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1_pan1",
        shot="extreme_wide",
        action=shot.action,
        setting_ref="Gate entrance of the building",
        characters=["Writer@adult", "Girl@teen", "Female classmate@teen"],
        shot_decision=shot,
    )
    prompt = (
        "identity: person A; gender: male; timeline: past; stage: adult; "
        "distant figure, era-appropriate silhouette. "
        "identity: person B; gender: female; timeline: past; stage: teen; "
        "distant figure, era-appropriate silhouette. "
        "identity: person C; gender: female; timeline: past; stage: teen; "
        "distant figure, era-appropriate silhouette."
    )
    fixed = _round77_prompt_fixes(prompt, spec, _state())
    assert (
        "identity: person A; gender: male; timeline: past; stage: adult; "
        "distant figure, era-appropriate silhouette"
    ) in fixed
    assert (
        "identity: person B; gender: female; timeline: past; stage: teen; "
        "young adolescent girl of about 13, youthful proportions"
    ) in fixed
    assert _TEEN_EXTERIOR_YOUTH_GROUP_RULE in fixed
    assert "her two dark braids" not in fixed


def test_round96_cast_filtered_supporting_figures_drops_named_classmate() -> None:
    shot = ShotDecision(
        grounded=True,
        action="Girl and Female classmate stand at the gate chatting.",
        people={
            "Girl": PanelPerson(label="Girl", gender="female", stage="teen", timeline="past"),
            "Female classmate": PanelPerson(
                label="Female classmate", gender="female", stage="teen", timeline="past"
            ),
        },
    )
    assert _cast_filtered_supporting_figures(shot, shot.action) == ""


def test_round96_ecu_prop_only_does_not_inject_hand_and_uses_single_line_rule() -> None:
    shot = ShotDecision(
        grounded=True,
        setting="Vienna residence",
        action=(
            "The letter's first line fills the frame: slanted, hurried handwriting on paper, "
            "the address line alone visible without a signature"
        ),
        people={},
    )
    spec = PagePanelSpec(
        panel_id="p1c",
        role="detail",
        shot="extreme_close",
        action=shot.action,
        setting_ref="Vienna residence",
        characters=[],
        shot_decision=shot,
    )
    ecu_prompt = _enforce_extreme_closeup_prompt("extreme close-up of the letter", spec)
    assert _ECU_PROP_ONLY_RULE in ecu_prompt
    assert _ECU_OBJECT_RULE not in ecu_prompt
    assert "hand or finger" not in ecu_prompt

    ink_prompt = _round77_prompt_fixes(ecu_prompt, spec, _state())
    assert _SINGLE_LINE_LETTER_INK_RULE in ink_prompt
    assert _WRITTEN_PAGE_INK_RULE not in ink_prompt


def test_round96_letter_rests_apart_adds_spatial_separation_directive() -> None:
    shot = ShotDecision(
        grounded=True,
        setting="Vienna residence",
        action=(
            "Writer reclines in a back chair at a small table, a newspaper open in one hand; "
            "a tray of mail sits beside him, while one thick, unmarked letter rests apart."
        ),
        people={
            "Writer": PanelPerson(label="Writer", gender="male", stage="adult", timeline="present")
        },
    )
    spec = PagePanelSpec(
        panel_id="p1a",
        shot="extreme_wide",
        action=shot.action,
        setting_ref="Vienna residence",
        characters=["Writer@adult"],
        shot_decision=shot,
    )
    fixed = _round77_prompt_fixes("extreme wide shot", spec, _state())
    assert _LETTER_RESTS_APART_RULE in fixed


def test_round96_elderly_hair_slash_form_compatible_with_adult_stage() -> None:
    person = PanelPerson(
        label="Maid John",
        identity="identity: Maid John (male)",
        gender="male",
        stage="adult",
        timeline="past",
        hair="thinning, grey/white",
    )
    visible = VisiblePerson(
        name="Maid John",
        apparent_stage="adult",
        apparent_age="68",
        hair="thinning grey/white, receding hairline",
        face="weathered, lined, grey-haired old servant with calm expression",
    )
    assert appearance_conflict(person, visible) == ""


def test_round96_unstated_underlayer_observation_noise_filtered_for_multi_cast() -> None:
    camera = ShotDecision(
        grounded=True,
        people={
            "Girl": PanelPerson(
                label="Girl",
                gender="female",
                stage="teen",
                timeline="past",
                outfit="a dark green wool dress with a light sash",
            ),
            "Ferdinand": PanelPerson(
                label="Ferdinand",
                gender="male",
                stage="adult",
                timeline="past",
                outfit="a brown work jacket",
            ),
        },
    )
    defect = (
        "Ferdinand is wearing a brown jacket with a dark tie but not a white collared shirt "
        "as described in the observations."
    )
    assert _unstated_underlayer_observation_noise(defect, camera) is True

    # If the character's grounded outfit explicitly requires a collared shirt, do NOT drop it.
    camera_with_shirt = ShotDecision(
        grounded=True,
        people={
            "Ferdinand": PanelPerson(
                label="Ferdinand",
                gender="male",
                stage="adult",
                timeline="past",
                outfit="a brown work jacket over a white collared shirt",
            ),
        },
    )
    assert _unstated_underlayer_observation_noise(defect, camera_with_shirt) is False


def test_round96_compare_art_omits_outfit_on_extreme_close_face_shot(monkeypatch) -> None:
    shot = ShotDecision(
        grounded=True,
        setting="Gate entrance of the building",
        action=(
            "Extreme close-up of Girl@teen's burning cheek; "
            "her eyes are wide, a single tear forming."
        ),
        people={
            "Girl": PanelPerson(
                label="Girl",
                gender="female",
                stage="teen",
                timeline="past",
                outfit="a dark green wool dress with a light sash",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1_pan4",
        role="detail",
        shot="extreme_close",
        action=shot.action,
        setting_ref="Gate entrance of the building",
        characters=["Girl@teen"],
        shot_decision=shot,
    )
    assert _omit_extreme_close_outfit(spec) is True

    captured_camera: list[ShotDecision] = []

    async def fake_review_image(*args, **kwargs):
        return PanelReview(
            consistent=True,
            visible_action=(
                "Extreme close-up of a teen girl's face with wide eyes and a single tear."
            ),
            visible_people=[
                VisiblePerson(
                    name="Girl",
                    apparent_stage="teen",
                    apparent_age="14",
                    outfit="white collared blouse edge",
                    face="wide eyes, single tear",
                )
            ],
            gender_consistent=True,
            age_consistent=True,
            stage_consistent=True,
            appearance_consistent=True,
            action_consistent=True,
        )

    async def fake_inspect_panel(chat, image, camera, inventory, **kwargs):
        captured_camera.append(camera)
        return PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            readable_text=[],
            defects=[],
        )

    import core.agent.tools as tools_mod

    monkeypatch.setattr(tools_mod, "ensure_shot", lambda _s, _p: shot)
    monkeypatch.setattr(tools_mod, "_review_image", fake_review_image)
    monkeypatch.setattr(tools_mod, "inspect_panel", fake_inspect_panel)

    art = PanelArt(panel_id="ch2_p1_pan4", page_id="p1", prompt="extreme close-up")
    review = asyncio.run(_compare_art(_state(), None, spec, art, "fake.png"))
    assert captured_camera
    assert captured_camera[0].people["Girl"].outfit == ""
    assert review.consistent is True
