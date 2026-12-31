"""Round 93 regression tests: hair parity, narrator/girl cast, inset cleanup, pronoun cast."""

from __future__ import annotations

from core.agent import tools
from core.agent.state import AgentState, BibleCharacter, CharacterAsset
from core.schemas import (
    ActionSubject,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)


def _dual_narrator_state() -> AgentState:
    narrator = BibleCharacter(
        name="NarratorWoman",
        identity_line="identity: NarratorWoman (female, letter_writer)",
        role="narrator / letter writer",
        gender="female",
        narrative_function="letter_writer",
        aliases=["narrator", "the narrator girl", "narrator girl", "the woman"],
    )
    young_self = BibleCharacter(
        name="YoungGirl",
        identity_line="identity: YoungGirl (female, child)",
        role="protagonist's young self, a shy 13-year-old girl",
        gender="female",
        narrative_function="child",
        aliases=["the 13-year-old girl"],
    )
    author = BibleCharacter(
        name="Author",
        identity_line="identity: Author (male, letter_reader)",
        role="protagonist writer",
        gender="male",
        narrative_function="letter_reader",
        aliases=["the writer", "young writer"],
    )
    return AgentState(
        source_path="story.txt",
        out_dir="out",
        characters=[
            CharacterAsset(name="NarratorWoman", role=narrator.role),
            CharacterAsset(name="YoungGirl", role=young_self.role),
            CharacterAsset(name="Author", role=author.role),
        ],
        bible={
            "NarratorWoman": narrator,
            "YoungGirl": young_self,
            "Author": author,
        },
    )


def test_unique_girl_bible_name_ignores_narrator_girl_alias() -> None:
    """Adult narrator carrying a 'narrator girl' alias does not mask the distinct girl row."""
    state = _dual_narrator_state()
    assert tools._unique_girl_bible_name(state) == "YoungGirl"


