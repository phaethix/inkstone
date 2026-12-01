"""tests/test_portrait_anchor.py — a drawn portrait is the character's identity anchor.

Measured on comic_out (2026-11-26): chapter 2 introduced a new character, the
visual bible's content hash changed, ``soft_invalidate_render`` wiped every
portrait, and each one was redrawn by t2i with no reference. 少年 came back
with a different face, so chapter 2 drew a different person than chapter 1.
The same run redrew the cast four times from prompt-text drift alone.

A portrait on disk is kept across text drift, including the per-chunk style
wording. Only a change of image model redraws it, and that redraw is i2i on
the old face.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core.api import ChatProvider, ImageProvider
from core.pipelines.creative_comic import creative_comic
from core.schemas import CharacterAsset, ProjectState


class _Out:
    def __init__(self, shade: int):
        self.shade = shade

    def save(self, path):
        Image.new("RGB", (20, 30), (self.shade, 90, 90)).save(path)


class _DistinctImage(ImageProvider):
    """Every call paints different bytes, so a redraw is visible on disk."""

    def __init__(self):
        self.calls: list[tuple[str, list[str]]] = []

    async def generate_single_image(self, prompt, reference_image_paths=None, size=None, **kw):
        self.calls.append((prompt, list(reference_image_paths or [])))
        return _Out(10 + len(self.calls) * 7)


def _canon(name: str, face: str) -> dict:
    return {"canonical_name": name, "face_lock": face, "gender": "male"}


class _TwoChapterChat(ChatProvider):
    """Chapter 2 adds 李四, which changes the visual bible's content hash."""

    def __init__(self):
        self.second_chapter = False
        self.page_plan_calls = 0

    async def chat_function_call(self, messages, tools, tool_choice, **kw):
        name = tool_choice["function"]["name"]
        text = json.dumps(messages, ensure_ascii=False)
        if name == "extract_story_elements":
            self.second_chapter = "李四" in text
            chars = [{"name": "福贵", "l1_prompt": "a middle-aged farmer", "portrait_prompt": "x"}]
            if self.second_chapter:
                chars.append(
                    {"name": "李四", "l1_prompt": "a thin peddler", "portrait_prompt": "y"}
                )
            return {
                "characters": chars,
                "settings": [{"name": "村口", "scene_prompt": "village entrance at dusk"}],
                "style_guide": "manhua",
            }
        if name == "reconcile_visual_bible":
            canons = [_canon("福贵", "a middle-aged farmer")]
            if self.second_chapter:
                canons.append(_canon("李四", "a thin peddler"))
            return {
                "stages": [],
                "keeps": [],
                "merges": [],
                "color_patches": [],
                "style_guide": "manhua",
                "color": {
                    "palette": [{"name": "ink", "hex": "#1A1A1A", "usage": "lines"}],
                    "lighting": "soft",
                    "forbidden": [],
                },
                "canons": canons,
            }
        if name == "extract_key_beats":
            return {
                "beats": [
                    {
                        "beat_id": "gate",
                        "summary": "福贵 stands at the gate",
                        "must_draw": True,
                        "characters": ["福贵"],
                    }
                ]
            }
        if name == "plan_comic_pages":
            self.page_plan_calls += 1
            return {
                "unit_id": str(self.page_plan_calls),
                "pages": [
                    {
                        "page_id": f"u{self.page_plan_calls}_p0001",
                        "purpose": "gate",
                        "covers_beats": ["gate"],
                        "panels": [
                            {
                                "panel_id": "1",
                                "role": "establishing",
                                "shot": "wide",
                                "action": "福贵 stands at the gate",
                                "characters": ["福贵"],
                                "setting_ref": "村口",
                            }
                        ],
                        "reference_characters": ["福贵"],
                        "setting_refs": ["村口"],
                    }
                ],
            }
        return {}


def _fake_export_pdf(self, page_dir, out="comic.pdf", layout="TwoPageRight", direction="R2L"):
    Path(out).write_bytes(b"%PDF-1.4 fake")
    return out


