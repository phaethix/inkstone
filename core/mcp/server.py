"""MCP (Model Context Protocol) stdio surface over the inkstone comic CLI.

The server speaks newline-delimited JSON-RPC 2.0 on stdin/stdout and publishes
existing inkstone operations as MCP tools. It is a surface, not a second
implementation. Most tools shell out to ``python -m core.cli``; status, gates,
roles, structure, lettering and export read or act on the director checkpoint
through ``core.agent.operator``, reusing the same tools the loop uses.

Read-only tools never call a model. The local production tools
(``inkstone_agent_letter`` / ``inkstone_agent_export``) require ``confirm=true``,
write files, and export still refuses on an unresolved human gate. Planning and
drawing remain CLI/director actions, not MCP shortcuts.

Standard library only: the optional surface must not add a dependency to the
default install.
"""

from __future__ import annotations

import importlib.metadata
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "inkstone"
FALLBACK_VERSION = "0.2.0"
REPO_ROOT = Path(__file__).resolve().parents[2]
TIMEOUT_SECONDS = 120

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

Runner = Callable[[list[str]], tuple[int, str, str]]


def installed_version() -> str:
    """The installed distribution's version, or the fallback for a bare tree."""
    try:
        return importlib.metadata.version(SERVER_NAME)
    except importlib.metadata.PackageNotFoundError:
        return FALLBACK_VERSION


