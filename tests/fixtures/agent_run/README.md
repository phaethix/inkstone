# Agent-run fixture

A completed, scripted director fixture used by the offline eval CI gate. It was recorded by
the actual loop with a scripted chat provider and a fake image provider, then the
paths in `agent_state.json` were rewritten to this directory. No provider call
happens when the fixture is evaluated.

Contents:

- `agent_state.json` — schema 3 checkpoint: budgets, cast, bible, pages, panel
  review verdicts, lettering, gates, knowledge digests, structure evidence.
- `agent_trace.jsonl` — one turn line per decision, with arguments and counters.
- `runs.jsonl` — image intent/result, export and stop audit rows.
- `review/` — manifest, source, prompt/plan evidence, structure report, pages,
  decisions, knowledge provenance digest.
- `cas/` + `index/` — the drawn panel, composed/lettered pages and export as
  content-addressed objects with manifests.
- `agent_panels/`, `agent_pages/`, `agent_export/` — the live files the run
  wrote. `comic.pdf` is intentionally not committed (`.gitignore` excludes PDFs);
  the export bytes are in `cas/`.

`inkstone eval --run tests/fixtures/agent_run --strict` reports 14 metrics, all
`pass`, no `absent`. See `docs/guides/agent-demo.md` for what to inspect.
