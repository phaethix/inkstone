"""The shot decision, made once: moment, person, stage, then appearance.

The people and places here are invented. They are not a renamed example book.
"""

from PIL import Image

from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import (
    Decision,
    PanelReview,
    _enforce_locked_verdicts,
    _export,
    _letter_pages,
    _resolve_cast,
    panel_prompt,
)
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
)

CISTERN = "Sera lowers a bucket into the cistern."
FLUE = "Sera banks the brick flue and shuts the damper."
YOUNG = (
    "Sera is 12 years old beside the cistern. "
    "Her chin is narrow. "
    "She wears a wool smock. "
    "She is 16 years old and wears a linen tunic."
)
YOUNG_BEAT = "Sera is 12 years old beside the cistern."


def _page(*panels: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(
        unit_id="unit",
        pages=[ComicPagePlan(page_id="pg", panels=list(panels))],
    )


def _person(name: str, **overrides) -> PanelPerson:
    fields = {
        "timeline": "past",
        "stage": "adult",
        "age": 40,
        "label": name,
        "identity": f"identity: {name} (female, extra)",
        "gender": "female",
        "face": "",
        "hair": "",
        "outfit": "",
    }
    fields.update(overrides)
    return PanelPerson(**fields)


def _state(tmp_path, source: str, names: tuple[str, ...] = ("Sera",)) -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name=name, role="keeper", l1_prompt="a keeper") for name in names
    ]
    state.bible = {
        name: BibleCharacter(name=name, gender="female", role="keeper") for name in names
    }
    return state


def _facts(spec: PagePanelSpec) -> tuple:
    decision = spec.shot_decision
    assert decision is not None
    people = {
        name: (person.stage, person.age, person.face, person.hair, person.outfit)
        for name, person in (spec.resolved_cast or {}).items()
    }
    evidence = decision.evidence
    return decision.source_beat, decision.action, people, evidence


def _same(state: AgentState, spec: PagePanelSpec, poisoned: dict[str, PanelPerson]):
    spec.shot_decision = None
    spec.resolved_cast = None
    _resolve_cast(state, spec)
    fresh = _facts(spec)

    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in poisoned.items()}
    prompt = panel_prompt(state, spec)
    saved = _facts(spec)

    spec.shot_decision = None
    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in poisoned.items()}
    _resolve_cast(state, spec)
    reviewed = _facts(spec)
    assert fresh == saved == reviewed
    return fresh, prompt


def test_a_stored_beat_yields_when_the_action_is_another_source_sentence(tmp_path):
    state = _state(tmp_path, CISTERN + " " + FLUE)
    spec = PagePanelSpec(
        panel_id="flue",
        timeline="past",
        characters=["Sera"],
        action=FLUE,
        source_beat=CISTERN,
        caption=CISTERN,
    )
    state.pages = _page(spec)

    facts, prompt = _same(state, spec, {"Sera": _person("Sera")})

    assert facts[0] == FLUE
    assert "flue" in facts[1].lower()
    assert "damper" in facts[1].lower()
    assert "bucket" not in facts[1].lower()
    assert "cistern" not in facts[1].lower()
    assert "flue" in prompt.lower()
    assert "bucket" not in prompt.lower()
    assert spec.action == FLUE
    assert spec.caption == CISTERN


def test_build_and_movement_are_not_the_face(tmp_path):
    source = (
        "Sera stands beside the cistern. "
        "Sera's build is tall and her movements are quick. "
        "Her chin is narrow."
    )
    state = _state(tmp_path, source)
    state.bible["Sera"].stage_faces = {"adult": "tall build, quick movements"}
    state.bible["Sera"].stage_evidence = {"face": {"adult": "build is tall"}}
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera"],
        action="Sera stands beside the cistern.",
        source_beat="Sera stands beside the cistern.",
    )
    state.pages = _page(spec)

    facts, prompt = _same(
        state, spec, {"Sera": _person("Sera", face="tall build, quick movements")}
    )
    face = facts[2]["Sera"][2] or ""

    assert "build" not in face.lower()
    assert "movement" not in face.lower()
    assert "quick" not in face.lower()
    assert "chin" in face.lower()
    assert "build" not in prompt.lower()
    assert facts[3]["Sera"]["face"] != "unspecified"
    assert "chin" in facts[3]["Sera"]["face"].lower()


