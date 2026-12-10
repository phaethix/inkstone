---
name: inkstone-comic
description: Operate the Inkstone local-first novel-to-comic CLI and its MCP tools. Use when turning a local novel or chapter text into comic pages (PDF, CBZ, or PNG), resuming or inspecting an Inkstone project or director run, checking stored structure or app-local eval metrics, or searching the local comic-scene knowledge base.
---

# Inkstone: novel in, comic out

This skill teaches you to operate Inkstone, a local-first CLI that reads a plain
`txt` novel and writes comic pages: a paginated PDF by default, or CBZ, or a
webtoon PNG strip. It is not a general coding agent and not a shell for arbitrary
commands. Your job is to drive the existing commands, read their artifacts, and
report honestly what was and was not produced.

## What Inkstone is (and is not)

- **Local-first, free, no GPU.** The default provider is the free Agnes
  multimodal API; you need one `AGNES_API_KEY` in the repo-root `.env`. There is
  no local model, no GPU path, and no paid tier requirement. `PROVIDER=openai_compat`
  routes to an Agnes-protocol-compatible gateway instead.
- **Character consistency is L1 + L2 by design:** appearance text plus reference
  img2img. That is "medium" consistency — the honest ceiling of a free, no-GPU
  model. Don't promise more. The optional L3 face overlay is off by default
  (`INKSTONE_L3=1` opts in).
- **One entry point.** Every command runs from the repo root as
  `uv run inkstone <command> [flags]`. The repo-root `.env` is loaded
  automatically, so nothing needs exporting.
- **It is not a benchmark or a quality gate.** `structure`, `coverage`, `eval`
  and the density estimate report what is recorded; they do not prove the comic
  is good, and "absent" is never "pass".

## Preconditions

```bash
uv sync --extra dev                       # runtime + test tooling
cp .env.example .env                      # then set AGNES_API_KEY=sk-xxx
uv run inkstone --help                    # the command list
uv run inkstone <command> --help          # authoritative flags for one command
```

Provider credentials are only needed for commands that call the model
(`generate`, `agent`, and `agent --answer`). `plan`, `structure`, `eval`,
`knowledge search`, `read`, `verify`, `migrate`, `prune`, `gc`, `gate`,
`identity`, `rebuild` and `mcp` do not call a provider.

If a flag or command in this skill is missing from `--help` in your checkout,
that checkout is older than this skill: report the gap instead of inventing the
flag or the output.

## The two production paths

### 1. Unattended: `generate` (released core pipeline)

```bash
# Estimate first. Offline, no model call, uncalibrated prediction.
uv run inkstone plan --book novel.txt --density B --format page

# One chapter-complete run.
uv run inkstone generate --book novel.txt --out comic_out/book --density B --format page

# Resume: re-running the same --out reuses stored pages and costs nothing for them.
uv run inkstone generate --book novel.txt --out comic_out/book

# Deliverables: comic_out/book/comic.pdf, or --format cbz / webtoon (PNG strip path).
```

Flags that change the run, and what they mean:

| Flag | Effect |
|---|---|
| `--book PATH` (or positional source) | The novel text; defaults to `examples/scene1.txt` |
| `--out DIR` | Output project; default `comic_out`, or `comic_out/<project>` with `--project` |
| `--project ID` | Stable project id so a re-run resumes instead of starting over |
| `--density A\|B\|C` | Planning budget tier: A overview, B chapter-complete (default), C near-original |
| `--format page\|webtoon\|cbz` | PDF (default), long-strip PNG, or a zip of pages |
| `--budget N` | Pause after N billable calls; resume later with the same command |
| `--yes` | Skip the human sample gate. Audited. Never use it on someone else's book without asking |
| `--fresh` | Delete the `--out` project and regenerate. Destructive; confirm first |
| `--export-lettered` | Opt into captions/dialogue/SFX overlay. Default publishes clean art pages |
| `--chat-model` / `--image-model` / `--provider` / `--base-url` | Single-run overrides, never written to `.env` |

The sample gate is a real pause, not a failure: it stops after a small sample so
a human can accept, redraw, or accept-and-flag before the rest of the book is
paid for. Use `uv run inkstone gate --out DIR --show` to see it, and
`--decision accept|redraw|accept-and-flag --key KEY [--reason page|bible]` to
record a decision. `--yes` bypasses this gate and is audited into `runs.jsonl`.

### 2. Directed: `inkstone agent` (primary control surface)

A model acts as director and chooses one step per turn against a persisted
checkpoint, using the same stage implementations as `generate` (the same Visual
Bible, page planner, lettering compositor and export engine — the director only
picks the order). The loop owns the budgets, deadline, stop file, human gates
and checkpoint. A director run writes the same CAS manifests and `review/`
packet as `generate`, including the knowledge provenance digest; `inkstone eval
--strict` is the release gate. See `docs/guides/agent-production.md`.

