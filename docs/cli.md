# CLI reference

Every command is `uv run inkstone <command> [flags]` from a source checkout
(or `inkstone <command>` after an editable install). The unified CLI loads the
repo-root `.env` automatically. For the live flag list of any command, run
`uv run inkstone <command> --help`.

`inkstone agent` is the primary surface. `inkstone generate` is the batch
shortcut over the same stages.

## Commands

| Command | Purpose |
|---|---|
| `agent` | Model-directed, budgeted, gated, resumable production |
| `generate` | One fixed pass through the same pipeline |
| `plan` | Offline density / cost / duration estimate; draws nothing |
| `web` | Local Web UI at `http://127.0.0.1:8000` |
| `eval` | Comic-native metrics over one local run; no model call |
| `mcp` | Serve the same tools over MCP on stdio |
| `knowledge` | Inspect and maintain the scene-knowledge corpus |
| `verify` | Check that `index/` manifests agree with `cas/` bytes |
| `structure` | Stored source / beats / lettering / order / blocks; not a quality gate |
| `read` | Write a browser reader for stored page images |
| `gate` | Sample-gate decisions (`accept`, `redraw`, `accept-and-flag`) |
| `identity` | Consistency ledger: view, merge, confirm, redraw a portrait |
| `rebuild` | Clear tombstones so a stage can regenerate |
| `prune` / `gc` | Reclaim unreferenced assets or CAS objects (dry-run by default) |
| `migrate` | Check or apply manifest schema upgrades |
| `stages` | List the declarative stage catalog |
| `prompt` | Render the exact chat request for one stage; no model call |
| `harness` | Validate or list prompt-harness components |
| `lesson` | Approve, list, or retire craft lessons |
| `experiment` | Planning-only blind A/B harness probes |
| `coverage` | Legacy PageScript field report (prototype) |

Model overrides on `agent`, `generate`, and `web`: `--chat-model`,
`--image-model`, `--provider {agnes,openai_compat}`, `--base-url`. They apply
to one run and are never written to `.env`.

## `inkstone agent`

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/agent \
  --image-budget 4 --chat-budget 20 --max-turns 16 --require-review
```

| Flag | Meaning |
|---|---|
| `--book PATH` | Novel text (default `examples/scene1.txt`) |
| `--out DIR` | Run directory (default `comic_out/agent`). Resume reads `agent_state.json` |
| `--image-budget N` | Hard cap on panel image calls (default 4 on a fresh run) |
| `--chat-budget N` | Cap on chat calls; `0` means unlimited (fresh-run default) |
| `--max-turns N` | Cap on director decisions (default 16) |
| `--deadline-minutes N` | Wall-clock cap from the checkpoint start; `0` means none |
| `--stop-file PATH` | Pause at the next turn boundary when the file exists |
| `--require-review` | Refuse export until every drawn panel has a review verdict |
| `--no-require-review` | Clear a review gate stored by an earlier run |
| `--min-review-coverage F` | Coverage the review gate needs, `0..1` (default `1.0` when the gate is on) |
| `--max-redraws N` | Maximum redraws per panel (default 2) |
| `--team` / `--no-team` | Opt in to, or disable, fixed specialist workers |
| `--max-delegations N` | Supervisor delegation cap (default 6) |
| `--max-worker-turns N` | Worker decisions per delegation (default 4) |
| `--knowledge-rounds N` | Agentic retrieval rounds per query (`1-4`, default 2) |
| `--no-knowledge` | Skip scene-knowledge retrieval |
| `--answer TEXT` | Resume a run that is `awaiting_user` |
| `--chapter N` | One chapter, own checkpoint under `<out>/chapters/chapter_NNNN/` |
| `--chapter-list` | List `<out>/chapters/index.json`; no model call |
| `--status` | Print the checkpoint; no model call |
| `--fresh` | Discard the checkpoint in `--out` and start again |
| `--pages N` / `--target-pages N` | Plan about 4 panels per requested page and read past the default excerpt |
| `--panels N` | Plan this many panels (wins over `--pages`) and read the full chapter |
| `--full-chapter` | Read the whole chapter instead of the default 2000-character excerpt |

Resume is a plain re-run of the same `--out`. `--fresh` and `--answer` cannot
be combined; `--fresh` and `--status` cannot be combined.

Inspect, answer, and score a run:

```bash
uv run inkstone agent --out comic_out/agent --status
uv run inkstone agent --out comic_out/agent --answer "keep 祥子 and 骆驼祥子 separate"
uv run inkstone eval --run comic_out/agent --strict
```

Optional team mode:

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/team \
  --team --max-delegations 2 --max-worker-turns 3 --image-budget 4
```

