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
    WEB["Web Agent skeleton<br/>/agent"] -.-> LOOP
    LOOP -->|"tool(name, args)<br/>decide fallback"| MODEL["chat model"]
    LOOP --> BUDGET["budgets + deadline<br/>core/agent/budget.py"]
    LOOP --> GATES["human gates<br/>core/agent/gates.py"]
    LOOP --> STATE["agent_state.json<br/>(atomic, per turn)"]
    LOOP --> TRACE["agent_trace.jsonl<br/>(append-only)"]
    LOOP --> TEAM["optional specialist workers<br/>core/agent/team.py"]
    LOOP --> TOOLS["tool dispatcher<br/>core/agent/tools.py"]
    TEAM --> TOOLS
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

Each production action is its own tool schema, and the model calls one per turn:

| Tool | Cost | Runs |
|---|---|---|
| `read_chapter` | — | `core.comic.segmentation.source_units`; returns a bounded excerpt |
| `extract_cast` | 1 chat | `screenwriter.extract_story_elements` |
| `build_bible` | 1–2 chat | `screenwriter.reconcile_visual_bible`; locks face / hair / outfit |
| `plan_pages` | 1 chat | `screenwriter.plan_comic_pages` (lettering on, panel budget 4) |
| `render_panel` | 1 image | image provider, art-only panel prompt |
| `review_panel` | 1 chat (vision) | panel image + panel action/setting + only the cast appearance facts the text states |
| `redraw_panel` | 1 image | same draw path; capped by `--max-redraws`, and the redrawn image is unreviewed again |
| `resolve_alias` | — | merge or keep one ambiguous name pair |
| `letter_pages` | — | deferred lettering through `compose_page_panels` |
| `check_structure` | — | the run's own structural evidence |
| `retrieve_knowledge` | — | approved scene knowledge for the next plan |
| `ask_user` | — | pauses and stores one question |
| `export` | — | binds pages as PDF / CBZ / PNG |
| `finish` | — | requires a successful export and clear gates |
| `delegate` | worker chat calls | opt-in only (`--team`); hands a bounded task to a fixed role, which uses the same tools and state |

`core/agent/toolset.py` builds one schema per action with only the arguments
that action uses, and normalizes the selected name plus arguments into the same
`Decision` and `execute` path. The registry is checked against the dispatcher's
closed `ActionName` list at import, so neither list can grow alone. There is no
dynamic tool creation and no generic agent runtime. The optional specialist
workers are fixed comic roles, not a plugin system.

**Provider capability.** Agnes and OpenAI-compatible providers return the name
of the function the model selected (`chat_tool_call`), so the director can
choose among the production tools. A backend that can only return the argument
dict, or can only force one function, falls back to the old single `decide`
tool; the `action` field and its arguments are decoded through the same
normalizer. The loop does not claim the model chose among tools when the
provider cannot report the name.

**Invalid calls are observations.** An unknown tool, a tool outside a worker's
role, or arguments that fail schema validation never reaches `execute`: the
loop records an observation naming the problem, appends a `refused: true` trace
row, persists the checkpoint, and lets the next turn choose a legal tool. A
provider transport failure, chat-budget stop, operator stop file, or deadline
still stops the run as before.

**Missing tool calls pause, they do not poison the run.** A provider may return
content with an empty `tool_calls` list. If that content contains exactly one
complete call to a known production tool (an XML function block or a JSON call
object), the loop accepts it. A parameter fragment with no function name, or
plain prose, is not guessed: the director decision is retried once inside the
existing chat budget. If the retry is still unusable, the checkpoint pauses with
`stop_reason: tool_call_missing`; a plain rerun of the same `--out` continues
without `--fresh`. This is a provider-format condition, not a successful finish
and not a book-specific panel rule.

## Optional multi-agent mode

```bash
uv run inkstone agent --book novel.txt --out comic_out/team \
  --team --max-delegations 2 --max-worker-turns 3 \
  --image-budget 4 --chat-budget 30 --require-review
```

One **supervisor** still owns budgets, the stop file, the deadline, human gates,
the checkpoint, the review packet and final export. `delegate` gives one
bounded task to one fixed worker:

| Role | Allowed tools |
|---|---|
| `screenwriter` | `read_chapter`, `extract_cast`, `build_bible`, `plan_pages`, `retrieve_knowledge` |
| `painter` | `render_panel`, `review_panel`, `redraw_panel` |
| `letterer` | `letter_pages` |
| `reviewer` | `review_panel`, `check_structure`, `retrieve_knowledge` |

