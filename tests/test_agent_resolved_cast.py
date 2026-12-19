"""Panel-local age, appearance, review evidence and deferred lettering."""

import asyncio

import pytest
from PIL import Image, ImageChops

from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.agent.tools import (
    PanelReview,
    _apply_recon_stages,
    _build_bible,
    _enforce_locked_verdicts,
    _letter_pages,
    _plan_pages,
    _render,
    _review,
    panel_prompt,
)
from core.api.chat_provider import ToolCall, recover_tool_call_from_content
from core.comic.visual_bible import strip_age_phrases
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    CharacterStage,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
)
from tests.agent_responses import shot_response
from tests.test_agent_production import FakeImage


def _book(tmp_path):
    source = "In 1887, years ago, Jory wore a green riding cape. Today Jory is 52 years old."
    state = AgentState(out_dir=str(tmp_path), source_text=source, image_budget=4)
    state.chapters = [ChapterRef(index=0, text=source, read=True)]
    state.characters = [CharacterAsset(name="Lina"), CharacterAsset(name="Jory")]
    state.bible = {
        "Lina": BibleCharacter(
            name="Lina",
            gender="female",
            role="cartographer",
            face_lock="heavy lids and sharp chin",
            stage_faces={"child": "freckles", "teen": "wide eyes", "adult": "heavy lids"},
            stage_hair={"adult": "long copper curls"},
            stage_outfits={"child": "a smock", "adult": "silk shawl"},
        ),
        "Jory": BibleCharacter(
            name="Jory",
            gender="male",
            face_lock="a man",
            stage_faces={"child": "dimples", "adult": "square chin"},
            stage_hair={"child": "N/A"},
            stage_outfits={"adult": "a green riding cape"},
        ),
    }
    return state


def _panel(action="From behind the 12-year-old girl, she lifts a kite."):
    return PagePanelSpec(
        panel_id="kite", timeline="past", characters=["Lina", "Jory"], action=action
    )


@pytest.mark.parametrize(
    "action,stage",
    [
        ("From behind the 12-year-old girl, she lifts a kite.", "child"),
        ("Lina is a child, Jory watches.", "child"),
        ("Jory waves to 16-year-old Lina.", "teen"),
        ("十二岁的女孩放风筝。", "child"),
    ],
)
def test_stages_are_bound_per_subject(tmp_path, action, stage):
    state = _book(tmp_path)
    spec = _panel(action)
    prompt = panel_prompt(state, spec)
    assert spec.resolved_cast["Lina"].stage == stage
    assert spec.resolved_cast["Jory"].stage == "adult"
    assert spec.resolved_cast["Jory"].age is None
    assert spec.staged_roles == []
    for detail in ("heavy lids", "copper curls", "silk shawl", "52", "N/A"):
        assert detail not in prompt
    assert prompt.count("identity:") == 2
    drawn = spec.shot_decision.action
    review = PanelReview(
        consistent=True,
        visible_action=drawn,
        visible_people=[
            {
                "name": name,
                "apparent_stage": spec.resolved_cast[name].stage,
                "outfit": spec.resolved_cast[name].outfit,
                "action": drawn,
            }
            for name in ("Lina", "Jory")
        ],
    )
    assert _enforce_locked_verdicts(review, state, spec, prompt).consistent


def test_ambiguous_cue_does_not_restore_later_locks_and_suffix_wins(tmp_path):
    state = _book(tmp_path)
    spec = _panel("A child is flying the kite.")
    prompt = panel_prompt(state, spec)
    assert "heavy lids" not in prompt and "square chin" not in prompt
    explicit = _panel("The 12-year-old girl holds a kite.")
    explicit.characters = ["Lina@teen", "Jory"]
    drawn = panel_prompt(state, explicit)
    # The action states 12. The @teen label does not outrank it, and the
    # teen face on the card is not in the source.
    assert "wide eyes" not in drawn
    assert "heavy lids" not in drawn
    assert explicit.resolved_cast["Lina"].stage == "child"
    assert explicit.resolved_cast["Lina"].age == 12


