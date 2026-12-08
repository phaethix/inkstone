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


@pytest.fixture
def storyboard_mode(monkeypatch):
    """Opt a legacy module into the storyboard render mode explicitly.

    ``_default_render_mode`` keeps the suite on the product default
    (``panel_compose``). A module whose fake chat only answers the storyboard
    stage declares this fixture in its own autouse fixture instead of relying on
    a global override, so the production default stays covered everywhere else.
    """
    monkeypatch.setenv("INKSTONE_RENDER_MODE", "storyboard")
