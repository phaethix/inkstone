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
        era="Vienna c.1900-1910",
        source_text=(
            "有一天下午，我放学回家，看见搬运车停在楼前。我和你住在同一层楼，正好门对着门。"
        ),
    )
    state.bible = {
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="letter writer",
            gender="female",
            narrative_function="letter_writer",
            aliases=["narrator", "narrator girl", "女孩"],
        ),
        "老约翰": BibleCharacter(
            name="老约翰",
            role="the novelist butler",
            gender="male",
            narrative_function="servant",
            hair_lock="头发灰白",
        ),
        "会计员的寡妇": BibleCharacter(
            name="会计员的寡妇",
            role="the girl mother",
            gender="female",
            narrative_function="parent",
        ),
        "小说家": BibleCharacter(name="小说家", role="novelist", gender="male"),
        "女同学": BibleCharacter(name="女同学", role="classmate", gender="female"),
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
) -> PagePanelSpec:
    spec = PagePanelSpec(
        panel_id=panel_id,
        shot=shot,
        action=action,
        characters=characters,
        setting_ref=setting,
        source_beat=source,
        timeline="past",
    )
    spec.shot_decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline="past",
        action=action,
        setting=setting,
        source_beat=source,
        people=people,
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    return spec


def test_elderly_servant_is_not_left_as_teen(tmp_path):
    state = _state(tmp_path)
    action = (
        "Outside on the street, a moving cart is parked at the tenement entrance; "
        "Old John carefully carries a tall stack of books and exotic objects up the steps, "
        "while the thirteen-year-old girl watches from the doorway, hands clasped, not touching."
    )
    spec = _panel(
        state,
        "ch01_p02_c",
        action,
        ["陌生女人@teen", "老约翰"],
        {
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen", age=13
            ),
            "老约翰": PanelPerson(
                timeline="past",
                label="老约翰",
                gender="male",
                stage="teen",
                age=13,
                hair="头发灰白",
            ),
        },
        setting="street outside a tenement",
        source="有一天下午，我放学回家，看见搬运车停在楼前。",
        shot="wide",
    )
    tools.ensure_shot(state, spec)
    assert "陌生女人" in spec.shot_decision.people
    assert spec.shot_decision.people["老约翰"].stage == "elder"
    assert spec.shot_decision.people["老约翰"].age != 13
    assert "老约翰@teen" not in spec.characters


def test_staged_mother_stays_in_hallway_cast(tmp_path):
    state = _state(tmp_path)
    action = (
        "Across a narrow hallway, a thin girl in a simple dress stands beside her mother, "
        "who is dressed in mourning black; their door faces the door directly, "
        "the corridor dim and quiet."
    )
    spec = _panel(
        state,
        "ch01_p02_a",
        action,
        ["会计员的寡妇", "陌生女人@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen", age=13
            ),
            "会计员的寡妇": PanelPerson(
                timeline="past", label="会计员的寡妇", gender="female", stage="adult"
            ),
        },
        setting="narrow hallway",
        source="我和你住在同一层楼，正好门对着门。",
        shot="wide",
    )
    spec.shot_decision.person_evidence = {
        "陌生女人": {"seen": "我和你住在同一层楼，正好门对着门。"},
        "会计员的寡妇": {"seen": "我和你住在同一层楼，正好门对着门。"},
    }
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    tools.ensure_shot(state, spec)
    assert "会计员的寡妇" in spec.shot_decision.people
    assert "陌生女人" in spec.shot_decision.people
    prompt = tools.panel_prompt(state, spec)
    assert "no second face or other person visible anywhere in the frame" not in prompt


def test_arrival_redraw_keeps_foreground_girl_and_drops_unstaged_classmate(tmp_path):
    state = _state(tmp_path)
    action = (
        "A medium over-the-shoulder shot of the young novelist arriving at the apartment building; "
        "he is in the middle of stepping down from the small car and moving toward the entrance, "
        "one leg forward, his coat open, reaching for the door handle. In the far foreground, "
        "the girl in school uniform (the narrator) stands near the entrance, half-hidden behind "
        "a lamppost, with her back partly to the camera."
    )
    spec = _panel(
        state,
        "ch2_p1_b",
        action,
        ["陌生女人@teen", "小说家@adult", "女同学@teen"],
        {
            "小说家": PanelPerson(timeline="past", label="小说家", gender="male", stage="adult"),
            "女同学": PanelPerson(timeline="past", label="女同学", gender="female", stage="teen"),
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen", age=13
            ),
        },
        setting="street in front of apartment building",
        shot="medium, over_shoulder",
    )
    tools.ensure_shot(state, spec)
    assert "女同学" not in spec.shot_decision.people
    assert "陌生女人" in spec.shot_decision.people
    from core.agent.state import PanelArt

    state.panels.append(
        PanelArt(
            panel_id="ch2_p1_b",
            page_id="p1",
            redraw_requested=True,
            consistent=False,
            redraws=1,
            review_checks={
                "action_consistent": False,
                "action_or_framing_mismatch": True,
            },
        )
    )
    prompt = tools.panel_prompt(state, spec)
    assert "lamppost" in prompt.casefold()
    correction = prompt[prompt.find("Correction:") :]
    assert "lamppost" in correction.casefold()


def test_back_turned_entrance_redraw_keeps_pose_and_outdoor_entrance(tmp_path):
    state = _state(tmp_path)
    action = (
        "The schoolmate stands with one hand on her hip, a mocking, curious smile, "
        "looking at the girl; the girl, still flushed, turns her back and takes a sharp "
        "step away, book clutched to her chest."
    )
    spec = _panel(
        state,
        "ch2_p1_d",
        action,
        ["陌生女人@teen", "女同学@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen", age=13
            ),
            "女同学": PanelPerson(timeline="past", label="女同学", gender="female", stage="teen"),
        },
        setting="apartment building entrance",
        shot="medium",
    )
    tools.ensure_shot(state, spec)
    from core.agent.state import PanelArt

    state.panels.append(
        PanelArt(
            panel_id="ch2_p1_d",
            page_id="p1",
            redraw_requested=True,
            consistent=False,
            redraws=1,
            review_checks={
                "action_consistent": False,
                "action_or_framing_mismatch": True,
            },
        )
    )
    prompt = tools.panel_prompt(state, spec)
    assert "indoor scene" not in prompt
    assert "back turned" in prompt.casefold()
    assert "entrance" in prompt.casefold()
