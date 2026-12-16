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
    "Her chin is narrow. "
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

    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in poisoned.items()}
    prompt = panel_prompt(state, spec)
    saved = _facts(spec)

    spec.shot_decision = None
    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in poisoned.items()}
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
                "child": "a narrow chin",
                "adult": "hollow cheeks and deep lines",
            },
            stage_outfits={"child": "a canvas duster", "adult": "a cedar cloak"},
            stage_evidence={
                "face": {
                    "child": "chin is narrow",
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


def test_a_cross_language_action_is_not_replaced_by_the_beat_sentence(tmp_path):
    """Shared words are not required, and their absence does not paste the beat.

    The English sentence is not the wording of either Chinese sentence. The
    caption pins the ferry sentence as the moment. The planned action stays.
    The ferry sentence is not copied into the action.
    """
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

    assert facts[4] == LATER_ACTION
    assert FERRY not in facts[4]
    assert "账册" not in facts[4]
    assert "ledger" in prompt.lower()
    assert facts[2] == FERRY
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

    assert "chin" in face.lower()
    assert "bearing" not in face.lower()
    assert "build" not in face.lower()
    assert "unspecified" not in face.lower()
    assert "chin" in prompt.lower()
    evidence = spec.shot_decision.evidence["Leda"]["face"]
    assert evidence != "unspecified"
    assert "chin" in evidence.lower()


def test_a_later_life_face_does_not_stay_on_a_younger_stage(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    poisoned = {"Leda": _person("Leda", stage="child", age=12, face="hollow cheeks and deep lines")}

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


def _kiln_state(tmp_path, source: str, names: tuple[str, ...] = ("Iona",)) -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name=name, role="keeper", l1_prompt="a keeper") for name in names
    ]
    state.bible = {
        name: BibleCharacter(
            name=name,
            gender="female",
            role="keeper",
            stage_faces={"adult": "a square jaw", "child": "a round face"},
        )
        for name in names
    }
    return state


def test_a_quotation_is_not_the_drawn_action(tmp_path):
    spoken = 'Iona said, "The kiln is still hot".'
    later = "The next year she buys a ticket and sits in the tram."
    state = _kiln_state(tmp_path, spoken + " " + later)
    spec = PagePanelSpec(
        panel_id="kiln",
        timeline="past",
        characters=["Iona"],
        action=later,
        source_beat=spoken,
        caption=spoken,
    )
    state.pages = _page(spec)
    poisoned = {"Iona": _person("Iona", timeline="past", stage="adult")}

    facts, prompt = _same_decision(state, spec, poisoned)
    action = facts[4]

    # The planned action is the later source sentence, so that sentence is the
    # moment. The quotation is not the drawn action.
    assert facts[2] == later
    assert "said" not in action
    assert "hot" not in action
    assert "tram" in action
    assert "ticket" in action
    assert "hot" not in prompt.lower()
    assert "tram" in prompt.lower()
    assert spec.action == later
    assert spec.caption == spoken


def test_a_paraphrase_of_the_quoted_moment_stays(tmp_path):
    spoken = 'Iona said, "The kiln is still hot".'
    later = "The next year she buys a ticket and sits in the tram."
    planned = "Her palm turns the damper on the kiln door."
    state = _kiln_state(tmp_path, spoken + " " + later)
    spec = PagePanelSpec(
        panel_id="damper",
        timeline="past",
        characters=["Iona"],
        action=planned,
        source_beat=spoken,
        caption=spoken,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona")})

    assert facts[4] == planned
    assert "damper" in prompt.lower()
    assert "tram" not in facts[4]
    assert "hot" not in facts[4]


def test_an_age_sentence_is_not_the_drawn_action(tmp_path):
    beat = "Iona is 11 years old on the stair."
    source = (
        beat + " She wears a tarred coat. "
        "The next year Iona has a lined face and wears a silk gown in the map room."
    )
    planned = "Iona climbs the stone stair."
    state = _kiln_state(tmp_path, source)
    state.bible["Iona"].stage_outfits = {"child": "a tarred coat", "adult": "a silk gown"}
    state.bible["Iona"].stage_faces["adult"] = "a lined face"
    state.bible["Iona"].stage_evidence = {
        "outfit": {"child": "wears a tarred coat", "adult": "a silk gown"},
        "face": {"adult": "a lined face"},
    }
    spec = PagePanelSpec(
        panel_id="stair",
        timeline="past",
        characters=["Iona"],
        action=planned,
        source_beat=beat,
        caption=beat,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona", age=40, stage="adult")})
    person = facts[5]["Iona"]

    assert facts[4] == planned
    assert "years old" not in facts[4]
    assert person[0] == "child"
    assert person[1] == 11
    assert "lined" not in (person[2] or "").lower()
    assert "silk" not in (person[4] or "").lower()
    assert "gown" not in prompt.lower()
    assert "climbs" in prompt.lower()


def test_a_feeling_sentence_is_not_the_drawn_action(tmp_path):
    beat = "She felt the old fear return."
    later = "Then she climbs the stone stair."
    state = _kiln_state(tmp_path, beat + " " + later)
    spec = PagePanelSpec(
        panel_id="fear",
        timeline="past",
        characters=["Iona"],
        action=later,
        source_beat=beat,
        caption=beat,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona")})

    # The planned action is the later source sentence, so that sentence is the
    # moment. The feeling sentence is not the drawn action.
    assert facts[2] == later
    assert "fear" not in facts[4]
    assert "felt" not in facts[4]
    assert "climbs" in facts[4]
    assert "stair" in facts[4]
    assert "fear" not in prompt.lower()
    assert "climbs" in prompt.lower()
    assert spec.action == later
    assert spec.caption == beat


def test_a_cross_language_paraphrase_with_no_shared_words_stays(tmp_path):
    moment = "黎明时她在窑边添了一铲煤。"
    later = "后来她在图室里摊开海图。"
    planned = "At dawn she feeds the kiln."
    state = _kiln_state(tmp_path, moment + later)
    spec = PagePanelSpec(
        panel_id="dawn",
        timeline="past",
        characters=["Iona"],
        action=planned,
        source_beat=moment,
        caption=moment,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona")})

    assert facts[4] == planned
    assert "海图" not in facts[4]
    assert "图室" not in facts[4]
    assert moment not in facts[4]
    assert "kiln" in prompt.lower()
    assert spec.caption == moment


def test_an_explicit_beat_of_another_moment_yields_to_the_actions_sentence(tmp_path):
    kiln = "Iona feeds the kiln at dawn."
    chart = "The next year she unrolls a chart in the map room."
    state = _kiln_state(tmp_path, kiln + " " + chart)
    spec = PagePanelSpec(
        panel_id="chart",
        timeline="past",
        characters=["Iona"],
        action=chart,
        source_beat=kiln,
    )
    state.pages = _page(spec)

    facts, _prompt = _same_decision(state, spec, {"Iona": _person("Iona")})

    assert facts[4] == chart
    assert facts[2] == chart
    assert "kiln" not in facts[4]
    assert spec.action == chart


def test_an_action_clause_is_not_stored_as_hair_or_outfit(tmp_path):
    source = "Iona wears a tarred coat on the stair. She is holding a hat at the kiln door."
    state = _kiln_state(tmp_path, source)
    state.bible["Iona"].stage_hair = {"adult": "holding a hat"}
    state.bible["Iona"].stage_outfits = {"adult": "she grips the iron rail"}
    state.bible["Iona"].stage_evidence = {
        "hair": {"adult": "holding a hat"},
        "outfit": {"adult": "grips the iron rail"},
    }
    spec = PagePanelSpec(
        panel_id="stair",
        timeline="present",
        characters=["Iona"],
        action="Iona stands on the stair.",
        source_beat="Iona wears a tarred coat on the stair.",
    )
    state.pages = _page(spec)

    facts, _prompt = _same_decision(state, spec, {"Iona": _person("Iona", hair="holding a hat")})
    _stage, _age, _face, hair, outfit = facts[5]["Iona"]

    assert "holding" not in (hair or "").lower()
    assert "hat" not in (hair or "").lower()
    assert "grip" not in (outfit or "").lower()
    assert "rail" not in (outfit or "").lower()
    assert "tarred" in (outfit or "").lower()
    assert "coat" in (outfit or "").lower()


def test_another_persons_garment_is_not_this_persons_outfit(tmp_path):
    source = "Iona wears a tarred coat on the stair. Bram wears a yellow oilskin by the winch."
    state = _kiln_state(tmp_path, source, ("Iona", "Bram"))
    state.bible["Bram"].gender = "male"
    spec = PagePanelSpec(
        panel_id="stair",
        timeline="present",
        characters=["Iona"],
        action="Iona stands on the stair.",
        source_beat="Iona wears a tarred coat on the stair.",
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(
        state, spec, {"Iona": _person("Iona", outfit="a yellow oilskin")}
    )

    outfit = (facts[5]["Iona"][4] or "").lower()
    assert "tarred" in outfit
    assert "oilskin" not in outfit
    assert "oilskin" not in prompt.lower()


def test_a_person_the_moment_names_stays_when_the_shot_focuses_elsewhere(tmp_path):
    beat = "Tess stands on the stair beside her."
    state = _kiln_state(tmp_path, beat, ("Iona", "Tess"))
    spec = PagePanelSpec(
        panel_id="hands",
        timeline="past",
        characters=["Iona", "Tess"],
        action="Close on Iona's hands on the lamp.",
        source_beat=beat,
        caption=beat,
    )
    state.pages = _page(spec)
    poisoned = {"Iona": _person("Iona")}

    facts, prompt = _same_decision(state, spec, poisoned)

    assert "Iona" in facts[5]
    assert "Tess" in facts[5]
    assert "Tess" in prompt
    assert "Iona" in prompt


def test_a_broken_redraw_note_is_not_copied_into_the_prompt(tmp_path):
    state = _kiln_state(tmp_path, "Iona waits by the kiln door.")
    spec = PagePanelSpec(
        panel_id="door",
        timeline="past",
        characters=["Iona"],
        action="Iona waits by the kiln door.",
        source_beat="Iona waits by the kiln door.",
    )
    state.pages = _page(spec)

    prompt = panel_prompt(state, spec, note='redraw: "The kiln is still hot." ,')

    assert "hot" not in prompt.lower()
    assert "redraw" not in prompt.lower()
    assert spec.shot_decision.action == "Iona waits by the kiln door."


def test_a_keep_flag_does_not_accept_another_moments_action(tmp_path):
    spoken = 'Iona said, "The kiln is still hot".'
    later = "The next year she buys a ticket and sits in the tram."
    state = _kiln_state(tmp_path, spoken + " " + later)
    spec = PagePanelSpec(
        panel_id="kiln",
        timeline="past",
        characters=["Iona"],
        action=later,
        source_beat=spoken,
        caption=spoken,
    )
    state.pages = _page(spec)
    prompt = panel_prompt(state, spec)
    missing = PanelReview(consistent=True, redraw=False, note="matches")
    other = PanelReview(
        consistent=True,
        redraw=False,
        note="matches",
        visible_action=spoken,
        visible_people=[
            {
                "name": "Iona",
                "apparent_stage": "adult",
                "apparent_age": 40,
                "action": spoken,
            }
        ],
    )

    for review in (missing, other):
        result = _enforce_locked_verdicts(review, state, spec, prompt)
        assert result.redraw
        assert result.consistent is False


def test_a_named_teen_stage_is_not_an_earlier_scenes_age(tmp_path):
    """An earlier scene's age does not replace the stage this panel names."""
    source = "When I was 11 years old, I stood on the stair. The next year she waits by the kiln."
    state = _kiln_state(tmp_path, source)
    spec = PagePanelSpec(
        panel_id="kiln",
        timeline="past",
        characters=["Iona@teen"],
        action="Iona waits by the kiln.",
        source_beat="she waits by the kiln.",
    )
    state.pages = _page(spec)

    facts, _prompt = _same_decision(state, spec, {"Iona": _person("Iona", stage="child", age=11)})

    assert facts[5]["Iona"][0] == "teen"
    assert facts[5]["Iona"][1] != 11


def test_an_age_this_moment_states_sets_child_or_teen(tmp_path):
    child = "Iona is 13 years old beside the kiln."
    teen = "The next year Iona is 14 years old beside the kiln."
    state = _kiln_state(tmp_path, child + " " + teen)
    younger = PagePanelSpec(
        panel_id="thirteen",
        timeline="past",
        characters=["Iona"],
        action="Iona stands beside the kiln.",
        source_beat=child,
    )
    older = PagePanelSpec(
        panel_id="fourteen",
        timeline="past",
        characters=["Iona"],
        action="Iona stands beside the kiln.",
        source_beat=teen,
    )
    state.pages = _page(younger, older)

    young_facts, _young_prompt = _same_decision(
        state, younger, {"Iona": _person("Iona", stage="teen", age=14)}
    )
    older_facts, _older_prompt = _same_decision(
        state, older, {"Iona": _person("Iona", stage="child", age=13)}
    )

    assert young_facts[5]["Iona"][0] == "child"
    assert young_facts[5]["Iona"][1] == 13
    assert older_facts[5]["Iona"][0] == "teen"
    assert older_facts[5]["Iona"][1] == 14


def test_shared_words_do_not_take_another_sentences_face(tmp_path):
    """An empty beat is not filled by words the action shares with a sentence."""
    room = "Iona has a lined face in the map room."
    later = "The next year she waits by the kiln door."
    state = _kiln_state(tmp_path, room + " " + later)
    state.bible["Iona"].stage_faces["adult"] = "a lined face"
    state.bible["Iona"].stage_evidence = {"face": {"adult": "a lined face"}}
    spec = PagePanelSpec(
        panel_id="kiln",
        timeline="past",
        characters=["Iona"],
        action="Iona has lined shelves in the map room.",
        source_beat="",
    )
    state.pages = _page(spec)

    facts, _prompt = _same_decision(state, spec, {"Iona": _person("Iona", face="a lined face")})

    assert "lined" not in (facts[5]["Iona"][2] or "").lower()
    assert facts[2] == ""


def test_a_caption_that_is_the_source_sentence_keeps_that_face(tmp_path):
    room = "Iona has a lined face in the map room."
    state = _kiln_state(tmp_path, room)
    state.bible["Iona"].stage_faces["adult"] = "a lined face"
    state.bible["Iona"].stage_evidence = {"face": {"adult": "a lined face"}}
    spec = PagePanelSpec(
        panel_id="room",
        timeline="past",
        characters=["Iona"],
        action="Iona stands in the map room.",
        source_beat="",
        caption=room,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona", face="")})

    assert "lined" in (facts[5]["Iona"][2] or "").lower()
    assert "lined" in prompt.lower()
    assert facts[2] == room


def test_a_place_a_held_object_and_a_placeholder_are_not_looks(tmp_path):
    source = "Iona wears a tarred coat on the stair."
    state = _kiln_state(tmp_path, source)
    state.bible["Iona"].stage_outfits = {"adult": "a tarred coat"}
    state.bible["Iona"].stage_evidence = {"outfit": {"adult": "wears a tarred coat"}}
    spec = PagePanelSpec(
        panel_id="stair",
        timeline="present",
        characters=["Iona"],
        action="Iona stands on the stair.",
        source_beat=source,
    )
    state.pages = _page(spec)
    poisoned = {
        "Iona": _person(
            "Iona",
            face="holding a lamp, the chair beside the kiln door",
            hair="—",
            outfit="running the length of the corridor",
        )
    }

    facts, prompt = _same_decision(state, spec, poisoned)
    _stage, _age, face, hair, outfit = facts[5]["Iona"]

    assert "chair" not in (face or "").lower()
    assert "door" not in (face or "").lower()
    assert not hair
    assert "corridor" not in (outfit or "").lower()
    assert "running" not in (outfit or "").lower()
    assert "tarred" in (outfit or "").lower()
    assert "coat" in (outfit or "").lower()
    assert "corridor" not in prompt.lower()


def test_a_look_stated_only_across_a_scene_jump_is_not_this_moment(tmp_path):
    room = "Iona has a lined face in the map room."
    later = "The next year she waits by the kiln door."
    state = _kiln_state(tmp_path, room + " " + later)
    state.bible["Iona"].stage_faces["adult"] = "a lined face"
    state.bible["Iona"].stage_evidence = {"face": {"adult": "a lined face"}}
    spec = PagePanelSpec(
        panel_id="kiln",
        timeline="past",
        characters=["Iona"],
        action="Iona waits by the kiln door.",
        source_beat=later,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona", face="a lined face")})

    assert "lined" not in (facts[5]["Iona"][2] or "").lower()
    assert "lined" not in prompt.lower()


def test_a_listed_person_stays_when_the_action_names_no_one(tmp_path):
    beat = "她把灯放在窑边。"
    state = _kiln_state(tmp_path, beat)
    spec = PagePanelSpec(
        panel_id="hands",
        timeline="past",
        characters=["Iona"],
        action="Close on the hands on the lamp.",
        source_beat=beat,
        caption=beat,
    )
    state.pages = _page(spec)

    facts, prompt = _same_decision(state, spec, {"Iona": _person("Iona")})

    assert "Iona" in facts[5]
    assert "Iona" in prompt


def test_an_acceptance_note_does_not_confirm_a_missing_observation(tmp_path):
    state = _leda_state(tmp_path)
    spec = _leda_panel()
    state.pages = _page(spec)
    prompt = panel_prompt(state, spec)
    missing = PanelReview(consistent=True, redraw=False, note="no redraw is needed")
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

    missing_result = _enforce_locked_verdicts(missing, state, spec, prompt)
    contradicting_result = _enforce_locked_verdicts(contradicting, state, spec, prompt)

    assert missing_result.redraw
    assert contradicting_result.redraw
    assert "no redraw" not in missing_result.note.lower()
    assert "matches" not in contradicting_result.note.lower()
