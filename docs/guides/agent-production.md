# Operator guide: the agent director

`inkstone agent` is the experimental control surface where a model chooses one
production step per turn instead of following the fixed pipeline order. This
guide is the operator manual for it: what it costs, what it records, how to
stop or resume it, and which parts are not finished.

The product is still novel-to-comic: text in, PDF/CBZ/PNG out. The director
does not generate anything itself — every action calls the same stage functions
`generate` uses (`core/screenwriter.py`, `core/comic/*`).

## Quick start

```bash
uv sync --extra dev
cp .env.example .env          # AGNES_API_KEY
uv run inkstone agent --book examples/scene1.txt --out comic_out/agent --image-budget 4
uv run inkstone agent --out comic_out/agent --status
```

`--status` reads the checkpoint and prints budgets, panel counts, gates, the
pending question, and the export path. It never calls a model.

## The actions

The model must call `decide` exactly once per turn. The action set is closed;
an unknown action is an observation, not a crash.

| Action | Costs | What it runs |
|---|---|---|
| `read_chapter` | — | `core.comic.segmentation.source_units`; the excerpt is returned to the model |
| `extract_cast` | 1 chat | `screenwriter.extract_story_elements` |
| `build_bible` | 1–2 chat | `screenwriter.reconcile_visual_bible`, then locks face/hair/outfit rows |
| `plan_pages` | 1 chat | `screenwriter.plan_comic_pages` (lettering on, panel budget 4) |
| `render_panel` | 1 image | image provider, art-only panel prompt (no balloons) |
| `review_panel` | 1 chat (vision) | panel image + cast description |
| `redraw_panel` | 1 image | same draw path; capped by `--max-redraws` (default 2) |
| `resolve_alias` | — | merges or keeps one name pair; rewrites planned panel names |
| `letter_pages` | — | `core.comic.page_compose.compose_page_panels` with deferred lettering |
| `check_structure` | — | the run's own structural checks, stored as evidence |
| `retrieve_knowledge` | — | `core.knowledge` keyword search; notes inject into the next plan |
| `ask_user` | — | pauses the run and stores one question |
| `export` | — | binds lettered pages as PDF, CBZ, or PNG |
| `finish` | — | requires a successful export and passing gates |

`letter_pages` reports source fidelity: every caption/dialogue/sfx is checked
against the read source text (`retain_source_lettering` plus a whitespace-
insensitive fallback). A lettering string the source does not contain is a
broken span, and `check_structure` fails on it.

## Budgets and stops

Four independent caps. They fail differently on purpose:

| Flag | What it counts | Behavior on exhaustion |
|---|---|---|
| `--image-budget N` | panel image calls | the draw is refused as an observation; the model may still letter/check/export |
| `--chat-budget N` | every forced call: decide, extract, bible, plan, review | the run pauses before the next call, `stop_reason: chat_budget` |
| `--max-turns N` | director turns | the run pauses between turns, `stop_reason: turn_limit` |
| `--deadline-minutes N` | wall clock from the checkpoint start | the run pauses before the next turn, `stop_reason: deadline` |

`--chat-budget 0` means unlimited (the default). The image budget is always a
hard cap. `--stop-file PATH` pauses at the next turn boundary when the file
exists (`stop_reason: operator_stop`); the path is stored in the checkpoint so a
resume keeps watching it.

A paused run resumes by re-running the same `--out`; `--answer TEXT` resumes a
run that is `awaiting_user`. Every stop reason is written to the checkpoint,
`agent_trace.jsonl`, and `runs.jsonl` (`source: "agent"`).

## Human gates

Three gates can refuse `export`, and the refusal is an observation the model
must fix:

1. **Alias gate** — two cast names where one contains the other
   (`祥子` / `骆驼祥子`) are ambiguous. The bible stage may apply a
   high-confidence merge; anything else waits for `resolve_alias`. A human
   answers through `ask_user`, then the director calls `resolve_alias` with
   `merge` or `keep`.
2. **Completeness gate** — a planned panel that was never drawn is a hole in
   the book, so export refuses instead of silently skipping it.
3. **Review gate** — with `--require-review` (and `--min-review-coverage`,
   default 1.0), every drawn panel must carry a vision-review verdict first.

`--no-require-review` clears a review gate stored by an earlier run.

## Artifacts

