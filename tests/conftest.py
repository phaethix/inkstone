"""tests/conftest.py — shared pytest fixtures."""

import pytest


@pytest.fixture(autouse=True)
def _default_render_mode(monkeypatch):
    """Default tests to the product's art-only panel-compose path.

    Legacy storyboard, finished-page, and lettering tests explicitly request
    their own mode. A global storyboard override made tests pass while CI and
    production exercised a different default.
    """
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "panel_compose")
    monkeypatch.setenv("INKSTONE_LETTERING", "0")
