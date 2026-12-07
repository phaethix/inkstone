"""Tools the comic director may call.

Each tool mutates ``AgentState`` and returns a short observation. A refused
call is an observation too, so the director can pick a legal action next turn.
Layout, lettering and PDF binding stay in the existing engines.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from core.agent.state import AgentState, PanelArt
from core.comic.export import ExportEngine
from core.comic.page_compose import compose_page_panels
from core.comic.segmentation import source_units
from core.schemas import (
    ComicPagePlan,
    PagePanelSpec,
    StoryElements,
    to_tool_schema,
)
from core.screenwriter import extract_story_elements, plan_comic_pages

ActionName = Literal[
    "read_chapter",
    "extract_cast",
    "plan_pages",
    "render_panel",
    "review_panel",
    "redraw_panel",
    "ask_user",
    "export",
    "finish",
]

MAX_REDRAWS = 2
EXCERPT_CHARS = 2000
PANEL_BUDGET = 4


class Decision(BaseModel):
    """One director turn: which tool to run, and the arguments that tool uses."""

    model_config = ConfigDict(extra="ignore")

    action: ActionName
    chapter_index: int = 0
    panel_id: str = ""
    note: str = ""
    question: str = ""
    summary: str = ""


class PanelReview(BaseModel):
    """What the vision call says about one rendered panel."""

    model_config = ConfigDict(extra="ignore")

    consistent: bool
    redraw: bool = False
    issues: list[str] = Field(default_factory=list)
    note: str = ""


DECIDE_TOOL = to_tool_schema(
    Decision,
    "decide",
    "Choose the single next production step from the current comic state.",
)
REVIEW_TOOL = to_tool_schema(
    PanelReview,
    "review_panel",
    "Look at one comic panel and say whether the drawn characters match the cast.",
)
DECIDE_CHOICE = {"type": "function", "function": {"name": "decide"}}
REVIEW_CHOICE = {"type": "function", "function": {"name": "review_panel"}}

DIRECTOR_PROMPT = """\
You direct a novel-to-comic production. Each turn you must call decide exactly once.
Choose from the state you are shown. Do not repeat a step the state already finished.

Actions:
- read_chapter: read one unread chapter before using it. chapter_index is 0-based.
- extract_cast: extract characters and settings from chapters that have been read.
- plan_pages: plan comic pages from the cast and the read text.
- render_panel: draw one planned panel. Costs one image call.
  Pass panel_id when more than one panel is pending.
- review_panel: look at a rendered panel and record whether it matches the cast.
- redraw_panel: draw a panel again when its review requested a redraw,
  or when note says why. Costs one image call. At most 2 redraws per panel.
- ask_user: pause and ask one question when a name or a style choice is ambiguous.
- export: compose rendered panels into a PDF. Panels that were never drawn are skipped.
- finish: stop after a successful export. Put a one-line summary in summary.

