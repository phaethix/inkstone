# Self-check — packaging hygiene and recruiter demo

- Date: 2026-12-08
- Scope: `phaethix/inkstone` `main`, after the Agent-director refactor
- Pre-pass tip: `5c13d8083de3fb46998c754cf538066a89f9a523` (CI/Eval/Pages green)
- Release: `v0.2.0` at `2414122dce61814b1f3dd89c544b2eda35b47c84`
- Design/checklist: [`docs/design/2026-12-08-packaging-and-demo.md`](../design/2026-12-08-packaging-and-demo.md)

## A1 — #96–#103 resolved

All eight issues now have an evidence-backed comment and are **closed**. Each
comment cites the fix commit(s), what landed, and the pytest command/result.

| Issue | State | Fix commit(s) | Test evidence |
|---|---|---|---|
| [#96](https://github.com/phaethix/inkstone/issues/96) | closed | `ff4164f` | `tests/test_prompt_source_quotes.py` — 7 passed |
| [#97](https://github.com/phaethix/inkstone/issues/97) | closed | `ff4164f`, `73a124d`, `7e8fefb` | `tests/test_skipped_pages.py` — 5 passed; panel-policy retry test — 1 passed; `tests/test_panel_page_resume.py` — 11 passed |
| [#98](https://github.com/phaethix/inkstone/issues/98) | closed | `ff4164f`, `73a124d` | `tests/test_skipped_pages.py` — 5 passed; redraw-re-enters-export assertion |
| [#99](https://github.com/phaethix/inkstone/issues/99) | closed | `ff4164f`, `0f5a663` | `tests/test_panel_page_resume.py` — 11 passed; prompt-change pipeline test — 1 passed |
| [#100](https://github.com/phaethix/inkstone/issues/100) | closed | `ff4164f` | panel-size fallback test — 1 passed |
| [#101](https://github.com/phaethix/inkstone/issues/101) | closed | `ff4164f` | `tests/test_estimate_progress.py` — 8 passed |
| [#102](https://github.com/phaethix/inkstone/issues/102) | closed | `ff4164f` | `tests/test_web_panel_order.py` — 3 passed |
| [#103](https://github.com/phaethix/inkstone/issues/103) | closed | `ff4164f` | `tests/test_cli_fresh.py` — 8 passed |

Issue comments (IDs):
`7511837843`, `7511842690`, `7511845810`, `7511848734`, `7511851611`,
`7511854523`, `7511857403`, `7511860036`.

No partial deferral was needed: each original scope is covered by a regression
test that fails on the old behavior. No issue was closed without a SHA/test.

## A2 — repository metadata

`gh repo view phaethix/inkstone` now reports:

> Vertical comic-production Agent: a model-directed, budgeted, gated,
> recoverable director over a free, no-GPU novel-to-comic tool chain (Agnes,
> pluggable providers).

Topics added: `ai-agent`, `llm-agent`, `human-in-the-loop`, `comic-production`.
Existing topics (Agnes, comic, manga, local-first, etc.) are unchanged.

## A3 — release v0.2.0

Tag and release exist and agree with the package:

| Item | Value |
|---|---|
| Tag | `v0.2.0` (annotated) |
| Tag target | `2414122dce61814b1f3dd89c544b2eda35b47c84` |
| Release | https://github.com/phaethix/inkstone/releases/tag/v0.2.0 |
| `pyproject.toml` | `version = "0.2.0"` |
| `uv.lock` | package version `0.2.0` |
| MCP fallback | `FALLBACK_VERSION = "0.2.0"` |
| README badge | release `v0.2.0`, linking the release |

Tagging `v0.1.0` was rejected: `CHANGELOG.md` already had a historical
`[0.1.0] - 2026-07-20` section, and no tag existed. `v0.2.0` is the honest next
version.

CI on the tagged SHA `2414122`:

| Workflow | Run | Result |
|---|---|---|
| CI | https://github.com/phaethix/inkstone/actions/runs/48026646500 | success (3.10, 3.11, 3.12; lint, format, pytest, eval gate) |
| Eval | https://github.com/phaethix/inkstone/actions/runs/48026646391 | success (clean fixture + gate regression) |
| Pages | https://github.com/phaethix/inkstone/actions/runs/48026646334 | success |

Release notes list the known limits (Web Agent tab, multi-chapter planning,
panel L2 references, density/PageScript prototypes) instead of claiming them.

## B1 — recordable CLI demo

Chosen deliverable: **B1**. B2 (Web Agent tab) is deferred and documented as
“CLI-first; Web Agent next”; no second agent implementation was added.

`examples/agent_demo.sh` now supports:

| Command | What it does |
|---|---|
| `inspect` | strict eval on the committed fixture, `inkstone verify`, `agent --status`, manifest budgets/gates/CAS/knowledge, first trace turn, prompt digest, manifest counts — no key, no network |
| `gates` | clean fixture passes; `agent_gate_blocked` must exit 1; script fails if the gate regression stops failing |
| `run` | live director run with `--image-budget 4 --chat-budget 20 --max-turns 16 --require-review`; requires a free `AGNES_API_KEY` |
| `status` | `agent --status`, no model call |
| `resume` | re-run the same `--out` with the same caps |
| `eval` | strict eval over the saved live run |

A gap found while making the demo honest: `inkstone verify` rejected agent
manifest stages (`agent.render_panel`, `agent.compose_page`, `agent.export`),
so a valid director store looked corrupt. Fixed by adding
`AGENT_MANIFEST_STAGES` to `manifest_stages()`; locked by
`tests/test_agent_artifacts.py::test_the_agent_fixture_store_verifies_with_the_project_catalog`.
`inkstone verify --out tests/fixtures/agent_run` now prints `ok`.

`docs/guides/agent-demo.md` has the exact commands, expected eval tail, artifact
map, pause/resume table, a 60-second recruiter script, and the evidence table.

## Verification (local, on `2414122`)

| Command | Result |
|---|---|
| `uv sync --extra dev` | OK; installed `inkstone==0.2.0` |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 400 files already formatted |
| `uv run pytest` | **1727 passed, 12 skipped** |
| `inkstone eval --run tests/fixtures/agent_run --strict` | 14 pass, 0 warn, 0 fail, 0 absent |
| `inkstone eval --run tests/fixtures/agent_gate_blocked --strict` | exit 1; `export_gate_clear` fail |
| `inkstone verify --out tests/fixtures/agent_run` | `ok` |
| `./examples/agent_demo.sh inspect` | exit 0, no key/network |
| `./examples/agent_demo.sh gates` | exit 0; asserts blocked fixture exit 1 |

## Remaining open

| Item | Status |
|---|---|
| Web Agent tab | Open, ROADMAP milestone F. CLI-first is stated in README/guide. |
| Multi-chapter planning | Open, milestone G. Not expanded in this pass. |
| Agent panel L2 portrait references | Open, documented consistency ceiling. |
| Density estimate / PageScript / chapter-complete adaptation | Existing prototypes, labelled as such. |
| Generic agent framework / multi-agent / observability | Out of scope, intentionally not started. |

The report itself is a post-release documentation commit; the release tag points
at `2414122` and does not move.

Final docs tip: `bd4b86e6ad670d95f81dd889c9fcc97689a4bec8`.

| Workflow | Run | Result |
|---|---|---|
| CI | https://github.com/phaethix/inkstone/actions/runs/48027310600 | success |
| Eval | https://github.com/phaethix/inkstone/actions/runs/48027310412 | success |
| Pages | https://github.com/phaethix/inkstone/actions/runs/48027310732 | success |

This report commit is documentation-only; if a later doc-only commit moves the
tip, the release SHA above is still the tagged, verified subject.
