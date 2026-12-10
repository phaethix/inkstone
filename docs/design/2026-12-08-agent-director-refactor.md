# Design note — the comic-production Agent refactor

- Date: 2026-12-08
- Status: implemented (Phase 0 → 4); see the [self-check report](../reports/2026-12-08-agent-refactor-self-check.md)
- Scope: `phaethix/inkstone` `main`
- Related: [`docs/ROADMAP.md`](../ROADMAP.md), [`docs/guides/agent-production.md`](../guides/agent-production.md), issues #96–#103

## 1. Decision

Inkstone's primary product narrative becomes:

> A **comic-production Agent**: a model-directed, budgeted, gated, recoverable
> director that uses the comic pipeline as tools.

The fixed `generate` pipeline stays, unchanged in capability, as a **batch
shortcut** over the same stages. It is not deleted and it does not become a
second-class citizen: the Agent calls the same extract / Visual Bible / page
plan / compose / lettering / export implementations, so both surfaces share
storage, audit and review semantics.

We are **not** building a generic agent framework, a multi-agent runtime, an
observability platform or a low-code console. Everything below is bounded by
comic production: the tool set is the production stage set, the eval metrics
are comic metrics, and the human gates are editorial decisions.

## 2. What the Agent owns vs what the model owns

This split already exists in `core/agent/`; the refactor makes it the spine and
removes the places where the two surfaces diverge.

| Owner | Responsibility |
|---|---|
| Loop (`core/agent/loop.py`) | budgets (`image`, `chat`, `turn`, wall-clock deadline), operator stop file, checkpoint writes, trace writes, human-gate evaluation, export refusal |
| Model (closed production tools, with a legacy `decide` fallback) | the **order** of production, nothing else |
| Tools (`core/agent/tools.py`) | one production stage each; they refuse an over-budget call and return a readable observation |
| Human | alias decisions, review decisions, `--answer` replies, `--require-review` gate, stop file |

The model never sees source text it has not asked to read, never sets a budget,
never clears a gate, and never writes the checkpoint directly.

## 3. Target architecture

```
                    CLI: inkstone agent          Web: Agent tab (later, optional)
                              |                          |
                     +--------v--------------------------v--------+
                     |        director loop (core/agent)          |
                     |  budgets | stop | deadline | gates | trace |
                     +------------------------+-------------------+
                                              | tool(name, args)
                                              | decide fallback
                     +------------------------v-------------------+
                     |     tool registry + dispatcher             |
                     |     (toolset.py, tools.py)                |
                     +--+--------+---------+---------+--------+---+
                        |        |         |         |        |
                   extract   bible     plan_pages  render   letter/export
                        |        |         |         |        |
                     +--v--------v---------v---------v--------v---+
                     | shared pipeline stages (core/screenwriter, |
                     | core/comic/*, core/harness/*)              |
                     +------------------------+-------------------+
                                              |
                     +------------------------v-------------------+
                     | CAS (core/comic/cas) + review packet       |
                     | + runs.jsonl + agent_state/trace           |
                     +--------------------------------------------+
```

### 3.1 Storage and audit parity

Both surfaces must write the same evidence classes:

| Artifact | `generate` today | Agent target |
|---|---|---|
| Checkpoint | `state.json` | `agent_state.json` (atomic, per-turn) |
| Turn audit | `runs.jsonl` | `agent_trace.jsonl` + `runs.jsonl` (`source: "agent"`) |
| Prompt evidence | `review/prompts/*.json` | `review/prompts/*.json` (decide + review + tool calls) |
| Plans | `review/plans/*.json` | `review/plans/*.json` (page plans, bible) |
| Image bytes | `cas/` + `index/` manifests | `cas/` + `index/` manifests for every drawn panel and the export |
| Final packet | `review/manifest.json` | same schema + `agent` block and knowledge digest |

`agent_state.json` (resume), `agent_trace.jsonl` (append-only), `runs.jsonl`
(cross-surface audit) form one story: every turn is in both the checkpoint and
the trace; every stop is in both the trace and `runs.jsonl`; every artifact is
a CAS manifest with its inputs.

### 3.2 Eval as the release contract

`inkstone eval --run DIR --strict` is the gate. Rules:

- a metric with no evidence is `absent` (never `pass`, never a fabricated `0`);
- `--strict` exits non-zero on any `fail`;
- CI runs it on a committed fixture, and the eval tests include a
  **gate regression**: a completed run that exported while a human gate was
  unresolved must fail.
- new agent metrics: `export_gate_clear`, `artifact_cas_coverage`,
  `knowledge_provenance` (see §3.5).

### 3.3 Memory lifecycle

