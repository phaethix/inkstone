"""Round 62 regression tests: SFX/meta leak, peephole offscreen, split-frame, CJK cues."""

from core.agent import grounding
from core.agent.panel_review import (
    PixelInspection,
    VisiblePerson,
    _split_frame_observed,
    inventory_issues,
)
from core.agent.state import AgentState
from core.agent.tools import (
    REVIEW_SYSTEM_PROMPT,
    _cjk_visual_keywords,
    _one_scene_action,
    _prune_unseen_panel_people,
    _sanitize_style_guide,
)
from core.agent.unlettered import art_only
from core.schemas import PagePanelSpec, PanelPerson, ShotDecision


def test_sfx_and_meta_instructions_stripped_from_style_guide() -> None:
    guide = (
        "Manhua/comic art style: clean black ink line art, soft cel shading, flat colors, "
        "cinematic panel composition. Letterboxing and panel geometry described in manga terms "
        "(splash pages, inset panels, diagonal action, inset vignettes, gutter-punch). "
        "Character rendering consistent with 19th-century Viennese period wardrobe. "
        "No nudity, no sexual content, no smoking, no graphic violence. "
        "Lettering: narration / time-place in caption, spoken lines in dialogue, "
        "onomatopoeia in sfx. Source language is Chinese; keep all captions / dialogue / sfx "
        "in Chinese, never translate or romanize. Art-direction fields (style_guide, "
        "scene_prompt, action, l1_prompt) may remain in English for image-model prompting."
    )
    cleaned = _sanitize_style_guide(art_only(guide))
    assert "sfx" not in cleaned.casefold()
    assert "onomatopoeia" not in cleaned.casefold()
    assert "source language" not in cleaned.casefold()
    assert "art-direction fields" not in cleaned.casefold()
    assert "letterboxing" not in cleaned.casefold()
    assert "clean black ink line art" in cleaned
    assert "19th-century Viennese period wardrobe" in cleaned


def test_peephole_and_closed_door_targets_are_offscreen() -> None:
    ch2_p1_a = (
        "13岁瘦小陌生女人@13穿校服、帽中头发，脸贴近门上黄铜窥视孔，一手抱书，"
        "静坐冰冷门道向作家房间窥视"
    )
    assert grounding.depicted_role("陌生女人", ch2_p1_a) == "subject"
    assert grounding.depicted_role("作家", ch2_p1_a) == "offscreen"

    ch2_p2_a = (
        "15岁瘦小陌生女人@15穿校服站在冰冷门道中，双臂抱紧自己，面对作家房门方向，门外似有寒风"
    )
    assert grounding.depicted_role("陌生女人", ch2_p2_a) == "subject"
    assert grounding.depicted_role("作家", ch2_p2_a) == "offscreen"

    en_peephole = (
        "The teen girl peers through the brass peephole toward the writer behind the closed door."
    )
    assert grounding.depicted_role("teen girl", en_peephole) == "subject"
    assert grounding.depicted_role("writer", en_peephole) == "offscreen"

    en_far_side = "Girl stands in the hallway; the writer is on the far side of the closed door."
    assert grounding.depicted_role("Girl", en_far_side) == "subject"
    assert grounding.depicted_role("writer", en_far_side) == "offscreen"


def test_prune_unseen_panel_people_drops_behind_door_writer() -> None:
    state = AgentState(source_path="book.txt", out_dir="out")
    action = "13岁瘦小陌生女人@13穿校服，脸贴近门上黄铜窥视孔，一手抱书，静坐冰冷门道向作家房间窥视"
    shot = ShotDecision(
        grounded=True,
        action=action,
        setting="冰冷的门道",
        people={
            "陌生女人": PanelPerson(
                timeline="past", label="陌生女人", gender="female", stage="teen", age=13
            ),
            "作家": PanelPerson(timeline="past", label="作家", gender="male", stage="adult"),
        },
    )
    spec = PagePanelSpec(
        panel_id="ch2_p1_a",
        action=action,
        characters=["陌生女人@teen", "作家@adult"],
        shot_decision=shot,
        resolved_cast=dict(shot.people),
    )
    changed = _prune_unseen_panel_people(state, spec)
    assert changed is True
    assert "陌生女人" in shot.people
    assert "作家" not in shot.people


def test_one_scene_action_strips_smaller_lower_panel_wrapper() -> None:
    raw = (
        "In a smaller lower panel, a thirteen-year-old girl stands in a doorway beside tall "
        "book stacks, watching a youthful writer at distance."
    )
    cleaned = _one_scene_action(raw)
    assert "lower panel" not in cleaned.casefold()
    assert "smaller" not in cleaned.casefold()
    assert "thirteen-year-old girl stands in a doorway" in cleaned


def test_split_frame_review_rejection_and_prompt_guard() -> None:
    observed = (
        "Top: low-angle view of a young adult man in a tweed sport jacket looking upward. "
        "Bottom: a smaller panel showing a thirteen-year-old girl standing in a doorway."
    )
    assert _split_frame_observed(observed) is True
    assert _split_frame_observed("Wide shot of a girl standing in a dim hallway.") is False
    assert "split-frame" in REVIEW_SYSTEM_PROMPT.casefold()

    shot = ShotDecision(
        grounded=True,
        action="Young man stands in a doorway beside tall book stacks.",
        setting="doorway beside tall book stacks",
        people={"作家": PanelPerson(timeline="past", label="作家", gender="male", stage="adult")},
    )
    inspection = PixelInspection(
        cast_supported=True,
        action_matches=True,
        people_match=True,
        observations_match=True,
        defects=[],
        readable_text=[],
    )
    cats: set[str] = set()
    issues = inventory_issues(
        shot,
        [VisiblePerson(name="作家", apparent_stage="adult", apparent_age="28")],
        observed,
        inspection,
        categories=cats,
    )
    assert "action_or_framing_mismatch" in cats
    assert any("split-frame" in item or "multi-panel" in item for item in issues)


def test_cjk_visual_keywords_preserve_doorway_hugging_and_peephole() -> None:
    p2a = _cjk_visual_keywords(
        "15岁瘦小陌生女人@15穿校服站在冰冷门道中，双臂抱紧自己，面对作家房门方向，门外似有寒风"
    )
    assert "hugging herself tightly with both arms" in p2a
    assert "cold dark doorway hallway" in p2a
    assert "cold wind" in p2a

    p1a = _cjk_visual_keywords("脸贴近门上黄铜窥视孔，一手抱书，静坐冰冷门道向作家房间窥视")
    assert "peephole" in p1a
    assert "book" in p1a