Chapter-scoped run:

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/book \
  --chapter 0 --image-budget 4 --chat-budget 20 --max-turns 16
```

See [guides/agent-production.md](guides/agent-production.md) for budgets,
gates, recovery, and the tool set.

## `inkstone generate`

```bash
uv run inkstone generate examples/scene1.txt --out comic_out/batch --format cbz
```

| Flag | Meaning |
|---|---|
| `source` / `--book PATH` | Novel text (default `examples/scene1.txt`) |
| `--out DIR` | Output directory |
| `--project ID` | Stable id for resume |
| `--format {page,webtoon,cbz}` | PDF (default), long-strip PNG, or CBZ |
| `--budget N` | Pause after N billable calls |
| `--carry-over` / `--no-carry-over` | Re-arm the same budget on a later calendar day (default: do not) |
| `--yes` | Render past the sample gate without confirmation; audited |
| `--fresh` | Clear the `--out` project and regenerate |
| `--export-lettered` | Opt into deferred-lettering pages |
| `--export-art-only` / `--no-lettering` | Bind unlettered art pages |
| `--harness-dir DIR` | Validated harness tree (default: builtin) |
| `--density {A,B,C}` | Panel budget: overview / chapter-complete / near-original |

Ordinary `generate` runs publish clean art pages. Lettering is opt-in
(`--export-lettered` or `INKSTONE_LETTERING=1`). The Agent letters pages when
the plan carries caption, dialogue, or sfx text.

## `inkstone eval`

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
```

| Flag | Meaning |
|---|---|
| `--run DIR` | Agent run (`agent_state.json`) or project run (`state.json`) |
| `--format {text,json,markdown}` | Report format (default `text`) |
| `--write` | Also write `eval.json` and `eval.md` into the run directory |
| `--strict` | Exit 1 on any `fail`. An `absent` metric does not fail |

See [eval.md](eval.md).

## Other commands

```bash
uv run inkstone plan --book examples/scene1.txt
uv run inkstone web
uv run inkstone mcp
uv run inkstone knowledge list
uv run inkstone knowledge search "lonely rain"
uv run inkstone verify --out tests/fixtures/agent_run
uv run inkstone harness validate
uv run inkstone prompt --stage extract --text "第一章"
```

| Command | Flags |
|---|---|
| `plan` | `--book` (required), `--out`, `--density {A,B,C}`, `--format {page,webtoon,cbz}`, `--api {agnes,openai-compat}`, `--concurrency`, `--price-per-panel` |
| `web` | `--host`, `--port`, plus the model overrides |
| `mcp` | `--once` answers one stdin request and exits |
| `knowledge` | `list`, `search`, `index`, `add`, `approve`, `expire`, `audit`, `backend` |
| `verify` | `--out` |
| `structure` | `--out`, `--source`, `--format {text,json}`, `--strict` |
| `read` | `--out` |
| `gate` | `--out`, `--project`, `--key`, `--decision`, `--reason {page,bible}`, `--show` |
| `identity` | `--view`, `--merge`, `--confirm`, `--page`, `--redraw-portrait`, `--out` |
| `rebuild` | `--out`, `--stage {render,letter,export,layout}`, `--key` (repeatable) |
| `prune` / `gc` | `--out`, `--older-than` (required), `--apply` |
| `migrate` | `--out`, `--apply`, `--check`, `--json` |
| `stages` | `--json` |
| `prompt` | `--stage` (required), `--text`, `--file`, `--from-run`, `--chunk`, `--model`, `--genre`, `--harness-dir`, `--json` |
| `harness` | `validate`, `list`; both accept `--dir` |
| `lesson` | `add`, `list`, `retire`, `audit` |
| `experiment` | `plan`, `pick`, `sequence`, `compose` |
| `coverage` | `--out`, `--source`, `--format`, `--strict`, threshold flags |

`knowledge search` defaults to keyword retrieval. `--embeddings` uses the
optional backend from [configuration.md](configuration.md).
