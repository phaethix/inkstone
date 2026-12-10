<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Inkstone — a comic-production Agent" />
</p>

<p align="center">
  <a href="https://github.com/phaethix/inkstone/releases/tag/v0.2.0"><img src="https://img.shields.io/badge/release-v0.2.0-blue" alt="Release v0.2.0" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License" /></a>
  <a href="https://github.com/phaethix/inkstone/actions/workflows/ci.yml"><img src="https://github.com/phaethix/inkstone/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" /></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs welcome" />
</p>

> *"Grind your novel into comics."*

**Inkstone is a comic-production Agent.** Give it a local `txt` novel and a free
**Agnes** API key; a model-directed, budgeted, gated, recoverable director
reads the book, locks a Visual Bible, plans pages, draws panels, reviews and
redraws them, letters the pages, and exports **PDF / CBZ / PNG** — with the
comic pipeline as its tools. No GPU, no paid plan.

The **same stages** are available as a one-shot batch run: `inkstone generate`.
The Agent is the primary surface; the batch command is the shortcut.

<p align="center">
  <img src="assets/readme/section-gallery.svg" width="100%" alt="Gallery — see what Inkstone makes" />
</p>

<p align="center">
  <img src="assets/samples/P01.png" width="32%" alt="Generated comic panel 1" />
  <img src="assets/samples/P04.png" width="32%" alt="Generated comic panel 4" />
  <img src="assets/samples/P07.png" width="32%" alt="Generated comic panel 7" />
</p>