def test_prune_unseen_drops_adult_narrator_when_past_action_stages_only_girl() -> None:
    """Past-timeline scenes staging only the girl drop the unmentioned adult narrator."""
    state = _dual_narrator_state()
    action = (
        "Outside the entrance, the young writer steps down from a small motor car; "
        "the 13-year-old girl stands at the threshold holding the door handle."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        binding=ShotBinding(
            subjects=[
                ActionSubject(name="Author"),
                ActionSubject(name="YoungGirl"),
                ActionSubject(name="NarratorWoman"),
            ]
        ),
        people={
            "Author": PanelPerson(timeline="past", stage="adult", gender="male", label="Author"),
            "YoungGirl": PanelPerson(
                timeline="past", stage="teen", age=13, gender="female", label="YoungGirl"
            ),
            "NarratorWoman": PanelPerson(
                timeline="past", stage="adult", gender="female", label="NarratorWoman"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_2",
        shot="medium",
        action=action,
        characters=["Author@adult", "YoungGirl@teen", "NarratorWoman@adult"],
        timeline="past",
        shot_decision=shot,
    )

    changed = tools._prune_unseen_panel_people(state, spec)

    assert changed is True
    assert set(shot.people) == {"Author", "YoungGirl"}
    assert "NarratorWoman@adult" not in spec.characters
    assert all(subj.name != "NarratorWoman" for subj in shot.binding.subjects)


def test_prune_unseen_keeps_adult_narrator_when_action_stages_mother_and_girl() -> None:
    """When the action explicitly depicts the mother alongside the girl, both stay in cast."""
    state = _dual_narrator_state()
    action = (
        "In the modest parlor, the mother sits on the sofa with a hand on the girl's shoulder "
        "as the 13-year-old girl collapses toward the floor."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={
            "YoungGirl": PanelPerson(
                timeline="past", stage="teen", age=13, gender="female", label="YoungGirl"
            ),
            "NarratorWoman": PanelPerson(
                timeline="past", stage="adult", gender="female", label="NarratorWoman"
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="p2_1",
        shot="medium",
        action=action,
        characters=["YoungGirl@teen", "NarratorWoman@adult"],
        timeline="past",
        shot_decision=shot,
    )

    tools._prune_unseen_panel_people(state, spec)

    assert set(shot.people) == {"YoungGirl", "NarratorWoman"}


def test_sync_row_hair_locks_strips_ungrounded_silver_hair_from_non_elder() -> None:
    """Ungrounded silver/light hair hallucinated against youthful hair evidence is stripped."""
    row = BibleCharacter(
        name="Author",
        identity_line="identity: Author (male, letter_reader)",
        role="protagonist writer",
        gender="male",
        narrative_function="letter_reader",
        face_lock="about 41 years old, distinguished man with silver hair, sharp face",
        stage_hair={"adult@present": "silver / light hair, glossy and, neatly groomed"},
        stage_evidence={"hair": {"adult@present": "光泽年轻的头发"}},
    )

    tools._sync_row_hair_locks(row, "他长着一头光泽年轻的头发。")

    assert "silver" not in row.stage_hair["adult@present"].casefold()
    assert "light" not in row.stage_hair["adult@present"].casefold()
    assert "silver" not in row.face_lock.casefold()
    assert "and," not in row.stage_hair["adult@present"]


def test_sync_row_hair_locks_preserves_grounded_elder_grey_hair() -> None:
    """Grounded grey/white hair on an elder servant is preserved untouched."""
    row = BibleCharacter(
        name="OldButler",
        identity_line="identity: OldButler (male, servant, elder)",
        role="elderly household servant",
        gender="male",
        narrative_function="servant",
        stage_hair={"elder@present": "grey / gray-white hair, neatly combed"},
        stage_evidence={"hair": {"elder@present": "头发灰白"}},
    )

    tools._sync_row_hair_locks(row, "老仆人头发灰白。")

    assert "grey" in row.stage_hair["elder@present"].casefold()


def test_round76_prompt_fixes_does_not_append_dark_hair_rule_over_silver_hair() -> None:
    """Prompt fixes never append the dark-brown hair rule when stated hair is silver/light."""
    state = _dual_narrator_state()
    shot = ShotDecision(
        grounded=True,
        timeline="present",
        action="His silver-haired head tilts toward the letter on the desk.",
        people={
            "Author": PanelPerson(
                timeline="present",
                stage="adult",
                gender="male",
                label="Author",
                hair="silver / light hair, neatly groomed",
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p1_b",
        shot="medium",
        action=shot.action,
        characters=["Author@adult"],
        timeline="present",
        shot_decision=shot,
    )

    fixed = tools._round76_prompt_fixes(
        "identity: person A; hair: silver / light hair, neatly groomed.",
        spec,
        state,
    )

    assert tools._DARK_HAIR_RULE not in fixed


def test_inset_panel_strips_main_panel_clause_and_skips_blank_paper_closeup() -> None:
    """Inset character panels drop host-panel layout clauses and do not trigger blank-paper mode."""
    action = (
        "A small inset at the lower right shows a 13-year-old girl in a dark schoolgirl dress "
        "standing in the doorway, watching across the corridor; the main panel keeps the hand "
        "and letter edge visible behind the inset"
    )
    spec = PagePanelSpec(
        panel_id="p1_d",
        shot="close",
        action=action,
        characters=["YoungGirl@teen"],
        timeline="present",
    )

    cleaned = tools._scene_action(spec)
    one_scene = tools._one_scene_action(action)

    assert "main panel" not in cleaned.casefold()
    assert "inset" not in cleaned.casefold()
    assert "letter edge" not in cleaned.casefold()
    assert "doorway" in cleaned.casefold()
    assert "main panel" not in one_scene.casefold()
    assert "inset" not in one_scene.casefold()
    assert tools._unlettered_paper_closeup(spec) is False


def test_bind_action_extras_binds_unique_girl_for_female_pronoun_alongside_male_cast() -> None:
    """When action stages 'Her eyes/hand ... while the butler turns away', bind the unique girl."""
    state = _dual_narrator_state()
    butler = BibleCharacter(
        name="OldButler",
        identity_line="identity: OldButler (male, servant)",
        role="elderly household butler",
        gender="male",
        narrative_function="servant",
        aliases=["the butler"],
    )
    state.bible["OldButler"] = butler
    state.characters.append(CharacterAsset(name="OldButler", role=butler.role))

    action = (
        "Her eyes move across the titles of the stacked books; her hand hovers near a soft cover "
        "without touching it, while the butler calmly turns away without noticing."
    )
    shot = ShotDecision(
        grounded=True,
        timeline="past",
        action=action,
        people={
            "OldButler": PanelPerson(
                timeline="past", stage="elder", gender="male", label="OldButler"
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="p2_b",
        shot="close",
        action=action,
        characters=["OldButler@elder"],
        timeline="past",
        shot_decision=shot,
    )

    added = tools._bind_action_extras(state, spec)

    assert added is True
    assert set(shot.people) == {"OldButler", "YoungGirl"}
    assert any(c.startswith("YoungGirl@") for c in spec.characters)
