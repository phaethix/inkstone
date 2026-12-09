# Human intervention events

Eval reads operator interventions from the canonical `runs.jsonl` audit. The
closed vocabulary lives in `core/comic/interventions.py`; producers must use it
or `human_intervention_count` silently reads zero.

| Kind | Producer | Meaning |
|---|---|---|
| `rebuild` | `inkstone rebuild` (`core/cli.py`) | A human released a tombstone so a stage is retried |
| `redraw` | Web Retry / affected-page regen (`web/server.py`) | A human asked for a redraw |
| `alias_resolve` | Agent `resolve_alias` (`actor: director`), Web merge/dismiss (`actor: human`) | A cast-name pair was settled; only the human actor counts as an intervention |
| `review_confirm` | Web continuity confirm | A human confirmed a continuity review |
| `answer` | `agent_trace.jsonl` answer line | A human replied to `ask_user` |
| `ask_user` | Agent `ask_user` audit row | The director requested a human decision (request, not the decision) |
| `gate` | Agent export refusal / sample gate | A gate blocked an action; counted separately as a gate event |

Model-initiated `redraw_panel` does **not** write `redraw`; that is a model
redraw, not a human intervention. A `gate` row is a refusal, not a human action:
`gate_refusal_rate` consumes it; `human_intervention_count` does not.

Metrics:

- `human_intervention_count` — explicit human actions (`answer`, `rebuild`,
  `redraw`, `alias_resolve`, `review_confirm`). A row whose `actor` is
  `director` is excluded. Zero passes; any warns.
- `intervention_density` — those events over planned/stored pages. No page
  denominator is `absent`.
- `export_clearance` — exports over exports + gate refusals. Below half warns.
- `gate_refusal_rate` — gate refusals over gate + export events. Above half
  warns.

Absent evidence stays `absent`; an empty audit is not a zero intervention count.