```bash
uv run inkstone agent --book novel.txt --out comic_out/agent --image-budget 4 --max-turns 16
uv run inkstone agent --out comic_out/agent --status     # checkpoint only, no model call
```

Operator flags:

| Flag | Effect |
|---|---|
| `--out DIR` | Run directory, default `comic_out/agent`; resume uses `agent_state.json` there |
| `--book PATH` | Source novel for a fresh run; default `examples/scene1.txt` |
| `--image-budget N` | Hard cap on panel image calls for the run (default 4) |
| `--chat-budget N` | Cap on chat calls (director tool or `decide`, extract, bible, plan, review); 0 = unlimited |
| `--max-turns N` | Cap on director decisions (default 16) |
| `--deadline-minutes N` | Pause at a wall-clock deadline; 0 = none |
| `--stop-file PATH` | Pause at the next turn boundary when this file exists |
| `--require-review` | Refuse export until every drawn panel was reviewed (`--no-require-review` clears it) |
| `--min-review-coverage F` | Coverage the review gate needs, 0..1 (default 1.0 when the gate is on) |
| `--max-redraws N` | Redraws allowed per panel (default 2) |
| `--team` / `--no-team` | Opt in/out of bounded specialist workers (screenwriter, painter, letterer, reviewer); default off |
| `--max-delegations N` | Supervisor delegation cap (default 6) |
| `--max-worker-turns N` | Worker turns per delegation (default 4) |
| `--knowledge-rounds N` | Agentic retrieval rounds per query (1-4, default 2) |
| `--no-knowledge` | Do not retrieve local scene knowledge for this run |
| `--answer TEXT` | Reply to `ask_user` and continue |
| `--status` | Print the checkpoint status; never calls a model |
| `--fresh` | Discard `agent_state.json` and start over. Destructive; confirm first |

- Optional specialist run (still one supervisor, one checkpoint):
  `uv run inkstone agent --book novel.txt --out comic_out/team --team
  --max-delegations 2 --max-worker-turns 3 --image-budget 4`.
  The supervisor delegates bounded tasks to the fixed roles; it still owns
  budgets, gates, `ask_user`, checkpoints and export. Handoffs are recorded in
  `agent_state.json` (`handoffs`) and `agent_trace.jsonl`
  (`kind: handoff` / `kind: worker_turn`); a worker cannot export, finish, ask
  the user, resolve aliases, or delegate again.
- Resume by re-running the same command; `--answer` resumes an `awaiting_user`
  run.
- Statuses: `running`, `awaiting_user`, `completed`, `paused`, `error`.
  A paused run records why in `stop_reason`: `turn_limit`, `image_budget`,
  `chat_budget`, `deadline`, `operator_stop`, or `error`. None of them mean the
  comic is finished.
- A run also appends `agent_trace.jsonl` (one record per turn and per stop) next
  to the checkpoint; `eval` reads it when present.
- Human gates block export instead of warning: an undecided cast-name pair, an
  unreviewed panel under `--require-review`, or a planned panel that was never
  drawn. `check_structure` records the evidence and the checkpoint's `gates`
  shows the current block and why.
- The director's closed tool surface is these fourteen production actions plus
  opt-in `delegate` (`core/agent/toolset.py`). Each is its own schema; providers
  that can report the selected function name let the model choose one,
  otherwise the loop falls back to the single `decide` tool. `delegate` is
  refused unless `--team` is on:

| Action | Cost | Rule |
|---|---|---|
| `read_chapter` | none | `chapter_index` is 0-based; read before using a chapter |
| `extract_cast` | chat call | Needs at least one read chapter |
| `build_bible` | chat call | Locks face/hair/outfit per character; high-confidence alias merges are applied, the rest queue for `resolve_alias` |
| `plan_pages` | chat call | Uses the bible rows and retrieved knowledge; plans about 4 panels and clips to that budget |
| `render_panel` | 1 image call | Needs image budget; refuses a panel already drawn |
| `review_panel` | chat vision call | Records `consistent`; a failed look records `false`, not a redraw |
| `redraw_panel` | 1 image call | After a review asks for it or the note explains why; up to `--max-redraws` |
| `resolve_alias` | none | Records `merge`/`keep` for a cast-name pair; export is refused while a pair is pending |
| `letter_pages` | none (local compose) | Composes captions/dialogue/SFX and reports which texts are a contiguous span of the source |
| `check_structure` | none | Records the run's structural self-check into `state.structure` |
| `retrieve_knowledge` | none (local search) | Retrieves scene notes; the next `plan_pages` sees them |
| `ask_user` | none | Sets `awaiting_user` and `pending_question`; resume with `--answer` |
| `export` | none (local bind) | pdf, cbz, or png; refused while a gate blocks, and never silently skips an undrawn planned panel |
| `finish` | none | Only after a gate-clean export; sets `completed` and a summary |
| `delegate` | chat call(s) | Opt-in `--team`; hands a bounded task to a fixed role. The worker is offered only that role's tools plus `report_done`, uses the same state, and cannot export, finish, ask the user, resolve aliases, or delegate again. Handoffs are in `agent_state.json` and `agent_trace.jsonl`. |