def test_plan_persists_cast_and_redraw_reuses_it(monkeypatch, tmp_path):
    state = _book(tmp_path)
    state.chapters[0].text += " As a child Lina lifted a kite."
    spec = _panel()
    spec.timeline = ""

    async def plan(*args, **kwargs):
        page = ComicPagePlan(page_id="page", timeline="past", panels=[spec])
        return ComicPagePlanSet(unit_id="unit", pages=[page])

    class Ground:
        async def chat_function_call(self, messages, tools, choice):
            return shot_response(
                choice["function"]["name"],
                "Lina",
                panel_id="kite",
                sentence=3,
                stage="child",
                timeline="past",
            )

    monkeypatch.setattr("core.agent.tools.plan_comic_pages", plan)
    asyncio.run(_plan_pages(state, Ground()))
    state = AgentState.model_validate_json(state.model_dump_json())
    spec = state.pages.pages[0].panels[0]
    assert spec.resolved_cast["Lina"].timeline == "past"
    image = FakeImage()
    asyncio.run(_render(state, image, "kite", "", redraw=False))
    art = state.panel("kite")
    art.prompt = art.prompt.replace("stage: child", "stage: adult")

    class Keep:
        async def chat_function_call(self, messages, tools, choice):
            if choice["function"]["name"] == "inspect_panel":
                return shot_response("inspect_panel", "Lina")
            assert "visible_people" in tools[0]["function"]["parameters"]["properties"]
            assert "stage: child" in messages[1]["content"][0]["text"]
            return {"consistent": True, "note": "matches", "stage_consistent": True}

    asyncio.run(_review(state, Keep(), "kite"))
    assert art.redraw_requested and not art.consistent
    asyncio.run(_render(state, image, "kite", "", redraw=True))
    assert "stage: child" in art.prompt
    # The child-stage face lock is the canonical appearance for this panel.
    assert "freckles" in art.prompt
    assert image.calls == 2


@pytest.mark.parametrize(
    "correct,wrong",
    [
        ("stage: child", "stage: adult"),
        ("face: freckles", "face: heavy lids"),
        ("face: freckles", "hair: long copper curls"),
        ("outfit: a smock", "outfit: silk shawl"),
    ],
)
def test_keep_cannot_override_prompt_contradiction(tmp_path, correct, wrong):
    state, spec = _book(tmp_path), _panel()
    state.chapters[0].text += " Years ago Lina had freckles. Years ago Lina wore a smock."
    assert correct in panel_prompt(state, spec)
    prompt = panel_prompt(state, spec).replace(correct, wrong)
    keep = PanelReview(
        consistent=True, stage_consistent=True, note="Lina is a child and Jory is a man."
    )
    review = _enforce_locked_verdicts(keep, state, spec, prompt)
    assert review.redraw and not review.consistent


@pytest.mark.parametrize(
    "note",
    [
        "Three distinct figures in view; no extra person.",
        "No extra person, the image shows 3 people.",
        "The image shows an adult woman, a girl and a man; no extra person.",
        "Visible: Lina, Jory and a woman. No extra person.",
    ],
)
def test_count_beats_a_negated_verdict(tmp_path, note):
    review = PanelReview(consistent=True, extra_person=False, note=note)
    result = _enforce_locked_verdicts(review, _book(tmp_path), _panel())
    assert result.redraw and result.extra_person


def test_independent_age_stage_and_inventory_checks(tmp_path):
    state = _book(tmp_path)
    spec = _panel()
    for people in (
        [{"name": "Lina", "apparent_stage": "adult"}],
        [{"name": "Lina", "apparent_age": 28}],
        [{"name": name} for name in ("Lina", "Jory", "unknown")],
    ):
        keep = PanelReview(consistent=True, visible_people=people)
        assert _enforce_locked_verdicts(keep, state, spec).redraw
    drawn = spec.shot_decision.action
    keep = PanelReview(
        consistent=True,
        note="The girl and the man match. No extra person.",
        visible_action=drawn,
        visible_people=[
            {
                "name": name,
                "apparent_stage": spec.resolved_cast[name].stage,
                "outfit": spec.resolved_cast[name].outfit,
                "action": drawn,
            }
            for name in ("Lina", "Jory")
        ],
    )
    assert _enforce_locked_verdicts(keep, state, spec, panel_prompt(state, spec)).consistent
    now = PagePanelSpec(panel_id="hill", timeline="present", characters=["Jory"])
    prompt = panel_prompt(state, now)
    assert "52 years old" in prompt and "riding cape" not in prompt
    for age, expected in [(29, True), ("early 30s", True), ("early 50s", False)]:
        keep = PanelReview(
            consistent=True,
            visible_people=[{"name": "Jory", "apparent_stage": "adult", "apparent_age": age}],
        )
        assert _enforce_locked_verdicts(keep, state, now, prompt).redraw == expected


def test_distinct_times_of_one_adult_do_not_share_wardrobe(tmp_path):
    state = _book(tmp_path)
    state.chapters[0].text = "Years ago Jory wore a striped tunic. Today Jory wears a wool vest."
    canon = CharacterCanon(
        canonical_name="Jory",
        stages=[
            CharacterStage(stage="adult", timeline="past", outfit_lock="striped tunic"),
            CharacterStage(stage="adult", timeline="present", outfit_lock="wool vest"),
        ],
    )
    _apply_recon_stages(state, [canon])
    now = PagePanelSpec(panel_id="now", characters=["Jory"], timeline="present")
    assert "wool vest" in panel_prompt(state, now)
    assert "striped tunic" not in panel_prompt(state, now)
    assert "striped tunic" in panel_prompt(state, _panel())


