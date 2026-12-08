"""Web Agent tab skeleton: local status/gates/trace and answer wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent.state import AgentState, AliasCandidate
from web import server


def _run(tmp_path, **overrides) -> Path:
    run = tmp_path / "agent-run"
    run.mkdir()
    state = AgentState(
        out_dir=str(run),
        status="awaiting_user",
        pending_question="Merge 祥子 and 骆驼祥子?",
        image_calls=2,
        image_budget=4,
        chat_calls=3,
        chat_budget=10,
        turns=4,
        max_turns=12,
        alias_candidates=[AliasCandidate(alias="祥子", canonical="骆驼祥子", reason="contained")],
        **overrides,
    )
    state.gates.export_blocked = True
    state.gates.blocked_reason = "1 alias pair still undecided"
    state.save(run / "agent_state.json")
    (run / "agent_trace.jsonl").write_text(
        '{"kind":"turn","turn":1,"action":"read_chapter","observation":"ok"}\n'
        '{"kind":"answer","turn":2,"answer":"keep them separate"}\n',
        encoding="utf-8",
    )
    return run


def test_agent_page_and_helpers_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)

    assert (Path(server.__file__).parent / "agent.html").is_file()
    assert "/api/agent/" in (Path(server.__file__).parent / "agent.html").read_text(
        encoding="utf-8"
    )

    runs = server.list_agent_runs()
    assert [row["project_id"] for row in runs] == ["agent-run"]
    assert runs[0]["status"] == "awaiting_user"
    assert runs[0]["pending_question"].startswith("Merge")


def test_agent_status_payload_reads_gates_and_trace(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)

    payload = server.agent_status_payload("agent-run")
    assert payload["status"] == "awaiting_user"
    assert payload["gates"]["export_blocked"] is True
    assert "alias" in payload["gates"]["blocked_reason"]
    assert payload["spent"]["images"] == "2/4"
    assert payload["spent"]["chat"] == "3/10"
    assert payload["pending_question"].startswith("Merge")
    assert [row["kind"] for row in payload["trace"]] == ["turn", "answer"]


def test_agent_status_missing_run_is_a_clean_error(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    with pytest.raises(FileNotFoundError):
        server.agent_status_payload("missing")


def test_agent_answer_reuses_the_operator_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)
    monkeypatch.setattr(server, "_providers_configured", lambda: True)

    seen: list[tuple[str, str]] = []

    class Result:
        ok = True
        text = "status: completed"

    def fake_answer(run_dir, answer):
        seen.append((str(run_dir), answer))
        return Result()

    monkeypatch.setattr("core.agent.operator.run_answer", fake_answer)
    payload = server.agent_answer("agent-run", "keep them separate")
    assert payload["ok"] is True
    assert seen == [(str(tmp_path / "agent-run"), "keep them separate")]


def test_agent_answer_without_credentials_is_503_material(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)
    monkeypatch.setattr(server, "_providers_configured", lambda: False)
    with pytest.raises(RuntimeError, match="credentials"):
        server.agent_answer("agent-run", "answer")


def test_agent_page_is_served_by_the_local_ui(tmp_path, monkeypatch):
    import urllib.request

    from tests.test_web_server import _running_server

    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)
    with _running_server() as httpd:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{httpd.server_port}/agent", timeout=5
        ) as resp:
            html = resp.read().decode("utf-8")
        assert resp.status == 200
        assert "Agent director" in html
        with urllib.request.urlopen(
            f"http://127.0.0.1:{httpd.server_port}/api/agents", timeout=5
        ) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["runs"][0]["project_id"] == "agent-run"


def test_agent_answer_post_route_resumes_with_operator(tmp_path, monkeypatch):
    from tests.test_web_server import _request, _running_server

    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path)
    _run(tmp_path)
    monkeypatch.setattr(server, "_providers_configured", lambda: True)

    class Result:
        ok = True
        text = "status: completed"

    monkeypatch.setattr("core.agent.operator.run_answer", lambda run_dir, answer: Result())
    with _running_server() as httpd:
        status, payload = _request(
            httpd.server_port,
            "/api/agent/agent-run/answer",
            "POST",
            data=json.dumps({"answer": "keep them separate"}).encode(),
        )
    assert status == 200
    assert payload["ok"] is True
    assert payload["status"] == "status: completed"
