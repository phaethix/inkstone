# Inkstone documentation

Inkstone is a **vertical comic-production Agent**: a model-directed, budgeted,
gated, recoverable director over a local-first novel-to-comic tool chain.
Start with the [project README](../README.md), then use this map for the deep
dives.

## Start here

| Doc | What it covers |
|---|---|
| [../README.md](../README.md) | Value, samples, 30-second quickstart, director loop |
| [guides/agent-demo.md](guides/agent-demo.md) | Offline fixture + live 15-minute demo |
| [guides/agent-production.md](guides/agent-production.md) | Director architecture, tools, budgets, gates, artifacts |
| [cli.md](cli.md) | Full CLI subcommands and flags |
| [configuration.md](configuration.md) | Provider setup and environment variables |

## Production details

| Doc | What it covers |
|---|---|
| [guides/visual-bible.md](guides/visual-bible.md) | Visual Bible, L1/L2/L3 consistency, `visual_bible.json` |
| [guides/multi-chapter.md](guides/multi-chapter.md) | Chapter-scoped checkpoints and the shared book bible |
| [eval.md](eval.md) | 19 agent metrics, project metrics, CI gates |
| [guides/interventions.md](guides/interventions.md) | Human-intervention audit vocabulary |
| [web.md](web.md) | Local Web UI routes and the Agent skeleton |
| [guides/web-agent.md](guides/web-agent.md) | `/agent` read/answer surface |
| [mcp.md](mcp.md) | MCP stdio tools |
| [troubleshooting.md](troubleshooting.md) | Missing keys, pauses, gates, resume, install |

## Architecture and status

| Doc | What it covers |
|---|---|
| [ONBOARDING.md](ONBOARDING.md) | Developer map of the shipped tree |
| [ROADMAP.md](ROADMAP.md) | Released / prototype / next, with acceptance checks |
| [adr/](adr/) | Architecture decision records |
| [design/](design/) | Agent-director and packaging design notes |
| [../CHANGELOG.md](../CHANGELOG.md) | Release history |
| [knowledge/](knowledge/) | Scene-knowledge corpus used by the director |
| [superpowers/](superpowers/) | Historical plans and specs — not current architecture |

## Other surfaces

- [../CONTRIBUTING.md](../CONTRIBUTING.md) — setup, tests, commit style
- [../skills/inkstone-comic/SKILL.md](../skills/inkstone-comic/SKILL.md) — host-agent operator skill
- [../SUPPORT.md](../SUPPORT.md) — where to ask for help
