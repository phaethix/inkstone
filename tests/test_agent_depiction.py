"""The source shot, visible inventory and composed lettering must agree."""

import asyncio

import pytest
from PIL import Image, ImageChops

from core.agent.loop import _normalized_turn
from core.agent.panel_review import prompt_conflicts
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.tools import (
    PanelReview,
    _apply_recon_stages,
    _enforce_locked_verdicts,
    _letter_pages,
    _render,
    _review,
    panel_prompt,
)
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
)
from tests.test_agent_production import FakeImage


def _scene(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        image_budget=4,
        source_text="Moonlight crosses the sleeping face of Niko, her son.",
        bible={
            "Uma": BibleCharacter(
                name="Uma",
                gender="female",
                role="mother",
                stage_faces={"adult": "deep lines", "child": "pale eyes"},
            ),
            "Niko": BibleCharacter(
                name="Niko",
                gender="male",
                role="son",
                stage_faces={"child": "round cheeks", "adult": "a long beard"},
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="moon",
        timeline="past",
        characters=["Uma"],
        action="Moonlight crosses a sleeping face.",
        lettering_notes="Place the sound away from the boy’s cheeks.",
    )
    state.pages = ComicPagePlanSet(
        unit_id="unit", pages=[ComicPagePlan(page_id="pg", panels=[spec])]
    )
    return state, spec


@pytest.mark.parametrize("notes", [True, False])
def test_depicted_owner_replaces_listed_adult(tmp_path, notes):
    state, spec = _scene(tmp_path)
    if not notes:
        spec.lettering_notes = ""
    prompt = panel_prompt(state, spec, "her serene face, hide the boy")
    if not notes:
        # The action paraphrases the source sentence and shares words with it.
        # Those words do not choose Niko or replace the listed person.
        assert set(spec.resolved_cast) == {"Uma"}
        assert "Niko" not in prompt
        return
    assert set(spec.resolved_cast) == {"Niko"}
    assert spec.resolved_cast["Niko"].stage == "child"
    assert spec.resolved_cast["Niko"].focus
    # The child face on the card is not in this sentence, so it is not stored.
    assert "round cheeks" not in prompt
    assert not any(token in prompt for token in ("Uma", "her serene", "hide the boy", "beard"))
    assert not spec.staged_roles


def test_unmatched_partial_subject_is_a_person(tmp_path):
    state, spec = _scene(tmp_path)
    state.source_text = ""
    del state.bible["Niko"]
    spec.action = "Only the boy’s small hand holds the rope."
    spec.lettering_notes = ""
    prompt = panel_prompt(state, spec)
    assert list(spec.resolved_cast) == ["boy"]
    assert spec.resolved_cast["boy"].stage == "child"
    assert spec.resolved_cast["boy"].focus == "hand"
    assert "Uma" not in prompt and "deep lines" not in prompt
    assert "small hand holds the rope" in prompt


@pytest.mark.parametrize("detail", ["She waves.", "Her face is not shown."])
def test_missing_person_resolved_even_when_partially_visible(tmp_path, detail):
    state, spec = _scene(tmp_path)
    state.bible["Sela"] = BibleCharacter(
        name="Sela",
        gender="female",
        role="dancer",
        stage_hair={"child": "twin braids", "adult": "cropped curls"},
    )
    spec.lettering_notes = ""
    spec.action = "Uma’s face fills the frame as she waves to the 11-year-old girl. " + detail
    prompt = panel_prompt(state, spec)
    assert set(spec.resolved_cast) == {"Uma", "Sela"}
    assert spec.resolved_cast["Sela"].stage == "child"
    assert spec.resolved_cast["Sela"].age == 11
    assert spec.resolved_cast["Uma"].stage == "adult"
    assert not spec.staged_roles
    # Neither braid lock is stated for this moment. The later hair stays out.
    assert "twin braids" not in prompt and "cropped curls" not in prompt


def test_past_appearance_uses_source_instead_of_later_locks(tmp_path):
    state, _spec = _scene(tmp_path)
    state.source_text = (
        "Years ago, Uma had bright hazel eyes and curly black hair and wore a blue cape. "
        "Today Uma waits beside the stream."
    )
    row = state.bible["Uma"]
    row.stage_faces = {"adult@present": "lined brow"}
    row.stage_hair = {"adult@present": "white hair"}
    row.stage_outfits = {"adult@present": "a blue cape"}
    past = PagePanelSpec(panel_id="river", timeline="past", characters=["Uma"], action="Uma waits.")
    prompt = panel_prompt(state, past)
    for fact in ("bright hazel eyes", "curly black hair", "blue cape"):
        assert fact in prompt
    assert "lined brow" not in prompt and "white hair" not in prompt
    now = PagePanelSpec(panel_id="river2", timeline="present", characters=["Uma"])
    assert "blue cape" not in panel_prompt(state, now)


def test_translated_outfit_follows_its_source_quote(tmp_path):
    state, _spec = _scene(tmp_path)
    state.source_text = "当年，阿葵身穿靛青斗篷。如今，阿葵靠在栏杆上。"
    state.bible["Uma"].aliases = ["阿葵"]
    quote = "靛青斗篷"
    canon = CharacterCanon(
        canonical_name="Uma",
        stages=[
            {
                "stage": "adult",
                "timeline": "present",
                "outfit_lock": "indigo cloak",
                "appearance": {
                    "appearance_evidence": [
                        {
                            "field": "outfit_top",
                            "quote": quote,
                            "offset": state.source_text.index(quote),
                        }
                    ]
                },
            }
        ],
    )
    _apply_recon_stages(state, [canon])
    for when in ("present", "past"):
        spec = PagePanelSpec(panel_id=when, timeline=when, characters=["Uma"])
        assert ("indigo cloak" in panel_prompt(state, spec)) == (when == "past")


def test_two_named_people_do_not_share_outfits_in_one_source_sentence(tmp_path):
    state, _spec = _scene(tmp_path)
    state.source_text = "Back then Uma wore a plum coat while Niko wore a wool cap."
    spec = PagePanelSpec(panel_id="dock", timeline="past", characters=["Uma", "Niko@child"])
    panel_prompt(state, spec)
    assert spec.resolved_cast["Uma"].outfit == "a plum coat"
    assert spec.resolved_cast["Niko"].outfit == "a wool cap"


def test_matching_age_cannot_excuse_another_named_child(tmp_path):
    state, spec = _scene(tmp_path)
    state.bible["Finn"] = BibleCharacter(name="Finn", gender="male", role="schoolboy")
    prompt = panel_prompt(state, spec)
    assert set(spec.resolved_cast) == {"Niko"}
    keep = PanelReview(consistent=True, note="Finn is the visible boy.")
    assert _enforce_locked_verdicts(keep, state, spec, prompt).redraw
    accurate = PanelReview(consistent=True, note="Niko appears as a child.")
    assert _enforce_locked_verdicts(accurate, state, spec, "Portrait of an adult woman").redraw


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"note": "Matches."},
        {"note": "A standing adult woman is visible."},
        {"visible_people": [{"name": "Uma", "apparent_stage": "child"}]},
        {"visible_people": [{"name": "Niko", "apparent_stage": "adult"}]},
        {
            "visible_people": [
                {"name": "Niko", "apparent_stage": "child", "action": "standing full length"}
            ]
        },
        {"note": "Niko appears as a child.", "action_consistent": False},
    ],
)
def test_false_keep_rejected(tmp_path, payload):
    state, spec = _scene(tmp_path)
    prompt = panel_prompt(state, spec)
    result = _enforce_locked_verdicts(PanelReview(consistent=True, **payload), state, spec, prompt)
    assert result.redraw and not result.consistent


