# The comic-production Agent

`inkstone agent` is Inkstone's primary control surface: a model-directed,
budgeted, gated, recoverable director that drives comic production. `inkstone
generate` is the batch shortcut over the same stages.

This guide is the engineering map: architecture, the tool set, what the loop
guarantees, how artifacts are stored, how to demo it, and how to evaluate a run.
For a first run in under 15 minutes see
[agent-demo.md](agent-demo.md).

## Architecture

```mermaid
flowchart TD
    CLI["inkstone agent"] --> LOOP["director loop<br/>core/agent/loop.py"]
    WEB["Web Agent tab<br/>(next milestone)"] -.-> LOOP
    LOOP -->|"decide(action, args)"| MODEL["chat model"]
    LOOP --> BUDGET["budgets + deadline<br/>core/agent/budget.py"]
    LOOP --> GATES["human gates<br/>core/agent/gates.py"]
    LOOP --> STATE["agent_state.json<br/>(atomic, per turn)"]
    LOOP --> TRACE["agent_trace.jsonl<br/>(append-only)"]
    LOOP --> TOOLS["tool dispatcher<br/>core/agent/tools.py"]
    TOOLS --> SHARED["shared pipeline stages<br/>core/screenwriter.py<br/>core/comic/*"]
    SHARED --> CAS["cas/ + index/<br/>content-addressed"]
    SHARED --> REVIEW["review/<br/>manifest, prompts, plans,<br/>structure, decisions"]
    CAS --> EXPORT["PDF / CBZ / PNG"]
    REVIEW --> EVAL["inkstone eval --strict"]
    CAS --> EVAL
```

The **loop owns** the budgets, the stop file, the wall-clock deadline, the human
gates, the checkpoint, the trace, and the export refusal. The **model owns** the
order of production: which tool to call next. The model cannot set a budget,
clear a gate, or write the checkpoint.

### The tool set is fixed

The model calls `decide` exactly once per turn with one of these actions:

| Action | Cost | Runs |
|---|---|---|
| `read_chapter` | — | `core.comic.segmentation.source_units`; returns a bounded excerpt |
| `extract_cast` | 1 chat | `screenwriter.extract_story_elements` |
| `build_bible` | 1–2 chat | `screenwriter.reconcile_visual_bible`; locks face / hair / outfit |
| `plan_pages` | 1 chat | `screenwriter.plan_comic_pages` (lettering on, panel budget 4) |
| `render_panel` | 1 image | image provider, art-only panel prompt |
| `review_panel` | 1 chat (vision) | panel image + cast description |
| `redraw_panel` | 1 image | same draw path; capped by `--max-redraws` |
| `resolve_alias` | — | merge or keep one ambiguous name pair |
| `letter_pages` | — | deferred lettering through `compose_page_panels` |
| `check_structure` | — | the run's own structural evidence |
| `retrieve_knowledge` | — | approved scene knowledge for the next plan |
| `ask_user` | — | pauses and stores one question |
| `export` | — | binds pages as PDF / CBZ / PNG |
| `finish` | — | requires a successful export and clear gates |

An action outside this `Literal` is rejected by the schema; the dispatcher
refuses it again at runtime. There is no dynamic tool creation, no multi-agent
role split, and no second product surface.

## Budgets and recovery

| Flag | Counts | On exhaustion |
|---|---|---|
| `--image-budget N` | panel image calls | the draw is refused as an observation; the director may still letter / check / export what exists |
| `--chat-budget N` | every forced chat call (decide, extract, bible, plan, review) | pause before the next call, `stop_reason: chat_budget` |
| `--max-turns N` | director decisions | pause between turns, `stop_reason: turn_limit` |
| `--deadline-minutes N` | wall clock from the checkpoint start | pause before the next turn, `stop_reason: deadline` |
| `--stop-file PATH` | existence of a file | pause at the next turn boundary, `stop_reason: operator_stop` |

`--chat-budget 0` means unlimited; the image budget is always a hard cap. The
stop file path is stored in the checkpoint, so a resume keeps watching it.

A stop is written to `agent_state.json`, `agent_trace.jsonl`, and `runs.jsonl`
(`source: "agent"`). Resuming means re-running the same `--out`. `--answer` is
only legal when the run is `awaiting_user`; it is recorded as an answer line in
the trace before the next turn.

## Human gates

Export is refused — as an observation, not a crash — while:

1. **alias gate** — two cast names where one contains the other are ambiguous
   (`祥子` / `骆驼祥子`). A high-confidence bible merge may resolve it; everything
   else waits for a human. The human answers through `ask_user`, then the
   director calls `resolve_alias` with `merge` or `keep`.
2. **completeness gate** — a planned panel has no drawn image. The director must
   draw it; a missing panel is never silently skipped.
3. **review gate** — with `--require-review`, every drawn panel must have a
   vision-review verdict at or above `--min-review-coverage` (default 1.0).

`--no-require-review` clears a stored review gate. The current verdict is
recomputed from the checkpoint on every turn, so a stale flag cannot outvote the
truth.

## Artifacts: one storage path with `generate`

```text
comic_out/agent/
├── agent_state.json      checkpoint (schema 3): budgets, cast, bible rows,
│                         pages, panels + review verdicts, lettering stats,
│                         gates, knowledge refs + digests, structure evidence
├── agent_trace.jsonl     one line per turn (action, arguments, observation,
│                         budgets, status) + stop/answer lines
├── runs.jsonl            cross-surface audit: image intent/result/failure,
│                         gate refusals, export, stops (`source: "agent"`)
├── review/
│   ├── manifest.json     schema, source digest, model snapshot, budgets,
│   │                     gates, CAS keys, knowledge provenance digest
│   ├── source.txt        the exact source the run read
│   ├── prompts/          exact panel prompts + digests + sizes
│   ├── plans/            page plan and bible payloads
│   ├── structure_report.json   the agent's own check evidence
│   ├── pages.json        exported pages
│   └── decisions.jsonl   human answers, stops, gate refusals, exports
├── cas/ab/ab12…bin       immutable bytes named by SHA-256
├── index/<key>.json      one manifest per panel, page, and export action
├── agent_panels/         the live panel files
├── agent_pages/          composed blank + lettered pages
├── agent_export/         the pages actually bound
└── comic.pdf | comic.cbz the export
```

