from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1885-1905",
        source_text="这个温柔的可怜的孩子此刻就躺在那儿。我不理她，一口气跑上楼去了。",
    )
    state.bible = {
        "陌生女人": BibleCharacter(
            name="陌生女人",
            role="narrator of the letter; a widow-era childhood observer",
            gender="female",
            narrative_function="letter_writer",
            stage_outfits={"adult@present": "simple modest home clothing"},
        ),
        "她的儿子": BibleCharacter(
            name="她的儿子",
            role="the deceased child",
            gender="male",
            narrative_function="child",
        ),
        "她母亲": BibleCharacter(
            name="她母亲",
            role="the woman's mother",
            gender="female",
            narrative_function="parent",
        ),
        "著名小说家": BibleCharacter(
            name="著名小说家",
            role="novelist",
            gender="male",
            stage_outfits={"adult@past": "tailored brown tweed wool jacket over a collared shirt"},
        ),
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


def test_bereaved_mother_beside_dead_boy_is_adult(tmp_path):
    state = _state(tmp_path)
    action = (
        "陌生女人 stands motionless beside a narrow child's bed. Four tall candles burn "
        "at the bed's corners. A small pale boy lies still on the bed, eyes closed, "
        "hands folded over a white shirt."
    )
    spec = _panel(
        state,
        "p1-b",
        action,
        ["陌生女人@child", "她的儿子@child"],
        {
            "她的儿子": PanelPerson(
                timeline="past", label="她的儿子", gender="male", stage="child"
            ),
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="child",
                outfit="schoolgirl age; specific outfit not stated",
            ),
        },
        source="他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    people = spec.shot_decision.people
    assert people["陌生女人"].stage == "adult"
    assert people["她的儿子"].stage == "child"
    assert "stage: child; face: thin" not in prompt
    assert "陌生女人@child" not in spec.characters


def test_parent_role_is_never_child(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p-mother",
        "她母亲 stands in the doorway watching the girl.",
        ["她母亲@child"],
        {"她母亲": PanelPerson(timeline="past", label="她母亲", gender="female", stage="child")},
    )
    tools._grounded_prompt(state, spec, state.style_guide)
    assert spec.shot_decision.people["她母亲"].stage == "adult"


def test_written_letter_closeup_has_no_blank_paper_contradiction(tmp_path):
    state = _state(tmp_path)
    action = (
        "A close crop of a dense letter page fills the frame; the page is covered with "
        "tightly packed, illegible strokes plain blank unruled cream paper with an empty "
        "clean surface, zero handwriting, zero ink lines, zero printed letters"
    )
    spec = _panel(
        state,
        "p2-a",
        action,
        ["陌生女人@adult"],
        {
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="adult"
            )
        },
        setting="letter page",
        source="我只有你，你从来也没有认识过我，而我却始终爱着你。",
        shot="close",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "blank unruled cream paper" not in prompt
    assert "completely blank" not in prompt
    assert "zero ink lines" not in prompt
    assert "ink strokes" in prompt or "ink lines" in prompt


def test_blank_sheet_with_border_shadow_is_detected(tmp_path):
    image = Image.new("RGB", (1024, 1024), (214, 206, 190))
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 40, 960, 990), fill=(238, 234, 222), outline=(150, 144, 130), width=4)
    path = tmp_path / "sheet.png"
    image.save(path)
    assert tools.image_is_nearly_uniform(path)

    drawn = Image.new("RGB", (1024, 1024), (238, 234, 222))
    pen = ImageDraw.Draw(drawn)
    for y in range(120, 900, 40):
        pen.line((140, y, 880, y + 10), fill=(40, 40, 40), width=4)
    drawn_path = tmp_path / "written.png"
    drawn.save(drawn_path)
    assert not tools.image_is_nearly_uniform(drawn_path)


def test_furniture_never_becomes_outfit(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2-b",
        "著名小说家 lowers the letter halfway from his face, still gripping it.",
        ["著名小说家@adult"],
        {
            "著名小说家": PanelPerson(
                timeline="past",
                label="著名小说家",
                gender="male",
                stage="adult",
                outfit="靠背椅",
            )
        },
        setting="room, armchair; 然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide)
    assert spec.shot_decision.people["著名小说家"].outfit != "靠背椅"
    assert "靠背椅" not in prompt
    assert "tweed" in prompt
    assert tools._FURNITURE_OUTFIT_RE.search("armchair")
    assert not tools._FURNITURE_OUTFIT_RE.search("brown wool jacket")


def test_planned_cast_reconciles_binding_mismatch(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p1-04",
        "The girl turns and bolts up the stairs, "
        "book bag swinging, the classmate laughing behind her.",
        ["陌生女人@teen", "女同学@teen"],
        {},
        source="我不理她，一口气跑上楼去了。",
    )
    shot = spec.shot_decision
    shot.complete = False
    shot.source_ids = [32]
    shot.action = (
        "The girl turns and bolts upward along the tall narrow corridor stairs, book bag "
        "swinging; the young man is visible behind her, laughing."
    )
    shot.disagreement = (
        "Action subjects: ['女同学', '著名小说家']; staged subjects: ['陌生女人', '女同学']; "
        "binding only: ['著名小说家']; staging only: ['陌生女人']"
    )
    grounding.repair_incomplete_bound_shot(state, spec)
    assert shot.complete
    assert set(shot.people) == {"陌生女人", "女同学"}
    assert "young man" not in (shot.action or "")


def test_teen_girl_on_floor_gets_modest_clothing_rule(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2-04",
        "The girl lies flat on the cold corridor floor, no blanket, her thin cardigan, "
        "legs cramping and curled, arms trembling.",
        ["陌生女人@teen"],
        {
            "陌生女人": PanelPerson(
                timeline="past",
                label="陌生女人",
                gender="female",
                stage="teen",
                outfit="early-1900s school cardigan",
            )
        },
        shot="low_angle",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "modest period clothing" in prompt
    assert "school skirt" in prompt
    assert "no bare legs, no underwear" in prompt
