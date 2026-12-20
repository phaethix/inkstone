"""Generic look, inspection, and paper-prompt hygiene."""

from pathlib import Path

from core.agent import tools
from core.agent.panel_review import keep_review_defect
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec

NIA = "Nia"
FACE = "bright expressive face"


def _row(**kwargs) -> BibleCharacter:
    data = {"name": NIA, "role": "clerk", "face_lock": FACE, "hair_lock": "short dark hair"}
    data.update(kwargs)
    return BibleCharacter(**data)


def test_adult_stage_looks_drop_stage_metaphors_and_negated_color():
    state = AgentState(
        out_dir="/tmp/round10",
        bible={
            NIA: _row(
                stage_faces={
                    "adult@present": (
                        "dual personality — lively playful youth yet serious scholarly elder; "
                        "bright expressive face; tall; slender; agile build; none"
                    )
                },
                stage_hair={"adult@present": "short, lustrous young hair, no grey visible"},
                stage_outfits={"adult@present": "plain jacket, no glasses, no cap on head"},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    row = state.bible[NIA]
    face = row.stage_faces["adult@present"].casefold()
    hair = row.stage_hair["adult@present"].casefold()
    outfit = row.stage_outfits["adult@present"].casefold()
    assert "elder" not in face and "youth" not in face and "none" not in face
    assert "bright expressive face" in face
    assert "no grey" not in hair and "grey" not in hair
    assert "lustrous" in hair
    assert "no glasses" not in outfit and "no cap" not in outfit
    assert "plain jacket" in outfit


def test_child_stage_face_keeps_elder_out():
    state = AgentState(
        out_dir="/tmp/round10",
        bible={
            NIA: _row(
                face_lock="round child face",
                stage_faces={"child@past": "round child face, not an elder"},
            )
        },
    )
    tools._sanitize_bible_looks(state)
    face = state.bible[NIA].stage_faces["child@past"].casefold()
    assert "elder" not in face
    assert "round child face" in face


def test_face_lock_drops_worded_age_steps_and_scenery_clauses():
    state = AgentState(
        out_dir="/tmp/round10",
        bible={
            "Arlo": _row(
                name="Arlo",
                face_lock=(
                    "about 34 years old, A man in his mid-thirties, square jaw, brisk steps"
                ),
            ),
            "Mira": _row(
                name="Mira",
                face_lock=(
                    "about 34 years old, A woman, flushed and tired, "
                    "a workshop table visible in the background beside the window"
                ),
            ),
            "Lio": _row(
                name="Lio",
                face_lock=("with tools spread across the workshop table, his green eyes wide open"),
            ),
        },
    )
    tools._sanitize_bible_looks(state)
    arlo = state.bible["Arlo"].face_lock.casefold()
    mira = state.bible["Mira"].face_lock.casefold()
    lio = state.bible["Lio"].face_lock.casefold()
    assert "34" in arlo
    assert "mid-thirties" not in arlo
    assert "brisk steps" not in arlo
    assert "square jaw" in arlo
    assert "flushed and tired" in mira
    assert "table" not in mira and "window" not in mira and "background" not in mira
    assert "his green eyes wide open" in lio
    assert "table" not in lio and "workshop" not in lio


def test_inspection_ignores_hair_luster_and_small_adult_age_delta():
    checks = {
        "gender_consistent": True,
        "age_consistent": True,
        "stage_consistent": True,
        "missing_named": False,
        "extra_person": False,
        "latin_handwriting": False,
        "action_consistent": True,
        "age": 34,
        "stage": "adult",
        "hair_lock": "short dark hair",
    }
    luster = (
        "The clerk’s depicted hair is short, dark, slightly tousled; the provided "
        "person detail calls for lustrous young hair, which is not clearly supported."
    )
    age = "depicted as a young adult (~31) rather than the grounded 34-year-old"
    assert keep_review_defect(luster, checks) is False
    assert keep_review_defect(age, checks) is False
    assert keep_review_defect("white silver hair on a dark-haired adult", checks) is True
    child = dict(checks, stage="child", age=11)
    assert keep_review_defect("drawn as an adult rather than a child", child) is True
    assert keep_review_defect("an extra person stands in the background", checks) is True
    assert keep_review_defect("readable English text on the letter", checks) is True


def test_paper_prompt_asks_for_blank_unmarked_paper(tmp_path: Path):
    state = AgentState(
        out_dir=str(tmp_path),
        source_text="Nia holds a folded letter.",
        characters=[],
        bible={NIA: _row()},
    )
    panel = PagePanelSpec(
        panel_id="letter",
        action="Nia holds a folded letter with handwritten lines.",
        shot="close-up",
        characters=[NIA],
    )
    prompt = tools.panel_prompt(state, panel).casefold()
    assert "blank" in prompt and "unmarked" in prompt
    assert "zero handwriting" in prompt or "no handwriting" in prompt
    assert "handwritten lines" not in prompt
    assert "faint unreadable texture" not in prompt
