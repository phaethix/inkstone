# Demo the Agent in 15 minutes

Two paths. The **offline** path needs no API key and no network; it reads the
committed fixture, which was recorded with a **scripted chat provider** and a
**fake image provider** (the actual loop and pipeline code, not a live model). The
**live** path below is the one that actually calls the model: at most 4 panel
image calls and 20 chat calls with a free Agnes key, no GPU.

## Offline (no key, ~2 minutes)

```bash
uv sync --extra dev
./examples/agent_demo.sh inspect   # eval + CAS verify + status + review evidence
./examples/agent_demo.sh gates     # clean fixture passes, gate fixture fails
```

> **Fixture honesty.** The fixture is a **scripted offline recording**, not a
> live model run and not evidence of multimodal generation. A scripted chat
> provider supplied the eleven decisions and a fake image provider wrote a
> solid-color PNG; the actual loop, budget accounting, gates, CAS/review writer and
> eval code ran. The fixture proves the **plumbing and evidence format**. Only
> the live path spends model calls and produces model-drawn panels.

Expected tail of the eval table:

```text
export_gate_clear           true  pass    target True      exported tests/fixtures/agent_run/comic.pdf with no unresolved gate
artifact_cas_coverage      1.000  pass    target 1.0       1/1 rendered panel(s) have a CAS manifest
review_packet               true  pass    target True      review/manifest.json is present
knowledge_provenance        true  pass    target True      3 document(s) provenance recorded
handoff_completeness       1.000  pass    target 1.0       single-director run (team mode off)
gate_refusal_rate          0.000  pass    target <=0.5     0 gate refusal(s) and 1 export(s) recorded
human_intervention_count       0  pass    target 0         none
export_clearance           1.000  pass    target >=0.5     1 export(s), 0 gate refusal(s) in runs.jsonl
intervention_density       0.000  pass    target <=0.5     0 human event(s) over 1 page(s)

19 pass, 0 warn, 0 fail, 0 absent
```

Read the evidence directly:

```bash
# The checkpoint the loop resumes from
python -m json.tool tests/fixtures/agent_run/agent_state.json | head -40

# Every turn: action, arguments, observation, budget counters
head -3 tests/fixtures/agent_run/agent_trace.jsonl

# The review packet: budgets, gates, model snapshot, CAS keys, knowledge digest
python -m json.tool tests/fixtures/agent_run/review/manifest.json

# The exact prompt behind the panel, and its CAS manifest
cat tests/fixtures/agent_run/review/prompts/panel.p1.json
ls tests/fixtures/agent_run/index/
```

What to look for:

- `agent_state.json` has `image_calls=1` of `image_budget=8` and `turns=11` of
  `max_turns=20` — the scripted fixture finished under budget. `image_calls=1`
  is the **fake** image provider, not a provider call.
- `agent_trace.jsonl` has one turn line per scripted decision, each with
  `arguments`, `image_calls`, `chat_calls`, and the status at that point.
- `review/manifest.json` has `surface: "agent"`, the budgets, the gates, and
  `agent.knowledge.digest` — the provenance of the retrieved corpus.
- `index/` has one manifest per drawn panel and the export; `cas/` has the bytes.

## Recruiter demo (60 seconds)

Run the two offline commands above. While they execute, say:

> This is the actual loop and evidence format, driven by a **scripted chat
> provider and a stub image provider — not a live model**. Eleven scripted
> decisions exercised the fixed comic tool set; the checkpoint says **1 of 8
> image calls** (a fake call) and **11 of 20 turns**, so the fixture finishes
> under budget. Every artifact is in the content-addressed store and `verify`
> just checked the bytes against the manifests. The eval is strict: panel
> completion, review coverage, lettering fidelity, structure, CAS coverage,
> review packet, and provenance all pass — and the second run shows the gate
> regression failing on a fixture that exported with an unresolved alias. That
> is the release contract: missing evidence is `absent`, never a pass. The live
> path below is what actually calls the model.

Then open `tests/fixtures/agent_run/review/manifest.json` and point at the
`agent` block: budgets, gates, CAS keys, knowledge digest. Open
`agent_trace.jsonl` for one turn line with `arguments` and counters.

| Command | Evidence it prints |
|---|---|
| `./examples/agent_demo.sh inspect` | 19-metric strict eval, `verify` OK, resume checkpoint, budgets/gates/CAS/key from the manifest, first scripted trace turn |
| `./examples/agent_demo.sh gates` | clean fixture exit 0; gate-blocked fixture exit 1 with `export_gate_clear` failing |
| `uv run inkstone verify --out tests/fixtures/agent_run` | `ok` — every `index/` manifest agrees with its `cas/` bytes |

## Live (free Agnes key, ~10–15 minutes)

```bash
uv sync --extra dev
cp .env.example .env          # set AGNES_API_KEY
./examples/agent_demo.sh run
```

The script runs:

```bash
uv run inkstone plan --book examples/scene1.txt
uv run inkstone agent --book examples/scene1.txt --out comic_out/agent-demo \
  --image-budget 4 --chat-budget 20 --max-turns 16 --require-review
```