def test_wrong_saved_cast_is_corrected_for_next_draw(tmp_path):
    state, spec = _scene(tmp_path)
    spec.resolved_cast = {
        "Uma": PanelPerson(timeline="past", stage="adult", identity="identity: Uma")
    }
    spec.staged_roles = ["boy"]
    prompt = panel_prompt(state, spec)
    result = _enforce_locked_verdicts(
        PanelReview(consistent=True, note="Uma looks adult"), state, spec, prompt
    )
    assert result.redraw and set(spec.resolved_cast) == {"Niko"} and not spec.staged_roles
    assert "Uma" not in panel_prompt(state, spec)
    correct = PanelReview(consistent=True, note="Niko appears as a child")
    assert _enforce_locked_verdicts(correct, state, spec, prompt).redraw


@pytest.mark.parametrize("confirmed", [True, False])
def test_missing_inventory_gets_one_retry(tmp_path, confirmed):
    state, spec = _scene(tmp_path)
    asyncio.run(_render(state, FakeImage(), spec.panel_id, "", redraw=False))

    class Reviewer:
        calls = 0

        async def chat_function_call(self, messages, tools, choice):
            self.calls += 1
            if self.calls == 2 and confirmed:
                return {
                    "consistent": True,
                    "visible_action": "Moonlight crosses a sleeping face.",
                    "visible_people": [
                        {
                            "name": "Niko",
                            "apparent_stage": "child",
                            "action": "Moonlight crosses a sleeping face.",
                        }
                    ],
                }
            return {"consistent": True}

    reviewer = Reviewer()
    asyncio.run(_review(state, reviewer, spec.panel_id))
    assert reviewer.calls == 2
    assert state.panel(spec.panel_id).consistent is confirmed
    assert state.panel(spec.panel_id).redraw_requested is not confirmed


