"""Issue #102 — the web results grid reads generated panels in book order.

``panel_compose`` keys are ``cNNNN-pMMMM-gKKKK``. ``panel_index`` is the index
on one page and restarts at 0 for the next page, so the old
``(chunk_index, panel_index)`` sort interleaved pages.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from core.schemas import GeneratedPanel, ProjectState
from web import server


def _state_with_panels(tmp_path: Path) -> ProjectState:
    state = ProjectState(project_id="order", out_dir=str(tmp_path), source_path="book.txt")
    # A real run stores these exact keys. Each file must exist for the job to
    # include it, so write one byte per panel.
    keys = [
        ("c0000-p0000-g0000", 0, 0),
        ("c0000-p0000-g0001", 0, 1),
        ("c0000-p0001-g0000", 1, 0),
        ("c0000-p0001-g0001", 1, 1),
    ]
    for key, page_index, panel_index in keys:
        path = tmp_path / "panels" / f"{key}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        state.generated.panels[key] = GeneratedPanel(
            local=str(path),
            chunk_index=0,
            page_index=page_index,
            panel_index=panel_index,
            source_panel_id=key,
        )
    return state


def test_panel_reading_order_parses_page_and_panel_keys(tmp_path):
    state = _state_with_panels(tmp_path)
    ordered = [
        key
        for key, _panel in sorted(state.generated.panels.items(), key=server.panel_reading_order)
    ]
    assert ordered == [
        "c0000-p0000-g0000",
        "c0000-p0000-g0001",
        "c0000-p0001-g0000",
        "c0000-p0001-g0001",
    ]


def test_fill_job_uses_reading_order(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    state = _state_with_panels(tmp_path)
    proj = SimpleNamespace(
        state=state,
        webtoon=None,
        pdf=None,
        reader=None,
        project_id="order",
    )
    job: dict = {}
    server._fill_job_from_project(job, proj)
    assert [panel["id"] for panel in job["panels"]] == [
        "c0000-p0000-g0000",
        "c0000-p0000-g0001",
        "c0000-p0001-g0000",
        "c0000-p0001-g0001",
    ]


def test_panel_reading_order_falls_back_for_legacy_keys():
    class Legacy:
        chunk_index = 2
        panel_index = 5
        page_index = None

    assert server.panel_reading_order(("legacy-key", Legacy())) == (2, 5, 5, "legacy-key")
