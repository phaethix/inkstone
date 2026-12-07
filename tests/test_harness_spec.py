"""The harness tree, its validator, and the quality-verdict tripwire."""

import json

import pytest

from core.harness import spec
from core.harness.tripwire import assert_no_quality_verdicts


@pytest.fixture(autouse=True)
def _clear_harness_cache():
    """A test may point DATA_DIR at a temp tree; never leak that into the next one."""
    spec.clear_harness_cache()
    spec.load_manifest.cache_clear()
    spec.system_prompt.cache_clear()
    spec.harness_digest.cache_clear()
    yield
    spec.clear_harness_cache()
    spec.load_manifest.cache_clear()
    spec.system_prompt.cache_clear()
    spec.harness_digest.cache_clear()


def test_the_shipped_harness_validates():
    assert spec.validate() == []
    assert spec.harness_digest().startswith("sha256:")
    assert "general" in spec.available_genres()
    assert "wuxia" in spec.available_genres()


def test_general_genre_adds_nothing():
    assert spec.genre_block(None) == ""
    assert spec.genre_block("general") == ""


def test_wuxia_genre_is_injected():
    block = spec.genre_block("wuxia")
    assert block.lstrip().startswith("Domain notes for this genre (wuxia):")
    assert "Wuxia" in block
    assert spec.cjk_characters(block) == []


def test_no_shipped_component_contains_the_source_language():
    harness = spec.builtin_harness()
    for component in harness.components:
        body = harness.component_text(component.id)
        assert spec.cjk_characters(body) == [], component.id


def test_the_validator_rejects_a_component_written_in_chinese(tmp_path, monkeypatch):
    bad = tmp_path / "bad.md"
    bad.write_text("先画全景，再画近景。", encoding="utf-8")
    monkeypatch.setattr(spec, "DATA_DIR", tmp_path)
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "version": "t",
                "components": [
                    {"id": "system", "path": "bad.md", "kind": "invariant", "max_chars": 8000}
                ],
                "genres": ["general"],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "genres").mkdir()
    (tmp_path / "genres" / "general.md").write_text("general", encoding="utf-8")
    spec.clear_harness_cache()
    problems = spec.validate()
    assert any("CJK characters" in problem for problem in problems)


def test_unknown_genre_is_an_actionable_error():
    with pytest.raises(spec.HarnessError, match="unknown genre"):
        spec.genre_block("steampunk")


def test_validator_rejects_structural_text_the_template_scan_cannot_see(monkeypatch):
    """Appended blocks are not component files. A marker there used to pass validate()."""
    monkeypatch.setattr(
        spec,
        "page_plan_structural_text",
        lambda: "先画全景 and raise the acceptance rate",
    )
    monkeypatch.setattr(
        spec,
        "WUXIA_STRUCTURAL_TEXT",
        "No modern objects.",
    )
    problems = spec.validate()
    assert any(
        "page_plan structural block" in problem and "acceptance rate" in problem
        for problem in problems
    )
    assert any(
        "page_plan structural block" in problem and "CJK characters" in problem
        for problem in problems
    )


def test_structural_prompt_text_changes_the_harness_digest(monkeypatch):
    before = spec.harness_digest()
    monkeypatch.setattr(spec, "WUXIA_STRUCTURAL_TEXT", spec.WUXIA_STRUCTURAL_TEXT + "\nextra")
    spec.harness_digest.cache_clear()
    after = spec.builtin_harness().digest()
    assert before != after


def test_the_validator_rejects_a_measurement_marker(tmp_path, monkeypatch):
    bad = tmp_path / "bad.md"
    bad.write_text("Use the acceptance rate to pick a page.", encoding="utf-8")
    monkeypatch.setattr(spec, "DATA_DIR", tmp_path)
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "version": "t",
                "components": [
                    {"id": "system", "path": "bad.md", "kind": "invariant", "max_chars": 8000}
                ],
                "genres": ["general"],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "genres").mkdir()
    (tmp_path / "genres" / "general.md").write_text("general", encoding="utf-8")
    spec.load_manifest.cache_clear()
    spec.system_prompt.cache_clear()
    spec.harness_digest.cache_clear()
    problems = spec.validate()
    assert any("acceptance rate" in problem for problem in problems)


def test_tripwire_rejects_a_quality_marker_in_the_system_prompt():
    with pytest.raises(spec.HarnessError, match="quality marker"):
        assert_no_quality_verdicts(system_text="aim for a high acceptance rate")


def test_tripwire_rejects_a_marker_in_a_tool_schema():
    with pytest.raises(spec.HarnessError, match="quality marker"):
        assert_no_quality_verdicts(
            system_text="draw the page",
            tools=[{"description": "structure_report says this page failed"}],
        )


def test_tripwire_allows_the_shipped_system_prompt():
    assert_no_quality_verdicts(system_text=spec.system_prompt(), tools=[])


def test_every_stage_has_a_template_and_slots():
    for stage in spec.STAGES:
        assert spec.stage_slots(stage), stage


def test_render_stage_substitutes_and_rejects_a_mismatch():
    assert spec.render_stage("extract", {"source_chunk": "第一回"}) == "第一回"
    with pytest.raises(spec.HarnessError, match="missing values"):
        spec.render_stage("extract", {})
    with pytest.raises(spec.HarnessError, match="unused values"):
        spec.render_stage("extract", {"source_chunk": "x", "extra": "y"})