A worker is offered only its role's tool schemas, plus the `report_done`
control tool that ends the bounded delegation (it is not a production action
and has no side effect on the comic). The allowlist is still enforced in code
after the response: a disallowed tool returned anyway becomes an observation
and does not execute. A provider name prefixed as `function=read_chapter` is
normalized to `read_chapter`; an unknown prefixed name remains unknown.

Workers share the same `AgentState` and tool implementations. They cannot ask
the user, resolve an alias, export, finish, or delegate again. Every handoff is
written to `agent_state.json` (`handoffs`) and `agent_trace.jsonl`
(`kind: handoff`, plus `kind: worker_turn` per worker decision, with role,
handoff id, action, arguments, observation, refusal flag and counters). The
review manifest's `agent.team` block records the same handoffs. Worker chat calls
count against the shared chat budget and image calls against the shared image
budget; a worker's own turn limit does not stop the supervisor, while the
operator stop file, deadline and chat budget do.

Default is off: a plain `inkstone agent` is the single-director path, so existing
demos, checkpoints and CI remain valid.

## Budgets and recovery

| Flag | Counts | On exhaustion |
|---|---|---|
| `--image-budget N` | panel image calls | the draw is refused as an observation; the director may still letter / check / export what exists |
| `--chat-budget N` | every chat call (director tool or `decide`, extract, bible, plan, review) | pause before the next call, `stop_reason: chat_budget` |
| `--max-turns N` | director decisions | pause between turns, `stop_reason: turn_limit` |
| `--deadline-minutes N` | wall clock from the checkpoint start | pause before the next turn, `stop_reason: deadline` |
| `--stop-file PATH` | existence of a file | pause at the next turn boundary, `stop_reason: operator_stop` |
| `--max-delegations N` | supervisor delegations (team mode) | further `delegate` calls are refused; direct tools still work |
| `--max-worker-turns N` | worker decisions per delegation | the handoff is recorded `stopped`; the supervisor continues |

`--chat-budget 0` means unlimited; the image budget is always a hard cap. The
stop file path is stored in the checkpoint, so a resume keeps watching it.

A stop is written to `agent_state.json`, `agent_trace.jsonl`, and `runs.jsonl`
(`source: "agent"`). Resuming means re-running the same `--out`. `--answer` is
only legal when the run is `awaiting_user`; it is recorded as an answer line in
the trace before the next turn.

A provider that exhausts its transport retries on HTTP 429 pauses the run as
`status: paused`, `stop_reason: rate_limit` instead of setting `status: error`.
A reply with no usable tool call pauses the same way with
`stop_reason: tool_call_missing` after one retry inside the chat budget. Drawn
panels, plans and observations stay in the checkpoint, and a plain rerun of the
same `--out` continues without `--fresh` (there is no extra transport retry loop
inside the turn). Other exceptions — programming errors and non-retryable
provider failures — still stop as `error`.

`ask_user` is audited against the checkpoint before it pauses. The audit reads
the remaining image/chat/turn budgets, planned/drawn/undrawn panels, unreviewed
panels and redraw flags. A question that calls an already-drawn panel undrawn,
or says a redraw is impossible while image calls remain, returns an observation
with the real counts and the next step (redraw, review, letter/check/export)
instead of entering `awaiting_user`. Genuine alias, name, style and gate
questions still pause.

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

A panel marked `redraw_requested` blocks lettering, export and finish while it
has a redraw left and an image call remains; the second redraw is allowed once
the other planned panels are reviewed. `redraw_panel` itself reviews those
postponing panels first and then draws, so a turn limit cannot strand the
postponed redraw; the deterministic stop summary names any redraw that truly
remains pending. If images or the per-panel redraw limit
are exhausted, finish may complete only with an explicit pending-redraw note.

`export` runs `letter_pages` first when any planned panel has caption,
dialogue or sfx text and the pages are not yet lettered (lettering needs no chat
call). If lettering cannot run, export is refused with an observation that says
to run `letter_pages`; a plan with no lettering text still exports art-only.
`finish` refuses an unlettered plan and rewrites a summary that claims a budget
or rate-limit stop while chats, turns and images remain and no current 429 stop
is active.

