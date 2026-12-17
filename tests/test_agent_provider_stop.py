"""Offline provider failures in a single-panel aurora survey."""

import asyncio
import json
from unittest.mock import Mock

import pytest
import requests

from core.agent.loop import fresh_state, run_comic_agent
from core.agent.state import AgentState
from core.api import AgnesChatAPI, AgnesImageAPI, OpenAICompatProvider, retry
from tests.agent_responses import shot_response


def transport(monkeypatch, tmp_path, status, body):
    calls = []
    monkeypatch.setenv("INKSTONE_ERROR_LOG", str(tmp_path / "errors.jsonl"))
    monkeypatch.setattr("core.api.rate_limiter.get_rate_limiter", Mock())

    def post(url, **kwargs):
        calls.append(url)
        response = requests.Response()
        response.status_code = status
        response.url = "https://images.invalid/?key=private-query"
        response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
        return response

    monkeypatch.setattr(retry, "upstream_post", post)
    return calls


class Survey:
    def __init__(self):
        self.steps = iter(
            [
                "read_chapter",
                "extract_cast",
                "plan_pages",
                "render_panel",
                "render_panel",
                "ask_user",
            ]
        )

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        tool = tool_choice["function"]["name"]
        if tool == "decide":
            return dict(action=next(self.steps), panel_id="sky", question="Continue?")
        if tool == "extract_story_elements":
            return {"characters": [{"name": "Zeli", "l1_prompt": "astronomer"}]}
        if tool == "plan_comic_pages":
            return dict(
                unit_id="polar",
                pages=[
                    dict(
                        page_id="lights",
                        panels=[dict(panel_id="sky", action="Zeli adjusts the spectrometer.")],
                    )
                ],
            )
        return shot_response(tool, "Zeli", panel_id="sky")


@pytest.mark.parametrize(
    "status,message",
    [
        (400, "User group is not assigned to this model queue"),
        (403, "Access denied"),
        (401, "Invalid credentials"),
        (402, "Payment required"),
        (404, "Requested model is not available for this account"),
    ],
)
def test_terminal_image_failure_pauses_with_safe_evidence(tmp_path, monkeypatch, status, message):
    body = {
        "error": {
            "message": message + " Authorization: Bearer private-header",
            "code": "access_denied",
            "type": "configuration",
            "api_key": "private-body",
        }
    }
    calls = transport(monkeypatch, tmp_path, status, body)
    state = fresh_state(
        "Zeli adjusts the spectrometer.",
        source_path="polar.txt",
        out_dir=str(tmp_path),
        image_budget=8,
        max_turns=10,
    )
    path = tmp_path / "agent_state.json"
    asyncio.run(run_comic_agent(state, Survey(), AgnesImageAPI("private-header"), state_path=path))
    saved = AgentState.load(path)
    assert saved.status == "paused" and saved.stop_reason == "provider_error", saved.observations
    assert len(calls) == saved.image_calls == 1
    assert saved.pages.pages[0].panels[0].shot_decision.complete
    assert not saved.panel("sky").path
    assert message in " ".join(saved.observations)
    log = (tmp_path / "runs.jsonl").read_text()
    failure = next(
        json.loads(line) for line in log.splitlines() if json.loads(line)["kind"] == "failure"
    )
    assert message in failure["detail"] and failure["status_code"] == status
    for text in (
        log,
        path.read_text(),
        (tmp_path / "errors.jsonl").read_text(),
        (tmp_path / "agent_trace.jsonl").read_text(),
    ):
        assert "private-" not in text and "Authorization" not in text


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (
            400,
            {"error": {"message": "Prompt too long", "type": "input_error", "code": "length"}},
            "Prompt too long",
        ),
        (
            501,
            "Unsupported format; api_key=private-body\nAuthorization: Bearer private-header",
            "Unsupported format",
        ),
        (400, {"error": {"message": "Invalid parameter private-header"}}, "Invalid parameter"),
        (
            400,
            {"error": {"message": "This image size is not supported by the model"}},
            "image size",
        ),
        (400, {"error": {"message": "Prompt not allowed by model policy"}}, "model policy"),
    ],
)
@pytest.mark.parametrize("kind", ["image", "chat"])
def test_safe_http_failure_preserves_status_and_per_request_errors(
    tmp_path, monkeypatch, status, body, expected, kind
):
    calls = transport(monkeypatch, tmp_path, status, body)
    if kind == "image":
        provider = OpenAICompatProvider(
            api_key="private-header", base_url="https://example.invalid", model="synthetic"
        )
        request = provider.generate_single_image("aurora")
    else:
        request = AgnesChatAPI(api_key="private-header").chat_function_call([], [], {})
    with pytest.raises(requests.HTTPError) as error:
        asyncio.run(request)
    assert len(calls) == 1 and error.value.response.status_code == status
    assert expected in str(error.value) and not error.value.terminal
    if expected == "Prompt too long":
        assert "length" in str(error.value) and "input_error" in str(error.value)
    text = str(error.value) + (tmp_path / "errors.jsonl").read_text()
    assert "private-" not in text and "Authorization" not in text


@pytest.mark.parametrize("code", ["insufficient_quota", "model_not_found", "model_access_denied"])
def test_access_codes_work_independently_of_message_language(monkeypatch, tmp_path, code):
    transport(
        monkeypatch, tmp_path, 400, {"error": {"message": "Accès indisponible", "code": code}}
    )
    with pytest.raises(requests.HTTPError) as error:
        asyncio.run(AgnesImageAPI("private-header").generate_single_image("aurora"))
    assert error.value.terminal and code in str(error.value)