def test_schema_placeholder_only_recovers_one_production_action():
    recovered = _normalized_turn(
        "function_name",
        {"action": "function_name", "parameter_name": "render_panel", "panel_id": "pg"},
    )
    assert recovered.tool == "render_panel" and recovered.decision.panel_id == "pg"
    for name, args in [
        ("function_name", {"action": "review_panel", "parameter_name": "render_panel"}),
        ("function_name", {"action": "function_name"}),
        ("function_name", {"note": "render_panel"}),
        ("", {"action": "render_panel"}),
        ("made_up", {"action": "render_panel"}),
    ]:
        assert _normalized_turn(name, args).refused


@pytest.mark.parametrize(
    "kind,index,anchor",
    [("dialogue", 0, 0.14), ("sfx", 1, 0.78), ("sfx", 1, 0.4), ("dialogue", 0, 0.85)],
)
def test_agent_lettering_uses_owner_and_planned_anchor(tmp_path, kind, index, anchor):
    state = AgentState(out_dir=str(tmp_path), source_text="The bridge shook. Crack!")
    panels = [PagePanelSpec(panel_id=key) for key in ("top", "bottom")]
    setattr(panels[index], kind, "Crack!" if kind == "sfx" else "The bridge shook.")
    page = ComicPagePlan(
        page_id="pg",
        panels=panels,
        lettering_boxes=[
            {
                "kind": kind,
                "panel_id": panels[index].panel_id,
                "x": 0.35,
                "y": anchor - 0.05,
                "w": 0.3,
                "h": 0.1,
            }
        ],
    )
    state.pages = ComicPagePlanSet(unit_id="unit", pages=[page])
    for spec in panels:
        path = tmp_path / f"{spec.panel_id}.png"
        Image.new("RGB", (100, 100), "navy").save(path)
        state.panels.append(PanelArt(panel_id=spec.panel_id, page_id="pg", path=str(path)))
    _letter_pages(state)
    result = state.lettering[0]
    with Image.open(result.blank_path) as blank, Image.open(result.lettered_path) as lettered:
        left, top, right, bottom = ImageChops.difference(blank, lettered).getbbox()
        assert 0 < left < right < blank.width
        assert (
            index / 2 + 0.02 < top / blank.height < bottom / blank.height < (index + 1) / 2 - 0.02
        )
        if index / 2 < anchor < (index + 1) / 2:
            assert abs((top + bottom) / 2 / blank.height - anchor) < 0.02