Do not invent action names outside this list, and do not claim lettering or a
gate was satisfied unless `letter_pages`/`check_structure` ran and said so.

## Inspecting a run

### Stored-structure check (`structure`)

```bash
uv run inkstone structure --out comic_out/book --format json          # machine-readable
uv run inkstone structure --out comic_out/book --strict               # exit 1 on a failed check
```

It checks the stored records only: source, beats, lettering, page order, blocks.
An **absent** record is reported as absent and does not count as a pass. This is
not a readability or quality gate; the roadmap still marks it a prototype.

### App-local eval (`eval`)

```bash
uv run inkstone eval --run comic_out/agent --format text
uv run inkstone eval --run comic_out/agent --format json   # or markdown
uv run inkstone eval --run comic_out/agent --write --strict
```

Metrics are comic-native and app-local: panel completion, review coverage,
redraw rate, lettering span fidelity, completion under budget, image/chat budget
headroom, structure status, export-gate clearance, CAS coverage, review packet,
knowledge provenance, handoff completeness (multi-agent), gate-refusal rate and
human-intervention count, plus project-side page/structure/human-redraw signals.
A metric with no evidence is `absent`; it is never a pass, and these numbers are
not a public benchmark. `--write` puts `eval.json` / `eval.md` in the run
directory; `--strict` exits 1 on any `fail`.

If the `eval` command is missing in your checkout, say so and use the
`inkstone_agent_status` or `structure` evidence you do have.

### Director checkpoint (`inkstone agent --status`)

```bash
uv run inkstone agent --out comic_out/agent --status
```

Prints the stored checkpoint without calling a model: status, what was spent,
chapters read, cast/bible rows, panels drawn and reviewed, lettered pages,
whether export is gate-blocked and why, the pending question, the stop reason and
the export path. The `inkstone_agent_status` MCP tool is the same read plus a
compact planned/rendered/reviewed panel count, for a host agent that should not
run a subprocess itself.

The checkpoint (`agent_state.json`) is the authority for a director run; the
terminal tail is not. Reading it never costs anything.

## Local knowledge (`knowledge search`)

```bash
uv run inkstone knowledge search "rain at night" --format json
uv run inkstone knowledge search "wuxia duel" --kind craft --genre wuxia --limit 3
```

Retrieval is keyword-based by default over Markdown scene notes (Latin words and
CJK bigrams, genre-filtered), restricted to approved, unexpired documents.
Optional embedding retrieval is explicit: configure
`INKSTONE_KNOWLEDGE_EMBEDDINGS=1`, `INKSTONE_EMBEDDINGS_BASE_URL` and
`INKSTONE_EMBEDDINGS_MODEL`, then use `knowledge search --embeddings` or the
director's `retrieve_knowledge`. Check the non-secret configuration with
`uv run inkstone knowledge backend`. Never describe the default path as RAG or
claim a vector index is active without that configuration.

## MCP surface (`inkstone mcp`)

```bash
uv run inkstone mcp        # newline-delimited JSON-RPC 2.0 on stdin/stdout
```

The server is an optional **surface over the commands above**, not a second
implementation. It publishes twelve tools:

| Tool | Argument(s) | Underlying surface |
|---|---|---|
| `inkstone_agent_status` | `run_dir` | reads `<run_dir>/agent_state.json` directly (no model call) |
| `inkstone_agent_gates` | `run_dir` | read-only gate/budget/team snapshot from the checkpoint |
| `inkstone_agent_roles` | none | the fixed specialist catalog and allowed tools |
| `inkstone_agent_structure` | `run_dir` | the director's `check_structure`; writes evidence, no model call |
| `inkstone_agent_plan` | `run_dir`, `confirm=true` | one confirmed `plan_pages` chat call through the director tool |
| `inkstone_agent_draw` | `run_dir`, `confirm=true`, optional `panel_id` | one confirmed panel image call through the director tool |
| `inkstone_agent_letter` | `run_dir`, `confirm=true` | composes planned lettering; writes pages, no model call |
| `inkstone_agent_export` | `run_dir`, `confirm=true`, optional `format` | binds pdf/cbz/png; gates still refuse, no model call |
| `inkstone_structure` | `project_dir`, optional `source` | `inkstone structure --out DIR --format json` |
| `inkstone_agent_answer` | `run_dir`, `answer` | `inkstone agent --out DIR --answer TEXT` (spends budget; needs credentials) |
| `inkstone_eval` | `run_dir` | `inkstone eval --run DIR --format json` |
| `inkstone_knowledge_search` | `query`, optional `kind`, `genre`, `limit` | `inkstone knowledge search "QUERY" --format json` |

