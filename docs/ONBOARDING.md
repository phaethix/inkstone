# Inkstone onboarding

Developer map of the shipped codebase. For **what is released vs prototype vs planned**,
use [`ROADMAP.md`](ROADMAP.md). Historical plans live under [`superpowers/`](superpowers/)
and are **not** current architecture.

All code, comments, docs, and commit messages are in English ([CONTRIBUTING.md](../CONTRIBUTING.md)).

## Project overview

Inkstone is a local-first **comic-production Agent**: a `txt` novel in, comic
pages out (PDF, CBZ, or webtoon PNG). A model-directed director chooses one
production step per turn; the loop owns budgets, human gates, the stop file, the
deadline, and the checkpoint. It is **Agnes-native and zero-cost** — one free API
key, no GPU, no paid plan. `inkstone generate` is the batch shortcut over the
same stages.

| | |
|---|---|
| Languages | Python 3.10+ |
| Frameworks | pydantic, Pillow, requests, tenacity, stdlib `http.server` (web UI) |
| Package | `inkstone` (`core.cli:main`) |
| Version | 0.2.0 package version and Git tag `v0.2.0` (first tagged release) |

The product trade-off is explicit: free cloud Agnes cannot match GPU identity
methods (IP-Adapter / InsightFace). Consistency uses L1 prompt hardening + L2
reference img2img. Optional L3 face overlay is **off** by default.

## Architecture layers

```
CLI / Web UI / MCP stdio
    ↓
run_until_complete            (unattended retries on 429/503; 24h wall-clock pause)
    ↓
creative_comic                (orchestration + state.json resume)
    ↓
screenwriter                  (forced function calling)  +  comic/* (identity, lettering, export)

              agent loop      (model picks one stage per turn; agent_state.json)
                  ↓
          the same screenwriter / comic/* stages, budgeted and gated
    ↓
ChatProvider / ImageProvider  (Agnes default; openai_compat optional)
```

| Layer | What belongs here | Key files |
|---|---|---|
| Providers | Swappable chat/image APIs, rate limit, retry, error log | `core/api/` |
| Contracts | Pydantic models; LLM tool schemas generated from the same types | `core/schemas.py` |
| Planning | Extract, storyboard, finished-page plans, visual-bible reconcile, key beats | `core/screenwriter.py` |
| Prompt harness | Editable system prompt, six stage templates, genre packs, request digest, quality tripwire, project-level override, `INKSTONE_HARNESS=0` fallback | `core/harness/` |
| Comic domain | Consistency L1/L2/L3, bible, lettering, layout, export, alias merge | `core/comic/` |
| Pipeline | Segment → plan → paint → letter → bind; fingerprints; resume | `core/pipelines/creative_comic.py` (orchestrator); `plan_graph.py`, `resume.py`, `reconcile.py`, `progress.py`, `export_stages.py`, `stage_registry.py`, `stage_runner.py`, `stage_scheduler.py` |
| Supervisor | Keep a job alive through free-tier failures | `core/pipelines/run_until_complete.py` |
| Review evidence | Local `review/` packet: source, effective prompts, plans, structure report, decisions | `core/comic/review_packet.py` |
| Lessons | Human-approved craft notes, retrieval, and `{{craft_notes}}` injection | `core/lessons.py` |
| Experiments | External harness loading, candidate-level A/B probes, compose/merge, sequential recursion, human selection; Web A/B + sequence view | `core/experiment.py`, `web/server.py` |
| Agent director | Primary surface: one model-chosen step per turn over a resumable checkpoint; budget/stop policy, human gates, trace, CAS + review packet, shared stage calls; optional fixed-role specialist workers | `core/agent/` (`loop.py`, `team.py`, `roles.py`, `tools.py`, `operator.py`, `state.py`, `budget.py`, `gates.py`, `trace.py`, `artifacts.py`, `cli.py`) |
| Scene knowledge | Authored style/cast/craft documents; keyword default, bounded agentic retrieve/decide loop, optional HTTP or local/offline embeddings (approved docs only) | `core/knowledge/` (`store.py`, `agentic.py`, `embeddings.py`), `docs/knowledge/` |
| App-local eval | Comic-native metrics over a run's own artifacts; absent is never pass | `core/eval/` |
| MCP + Agent Skill | Optional stdio surface over the same commands; prose operator skill | `core/mcp/`, `skills/` |
| Surfaces | CLI, local web UI, examples, launch scripts | `core/cli.py`, `web/`, `examples/`, `scripts/` |
| Config | Every env read | `core/config.py`, `.env.example` |