def _locked_appearance_state(tmp_path, *, source: str = "Mira waits by the window.") -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mira", role="clerk", l1_prompt="a clerk")]
    state.bible = {
        "Mira": BibleCharacter(
            name="Mira",
            gender="female",
            role="clerk",
            face_lock="hazel eyes and a sharp chin",
            hair_lock="black hair in a bun",
            outfit_lock="a green coat",
            stage_evidence={
                "face": {"adult@present": "a quote absent from the source"},
                "hair": {"adult@present": "another quote absent from the source"},
                "outfit": {"adult@present": "a third quote absent from the source"},
            },
        )
    }
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[
                    PagePanelSpec(
                        panel_id="p",
                        timeline="present",
                        characters=["Mira"],
                        action="Mira waits by the window.",
                    )
                ],
            )
        ],
    )
    return state


def test_a_lock_with_no_source_sentence_is_not_stored(tmp_path):
    state = _locked_appearance_state(tmp_path)
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)
    person = spec.resolved_cast["Mira"]
    evidence = spec.shot_decision.evidence["Mira"]

    assert person.face == ""
    assert person.hair == ""
    assert person.outfit == ""
    assert evidence == {"face": "unspecified", "hair": "unspecified", "outfit": "unspecified"}
    assert "hazel eyes" not in prompt
    assert "black hair" not in prompt
    assert "green coat" not in prompt


def test_a_lock_whose_source_quote_is_only_past_is_not_used_now(tmp_path):
    state = _locked_appearance_state(
        tmp_path,
        source="Years ago Mira wore a green coat. Today Mira sits quietly.",
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert "a green coat" not in prompt


def test_an_age_in_a_character_label_is_not_a_panel_age_conflict():
    cast = {
        "9-Year-Old Apprentice": PanelPerson(
            timeline="present",
            stage="teen",
            identity="identity: 9-Year-Old Apprentice (female, child)",
        )
    }
    prompt = (
        "ink. identity: 9-Year-Old Apprentice (female, child); "
        "timeline: present; stage: teen. the only people in the image are: "
        "9-Year-Old Apprentice."
    )

    assert prompt_conflicts(prompt, cast) == []


def test_a_body_only_panel_does_not_need_a_visible_age(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="The corridor is dark.")
    state.characters = [CharacterAsset(name="Mira", role="dancer", l1_prompt="a dancer")]
    state.bible = {
        "Mira": BibleCharacter(
            name="Mira",
            gender="female",
            role="dancer",
            face_lock="a dancer's face",
            stage_faces={"teen": "a dancer's face"},
        )
    }
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[
                    PagePanelSpec(
                        panel_id="feet",
                        timeline="past",
                        characters=["Mira"],
                        action=(
                            "Her two feet press the cold tiles; her hands are flat beside her."
                        ),
                    )
                ],
            )
        ],
    )
    spec = state.pages.pages[0].panels[0]
    prompt = panel_prompt(state, spec)
    review = PanelReview(
        consistent=True,
        visible_people=[{"name": "Mira", "action": "bare feet and hands on the floor"}],
    )

    result = _enforce_locked_verdicts(review, state, spec, prompt)

    assert not result.redraw
    assert result.consistent is True


def test_a_redraw_note_cannot_reinsert_another_scenes_age(tmp_path):
    state = _locked_appearance_state(tmp_path)
    state.bible["Mira"].stage_faces = {"adult": "a sharp chin"}
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(
        state,
        spec,
        "show her as a 9-year-old child, keep the face and the coat",
    )

    assert "9-year-old" not in prompt
    assert "keep the face" in prompt


