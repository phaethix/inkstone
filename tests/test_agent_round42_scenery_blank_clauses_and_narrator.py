"""Round 42 scenery cast, blank envelope, clause, deathbed, and narrator fixes.

Round 41 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
kept Chapter 2 at 7/8 and Chapter 1 at 5/8. The remaining blocked panels came
from five deterministic bugs: a scenery-only study still listed two people in
``resolved_cast``; a blank envelope was prompted as cursive stationery; a
letter close-up truncated ``his reading eyes soften, surprised`` and mixed
object-crop with face-in-frame rules; an inset deathbed prompt dropped the
child-in-bed clause and staged the grieving mother as a child in a white
shirt; and English narrator rows stayed split because ``The Stranger Woman``
was tagged ``narrative_function: child``.
"""

from __future__ import annotations

import asyncio

from PIL import Image

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.panel_review import PixelInspection, inventory_issues
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.comic.visual_bible import (
    collapse_duplicate_identities,
    infer_narrative_function,
)
from core.schemas import (
    CharacterAsset,
    CharacterCanon,
    ColorBible,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ProjectState,
    ShotDecision,
    VisualBible,
)

NARRATOR_GIRL = "The Narrator Girl"
STRANGER = "The Stranger Woman"
NARRATOR = "Narrator"
NOVELIST = "Famous Novelist"
SON = "The Son"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
P2S2_ACTION = (
    "The desk holds a blue crystal vase with fresh flowers; books and paintings "
    "crowd the warm interior; the novelist is not present, but his life is "
    "everywhere in the objects."
)
P1_ACTION = (
    "A thick white envelope, no return address, no signature, rests among "
    "lighter mail; his fingers hover over it, then set it aside."
)
P1_SOURCE = "无论信封还是信纸都没写上寄信人的地址，甚至连个签名也没有。"
P3_ACTION = (
    "The opened letter page fills the frame, her shaky handwritten first line "
    "visible; his reading eyes soften, surprised."
)
P4_ACTION = (
    "Inset memory: the child lies still in the narrow bed, four candles at the "
    "corners, a thin white shirt; a woman's hand rests near the pillow, "
    "candlelight flickers, her face unseen in shadow."
)
INK_RULE = "visible dark ink cursive handwriting lines and strokes across the stationery"
BLANK_ENVELOPE = (
    "plain unmarked white envelope with no handwriting, no address, no signature, no marks"
)
ABSTRACT_INK = "abstract, shaky, non-letter wavy ink lines"
COHERENT_CLOSEUP = (
    "tight close-up of the reader's surprised, softened eyes looking down at "
    "the top edge of the opened letter"
)
STRANGER_ROLE = "antagonist/lover in memory; writes the letter; just lost her son"


def _fingerprint(state: AgentState, panel: PagePanelSpec) -> None:
    assert panel.shot_decision is not None
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)


def _grounded_panel(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    timeline: str = "present",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    role: str = "action",
    shot_action: str = "",
) -> PagePanelSpec:
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        role=role,
        timeline=timeline,
        setting_ref=setting,
        source_beat=source or action,
        characters=characters,
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=shot_action or action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
        source_ids=[1],
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


class _Judge:
    def __init__(self, *, people=None, review=None, inspection=None):
        self.people = people or []
        self.review = review or {}
        self.inspection = inspection or {}

    async def generate_single_image(self, prompt, **kwargs):
        del prompt, kwargs
        return Image.new("RGB", (24, 32), "blue")

    async def chat_function_call(self, messages, tools, tool_choice):
        del messages, tools
        name = tool_choice["function"]["name"]
        if name == "review_panel":
            return (
                dict(
                    consistent=True,
                    visible_people=self.people,
                    visible_action="visible",
                    age_consistent=True,
                    stage_consistent=True,
                    action_consistent=True,
                    gender_consistent=True,
                    extra_person=False,
                    missing_named=False,
                )
                | self.review
            )
        assert name == "inspect_panel"
        return (
            dict(
                cast_supported=True,
                action_matches=True,
                people_match=True,
                observations_match=True,
                readable_text=[],
                defects=[],
            )
            | self.inspection
        )


