# Self-check report — comic-production Agent refactor

- Date: 2026-12-08
- Scope: `phaethix/inkstone`, local `main` (commits below; not pushed)
- Design note: [`docs/design/2026-12-08-agent-director-refactor.md`](../design/2026-12-08-agent-director-refactor.md)
- Operator guide: [`docs/guides/agent-production.md`](../guides/agent-production.md)
- Demo: [`docs/guides/agent-demo.md`](../guides/agent-demo.md)

## 1. Outcome in one paragraph

Inkstone now presents and behaves as a **comic-production Agent**: `inkstone
agent` is the primary control surface and `generate` is the batch shortcut over
the same stages. The director loop owns image/chat/turn/deadline budgets, the
stop file, alias/completeness/review gates, the atomic checkpoint, the trace,
and the export refusal. Every drawn panel, composed page and export is stored in
the content-addressed store with an `index/` manifest, and every run writes a
`review/` packet with the same layout as `generate`. `inkstone eval --strict` is
the release gate, with new metrics for export-under-gate, CAS coverage, packet
presence and knowledge provenance; CI runs it on a committed fixture and asserts
a gate regression fails. Scene knowledge and lessons have explicit
draft/approve/expire lifecycle, audit rows, and a provenance digest.

## 2. Commits

| Commit | What it does |
|---|---|
| `ff4164f` | Phase 0: stabilize the panel-compose tool surface (#96–#103) |
| `f9cb643` | Design note + status-claim corrections + remove fake release badge |
| `8c0dffb` | Phase 1/2: agent CAS + review packet, new eval metrics, fixtures, CI gates |
| `95f21a8` | Phase 3: knowledge/lesson lifecycle, audit log, expiry |
| `101eba6` | CLI positioning + reproducible demo script/walkthrough |
| `d61630f` | Phase 4: README/ROADMAP/ONBOARDING/agent guide repositioning |
| `a83c56b` | Surface the review packet path in status/run output |
| `c8b32ad` | Self-check report; design note marked implemented |
| `73a124d` | Clear the page tombstone once the page is drawn again |
| `3cb55c7` | `export_gate_clear` recomputes completeness and review gates |
| `93d3f03` | Record the resolved stop file in the review manifest |
| `c40face` | Roadmap separates open-source readiness from a tagged release |
| `a4252a9` | Schema references updated to 3 |
| `0f5a663` | Integration test: a changed panel prompt redraws a completed chunk |
| `094ea3b` | A bare `inkstone` prints the command map instead of spending |
| `3eac136` | Knowledge/eval rows marked released |
| `1588a52` | ONBOARDING calls the director the primary control surface |
| `7e8fefb` | A skipped panel page must record why it is terminal |
| `cb03dad` | Retire the stale local-working-tree roadmap note |

Final diff: **76 files, roughly +4.3k / −0.6k** against `ff4164f^`.

## 3. Verification (run locally, in this workspace)

The sandbox blocks writes to `~/.cache/uv`; commands were run with
`UV_CACHE_DIR=.uv-cache`, which changes nothing in the repo.

| Command | Result |
|---|---|
| `uv sync --extra dev` | OK (resolved to the current lock; ruff 0.17.6) |
| `uv run ruff check .` | `All checks passed!` |
| `uv run ruff format --check .` | `398 files already formatted` |
| `uv run pytest` | **1,738 tests collected; suite completes with exit 0** (only pre-existing skips; no failures) |
| `uv run inkstone eval --run tests/fixtures/agent_run --strict` | **14 pass, 0 warn, 0 fail, 0 absent**, exit 0 |
| `uv run inkstone eval --run tests/fixtures/agent_gate_blocked --strict` | exit 1, `export_gate_clear` `fail` with the unresolved alias pair |
| `./examples/agent_demo.sh inspect` | prints the fixture eval and the review manifest; no network |
| `uv run inkstone --help` / `agent --help` | Agent described as the primary surface; batch shortcut named as such |

Remote GitHub Actions was **not** run: nothing was pushed. The CI YAML is
updated so the same commands run there (`.github/workflows/ci.yml`,
`eval.yml`).

## 4. Checklist against the brief

| Requirement | Evidence |
|---|---|
| Agent is the default documented path; `generate` is a batch shortcut | README hero/quick start; CLI description and help; `docs/guides/agent-production.md`; `docs/ONBOARDING.md` |
| Agent and `generate` share storage/audit semantics (CAS + review) | `core/agent/artifacts.py`; `tests/test_agent_artifacts.py`; fixture with `cas/`, `index/`, `review/` |
| Offline eval + at least one gate regression in CI | `core/eval/metrics.py`; `tests/test_eval.py`; `.github/workflows/eval.yml`; `tests/fixtures/agent_gate_blocked/` |
| High panel-compose reliability bugs fixed | #96–#103 all fixed in `ff4164f`; per-issue regression tests |
| README no longer markets a “hidden side agent” | README rewritten; no “experimental second control surface” wording |
| Explain tool calling, budgets, gates, recovery, eval with repo evidence | Section 8 below |

## 5. Issue disposition (#96–#103)

| Issue | Severity | Disposition | Regression |
|---|---|---|---|
| #96 evidence quotes on portrait / finished-page prompts | High | **Fixed.** `strip_source_quotes` at the portrait boundary plus a portrait-prompt revision so an already-quoted portrait redraws i2i on the same face. Finished-page and panel prompts covered by tests. | `tests/test_prompt_source_quotes.py` |
| #97 retry/rebuild do not redraw a filtered panel page | High | **Fixed.** Panel retry releases the parent page skip; `force_regen_page` handles an explicit page key; `clear_tombstones` releases the parent page; web Retry routes by recorded page position. | `tests/test_skipped_pages.py`, `tests/test_finished_page_pipeline.py::test_retry_after_a_panel_policy_rejection_puts_the_page_back` |
| #98 a redrawn page stays in `skipped_pages` | High | **Fixed.** `record_page_artifact` clears the page skip on success, so export and the reader see the redrawn page. | `tests/test_skipped_pages.py` |
| #99 completed chunk not recomposed on font/layout/size/prompt change | High | **Fixed.** Completeness compares the current panel render key (prompt, size, refs) and a compose key (plan, panel bytes, font, layout version); `LETTERING_VERSION` bumped to `deferred_v5`. | `tests/test_panel_page_resume.py` |
| #100 panel_compose has no size fallback | Medium | **Fixed.** Once-only fallback to `1024x1024`, one render charge, rejected size remembered. | `tests/test_finished_page_pipeline.py::test_panel_compose_falls_back_to_square_with_one_render_charge` |
| #101 progress counts storyboard panels | Medium | **Fixed.** `page_panel_progress_counts` uses the page plan denominator. | `tests/test_estimate_progress.py` |
| #102 web results interleave pages | Medium | **Fixed.** `GeneratedPanel.page_index` + key-aware reading order. | `tests/test_web_panel_order.py` |
| #103 `--fresh` deletes a symlink target | Medium | **Fixed.** A symlinked `--out` is refused with the target named. | `tests/test_cli_fresh.py` |

No issue was closed on GitHub: closing requires the fix on the remote. All eight
should be closed when these commits are pushed/merged, referencing `ff4164f`.

## 6. What remains prototype / open

| Item | Status | Why it is not claimed as done |
|---|---|---|
| Web Agent tab | **Open** (ROADMAP milestone F) | The CLI demo + recorded fixture is the permitted alternative; the browser surface does not exist yet. |
| Multi-chapter planning | **Open** (milestone G) | `plan_pages` replaces the previous plan; a long book needs chapter-scoped replanning without panel loss. |
| Tagged release / GitHub Release | **Open** (milestone H) | `pyproject.toml` says 0.1.0 but no tag exists; the README says unreleased instead of showing a fake badge, and ROADMAP M4 is now “open-source readiness”, not a release. |
| Density estimate, PageScript/coverage, chapter-complete adaptation | Existing prototypes | Unchanged by this refactor; still labelled prototype in ROADMAP/ONBOARDING. |
| Embeddings | Seam only | `KnowledgeStore.search(embed=...)` is tested with a fake; no provider route is wired, and the docs say so. |
| L3 face overlay, multi-agent roles, generic agent runtime | Out of scope | Optional/off or deliberately excluded; the tool set stays a fixed comic-stage allowlist. |
| Agent panel L2 references | Limited | The director draws panels from text prompts; it does not yet feed per-panel portrait references the way `generate` does. This is a consistency ceiling, documented, not a regression. |

## 7. Risks and follow-ups

- **Portrait prompt revision redraws existing portraits once.** The anchor
  deliberately ignores prompt text, so the revision string is the only way to
  remove a quoted portrait; the redraw is i2i on the old face. Cost: one image
  call per existing character on the next run. Documented in the commit.
- **Compose key changes recompose existing panel pages locally.** No image
  calls; correct output, one-time CPU cost.
- **Fixture is synthetic-but-real.** It was produced by the real loop with a
  scripted chat and fake image provider, then paths were rewritten. The eval
  reads real manifests and CAS bytes; no provider is called. The PDF itself is
  gitignored; the export bytes are in `cas/`.
- **`uv` cache sandbox workaround** in this environment only; not encoded in
  the repo.
- **CI is configured, not observed.** The workflow changes are local; a push is
  required to see green checks.

## 8. Interview paragraph (repo evidence)

> Inkstone is a comic-production Agent. A model picks one of fourteen fixed
> production tools per turn; the loop (`core/agent/loop.py`) owns image, chat,
> turn and wall-clock budgets (`budget.py`), the operator stop file, alias /
> completeness / review gates (`gates.py`), and an atomic checkpoint. Every
> panel and export goes through the same content-addressed store and review
> packet as the batch pipeline (`artifacts.py`), so a paused run resumes from
> `agent_state.json` with one auditable story across `agent_trace.jsonl` and
> `runs.jsonl`. `inkstone eval --strict` (`core/eval/metrics.py`) is the release
> gate: panel completion, review coverage, redraw rate, lettering span fidelity,
> completion under budget, structure evidence, CAS coverage, review packet, and
> a regression that fails if a run exports under an unresolved human gate.
> Evidence: `tests/fixtures/agent_run/`, `tests/fixtures/agent_gate_blocked/`,
> `.github/workflows/eval.yml`.

## 9. Reproduce this report

```bash
UV_CACHE_DIR=.uv-cache uv sync --extra dev
UV_CACHE_DIR=.uv-cache uv run ruff check .
UV_CACHE_DIR=.uv-cache uv run pytest
UV_CACHE_DIR=.uv-cache uv run inkstone eval --run tests/fixtures/agent_run --strict
UV_CACHE_DIR=.uv-cache uv run inkstone eval --run tests/fixtures/agent_gate_blocked --strict  # expected exit 1
```