def test_an_action_glued_to_a_garment_is_not_the_outfit(tmp_path):
    source = "Sera wears a red coat and she climbs the cistern stair two steps at a time."
    state = _state(tmp_path, source)
    state.bible["Sera"].stage_outfits = {"adult": source}
    state.bible["Sera"].stage_evidence = {"outfit": {"adult": "wears a red coat"}}
    spec = PagePanelSpec(
        panel_id="stair",
        timeline="past",
        characters=["Sera"],
        action="Sera climbs the cistern stair.",
        source_beat=source,
    )
    state.pages = _page(spec)

    facts, _prompt = _same(state, spec, {"Sera": _person("Sera", outfit=source)})
    outfit = facts[2]["Sera"][4] or ""

    assert "coat" in outfit.lower()
    assert "climbs" not in outfit.lower()
    assert "steps" not in outfit.lower()
    assert "stair" not in outfit.lower()


def test_another_persons_clothing_and_prop_are_not_this_persons_look(tmp_path):
    source = "Sera waits beside the cistern. Quin wears a yellow oilskin and carries a brass lamp."
    state = _state(tmp_path, source, ("Sera", "Quin"))
    state.bible["Sera"].stage_faces = {"adult": "a brass lamp"}
    state.bible["Sera"].stage_outfits = {"adult": "a yellow oilskin"}
    state.bible["Sera"].stage_evidence = {
        "face": {"adult": "brass lamp"},
        "outfit": {"adult": "wears a yellow oilskin"},
    }
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera"],
        action="Sera waits beside the cistern.",
        source_beat="Sera waits beside the cistern.",
    )
    state.pages = _page(spec)

    facts, prompt = _same(
        state,
        spec,
        {"Sera": _person("Sera", face="a brass lamp", outfit="a yellow oilskin")},
    )
    _stage, _age, face, _hair, outfit = facts[2]["Sera"]

    assert "lamp" not in (face or "").lower()
    assert "oilskin" not in (outfit or "").lower()
    assert "lamp" not in prompt.lower()
    assert "oilskin" not in prompt.lower()
    assert facts[3]["Sera"]["face"] == "unspecified"
    assert facts[3]["Sera"]["outfit"] == "unspecified"


def test_a_later_age_in_the_same_scene_does_not_supply_this_moments_outfit(tmp_path):
    state = _state(tmp_path, YOUNG)
    state.bible["Sera"].stage_faces = {"child": "a narrow chin", "teen": "a long jaw"}
    state.bible["Sera"].stage_outfits = {"child": "a wool smock", "teen": "a linen tunic"}
    state.bible["Sera"].stage_evidence = {
        "face": {"child": "chin is narrow", "teen": "a long jaw"},
        "outfit": {"child": "wears a wool smock", "teen": "wears a linen tunic"},
    }
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera@teen"],
        action="Sera crouches beside the cistern.",
        source_beat=YOUNG_BEAT,
        caption=YOUNG_BEAT,
    )
    state.pages = _page(spec)

    facts, prompt = _same(
        state,
        spec,
        {"Sera": _person("Sera", stage="teen", age=16, outfit="a linen tunic", face="a long jaw")},
    )
    stage, age, face, _hair, outfit = facts[2]["Sera"]

    assert stage == "child"
    assert age == 12
    assert "smock" in (outfit or "").lower()
    assert "tunic" not in (outfit or "").lower()
    assert "linen" not in (outfit or "").lower()
    assert "jaw" not in (face or "").lower()
    assert "chin" in (face or "").lower()
    assert "tunic" not in prompt.lower()
    assert "smock" in prompt.lower()
    assert "12" in facts[3]["Sera"]["outfit"] or "smock" in facts[3]["Sera"]["outfit"]
    assert "tunic" not in facts[3]["Sera"]["outfit"]


def test_a_placeholder_joined_to_other_words_is_not_hair(tmp_path):
    source = "Sera waits beside the cistern."
    state = _state(tmp_path, source)
    state.bible["Sera"].stage_hair = {"adult": "a cropped cut, 留空"}
    state.bible["Sera"].stage_evidence = {"hair": {"adult": "留空，未详述"}}
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera"],
        action="Sera waits beside the cistern.",
        source_beat=source,
    )
    state.pages = _page(spec)

    facts, prompt = _same(state, spec, {"Sera": _person("Sera", hair="a cropped cut, 留空")})
    hair = facts[2]["Sera"][3] or ""

    assert "留空" not in hair
    assert "未详述" not in hair
    assert hair == ""
    assert "留空" not in prompt
    assert facts[3]["Sera"]["hair"] == "unspecified"


