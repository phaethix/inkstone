from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(
        source_path=str(tmp_path / "novel.txt"),
        out_dir=str(tmp_path / "out"),
        style_guide="clean ink line art",
        era="Vienna c. 1885-1905",
        source_text=(
            "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上，"
            "他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。"
        ),
    )
    state.bible = {
        "陌生的女人": BibleCharacter(
            name="陌生的女人",
            role=("the author of the letter; writing from extreme grief after her son's death"),
            gender="female",
            narrative_function="letter_writer",
            aliases=["陌生女人", "narrator"],
            stage_outfits={"adult@past": "Plain, inexpensive wool house dress, no ornament"},
        ),
        "她的儿子": BibleCharacter(
            name="她的儿子",
            role="the narrator's deceased son",
            gender="male",
            narrative_function="child",
        ),
        "作家": BibleCharacter(name="作家", role="novelist", gender="male"),
        "约翰": BibleCharacter(
            name="约翰", role="servant", gender="male", narrative_function="servant"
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


def test_bed_child_name_is_not_the_narrator_whose_role_mentions_her_son(tmp_path):
    state = _state(tmp_path)
    assert tools._bed_child_bible_name(state) == "她的儿子"


def test_bedside_mother_keeps_female_gender_and_dress(tmp_path):
    state = _state(tmp_path)
    action = (
        "A narrow child's bed with white sheets; a small boy lies still, white shirt, "
        "eyes closed, hands folded on his chest. Four candles burn at the corners of the bed."
    )
    spec = _panel(
        state,
        "p2-b",
        action,
        ["她的儿子@child", "陌生的女人@adult"],
        {
            "她的儿子": PanelPerson(
                timeline="past", label="她的儿子", gender="male", stage="child"
            ),
            "陌生的女人": PanelPerson(
                timeline="past",
                label="陌生的女人",
                gender="male",
                stage="adult",
                outfit="Plain, inexpensive wool house dress, no ornament",
            ),
        },
        setting="dim quiet room with narrow child's bed",
        source="他的双手也给合拢来，搁在他的白衬衫上面，床的四角高高地燃着四支蜡烛。",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    people = spec.shot_decision.people
    assert "陌生的女人" in people and "她的儿子" in people
    assert people["陌生的女人"].gender == "female"
    assert "gender: male; timeline: past; stage: adult" not in prompt
    assert "brown work jacket" not in prompt
    assert "house dress" in prompt


def test_woman_beside_boys_bed_keeps_the_boy_and_not_an_empty_bed(tmp_path):
    state = _state(tmp_path)
    spec = _panel(
        state,
        "p2-d",
        "Medium shot of the woman seated on a hard wooden chair beside the bed.",
        ["陌生的女人@adult"],
        {
            "陌生的女人": PanelPerson(
                timeline="past", label="陌生的女人", gender="male", stage="adult"
            )
        },
        setting="bedroom",
    )
    spec.shot_decision.action = (
        "Medium shot of the woman seated on a hard wooden chair beside the boy's bed; "
        "The boy's narrow bed occupies the left third of the frame with the boy lying still on it; "
        "four lit candles burn at the four corners of the bed"
    )
    spec.shot_decision.inputs = grounding.fingerprint(state, spec, spec.shot_decision)
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "她的儿子" in spec.shot_decision.people
    assert spec.shot_decision.people["陌生的女人"].gender == "female"
    assert "the bed is empty or out of view" not in prompt


def test_absent_trace_corridor_draws_nobody(tmp_path):
    state = _state(tmp_path)
    action = (
        "The corridor is cold and bare; John's yellow travel bag hangs on a hook near the door, "
        "the only sign of the absent writer."
    )
    spec = _panel(
        state,
        "ch2_p2_p3",
        action,
        ["约翰@adult", "作家@adult", "陌生的女人@adult"],
        {
            "陌生的女人": PanelPerson(
                timeline="past", label="陌生的女人", gender="female", stage="teen"
            ),
            "约翰": PanelPerson(timeline="past", label="约翰", gender="male", stage="adult"),
            "作家": PanelPerson(timeline="past", label="作家", gender="male", stage="adult"),
        },
        setting="cold corridor, writer's door",
        shot="extreme_wide",
    )
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert spec.shot_decision.people == {}
    assert "no people in the image" in prompt or "free of people" in prompt
    assert "wooden sign" not in prompt
    assert "the only sign of the absent writer" in prompt


def test_sign_idiom_is_not_rewritten_as_signboard():
    text = "the bag hangs near the door, the only sign of the absent writer"
    assert tools._rewrite_unreadable_signs(text) == text
    assert "wooden sign" in tools._rewrite_unreadable_signs("a wooden sign on the door")


def test_scene_barefoot_note_in_stage_outfit_is_not_forced():
    outfit = (
        "school uniform (same repurposed pinafore; now slightly worn); thin undershirt; "
        "bare feet in cold; no blanket"
    )
    assert tools._strip_scene_barefoot_clauses(outfit) == (
        "school uniform (same repurposed pinafore; now slightly worn); thin undershirt"
    )


def test_nearly_uniform_canvas_is_detected_and_never_kept(tmp_path):
    blank = tmp_path / "blank.png"
    Image.new("RGB", (1024, 1024), (240, 232, 200)).save(blank)
    drawn = tmp_path / "drawn.png"
    image = Image.new("RGB", (1024, 1024), (240, 232, 200))
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 120, 880, 880), outline=(20, 20, 20), width=6)
    draw.ellipse((320, 240, 680, 640), fill=(60, 40, 30))
    image.save(drawn)
    assert tools.image_is_nearly_uniform(blank) is True
    assert tools.image_is_nearly_uniform(drawn) is False
    art = PanelArt(panel_id="p2-a", page_id="p2", prompt="x", path=str(blank))
    art.consistent = True
    art.redraw_requested = False
    art.issues = []
    art.review_note = "image checked against the shot"
    assert tools._reject_blank_canvas(art) is True
    assert art.consistent is False
    assert art.redraw_requested is True
    assert art.review_checks.get("blank_canvas") is True


def test_blank_letter_closeup_asks_for_a_physical_sheet(tmp_path):
    state = _state(tmp_path)
    action = (
        "The letter page fills the frame in extreme close-up, its ink slanted and hurried "
        "on slightly yellowed paper"
    )
    spec = _panel(state, "p2-a", action, [], {}, shot="extreme_close")
    prompt = tools._grounded_prompt(state, spec, state.style_guide).casefold()
    assert "draw the paper as a physical sheet" in prompt