def _draw(state, judge):
    panel_id = state.pages.pages[0].panels[0].panel_id
    asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="render_panel"),
            CountingChat(judge, state),
            judge,
        )
    )
    return state.panel(panel_id)


def _chapter_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=(
            "著名小说家今年四十一岁。桌上供了一个蓝色的水晶花瓶。"
            + P1_SOURCE
            + "这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。"
        ),
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR_GIRL, role="letter writer"),
            CharacterAsset(name=STRANGER, role=STRANGER_ROLE),
            CharacterAsset(name=NARRATOR, role="narrator"),
            CharacterAsset(name=NOVELIST, role="novelist"),
            CharacterAsset(name=SON, role="the dead son"),
        ],
        bible={
            NARRATOR_GIRL: BibleCharacter(
                name=NARRATOR_GIRL,
                gender="female",
                role="letter writer",
                narrative_function="letter_writer",
                face_lock="a pale adult woman about 30",
                outfit_lock="a dark wool walking dress",
            ),
            STRANGER: BibleCharacter(
                name=STRANGER,
                gender="female",
                role=STRANGER_ROLE,
                narrative_function="child",
                identity_line=f"identity: {STRANGER} (female, child)",
                face_lock="a pale adult woman about 30",
                outfit_lock="a dark mourning dress",
            ),
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="narrator",
                narrative_function="extra",
                face_lock="a pale adult woman",
                outfit_lock="a dark wool walking dress",
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="novelist",
                narrative_function="letter_reader",
                face_lock="a dark-haired adult man about 41 years old",
                outfit_lock="tailored brown tweed wool jacket",
            ),
            SON: BibleCharacter(
                name=SON,
                gender="male",
                role="the dead son",
                narrative_function="child",
                face_lock="a still boy in a white shirt",
                outfit_lock="a white shirt",
            ),
        },
    )


def test_scenery_only_not_present_panel_clears_resolved_cast(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="p2s2",
        action=P2S2_ACTION,
        characters=[NARRATOR_GIRL, NOVELIST],
        people={
            NARRATOR_GIRL: PanelPerson(
                timeline="present",
                label=NARRATOR_GIRL,
                gender="female",
                stage="adult",
            ),
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            ),
        },
        setting="the study",
        source="桌上供了一个蓝色的水晶花瓶",
        shot="close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    assert panel.resolved_cast == {}
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "no people" in lowered or "scenery only" in lowered
    assert "the only people in the image are" not in lowered
    assert "person a" not in lowered
    assert NARRATOR_GIRL not in prompt
    assert NOVELIST not in prompt

    empty_shot = ShotDecision(grounded=True, complete=True, action=P2S2_ACTION, people={})
    issues = inventory_issues(
        empty_shot,
        [],
        P2S2_ACTION,
        PixelInspection(
            cast_supported=True,
            action_matches=True,
            people_match=True,
            observations_match=True,
            defects=[],
            readable_text=[],
        ),
    )
    assert "visible inventory does not confirm exactly the depicted people" not in " ".join(issues)

    art = _draw(
        state,
        _Judge(
            people=[],
            review={
                "consistent": False,
                "visible_action": "an empty study with a vase, books, and paintings",
                "note": "visible inventory does not confirm exactly the depicted people",
            },
            inspection={
                "people_match": False,
                "defects": ["visible inventory does not confirm exactly the depicted people"],
            },
        ),
    )
    issues = " ".join([*art.issues, art.review_note or ""]).casefold()
    assert "visible inventory does not confirm exactly the depicted people" not in issues
    assert art.consistent is True
    assert not art.redraw_requested