Expected artifacts:

```text
comic_out/agent-demo/
├── agent_state.json      checkpoint: budgets, gates, panel verdicts, knowledge digests
├── agent_trace.jsonl     one turn line per decision, with arguments + counters
├── runs.jsonl            image intent/result/failure, gate refusals, export
├── review/
│   ├── manifest.json     budgets, gates, model snapshot, CAS keys, provenance digest
│   ├── prompts/          exact panel prompts + digests
│   ├── plans/            page plan + bible payloads
│   ├── structure_report.json
│   └── decisions.jsonl
├── cas/ + index/         content-addressed bytes and one manifest per artifact
├── agent_panels/, agent_pages/, agent_export/
└── comic.pdf
```

Then inspect, resume, and evaluate:

```bash
uv run inkstone agent --out comic_out/agent-demo --status
uv run inkstone agent --out comic_out/agent-demo --image-budget 4 --chat-budget 20 --max-turns 16
uv run inkstone eval --run comic_out/agent-demo --strict
```

### Optional: specialist workers

The default run is single-director. To exercise the opt-in team mode on the
same checkpoint model:

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/team \
  --team --max-delegations 2 --max-worker-turns 3 \
  --image-budget 4 --chat-budget 30 --require-review
```

Inspect `agent_state.json` (`handoffs`), `agent_trace.jsonl`
(`kind: handoff`, `kind: worker_turn`) and `review/manifest.json`
(`agent.team`). The supervisor still owns gates and export; a worker cannot
export, finish, ask the user or resolve an alias.

### Optional: embedding retrieval

Keyword retrieval is the default. To use the optional vector path, configure an
OpenAI-compatible embeddings endpoint first:

```bash
export INKSTONE_KNOWLEDGE_EMBEDDINGS=1
export INKSTONE_EMBEDDINGS_BASE_URL=https://your-endpoint/v1
export INKSTONE_EMBEDDINGS_MODEL=your-embedding-model
# optional for a local server: INKSTONE_EMBEDDINGS_API_KEY
uv run inkstone knowledge backend
uv run inkstone knowledge search "lonely rain" --embeddings
```

Or use the deterministic local/offline backend (no network, no model, no
training): `INKSTONE_KNOWLEDGE_EMBEDDINGS=local`.

The director uses the same backend in `retrieve_knowledge` and records every
agentic round (query, backend, decision, stop reason) and provenance digest. A
failed HTTP request is reported and falls back to keyword; the default install
stays keyword-only. See
[multi-chapter.md](multi-chapter.md) and [web-agent.md](web-agent.md) for the
chapter-scoped and browser skeletons.

### What can pause the run — and how to resume

| Pause | How it shows up | Recovery |
|---|---|---|
| Image budget spent | `stop_reason: image_budget` | export what exists, or raise `--image-budget` on resume |
| Chat budget spent | `stop_reason: chat_budget` | raise `--chat-budget` on resume |
| Turn limit | `stop_reason: turn_limit` | raise `--max-turns` on resume |
| Deadline | `stop_reason: deadline` | raise `--deadline-minutes` (or remove it) on resume |
| Operator stop | `stop_reason: operator_stop` | delete the stop file, re-run the same `--out` |
| Human question | `status: awaiting_user` | `--answer "..."` |
| Alias gate | export refused, `gates.export_blocked=true` | `--answer "keep X and Y separate"`, then the director resolves it |
| Missing panel | export refused | let the director draw it; do not skip it |
| Review gate | export refused | review the panels, or clear the gate with `--no-require-review` |

A stop never discards work: `agent_state.json` is atomic and written before the
next turn, the trace is fsynced per turn, and `runs.jsonl` records the stop.

### How to read the eval table

- `pass` — the evidence is present and meets the rule.
- `warn` — present but outside the target (for example, one redraw too many).
- `fail` — present and wrong. `--strict` exits 1.
- `absent` — nothing to read. **Not a pass.** On the committed fixture, every
  required metric must be present; a new `absent` is a missing-artifact bug.

For a live run with `--image-budget 4`, `panel_completion` may be below 1.0 if
the plan has more than four panels. That is an honest `warn`/`fail`, not a bug:
raise the budget or plan fewer pages. The demo is deliberately small so the
whole path finishes in one sitting.

## Talking about it in an interview

> Inkstone is a comic-production agent. A model picks one of fourteen fixed
> production tools per turn; the loop owns image/chat/turn/deadline budgets, the
> stop file, alias/completeness/review gates, and an atomic checkpoint. Every
> panel and export goes through the same content-addressed store and review
> packet as the batch pipeline, so resume is auditable. `inkstone eval --strict`
> is the release gate: panel completion, review coverage, redraw rate, lettering
> span fidelity, completion under budget, structure, and a regression that fails
> if a run exports under an unresolved human gate.

Repo evidence to open: `core/agent/loop.py`, `core/agent/budget.py`,
`core/agent/gates.py`, `core/agent/artifacts.py`, `core/eval/metrics.py`,
`tests/fixtures/agent_run/`, `tests/fixtures/agent_gate_blocked/`,
`.github/workflows/eval.yml`.
