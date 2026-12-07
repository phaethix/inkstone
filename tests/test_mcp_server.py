"""tests/test_mcp_server.py — MCP stdio surface. Offline: no model, no network."""

import argparse
import io
import json
import sys

from core.mcp import server as mcp_server
from core.mcp.cli import add_parser, run
from core.mcp.server import McpServer, serve

TOOL_NAMES = {
    "inkstone_agent_status",
    "inkstone_agent_answer",
    "inkstone_structure",
    "inkstone_eval",
    "inkstone_knowledge_search",
}


class FakeRunner:
    """Records argv and replays one canned (code, stdout, stderr) result."""

    def __init__(self, code: int = 0, out: str = "", err: str = "") -> None:
        self.code = code
        self.out = out
        self.err = err
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(list(argv))
        return self.code, self.out, self.err


def _request(method: str, params: dict | None = None, request_id: int = 1) -> dict:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def _call_tool(
    server: McpServer, name: str, arguments: dict | None = None, request_id: int = 2
) -> dict:
    response = server.handle(
        _request("tools/call", {"name": name, "arguments": arguments or {}}, request_id)
    )
    assert response is not None
    return response["result"]


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _write_checkpoint(run_dir, state: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "agent_state.json").write_text(json.dumps(state), encoding="utf-8")


def test_initialize_handshake():
    response = McpServer().handle(
        _request(
            "initialize",
            {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t"}},
        )
    )
    assert response["jsonrpc"] == "2.0"
    assert response["id"] == 1
    result = response["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {}}
    assert result["serverInfo"]["name"] == "inkstone"
    assert isinstance(result["serverInfo"]["version"], str)
    assert result["serverInfo"]["version"]


def test_ping_answers_an_empty_result():
    assert McpServer().handle(_request("ping")) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_tools_list_publishes_names_descriptions_and_schemas():
    response = McpServer().handle(_request("tools/list"))
    tools = response["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOL_NAMES
    for tool in tools:
        assert tool["description"].strip()
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema["properties"]
        assert set(schema["required"]) <= set(schema["properties"])
    by_name = {tool["name"]: tool for tool in tools}
    assert set(by_name["inkstone_agent_status"]["inputSchema"]["required"]) == {"run_dir"}
    assert set(by_name["inkstone_structure"]["inputSchema"]["required"]) == {"project_dir"}
    assert set(by_name["inkstone_agent_answer"]["inputSchema"]["required"]) == {
        "run_dir",
        "answer",
    }
    assert set(by_name["inkstone_eval"]["inputSchema"]["required"]) == {"run_dir"}
    assert set(by_name["inkstone_knowledge_search"]["inputSchema"]["required"]) == {"query"}


def test_unknown_method_is_method_not_found():
    response = McpServer().handle(_request("resources/list"))
    assert response["error"]["code"] == -32601
    assert response["id"] == 1
    assert "resources/list" in response["error"]["message"]


def test_unknown_tool_is_invalid_params():
    response = McpServer().handle(
        _request("tools/call", {"name": "inkstone_nope", "arguments": {}})
    )
    assert response["error"]["code"] == -32602
    assert "inkstone_nope" in response["error"]["message"]


def test_tools_call_without_a_name_is_invalid_params():
    response = McpServer().handle(_request("tools/call", {"arguments": {}}))
    assert response["error"]["code"] == -32602


def test_missing_required_argument_is_invalid_params():
    response = McpServer().handle(
        _request("tools/call", {"name": "inkstone_agent_status", "arguments": {}})
    )
    assert response["error"]["code"] == -32602
    assert "run_dir" in response["error"]["message"]


def test_wrong_argument_type_is_invalid_params():
    response = McpServer().handle(
        _request("tools/call", {"name": "inkstone_knowledge_search", "arguments": {"query": 7}})
    )
    assert response["error"]["code"] == -32602


def test_notifications_get_no_response():
    server = McpServer()
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}) is None


def test_malformed_json_line_is_a_parse_error_and_the_loop_continues():
    stdin = "".join(
        (
            '{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
            "this is not json\n",
            '{"jsonrpc":"2.0","id":2,"method":"ping"}\n',
        )
    )
    stdout = _serve_text(stdin)
    replies = [json.loads(line) for line in stdout.splitlines()]
    assert [reply["id"] for reply in replies] == [1, None, 2]
    assert replies[1]["error"]["code"] == -32700
    assert replies[0]["result"] == {}


def test_a_json_scalar_line_is_a_parse_error():
    stdout = _serve_text("[1, 2]\n")
    replies = [json.loads(line) for line in stdout.splitlines()]
    assert len(replies) == 1
    assert replies[0]["error"]["code"] == -32700


def test_serve_round_trip_over_stringio():
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
    ]
    stdin = "".join(json.dumps(request) + "\n" for request in requests)
    replies = [json.loads(line) for line in _serve_text(stdin).splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2, 3]
    assert replies[0]["result"]["serverInfo"]["name"] == "inkstone"
    assert len(replies[1]["result"]["tools"]) == 5
    assert replies[2]["error"]["code"] == -32601