def test_blank_unmarked_envelope_never_injects_cursive(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p02_p1",
        action=P1_ACTION,
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
        setting="the study tray",
        source=P1_SOURCE,
        shot="close",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert INK_RULE not in lowered
    assert "never blank paper" not in lowered
    assert "cursive handwriting" not in lowered
    assert BLANK_ENVELOPE in lowered
    assert tools._blank_paper_mode(panel) is True
    assert tools._handwritten_ink_page(panel) is False

    for action, source in (
        (
            "A thick white envelope, no return address, rests among lighter mail.",
            P1_SOURCE,
        ),
        (
            "A thick white envelope rests among lighter mail.",
            "信封上无署名，没有写上寄信人的地址，连个签名也没有。",
        ),
        (
            "信封上无署名，没有写上寄信人的地址，连个签名也没有。",
            P1_SOURCE,
        ),
    ):
        extra = _grounded_panel(
            state,
            panel_id="ch1_p02_p1",
            action=action,
            characters=[NOVELIST],
            people={
                NOVELIST: PanelPerson(
                    timeline="present",
                    label=NOVELIST,
                    gender="male",
                    stage="adult",
                    age=41,
                )
            },
            setting="the study tray",
            source=source,
            shot="close",
        )
        drawn = tools.panel_prompt(state, extra).casefold()
        assert INK_RULE not in drawn, action
        assert "never blank paper" not in drawn, action
        assert tools._blank_paper_mode(extra) is True, action


def test_letter_closeup_keeps_reading_eyes_and_uses_abstract_ink(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p02_p3",
        action=P3_ACTION,
        characters=[NOVELIST],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                age=41,
            )
        },
        setting="the writing table",
        source="他不胜惊讶地停了下来",
        shot="extreme_close",
        role="detail",
    )
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "his reading eyes soften, surprised" in lowered
    assert not lowered.rstrip(".").endswith("his")
    assert "; his." not in lowered
    assert COHERENT_CLOSEUP in lowered
    assert "extreme close-up (only the specified detail fills the frame)" not in lowered
    assert "keep the face in frame" not in lowered
    # Round 74: a letter page whose first line is described as visible is drawn
    # with dense unreadable ink strokes, never as blank paper.
    assert "blank" not in lowered
    assert "zero handwriting" not in lowered
    assert "dense dark handwritten ink lines and strokes" in lowered
    assert "cursive handwriting" not in lowered
    assert (
        "zero latin" in lowered
        or "no readable words" in lowered
        or "zero letters" in lowered
        or "zero printed letters" in lowered
    )

    state.panels.append(
        PanelArt(
            panel_id="ch1_p02_p3",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["visible action missing or different from the shot"],
            review_checks={
                "action_or_framing_mismatch": True,
                "action_consistent": False,
            },
        )
    )
    redraw = tools.panel_prompt(state, panel).casefold()
    assert "his reading eyes soften, surprised" in redraw
    assert COHERENT_CLOSEUP in redraw
    assert "extreme close-up (only the specified detail fills the frame)" not in redraw
    conflict = (
        "extreme close-up (only the specified detail fills the frame)" in redraw
        and "keep the face in frame" in redraw
    )
    assert conflict is False
    # Round 74: the redraw keeps the visible first line as unreadable ink strokes.
    assert "blank unruled cream paper" not in redraw
    assert "zero handwriting" not in redraw
    assert "dense dark handwritten ink lines and strokes" in redraw
    assert "cursive handwriting" not in redraw


def test_inset_memory_keeps_deathbed_clause_and_adult_mother(tmp_path):
    state = _chapter_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p02_p4",
        action=P4_ACTION,
        characters=[STRANGER],
        people={
            STRANGER: PanelPerson(
                timeline="present",
                label=STRANGER,
                gender="female",
                stage="adult",
                face="a pale adult woman about 30",
                outfit="a dark mourning dress",
            )
        },
        setting="the deathbed room",
        source="这个温柔的可怜的孩子此刻就躺在那儿，躺在他那窄小的儿童床上。",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    woman_name = (
        STRANGER if STRANGER in shot.people else next(name for name in shot.people if name != SON)
    )
    woman = shot.people[woman_name]
    assert woman.stage == "adult"
    assert "child facial proportions" not in (woman.face or "").casefold()
    assert "white shirt" not in (woman.outfit or "").casefold()
    prompt = tools.panel_prompt(state, panel)
    lowered = prompt.casefold()
    assert "the child lies still in the narrow bed" in lowered
    assert "four candles at the corners" in lowered
    assert "a thin white shirt" in lowered
    assert "a woman's hand rests near the pillow" in lowered
    woman_identity = next(
        part
        for part in prompt.split(". ")
        if part.casefold().startswith("identity:") and "gender: female" in part.casefold()
    )
    assert "stage: adult" in woman_identity.casefold()
    assert "stage: child" not in woman_identity.casefold()
    assert "child facial proportions" not in woman_identity.casefold()
    assert "white shirt" not in woman_identity.casefold()
    assert "mourning" in woman_identity.casefold() or "dark" in woman_identity.casefold()


