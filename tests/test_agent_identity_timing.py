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


def test_a_child_keeps_a_neighbor_stage_look_when_the_age_is_stated_elsewhere(tmp_path):
    source = (
        "When I was 30 years old, I wore a silk gown. "
        "When I was 9 years old, I entered that school. "
        "I had always been ordinary, and now I suddenly led the class. "
        "My old patched smock (cut from a housedress) had a square patch on the left, "
        "and freckles across the cheeks were easy to know. "
        "I stand by the gate."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={
                "child": "a child",
                "teen@past": "freckles across the cheeks",
                "adult@past": "a grown woman",
            },
            stage_outfits={
                "teen@past": "a patched smock with a square patch",
                "adult@past": "a silk gown",
            },
            stage_evidence={
                "face": {"teen@past": "freckles across the cheeks", "adult@past": "grown woman"},
                "outfit": {
                    "teen@past": "patched smock…square patch on the left",
                    "adult@past": "silk gown",
                },
            },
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
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert spec.resolved_cast["Mara"].face == "freckles across the cheeks"
    assert "patched smock" in prompt
    assert "freckles across the cheeks" in prompt
    assert "silk gown" not in prompt.lower()


def test_a_narrative_now_does_not_move_recollection_or_deathbed_clothes_to_the_present(tmp_path):
    source = (
        "Years ago, when I was 9 years old, I entered that school. "
        "I had always been ordinary, and now I suddenly led the class. "
        "My old patched smock had a square patch on the left. "
        + "The road goes on. "
        * 80
        + "Yesterday the child died on the narrow bed. "
        "But now the child wore nothing except a plain shirt. "
        "Today Mara waits at the station."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="clerk",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a clerk"},
            stage_outfits={"teen@past": "a patched smock"},
            stage_evidence={"outfit": {"teen@past": "patched smock"}},
        ),
        "Timo": BibleCharacter(
            name="Timo",
            gender="male",
            role="son",
            stage_faces={"child": "a small boy"},
            stage_outfits={"child@past": "a plain shirt"},
            stage_evidence={"outfit": {"child@past": "plain shirt"}},
        ),
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="school",
            timeline="past",
            characters=["Mara"],
            action="Mara stands in the schoolroom.",
            source_beat="My old patched smock had a square patch on the left.",
        ),
        PagePanelSpec(
            panel_id="bed",
            timeline="past",
            characters=["Timo"],
            action="Timo lies on the narrow bed.",
            source_beat="But now the child wore nothing except a plain shirt.",
        ),
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            action="Mara waits at the station in a patched smock and a plain shirt.",
            source_beat="Today Mara waits at the station.",
        ),
    )
    school, bed, station = state.pages.pages[0].panels

    school_prompt = panel_prompt(state, school)
    bed_prompt = panel_prompt(state, bed)
    station_prompt = panel_prompt(state, station)

    assert school.resolved_cast["Mara"].stage == "child"
    assert "patched smock" in school_prompt
    assert bed.resolved_cast["Timo"].outfit == "a plain shirt"
    assert "plain shirt" in bed_prompt
    assert station.resolved_cast["Mara"].outfit == ""
    assert "patched smock" not in station_prompt.lower()
    assert "plain shirt" not in station_prompt.lower()
    assert "Mara waits at the station" in station_prompt


