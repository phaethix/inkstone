"""Round 87 regressions: cigar-reach stripping, review cigar sync, elder cues, visible_action."""

from __future__ import annotations

import asyncio
from pathlib import Path

from core.agent import panel_review, tools
from core.agent.grounding import PanelPerson, ShotDecision
from core.agent.panel_review import VisiblePerson
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec


def test_strip_unplanned_cigar_keeps_writer_action_when_dropping_cigar_reach():
    action = (
        "In a wide view of the apartment front room, the writer sits at the desk near "
        "the mail tray, his left hand holding an open newspaper while his right hand "
        "reaches toward a cigar; old John the servant stands near the mail tray holding "
        "the tray of collected mail"
    )
    cleaned = tools._strip_unplanned_cigar(action, "")
    assert "cigar" not in cleaned.lower()
    assert "writer sits at the desk near the mail tray" in cleaned
    assert "his left hand holding an open newspaper" in cleaned
    assert "old John the servant stands near the mail tray" in cleaned


def test_strip_unplanned_cigar_drops_beside_cigar_and_keeps_sentence():
    action = (
        "A newspaper lies open on the desk beside a cigar. "
        "His left hand holds the paper, his right hand reaches for the cigar."
    )
    cleaned = tools._strip_unplanned_cigar(action, "")
    assert "cigar" not in cleaned.lower()
    assert "A newspaper lies open on the desk." in cleaned
    assert "His left hand holds the paper." in cleaned


def test_dark_hair_rule_does_not_age_down_adults():
    assert "youthful" not in tools._DARK_HAIR_RULE.lower()
    assert "dark brown" in tools._DARK_HAIR_RULE.lower()


def test_review_image_strips_unplanned_cigar_from_drawn_action(tmp_path: Path):
    shot = ShotDecision(
        grounded=True,
        complete=True,
        timeline="present",
        setting="the writer's apartment in Vienna",
        source_beat="他懒洋洋地看了一眼托盘上的邮件。",
        action=(
            "wide shot; the writer sits at the desk holding an open newspaper while his right "
            "hand reaches toward a cigar; old John the servant stands holding the mail tray"
        ),
        people={
            "writer": PanelPerson(
                timeline="present",
                name="writer",
                label="writer",
                gender="male",
                stage="adult",
                age=41,
            ),
            "old John the servant": PanelPerson(
                timeline="present",
                name="old John the servant",
                label="old John the servant",
                gender="male",
                stage="elder",
            ),
        },
    )
    spec = PagePanelSpec(
        panel_id="P1A",
        shot="wide",
        action=shot.action,
        source_beat=shot.source_beat,
        characters=["writer@adult", "old John the servant@elder"],
        setting_ref="the writer's apartment in Vienna",
        shot_decision=shot,
    )
    state = AgentState(
        source_path="book.txt",
        source_text="他懒洋洋地看了一眼托盘上的邮件。",
        out_dir=str(tmp_path),
        pages=ComicPagePlanSet(
            unit_id="u1",
            pages=[ComicPagePlan(page_id="page_1", purpose="p", layout_intent="l", panels=[spec])],
        ),
    )
    img_path = tmp_path / "P1A.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n")
    art = PanelArt(panel_id="P1A", page_id="page_1", prompt="p", path=str(img_path))

    captured: list[str] = []

    class FakeChat:
        async def chat_function_call(self, messages, tools, tool_choice=None):
            for part in messages[1]["content"]:
                if part.get("type") == "text":
                    captured.append(part["text"])
            return {
                "consistent": True,
                "visible_action": "writer sits holding newspaper",
                "visible_people": [],
                "issues": [],
                "note": "",
            }

    asyncio.run(tools._review_image(FakeChat(), state, art, image="data:image/png;base64,AA=="))
    assert captured
    assert "reaches toward a cigar" not in captured[0].lower()
    assert "holding an open newspaper" in captured[0].lower()


def test_synthesize_visible_action_from_visible_people():
    people = [
        VisiblePerson(
            name="the young woman",
            apparent_stage="teen",
            apparent_age="13-15",
            action="standing at the door, hand gripping the door handle",
            face="flushed cheeks, wide-eyed stare",
        ),
        VisiblePerson(
            name="writer",
            apparent_stage="adult",
            apparent_age="20s-30s",
            action="",
            face="soft warm half-smile, tender gaze looking down",
        ),
    ]
    synthesized = tools._synthesize_visible_action(people)
    assert "the young woman: standing at the door, hand gripping the door handle" in synthesized
    assert "writer: soft warm half-smile, tender gaze looking down" in synthesized

    # When no person has an observed action, do not fabricate a visible_action.
    blank_people = [
        VisiblePerson(name="writer", apparent_stage="adult", action="", face="calm"),
    ]
    assert tools._synthesize_visible_action(blank_people) == ""


def test_elder_grounded_person_accepts_adult_label_with_elderly_visual_cues():
    mother = PanelPerson(
        timeline="past",
        name="the mother",
        label="the mother",
        gender="female",
        stage="elder",
        hair="short, white, neatly tied back",
        face="thin, lined",
    )
    # Drawn with white-gray hair and lined face, but reviewer labeled apparent_stage="adult".
    observed_elderly = VisiblePerson(
        name="the mother",
        apparent_stage="adult",
        apparent_age="middle-aged adult",
        hair="white-gray hair neatly tied back",
        face="thin, lined, slightly hunched profile",
        outfit="long black mourning dress",
    )
    assert panel_review.appearance_conflict(mother, observed_elderly) == ""

    # Still reject when an elder-grounded character is drawn as a young adult.
    observed_young = VisiblePerson(
        name="the mother",
        apparent_stage="adult",
        apparent_age="28",
        hair="long dark brown hair",
        face="smooth youthful face",
        outfit="long black mourning dress",
    )
    assert panel_review.appearance_conflict(mother, observed_young) == "stage"