When image_calls_remaining is 0, do not render or redraw.
Export what exists, or finish if it is already exported.
Use only panel_id values that appear in the state.
"""


def _elements(state: AgentState) -> StoryElements:
    return StoryElements(
        characters=list(state.characters),
        settings=list(state.settings),
        style_guide=state.style_guide,
    )


def _find_spec(state: AgentState, panel_id: str) -> tuple[ComicPagePlan, PagePanelSpec] | None:
    if state.pages is None:
        return None
    for page in state.pages.pages:
        for spec in page.panels:
            if spec.panel_id == panel_id:
                return page, spec
    return None


def _pending_panel_id(state: AgentState) -> str:
    if state.pages is None:
        return ""
    for page in state.pages.pages:
        for spec in page.panels:
            art = state.panel(spec.panel_id)
            if art is None or not art.path:
                return spec.panel_id
    return ""


def _unreviewed_panel_id(state: AgentState) -> str:
    for art in state.panels:
        if art.path and art.consistent is None:
            return art.panel_id
    return ""


def panel_prompt(state: AgentState, spec: PagePanelSpec, note: str = "") -> str:
    """L1 appearance text plus the panel action. No reference image is invented."""
    parts: list[str] = []
    style = state.style_guide.strip() or (
        "clean black ink line art, soft cel shading, flat colors, cinematic comic panel"
    )
    parts.append(style)
    known = {character.name: character for character in state.characters}
    for name in spec.characters:
        character = known.get(name)
        if character is not None and character.l1_prompt.strip():
            parts.append(f"{name}: {character.l1_prompt.strip()}")
    if spec.setting_ref.strip():
        parts.append(spec.setting_ref.strip())
    if spec.action.strip():
        parts.append(spec.action.strip())
    if note.strip():
        parts.append(note.strip())
    parts.append("single comic panel, no speech balloons, no captions, no letters")
    return ". ".join(parts)


def _png_data_url(path: Path) -> str:
    with Image.open(path) as image:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


async def _review_image(chat, state: AgentState, art: PanelArt) -> PanelReview:
    found = _find_spec(state, art.panel_id)
    action = found[1].action if found else ""
    names = ", ".join(found[1].characters) if found else ""
    messages = [
        {
            "role": "system",
            "content": (
                "You review one comic panel image against the cast description. "
                "Request a redraw only when a named character is missing, the wrong "
                "species, or clearly contradicts the appearance text. Call review_panel."
            ),
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Panel {art.panel_id}. Action: {action}. "
                        f"Characters: {names}. Prompt: {art.prompt}"
                    ),
                },
                {"type": "image_url", "image_url": {"url": _png_data_url(Path(art.path))}},
            ],
        },
    ]
    raw = await chat.chat_function_call(messages, [REVIEW_TOOL], REVIEW_CHOICE)
    return PanelReview.model_validate(raw)


async def _draw(state: AgentState, image, spec: PagePanelSpec, art: PanelArt, note: str) -> str:
    if state.remaining_images() <= 0:
        return "image budget is spent; export the panels already drawn, or finish"
    prompt = panel_prompt(state, spec, note)
    try:
        output = await image.generate_single_image(prompt)
    except Exception as exc:  # noqa: BLE001 — the director must see a failed draw
        return f"render failed: {type(exc).__name__}: {exc}"
    directory = Path(state.out_dir) / "agent_panels"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{spec.panel_id}.png"
    output.save(str(path))
    art.prompt = prompt
    art.path = str(path)
    art.consistent = None
    art.redraw_requested = False
    art.issues = []
    art.review_note = ""
    state.image_calls += 1
    return f"drew {spec.panel_id} ({state.remaining_images()} image calls left)"


def _read_chapter(state: AgentState, index: int) -> str:
    chapter = state.chapter(index)
    if chapter is None:
        last = len(state.chapters) - 1
        return f"no chapter {index}; valid indexes are 0..{last}"
    if chapter.read:
        return f"chapter {index} was already read ({chapter.chars} chars)"
    units = source_units(state.source_text)
    if index >= len(units):
        return f"no chapter {index}"
    chapter.text = units[index].text
    chapter.read = True
    chapter.chars = len(chapter.text)
    excerpt = chapter.text.strip()[:EXCERPT_CHARS]
    heading = f"{chapter.heading}: " if chapter.heading else ""
    return f"read chapter {index}. {heading}{excerpt}"


def _merge_cast(state: AgentState, elements: StoryElements) -> None:
    by_name = {character.name: character for character in state.characters}
    for character in elements.characters:
        by_name[character.name] = character
    state.characters = list(by_name.values())
    by_setting = {setting.name: setting for setting in state.settings}
    for setting in elements.settings:
        by_setting[setting.name] = setting
    state.settings = list(by_setting.values())
    if elements.style_guide.strip():
        state.style_guide = elements.style_guide.strip()


async def _extract_cast(state: AgentState, chat) -> str:
    text = state.read_text()
    if not text.strip():
        return "read a chapter before extracting the cast"
    elements = await extract_story_elements(text, chat=chat)
    _merge_cast(state, elements)
    names = ", ".join(character.name for character in state.characters) or "none"
    return f"cast: {names}"


async def _plan_pages(state: AgentState, chat) -> str:
    if not state.characters and not state.settings:
        return "extract the cast before planning pages"
    text = state.read_text()
    if not text.strip():
        return "read a chapter before planning pages"
    pages = await plan_comic_pages(
        text,
        _elements(state),
        chat=chat,
        lettering=False,
        panel_budget=PANEL_BUDGET,
        enforce_budget=True,
    )
    if not pages.pages or not any(page.panels for page in pages.pages):
        return "planner returned no panels"
    state.pages = pages
    known = {spec.panel_id for page in pages.pages for spec in page.panels}
    state.panels = [art for art in state.panels if art.panel_id in known]
    ids = [spec.panel_id for page in pages.pages for spec in page.panels]
    return "planned panels: " + ", ".join(ids)


async def _render(state: AgentState, image, panel_id: str, note: str, *, redraw: bool) -> str:
    if not panel_id:
        panel_id = _pending_panel_id(state) if not redraw else ""
    if not panel_id:
        return "pass a panel_id" if redraw else "nothing left to draw"
    found = _find_spec(state, panel_id)
    if found is None:
        return f"unknown panel {panel_id}"
    page, spec = found
    art = state.panel(panel_id)
    if art is None:
        if redraw:
            return f"{panel_id} has not been drawn yet"
        art = PanelArt(panel_id=panel_id, page_id=page.page_id)
        state.panels.append(art)
    if redraw:
        if not art.path:
            return f"{panel_id} has not been drawn yet"
        if art.redraws >= MAX_REDRAWS:
            return f"{panel_id} already used {MAX_REDRAWS} redraws"
        if not art.redraw_requested and not note.strip():
            return f"{panel_id} was not flagged for redraw; pass note to explain why"
    elif art.path:
        return f"{panel_id} is already drawn; review it or redraw it"
    message = await _draw(state, image, spec, art, note)
    if redraw and message.startswith("drew "):
        art.redraws += 1
    return message


async def _review(state: AgentState, chat, panel_id: str) -> str:
    if not panel_id:
        panel_id = _unreviewed_panel_id(state)
    art = state.panel(panel_id) if panel_id else None
    if art is None or not art.path:
        return "draw a panel before reviewing it"
    try:
        review = await _review_image(chat, state, art)
    except Exception as exc:  # noqa: BLE001 — a failed look must not kill the run
        art.consistent = False
        art.redraw_requested = False
        art.review_note = f"review failed: {type(exc).__name__}"
        return art.review_note
    art.consistent = review.consistent
    art.redraw_requested = review.redraw
    art.issues = list(review.issues)
    art.review_note = review.note
    flag = "redraw" if review.redraw else "keep"
    issues = "; ".join(review.issues)
    detail = f" ({issues})" if issues else ""
    return f"{art.panel_id}: {flag}{detail}. {review.note}".strip()


def _export(state: AgentState) -> str:
    if state.pages is None:
        return "plan pages before exporting"
    page_dir = Path(state.out_dir) / "agent_pages"
    page_dir.mkdir(parents=True, exist_ok=True)
    for old in page_dir.glob("page_*.png"):
        old.unlink()
    written = 0
    skipped: list[str] = []
    for page in state.pages.pages:
        images: list[Image.Image] = []
        missing = False
        try:
            for spec in page.panels:
                art = state.panel(spec.panel_id)
                if art is None or not art.path or not Path(art.path).is_file():
                    missing = True
                    skipped.append(spec.panel_id)
                    break
                images.append(Image.open(art.path).convert("RGB"))
            if missing or not images:
                continue
            number = written + 1
            compose_page_panels(
                page,
                images,
                page_dir / f"page_{number:02d}.png",
                page_dir / f"lettered_{number:02d}.png",
                lettering=False,
            )
            written += 1
        finally:
            for image in images:
                image.close()
    if written == 0:
        return "no rendered page to export"
    pdf = str(Path(state.out_dir) / "comic.pdf")
    ExportEngine().export_pdf(page_dir, pdf)
    state.export_path = pdf
    extra = f"; skipped {', '.join(skipped)}" if skipped else ""
    return f"exported {written} page(s) to {pdf}{extra}"


async def execute(state: AgentState, decision: Decision, chat, image) -> str:
    """Run ``decision`` against ``state``. Refusals stay in the observation."""
    action = decision.action
    if action == "read_chapter":
        return _read_chapter(state, decision.chapter_index)
    if action == "extract_cast":
        return await _extract_cast(state, chat)
    if action == "plan_pages":
        return await _plan_pages(state, chat)
    if action == "render_panel":
        return await _render(state, image, decision.panel_id, decision.note, redraw=False)
    if action == "review_panel":
        return await _review(state, chat, decision.panel_id)
    if action == "redraw_panel":
        return await _render(state, image, decision.panel_id, decision.note, redraw=True)
    if action == "ask_user":
        question = decision.question.strip()
        if not question:
            return "ask_user needs a question"
        state.pending_question = question
        state.status = "awaiting_user"
        return f"paused for the user: {question}"
    if action == "export":
        return _export(state)
    if action == "finish":
        if not state.export_path:
            return "export the comic before finish"
        state.status = "completed"
        summary = decision.summary.strip() or "comic ready"
        return summary
    return f"unknown action {action}"