Knowledge documents gain explicit lifecycle metadata:

```
docs/knowledge/<doc>.md
---
id: style-wuxia-ink
kind: style
genre: wuxia
status: approved          # draft | approved | expired
reviewed_by: human:<id>   # explicit approval
reviewed_at: 2026-12-08T...
expires_at: 2027-06-08T... # optional
supersedes: <doc-id>       # optional
---
```

- retrieval returns `approved` documents that are not expired by default;
  `--include-draft` is explicit;
- writes are explicit: `inkstone knowledge add` creates a **draft**;
  `inkstone knowledge approve` records reviewer + time; `expire` records why;
- every change appends to `knowledge/audit.jsonl` (who, what, when, why);
- the agent stores retrieved doc ids + a provenance digest on its state; the
  review manifest records that digest, so a page plan can be traced to the
  exact corpus state that fed it.

Approved **lessons** (`core/lessons.py`) follow the same rule: approval is a
human action with an actor and a reason; expiry is explicit; the page-plan
prompt records a lessons digest.

### 3.4 Positioning

README, ROADMAP and ONBOARDING describe the Agent as the product and the
pipeline as its runtime. The "prototype/not released" wording is removed only
after §3.1, §3.2 and the budget/gate evidence are demonstrable on `main`.

### 3.5 Tool set (fixed, no dynamic tool creation)

`read_chapter`, `extract_cast`, `build_bible`, `plan_pages`, `render_panel`,
`review_panel`, `redraw_panel`, `resolve_alias`, `letter_pages`,
`check_structure`, `retrieve_knowledge`, `ask_user`, `export`, `finish`,
`delegate`.

The registry lives in `core/agent/toolset.py`: one schema per action, containing
only that action's arguments. A provider that reports the selected function name
calls a tool directly; a provider that cannot keeps the legacy single `decide`
tool, whose `Decision.action` is checked by the `Literal` schema and normalized
into the same dispatcher. An unknown tool or invalid arguments is an
observation, not a failed run. Tool calls are bounded by `max_redraws` and the
budgets.

## 4. Work breakdown and file touch list

### Phase 0 — stabilize the tool surface

| Issue | Fix | Files |
|---|---|---|
| #96 | strip `; source: “…”` from portrait prompts (and bump portrait prompt revision so an already-quoted portrait is redrawn i2i on the old face) | `core/comic/page_prompt.py`, `core/pipelines/creative_comic.py` |
| #97 | retry/rebuild release page-level and panel-level skip + tombstone together | `core/comic/identity.py`, `web/server.py` |
| #98 | success tails clear `skipped_pages` when a page is actually drawn | `core/pipelines/creative_comic.py` |
| #99 | panel-compose chunk completeness hashes plan, panel bytes, lettering layout, font and size; `LETTERING_VERSION` bumped | `core/pipelines/resume.py`, `core/pipelines/creative_comic.py`, `core/comic/page_lettering.py` |
| #100 | panel size fallback to `1024x1024` without a second budget charge | `core/pipelines/creative_comic.py` |
| #101 | panel-compose progress uses the page plan denominator | `core/pipelines/progress.py` |
| #102 | `GeneratedPanel.page_index`, web sorts by (chunk, page, panel) | `core/schemas.py`, `web/server.py`, `core/pipelines/creative_comic.py` |
| #103 | refuse `--fresh` on a symlinked `--out` | `core/cli_generate.py` |
| docs | remove "not committed" claims; align release badge with reality | `docs/ONBOARDING.md`, `docs/ROADMAP.md`, `README.md` |

Acceptance: `uv run pytest`, new regression tests per issue; no skipped pages
silently dropped; resume after redraw re-enters export.

### Phase 1 — Agent as the product spine

- `core/agent/artifacts.py` (new): CAS recording for drawn panels and exports,
  review packet for an agent run, knowledge/lessons provenance digest.
- `core/agent/tools.py`: record every panel draw in CAS + `runs.jsonl`; export
  writes a manifest and a review packet; `letter_pages` records lettered output.
- `core/agent/loop.py`: per-turn trace includes tool arguments and the gate
  verdict; stop writes both trace and `runs.jsonl`.
- `core/agent/state.py`: knowledge digest, CAS manifest refs, prompt digests.
- `docs/guides/agent-production.md`: target architecture, demo, eval.
- `examples/agent_demo.sh` + `docs/guides/agent-demo.md`: reproducible
  offline-first happy path with recorded artifacts.
- `core/agent/cli.py` / `core/cli.py`: `agent` listed as the default control
  surface, `generate` documented as the batch shortcut.

