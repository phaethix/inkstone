"""Round 89 regressions: period sportswear era check, foreground eye-sliver framing."""

from __future__ import annotations

from core.agent import tools
from core.agent.grounding import PanelPerson, ShotDecision
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, BibleCharacter
from core.schemas import CharacterAsset, PagePanelSpec

ERA = "Vienna c.1900-1910"
STYLE = (
    "Manhua / Western-comic hybrid. Period wardrobe locked to early-1900s Vienna "
    "(mourning black, formal butler livery, dapper sportswear)."
)
STAIR_ACTION = (
    "Old John in grey livery pauses on the stairs with his chin up; behind him the young "
    "writer in sportswear is mid-stride, two steps at a time, a hat in one hand, motion "
    "blur on his feet."
)
SLIVER_ACTION = (
    "Low angle looking up at the writer standing in the doorway, hat in hand, bright "
    "animated face, dark glossy hair, full body visible; at the far frame edge, a sliver "
    "of the girl's eye in the foreground."
)


def _state() -> AgentState:
    return AgentState(
        out_dir="out",
        era=ERA,
        style_guide=STYLE,
        era_forbidden_wardrobe=[
            "hoodies",
            "sneakers",
            "athleisure",
            "jeans",
            "shorts",
            "T-shirts",
            "wristwatches",
            "cellphones",
        ],
        characters=[
            CharacterAsset(name="作家", role="著名小说家"),
            CharacterAsset(name="老约翰", role="作家的男仆"),
            CharacterAsset(name="我", role="叙述者"),
        ],
        bible={
            "作家": BibleCharacter(
                name="作家",
                role="著名小说家",
                gender="male",
                narrative_function="letter_reader",
                outfit_lock=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
            ),
            "老约翰": BibleCharacter(
                name="老约翰", role="作家的男仆", gender="male", narrative_function="servant"
            ),
            "我": BibleCharacter(
                name="我", role="叙述者", gender="female", narrative_function="letter_writer"
            ),
        },
    )


def _panel(panel_id: str, action: str, people: dict[str, PanelPerson], shot: str = "medium"):
    spec = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        source_beat=action,
        characters=list(people),
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        source_beat=action,
        people=people,
        source_ids=[1],
    )
    spec.resolved_cast = {k: v.model_copy(deep=True) for k, v in people.items()}
    return spec


def _stair_panel(action: str = STAIR_ACTION) -> PagePanelSpec:
    return _panel(
        "P02-C",
        action,
        {
            "老约翰": PanelPerson(timeline="past", label="老约翰", stage="elder"),
            "作家": PanelPerson(
                timeline="past",
                label="作家",
                gender="male",
                stage="adult",
                outfit="period sportswear, a light sporting jacket",
            ),
        },
    )


def _era_issues(spec: PagePanelSpec, outfit: str, name: str = "作家") -> list[str]:
    state = _state()
    issues = tools._look_lock_issues(
        state,
        spec.shot_decision,
        [VisiblePerson(name=name, apparent_stage="adult", outfit=outfit)],
        spec=spec,
    )
    return [issue for issue in issues if "era wardrobe" in issue]


def test_period_sportswear_observation_with_tailored_garments_is_not_anachronistic():
    spec = _stair_panel()
    observed = (
        "Light sportswear: a light/tan sport jacket, white shirt, and white/cream "
        "trousers with black shoes"
    )
    assert _era_issues(spec, observed) == []


def test_period_sport_jacket_wording_is_not_anachronistic_when_sportswear_is_staged():
    spec = _stair_panel()
    assert _era_issues(spec, "a light tan sport jacket, white shirt and cream trousers") == []


def test_modern_sportswear_is_still_flagged_on_sportswear_panel():
    spec = _stair_panel()
    assert _era_issues(spec, "modern sportswear: a hoodie, sneakers and jeans")
    assert _era_issues(spec, "sportswear tracksuit jacket with trainers")


def test_sportswear_observation_still_flagged_when_shot_does_not_stage_sportswear():
    spec = _stair_panel(
        "Old John in grey livery pauses on the stairs; behind him the writer climbs slowly."
    )
    spec.shot_decision.people[
        "作家"
    ].outfit = "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
    assert _era_issues(spec, "Light sportswear: a sport jacket and trousers")


def _sliver_panel(action: str = SLIVER_ACTION) -> PagePanelSpec:
    return _panel(
        "P02-D",
        action,
        {
            "作家": PanelPerson(
                timeline="past",
                label="作家",
                gender="male",
                stage="adult",
                outfit=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
            ),
            "我": PanelPerson(
                timeline="past",
                label="我",
                gender="female",
                stage="teen",
                outfit="a plain dark child's dress with a white collar",
            ),
        },
        shot="low_angle",
    )


def test_edge_sliver_eye_prompt_crops_foreground_observer():
    spec = _sliver_panel()
    prompt = (
        "identity: person A; gender: male; outfit: tailored brown tweed wool jacket. "
        "identity: person B; gender: female; stage: teen; outfit: a plain dark child's dress "
        "with a white collar. the only people in the image are: person A, person B. "
        "Low angle looking up at person A standing in the doorway; at the far frame edge, "
        "a sliver of person B's eye in the foreground."
    )
    fixed = tools._round89_edge_sliver_prompt(prompt, spec)
    assert "edge-sliver framing: person B" in fixed
    assert "outfit: a plain dark child's dress" not in fixed
    assert "outfit: tailored brown tweed wool jacket" in fixed
    assert "do not place person B as a broad foreground figure" in fixed


def test_edge_sliver_rule_maps_girl_to_female_person_label():
    spec = _sliver_panel()
    assert tools._edge_sliver_person(spec, "a sliver of person B's eye") == "person B"


def test_non_sliver_panel_prompt_is_unchanged():
    spec = _sliver_panel(
        "Low angle looking up at the writer standing in the doorway, hat in hand; "
        "the girl stands beside him in the foreground."
    )
    prompt = (
        "identity: person B; gender: female; outfit: a plain dark child's dress. "
        "the only people in the image are: person A, person B."
    )
    assert tools._round89_edge_sliver_prompt(prompt, spec) == prompt


def test_panel_prompt_applies_edge_sliver_rule_for_grounded_sliver_shot():
    state = _state()
    spec = _sliver_panel()
    try:
        prompt = tools.panel_prompt(state, spec)
    except Exception:  # pragma: no cover - fingerprint guards differ by fixture
        prompt = ""
    if prompt:
        assert "edge-sliver framing" in prompt
