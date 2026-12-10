"""Chapter CLI evidence directory: a chapter run must write beside its checkpoint.

This goes through ``run_agent_command`` with scripted/fake providers, not by
constructing an ``AgentState`` with the chapter directory already set.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from core import cli
from core.agent.cli import run_agent_command
from tests.test_agent_production import FULL_RUN, FakeImage, ScriptedChat

SOURCE = "第一章\n甲在门口。\n"


def _fake_export_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
    Path(out).write_bytes(b"%PDF-1.4 fake")
    return out


def _args(tmp_path: Path):
    book = tmp_path / "book.txt"
    book.write_text(SOURCE, encoding="utf-8")
    return cli._build_parser().parse_args(
        [
            "agent",
            "--book",
            str(book),
            "--out",
            str(tmp_path / "book-out"),
            "--chapter",
            "0",
            "--image-budget",
            "4",
            "--max-turns",
            "12",
        ]
    )


def _run_cli(tmp_path: Path, monkeypatch) -> int:
    args = _args(tmp_path)
    monkeypatch.setattr("core.agent.cli._providers_configured", lambda: True)
    monkeypatch.setattr("core.agent.cli.get_chat_provider", lambda: ScriptedChat(FULL_RUN))
    monkeypatch.setattr("core.agent.cli.get_image_provider", lambda: FakeImage())
    with patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf):
        return run_agent_command(args)


def test_chapter_cli_writes_all_evidence_beside_the_chapter_checkpoint(tmp_path, monkeypatch):
    code = _run_cli(tmp_path, monkeypatch)

    assert code == 0
    parent = tmp_path / "book-out"
    chapter = parent / "chapters" / "chapter_0000"

    # The checkpoint was always chapter-scoped.
    assert (chapter / "agent_state.json").is_file()
    # Everything the review packet and export need must be here too.
    assert (chapter / "agent_trace.jsonl").is_file()
    assert (chapter / "runs.jsonl").is_file()
    assert (chapter / "review" / "manifest.json").is_file()
    assert (chapter / "index").is_dir()
    assert (chapter / "cas").is_dir()
    assert (chapter / "agent_panels").is_dir()
    assert (chapter / "agent_pages").is_dir()
    assert (chapter / "comic.pdf").is_file()

    # The parent is a project/index directory, not a second run directory.
    for name in (
        "agent_trace.jsonl",
        "runs.jsonl",
        "review",
        "index",
        "cas",
        "agent_panels",
        "agent_pages",
        "comic.pdf",
    ):
        assert not (parent / name).exists(), f"chapter evidence leaked to parent: {name}"

    assert (parent / "chapters" / "index.json").is_file()

    # The chapter run used the tool-name path and kept its bounded history
    # beside the checkpoint; the parent stays an index directory.
    from core.agent.state import AgentState

    saved = AgentState.load(chapter / "agent_state.json")
    assert saved.schema_version == 6
    assert saved.recent_turns
    assert not (parent / "agent_state.json").exists()


def test_chapter_cli_resume_keeps_the_chapter_evidence_directory(tmp_path, monkeypatch):
    """A loaded chapter checkpoint must not revert ``out_dir`` to the parent."""
    code = _run_cli(tmp_path, monkeypatch)
    assert code == 0

    from core.agent.state import AgentState

    parent = tmp_path / "book-out"
    chapter = parent / "chapters" / "chapter_0000"
    loaded = AgentState.load(chapter / "agent_state.json")
    assert Path(loaded.out_dir) == chapter
    assert Path(loaded.export_path) == chapter / "comic.pdf"


def test_chapter_resume_hint_includes_the_chapter_flag(tmp_path, capsys):
    from core.agent.chapters import chapter_state_path
    from core.agent.state import AgentState

    parent = tmp_path / "book-out"
    path = chapter_state_path(parent, 2)
    state = AgentState(
        out_dir=str(parent),
        chapter_index=2,
        chapter_heading="第三章",
        status="awaiting_user",
        pending_question="Merge 甲 and 乙?",
    )
    state.save(path)

    args = cli._build_parser().parse_args(["agent", "--out", str(parent), "--chapter", "2"])
    assert run_agent_command(args) == 0
    out = capsys.readouterr().out
    assert "resume: inkstone agent --out " in out
    assert "--chapter 2 --answer" in out


def test_resuming_an_old_parent_out_dir_chapter_checkpoint_uses_the_chapter_dir(
    tmp_path, monkeypatch
):
    """Old checkpoints may carry out_dir=<parent>; a resume must not keep writing there."""
    from core.agent.chapters import chapter_state_path
    from core.agent.loop import fresh_state
    from core.agent.state import AgentState

    parent = tmp_path / "book-out"
    state = fresh_state(
        SOURCE,
        source_path="book.txt",
        out_dir=str(parent),  # deliberately the old, buggy value
        image_budget=4,
        max_turns=12,
        chapter_index=0,
        chapter_heading="第一章",
    )
    state.save(chapter_state_path(parent, 0))

    assert _run_cli(tmp_path, monkeypatch) == 0
    loaded = AgentState.load(chapter_state_path(parent, 0))
    assert Path(loaded.out_dir) == parent / "chapters" / "chapter_0000"
    assert (parent / "chapters" / "chapter_0000" / "agent_trace.jsonl").is_file()
    assert not (parent / "agent_trace.jsonl").exists()
