"""Chapter-scoped checkpoints for the director.

This is the minimum multi-chapter scaffolding, not a combined-book planner. A
chapter gets its own run directory under ``<out>/chapters/chapter_NNNN/`` with
the same claim: one `agent_state.json`, one CAS/review packet, one export. The
parent `<out>/chapters/index.json` is a small index of chapter runs; it is not a
second checkpoint.

Why separate directories: `plan_pages` replaces the current plan, and running
two chapters in one state would either lose chapter N's pages or mix both
chapters into one plan. Separate chapter runs keep resume, budgets and gates
honest per chapter. Binding the chapters into one book is deliberately left to
the next release.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from core.comic.atomic import atomic_write_text
from core.comic.segmentation import source_units

INDEX_NAME = "index.json"
CHAPTERS_DIR = "chapters"


@dataclass(frozen=True)
class ChapterSlice:
    index: int
    heading: str
    text: str


class ChapterError(ValueError):
    """The requested chapter does not exist or the index is malformed."""


def chapter_slices(source: str) -> list[ChapterSlice]:
    """Split source text with the same units the pipeline/director use."""
    units = source_units(source)
    if not units and source.strip():
        return [ChapterSlice(index=0, heading="", text=source)]
    return [
        ChapterSlice(index=index, heading=unit.heading, text=unit.text)
        for index, unit in enumerate(units)
    ]


def chapter_slice(source: str, index: int) -> ChapterSlice:
    chapters = chapter_slices(source)
    if index < 0 or index >= len(chapters):
        raise ChapterError(f"chapter {index} is out of range (0..{len(chapters) - 1})")
    return chapters[index]


def chapter_root(out_dir: str | Path, index: int) -> Path:
    return Path(out_dir) / CHAPTERS_DIR / f"chapter_{index:04d}"


def chapter_state_path(out_dir: str | Path, index: int) -> Path:
    return chapter_root(out_dir, index) / "agent_state.json"


def chapter_index_path(out_dir: str | Path) -> Path:
    return Path(out_dir) / CHAPTERS_DIR / INDEX_NAME


def read_chapter_index(out_dir: str | Path) -> dict:
    path = chapter_index_path(out_dir)
    if not path.is_file():
        return {"schema": 1, "chapters": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "chapters": {}}
    if not isinstance(payload, dict) or not isinstance(payload.get("chapters"), dict):
        return {"schema": 1, "chapters": {}}
    return payload


def write_chapter_entry(out_dir: str | Path, index: int, entry: dict) -> Path:
    """Upsert one chapter's status row in the parent index, atomically."""
    root = Path(out_dir) / CHAPTERS_DIR
    root.mkdir(parents=True, exist_ok=True)
    payload = read_chapter_index(out_dir)
    chapters = dict(payload.get("chapters") or {})
    chapters[str(index)] = dict(entry)
    payload = {"schema": 1, "chapters": dict(sorted(chapters.items()))}
    path = root / INDEX_NAME
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


__all__ = [
    "CHAPTERS_DIR",
    "INDEX_NAME",
    "ChapterError",
    "ChapterSlice",
    "chapter_index_path",
    "chapter_root",
    "chapter_slice",
    "chapter_slices",
    "chapter_state_path",
    "read_chapter_index",
    "write_chapter_entry",
]
