# Reproduce the Agent story in 15 minutes

Two paths. The **offline** path needs no API key and no network; it reads the
committed recorded run. The **live** path spends at most 4 panel image calls and
20 chat calls with a free Agnes key, no GPU.

## Offline (no key, ~2 minutes)

```bash
uv sync --extra dev
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
./examples/agent_demo.sh inspect
```

Expected tail of the eval table:

```text
export_gate_clear           true  pass    target True      exported tests/fixtures/agent_run/comic.pdf with no unresolved gate
artifact_cas_coverage      1.000  pass    target 1.0       1/1 rendered panel(s) have a CAS manifest
review_packet               true  pass    target True      review/manifest.json is present
knowledge_provenance        true  pass    target True      3 document(s) provenance recorded

14 pass, 0 warn, 0 fail, 0 absent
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
  `max_turns=20` — completed under budget.
- `agent_trace.jsonl` has one turn line per turn, each with `arguments`,
  `image_calls`, `chat_calls`, and the status at that point.
- `review/manifest.json` has `surface: "agent"`, the budgets, the gates, and
  `agent.knowledge.digest` — the provenance of the retrieved corpus.
- `index/` has one manifest per drawn panel and the export; `cas/` has the bytes.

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
├── agent_state.json
├── agent_trace.jsonl
├── runs.jsonl
├── review/manifest.json, prompts/, plans/, structure_report.json, decisions.jsonl
├── cas/ + index/
├── agent_panels/, agent_pages/, agent_export/
└── comic.pdf
```

Then inspect, resume, and evaluate:

```bash
uv run inkstone agent --out comic_out/agent-demo --status
uv run inkstone agent --out comic_out/agent-demo --image-budget 4 --chat-budget 20 --max-turns 16
uv run inkstone eval --run comic_out/agent-demo --strict
```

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