`agent_state.json` is the resume contract. `agent_trace.jsonl` is the episode
log. `runs.jsonl` is shared with `generate`, so one project audit sees both
surfaces. `review/` and `cas/` use the same layout and manifest schema as the
batch path; a director panel is not a second-class artifact.

## Memory lifecycle

Two corpora, deliberately separate:

- **Scene knowledge** (`docs/knowledge/` or `$INKSTONE_KNOWLEDGE_DIR`) — authored
  style / cast / craft reference. Markdown front matter carries `status`
  (`draft` / `approved` / `expired`), `reviewed_by`, `reviewed_at`,
  `expires_at`, and `supersedes`. Retrieval sees **approved, unexpired**
  documents by default; drafts and expired documents are explicit opt-ins.
  `inkstone knowledge approve|expire|audit` writes an append-only
  `audit.jsonl`. The director stores the retrieved document ids and their
  content digests, and `review/manifest.json` records the combined provenance
  digest.
- **Craft lessons** (`core/lessons.py`, `<data dir>/library/`) — one note per
  human gate decision, written only by `inkstone lesson add`, with
  `proposed` / `active` / `retired`, an optional `expires_at`, an actor, and an
  `audit.jsonl`. Retrieval reads active, unexpired lessons into
  `{{craft_notes}}`.

A write is never implicit: `add` creates a draft (`--draft`) or an approved
document with a named reviewer, and every transition appends an audit row.

## Demo

Live, with a free Agnes key and no GPU:

```bash
./examples/agent_demo.sh run
```

That command runs `inkstone agent` with `--image-budget 4 --chat-budget 20
--max-turns 16 --require-review`, prints where the artifacts are, and leaves a
checkpoint you can pause, inspect, and resume. `./examples/agent_demo.sh status`
reads it without a model call; `eval` scores it.

Offline, without a key:

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
firefox tests/fixtures/agent_run/review/manifest.json   # or any JSON viewer
```

The committed fixture is a **scripted offline recording** (scripted chat
provider + fake image provider) with real CAS objects and a review packet. Its
panel/trace/manifest files are read locally; no provider is called, and it is
not evidence of live model choices or real multimodal generation.

## Evaluation

```bash
uv run inkstone eval --run comic_out/agent                 # table
uv run inkstone eval --run comic_out/agent --format json --write
uv run inkstone eval --run comic_out/agent --strict        # exit 1 on any fail
```

Agent metrics and failure modes:

| Metric | Passes when | Typical failure |
|---|---|---|
| `panel_completion` | every planned panel has an image | the run stopped mid-plan; the plan grew after drawing |
| `review_coverage` | every drawn panel has a verdict | vision review failed or was skipped |
| `redraw_rate` | ≤0.25 model-requested redraws per panel | the prompt or cast anchor is not landing |
| `lettering_span_fidelity` | every box is a contiguous source span | the planner invented dialogue; the source changed |
| `completion_under_budget` | completed inside image + turn caps | budget or deadline stopped the run |
| `structure_ok` | `check_structure` reported ok | undrawn panels, missing lettering, pending alias |
| `budget_headroom` | ≥0 images left | the budget is exactly exhausted (warn) |
| `turns_used` | ≤ `max_turns` | a resumed run inherited a stale cap |
| `chat_headroom` | ≥0 calls left | chat budget exhausted |
| `trace_completeness` | ≥1 trace line per turn | a crash before the trace append |
| `export_gate_clear` | export happened with no unresolved gate | **release regression**: exported under an alias/review gate |
| `artifact_cas_coverage` | every drawn panel has an `index/` manifest | packet or CAS disabled; a panel written by an older build |
| `review_packet` | `review/manifest.json` exists | `INKSTONE_REVIEW_PACKET=0` or a run before the packet |
| `knowledge_provenance` | retrieved docs have digests and the manifest matches | corpus changed after planning; packet missing |

Rules:

- a metric with nothing to read is `absent`, never a pass;
- `--strict` fails on any `fail`, not on `absent`;
- the committed clean fixture must have **no absent metric** in CI;
- `tests/fixtures/agent_gate_blocked` is a synthetic completed state that
  exported under an unresolved alias gate; CI asserts `--strict` exits 1 there.

## Known limits

- **Web Agent tab** is not shipped. The director is CLI-first; the local Web UI
  still drives the batch pipeline and the harness A/B surface.
- **No multi-agent role split.** One loop, one checkpoint. The stage calls are
  already role-separated model calls (bible reconcile, page plan, vision
  review); a planner/artist/letterer runtime would duplicate the pipeline.
- **No embeddings provider.** `KnowledgeStore.search(embed=...)` is an explicit
  seam; the default is keyword retrieval.
- **Panel budget is 4 per plan**, an experience value like the batch path.
- **Long books**: `plan_pages` plans everything read in one chat call and the new
  plan replaces the previous one. Read and plan chapter by chapter; the director
  does not chunk a 40k-character chapter the way `generate` does.
- **Model view is bounded** (30 pages, 40 bible rows); beyond that the director
  sees counts, not every row.
- **Not a released package.** There is no Git tag / GitHub Release yet; install
  from the repository.
