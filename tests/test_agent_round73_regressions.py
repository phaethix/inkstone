from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1900-1910",
        source_text="这个温柔的可怜的孩子此刻就躺在那儿。那天，我跟一个女同学去散了一会儿步。",
    )
    state.bible = {
        "the letter-writer": BibleCharacter(
            name="the letter-writer",
            role="the widow's grown daughter who lived opposite R as a girl",
            gender="female",
            narrative_function="letter_writer",
            aliases=["narrator", "陌生女人", "the girl"],
            stage_outfits={
                "teen@past": "simple mourning clothes worn with her widowed mother; "
                "modest dark girl's dress",
                "adult@present": "mourning clothes, dark simple dress, high collar",
            },
        ),
        "the dead boy": BibleCharacter(
            name="the dead boy",
            role="the letter-writer's only child",
            gender="male",
            narrative_function="letter_writer",
            aliases=["the letter-writer's only child", "the boy who died"],
        ),
        "R": BibleCharacter(
            name="R",
            role="famous novelist",
            gender="male",
            narrative_function="letter_reader",
            aliases=["novelist", "writer", "the writer"],
            outfit_lock="tailored brown tweed wool jacket over a collared shirt",
        ),
        "the letter-writer's classmate": BibleCharacter(
            name="the letter-writer's classmate",
            role="classmate",
            gender="female",
        ),
        "the mother": BibleCharacter(
            name="the mother",
            role="the widow, mother of the letter-writer",
            gender="female",
            narrative_function="parent",
        ),
    }
    return state


def _panel(
    state: AgentState,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    *,
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    timeline: str = "past",
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        source_beat=source,
        timeline=timeline,
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=action,
        setting=setting,
        source_beat=source,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_widow_daughter_role_is_not_a_parent_role(tmp_path):
    state = _state(tmp_path)
    assert not tools._parent_role_name(state, "the letter-writer")
    assert tools._parent_role_name(state, "the mother")


def test_teen_flashback_letter_writer_stays_teen(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p02-04",
        "From behind the letter-writer, R is seen in three-quarter profile on the next step, "
        "his cap held at chest level; the girl's silhouette is a dark mass on the left, "
        "her small hand visible on the baluster; her eyes are wide, fixed on him.",
        ["the letter-writer@teen", "R@adult"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            ),
            "R": PanelPerson(timeline="past", label="R", gender="male", stage="adult"),
        },
        setting="the staircase",
        shot="close, over_shoulder",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert spec.shot_decision.people["the letter-writer"].stage == "teen"
    assert "the letter-writer@adult" not in spec.characters
    assert "stage: adult; face: kept" not in prompt


def test_dead_boy_lying_in_bed_stays_in_cast_as_child(tmp_path):
    state = _state(tmp_path)
    action = (
        "A narrow child's bed occupies the lower third of the frame, the white-shirted boy "
        "lying still with hands folded on his chest, four tall candles burning at the bed's "
        "four corners; white curtains dim the back wall."
    )
    spec = _panel(
        state,
        "p02-01",
        action,
        ["the letter-writer@adult"],
        {
            "the letter-writer": PanelPerson(
                timeline="liminal", label="the letter-writer", gender="female", stage="adult"
            )
        },
        setting="the dead boy's bedroom",
        source="他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。",
        shot="wide",
        timeline="liminal",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    people = spec.shot_decision.people
    assert "the dead boy" in people
    assert "the letter-writer" in people
    assert people["the dead boy"].stage == "child"
    assert people["the letter-writer"].stage == "adult"
    assert "stage: child" in prompt


def test_flashback_closeup_of_letter_writer_has_no_letter_prop(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p1-4",
        "The letter-writer's face flushes red, eyes brimming with tears, jaw tight as she "
        "shouts back at the classmate who stands in the foreground with a mischievous, "
        "teasing grin; the classmate's hand gestures mockingly near her chin.",
        ["the letter-writer@teen", "the letter-writer's classmate@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            ),
            "the letter-writer's classmate": PanelPerson(
                timeline="past",
                label="the letter-writer's classmate",
                gender="female",
                stage="teen",
            ),
        },
        setting="the narrow front-gate of the house",
        shot="close",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "reader's surprised" not in prompt
    assert "opened letter" not in prompt
    assert "beside the letter" not in prompt
    assert "blank unruled cream paper" not in prompt
    assert "completely blank" not in prompt
    assert "letter-writer" in (spec.action or "").casefold()
    assert not tools._letter_eyes_closeup(spec, spec.shot_decision.action)


def test_writer_alias_inside_letter_writer_does_not_stage_r(tmp_path):
    state = _state(tmp_path)
    assert not tools._label_in_action("writer", "the letter-writer girl stands at the gate")
    assert tools._label_in_action("writer", "the writer stands at the gate")
    spec = _panel(
        state,
        "p1-1",
        "In a narrow courtyard gate, a small open-top automobile pulls in from the right; "
        "the thin fifteen-year-old letter-writer girl stands near the threshold chatting "
        "with a dark-haired classmate; she looks up as the car arrives.",
        ["the letter-writer@teen", "the letter-writer's classmate@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            ),
            "the letter-writer's classmate": PanelPerson(
                timeline="past",
                label="the letter-writer's classmate",
                gender="female",
                stage="teen",
            ),
            "R": PanelPerson(timeline="past", label="R", gender="male", stage="adult"),
        },
        setting="the narrow front-gate of the house",
        shot="wide, low_angle",
    )
    tools._grounded_prompt(state, spec, state.style_guide)
    assert "R" not in spec.shot_decision.people
    assert set(spec.shot_decision.people) == {
        "the letter-writer",
        "the letter-writer's classmate",
    }


def test_solo_corridor_outside_r_apartment_drops_r_and_forbids_extras(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2-1",
        "In a dark, frozen corridor outside R's apartment, the letter-writer girl in her "
        "thin school uniform stands on bare stone floor, one trembling arm raised to the "
        "bell; the corridor is bare and cold.",
        ["the letter-writer@teen"],
        {
            "the letter-writer": PanelPerson(
                timeline="past", label="the letter-writer", gender="female", stage="teen"
            ),
            "R": PanelPerson(timeline="past", label="R", gender="male", stage="adult"),
        },
        setting="R's apartment — the cold corridor, last night",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "R" not in spec.shot_decision.people
    assert "neighbor" not in prompt
    assert "she is alone in the corridor" in prompt