Review is judged against the panel action and setting, the panel's own time,
and each person's own stage plus only the appearance facts the source states for
that person at that time. The review input carries each person's stage, the
timeline, the locked gender, and a stated age only when the source gives one for
that panel. A present-day age or face is not imposed on a flashback, a child/teen
stage does not receive a later-life face, and a real stage or age contradiction
forces a redraw even when the note names the character correctly. Review also
redraws a named character reported missing/replaced, an unplanned person beside
the named cast, or western/Latin cursive on a Chinese letter; negated notes such
as “No extra person”, “not Latin cursive” and “no missing” are ignored. The
structured fields are general (`gender_consistent`, `age_consistent`,
`stage_consistent`, `appearance_consistent`, `missing_named`, `extra_person`,
`latin_handwriting`); they do not require a specific number, hair colour,
garment, family role, or silver hair unless the source states it for that person
at that time. An unstated hair colour is not a contradiction, and hair-only or
explicitly consistent review sentences cannot keep a redraw alive. A redraw
leaves the new image unreviewed until `review_panel` runs on it; a further
redraw of the same panel is refused while other planned panels are still
undrawn or unreviewed, so the image budget cannot disappear into one panel.

Panel prompts use the per-stage face/hair/outfit facts from the reconciled
bible. The panel action is the authority for clothing it states. When the bible
gives an era and its own `era_forbidden_wardrobe` list, the prompt carries that
era and forbids items the scene does not state; the list is never replaced with
a fixed modern-wardrobe blacklist.

A high-confidence reconcile merge whose canonical name is absent from the cast
does not delete the alias. ``F. 著名的小说家 -> F.`` renames the surviving
character and bible row to ``F.`` and keeps the alias, so plans that say
``r·``, ``著名小说家r`` or ``F. 著名的小说家`` still resolve to the novelist.
The same path backs ``resolve_alias`` and automatic ``build_bible`` merges; a
different person such as the stepfather is never folded in to make this work.

A low-confidence merge is a question, not an alias: it is not copied onto the
canonical row. `resolve_alias`/keep and the alias pruning remove a kept name
from the other row, so `old john` does not remain an alias of the novelist.
`bible_row` resolves only actual names/aliases (plus a descriptive “novelist”
spelling); a short name is not automatically the literary protagonist, so
`母亲`, `儿子`, `她`, `他`, `约翰` and `仆人` cannot attach the novelist's
identity.

`build_bible` also uses a numeric age stated for the character in the present
scene as the panel lock (for example 41 in the present birthday frame), rather
than an extracted "early 20s" card or a younger remembered age. The lookup
resolves plan aliases first, so a present-day panel that names ``r·`` carries
``about 41``. A panel whose ``timeline`` is ``past``/``liminal``, or whose stage
is child/teen, does not receive the adult age; "young" in a present-day action
is removed in favour of the lock while an elderly servant elsewhere in the
action is preserved. A whole `mid-to-late twenties` range, `youthful hair`, `playful
youth`, `playful boyish charm`, `boyish` and `shiny hair` are removed from a
present-day identity, and the style-guide sentence is stripped from its face
lock. An age-locked literary row with no hair lock restores dark hair with first
silver strands at temples. Chinese `光泽年轻的头发`/`年轻的头发` and
`glossy (youthful) hair` are removed from the present identity; a younger
flashback keeps its younger description and does not get the present-day hair
lock, and the girl never gets it. English role mentions of the novelist/writer
(`novelist's`, `for the novelist`, `when the novelist thanks her`) are stripped
before age/literary lookup, so other characters do not inherit 41. Possessive
names choose gender from the head noun: the son is male, the mother female. Review refuses to certify an age lock that was missing from
the draw prompt, forces a redraw when the prompt still carries youthful words,
and does not treat an “adult face” note as proof of about 41. Possessive role text is not treated as the character's own identity:
“作家的女邻居” and “作家的仆人” do not inherit the novelist's gender or age.

A stage is decided for each character, not from one panel cue: in a panel with
the 13-year-old girl, the adult writer stays adult and the grey-haired butler
stays elder, while 女写信人 is child; `@child`/`@teen` applies only to that
name. Curly and straight apostrophes are normalized, so “Child’s deathbed
scene” / “Child's deathbed scene” leaves the adult mother at the adult stage. Reconciled per-stage outfits
and hair are copied into the bible row, so the adult panel uses the reconciled
dress rather than the derived cardigan, and a child panel uses the reconciled
child outfit. A redraw note cannot remove a person the planned scene shows
(the child in the deathbed) or replace action/reconciled clothing with the
derived outfit lock.