def test_page_plan_explains_every_layout_token_it_offers():
    """The catalog is a vocabulary; a bare token list teaches the model nothing."""
    body = spec.builtin_harness().component_text("stage.page_plan")
    from core.comic.layout_diversity import LAYOUT_CATALOG

    for token in sorted(LAYOUT_CATALOG):
        assert f"`{token}`" in body, token


def test_page_plan_names_the_panel_fields_that_reach_the_image_prompt():
    """role / shape_hint / shot are concatenated verbatim into the render prompt,
    so the template is the only place their vocabulary is defined."""
    body = spec.builtin_harness().component_text("stage.page_plan")
    for field in ("`role`", "`shape_hint`", "`shot`", "`action`"):
        assert field in body, field
    for role in ("establishing", "action", "reaction", "dialogue", "detail", "transition"):
        assert f"`{role}`" in body, role


def test_page_plan_says_lettering_is_dropped_unless_it_is_a_verbatim_span():
    """retain_source_lettering drops invented text, leaving an empty bubble.
    The planner has to know that before it paraphrases."""
    body = spec.page_plan_structural_text()
    assert "contiguous span" in body
    assert "dropped" in body
    for kind in spec.PAGE_PLAN_LETTERING_KINDS:
        assert f"`{kind}`" in body, kind
    assert "Paraphrase" in body
    assert "translation are dropped" in body
    assert "`speaker` empty" in body
    assert "`covers_beats`" in body
    assert "`timeline` to `past`" in body


def test_page_plan_closes_the_role_and_shape_vocabularies():
    """role and shape_hint are free-form strings in the schema. The structural
    block is the closed list; a run without it answered ``climax``."""
    body = spec.page_plan_structural_text()
    assert "take only the values listed" in body
    for token in spec.PAGE_PLAN_ROLES:
        assert f"`{token}`" in body, token
    for token in spec.PAGE_PLAN_SHAPES:
        assert f"`{token}`" in body, token
    for token in spec.PAGE_PLAN_SHOTS:
        assert f"`{token}`" in body, token
    for field in ("`purpose`", "`layout_intent`", "`panels`", "`lettering_boxes`"):
        assert field in body, field


def test_page_plan_narrative_does_not_restate_the_closed_lists():
    """Usage guidance stays in the template. The closed lists live in the
    structural block the renderer appends."""
    body = spec.builtin_harness().component_text("stage.page_plan")
    assert "is a closed list" not in body
    assert "take only the values listed" not in body
    assert "contiguous span" not in body


def test_rendered_page_plan_includes_the_structural_block():
    text = spec.render_stage(
        "page_plan",
        {
            "source_chunk": "x",
            "elements_json": "{}",
            "beats_blob": "",
            "craft_notes": "",
            "scene_notes": "",
            "budget_sentence": "",
            "diversity": "",
            "voice": "",
            "lang_reminder": "",
            "note": "",
            "domain": "",
        },
    )
    assert spec.page_plan_structural_text() in text


def test_wuxia_hard_constraints_are_appended_not_left_in_the_essay():
    essay = spec.builtin_harness().component_text("genre.wuxia")
    assert "no modern objects" not in essay.lower()
    assert "three consecutive" not in essay
    assert "never replaces the action" not in essay
    block = spec.genre_block("wuxia")
    assert "No modern objects." in block
    assert "three consecutive pages" in block
    assert "never replaces the action" in block
    assert "Do not swap a weapon's shape" in block
    assert spec.cjk_characters(block) == []


def test_page_plan_has_a_scene_knowledge_slot_separate_from_craft_notes():
    """Scene knowledge and human-approved craft lessons are different evidence."""
    body = spec.builtin_harness().component_text("stage.page_plan")
    assert "{{scene_notes}}" in body
    assert "scene" in body.lower()
    assert spec.stage_slots("page_plan").count("scene_notes") == 1


def test_scene_notes_render_into_the_page_plan_request_only_when_present():
    from core.schemas import StoryElements
    from core.screenwriter import build_page_plan_request

    plain = build_page_plan_request("第一回", StoryElements(), model="m")
    noted = build_page_plan_request(
        "第一回",
        StoryElements(),
        scene_notes="Scene knowledge (comic craft reference):\n- keep ink washes flat",
        model="m",
    )
    assert "keep ink washes flat" not in plain.messages[-1]["content"]
    assert "keep ink washes flat" in noted.messages[-1]["content"]
    assert plain.digest() != noted.digest()


def test_the_beat_self_check_candidate_is_a_valid_harness_that_differs():
    from pathlib import Path

    root = Path("examples/harness_candidates/beat_coverage")
    candidate = spec.harness_from_dir(root)
    assert candidate.validate() == []
    assert candidate.digest() != spec.builtin_harness().digest()
    body = candidate.component_text("stage.page_plan")
    assert "Before you answer" in body
    # The candidate is a page-plan experiment, not a fork of the whole harness.
    for stage in spec.STAGES:
        assert (
            candidate.component_text(f"stage.{stage}")
            == spec.builtin_harness().component_text(f"stage.{stage}")
            or stage == "page_plan"
        )