Three render modes (`INKSTONE_RENDER_MODE`, resolved in `core/config.py:render_mode()`):

- **`panel_compose` (default)** — plan each comic page, paint each panel as its
  own image, compose the page locally, then overlay caption / dialogue / sfx
  with real fonts.
- **`finished_page` (fallback)** — one image call per comic page; the model paints
  empty lettering chrome and Inkstone overlays the text the same way. Unlettered
  art is cached under `pages/blank/` so resume can re-letter without another
  image call.
- **`storyboard` (legacy)** — storyboard prompts → per-panel images →
  `LayoutEngine` grid/strip → export.

## Key concepts

**Character consistency (no GPU)**

| Layer | Strategy | Default |
|---|---|---|
| L1 | Appearance-derived prompt hard-description | on |
| L2 | Reference img2img from portraits / prior pages | on |
| L3 | PIL/OpenCV face overlay | off (`INKSTONE_L3=1`) |

**Visual Bible** — project-level character canon (`ProjectState.visual_bible`).
Reconcile merges aliases, locks `face_lock` / `hair_lock` / stage portraits, and
applies era / gender / diegetic gates. `face_lock` must not be overwritten by a
later reconcile. Appearance claims should carry `appearance_evidence` (verbatim
source quotes); empty evidence is marked unverified at L1 inject time.

**Alias review** — near-duplicate names (e.g. `祥子` vs `骆驼祥子`) go to
`state.needs_review`. **Never silent-merge from the UI.** A merge marks affected
pages/panels stale for selective redraw. The sanitizer *does* collapse forked
canons that are the same person (`R` vs `R（收信人）`, duplicate letter-writer
rows) so they do not each get a random portrait.

**Planner name lockdown** — finished-page plans that emit prose as a character
name (`十六岁的少女，衣衫单薄…`) are mapped onto a known canon or dropped
before L1/L2, so those panels cannot invent a new face.

**Portrait anchoring** — stage keys (`Name@teen`) img2img from the canonical
portrait instead of a fresh text-to-image sample. Page i2i also receives the
previous chunk's blank page, not only the previous page inside the same chunk.

**Deferred lettering** — image model does not paint readable glyphs. Inkstone
composites CJK-capable fonts. Lettering language must match the source excerpt.

**Key beats** — turning points that must be *drawn*, not caption-only. Uncovered
must-draw beats trigger a planner retry note.

**Layout anti-template** — planner sees recent `layout_intent`s; consecutive
center-standee pages are discouraged.

**Voice / timeline** — narration → `caption` (empty speaker); spoken lines →
`dialogue` + `speaker`; page-level `timeline` (`present` / `past` / `liminal`).

**Fingerprints** — `structure_fingerprint` invalidates extract/storyboard cache
when the source or the density tier changes. Tier B at 8 panels per chunk stays
out of that hash. `render_fingerprint` soft-invalidates pages and portraits when
style, model, L3, render mode, page size, or bible hash changes. Resume must not
re-pay the chat API for unchanged chunks. A run plans every chunk before it draws
a page or a panel.

**D1 density / D2 PageScript** — `generate --density` stores the tier and passes
its panel budget to planning. `inkstone plan` is still an uncalibrated estimate,
not a quality gate. `inkstone coverage` reports leftover PageScript fields
(`INKSTONE_PAGE_SCRIPT=1`). Do not present PageScript as a completed product feature.

**Resume / cancel** — `state.json` is written atomically. The web UI and CLI
share `comic_out/<project_id>/`. Cooperative cancel via `cancel_check`. Content
policy skips are recorded (`skipped` / `skipped_pages`), not retried blindly.