VERSION = installed_version()


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run one inkstone command in a child process; return (code, stdout, stderr).

    ``-m core.cli`` resolves both from an installed package and from a source
    checkout. The cwd is the repo root so a run finds the same ``.env`` and
    example files an interactive command does. The timeout keeps a hung provider
    call from freezing the host agent's tool connection.
    """
    completed = subprocess.run(
        [sys.executable, "-m", "core.cli", *argv],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
    )
    return completed.returncode, completed.stdout, completed.stderr


@dataclass(frozen=True)
class Tool:
    """One MCP tool: the published name, description, and argument schema."""

    name: str
    description: str
    input_schema: dict[str, Any]


_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="inkstone_agent_status",
        description=(
            "Summarize a director run from <run_dir>/agent_state.json: status, turns, "
            "image budget, panel counts, pending question, stop reason, export path. "
            "Reads the checkpoint only; no model call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                }
            },
            "required": ["run_dir"],
        },
    ),
    Tool(
        name="inkstone_structure",
        description=(
            "Run `inkstone structure --format json` on a project: check stored source, "
            "beats, lettering, order and blocks. Absent records are reported, not passed. "
            "This is not a quality gate."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "project_dir": {
                    "type": "string",
                    "description": "Project directory that holds state.json",
                },
                "source": {
                    "type": "string",
                    "description": "Original text path; defaults to <project_dir>/source.txt",
                },
            },
            "required": ["project_dir"],
        },
    ),
    Tool(
        name="inkstone_agent_answer",
        description=(
            "Answer the director's pending question and resume the run "
            "(`inkstone agent --answer`). Needs provider credentials in the environment, "
            "and may spend image budget. A failure is reported as the CLI's stderr."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                },
                "answer": {
                    "type": "string",
                    "description": "Reply to the director's pending question",
                },
            },
            "required": ["run_dir", "answer"],
        },
    ),
    Tool(
        name="inkstone_agent_gates",
        description=(
            "Read the director checkpoint's gate and budget state without a model call. "
            "Returns status, spent caps, export gate, pending question and team delegation "
            "counts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                }
            },
            "required": ["run_dir"],
        },
    ),
    Tool(
        name="inkstone_agent_roles",
        description=(
            "List the fixed specialist roles available in opt-in multi-agent mode and the "
            "tools each role may use. Read-only; this is not a generic agent registry."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="inkstone_agent_structure",
        description=(
            "Run the director's own check_structure over an existing checkpoint, write the "
            "evidence into agent_state.json/review, and return the result. No model call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                }
            },
            "required": ["run_dir"],
        },
    ),
    Tool(
        name="inkstone_agent_letter",
        description=(
            "Compose planned lettering onto an existing director checkpoint. Writes page "
            "files and needs confirm=true. No model call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true; lettering writes page files",
                },
            },
            "required": ["run_dir", "confirm"],
        },
    ),
    Tool(
        name="inkstone_agent_plan",
        description=(
            "Plan and ground comic shots for an existing checkpoint. Allow four to six chat calls. "
            "Needs confirm=true; respects chat budget, deadline and stop file. "
            "No page plan is invented without the model response."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true; planning spends chat calls",
                },
            },
            "required": ["run_dir", "confirm"],
        },
    ),
    Tool(
        name="inkstone_agent_draw",
        description=(
            "Draw one planned panel for an existing director checkpoint. Needs "
            "confirm=true; respects the image budget, deadline and stop file. The "
            "panel id may be omitted to use the next undrawn panel. Export gates are "
            "not cleared by this action."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                },
                "panel_id": {
                    "type": "string",
                    "description": "Optional planned panel id; defaults to the next undrawn panel",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true; drawing spends an image call",
                },
            },
            "required": ["run_dir", "confirm"],
        },
    ),
    Tool(
        name="inkstone_agent_export",
        description=(
            "Export an existing director checkpoint as pdf, cbz or png. Writes a book file "
            "and needs confirm=true. The alias, undrawn-panel and review gates still refuse "
            "the export. No model call."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {
                    "type": "string",
                    "description": "Run directory that holds agent_state.json",
                },
                "format": {
                    "type": "string",
                    "enum": ["pdf", "cbz", "png"],
                    "description": "Export format (default pdf)",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "Must be true; export writes a book file",
                },
            },
            "required": ["run_dir", "confirm"],
        },
    ),
    Tool(
        name="inkstone_eval",
        description=(
            "Run `inkstone eval --run <dir> --format json`: app-local comic metrics for "
            "an agent or project run. A metric with nothing to read is absent, not a pass."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_dir": {"type": "string", "description": "Agent or project run directory"}
            },
            "required": ["run_dir"],
        },
    ),
    Tool(
        name="inkstone_knowledge_search",
        description=(
            "Search the local comic-scene knowledge base "
            "(`inkstone knowledge search --format json`). Keyword retrieval by default."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for"},
                "kind": {
                    "type": "string",
                    "description": "Document kind: style, cast, or craft",
                },
                "genre": {
                    "type": "string",
                    "description": "Genre filter, e.g. general or wuxia",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum hits to return",
                },
            },
            "required": ["query"],
        },
    ),
)

_TOOLS_BY_NAME = {tool.name: tool for tool in _TOOLS}


class MethodNotFound(Exception):
    """The method is not part of this server (JSON-RPC -32601)."""


class InvalidParams(Exception):
    """The params do not match the method or tool schema (JSON-RPC -32602)."""


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _params_object(params: Any, method: str) -> dict[str, Any]:
    """MCP methods take an object or nothing. Anything else is -32602."""
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise InvalidParams(f"{method} params must be an object")
    return params


def _matches_type(value: Any, expected: str | None) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        # bool is an int subclass, and true is not a valid limit.
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    return True


def _check_arguments(tool: Tool, arguments: dict[str, Any]) -> None:
    """Reject a call whose arguments do not match the published inputSchema."""
    schema = tool.input_schema
    for name in schema.get("required", ()):
        if name not in arguments:
            raise InvalidParams(f"{tool.name} needs {name!r}")
    for name, value in arguments.items():
        spec = schema.get("properties", {}).get(name)
        if spec is None:
            continue
        expected = spec.get("type")
        if not _matches_type(value, expected):
            raise InvalidParams(f"{tool.name} {name!r} must be {expected}")
        if expected == "string" and not value.strip():
            raise InvalidParams(f"{tool.name} {name!r} must not be empty")
        minimum = spec.get("minimum")
        if minimum is not None and isinstance(value, int) and value < minimum:
            raise InvalidParams(f"{tool.name} {name!r} must be >= {minimum}")


def _argv_for(name: str, arguments: dict[str, Any]) -> list[str]:
    """Translate one tool call into the CLI argv it is a surface over."""
    if name == "inkstone_structure":
        argv = ["structure", "--out", arguments["project_dir"], "--format", "json"]
        if arguments.get("source"):
            argv += ["--source", arguments["source"]]
        return argv
    if name == "inkstone_agent_answer":
        return ["agent", "--out", arguments["run_dir"], "--answer", arguments["answer"]]
    if name == "inkstone_eval":
        return ["eval", "--run", arguments["run_dir"], "--format", "json"]
    if name == "inkstone_knowledge_search":
        # ``knowledge search`` takes the query as a positional (nargs="+"): one
        # argv token may contain spaces, and a leading dash would be read as an
        # option, so the flags come first and the query last.
        argv = ["knowledge", "search", "--format", "json"]
        for flag in ("kind", "genre"):
            if arguments.get(flag):
                argv += [f"--{flag}", arguments[flag]]
        if arguments.get("limit"):
            argv += ["--limit", str(arguments["limit"])]
        return argv + [arguments["query"]]
    raise ValueError(f"unknown tool {name!r}")


def _panel_counts(state: dict[str, Any]) -> tuple[int, int, int]:
    """Planned, rendered and reviewed panel counts from a checkpoint."""
    pages = state.get("pages") or {}
    planned = 0
    if isinstance(pages, dict):
        for page in pages.get("pages") or []:
            if isinstance(page, dict):
                planned += len(page.get("panels") or [])
    panels = [art for art in state.get("panels") or [] if isinstance(art, dict)]
    rendered = sum(1 for art in panels if art.get("path"))
    reviewed = sum(1 for art in panels if art.get("consistent") is not None)
    return planned, rendered, reviewed


def _stop_reason(state: dict[str, Any]) -> str:
    """The stored ``stop_reason``, or the reason the status implies on older runs."""
    stored = state.get("stop_reason")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    status = str(state.get("status") or "unknown")
    if status == "completed":
        return "finished after export" if state.get("export_path") else "finished"
    if status == "awaiting_user":
        return "waiting for an answer to pending_question"
    if status == "paused":
        return "paused before the work finished"
    if status == "error":
        return f"error: {state.get('error') or 'no error text recorded'}"
    return "still running"


def _summarize_agent_state(state: dict[str, Any]) -> str:
    """One compact summary a host agent can read without opening the checkpoint."""
    planned, rendered, reviewed = _panel_counts(state)
    lines = [
        f"status: {state.get('status') or 'unknown'}",
        f"turns: {state.get('turns', 0)}/{state.get('max_turns', 0)}",
        f"image_calls: {state.get('image_calls', 0)}/{state.get('image_budget', 0)}",
        f"panels: {planned} planned / {rendered} rendered / {reviewed} reviewed",
        f"pending_question: {state.get('pending_question') or '(none)'}",
        f"stop_reason: {_stop_reason(state)}",
        f"export_path: {state.get('export_path') or '(none)'}",
    ]
    return "\n".join(lines)


class McpServer:
    """In-process JSON-RPC handler. ``serve`` only adds the stdio loop around it."""

    def __init__(self, runner: Runner | None = None) -> None:
        self.runner: Runner = runner or run_cli

    def tools(self) -> list[dict[str, Any]]:
        """The published tool list, as ``tools/list`` returns it."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "inputSchema": tool.input_schema,
            }
            for tool in _TOOLS
        ]

    def handle(self, message: object) -> dict[str, Any] | None:
        """Answer one JSON-RPC message; return None for a notification.

        A notification is any message without an ``id``, which is why an
        ``initialize`` handshake's ``notifications/initialized`` gets no reply.
        """
        if not isinstance(message, dict):
            return _error(None, PARSE_ERROR, "Parse error: expected a JSON-RPC object")
        request_id = message.get("id")
        method = message.get("method")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str) or not method:
            return _error(
                request_id,
                INVALID_REQUEST,
                "Invalid Request: expected a JSON-RPC 2.0 request with a method",
            )
        notification = "id" not in message
        try:
            result = self._dispatch(method, message.get("params"))
        except MethodNotFound as exc:
            return None if notification else _error(request_id, METHOD_NOT_FOUND, str(exc))
        except InvalidParams as exc:
            return None if notification else _error(request_id, INVALID_PARAMS, str(exc))
        if notification:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _dispatch(self, method: str, params: Any) -> dict[str, Any]:
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tools()}
        if method == "tools/call":
            return self._call(params)
        raise MethodNotFound(f"unknown method {method!r}")

    def _initialize(self, params: Any) -> dict[str, Any]:
        _params_object(params, "initialize")
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": VERSION},
        }

    def _call(self, params: Any) -> dict[str, Any]:
        arguments = _params_object(params, "tools/call")
        name = arguments.get("name")
        if not isinstance(name, str) or not name.strip():
            raise InvalidParams("tools/call needs a string name")
        tool = _TOOLS_BY_NAME.get(name)
        if tool is None:
            # The tool list is published, so a call outside it is a client bug,
            # not a tool that ran and failed; -32602 keeps it out of tool results.
            raise InvalidParams(f"unknown tool {name!r}")
        raw = arguments.get("arguments")
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise InvalidParams("tools/call arguments must be an object")
        _check_arguments(tool, raw)
        is_error, text = self._run_tool(tool, raw)
        return {"content": [{"type": "text", "text": text}], "isError": is_error}

    def _run_tool(self, tool: Tool, arguments: dict[str, Any]) -> tuple[bool, str]:
        """Run one tool. A failure becomes ``isError`` text, never an exception."""
        try:
            if tool.name == "inkstone_agent_status":
                return self._agent_status(arguments)
            if tool.name == "inkstone_agent_gates":
                return self._agent_gates(arguments)
            if tool.name == "inkstone_agent_roles":
                return self._agent_roles(arguments)
            if tool.name == "inkstone_agent_structure":
                return self._operator(arguments, "structure")
            if tool.name == "inkstone_agent_plan":
                return self._operator(arguments, "plan")
            if tool.name == "inkstone_agent_draw":
                return self._operator(arguments, "draw")
            if tool.name == "inkstone_agent_letter":
                return self._operator(arguments, "letter")
            if tool.name == "inkstone_agent_export":
                return self._operator(arguments, "export")
            return self._cli_tool(tool.name, arguments)
        except Exception as exc:  # noqa: BLE001 - a broken tool must not stop the server
            return True, f"{tool.name} failed: {type(exc).__name__}: {exc}"

    def _agent_gates(self, arguments: dict[str, Any]) -> tuple[bool, str]:
        from core.agent.operator import OperatorError, gates_snapshot

        try:
            payload = gates_snapshot(arguments["run_dir"])
        except OperatorError as exc:
            return True, str(exc)
        return False, json.dumps(payload, ensure_ascii=False, indent=2)

    def _agent_roles(self, arguments: dict[str, Any]) -> tuple[bool, str]:
        from core.agent.operator import roles_snapshot

        return False, json.dumps(roles_snapshot(), ensure_ascii=False, indent=2)

    def _operator(self, arguments: dict[str, Any], action: str) -> tuple[bool, str]:
        from core.agent.operator import (
            OperatorError,
            run_draw,
            run_export,
            run_letter,
            run_plan,
            run_structure,
        )

        run_dir = arguments["run_dir"]
        try:
            if action == "export":
                result = run_export(
                    run_dir,
                    fmt=str(arguments.get("format") or "pdf"),
                    confirm=arguments.get("confirm") is True,
                )
            elif action == "letter":
                result = run_letter(run_dir, confirm=arguments.get("confirm") is True)
            elif action == "plan":
                result = run_plan(run_dir, confirm=arguments.get("confirm") is True)
            elif action == "draw":
                result = run_draw(
                    run_dir,
                    panel_id=str(arguments.get("panel_id") or ""),
                    confirm=arguments.get("confirm") is True,
                )
            else:
                result = run_structure(run_dir)
        except OperatorError as exc:
            return True, str(exc)
        return (not result.ok), result.text

    def _agent_status(self, arguments: dict[str, Any]) -> tuple[bool, str]:
        run_dir = Path(arguments["run_dir"]).expanduser()
        path = run_dir / "agent_state.json"
        if not path.is_file():
            return True, f"no agent_state.json under {run_dir}"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return True, f"agent_state.json is unreadable: {exc}"
        if not isinstance(state, dict):
            return True, "agent_state.json is not a JSON object"
        return False, _summarize_agent_state(state)

    def _cli_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        argv = _argv_for(name, arguments)
        try:
            code, out, err = self.runner(argv)
        except subprocess.TimeoutExpired:
            return True, f"{' '.join(argv)} timed out"
        except Exception as exc:  # noqa: BLE001 - the caller gets the failure, not a traceback
            return True, f"could not run inkstone: {type(exc).__name__}: {exc}"
        if code != 0:
            detail = err.strip() or out.strip() or "no output"
            return True, f"exit code {code}: {detail}"
        return False, out.strip() or "(no output)"


def serve(server: McpServer, stdin: TextIO, stdout: TextIO) -> None:
    """Read newline-delimited JSON-RPC from ``stdin`` until EOF, answer on ``stdout``.

    A bad line — not JSON, or JSON that is not an object — is answered with a
    -32700 parse error and the loop continues. One malformed message must not
    take the host agent's tool connection down.
    """
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response = _error(None, PARSE_ERROR, "Parse error: invalid JSON")
        else:
            response = server.handle(message)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


__all__ = [
    "McpServer",
    "PROTOCOL_VERSION",
    "VERSION",
    "run_cli",
    "serve",
]
