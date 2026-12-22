# MCP server

`uv run inkstone mcp` serves Inkstone over local stdio. It is an optional
host surface over the same director checkpoint and comic tools, not a second
pipeline.

```bash
uv run inkstone mcp
uv run inkstone mcp --once    # answer one stdin request and exit
```

The Agent Skill at [`skills/inkstone-comic/SKILL.md`](../skills/inkstone-comic/SKILL.md)
teaches a host to inspect first, then ask for a confirmed local operation.

## Tools

Verified from `inkstone mcp --once` `tools/list`:

| Tool | Model call | What it does |
|---|---|---|
| `inkstone_agent_status` | no | Status, turns, caps, pending question, stop reason, export path |
| `inkstone_agent_gates` | no | Gate, budget, and team snapshot |
| `inkstone_agent_roles` | no | Fixed specialist-role catalog |
| `inkstone_agent_structure` | no | Director `check_structure` over an existing checkpoint |
| `inkstone_structure` | no | `inkstone structure --format json` on a `generate` project |
| `inkstone_eval` | no | `inkstone eval --format json`; `absent` is not a pass |
| `inkstone_knowledge_search` | no | Keyword search of the local scene-knowledge corpus |
| `inkstone_agent_answer` | yes | Resume a waiting director (`inkstone agent --answer`); may spend budget |
| `inkstone_agent_plan` | yes | Confirmed plan/ground shots; needs `confirm: true` |
| `inkstone_agent_draw` | yes | Confirmed draw of one planned panel; needs `confirm: true` |
| `inkstone_agent_letter` | no | Compose planned lettering; needs `confirm: true` |
| `inkstone_agent_export` | no | Export pdf / cbz / png; needs `confirm: true`; gates still refuse |

The server never clears a gate. Plan and draw are one confirmed director call
each, under the same budgets, deadline, and stop file. Letter and export reuse
`core/agent/operator.py`. Export still refuses on an unresolved alias,
undrawn panel, or review gate.

## Suggested host order

```text
inkstone_agent_status   -> status, turns, caps, pending question
inkstone_agent_gates    -> gate/budget/team snapshot
inkstone_agent_roles    -> fixed role catalog
inkstone_eval           -> comic metrics; absent is not pass
```

Only then ask for a confirmed `inkstone_agent_export`.

See also [guides/agent-production.md](guides/agent-production.md) and
[cli.md](cli.md).
