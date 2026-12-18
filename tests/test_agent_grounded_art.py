"""The same frozen decision drives unlettered art and pixel review."""

import asyncio

import pytest

from core.agent import grounding, tools
from core.agent.panel_review import PixelInspection, VisiblePerson, inventory_issues
from core.agent.state import AgentState, AliasCandidate, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def ground(tmp_path, source, action, *, people=(), **moment):
    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    binding={"subjects": [{"name": p["name"]} for p in people]},
                    **moment,
                )
            elif name == "stage_shots":
                row = {"people": list(people)}
            else:
                assert name == "describe_shots"
                row = {"facts": []}
            return {"shots": [{"panel_id": "drift", **row}]}

    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panel = PagePanelSpec(panel_id="drift", action=action, shot="overhead view")
    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    return state, panel


@pytest.mark.parametrize(
    "action",
    [
        'Handwriting on a curled letter, opening line: "Orbit 816, abort!"',
        "Handwriting on a curled letter, words clearly legible: Orbit 816",
        "Handwriting on a curled letter, display the digits 816",
        "Handwriting on a curled letter, labeled: Orbit 816",
        "Handwriting on a curled letter, a sign reading Orbit 816",
        "Handwriting on a curled letter, the dial displays 816",
        "Handwriting on a curled letter, the characters 816",
        "Handwriting on a curled letter, the ink runs downhill.",
    ],
)
def test_unlettered_action_is_frozen_before_drawing(tmp_path, action):
    source = "A curled letter bears the handwritten warning “Orbit 816, abort!”"
    state, panel = ground(tmp_path, source, action, visual_action=None)
    shot = panel.shot_decision
    assert shot.complete and shot.source_beat == source and panel.action == action
    prompt = tools.panel_prompt(state, panel)
    for text in (shot.action, prompt):
        assert "Orbit" not in text and "816" not in text and "legible" not in text
        assert "curled letter" in text
    assert "indecipherable marks" in prompt and "no readable text" in prompt
    assert tools.panel_prompt(state, panel, "Insert a caption") == prompt


@pytest.mark.parametrize(
    "action",
    ["Pico reads a manual beside 3 easels.", "The frame shows 3 kites above Pico."],
)
def test_filter_preserves_physical_reading_and_counts(tmp_path, action):
    state, panel = ground(tmp_path, action, action, people=[subject("Pico")])
    assert panel.shot_decision.action == action
    assert action.replace("Pico", "person A") in tools.panel_prompt(state, panel)


def test_blank_overrides_marks_even_for_dirty_locator_and_saved_action(tmp_path):
    state, panel = ground(
        tmp_path,
        "The permit was blank.",
        "Blank permit",
        visual_action="Blank permit, add 「ION」",
        setting="Console marked “Q36”",
        blank_paper=True,
    )
    shot = panel.shot_decision
    assert "ION" not in shot.action and "Q36" not in shot.setting
    # Checkpoints from before the compiler fix can still have valid fingerprints.
    shot.action = "Blank permit, inscription: 'ION'"
    shot.inputs = grounding.fingerprint(state, panel, shot)
    prompt = tools.panel_prompt(state, panel)
    assert "ION" not in prompt and "completely unmarked" in prompt
    assert "indecipherable marks" not in prompt


def test_blank_in_corrected_action_takes_precedence_over_writing(tmp_path):
    state, panel = ground(
        tmp_path,
        "The blueprint paper is blank.",
        "A blueprint fills the frame.",
        visual_action="Blank blueprint paper fills the frame.",
    )
    prompt = tools.panel_prompt(state, panel)
    assert "completely unmarked" in prompt and "indecipherable marks" not in prompt


def test_speech_alone_is_not_a_writing_surface(tmp_path):
    source = "“The sign is gone!”"
    _, panel = ground(tmp_path, source, source)
    assert not panel.shot_decision.complete


def test_corrected_dialogue_preserves_the_pose_and_source(tmp_path):
    source = "Pico dives behind the turbine and calls “Vent the shaft!”"
    state, panel = ground(
        tmp_path,
        source,
        'Dialogue: "Vent the shaft!"',
        visual_action='Pico dives behind the turbine, saying "Vent the shaft!"',
        people=[subject("Pico")],
    )
    assert panel.shot_decision.action == "Pico dives behind the turbine"
    assert "Vent the shaft" not in tools.panel_prompt(state, panel)
    assert panel.shot_decision.source_beat == source


