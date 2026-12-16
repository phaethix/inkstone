"""One stored shot decision, shared by resolution, the draw prompt, and review.

The names, places, and garments here are not taken from the example book.
"""

from core.agent.state import AgentState, BibleCharacter
from core.agent.tools import (
    PanelReview,
    _depicted_action,
    _enforce_locked_verdicts,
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

FERRY = "黎明时她在渡口买了北岸的船票。"
LATER = "午后她在温室里翻开账册站着看书。"
CROSS_SOURCE = FERRY + LATER
LATER_ACTION = "She opens the ledger inside the glasshouse in the afternoon."
SAME_ACTION = "At dawn she buys a ferry ticket on the north shore."

LOOK_SOURCE = (
    "Leda is 12 years old at the ferry landing. Her bearing is steady and her build is slight. "
    "She wears a canvas duster. "
    "The next year Leda has hollow cheeks and deep lines and wears a cedar cloak in the tram shed."
)
LOOK_BEAT = "Leda is 12 years old at the ferry landing."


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
        "face": "hollow cheeks and deep lines",
        "hair": "",
        "outfit": "a cedar cloak",
    }
    fields.update(overrides)
    return PanelPerson(**fields)


def _facts(spec: PagePanelSpec) -> tuple:
    decision = spec.shot_decision
    assert decision is not None
    people = {
        name: (person.stage, person.age, person.face, person.hair, person.outfit)
        for name, person in (spec.resolved_cast or {}).items()
    }
    return (
        tuple(sorted(people)),
        decision.timeline,
        decision.source_beat,
        decision.caption,
        decision.action,
        people,
    )


def _same_decision(state: AgentState, spec: PagePanelSpec, poisoned: dict[str, PanelPerson]):
    """Fresh resolution, the saved cast panel_prompt reads, and review."""
    spec.shot_decision = None
    spec.resolved_cast = None
    _resolve_cast(state, spec)
    fresh = _facts(spec)

    spec.resolved_cast = {
        name: person.model_copy(deep=True) for name, person in poisoned.items()
    }
    prompt = panel_prompt(state, spec)
    saved = _facts(spec)

    spec.shot_decision = None
    spec.resolved_cast = {
        name: person.model_copy(deep=True) for name, person in poisoned.items()
    }
    reviewed_action = _depicted_action(state, spec)
    _resolve_cast(state, spec)
    reviewed = _facts(spec)
    assert fresh == saved == reviewed
    assert reviewed_action == spec.shot_decision.action
    return fresh, prompt


def _leda_state(tmp_path) -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text=LOOK_SOURCE)
    state.characters = [CharacterAsset(name="Leda", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Leda": BibleCharacter(
            name="Leda",
            gender="female",
            role="courier",
            stage_faces={
                "child": "bearing steady, slight build",
                "adult": "hollow cheeks and deep lines",
            },
            stage_outfits={"child": "a canvas duster", "adult": "a cedar cloak"},
            stage_evidence={
                "face": {
                    "child": "bearing is steady and her build is slight",
                    "adult": "hollow cheeks and deep lines",
                },
                "outfit": {
                    "child": "wears a canvas duster",
                    "adult": "a cedar cloak",
                },
            },
        )
    }
    return state


def _leda_panel() -> PagePanelSpec:
    return PagePanelSpec(
        panel_id="landing",
        timeline="past",
        characters=["Leda"],
        action="Leda waits at the ferry landing.",
        source_beat=LOOK_BEAT,
        setting_ref="ferry landing",
    )


def test_a_later_cross_language_action_follows_the_beat_sentence(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text=CROSS_SOURCE)
    state.characters = [CharacterAsset(name="Bram", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Bram": BibleCharacter(
            name="Bram",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a square jaw"},
        )
    }
    spec = PagePanelSpec(
        panel_id="ticket",
        timeline="past",
        characters=["Bram"],
        action=LATER_ACTION,
        source_beat=CROSS_SOURCE,
        caption=FERRY,
        setting_ref="ferry landing",
    )
    state.pages = _page(spec)
    poisoned = {"Bram": _person("Bram", timeline="past", stage="adult", gender="male")}

    facts, prompt = _same_decision(state, spec, poisoned)

    assert facts[4] == FERRY
    assert "账册" not in facts[4]
    assert "ledger" not in prompt.lower()
    assert "glasshouse" not in prompt.lower()
    assert "船票" in prompt
    assert spec.caption == FERRY
    assert spec.action == LATER_ACTION


def test_a_cross_language_paraphrase_of_this_moment_stays(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text=CROSS_SOURCE)
    state.characters = [CharacterAsset(name="Bram", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Bram": BibleCharacter(
            name="Bram",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a square jaw"},
        )
    }
    spec = PagePanelSpec(
        panel_id="ticket",
        timeline="past",
        characters=["Bram"],
        action=SAME_ACTION,
        source_beat=FERRY,
        caption=FERRY,
        setting_ref="ferry landing",
    )
    state.pages = _page(spec)
    poisoned = {"Bram": _person("Bram", timeline="past", stage="adult", gender="male")}

    facts, prompt = _same_decision(state, spec, poisoned)

    assert facts[4] == SAME_ACTION
    assert "ferry ticket" in prompt.lower()
    assert "north shore" in prompt.lower()
    assert "账册" not in facts[4]
    assert spec.caption == FERRY


