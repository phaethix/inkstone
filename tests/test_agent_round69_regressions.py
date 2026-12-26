from __future__ import annotations

from pathlib import Path

from core.agent import grounding, tools
from core.agent.panel_scene import camera_view, drawing_references
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c.1900-1910",
        source_text=(
            "我和你住在同一层楼，正好门对着门。那天，我跟一个女同学去散了一会儿步，"
            "我们俩站在大门口闲聊。"
        ),
    )
    state.bible = {
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="letter writer",
            gender="female",
            narrative_function="letter_writer",
            aliases=["narrator", "narrator girl", "女孩"],
            stage_faces={"child@past": "瘦小"},
        ),
        "母亲": BibleCharacter(
            name="母亲",
            role="陌生女人的母亲",
            gender="female",
            narrative_function="parent",
        ),
        "老约翰": BibleCharacter(
            name="老约翰",
            role="the novelist butler",
            gender="male",
            narrative_function="servant",
            hair_lock="头发灰白",
        ),
        "著名小说家": BibleCharacter(name="著名小说家", role="novelist", gender="male"),
        "女同学": BibleCharacter(name="女同学", role="classmate", gender="female"),
        "儿子": BibleCharacter(name="儿子", role="the dead son", gender="male"),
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


def _translated_prompt(state: AgentState, spec: PagePanelSpec) -> str:
    """Mirror the draw path: names become person tags before prompt assembly."""
    tools.ensure_shot(state, spec)
    shot = spec.shot_decision
    assert shot is not None
    _tags, neutral = drawing_references(state, camera_view(shot))
    drawn = spec.model_copy(deep=True)
    assert drawn.shot_decision is not None
    drawn.shot_decision.action = neutral(shot.action or "")
    drawn.action = drawn.shot_decision.action
    setting = neutral(shot.setting or "")
    drawn.shot_decision.setting = setting
    drawn.setting_ref = setting
    drawn.shot_decision.inputs = grounding.fingerprint(state, drawn, drawn.shot_decision)
    return tools.panel_prompt(state, drawn)


def _person(name: str, gender: str, stage: str) -> PanelPerson:
    return PanelPerson(timeline="past", label=name, gender=gender, stage=stage)


def test_translated_mother_tag_keeps_mother_in_prompt(tmp_path):
    state = _state(tmp_path)
    action = (
        "In a wide suburban stairwell, the teen 陌生女人 stands at the open doorway "
        "with her adult 母亲; below them 老约翰 carries a stack of books up the stairs."
    )
    spec = _panel(
        state,
        "p2_pan2",
        action,
        ["陌生女人@teen", "母亲@adult", "老约翰@adult"],
        {
            "陌生女人": _person("陌生女人", "female", "teen"),
            "母亲": _person("母亲", "female", "adult"),
            "老约翰": _person("老约翰", "male", "adult"),
        },
        setting="suburban building stairwell",
        source="我和你住在同一层楼，正好门对着门。",
        shot="wide",
    )
    prompt = _translated_prompt(state, spec)
    assert "gender: female; timeline: past; stage: adult" in prompt
    assert prompt.count("identity: person") >= 3


def test_translated_classmate_tag_keeps_classmate_in_prompt(tmp_path):
    state = _state(tmp_path)
    action = (
        "A small automobile pulls up to the entrance of an apartment building; "
        "陌生女人 and 女同学 stand by the doorway chatting."
    )
    spec = _panel(
        state,
        "p01a",
        action,
        ["陌生女人@teen", "女同学@child"],
        {
            "陌生女人": _person("陌生女人", "female", "teen"),
            "女同学": _person("女同学", "female", "child"),
        },
        setting="street entrance of an apartment building",
        source="那天，我跟一个女同学去散了一会儿步，我们俩站在大门口闲聊。",
        shot="wide",
    )
    prompt = _translated_prompt(state, spec)
    assert "person B" in prompt
    assert "stage: child" in prompt


def test_over_shoulder_foreground_girl_stays_in_prompt(tmp_path):
    state = _state(tmp_path)
    action = (
        "From the teen 's shoulder, the adult 著名小说家 stands in the doorway "
        "wearing bright sportswear; his expression is open and animated."
    )
    spec = _panel(
        state,
        "p2_pan4",
        action,
        ["著名小说家@adult", "陌生女人@teen"],
        {
            "著名小说家": _person("著名小说家", "male", "adult"),
            "陌生女人": _person("陌生女人", "female", "teen"),
        },
        setting="apartment doorway",
        shot="close, over_shoulder",
    )
    prompt = _translated_prompt(state, spec)
    assert "identity: person B" in prompt
    assert "no second face" not in prompt


def test_off_frame_smile_is_not_a_required_visible_person(tmp_path):
    state = _state(tmp_path)
    action = (
        "Close-up on 陌生女人's face as the writer's warm gaze sweeps over her; "
        "her cheeks flush bright red and her eyes well up, while his smile and "
        "soft voice reach her from just out of frame."
    )
    spec = _panel(
        state,
        "p01d",
        action,
        ["陌生女人@child", "著名小说家@adult"],
        {
            "陌生女人": _person("陌生女人", "female", "child"),
            "著名小说家": _person("著名小说家", "male", "adult"),
        },
        setting="warm street-lit entrance hall",
        shot="close-up",
    )
    tools.ensure_shot(state, spec)
    assert "著名小说家" not in spec.shot_decision.people
    assert "陌生女人" in spec.shot_decision.people
    prompt = tools.panel_prompt(state, spec)
    assert "entrance hall" in prompt.casefold()
    assert "not a closed interior corridor" in prompt.casefold()