Rules when you are the host agent calling it:

- stdout carries protocol lines only; if a tool fails you get `isError: true`
  with the command's stderr (or the tool's own error text) in the text content.
  Read it; don't retry blindly.
- Unknown tool names and malformed arguments come back as JSON-RPC errors
  (`-32602`), unknown methods as `-32601`, unparseable lines as `-32700`.
  A notification (no `id`, e.g. `notifications/initialized`) gets no reply.
- The CLI-backed tools start a child process with a 120-second timeout. A long
  `agent --answer` run can hit it; report the timeout instead of claiming the
  run finished, then inspect the checkpoint.
- `inkstone_agent_plan` / `inkstone_agent_draw` spend chat/image budget through
  the director tools. `inkstone_agent_export` and `inkstone_agent_letter` are
  local production operations: they require `confirm: true`, write files, and
  export still refuses on an unresolved alias, undrawn-panel or review gate.
  None of them clears a gate for you.
- The MCP server never draws, plans, or scores anything itself. If a tool
  surface is missing a capability, the answer is "run the CLI command", not
  "reimplement it here".

## Recommended MCP host episode

1. `inkstone_agent_status` / `inkstone_agent_gates` — inspect first; no model.
2. `inkstone_agent_plan` (`confirm=true`) — one planner chat call.
3. `inkstone_agent_draw` (`confirm=true`, optional `panel_id`) — one image call.
4. `inkstone_agent_letter` (`confirm=true`) — local compose.
5. `inkstone_agent_structure` — local evidence; inspect gates again.
6. `inkstone_agent_export` (`confirm=true`) — still refuses on a gate.
7. `inkstone_eval` — comic metrics; `absent` is not pass.

A host must not claim a run is complete when `inkstone_agent_gates` says export
is blocked.

## Honesty rules for this repo

1. **Report the artifact, not the intent.** A run is done when the files exist
   (`comic.pdf`, `pages/`, `agent_state.json` with `status: completed`), not when
   a command printed a progress line. Check exit codes and stderr.
2. **Paused is not finished.** A sample-gate pause, a `--budget` pause, a
   `--max-turns` `paused`, and `awaiting_user` all mean work remains. Say what
   remains.
3. **Absent is not pass.** Structure checks and eval metrics that could not read
   evidence are `absent`; never report them as green.
4. **Quote status accurately.** Per `docs/ROADMAP.md`: the core pipeline,
   providers, Web UI, consistency layers, the director loop, CAS/review parity,
   eval gate and knowledge lifecycle are released/committed and CI-covered.
   Still open: Web start/streaming and combined multi-chapter binding; the
   `/agent` status/answer skeleton and `--chapter` checkpoints are on `main` but
   unreleased. Keep the prototype labels on the density estimate,
   PageScript/coverage, and chapter-complete adaptation. `v0.2.0` is tagged, but
   do not describe later unreleased commits as part of it.
5. **No invented numbers, paths, or flags.** Cite the exact command and the
   artifact path you read. If you did not run it, don't report it.
6. **Human review stays in the loop.** Literary quality, page rhythm and art
   quality are not automatable checks; the sample gate and review tools exist
   because a human has to decide.
7. **Cost discipline.** Image calls are the scarce resource. Prefer `plan`,
   `structure`, `eval`, `agent_status` and `--budget` before spending. Never run
   `--fresh`, `--yes`, or `--answer` on a user's project without explicit
   permission.

## Recommended operating loop

1. **Understand the input.** Locate the novel file, confirm it is plain text, and
   note chapter headings (they drive chapter splitting).
2. **Estimate.** `uv run inkstone plan --book novel.txt --density B` prints the
   panel/page band, cost label and duration; say it is uncalibrated if you quote it.
3. **Produce a small first run.** `uv run inkstone generate --book ... --out ...
   --budget N` (or `agent` with a small `--image-budget`) so a human can review a
   sample before the full book is paid for.
4. **Inspect.** `structure --format json`, `eval --format json`, and for a
   director run `agent --status`. Read the JSON, not just the summary line.
5. **Resume or repair.** Re-run the same command to resume; `--fresh` only with
   permission; `gate`, `identity`, `rebuild --stage render --key ...` for targeted
   fixes; `verify`, `migrate`, `prune --older-than 7d`, `gc` for project upkeep.
6. **Deliver and report.** Point at `comic.pdf` / `.cbz` / webtoon PNG, or
   `inkstone read --out DIR` for `reader.html`. State what is prototype and what
   was skipped.