**Director loop (`inkstone agent`)** — the model chooses one action per turn
(`read_chapter`, `extract_cast`, `build_bible`, `plan_pages`, `render_panel`,
`review_panel`, `redraw_panel`, `resolve_alias`, `letter_pages`,
`check_structure`, `retrieve_knowledge`, `ask_user`, `export`, `finish`, plus
opt-in `delegate`). The loop owns what the model must not: the image/chat
budgets, the wall-clock deadline, the operator stop file, the human gates, and
the checkpoint (`agent_state.json`, schema 6). `agent_trace.jsonl` is the
append-only audit (supervisor turns, worker_turn and handoff records, plus
stop/answer lines) and `runs.jsonl` records the stop with `source: "agent"`.
`--team` enables bounded fixed-role workers (`core/agent/team.py`,
`roles.py`): they share the same state and tools, cannot export/finish/ask/
resolve an alias/delegate, and every handoff is in the checkpoint, trace and
review manifest. The stage tools call the same `screenwriter` / `comic/*`
functions as the pipeline; the agent is the primary control surface, not a second generator.

**Gates and budgets** — three gates can refuse `export`: an undecided alias pair
(`resolve_alias`), an undrawn planned panel, and (with `--require-review`) an
unreviewed drawn panel. Budgets are independent: `--image-budget` refuses the
next draw, `--chat-budget` pauses before the next forced call, `--max-turns`
pauses between turns, `--deadline-minutes` pauses on wall clock. Every stop has
a `stop_reason`, and a paused run resumes by re-running the same `--out`.

**Scene knowledge vs craft lessons** — two different corpora, on purpose.
`core/lessons.py` holds one human-approved lesson distilled from a gate/alias
decision and retrieves it by cue keywords into `{{craft_notes}}`.
`core/knowledge/` holds authored reference documents (style guide, cast bible,
craft notes) and retrieves them by keyword into `{{scene_notes}}` through the
director's `retrieve_knowledge` tool. Keyword retrieval is the default and
offline. `core/knowledge/agentic.py` is the bounded retrieve → judge sufficiency
→ reformulate/retrieve-again controller; every round records backend, decision
and stop reason. `core/knowledge/embeddings.py` offers an explicit
OpenAI-compatible `/embeddings` backend (`INKSTONE_KNOWLEDGE_EMBEDDINGS=1` plus
base URL/model) and a deterministic local/offline hashing backend
(`INKSTONE_KNOWLEDGE_EMBEDDINGS=local`) for tests and no-network practice.
Retrieved docs stay approved-only and provenance digests are recorded. Lessons
remain a separate, non-vector corpus.

**App-local eval** — `inkstone eval --run DIR` reads a run's own artifacts and
reports comic-native metrics (panel completion, review coverage, model redraw
rate, lettering span fidelity, completion under budget, structure evidence,
trace completeness, export-gate clearance, CAS/review coverage, knowledge
provenance, handoff completeness, gate-refusal rate, human interventions). A
metric with nothing to read is `absent`. No public benchmark lives in this
repo.

## Guided tour

Read in this order the first time you touch the repo.

1. **Purpose and honesty** — [`README.md`](../README.md), then
   [`INDEX.md`](INDEX.md), this file, and [`ROADMAP.md`](ROADMAP.md).
2. **Run it** — `uv sync --extra dev`, copy `.env.example` → `.env`, then use the
   unified CLI: `uv run inkstone agent --book examples/scene1.txt --out comic_out/agent --image-budget 4`,
   or `uv run inkstone generate examples/scene1.txt` for the batch shortcut,
   or `uv run inkstone web` (local UI). Tests: `uv run pytest` (offline).
   First-panel probe: `uv run python examples/first_panel.py`.
3. **Contracts** — `ProjectState`, `ComicPagePlan` / `ComicPagePlanSet`,
   `VisualBible` / `CharacterCanon`, `CharacterAsset` / `Appearance` /
   `EvidenceQuote` in `core/schemas.py`. LLM tools are `to_tool_schema(...)`.
4. **Orchestration** — `creative_comic` / `_creative_comic` in
   `core/pipelines/creative_comic.py`. Follow `panel_compose` (the default)
   first; `finished_page` is the whole-page fallback and `storyboard` the legacy
   grid path.
5. **LLM planning** — `core/screenwriter.py` (`SYSTEM_PROMPT` + extract /
   `plan_comic_pages` / `reconcile_visual_bible` / `extract_key_beats`).
6. **Identity + paint + letter** — `core/comic/visual_bible.py`,
   `consistency.py`, `page_prompt.py`, `page_lettering.py`.
7. **Surfaces** — `core/cli.py` → `core/cli_generate.py` →
   `run_until_complete`; `web/server.py` routes (`/api/generate`, review, stop,
   regen).