def subject(name, *spans):
    return dict(
        name=name,
        seen=1,
        life=[dict(at=1, timeline="present", period="depicted", age=None)],
        blocking=[dict(at=1, span=span) for span in spans],
    )


@pytest.mark.parametrize("plan", ["A torn sail fills the bay.", "Zali stands and waves."])
def test_staging_repairs_null_locator_from_each_owners_moment(tmp_path, plan):
    source = "Zali hangs unconscious in the rigging, knees bent; Tov crouches below."
    state, panel = ground(
        tmp_path,
        source,
        plan,
        visual_action=None,
        setting="mooring bay",
        people=[
            subject("Zali", "hangs unconscious in the rigging", "knees bent"),
            subject("Tov", "crouches below"),
        ],
    )
    shot = panel.shot_decision
    assert shot.complete and grounding.current(state, panel)
    for text in (shot.action, tools.panel_prompt(state, panel)):
        assert "hangs unconscious" in text and "knees bent" in text
        assert "crouches below" in text and plan not in text
        assert "overhead view" in text
    assert "mooring bay" in tools.panel_prompt(state, panel)
    assert not any((p.face or p.hair or p.outfit) for p in shot.people.values())


@pytest.mark.parametrize("at, span", [(1, "dances"), (2, "runs"), (1, "spin")])
def test_bad_blocking_cannot_replace_the_moment(tmp_path, at, span):
    person = subject("Zali", span)
    person["blocking"][0]["at"] = at
    _, panel = ground(
        tmp_path,
        "Zali kneels and calls “spin” to the acrobats. Later Zali runs.",
        "Zali dances.",
        context=[2],
        people=[person],
    )
    assert not panel.shot_decision.complete


@pytest.mark.parametrize("field, value", [("timeline", "past"), ("period", "other")])
def test_blocking_respects_owner_time_even_inside_a_selected_sentence(tmp_path, field, value):
    person = subject("Zali", "kneeling")
    person["life"][0][field] = value
    _, panel = ground(
        tmp_path, "Zali recalls kneeling by the vent.", "Zali kneels.", people=[person]
    )
    assert not panel.shot_decision.complete


def check(shot, *names, stage="adult", state=None):
    inspection = PixelInspection(
        cast_supported=True,
        people_match=True,
        action_matches=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    people = [VisiblePerson(name=name, apparent_stage=stage) for name in names]
    return inventory_issues(shot, people, "Plotting the current", inspection, state=state)


def test_inventory_short_name_still_checks_the_correct_person():
    person = PanelPerson(timeline="present", stage="adult")
    shot = ShotDecision(people={"Mira (cartographer)": person})
    assert not check(shot, "Mira")
    assert any("stage" in issue for issue in check(shot, "Mira", stage="teen"))
    for names in ((), ("Mirabel",), ("Mira", "Jex"), ("Mira", "Mira (cartographer)")):
        assert check(shot, *names)
    shot.people["Mira (scout)"] = person
    assert check(shot, "Mira", "Mira (scout)")
    assert check(shot, "Mira (scout)", "Mira (scout)")
    assert not check(shot, "Mira (scout)", "Mira (cartographer)")


def test_inventory_accepts_only_established_unambiguous_aliases(tmp_path):
    key = "Mira (cartographer)"
    state = AgentState(
        out_dir=str(tmp_path), bible={key: BibleCharacter(name=key, aliases=["Kite"])}
    )
    shot = ShotDecision(people={key: PanelPerson(timeline="present", stage="adult")})
    assert not check(shot, "Kite", state=state)
    state.bible["Jex"] = BibleCharacter(name="Jex", aliases=["Kite"])
    assert check(shot, "Kite", state=state)
    state.bible["Mira (scout)"] = BibleCharacter(name="Mira (scout)")
    assert check(shot, "Mira", state=state)


def test_short_directory_key_is_not_itself_a_different_person(tmp_path):
    key = "Mira (cartographer)"
    state = AgentState(
        out_dir=str(tmp_path), bible={"Mira": BibleCharacter(name="Mira", aliases=["Kite"])}
    )
    shot = ShotDecision(people={key: PanelPerson(timeline="present", stage="adult")})
    assert not check(shot, "Mira", state=state)
    assert not check(shot, "Kite", state=state)
    state.alias_candidates = [AliasCandidate(alias="Mira", canonical=key, decision="keep")]
    assert check(shot, "Mira", state=state)
    assert check(shot, "Kite", state=state)