def test_paraphrased_clothing_from_another_scene_is_not_kept_when_the_outfit_is_empty(tmp_path):
    source = "Years ago, Mara wore a crimson cloak in the rain. Mara waits at the station."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={"adult@past": "a scarlet cape"},
            stage_evidence={"outfit": {"adult@past": "crimson cloak"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            setting_ref="the station platform beside a fitted scarlet cape",
            action="Mara waits at the station in a fitted scarlet cape.",
            source_beat="Mara waits at the station.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec, "keep the fitted scarlet cape")

    assert spec.resolved_cast["Mara"].outfit == ""
    assert "scarlet" not in prompt.lower()
    assert "crimson" not in prompt.lower()
    assert "Mara waits at the station" in prompt
    kept = _enforce_locked_verdicts(
        PanelReview(consistent=True, note="Mara is wearing a fitted scarlet cape."),
        state,
        spec,
        prompt,
    )
    assert kept.redraw and not kept.consistent
    unspecified = _enforce_locked_verdicts(
        PanelReview(
            consistent=True,
            note="Mara stands at the station.",
            visible_people=[{"name": "Mara", "apparent_stage": "adult"}],
        ),
        state,
        spec,
        prompt,
    )
    assert unspecified.consistent and not unspecified.redraw


def test_the_same_stage_and_timeline_do_not_share_another_scenes_look(tmp_path):
    source = (
        "Mara sat thin and hollow-cheeked beside the sickbed, while his long golden hair "
        "lay on his white shirt. "
        "The next year Mara entered the hall in a dark wool gown, bright-eyed and rouged."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="mother", l1_prompt="a mother")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            stage_faces={
                "adult@past": "bright-eyed and rouged",
                "adult@present": "thin and hollow-cheeked",
            },
            stage_hair={"adult@past": "long golden hair"},
            stage_outfits={"adult@past": "a dark wool gown"},
            stage_evidence={
                "face": {
                    "adult@past": "bright-eyed and rouged",
                    "adult@present": "thin and hollow-cheeked",
                },
                "hair": {"adult@past": "long golden hair"},
                "outfit": {"adult@past": "dark wool gown"},
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="sickbed",
            timeline="past",
            characters=["Mara"],
            action="Mara sits beside the sickbed.",
            source_beat="Mara sat thin and hollow-cheeked beside the sickbed",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "adult"
    assert spec.resolved_cast["Mara"].face == "thin and hollow-cheeked"
    assert spec.resolved_cast["Mara"].hair == ""
    assert spec.resolved_cast["Mara"].outfit == ""
    assert "hollow-cheeked" in prompt
    assert "dark wool gown" not in prompt.lower()
    assert "golden hair" not in prompt.lower()
    assert "bright-eyed" not in prompt.lower()


def test_an_unchanged_face_survives_a_recollection_but_its_clothing_does_not(tmp_path):
    source = (
        "Years ago, at their first meeting, Jory had a bright lively face and glossy dark hair "
        "and wore a crimson cloak. "
        "His face was the same as it is today; he had not changed. "
        "Today Jory waits at the station."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Jory", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            role="clerk",
            stage_faces={"adult@past": "a bright lively face"},
            stage_hair={"adult@past": "glossy dark hair"},
            stage_outfits={"adult@past": "a crimson cloak"},
            stage_evidence={
                "face": {"adult@past": "bright lively face"},
                "hair": {"adult@past": "glossy dark hair"},
                "outfit": {"adult@past": "crimson cloak"},
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Jory"],
            action="Jory waits at the station in a crimson cloak.",
            source_beat="Today Jory waits at the station.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Jory"].face == "a bright lively face"
    assert spec.resolved_cast["Jory"].hair == "glossy dark hair"
    assert spec.resolved_cast["Jory"].outfit == ""
    assert "bright lively face" in prompt
    assert "glossy dark hair" in prompt
    assert "crimson cloak" not in prompt.lower()
    assert "Jory waits at the station" in prompt


def test_a_blank_paper_panel_does_not_ask_for_decorative_marks(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="她把信放在桌上。")
    state.characters = [CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mara": BibleCharacter(name="Mara", gender="female", role="clerk", face_lock="a clerk")
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="desk",
            characters=["Mara"],
            action="Close-up of the letter on the desk.",
        ),
        PagePanelSpec(
            panel_id="envelope",
            characters=["Mara"],
            action=("A thick blank envelope and a letter with no signature and no return address."),
        ),
    )
    written, blank = state.pages.pages[0].panels

    written_prompt = panel_prompt(state, written)
    blank_prompt = panel_prompt(state, blank, "completely blank paper and no written characters")

    assert "decorative, indecipherable marks" in written_prompt
    assert "decorative" not in blank_prompt.lower()
    assert "indecipherable" not in blank_prompt.lower()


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