def test_tools_call_runs_the_cli_and_returns_its_output():
    runner = FakeRunner(out='{"checks": []}\n')
    result = _call_tool(
        McpServer(runner=runner), "inkstone_structure", {"project_dir": "comic_out"}
    )
    assert runner.calls == [["structure", "--out", "comic_out", "--format", "json"]]
    assert _text(result) == '{"checks": []}'
    assert result["isError"] is False


def test_a_nonzero_exit_is_a_tool_error_carrying_the_stderr():
    runner = FakeRunner(code=1, err="state.json 未找到：comic_out\n")
    result = _call_tool(
        McpServer(runner=runner), "inkstone_structure", {"project_dir": "comic_out"}
    )
    assert result["isError"] is True
    assert "state.json 未找到" in _text(result)


def test_structure_passes_an_optional_source_path():
    runner = FakeRunner(out="{}")
    _call_tool(
        McpServer(runner=runner),
        "inkstone_structure",
        {"project_dir": "comic_out", "source": "novel.txt"},
    )
    assert runner.calls == [
        ["structure", "--out", "comic_out", "--format", "json", "--source", "novel.txt"]
    ]


def test_agent_answer_is_the_resume_command():
    runner = FakeRunner(out="status: completed\n")
    result = _call_tool(
        McpServer(runner=runner),
        "inkstone_agent_answer",
        {"run_dir": "comic_out/agent", "answer": "use cool ink"},
    )
    assert runner.calls == [["agent", "--out", "comic_out/agent", "--answer", "use cool ink"]]
    assert result["isError"] is False


def test_eval_and_knowledge_are_thin_cli_surfaces():
    runner = FakeRunner(out="{}")
    server = McpServer(runner=runner)
    _call_tool(server, "inkstone_eval", {"run_dir": "comic_out/agent"})
    _call_tool(
        server,
        "inkstone_knowledge_search",
        {"query": "rain at night", "kind": "craft", "genre": "wuxia", "limit": 2},
    )
    assert runner.calls == [
        ["eval", "--run", "comic_out/agent", "--format", "json"],
        [
            "knowledge",
            "search",
            "--format",
            "json",
            "--kind",
            "craft",
            "--genre",
            "wuxia",
            "--limit",
            "2",
            "rain at night",
        ],
    ]


def test_agent_status_reads_the_checkpoint_without_running_anything(tmp_path):
    run_dir = tmp_path / "agent"
    _write_checkpoint(
        run_dir,
        {
            "status": "awaiting_user",
            "turns": 5,
            "max_turns": 16,
            "image_calls": 2,
            "image_budget": 4,
            "pending_question": "Merge the alias 叶 into 叶文洁?",
            "stop_reason": "awaiting_user",
            "export_path": "",
            "pages": {
                "pages": [{"page_id": "page1", "panels": [{"panel_id": "p1"}, {"panel_id": "p2"}]}]
            },
            "panels": [
                {"panel_id": "p1", "path": "p1.png", "consistent": True},
                {"panel_id": "p2", "path": "", "consistent": None},
            ],
        },
    )
    runner = FakeRunner()
    result = _call_tool(
        McpServer(runner=runner), "inkstone_agent_status", {"run_dir": str(run_dir)}
    )
    text = _text(result)
    assert result["isError"] is False
    assert runner.calls == []
    assert "status: awaiting_user" in text
    assert "turns: 5/16" in text
    assert "image_calls: 2/4" in text
    assert "panels: 2 planned / 1 rendered / 1 reviewed" in text
    assert "pending_question: Merge the alias 叶 into 叶文洁?" in text
    assert "stop_reason: awaiting_user" in text
    assert "export_path: (none)" in text