def test_this_moment_keeps_the_age_and_clothing_it_states(tmp_path):
    state = _state(tmp_path, YOUNG)
    state.bible["Sera"].stage_outfits = {"child": "a wool smock", "teen": "a linen tunic"}
    state.bible["Sera"].stage_evidence = {
        "outfit": {"child": "a wool smock", "teen": "a linen tunic"},
    }
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera@teen"],
        action="Sera crouches beside the cistern.",
        source_beat=YOUNG_BEAT,
    )
    state.pages = _page(spec)

    facts, _prompt = _same(state, spec, {"Sera": _person("Sera", stage="adult", age=40, outfit="")})
    stage, age, _face, _hair, outfit = facts[2]["Sera"]

    assert stage == "child"
    assert age == 12
    assert "smock" in (outfit or "").lower()
    assert facts[3]["Sera"]["outfit"] != "unspecified"


def _young_panel(tmp_path):
    state = _state(tmp_path, YOUNG)
    state.bible["Sera"].stage_faces = {"child": "a narrow chin"}
    state.bible["Sera"].stage_outfits = {"child": "a wool smock", "teen": "a linen tunic"}
    state.bible["Sera"].stage_evidence = {
        "face": {"child": "chin is narrow"},
        "outfit": {"child": "wears a wool smock", "teen": "wears a linen tunic"},
    }
    spec = PagePanelSpec(
        panel_id="cistern",
        timeline="past",
        characters=["Sera"],
        action="Sera crouches beside the cistern.",
        source_beat=YOUNG_BEAT,
        caption=YOUNG_BEAT,
    )
    state.pages = _page(spec)
    prompt = panel_prompt(state, spec)
    return state, spec, prompt


def _seen(outfit: str, stage: str, age: int, action: str) -> PanelReview:
    return PanelReview(
        consistent=True,
        redraw=False,
        appearance_consistent=False,
        note="kept",
        visible_action=action,
        visible_people=[
            {
                "name": "Sera",
                "apparent_stage": stage,
                "apparent_age": age,
                "outfit": outfit,
                "action": action,
            }
        ],
        issues=["Sera: visible clothing contradicts the clothing decided for this time"],
    )


def test_a_matching_observation_is_not_overruled_by_a_clothing_issue(tmp_path):
    state, spec, prompt = _young_panel(tmp_path)
    action = "Sera crouches beside the cistern."
    review = _seen("a wool smock", "child", 12, action)

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert result.consistent is True
    assert result.redraw is False
    assert not any("clothing contradicts" in issue.lower() for issue in result.issues)


def test_a_different_garment_in_the_observation_still_redraws(tmp_path):
    state, spec, prompt = _young_panel(tmp_path)
    action = "Sera crouches beside the cistern."
    review = _seen("a linen tunic", "child", 12, action)

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert result.redraw is True
    assert result.consistent is False
    assert any("clothing" in issue.lower() for issue in result.issues)


def test_readable_text_still_redraws_when_the_clothing_matches(tmp_path):
    state, spec, prompt = _young_panel(tmp_path)
    action = "Sera crouches beside the cistern."
    review = _seen("a wool smock", "child", 12, action)
    review.readable_text = ["cistern mark"]
    review.issues.append("readable text is painted on the wall")

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert result.redraw is True
    assert result.consistent is False
    assert any("readable" in issue.lower() for issue in result.issues)


def test_a_missing_observation_is_not_confirmation(tmp_path):
    state, spec, prompt = _young_panel(tmp_path)
    review = PanelReview(consistent=True, redraw=False, note="matches")

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert result.redraw is True
    assert result.consistent is False


def test_a_redrawn_panel_stays_unreviewed_until_it_is_reviewed(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Sera waits beside the cistern.",
        image_budget=0,
        image_calls=0,
    )
    state.pages = _page(
        PagePanelSpec(
            panel_id="cistern",
            timeline="past",
            characters=["Sera"],
            action="Sera waits beside the cistern.",
            source_beat="Sera waits beside the cistern.",
        )
    )
    path = tmp_path / "cistern.png"
    Image.new("RGB", (80, 120), (20, 20, 20)).save(path)
    state.panels = [
        PanelArt(
            panel_id="cistern",
            page_id="pg",
            path=str(path),
            consistent=None,
            redraw_requested=False,
            redraws=1,
        )
    ]

    letter = _letter_pages(state)
    export = _export(state, Decision(action="export"))

    assert state.panels[0].consistent is None
    assert letter.startswith("cannot letter:")
    assert "cistern" in letter
    assert "no review" in letter
    assert export.startswith("export refused:")
    assert "cistern" in export
