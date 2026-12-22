# Offline eval and CI gates

`inkstone eval` reads a run's own files. It calls no model and no public
benchmark. A metric with nothing to read is `absent` — never a pass, never a
fabricated zero.

```bash
uv run inkstone eval --run comic_out/agent
uv run inkstone eval --run comic_out/agent --format json --write
uv run inkstone eval --run comic_out/agent --strict
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
```

`--strict` exits 1 on any `fail`. `absent` does not fail `--strict`.

The committed fixture `tests/fixtures/agent_run` is a **scripted offline
recording** (scripted chat + fake image provider). CI requires every metric
on that fixture to be present:

```text
19 pass, 0 warn, 0 fail, 0 absent
```

`tests/fixtures/agent_gate_blocked` exported under an unresolved alias gate.
CI asserts that `inkstone eval --run tests/fixtures/agent_gate_blocked --strict`
exits 1, with `export_gate_clear` failing.

## Agent metrics (19)

These are the metrics `inkstone eval` reports for a director run
(`agent_state.json`):

| Metric | Rule |
|---|---|
| `panel_completion` | all planned panels drawn = pass; ≥80% warns |
| `review_coverage` | every drawn panel has a review verdict = pass; anything lower warns |
| `redraw_rate` | model-requested redraws per drawn panel; ≤0.25 passes |
| `lettering_span_fidelity` | every lettering box is a contiguous source span; below 1.0 fails |
| `completion_under_budget` | completed within image and turn budgets |
| `structure_ok` | the run's own `check_structure` evidence |
| `budget_headroom` | images left; zero warns, negative fails |
| `turns_used` | turns used ≤ `max_turns` |
| `chat_headroom` | chat calls left; zero warns, negative fails. `chat_budget=0` (unlimited) is `absent` |
| `trace_completeness` | at least one trace line per turn |
| `export_gate_clear` | an export made under an unresolved human gate **fails** |
| `artifact_cas_coverage` | every drawn panel has a CAS manifest |
| `review_packet` | `review/manifest.json` exists |
| `knowledge_provenance` | retrieved documents carry a digest recorded in the manifest |
| `handoff_completeness` | every specialist handoff records role, task, status and actions |
| `gate_refusal_rate` | gate refusals over gate + export events; above half warns |
| `human_intervention_count` | explicit answers, rebuilds, human redraws, alias resolutions, review confirmations; zero passes |
| `export_clearance` | exports over exports + gate refusals; below half warns |
| `intervention_density` | human events over planned/stored pages; no page denominator is `absent` |

Typical failure modes live next to the same table in
[guides/agent-production.md](guides/agent-production.md#evaluation).
Human-event names are listed in [guides/interventions.md](guides/interventions.md).

## Project metrics

A batch `generate` run (`state.json`) reports a different set:

| Metric | Rule |
|---|---|
| `pages_stored` | at least one stored page; zero fails |
| `completion` | `status` is complete and at least one page is stored; this build often leaves it `absent` because `state.json` records `stage`, not `status` |
| `structure_ok` | the project's own structure report |
| `human_redraw_rate` | human redraw decisions over pages attempted; ≤0.25 passes |
| `stop_count` | a recorded stop warns; no row is `absent` |
| `failure_count` | a recorded failure warns; no row is `absent` |

## How to read a table

- `pass` — the evidence is present and meets the rule.
- `warn` — present but outside the target.
- `fail` — present and wrong. `--strict` exits 1.
- `absent` — nothing to read. **Not a pass.**

A live run with `--image-budget 4` may score `panel_completion` below 1.0 if
the plan has more than four panels. That is an honest warn/fail: raise the
budget or plan fewer pages.

## CI

| Workflow | What it runs |
|---|---|
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | ruff, pytest, and `inkstone eval --run tests/fixtures/agent_run --strict` |
| [`.github/workflows/eval.yml`](../.github/workflows/eval.yml) | clean-fixture eval, gate regression, eval tests, `./examples/agent_demo.sh inspect` and `gates` |

No API key is required for either workflow.
