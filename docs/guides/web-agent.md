# Web Agent tab (local skeleton)

This is the smallest local Web surface for the director. It is a **read/answer
operator view**, not a browser-hosted model runtime and not a SaaS console.

## What ships

- `GET /agent` serves `web/agent.html`.
- A nav entry “Agent” in `web/index.html` (hidden on the static GitHub Pages
  build, which has no backend).
- `GET /api/agents` lists root-level `agent_state.json` runs under
  `comic_out/`.
- `GET /api/agent/<project_id>` returns the same checkpoint fields as
  `inkstone agent --status`, the recomputed gate state, budget counters, team
  handoff count and the last 30 trace rows.
- `POST /api/agent/<project_id>/answer` takes `{"answer": "..."}` and resumes a
  waiting run through `core.agent.operator.run_answer` — the same loop and
  providers as `inkstone agent --answer`. The request can take minutes because
  it is a real model run; there is no streaming yet.
- The page shows status, budgets, gates, pending question, answer form and
  trace. It never clears a gate, exports, draws or plans.

## Safety boundary

- The Web UI stays local-first: stdlib `http.server`, no new cloud dependency.
- Run ids are validated by `validate_project_id` and resolved under
  `OUTPUT_DIR`; the browser cannot choose an arbitrary path.
- Answer requires configured provider credentials; a missing key answers 503.
- Export and lettering remain CLI/MCP-confirmed operations. A browser button
  that calls them is next-tag work.
- The page is read/answer only; live streaming of director turns and a
  start-run form are deliberately deferred.

## Manual check

```bash
uv run inkstone web
# open http://127.0.0.1:8000/agent
```

The page lists `comic_out/*/agent_state.json`; select a run, inspect gates and
trace, answer a pending question. Tests:
`tests/test_web_agent.py` covers the page route, list/status payload, missing
run, credentials failure, and the operator answer call.

## Next tagged release

- Start a fresh director run from the browser (with budget confirmation).
- Stream `agent_trace.jsonl` instead of polling after an answer.
- Confirmed local letter/export buttons through the same operator/MCP tools.
- Multi-chapter index view over `<out>/chapters/index.json`.
