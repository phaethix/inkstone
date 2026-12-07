"""Persisted state for one agent-directed comic run.

The director sees ``prompt_view`` only. Source text stays on the state so a
tool can read a chapter, and so a resumed run does not depend on the model
remembering it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.schemas import CharacterAsset, ComicPagePlanSet, Setting

AgentStatus = Literal["running", "awaiting_user", "completed", "paused", "error"]


class ChapterRef(BaseModel):
    """One source chapter the director can ask to read."""

    model_config = ConfigDict(extra="ignore")

    index: int
    heading: str = ""
    chars: int = 0
    read: bool = False
    text: str = ""


class PanelArt(BaseModel):
    """One planned panel and the image the director has drawn for it."""

    model_config = ConfigDict(extra="ignore")

    panel_id: str
    page_id: str
    prompt: str = ""
    path: str = ""
    consistent: bool | None = None
    redraw_requested: bool = False
    redraws: int = 0
    issues: list[str] = Field(default_factory=list)
    review_note: str = ""


class AgentState(BaseModel):
    """Everything a resumed director needs, apart from the providers."""

    model_config = ConfigDict(extra="ignore")

    source_path: str = ""
    source_text: str = ""
    out_dir: str
    image_budget: int = 4
    image_calls: int = 0
    max_turns: int = 16
    turns: int = 0
    status: AgentStatus = "running"
    pending_question: str = ""
    style_guide: str = ""
    chapters: list[ChapterRef] = Field(default_factory=list)
    characters: list[CharacterAsset] = Field(default_factory=list)
    settings: list[Setting] = Field(default_factory=list)
    pages: ComicPagePlanSet | None = None
    panels: list[PanelArt] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    export_path: str = ""
    error: str = ""

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> AgentState:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def remaining_images(self) -> int:
        return max(0, self.image_budget - self.image_calls)

    def chapter(self, index: int) -> ChapterRef | None:
        for chapter in self.chapters:
            if chapter.index == index:
                return chapter
        return None

    def panel(self, panel_id: str) -> PanelArt | None:
        for art in self.panels:
            if art.panel_id == panel_id:
                return art
        return None

    def read_text(self) -> str:
        parts = [chapter.text for chapter in self.chapters if chapter.read and chapter.text.strip()]
        return "\n\n".join(parts)

    def prompt_view(self) -> str:
        """JSON the director sees. Omits unread source text and file paths of no use."""
        pages = []
        if self.pages is not None:
            for page in self.pages.pages:
                panels = []
                for spec in page.panels:
                    art = self.panel(spec.panel_id)
                    panels.append(
                        {
                            "panel_id": spec.panel_id,
                            "action": spec.action,
                            "characters": spec.characters,
                            "rendered": bool(art and art.path),
                            "reviewed": art.consistent is not None if art else False,
                            "redraw_requested": bool(art and art.redraw_requested),
                            "redraws": art.redraws if art else 0,
                            "issues": art.issues if art else [],
                        }
                    )
                pages.append({"page_id": page.page_id, "purpose": page.purpose, "panels": panels})
        payload = {
            "status": self.status,
            "image_calls_remaining": self.remaining_images(),
            "turns_used": self.turns,
            "turn_limit": self.max_turns,
            "chapters": [
                {
                    "index": chapter.index,
                    "heading": chapter.heading,
                    "chars": chapter.chars,
                    "read": chapter.read,
                }
                for chapter in self.chapters
            ],
            "cast": [
                {"name": character.name, "l1_prompt": character.l1_prompt}
                for character in self.characters
            ],
            "settings": [setting.name for setting in self.settings],
            "style_guide": self.style_guide,
            "pages": pages,
            "pending_question": self.pending_question,
            "exported": bool(self.export_path),
            "recent_observations": self.observations[-6:],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)
