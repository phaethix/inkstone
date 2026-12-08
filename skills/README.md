# skills/ — Agent Skill package for Inkstone

`skills/` holds prose instructions that teach a host agent (Claude Code, or any
host that follows the Agent Skill convention: a directory with `SKILL.md` plus
YAML front matter) how to operate Inkstone. It is not a Python package, has no
runtime effect on the CLI, and adds no dependency.

The goal is to stop a host agent from guessing: it should run the real commands,
read the real artifacts, and describe prototype features as prototypes.

## Layout

```text
skills/
├── README.md                    this file
└── inkstone-comic/
    └── SKILL.md                 the skill itself
```

`SKILL.md` front matter:

| Field | Value |
|---|---|
| `name` | `inkstone-comic` — must match the directory name |
| `description` | one paragraph of trigger conditions (when to load the skill) |

Everything after the front matter is practical operator instructions: the
`generate` and `agent` workflows, `structure`, `eval`, `knowledge`, `mcp`, the
director's real action set and budgets, and the honesty rules from
`docs/ROADMAP.md` and `docs/product/longform-product-brief.md`.

## Install it in a host

### Claude Code (project scope)

From the Inkstone repo root:

```bash
mkdir -p .claude/skills
ln -s ../../skills/inkstone-comic .claude/skills/inkstone-comic
```

The host discovers `.claude/skills/inkstone-comic/SKILL.md` and loads it when a
request matches the description. A copy works too if symlinks are inconvenient:

```bash
cp -R skills/inkstone-comic .claude/skills/inkstone-comic
```

### Claude Code (user scope, every project)

```bash
mkdir -p ~/.claude/skills
cp -R skills/inkstone-comic ~/.claude/skills/inkstone-comic
```

### Other hosts

Point the host at `skills/inkstone-comic/SKILL.md` if it supports Agent Skills;
otherwise read the file as plain instructions at the start of a comic task. The
content is deliberately host-neutral: no client-specific tool names beyond the
twelve MCP tools the server publishes.

## Pair it with the MCP server

The skill teaches the workflow; `inkstone mcp` gives the same host typed tools
for status/gates/roles/structure/eval/knowledge, answers, confirmed
plan/draw, and gated local letter/export. Serve it over stdio and register it in the
host's `mcpServers` config, for example:

```json
{
  "mcpServers": {
    "inkstone": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/inkstone", "inkstone", "mcp"]
    }
  }
}
```

`uv run --directory DIR` runs the command inside the checkout, so the repo-root
`.env` (and its `AGNES_API_KEY`) reaches the commands the tools start.

If the console script is not on `PATH` (for example when running from a bare
checkout), the same server is the module entry point, from the repo root:

```bash
.venv/bin/python -m core.mcp
```

Tools: `inkstone_agent_status`, `inkstone_structure`, `inkstone_agent_answer`,
`inkstone_eval`, `inkstone_knowledge_search`. Four of them are thin
`python -m core.cli <command>` surfaces; `inkstone_agent_status` only reads the
checkpoint. The server does not plan, draw, or score anything itself. stdout
carries protocol lines only.

## Verify

Server handshake, one request and exit:

```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  | uv run inkstone mcp --once
```

Expected: one JSON line with `protocolVersion`, `capabilities.tools`, and
`serverInfo.name == "inkstone"`.

Offline tests for the server and tools:

```bash
uv run pytest tests/test_mcp_server.py -q
```

The skill itself is prose and has no test; the commands it names are the ones
covered by the CLI tests and `--help`.

## Maintenance rules

- When a command, flag, or status name changes, update `SKILL.md` in the same
  change. The skill must not describe commands that do not exist.
- Do not add speculative features, imagined MCP tools, or benchmark scores. If a
  capability is a prototype, label it as one.
- Keep the front matter to `name` + `description`; keep the description to what
  triggers the skill, not marketing copy.
- `core/mcp` and `skills/` are separate deliverables: the Python surface lives in
  `core/mcp/` and is tested; the skill is documentation.