```text
comic_out/agent/
├── agent_state.json      checkpoint (schema 2): budgets, cast, bible rows,
│                         pages, panels + review verdicts, lettering stats,
│                         gates, knowledge refs, structure evidence, summary
├── agent_trace.jsonl     append-only: one line per turn, plus stop/answer lines
├── runs.jsonl            project audit; agent stops are `source: "agent"`
├── agent_panels/         one PNG per panel
├── agent_pages/          composed blank + lettered pages
├── agent_export/         the pages that were actually bound
├── comic.pdf | .cbz      the export
└── agent_png/            PNG export target
```

`agent_state.json` is the contract shared by the loop, the tools, and
`inkstone eval`. Adding a field is safe; renaming or dropping one breaks eval
and silently changes resume behavior.

## Scene knowledge

`retrieve_knowledge` reads the local corpus (Markdown with `---` front matter:
`id`, `title`, `kind` = `style`|`cast`|`craft`, `genre`, `tags`) and injects the
hits into the next page plan through the harness `{{scene_notes}}` slot.
Retrieval is keyword-based and offline by default; `KnowledgeStore.search(embed=...)`
is an explicit optional seam and is not wired to any provider.

```bash
uv run inkstone knowledge list
uv run inkstone knowledge search "ink wash duel" --genre wuxia
uv run inkstone knowledge add --title "Night market" --kind style --body "..."
```

The corpus lives in `docs/knowledge/` for a source checkout; set
`INKSTONE_KNOWLEDGE_DIR` to use another directory.

This is **not** the craft-lesson library. `core/lessons.py` is one
human-approved lesson per gate decision, retrieved by cue keywords into
`{{craft_notes}}`. The two corpora stay separate.

## Prompt harness experiments

The page-plan template now has a `{{scene_notes}}` slot next to
`{{craft_notes}}`; both are rendered only when non-empty. A new prompt technique
belongs in a candidate harness, not in a side app:

```bash
uv run inkstone harness validate --dir examples/harness_candidates/beat_coverage
uv run inkstone experiment plan \
  --book examples/showcase/journey-west-ch1/source.txt \
  --out comic_out/exp-beat \
  --candidate base \
  --candidate examples/harness_candidates/beat_coverage \
  --shared-evidence
uv run inkstone experiment pick --run comic_out/exp-beat --choice A --why "fewer repeated pages"
```

The `beat_coverage` candidate adds a "Before you answer" pass that names the
turns in the excerpt before emitting pages. The builtin tree is never modified
by a candidate.

## Evaluation

```bash
uv run inkstone eval --run comic_out/agent                 # text table
uv run inkstone eval --run comic_out/agent --format json --write
uv run inkstone eval --run comic_out/agent --strict        # exit 1 on any fail
```

Agent metrics: `panel_completion`, `review_coverage`, `redraw_rate` (model
redraws per rendered panel — not a human redraw rate), `lettering_span_fidelity`,
`completion_under_budget`, `structure_ok`, `budget_headroom`, `turns_used`,
`chat_headroom`, `trace_completeness`. A project run (`state.json` + `runs.jsonl`
+ `review/`) reports `pages_stored`, `structure_ok`, `human_redraw_rate`, stop
and failure counts — each one `absent` when the artifacts do not carry it.

This is app-local evaluation, not a public benchmark. No GAIA, WebArena, or
SWE-bench score lives here.

## MCP and Agent Skill

`uv run inkstone mcp` serves the same commands as MCP tools over stdio:
`inkstone_agent_status`, `inkstone_structure`, `inkstone_agent_answer`,
`inkstone_eval`, `inkstone_knowledge_search`. It is local stdio with no auth and
no network listener, by design.

`skills/inkstone-comic/SKILL.md` is an Agent Skill that teaches a host agent the
same workflow with honest status labels. Neither surface adds a dependency or a
second product.

## Known limits

- The director's artifacts are **not** in the content-addressed store: no
  `index/` manifest, no `stage_source_hash` identity, no `review/` packet. A
  panel drawn by the director cannot be reused by `generate`.
- `agent_state.json` has no migration step; only additive changes are safe.
- The agent is CLI-first; the Web UI has no agent tab.
- The panel budget is 4 per plan, an experience value like the pipeline's.
- `plan_pages` plans everything already read in one chat call, and the new plan
  replaces the previous one. For a long book, read and plan chapter by chapter;
  the director does not chunk a 40k-character chapter the way `generate` does.
- The model view is bounded (30 pages, 40 bible rows); beyond that the director
  sees counts, not every row. Plan smaller scopes for long sources.
- Multi-agent role splitting is not implemented. The stage calls are already
  role-separated (planner, bible reconcile, vision reviewer); a further split
  would only earn its place when a stage needs a different model, budget, or
  gate.
- These surfaces are a local working tree, not a release. See
  [`../ROADMAP.md`](../ROADMAP.md).