def test_a_panel_uses_the_first_person_age_near_its_source_beat(tmp_path):
    source = (
        "When I was 9 years old, I stood at the gate. "
        "Later, when I was 15 years old, I waited by the door."
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    state.characters = [CharacterAsset(name="Mira", role="runner", l1_prompt="a runner")]
    state.bible = {
        "Mira": BibleCharacter(
            name="Mira",
            gender="female",
            role="runner",
            stage_faces={"child": "a child", "teen": "a teenager", "adult": "an adult"},
        )
    }
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[
                    PagePanelSpec(
                        panel_id="gate",
                        timeline="past",
                        characters=["Mira"],
                        action="Mira waits at the gate.",
                        source_beat="I stood at the gate.",
                    ),
                    PagePanelSpec(
                        panel_id="door",
                        timeline="past",
                        characters=["Mira"],
                        action="Mira waits by the door.",
                        source_beat="I waited by the door.",
                    ),
                ],
            )
        ],
    )

    first = state.pages.pages[0].panels[0]
    second = state.pages.pages[0].panels[1]
    panel_prompt(state, first)
    panel_prompt(state, second)

    assert first.resolved_cast["Mira"].stage == "child"
    assert first.resolved_cast["Mira"].age == 9
    assert second.resolved_cast["Mira"].stage == "teen"
    assert second.resolved_cast["Mira"].age == 15


def test_an_age_in_a_name_is_not_used_as_the_visual_label(tmp_path):
    state = AgentState(out_dir=str(tmp_path), source_text="The gate is blue.")
    state.characters = [
        CharacterAsset(name="13-Year-Old Apprentice", role="apprentice", l1_prompt="a youth")
    ]
    state.bible = {
        "13-Year-Old Apprentice": BibleCharacter(
            name="13-Year-Old Apprentice",
            gender="female",
            role="apprentice",
            stage_faces={"teen": "a teenager"},
        )
    }
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[
                    PagePanelSpec(
                        panel_id="gate",
                        timeline="past",
                        characters=["13-Year-Old Apprentice"],
                        action="She waits at the gate.",
                    )
                ],
            )
        ],
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)
    review = PanelReview(
        consistent=True,
        visible_action="She waits at the gate.",
        visible_people=[
            {"name": "Apprentice", "apparent_stage": "teen", "action": "She waits at the gate."}
        ],
    )

    assert "13-Year-Old" not in prompt
    assert "identity: Apprentice" in prompt
    assert not _enforce_locked_verdicts(review, state, spec, prompt).redraw


def test_a_style_prohibition_removes_the_conflicting_action_clause(tmp_path):
    state = _locked_appearance_state(tmp_path)
    state.style_guide = "manhua ink; no smoking depiction"
    spec = state.pages.pages[0].panels[0]
    spec.action = "Mira sits by the window, a thin cigarette smoke rising, holding a letter."

    prompt = panel_prompt(state, spec)

    assert "cigarette" not in prompt.lower()
    assert "smoke rising" not in prompt.lower()
    assert "holding a letter" in prompt


def test_appearance_stated_earlier_in_the_same_scene_reaches_the_panel(tmp_path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Uma had bright eyes and long braids. A door opens.",
    )
    state.characters = [CharacterAsset(name="Uma", role="dancer", l1_prompt="a dancer")]
    state.bible = {
        "Uma": BibleCharacter(
            name="Uma",
            gender="female",
            role="dancer",
            stage_evidence={
                "face": {"adult@past": "bright eyes"},
                "hair": {"adult@past": "long braids"},
            },
            stage_faces={"adult": "bright eyes"},
            stage_hair={"adult": "long braids"},
        )
    }
    state.pages = ComicPagePlanSet(
        unit_id="unit",
        pages=[
            ComicPagePlan(
                page_id="page",
                panels=[
                    PagePanelSpec(
                        panel_id="door",
                        timeline="past",
                        characters=["Uma"],
                        action="Uma waits at the door.",
                        source_beat="A door opens.",
                    )
                ],
            )
        ],
    )
    spec = state.pages.pages[0].panels[0]

    prompt = panel_prompt(state, spec)

    assert "face: bright eyes" in prompt
    assert "hair: long braids" in prompt