def test_stranger_woman_is_letter_writer_and_english_narrators_merge(tmp_path):
    assert infer_narrative_function(name=STRANGER, role=STRANGER_ROLE) == "letter_writer"
    assert infer_narrative_function(name=STRANGER, role=STRANGER_ROLE, explicit="child") == (
        "letter_writer"
    )
    assert infer_narrative_function(name=NARRATOR_GIRL, role="letter writer") == "letter_writer"
    assert infer_narrative_function(name="陌生女人", role="写信人") == "letter_writer"
    assert infer_narrative_function(name=SON, role="the dead son") == "child"

    bible_state = ProjectState(
        project_id="p",
        characters={
            STRANGER: CharacterAsset(name=STRANGER, role=STRANGER_ROLE),
            NARRATOR_GIRL: CharacterAsset(name=NARRATOR_GIRL, role="letter writer"),
            NARRATOR: CharacterAsset(name=NARRATOR, role="narrator"),
        },
        visual_bible=VisualBible(
            version="bible_v3",
            style_guide="x",
            color=ColorBible(palette=[], lighting="", forbidden=[]),
            characters={
                STRANGER: CharacterCanon(
                    canonical_name=STRANGER,
                    face_lock="a pale adult woman",
                    role=STRANGER_ROLE,
                    gender="female",
                    narrative_function="child",
                ),
                NARRATOR_GIRL: CharacterCanon(
                    canonical_name=NARRATOR_GIRL,
                    face_lock="a pale adult woman",
                    role="letter writer",
                    gender="female",
                    narrative_function="letter_writer",
                ),
                NARRATOR: CharacterCanon(
                    canonical_name=NARRATOR,
                    face_lock="a pale adult woman",
                    role="narrator",
                    gender="female",
                    narrative_function="extra",
                ),
            },
        ),
    )
    assert collapse_duplicate_identities(bible_state) is True
    names = list(bible_state.visual_bible.characters)
    assert len(names) == 1, names
    keep = bible_state.visual_bible.characters[names[0]]
    assert keep.narrative_function == "letter_writer"
    aliases = {names[0], *keep.aliases}
    assert STRANGER in aliases
    assert NARRATOR_GIRL in aliases
    assert NARRATOR in aliases

    state = _chapter_state(tmp_path)
    tools._sanitize_bible_looks(state)
    narrator_rows = [
        name
        for name in state.bible
        if name in {STRANGER, NARRATOR_GIRL, NARRATOR}
        or STRANGER in state.bible[name].aliases
        or NARRATOR_GIRL in state.bible[name].aliases
    ]
    kept_names = [
        name
        for name, row in state.bible.items()
        if name in {STRANGER, NARRATOR_GIRL, NARRATOR}
        or STRANGER in row.aliases
        or NARRATOR_GIRL in row.aliases
        or NARRATOR in row.aliases
    ]
    assert len(kept_names) == 1, kept_names
    kept_name = kept_names[0]
    kept = state.bible[kept_name]
    assert kept.narrative_function == "letter_writer"
    merged_names = {kept_name, *kept.aliases}
    assert STRANGER in merged_names
    assert NARRATOR_GIRL in merged_names
    assert NARRATOR in merged_names
    assert SON in state.bible
    assert NOVELIST in state.bible
    del narrator_rows