def test_present_age_is_not_copied_to_a_preceding_subject(tmp_path):
    state = _book(tmp_path)
    state.chapters = []
    state.source_text = "Lina arrives. Today Jory is 52 years old."
    spec = PagePanelSpec(panel_id="now", characters=["Lina", "Jory"], timeline="present")
    prompt = panel_prompt(state, spec)
    assert spec.resolved_cast["Lina"].age is None
    assert spec.resolved_cast["Jory"].age == 52
    assert prompt.count("52") == 1
    review = PanelReview(consistent=True, note="Jory looks in his late twenties.")
    assert _enforce_locked_verdicts(review, state, spec, prompt).redraw


def test_period_and_book_bans_survive_a_canon_retry(tmp_path):
    state = _book(tmp_path)

    class Bible:
        async def chat_function_call(self, messages, tools, choice, **kwargs):
            if "CRITICAL" not in messages[-1]["content"]:
                return {"era_forbidden_wardrobe": ["reflective tape"]}
            return {"canons": [{"canonical_name": name} for name in state.bible]}

    asyncio.run(_build_bible(state, Bible()))
    assert state.era == "1887"
    assert state.era_forbidden_wardrobe == ["reflective tape"]


def test_hair_compounds_leave_no_fragment():
    for adjective in ("young-looking", "youthful-looking"):
        assert strip_age_phrases(f"curly, {adjective} auburn hair") == "curly, auburn hair"


def test_only_deferred_lettering_can_supply_text(tmp_path):
    state = _book(tmp_path)
    spec = _panel('A kite rises; show the final words as a caption: "Hold tight".')
    prompt = panel_prompt(state, spec, "Add a small caption, render the sentence 'Fly away'.")
    assert "kite rises" in prompt and "no captions" in prompt
    for unwanted in ("Hold tight", "Fly away", "final words", "small caption", "sentence"):
        assert unwanted not in prompt
    for why in ({"readable_text": ["Quiet hills"]}, {"note": "A readable sentence is visible."}):
        keep = PanelReview(consistent=True, **why)
        assert _enforce_locked_verdicts(keep, state, spec, prompt).redraw
    drawn = "A kite rises"
    marks = PanelReview(
        consistent=True,
        note="Lina and Jory are adults. Decorative marks only, no readable words.",
        visible_action=drawn,
        visible_people=[
            {
                "name": name,
                "apparent_stage": spec.resolved_cast[name].stage,
                "outfit": spec.resolved_cast[name].outfit,
                "action": drawn,
            }
            for name in ("Lina", "Jory")
        ],
    )
    assert not _enforce_locked_verdicts(marks, state, spec, prompt).redraw


def test_agent_caption_is_inset_from_the_actual_shared_edge(tmp_path):
    state = _book(tmp_path)
    page = ComicPagePlan(
        page_id="page",
        panels=[
            PagePanelSpec(panel_id="upper"),
            PagePanelSpec(panel_id="lower", caption="In 1887"),
        ],
        lettering_boxes=[dict(kind="caption", panel_id="lower", x=0.2, y=0.1, w=0.4, h=0.1)],
    )
    state.pages = ComicPagePlanSet(unit_id="unit", pages=[page])
    for spec in page.panels:
        path = tmp_path / f"{spec.panel_id}.png"
        Image.new("RGB", (64, 64), "navy").save(path)
        state.panels.append(PanelArt(panel_id=spec.panel_id, page_id="page", path=str(path)))
    _letter_pages(state)
    result = state.lettering[0]
    with Image.open(result.blank_path) as blank, Image.open(result.lettered_path) as lettered:
        left, top, right, bottom = ImageChops.difference(blank, lettered).getbbox()
        assert 0 < left < right < blank.width
        assert blank.height * 0.52 < top < bottom < blank.height


def test_tool_key_requires_one_known_call_and_object_arguments():
    content = '{"decision":"continue","tool":"read_chapter","arguments":{"chapter_index":3}}'
    assert recover_tool_call_from_content(content) == ToolCall("read_chapter", {"chapter_index": 3})
    for invalid in (
        f"Please run {content}",
        f"[{content}]",
        content[:-1],
        '{"tool":"read_chapter"}',
        '{"tool":"read_chapter","arguments":"{}"}',
        '{"arguments":{}}',
        '{"tool":"unlisted","arguments":{}}',
    ):
        assert recover_tool_call_from_content(invalid) is None
