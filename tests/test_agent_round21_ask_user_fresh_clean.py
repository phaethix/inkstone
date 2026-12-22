"""Post-read ask_user steering and --fresh chapter artifact cleanup."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from core import cli
from core.agent import tools
from core.agent.cli import run_agent_command
from core.agent.loop import fresh_state
from core.agent.state import AgentState, BibleCharacter
from core.schemas import CharacterAsset
from tests.test_agent_production import FakeImage, ScriptedChat

SOURCE_ASK = (
    "Which source do you want this comic adapted from: the single chapter "
    "provided so far, or a specific named novel/text with this chapter as its "
    "第五章 (Chapter 5)?"
)
CHAPTER_TEXT = "第五章\nNia waits beside the closed kiosk.\n"
BOOK = (
    "第一章\nEarlier hall one.\n\n"
    "第二章\nEarlier hall two.\n\n"
    "第三章\nEarlier hall three.\n\n"
    "第四章\nEarlier hall four.\n\n" + CHAPTER_TEXT
)
HERO = "Nia"


def _chapter_state(tmp_path: Path, *, shared_bible: bool = False) -> AgentState:
    parent = tmp_path / "book-out"
    chapter_dir = parent / "chapters" / "chapter_0004"
    chapter_dir.mkdir(parents=True)
    state = fresh_state(
        CHAPTER_TEXT,
        source_path="book.txt",
        out_dir=str(chapter_dir),
        image_budget=8,
        max_turns=16,
        chapter_index=4,
        chapter_heading="第五章",
    )
    state.target_pages = 2
    state.full_chapter = True
    if shared_bible:
        state.bible = {
            HERO: BibleCharacter(name=HERO, hair_lock="short black hair", outfit_lock="a wool coat")
        }
        state.era = "a European capital in the 1920s"
        tools.persist_shared_bible(state, parent)
        tools.seed_shared_bible(state, parent)
    return state


def test_post_read_source_question_is_refused_and_steered_to_extract_cast(tmp_path):
    state = _chapter_state(tmp_path, shared_bible=True)
    observed = tools._read_chapter(state, 0)
    assert "authoritative" in observed.casefold() or "exact source" in observed.casefold()
    view = json.loads(state.prompt_view())
    source = view.get("source_scope") or {}
    assert source.get("authoritative") is True
    assert "第五章" in json.dumps(view, ensure_ascii=False)

    result = tools._ask_user(state, tools.Decision(action="ask_user", question=SOURCE_ASK))
    assert result.startswith("ask_user refused")
    assert state.status == "running"
    assert state.pending_question == ""
    assert "extract_cast" in result


def test_ask_user_after_extract_is_steered_when_no_human_gate_is_open(tmp_path):
    state = _chapter_state(tmp_path, shared_bible=True)
    tools._read_chapter(state, 0)
    state.characters = [CharacterAsset(name=HERO)]
    result = tools._ask_user(
        state,
        tools.Decision(
            action="ask_user",
            question="Should I continue with the next production step?",
        ),
    )
    assert result.startswith("ask_user refused")
    assert state.status == "running"
    assert "build_bible" in result or "plan_pages" in result


def _fake_export_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
    Path(out).write_bytes(b"%PDF-1.4 fake")
    return out


def test_fresh_chapter_run_clears_stale_local_artifacts_only(tmp_path, monkeypatch):
    parent = tmp_path / "book-out"
    chapter = parent / "chapters" / "chapter_0004"
    sibling = parent / "chapters" / "chapter_0003"
    chapter.mkdir(parents=True)
    sibling.mkdir(parents=True)
    bible = parent / "visual_bible.json"
    bible.write_text('{"era": "a European capital in the 1920s", "bible": {}}\n', encoding="utf-8")
    sibling_marker = sibling / "keep.txt"
    sibling_marker.write_text("sibling chapter stays\n", encoding="utf-8")
    (sibling / "agent_trace.jsonl").write_text('{"kind":"turn","turn":1}\n', encoding="utf-8")

    (chapter / "agent_state.json").write_text("{}", encoding="utf-8")
    (chapter / "agent_trace.jsonl").write_text(
        '{"kind":"turn","turn":1,"note":"stale-round"}\n', encoding="utf-8"
    )
    panels = chapter / "agent_panels"
    panels.mkdir()
    (panels / "p1a.png").write_bytes(b"stale-png")
    pages = chapter / "agent_pages"
    pages.mkdir()
    (pages / "page_01.png").write_bytes(b"stale-page")
    (chapter / "comic.pdf").write_bytes(b"%PDF-stale")

    book = tmp_path / "book.txt"
    book.write_text(BOOK, encoding="utf-8")
    args = cli._build_parser().parse_args(
        [
            "agent",
            "--book",
            str(book),
            "--out",
            str(parent),
            "--chapter",
            "4",
            "--fresh",
            "--pages",
            "2",
            "--full-chapter",
            "--image-budget",
            "4",
            "--max-turns",
            "1",
        ]
    )
    monkeypatch.setattr("core.agent.cli._providers_configured", lambda: True)
    monkeypatch.setattr(
        "core.agent.cli.get_chat_provider",
        lambda: ScriptedChat([{"action": "read_chapter", "chapter_index": 0}]),
    )
    monkeypatch.setattr("core.agent.cli.get_image_provider", lambda: FakeImage())
    with patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf):
        run_agent_command(args)

    assert bible.is_file()
    assert (
        bible.read_text(encoding="utf-8")
        == '{"era": "a European capital in the 1920s", "bible": {}}\n'
    )
    assert sibling_marker.read_text(encoding="utf-8") == "sibling chapter stays\n"
    assert (sibling / "agent_trace.jsonl").is_file()
    assert not (panels / "p1a.png").exists()
    assert not (pages / "page_01.png").exists()
    stale_pdf = chapter / "comic.pdf"
    assert not stale_pdf.exists() or stale_pdf.read_bytes() != b"%PDF-stale"
    trace_path = chapter / "agent_trace.jsonl"
    trace = trace_path.read_text(encoding="utf-8") if trace_path.is_file() else ""
    assert "stale-round" not in trace