Narrative functions follow the role: the letter author is `letter_writer`, the
recipient is `letter_reader` when stated (`信件接收者`/`收信人`), and
`narrator`/`叙述者` does not turn every character into the writer. A parent role
such as “陌生女人的母亲” stays `parent`.

## Artifacts: one storage path with `generate`

```text
comic_out/agent/
├── agent_state.json      checkpoint (schema 6): budgets, cast, bible rows,
│                         pages, panels + review verdicts, lettering stats,
│                         gates, knowledge refs/rounds + digests, handoffs,
│                         structure evidence, recent_turns
├── agent_trace.jsonl     one line per supervisor turn, plus worker_turn and
│                         handoff records (role, task, artifacts), stop/answer lines;
│                         refused calls carry `refused: true`
├── runs.jsonl            cross-surface audit: image intent/result/failure,
│                         gate refusals, export, stops (`source: "agent"`)
├── review/
│   ├── manifest.json     schema, source digest, model snapshot, budgets,
│   │                     gates, CAS keys, knowledge provenance digest,
│   │                     team handoffs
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

Generated images request `response_format: b64_json`; when the response carries
inline bytes the provider saves them directly and never fetches the returned
URL. A URL-only response still goes through the SSRF-checked downloader, which
keeps refusing non-public addresses (including fake-IP DNS answers).

Split/diagonal/splash style language is removed from a one-panel prompt and
split action wording becomes “single scene”; the suffix asks for one continuous
scene. An `inset` panel is still one planned image: its prompt removes
inset/layout wording (including “a small framed inset inside the letter page”
and “Outside the inset, in the margin:”, without leaving “Outside the ,”) and
asks for one continuous scene with no panel borders, gutters or sub-panels. The page
compositor, not the image model, owns page layout. If the action or setting
stages a known person such as a servant or the child in the deathbed, that
person's identity is added to the cast boundary rather than claiming the listed
names are the only people. Captions and dialogue bubbles follow their text
width (not a fixed fraction of the panel) and are clamped inside the owning
panel's band.

Lettering is normalized before drawing. Surrounding quotation marks and a final
stop are repaired when the source has a comma or no stop; a paraphrase whose
opening uniquely identifies a source sentence is replaced by that sentence, and
otherwise dropped. The strict source-span check is unchanged, the stored plan
text is mutated to match the drawn text, and the page-plan artifact is
rewritten. Plan-time captions are normalized as well: a caption that is not a
source span is replaced or dropped rather than stored as a paraphrase. A
caption that starts mid-phrase is expanded to the containing source clause (for example “光温暖、柔和、深情，” → “那眼光温暖、柔和、深情，”),
while a shortened complete opening such as “这天清晨返回维也纳” may stay.
`letter_pages` is run by `export` when needed, so a completed export cannot
silently bind art-only pages. Lettering notes lose layout words such as
diagonal/split/collage without changing the caption text. A Chinese letter
close-up asks for
decorative, non-readable strokes with no English words or salutation, while
still asking for no speech balloons or captions; a note that calls someone “the
letter writer” is not a letter in the picture and does not trigger that
instruction. The compositor adds the real lettering later.

### Bounded recent-turn history

The checkpoint carries `recent_turns` (the last 8 turns): turn number, tool
name, the accepted or rejected arguments, the bounded observation, `refused`,
and the actor (`director` or a worker role). The prompt view includes it beside
`recent_observations`, so the director and workers can see what was just tried
without replaying prompt bodies. Argument strings and observations are
truncated; prompt bodies and unread source text are not stored. This is an
additive field: schema 6 is not renumbered, and an older checkpoint loads with
an empty list.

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

### Agentic retrieval and optional embeddings

Keyword retrieval is the default and the only path in a default install. The
bounded controller in `core/knowledge/agentic.py` runs retrieve → judge
sufficiency → reformulate/retrieve-again, with a hard `--knowledge-rounds` cap
(state default 2). Every round records query, backend, doc ids, scores,
decision and reason in `agent_state.json`, `agent_trace.jsonl` and
`review/manifest.json`; the loop stops on sufficiency, max rounds or empty query.
It never treats a failed embedding request as vector evidence.

```bash
# Optional HTTP embeddings
export INKSTONE_KNOWLEDGE_EMBEDDINGS=1
export INKSTONE_EMBEDDINGS_BASE_URL=https://host/v1
export INKSTONE_EMBEDDINGS_MODEL=text-embedding-...
export INKSTONE_EMBEDDINGS_API_KEY=...          # optional for a local server

