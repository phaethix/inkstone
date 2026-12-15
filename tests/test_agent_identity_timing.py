"""Identity, appearance time and unresolved-redraw regressions."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import (
    Decision,
    PanelReview,
    _enforce_locked_verdicts,
    _export,
    _letter_pages,
    panel_prompt,
)
from core.schemas import CharacterAsset, ComicPagePlan, ComicPagePlanSet, PagePanelSpec


def _page(*panels: PagePanelSpec) -> ComicPagePlanSet:
    return ComicPagePlanSet(
        unit_id="unit",
        pages=[ComicPagePlan(page_id="page", panels=list(panels))],
    )


def _people_state(tmp_path: Path) -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text="She sat beside the cot.")
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            face_lock="a tired woman",
            stage_faces={"adult": "a tired woman"},
        ),
        "Timo": BibleCharacter(
            name="Timo",
            gender="male",
            role="son",
            face_lock="a small boy",
            stage_faces={"child": "a small boy"},
        ),
    }
    return state


def test_a_listed_person_referred_to_by_pronoun_survives_another_body_owner(tmp_path):
    state = _people_state(tmp_path)
    state.pages = _page(
        PagePanelSpec(
            panel_id="bed",
            timeline="past",
            characters=["Mara"],
            action=(
                "Close on her hollowed face beside the cot, one hand still holding "
                "the child's small fingers."
            ),
            source_beat="She sat beside the cot.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert set(spec.resolved_cast) == {"Mara", "Timo"}
    assert spec.resolved_cast["Mara"].focus == "face"
    assert spec.resolved_cast["Timo"].focus == "fingers"
    assert "the only people in the image are: Mara, Timo" in prompt
    assert "her hollowed face" in prompt
    assert "child's small fingers" in prompt


def test_a_child_uses_the_neighboring_young_stages_source_backed_appearance(tmp_path):
    source = (
        "When I was 30 years old, I wore a silk gown. "
        "When I was 9 years old, I wore a patched smock on the first day. "
        "I stand by the gate."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager"},
            stage_outfits={"teen@past": "a patched smock", "adult@past": "a silk gown"},
            stage_evidence={"outfit": {"teen@past": "patched smock", "adult@past": "silk gown"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="past",
            characters=["Mara"],
            action="Mara stands by the gate.",
            source_beat="I stand by the gate.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock"
    assert "outfit: a patched smock" in prompt
    assert "silk gown" not in prompt.lower()


def test_a_neighbor_stage_lock_does_not_copy_another_persons_clothes(tmp_path):
    source = (
        "When I was 9 years old, I stood nearby. "
        "When Nia was 9 years old, Nia wore a patched smock. "
        "I stand by the gate."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="runner", l1_prompt="a runner"),
        CharacterAsset(name="Nia", role="runner", l1_prompt="a runner"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager"},
            stage_outfits={"teen@past": "a patched smock"},
            stage_evidence={"outfit": {"teen@past": "patched smock"}},
        ),
        "Nia": BibleCharacter(
            name="Nia",
            gender="female",
            role="runner",
            stage_faces={"child": "a child"},
        ),
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="past",
            characters=["Mara"],
            action="Mara stands by the gate.",
            source_beat="I stand by the gate.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == ""
    assert "patched smock" not in prompt.lower()


def test_earlier_clothing_does_not_return_through_action_or_erase_current_outfit(tmp_path):
    source = (
        "Mara wears a grey coat in the capital. "
        + "The road goes on. " * 250
        + "Years ago, Mara wore a crimson cloak in the rain. "
        + "Mara waits at the station."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={
                "adult@present": "a grey coat",
                "adult@past": "a crimson cloak",
            },
            stage_evidence={
                "outfit": {
                    "adult@present": "grey coat",
                    "adult@past": "crimson cloak",
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            action="Mara waits at the station in a crimson cloak.",
            source_beat="Mara waits at the station.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(
        state,
        spec,
        "she is wearing a crimson cloak, keep the grey coat",
    )

    assert spec.resolved_cast["Mara"].outfit == "a grey coat"
    assert "outfit: a grey coat" in prompt
    assert "crimson cloak" not in prompt.lower()
    assert "Mara waits at the station" in prompt
    assert "keep the grey coat" in prompt

    kept = _enforce_locked_verdicts(
        PanelReview(
            consistent=True,
            note="Mara is wearing a grey coat.",
            visible_people=[{"name": "Mara", "apparent_stage": "adult"}],
        ),
        state,
        spec,
        prompt,
    )
    assert kept.consistent and not kept.redraw
    other_time = _enforce_locked_verdicts(
        PanelReview(consistent=True, note="Mara is wearing a crimson cloak."),
        state,
        spec,
        prompt,
    )
    assert other_time.redraw and not other_time.consistent
    redraw_wording = _enforce_locked_verdicts(
        PanelReview(consistent=True, visible_action="Mara is wearing dark trousers."),
        state,
        spec,
        prompt,
    )
    assert redraw_wording.redraw and not redraw_wording.consistent


def test_a_present_label_does_not_import_clothing_the_source_places_earlier(tmp_path):
    source = "Years ago, Mara wore a crimson cloak in the rain. Mara waits at the station."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={"adult@present": "a crimson cloak"},
            stage_evidence={"outfit": {"adult@present": "crimson cloak"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            action="Mara waits at the station in a crimson cloak.",
            source_beat="Mara waits at the station.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec, "put her in a crimson cloak")

    assert spec.resolved_cast["Mara"].outfit == ""
    assert "crimson cloak" not in prompt.lower()
    assert "Mara waits at the station" in prompt


def test_lettering_and_export_refuse_a_rejected_redraw_when_images_are_gone(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="A letter arrives.",
        image_budget=8,
        image_calls=8,
        max_redraws=2,
    )
    state.pages = _page(PagePanelSpec(panel_id="p1", action="A letter arrives."))
    path = tmp_path / "p1.png"
    Image.new("RGB", (80, 120), (30, 30, 30)).save(path)
    state.panels = [
        PanelArt(
            panel_id="p1",
            page_id="page",
            path=str(path),
            consistent=False,
            redraw_requested=True,
        )
    ]

    letter = _letter_pages(state)
    export = _export(state, Decision(action="export"))

    assert letter.startswith("cannot letter:")
    assert "p1" in letter
    assert export.startswith("export refused:")
    assert "p1" in export