def test_agent_status_derives_a_stop_reason_for_a_checkpoint_without_one(tmp_path):
    run_dir = tmp_path / "agent"
    _write_checkpoint(run_dir, {"status": "paused", "turns": 16, "max_turns": 16})
    result = _call_tool(McpServer(), "inkstone_agent_status", {"run_dir": str(run_dir)})
    assert "stop_reason: paused" in _text(result)


def test_agent_status_without_a_checkpoint_is_a_tool_error(tmp_path):
    result = _call_tool(
        McpServer(), "inkstone_agent_status", {"run_dir": str(tmp_path / "missing")}
    )
    assert result["isError"] is True
    assert "no agent_state.json" in _text(result)


def test_agent_status_survives_a_corrupt_checkpoint(tmp_path):
    run_dir = tmp_path / "agent"
    run_dir.mkdir()
    (run_dir / "agent_state.json").write_text("{not json", encoding="utf-8")
    result = _call_tool(McpServer(), "inkstone_agent_status", {"run_dir": str(run_dir)})
    assert result["isError"] is True
    assert "unreadable" in _text(result)


def test_default_runner_calls_core_cli_in_a_child_process(monkeypatch):
    seen = {}

    class _Completed:
        returncode = 0
        stdout = "ok\n"
        stderr = ""

    def _fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        return _Completed()

    monkeypatch.setattr(mcp_server.subprocess, "run", _fake_run)
    assert mcp_server.run_cli(["structure", "--out", "comic_out"]) == (0, "ok\n", "")
    assert seen["argv"] == [sys.executable, "-m", "core.cli", "structure", "--out", "comic_out"]
    assert seen["cwd"] == str(mcp_server.REPO_ROOT)
    assert seen["timeout"] == 120
    assert seen["capture_output"] is True
    assert seen["text"] is True


def test_a_timed_out_command_is_a_tool_error(monkeypatch):
    def _timeout(argv, **kwargs):
        raise mcp_server.subprocess.TimeoutExpired(argv, 120)

    monkeypatch.setattr(mcp_server.subprocess, "run", _timeout)
    result = _call_tool(McpServer(), "inkstone_eval", {"run_dir": "comic_out/agent"})
    assert result["isError"] is True
    assert "timed out" in _text(result)


def test_cli_add_parser_registers_the_mcp_command():
    parser = argparse.ArgumentParser(prog="inkstone")
    sub = parser.add_subparsers(dest="command", required=True)
    add_parser(sub)
    args = parser.parse_args(["mcp", "--once"])
    assert args.command == "mcp"
    assert args.once is True


def test_cli_run_starts_the_stdio_loop_by_default(monkeypatch):
    calls = []

    def _fake_serve(server, stdin, stdout):
        calls.append(server)

    monkeypatch.setattr("core.mcp.cli.serve", _fake_serve)
    assert run(argparse.Namespace(once=False)) == 0
    assert len(calls) == 1
    assert isinstance(calls[0], McpServer)


def test_cli_run_once_answers_one_request(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"jsonrpc":"2.0","id":9,"method":"ping"}\n'))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert run(argparse.Namespace(once=True)) == 0
    reply = json.loads(sys.stdout.getvalue())
    assert reply["id"] == 9
    assert reply["result"] == {}


def test_cli_run_once_without_input_fails_loudly(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert run(argparse.Namespace(once=True)) == 1
    assert "no request on stdin" in capsys.readouterr().err


def _serve_text(stdin_text: str) -> str:
    stdin = io.StringIO(stdin_text)
    stdout = io.StringIO()
    serve(McpServer(), stdin, stdout)
    return stdout.getvalue()
