"""core.api.chat_provider — Chat Provider abstraction for structured extraction.

Wraps the Agnes chat/function-calling endpoint so that M2's screenwriter,
storyboard, and consistency-prompt builders can pull structured JSON out of the
model through a single interface. Like the image layer, the free Agnes API is
the zero-config default, with any OpenAI-compatible chat endpoint as a fallback
to hedge the single-provider risk.

- ``ChatProvider``: abstract base class defining the ``chat_function_call`` contract.
- ``chat_tool_call``: optional companion that also reports which function the
  model selected; providers that cannot see the name keep the single forced
  ``decide`` contract.
- ``AgnesChatAPI``: default implementation (``agnes-3.0-flash``).
- ``OpenAICompatChatProvider``: fallback for OpenAI/compat chat endpoints.
- ``get_chat_provider``: factory that picks a provider from config / args.

Reliability (retry, exponential backoff + jitter, error collection) is shared
with the image layer via :mod:`core.api.retry` so their semantics never drift.
Chat and image traffic use **separate** rate-limiter buckets
(``bucket="chat"`` vs ``bucket="image"``) so neither starves the other, while
the error log still distinguishes them via the ``model_type`` tag
(``"chat"`` vs ``"image"``) in ``logs/``.
"""

import json
import logging
from abc import ABC, abstractmethod
from typing import NamedTuple

from requests import Response

from core.api.retry import collect_provider_error, retryable_post
from core.config import agnes_base_url
from core.schemas import decode_tool_arguments

logger = logging.getLogger(__name__)


class ToolCall(NamedTuple):
    """One function call: the selected name plus its parsed arguments.

    A named two-tuple so callers may use ``call.name`` / ``call.arguments`` or
    unpack ``name, arguments = call``.
    """

    name: str
    arguments: dict


class ToolNameUnavailable(RuntimeError):
    """The backend cannot report which tool the model selected.

    The director loop treats this as a capability signal and falls back to the
    legacy forced ``decide`` call; it is not a provider failure.
    """


class ToolArgumentsError(RuntimeError):
    """The selected tool's ``arguments`` blob could not be decoded.

    Kept distinct from transport errors so a malformed argument payload is an
    observation the director can recover from, not a run-level failure.
    """

    def __init__(self, message: str, *, tool: str = "") -> None:
        super().__init__(message)
        self.tool = tool


def supports_tool_selection(provider: object) -> bool:
    """Whether ``provider`` can tell the loop which of several tools was called.

    A provider may declare ``reports_tool_name`` explicitly. If it does not, a
    provider that overrides ``chat_tool_call`` is assumed capable; a provider
    that only implements ``chat_function_call`` is not. Wrappers forward the
    answer for their inner provider (see ``core.agent.budget.CountingChat``).
    """
    declared = getattr(provider, "reports_tool_name", None)
    if isinstance(declared, bool):
        return declared
    method = getattr(type(provider), "chat_tool_call", None)
    return method is not None and method is not ChatProvider.chat_tool_call


def _tool_choice_for(tools: list[dict]) -> dict | str:
    """Force the only offered tool; otherwise let the model pick one."""
    if len(tools) == 1 and isinstance(tools[0], dict):
        name = str(tools[0].get("function", {}).get("name") or "")
        if name:
            return {"type": "function", "function": {"name": name}}
    return "auto"


class ChatProvider(ABC):
    """Chat Provider abstraction (the core abstraction of this module).

    All structured extraction (character / setting assets, storyboards) goes
    through ``chat_function_call``: callers pass a tool schema and force the
    model to emit its arguments via ``tool_choice``; they get back a parsed
    dict and never see raw chat plumbing.
    """

    # Subclasses declare the model identifier for config display.
    model: str = ""
    # ``None`` means "not declared": callers then check whether the subclass
    # overrides ``chat_tool_call``. A provider that parses the selected function
    # name sets this True; one that only returns arguments may set it False.
    reports_tool_name: bool | None = None

    @abstractmethod
    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        """Force a single function call and return its parsed arguments.

        Args:
            messages: Chat messages (system / user / assistant).
            tools: OpenAI-style tool schemas; the model must call one of them.
            tool_choice: Forced ``tool_choice`` (e.g.
                ``{"type": "function", "function": {"name": "extract"}}``).
            model: Override the provider's default model for this call.
            max_retries / retry_base_delay: Retry count and backoff base for
                transient errors (chat is fast, so the base is small).
        Returns:
            The tool's ``arguments`` parsed from JSON into a dict.
        """
        ...

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> ToolCall:
        """Return the selected function name and its parsed arguments.

        The base implementation only supports a single forced tool: it calls
        ``chat_function_call`` and takes the name from the one schema it was
        given. A provider that parses the name from a multi-tool response
        overrides this and sets ``reports_tool_name = True``. Providers that
        cannot do either keep the legacy single-``decide`` path.
        """
        if len(tools) != 1:
            raise ToolNameUnavailable(
                "this chat provider cannot report which of several tools was selected"
            )
        function = tools[0].get("function", {}) if isinstance(tools[0], dict) else {}
        name = str(function.get("name") or "")
        if not name:
            raise ToolNameUnavailable("the tool schema has no function name")
        arguments = await self.chat_function_call(
            messages,
            tools,
            {"type": "function", "function": {"name": name}},
            model=model,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
        )
        return ToolCall(name=name, arguments=arguments)