These panels were generated from `examples/scene1.txt` with the default L1+L2
path — no L3, straight from the model. Consistency here is "medium" by design:
the honest ceiling of a free, no-GPU model. More samples are at
[phaethix.github.io/inkstone](https://phaethix.github.io/inkstone/).

<p align="center">
  <img src="assets/readme/section-features.svg" width="100%" alt="What Inkstone does" />
</p>

- **Agent-directed production** — `inkstone agent` runs a model that chooses one
  production step per turn over a fixed comic tool set. The model chooses the
  *order*; the loop owns budgets, gates, stops, and the checkpoint.
- **Budgeted** — independent image, chat, turn, and wall-clock caps. A spent
  image budget is a hard stop; a spent chat budget pauses before the next call.
- **Recoverable** — `agent_state.json`, append-only `agent_trace.jsonl`, and
  `runs.jsonl` are one resume story. A stopped run continues from the next turn
  with the same decisions, budgets, and gates.
- **Optional specialist workers** — `--team` lets the supervisor delegate bounded
  tasks to fixed screenwriter / painter / letterer / reviewer roles over the
  same state and tools. Handoffs are inspectable; budgets, gates and export stay
  with the supervisor. Default is single-director.
- **Gated by humans** — an undecided alias, an undrawn planned panel, or
  `--require-review` can refuse export. `--answer`, the stop file, and the
  deadline are real controls, not prompt suggestions.
- **Auditable** — every drawn panel and the export are content-addressed
  (`cas/` + `index/`); `review/` holds the manifest, exact prompts, plans,
  structure evidence, and decision log. The same storage semantics as
  `generate`.
- **Evaluated** — `inkstone eval --strict` reports comic-native metrics and
  treats missing evidence as `absent`, never as a pass. CI runs it on a
  committed fixture, including a gate regression. Multi-agent handoffs, gate
  refusal rate and human interventions are evidence-backed metrics too.
- **Keyword-first knowledge** — approved scene notes feed `{{scene_notes}}`
  offline. Optional OpenAI-compatible embeddings are an explicit operator
  configuration, never a default dependency.
- **Zero-cost image path** — one free `AGNES_API_KEY`; `agnes-3.0-flash` for
  scripting and `agnes-image-2.5-flash` for panels and img2img consistency.
- **Pluggable providers** — `PROVIDER=openai_compat` for Agnes-protocol
  compatible gateways; the zero-cost default stays Agnes.

<p align="center">
  <img src="assets/readme/section-why.svg" width="100%" alt="Why Inkstone" />
</p>

Most novel-to-comic tools are a fixed pipeline: one pass, one order, and no
honest answer when a panel or a page fails halfway through a 40-chapter book.
Inkstone is built as an **Agent around a comic pipeline**:

| The model decides | The loop decides |
|---|---|
| which stage runs next | the budget caps and the deadline |
| which panel to redraw | when a gate refuses export |
| when it has enough evidence to stop | what is written to the checkpoint and trace |
| how to react to a failed draw or a review | whether a resume is legal |

That split is the point. A comic is a long, failure-prone artifact; the useful
agent is the one that can be interrupted, inspected, resumed, and evaluated —
not the one that writes the most elaborate plan.

**This is a vertical Agent, not a framework.** The tool set is the comic
production stage set (`read_chapter` … `export`); there is no dynamic tool
creation, no general multi-agent runtime, and no plugin marketplace. The
optional `--team` mode is four fixed comic roles over one supervisor and one
checkpoint, not an orchestration framework. The pipeline is the runtime; the
Agent is the product.

<p align="center">
  <img src="assets/readme/section-how.svg" width="100%" alt="How it works" />
</p>

<p align="center">
  <img src="assets/readme/pipeline.svg" width="100%" alt="Pipeline: Split → Extract → Board → Paint → Export" />
</p>

```
                         inkstone agent
                               │
                 tool(name, args)  ← one production tool per turn
                 decide(action, args) on a legacy provider
                               │
   read ─ extract ─ bible ─ plan ─ render ─ review ─ redraw
                               │
                 letter ─ check_structure ─ export ─ finish
                               │
        cas/ + index/   review/   agent_state.json   runs.jsonl
```

The tools call the same implementations as `generate`: `core/screenwriter.py`
for extract / bible / page plan, `core/comic/*` for layout, lettering and
export. The Agent does not have a parallel toy path.

Each production action has its own closed tool schema, so the director chooses
a tool by name. A provider that cannot report which function it selected gets
the legacy single `decide` function; its `action` and arguments normalize into
the same dispatcher. An unknown tool or invalid arguments is recorded as an
observation, not a failed run, so the next turn can choose a legal tool.

<p align="center">
  <img src="assets/readme/section-quickstart.svg" width="100%" alt="Quick Start" />
</p>

> **Prereqs:** Python 3.10+, [uv](https://docs.astral.sh/uv/), and a free
> [Agnes](https://agnes-ai.com) API key.

```bash
# 1. Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install Inkstone (runtime + dev/test tooling)
uv sync --extra dev

# 3. Provide the free key
cp .env.example .env
#    then set AGNES_API_KEY=sk-xxx
```

Run the director on the bundled scene:

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/agent \
  --image-budget 4 --chat-budget 20 --max-turns 16 --require-review

# Optional: fixed specialist workers over the same checkpoint and tools
uv run inkstone agent --book examples/scene1.txt --out comic_out/team \
  --team --max-delegations 2 --max-worker-turns 3 --image-budget 4

# Optional: one chapter, one checkpoint (repeat with --chapter 1, 2, ...)
uv run inkstone agent --book examples/scene1.txt --out comic_out/book \
  --chapter 0 --image-budget 4 --chat-budget 20 --max-turns 16
```

Inspect without paying for a turn, resume after a pause, or evaluate the run:

```bash
uv run inkstone agent --out comic_out/agent --status
uv run inkstone agent --out comic_out/agent --answer "keep 祥子 and 骆驼祥子 separate"
uv run inkstone eval --run comic_out/agent --strict
```

The batch shortcut runs the fixed order once:

```bash
uv run inkstone generate examples/scene1.txt --out comic_out/batch --format cbz
```

Verify the install — the suite is fully offline:

```bash
uv run pytest
```

### Inspect the Agent's evidence without an API key

The committed fixture is a **scripted offline recording**: the actual director
loop and pipeline code run, but the chat provider is scripted and the image
provider is fake. It has real CAS objects and a review packet, but it is **not**
evidence that a live model chose these steps or that real comic art was
generated. It exists so the inspect, verify, eval, and gate paths can be
exercised with no key:

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
./examples/agent_demo.sh inspect
```

See [docs/guides/agent-demo.md](docs/guides/agent-demo.md) for the full
walkthrough (under 15 minutes, no GPU) and
[docs/guides/agent-production.md](docs/guides/agent-production.md) for the
architecture, tool table, budgets, gates, and eval contract.

## What the loop guarantees

**Budgets.** `--image-budget` caps panel calls; `--chat-budget` caps every
forced chat call; `--max-turns` caps decisions; `--deadline-minutes` caps wall
time from the checkpoint start. All four are enforced by the loop, not by the
prompt.

**Human gates.** Export is refused while an alias pair is undecided, while a
planned panel has no image, or (with `--require-review`) while a drawn panel has
no review verdict. `--no-require-review` clears a stored review gate.

**Recovery.** A stop is written to the checkpoint, `agent_trace.jsonl`, and
`runs.jsonl`. Re-running the same `--out` resumes; `--answer` resumes a run that
is `awaiting_user`; `--stop-file` pauses cleanly at a turn boundary. A provider
429 after its retries pauses as `stop_reason: rate_limit` and can be resumed
with a plain rerun; other errors still require a fix or `--fresh`.

**Audit.** Every turn records the tool, its accepted or rejected arguments, the
observation, whether the call was refused, the budgets, and the gate verdict.
The director and workers also see a bounded recent-turn history. Every panel and
the export have a CAS manifest;
`review/manifest.json` records the budgets, gates, model snapshot, artifact
keys, and the knowledge provenance digest.

## Eval as the release contract

`inkstone eval` reads a run's own files. A metric with nothing to read is
`absent` — never a pass, never a fabricated zero.

| Metric | Rule |
|---|---|
| `panel_completion` | all planned panels drawn = pass; ≥80% warns |
| `review_coverage` | every drawn panel has a review verdict = pass |
| `redraw_rate` | model-requested redraws per drawn panel; ≤0.25 passes |
| `lettering_span_fidelity` | every lettering box is a contiguous source span; below 1.0 fails |
| `completion_under_budget` | completed within image and turn budgets |
| `structure_ok` | the run's own `check_structure` evidence |
| `budget_headroom`, `chat_headroom`, `turns_used` | caps and spend are visible |
| `trace_completeness` | at least one trace line per turn |
| `export_gate_clear` | an export made under an unresolved human gate **fails** |
| `artifact_cas_coverage` | every drawn panel has a CAS manifest |
| `review_packet` | `review/manifest.json` exists |
| `knowledge_provenance` | retrieved documents carry a digest recorded in the manifest |
| `handoff_completeness` | every specialist handoff records role, task, status and actions |
| `gate_refusal_rate` | gate refusals over gate + export events; above half warns |
| `human_intervention_count` | explicit answers, rebuilds, human redraws, alias resolutions, review confirmations; zero passes |
| `export_clearance` | exports over exports + gate refusals; below half warns |
| `intervention_density` | human events over planned/stored pages; no page denominator is absent |

`--strict` exits non-zero on any `fail`. CI runs it on
`tests/fixtures/agent_run`, and `tests/fixtures/agent_gate_blocked` asserts that
the gate regression fails. See the
[agent production guide](docs/guides/agent-production.md) for failure modes.

<p align="center">
  <img src="assets/readme/section-why.svg" width="100%" alt="Tools and runtime" />
</p>

## The pipeline behind the Agent

The comic domain is the runtime the Agent drives:

- **Panel-compose (default)** plans one comic page per chunk, paints each panel
  as its own image, composes the page locally, and overlays caption / dialogue /
  sfx with real fonts. `INKSTONE_RENDER_MODE=finished_page` is the one-image-per-
  page fallback; `storyboard` is the legacy grid path.
- **Character consistency without a GPU** — L1 prompt hard-description (on),
  L2 reference img2img from a frozen portrait (on), optional L3 PIL/OpenCV face
  overlay (off, `INKSTONE_L3=1`). Alias variants wait for a human merge/dismiss;
  a merge marks affected panels stale for selective redraw.
- **Reliability** — token-bucket rate limiting, exponential backoff, and error
  collection against 429/503; `state.json` resume for the batch path.
- **Review packet** — `generate` writes `review/` evidence (source, effective
  prompts, plans, structure report, decisions). The Agent writes the same
  packet shape plus its turn trace.

<p align="center">
  <img src="assets/readme/section-how.svg" width="100%" alt="Web UI and harness" />
</p>

## Web UI, harness A/B, knowledge

- **Web UI** — `uv run inkstone web` starts the zero-dependency local UI (no new
  pip package). Paste a novel and hit Generate, or open `/agent` for the local
  Agent skeleton: run status, budgets, gates, recent trace and an answer form
  that resumes a waiting director through the same loop. Starting runs,
  streaming turns and confirmed export buttons from the browser are next-tag
  work. The same `web/index.html` runs in demo mode on
  [GitHub Pages](https://phaethix.github.io/inkstone/).
- **Harness A/B** — the editable prompt tree under `core/harness/data/` can be
  compared planning-only, picked blind, and composed into a candidate
  (`inkstone experiment ...`). The picked tree is validated before the first
  billable call and its digest is recorded in the review manifest.
- **Scene knowledge** — Markdown documents under `docs/knowledge/` (or
  `$INKSTONE_KNOWLEDGE_DIR`) with a draft → approved → expired lifecycle, an
  append-only `audit.jsonl`, and a provenance digest recorded in the review
  manifest. The director retrieves approved, unexpired documents and injects
  them through the harness `{{scene_notes}}` slot. Keyword retrieval is the
  default; `INKSTONE_KNOWLEDGE_EMBEDDINGS=1` plus an OpenAI-compatible
  `/embeddings` endpoint enables the optional vector path
  (`inkstone knowledge backend` shows the non-secret status).
- **MCP + Agent Skill** — `uv run inkstone mcp` serves the same commands over
  local stdio; `skills/inkstone-comic/SKILL.md` packages the workflow for a host
  agent. Both are optional surfaces over the same product.

## Configuration

Inkstone reads environment variables (copy `.env.example` → `.env`; the CLI
loads it automatically). Model overrides (`--chat-model`, `--image-model`,
`--provider`, `--base-url`) apply to one run and are never written to `.env`.

| Variable | Required | Default | Description |
|----------|:---:|---|---|
| `AGNES_API_KEY` | ✅ | — | Free Access tier key; the only thing ordinary users need. |
| `AGNES_BASE_URL` | | `https://apihub.agnes-ai.com/v1` | Agnes API root. |
| `AGNES_CHAT_MODEL` | | `agnes-3.0-flash` | Text / tool-calling model. |
| `AGNES_RATE_LIMIT` | | `20` | Free-tier text + image-1K RPM ceiling (×0.8 safety factor). |
| `AGNES_IMAGE_2K_RPM` / `AGNES_IMAGE_3K_RPM` | | `10` / `1` | Free-tier image rate ceilings. |
| `AGNES_IMAGE_I2I_MODEL` | | `agnes-image-2.5-flash` | Model used for consistency img2img. |
| `AGNES_IMAGE_MAX_RETRIES` / `AGNES_IMAGE_RETRY_BASE_DELAY` | | `5` / `5.0` | Image retry policy. |
| `PROVIDER` | | `agnes` | `openai_compat` routes to configured OpenAI-style base URLs. |
| `INKSTONE_L3` | | `0` | Experimental PIL/OpenCV face overlay (`1` to turn on). |
| `INKSTONE_GENRE` | | `general` | Domain notes for planning: `general` or `wuxia`. |
| `INKSTONE_REVIEW_PACKET` | | `1` | Write the local `review/` evidence packet. |
| `INKSTONE_LESSONS` | | `1` | Inject active craft lessons into page planning. |
| `INKSTONE_EXPERIMENTS_DIR` | | `comic_out/experiments` | Root the Web A/B tab lists. |
| `INKSTONE_HARNESS_DIR` / `INKSTONE_HARNESS` | | — / `1` | Run with a harness tree; `0` forces the builtin tree. |
| `INKSTONE_DATA_DIR` | | `~/.inkstone` | Shared quota, budget, lesson and data files. |
| `INKSTONE_KNOWLEDGE_DIR` | | `docs/knowledge` (checkout) or `<data>/knowledge` | Markdown corpus for `inkstone knowledge` and the director. |
| `INKSTONE_KNOWLEDGE_EMBEDDINGS` | | `0` | Optional vector retrieval. `1` = HTTP (`INKSTONE_EMBEDDINGS_BASE_URL` + `INKSTONE_EMBEDDINGS_MODEL`); `local` = deterministic offline hashing backend for tests/no-network practice; keyword remains the default. |
| `INKSTONE_RENDER_MODE` | | `panel_compose` | `finished_page` and `storyboard` are explicit alternatives. |
| `INKSTONE_PANEL_SIZE` / `INKSTONE_PAGE_SIZE` | | `1024x1024` / `1024x1536` | Canvas sizes; both fall back to `1024x1024` once when the provider rejects a size. |
| `INKSTONE_LETTERING` | | `0` | Art-only pages by default; `1` / `--export-lettered` opts into text overlay. |
| `INKSTONE_FONT_PATH` | | (auto) | TrueType/OpenType font for bubbles. |
| `INKSTONE_WEBTOON_MAX_PIXELS` | | `200000000` | Refuse a single-strip webtoon above this budget. |
| `INKSTONE_UI_HOST` / `INKSTONE_UI_PORT` | | `127.0.0.1` / `8000` | Web bind address. |
| `INKSTONE_IMAGE_DOWNLOAD_HOSTS` | | (public https) | Optional allowlist for provider image URLs. |

## Status and release

- `main` is CI-covered: lint, format, the full offline test suite, the offline
  Agent eval, and the gate regression.
- The Agent, CAS/review parity, eval gate, knowledge lifecycle, agentic RAG
  controller, confirmed MCP plan/draw, the Web Agent skeleton and chapter-scoped
  checkpoints are committed and tested. The next release adds Web streaming and
  starting runs, combined multi-chapter binding, and a tag.
- **v0.2.0 is tagged and released** at
  [github.com/phaethix/inkstone/releases/tag/v0.2.0](https://github.com/phaethix/inkstone/releases/tag/v0.2.0).
  `pyproject.toml` and the tag agree on `0.2.0`. The release notes list the
  known limits (Web streaming/start, combined chapter binding) rather than
  hiding them.
- Optional specialist workers, agentic/embedding retrieval, confirmed MCP
  plan/draw, the new eval proxies, chapter-scoped checkpoints and the Web Agent
  skeleton landed **after** `v0.2.0`. They are on `main` and unreleased until
  the next tag; the release notes above do not claim them.

See [docs/ROADMAP.md](docs/ROADMAP.md) for released / prototype / next with
acceptance checks.

## Resources

- **Agent production guide** — [docs/guides/agent-production.md](docs/guides/agent-production.md)
- **Reproducible demo** — [docs/guides/agent-demo.md](docs/guides/agent-demo.md)
- **Multi-chapter workflow** — [docs/guides/multi-chapter.md](docs/guides/multi-chapter.md)
- **Web Agent skeleton** — [docs/guides/web-agent.md](docs/guides/web-agent.md)
- **Intervention/audit events** — [docs/guides/interventions.md](docs/guides/interventions.md)
- **Design note** — [docs/design/2026-12-08-agent-director-refactor.md](docs/design/2026-12-08-agent-director-refactor.md)
- **Implementation status** — [docs/ROADMAP.md](docs/ROADMAP.md)
- **Developer onboarding** — [docs/ONBOARDING.md](docs/ONBOARDING.md)
- **Contributing** — [CONTRIBUTING.md](CONTRIBUTING.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). All code, docs, and commit messages are
in English; commits follow
[Conventional Commits](https://www.conventionalcommits.org/).

---

<p align="center">
  MIT License — <a href="./LICENSE">LICENSE</a>
</p>