# Or deterministic local/offline embeddings (no network, no model, no training)
export INKSTONE_KNOWLEDGE_EMBEDDINGS=local

uv run inkstone knowledge backend               # non-secret status
uv run inkstone knowledge search "lonely rain" --embeddings
```

`core/knowledge/embeddings.py` calls the HTTP endpoint or the local hashing
backend. It is a lexical baseline locally, not a trained semantic model.
Document vectors are cached in `index.json` under a text digest, and only
approved, unexpired documents are ranked. A failed HTTP call is reported and
falls back to keyword for that round; configuration errors are surfaced, not
silently ignored.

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
| `handoff_completeness` | every handoff records role, task, status and actions | malformed checkpoint; team mode on with no handoff is `absent` |
| `gate_refusal_rate` | ≤0.5 gate refusals per gate+export event | gates repeatedly refuse; no event is `absent` |
| `human_intervention_count` | zero answers/rebuilds/human redraws/alias resolutions/review confirmations | any recorded human intervention warns |
| `export_clearance` | ≥0.5 exports per export+gate event | gates repeatedly refuse; no event is `absent` |
| `intervention_density` | ≤0.5 human events per planned page | no page denominator is `absent` |

Rules:

- a metric with nothing to read is `absent`, never a pass;
- `--strict` fails on any `fail`, not on `absent`;
- the committed clean fixture must have **no absent metric** in CI;
- `tests/fixtures/agent_gate_blocked` is a synthetic completed state that
  exported under an unresolved alias gate; CI asserts `--strict` exits 1 there.

## MCP host operations

`uv run inkstone mcp` exposes the same checkpoint and tools over local stdio.
`inkstone_agent_status`, `_gates`, `_roles`, `_structure` (local evidence),
`inkstone_structure`, `inkstone_eval` and `inkstone_knowledge_search` make no
model call. `inkstone_agent_answer` resumes a waiting director and can spend
budget. `inkstone_agent_plan` and `_draw` make one confirmed director chat/image
call under the same budgets. `inkstone_agent_letter` and `_export` are local
production operations: they require `confirm: true`, write files, reuse
`core/agent/operator.py`, and export still refuses on an unresolved alias,
undrawn-panel or review gate. The server never clears a gate; its plan/draw
tools are one confirmed call each through the director tools, not a free-form
planner or a second pipeline.

A host can inspect first:

```text
inkstone_agent_status   -> status, turns, caps, pending question
inkstone_agent_gates    -> gate/budget/team snapshot
inkstone_agent_roles    -> fixed role catalog
inkstone_eval           -> comic metrics; absent is not pass
```

and only then ask for a confirmed local export. The Agent Skill
(`skills/inkstone-comic/SKILL.md`) teaches this order.

## Known limits

- **Web Agent skeleton only.** `/agent` lists runs, shows status/gates/trace and
  answers a waiting director; starting a run, streaming turns and confirmed
  export/letter buttons are next-tag work. The CLI/MCP remain the full surface.
- **Multi-agent mode is opt-in and fixed-role.** It is one supervisor with a
  bounded worker catalog, not a general agent runtime. Workers share the
  supervisor's model/provider and budget; per-role model routing is not
  implemented.
- **Tool-name selection depends on the provider.** Agnes and the
  OpenAI-compatible provider report the selected function. A backend that only
  returns tool arguments keeps the legacy single `decide` function; the action
  and arguments still go through the same dispatcher, but that backend cannot
  be said to choose among separate tools.
- **Embedding retrieval is optional and operator-configured.** No default
  endpoint, model or key ships; local `local-hash` embeddings are a lexical
  baseline, not a trained semantic model. Keyword remains the default.
- **Chapter-scoped checkpoints only.** `--chapter N` isolates one chapter's
  state/export; combined PDF/CBZ binding and shared cross-chapter budgets are
  not implemented. See [multi-chapter.md](multi-chapter.md).
- **Panel budget is 4 per plan**, an experience value like the batch path.
- **Long books**: `plan_pages` plans everything read in one chapter in one chat
  call and replaces the previous plan; use `--chapter` for isolation.
- **Model view is bounded** (30 pages, 40 bible rows, 8 recent turns); beyond
  that the director sees counts, not every row or every past turn.
- **Release train:** `v0.2.0` is tagged; later `main` commits (agentic RAG,
  interventions, MCP plan/draw, chapter scaffolding, Web skeleton) are
  unreleased until the next tag.
