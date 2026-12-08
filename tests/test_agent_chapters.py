"""Multi-chapter scaffolding: chapter slices, scoped state, resume index."""

from __future__ import annotations

import json
import sys

import pytest

from core.agent.chapters import (
    ChapterError,
    chapter_index_path,
    chapter_slice,
    chapter_slices,
    chapter_state_path,
    read_chapter_index,
    write_chapter_entry,
)
from core.agent.loop import fresh_state
from core.agent.state import AgentState

SOURCE = "第一章\n甲在门口。\n\n第二章\n乙望着天。"


def test_chapter_slices_and_out_of_range():
    chapters = chapter_slices(SOURCE)
    assert [chapter.heading for chapter in chapters] == ["第一章", "第二章"]
    assert "甲在门口" in chapter_slice(SOURCE, 0).text
    assert "乙望着天" in chapter_slice(SOURCE, 1).text
    assert "甲在门口" not in chapter_slice(SOURCE, 1).text
    try:
        chapter_slice(SOURCE, 2)
    except ChapterError as exc:
        assert "out of range" in str(exc)
    else:
        raise AssertionError("out-of-range chapter must fail")


def test_chapter_state_path_is_isolated_and_chapter_index_upserts(tmp_path):
    path = chapter_state_path(tmp_path, 1)
    assert path.parent.name == "chapter_0001"
    assert path != chapter_state_path(tmp_path, 0)

    write_chapter_entry(
        tmp_path,
        1,
        {"index": 1, "status": "completed", "export_path": "comic.pdf", "turns": 3},
    )
    write_chapter_entry(
        tmp_path,
        0,
        {"index": 0, "status": "paused", "export_path": "", "turns": 2},
    )
    write_chapter_entry(
        tmp_path,
        1,
        {"index": 1, "status": "completed", "export_path": "comic.pdf", "turns": 4},
    )

    payload = read_chapter_index(tmp_path)
    assert list(payload["chapters"]) == ["0", "1"]
    assert payload["chapters"]["1"]["turns"] == 4
    assert json.loads(chapter_index_path(tmp_path).read_text(encoding="utf-8")) == payload


def test_a_chapter_scoped_state_reads_only_its_chapter(tmp_path):
    selected = chapter_slice(SOURCE, 1)
    state = fresh_state(
        selected.text,
        source_path="book.txt",
        out_dir=str(chapter_state_path(tmp_path, 1).parent),
        image_budget=4,
        max_turns=8,
        chapter_index=1,
        chapter_heading=selected.heading,
    )
    assert state.chapter_index == 1
    assert state.chapter_heading == "第二章"
    state.chapters[0].read = True
    state.chapters[0].text = selected.text
    assert "乙望着天" in state.read_text()
    assert "甲在门口" not in state.read_text()

    path = chapter_state_path(tmp_path, 1)
    state.save(path)
    loaded = AgentState.load(path)
    assert loaded.chapter_index == 1
    assert loaded.chapter_heading == "第二章"
    assert "乙望着天" in loaded.read_text()
    assert "甲在门口" not in loaded.read_text()


def test_cli_chapter_status_reads_the_chapter_checkpoint(tmp_path, monkeypatch, capsys):
    from core import cli

    path = chapter_state_path(tmp_path, 1)
    state = AgentState(out_dir=str(path.parent), chapter_index=1, chapter_heading="第二章")
    state.save(path)

    monkeypatch.setattr(
        sys,
        "argv",
        ["inkstone", "agent", "--out", str(tmp_path), "--chapter", "1", "--status"],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "status: running" in out
    assert "chapter: 1 第二章" in out