def _portrait_intents(output_dir: Path) -> list[str]:
    rows = [
        json.loads(line)
        for line in (output_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    return [r["key"] for r in rows if r.get("kind") == "intent" and r["stage"] == "portrait"]


SOURCE = "第一章\n福贵站在村口。\n\n第二章\n李四挑着担子走来，福贵看着他。"


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_new_character_in_a_later_chapter_keeps_earlier_faces(tmp_path, monkeypatch):
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    img = _DistinctImage()
    proj = asyncio.run(
        creative_comic(SOURCE, output_dir=str(tmp_path), chat=_TwoChapterChat(), image=img)
    )

    intents = _portrait_intents(tmp_path)
    assert intents.count("福贵") == 1, f"福贵 was redrawn: {intents}"
    assert "李四" in intents
    assert Path(proj.state.characters["福贵"].portrait_local).is_file()


class _DriftingChat(_TwoChapterChat):
    """Chapter 2 rewrites 福贵's palette notes: prompt text drifts, the person does not."""

    async def chat_function_call(self, messages, tools, tool_choice, **kw):
        out = await super().chat_function_call(messages, tools, tool_choice, **kw)
        if tool_choice["function"]["name"] == "reconcile_visual_bible":
            for canon in out["canons"]:
                if canon["canonical_name"] == "福贵":
                    canon["palette_notes"] = (
                        "earthy browns and faded indigo"
                        if self.second_chapter
                        else "warm ochre and soft gray"
                    )
        return out


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_prompt_text_drift_does_not_redraw_a_portrait(tmp_path, monkeypatch):
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    img = _DistinctImage()
    asyncio.run(creative_comic(SOURCE, output_dir=str(tmp_path), chat=_DriftingChat(), image=img))

    intents = _portrait_intents(tmp_path)
    assert intents.count("福贵") == 1, f"福贵 was redrawn: {intents}"


class _StyleDriftChat(_TwoChapterChat):
    """comic_out: the bible style is empty and each chunk's extract words the
    style differently, so the per-chunk portrait style is LLM text that drifts."""

    async def chat_function_call(self, messages, tools, tool_choice, **kw):
        out = await super().chat_function_call(messages, tools, tool_choice, **kw)
        name = tool_choice["function"]["name"]
        if name == "extract_story_elements":
            out["style_guide"] = "soft watercolor manhua" if self.second_chapter else "manhua"
        if name == "reconcile_visual_bible":
            out["style_guide"] = ""
        return out


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_per_chunk_style_wording_does_not_redraw_a_portrait(tmp_path, monkeypatch):
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    for _ in range(2):
        asyncio.run(
            creative_comic(
                SOURCE, output_dir=str(tmp_path), chat=_StyleDriftChat(), image=_DistinctImage()
            )
        )

    intents = _portrait_intents(tmp_path)
    assert intents.count("福贵") == 1, f"福贵 was redrawn: {intents}"


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_model_change_redraws_a_portrait_on_its_old_face(tmp_path, monkeypatch):
    """A portrait anchored to another image model is redrawn i2i from itself."""
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    first = _DistinctImage()
    asyncio.run(
        creative_comic(SOURCE, output_dir=str(tmp_path), chat=_TwoChapterChat(), image=first)
    )
    state_path = tmp_path / "state.json"
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    old_face = raw["characters"]["福贵"]["portrait_local"]
    raw["portrait_anchors"]["福贵"] = "sha256:previous-image-model"
    state_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    second = _DistinctImage()
    asyncio.run(
        creative_comic(SOURCE, output_dir=str(tmp_path), chat=_TwoChapterChat(), image=second)
    )

    portrait_calls = [refs for prompt, refs in second.calls if "fully open eyes" in prompt]
    assert portrait_calls, "the off-anchor portrait was not redrawn"
    assert all(refs == [old_face] for refs in portrait_calls), portrait_calls


def test_soft_invalidation_keeps_portraits_as_identity_anchors():
    from core.pipelines.reconcile import soft_invalidate_render

    state = ProjectState(
        project_id="p",
        characters={"福贵": CharacterAsset(name="福贵", portrait_local="/a.png")},
    )
    state.generated.portraits["福贵"] = "/a.png"

    soft_invalidate_render(state)

    assert state.characters["福贵"].portrait_local == "/a.png"
    assert state.generated.portraits == {"福贵": "/a.png"}


@patch("core.comic.export.ExportEngine.export_pdf", _fake_export_pdf)
def test_redraw_portrait_command_redraws_on_the_old_face(tmp_path, monkeypatch, capsys):
    """A frozen portrait with a baked-in prop (少年's guitar) needs an explicit
    redraw. It must be i2i on the old face, or the fix costs the identity."""
    from core import cli

    monkeypatch.setenv("INKSTONE_RENDER_MODE", "finished_page")
    asyncio.run(
        creative_comic(
            SOURCE, output_dir=str(tmp_path), chat=_TwoChapterChat(), image=_DistinctImage()
        )
    )
    old_face = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["characters"][
        "福贵"
    ]["portrait_local"]
    before = len(_portrait_intents(tmp_path))

    args = cli._build_parser().parse_args(
        ["identity", "--redraw-portrait", "福贵", "--out", str(tmp_path)]
    )
    assert cli._run_identity(args) == 0
    assert "福贵" in capsys.readouterr().out

    second = _DistinctImage()
    asyncio.run(
        creative_comic(SOURCE, output_dir=str(tmp_path), chat=_TwoChapterChat(), image=second)
    )

    redrawn = _portrait_intents(tmp_path)[before:]
    assert redrawn == ["福贵"], redrawn
    portrait_refs = [refs for prompt, refs in second.calls if "single front view" in prompt]
    assert portrait_refs == [[old_face]], portrait_refs
    # i2i copies the whole reference, prop included, unless the prompt reads
    # as an edit: same person, a new prop-free pose (positive wording only).
    portrait_prompt = next(p for p, _ in second.calls if "single front view" in p)
    assert portrait_prompt.startswith("the same person as the reference image")
    assert "empty open hands" in portrait_prompt


def test_redraw_portrait_rejects_an_unknown_character(tmp_path, capsys):
    from core import cli

    ProjectState(project_id="p").save(tmp_path / "state.json")
    args = cli._build_parser().parse_args(
        ["identity", "--redraw-portrait", "无名", "--out", str(tmp_path)]
    )
    assert cli._run_identity(args) == 1


def test_redraw_portrait_marks_only_the_row_that_owns_the_file(tmp_path):
    """少年@teen reuses 少年's file. Marking it too would draw a second,
    diverging image; redrawing 少年 in place already updates the shared file."""
    from core import cli

    state = ProjectState(
        project_id="p",
        characters={
            "少年": CharacterAsset(name="少年", portrait_local="/p/boy.png"),
            "少年@teen": CharacterAsset(name="少年@teen", portrait_local="/p/boy.png"),
            "少年@adult": CharacterAsset(name="少年@adult", portrait_local="/p/man.png"),
        },
    )
    state.save(tmp_path / "state.json")
    args = cli._build_parser().parse_args(
        ["identity", "--redraw-portrait", "少年", "--out", str(tmp_path)]
    )
    assert cli._run_identity(args) == 0

    marked = ProjectState.load(tmp_path / "state.json").portrait_anchors
    assert sorted(marked) == ["少年", "少年@adult"]
