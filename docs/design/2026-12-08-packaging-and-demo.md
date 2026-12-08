# Packaging hygiene and recruiter demo — design checklist

- Date: 2026-12-08
- Scope: `phaethix/inkstone` `main`, after the Agent-director refactor
- Chosen optional workstream: **B1 (recordable CLI demo)**. B2 (Web Agent tab) is
  explicitly deferred; no second agent implementation is added.
- No architecture change. The vertical comic-production Agent remains the
  product; no generic framework scope.

## A1 — resolve issues #96–#103

Each issue is closed only with a fix SHA and test evidence. Remote tip before
this pass: `5c13d8083de3fb46998c754cf538066a89f9a523`, CI/Eval/Pages green.

| Issue | Fix commit(s) | Evidence |
|---|---|---|
| #96 | `ff4164f` | `tests/test_prompt_source_quotes.py` (7 passed) |
| #97 | `ff4164f`, `73a124d`, `7e8fefb` | `tests/test_skipped_pages.py` (5), panel-policy retry test, `tests/test_panel_page_resume.py` (11) |
| #98 | `ff4164f`, `73a124d` | `tests/test_skipped_pages.py` (5) |
| #99 | `ff4164f`, `0f5a663` | `tests/test_panel_page_resume.py` (11), panel-compose prompt-change test |
| #100 | `ff4164f` | panel-size fallback test |
| #101 | `ff4164f` | `tests/test_estimate_progress.py` (8) |
| #102 | `ff4164f` | `tests/test_web_panel_order.py` (3) |
| #103 | `ff4164f` | `tests/test_cli_fresh.py` (8) |

Acceptance:
- every issue has a comment with commit SHA(s), behavior landed, and a pytest
  command with its result;
- the issue is closed only after the comment;
- no issue is closed for a partial fix without a remaining checklist.

## A2 — repository metadata

- Description: vertical comic-production Agent, model-directed/budgeted/gated/
  recoverable, free/no-GPU novel→comic tool chain, Agnes + pluggable providers.
- Add topics `ai-agent`, `llm-agent`, `human-in-the-loop`, `comic-production`.
- Do not change stars/download claims (there are none).

Acceptance: `gh repo view` shows the new description and topics.

## A3 — release

Decision: **tag `v0.2.0`** because a historical `0.1.0` section already exists in
`CHANGELOG.md` but no tag was ever cut. Tagging `v0.1.0` now would contradict the
changelog and the package history.

Sequence:
1. Bump `pyproject.toml` and the MCP fallback version to `0.2.0`.
2. README badge/status and ROADMAP milestone H say `v0.2.0`; the release notes
   list known limits (Web Agent tab, multi-chapter planning).
3. Push the release-prep commit; wait for `CI`, `Eval`, `Pages` to pass.
4. Record the CI run IDs in the self-check report; push the report; wait for CI
   on that tip.
5. Create annotated tag `v0.2.0` and a GitHub Release at the verified tip.
6. Confirm `pyproject.toml` version == tag and the release points at the same
   SHA.

Acceptance:
- `git tag --points-at <tip>` contains `v0.2.0`;
- `gh release view v0.2.0` shows notes and the verified SHA;
- README no longer says unreleased;
- no fake metrics or release claims.

## B1 — recordable CLI demo

Files: `examples/agent_demo.sh`, `docs/guides/agent-demo.md`.

Commands:
- `inspect` — strict eval on `tests/fixtures/agent_run`, `inkstone verify`,
  `agent --status`, manifest budgets/gates/CAS/knowledge, first trace turn,
  prompt digest and manifest counts;
- `gates` — clean fixture passes; `agent_gate_blocked` exits 1 and
  `export_gate_clear` fails (the script fails if the regression stops failing);
- `run` / `status` / `resume` / `eval` — live path with a free key, <= 4 image
  calls and 20 chat calls.

A `verify` gap was found and fixed: agent manifest stages
(`agent.render_panel`, `agent.compose_page`, `agent.export`) were rejected by the
project stage catalog, so `inkstone verify` called a valid director store
corrupt. `AGENT_MANIFEST_STAGES` joins `manifest_stages()`; a fixture test locks
it.

Acceptance:
- `./examples/agent_demo.sh inspect` completes with no API key and no network;
- `./examples/agent_demo.sh gates` exits 0 only when the blocked fixture fails;
- docs give exact commands, expected output, artifact map, and a 60-second
  recruiter script;
- `docs/guides/agent-demo.md` remains under the 15-minute promise.

## Verification

- `uv sync --extra dev`
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run pytest`
- `uv run inkstone eval --run tests/fixtures/agent_run --strict`
- `uv run inkstone eval --run tests/fixtures/agent_gate_blocked --strict` exits 1
- `uv run inkstone verify --out tests/fixtures/agent_run` prints `ok`
- `./examples/agent_demo.sh inspect` and `gates` pass offline
- GitHub Actions green on the release commit before tagging