8. **Agent surfaces** — `core/agent/loop.py` (turn loop, budgets, stops) and
   `core/agent/tools.py` (the production actions). Then `core/knowledge/`,
   `core/eval/`, `core/mcp/`, and `skills/inkstone-comic/SKILL.md`. The operator
   walkthrough is [`guides/agent-production.md`](guides/agent-production.md).

## File map

### Providers and reliability

| File | Role |
|---|---|
| `core/api/image_provider.py` | `ImageProvider` ABC, `OpenAICompatProvider`, factory |
| `core/api/agnes_image.py` | Default t2i / i2i with retries |
| `core/api/chat_provider.py` | `ChatProvider`, forced function calling |
| `core/api/rate_limiter.py` | Token bucket (free-tier RPM × 0.8) |
| `core/api/retry.py` | Exponential backoff POST |
| `core/api/error_collector.py` | JSONL errors under `logs/` (must not break the run) |
| `utils/image.py` | Download with size cap |

### Pipeline and state

| File | Role |
|---|---|
| `core/pipelines/creative_comic.py` | End-to-end generate; project lock; fingerprints |
| `core/pipelines/plan_graph.py` | Work graph a run plans before it draws (pure checkpoint bookkeeping, no keys) |
| `core/pipelines/resume.py` | What a resumed run may skip and what it must redo; letter resume rules |
| `core/pipelines/reconcile.py` | Make a resumed project agree with what is on disk; size-reject detection |
| `core/pipelines/progress.py` | Derived progress counts and estimates (never stored, never keyed) |
| `core/pipelines/export_stages.py` | Export, layout, webtoon, and CBZ stages |
| `core/pipelines/stage_registry.py` | Declarative stage catalog: phase, contract, manifest stage, read edges (`inkstone stages`) |
| `core/pipelines/stage_runner.py` | One execution unit per stage (replay check + manifest write; key passed in) |
| `core/pipelines/stage_scheduler.py` | Ephemeral plan/render/export dependency graph |
| `core/pipelines/run_until_complete.py` | Supervisor; `PausedRun` on deadline |
| `core/pipelines/cancel.py` | `PipelineCancelled` |
| `core/pipelines/timing.py` | Remaining-time estimate for the UI |
| `core/schemas.py` | All contracts + `ProjectState.save` / `.load` |
| `core/config.py` | Env vars (`ImageConfig`, `ChatConfig`, render mode) |

Artifacts for a project:

```
comic_out/<project_id>/
  source.txt
  state.json
  assets/portraits/
  pages/          # lettered pages
  pages/blank/    # unlettered cache
  panels/         # panel_compose only
```

### Comic domain

| File | Role |
|---|---|
| `core/screenwriter.py` | Structured extract / plan / reconcile |
| `core/comic/segmentation.py` | Chapter/token split; `source_units`; `merge_characters`; alias detect |
| `core/comic/adaptation.py` | Per-unit `AdaptationPlan`; copies known beats onto panels as `beat_ids` |
| `core/comic/identity.py` | L1 from appearance; evidence check; alias merge/dismiss |
| `core/comic/visual_bible.py` | Canon, stages (`Name@child`), locks, sanitize |
| `core/comic/consistency.py` | L1/L2/L3 engine |
| `core/comic/page_prompt.py` | Finished-page image prompt |
| `core/comic/page_lettering.py` | Overlay caption/dialogue/sfx; text that does not fit is drawn smaller and stays inside the box, including the sfx stroke; move a box off a detected face |
| `core/comic/fonts.py` | CJK-capable font resolution |
| `core/comic/lettering_lang.py` | Source-language lettering hygiene |
| `core/comic/layout.py` | Legacy grid / webtoon compose |
| `core/comic/layout_diversity.py` | Layout catalog + anti-repetition |
| `core/comic/voice.py` | Speaker / timeline sanitize |
| `core/comic/key_beats.py` | Must-draw beat coverage |
| `core/comic/export.py` | PDF; CBZ (`--format cbz`) with `ComicInfo.xml` page count; webtoon strip is composed in layout |
| `core/comic/budget.py` | Per-run call budget and stage reservations (`--budget`) |
| `core/comic/gate.py` | Sample gate and per-page decisions (`--yes`, `inkstone gate`) |
| `core/comic/stage_contract.py` | Declared stage inputs: hard, soft, and the bounded layout window |
| `core/comic/cas.py` | Content-addressed objects, manifests, and `verify` |
| `core/comic/gc.py` | Reclaim unreferenced `cas/` objects (`inkstone gc`) |
| `core/comic/runs.py` | Append-only `runs.jsonl` audit of image and chat attempts |
| `core/density.py` | Density tiers. `plan` estimates cost; `plan --out` uses counts already planned; `generate --density` passes the tier to planning |
| `core/comic/coverage.py` | Legacy PageScript report |
| `core/comic/structure_report.py` | Five structural checks (`inkstone structure`). A chapter is validated only when every check passes and a page is stored |
| `core/comic/reader.py` | `inkstone read` writes `reader.html` over stored page images and shows the page index. It does not call a model |

