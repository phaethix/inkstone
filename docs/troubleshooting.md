# Troubleshooting

## Install and credentials

**`AGNES_API_KEY is not set`.** Copy `.env.example` to `.env` in the repo root
and set the key, or export `AGNES_API_KEY`. A source checkout / editable
install loads that `.env` automatically. A non-editable `pip install .` looks
for `.env` next to the installed package, so export the key or use
`pip install -e .`.

**OpenAI-compat credentials are incomplete.** `PROVIDER=openai_compat` needs
`OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`,
`OPENAI_COMPAT_CHAT_BASE_URL`, and `OPENAI_COMPAT_CHAT_API_KEY`. See
[configuration.md](configuration.md).

**`uv run inkstone` prints help and exits.** A subcommand is required:
`uv run inkstone agent ...` or `uv run inkstone generate ...`.

**Tests need no key.** `uv run pytest` is offline. The committed Agent fixture
is a scripted recording, not a live model run.

## Agent pauses and gates

| What you see | What to do |
|---|---|
| `status: awaiting_user` | `uv run inkstone agent --out DIR --answer "..."` |
| `stop_reason: image_budget` | Export what exists, or raise `--image-budget` and re-run the same `--out` |
| `stop_reason: chat_budget` | Raise `--chat-budget` and re-run |
| `stop_reason: turn_limit` | Raise `--max-turns` and re-run |
| `stop_reason: deadline` | Raise or clear `--deadline-minutes` and re-run |
| `stop_reason: operator_stop` | Delete the stop file, re-run the same `--out` |
| `stop_reason: rate_limit` | Wait, then re-run the same `--out` (no `--fresh`) |
| `stop_reason: tool_call_missing` | Re-run the same `--out` |
| Export refused, alias pending | Answer the director, then let it `resolve_alias` |
| Export refused, missing panel | Let the director draw it |
| Export refused, review gate | Review the panels, or `--no-require-review` |
| `status: error` | Fix the cause, or `--fresh` to start over |

Inspect without spending a turn:

```bash
uv run inkstone agent --out comic_out/agent --status
```

`--fresh` discards the checkpoint. Do not use it to resume.

## Resume versus start over

Re-running the same `--out` resumes. `--fresh` on `agent` discards
`agent_state.json`. `--fresh` on `generate` clears the project directory.
`--fresh` and `--answer` cannot be combined.

A chapter `--fresh` clears only that chapter directory. The parent
`visual_bible.json` and sibling chapters stay in place.

## Eval and the offline demo

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
./examples/agent_demo.sh inspect
./examples/agent_demo.sh gates
```

The fixture uses a scripted chat provider and a fake image provider. It proves
the loop, CAS, review packet, and eval plumbing. It is not evidence of live
comic art.

If `export_gate_clear` fails, the run exported while a human gate was still
open. That is the CI regression, not a flaky metric.

## Images, lettering, fonts

- Free-tier image calls often return 503; the client retries with backoff.
- `generate` publishes art-only pages unless `--export-lettered` or
  `INKSTONE_LETTERING=1`.
- The Agent letters when the plan has caption, dialogue, or sfx text.
- Missing CJK glyphs: set `INKSTONE_FONT_PATH` to a TrueType/OpenType font.
- A provider that rejects `1024x1536` falls back once to `1024x1024`.

## Web UI

- Local UI: `uv run inkstone web` → `http://127.0.0.1:8000`.
- GitHub Pages is demo-only; it cannot generate or answer the director.
- A non-loopback bind refuses to start until LAN allow, token, and origin are
  set. See [configuration.md](configuration.md).
- `/agent` can inspect and answer. It cannot start a run or export.

## Where to look next

- [guides/agent-demo.md](guides/agent-demo.md)
- [guides/agent-production.md](guides/agent-production.md)
- [cli.md](cli.md)
- [eval.md](eval.md)
- [../SUPPORT.md](../SUPPORT.md)