def test_a_saved_cast_from_another_time_is_replaced(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    poisoned = {"Leda": _person("Leda")}

    facts, prompt = _same_decision(state, spec, poisoned)
    people = facts[5]["Leda"]

    assert people[0] == "child"
    assert people[1] == 12
    assert "hollow cheeks" not in (people[2] or "").lower()
    assert "cedar" not in (people[4] or "").lower()
    assert "canvas duster" in prompt.lower()
    assert "cedar" not in prompt.lower()
    assert "hollow cheeks" not in prompt.lower()


def test_a_look_without_a_face_noun_stays_on_every_path(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    poisoned = {"Leda": _person("Leda", face="", outfit="")}

    facts, prompt = _same_decision(state, spec, poisoned)
    face = facts[5]["Leda"][2] or ""

    assert "bearing" in face.lower() or "slight" in face.lower()
    assert "unspecified" not in face.lower()
    assert "未详述" not in face
    assert "bearing" in prompt.lower() or "slight" in prompt.lower()
    evidence = spec.shot_decision.evidence["Leda"]["face"]
    assert evidence != "unspecified"


def test_a_later_life_face_does_not_stay_on_a_younger_stage(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    poisoned = {
        "Leda": _person("Leda", stage="child", age=12, face="hollow cheeks and deep lines")
    }

    facts, prompt = _same_decision(state, spec, poisoned)
    face = (facts[5]["Leda"][2] or "").lower()

    assert facts[5]["Leda"][0] == "child"
    assert "hollow" not in face
    assert "deep lines" not in face
    assert "hollow" not in prompt.lower()


def test_a_redraw_note_cannot_replace_the_shot(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)

    prompt = panel_prompt(
        state,
        spec,
        "wear a cedar cloak, age 40 to 44, she is an adult now",
    )

    person = spec.resolved_cast["Leda"]
    assert person.stage == "child"
    assert person.age == 12
    assert "canvas duster" in (person.outfit or "").lower()
    assert "cedar" not in prompt.lower()
    assert "40" not in prompt
    assert "adult now" not in prompt.lower()
    assert spec.shot_decision.action == "Leda waits at the ferry landing."
    assert spec.caption is None


def test_an_agreeing_keep_verdict_does_not_accept_a_contradiction_or_a_gap(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    prompt = panel_prompt(state, spec)
    contradicting = PanelReview(
        consistent=True,
        redraw=False,
        note="matches",
        visible_action="Leda waits at the ferry landing.",
        visible_people=[
            {
                "name": "Leda",
                "apparent_stage": "adult",
                "apparent_age": 40,
                "outfit": "a cedar cloak",
                "action": "Leda waits at the ferry landing.",
            }
        ],
    )
    omitted = PanelReview(
        consistent=True,
        redraw=False,
        note="matches",
        visible_people=[{"name": "Leda", "apparent_stage": "child", "outfit": "a canvas duster"}],
    )
    missing_person = PanelReview(
        consistent=True,
        redraw=False,
        note="matches",
        visible_action="Leda waits at the ferry landing.",
    )

    for review in (contradicting, omitted, missing_person):
        result = _enforce_locked_verdicts(review, state, spec, prompt)
        assert result.redraw
        assert result.consistent is False
    assert spec.resolved_cast["Leda"].stage == "child"
    assert spec.resolved_cast["Leda"].age == 12


def test_a_complete_observation_that_matches_the_shot_may_be_kept(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    prompt = panel_prompt(state, spec)
    review = PanelReview(
        consistent=False,
        redraw=True,
        note="bearing steady, canvas duster",
        visible_action="Leda waits at the ferry landing.",
        visible_people=[
            {
                "name": "Leda",
                "apparent_stage": "child",
                "apparent_age": 12,
                "outfit": "a canvas duster",
                "action": "Leda waits at the ferry landing.",
            }
        ],
    )

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert result.consistent is True
    assert result.redraw is False


def test_a_prompt_that_contradicts_the_shot_is_not_accepted(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    panel_prompt(state, spec)
    review = PanelReview(
        consistent=True,
        redraw=False,
        visible_action="Leda waits at the ferry landing.",
        visible_people=[
            {
                "name": "Leda",
                "apparent_stage": "child",
                "apparent_age": 12,
                "outfit": "a canvas duster",
                "action": "Leda waits at the ferry landing.",
            }
        ],
    )
    bad_prompt = (
        "identity: Leda (female, extra); timeline: past; stage: adult; "
        "about 40 years old; outfit: a cedar cloak"
    )

    result = _enforce_locked_verdicts(review, state, spec, bad_prompt)

    assert result.redraw
    assert result.consistent is False