### Surfaces

| File | Role |
|---|---|
| `core/cli.py` | Unified `uv run inkstone` entry: `generate`, `web`, `plan`, `gate`, `identity`, `prune`, `gc`, `stages`, `migrate`, `verify`, `rebuild`, `structure`, `read`, `prompt`, `experiment`, `lesson`, `harness`, `agent`, `knowledge`, `eval`, `mcp`; `coverage` is the PageScript prototype |
| `core/dotenv.py` | Loads repo-root `.env` for every subcommand |
| `core/cli_generate.py` | tqdm + credential checks; packaged entry (not `examples/`) |
| `web/server.py` | Local UI backend (launched via `uv run inkstone web`); jobs in memory; artifacts on disk. `/files/<id>/reader.html` writes the reader when pages are stored |
| `web/index.html` | Tailwind SPA; GitHub Pages demo mode if `/api/health` is absent |
| `web/agent.html` | Local Agent skeleton at `/agent`: run list, status/gates/trace, answer form |
| `examples/generate_comic.py` | Thin wrapper around `cli_generate` |

### Agent surfaces

| File | Role |
|---|---|
| `core/agent/loop.py` | Turn loop, stop/budget enforcement, checkpoint, `status_text` |
| `core/agent/toolset.py` | Closed per-action tool schemas for the fourteen production actions plus opt-in `delegate`; normalizes a selected tool into the dispatcher |
| `core/agent/tools.py` | The production actions' prompt and dispatcher; each mutates `AgentState` and returns an observation |
| `core/agent/team.py` | Bounded specialist worker loop and handoff record; same state/tools, no export/finish/ask/alias/delegate |
| `core/agent/roles.py` | Closed role catalog (screenwriter, painter, letterer, reviewer) and allowed actions |
| `core/agent/operator.py` | Model-free local export/letter/structure/gates/roles operations for MCP and operators |
| `core/agent/state.py` | `agent_state.json` schema 6: budgets, bible rows, panels + CAS keys, lettering, gates, knowledge refs/rounds + digests, handoffs, chapter scope, structure evidence, bounded `recent_turns` |
| `core/agent/budget.py` | Image/chat accounting, `CountingChat`, stop decisions, stop-file resolution |
| `core/agent/gates.py` | Alias candidates, review/coverage/export gates |
| `core/agent/trace.py` | `agent_trace.jsonl` writer/reader (turn/worker_turn/handoff; action + arguments + observation + budgets) and the deterministic episode summary |
| `core/agent/artifacts.py` | CAS manifests for panels/pages/export and the `review/` packet; knowledge provenance digest |
| `core/agent/cli.py` | `inkstone agent` flags, `--status`, `--chapter`, resume/answer handling |
| `core/knowledge/` | Corpus loader, lifecycle, keyword retrieval, agentic controller (`agentic.py`), HTTP/local embeddings (`embeddings.py`), `inkstone knowledge` |
| `core/eval/` | Metrics, report, `inkstone eval` |
| `core/mcp/` | stdio JSON-RPC server with read/answer/eval/knowledge, confirmed plan/draw, and gated local export/letter/structure tools; `inkstone mcp` |
| `web/agent.html` | Local Agent skeleton: run list, status/gates/trace, answer form; served at `/agent` |
| `skills/inkstone-comic/SKILL.md` | Agent Skill packaging the comic workflow as operator instructions |
| `examples/harness_candidates/` | Validated A/B candidate harnesses (currently `beat_coverage`) |
| `docs/knowledge/` | The shipped scene-knowledge corpus (Markdown + front matter) |

