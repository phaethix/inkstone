"""The image-model text gate is a function, not a prompt instruction."""

import ast
from pathlib import Path

from core.comic.page_prompt import finalize_image_prompt
from tests.prompt_redlines import assert_positive_image_prompt

ROOT = Path(__file__).resolve().parents[1]
STRESS = (
    'She waits by the rail; source: "倚着栏杆". '
    "The line of dialogue hangs in the air. "
    "comic panel, speech bubble, chrome border, design sheet. "
    "no white borders, avoid captions."
)


def test_finalize_image_prompt_drops_quotes_chrome_and_prohibitions():
    prompt = finalize_image_prompt(STRESS)
    assert_positive_image_prompt(prompt)
    assert "edge-to-edge" in prompt
    assert "倚着栏杆" not in prompt


def test_finalize_image_prompt_stays_positive_when_reapplied():
    once = finalize_image_prompt("a woman on a balcony at dusk")
    assert_positive_image_prompt(finalize_image_prompt(once))


def test_finalize_image_prompt_keeps_an_empty_input_empty():
    assert finalize_image_prompt("") == ""


def test_shipped_image_renderers_return_through_the_gate():
    source = (ROOT / "core/comic/page_prompt.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    required = {"render_finished_page_prompt", "render_page_panel_prompt"}
    found: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in required:
            continue
        found.add(node.name)
        calls = [
            call.func.id
            for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        ]
        assert "finalize_image_prompt" in calls or "_positive_image_prompt" in calls, node.name
    assert found == required
