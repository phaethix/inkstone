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
    _forbidden_outfit_phrases,
    _letter_pages,
    _resolve_cast,
    panel_prompt,
)
from core.schemas import (
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
)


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
            visible_action="Mara waits at the station.",
            visible_people=[
                {
                    "name": "Mara",
                    "apparent_stage": "adult",
                    "outfit": "a grey coat",
                    "action": "Mara waits at the station.",
                }
            ],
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
            visible_action="Mara stands at the station.",
            visible_people=[
                {
                    "name": "Mara",
                    "apparent_stage": "adult",
                    "action": "stands at the station",
                }
            ],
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

    assert "wordless" in written_prompt and "no text" in written_prompt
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


def test_a_parenthetical_about_where_a_garment_came_from_keeps_it_on_the_wearer(tmp_path):
    source = (
        "When I was 30 years old, I wore a silk gown. "
        "When I was 9 years old, I entered that school. "
        "My old patched smock (remade from the dress Mother wore when Mother was "
        "16 years old) had a square patch on the left. "
        "I stand by the gate."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="runner", l1_prompt="a runner"),
        CharacterAsset(name="Mother", role="mother", l1_prompt="a mother"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock with a square patch",
                "adult@past": "a silk gown",
            },
            stage_evidence={
                "outfit": {
                    "teen@past": "patched smock…square patch on the left",
                    "adult@past": "silk gown",
                }
            },
        ),
        "Mother": BibleCharacter(
            name="Mother",
            gender="female",
            role="mother",
            stage_faces={"adult": "a mother"},
            stage_outfits={"adult@past": "a housedress"},
            stage_evidence={"outfit": {"adult@past": "the dress Mother wore"}},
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
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in prompt
    assert "silk gown" not in prompt.lower()
    assert "housedress" not in prompt.lower()
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()
    assert "patched smock" not in forbidden


def test_a_stated_childhood_age_survives_when_the_panel_time_differs_from_the_beat(tmp_path):
    source = (
        "Today Mara waits at the station in a grey coat. "
        "When I was 30 years old, I wore a silk gown. "
        "When I was 9 years old, I gripped the patched smock."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock",
                "adult@past": "a silk gown",
                "adult@present": "a grey coat",
            },
            stage_evidence={
                "outfit": {
                    "teen@past": "patched smock",
                    "adult@past": "silk gown",
                    "adult@present": "grey coat",
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="memory",
            timeline="liminal",
            characters=["Mara"],
            action="A small hand grips the cloth.",
            source_beat="When I was 9 years old, I gripped the patched smock.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock"
    assert "patched smock" in prompt
    assert "silk gown" not in prompt.lower()
    assert "grey coat" not in prompt.lower()


def test_a_neighboring_plan_label_does_not_drop_this_scenes_young_clothing(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "My old patched smock had a square patch on the left. "
        "I stand by the gate. "
        "Later, when I was 16 years old, I wore a silk gown."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock with a square patch",
                "adult@past": "a silk gown",
            },
            stage_evidence={
                "outfit": {
                    "teen@past": "patched smock",
                    "adult@past": "silk gown",
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="past",
            characters=["Mara@teen"],
            action="Mara stands by the gate.",
            source_beat="I stand by the gate.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in prompt
    assert "patched smock" not in forbidden
    assert "silk gown" not in prompt.lower()

    spec.resolved_cast = None
    again = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in again


def test_paraphrased_other_scene_clothing_leaves_the_sentence_and_the_next_panel(tmp_path):
    source = (
        "Years ago, Jory wore a brisk linen outfit and tipped a felt hat. "
        "Today Jory steps off the suburban platform. "
        "The envelope is blank.\n\n"
        "He wore a fitted linen jacket with a felt hat on the platform."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Jory", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={"adult@past": "a fitted linen jacket with a felt hat"},
            stage_evidence={"outfit": {"adult@past": "fitted linen jacket with a felt hat"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="platform",
            timeline="present",
            characters=["Jory"],
            action=(
                "A tall lean man in a fitted linen jacket steps off a suburban platform "
                "into early-morning golden light, one hand holding a folded newspaper, "
                "the other lifting his hat slightly"
            ),
            source_beat="Today Jory steps off the suburban platform.",
        ),
        PagePanelSpec(
            panel_id="gate",
            timeline="present",
            characters=["Jory"],
            action="The novelist in a neat linen outfit waits at the gate.",
            source_beat="Today Jory steps off the suburban platform.",
        ),
        PagePanelSpec(
            panel_id="envelope",
            timeline="present",
            characters=["Jory"],
            action="Close-up of hands holding a blank envelope.",
            source_beat="The envelope is blank.",
        ),
    )
    platform, gate, envelope = state.pages.pages[0].panels

    platform_prompt = panel_prompt(state, platform)
    gate_prompt = panel_prompt(state, gate)
    envelope.resolved_cast = None
    envelope_prompt = panel_prompt(state, envelope)

    assert "steps off a suburban platform" in platform_prompt
    assert "holding a folded newspaper" in platform_prompt
    assert "lifting his hat" in platform_prompt
    assert "in steps" not in platform_prompt
    assert "linen" not in platform_prompt.lower()
    assert "waits at the gate" in gate_prompt
    assert "in waits" not in gate_prompt
    assert "linen" not in gate_prompt.lower()
    assert envelope.resolved_cast["Jory"].outfit == ""
    assert "linen" not in envelope_prompt.lower()
    assert "jacket" not in envelope_prompt.lower()
    assert "decorative" not in envelope_prompt.lower()
    assert "indecipherable" not in envelope_prompt.lower()


def test_a_recollection_keeps_this_scenes_clothing_and_not_a_later_face(tmp_path):
    source = (
        "Years ago Mara sat thin and hollow-cheeked beside the sickbed. "
        "此刻 the child wore nothing except a plain shirt. "
        "The next year Mara entered the hall bright-eyed and rouged, in a dark wool gown, "
        "and his long golden hair caught the light. "
        "Today Mara waits at the station."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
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
            panel_id="sickbed",
            timeline="past",
            characters=["Mara", "Timo"],
            action="Mara's hand reaches into the plain shirt from below while Timo lies still.",
            source_beat="此刻 the child wore nothing except a plain shirt.",
        ),
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            action="Mara waits at the station in a plain shirt and a dark wool gown.",
            source_beat="Today Mara waits at the station.",
        ),
    )
    sickbed, station = state.pages.pages[0].panels

    sickbed_prompt = panel_prompt(state, sickbed)
    station_prompt = panel_prompt(state, station)

    assert sickbed.resolved_cast["Timo"].outfit == "a plain shirt"
    assert "plain shirt" in sickbed_prompt
    assert "from below" in sickbed_prompt
    assert "into the from" not in sickbed_prompt
    assert sickbed.resolved_cast["Mara"].face == "thin and hollow-cheeked"
    assert "hollow-cheeked" in sickbed_prompt
    assert "bright-eyed" not in sickbed_prompt.lower()
    assert "wool gown" not in sickbed_prompt.lower()
    assert "golden hair" not in sickbed_prompt.lower()
    assert station.resolved_cast["Mara"].outfit == ""
    assert "plain shirt" not in station_prompt.lower()
    assert "wool gown" not in station_prompt.lower()
    assert "Mara waits at the station" in station_prompt


def test_a_distant_unchanged_face_is_kept_and_earlier_clothing_stays_out(tmp_path):
    source = (
        "Years ago, at their first meeting, Jory had a bright lively face and glossy dark hair "
        "and wore a crimson cloak. "
        + "The road goes on. " * 150
        + "The next year the city changed. "
        + "The road goes on. " * 20
        + "His face was the same as it is today; he had not changed. "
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


def test_a_shared_color_is_not_a_clothing_contradiction_when_the_outfit_is_empty(tmp_path):
    source = "Years ago, Mara wore a dark wool gown. Today Mara waits at the station."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={"adult@past": "a dark wool gown"},
            stage_evidence={"outfit": {"adult@past": "dark wool gown"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="station",
            timeline="present",
            characters=["Mara"],
            action="Mara waits at the station.",
            source_beat="Today Mara waits at the station.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    prompt = panel_prompt(state, spec)
    assert spec.resolved_cast["Mara"].outfit == ""

    matched = _enforce_locked_verdicts(
        PanelReview(
            consistent=True,
            note=(
                "Face and era-appropriate cream blouse and dark skirt match the spec. dark hair."
            ),
            visible_action="cream collared blouse and charcoal skirt",
            visible_people=[{"name": "Mara", "apparent_stage": "adult"}],
        ),
        state,
        spec,
        prompt,
    )
    assert matched.consistent and not matched.redraw

    other_scene = _enforce_locked_verdicts(
        PanelReview(consistent=True, note="Mara is wearing a dark wool gown."),
        state,
        spec,
        prompt,
    )
    assert other_scene.redraw and not other_scene.consistent

    garment = _enforce_locked_verdicts(
        PanelReview(consistent=True, visible_action="Mara is wearing a wool gown."),
        state,
        spec,
        prompt,
    )
    assert garment.redraw and not garment.consistent


def test_a_young_person_keeps_clothing_stated_after_the_beat(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "I stand by the gate. "
        "My old patched smock had a square patch on the left."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a grown woman"},
            stage_outfits={"teen@past": "a patched smock with a square patch"},
            stage_evidence={"outfit": {"teen@past": "patched smock…square patch on the left"}},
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
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in prompt
    assert "patched smock" not in forbidden


def test_a_jump_inside_the_same_younger_scene_keeps_that_clothing(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "I stand by the gate. "
        "The next day the class met in the yard. "
        "My old patched smock had a square patch on the left. "
        "The next year, when I was 16 years old, I wore a silk gown."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock with a square patch",
                "adult@past": "a silk gown",
            },
            stage_evidence={
                "outfit": {
                    "teen@past": "patched smock…square patch on the left",
                    "adult@past": "silk gown",
                }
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
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in prompt
    assert "patched smock" not in forbidden
    assert "silk gown" not in prompt.lower()


def test_an_outfit_is_stored_when_the_action_already_names_the_garment(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "My old patched smock had a square patch on the left. "
        "I stand by the gate. "
        "The next year, when I was 16 years old, I wore a silk gown."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock with a square patch",
                "adult@past": "a silk gown",
            },
            stage_evidence={
                "outfit": {
                    "teen@past": "patched smock",
                    "adult@past": "silk gown",
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="past",
            characters=["Mara"],
            action="Her small hand grips the edge of her uniform.",
            source_beat="I stand by the gate.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].stage == "child"
    assert spec.resolved_cast["Mara"].age == 9
    assert spec.resolved_cast["Mara"].outfit == "a patched smock with a square patch"
    assert "patched smock" in prompt
    assert "grips the edge" in prompt
    assert "silk gown" not in prompt.lower()


def test_a_present_panel_with_no_source_beat_skips_another_times_clothing(tmp_path):
    source = (
        "Years ago, at their first meeting, Jory wore a brisk linen outfit and tipped a felt hat. "
        "Today Jory sits in the study."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Jory", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={
                "adult@present": (
                    "a brisk linen outfit with a felt hat, for quiet rooms a dark wool suit"
                ),
                "adult@past": "a brisk linen outfit with a felt hat",
            },
            stage_evidence={
                "outfit": {
                    "adult@past": "brisk linen outfit",
                    "adult@present": (
                        "brisk linen outfit with a felt hat, for quiet rooms a dark wool suit"
                    ),
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="desk",
            timeline="present",
            characters=["Jory"],
            action="Close-up of a quiet desk.",
            source_beat="",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.source_beat == ""
    assert spec.resolved_cast["Jory"].timeline == "present"
    assert spec.resolved_cast["Jory"].outfit == ""
    assert "linen" not in prompt.lower()
    assert "felt hat" not in prompt.lower()
    assert "wool suit" not in prompt.lower()


def test_a_close_up_that_states_no_clothing_skips_another_scenes_outfit(tmp_path):
    source = (
        "Years ago, Jory wore a fitted linen jacket and a felt hat on the platform. "
        "The envelope is blank."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Jory", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a clerk"},
            stage_outfits={
                "adult@present": (
                    "a fitted linen jacket with a felt hat, for formal scenes a dark wool suit"
                ),
                "adult@past": "a fitted linen jacket with a felt hat",
            },
            stage_evidence={
                "outfit": {
                    "adult@past": "fitted linen jacket",
                    "adult@present": (
                        "fitted linen jacket with a felt hat, for formal scenes a dark wool suit"
                    ),
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="envelope",
            timeline="present",
            characters=["Jory"],
            action="Close-up of hands holding a blank envelope.",
            source_beat="The envelope is blank.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Jory"].outfit == ""
    assert "jacket" not in prompt.lower()
    assert "wool suit" not in prompt.lower()
    assert "decorative" not in prompt.lower()
    assert "indecipherable" not in prompt.lower()


def test_a_scene_keeps_its_garment_and_drops_a_later_face_and_saved_outfit(tmp_path):
    source = (
        "Years ago the child lay on the narrow bed. "
        "The road goes on. "
        "The next day the house was quiet. "
        "But now the child wore nothing except a plain shirt. "
        "The next year Mara entered the hall bright-eyed and rouged, in a dark wool gown."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            stage_faces={"adult@past": "bright-eyed and rouged"},
            stage_outfits={"adult@past": "a dark wool gown"},
            stage_evidence={
                "face": {"adult@past": "bright-eyed and rouged"},
                "outfit": {"adult@past": "dark wool gown"},
            },
        ),
        "Timo": BibleCharacter(
            name="Timo",
            gender="male",
            role="son",
            stage_faces={"child": "a small boy"},
            stage_outfits={"child@past": "a plain shirt"},
            stage_evidence={"outfit": {"child@past": "nothing except a plain shirt"}},
        ),
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bed",
            timeline="past",
            characters=["Mara", "Timo"],
            action=(
                "Mara's hand reaches into the plain shirt from below while the child lies still."
            ),
            source_beat="the child lay on the narrow bed",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert spec.resolved_cast["Timo"].outfit == "a plain shirt"
    assert "plain shirt" in prompt
    assert "from below" in prompt
    assert "into the from" not in prompt
    assert "bright-eyed" not in (spec.resolved_cast["Mara"].face or "").lower()
    assert "bright-eyed" not in prompt.lower()
    assert spec.resolved_cast["Mara"].outfit == ""
    assert "wool gown" not in prompt.lower()
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()
    assert "plain shirt" not in forbidden

    spec.resolved_cast["Mara"].outfit = "a dark wool gown"
    spec.resolved_cast["Mara"].face = "bright-eyed and rouged"
    again = panel_prompt(state, spec)

    assert spec.resolved_cast["Mara"].outfit == ""
    assert "bright-eyed" not in (spec.resolved_cast["Mara"].face or "").lower()
    assert spec.resolved_cast["Timo"].outfit == "a plain shirt"
    assert "plain shirt" in again
    assert "from below" in again
    assert "into the from" not in again
    assert "wool gown" not in again.lower()
    assert "bright-eyed" not in again.lower()


def _person(name: str, **overrides) -> PanelPerson:
    fields = {
        "timeline": "past",
        "stage": "teen",
        "age": None,
        "label": name,
        "identity": f"identity: {name} (female, extra)",
        "gender": "female",
        "face": "",
        "hair": "",
        "outfit": "",
    }
    fields.update(overrides)
    return PanelPerson(**fields)


def _three_modes(state: AgentState, spec: PagePanelSpec, saved: dict[str, PanelPerson]):
    """Fresh resolution, review reuse, and the panel_prompt reuse of a saved cast."""
    spec.resolved_cast = None
    spec.staged_roles = []
    _resolve_cast(state, spec, verify=True)
    fresh = {name: person.model_copy(deep=True) for name, person in spec.resolved_cast.items()}

    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in saved.items()}
    spec.staged_roles = []
    _resolve_cast(state, spec, verify=True)
    keep = {name: person.model_copy(deep=True) for name, person in spec.resolved_cast.items()}

    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in saved.items()}
    spec.staged_roles = []
    prompt = panel_prompt(state, spec)
    prod = {name: person.model_copy(deep=True) for name, person in spec.resolved_cast.items()}
    return fresh, keep, prod, prompt


def test_clothing_far_from_the_beat_is_kept_on_every_resolution_path(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "I stand by the gate. "
        + "The yard was quiet. " * 180
        + "\n\nMy old patched smock had a square patch on the left."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face", "teen": "a longer face"},
            stage_outfits={"teen@past": "a patched smock with a square patch"},
            stage_evidence={"outfit": {"teen@past": "patched smock…square patch on the left"}},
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
    saved = {"Mara": _person("Mara", stage="child", age=9, outfit="")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Mara"].stage == "child"
        assert cast["Mara"].age == 9
        assert "patched smock" in cast["Mara"].outfit
    assert "patched smock" in prompt
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()
    assert "patched smock" not in forbidden


def test_a_saved_wrong_stage_is_recomputed_before_clothing_is_chosen(tmp_path):
    source = (
        "When I was 9 years old, I entered that school. "
        "My old patched smock had a square patch on the left. "
        "I stand by the gate."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face", "teen": "a longer face"},
            stage_outfits={"teen@past": "a patched smock with a square patch"},
            stage_evidence={"outfit": {"teen@past": "patched smock"}},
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
    saved = {"Mara": _person("Mara", stage="teen", age=None, outfit="")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Mara"].stage == "child"
        assert cast["Mara"].age == 9
        assert "patched smock" in cast["Mara"].outfit
    assert "patched smock" in prompt


def test_clothing_after_the_beat_stays_when_the_age_was_not_stored(tmp_path):
    source = (
        "Years ago the boy lay on the narrow bed. "
        "She sat beside that bed. "
        "His hands were folded on his plain shirt. "
        "Now he had nothing except that plain shirt."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            stage_faces={"adult": "a tired woman"},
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
            panel_id="bed",
            timeline="past",
            characters=["Mara", "Timo"],
            action="Timo lies still in a plain shirt while Mara sits beside the bed.",
            source_beat="She sat beside that bed.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Mara": _person("Mara", stage="adult", timeline="past"),
        "Timo": _person(
            "Timo",
            stage="child",
            age=None,
            timeline="past",
            gender="male",
            identity="identity: Timo (male, extra)",
            outfit="",
        ),
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Timo"].stage == "child"
        assert "plain shirt" in cast["Timo"].outfit
        forbidden = " ".join(_forbidden_outfit_phrases(state, cast, spec)).lower()
        assert "plain shirt" not in forbidden
    assert "in a plain shirt" in prompt
    assert "lies still" in prompt


def test_source_clothing_for_this_scene_is_used_without_a_bible_entry(tmp_path):
    source = (
        "When she was 9 years old, she wore a patched smock at school. "
        "\n\nWhen she was 15 years old, the girl was exhausted. "
        "The hall had no chair. "
        "She lay on the floor. "
        "She wore a thin dress on the cold floor."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face", "teen": "a longer face"},
            stage_outfits={"teen@past": "a patched smock"},
            stage_evidence={"outfit": {"teen@past": "patched smock"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="floor",
            timeline="past",
            characters=["Mara"],
            action="Mara lies on the floor.",
            source_beat="She lay on the floor.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {"Mara": _person("Mara", stage="teen", age=None, outfit="")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Mara"].stage == "teen"
        assert cast["Mara"].age == 15
        assert "thin dress" in cast["Mara"].outfit
        assert "smock" not in cast["Mara"].outfit.lower()
    assert "thin dress" in prompt
    assert "smock" not in prompt.lower()
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()
    assert "thin dress" not in forbidden


def test_an_empty_beat_does_not_take_another_times_clothing_or_an_unstated_lock(tmp_path):
    source = (
        "At their first meeting Jory wore a brisk linen outfit. "
        "\n\nJory sits in the study with the paper."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Jory", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            role="clerk",
            stage_faces={"adult": "a calm face"},
            outfit_lock="a mustard vest over a white shirt with brown trousers",
            stage_outfits={
                "adult@present": "a mustard vest over a white shirt with brown trousers",
            },
            stage_evidence={"outfit": {"adult@present": "brisk linen outfit"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="study",
            timeline="present",
            characters=["Jory"],
            action="Jory sits in the study armchair.",
            caption="Jory sits in the study with the paper.",
            source_beat="",
            setting_ref="a quiet study",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Jory": _person(
            "Jory",
            timeline="present",
            stage="adult",
            age=40,
            gender="male",
            identity="identity: Jory (male, extra)",
            outfit="a mustard vest over a white shirt with brown trousers",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Jory"].timeline == "present"
        assert cast["Jory"].outfit == ""
    lowered = prompt.lower()
    assert "linen" not in lowered
    assert "mustard" not in lowered
    assert "vest" not in lowered
    assert spec.caption == "Jory sits in the study with the paper."


def test_a_later_face_and_saved_outfit_do_not_survive_when_the_quote_is_not_that_look(tmp_path):
    source = (
        "Years ago the child lay on the narrow bed. "
        "She sat beside that bed. "
        "His hands were folded on his plain shirt. "
        "The next year she entered the hall bright-eyed and rouged, in a dark wool gown."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            stage_faces={
                "adult@past": "bright-eyed and rouged",
                "adult@present": "grief-worn hollow cheeks",
            },
            stage_outfits={"adult@past": "a dark wool gown"},
            stage_evidence={
                "face": {
                    "adult@past": "She sat beside that bed",
                    "adult@present": "Today she is grief-worn",
                },
                "outfit": {"adult@past": "She sat beside that bed"},
            },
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
            panel_id="bed",
            timeline="past",
            characters=["Mara", "Timo"],
            action=(
                "Mara's hand reaches into the frame from below while Timo lies still "
                "in a plain shirt."
            ),
            source_beat="She sat beside that bed.",
            shape_hint="inset",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Mara": _person(
            "Mara",
            stage="adult",
            timeline="past",
            face="bright-eyed and rouged",
            outfit="a dark wool gown",
        ),
        "Timo": _person(
            "Timo",
            stage="child",
            age=None,
            timeline="past",
            gender="male",
            identity="identity: Timo (male, extra)",
            outfit="",
        ),
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "bright-eyed" not in (cast["Mara"].face or "").lower()
        assert "grief-worn" not in (cast["Mara"].face or "").lower()
        assert "gown" not in (cast["Mara"].outfit or "").lower()
        assert "plain shirt" in cast["Timo"].outfit
    lowered = prompt.lower()
    assert "bright-eyed" not in lowered
    assert "gown" not in lowered
    assert "in a plain shirt" in lowered
    assert "into the frame" in lowered
    assert "from below" in lowered


def test_fill_the_frame_is_the_picture_not_a_layout_instruction(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="The pages lie open on the desk.")
    state.characters = [CharacterAsset(name="Mara", role="writer", l1_prompt="a writer")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="writer",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="pages",
            timeline="present",
            shape_hint="inset",
            characters=["Mara"],
            action="the thick pages inside fill the frame",
            source_beat="The pages lie open on the desk.",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert "fill the frame" in prompt
    assert "fill the," not in prompt


def test_the_drawn_action_follows_the_source_beat_and_caption(tmp_path):
    source = (
        "After the trip Mara returns that morning and buys a paper at the station. "
        "The servant brings tea and Mara sits in the study armchair."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="writer", l1_prompt="a writer")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="writer",
            stage_faces={"adult": "a calm face"},
        )
    }
    caption = "After the trip Mara returns that morning and buys a paper at the station."
    state.pages = _page(
        PagePanelSpec(
            panel_id="return",
            timeline="present",
            characters=["Mara"],
            action="Mara sits in the study armchair while the servant brings tea.",
            caption=caption,
            source_beat=caption,
            setting_ref="a quiet study",
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert "buys a paper" in prompt
    assert "station" in prompt
    assert "study armchair" not in prompt.lower()
    assert "brings tea" not in prompt.lower()
    assert spec.caption == caption


def test_an_unstated_garment_is_not_added_for_a_person_the_source_only_describes(tmp_path):
    source = "The short grey-haired servant opened the door with a serious face."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nils", role="servant", l1_prompt="a servant")]
    state.bible = {
        "Nils": BibleCharacter(
            name="Nils",
            gender="male",
            role="servant",
            stage_faces={"adult": "a serious grey-haired face"},
            outfit_lock="a neat butler uniform",
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="door",
            timeline="present",
            characters=["Nils"],
            action="Nils in a neat butler uniform opens the door",
            source_beat="The short grey-haired servant opened the door with a serious face.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nils": _person(
            "Nils",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Nils (male, extra)",
            outfit="a neat butler uniform",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "uniform" not in (cast["Nils"].outfit or "").lower()
    assert "uniform" not in prompt.lower()
    assert "opens the door" in prompt


def test_a_liminal_panel_keeps_the_childhood_age_on_every_path(tmp_path):
    source = (
        "Today Mara waits at the station in a grey coat. "
        "When I was 9 years old, I gripped the patched smock."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face", "adult": "a grown woman"},
            stage_outfits={
                "teen@past": "a patched smock",
                "adult@present": "a grey coat",
            },
            stage_evidence={"outfit": {"teen@past": "patched smock", "adult@present": "grey coat"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="memory",
            timeline="liminal",
            characters=["Mara"],
            action="A small hand grips the cloth.",
            source_beat="When I was 9 years old, I gripped the patched smock.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {"Mara": _person("Mara", timeline="liminal", stage="teen", age=None, outfit="")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert cast["Mara"].stage == "child"
        assert cast["Mara"].age == 9
        assert "patched smock" in cast["Mara"].outfit
        assert "grey coat" not in cast["Mara"].outfit.lower()
    assert "patched smock" in prompt
    assert "grey coat" not in prompt.lower()


def test_a_saved_outfit_differs_from_the_bible_only_by_punctuation(tmp_path):
    source = (
        "Years ago at the first meeting Nia wore a brisk linen outfit. "
        "\n\nToday Nia sits with the paper."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nia", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Nia": BibleCharacter(
            name="Nia",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a calm face"},
            stage_outfits={
                "adult@present": (
                    "a brisk linen outfit; a scholarly wardrobe for the private study"
                )
            },
            stage_evidence={"outfit": {"adult@present": "brisk linen outfit"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="paper",
            timeline="present",
            characters=["Nia"],
            action="Nia sits with the paper.",
            caption="Today Nia sits with the paper.",
            source_beat="",
            setting_ref="a quiet room",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nia": _person(
            "Nia",
            timeline="present",
            stage="adult",
            age=40,
            outfit="a brisk linen outfit, a scholarly wardrobe for the private study",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "linen" not in (cast["Nia"].outfit or "").lower()
        assert "study" not in (cast["Nia"].outfit or "").lower()
        assert "wardrobe" not in (cast["Nia"].outfit or "").lower()
    lowered = prompt.lower()
    assert "linen" not in lowered
    assert "wardrobe" not in lowered
    assert "study" not in lowered


def test_an_outfit_lock_with_empty_stage_outfits_drops_other_time_evidence(tmp_path):
    source = (
        "Years ago at the first meeting Nia wore a brisk linen outfit. "
        "\n\nToday Nia sits with the paper."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nia", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Nia": BibleCharacter(
            name="Nia",
            gender="female",
            role="clerk",
            stage_faces={"adult": "a calm face"},
            outfit_lock="a mustard vest over a white shirt with brown trousers",
            stage_outfits={},
            stage_evidence={"outfit": {"adult@present": "brisk linen outfit"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="paper",
            timeline="present",
            characters=["Nia"],
            action="Nia sits with the paper.",
            caption="Today Nia sits with the paper.",
            source_beat="",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nia": _person(
            "Nia",
            timeline="present",
            stage="adult",
            age=40,
            outfit="a mustard vest over a white shirt with brown trousers",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "mustard" not in (cast["Nia"].outfit or "").lower()
        assert "vest" not in (cast["Nia"].outfit or "").lower()
    assert "mustard" not in prompt.lower()
    assert "vest" not in prompt.lower()


def test_a_lock_the_source_does_not_state_is_not_stored(tmp_path):
    source = "Nils opens the door."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nils", role="servant", l1_prompt="a servant")]
    state.bible = {
        "Nils": BibleCharacter(
            name="Nils",
            gender="male",
            role="servant",
            outfit_lock="a navy jacket over a white shirt and dark trousers",
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="door",
            timeline="present",
            characters=["Nils"],
            action="Nils opens the door.",
            source_beat="Nils opens the door.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nils": _person(
            "Nils",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Nils (male, extra)",
            outfit="a navy jacket over a white shirt and dark trousers",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert not cast["Nils"].outfit
    assert "jacket" not in prompt.lower()
    assert spec.shot_decision.evidence["Nils"]["outfit"] == "unspecified"


def test_build_and_demeanor_are_not_stored_as_the_face(tmp_path):
    source = "The short attendant stood in the doorway, manner grave, and opened the latch."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nils", role="servant", l1_prompt="a servant")]
    state.bible = {
        "Nils": BibleCharacter(
            name="Nils",
            gender="male",
            role="servant",
            stage_faces={"adult": "manner grave, short stature"},
            stage_evidence={"face": {"adult": "manner grave"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="door",
            timeline="present",
            characters=["Nils"],
            action="Nils opens the latch.",
            source_beat=(
                "The short attendant stood in the doorway, manner grave, and opened the latch."
            ),
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nils": _person(
            "Nils",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Nils (male, extra)",
            face="manner grave, short stature",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        face = (cast["Nils"].face or "").lower()
        assert "grave" not in face
        assert "stature" not in face
        assert "manner" not in face
    assert "grave" not in prompt.lower()
    assert spec.shot_decision.evidence["Nils"]["face"] == "unspecified"


def test_hair_in_another_paragraph_of_the_same_scene_is_kept(tmp_path):
    source = "His hair was grey.\n\nNils opened the latch."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nils", role="servant", l1_prompt="a servant")]
    state.bible = {
        "Nils": BibleCharacter(
            name="Nils",
            gender="male",
            role="servant",
            stage_faces={"adult": "a calm face"},
            stage_hair={"adult": "grey hair"},
            stage_evidence={"hair": {"adult": "hair was grey"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="latch",
            timeline="present",
            characters=["Nils"],
            action="Nils opens the latch.",
            source_beat="Nils opened the latch.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nils": _person(
            "Nils",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Nils (male, extra)",
            hair="grey hair",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "grey" in (cast["Nils"].hair or "").lower()
    assert "grey" in prompt.lower()


def test_a_later_face_whose_evidence_does_not_describe_it_is_not_kept(tmp_path):
    source = (
        "Years ago she sat beside that bed. "
        "The next year she entered the hall bright-eyed and rouged. "
        "Today she is grief-worn."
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
                "adult@present": "grief-worn hollow cheeks",
            },
            stage_evidence={
                "face": {
                    "adult@past": "she sat beside that bed",
                    "adult@present": "Today she is grief-worn",
                }
            },
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bed",
            timeline="past",
            characters=["Mara"],
            action="Mara sits beside the bed.",
            source_beat="Years ago she sat beside that bed.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Mara": _person(
            "Mara",
            stage="adult",
            timeline="past",
            face="bright-eyed and rouged, a slender figure",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        face = (cast["Mara"].face or "").lower()
        assert "bright-eyed" not in face
        assert "rouged" not in face
        assert "grief-worn" not in face
    lowered = prompt.lower()
    assert "bright-eyed" not in lowered
    assert "grief-worn" not in lowered


def test_a_wearing_phrase_does_not_absorb_the_following_action(tmp_path):
    source = "She wore a thin shift and lay on the cold floor until morning."
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="writer", l1_prompt="a writer")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="writer",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="floor",
            timeline="past",
            characters=["Mara"],
            action="Mara lies on the floor.",
            source_beat="She wore a thin shift and lay on the cold floor until morning.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {"Mara": _person("Mara", stage="adult", timeline="past", outfit="")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        outfit = (cast["Mara"].outfit or "").lower()
        assert "thin shift" in outfit
        assert "lay" not in outfit
        assert "floor" not in outfit
    assert "thin shift" in prompt.lower()
    assert "lay on the cold floor" not in prompt.lower() or "lies on the floor" in prompt.lower()


def test_a_bible_outfit_that_joins_a_later_garment_keeps_only_this_scene(tmp_path):
    source = "我九岁时穿着一件旧罩衣。我站在门口。后来我在过道里又换了另一件衣服。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    joined = "a patched smock; later a thin home dress for waiting in the cold hallway"
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face"},
            stage_outfits={"child@past": joined},
            stage_evidence={"outfit": {"child@past": "旧罩衣"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="door",
            timeline="past",
            characters=["Mara"],
            action="Mara stands by the door.",
            source_beat="我站在门口。",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {"Mara": _person("Mara", stage="child", age=9, timeline="past", outfit=joined)}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        outfit = cast["Mara"].outfit or ""
        assert "later" not in outfit.lower()
        assert "home dress" not in outfit.lower()
        assert not outfit.lower().rstrip().endswith(" for")
        assert outfit
    assert "home dress" not in prompt.lower()
    assert " for waiting" not in prompt.lower()


def test_a_paraphrase_of_this_scenes_clothing_stays_in_the_action(tmp_path):
    source = "她抓住那件旧罩衣的边缘，补丁在左侧。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mara", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="runner",
            stage_faces={"child": "a round face"},
            stage_outfits={"child@past": "一件旧罩衣"},
            stage_evidence={"outfit": {"child@past": "旧罩衣"}},
        )
    }
    action = (
        "gripping the edge of the school uniform, knuckles white, "
        "the square patch on the dress's left side"
    )
    state.pages = _page(
        PagePanelSpec(
            panel_id="patch",
            timeline="past",
            characters=["Mara"],
            action=action,
            source_beat="她抓住那件旧罩衣的边缘，补丁在左侧。",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {"Mara": _person("Mara", stage="child", age=9, timeline="past", outfit="一件旧罩衣")}

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)
    forbidden = " ".join(_forbidden_outfit_phrases(state, spec.resolved_cast, spec)).lower()

    for cast in (fresh, keep, prod):
        assert "罩衣" in (cast["Mara"].outfit or "")
    assert "school uniform" in prompt
    assert "the dress" in prompt
    assert "knuckles white" in prompt
    assert "edge of," not in prompt
    assert "'s left" not in prompt or "dress's left" in prompt
    assert "school uniform" not in forbidden
    assert "dress" not in forbidden.split()


def test_this_scenes_shirt_stays_in_the_action_and_off_the_forbidden_list(tmp_path):
    source = (
        "Years ago the boy lay on the narrow bed. "
        "His hands were folded on his plain shirt, and four candles burned. "
        "He now had nothing except a small shirt."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [
        CharacterAsset(name="Mara", role="mother", l1_prompt="a mother"),
        CharacterAsset(name="Timo", role="son", l1_prompt="a son"),
    ]
    state.bible = {
        "Mara": BibleCharacter(
            name="Mara",
            gender="female",
            role="mother",
            stage_faces={"adult": "a tired woman"},
        ),
        "Timo": BibleCharacter(
            name="Timo",
            gender="male",
            role="son",
            stage_faces={"child": "a small boy"},
            stage_evidence={"outfit": {"child@past": "plain shirt"}},
        ),
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bed",
            timeline="past",
            characters=["Mara", "Timo"],
            action="a boy in a white shirt lies on the bed",
            source_beat="His hands were folded on his plain shirt, and four candles burned.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Timo": _person(
            "Timo",
            stage="child",
            age=8,
            timeline="past",
            gender="male",
            identity="identity: Timo (male, extra)",
            outfit="",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "shirt" in (cast["Timo"].outfit or "").lower()
    forbidden = " ".join(_forbidden_outfit_phrases(state, prod, spec)).lower()
    assert "shirt" not in forbidden
    assert "white shirt" in prompt.lower()
    assert "a boy in" in prompt.lower()


def test_a_redraw_note_cannot_replace_the_resolved_age_or_outfit(tmp_path):
    source = (
        "Years ago Nia wore a brisk linen outfit. "
        "Nia is 40 years old. Today Nia sits at the desk and writes a letter."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nia", role="writer", l1_prompt="a writer")]
    state.bible = {
        "Nia": BibleCharacter(
            name="Nia",
            gender="female",
            role="writer",
            stage_faces={"adult": "a calm face"},
            stage_outfits={"adult@present": "a slate collar blouse"},
            stage_evidence={"outfit": {"adult@present": "brisk linen outfit"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="desk",
            timeline="present",
            characters=["Nia"],
            action="Nia sits at the desk and writes.",
            source_beat="Today Nia sits at the desk and writes a letter.",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Nia": _person(
            "Nia",
            timeline="present",
            stage="adult",
            age=40,
            outfit="",
        )
    }
    note = (
        "the young writer, age ~13-15, in a slate collar blouse. "
        "Ensure the outfit matches the Visual Bible row"
    )

    fresh, keep, prod, _prompt = _three_modes(state, spec, saved)
    spec.resolved_cast = {name: person.model_copy(deep=True) for name, person in saved.items()}
    prompt = panel_prompt(state, spec, note)

    for cast in (fresh, keep, prod):
        assert cast["Nia"].stage == "adult"
        assert cast["Nia"].age == 40
        assert "blouse" not in (cast["Nia"].outfit or "").lower()
    assert "13" not in prompt
    assert "15" not in prompt
    assert "blouse" not in prompt.lower()
    assert "visual bible" not in prompt.lower()
    assert "young writer" not in prompt.lower()
    young = _enforce_locked_verdicts(
        PanelReview(
            consistent=True,
            note="Nia appears about 13 to 15 and wears a slate collar blouse.",
            visible_people=[{"name": "Nia", "apparent_stage": "teen", "apparent_age": "13 to 15"}],
        ),
        state,
        spec,
        prompt,
    )
    assert young.redraw and not young.consistent
    adult = _enforce_locked_verdicts(
        PanelReview(
            consistent=True,
            note="Nia looks adult rather than about 13 to 15.",
            visible_action="Nia sits at the desk and writes.",
            visible_people=[
                {
                    "name": "Nia",
                    "apparent_stage": "adult",
                    "apparent_age": "40",
                    "action": "Nia sits at the desk and writes.",
                }
            ],
        ),
        state,
        spec,
        prompt,
    )
    assert adult.consistent and not adult.redraw


def test_an_english_action_of_a_different_place_is_not_drawn_over_another_language(tmp_path):
    source = "郊游结束的这天清晨他回到城里，在车站买了一份报纸。后来他靠在郊区的书房扶手椅里喝茶。"
    beat = "郊游结束的这天清晨他回到城里，在车站买了一份报纸。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Nia", role="writer", l1_prompt="a writer")]
    state.bible = {
        "Nia": BibleCharacter(
            name="Nia",
            gender="female",
            role="writer",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="return",
            timeline="present",
            characters=["Nia"],
            action="Nia leans back in an armchair in the suburban study.",
            caption=beat,
            source_beat=beat,
        ),
        PagePanelSpec(
            panel_id="same",
            timeline="present",
            characters=["Nia"],
            action="Nia returns that morning and buys a paper at the station.",
            caption=beat,
            source_beat=beat,
        ),
    )
    wrong, same = state.pages.pages[0].panels

    wrong_prompt = panel_prompt(state, wrong)
    same.resolved_cast = None
    same_prompt = panel_prompt(state, same)

    # The English sentence is not the wording of either Chinese sentence.
    # Lack of overlap does not paste the station sentence over the armchair.
    assert wrong.shot_decision.action == "Nia leans back in an armchair in the suburban study."
    assert "车站" not in wrong.shot_decision.action
    assert "armchair" in wrong_prompt.lower()
    assert "station" in same_prompt.lower()
    assert "buys a paper" in same_prompt.lower()
    assert same.caption == beat
    assert same.shot_decision.action == "Nia returns that morning and buys a paper at the station."


def test_prod_restores_a_depicted_person_missing_from_the_saved_cast(tmp_path):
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
    saved = {
        "Timo": _person(
            "Timo",
            stage="child",
            timeline="past",
            gender="male",
            identity="identity: Timo (male, extra)",
            focus="fingers",
            depicted_role="child",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "Mara" in cast
        assert "Timo" in cast
    assert "Mara" in prompt
    assert "Timo" in prompt


def test_an_english_action_of_a_later_room_follows_the_chinese_beat(tmp_path):
    source = "她在桥上停住，望着河水。后来她走进客栈的院子。"
    beat = "她在桥上停住，望着河水。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Lina", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Lina": BibleCharacter(
            name="Lina",
            gender="female",
            role="courier",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bridge",
            timeline="present",
            characters=["Lina"],
            action="She walks into the tavern courtyard.",
            caption=beat,
            source_beat=beat,
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    # "walks into the tavern courtyard" is not the wording of either sentence.
    # The bridge sentence stays the moment. It is not pasted over the action.
    assert spec.shot_decision.action == "She walks into the tavern courtyard."
    assert "走进" not in spec.shot_decision.action
    assert "tavern" in prompt.lower()
    assert "courtyard" in prompt.lower()
    assert spec.caption == beat
    assert spec.shot_decision.source_beat == beat


def test_an_english_paraphrase_of_the_same_chinese_moment_stays(tmp_path):
    source = "她在桥上停住，望着河水。后来她走进客栈的院子。"
    beat = "她在桥上停住，望着河水。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Lina", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Lina": BibleCharacter(
            name="Lina",
            gender="female",
            role="courier",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bridge",
            timeline="present",
            characters=["Lina"],
            action="She stops on the bridge and looks at the river.",
            caption=beat,
            source_beat=beat,
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert "bridge" in prompt.lower()
    assert "river" in prompt.lower()
    assert "tavern" not in prompt.lower()
    assert "courtyard" not in prompt.lower()
    assert spec.caption == beat


def test_a_later_place_follows_the_beat_when_only_that_place_is_accounted_for(tmp_path):
    source = "她在桥上停住，望着河水。后来她坐进马车里。"
    beat = "她在桥上停住，望着河水。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Lina", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Lina": BibleCharacter(
            name="Lina",
            gender="female",
            role="courier",
            stage_faces={"adult": "a calm face"},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="bridge",
            timeline="present",
            characters=["Lina"],
            action="She rides in the closed carriage.",
            caption=beat,
            source_beat=beat,
        )
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    # "rides in the closed carriage" shares no wording with either sentence.
    # The action stays. The bridge sentence is not pasted in its place.
    assert spec.shot_decision.action == "She rides in the closed carriage."
    assert "马车" not in spec.shot_decision.action
    assert "carriage" in prompt.lower()
    assert spec.caption == beat
    assert spec.shot_decision.source_beat == beat


def test_movement_is_not_stored_as_the_face(tmp_path):
    source = "他说话慢，气喘得厉害。\n\n他推开院门走进来。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Ren", role="courier", l1_prompt="a courier")]
    face = "breathing in short gasps, unsteady on his feet"
    state.bible = {
        "Ren": BibleCharacter(
            name="Ren",
            gender="male",
            role="courier",
            stage_faces={"adult": face},
            stage_evidence={"face": {"adult": "气喘得厉害"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="present",
            characters=["Ren"],
            action="Ren pushes the courtyard gate.",
            source_beat="他推开院门走进来。",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Ren": _person(
            "Ren",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Ren (male, extra)",
            face=face,
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        face = (cast["Ren"].face or "").lower()
        assert "gasps" not in face
        assert "unsteady" not in face
    assert "gasps" not in prompt.lower()
    assert spec.shot_decision.evidence["Ren"]["face"] == "unspecified"


def test_hair_stated_in_another_paragraph_of_this_scene_is_kept(tmp_path):
    source = "他鬓角已经花白。\n\n他推开院门走进来。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Ren", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Ren": BibleCharacter(
            name="Ren",
            gender="male",
            role="courier",
            stage_faces={"adult": "a lined face"},
            stage_hair={"adult": "鬓角花白"},
            stage_evidence={"hair": {"adult": "鬓角已经花白"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="present",
            characters=["Ren"],
            action="Ren pushes the courtyard gate.",
            source_beat="他推开院门走进来。",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Ren": _person(
            "Ren",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Ren (male, extra)",
            hair="鬓角花白",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        hair = cast["Ren"].hair or ""
        assert "鬓角" in hair or "temple" in hair.casefold() or "gray" in hair.casefold()
    assert "鬓角" not in prompt
    lowered = prompt.casefold()
    assert "temple" in lowered or "graying" in lowered or "gray" in lowered


def test_a_later_face_whose_evidence_is_only_an_action_is_not_kept(tmp_path):
    source = "他推开院门走进来。他在渡口撑船。"
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Ren", role="courier", l1_prompt="a courier")]
    state.bible = {
        "Ren": BibleCharacter(
            name="Ren",
            gender="male",
            role="courier",
            stage_faces={"adult": "目光灼灼"},
            stage_evidence={"face": {"adult": "他在渡口撑船"}},
        )
    }
    state.pages = _page(
        PagePanelSpec(
            panel_id="gate",
            timeline="present",
            characters=["Ren"],
            action="Ren pushes the courtyard gate.",
            source_beat="他推开院门走进来。",
        )
    )
    spec = state.pages.pages[0].panels[0]
    saved = {
        "Ren": _person(
            "Ren",
            timeline="present",
            stage="adult",
            gender="male",
            identity="identity: Ren (male, extra)",
            face="目光灼灼",
        )
    }

    fresh, keep, prod, prompt = _three_modes(state, spec, saved)

    for cast in (fresh, keep, prod):
        assert "目光" not in (cast["Ren"].face or "")
    assert "目光" not in prompt