## Complexity hotspots

Approach these with the matching tests; they concentrate resume, LLM repair,
and identity logic.

1. **`core/pipelines/creative_comic.py`** (~4,000 lines) — three render modes,
   fingerprint invalidation, content-policy skip, progress. Tests:
   `tests/test_creative_comic.py`, `tests/test_finished_page_pipeline.py`,
   `tests/test_stage_lock.py`.
2. **`core/schemas.py`** (~2,000 lines) — dirty LLM JSON coerce/repair; changing
   a field changes the tool schema. Tests: `tests/test_schemas*.py`,
   `tests/test_llm_payload_repair.py`.
3. **`core/comic/visual_bible.py`** (~2,700 lines) — canon merge, stage refs, era/gender gates.
   Tests: `tests/test_visual_bible*.py`.
4. **`web/server.py`** — job lifecycle, Origin/body caps, review/regen.
   Tests: `tests/test_web_server.py`.
5. **`core/comic/identity.py`** — alias merge marks stale keys; metaphor-name
   (虎妞) must stay human. Tests: `tests/test_identity.py`,
   `tests/test_identity_metaphor.py`.
6. **`core/agent/state.py`** — the checkpoint is a frozen contract shared by the
   loop, the tools, and `core/eval`. Adding a field is safe; renaming or dropping
   one breaks `inkstone eval` and a resumed run silently. Tests:
   `tests/test_agent_loop.py`, `tests/test_agent_production.py`,
   `tests/test_eval.py`.

## Development workflow

```bash
uv sync --extra dev
cp .env.example .env   # set AGNES_API_KEY
uv run pytest          # offline
uv run ruff check .
uv run ruff format --check .
```

- Branch from `main`: `feat/…`, `fix/…`, `docs/…`, `chore/…`.
- Conventional Commits. CI: ruff + pytest on Python 3.10–3.12.
- Agnes calls are async (`asyncio.to_thread` for blocking I/O).
- No silent failures: collect provider errors; never swallow them.
- Update [`ROADMAP.md`](ROADMAP.md) when implementation status changes.
- Put unapproved research in `.issue/`, not in versioned docs.
- Do not copy superseded constraints from `docs/superpowers/` (especially the
  old D2 PageScript gate) into new work.

## Current status (for handoff)

M1–M4 have shipped (providers, comic pipeline, long-form resume, OSS release).
Narrative-fidelity phases A–D (stage lock, layout diversity, voice/timeline,
key beats) are in tree. Agent milestones A–E (tool-surface stabilization,
CAS/review parity, eval gate, memory lifecycle, repositioning) are done. Source-fidelity evidence (`EvidenceQuote`) and
non-overwritable `face_lock` are on the consistency/fidelity line of work.

The agent surfaces (`core/agent/`, `core/knowledge/`, `core/eval/`, `core/mcp/`,
`skills/`, the `{{scene_notes}}` slot and the `beat_coverage` candidate) are
**committed on `main`** and covered by offline tests. The director now writes
the same CAS + review evidence as `generate` (`core/agent/artifacts.py`), and
`inkstone eval --strict` runs in CI on a committed fixture plus a gate
regression. A Web Agent skeleton (`/agent`) and chapter-scoped checkpoints
(`--chapter`) are on `main` post-`v0.2.0`; Web run start/streaming and combined
chapter binding are the next-tag gaps — milestones F–H in
[`ROADMAP.md`](ROADMAP.md).

**Next approved product work** (see roadmap):

- **P0** — The density estimate is still a prototype. Panel budgets 3/8/14 are
  experience values. Pages are measured whenever a project has them and derived
  through `PANELS_PER_PAGE = 4` only when it does not; that divisor is an upper
  bound, not the planner's rate (the Journey excerpt: 14 panels, 8 pages). See
  the roadmap's prototype guardrail.
- **P1** — The local Journey excerpt passes every structural check and has 8
  stored pages. Lettering is kept only when it is a contiguous span of the source.
- **P2** — CBZ, the page reader, and the identity ledger view are in tree. The
  PDF is still a raster of the caption bar. The Journey page images and PDF stay
  in `comic_out/` and are not committed. The showcase in the repository is the
  source and the plan recipe.

Long-form target architecture drafts under `docs/architecture/` may still be
local-only; until they are published, **roadmap + this file + released code**
are the source of truth.
