# Web UI

```bash
uv run inkstone web
# http://127.0.0.1:8000
# Agent skeleton: http://127.0.0.1:8000/agent
```

The UI is stdlib `http.server` plus the same `web/index.html` that GitHub
Pages serves in demo mode. No extra pip package is required. Default bind is
loopback. A non-loopback bind needs the LAN flags in
[configuration.md](configuration.md).

The same file runs as a static demo at
[phaethix.github.io/inkstone](https://phaethix.github.io/inkstone/). Pages has
no backend: generation, Agent answers, and `/api/*` exist only on a local
`inkstone web` process.

## What ships

- Paste a novel and generate through the batch pipeline.
- Sample-gate decisions, character review, continuity review, and page regen.
- Planning-only harness A/B and sequence views.
- `/agent` lists local director runs, shows status / budgets / gates / recent
  trace, and can answer a waiting director through the same loop as
  `inkstone agent --answer`.

Starting a director run, streaming turns, and confirmed letter/export buttons
from the browser are next-tag work. The CLI and MCP remain the full Agent
surface. Details: [guides/web-agent.md](guides/web-agent.md).

## Routes

From `web/server.py`:

| Method | Path | Role |
|---|---|---|
| `GET` | `/` | `web/index.html` |
| `GET` | `/agent` | `web/agent.html` |
| `GET` | `/api/health` | Liveness plus whether providers are configured |
| `GET` | `/api/agents` | Root-level `agent_state.json` runs under `comic_out/` |
| `GET` | `/api/agent/<id>` | Checkpoint status, gates, budgets, recent trace; no model call |
| `POST` | `/api/agent/<id>/answer` | `{answer}` resumes a waiting director |
| `POST` | `/api/generate` | Start a batch generate job |
| `GET` | `/api/job/<id>` | Job status, panels, review fields |
| `POST` | `/api/job/<id>/stop` | Cooperative cancel |
| `GET` | `/api/projects` | Projects from `comic_out/*/state.json` |
| `GET` | `/api/project/<id>/gate` | Persisted sample-gate status |
| `POST` | `/api/project/<id>/gate` | Record a gate decision or audited approval |
| `POST` | `/api/project/<id>/review` | Alias merge or dismiss |
| `POST` | `/api/project/<id>/ledger/confirm` | Confirm a continuity review |
| `POST` | `/api/project/<id>/regen` | Redraw stale or selected pages |
| `GET` | `/api/experiments` | Planning-only A/B experiments |
| `GET` | `/api/experiment/<id>` | One experiment; labels hidden until picked |
| `POST` | `/api/experiment/<id>/pick` | Record the human A/B choice |
| `POST` | `/api/experiment/<id>/compose` | Materialise the picked harness |
| `GET` | `/api/sequences` | Sequential-recursion runs |
| `GET` | `/api/sequence/<id>` | Rounds, candidates, checkpoints |
| `POST` | `/api/sequence/<id>/pick` | Current-round selection |
| `POST` | `/api/sequence/<id>/advance` | Compose and plan the next round |
| `GET` | `/files/<path>` | Path-safe generated artifacts |
| `GET` | `/assets/<path>` | Path-safe files under `assets/` |

Run ids are validated and resolved under the output directory. Answer requires
configured provider credentials; a missing key answers 503. The Agent page
never clears a gate, exports, draws, or plans.