Acceptance: a paused agent run resumes from `agent_state.json`; every drawn
panel and the export have CAS manifests; `review/manifest.json` exists and
lists the same evidence as a `generate` run.

### Phase 2 — eval as release contract

- `core/eval/metrics.py`: `export_gate_clear`, `artifact_cas_coverage`,
  `knowledge_provenance`; `absent` semantics preserved.
- `tests/fixtures/agent_run/`: refresh with CAS + review manifest.
- `tests/fixtures/agent_gate_blocked/`: a run that exported with an unresolved
  alias gate → `--strict` must fail.
- `.github/workflows/ci.yml`: run `inkstone eval --strict` on the fixture in the
  main test job (in addition to `eval.yml`).
- `tests/test_eval_gate_regression.py`: asserts the blocked fixture fails and
  the clean fixture passes.
- `docs/guides/agent-production.md`: metric table + failure modes.

Acceptance: CI fails if the gate regression is removed; docs define every
metric and its failure mode.

### Phase 3 — memory lifecycle

- `core/knowledge/store.py`: front-matter status/reviewer/expiry, audit log,
  `approve`/`expire`, retrieval filters.
- `core/knowledge/cli.py`: `approve`, `expire`, `audit`, `--include-draft`.
- `core/lessons.py` + CLI: approval actor/reason/digest; expiry.
- `core/agent/tools.py`: `retrieve_knowledge` stores doc ids + provenance
  digest; page-plan prompt records the digest.

Acceptance: an expired document is not retrieved by default; every write has
an audit row; the review manifest carries the provenance digest.

### Phase 4 — reposition

- `README.md`: hero, feature list, quick start (`agent` first, `generate` as
  batch), status block.
- `docs/ROADMAP.md`: released / local prototype / next with acceptance checks.
- `docs/ONBOARDING.md`: current map, remove stale "not committed" text.
- `docs/guides/agent-production.md`: architecture diagram (Mermaid), tool list,
  budgets/gates, demo, eval.
- `docs/design/2026-12-08-agent-director-refactor.md` (this file).

## 5. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Resume/compose key changes invalidate existing projects and trigger local recomposition | The key only affects local compose, never image calls; document the one-time recompose. Panel render keys are compared only when the caller supplies the current key, so legacy checkpoints degrade to the old behavior rather than panic. |
| Portrait prompt revision forces a cast redraw | One-time i2i redraw on the old face (identity preserved); documented in the commit and CHANGELOG. Only projects with an existing quoted portrait are affected. |
| Eval `absent` hides regressions | `--strict` treats `absent` as not-fail for compatibility, but the gate regression fixture asserts the specific failing metric, and CI evaluates a completed fixture where every required metric is present. |
| Agent CAS writes slow the loop | CAS writes are local SHA-256 file writes; panels are already on disk. Record once per artifact, not per turn. |
| Over-scoping into a generic agent framework | The tool set is a fixed comic-stage allowlist; no dynamic tools, no multi-agent, no plugin registry. Any proposal outside the stage set is rejected. |
| Docs claim capability before code | Phase 4 happens after Phase 0–2 are green; status labels use the repo's Released / Prototype / Planned definitions. |

## 6. Acceptance tests (explicit)

1. `uv sync --extra dev` then `uv run ruff check` and `uv run pytest` are green.
2. `uv run inkstone eval --run tests/fixtures/agent_run --strict` exits 0.
3. `uv run inkstone eval --run tests/fixtures/agent_gate_blocked --strict` exits 1
   with `export_gate_clear` failing.
4. `tests/test_panel_page_resume.py`: a changed font/layout/size/prompt makes a
   completed panel-compose chunk incomplete.
5. `tests/test_skipped_pages.py`: a redrawn page leaves `skipped_pages` and
   appears in `finished_plan_files`; a retried panel clears its page skip.
6. `tests/test_panel_size_fallback.py`: an unsupported panel size retries once
   at `1024x1024` with one budget charge.
7. `tests/test_progress_panel_compose.py`: progress denominator comes from the
   page plan, not the storyboard default.
8. `tests/test_agent_artifacts.py`: an agent run writes CAS manifests and a
   review manifest with the same schema as `generate`.
9. `tests/test_knowledge_lifecycle.py`: draft/approved/expired filtering,
   audit rows, provenance digest in the manifest.
10. `tests/test_eval_gate_regression.py`: the blocked fixture fails, the clean
    fixture passes.

## 7. Out of scope

Multi-agent role-play, cloud multi-tenant hosting, GPU IP-Adapter/InsightFace
as default, paid-model-only demos, rewriting the pipeline in another language,
and any generic agent framework surface.