class AgnesChatAPI(ChatProvider):
    """Agnes chat API wrapper (forced function calling -> structured JSON)."""

    reports_tool_name = True

    def __init__(self, api_key: str, model: str = "agnes-3.0-flash"):
        self.api_key = api_key
        self.model = model
        self.base_url = agnes_base_url()
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
        }
        fn_name = (
            tool_choice.get("function", {}).get("name", "?")
            if tool_choice.get("type") == "function"
            else "?"
        )
        logger.info(f"[AgnesChat] function call -> {fn_name}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            # Same collection semantics as the image layer, tagged "chat".
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[AgnesChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return self._parse_tool_args(resp)

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> ToolCall:
        """Let the model choose one of ``tools`` and report which it called."""
        choice = _tool_choice_for(tools)
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": choice,
        }
        selected = "auto" if isinstance(choice, str) else choice["function"]["name"]
        logger.info(f"[AgnesChat] tool call -> {selected}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[AgnesChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return self._parse_tool_call(resp)

    @staticmethod
    def _parse_tool_call(resp: Response) -> ToolCall:
        """Parse both the selected function name and its arguments."""
        result = resp.json()

        if "error" in result:
            err = result["error"]
            raise RuntimeError(f"Agnes chat error: {err.get('message', err)}")

        choices = result.get("choices", [])
        if not choices:
            raise RuntimeError("Agnes chat: no choices returned")
        msg = choices[0].get("message", {})
        calls = msg.get("tool_calls") or []
        if not calls:
            raise RuntimeError(f"Agnes chat: no tool_calls in response: {json.dumps(msg)[:300]}")
        function = calls[0].get("function") or {}
        name = str(function.get("name") or "")
        if not name:
            raise RuntimeError("Agnes chat: tool call has no function name")
        args_raw = function.get("arguments")
        try:
            arguments = decode_tool_arguments(args_raw)
        except RuntimeError as e:
            raise ToolArgumentsError(str(e).replace("chat:", "Agnes chat:", 1), tool=name) from e
        return ToolCall(name=name, arguments=arguments)

    @staticmethod
    def _parse_tool_args(resp: Response) -> dict:
        result = resp.json()

        if "error" in result:
            err = result["error"]
            raise RuntimeError(f"Agnes chat error: {err.get('message', err)}")

        choices = result.get("choices", [])
        if not choices:
            raise RuntimeError("Agnes chat: no choices returned")
        msg = choices[0].get("message", {})
        calls = msg.get("tool_calls") or []
        if not calls:
            raise RuntimeError(f"Agnes chat: no tool_calls in response: {json.dumps(msg)[:300]}")
        args_raw = calls[0]["function"]["arguments"]
        try:
            return decode_tool_arguments(args_raw)
        except RuntimeError as e:
            # Preserve the legacy exception type and message; only the new
            # ``chat_tool_call`` path distinguishes undecodable arguments.
            raise RuntimeError(str(e).replace("chat:", "Agnes chat:", 1)) from e


class OpenAICompatChatProvider(ChatProvider):
    """OpenAI-compatible chat endpoint fallback (hedges Agnes single-provider risk).

    Targets any service exposing ``POST {base_url}/chat/completions`` that speaks
    the OpenAI tool-calling protocol (``tools`` + ``tool_choice``). Agnes and
    most compat gateways share this shape, which is exactly why the abstraction
    exists.
    """

    reports_tool_name = True

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
        }
        fn_name = (
            tool_choice.get("function", {}).get("name", "?")
            if tool_choice.get("type") == "function"
            else "?"
        )
        logger.info(f"[OpenAICompatChat] function call -> {fn_name}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[OpenAICompatChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return AgnesChatAPI._parse_tool_args(resp)

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> ToolCall:
        """Let the model choose one of ``tools`` and report which it called."""
        choice = _tool_choice_for(tools)
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": choice,
        }
        selected = "auto" if isinstance(choice, str) else choice["function"]["name"]
        logger.info(f"[OpenAICompatChat] tool call -> {selected}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[OpenAICompatChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return AgnesChatAPI._parse_tool_call(resp)


def get_chat_provider(
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    **_,
) -> ChatProvider:
    """Factory: return a chat Provider based on configuration.

    Precedence: explicit args > environment variables > default (agnes).
    Configuration is read centrally from :class:`core.config.ChatConfig`.

    Env (ordinary users only need ``AGNES_API_KEY``)::

        AGNES_API_KEY=sk-xxx
        PROVIDER=agnes                      # agnes | openai_compat
        AGNES_CHAT_MODEL=agnes-3.0-flash
        OPENAI_COMPAT_CHAT_BASE_URL=https://...
        OPENAI_COMPAT_CHAT_API_KEY=...
        OPENAI_COMPAT_CHAT_MODEL=...

    Default path: when ``PROVIDER`` is unset or empty => ``agnes``, using only
    ``AGNES_API_KEY`` — realizing the "fill one line and it just works" goal.
    """
    from core.config import ChatConfig

    cfg = ChatConfig()
    provider = (provider or cfg.provider or "agnes").lower()

    if provider == "agnes":
        key = api_key or cfg.agnes_api_key
        if not key:
            raise RuntimeError(
                "PROVIDER=agnes but no AGNES_API_KEY found (environment or repo-root .env)"
            )
        return AgnesChatAPI(api_key=key, model=model or cfg.agnes_chat_model)

    if provider in ("openai_compat", "openai-compatible", "openai", "gemini"):
        base_url = base_url or cfg.openai_compat_chat_base_url
        key = api_key or cfg.openai_compat_chat_api_key
        if not base_url or not key:
            raise RuntimeError(
                "PROVIDER=openai_compat requires OPENAI_COMPAT_CHAT_BASE_URL "
                "and OPENAI_COMPAT_CHAT_API_KEY"
            )
        return OpenAICompatChatProvider(
            api_key=key,
            base_url=base_url,
            model=model or cfg.openai_compat_chat_model or "gpt-4o-mini",
        )

    raise ValueError(f"Unknown PROVIDER={provider!r} (supported: agnes | openai_compat)")
